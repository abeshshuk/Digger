"""Your Soulseek connection: what's shared, whether you're online, and the background service that runs slskd.

One owner: the background service (slskd_service.py, run by launchd on a Mac) is the only thing that starts or
stops slskd. Digger never does. It writes what it wants (online or not, what to share) into service.json with
apply(), and reads back how things stand with status(). Quitting or restarting Digger doesn't touch slskd, so
sharing carries on.

The shared-folder list only changes when you change it in Settings, or when a drive is plugged in or
unplugged (and stays that way for a minute), so slskd isn't restarted, and doesn't rescan, for nothing."""
import hashlib
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import threading
import time

import paths
import slskd_backend as sb

LABEL = "local.digger.slskd"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
CONF = os.path.join(sb.APP_DIR, "service.json")
STATUS = os.path.join(sb.APP_DIR, "status.json")
HERE = os.path.dirname(os.path.abspath(__file__))
MAC = sys.platform == "darwin"
SKIP = (".slskd", ".staging", "_To check", "Needs you", "Check")             # never shared: Digger's working folders

_lock = threading.Lock()
_last = {"shares": None, "seen": None, "seen_at": 0}
_cache = {"at": 0, "val": None, "shares_at": 0, "shares": None}
ERROR = {"text": None}
FALLBACK = {"on": False}       # macOS wouldn't run the background service, so Digger runs it: sharing stops with Digger


# ------------------------------------------------------------------ what's shared

def _present(d):
    """Is this folder there? A folder on an external drive counts as missing only when the drive isn't mounted
    (a drive that's slow to wake still counts), so the list doesn't flicker."""
    if d.startswith("/Volumes/"):
        vol = "/".join(d.split("/")[:3])
        if not os.path.ismount(vol):
            return False
    return os.path.isdir(d)


def share_dirs(s, root):
    """slskd's share list: your download folder plus the folders you list in Settings → Soulseek, without
    Digger's working folders. Two folders with the same name ("Music 2" on two drives) get their drive's name."""
    if not s.get("share", True):
        return []
    cand = [root] + [os.path.expanduser(d.strip()) for d in (s.get("share_extra") or "").split("\n") if d.strip()]
    dirs = []
    for d in cand:
        d = os.path.normpath(d)
        if d in dirs or not _present(d):
            continue
        if any(d.startswith(x + os.sep) for x in dirs):
            continue                                       # already inside a shared folder
        dirs = [x for x in dirs if not x.startswith(d + os.sep)] + [d]
    count = {}
    for d in dirs:
        count[os.path.basename(d)] = count.get(os.path.basename(d), 0) + 1
    out = []
    for d in dirs:
        base = os.path.basename(d)
        if count[base] > 1:
            where = d.split(os.sep)[2] if d.startswith("/Volumes/") else os.path.basename(os.path.dirname(d)) or "root"
            out.append(f"[{base} ({where})]{d}")
        else:
            out.append(d)
    if out:
        out += ["!" + os.path.join(root, x) for x in SKIP]
    return out


# ------------------------------------------------------------------ the service

def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_conf(cfg):
    os.makedirs(sb.APP_DIR, exist_ok=True)
    tmp = CONF + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)          # it holds your Soulseek login
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, CONF)


