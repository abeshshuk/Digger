"""Updates from GitHub: the latest Digger lives at github.com/abeshshuk/Digger. Checking reads its version.json;
installing downloads the code, writes it over this folder (your library, likes and settings live in
Music/Digger Library, so they aren't touched) and restarts. Files that aren't in the download are left alone."""
import io
import json
import os
import stat
import time
import urllib.request
import zipfile

REPO = "abeshshuk/Digger"
INFO = f"https://raw.githubusercontent.com/{REPO}/main/version.json"
CODE = f"https://codeload.github.com/{REPO}/zip/refs/heads/main"
HERE = os.path.dirname(os.path.abspath(__file__))
SKIP = ("tests/", ".github/", ".gitignore")
STATE = {"checked": 0.0, "latest": None, "error": None}


def _ver(v):
    return tuple(int(x) for x in str(v or "0").replace("-", ".").split(".") if x.isdigit())


def local():
    try:
        return open(os.path.join(HERE, "VERSION")).read().strip()
    except OSError:
        return "0"


def check(force=False):
    """-> {current, latest, notes, newer}. Asks GitHub at most every 10 minutes unless forced."""
    if force or time.time() - STATE["checked"] > 600:
        STATE["checked"] = time.time()
        try:
            req = urllib.request.Request(INFO + f"?t={int(time.time())}", headers={"User-Agent": "Digger", "Cache-Control": "no-cache"})
            STATE["latest"], STATE["error"] = json.loads(urllib.request.urlopen(req, timeout=10).read()), None
        except Exception as e:
            STATE["error"] = f"Couldn't reach GitHub ({str(e)[:80]})"
    lat = STATE["latest"] or {}
    cur = local()
    return {"current": cur, "latest": lat.get("version"), "notes": lat.get("notes") or [], "date": lat.get("date"),
            "newer": bool(lat.get("version")) and _ver(lat["version"]) > _ver(cur), "error": STATE["error"],
            "can_restart": bool(os.environ.get("DIGGER_APP"))}


def install():
    """Download the latest code and write it over this folder. -> {ok, version} or {error}."""
    try:
        req = urllib.request.Request(CODE, headers={"User-Agent": "Digger"})
        z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(req, timeout=120).read()))
    except Exception as e:
        return {"error": f"Couldn't download the update ({str(e)[:100]})"}
    names = z.namelist()
    top = names[0].split("/")[0] + "/" if names else ""
    if top + "digger.py" not in names or top + "VERSION" not in names:
        return {"error": "The download doesn't look like Digger, so nothing was changed"}
    n = 0
    for info in z.infolist():
        rel = info.filename[len(top):]
        if not rel or info.is_dir() or rel.startswith(SKIP):
            continue
        dest = os.path.join(HERE, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".updating"
        with open(tmp, "wb") as f:
            f.write(z.read(info))
        mode = (info.external_attr >> 16) & 0o777
        if rel.endswith((".command", ".sh")) or rel.startswith("Digger.app/Contents/MacOS/"):
            mode |= 0o755
        os.chmod(tmp, mode or 0o644)
        os.replace(tmp, dest)                       # one step: a file is never half-written
        n += 1
    STATE["checked"] = 0.0
    return {"ok": True, "version": local(), "files": n, "can_restart": bool(os.environ.get("DIGGER_APP"))}
