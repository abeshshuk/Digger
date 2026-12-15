"""Soulseek through slskd (github.com/slskd/slskd) instead of sockseek.

Digger downloads slskd once; the background service (see soulseek.py) runs it (web page and API on
127.0.0.1 only, protected by a random key) and this module talks to its API. Compared with sockseek it also reports locked files, can browse a user's
folders and can send private messages.

Everything slskd keeps (its settings, database, part-downloaded files) lives in
<Digger Library>/slskd and <download folder>/.slskd."""
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import paths

PORT = 5032                                   # sockseek's daemon uses 5031; slskd's default 5030 is left free
HOME = paths.data("slskd")
BIN_DIR = os.path.join(HOME, "bin")
APP_DIR = os.path.join(HOME, "app")
STATE = {"key": None}
_lock = threading.Lock()
_enqueue_lock = threading.Lock()              # slskd allows one enqueue request at a time


def exe():
    for name in ("slskd", "slskd.exe"):
        p = os.path.join(BIN_DIR, name)
        if os.path.isfile(p):
            return p
    return None


def _secret(name, n=32):
    """A random value kept in a private file (the API key, the web page password)."""
    os.makedirs(HOME, exist_ok=True)
    p = os.path.join(HOME, name)
    try:
        v = open(p).read().strip()
        if len(v) >= 16:
            return v
    except OSError:
        pass
    v = secrets.token_urlsafe(n)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(v)
    return v


def install(log=print):
    """Download the latest slskd release for this Mac from GitHub (about 50 MB, once)."""
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    osname = {"Darwin": "osx", "Linux": "linux", "Windows": "win"}.get(platform.system(), "osx")
    req = urllib.request.Request("https://api.github.com/repos/slskd/slskd/releases/latest",
                                 headers={"User-Agent": "Digger", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rel = json.load(r)
    want = f"{osname}-{arch}"
    asset = next((a for a in rel.get("assets", []) if want in a["name"] and a["name"].endswith(".zip")), None)
    if not asset:
        raise RuntimeError(f"no slskd download for {want} in release {rel.get('tag_name')}")
    log(f"Soulseek: downloading slskd {rel.get('tag_name')} ({asset['size'] // 1_000_000} MB, once)")
    os.makedirs(HOME, exist_ok=True)
    zpath = os.path.join(HOME, "slskd.zip")
    with urllib.request.urlopen(urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "Digger"}),
                                timeout=600) as r, open(zpath, "wb") as f:
        shutil.copyfileobj(r, f)
    tmp = BIN_DIR + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():                        # keep everything inside the folder
            target = os.path.realpath(os.path.join(tmp, m.filename))
            if not target.startswith(os.path.realpath(tmp) + os.sep):
                raise RuntimeError("unexpected path in the slskd download")
        z.extractall(tmp)
    # some releases put everything in a sub-folder
    inner = [d for d in os.listdir(tmp)]
    if len(inner) == 1 and os.path.isdir(os.path.join(tmp, inner[0])):
        tmp2 = os.path.join(tmp, inner[0])
    else:
        tmp2 = tmp
    shutil.rmtree(BIN_DIR, ignore_errors=True)
    shutil.move(tmp2, BIN_DIR)
    shutil.rmtree(tmp, ignore_errors=True)
    os.remove(zpath)
    e = exe()
    if not e:
        raise RuntimeError("slskd download didn't contain the slskd program")
    os.chmod(e, 0o755)
    subprocess.run(["xattr", "-dr", "com.apple.quarantine", BIN_DIR], capture_output=True)
    with open(os.path.join(HOME, "version.txt"), "w") as f:
        f.write(str(rel.get("tag_name")))
    return rel.get("tag_name")


_conns = threading.local()


def _conn(timeout):
    """One kept-open connection to slskd per thread: opening a new one for every status check
    used up the Mac's network ports ("Can't assign requested address") alongside Soulseek's own."""
    import http.client
    c = getattr(_conns, "c", None)
    if c is None:
        c = _conns.c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    c.timeout = timeout
    if c.sock is not None:
        c.sock.settimeout(timeout)
    return c


def _drop():
    c = getattr(_conns, "c", None)
    if c is not None:
        try:
            c.close()
        except Exception:
            pass
    _conns.c = None


