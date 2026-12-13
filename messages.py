"""Soulseek private messages, read from slskd's own message store (so they're there even while Digger is
logged out), with what you were downloading from each person alongside. Replies go through slskd."""
import calendar
import json
import os
import re
import sqlite3
import time

import slskd_backend

SCHEMA = "CREATE TABLE IF NOT EXISTS dg_msg_read (user TEXT PRIMARY KEY, at TEXT)"
APP_LOGS = os.path.expanduser("~/Soulseek Chat Logs/Users")      # the Soulseek app's chat history, one file per person
_LINE = re.compile(r"^\[(\w{3} +\d{1,2} +\d{1,2}:\d{2}:\d{2} +[ap]m)\]\[([^\]]*)\] ?(.*)$", re.I)


def _app_log(user):
    """Messages with this person from the Soulseek app's own log (both ways), oldest first."""
    p = os.path.join(APP_LOGS, user + ".log")
    out = []
    try:
        lines = open(p, encoding="utf-8", errors="ignore").read().splitlines()
    except OSError:
        return out
    year = time.localtime().tm_year
    for ln in lines:
        m = _LINE.match(ln)
        if not m:
            if out and ln.strip():                       # a message that ran onto the next line
                out[-1]["text"] += "\n" + ln
            continue
        try:
            t = time.mktime(time.strptime(f"{year} {re.sub(' +', ' ', m.group(1))}", "%Y %b %d %I:%M:%S %p"))
            if t > time.time() + 86400:                   # the log has no year: a December line read in January
                t = time.mktime(time.strptime(f"{year - 1} {re.sub(' +', ' ', m.group(1))}", "%Y %b %d %I:%M:%S %p"))
        except ValueError:
            continue
        out.append({"at": int(t), "in": m.group(2) == user, "text": m.group(3), "via": "app"})
    return out


def _app_users():
    try:
        return [f[:-4] for f in os.listdir(APP_LOGS) if f.endswith(".log")]
    except OSError:
        return []


def _merge(a, b):
    """slskd's and the app's copies of a conversation, with the same message only once."""
    out = sorted(a + b, key=lambda m: m["at"] or 0)
    keep = []
    for m in out:
        if any(k["text"].strip() == m["text"].strip() and k["in"] == m["in"] and abs((k["at"] or 0) - (m["at"] or 0)) < 180
               for k in keep[-6:]):
            continue
        keep.append(m)
    return keep


def _db():
    p = os.path.join(slskd_backend.APP_DIR, "data", "messaging.db")
    if not os.path.isfile(p):
        return None
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)


