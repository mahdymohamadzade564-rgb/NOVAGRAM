"""NOVAGRAM server: serves the app, keeps subscriptions/tags, runs the Telegram admin bot, proxies the AI.
Standard library only.  Run:  python server.py     (settings in config.json)
"""
import base64, hashlib, json, os, re, secrets, sys, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text("utf-8")) if (ROOT / "config.json").exists() else {}
TOKEN = os.getenv("MITRA_BOT_TOKEN") or CFG.get("bot_token", "")
OWNERS = [int(x) for x in (os.getenv("MITRA_OWNER_IDS", "").split(",") if os.getenv("MITRA_OWNER_IDS") else CFG.get("owner_ids", [])) if str(x).lstrip("-").isdigit() and int(x)]
AI = CFG.get("ai", {})
DB_FILE = Path(os.getenv("MITRA_DB", ROOT / "data" / "db.json"))
LOCK = threading.RLock()
DAY = 86400

EMPTY = {"next_id": 1000, "users": {}, "receipts": {}, "verify": {}, "verified": {}, "bans": {}, "devices": {},
         "settings": {"card": "", "holder": "", "price": "", "days": 30,
                      "conditions": "شرایط دریافت تیک آبی هنوز اعلام نشده است.", "min_members": 0},
         "channel": {"username": "", "name": "", "posts": []}, "broadcast": {"id": 0, "text": ""}}
DB = json.loads(DB_FILE.read_text("utf-8")) if DB_FILE.exists() else json.loads(json.dumps(EMPTY))


def save():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DB_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(DB, ensure_ascii=False), "utf-8")
    os.replace(tmp, DB_FILE)


