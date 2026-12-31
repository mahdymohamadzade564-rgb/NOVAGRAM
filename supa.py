"""Keeps the whole database and the files in Supabase, so nothing is lost when the host restarts.
Set SUPABASE_URL and SUPABASE_KEY (service_role key, server only). Run supabase.sql once."""
import json, os, signal, sys, threading, time, urllib.parse, urllib.request

URL = os.getenv("SUPABASE_URL", "").rstrip("/")
KEY = os.getenv("SUPABASE_KEY", "")
ON = bool(URL and KEY)


def rest(path, data=None, prefer=None):
    head = {"apikey": KEY, "content-type": "application/json"}
    if KEY.startswith("eyJ"):  # legacy JWT keys also go in Authorization
        head["authorization"] = "Bearer " + KEY
    if prefer:
        head["prefer"] = prefer
    req = urllib.request.Request(URL + "/rest/v1/" + path, None if data is None else json.dumps(data).encode(), head)
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def put(table, row):
    rest(table, row, "resolution=merge-duplicates,return=minimal")


def get_blob(key):
    rows = rest("mitra_blobs?select=data&key=eq." + urllib.parse.quote(key, safe=""))
    if not rows:
        raise FileNotFoundError(key)
    return rows[0]["data"]


def install(S):
    """load on start, then save in the background whenever something changed"""
    if not ON:
        return
    # if this fails the server must stop: starting empty would overwrite the real data
    rows = rest("mitra_state?select=data&id=eq.1")
    if rows:
        S.DB.clear()
        S.DB.update(json.loads(rows[0]["data"]))
    dirty, lock, last = threading.Event(), threading.Lock(), [None]

    def flush():
        with lock:
            if not dirty.is_set():
                return
            dirty.clear()
            with S.LOCK:
                text = json.dumps(S.DB, ensure_ascii=False)
            if text == last[0]:
                return
            try:
                put("mitra_state", {"id": 1, "data": text})
                last[0] = text
            except Exception as e:
                dirty.set()
                print("supabase save failed", type(e).__name__)

    def loop():
        while True:
            dirty.wait()
            flush()
            time.sleep(2)

    def stop(*_):
        flush()
        sys.exit(0)

    threading.Thread(target=loop, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    S.save = dirty.set
