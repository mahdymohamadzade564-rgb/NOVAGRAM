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

    # ---------- gifts added by the owner from the Telegram bot ----------
    import stars, supa
    gifts = DB.setdefault("custom_gifts", {})
    for gid, g in gifts.items():
        stars.GIFTS[gid] = (g["price"], g["supply"])
    folder = S.DB_FILE.parent / "blobs"
    state1 = S.state

    def state2(u):
        out = state1(u)
        out["customGifts"] = [{"id": i, "name": g["name"], "price": g["price"], "supply": g["supply"]} for i, g in gifts.items()]
        return out
    S.state = state2

    def api_gift_media(b):
        S.auth(b)
        kind = str(b.get("gift"))
        if kind in ("torch", "squirrel", "mafia"):     # the three animations that ship with the app
            raw = (S.ROOT / "frontend/assets/gifts" / (kind + ".webp")).read_bytes()
            return {"data": "data:image/webp;base64," + base64.b64encode(raw).decode()}
        g = gifts.get(kind)
        if not g:
            raise Fail("هدیه پیدا نشد", 404)
        raw = supa.get_blob(g["key"]) if supa.ON else base64.b64encode((folder / g["key"]).read_bytes()).decode()
        return {"data": "data:%s;base64,%s" % (g["type"], raw)}
    S.ROUTES["gift_media"] = api_gift_media

    def sniff(data):
        for head, kind in ((b"GIF8", "image/gif"), (b"\x89PNG", "image/png")):
            if data.startswith(head):
                return kind
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data[4:8] == b"ftyp":
            return "video/mp4"
        return "video/webm" if data.startswith(b"\x1aE\xdf\xa3") else ""

    def download(file_id):
        f = S.tg("getFile", {"file_id": file_id})
        if not f:
            return b""
        with urllib.request.urlopen("https://api.telegram.org/file/bot%s/%s" % (S.TOKEN, f["file_path"]), timeout=60) as r:
            return r.read(7_340_033)

    S.download_gift = download

    def gift_file(chat_id, msg):
        f = msg.get("animation") or msg.get("document") or msg.get("sticker")
        if not f or f.get("file_size", 0) > 7_340_032:
            return S.say(chat_id, "فایل GIF تا ۷ مگابایت بفرستید (لغو: /start)")
        try:
            data = S.download_gift(f["file_id"])
        except OSError:
            data = b""
        if not data or len(data) > 7_340_032 or not sniff(data):
            return S.say(chat_id, "دریافت فایل ناموفق بود یا فرمت آن پشتیبانی نمی‌شود؛ دوباره بفرستید")
        NEW[chat_id] = {"data": data, "type": sniff(data)}
        S.WAIT[chat_id] = "gf_name"
        return S.say(chat_id, "✅ فایل دریافت شد. اسم گیفت را بفرستید")

    def whole(text):
        t = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).strip()
        return int(t) if t.isdigit() and 0 < int(t) <= 1_000_000 else 0

    def publish(chat_id, supply):
        new = NEW.pop(chat_id, None)
        if not new or "price" not in new:
            return "دوباره از «افزودن گیفت» شروع کنید"
        gid, key = "c_" + secrets.token_hex(5), "gift-" + secrets.token_urlsafe(18)
        try:
            if supa.ON:
                supa.put("mitra_blobs", {"key": key, "data": base64.b64encode(new["data"]).decode()})
            else:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / key).write_bytes(new["data"])
        except OSError:
            return "ذخیرهٔ فایل ناموفق بود؛ دوباره تلاش کنید"
        gifts[gid] = {"name": new["name"], "price": new["price"], "supply": supply, "type": new["type"], "key": key}
        stars.GIFTS[gid] = (new["price"], supply)
        S.save()
        return "🎉 گیفت «%s» به برنامه اضافه شد.\nقیمت: %d استارز\nتعداد: %s" % (new["name"], new["price"], supply or "نامحدود")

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
    def official():
        return [c for c in DB["chats"].values() if c.get("official")]

    def free_handle(h):
        return bool(re.fullmatch(r"[a-z0-9_]{4,32}", h)) and not re.fullmatch(r"s\d+", h) and not S.find_user(h) \
            and h != DB["channel"]["username"] and not any(c["handle"] == h for c in DB["chats"].values())

    def changed(c):
        DB["rev"] += 1
        c["rev"] = DB["rev"]
        S.save()
        return "✅ انجام شد: %s (@%s)" % (c["title"], c["handle"])

    def enroll(c, uid):
        if uid not in c["members"] and uid not in c["banned"]:
            DB["rev"] += 1
            c["members"].append(uid)
            c["joined"][str(uid)] = c["rev"] = DB["rev"]

    def create_channel(chat_id):
        new = NEW.pop(chat_id, None)
        if not new or "handle" not in new or not free_handle(new["handle"]):
            return "دوباره از «افزودن کانال مالک» شروع کنید"
        cid, owner = str(uuid.uuid4()), new["owner"]
        DB["rev"] += 1
        c = DB["chats"][cid] = {"id": cid, "kind": "channel", "official": True, "owner": owner, "members": [owner], "admins": [],
                                "rights": {}, "perms": {}, "tags": {}, "banned": [], "msgs": {}, "joined": {str(owner): DB["rev"]},
                                "title": new["name"], "about": "", "photo": new.get("photo", ""), "handle": new["handle"],
                                "welcome": "", "paidReacts": True, "rev": DB["rev"]}
        for u in list(DB["users"].values()):
            if str(u["id"]) not in DB["bans"]:
                enroll(c, u["id"])
        DB["verified"][new["handle"]] = {"title": new["name"], "members": len(c["members"])}
        S.save()
        return "✅ کانال «%s» ساخته شد.\nآیدی: @%s\nمالک: %s\nاعضا: %d (هر حساب جدید هم خودکار عضو می‌شود)" % (new["name"], new["handle"], owner, len(c["members"]))

    register0 = S.ROUTES.get("register")

    def api_register(b):
        out = register0(b)
        for c in official():
            enroll(c, out["id"])
        S.save()
        return out

    if register0:
        S.ROUTES["register"] = api_register

    def install_bot():
        S.MENU.extend([[("➕ افزودن کانال مالک", "nc"), ("🎁 ساخت کد هدیه", "code")], [("📃 کدهای هدیه", "codes")], [("🎁 افزودن گیفت", "gf")]])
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
            if data == "gf":
                NEW.pop(chat_id, None)
                S.WAIT[chat_id] = "gf_file"
                return S.say(chat_id, "فایل GIF گیفت را بفرستید (تا ۷ مگابایت؛ لغو: /start)")
            if data in ("gf_limited", "gf_unlimited"):
                if "price" not in NEW.get(chat_id, {}):
                    return S.say(chat_id, "دوباره از «افزودن گیفت» شروع کنید")
                if data == "gf_unlimited":
                    return S.say(chat_id, publish(chat_id, 0))
                S.WAIT[chat_id] = "gf_count"
                return S.say(chat_id, "تعداد محدود گیفت چند عدد باشد؟")
            if data == "nc":
                return S.say(chat_id, "کانال مالک:", [[("➕ ساخت کانال", "nc_new")], [("🔗 تغییر آیدی کانال", "nc_id"), ("✏️ تغییر اسم کانال", "nc_ren")]])
            if data == "nc_new":
                NEW.pop(chat_id, None)
                S.WAIT[chat_id] = "nc_owner"
                return S.say(chat_id, "۱) آیدی عددی (یا نام کاربری) مالک کانال را بفرستید (لغو: /start)")
            if data in ("nc_id", "nc_ren"):
                rows = [[("%s (@%s)" % (c["title"], c["handle"]), ("ci:" if data == "nc_id" else "cn:") + c["id"])] for c in official()[:30]]
                old = DB["channel"]          # a channel made earlier with the removed «کانال مالک» button
                if old["username"]:
                    rows.append([("%s (@%s)" % (old["name"], old["username"]), "chid" if data == "nc_id" else "chname")])
                if not rows:
                    return S.say(chat_id, "هنوز کانالی نساخته‌اید")
                return S.say(chat_id, "کدام کانال؟", rows)
            if data[:3] in ("ci:", "cn:"):
                if data[3:] not in DB["chats"]:
                    return S.say(chat_id, "کانال پیدا نشد")
                NEW[chat_id] = {"cid": data[3:]}
                S.WAIT[chat_id] = "nc_setid" if data[:3] == "ci:" else "nc_setname"
                return S.say(chat_id, "آیدی جدید کانال را بفرستید (انگلیسی)" if data[:3] == "ci:" else "اسم جدید کانال را بفرستید")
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
            if key == "gf_file":
                S.WAIT[chat_id] = "gf_file"
                return "فایل GIF را بفرستید (لغو: /start)"
            if key == "gf_name":
                if chat_id not in NEW:
                    return "دوباره از «افزودن گیفت» شروع کنید"
                NEW[chat_id]["name"] = text[:30]
                S.WAIT[chat_id] = "gf_price"
                return "قیمت گیفت چند استارز باشد؟"
            if key == "gf_price":
                if chat_id not in NEW or not whole(text):
                    S.WAIT[chat_id] = "gf_price"
                    return "یک عدد بین ۱ تا ۱۰۰۰۰۰۰ بفرستید"
                NEW[chat_id]["price"] = whole(text)
                S.say(chat_id, "گیفت محدود باشد یا نامحدود؟", [[("🔢 محدود", "gf_limited"), ("♾ نامحدود", "gf_unlimited")]])
                return "یکی از دو دکمه را بزنید"
            if key == "gf_count":
                if not whole(text):
                    S.WAIT[chat_id] = "gf_count"
                    return "یک عدد بفرستید"
                return publish(chat_id, whole(text))
            if key == "nc_owner":
                digits = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
                u = DB["users"].get(digits) or S.find_user(text.lstrip("@").lower())
                if not u:
                    S.WAIT[chat_id] = "nc_owner"
                    return "کاربری با این آیدی نیست؛ دوباره بفرستید (در برنامه: تنظیمات ← آیدی عددی)"
                NEW[chat_id] = {"owner": u["id"]}
                S.WAIT[chat_id] = "nc_name"
                return "۲) اسم کانال را بفرستید"
            if key == "nc_name":
                if "owner" not in NEW.get(chat_id, {}):
                    return "دوباره از «افزودن کانال مالک» شروع کنید"
                NEW[chat_id]["name"] = text[:80]
                S.WAIT[chat_id] = "nc_handle"
                return "۳) آیدی کانال را بفرستید (۴ تا ۳۲ حرف انگلیسی، عدد یا _)"
            if key in ("nc_handle", "nc_setid"):
                handle = text.lstrip("@").lower()
                if chat_id not in NEW:
                    return "دوباره از «افزودن کانال مالک» شروع کنید"
                if not free_handle(handle):
                    S.WAIT[chat_id] = key
                    return "این آیدی نامعتبر یا گرفته‌شده است؛ آیدی دیگری بفرستید"
                if key == "nc_handle":
                    NEW[chat_id]["handle"] = handle
                    S.WAIT[chat_id] = "nc_photo"
                    return "۴) عکس پروفایل کانال را بفرستید (برای بدون عکس بنویسید: -)"
                c = DB["chats"].get(NEW.pop(chat_id)["cid"])
                if not c:
                    return "کانال پیدا نشد"
                DB["verified"].pop(c["handle"], None)
                DB["verified"][handle] = {"title": c["title"], "members": len(c["members"])}
                c["handle"] = handle
                return changed(c)
            if key == "nc_setname":
                c = DB["chats"].get(NEW.pop(chat_id, {}).get("cid"))
                if not c:
                    return "کانال پیدا نشد"
                c["title"] = text[:80]
                DB["verified"][c["handle"]] = {"title": c["title"], "members": len(c["members"])}
                return changed(c)
            if key == "nc_photo":
                if text != "-":
                    S.WAIT[chat_id] = "nc_photo"
                    return "عکس بفرستید یا بنویسید -"
                return create_channel(chat_id)
            if key == "post" and official():
                for c in official():
                    DB["rev"] += 1
                    mid = secrets.token_hex(8)
                    c["msgs"][mid] = {"id": mid, "from": c["owner"], "time": int(time.time() * 1000), "text": text[:4000], "rev": DB["rev"]}
                if DB["channel"]["username"]:
                    DB["channel"]["posts"] = DB["channel"]["posts"][-99:] + [{"id": "post-" + secrets.token_hex(8), "text": text[:4000], "time": int(time.time() * 1000)}]
                S.save()
                return "✅ پست در کانال منتشر شد"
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
            if sender in S.OWNERS and S.WAIT.get(sender) == "gf_file" and not msg.get("text"):
                with S.LOCK:
                    return gift_file(sender, msg)
            if sender in S.OWNERS and msg.get("photo") and S.WAIT.get(sender) == "nc_photo" and sender in NEW:
                try:
                    NEW[sender]["photo"] = fetch_photo(msg["photo"])
                except OSError:
                    return S.say(sender, "دریافت عکس ناموفق بود؛ دوباره بفرستید")
                with S.LOCK:
                    S.WAIT.pop(sender, None)
                    return S.say(sender, create_channel(sender), S.MENU)
            return handle0(update)

        S.button, S.command, S.handle = button, command, handle

    S.install_v8_bot = install_bot
