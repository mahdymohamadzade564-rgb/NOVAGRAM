"""Profile styles, business hours, channel views and Stars, wallet, gift codes, owner channels, story editing."""
import base64, json, re, secrets, time, urllib.request, uuid

DAY = 86400
DAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]


def install(S):
    DB, Fail = S.DB, S.Fail
    DB.setdefault("topups", {})
    DB.setdefault("codes", {})
    NEW = {}

    def number(v, low, high):
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise Fail("عدد نامعتبر")
        if not low <= n <= high:
            raise Fail("عدد باید بین %d و %d باشد" % (low, high))
        return n

    def log(u, amount, title):
        u["tx"] = (u.get("tx", []) + [{"t": int(time.time() * 1000), "amount": amount, "title": title}])[-200:]

    def image(data, limit=5_000_000):
        try:
            img = base64.b64decode(str(data).split(",")[-1], validate=True)
        except ValueError:
            raise Fail("فایل نامعتبر")
        if not img.startswith((b"\xff\xd8\xff", b"\x89PNG")) or len(img) > limit:
            raise Fail("فقط عکس JPG یا PNG تا ۵ مگابایت")
        return img

    state0 = S.state

    def state(u):
        out = state0(u)
        out.update(wallet=u.get("wallet", 0), tx=u.get("tx", [])[::-1][:100], style=u.get("style", {}),
                   price=u.get("price", 0),
                   topup=next((t["status"] for t in reversed(list(DB["topups"].values())) if t["user"] == u["id"]), ""))
        return out
    S.state = state

    # ---------- how a person looks to everybody ----------
    def look(u):
        pro = S.is_pro(u)
        st = dict(u.get("style", {}))
        if not pro:
            st = {"badge": st.get("badge", True)}
        return {"style": st, "pro": pro, "scam": bool(u.get("scam")), "price": u.get("price", 0) if pro else 0,
                "biz": {k: v for k, v in u.get("biz", {}).items() if k in ("hours", "from", "to", "days")} if pro else {}}

    def api_styles(b):
        me = S.auth(b)
        ids = [x for x in (b.get("ids") or []) if isinstance(x, int)][:500]
        people = {str(i): look(DB["users"][str(i)]) for i in ids + [me["id"]] if str(i) in DB["users"]}
        return {"people": people, "me": me["id"]}

    def api_style(b):
        u = S.auth(b)
        x, st = b.get("style") or {}, dict(u.get("style", {}))
        if "badge" in x:
            st["badge"] = bool(x["badge"])
        paid = [k for k in ("nc", "pc", "ri", "pi", "emoji", "crown") if k in x]
        if paid and not S.is_pro(u):
            raise Fail("این ظاهر مخصوص کاربران پرو است", 403)
        for k in paid:
            if k in ("nc", "pc"):
                st[k] = number(x[k], -1, 40)
            elif k == "crown":
                st[k] = number(x[k], 0, 359)
            else:
                st[k] = str(x[k])[:8]
        u["style"] = st
        S.save()
        return S.state(u)

    # ---------- business: hours, days, welcome message, price ----------
    def api_biz(b):
        u = S.auth(b)
        if not S.is_pro(u):
            raise Fail("فقط برای کاربران پرو", 403)
        x, biz = b.get("biz") or {}, dict(u.get("biz", {}))
        clock = lambda v: v if isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else ""
        if "from" in x:
            biz["from"], biz["to"] = clock(x.get("from")), clock(x.get("to"))
            biz["days"] = sorted({d for d in x.get("days", []) if isinstance(d, int) and 0 <= d < 7})
            text = "%s تا %s" % (biz["from"], biz["to"]) if biz["from"] and biz["to"] else ""
            names = "هر روز" if len(biz["days"]) == 7 else "، ".join(DAYS[d] for d in biz["days"])
            biz["hours"] = " · ".join(v for v in (text, names) if v)
        for k in ("greeting", "away"):
            if k in x:
                biz[k] = str(x[k] or "")[:500]
        if "quick" in x:
            biz["quick"] = [str(q)[:200] for q in x["quick"][:20]]
        biz.pop("address", None)
        u["biz"] = biz
        if "price" in b:
            u["price"] = number(b["price"], 0, 500)
        S.save()
        return S.state(u)

    # ---------- channels ----------
    def chat(u, cid, owner_only=False):
        c = DB["chats"].get(str(cid))
        if not c or u["id"] not in c["members"]:
            raise Fail("گفتگو پیدا نشد", 404)
        if owner_only and c["owner"] != u["id"]:
            raise Fail("فقط مالک کانال", 403)
        return c

    def api_views(b):
        u = S.auth(b)
        c = chat(u, b.get("cid"))
        if c["kind"] != "channel":
            raise Fail("فقط کانال")
        out, changed = {}, False
        for mid in (b.get("ids") or [])[:100]:
            m = c["msgs"].get(str(mid))
            if not m or m.get("deleted"):
                continue
            seen = m.setdefault("seen_by", [])
            if u["id"] not in seen:
                seen.append(u["id"])
                changed = True
            out[str(mid)] = len(seen)
        if changed:
            S.save()
        return {"views": out}

    def api_chan_stars(b):
        u = S.auth(b)
        c = chat(u, b.get("cid"), True)
        if b.get("act") in ("account", "sell"):
            have = c.get("stars", 0)
            n = number(b.get("count"), 1000, 10_000_000)
            if n > have:
                raise Fail("استارز کانال کافی نیست", 402)
            c["stars"] = have - n
            if b["act"] == "account":
                u["stars"] = u.get("stars", 0) + n
            else:
                money = n * DB["settings"]["star_price"] // 100
                u["wallet"] = u.get("wallet", 0) + money
                log(u, money, "فروش %d استارز کانال %s" % (n, c.get("title", "")))
            S.save()
        return {"stars": c.get("stars", 0), "rate": DB["settings"]["star_price"], "state": S.state(u)}

    # ---------- wallet ----------
    def toman(price):
        t = str(price).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        n = int(re.sub(r"\D", "", t) or 0)
        return n * 1000 if "هزار" in t else n

    def api_topup(b):
        u = S.auth(b)
        amount = number(b.get("amount"), 10_000, 100_000_000)
        mine = [t for t in DB["topups"].values() if t["user"] == u["id"]]
        if any(t["status"] == "pending" for t in mine):
            raise Fail("رسید قبلی شما هنوز در حال بررسی است", 409)
        if sum(t["time"] > time.time() - DAY for t in mine) >= 5:
            raise Fail("امروز بیش از حد رسید فرستاده‌اید", 429)
        img = image(b.get("image"))
        if not S.TOKEN or not S.OWNERS:
            raise Fail("ربات هنوز تنظیم نشده است", 503)
        rid = uuid.uuid4().hex[:10]
        caption = "👛 رسید شارژ کیف پول\nمبلغ: %s تومان\nآیدی عددی: %s\nیوزرنیم: @%s" % (f"{amount:,}", u["id"], u.get("username") or "-")
        markup = json.dumps({"inline_keyboard": [[{"text": "✅ تأیید", "callback_data": "w+" + rid},
                                                  {"text": "❌ رد", "callback_data": "w-" + rid}]]})
        if not sum(bool(S.tg_photo(o, img, caption, markup)) for o in S.OWNERS):
            raise Fail("ارسال به ربات ناموفق بود", 502)
        DB["topups"][rid] = {"user": u["id"], "amount": amount, "status": "pending", "time": time.time()}
        S.save()
        return S.state(u)

    def api_wallet_buy(b):
        u = S.auth(b)
        if b.get("plan"):
            p = next((p for p in S.plans() if p["id"] == b["plan"]), None)
            if not p:
                raise Fail("طرح پیدا نشد", 404)
            money, title = toman(p["price"]), "خرید اشتراک " + p["name"]
        else:
            n = number(b.get("stars"), 100, 1_000_000)
            money, title = n * DB["settings"]["star_price"] // 100, "خرید %d استارز" % n
        if money <= 0 or money > u.get("wallet", 0):
            raise Fail("موجودی کیف پول کافی نیست", 402)
        u["wallet"] -= money
        if b.get("plan"):
            u["pro_until"] = max(time.time(), u.get("pro_until", 0)) + p["days"] * DAY
        else:
            u["stars"] = u.get("stars", 0) + n
        log(u, -money, title)
        S.save()
        return S.state(u)

    def api_redeem(b):
        u = S.auth(b)
        hits = [t for t in u.get("tries", []) if t > time.time() - 3600]
        if len(hits) >= 10:
            raise Fail("تلاش زیاد؛ یک ساعت دیگر دوباره امتحان کنید", 429)
        u["tries"] = hits + [time.time()]
        c = DB["codes"].get(str(b.get("code", "")).strip().upper())
        if not c or len(c["used"]) >= c["max"]:
            S.save()
            raise Fail("کد نامعتبر یا منقضی شده است", 404)
        if u["id"] in c["used"]:
            raise Fail("این کد را قبلاً استفاده کرده‌اید", 409)
        c["used"].append(u["id"])
        if c["kind"] == "stars":
            u["stars"] = u.get("stars", 0) + c["value"]
            text = "%d استارز" % c["value"]
        else:
            u["pro_until"] = max(time.time(), u.get("pro_until", 0)) + c["value"] * DAY
            text = "%d روز اشتراک پرو" % c["value"]
        log(u, 0, "کد هدیه: " + text)
        S.save()
        return {"text": text, "state": S.state(u)}

    # ---------- editing my own story ----------
    def api_story_edit(b):
        u = S.auth(b)
        s = DB.setdefault("st6", {}).get(str(b.get("sid")))
        if not s or s["user"] != u["id"]:
            raise Fail("استوری پیدا نشد", 404)
        if b.get("audience") in ("all", "contacts", "close", "selected"):
            s["audience"] = b["audience"]
            s["allow"] = [x for x in (b.get("allow") or []) if isinstance(x, int)][:1000]
        if "caption" in b:
            s["caption"] = str(b["caption"])[:2000 if S.is_pro(u) else 200]
        if "off" in b:
            s["off"] = bool(b["off"])
            s["profile"] = not s["off"]
        if "album" in b:
            s["album"] = str(b["album"])[:40]
        if "cover" in b and len(str(b["cover"])) < 200_000:
            s["cover"] = str(b["cover"])
        S.save()
        return {"ok": True}

    feed0 = S.ROUTES["story_feed"]

    def api_story_feed(b):
        out = feed0(b)
        for s in out["items"]:
            full = DB["st6"].get(s["id"], {})
            s.update(album=full.get("album", ""), cover=full.get("cover", ""), off=full.get("off", False))
        if b.get("profile"):
            out["items"] = [s for s in out["items"] if not s["off"]]
        return out

    S.ROUTES.update(styles=api_styles, style=api_style, biz=api_biz, views=api_views, chan_stars=api_chan_stars,
                    topup=api_topup, wallet_buy=api_wallet_buy, redeem=api_redeem, story_edit=api_story_edit,
                    story_feed=api_story_feed)

    # ---------- Telegram admin: wallet receipts, owner channels, gift codes ----------
    def install_bot():
        S.MENU.extend([[("➕ افزودن کانال مالک", "nc"), ("🎁 ساخت کد هدیه", "code")], [("📃 کدهای هدیه", "codes")]])
        button0, command0, handle0 = S.button, S.command, S.handle

        def button(chat_id, data):
            if data[:2] in ("w+", "w-"):
                t = DB["topups"].get(data[2:])
                if not t or t["status"] != "pending":
                    return S.say(chat_id, "این رسید قبلاً بررسی شده است")
                t["status"] = "approved" if data[1] == "+" else "rejected"
                u = DB["users"][str(t["user"])]
                if data[1] == "+":
                    u["wallet"] = u.get("wallet", 0) + t["amount"]
                    log(u, t["amount"], "شارژ کیف پول")
                S.save()
                return S.say(chat_id, "✅ تأیید شد" if data[1] == "+" else "❌ رد شد")
            if data == "nc":
                S.WAIT[chat_id] = "nc_name"
                return S.say(chat_id, "اسم کانال را بفرستید (لغو: /start)")
            if data == "code":
                return S.say(chat_id, "نوع هدیه؟", [[("⭐ استارز", "code_stars"), ("💎 اشتراک", "code_days")]])
            if data in ("code_stars", "code_days"):
                S.WAIT[chat_id] = data
                what = "تعداد استارز" if data == "code_stars" else "تعداد روز اشتراک"
                return S.say(chat_id, "%s و تعداد کاربران را با فاصله بفرستید (مثلاً 30 10)" % what)
            if data == "codes":
                rows = ["%s — %d %s — %d/%d" % (k, c["value"], "استارز" if c["kind"] == "stars" else "روز", len(c["used"]), c["max"])
                        for k, c in DB["codes"].items() if len(c["used"]) < c["max"]]
                return S.say(chat_id, S.listing("کدهای فعال", rows[-50:]))
            return button0(chat_id, data)

        def command(chat_id, key, text):
            text = text.strip()
            if key == "nc_name":
                NEW[chat_id] = {"name": text[:50]}
                S.WAIT[chat_id] = "nc_photo"
                return "عکس پروفایل کانال را بفرستید (به صورت عکس، نه فایل). برای بدون عکس بنویسید: -"
            if key == "nc_photo":
                if text != "-":
                    S.WAIT[chat_id] = "nc_photo"
                    return "عکس بفرستید یا بنویسید -"
                S.WAIT[chat_id] = "nc_owner"
                return "آیدی عددی مالک کانال را بفرستید (در برنامه: تنظیمات ← آیدی عددی)"
            if key == "nc_owner":
                digits = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
                u = DB["users"].get(digits)
                if not u:
                    S.WAIT[chat_id] = "nc_owner"
                    return "کاربری با این آیدی عددی نیست؛ دوباره بفرستید"
                new = NEW.pop(chat_id, None)
                if not new:
                    return "دوباره از «افزودن کانال مالک» شروع کنید"
                cid, handle = str(uuid.uuid4()), "nova_" + secrets.token_hex(3)
                DB["rev"] += 1
                DB["chats"][cid] = {"id": cid, "kind": "channel", "owner": u["id"], "members": [u["id"]], "admins": [],
                                    "rights": {}, "perms": {}, "tags": {}, "banned": [], "msgs": {}, "joined": {str(u["id"]): DB["rev"]},
                                    "title": new["name"], "about": "", "photo": new.get("photo", ""), "handle": handle,
                                    "welcome": "", "paidReacts": True, "rev": DB["rev"]}
                DB["verified"][handle] = {"title": new["name"], "members": 1}
                S.save()
                return "✅ کانال «%s» ساخته شد.\nلینک: @%s\nمالک: %s" % (new["name"], handle, u["id"])
            if key in ("code_stars", "code_days"):
                p = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).split()
                if len(p) != 2 or not all(x.isdigit() and 0 < int(x) <= 1_000_000 for x in p):
                    return "دو عدد بفرستید؛ مثلاً 30 10"
                code = "NOVA-" + secrets.token_hex(4).upper()
                DB["codes"][code] = {"kind": key[5:], "value": int(p[0]), "max": int(p[1]), "used": []}
                S.save()
                return "🎁 کد هدیه:\n%s\nقابل استفاده برای %s کاربر، سپس منقضی می‌شود." % (code, p[1])
            return command0(chat_id, key, text)

        def fetch_photo(sizes):
            ok = [p for p in sizes if p.get("file_size", 0) <= 100_000] or sizes[:1]
            f = S.tg("getFile", {"file_id": ok[-1]["file_id"]})
            if not f:
                return ""
            with urllib.request.urlopen("https://api.telegram.org/file/bot%s/%s" % (S.TOKEN, f["file_path"]), timeout=60) as r:
                return "data:image/jpeg;base64," + base64.b64encode(r.read(120_000)).decode()

        def handle(update):
            msg = update.get("message") or {}
            sender = msg.get("from", {}).get("id")
            if sender in S.OWNERS and msg.get("photo") and S.WAIT.get(sender) == "nc_photo" and sender in NEW:
                try:
                    NEW[sender]["photo"] = fetch_photo(msg["photo"])
                except OSError:
                    return S.say(sender, "دریافت عکس ناموفق بود؛ دوباره بفرستید")
                S.WAIT[sender] = "nc_owner"
                return S.say(sender, "آیدی عددی مالک کانال را بفرستید (در برنامه: تنظیمات ← آیدی عددی)")
            return handle0(update)

        S.button, S.command, S.handle = button, command, handle

    S.install_v8_bot = install_bot
