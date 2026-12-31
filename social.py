"""Finding people and chats from any phone: search, phone numbers, profiles, invite links, block, report."""
import re, time


def digits(value):
    text = str(value or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    return re.sub(r"\D", "", text)[-10:]


def install(S):
    DB, Fail = S.DB, S.Fail

    def card(u):
        pro = S.is_pro(u)
        return {"id": u["id"], "name": u.get("name") or u.get("username") or "", "username": u.get("username", ""),
                "photo": u.get("photo", ""), "pro": pro, "bio": u.get("bio", ""), "birth": u.get("birth", ""),
                "seen": u.get("seen", 0)}

    def chat_card(c):
        return {"id": c["id"], "title": c["title"], "handle": c.get("handle", ""), "kind": c["kind"],
                "photo": c.get("photo", ""), "count": len(c["members"])}

    def alive(u):
        return u.get("username") and str(u["id"]) not in DB["bans"]

    def limit(u, key, per_hour):
        hits = [t for t in u.get(key, []) if t > time.time() - 3600]
        if len(hits) >= per_hour:
            raise Fail("تعداد درخواست‌ها زیاد است؛ کمی بعد دوباره امتحان کنید", 429)
        u[key] = hits + [time.time()]

    def api_search(b):
        me = S.auth(b)
        q = S.clean(b.get("q"))[:32]
        if not q:
            return {"users": [], "chats": []}

        def rank(name, handle):
            name, handle = (name or "").lower(), (handle or "").lower()
            return 0 if q == handle else 1 if handle.startswith(q) or name.startswith(q) else 2 if q in handle or q in name else 9

        users = sorted((rank(u.get("name"), u["username"]), u["username"], u) for u in DB["users"].values()
                       if alive(u) and u is not me)
        # only public chats (with a link name) can be found
        chats = sorted((rank(c["title"], c["handle"]), c["id"], c) for c in DB["chats"].values()
                       if c.get("handle") and c["kind"] != "dm")
        return {"users": [card(u) for r, _, u in users if r < 9][:30], "chats": [chat_card(c) for r, _, c in chats if r < 9][:30]}

    def api_profile(b):
        u = S.auth(b)
        if "phone" in b:
            phone = digits(b["phone"])
            if phone and len(phone) != 10:
                raise Fail("شماره تلفن معتبر نیست")
            if phone and any(x.get("phone") == phone and x is not u and alive(x) for x in DB["users"].values()):
                raise Fail("این شماره روی حساب دیگری ثبت شده است", 409)
            u["phone"] = phone
        for k, n in (("bio", 140), ("birth", 10)):
            if k in b:
                u[k] = str(b[k] or "")[:n]
        S.save()
        return {"ok": True}

    def api_phone(b):
        me = S.auth(b)
        limit(me, "phone_hits", 30)  # stops someone walking through every number
        phone = digits(b.get("phone"))
        u = next((u for u in DB["users"].values() if len(phone) == 10 and u.get("phone") == phone and alive(u)), None)
        S.save()
        if not u:
            raise Fail("کاربری با این شماره پیدا نشد", 404)
        return {"user": card(u)}

    def api_user(b):
        S.auth(b)
        u = DB["users"].get(str(b.get("uid")))
        if not u:
            u = S.find_user(S.clean(b.get("name")))
        if not u or not alive(u):
            raise Fail("کاربر پیدا نشد", 404)
        return {"user": card(u)}

    def api_link(b):
        """@name, novagram.app/name or an invite link: returns the user, or joins the chat"""
        me = S.auth(b)
        token, name = str(b.get("invite", "")), S.clean(b.get("name"))
        c = None
        if token:
            c = next((c for c in DB["chats"].values() if token in c.get("links", [])), None)
        elif name:
            u = next((u for u in DB["users"].values() if u.get("username") == name and alive(u)), None)
            if u:
                return {"user": card(u)}
            c = next((c for c in DB["chats"].values() if c.get("handle") == name and c["kind"] != "dm"), None)
        if not c:
            raise Fail("این لینک معتبر نیست", 404)
        if me["id"] in c["banned"]:
            raise Fail("اجازهٔ ورود ندارید", 403)
        if me["id"] not in c["members"]:
            c["members"].append(me["id"])
            DB["rev"] += 1
            c["joined"][str(me["id"])] = c["rev"] = DB["rev"]
            S.save()
        return {"chat": chat_card(c)}

    def api_block(b):
        me = S.auth(b)
        other = b.get("uid")
        if str(other) not in DB["users"]:
            raise Fail("کاربر پیدا نشد", 404)
        blocked = [x for x in me.get("blocked", []) if x != other]
        me["blocked"] = blocked + [other] if b.get("on") else blocked
        S.save()
        return {"ok": True}

    def api_report(b):
        me = S.auth(b)
        limit(me, "report_hits", 5)
        other = DB["users"].get(str(b.get("uid")))
        if not other:
            raise Fail("کاربر پیدا نشد", 404)
        DB.setdefault("reports", []).append({"from": me["id"], "about": other["id"], "time": int(time.time())})
        del DB["reports"][:-500]
        for owner in S.OWNERS:
            S.say(owner, "گزارش کاربر @%s (%s) از @%s" % (other.get("username"), other["id"], me.get("username")))
        S.save()
        return {"ok": True}

    S.ROUTES.update(search=api_search, profile=api_profile, phone=api_phone, user=api_user, link=api_link,
                    block=api_block, report=api_report)
