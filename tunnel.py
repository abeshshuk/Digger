"""Reach Digger from anywhere through a free Cloudflare quick tunnel (no account needed).

cloudflared makes an https://<random>.trycloudflare.com address that forwards to this Mac's Digger.
Visitors still need the access key (the link Digger shows), and the tunnel stops when Digger quits
or you turn it off. The address changes every time it starts."""
import os
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request

import paths

HOME = paths.data("cloudflared")
STATE = {"proc": None, "url": None, "error": None, "starting": False}


def exe():
    p = os.path.join(HOME, "cloudflared")
    return p if os.path.isfile(p) else None


def install():
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-{arch}.tgz"
    os.makedirs(HOME, exist_ok=True)
    tgz = os.path.join(HOME, "cloudflared.tgz")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Digger"}), timeout=300) as r, \
            open(tgz, "wb") as f:
        shutil.copyfileobj(r, f)
    with tarfile.open(tgz) as t:
        m = next(m for m in t.getmembers() if os.path.basename(m.name) == "cloudflared" and m.isfile())
        with t.extractfile(m) as src, open(os.path.join(HOME, "cloudflared"), "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.remove(tgz)
    os.chmod(os.path.join(HOME, "cloudflared"), 0o755)
    subprocess.run(["xattr", "-d", "com.apple.quarantine", os.path.join(HOME, "cloudflared")], capture_output=True)


def _watch(p):
    for line in p.stderr:
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
        if m and not STATE["url"]:
            STATE["url"] = m.group(0)
        if "failed" in line.lower() and "error" in line.lower() and not STATE["url"]:
            STATE["error"] = line.strip()[-200:]
    STATE.update(proc=None, url=None)


def start(port):
    if STATE["proc"] and STATE["proc"].poll() is None:
        return status()
    STATE.update(starting=True, error=None, url=None)
    try:
        if not exe():
            install()
        logf = paths.data("cloudflared.log")
        p = subprocess.Popen([exe(), "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                             stdout=open(logf, "a"), stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        STATE["proc"] = p
        threading.Thread(target=_watch, args=(p,), daemon=True).start()
        for _ in range(60):
            if STATE["url"] or p.poll() is not None:
                break
            time.sleep(0.5)
        if not STATE["url"]:
            STATE["error"] = STATE["error"] or "the tunnel didn't start (a firewall app may be blocking cloudflared)"
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["starting"] = False
    return status()


def stop():
    p = STATE.get("proc")
    if p:
        try:
            p.terminate()
            p.wait(5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    STATE.update(proc=None, url=None)
    return status()


def status():
    p = STATE.get("proc")
    return {"on": bool(p and p.poll() is None), "url": STATE.get("url"), "error": STATE.get("error"),
            "starting": STATE.get("starting")}
