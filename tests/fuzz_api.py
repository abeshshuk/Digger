"""Fuzz Digger's HTTP API on a throwaway test server. Random and hostile inputs into every route; records
500s (unhandled errors), slow/hung requests, connection drops and whether the server survives.

NEVER point this at your real Digger: it posts garbage to settings, the queue and delete routes. Run a copy:
    DIGGER_DATA=/tmp/fuzzdata python3 digger.py --port 4803 --no-browser --local-only
    python3 tests/fuzz_api.py 4803 1500 1        # port, requests, seed"""
import http.client, json, random, re, socket, sys, time, collections, urllib.parse

HOST, PORT = "127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 4803
ROUNDS = int(sys.argv[2]) if len(sys.argv) > 2 else 3000
SEED = int(sys.argv[3]) if len(sys.argv) > 3 else 1
rnd = random.Random(SEED)
if PORT == 4790:
    sys.exit("That's the real Digger. Start a test copy on another port (see the top of this file).")
import os
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "digger.py")).read()
blk = lambda name: re.findall(r'\("([a-z_]+)",', src[src.index(name + " = ["):src.index("]", src.index(name + " = ["))])
GETS, POSTS = blk("GET_ROUTES"), blk("POST_ROUTES")
SKIP_POST = {"update", "restart", "shutdown", "reveal", "slsk_connect", "tunnel", "apollo", "use_main_mac", "message",
             "dltest", "normalise_all", "quality_scan", "import", "setup", "app_scan", "dp_import", "link_existing", "tidy",
             "yt", "rekordbox", "gone_rekordbox"}
SKIP_GET = {"tunnel"}
QKEYS = "after artist_id code error exclude fetch force format genre id ids job label_id limit nostyle offset order phone refresh root sig style style_mode unplayed user q name artist title source page cursor".split()
BKEYS = ("album_id ask backfill channel deep delete discogs_token disconnect download_dir exclude filter filters id ids index items "
         "kind link max mode move name names on path paths paused query reason root save saved scope search seconds seeds "
         "state stop sync text title total trash type unlike url user video_id what which cmd t artist label version key source "
         "share share_extra auto_on_like like_delay_min keep_looking retry_hours paused").split()
SUBS = {"web": ["runs", "run", "record", "dj", "djs", "more", "rename", "delete", "block", "source", "album", ""],
        "queue": ["1", "x", "-1", "999999", "1/retry", "1/cancel", "1/delete"], "owners": ["1", "x"], "release": ["1", "web:x", "bc:1"],
        "similar": ["1", "web:abc", "0"]}

def nasty_str():
    return rnd.choice(["", " ", "0", "-1", "1e309", "NaN", "null", "true", "'", '"', "\\", "%", "%00", "\x00", "\ud800",
                       "../../../../etc/passwd", "..\\..\\x", "/etc/passwd", "web:", "web:" + "a" * 14, "bc:", "ia:", "q",
                       "a" * rnd.choice([1, 255, 5000, 70000]), "Ω≈ç√∫", "🎵" * 50, "<script>alert(1)</script>",
                       "'; DROP TABLE albums;--", "%s%s%n", "{{7*7}}", "9" * 40, str(rnd.randint(-10**6, 10**12)),
                       " ".join(rnd.choice(["house", "Baldo", "disco"]) for _ in range(3))])
def nasty_val(d=0):
    k = rnd.randrange(10 if d < 2 else 6)
    if k == 0: return None
    if k == 1: return rnd.choice([0, -1, 1, 2**63, -2**63, 10**30, 3])
    if k == 2: return rnd.choice([0.5, -0.0, 1e308, -1e308])
    if k == 3: return rnd.choice([True, False])
    if k in (4, 5): return nasty_str()
    if k in (6, 7): return [nasty_val(d + 1) for _ in range(rnd.randrange(4))]
    return {rnd.choice(BKEYS): nasty_val(d + 1) for _ in range(rnd.randrange(4))}