def api(method, path, body=None, timeout=30, retries=6):
    data = None if body is None else json.dumps(body).encode()
    headers = {"X-API-Key": key(), "Content-Type": "application/json",
               "Accept": "application/json", "Connection": "keep-alive"}
    last = None
    for i in range(max(retries, 1)):
        try:
            c = _conn(timeout)
            c.request(method, "/api/v0" + path, body=data, headers=headers)
            r = c.getresponse()
            raw = r.read()
        except OSError as e:                              # port shortage, slskd restarting, dropped keep-alive
            _drop()
            last = e
            if i < max(retries, 1) - 1:
                time.sleep(min(10, 1 + 2 * i))
                continue
            raise RuntimeError(f"couldn't reach slskd: {e}")
        except Exception as e:                            # http.client protocol hiccups
            _drop()
            last = e
            if i < max(retries, 1) - 1:
                time.sleep(1)
                continue
            raise RuntimeError(f"couldn't reach slskd: {e}")
        if r.status == 429 and i < retries - 1:           # one enqueue/search request at a time: wait a moment
            time.sleep(1 + i)
            continue
        if r.status == 404:
            return None
        if r.status >= 400:
            raise RuntimeError(f"slskd {r.status}: {raw.decode(errors='ignore')[:300].strip() or r.reason}")
        return json.loads(raw) if raw.strip() else None
    raise RuntimeError(f"couldn't reach slskd: {last}")


def key():
    if not STATE["key"]:
        STATE["key"] = _secret("api_key")
    return STATE["key"]


def server():
    try:
        return api("GET", "/server", timeout=12, retries=2) or {}       # slow to answer while scanning shares
    except Exception:
        return {}


def ok():
    s = server()
    return bool(s.get("isLoggedIn"))


# ------------------------------------------------------------------ searching

def plain(query):
    """sockseek's "artist=X, album=Y" form -> words slskd can search for."""
    if "=" not in query:
        return query, {}
    parts = {}
    for bit in re.split(r",\s*(?=\w+=)", query):
        k, _, v = bit.partition("=")
        parts[k.strip().lower()] = v.strip()
    return " ".join(v for v in (parts.get("artist"), parts.get("title"), parts.get("album")) if v), parts


_RECENT = {}                     # search words (lower case) -> (when, files, locked)
RECENT_SEC = 1200                # the server bans you for repeating a search quickly: reuse the answer for 20 min


def search(query, timeout_ms=8000):
    """-> (files, locked): dicts like sockseek's parsed results. Locked files can't be downloaded
    (the user only shares them with friends) but say who has the track. The same words searched again within
    20 minutes get the earlier answer instead of a new search."""
    text, _ = plain(query)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 2:
        return [], []
    key, t = text.lower(), time.time()
    for k in [k for k, v in _RECENT.items() if t - v[0] > RECENT_SEC]:
        _RECENT.pop(k, None)
    if key in _RECENT:
        return list(_RECENT[key][1]), list(_RECENT[key][2])
    files, locked = _search(text, timeout_ms)
    _RECENT[key] = (t, files, locked)
    return files, locked


def _search(text, timeout_ms):
    r = api("POST", "/searches", {"searchText": text, "searchTimeout": timeout_ms, "filterResponses": False,
                                  "responseLimit": 300, "fileLimit": 20000, "maximumPeerQueueLength": 1000000})
    sid = r["id"]
    try:
        t0 = time.time()
        while time.time() - t0 < timeout_ms / 1000 + 20:
            st = api("GET", f"/searches/{sid}") or {}
            if st.get("isComplete"):
                break
            time.sleep(0.7)
        resp = api("GET", f"/searches/{sid}/responses") or []
    finally:
        try:
            api("DELETE", f"/searches/{sid}", retries=1)
        except Exception:
            pass
    files, locked = [], []
    for u in resp:
        for lst, out in ((u.get("files") or [], files), (u.get("lockedFiles") or [], locked)):
            for f in lst:
                path = f.get("filename") or ""
                out.append({"user": u.get("username"), "path": path,
                            "ext": (f.get("extension") or os.path.splitext(path.replace("\\", "/"))[1]).lower().lstrip("."),
                            "size": f.get("size"), "bitrate": f.get("bitRate"), "samplerate": f.get("sampleRate"),
                            "bitdepth": f.get("bitDepth"), "length": f.get("length"),
                            "free": u.get("hasFreeUploadSlot"), "speed": u.get("uploadSpeed"),
                            "queue": u.get("queueLength")})
    return files, locked


# ------------------------------------------------------------------ downloading

DONE_OK = "Succeeded"


def _find_transfer(user, filename):
    d = api("GET", "/transfers/downloads/" + urllib.parse.quote(user, safe="")) or {}
    best = None
    for dr in d.get("directories") or []:
        for t in dr.get("files") or []:
            if t.get("filename") == filename and (best is None or (t.get("requestedAt") or "") > (best.get("requestedAt") or "")):
                best = t
    return best


