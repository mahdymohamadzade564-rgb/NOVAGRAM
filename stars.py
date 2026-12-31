"""Stars: balance, the daily free Pro allowance, purchases, paid reactions and gifts."""
import base64, json, time, uuid

DAILY_FREE = 50
MIN_BUY, MAX_BUY = 100, 10_000_000
# id: (price in stars, limited supply or 0)
GIFTS = {"torch": (500, 1000), "squirrel": (700, 1000), "mafia": (1000, 1000), "heart": (15, 0), "bear": (25, 0), "cake": (50, 0), "rocket": (50, 0), "rose": (75, 0), "pumpkin": (100, 0),
         "trophy": (100, 0), "angel": (150, 0), "diamond": (200, 0), "inkcake": (250, 5000), "dome": (300, 3000),
         "crystal": (500, 1000), "hero": (750, 500), "crown": (1000, 250)}


def install(S):
    DB, Fail = S.DB, S.Fail
    DB.setdefault("gifts", [])
    DB.setdefault("gift_serial", {})
    DB["settings"].setdefault("star_price", 50000)  # toman per 100 stars

    def today():
        return int((time.time() + 12600) // 86400)  # days in Tehran time

    def free_left(u):
        if not S.is_pro(u):
            return 0
        f = u.get("free") or {}
        return DAILY_FREE - (f.get("used", 0) if f.get("day") == today() else 0)

    def spend(u, n):
        """takes n stars (free ones first); returns how many were bought stars, or None if not enough"""
        free = min(free_left(u), n)
        bought = n - free
        if bought > u.get("stars", 0):
            return None
        if free:
            u["free"] = {"day": today(), "used": DAILY_FREE - free_left(u) + free}
        u["stars"] = u.get("stars", 0) - bought
        return bought

    state0 = S.state

    def state(u):
        out = state0(u)
        out.update(stars=u.get("stars", 0) + free_left(u), bought=u.get("stars", 0), free=free_left(u),
                   starPrice=DB["settings"]["star_price"], giftCount=sum(g["to"] == u["id"] for g in DB["gifts"]),
                   gifted=DB["gift_serial"],
                   starReceipt=next((r["status"] for r in reversed(list(DB["receipts"].values()))
                                     if r["user"] == u["id"] and r.get("stars")), ""))
        return out
    S.state, S.spend = state, spend

    def number(value, low, high):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise Fail("عدد نامعتبر")
        if not low <= n <= high:
            raise Fail("عدد باید بین %d و %d باشد" % (low, high))
        return n

    def api_buy_stars(b):
        u = S.auth(b)
        count = number(b.get("count"), MIN_BUY, MAX_BUY)
        mine = [r for r in DB["receipts"].values() if r["user"] == u["id"] and r.get("stars")]
        if any(r["status"] == "pending" for r in mine):
            raise Fail("رسید قبلی شما هنوز در حال بررسی است", 409)
        if sum(r["time"] > time.time() - S.DAY for r in mine) >= 5:
            raise Fail("امروز بیش از حد رسید فرستاده‌اید", 429)
        try:
            img = base64.b64decode(str(b.get("image", "")).split(",")[-1], validate=True)
        except ValueError:
            raise Fail("فایل نامعتبر")
        if not img.startswith((b"\xff\xd8\xff", b"\x89PNG")) or len(img) > 5_000_000:
            raise Fail("فقط عکس JPG یا PNG تا ۵ مگابایت")
        if not S.TOKEN or not S.OWNERS:
            raise Fail("ربات هنوز تنظیم نشده است", 503)
        total = count * DB["settings"]["star_price"] // 100
        rid = uuid.uuid4().hex[:10]
        caption = "⭐ رسید خرید استارز\nتعداد: %d\nمبلغ: %s تومان\nآیدی عددی: %s\nیوزرنیم: @%s\nنام: %s" % (
            count, f"{total:,}", u["id"], u.get("username") or "-", u.get("name", ""))
        markup = json.dumps({"inline_keyboard": [[{"text": "✅ تأیید", "callback_data": "r+" + rid},
                                                  {"text": "❌ رد", "callback_data": "r-" + rid}]]})
        if not sum(bool(S.tg_photo(o, img, caption, markup)) for o in S.OWNERS):
            raise Fail("ارسال به ربات ناموفق بود", 502)
        DB["receipts"][rid] = {"user": u["id"], "status": "pending", "time": time.time(), "stars": count}
        S.save()
        return state(u)

    def api_star_react(b):
        u = S.auth(b)
        c = DB["chats"].get(str(b.get("cid")))
        m = c and c["msgs"].get(str(b.get("mid")))
        if not m or m.get("deleted") or u["id"] not in c["members"]:
            raise Fail("پیام پیدا نشد", 404)
        if c["kind"] != "channel" or not c.get("paidReacts"):
            raise Fail("واکنش پولی در این کانال فعال نیست", 403)
        count = number(b.get("count"), 1, 10000)
        bought = spend(u, count)
        if bought is None:
            raise Fail("استارز کافی ندارید", 402)
        c["stars"] = c.get("stars", 0) + bought   # only bought Stars can later be sold
        stars = m.setdefault("stars", {})
        stars[str(u["id"])] = stars.get(str(u["id"]), 0) + count
        DB["rev"] += 1
        m["rev"] = DB["rev"]
        S.save()
        return state(u)

    def person(uid):
        x = DB["users"].get(str(uid), {})
        return {"id": uid, "name": x.get("name", ""), "photo": x.get("photo", "")}

    def target(b, me):
        to = b.get("to")
        if to in (None, "", me["id"]):
            return me
        u = DB["users"].get(str(to)) if isinstance(to, int) else S.find_user(S.clean(to))
        if not u or str(u["id"]) in DB["bans"]:
            raise Fail("کاربر پیدا نشد", 404)
        return u

    def api_gift_buy(b):
        u = S.auth(b)
        kind = str(b.get("gift"))
        if kind not in GIFTS:
            raise Fail("هدیه پیدا نشد", 404)
        price, supply = GIFTS[kind]
        to = target(b, u)
        serial = DB["gift_serial"].get(kind, 0) + 1
        if supply and serial > supply:
            raise Fail("این هدیه تمام شده است", 410)
        bought = spend(u, price)
        if bought is None:
            raise Fail("استارز کافی ندارید", 402)
        DB["gift_serial"][kind] = serial
        DB["gifts"].append({"id": uuid.uuid4().hex[:12], "gift": kind, "to": to["id"], "from": u["id"], "anon": bool(b.get("anon")),
                            "note": str(b.get("note", ""))[:120], "time": int(time.time() * 1000),
                            "serial": serial if supply else 0, "price": price, "bought": bought, "pin": False})
        S.save()
        return state(u)

    def api_gifts(b):
        u = S.auth(b)
        to = target(b, u)
        out = []
        for g in DB["gifts"]:
            if g["to"] != to["id"]:
                continue
            item = {k: g[k] for k in ("id", "gift", "time", "serial", "price", "pin", "anon")}
            # the sender of an anonymous gift and the note are only shown to people allowed to see them
            if not g["anon"] or u["id"] == g["from"]:
                item["from"] = person(g["from"])
            if u["id"] in (to["id"], g["from"]):
                item["note"] = g["note"]
                item["sell"] = g["bought"] * 85 // 100 if u["id"] == to["id"] else 0
            out.append(item)
        out.sort(key=lambda g: (g["pin"], g["time"]), reverse=True)
        return {"gifts": out, "user": person(to["id"]), "mine": to["id"] == u["id"]}

    def api_gift_act(b):
        u = S.auth(b)
        g = next((g for g in DB["gifts"] if g["id"] == b.get("gid") and g["to"] == u["id"]), None)
        if not g:
            raise Fail("هدیه پیدا نشد", 404)
        if b.get("act") == "sell":
            u["stars"] = u.get("stars", 0) + g["bought"] * 85 // 100
            DB["gifts"].remove(g)
        else:
            if not g["pin"] and sum(x["pin"] for x in DB["gifts"] if x["to"] == u["id"]) >= 6:
                raise Fail("حداکثر ۶ هدیه سنجاق می‌شود")
            g["pin"] = not g["pin"]
        S.save()
        return state(u)

    S.ROUTES.update(buy_stars=api_buy_stars, star_react=api_star_react, gift_buy=api_gift_buy, gifts=api_gifts, gift_act=api_gift_act)