def _server_ip(host="vps.slsknet.org"):
    """The server's IPv4 address: slskd can hang trying IPv6 first on some home networks."""
    try:
        return socket.getaddrinfo(host, 2271, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError:
        return host


def _env(login, root, port, shares, prev):
    dl, inc = os.path.join(root, ".slskd", "downloads"), os.path.join(root, ".slskd", "incomplete")
    for d in (dl, inc):
        os.makedirs(d, exist_ok=True)
    env = dict(SLSKD_APP_DIR=sb.APP_DIR, SLSKD_HTTP_PORT=str(sb.PORT), SLSKD_HTTP_IP_ADDRESS="127.0.0.1",
               SLSKD_NO_HTTPS="true", SLSKD_API_KEY=sb.key(),
               SLSKD_USERNAME="digger", SLSKD_PASSWORD=sb._secret("web_password", 16),
               SLSKD_SLSK_USERNAME=login["username"], SLSKD_SLSK_PASSWORD=login["password"],
               # keep the address in use, so slskd isn't restarted just because a lookup gave another one
               SLSKD_SLSK_ADDRESS=(prev or {}).get("SLSKD_SLSK_ADDRESS") or _server_ip(), SLSKD_SLSK_PORT="2271",
               SLSKD_SLSK_LISTEN_PORT=str(int(port or 49998)),
               SLSKD_DOWNLOADS_DIR=dl, SLSKD_INCOMPLETE_DIR=inc,
               # the share list is kept between restarts and rescanned once a day (new downloads get added)
               SLSKD_SHARED_DIR=";".join(shares), SLSKD_SHARE_CACHE_RETENTION="1440",
               SLSKD_NO_VERSION_CHECK="true", SLSKD_REMOTE_CONFIGURATION="false")
    if os.path.exists(os.path.join(sb.HOME, "debug")):         # touch <Digger Library>/slskd/debug for verbose logs
        env.update(SLSKD_SLSK_DIAG_LEVEL="Debug", SLSKD_DEBUG="true")
    return env


def _service_args(direct=False):
    script = os.path.join(HERE, "slskd_service.py")
    args = [os.path.realpath(sys.executable), script, sb.APP_DIR]
    if direct or not MAC:
        return args
    # launchd starts it through Apple's own /bin/sh: macOS refused to launch the python.org Python directly as a
    # background job (exit 78, EX_CONFIG) even with its background permission on; a shell it always allows
    return ["/bin/sh", "-c", 'exec "$0" "$@"'] + args


def _launchctl(*a):
    return subprocess.run(["launchctl", *a], capture_output=True, text=True, timeout=20)


def _ensure_service(log):
    """Install / refresh the launchd job. Its plist carries a fingerprint of slskd_service.py, so a new
    version of the service is picked up (launchd keeps running the old one otherwise)."""
    script = os.path.join(HERE, "slskd_service.py")
    try:
        tag = hashlib.sha1(open(script, "rb").read()).hexdigest()[:12]
    except OSError:
        tag = "?"
    if not MAC:                                             # elsewhere (tests): run it as a child of Digger
        p = _ensure_service.__dict__.get("proc")
        st = _read(STATUS) or {}
        if (p is None or p.poll() is not None) and time.time() - (st.get("at") or 0) > 15:
            logf = open(paths.data("slskd-service.log"), "a")
            _ensure_service.proc = subprocess.Popen(_service_args(), stdout=logf, stderr=subprocess.STDOUT,
                                                    stdin=subprocess.DEVNULL, start_new_session=True)
        return
    plist = {"Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "ProgramArguments": _service_args(),
             "EnvironmentVariables": {"DIGGER_SERVICE_VERSION": tag},
             "StandardOutPath": paths.data("slskd-service.log"), "StandardErrorPath": paths.data("slskd-service.log")}
    data = plistlib.dumps(plist)
    if _ensure_service.__dict__.get("done") == data and time.time() - ((_read(STATUS) or {}).get("at") or 0) < 60:
        return                                              # set up already and it's alive
    try:
        old = open(PLIST, "rb").read()
    except OSError:
        old = None
    pr = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    loaded = pr.returncode == 0
    if old == data and loaded:
        stale = time.time() - ((_read(STATUS) or {}).get("at") or 0) > 60
        if not stale:
            _ensure_service.done = data
            _ensure_service.tries = 0
            p = _ensure_service.__dict__.get("proc")
            FALLBACK["on"] = bool(p and p.poll() is None)
            if not FALLBACK["on"] and "state = running" in pr.stdout:
                try:
                    os.remove(paths.data("slskd-launchd-refuses"))   # macOS runs it again
                except OSError:
                    pass
            return
        if time.time() - _ensure_service.__dict__.get("kicked", 0) < 120:
            return                                          # give the last attempt time to work
        # launchd has the job but it isn't running (it stopped and launchd hasn't brought it back). Try, in turn:
        # kickstart it; take it out of launchd and put it back; then run it from Digger itself.
        import re as _re
        why = "; ".join(dict.fromkeys(m.group(0).strip() for m in _re.finditer(
            r"^\s*(state|last exit code|last exit reason|runs|program|spawn type|stdout path)\s*=.*$", pr.stdout, _re.M)))[:400]
        n = _ensure_service.__dict__.get("tries", 0)
        if os.path.exists(paths.data("slskd-launchd-refuses")):
            n = max(n, 2)                                 # macOS refused before: go straight to running it here
        _ensure_service.kicked, _ensure_service.tries = time.time(), n + 1
        if n == 0:
            r = _launchctl("kickstart", "-k", f"gui/{os.getuid()}/{LABEL}")
            log("Soulseek: the background sharing service wasn't running - starting it again"
                + (f" (launchd: {why})" if why else "") + (f" - kickstart said: {(r.stderr or r.stdout).strip()[:200]}" if r.returncode else ""))
        elif n == 1:
            _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
            time.sleep(3)
            r = _launchctl("bootstrap", f"gui/{os.getuid()}", PLIST)
            log("Soulseek: the sharing service still wouldn't start - registered it with macOS again"
                + (f" (launchd: {why})" if why else "") + (f" - bootstrap said: {(r.stderr or r.stdout).strip()[:200]}" if r.returncode else ""))
        else:
            p = _ensure_service.__dict__.get("proc")
            if p is None or p.poll() is not None:
                logf = open(paths.data("slskd-service.log"), "a")
                _ensure_service.proc = subprocess.Popen(_service_args(direct=True), stdout=logf, stderr=subprocess.STDOUT,
                                                        stdin=subprocess.DEVNULL, start_new_session=True)
                FALLBACK["on"] = True
                open(paths.data("slskd-launchd-refuses"), "w").write(why or "refused")
                log("Soulseek: macOS won't start the sharing service (" + (why or "no reason given") +
                    ") - running it from Digger instead, so you share while Digger is open")
        return
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    with open(PLIST, "wb") as f:
        f.write(data)
    if loaded:
        _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
        time.sleep(3)
    # none outside it: an old copy of the service (one Digger ran itself) would keep the lock and the login
    subprocess.run(["pkill", "-f", os.path.join(HERE, "slskd_service.py")], capture_output=True)
    subprocess.run(["pkill", "-f", os.path.join(sb.BIN_DIR, "slskd")], capture_output=True)
    r = _launchctl("bootstrap", f"gui/{os.getuid()}", PLIST)
    if r.returncode != 0 and _launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode != 0:
        raise RuntimeError("couldn't start the background sharing service: " + (r.stderr or r.stdout).strip()[:200])
    _ensure_service.done = data
    log("Soulseek: the background sharing service is " + ("updated" if old else "set up") +
        " (it keeps you logged in and sharing when Digger is closed)")


def apply(s, login, root, log=print, force_shares=False):
    """Tell the service what you want: online unless you disconnected, sharing what Settings says.
    A change in the share list from a drive coming or going only counts once it's held for a minute."""
    sb.STATE["root"] = root                                  # where slskd's finished downloads land
    with _lock:
        try:
            if not sb.exe():
                sb.install(log)
            if not login.get("username") or not login.get("password"):
                raise RuntimeError("no Soulseek username/password (Settings → Soulseek)")
            prev = _read(CONF) or {}
            shares = share_dirs(s, root)
            old = (prev.get("env") or {}).get("SLSKD_SHARED_DIR")
            if old is not None and ";".join(shares) == old:
                _last.update(seen=None)
            elif old is not None and not force_shares:
                t = time.time()
                if _last["seen"] != shares:
                    _last.update(seen=shares, seen_at=t)
                if t - _last["seen_at"] < 60:
                    shares = old.split(";") if old else []          # not settled yet: keep what's shared
                else:
                    log("Soulseek: your shared folders changed (a drive came or went) - updating what's shared")
            env = _env(login, root, s.get("listen_port"), shares, prev.get("env"))
            cfg = {"want": not s.get("offline"), "exe": sb.exe(), "env": env, "log": paths.data("slskd.log"),
                   "awake": True, "step_aside": bool(s.get("app_pause", True))}
            if cfg != prev:
                _write_conf(cfg)
                _cache["at"] = 0
            _ensure_service(log)
            ERROR["text"] = None
        except Exception as e:
            ERROR["text"] = str(e)
            log("Soulseek: " + str(e))


def folders(s, root):
    """For Settings: each folder you share (download folder first), with its drive, whether it's there right now,
    and how many files slskd shares from it."""
    counts = {}
    try:
        j = sb.api("GET", "/shares", timeout=5, retries=1) or {}
        for v in (j.values() if isinstance(j, dict) else [j]):
            for sh in (v if isinstance(v, list) else []):
                if isinstance(sh, dict) and sh.get("localPath") and not sh.get("isExcluded"):
                    counts[os.path.normpath(sh["localPath"])] = sh.get("files")
    except Exception:
        pass
    out, seen = [], set()
    for i, d in enumerate([root] + [os.path.expanduser(x.strip()) for x in (s.get("share_extra") or "").split("\n") if x.strip()]):
        d = os.path.normpath(d)
        if d in seen:
            continue
        seen.add(d)
        drive = d.split(os.sep)[2] if d.startswith("/Volumes/") else "This Mac"
        out.append({"path": d, "name": "Digger downloads" if i == 0 else os.path.basename(d) or d, "drive": drive,
                    "present": _present(d), "files": counts.get(d), "downloads": i == 0})
    return out


def shared_now():
    """The folders slskd is set to share (without the exclusions), from service.json."""
    v = ((_read(CONF) or {}).get("env") or {}).get("SLSKD_SHARED_DIR") or ""
    return [re.sub(r"^\[[^\]]*\]", "", d) for d in v.split(";") if d and not d.startswith("!")]


def _share_counts():
    if time.time() - _cache["shares_at"] < 30:
        return _cache["shares"]
    files = folders = None
    scanning = False
    ok = False
    try:
        j = sb.api("GET", "/shares", timeout=8, retries=1) or {}
        ok = True
        for v in (j.values() if isinstance(j, dict) else [j]):
            for sh in (v if isinstance(v, list) else []):
                if isinstance(sh, dict) and sh.get("files") is not None:
                    files = (files or 0) + int(sh.get("files") or 0)
                    if sh.get("directories") is not None:
                        folders = (folders or 0) + int(sh.get("directories") or 0)
        try:
            st = sb.api("GET", "/application", timeout=5, retries=1) or {}
            sh = st.get("shares") or {}
            scanning = bool(sh.get("scanning") or sh.get("scanPending"))
            if sh.get("files") is not None and not files:
                files, folders = int(sh.get("files") or 0), sh.get("directories")
        except Exception:
            pass
    except Exception:
        pass
    if not ok and _cache["shares"]:                      # slskd too busy to answer: keep the last good count
        return _cache["shares"]
    _cache.update(shares_at=time.time(), shares=(files, folders, scanning))
    return _cache["shares"]


_SCAN_RE = re.compile(rb"Scanned (\d+)% of shared directories|(Shares scanned successfully|Share cache loaded|"
                      rb"Share cache successfully restored|Failed to scan|Share scan cancelled)|"
                      rb"(Enumerating shared directories|Starting shared file scan)")


def scan_progress():
    """Is slskd reading your shared folders right now, and how far through? From the end of its log (works even
    while slskd is too busy to answer). -> None, or a percentage 0-100."""
    try:
        with open(paths.data("slskd.log"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            tail = f.read()
    except OSError:
        return None
    last = None
    for m in _SCAN_RE.finditer(tail):
        last = m
    if not last or last.group(2):
        return None
    return int(last.group(1)) if last.group(1) else 0


def status(s=None):
    """One answer to "how's Soulseek?": state is
         app      - the Soulseek app is open, so it has the login (Digger steps aside)
         off      - you disconnected Digger
         starting - the service is starting slskd / logging in
         scanning - logged in, still reading your shared folders
         online   - logged in and sharing
         error    - something's wrong (text says what)
    plus files/folders shared, and the folders."""
    if time.time() - _cache["at"] < 4 and _cache["val"]:
        return _cache["val"]
    conf, st = _read(CONF) or {}, _read(STATUS) or {}
    fresh = time.time() - (st.get("at") or 0) < 30
    names = ", ".join(os.path.basename(d.rstrip("/")) or d for d in shared_now())
    files = folders = None
    if fresh and st.get("app_open"):
        val = {"state": "app", "text": "The Soulseek app is open: it has your login, so it does the sharing"}
    elif conf and not conf.get("want", True):
        val = {"state": "off", "text": "Disconnected (your choice): not logged in, not sharing"}
    elif ERROR["text"]:
        val = {"state": "error", "text": ERROR["text"]}
    elif not fresh and MAC:
        val = {"state": "starting", "text": "Waiting for the background sharing service"}
    elif fresh and st.get("crashing"):
        val = {"state": "error", "text": "slskd keeps stopping - see slskd.log in your Digger Library"}
    else:
        pct = scan_progress()
        try:
            srv = sb.api("GET", "/server", timeout=6, retries=1) or {}
        except Exception:
            srv = {}
        good = _cache.get("good")
        if not srv and good and time.time() - good["at"] < 300 and fresh and st.get("running") and pct is None:
            # slskd didn't answer in time (busy with lots of transfers): it's still running and nothing says
            # it logged out, so it's still online and sharing - don't flip to "not sharing" over a slow reply
            _cache.update(at=time.time(), val=good["val"])
            return good["val"]
        if not srv.get("isLoggedIn"):
            val = {"state": "scanning" if pct is not None else "starting",
                   "text": f"Reading your shared folders: {pct}%" if pct is not None else "Logging in to Soulseek"}
        else:
            files, folders, scanning = _share_counts() or (None, None, False)
            if pct is not None and not files:
                val = {"state": "scanning", "text": f"Logged in, reading your shared folders: {pct}% - Soulseek downloads "
                                                    "start once you're sharing"}
            elif not names:
                val = {"state": "online", "text": "Logged in, but sharing nothing (Settings → Soulseek)"}
            elif files and not scanning:
                val = {"state": "online", "text": f"Sharing {names} ({files:,} files" + (f" in {folders:,} folders)" if folders else ")")}
            elif files:
                val = {"state": "online", "text": f"Sharing {files:,} files from {names} (checking for new ones"
                                                  + (f": {pct}%)" if pct is not None else ")")}
            else:
                val = {"state": "scanning", "text": f"Logged in, reading {names} - Soulseek downloads start once you're sharing"}
    val.update(files=files, folders=folders, dirs=shared_now(), progress=scan_progress() if val["state"] in ("scanning", "online") else None)
    if FALLBACK["on"] and val["state"] in ("online", "scanning"):
        val["text"] += " - only while Digger is open (macOS won't run it in the background)"
        val["fallback"] = True
    _cache.update(at=time.time(), val=val)
    if val["state"] == "online" and files:
        _cache["good"] = {"at": time.time(), "val": val}
    return val


def online():
    return status()["state"] in ("online", "scanning")


def sharing():
    st = status()
    return st["state"] == "online" and bool(st.get("files"))


def held():
    """Digger's Soulseek downloads wait: the Soulseek app has the login, or you disconnected."""
    return status()["state"] in ("app", "off")


def version():
    try:
        return sb.api("GET", "/application/version", retries=1) or ""
    except Exception:
        return ""
