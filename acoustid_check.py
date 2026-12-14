"""Name a file from its sound alone, with AcoustID (the free fingerprint database behind MusicBrainz).

fpcalc (Chromaprint) makes the fingerprint; AcoustID says which recordings it is. That's independent of the YouTube
video Digger compares with, so it can confirm a file with no video to listen to, and catch a file that sounds like
the video but is really something else (or a video that was the wrong song all along).

judge() compares AcoustID's names with every name Digger has for the track: Discogs, the YouTube title and what
the shops call it. "match": AcoustID knows it by one of them. "different": AcoustID knows it, by another name.
"unknown": not in AcoustID (common for small-label records).
"""
import json
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import threading
import time
import urllib.parse
import urllib.request

import names
import paths

API = "https://api.acoustid.org/v2/lookup"
FPCALC_URL = ("https://github.com/acoustid/chromaprint/releases/download/v1.5.1/"
              "chromaprint-fpcalc-1.5.1-macos-universal.tar.gz")
BIN = paths.data("bin")
_lock, _last = threading.Lock(), [0.0]
KEY_PAGE = "https://acoustid.org/new-application"


def fpcalc():
    """fpcalc's path: Digger's own copy, else one on the PATH; on a Mac, fetched from Chromaprint's releases."""
    own = os.path.join(BIN, "fpcalc")
    if os.path.isfile(own) and os.access(own, os.X_OK):
        return own
    found = shutil.which("fpcalc") or next((p for p in ("/opt/homebrew/bin/fpcalc", "/usr/local/bin/fpcalc") if os.path.isfile(p)), None)
    if found:
        return found
    if platform.system() != "Darwin":
        raise RuntimeError("fpcalc isn't installed (Chromaprint)")
    os.makedirs(BIN, exist_ok=True)
    tmp = os.path.join(BIN, "fpcalc.tar.gz")
    with urllib.request.urlopen(FPCALC_URL, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    with tarfile.open(tmp) as t:
        m = next((m for m in t.getmembers() if m.isfile() and os.path.basename(m.name) == "fpcalc"), None)
        if not m:
            raise RuntimeError("fpcalc wasn't in Chromaprint's download")
        with t.extractfile(m) as src, open(own + ".new", "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.replace(own + ".new", own)
    os.chmod(own, os.stat(own).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.remove(tmp)
    subprocess.run(["xattr", "-d", "com.apple.quarantine", own], capture_output=True)   # downloaded: let it run
    return own


def fingerprint(path):
    """-> (seconds, fingerprint) of the first two minutes."""
    r = subprocess.run([fpcalc(), "-json", "-length", "120", path], capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("fpcalc couldn't read the file: " + (r.stderr.decode(errors="replace").strip()[:150] or str(r.returncode)))
    j = json.loads(r.stdout)
    return int(j["duration"]), j["fingerprint"]


def lookup(key, path):
    """AcoustID's recordings for the file: [{title, artist, score, id}] best first (empty: it doesn't know it)."""
    dur, fp = fingerprint(path)
    data = urllib.parse.urlencode({"client": key, "duration": dur, "fingerprint": fp,
                                   "meta": "recordings", "format": "json"}).encode()
    with _lock:                                      # AcoustID asks for at most 3 requests a second
        wait = _last[0] + 0.34 - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    j = json.loads(urllib.request.urlopen(urllib.request.Request(API, data=data, headers={"User-Agent": "Digger/1.0"}),
                                          timeout=20).read())
    if j.get("status") != "ok":
        msg = (j.get("error") or {}).get("message") or "AcoustID said no"
        raise RuntimeError("AcoustID: " + ("the API key isn't right - check it in Settings" if "key" in msg.lower() else msg))
    out = []
    for res in j.get("results") or []:
        for rec in res.get("recordings") or []:
            if rec.get("title"):
                out.append({"title": rec["title"], "artist": ", ".join(a.get("name", "") for a in rec.get("artists") or []),
                            "score": round(float(res.get("score") or 0), 3), "id": rec.get("id")})
    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: -r["score"]):
        k = (names.norm(r["artist"]), names.norm(r["title"]))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq[:8]


def _w(s):
    return set(names.norm(s or "").split()) - {"the", "a", "feat", "ft", "and", "original", "mix", "version", "edit"}


def _base(t):
    import re
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", t or "").strip() or (t or "")


def agrees(rec, artist, title):
    """AcoustID's recording and one of Digger's names are the same song: the main title words match (either way
    round, so 'Rain' and 'Rain (Club Mix)' agree) and the artists share a word."""
    a, b = _w(_base(title)), _w(_base(rec["title"]))
    if not a or not b or not (a <= _w(rec["title"]) or b <= _w(title)):
        return False
    ra, wa = _w(rec["artist"]), _w(artist)
    return not ra or not wa or bool(ra & wa) or bool(ra & _w(title)) or bool(wa & _w(rec["title"]))


def judge(recs, names_):
    """recs: lookup()'s answer. names_: [(artist, title, where)] Digger has for the track.
    -> {"verdict": match|different|unknown, "as": best recording, "via": which name agreed}"""
    if not recs:
        return {"verdict": "unknown"}
    good = [r for r in recs if r["score"] >= 0.5] or recs[:1]
    for r in good:
        for artist, title, where in names_:
            if title and agrees(r, artist, title):
                return {"verdict": "match", "as": r, "via": where}
    return {"verdict": "different", "as": good[0]}


def check(c, key, path, info, official_names=None):
    """The whole check for one file. info: downloads.track_info(). -> judge()'s answer, plus 'error' if it couldn't."""
    try:
        recs = lookup(key, path)
    except Exception as e:
        return {"verdict": "error", "error": str(e)[:200]}
    names_ = [(info.get("artist") or "", info.get("title") or "", "Discogs"),
              (info.get("artist") or "", info.get("base") or "", "Discogs")]
    yt = c.execute("SELECT title FROM youtube_videos WHERE id=?", (info.get("video_id"),)).fetchone() if info.get("video_id") else None
    if yt and yt[0]:
        t = yt[0]
        a, _, b = t.partition(" - ")
        names_.append((a, b, "YouTube") if b else ("", t, "YouTube"))
    out = judge(recs, names_)
    if out["verdict"] == "different" and official_names:        # only ask the shops when the others disagree
        extra = [(a, t, src) for a, t, src in official_names(c, info)]
        if extra:
            out = judge(recs, names_ + extra)
    out["recordings"] = recs[:3]
    return out


def describe(res):
    """One line for the Downloads list."""
    v = (res or {}).get("verdict")
    r = (res or {}).get("as") or {}
    if v == "match":
        return f"AcoustID agrees: {r.get('artist')} - {r.get('title')}" + (f" (matches {res['via']})" if res.get("via") else "")
    if v == "different":
        return f"AcoustID knows this as {r.get('artist')} - {r.get('title')}: named differently, or a different track"
    if v == "unknown":
        return "Not in AcoustID"
    if v == "error":
        return "AcoustID check failed: " + (res.get("error") or "")
    return ""
