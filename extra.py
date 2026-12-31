"""Two-sided auto delete and sharing lock, secret chats, call signalling, live, stories."""
import os, re, secrets, time

DAY = 86400


def install(S):
    DB, Fail = S.DB, S.Fail
    CALLS, LIVE = {}, {}   # short-lived, never saved

    def user(uid):
        u = DB["users"].get(str(uid))
        if not u or not u.get("username") or str(uid) in DB["bans"]:
            raise Fail("کاربر پیدا نشد", 404)
        return u

    def card(u):
        return {"id": u["id"], "name": u.get("name") or u.get("username"), "username": u.get("username", ""),
                "photo": u.get("photo", ""), "pro": S.is_pro(u)}

    def blocked(a, b):
        return a["id"] in b.get("blocked", []) or b["id"] in a.get("blocked", [])

    def bump():
        DB["rev"] += 1
        return DB["rev"]

    # ---------- chat options, the same for both sides ----------
    def chat_of(me, b):
        c = DB["chats"].get(str(b.get("cid", "")))
        if not c and b.get("uid"):
            other = user(b["uid"])
            if other["id"] == me["id"] or blocked(me, other):
                raise Fail("اجازهٔ این کار را ندارید", 403)
            cid = "d%d_%d" % tuple(sorted((me["id"], other["id"])))
            c = DB["chats"].get(cid)
            if not c:
                c = DB["chats"][cid] = {"id": cid, "kind": "dm", "owner": 0, "members": [me["id"], other["id"]], "admins": [],
                                        "rights": {}, "perms": {}, "tags": {}, "banned": [], "msgs": {}, "joined": {},
                                        "title": "", "about": "", "photo": "", "handle": "", "welcome": "",
                                        "paidReacts": False, "rev": bump()}
                for x in c["members"]:
                    c["joined"][str(x)] = c["rev"]
        if not c or me["id"] not in c["members"]:
            raise Fail("گفتگو پیدا نشد", 404)
        if c["kind"] != "dm" and me["id"] != c["owner"] and me["id"] not in c["admins"]:
            raise Fail("فقط مدیر می‌تواند این را تغییر دهد", 403)
        return c

    def api_chat_opt(b):
        me = S.auth(b)
        c = chat_of(me, b)
        if "ttl" in b:
            ttl = int(b["ttl"])
            if ttl not in (0, 60, DAY, 7 * DAY, 30 * DAY):
                raise Fail("زمان نامعتبر")
            c["ttl"], c["ttl_from"] = ttl, int(time.time() * 1000) - 2000
        if "noshare" in b:
            on = [x for x in c.get("noshare", []) if x != me["id"]]
            c["noshare"] = on + [me["id"]] if b["noshare"] else on
        c["rev"] = bump()
        S.save()
        return {"cid": c["id"], "ttl": c.get("ttl", 0), "noshare": c.get("noshare", [])}

    def purge():
        now, changed = time.time() * 1000, False
        for c in DB["chats"].values():
            ttl = c.get("ttl")
            if not ttl:
                continue
            for mid, m in list(c["msgs"].items()):
                if not m.get("deleted") and c["ttl_from"] <= m["time"] < now - ttl * 1000:
                    c["msgs"][mid] = {"id": mid, "from": m["from"], "time": m["time"], "deleted": True, "rev": bump()}
                    changed = True
        for s in DB.setdefault("secrets", {}).values():
            if s.get("ttl"):
                keep = [m for m in s["msgs"] if m["time"] >= now - s["ttl"] * 1000]
                changed |= len(keep) != len(s["msgs"])
                s["msgs"] = keep
        if changed:
            S.save()

    # ---------- secret chats: the server only ever holds ciphertext ----------
    def session(me, b):
        s = DB.setdefault("secrets", {}).get(str(b.get("sid")))
        if not s or me["id"] not in (s["a"], s["b"]):
            raise Fail("گفتگوی محرمانه پیدا نشد", 404)
        return s

    def public_key(b):
        k = str(b.get("pub", ""))
        if not re.fullmatch(r"[A-Za-z0-9+/=]{80,200}", k):
            raise Fail("کلید نامعتبر")
        return k

    def api_secret_start(b):
        me = S.auth(b)
        other = user(b.get("uid"))
        if other["id"] == me["id"] or blocked(me, other):
            raise Fail("اجازهٔ این کار را ندارید", 403)
        sid = secrets.token_urlsafe(12)
        DB.setdefault("secrets", {})[sid] = {"id": sid, "a": me["id"], "b": other["id"], "pubA": public_key(b),
                                             "pubB": "", "msgs": [], "ttl": 0, "time": int(time.time() * 1000)}
        S.save()
        return {"sid": sid}

    def api_secret_list(b):
        me = S.auth(b)
        purge()
        out = []
        for s in DB.setdefault("secrets", {}).values():
            if me["id"] in (s["a"], s["b"]):
                peer = DB["users"].get(str(s["b"] if me["id"] == s["a"] else s["a"]))
                full = s["id"] == b.get("open")
                out.append({"sid": s["id"], "mine": me["id"] == s["a"], "pubA": s["pubA"], "pubB": s["pubB"], "ttl": s["ttl"],
                            "peer": card(peer), "count": len(s["msgs"]), "msgs": s["msgs"] if full else []})
        return {"list": out, "me": me["id"]}

    def api_secret_accept(b):
        me = S.auth(b)
        s = session(me, b)
        if me["id"] != s["b"] or s["pubB"]:
            raise Fail("قبلاً پذیرفته شده است", 409)
        s["pubB"] = public_key(b)
        S.save()
        return {"ok": True}

    def api_secret_send(b):
        me = S.auth(b)
        s = session(me, b)
        iv, ct = str(b.get("iv", "")), str(b.get("ct", ""))
        if not s["pubB"]:
            raise Fail("طرف مقابل هنوز گفتگو را باز نکرده است")
        if not iv or not ct or len(iv) > 40 or len(ct) > 6_000_000:
            raise Fail("پیام نامعتبر")
        s["msgs"] = s["msgs"][-299:] + [{"id": secrets.token_hex(8), "from": me["id"], "iv": iv, "ct": ct, "time": int(time.time() * 1000)}]
        S.save()
        return {"ok": True}

    def api_secret_opt(b):
        me = S.auth(b)
        s = session(me, b)
        if b.get("delete"):
            del DB["secrets"][s["id"]]
        elif b.get("ttl") in (0, 60, DAY, 7 * DAY):
            s["ttl"] = b["ttl"]
        S.save()
        return {"ok": True}

    # ---------- calls and live (WebRTC signalling only; media goes phone to phone) ----------
    def ice():
        servers = [{"urls": ["stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478"]}]
        if os.getenv("MITRA_TURN_URL"):
            servers.append({"urls": os.getenv("MITRA_TURN_URL").split(","), "username": os.getenv("MITRA_TURN_USER", ""),
                            "credential": os.getenv("MITRA_TURN_PASS", "")})
        return servers

    def sweep():
        now = time.time()
        for k, c in list(CALLS.items()):
            if now - max(c["seen"].values()) > 20 or (not c["answered"] and now - c["time"] > 45) or now - min(c["seen"].values()) > 60 and c["answered"]:
                del CALLS[k]
        for k, t in list(LIVE.items()):
            if now - t > 15:
                del LIVE[k]

    def api_call_start(b):
        me = S.auth(b)
        other = user(b.get("uid"))
        sweep()
        live = bool(b.get("live"))
        if other["id"] == me["id"] or blocked(me, other):
            raise Fail("اجازهٔ تماس ندارید", 403)
        if live and other["id"] not in LIVE:
            raise Fail("پخش زنده تمام شده است", 404)
        cid = secrets.token_urlsafe(10)
        CALLS[cid] = {"a": me["id"], "b": other["id"], "video": bool(b.get("video")), "live": live, "time": time.time(),
                      "answered": False, "q": {me["id"]: [], other["id"]: []}, "seen": {me["id"]: time.time()}}
        return {"call": cid, "ice": ice()}

    def api_call_send(b):
        me = S.auth(b)
        c = CALLS.get(str(b.get("call")))
        if not c or me["id"] not in (c["a"], c["b"]):
            raise Fail("تماس تمام شده است", 410)
        other = c["b"] if me["id"] == c["a"] else c["a"]
        data = b.get("data")
        if len(str(data)) > 60_000 or len(c["q"][other]) > 300:
            raise Fail("too large", 413)
        if me["id"] == c["b"] and isinstance(data, dict) and data.get("type") == "answer":
            c["answered"] = True
        c["q"][other].append(data)
        return {"ok": True}

    def api_call_poll(b):
        me = S.auth(b)
        sweep()
        if b.get("live"):
            LIVE[me["id"]] = time.time()
        out = {"ice": ice(), "ring": None, "events": [], "alive": False}
        for k, c in CALLS.items():
            if me["id"] not in (c["a"], c["b"]):
                continue
            if k == b.get("call"):
                c["seen"][me["id"]] = time.time()
                out["alive"] = True
                out["events"], c["q"][me["id"]] = c["q"][me["id"]], []
            elif c["b"] == me["id"] and not c["answered"] and me["id"] not in c["seen"] and not out["ring"]:
                out["ring"] = {"call": k, "video": c["video"], "live": c["live"], "from": card(DB["users"][str(c["a"])])}
        return out

    def api_call_end(b):
        me = S.auth(b)
        c = CALLS.get(str(b.get("call")))
        if c and me["id"] in (c["a"], c["b"]):
            del CALLS[str(b.get("call"))]
        if b.get("live"):
            LIVE.pop(me["id"], None)
        return {"ok": True}

    # ---------- stories ----------
    def peers(uid):
        return {x for c in DB["chats"].values() if uid in c["members"] and c["kind"] != "channel" for x in c["members"]}

    def may_see(s, me):
        if s["user"] == me["id"]:
            return True
        author = DB["users"].get(str(s["user"]))
        if not author or blocked(me, author) or me["id"] in s["exclude"]:
            return False
        return s["audience"] == "all" or me["id"] in s["allow"]

    def view(s, me):
        out = {k: s[k] for k in ("id", "user", "key", "type", "caption", "edits", "audience", "shot", "time")}
        out["liked"] = me["id"] in s["likes"]
        out["seen"] = str(me["id"]) in s["views"]
        if s["user"] == me["id"]:
            out["views"] = len(s["views"])
            out["likes"] = len(s["likes"])
        return out

    def api_story_post(b):
        me = S.auth(b)
        meta = DB["blobs"].get(str(b.get("key")))
        if not meta or meta["user"] != me["id"]:
            raise Fail("فایل استوری پیدا نشد")
        edits, audience = str(b.get("edits", "{}")), b.get("audience")
        if len(edits) > 1_500_000 or audience not in ("all", "contacts", "close", "selected"):
            raise Fail("استوری نامعتبر")
        ids = lambda v: [x for x in (v or []) if isinstance(x, int)][:1000]
        sid = secrets.token_urlsafe(10)
        DB.setdefault("st6", {})[sid] = {"id": sid, "user": me["id"], "key": b["key"], "type": meta["type"], "edits": edits,
                                         "caption": str(b.get("caption", ""))[:2000 if S.is_pro(me) else 200], "audience": audience,
                                         "allow": ids(b.get("allow")), "exclude": ids(b.get("exclude")), "shot": bool(b.get("shot", True)),
                                         "profile": bool(b.get("profile")), "time": int(time.time() * 1000), "views": {}, "likes": []}
        S.save()
        return {"id": sid}

    def api_story_feed(b):
        me = S.auth(b)
        sweep()
        now, known, profile = time.time() * 1000, peers(me["id"]), b.get("profile")
        items = []
        for s in DB.setdefault("st6", {}).values():
            if not may_see(s, me):
                continue
            if profile:
                if s["user"] != profile or not (s["profile"] or now - s["time"] < DAY * 1000):
                    continue
            elif now - s["time"] > DAY * 1000 or (s["user"] != me["id"] and s["audience"] == "all" and s["user"] not in known):
                continue
            items.append(view(s, me))
        items.sort(key=lambda s: s["time"])
        live = [card(DB["users"][str(k)]) for k in LIVE if k != me["id"] and k in known and not blocked(me, DB["users"][str(k)])]
        return {"items": items, "users": [card(DB["users"][str(i)]) for i in {s["user"] for s in items}], "live": live, "me": me["id"]}

    def api_story_act(b):
        me = S.auth(b)
        s = DB.setdefault("st6", {}).get(str(b.get("sid")))
        if not s or not may_see(s, me):
            raise Fail("استوری پیدا نشد", 404)
        act = b.get("act")
        if act == "view" and s["user"] != me["id"]:
            s["views"][str(me["id"])] = int(time.time())
        elif act == "like":
            s["likes"] = [x for x in s["likes"] if x != me["id"]] + ([me["id"]] if b.get("on") else [])
        elif act == "delete" and s["user"] == me["id"]:
            del DB["st6"][s["id"]]
        elif act == "report":
            for owner in S.OWNERS:
                S.say(owner, "گزارش استوری %s از کاربر %s توسط @%s" % (s["id"], s["user"], me.get("username")))
        S.save()
        return {"ok": True}

    S.ROUTES.update(chat_opt=api_chat_opt, secret_start=api_secret_start, secret_list=api_secret_list, secret_accept=api_secret_accept,
                    secret_send=api_secret_send, secret_opt=api_secret_opt, call_start=api_call_start, call_send=api_call_send,
                    call_poll=api_call_poll, call_end=api_call_end, story_post=api_story_post, story_feed=api_story_feed,
                    story_act=api_story_act)
    old_sync = S.ROUTES["sync"]

    def sync(b):
        S.auth(b)
        purge()
        return old_sync(b)
    S.ROUTES["sync"] = sync