def cancel(user, tid, remove=True):
    try:
        api("DELETE", f"/transfers/downloads/{urllib.parse.quote(user, safe='')}/{tid}?remove={'true' if remove else 'false'}",
            retries=2)
    except Exception:
        pass


def enqueue(user, files):
    """files: [(remote filename, size)]"""
    with _enqueue_lock:
        r = api("POST", "/transfers/downloads/" + urllib.parse.quote(user, safe=""),
                [{"filename": f, "size": int(sz or 0)} for f, sz in files], timeout=60)
    failed = (r or {}).get("failed") or (r or {}).get("Failed") or []
    if failed and len(failed) >= len(files):
        raise RuntimeError("couldn't queue the download: " + str(failed[0])[:200])
    return r


def _local_file(name, size, since):
    """slskd saves into its downloads folder (a sub-folder named after the remote folder):
    find the file that just finished."""
    base = os.path.splitext(name)[0]
    named, sized = [], []
    for dp, _, fs in os.walk(os.path.join(STATE.get("root") or "", ".slskd", "downloads")):
        for f in fs:
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if size and st.st_size != int(size):
                continue
            if f.startswith(base[:40]):            # same name and size: it (slskd may skip a file it already has)
                named.append((st.st_mtime, p))
            elif st.st_mtime >= since - 5:
                sized.append((st.st_mtime, p))
    if named:
        return max(named)[1]
    return max(sized)[1] if len(sized) == 1 else None      # renamed by slskd (odd characters): same size, just arrived


def user_status(user):
    """'online', 'away' or 'offline' from the Soulseek server (no search needed), or None if it couldn't say."""
    try:
        r = api("GET", f"/users/{urllib.parse.quote(user, safe='')}/status", timeout=15, retries=1) or {}
    except Exception:
        return None
    pres = str(r.get("presence") or "").lower()
    if pres in ("online", "away", "offline"):
        return pres
    if "isOnline" in r:
        return "online" if r["isOnline"] else "offline"
    return None


# ------------------------------------------------------------------ friends
# Your friends on Soulseek. slskd has no buddy list of its own; the nearest thing is a user group in its settings
# file (slskd.yml, which it re-reads when it changes): people in it go to the front of your upload queue and get
# their own slots. Digger keeps the list and writes that file. (slskd can't hide folders from everyone but friends,
# so this is about who you upload to first, not what they can see.)
FRIENDS_FILE = os.path.join(APP_DIR, "digger-friends.json")
YML = os.path.join(APP_DIR, "slskd.yml")


def friends():
    try:
        with open(FRIENDS_FILE, encoding="utf-8") as f:
            return [u for u in json.load(f) if isinstance(u, str) and u.strip()]
    except (OSError, ValueError):
        return []


def friends_yml(names):
    q = lambda u: json.dumps(u, ensure_ascii=False)          # a JSON string is a valid YAML string, quotes and all
    members = "".join(f"\n          - {q(u)}" for u in names) if names else " []"
    return ("# Written by Digger: your Soulseek friends (Settings > Soulseek > Friends). Edits here are replaced.\n"
            "transfers:\n  groups:\n    user_defined:\n      friends:\n        upload:\n          priority: 100\n"
            "          strategy: firstinfirstout\n          slots: 10\n        members:" + members + "\n"
            "shares:\n  filters:" + "".join(f"\n    - {json.dumps(r)}" for r in SHARE_FILTERS) + "\n"
            # don't relay other people's searches to "children" on the distributed network: that traffic is what
            # slskd kept running out of memory on (exit -6), and it does nothing for your own downloads or sharing
            "soulseek:\n  distributed_network:\n    disable_children: true\n")


# files never shared, whatever folder they're in: slskd's usual junk, and YouTube rips (Digger names them "[YT]" or
# "[YT+Apollo]") - other people on Soulseek don't want YouTube audio passed off as a real copy
SHARE_FILTERS = (r"\.ini$", r"Thumbs.db$", r"\.DS_Store$", r"\[YT(\+Apollo)?\]")


def write_friends(names=None):
    names = friends() if names is None else names
    os.makedirs(APP_DIR, exist_ok=True)
    if os.path.exists(YML):
        with open(YML, encoding="utf-8", errors="replace") as f:
            old = f.read()
        if old == friends_yml(names):
            return
        if not old.startswith("# Written by Digger") and any(ln.strip() and not ln.lstrip().startswith("#") for ln in old.splitlines()):
            os.replace(YML, YML + ".before-digger")                  # someone's own settings: keep a copy
    tmp = YML + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(friends_yml(names))
    os.replace(tmp, YML)