def _epoch(ts):
    """slskd keeps times as 'YYYY-MM-DD HH:MM:SS[.ffff]' in UTC."""
    try:
        return calendar.timegm(time.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return None


def _read_marks(c):
    return {u: a for u, a in c.execute("SELECT user, at FROM dg_msg_read")}


def unread_total(c):
    m = _db()
    if not m:
        return 0
    try:
        marks = _read_marks(c)
        n = 0
        for user, ts in m.execute("SELECT Username, Timestamp FROM PrivateMessages WHERE Direction=1"):
            if ts > marks.get(user, ""):
                n += 1
        return n
    except Exception:
        return 0
    finally:
        m.close()


def tried_from(c, user):
    """Downloads you got, or tried to get, from this person (most recent first)."""
    out = []
    like = f"%{user}: %"
    for r in c.execute("""SELECT q.id, q.status, q.kind, q.user, q.file, q.log, q.updated, a.artist, a.title rtitle,
                                 COALESCE(l.title, y.title) vtitle
                          FROM dg_queue q LEFT JOIN albums a ON a.discogs_release_id=q.album_id
                          LEFT JOIN dg_video_label l ON l.album_id=q.album_id AND l.video_id=q.video_id
                          LEFT JOIN youtube_videos y ON y.id=q.video_id
                          WHERE q.user=? OR q.log LIKE ? ORDER BY q.updated DESC LIMIT 40""", (user, like)):
        files, what = [], []
        for line in json.loads(r["log"] or "[]"):
            for verb in ("trying", "rejected"):
                if line.startswith(f"{verb} {user}: "):
                    f = line.split(": ", 1)[1]
                    if f not in files:
                        files.append(f)
                    what.append(verb)
        if r["user"] == user and r["file"] and r["file"] not in files:
            files.append(r["file"])
        if not files:
            continue
        out.append({"id": r["id"], "status": r["status"], "artist": r["artist"],
                    "title": r["vtitle"] if r["kind"] == "track" else r["rtitle"],
                    "files": [f.replace("\\", "/").split("/")[-1] for f in files][-3:],
                    "rejected": "rejected" in what, "updated": r["updated"]})
    return out


def conversations(c):
    m = _db()
    convs = {}
    try:
        marks = _read_marks(c)
        for user, ts, d, text in (m.execute if m else (lambda *a: []))("""SELECT Username, Timestamp, Direction, Message FROM PrivateMessages
                                              ORDER BY Timestamp"""):
            v = convs.setdefault(user, {"user": user, "n": 0, "unread": 0})
            v.update(last=text or "", last_at=_epoch(ts), last_in=d == 1)
            v["n"] += 1
            v["n_in"] = v.get("n_in", 0) + (d == 1)
            if d == 1 and ts > marks.get(user, ""):
                v["unread"] += 1
    except AttributeError:
        pass                                              # no slskd message store yet
    finally:
        if m:
            m.close()
    for user in _app_users():                             # conversations you had in the Soulseek app
        msgs = _app_log(user)
        if not msgs:
            continue
        v = convs.setdefault(user, {"user": user, "n": 0, "unread": 0})
        v["n"] += len(msgs)
        v["n_in"] = v.get("n_in", 0) + sum(1 for x in msgs if x["in"])
        if (msgs[-1]["at"] or 0) >= (v.get("last_at") or 0):
            v.update(last=msgs[-1]["text"], last_at=msgs[-1]["at"], last_in=msgs[-1]["in"])
    bans = {b["user"]: b for b in banned_list(c)}
    for u, b in bans.items():                          # banned you but never wrote: still listed, so you can ask
        convs.setdefault(u, {"user": u, "n": 0, "unread": 0, "last": "", "last_at": b["at"], "last_in": True})
    out = sorted(convs.values(), key=lambda v: v.get("last_at") or 0, reverse=True)
    asks = all_asks()
    for v in out:
        v["tried"] = len(tried_from(c, v["user"]))
        if v["user"] in asks:
            v["ask"] = asks[v["user"]][-1]["word"]
        if v["user"] in bans:
            v["banned"] = bans[v["user"]]
    return {"convs": out, "unread": sum(v["unread"] for v in out), "store": True}


def thread(c, user):
    m = _db()
    msgs, last = [], ""
    if m:
        try:
            for ts, d, text in m.execute("""SELECT Timestamp, Direction, Message FROM PrivateMessages WHERE Username=?
                                            ORDER BY Timestamp""", (user,)):
                msgs.append({"at": _epoch(ts), "in": d == 1, "text": text or ""})
                last = max(last, ts)
        finally:
            m.close()
    if last:                                              # opening it marks it read (in Digger)
        c.execute("INSERT OR REPLACE INTO dg_msg_read VALUES (?, ?)", (user, last))
        c.commit()
    ban = next((b for b in banned_list(c) if b["user"] == user), None)
    merged = _merge(msgs, _app_log(user))
    for x in merged:
        if x["in"]:
            w = asked_word(x["text"])
            if w:
                x["ask"] = w
    _ASKS["at"] = 0                                       # recheck after you reply
    return {"user": user, "messages": merged, "downloads": tried_from(c, user), "banned": ban,
            "asks": pending_asks(user, merged)}


_SENT = {}                       # (user, words) -> when, for messages sent this run (before slskd has stored them)
_LAST = {"at": 0}
SEND_GAP = 15                    # the server bans you for flooding private chat


def _same(t):
    return re.sub(r"\s+", " ", (t or "").strip().lower())


def already_sent(user, text):
    """True if you've sent this person exactly this message before (from Digger or the Soulseek app)."""
    want = _same(text)
    if (user, want) in _SENT:
        return True
    m = _db()
    if m:
        try:
            for (msg,) in m.execute("SELECT Message FROM PrivateMessages WHERE Username=? AND Direction=0", (user,)):
                if _same(msg) == want:
                    return True
        except sqlite3.Error:
            pass
        finally:
            m.close()
    return any(not x["in"] and _same(x["text"]) == want for x in _app_log(user))


def send(user, text):
    text = (text or "").strip()
    if not user or not text:
        return {"error": "nothing to send"}
    if already_sent(user, text):
        return {"error": f"You've already sent {user} this exact message - not sent again", "duplicate": True}
    wait = SEND_GAP - (time.time() - _LAST["at"])
    if wait > 0:
        return {"error": f"Wait {int(wait) + 1} s before the next message - sending too fast gets you banned from Soulseek"}
    if not slskd_backend.ok():
        return {"error": "Digger isn't logged in to Soulseek right now (the Soulseek app is open, or you disconnected). "
                         "Reply from the Soulseek app, or connect Digger first."}
    try:
        slskd_backend.message(user, text)
    except Exception as e:
        return {"error": f"couldn't send: {str(e)[:150]}"}
    _SENT[(user, _same(text))] = _LAST["at"] = time.time()
    return {"ok": True}


# only messages that say you ARE banned now (not "share or you may be banned" warnings)
_BAN = re.compile(r"\b(you (are|have been|were|got|'re)|you're|you've been|you'?ve been) (now )?(banned|blocked)\b|"
                  r"\bbanned until\b|\bwill be unbanned\b|\bsorry,? but you have been banned\b|"
                  # other languages: es/pt "lo/te bloqueo", "estás bloqueado/baneado"; fr "bloqué/banni"; de "gesperrt/gebannt"; it "bloccato/bannato"
                  r"\b(lo|te|le|vos) (bloqueo|bloqueé|he bloqueado|baneo|baneé)\b|\b(est[aá]s|fuiste|has sido|voc[eê] (est[aá]|foi)) (bloquead[oa]|banead[oa]|banid[oa])\b|"
                  r"\b(tu es|vous [eê]tes|t'es) (bloqu[eé]e?|banni?e?)\b|\bdu bist (gesperrt|gebannt|geblockt|blockiert)\b|\b(sei|sei stato) (bloccato|bannato)\b", re.I)
# warnings about sharing ("share or you'll be banned", leech detectors)
_WARN = re.compile(r"leech|\byou(?:'re| are)?\b[^.!?\n]{0,40}\b(banned|blocked|not sharing|don'?t share|aren'?t sharing|share nothing|sharing nothing)\b|"
                   r"\byour shares? (is |are )?(empty|small|tiny|nothing|hidden|too small)\b|"
                   r"\b(not sharing|aren't sharing|don'?t share|no share|empty share|share (some|more|something|any|files|a folder)|"
                   r"please (be kind and )?share|consider sharing|sharing is caring)\b|"
                   r"\b(no compart\w*|comparte\w*\s+(algo|archivos|m[aá]s|tus)|compartilh\w+\s+(algo|arquivos|mais)|partage[sz]?\s+(rien|quelque|plus|tes)|"
                   r"teil(st|e)\s+(nichts|mehr|etwas)|condividi\w*\s+(qualcosa|di pi[uù]|niente))\b", re.I)
_BAN_CACHE = {"at": 0, "ev": {}}
UNBAN_SCHEMA = "CREATE TABLE IF NOT EXISTS dg_unbanned (user TEXT PRIMARY KEY, at REAL)"


def ban_evidence():
    """Who has banned you, with when and why: their Soulseek client turned a download down with "Banned"
    (slskd's transfer records), or they told you you're banned. Warnings ("share or you'll be banned") don't count.
    {user: {"at": epoch, "why": text}}, refreshed once a minute."""
    if time.time() - _BAN_CACHE["at"] < 60:
        return _BAN_CACHE["ev"]
    ev = {}

    def add(user, at, why, kind="banned"):
        # a ban outranks a warning; otherwise the latest wins
        old = ev.get(user)
        if not user or (old and old["kind"] == "banned" and kind == "warned"):
            return
        if not old or (old["kind"] == "warned" and kind == "banned") or (at or 0) >= (old["at"] or 0):
            ev[user] = {"at": at or 0, "why": why, "kind": kind}
    p = os.path.join(slskd_backend.APP_DIR, "data", "transfers.db")
    if os.path.isfile(p):
        try:
            t = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
            for u, at, fn in t.execute("""SELECT Username, MAX(COALESCE(EndedAt, RequestedAt)), Filename FROM Transfers
                                          WHERE Exception LIKE '%Banned%' GROUP BY Username"""):
                add(u, _epoch(at), "turned down a download: " + str(fn or "").replace("\\", "/").split("/")[-1])
            t.close()
        except Exception:
            pass
    m = _db()
    if m:
        try:
            for user, ts, text in m.execute("SELECT Username, Timestamp, Message FROM PrivateMessages WHERE Direction=1"):
                if text and _BAN.search(text):
                    add(user, _epoch(ts), "said: " + text[:200])
                elif text and _WARN.search(text):
                    add(user, _epoch(ts), "warned: " + text[:200], "warned")
        except Exception:
            pass
        finally:
            m.close()
    for user in _app_users():
        for x in _app_log(user):
            if x["in"] and _BAN.search(x["text"] or ""):
                add(user, x["at"], "said: " + x["text"][:200])
            elif x["in"] and _WARN.search(x["text"] or ""):
                add(user, x["at"], "warned: " + x["text"][:200], "warned")
    _BAN_CACHE.update(at=time.time(), ev=ev)
    return ev


PEER_SCHEMA = "CREATE TABLE IF NOT EXISTS dg_peers (user TEXT PRIMARY KEY, kind TEXT, at REAL, why TEXT)"
_PEERS = {"ev": None}


def peers(c):
    """Everyone who's banned or warned you, kept in Digger's own database (so it survives slskd or the app's chat
    logs being cleared): {user: {"at", "why", "kind"}}. New evidence is added as it turns up."""
    ev = ban_evidence()
    if not _PEERS.get("checked"):                      # recheck saved ones against today's patterns (false alarms go)
        _PEERS["checked"] = True
        for u, k, why in c.execute("SELECT user, kind, why FROM dg_peers").fetchall():
            text = (why or "").split(": ", 1)[-1]
            if (why or "").startswith("said: ") and not _BAN.search(text):
                c.execute("DELETE FROM dg_peers WHERE user=?", (u,))
            elif (why or "").startswith("warned: ") and not _WARN.search(text) and not _BAN.search(text):
                c.execute("DELETE FROM dg_peers WHERE user=?", (u,))
        c.commit()
    if ev is not _PEERS["ev"]:
        old = {u: (k, a) for u, k, a in c.execute("SELECT user, kind, at FROM dg_peers")}
        for u, e in ev.items():
            o = old.get(u)
            if o and (o[0] == "banned" and e["kind"] == "warned" or (o[1] or 0) >= (e["at"] or 0) and o[0] == e["kind"]):
                continue
            c.execute("INSERT OR REPLACE INTO dg_peers VALUES (?,?,?,?)", (u, e["kind"], e["at"], e["why"]))
        c.commit()
        _PEERS["ev"] = ev
    return {u: {"kind": k, "at": a, "why": w} for u, k, a, w in c.execute("SELECT user, kind, at, why FROM dg_peers")}


def banned_by(c=None):
    """People who've banned or warned you, and you haven't since marked as sorted: Digger won't download from them."""
    ev = ban_evidence() if c is None else peers(c)
    cleared = {}
    if c is not None:
        cleared = {u: a for u, a in c.execute("SELECT user, at FROM dg_unbanned")}
    return {u for u, e in ev.items() if not (u in cleared and cleared[u] >= (e["at"] or 0))}


def set_unbanned(c, user, on=True):
    """You've messaged them and they've unbanned you (or undo that)."""
    if on:
        c.execute("INSERT OR REPLACE INTO dg_unbanned VALUES (?, ?)", (user, time.time()))
    else:
        c.execute("DELETE FROM dg_unbanned WHERE user=?", (user,))
    c.commit()
    return {"ok": True, "banned": user in banned_by(c)}


_BL = {"at": 0, "key": None, "val": []}


def banned_list(c):
    """For Downloads and Messages: who's banned or warned you, why, and whether you've messaged them since."""
    ev, now_banned = peers(c), banned_by(c)
    key = tuple(sorted(now_banned))
    if key == _BL["key"] and time.time() - _BL["at"] < 60:
        return _BL["val"]
    out = []
    for u in sorted(now_banned, key=str.lower):
        msgs = _merge(_slskd_msgs(u), _app_log(u))
        asked = any(not x["in"] and (x["at"] or 0) >= (ev[u]["at"] or 0) - 60 for x in msgs)
        out.append({"user": u, "why": ev[u]["why"], "at": ev[u]["at"], "kind": ev[u]["kind"], "messaged": asked})
    _BL.update(at=time.time(), key=key, val=out)
    return out


def _slskd_msgs(user):
    m = _db()
    out = []
    if m:
        try:
            for ts, d, text in m.execute("SELECT Timestamp, Direction, Message FROM PrivateMessages WHERE Username=? "
                                         "ORDER BY Timestamp", (user,)):
                out.append({"at": _epoch(ts), "in": d == 1, "text": text or ""})
        finally:
            m.close()
    return out


_NEED_F = re.compile(r"(\d[\d,.]*)\s*\+?\s*(?:shared\s+)?(?:files|tracks|songs|mp3s?)\b", re.I)
_NEED_D = re.compile(r"(\d[\d,.]*)\s*\+?\s*(?:shared\s+)?(?:folders|directories|dirs)\b", re.I)
_REQ = {"at": 0, "val": {}}


def parse_requirement(text):
    """"Share at least 1,010 files in 51 folders" -> {"files": 1010, "folders": 51}; None when the message
    isn't about how much you share."""
    if not text or not (_WARN.search(text) or _BAN.search(text) or re.search(r"minimum|at least|share", text, re.I)):
        return None

    def num(x):
        try:
            return int(re.sub(r"[,.]", "", x))
        except ValueError:
            return 0
    f = max((num(m.group(1)) for m in _NEED_F.finditer(text)), default=0)
    d = max((num(m.group(1)) for m in _NEED_D.finditer(text)), default=0)
    return {"files": f, "folders": d} if f or d else None


def requirements():
    """Minimum shares people have asked for in their messages: {user: {"files": n, "folders": n}}.
    Only messages about sharing count, and the highest numbers they've given."""
    if time.time() - _REQ["at"] < 60:
        return _REQ["val"]
    out = {}

    def scan(user, text):
        need = parse_requirement(text)
        if need:
            v = out.setdefault(user, {"files": 0, "folders": 0})
            v["files"], v["folders"] = max(v["files"], need["files"]), max(v["folders"], need["folders"])
    m = _db()
    if m:
        try:
            for user, text in m.execute("SELECT Username, Message FROM PrivateMessages WHERE Direction=1"):
                scan(user, text)
        except Exception:
            pass
        finally:
            m.close()
    for user in _app_users():
        for x in _app_log(user):
            if x["in"]:
                scan(user, x["text"])
    _REQ.update(at=time.time(), val=out)
    return out


# "type 'please' to be unbanned", "reply with the word banana", 'send !unban'
_ASK_Q = re.compile(r"\b(?:type|reply|respond|send|write|say|answer|message(?: me)?|pm(?: me)?)\b(?:\s+(?:back|me|in|here|to me))*"
                    r"(?:\s+(?:with|the|word|phrase|code|exactly|following|:|-))*\s*[\"'“‘«`]([^\"'”’»`\n]{1,40})[\"'”’»`]", re.I)
_ASK_W = re.compile(r"\b(?:type|reply with|respond with|send|write|say)\s+(?:the\s+word\s+|the\s+code\s+)?([!/#]?[\w-]{2,30})\s+"
                    r"(?:to|and|so|for)\s+(?:get|be|gain|receive|unlock)", re.I)


def asked_word(text):
    """The word or phrase a message asks you to send back, if any."""
    if not text:
        return None
    m = _ASK_Q.search(text) or _ASK_W.search(text)
    if not m:
        return None
    w = m.group(1).strip()
    return w if w and len(w) <= 40 and w.lower() not in ("this", "that", "it", "me", "a message") else None


def pending_asks(user, msgs=None):
    """What they've asked you to type that you haven't sent back yet: [{"word", "at"}]."""
    msgs = msgs if msgs is not None else _merge(_slskd_msgs(user), _app_log(user))
    out = []
    for i, x in enumerate(msgs):
        if not x["in"]:
            continue
        w = asked_word(x["text"])
        if w and not any((not y["in"]) and w.lower() in (y["text"] or "").lower() for y in msgs[i + 1:]):
            out.append({"word": w, "at": x["at"]})
    return out


_ASKS = {"at": 0, "val": {}}


def all_asks():
    """{user: [pending asks]} across every conversation, refreshed every 20 seconds."""
    if time.time() - _ASKS["at"] < 20:
        return _ASKS["val"]
    users = set(_app_users())
    m = _db()
    if m:
        try:
            users |= {u for (u,) in m.execute("SELECT DISTINCT Username FROM PrivateMessages")}
        except Exception:
            pass
        finally:
            m.close()
    out = {}
    for u in users:
        p = pending_asks(u)
        if p:
            out[u] = p
    _ASKS.update(at=time.time(), val=out)
    return out


def read_all(c):
    """Mark every conversation read (in Digger)."""
    m = _db()
    if not m:
        return {"ok": True, "n": 0}
    try:
        rows = m.execute("SELECT Username, MAX(Timestamp) FROM PrivateMessages GROUP BY Username").fetchall()
    finally:
        m.close()
    c.executemany("INSERT OR REPLACE INTO dg_msg_read VALUES (?, ?)", rows)
    c.commit()
    return {"ok": True, "n": len(rows)}
