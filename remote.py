"""Phone as a remote: the phone sends commands, the Digger page on the Mac plays them.

The Mac page posts what it's playing (now()) and long-polls for commands (wait()); the phone posts commands
(send()) and polls now. A command goes to the page that's playing, else the Mac's own page seen most recently."""
import threading
import time

ALIVE = 30                      # a page that hasn't asked for commands in this long is gone
_cv = threading.Condition()
_pages = {}                     # page id -> (last seen, on this Mac itself)
_cmds = []                      # [{seq, to, cmd, ...}], last 50
_seq = 0
_now = {"at": 0, "page": None, "state": {}}

CMDS = {"toggle", "play", "pause", "next", "prev", "nextrec", "prevrec", "like", "seek", "track"}


def _alive(pid):
    p = _pages.get(pid)
    return bool(p and time.time() - p[0] < ALIVE)


def target(player=None):
    """The page commands go to: the one playing, else this Mac's newest page, else any newest page."""
    if player and _alive(player):
        return player
    live = [(local, seen, pid) for pid, (seen, local) in _pages.items() if time.time() - seen < ALIVE]
    return max(live)[2] if live else None


def send(body, player=None):
    global _seq
    cmd = str(body.get("cmd") or "")
    if cmd not in CMDS:
        raise ValueError("unknown command")
    with _cv:
        to = target(player)
        if not to:
            return {"ok": False, "error": "Digger isn't open on the Mac. Open it there, then try again."}
        _seq += 1
        c = {"seq": _seq, "to": to, "cmd": cmd}
        for k in ("album_id", "video_id", "t"):
            if k in body:
                c[k] = body[k]
        _cmds.append(c)
        del _cmds[:-50]
        _cv.notify_all()
    return {"ok": True}


def wait(pid, after, local, timeout=25):
    """Long-poll from a Mac page: -> {seq, cmds} for commands after `after` aimed at it. after<0: just the
    current seq, so a page that's just opened doesn't replay old commands."""
    pid = str(pid or "")[:40]
    end = time.time() + timeout
    with _cv:
        _pages[pid] = (time.time(), bool(local))
        if after < 0:
            return {"seq": _seq, "cmds": []}
        while True:
            mine = [c for c in _cmds if c["seq"] > after and c["to"] == pid]
            left = end - time.time()
            if mine or left <= 0:
                _pages[pid] = (time.time(), bool(local))
                return {"seq": _seq, "cmds": mine}
            _cv.wait(min(left, 5))
            _pages[pid] = (time.time(), bool(local))


def set_now(pid, state):
    with _cv:
        _now.update(at=time.time(), page=str(pid or "")[:40], state=state if isinstance(state, dict) else {})


def now(player=None):
    with _cv:
        mac = target(player)
        return {"mac": bool(mac), "state": _now["state"] if mac and _now["page"] == mac else {}, "age": time.time() - _now["at"]}
