"""Mirror Digger likes to your YouTube likes (YouTube Data API, videos.rate).

Setup is once: a Google Cloud OAuth client (Desktop app) whose ID and secret go in Settings,
then "Connect YouTube" signs you in. A background loop then likes on YouTube whatever you like
in Digger, and removes the like when you unlike. Each like costs 50 of the API's 10,000 daily
quota units, so about 200 a day; when the quota runs out it waits for the daily reset.
"""
import json
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

SCOPE = "https://www.googleapis.com/auth/youtube"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
RATE_URL = "https://www.googleapis.com/youtube/v3/videos/rate"

SCHEMA = """
CREATE TABLE IF NOT EXISTS dg_yt_rated (
    video_id TEXT PRIMARY KEY, rated_at DATETIME DEFAULT CURRENT_TIMESTAMP, status TEXT, error TEXT);
"""

STATE = {"last_error": None, "paused_until": 0, "done_today": 0, "pending": 0}


def get(c, key, default=None):
    r = c.execute("SELECT value FROM dg_settings WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def put(c, key, value):
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES (?,?)", (key, json.dumps(value)))
    c.commit()


def redirect_uri(port):
    return f"http://127.0.0.1:{port}/oauth/youtube"


def auth_link(c, port):
    cid = get(c, "yt_client_id")
    if not cid:
        return None
    q = {"client_id": cid, "redirect_uri": redirect_uri(port), "response_type": "code", "scope": SCOPE,
         "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


def post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def finish_auth(c, code, port):
    tok = post_form(TOKEN_URL, {"code": code, "client_id": get(c, "yt_client_id"),
                                "client_secret": get(c, "yt_client_secret"),
                                "redirect_uri": redirect_uri(port), "grant_type": "authorization_code"})
    if "refresh_token" not in tok:
        raise RuntimeError("Google didn't return a refresh token - remove Digger's access at "
                           "myaccount.google.com/permissions and connect again")
    put(c, "yt_refresh_token", tok["refresh_token"])
    put(c, "yt_access", {"token": tok["access_token"], "exp": time.time() + int(tok.get("expires_in", 3600)) - 60})
    if not get(c, "yt_since"):
        put(c, "yt_since", time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()))
    STATE["last_error"] = None


def access_token(c):
    a = get(c, "yt_access") or {}
    if a.get("token") and a.get("exp", 0) > time.time():
        return a["token"]
    rt = get(c, "yt_refresh_token")
    if not rt:
        return None
    try:
        tok = post_form(TOKEN_URL, {"refresh_token": rt, "client_id": get(c, "yt_client_id"),
                                    "client_secret": get(c, "yt_client_secret"), "grant_type": "refresh_token"})
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")
        if "invalid_grant" in body:
            put(c, "yt_refresh_token", None)
            raise RuntimeError("YouTube sign-in expired - press Connect YouTube again")
        raise
    put(c, "yt_access", {"token": tok["access_token"], "exp": time.time() + int(tok.get("expires_in", 3600)) - 60})
    return tok["access_token"]


def rate(c, video_id, rating):
    tok = access_token(c)
    if not tok:
        raise RuntimeError("not connected")
    req = urllib.request.Request(RATE_URL + "?" + urllib.parse.urlencode({"id": video_id, "rating": rating}),
                                 data=b"", method="POST", headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=30):
            return "ok"
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")
        if e.code == 403 and ("quotaExceeded" in body or "dailyLimitExceeded" in body or "rateLimitExceeded" in body):
            return "quota"
        if e.code == 404 or "videoNotFound" in body:
            return "gone"
        if e.code == 403 and ("ratingDisabled" in body or "forbidden" in body):
            return "gone"
        if e.code == 401:
            put(c, "yt_access", {})
            return "retry"
        raise RuntimeError(f"YouTube {e.code}: {body[:200]}")


def next_reset():
    """YouTube quota resets at midnight Pacific time."""
    import datetime
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
        now = datetime.datetime.now(tz)
        tomorrow = (now + datetime.timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        return tomorrow.timestamp()
    except Exception:
        return time.time() + 6 * 3600


def status(c):
    connected = bool(get(c, "yt_refresh_token"))
    pending = c.execute(f"SELECT COUNT(*) FROM ({PENDING_SQL})", pending_args(c)).fetchone()[0] if connected else 0
    synced = c.execute("SELECT COUNT(*) FROM dg_yt_rated WHERE status='liked'").fetchone()[0]
    return {"has_client": bool(get(c, "yt_client_id")), "connected": connected, "enabled": get(c, "yt_sync", True),
            "backfill": get(c, "yt_backfill", False), "since": get(c, "yt_since"), "pending": pending,
            "synced": synced, "error": STATE["last_error"],
            "paused_until": STATE["paused_until"] if STATE["paused_until"] > time.time() else 0}


# liked videos not yet liked on YouTube (only ones liked since connecting, unless backfill is on)
PENDING_SQL = """SELECT DISTINCT u.video_id FROM user_interactions u
                 WHERE u.interaction_type='liked' AND u.video_id IS NOT NULL AND u.video_id NOT LIKE 'pos:%' AND u.video_id NOT LIKE 'bc:%'
                 AND (? OR u.created_at >= ?)
                 AND u.video_id NOT IN (SELECT video_id FROM dg_yt_rated)"""


def pending_args(c):
    return (1 if get(c, "yt_backfill", False) else 0, get(c, "yt_since") or "9999")


def loop(connect):
    c = connect()
    c.executescript(SCHEMA)
    c.commit()
    c.close()
    while True:
        try:
            c = connect()
            if get(c, "yt_refresh_token") and get(c, "yt_sync", True) and time.time() >= STATE["paused_until"]:
                todo = [r[0] for r in c.execute(PENDING_SQL + " LIMIT 20", pending_args(c))]
                # unliked in Digger since we liked it on YouTube: take the YouTube like off too
                undo = [r[0] for r in c.execute("""SELECT video_id FROM dg_yt_rated WHERE status='liked' AND video_id NOT IN
                        (SELECT video_id FROM user_interactions WHERE interaction_type='liked' AND video_id IS NOT NULL)
                        LIMIT 20""")]
                for vid, rating in [(v, "none") for v in undo] + [(v, "like") for v in todo]:
                    res = rate(c, vid, rating)
                    if res == "retry":
                        res = rate(c, vid, rating)
                    if res == "quota":
                        STATE["paused_until"] = next_reset()
                        STATE["last_error"] = "YouTube's daily limit reached - carrying on after it resets"
                        break
                    if rating == "none":
                        c.execute("DELETE FROM dg_yt_rated WHERE video_id=?", (vid,))
                    else:
                        c.execute("INSERT OR REPLACE INTO dg_yt_rated (video_id, status) VALUES (?,?)",
                                  (vid, "liked" if res == "ok" else "unavailable"))
                    c.commit()
                    STATE["last_error"] = None
                    time.sleep(0.5)
            c.close()
        except Exception as e:
            STATE["last_error"] = str(e)[:300]
            traceback.print_exc()
            time.sleep(60)
        time.sleep(8)


def start(connect):
    threading.Thread(target=loop, args=(connect,), daemon=True).start()
