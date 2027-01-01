"""Shared chats: what lets two phones talk.  Every rule is checked here, not only in the browser."""
import base64, re, secrets, time
import supa
from pathlib import Path

MEDIA = ("photo", "video", "sticker", "gif", "music", "file", "voice", "link", "poll")
MAX_BLOB = 30_000_000


def install(S):
    """S is the running server module (DB, save, auth, Fail ...)"""
    DB, Fail = S.DB, S.Fail
    DB.setdefault("chats", {})
    DB.setdefault("rev", 0)
    DB.setdefault("blobs", {})
    DB.setdefault("stories", {})
    blob_dir = S.DB_FILE.parent / "blobs"

    def bump():
        DB["rev"] += 1
        return DB["rev"]

    def card(uid):
        u = DB["users"].get(str(uid), {})
        return {"id": uid, "name": u.get("name") or "حذف‌شده", "username": u.get("username", ""),
                "photo": u.get("photo", ""), "pro": bool(u) and S.is_pro(u),
                "bio": u.get("bio", ""), "birth": u.get("birth", ""), "seen": u.get("seen", 0),
                "biz": {k: v for k, v in u.get("biz", {}).items() if k in ("hours", "address")} if u and S.is_pro(u) else {},
                "price": u.get("price", 0) if u and S.is_pro(u) else 0}

    def rights(c, uid):
        if c["owner"] == uid:
            return None, True
        if uid not in c["admins"]:
            return {}, False
        r = c["rights"].get(str(uid))
        return (r if r is not None else {k: True for k in ("info", "post", "edit", "delete", "ban", "invite", "pin", "tags", "welcome")}), False

    def can(c, uid, key):
        r, owner = rights(c, uid)
        return owner or bool(r.get(key))

    def member_ok(c, uid, key):
        p = c["perms"].get(str(uid))
        if not p or (p.get("until") and p["until"] / 1000 < time.time()):
            return True
        return p.get(key) is not False

    def kind_of(m):
        if m.get("st") or m.get("sm"):
            return "sticker"
        if m.get("check"):
            return "poll"
        f = m.get("file")
        if f:
            t = f.get("type", "")
            if t == "image/gif":
                return "gif"
            for prefix, k in (("image/", "photo"), ("video/", "video")):
                if t.startswith(prefix):
                    return k
            if f.get("name") == "پیام صوتی":
                return "voice"
            return "music" if t.startswith("audio/") else "file"
        if m.get("imageKey"):
            return "photo"
        return "link" if re.search(r"https?://|www\.", m.get("text", "")) else "text"

    def small(value, limit):
        return value[:limit] if isinstance(value, str) else ""

    def clean_msg(m, uid):
        out = {"id": small(m.get("id"), 64), "from": uid, "time": int(time.time() * 1000), "text": small(m.get("text"), 4000)}
        for k in ("reply", "st", "sm", "fx"):
            if isinstance(m.get(k), str):
                out[k] = m[k][:200]
        if isinstance(m.get("check"), list):
            out["check"] = [{"t": small(x.get("t"), 200), "done": bool(x.get("done"))} for x in m["check"][:30]]
        for k in ("file", "imageKey"):
            v = m.get(k)
            key = v.get("key") if isinstance(v, dict) else v
            if key and DB["blobs"].get(key, {}).get("user") == uid:
                if k == "file":
                    out[k] = {"key": key, "name": small(v.get("name"), 120), "type": small(v.get("type"), 80), "size": DB["blobs"][key]["size"]}
                else:
                    out[k] = key
        return out

    def add_message(c, m):
        m["rev"] = bump()
        c["msgs"][m["id"]] = m

    def joined(c, uid):
        c["joined"][str(uid)] = bump()
        if c.get("welcome") and c["kind"] != "dm" and uid != c["owner"]:
            add_message(c, {"id": secrets.token_hex(8), "from": c["owner"], "time": int(time.time() * 1000),
                            "text": "%s، %s" % (card(uid)["name"], c["welcome"])})

    def new_chat(u, cid, op):
        meta, uid = op.get("meta") or {}, u["id"]
        kind = meta.get("kind") if meta.get("kind") in ("group", "channel") else "dm"
        others = [x for x in meta.get("members", []) if x != uid and str(x) in DB["users"]]
        if kind == "dm":
            if len(others) != 1:
                return None
            cid = "d%d_%d" % tuple(sorted((uid, others[0])))
            if cid in DB["chats"]:
                return DB["chats"][cid]
        elif not re.fullmatch(r"[A-Za-z0-9-]{8,64}", cid) or sum(c["owner"] == uid for c in DB["chats"].values()) >= 100:
            return None
        c = {"id": cid, "kind": kind, "owner": uid if kind != "dm" else 0, "members": [uid] + others[:200], "admins": [],
             "rights": {}, "perms": {}, "tags": {}, "banned": [], "msgs": {}, "joined": {}, "title": "", "about": "",
             "photo": "", "handle": "", "welcome": "", "paidReacts": False, "rev": bump()}
        DB["chats"][cid] = c
        for x in c["members"]:
            c["joined"][str(x)] = c["rev"]
        return c

    def set_meta(c, uid, meta):
        """returns False if anything was refused"""
        ok = True
        for k, limit, right in (("title", 80, "info"), ("about", 500, "info"), ("photo", 150000, "info"), ("handle", 32, "info"), ("welcome", 500, "welcome")):
            if k in meta and meta[k] != c[k]:
                value = small(meta[k], limit)
                taken = k == "handle" and value and (not re.fullmatch(r"[a-z0-9_]{4,32}", value) or S.find_user(value)
                                                     or value == DB["channel"]["username"]
                                                     or any(x["handle"] == value and x is not c for x in DB["chats"].values()))
                if can(c, uid, right) and not taken:
                    c[k] = value
                else:
                    ok = False
        if "paidReacts" in meta and bool(meta["paidReacts"]) != c.get("paidReacts", False):
            if can(c, uid, "info"):
                c["paidReacts"] = bool(meta["paidReacts"])
            else:
                ok = False
        if "members" in meta and not c.get("official"):
            want = [x for x in meta["members"] if isinstance(x, int) and str(x) in DB["users"]]
            for x in [x for x in c["members"] if x not in want]:
                if x == uid or (can(c, uid, "ban") and x != c["owner"] and (x not in c["admins"] or uid == c["owner"])):
                    c["members"].remove(x)
                    if x != uid:
                        c["banned"].append(x)
                    if x in c["admins"]:
                        c["admins"].remove(x)
                else:
                    ok = False
            for x in [x for x in want if x not in c["members"]][:200]:
                if x == uid:
                    continue  # joining goes through /api/join
                if can(c, uid, "invite") or (c["kind"] == "group" and uid in c["members"] and member_ok(c, uid, "add") and x not in c["banned"]):
                    c["members"].append(x)
                    if x in c["banned"]:
                        c["banned"].remove(x)
                    joined(c, x)
                else:
                    ok = False
        if "links" in meta and meta["links"] != c.get("links", []):
            if can(c, uid, "invite") or can(c, uid, "info"):
                others = {t for x in DB["chats"].values() if x is not c for t in x.get("links", [])}
                c["links"] = [t for t in meta["links"][:10] if isinstance(t, str) and re.fullmatch(r"[\w-]{6,40}", t) and t not in others]
            else:
                ok = False
        roles = ("admins" in meta and meta["admins"] != c["admins"]) or ("rights" in meta and meta["rights"] != c["rights"])
        if roles:
            if can(c, uid, "addAdmin"):
                c["admins"] = [x for x in meta.get("admins", c["admins"]) if x in c["members"] and x != c["owner"]]
                mine, owner = rights(c, uid)
                c["rights"] = {k: {n: bool(v) and (owner or n == "anon" or bool(mine.get(n))) for n, v in r.items()}
                               for k, r in meta.get("rights", {}).items() if isinstance(r, dict)}
            else:
                ok = False
        for k, right in (("perms", "ban"), ("tags", "tags")):
            if isinstance(meta.get(k), dict) and meta[k] != c[k]:
                own_tag = k == "tags" and member_ok(c, uid, "tag") and all(
                    meta[k].get(x) == c[k].get(x) for x in set(meta[k]) | set(c[k]) if x != str(uid))
                if can(c, uid, right) or own_tag:
                    c[k] = meta[k]
                else:
                    ok = False
        c["rev"] = bump()
        return ok

    def touch(uid):
        for c in DB["chats"].values():
            if uid in c["members"]:
                c["rev"] = bump()

    def auto_reply(c, peer, sender):
        """greeting / away message of a Pro business account"""
        p = DB["users"].get(str(peer), {})
        biz = p.get("biz") or {}
        if not p or not S.is_pro(p):
            return
        first = sum(m["from"] == sender for m in c["msgs"].values()) == 1
        now = time.time()
        text = ""
        if first and biz.get("greeting"):
            text = biz["greeting"]
        elif biz.get("away") and now - c.get("away_at", 0) > 3600:
            text, c["away_at"] = biz["away"], now
        if text:
            add_message(c, {"id": secrets.token_hex(8), "from": peer, "time": int(now * 1000) + 1, "text": text, "auto": True})

    def paid(c, u, peer):
        """True if the message may be delivered; moves credits when the receiver asks for them"""
        p = DB["users"].get(str(peer), {})
        price = p.get("price", 0) if p and S.is_pro(p) else 0
        if not price:
            return True
        bought = S.spend(u, price)
        if bought is None:
            return False
        p["stars"] = p.get("stars", 0) + bought
        return True

    def apply(u, op, notes):
        uid, cid, ok = u["id"], str(op.get("cid", "")), True
        c = DB["chats"].get(cid)
        created = not c
        if created:
            c = new_chat(u, cid, op)
            if not c:
                return cid, False
        if uid not in c["members"]:
            return c["id"], False
        if op.get("drop"):
            if c["owner"] == uid:
                del DB["chats"][c["id"]]
            elif c["kind"] != "dm":
                c["members"].remove(uid)
                c["admins"] = [x for x in c["admins"] if x != uid]
                c["rev"] = bump()
            return c["id"], True
        if c["kind"] != "dm" and op.get("meta"):
            meta = op["meta"]
            if created:
                meta = {k: v for k, v in meta.items() if k != "members"}
            ok = set_meta(c, uid, meta)
        channel = c["kind"] == "channel"
        for raw in op.get("add", [])[:100]:
            m = clean_msg(raw, uid)
            if not m["id"] or m["id"] in c["msgs"]:
                continue
            k = kind_of(m)
            if k == "sticker" and not S.is_pro(u):
                ok = False
                continue
            if channel and not can(c, uid, "post"):
                ok = False
                continue
            if c["kind"] == "group" and uid != c["owner"] and uid not in c["admins"] and not (member_ok(c, uid, "send") and (k == "text" or member_ok(c, uid, k))):
                ok = False
                continue
            peer = next((x for x in c["members"] if x != uid), None) if c["kind"] == "dm" else None
            if peer and uid in DB["users"].get(str(peer), {}).get("blocked", []):
                notes.append("این کاربر شما را مسدود کرده است")
                ok = False
                continue
            if peer and not paid(c, u, peer):
                notes.append("استارز کافی برای پیام دادن به این حساب ندارید")
                ok = False
                continue
            add_message(c, m)
            if peer:
                auto_reply(c, peer, uid)
        for raw in op.get("edit", [])[:200]:
            m = c["msgs"].get(raw.get("id"))
            if not m or m.get("deleted"):
                continue
            if "text" in raw and raw["text"] != m["text"]:
                if m["from"] == uid or (c["kind"] != "dm" and can(c, uid, "edit")):
                    m["text"] = small(raw["text"], 4000)
                else:
                    ok = False
            if "pin" in raw and bool(raw["pin"]) != bool(m.get("pin")):
                if c["kind"] == "dm" or can(c, uid, "edit" if channel else "pin") or (not channel and member_ok(c, uid, "pin")):
                    m["pin"] = bool(raw["pin"])
                else:
                    ok = False
            if isinstance(raw.get("reactions"), dict):  # only your own reaction
                r = m.setdefault("reactions", {})
                r.pop(str(uid), None)
                if raw["reactions"].get(str(uid)):
                    r[str(uid)] = small(raw["reactions"][str(uid)], 40)
            if isinstance(raw.get("check"), list) and m.get("check") and len(raw["check"]) == len(m["check"]):
                for old, new in zip(m["check"], raw["check"]):
                    old["done"] = bool(new.get("done"))
            m["rev"] = bump()
        for mid in op.get("del", [])[:200]:
            m = c["msgs"].get(mid)
            if not m:
                continue
            if m["from"] == uid or c["kind"] == "dm" or can(c, uid, "delete"):
                c["msgs"][mid] = {"id": mid, "from": m["from"], "time": m["time"], "deleted": True, "rev": bump()}
            else:
                ok = False
        return c["id"], ok

    def api_sync(b):
        u = S.auth(b)
        uid = u["id"]
        u["seen"] = int(time.time() * 1000)
        if "name" in b:
            before = (u["name"], u.get("photo", ""))
            u["name"] = small(b["name"], 50) or u["name"]
            photo = b.get("photo") or ""
            moving = str(photo).startswith(("data:image/gif", "data:image/webp"))
            if isinstance(photo, str) and len(photo) <= (1_300_000 if S.is_pro(u) else 150_000) and (not moving or S.is_pro(u)):
                u["photo"] = photo
            if before != (u["name"], u.get("photo", "")):
                touch(uid)  # the people you chat with get the new name / photo
        ids, refused, notes = {}, [], []
        for op in b.get("ops", [])[:50]:
            real, ok = apply(u, op, notes)
            ids[str(op.get("cid"))] = real
            if not ok:
                refused.append(real)
        since = int(b.get("since", 0))
        chats, people, mine = [], set(), []
        for c in DB["chats"].values():
            if uid not in c["members"]:
                continue
            mine.append(c["id"])
            full = c["id"] in refused or c["joined"].get(str(uid), 0) > since
            msgs = [m for m in c["msgs"].values() if full or m["rev"] > since]
            if full or msgs or c["rev"] > since:
                meta = {k: c[k] for k in ("id", "kind", "owner", "members", "admins", "rights", "perms", "tags", "title", "about", "photo", "handle", "welcome")}
                meta["paidReacts"] = c.get("paidReacts", False)
                meta["ttl"], meta["noshare"] = c.get("ttl", 0), c.get("noshare", [])
                meta["links"] = c.get("links", []) if uid == c["owner"] or uid in c["admins"] else []
                if c["kind"] == "channel" and uid != c["owner"] and uid not in c["admins"]:
                    meta["members"] = [c["owner"], uid] + c["admins"]
                    meta["count"] = len(c["members"])
                chats.append({**meta, "full": full, "msgs": sorted(msgs, key=lambda m: m["time"])})
                people.update(meta["members"])
                people.update(m["from"] for m in msgs)
        now = time.time()
        DB["stories"] = {k: s for k, s in DB["stories"].items() if now - s["time"] / 1000 < s["hours"] * 3600}
        contacts = {x for c in DB["chats"].values() if uid in c["members"] and c["kind"] != "channel" for x in c["members"]}
        stories = [s for s in DB["stories"].values() if s["user"] in contacts and s["user"] != uid
                   and (s["audience"] == "all" or uid in s["allow"])]
        people.update(s["user"] for s in stories)
        S.save()
        return {"rev": DB["rev"], "ids": ids, "mine": mine, "refused": refused, "chats": chats,
                "users": [card(x) for x in people if x != uid], "stories": stories, "me": uid,
                "notice": notes[0] if notes else "", "stars": u.get("stars", 0)}

    def api_find(b):
        S.auth(b)
        q = S.clean(b.get("q"))
        if not q:
            raise Fail("خالی")
        u = S.find_user(q)
        if u and str(u["id"]) not in DB["bans"]:
            return {"user": card(u["id"])}
        c = next((c for c in DB["chats"].values() if c["handle"] == q), None)
        if c:
            return {"chat": {"id": c["id"], "title": c["title"], "kind": c["kind"]}}
        raise Fail("کاربر یا کانالی پیدا نشد", 404)

    def api_join(b):
        u = S.auth(b)
        c = DB["chats"].get(str(b.get("cid")))
        if not c or not c["handle"]:
            raise Fail("کاربر یا کانالی پیدا نشد", 404)
        if u["id"] in c["banned"]:
            raise Fail("اجازهٔ این کار را ندارید", 403)
        if u["id"] not in c["members"]:
            c["members"].append(u["id"])
            joined(c, u["id"])
            c["rev"] = bump()
            S.save()
        return {"id": c["id"]}

    def api_blob(b):
        u = S.auth(b)
        try:
            data = base64.b64decode(str(b.get("data", "")).split(",")[-1], validate=True)
        except ValueError:
            raise Fail("bad file")
        if not data or len(data) > MAX_BLOB:
            raise Fail("حداکثر حجم فایل بین دو گوشی ۳۰ مگابایت است", 413)
        used = sum(x["size"] for x in DB["blobs"].values() if x["user"] == u["id"])
        if used + len(data) > (2_000_000_000 if S.is_pro(u) else 200_000_000):
            raise Fail("فضای ابری شما پر است", 413)
        key = secrets.token_urlsafe(18)
        if supa.ON:
            try:
                supa.put("mitra_blobs", {"key": key, "data": base64.b64encode(data).decode()})
            except Exception:
                raise Fail("ذخیرهٔ فایل ناموفق بود", 502)
        else:
            blob_dir.mkdir(parents=True, exist_ok=True)
            (blob_dir / key).write_bytes(data)
        DB["blobs"][key] = {"user": u["id"], "size": len(data), "type": small(b.get("type"), 80)}
        S.save()
        return {"key": key}

    def api_fetch(b):
        S.auth(b)  # keys are random and only sent to chat members
        key = str(b.get("key"))
        meta = DB["blobs"].get(key)
        if not meta:
            raise Fail("not found", 404)
        return {"data": "data:%s;base64,%s" % (meta["type"] or "application/octet-stream", supa.get_blob(key) if supa.ON else base64.b64encode((blob_dir / key).read_bytes()).decode())}

    def api_story(b):
        u = S.auth(b)
        sid = small(b.get("sid"), 64)
        if b.get("delete"):
            if DB["stories"].get(sid, {}).get("user") == u["id"]:
                del DB["stories"][sid]
        else:
            if sum(s["user"] == u["id"] for s in DB["stories"].values()) >= (12 if S.is_pro(u) else 5):
                raise Fail("به سقف تعداد استوری رسیدید", 403)
            key = str(b.get("key", ""))
            if DB["blobs"].get(key, {}).get("user") != u["id"]:
                raise Fail("bad file")
            DB["stories"][sid] = {"id": sid, "user": u["id"], "time": int(time.time() * 1000),
                                  "hours": min(48, max(1, int(b.get("hours", 24)))) if S.is_pro(u) else 24,
                                  "text": small(b.get("text"), 2048 if S.is_pro(u) else 200), "key": key,
                                  "audience": "all" if b.get("audience") == "all" else "some",
                                  "allow": [x for x in b.get("allow", []) if isinstance(x, int)][:500]}
        S.save()
        return {"ok": True}

    def api_biz(b):
        u = S.auth(b)
        if not S.is_pro(u):
            raise Fail("فقط برای کاربران پرو", 403)
        x = b.get("biz") or {}
        u["biz"] = {k: small(x.get(k), n) for k, n in (("hours", 100), ("address", 200), ("greeting", 500), ("away", 500))}
        u["biz"]["quick"] = [small(q, 200) for q in (x.get("quick") or [])[:20] if isinstance(q, str)]
        try:
            u["price"] = max(0, min(1000, int(b.get("price", 0))))
        except (TypeError, ValueError):
            raise Fail("bad price")
        touch(u["id"])
        S.save()
        return S.state(u)

    S.ROUTES.update(biz=api_biz)
    S.ROUTES.update(sync=api_sync, find=api_find, join=api_join, blob=api_blob, fetch=api_fetch, story=api_story)