def req(method, path, body=None, headers=None, raw=None, timeout=25):
    c = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    t = time.time()
    try:
        data = raw if raw is not None else (json.dumps(body).encode("utf-8", "surrogatepass") if body is not None else None)
        h = {"Content-Type": "application/json"} | (headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse(); out = r.read(2_000_000)
        return r.status, out, time.time() - t
    except (socket.timeout, TimeoutError):
        return "TIMEOUT", b"", time.time() - t
    except Exception as e:
        return "CONN:" + type(e).__name__, str(e).encode(), time.time() - t
    finally:
        c.close()

def alive():
    s, _, _ = req("GET", "/api/status_lite", timeout=10)
    return s == 200

findings = collections.defaultdict(list)
def note(kind, method, path, body, status, out, dt):
    key = (kind, method, path.split("?")[0][:60], (out[:120].decode("utf-8", "replace") if kind == "500" else ""))
    if len(findings[key]) < 3:
        findings[key].append({"path": path[:300], "body": (body if isinstance(body, (str, type(None))) else json.dumps(body, default=str))[:300] if body is not None else None, "status": status, "dt": round(dt, 1)})

def check(method, path, body, res):
    status, out, dt = res
    if status == 500: note("500", method, path, body, status, out, dt)
    elif status == "TIMEOUT": note("hang", method, path, body, status, out, dt)
    elif isinstance(status, str): note("conn", method, path, body, status, out, dt)
    elif dt > 8: note("slow", method, path, body, status, out, dt)
    if status == 200 and b"root:x:0:0" in out: note("TRAVERSAL", method, path, body, status, out, dt)

def get_path():
    ep = rnd.choice(GETS)
    while ep in SKIP_GET: ep = rnd.choice(GETS)
    parts = ["api", ep]
    if ep in SUBS and rnd.random() < .8: parts += SUBS[ep][rnd.randrange(len(SUBS[ep]))].split("/")
    B = lambda x: urllib.parse.quote(x.encode("utf-8", "surrogatepass"), safe="")
    if rnd.random() < .3: parts.append(B(nasty_str()[:300]))
    q = [(rnd.choice(QKEYS), nasty_str()[:2000]) for _ in range(rnd.randrange(5))]
    return "/" + "/".join(parts) + ("?" + "&".join(k + "=" + B(v) for k, v in q) if q else "")

def post_case():
    ep = rnd.choice(POSTS)
    while ep in SKIP_POST: ep = rnd.choice(POSTS)
    parts = ["api", ep]
    if ep in SUBS and rnd.random() < .8: parts += SUBS[ep][rnd.randrange(len(SUBS[ep]))].split("/")
    if ep == "queue": parts = ["api", "queue", str(rnd.choice([1, 2, 3, -1, 10**12])), rnd.choice(["retry", "cancel", "delete", "x", "skip"])]
    path = "/" + "/".join(parts)
    k = rnd.random()
    if k < .08: return path, None, rnd.choice([b"{", b"[1,", b"\xff\xfe", b"null", b"[]", b'"x"', b"1", b"{" * 5000 + b"}" * 5000, b""])
    if k < .12: return path, [nasty_val()], None
    return path, {rnd.choice(BKEYS): nasty_val() for _ in range(rnd.randrange(1, 6))}, None

FIXED = [("GET", "/static/../digger.py"), ("GET", "/static/..%2f..%2fdigger.py"), ("GET", "/static/%2e%2e/%2e%2e/etc/passwd"),
         ("GET", "/static//etc/passwd"), ("GET", "/media/x/..%2f..%2f..%2fetc%2fpasswd"), ("GET", "/media/q/-1"),
         ("GET", "/media/q/99999999999999999999999"), ("GET", "/api/iastream/aaaaaaaaaaaa"), ("GET", "/api/bcstream/1"),
         ("GET", "/" + "a/" * 2000), ("GET", "/api/" + "x" * 10000), ("GET", "/oauth/youtube?error=<b>x</b>"), ("GET", "/oauth/youtube")]

t0 = time.time(); n = 0
for m, pth in FIXED:
    check(m, pth, None, req(m, pth)); n += 1
# bad Content-Length / headers
for hdrs, raw in [({"Content-Length": "-5"}, b"{}"), ({"Content-Length": "abc"}, b"{}"), ({"Content-Length": "100"}, b"{}")]:
    res = req("POST", "/api/interact", headers=hdrs, raw=raw, timeout=8); check("POST", "/api/interact [bad length " + hdrs["Content-Length"] + "]", None, res); n += 1
for i in range(ROUNDS):
    if rnd.random() < .5:
        pth = get_path(); res = req("GET", pth); check("GET", pth, None, res)
    else:
        pth, body, raw = post_case(); res = req("POST", pth, body=body, raw=raw); check("POST", pth, body if raw is None else repr(raw[:80]), res)
    n += 1
    if i % 250 == 0 and not alive():
        findings[("DIED", "", f"after request {i}", "")].append({}); print("server down at", i); break
print(json.dumps({"requests": n, "seconds": round(time.time() - t0), "alive_at_end": alive(),
                  "findings": [{"kind": k[0], "method": k[1], "route": k[2], "error": k[3], "examples": v} for k, v in findings.items()]}, indent=1, default=str))
