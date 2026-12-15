"""Keeps slskd logged in and sharing, whether or not Digger is open (run by macOS launchd, which restarts this
if it ever stops). This is the only thing that ever starts or stops slskd. Digger writes what it wants into
service.json; this:
  * runs slskd with those settings and restarts it if it stops (backing off if it keeps crashing),
  * restarts it only when the settings that slskd reads actually change,
  * logs it out while the Soulseek app is open (one account, one login) and back in when the app closes,
  * stays logged out while you've pressed Disconnect in Digger ("want": false),
  * keeps the Mac awake while slskd runs (the screen can still sleep),
  * keeps slskd.log from growing forever,
  * writes status.json so Digger can show what's going on.
Usage: slskd_service.py <slskd app dir>
"""
import json
import os
import signal
import subprocess
import sys
import time

APP_DIR = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/Music/Digger Library/slskd/app")
CONF = os.path.join(APP_DIR, "service.json")
STATUS = os.path.join(APP_DIR, "status.json")
APPS = ("SoulseekQt", "Soulseek")
LOG_MAX = 20_000_000                                       # slskd.log: keep one old copy of about this size


def log(msg):
    print(time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg, flush=True)


def app_open():
    for n in APPS:
        try:
            if subprocess.run(["pgrep", "-x", n], capture_output=True, timeout=5).returncode == 0:
                return True
        except Exception:
            pass
    return False


def read_conf():
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_status(st):
    try:
        tmp = STATUS + ".tmp"
        with open(tmp, "w") as f:
            json.dump(dict(st, at=time.time()), f)
        os.replace(tmp, STATUS)
    except OSError:
        pass


def trim(path):
    try:
        if os.path.getsize(path) > LOG_MAX:
            os.replace(path, path + ".old")
    except OSError:
        pass


class Runner:
    def __init__(self):
        self.proc = self.awake = self.logf = None
        self.started = None                                # (exe, env) it was started with
        self.since = None
        self.fails = []

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, conf):
        # this service is slskd's only owner: one left over from anything else (an older service, a crash)
        # would hold the port and the login, and a new one would just exit ("already running")
        subprocess.run(["pkill", "-f", conf["exe"]], capture_output=True)
        for _ in range(20):
            if subprocess.run(["pgrep", "-f", conf["exe"]], capture_output=True).returncode != 0:
                break
            time.sleep(0.5)
        else:
            subprocess.run(["pkill", "-9", "-f", conf["exe"]], capture_output=True)
            time.sleep(1)
        logp = conf.get("log") or os.path.join(APP_DIR, "slskd.log")
        trim(logp)
        self.logf = open(logp, "a", buffering=1)
        self.logf.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting slskd\n")
        env = dict(os.environ, **{k: str(v) for k, v in (conf.get("env") or {}).items()})
        # .NET's server garbage collector keeps a lot of memory per core; slskd ran out of it after hours of searches
        env.setdefault("DOTNET_gcServer", "0")
        env.setdefault("DOTNET_GCConserveMemory", "7")
        self.proc = subprocess.Popen([conf["exe"]], cwd=os.path.dirname(conf["exe"]), env=env, stdout=self.logf,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if conf.get("awake", True) and os.path.exists("/usr/bin/caffeinate"):
            try:
                self.awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(self.proc.pid)])
            except Exception:
                self.awake = None
        self.started = (conf["exe"], conf.get("env"))
        self.since = time.time()
        log(f"slskd started (pid {self.proc.pid})")

    def stop(self, why):
        if self.running():
            log(f"stopping slskd: {why}")
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.awake and self.awake.poll() is None:
            self.awake.terminate()
        if self.logf:
            self.logf.close()
        self.proc = self.awake = self.logf = None
        self.since = None


def server_state(conf):
    """slskd's own word on its Soulseek login ("Connected, LoggedIn" when all's well), or None if it doesn't answer."""
    import json as _json, urllib.request
    env = (conf or {}).get("env") or {}
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{env.get('SLSKD_HTTP_PORT', '5030')}/api/v0/server",
                                     headers={"X-API-Key": env.get("SLSKD_API_KEY", "")})
        d = _json.loads(urllib.request.urlopen(req, timeout=10).read())
        return "Connected, LoggedIn" if d.get("isLoggedIn") else (d.get("state") or "not logged in")
    except Exception:
        return None


STUCK_AFTER = 180          # seconds logged out before slskd is restarted
SILENT_AFTER = 600         # seconds not answering at all (it's slow while it scans the shares, so longer)


def main():
    import fcntl
    lockf = open(os.path.join(APP_DIR, "service.lock"), "w")
    try:                                                   # only ever one of these
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another copy of the service is already running - leaving it to that one")
        time.sleep(30)                                     # (launchd would restart an instant exit straight away)
        return
    r = Runner()
    stopping = []
    def on_term(*_):                                       # launchd is stopping us: take slskd down with us now
        stopping.append(1)
        if r.running():
            r.proc.terminate()
    signal.signal(signal.SIGTERM, on_term)
    log("service up")
    was_open = None
    bad_since, checked = None, 0
    me = os.path.abspath(__file__)
    born = os.path.getmtime(me)
    while not stopping:
        try:
            if os.path.getmtime(me) != born:              # Digger was updated: launchd starts the new copy of this file
                log("service updated: restarting it")
                if r.running():
                    r.stop("the service was updated")
                return
        except OSError:
            pass
        conf = read_conf()
        is_open = app_open() if (conf or {}).get("step_aside", True) else False
        if is_open != was_open:
            log("the Soulseek app is open: logging out" if is_open else "the Soulseek app is closed")
            was_open = is_open
        want = bool(conf and conf.get("want", True) and conf.get("exe") and not is_open)
        if not want:
            if r.running():
                r.stop("the Soulseek app is open" if is_open else "you disconnected in Digger")
        elif r.running() and (conf["exe"], conf.get("env")) != r.started:
            r.stop("settings changed")
            time.sleep(2)
            r.start(conf)
        elif not r.running():
            now = time.time()
            if r.proc is not None:                         # it stopped by itself
                log(f"slskd stopped (exit {r.proc.returncode}) - starting it again")
                r.fails = [t for t in r.fails if now - t < 600] + [now]
                r.proc = None
            if len(r.fails) >= 5:                          # crashing over and over: back off a while
                write_status({"app_open": is_open, "want": want, "running": False, "crashing": True})
                time.sleep(60)
                r.fails = r.fails[-2:]
            r.start(conf)
        # watchdog: slskd can get stuck "Disconnecting" from the Soulseek server and never log in again while its
        # process stays up (12 Dec: 50 minutes). Logged out, or not answering, for 3 minutes: restart it.
        if want and r.running() and time.time() - (r.since or 0) > 120 and time.time() - checked > 30:
            checked = time.time()
            st = server_state(conf)
            if st and "LoggedIn" in st:
                bad_since = None
            elif bad_since is None:
                bad_since = time.time()
            elif time.time() - bad_since > (STUCK_AFTER if st else SILENT_AFTER):
                r.stop(f"it's been stuck for {round((time.time() - bad_since) / 60)} minutes ({st or 'not answering'})")
                bad_since = None
                time.sleep(3)
                r.start(conf)
        elif not r.running():
            bad_since = None
        write_status({"app_open": is_open, "want": bool(conf and conf.get("want", True)), "running": r.running(),
                      "pid": r.proc.pid if r.running() else None, "since": r.since, "crashing": len(r.fails) >= 3})
        time.sleep(5)
    r.stop("service stopping")
    write_status({"app_open": False, "want": False, "running": False, "stopped": True})


if __name__ == "__main__":
    main()