def set_friend(user, on):
    user = str(user or "").strip()
    if not user or len(user) > 100 or "\n" in user:
        raise ValueError("that isn't a Soulseek username")
    names = [u for u in friends() if u.lower() != user.lower()]
    if on:
        names.append(user)
    names.sort(key=str.lower)
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = FRIENDS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(names, f, ensure_ascii=False)
    os.replace(tmp, FRIENDS_FILE)
    write_friends(names)
    return names


class Handle:
    """Stands in for a sockseek process so Digger's Cancel button can stop a transfer."""
    def __init__(self):
        self.stopped = False
        self.pid = None

    def terminate(self):
        self.stopped = True

    def poll(self):
        return 0 if self.stopped else None


def download(cand, staging, progress, stall_after, handle):
    """Fetch one file into staging; returns its path there."""
    user, remote = cand["user"], cand["path"]
    name = remote.replace("\\", "/").rsplit("/", 1)[-1]
    since = time.time()
    old = _find_transfer(user, remote)
    if old:                                             # left over from an earlier try: start clean
        cancel(user, old["id"])
    enqueue(user, [(remote, cand.get("size"))])
    last, changed, tid = -1, time.time(), None
    while True:
        if handle.stopped:
            if tid:
                cancel(user, tid)
            raise RuntimeError("cancelled")
        t = _find_transfer(user, remote)
        if t:
            tid = t["id"]
            state = t.get("state") or ""
            done = t.get("bytesTransferred") or 0
            if state.startswith("Completed"):
                if DONE_OK in state:
                    break
                cancel(user, tid)
                why = state.replace("Completed, ", "").lower()
                raise RuntimeError(f"download failed: {why}" + (f" ({t.get('exception')})" if t.get("exception") else ""))
            if done != last:
                last, changed = done, time.time()
                if t.get("size"):
                    progress(min(99.0, 100.0 * done / t["size"]))
            elif time.time() - changed > stall_after:
                cancel(user, tid)
                q = t.get("placeInQueue")
                raise RuntimeError(f"nothing arrived for {stall_after // 60} min ("
                                   + (f"number {q} in the uploader's queue" if q else
                                      "stuck in the uploader's queue" if not done else "transfer stopped")
                                   + ") - trying another source")
        elif time.time() - since > 60:
            raise RuntimeError("download failed: slskd lost the transfer")
        time.sleep(1.5)
    src = _local_file(name, t.get("size"), since)
    cancel(user, tid)                                   # finished: just clear it from slskd's list
    if not src:
        raise RuntimeError("download finished but the file wasn't found in slskd's downloads folder")
    os.makedirs(staging, exist_ok=True)
    dst = os.path.join(staging, name)
    shutil.move(src, dst)
    try:
        os.rmdir(os.path.dirname(src))
    except OSError:
        pass
    return dst


# ------------------------------------------------------------------ whole folders (releases)

AUDIO = {"wav", "flac", "aiff", "aif", "mp3", "m4a", "alac", "ogg", "opus", "aac", "wma", "ape", "wv"}


def _words(x):
    return [w for w in re.sub(r"[^\w]+", " ", (x or "").lower()).split() if len(w) > 1 or w.isdigit()]


def pick_folder(query, formats, pref, min_tracks, max_tracks, min_bitrate=0, banned=()):
    """Search for a release folder: -> (user, folder, [file dicts]) or None, plus how many folders were seen."""
    files, _ = search(query)
    _, parts = plain(query)
    need = _words(parts.get("album") or "") if parts else []
    artist = _words(parts.get("artist") or "") if parts else []
    groups = {}
    for f in files:
        if f["ext"] not in AUDIO or (formats and f["ext"] not in formats):
            continue
        if (f["user"] or "").lower() in banned:
            continue
        if min_bitrate and f["ext"] not in ("flac", "wav", "aiff", "aif", "alac", "ape", "wv") and (f["bitrate"] or 0) < min_bitrate:
            continue
        folder = f["path"].replace("\\", "/").rsplit("/", 1)[0]
        groups.setdefault((f["user"], folder), []).append(f)
    scored = []
    for (user, folder), fs in groups.items():
        low = folder.lower()
        if need and not all(w in _words(low) for w in need):
            continue
        n = len(fs)
        if n < min_tracks or (max_tracks and n > max_tracks):
            continue
        fmt_rank = min((pref.index(f["ext"]) if f["ext"] in pref else len(pref)) for f in fs)
        has_artist = all(w in _words(low) for w in artist) if artist else True
        u = fs[0]
        scored.append(((0 if u["free"] else 1), (0 if has_artist else 1), fmt_rank, u["queue"] or 0,
                       -(u["speed"] or 0), user, folder, fs))
    scored.sort(key=lambda x: x[:5])
    return (scored[0][5], scored[0][6], sorted(scored[0][7], key=lambda f: f["path"])) if scored else None, len(groups)


