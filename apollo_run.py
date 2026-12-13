"""Apollo (github.com/JusperLee/Apollo, CC BY-SA 4.0): rebuild the top end of a lossy file (MP3, YouTube rip).
Runs on the Mac's graphics chip (MPS) when it can. Writes "<name> [Apollo].wav" next to the original;
the original is left alone. One job at a time."""
import os, subprocess, sys, threading, time

import verify

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.join(HERE, "apollo")
MODEL_PLACES = [os.path.join(CODE, "pytorch_model.bin"), os.path.expanduser("~/Downloads/pytorch_model.bin")]
STATE = {"state": "idle", "log": [], "out": None, "started": None, "path": None}
_lock = threading.Lock()


def _log(msg):
    STATE["log"] = (STATE["log"] + [time.strftime("%H:%M:%S ") + msg])[-40:]


def _need():
    missing = []
    for mod, pkg in (("torch", "torch"), ("soundfile", "soundfile"), ("huggingface_hub", "huggingface_hub"), ("omegaconf", "omegaconf")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        _log("installing " + ", ".join(missing) + " (first time only, a few minutes)")
        cmd = [sys.executable, "-m", "pip", "install", "--user", "--quiet"] + missing
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            r = subprocess.run(cmd + ["--break-system-packages"], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("couldn't install " + ", ".join(missing) + ": " + (r.stderr or r.stdout)[-300:])


def _model():
    for p in MODEL_PLACES:
        if os.path.isfile(p) and os.path.getsize(p) > 60_000_000:
            if p != MODEL_PLACES[0]:                      # keep a copy with the code
                import shutil
                shutil.copyfile(p, MODEL_PLACES[0])
            return MODEL_PLACES[0]
    raise RuntimeError("Apollo model file not found (pytorch_model.bin from huggingface.co/JusperLee/Apollo)")


JOB_LOCK = threading.Lock()                  # one Apollo at a time (it uses the whole graphics chip)


def upscale(path, final=None, log=_log):
    """Run Apollo on one file and wait for it; returns the new 24-bit WAV's path."""
    with JOB_LOCK:
        _need()
        model = _model()
        ff = verify.ffmpeg_exe()
        stem = os.path.splitext(path)[0]
        tmp_in, tmp_out = stem + ".apollo-in.wav", stem + ".apollo-out.wav"
        final = final or stem + " [Apollo].wav"
        subprocess.run([ff, "-v", "error", "-y", "-i", path, "-map", "0:a:0", "-ar", "44100", "-ac", "2", tmp_in], check=True)
        log("running Apollo")
        t = time.time()
        try:
            # smaller pieces if the graphics chip runs out of memory, the processor as a last resort
            for dev, secs in (("auto", "5"), ("auto", "2.5"), ("cpu", "5")):
                r = subprocess.run([sys.executable, "inference.py", "--in_wav", tmp_in, "--out_wav", tmp_out,
                                    "--checkpoint", model, "--device", dev, "--chunk-seconds", secs,
                                    "--overlap-seconds", "0.5", "--chunk-pad-seconds", "0.5"],
                                   cwd=CODE, capture_output=True, text=True)
                if not r.returncode:
                    break
                err = (r.stderr or r.stdout)
                if "OutOfMemory" not in err and "out of memory" not in err:
                    raise RuntimeError(err[-500:])
                log(f"out of memory with {secs}s pieces on {dev}, trying smaller")
            else:
                raise RuntimeError("out of memory even in small pieces")
            dev = (r.stdout.strip().splitlines() or [""])[-1]
            subprocess.run([ff, "-v", "error", "-y", "-i", tmp_out, "-af", "alimiter=limit=0.98:level=false",
                            "-c:a", "pcm_s24le", final], check=True)
        finally:
            for f in (tmp_in, tmp_out):
                try:
                    os.remove(f)
                except OSError:
                    pass
        log(f"Apollo done in {time.time() - t:.0f}s" + (" (graphics chip)" if "mps" in dev else ""))
        return final


def _run(path):
    try:
        STATE.update(state="working", out=None, started=time.time(), path=path, log=[])
        STATE.update(state="done", out=upscale(path))
    except Exception as e:
        _log("failed: " + str(e))
        STATE.update(state="failed")


def start(path):
    path = os.path.expanduser(path or "")
    if not os.path.isfile(path):
        return {"error": "file not found"}
    with _lock:
        if STATE["state"] == "working":
            return {"error": "already working on " + os.path.basename(STATE["path"] or "")}
        STATE["state"] = "working"
    threading.Thread(target=_run, args=(path,), daemon=True).start()
    return {"ok": True}


def status():
    s = dict(STATE)
    if s["started"] and s["state"] == "working":
        s["elapsed"] = round(time.time() - s["started"])
    return s