class Fail(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def clean(name):
    return str(name or "").strip().lstrip("@").lower()


def find_user(key):
    """by numeric id or username"""
    key = clean(key)
    if key in DB["users"]:
        return DB["users"][key]
    return next((u for u in DB["users"].values() if u.get("username") == key and key), None)


def is_pro(u):
    return u.get("pro_until", 0) > time.time()


def auth(body):
    u = DB["users"].get(str(body.get("id")))
    if not u or not secrets.compare_digest(u["token"], str(body.get("token", ""))):
        raise Fail("unauthorized", 401)
    if str(u["id"]) in DB["bans"]:
        raise Fail("banned", 403)
    return u


# id: (name, days, default price)
PLANS = {"m1": ("یک ماهه", 30, "۱۵۰ هزار تومان"), "m3": ("سه ماهه", 90, "۴۰۰ هزار تومان"),
         "m6": ("شش ماهه", 180, "۸۱۰ هزار تومان"), "y1": ("یک ساله", 365, "۱۶۰۰ هزار تومان")}


def plans():
    saved = DB["settings"].get("plan_prices", {})
    return [{"id": k, "name": n, "days": d, "price": saved.get(k) or p} for k, (n, d, p) in PLANS.items()]


def state(u):
    s = DB["settings"]
    return {"id": u["id"], "username": u.get("username", ""), "pro": is_pro(u), "pro_until": u.get("pro_until", 0),
            "payment": {"card": s["card"], "holder": s["holder"], "plans": plans()},
            "receipt": next((r["status"] for r in reversed(list(DB["receipts"].values())) if r["user"] == u["id"] and not r.get("stars")), ""),
            "scam": [x["username"] for x in DB["users"].values() if x.get("scam") and x.get("username")],
            "verified": list(DB["verified"]), "conditions": s["conditions"], "channel": DB["channel"],
            "broadcast": DB["broadcast"], "ai": bool(AI.get("key")),
            "biz": u.get("biz", {}), "price": u.get("price", 0), "stars": u.get("stars", 0)}


# ---------- public API ----------
def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def set_password(u, password):
    password = str(password or "")
    if not 8 <= len(password) <= 128:
        raise Fail("رمز باید بین ۸ تا ۱۲۸ نویسه باشد")
    u["salt"] = secrets.token_hex(16)
    u["hash"] = password_hash(password, u["salt"])


def password_ok(u, password):
    return bool(u.get("hash")) and secrets.compare_digest(u["hash"], password_hash(str(password or "")[:128], u["salt"]))


def session(u):
    return {"token": u["token"], "name": u.get("name", ""), "photo": u.get("photo", ""), **state(u)}


def api_register(b):
    device = str(b.get("device", ""))[:64]
    until = DB["devices"].get(device, 0)
    if until > time.time():
        raise Fail("این دستگاه تا %d روز دیگر نمی‌تواند حساب بسازد" % ((until - time.time()) // DAY + 1), 403)
    if len(DB["users"]) >= 100000:
        raise Fail("full", 503)
    name = clean(b.get("username"))
    if not name:
        raise Fail("نام کاربری را وارد کنید")
    uid = DB["next_id"]
    u = {"id": uid, "token": secrets.token_urlsafe(24), "username": "", "name": "", "device": device,
         "changes": [], "created": time.time()}
    set_name(u, name, count=False)  # both checks happen before anything is stored
    set_password(u, b.get("password"))
    u["name"] = str(b.get("name") or name)[:50]
    DB["next_id"] += 1
    DB["users"][str(uid)] = u
    save()
    return session(u)


def api_login(b):
    name = clean(b.get("username"))
    u = next((u for u in DB["users"].values() if name and u.get("username") == name), None)
    if not u or not password_ok(u, b.get("password")):
        raise Fail("نام کاربری یا رمز اشتباه است", 401)
    if str(u["id"]) in DB["bans"]:
        raise Fail("banned", 403)
    return session(u)


def api_password(b):
    u = auth(b)
    if u.get("hash") and not password_ok(u, b.get("old")):
        raise Fail("رمز فعلی اشتباه است", 403)
    set_password(u, b.get("password"))
    u["token"] = secrets.token_urlsafe(24)  # other phones have to sign in again
    save()
    return {"id": u["id"], "token": u["token"]}


def set_name(u, name, count=True):
    name = clean(name)
    if not name or name == u["username"]:
        return
    if not re.fullmatch(r"[a-z0-9_]{4,32}", name) or re.fullmatch(r"s\d+", name):
        raise Fail("نام کاربری: ۴ تا ۳۲ حرف انگلیسی، عدد یا _")
    other = find_user(name)
    if (other and other is not u) or name == DB["channel"]["username"]:
        raise Fail("این نام کاربری گرفته شده است", 409)
    if count:
        recent = [t for t in u["changes"] if t > time.time() - DAY]
        if len(recent) >= 2:
            raise Fail("در هر ۲۴ ساعت فقط ۲ بار می‌توانید نام کاربری را عوض کنید", 429)
        u["changes"] = recent + [time.time()]
    # moderation tags follow the account, not the old name
    u["username"] = name


def api_state(b):
    return state(auth(b))


def api_username(b):
    u = auth(b)
    set_name(u, b.get("username"))
    save()
    return state(u)


def api_receipt(b):
    u = auth(b)
    if any(r["user"] == u["id"] and r["status"] == "pending" and not r.get("stars") for r in DB["receipts"].values()):
        raise Fail("رسید قبلی شما هنوز در حال بررسی است", 409)
    if sum(r["user"] == u["id"] and r["time"] > time.time() - DAY and not r.get("stars") for r in DB["receipts"].values()) >= 3:
        raise Fail("امروز بیش از حد رسید فرستاده‌اید", 429)
    try:
        img = base64.b64decode(str(b.get("image", "")).split(",")[-1], validate=True)
    except ValueError:
        raise Fail("فایل نامعتبر")
    if not img.startswith((b"\xff\xd8\xff", b"\x89PNG")) or len(img) > 5_000_000:
        raise Fail("فقط عکس JPG یا PNG تا ۵ مگابایت")
    if not TOKEN or not OWNERS:
        raise Fail("ربات هنوز تنظیم نشده است", 503)
    plan = next((p for p in plans() if p["id"] == b.get("plan")), None)
    if not plan:
        raise Fail("یک طرح اشتراک را انتخاب کنید")
    rid = uuid.uuid4().hex[:10]
    caption = "🧾 رسید اشتراک پرو %s\nمبلغ: %s\nآیدی عددی: %s\nیوزرنیم: @%s\nنام: %s" % (
        plan["name"], plan["price"], u["id"], u["username"] or "-", u["name"])
    markup = json.dumps({"inline_keyboard": [[{"text": "✅ تأیید", "callback_data": "r+" + rid},
                                              {"text": "❌ رد", "callback_data": "r-" + rid}]]})
    sent = 0
    for owner in OWNERS:
        sent += bool(tg_photo(owner, img, caption, markup))
    if not sent:
        raise Fail("ارسال به ربات ناموفق بود", 502)
    DB["receipts"][rid] = {"user": u["id"], "status": "pending", "time": time.time(),
                           "days": plan["days"], "plan": plan["id"], "price": plan["price"]}
    save()
    return state(u)


def api_verify(b):
    u = auth(b)
    handle = clean(b.get("handle"))
    if not re.fullmatch(r"[a-z0-9_]{4,32}", handle):
        raise Fail("کانال باید لینک عمومی داشته باشد")
    members = max(0, int(b.get("members", 0)))
    if members < DB["settings"]["min_members"]:
        raise Fail("تعداد مشترکین کمتر از حد لازم است")
    if handle in DB["verified"]:
        raise Fail("این کانال تیک دارد", 409)
    old = DB["verify"].get(handle)
    if old and old["user"] != u["id"]:
        raise Fail("برای این کانال درخواست دیگری ثبت شده", 409)
    DB["verify"][handle] = {"user": u["id"], "title": str(b.get("title", ""))[:60], "members": members}
    save()
    if not old:
        for owner in OWNERS:
            verify_card(owner, handle)
    return {"ok": True}


def api_transcribe(b):
    u = auth(b)
    if not is_pro(u):
        raise Fail("فقط برای کاربران پرو", 403)
    if not AI.get("transcribe_url") or not AI.get("key"):
        raise Fail("تبدیل صدا به متن تنظیم نشده است (transcribe_url در config.json)", 503)
    data = base64.b64decode(str(b.get("data", "")).split(",")[-1], validate=True)
    if not data or len(data) > 8_000_000:
        raise Fail("فایل صوتی تا ۸ مگابایت", 413)
    spend(u)
    return {"audio": data}


def transcribe(data):  # outside the lock
    mark = uuid.uuid4().hex
    body = ('--%s\r\nContent-Disposition: form-data; name="model"\r\n\r\n%s\r\n'
            '--%s\r\nContent-Disposition: form-data; name="file"; filename="a.%s"\r\nContent-Type: application/octet-stream\r\n\r\n'
            % (mark, AI.get("transcribe_model", "whisper-1"), mark,
               "ogg" if data[:4] == b"OggS" else "mp3" if data[:3] == b"ID3" else "m4a" if data[4:8] == b"ftyp" else "wav" if data[:4] == b"RIFF" else "webm")
            ).encode() + data + ("\r\n--%s--\r\n" % mark).encode()
    try:
        req = urllib.request.Request(AI["transcribe_url"], body, {"authorization": "Bearer " + AI["key"],
                                                                  "content-type": "multipart/form-data; boundary=" + mark})
        with urllib.request.urlopen(req, timeout=120) as r:
            return {"text": json.load(r)["text"]}
    except Exception as e:
        raise Fail("خطا از سرویس هوش مصنوعی: %s" % type(e).__name__, 502)


def spend(u):
    now = time.time()
    hits = [t for t in u.get("ai_hits", []) if t > now - 3600]
    if len(hits) >= int(AI.get("per_hour", 60)):
        raise Fail("سقف ساعتی پر شده است", 429)
    u["ai_hits"] = hits + [now]
    save()


def api_ai(b):
    u = auth(b)
    if not is_pro(u):
        raise Fail("فقط برای کاربران پرو", 403)
    if not AI.get("key") or not AI.get("url"):
        raise Fail("هوش مصنوعی هنوز تنظیم نشده است (config.json)", 503)
    spend(u)
    return {"messages": b.get("messages", [])[-20:], "to": b.get("translate") if b.get("translate") in ("fa", "en") else ""}


SYSTEM = ("You are the coding assistant inside the NOVAGRAM messenger. Answer questions about programming and apps. "
          "Reply in the user's language. Put code in ``` fences.")


def call_ai(messages, to=""):  # outside the lock
    system = "Translate the user message into %s. Output only the translation." % {"fa": "Persian", "en": "English"}[to] if to else SYSTEM
    fmt = AI.get("format", "openai")
    msgs = []
    for m in messages:
        role = "assistant" if m.get("role") == "assistant" else "user"
        parts = [{"type": "text", "text": str(m.get("text", ""))[:60000] or " "}]
        img = m.get("image", "")
        if img.startswith("data:image/"):
            head, data = img.split(",", 1)
            if fmt == "anthropic":
                parts.append({"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}})
            else:
                parts.append({"type": "image_url", "image_url": {"url": img}})
        msgs.append({"role": role, "content": parts if len(parts) > 1 else parts[0]["text"]})
    body = {"model": AI.get("model", ""), "messages": msgs}
    headers = {"content-type": "application/json"}
    if fmt == "anthropic":
        body.update(system=system, max_tokens=4000)
        headers.update({"x-api-key": AI["key"], "anthropic-version": "2023-06-01"})
    else:
        body["messages"] = [{"role": "system", "content": system}] + msgs
        headers["authorization"] = "Bearer " + AI["key"]
    try:
        req = urllib.request.Request(AI["url"], json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.load(r)
        if fmt == "anthropic":
            return {"text": "".join(p.get("text", "") for p in out["content"])}
        return {"text": out["choices"][0]["message"]["content"]}
    except Exception as e:  # never echo headers or key
        raise Fail("خطا از سرویس هوش مصنوعی: %s" % type(e).__name__, 502)


ROUTES = {"register": api_register, "login": api_login, "password": api_password, "state": api_state, "username": api_username,
          "receipt": api_receipt, "verify": api_verify, "ai": api_ai, "transcribe": api_transcribe}
HITS = {}
import supa  # noqa: E402
supa.install(sys.modules[__name__])
import social  # noqa: E402
social.install(sys.modules[__name__])
import chat  # noqa: E402
chat.install(sys.modules[__name__])
import stars  # noqa: E402
stars.install(sys.modules[__name__])
import extra  # noqa: E402
extra.install(sys.modules[__name__])
import v8  # noqa: E402
v8.install(sys.modules[__name__])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, data, kind="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = unquote(urlparse(self.path).path).lstrip("/") or "MITRA.html"
        f = (ROOT / path).resolve()
        rel = f.relative_to(ROOT).as_posix() if f.is_relative_to(ROOT) else ""
        # allow-list: config.json, data/ and the source are never served
        if not (f.is_file() and (rel == "MITRA.html" or rel == "sw.js" or rel.startswith("HTMLS/") or rel.startswith("frontend/assets/"))):
            return self.reply(404, {"error": "not found"})
        kinds = {".html": "text/html; charset=utf-8", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp", ".js": "text/javascript; charset=utf-8"}
        self.reply(200, f.read_bytes(), kinds.get(f.suffix, "application/octet-stream"))

    def do_POST(self):
        name = urlparse(self.path).path.removeprefix("/api/")
        try:
            # custom header forces a CORS preflight, so other websites can't post on a visitor's behalf
            if name not in ROUTES or self.headers.get("x-mitra") != "1":
                raise Fail("not found", 404)
            size = int(self.headers.get("content-length", 0))
            if not 0 < size <= 42_000_000:
                raise Fail("too large", 413)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise Fail("bad request")
            if name in ("register", "login", "password"):
                ip = self.client_address[0]
                if ip == "127.0.0.1":  # behind our own HTTPS proxy
                    ip = (self.headers.get("x-forwarded-for") or ip).split(",")[-1].strip()
                ip = (name, ip)
                recent = [t for t in HITS.get(ip, []) if t > time.time() - 3600]
                if len(recent) >= (20 if name == "register" else 60):
                    raise Fail("slow down", 429)
                HITS[ip] = recent + [time.time()]
            with LOCK:
                out = ROUTES[name](body)
            if name == "ai":
                out = call_ai(out["messages"], out["to"])
            if name == "transcribe":
                out = transcribe(out["audio"])
            self.reply(200, out)
        except Fail as e:
            self.reply(e.code, {"error": str(e)})
        except (ValueError, TypeError, KeyError):
            self.reply(400, {"error": "bad request"})


# ---------- Telegram bot ----------
def tg(method, data=None, raw=None, ctype="application/json"):
    try:
        req = urllib.request.Request("https://api.telegram.org/bot%s/%s" % (TOKEN, method),
                                     raw if raw is not None else json.dumps(data or {}).encode(), {"content-type": ctype})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r).get("result")
    except Exception as e:
        print("telegram", method, type(e).__name__)


def tg_photo(chat, img, caption, markup):
    mark = uuid.uuid4().hex
    body = b""
    for k, v in (("chat_id", chat), ("caption", caption), ("reply_markup", markup)):
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (mark, k, v)).encode()
    body += ('--%s\r\nContent-Disposition: form-data; name="photo"; filename="r.jpg"\r\n'
             'Content-Type: application/octet-stream\r\n\r\n' % mark).encode() + img + ("\r\n--%s--\r\n" % mark).encode()
    return tg("sendPhoto", raw=body, ctype="multipart/form-data; boundary=" + mark)


MENU = [[("➕ افزودن اشتراک", "add"), ("➖ حذف اشتراک", "del")],
        [("⭐ آمار پرو", "pros"), ("👥 آمار بدون اشتراک", "free")],
        [("⚠️ تگ اسکم", "scam"), ("🧹 حذف تگ اسکم", "unscam")], [("📛 آمار اسکم", "scams")],
        [("✔️ درخواست‌های تیک", "vreq"), ("✖️ حذف تیک آبی", "unverify")], [("📋 آمار تیک", "vlist")],
        [("📝 پست در کانال", "post")],
        [("🚫 حذف کاربر (۱ ماه)", "ban"), ("♻️ رفع حذف", "unban")],
        [("💳 اطلاعات کارت", "card"), ("💰 قیمت اشتراک‌ها", "plans")],
        [("📜 شرایط تیک", "cond"), ("📣 پیام همگانی", "cast")],
        [("🔎 جستجوی کاربر", "who"), ("🧾 رسیدهای منتظر", "pending")], [("⭐ شارژ استارز کاربر", "stars"), ("🌟 قیمت استارز", "sprice")], [("📊 آمار کلی", "stats")]]
ASK = {"stars": "یوزرنیم و تعداد استارز (مثل: ali 100):", "sprice": "قیمت هر ۱۰۰ استارز به تومان (فقط عدد):", "add": "یوزرنیم یا آیدی عددی (در صورت نیاز با تعداد روز، مثل: ali 90)", "del": "یوزرنیم یا آیدی عددی:",
       "scam": "یوزرنیم:", "unscam": "یوزرنیم:", "unverify": "یوزرنیم کانال:", "ban": "یوزرنیم یا آیدی عددی:",
       "unban": "یوزرنیم یا آیدی عددی:", "card": "شماره کارت و در خط بعد نام دارنده کارت:",
       "cond": "متن شرایط؛ اگر حداقل مشترک دارد در خط اول فقط عدد آن را بنویسید:",
       "cast": "متن پیام همگانی:", "post": "متن پست کانال:", "who": "یوزرنیم یا آیدی عددی:",
       "chid": "آیدی (یوزرنیم) کانال مالک:", "chname": "نام جدید کانال:"}
WAIT = {}


def keyboard(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in r] for r in rows]}


def say(chat, text, rows=None):
    for i in range(0, max(len(text), 1), 3800):
        data = {"chat_id": chat, "text": text[i:i + 3800] or "-"}
        if rows:
            data["reply_markup"] = keyboard(rows)
        tg("sendMessage", data)


def line(u):
    return "• %s  @%s  %s" % (u["id"], u.get("username") or "-", u.get("name", ""))


def listing(title, rows):
    return "%s (%d)\n%s" % (title, len(rows), "\n".join(rows) or "خالی")


def verify_card(chat, handle):
    r = DB["verify"][handle]
    owner = DB["users"].get(str(r["user"]), {})
    say(chat, "درخواست تیک آبی\nکانال: @%s\nنام: %s\nمشترک (اعلام‌شده توسط دستگاه کاربر): %d\nدرخواست‌دهنده: %s @%s"
        % (handle, r["title"], r["members"], r["user"], owner.get("username") or "-"),
        [[("✅ تأیید", "v+" + handle), ("❌ رد", "v-" + handle)]])


def command(chat, key, text):
    """runs one admin action that needed typed input; returns the reply"""
    s, ch = DB["settings"], DB["channel"]
    lines = [x.strip() for x in text.strip().split("\n")]
    if not lines[0]:
        return "متن خالی است"
    if key == "card":
        if len(lines) < 2:
            return "دو خط لازم است"
        s["card"], s["holder"] = lines[0], lines[1]
    elif key.startswith("plan_") and key[5:] in PLANS:
        price = lines[0][:40]
        if price.replace(",", "").replace("٬", "").isdigit():
            price = price.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")) + " هزار تومان"
        s.setdefault("plan_prices", {})[key[5:]] = price
    elif key == "sprice":
        if not lines[0].isdigit() or int(lines[0]) < 1:
            return "فقط عدد"
        s["star_price"] = int(lines[0])
    elif key == "cond":
        if lines[0].isdigit():
            s["min_members"], text = int(lines[0]), "\n".join(lines[1:])
        s["conditions"] = text.strip()[:2000]
    elif key == "cast":
        DB["broadcast"] = {"id": int(time.time()), "text": text.strip()[:2000]}
    elif key == "post":
        if not ch["username"]:
            return "اول با «افزودن کانال مالک» کانال بسازید"
        ch["posts"] = (ch["posts"] + [{"id": uuid.uuid4().hex[:12], "text": text.strip()[:4000], "time": int(time.time() * 1000)}])[-200:]
    elif key == "chid":
        h = clean(lines[0])
        if not re.fullmatch(r"[a-z0-9_]{4,32}", h) or find_user(h):
            return "یوزرنیم نامعتبر یا متعلق به یک کاربر است"
        DB["verified"].pop(ch["username"], None)
        ch["username"] = h
        ch["name"] = ch["name"] or h
        DB["verified"][h] = {"title": ch["name"], "members": 0, "owner_channel": True}
    elif key == "chname":
        ch["name"] = lines[0][:50]
    elif key == "unverify":
        h = clean(lines[0])
        if h == ch["username"] or not DB["verified"].pop(h, None):
            return "این کانال تیک ندارد (تیک کانال مالک برداشته نمی‌شود)"
    else:
        parts = lines[0].split()
        u = find_user(parts[0])
        if not u:
            return "کاربر پیدا نشد"
        if key == "add":
            days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else s["days"]
            u["pro_until"] = max(time.time(), u.get("pro_until", 0)) + days * DAY
        elif key == "stars":
            if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
                return "تعداد استارز را هم بنویسید"
            u["stars"] = max(0, u.get("stars", 0) + int(parts[1]))
        elif key == "del":
            u["pro_until"] = 0
        elif key in ("scam", "unscam"):
            u["scam"] = key == "scam"
        elif key == "ban":
            DB["bans"][str(u["id"])] = time.time() + 30 * DAY
            if u.get("device"):
                DB["devices"][u["device"]] = time.time() + 30 * DAY
            u.update(pro_until=0, username="", name="حذف‌شده")
        elif key == "unban":
            DB["bans"].pop(str(u["id"]), None)
            DB["devices"].pop(u.get("device"), None)
        elif key == "who":
            left = max(0, int((u.get("pro_until", 0) - time.time()) // DAY))
            return "%s\nپرو: %s (%d روز)\nاسکم: %s\nحذف‌شده: %s" % (
                line(u), "بله" if is_pro(u) else "خیر", left, "بله" if u.get("scam") else "خیر",
                "بله" if str(u["id"]) in DB["bans"] else "خیر")
    save()
    return "✅ انجام شد"


def button(chat, data):
    users = list(DB["users"].values())
    live = [u for u in users if str(u["id"]) not in DB["bans"]]
    ch = DB["channel"]
    if data[:2] in ("r+", "r-"):
        r = DB["receipts"].get(data[2:])
        if not r or r["status"] != "pending":
            return say(chat, "این رسید قبلاً بررسی شده است")
        r["status"] = "approved" if data[1] == "+" else "rejected"
        u = DB["users"][str(r["user"])]
        if data[1] == "+" and r.get("stars"):
            u["stars"] = u.get("stars", 0) + r["stars"]
        elif data[1] == "+":
            u["pro_until"] = max(time.time(), u.get("pro_until", 0)) + r.get("days", DB["settings"]["days"]) * DAY
        save()
        for owner in OWNERS:
            say(owner, "رسید %s: %s" % (line(u), "✅ تأیید شد" if data[1] == "+" else "❌ رد شد"))
    elif data[:2] in ("v+", "v-"):
        r = DB["verify"].pop(data[2:], None)
        if not r:
            return say(chat, "این درخواست قبلاً بررسی شده است")
        if data[1] == "+":
            DB["verified"][data[2:]] = r
        save()
        say(chat, "✅ تأیید شد" if data[1] == "+" else "❌ رد شد")
    elif data == "pros":
        say(chat, listing("کاربران پرو", [line(u) for u in live if is_pro(u)]))
    elif data == "free":
        say(chat, listing("بدون اشتراک", [line(u) for u in live if not is_pro(u)]))
    elif data == "scams":
        say(chat, listing("تگ اسکم", [line(u) for u in live if u.get("scam")]))
    elif data == "vlist":
        say(chat, listing("کانال‌های تیک‌دار", ["• @%s  %s  (%d)" % (h, v.get("title", ""), v.get("members", 0)) for h, v in DB["verified"].items()]))
    elif data == "vreq":
        if not DB["verify"]:
            say(chat, "درخواستی نیست")
        for h in list(DB["verify"])[:20]:
            verify_card(chat, h)
    elif data == "pending":
        say(chat, listing("رسیدهای منتظر (دکمه‌ها زیر عکس رسید هستند)",
                          [line(DB["users"][str(r["user"])]) for r in DB["receipts"].values() if r["status"] == "pending"]))
    elif data == "stats":
        say(chat, "کاربران: %d\nپرو: %d\nاسکم: %d\nحذف‌شده: %d\nکانال تیک‌دار: %d\nرسید منتظر: %d" % (
            len(live), sum(map(is_pro, live)), sum(bool(u.get("scam")) for u in live), len(DB["bans"]),
            len(DB["verified"]), sum(r["status"] == "pending" for r in DB["receipts"].values())))
    elif data == "channel":
        if ch["username"]:
            say(chat, "کانال مالک: %s (@%s) ✔️" % (ch["name"], ch["username"]),
                [[("تغییر نام کاربری / کانال", "chid")], [("تغییر اسم کانال", "chname")]])
        else:
            WAIT[chat] = "chid"
            say(chat, ASK["chid"])
    elif data == "plans":
        say(chat, "قیمت فعلی اشتراک‌ها؛ برای تغییر، روی هر کدام بزنید:",
            [[("%s: %s" % (p["name"], p["price"]), "plan_" + p["id"])] for p in plans()])
    elif data.startswith("plan_") and data[5:] in PLANS:
        WAIT[chat] = data
        say(chat, "قیمت جدید اشتراک %s را بفرستید.\nعدد تنها یعنی هزار تومان (مثلاً 150).\n(لغو: /start)" % PLANS[data[5:]][0])
    elif data in ASK:
        WAIT[chat] = data
        say(chat, ASK[data] + "\n(لغو: /start)")


def handle(update):
    cb = update.get("callback_query")
    msg = cb["message"] if cb else update.get("message")
    sender = (cb or msg or {}).get("from", {}).get("id")
    if sender not in OWNERS:  # everyone else is ignored
        if msg and not cb and msg.get("text") == "/id":
            say(msg["chat"]["id"], str(sender))
        return
    chat = sender
    with LOCK:
        if cb:
            tg("answerCallbackQuery", {"callback_query_id": cb["id"]})
            return button(chat, cb.get("data", ""))
        text = msg.get("text", "")
        if text.startswith("/") or not text:
            WAIT.pop(chat, None)
            return say(chat, "پنل مدیریت NOVAGRAM", MENU)
        key = WAIT.pop(chat, None)
        say(chat, command(chat, key, text) if key else "از دکمه‌ها استفاده کنید", None if key else MENU)


def bot():
    offset = 0
    while True:
        for up in tg("getUpdates", {"offset": offset, "timeout": 40}) or []:
            offset = up["update_id"] + 1
            try:
                handle(up)
            except Exception as e:
                print("bot", type(e).__name__, e)
        time.sleep(1)


sys.modules[__name__].install_v8_bot()

if __name__ == "__main__":
    if TOKEN and OWNERS:
        threading.Thread(target=bot, daemon=True).start()
    else:
        print("Bot disabled: set bot_token and owner_ids in config.json")
    host = os.getenv("MITRA_HOST") or CFG.get("host", "127.0.0.1")
    port = int(os.getenv("PORT") or CFG.get("port", 8000))
    print("NOVAGRAM: http://%s:%d/" % (host, port))
    ThreadingHTTPServer((host, port), Handler).serve_forever()