def download_folder(user, files, staging, handle, max_bytes=None, quiet_min=8, on_progress=None):
    """Fetch every file of a folder into staging; returns the paths that arrived."""
    since = time.time()
    total = sum(int(f.get("size") or 0) for f in files)
    if max_bytes and total > max_bytes:
        raise RuntimeError(f"folder is {total // 1_000_000} MB - over the {max_bytes // 1_000_000} MB limit")
    enqueue(user, [(f["path"], f.get("size")) for f in files])
    want = {f["path"] for f in files}
    last, changed, states = -1, time.time(), {}
    while True:
        if handle.stopped:
            for t in states.values():
                cancel(user, t["id"])
            raise RuntimeError("cancelled")
        d = api("GET", "/transfers/downloads/" + urllib.parse.quote(user, safe="")) or {}
        for dr in d.get("directories") or []:
            for t in dr.get("files") or []:
                if t.get("filename") in want:
                    states[t["filename"]] = t
        got = sum(t.get("bytesTransferred") or 0 for t in states.values())
        finished = [t for t in states.values() if (t.get("state") or "").startswith("Completed")]
        if on_progress and total:
            on_progress(min(99.0, 100.0 * got / total))
        if len(finished) == len(want):
            break
        if got != last:
            last, changed = got, time.time()
        elif time.time() - changed > quiet_min * 60:
            for t in states.values():
                if not (t.get("state") or "").startswith("Completed"):
                    cancel(user, t["id"])
            break
        time.sleep(2)
    os.makedirs(staging, exist_ok=True)
    out = []
    for path, t in states.items():
        if DONE_OK in (t.get("state") or ""):
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            src = _local_file(name, t.get("size"), since)
            if src:
                dst = os.path.join(staging, name)
                shutil.move(src, dst)
                out.append(dst)
        cancel(user, t["id"])
    return out


# ------------------------------------------------------------------ the extras sockseek can't do

def _norm_dir(p):
    return (p or "").replace("/", "\\").rstrip("\\").lower()


def unlock_state(user, folders):
    """Has this person unlocked these folders for you? Browses their whole share once.
    -> {folder: "open" (you can download it now) | "locked" (still friends only) | "gone" (not in their share)},
    or None if they couldn't be browsed (offline, or slskd not answering)."""
    r = api("GET", f"/users/{urllib.parse.quote(user, safe='')}/browse", timeout=180, retries=1)
    if not isinstance(r, dict):
        return None
    open_ = {_norm_dir(d.get("name")) for d in r.get("directories") or [] if d.get("files") or d.get("fileCount")}
    locked = {_norm_dir(d.get("name")) for d in r.get("lockedDirectories") or []}
    out = {}
    for f in folders:
        k = _norm_dir(f)
        out[f] = "open" if k in open_ else "locked" if k in locked else "gone"
    return out


def browse_folder(user, folder):
    """List one folder of a user's share: [file dicts] (needs the user online)."""
    r = api("POST", f"/users/{urllib.parse.quote(user, safe='')}/directory", {"directory": folder}, timeout=60) or []
    out = []
    for d in r if isinstance(r, list) else [r]:
        base = d.get("name") or folder
        for f in d.get("files") or []:
            fn = f.get("filename") or ""
            full = fn if ("\\" in fn or "/" in fn) else base.rstrip("\\") + "\\" + fn
            out.append({"user": user, "path": full, "ext": (f.get("extension") or os.path.splitext(fn)[1]).lower().lstrip("."),
                        "size": f.get("size"), "bitrate": f.get("bitRate"), "length": f.get("length")})
    return out


def user_info(user):
    """Their user info (the text people put rules in): {"description", "slots", "queue", "free"}."""
    r = api("GET", f"/users/{urllib.parse.quote(user, safe='')}/info", timeout=30) or {}
    return {"description": r.get("description") or "", "slots": r.get("uploadSlots"), "queue": r.get("queueLength"),
            "free": r.get("hasFreeUploadSlot")}


def message(user, text):
    api("POST", f"/conversations/{urllib.parse.quote(user, safe='')}", text)
