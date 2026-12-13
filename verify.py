"""Check a downloaded file is the same recording as a YouTube video.

Landmark fingerprinting (pairs of spectrogram peaks, as Shazam does): pull a stretch of
the YouTube audio, fingerprint it and the downloaded file, and count how many peak-pairs
line up at one consistent time offset. A few speed variants of the YouTube audio are
tried, because vinyl rips often run slightly fast or slow.

score = aligned matches / YouTube fingerprints. Tested: same recording through a 128k mp3 at
+-2.5% speed scores 0.17-0.27; a different mix of the same song scores ~0.001.
"""
import os
import subprocess
import sys

SR = 11025
NFFT = 1024
HOP = 256
FPS = SR / HOP


def _ensure(pkg, module):
    try:
        return __import__(module)
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "--quiet", pkg])
        import site, importlib
        site.addsitedir(site.getusersitepackages())
        importlib.invalidate_caches()
        return __import__(module)


_tools = {}
_ff = []


def ffmpeg_exe():
    """ffmpeg: imageio-ffmpeg's own copy, else one on the PATH, else the copy in its folder used directly
    (imageio-ffmpeg sometimes refuses its own copy, e.g. after an update leaves a differently named file)."""
    if _ff:
        return _ff[0]
    import glob
    import shutil
    m = _ensure("imageio-ffmpeg", "imageio_ffmpeg")
    try:
        exe = m.get_ffmpeg_exe()
    except Exception as e:
        exe = shutil.which("ffmpeg") or shutil.which("ffmpeg", path="/opt/homebrew/bin:/usr/local/bin")
        if not exe:
            for f in sorted(glob.glob(os.path.join(os.path.dirname(m.__file__), "binaries", "ffmpeg-*")), reverse=True):
                try:
                    os.chmod(f, 0o755)
                    subprocess.run([f, "-version"], capture_output=True, timeout=20, check=True)
                    exe = f
                    break
                except Exception as e2:
                    print(f"ffmpeg at {f} won't run: {e2}")
        if not exe:
            raise RuntimeError(f"no working ffmpeg ({e})")
    _ff.append(exe)
    return exe


def tools():
    if not _tools:
        _tools["np"] = _ensure("numpy", "numpy")
        _ensure("scipy", "scipy")
        from scipy.ndimage import maximum_filter
        _tools["maxf"] = maximum_filter
        _tools["ffmpeg"] = ffmpeg_exe()
        _tools["yt_dlp"] = _ensure("yt-dlp", "yt_dlp")
        _ensure("yt-dlp-ejs", "yt_dlp_ejs")
        try:
            _tools["deno"] = _ensure("deno", "deno").find_deno_bin()
        except Exception:
            _tools["deno"] = None
    return _tools


_LAST = {}          # the last whole file decoded: cues, loudness and the quality checks all want it, one after another


def decode(src, start=None, length=None, headers=None, sr=None):
    whole = not start and not length and not headers and os.path.isfile(src)
    if whole:
        st = os.stat(src)
        key = (src, st.st_mtime, st.st_size, sr or SR)
        if _LAST.get("key") == key:
            return _LAST["x"]
    x = _decode(src, start, length, headers, sr)
    if whole:
        _LAST.update(key=key, x=x)
    return x


def _decode(src, start=None, length=None, headers=None, sr=None):
    t = tools()
    sr = sr or SR
    cmd = [t["ffmpeg"], "-nostdin", "-loglevel", "error"]
    if headers:
        cmd += ["-headers", headers]
    if start:
        cmd += ["-ss", f"{start:.2f}"]
    if length:
        cmd += ["-t", f"{length:.2f}"]
    cmd += ["-i", src, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0 or len(r.stdout) < sr * 4:
        raise RuntimeError((r.stderr.decode(errors="ignore").strip().splitlines() or ["decode failed"])[-1])
    return t["np"].frombuffer(r.stdout, dtype="<i2").astype("float32") / 32768.0


SOURCES = {}      # "bc:<track id>" -> a Bandcamp stream link, set by the downloader before compare()


def youtube_audio(video_id, cache_dir, seconds=90, frac=0.25):
    """Returns (samples, full_duration). Caches the clip as raw PCM."""
    np = tools()["np"]
    os.makedirs(cache_dir, exist_ok=True)
    raw = os.path.join(cache_dir, f"{video_id.replace(':', '_')}.pcm")
    meta = raw + ".dur"
    if os.path.exists(raw) and os.path.exists(meta):
        return np.fromfile(raw, dtype="<i2").astype("float32") / 32768.0, float(open(meta).read() or 0)
    if video_id.startswith(("bc:", "ia:")):        # a Bandcamp / Internet Archive track: use its stream
        src = SOURCES.get(video_id)
        if not src:
            raise RuntimeError("no stream for this track")
        full = decode(src)
        dur = len(full) / SR
        i = int(max(0.0, min(dur * frac, dur - seconds)) * SR) if dur > seconds + 10 else 0
        x = full[i:i + int(seconds * SR)]
        (x * 32768).astype("<i2").tofile(raw)
        open(meta, "w").write(str(dur))
        return x, dur
    t = tools()
    opts = {"format": "bestaudio[ext=m4a]/bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True,
            "js_runtimes": {"deno": {"path": t["deno"]}} if t["deno"] else {"deno": {}, "node": {}}}
    url = f"https://www.youtube.com/watch?v={video_id}"
    x, dur, last = None, 0.0, None
    # YouTube answers some player types with 403 Forbidden: try a few until one gives audio
    for client in (None, ["tv"], ["web_safari"], ["mweb"], ["ios"]):
        o = dict(opts)
        if client:
            o["extractor_args"] = {"youtube": {"player_client": client}}
            o["format"] = "bestaudio/best"
        try:
            with t["yt_dlp"].YoutubeDL(o) as y:
                info = y.extract_info(url, download=False)
            fmt = info if info.get("url") else (info.get("requested_formats") or [info])[0]
            dur = float(info.get("duration") or 0)
            start = max(0.0, min(dur * frac, dur - seconds)) if dur > seconds + 10 else 0.0
            hdr = "".join(f"{k}: {v}\r\n" for k, v in (fmt.get("http_headers") or {}).items())
            try:
                x = decode(fmt["url"], start, seconds, hdr)
            except Exception:
                tmpl = os.path.join(cache_dir, f".{video_id}.full.%(ext)s")
                with t["yt_dlp"].YoutubeDL(dict(o, outtmpl=tmpl, noprogress=True)) as y:
                    y.download([url])
                fulls = [os.path.join(cache_dir, f) for f in os.listdir(cache_dir) if f.startswith(f".{video_id}.full.")]
                try:
                    x = decode(fulls[0], start, seconds)
                finally:
                    for f in fulls:
                        os.remove(f)
            break
        except Exception as e:
            last = e
    if x is None:
        raise RuntimeError(f"couldn't get the YouTube audio: {str(last)[:160]}")
    (x * 32768).astype("<i2").tofile(raw)
    open(meta, "w").write(str(dur))
    return x, dur


def youtube_download(video_id, out_dir):
    """The whole YouTube audio track, as YouTube has it (usually Opus ~130 kbps or AAC 128). Returns its path."""
    t = tools()
    os.makedirs(out_dir, exist_ok=True)
    opts = {"format": "bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
            "outtmpl": os.path.join(out_dir, f"{video_id}.%(ext)s"),
            "js_runtimes": {"deno": {"path": t["deno"]}} if t["deno"] else {"deno": {}, "node": {}}}
    url = f"https://www.youtube.com/watch?v={video_id}"
    last = None
    for client in (None, ["tv"], ["web_safari"], ["mweb"], ["ios"]):
        o = dict(opts)
        if client:
            o["extractor_args"] = {"youtube": {"player_client": client}}
        try:
            with t["yt_dlp"].YoutubeDL(o) as y:
                y.download([url])
            got = [os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.startswith(video_id + ".") and not f.endswith(".part")]
            if got:
                return max(got, key=os.path.getsize)
        except Exception as e:
            last = e
    raise RuntimeError(f"couldn't download the YouTube audio: {str(last)[:160]}")


def fingerprint(x, speed=1.0):
    t = tools()
    np, maxf = t["np"], t["maxf"]
    if speed != 1.0:
        n = int(len(x) / speed)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype("float32")
    frames = 1 + (len(x) - NFFT) // HOP
    if frames < 50:
        return []
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(frames)[:, None]
    S = np.abs(np.fft.rfft(x[idx] * np.hanning(NFFT)[None, :], axis=1))[:, 4:400]   # ~40 Hz - 4.3 kHz
    S = np.log(S + 1e-4)
    S -= S.mean(axis=0, keepdims=True)
    peak = (S == maxf(S, size=(21, 21))) & (S > np.percentile(S, 92))
    tt, ff = np.nonzero(peak)
    # keep the strongest ~25 peaks per second
    keep = []
    vals = S[tt, ff]
    block = int(FPS)
    for b in range(0, frames, block):
        sel = np.nonzero((tt >= b) & (tt < b + block))[0]
        if len(sel) > 25:
            sel = sel[np.argsort(-vals[sel])[:25]]
        keep.extend(sel.tolist())
    keep = sorted(keep, key=lambda i: (tt[i], ff[i]))
    pts = [(int(tt[i]), int(ff[i])) for i in keep]
    hashes = []
    for i, (t1, f1) in enumerate(pts):
        n = 0
        for t2, f2 in pts[i + 1:i + 40]:
            dt = t2 - t1
            if dt < 1:
                continue
            if dt > 63:
                break
            if abs(f2 - f1) > 120:
                continue
            hashes.append(((f1 << 16) | (f2 << 6) | dt, t1))
            n += 1
            if n >= 6:
                break
    return hashes


def score(ref_hashes, cand_index, with_offset=False):
    from collections import Counter
    if not ref_hashes:
        return (0.0, None) if with_offset else 0.0
    offs = Counter()
    for h, t in ref_hashes:
        for tc in cand_index.get(h, ()):
            offs[tc - t] += 1
    if not offs:
        return (0.0, None) if with_offset else 0.0
    # allow +-1 frame jitter
    k = max(offs, key=offs.get)
    best = offs[k] + offs.get(k - 1, 0) + offs.get(k + 1, 0)
    return (best / len(ref_hashes), k) if with_offset else best / len(ref_hashes)


MATCH, UNSURE = 0.04, 0.012


def compare(video_id, path, cache_dir):
    """Returns dict(score, speed, yt_duration, file_duration)."""
    ref, ytdur = youtube_audio(video_id, cache_dir)
    cand = decode(path)
    index = {}
    for h, t in fingerprint(cand):
        index.setdefault(h, []).append(t)
    best, best_s, best_k = 0.0, 1.0, None
    # YouTube uploads (and vinyl rips) are often a little faster or slower than the file, and so higher or
    # lower in pitch: try the likely speeds, nearest first. Fine steps near 1, coarser further out (turntable
    # pitch control goes to +-8%, some uploads are sped up 10% or more), then 33 vs 45 rpm mix-ups.
    speeds = [round(1 + k * 0.005, 3) for k in (0, -1, 1, -2, 2, -3, 3, -4, 4, -5, 5, -6, 6, -7, 7)]
    speeds += [round(1 + k * 0.01, 3) for k in (-4, 4, -5, 5, -6, 6, -7, 7, -8, 8, -10, 10, -12, 12)]
    speeds += [round(45 / 33.333, 3), round(33.333 / 45, 3)]
    for s in speeds:
        sc, k = score(fingerprint(ref, s), index, with_offset=True)
        if sc > best:
            best, best_s, best_k = sc, s, k
        if best > 0.08:
            break
    fdur = len(cand) / SR
    out = {"score": round(best, 4), "speed": best_s, "yt_duration": ytdur, "file_duration": fdur}
    if best_k is not None and best >= UNSURE and ytdur:
        # where the file sits in the YouTube audio: the clip started clip_start seconds into the video
        clip_start = max(0.0, min(ytdur * 0.25, ytdur - 90)) if ytdur > 100 else 0.0
        starts_at = clip_start - (best_k / FPS) * best_s          # YouTube time at the file's first second
        out["starts_at"] = round(starts_at, 1)                    # > 0: the file begins this far into the track
        out["ends_short"] = round(ytdur - (starts_at + fdur * best_s), 1)   # > 0: it stops this far before the end
        out["edge_db"] = edge_levels(cand)
    return out


def edge_levels(x):
    """Loudness of the file's first and last quarter second (dBFS). A copy cut out of the middle of the music
    starts or ends loud; a whole track usually starts and ends near silence."""
    np = tools()["np"]
    n = int(SR * 0.25)

    def db(y):
        return float(20 * np.log10(np.sqrt(np.mean(y ** 2)) + 1e-9)) if len(y) else -99.0
    return [round(db(x[:n]), 1), round(db(x[-n:]), 1)]


def partial(v, want=None):
    """Says why a matching file looks like only part of the track (cut in late, or stops early), or None.
    YouTube uploads often have a few seconds of extra talk or silence, so it takes a big gap plus a loud cut,
    or a big gap that the release's own track length confirms."""
    if "starts_at" not in v:
        return None
    start_db, end_db = v.get("edge_db") or [-99, -99]
    fdur = v["file_duration"]
    short = want and fdur < want - 20

    def mmss(t):
        return f"{int(t // 60)}:{int(t % 60):02d}"
    if v["starts_at"] > 15 and (start_db > -35 or short):
        return f"starts {mmss(v['starts_at'])} into the track - the beginning is missing"
    if v["ends_short"] > 20 and (end_db > -35 or short):
        return f"stops {mmss(v['ends_short'])} before the end of the track"
    return None


def verdict(sc):
    return 1 if sc >= MATCH else (0 if sc >= UNSURE else -1)


def clip_lufs(x):
    """Approximate integrated loudness (LUFS) of a mono clip at SR: gated mean square of 400 ms blocks, as in
    EBU R128 but without the K-weighting filter (+3 dB because the clip is a mono mix of a stereo track).
    Within a dB or two of a proper meter for music - enough to set a playback level."""
    np = tools()["np"]
    n = int(0.4 * SR)
    if len(x) < n:
        raise RuntimeError("clip too short")
    blocks = np.array([float(np.mean(x[i:i + n] ** 2)) for i in range(0, len(x) - n + 1, n // 4)])
    lk = -0.691 + 10 * np.log10(blocks + 1e-12)
    g = blocks[lk > -70]
    if not len(g):
        return -70.0
    rel = -0.691 + 10 * np.log10(np.mean(g)) - 10
    g = blocks[(lk > -70) & (lk > rel)]
    return float(-0.691 + 10 * np.log10(np.mean(g) + 1e-12) + 3.0)


def loudness(path):
    """Integrated loudness (LUFS) and true peak (dBTP) via ffmpeg's EBU R128 meter."""
    import re as _re
    ff = ffmpeg_exe()
    r = subprocess.run([ff, "-nostdin", "-hide_banner", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, errors="replace", timeout=900)
    tail = r.stderr[r.stderr.rfind("Summary:"):] if "Summary:" in r.stderr else r.stderr
    m = _re.search(r"I:\s*(-?[\d.]+)\s*LUFS", tail)
    pk = _re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", tail)
    if not m:
        raise RuntimeError("couldn't measure loudness")
    return float(m.group(1)), (float(pk.group(1)) if pk and pk.group(1) != "-inf" else None)


# ---------------------------------------------------------------- picking the best YouTube upload
def _ydl_opts(t):
    return {"quiet": True, "no_warnings": True, "noplaylist": True,
            "js_runtimes": {"deno": {"path": t["deno"]}} if t["deno"] else {"deno": {}, "node": {}}}


def youtube_search(query, n=8):
    """[{id, title, channel, duration}] for a YouTube search, without fetching the videos."""
    t = tools()
    with t["yt_dlp"].YoutubeDL(dict(_ydl_opts(t), extract_flat=True)) as y:
        res = y.extract_info(f"ytsearch{n}:{query}", download=False) or {}
    out = []
    for e in res.get("entries") or []:
        if e and e.get("id"):
            out.append({"id": e["id"], "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
                        "duration": float(e.get("duration") or 0)})
    return out


def stream_info(video_id):
    """The best audio stream YouTube will give for a video: url, headers, codec, kbps, duration, channel."""
    t = tools()
    last = None
    for client in (None, ["tv"], ["web_safari"], ["mweb"], ["ios"]):
        o = dict(_ydl_opts(t), format="bestaudio/best")
        if client:
            o["extractor_args"] = {"youtube": {"player_client": client}}
        try:
            with t["yt_dlp"].YoutubeDL(o) as y:
                info = y.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            fmt = info if info.get("url") else (info.get("requested_formats") or [info])[0]
            return {"url": fmt["url"], "headers": "".join(f"{k}: {v}\r\n" for k, v in (fmt.get("http_headers") or {}).items()),
                    "codec": fmt.get("acodec") or "", "kbps": round(float(fmt.get("abr") or fmt.get("tbr") or 0)),
                    "duration": float(info.get("duration") or 0), "channel": info.get("channel") or info.get("uploader") or "",
                    "title": info.get("title") or ""}
        except Exception as e:
            last = e
    raise RuntimeError(f"couldn't open {video_id}: {str(last)[:120]}")


def bandwidth(x, sr=44100):
    """How high the audio really reaches, in kHz. A 128 kbps MP3 somewhere in an upload's history cuts it off
    around 16 kHz; a clean source carries on to 19-20 kHz."""
    np = tools()["np"]
    n = 4096
    frames = (len(x) - n) // n
    if frames < 10:
        return None
    win = np.hanning(n)
    spec = np.zeros(n // 2 + 1)
    for i in range(frames):
        seg = x[i * n:(i + 1) * n]
        if np.abs(seg).max() < 0.01:                      # skip silence
            continue
        spec += np.abs(np.fft.rfft(seg * win)) ** 2
    if not spec.any():
        return None
    db = 10 * np.log10(spec + 1e-12)
    k = np.convolve(db, np.ones(9) / 9, mode="same")       # smooth over ~100 Hz
    freqs = np.fft.rfftfreq(n, 1 / sr)
    ref = np.median(k[(freqs > 2000) & (freqs < 8000)])
    above = np.nonzero((k > ref - 50) & (freqs < sr / 2 - 300))[0]
    return float(round(freqs[above[-1]] / 1000, 1)) if len(above) else None


def encoder_wall(x, sr=44100):
    """The tell-tale of a file that has been through an MP3 (or AAC) encoder: everything stops dead at one frequency
    (40 dB or more lost within about a kHz), below about 21 kHz. Real recordings, vinyl rips included, fade out
    gradually instead. -> that frequency in kHz, or None. Proper lossless files run on past 21 kHz."""
    np = tools()["np"]
    n = 4096
    frames = (len(x) - n) // n
    if frames < 10:
        return None
    win = np.hanning(n)
    spec = np.zeros(n // 2 + 1)
    for i in range(frames):
        seg = x[i * n:(i + 1) * n]
        if np.abs(seg).max() < 0.01:
            continue
        spec += np.abs(np.fft.rfft(seg * win)) ** 2
    if not spec.any():
        return None
    db = 10 * np.log10(spec + 1e-12)
    k = np.convolve(db, np.ones(9) / 9, mode="same")
    freqs = np.fft.rfftfreq(n, 1 / sr)
    ref = np.median(k[(freqs > 2000) & (freqs < 8000)])
    above = np.nonzero((k > ref - 50) & (freqs < sr / 2 - 300))[0]
    if not len(above):
        return None
    f = freqs[above[-1]]
    lvl = lambda hz: k[int(np.argmin(np.abs(freqs - hz)))]
    if f < 21000 and lvl(f - 1000) - lvl(f + 400) > 40:
        return float(round(f / 1000, 1))
    return None


def match(ref, cand):
    """Fingerprint match of a reference clip against other audio: (score, speed)."""
    index = {}
    for h, t in fingerprint(cand):
        index.setdefault(h, []).append(t)
    best, best_s = 0.0, 1.0
    for s in [round(1 + k * 0.005, 3) for k in (0, -1, 1, -2, 2, -3, 3, -4, 4)] + [0.96, 1.04, 0.95, 1.05, 0.92, 1.08]:
        sc = score(fingerprint(ref, s), index)
        if sc > best:
            best, best_s = sc, s
        if best > 0.08:
            break
    return best, best_s


def best_upload(ref_id, query, cache_dir, want=None, log=print, limit=6):
    """Look at other YouTube uploads of the same track and pick the cleanest one that is the same recording,
    whole. Returns (video_id, why, kHz)."""
    np = tools()["np"]
    ref, ref_dur = youtube_audio(ref_id, cache_dir)
    target = want or ref_dur
    ids = [{"id": ref_id, "title": "", "channel": "", "duration": ref_dur}]
    try:
        ids += [e for e in youtube_search(query, 10) if e["id"] != ref_id]
    except Exception as e:
        log(f"YouTube search failed ({str(e)[:80]}) - using the record's own video")
    seen = []
    for e in ids:
        if len(seen) >= limit:
            break
        if e["id"] != ref_id and target and e["duration"] and abs(e["duration"] - target) > max(20, 0.12 * target):
            continue                                         # a different length: another mix or edit
        seen.append(e)
    rated = []
    for e in seen:
        try:
            st = stream_info(e["id"])
            dur = st["duration"] or e["duration"]
            if e["id"] != ref_id:
                start = max(0.0, min(dur * 0.2, dur - 150)) if dur > 160 else 0.0
                cand = decode(st["url"], start, 150, st["headers"])
                sc, sp = match(ref, cand)
                if sc < UNSURE:
                    log(f"  {e['id']} ({st['channel']}): different recording (match {sc:.3f})")
                    continue
            else:
                sc, sp = 1.0, 1.0
            mid = max(0.0, dur * 0.4)
            hq = decode(st["url"], mid, 30, st["headers"], sr=44100)
            khz = bandwidth(hq)
            topic = st["channel"].endswith(" - Topic")
            rated.append({"id": e["id"], "khz": khz or 0, "topic": topic, "kbps": st["kbps"], "codec": st["codec"],
                          "channel": st["channel"], "match": sc})
            log(f"  {e['id']} ({st['channel'] or 'record video'}): reaches {khz or '?'} kHz, {st['codec']} {st['kbps']} kbps"
                + (", official (Topic)" if topic else "") + (f", match {sc:.3f}" if e["id"] != ref_id else ", the record's own video"))
        except Exception as ex:
            log(f"  {e['id']}: couldn't check ({str(ex)[:80]})")
    if not rated:
        return ref_id, "couldn't check other uploads", None
    # cleanest first: real top end (to the nearest half kHz), then official uploads, then stream bitrate
    rated.sort(key=lambda r: (round(r["khz"] * 2) / 2, r["topic"], r["kbps"]), reverse=True)
    b = rated[0]
    own = next((r for r in rated if r["id"] == ref_id), None)
    who = "the record's own video" if b["id"] == ref_id else b["channel"] + (" (official)" if b["topic"] else "")
    why = f"{who}, reaches {b['khz']} kHz"
    if own and own is not b:
        why += f" (the record's own video: {own['khz']} kHz)"
    return b["id"], why, b["khz"]


# ---------------------------------------------------------------- what a file really is (no reference needed)
LOSSLESS_CODECS = ("pcm_", "flac", "alac", "wavpack", "ape")


def probe(path):
    """Codec, sample rate, bit depth, channels, length and artist/title tags, read from ffmpeg's own report."""
    import re as _re
    r = subprocess.run([ffmpeg_exe(), "-nostdin", "-hide_banner", "-i", path], capture_output=True, text=True,
                       errors="replace", timeout=60)
    e = r.stderr
    out = {"codec": "", "sr": 44100, "bits": None, "ch": 2, "dur": 0.0, "artist": "", "title": ""}
    m = _re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", e)
    if m:
        out["dur"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = _re.search(r"Stream #\S+.*?Audio:\s*([^,\s]+)[^,]*,\s*(\d+) Hz,\s*([^,]+),\s*([^,\n]+)", e)
    if m:
        out["codec"], out["sr"] = m.group(1), int(m.group(2))
        lay = m.group(3).strip()
        nch = _re.match(r"(\d+) channels?", lay)
        out["ch"] = 1 if lay == "mono" or (nch and nch.group(1) == "1") else 2
        b = _re.search(r"\((\d+) bit\)", m.group(4)) or _re.search(r"[su](\d+)", m.group(4))
        cb = _re.search(r"pcm_[su](\d+)", out["codec"])
        out["bits"] = int(cb.group(1)) if cb else (int(b.group(1)) if b and out["codec"].startswith(LOSSLESS_CODECS) else None)
    for k in ("artist", "title"):
        m = _re.search(rf"^\s*{k}\s*:\s*(.+)$", e, _re.I | _re.M)
        if m:
            out[k] = m.group(1).strip()
    return out


def decode_native(path, start, length, sr, ch):
    """Samples as stored: (n, ch) int32, full scale 2**31 (a 16-bit file fills only the top 16 bits)."""
    np = tools()["np"]
    cmd = [ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", path,
           "-vn", "-ac", str(ch), "-ar", str(sr), "-f", "s32le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0 or len(r.stdout) < sr * 4 * ch:
        raise RuntimeError((r.stderr.decode(errors="ignore").strip().splitlines() or ["decode failed"])[-1])
    return np.frombuffer(r.stdout, dtype="<i4").reshape(-1, ch)


def clicks_per_min(x, sr):
    """Vinyl crackle: single-sample spikes far above the music around them, per minute. Drum hits rise over many
    samples and don't count; a click is a jump in one sample of 10x the local level of sample-to-sample change."""
    np = tools()["np"]
    d = np.abs(np.diff(x))
    w = max(64, int(sr * 0.005))
    n = len(d) // w
    if n < 10:
        return 0.0
    blocks = d[:n * w].reshape(n, w)
    rms = np.sqrt(np.mean(blocks ** 2, axis=1, keepdims=True)) + 1e-6
    loud = np.median(blocks, axis=1, keepdims=True) + 1e-6
    spikes = (blocks > 10 * rms) & (blocks > 40 * loud)
    hits = int(np.count_nonzero(spikes.any(axis=1)))
    return round(hits / (len(x) / sr / 60), 1)


def hires_top(x, sr):
    """A hi-res file (88.2/96 kHz and up) made from a 44.1/48 kHz one: the sound falls off a cliff (40 dB or more)
    between 20 and 28 kHz, where the original's anti-alias filter was. Real hi-res recordings fade gradually up
    there. -> the kHz where it falls away, or None."""
    np = tools()["np"]
    n = 8192
    frames = len(x) // n - 1
    if frames < 5:
        return None
    win = np.hanning(n)
    spec = np.zeros(n // 2 + 1)
    for i in range(frames):
        seg = x[i * n:(i + 1) * n]
        if np.abs(seg).max() > 0.01:
            spec += np.abs(np.fft.rfft(seg * win)) ** 2
    if not spec.any():
        return None
    db = np.convolve(10 * np.log10(spec + 1e-30), np.ones(15) / 15, mode="same")
    f = np.fft.rfftfreq(n, 1 / sr)
    lvl = lambda hz: float(db[int(np.argmin(np.abs(f - hz)))])
    l20 = lvl(19500)
    if l20 - lvl(28000) < 40:
        return None
    k = np.nonzero((f > 19500) & (db < l20 - 30))[0]
    return round(float(f[k[0]]) / 1000, 1) if len(k) else None


def inspect(path):
    """Checks that need nothing to compare with: upsampled 'hi-res', 16-bit padded to 24, clipping, both channels the
    same, a start or end cut in the music, vinyl crackle, and how loud and how squashed it is."""
    np = tools()["np"]
    p = probe(path)
    dur = p["dur"] or 0
    L = min(60.0, max(5.0, dur - 2))
    start = max(0.0, min(dur * 0.3, dur - L - 1)) if dur > L + 2 else 0.0
    raw = decode_native(path, start, L, p["sr"], p["ch"])
    x = raw.astype("float64") / 2 ** 31
    mono = x.mean(axis=1)
    flags, notes = {}, {}
    lossless = p["codec"].startswith(LOSSLESS_CODECS)
    m32 = mono.astype("float32")
    khz, wall = bandwidth(m32, p["sr"]), encoder_wall(m32, p["sr"])   # how high it reaches; an MP3 encoder's cut-off
    if p["sr"] > 48000:
        top = hires_top(mono, p["sr"])
        if top:
            flags["upsampled"] = top                      # nothing above about CD's 22 kHz: made from a CD-rate file
    if lossless and (p["bits"] or 0) >= 24 and not np.any(raw & 0xFF00):
        flags["padded"] = 16                              # the bottom 8 of 24 bits are always 0: a 16-bit file padded
    if lossless:
        # flat tops: 3+ samples in a row stuck at the same value right at the file's peak (a clipper or limiter
        # set to -0.3 dB clips there too, not only at 0 dB). Only lossless files: decoding an MP3 or AAC rings
        # past the peak and gets cut off by the decoder, so an untouched master can look clipped.
        a = np.abs(raw.astype("int64"))
        top = int(a.max())
        if top > 2 ** 30:                                  # louder than -6 dBFS somewhere
            at = a >= top * 0.995
            flat = at[2:] & at[1:-1] & at[:-2] & (raw[2:] == raw[1:-1]) & (raw[1:-1] == raw[:-2])
            flat = flat.any(axis=1)
            runs = int(np.count_nonzero(flat & ~np.r_[False, flat[:-1]]))
            cpm = runs / (L / 60)
            if cpm >= 5:
                notes["clipped"] = round(cpm)
    if p["ch"] == 2 and np.abs(x).max() > 0.01 and np.abs(x[:, 0] - x[:, 1]).max() < 2e-4:
        flags["mono"] = True
    k = clicks_per_min(mono, p["sr"])
    if k >= 20:
        notes["crackle"] = k
    whole = decode(path)                                   # mono, SR: edges and loudness of the whole track
    a, b = edge_levels(whole)
    if a > -25:
        notes["starts_loud"] = a
    if b > -25:
        notes["ends_loud"] = b
    lufs = clip_lufs(whole)
    pk = float(20 * np.log10(np.abs(x).max() + 1e-9))
    notes["lufs"], notes["plr"] = round(lufs, 1), round(pk - lufs, 1)
    return {"codec": p["codec"], "sr": p["sr"], "bits": p["bits"], "ch": p["ch"], "dur": round(dur, 1), "khz": khz, "wall": wall,
            "artist": p["artist"], "title": p["title"], "flags": flags, "notes": notes}


# ---------------------------------------------------------------- against a reference copy of the same track
MB = {"last": 0.0}


def musicbrainz_length(artist, title):
    """The track's usual length (seconds) on MusicBrainz, or None. At most one request a second, as they ask."""
    import json as _j, time as _t, urllib.parse, urllib.request
    if not artist or not title:
        return None
    wait = MB["last"] + 1.1 - _t.time()
    if wait > 0:
        _t.sleep(wait)
    MB["last"] = _t.time()
    q = f'recording:"{title}" AND artist:"{artist}"'
    url = "https://musicbrainz.org/ws/2/recording?fmt=json&limit=8&query=" + urllib.parse.quote(q)
    req = urllib.request.Request(url, headers={"User-Agent": "Digger/1.0 (personal record digging app)"})
    try:
        d = _j.loads(urllib.request.urlopen(req, timeout=15).read())
    except Exception:
        return None
    lens = sorted(r["length"] / 1000 for r in d.get("recordings") or [] if r.get("score", 0) >= 90 and r.get("length"))
    return round(lens[len(lens) // 2], 1) if lens else None


def reference(path, info, cache_dir, find_bandcamp=None, log=print):
    """Compare a file with another copy of the same track: Bandcamp's full stream when the track is there, else
    YouTube. info: artist, title, seconds (the release's length), yt (a YouTube id), khz (how high the file reaches).
    Says whether it plays at the wrong speed, is another version or a part, is mastered louder/quieter, or reaches
    less high than Bandcamp's own stream."""
    np = tools()["np"]
    out = {"flags": {}, "notes": {}}
    ref, src, bc = None, None, None
    if find_bandcamp:
        try:
            bc = find_bandcamp(info.get("artist") or "", info.get("title") or "")
        except Exception as e:
            log(f"Bandcamp search failed: {str(e)[:100]}")
        if bc:
            ref, src = f"bc:{bc['id']}", "Bandcamp"
            SOURCES[ref] = bc["url"]
    if not ref and info.get("yt"):
        ref, src = info["yt"], "YouTube"
    if not ref and info.get("artist") and info.get("title"):
        try:
            hits = youtube_search(f"{info['artist']} {info['title']}", 3)
            if hits:
                ref, src = hits[0]["id"], "YouTube"
        except Exception as e:
            log(f"YouTube search failed: {str(e)[:100]}")
    want, want_src = info.get("seconds"), "the release"
    if not want:
        want, want_src = musicbrainz_length(info.get("artist"), info.get("title")), "MusicBrainz"
    if not want and bc and bc.get("duration"):
        want, want_src = bc["duration"], "Bandcamp"
    out["ref"], out["want"], out["want_src"] = src, want, want_src if want else None
    p = probe(path)
    if want and p["dur"] and abs(p["dur"] - want) > max(15, 0.06 * want):
        out["flags"]["length"] = {"diff": round(p["dur"] - want), "vs": want_src}
    if not ref:
        out["error"] = "no copy found to compare with"
        return out
    try:
        v = compare(ref, path, cache_dir)
    except Exception as e:
        out["error"] = f"couldn't compare with {src}: {str(e)[:100]}"
        return out
    out["score"] = v["score"]
    if v["score"] < UNSURE:
        out["flags"]["nomatch"] = src
        return out
    if v["speed"] != 1.0:
        out["flags"]["speed"] = {"pct": round((v["speed"] - 1) * 100, 1), "vs": src}
    cut = partial(v, want)
    if cut:
        out["flags"]["partial"] = cut
    try:                                                    # the same 90 s of music in both: compare loudness
        refx, refdur = youtube_audio(ref, cache_dir)
        clip_start = max(0.0, min(refdur * 0.25, refdur - 90)) if refdur > 100 else 0.0
        t0 = max(0.0, (clip_start - v.get("starts_at", 0.0)) / v["speed"])
        mine = decode(path, t0, len(refx) / SR / v["speed"])
        dl = clip_lufs(mine) - clip_lufs(refx)
        dp = (20 * np.log10(np.abs(mine).max() + 1e-9) - clip_lufs(mine)) - (20 * np.log10(np.abs(refx).max() + 1e-9) - clip_lufs(refx))
        out["notes"]["vs_lufs"], out["notes"]["vs_plr"] = round(dl, 1), round(float(dp), 1)
        if dl > 3 and dp < -1:
            out["flags"]["louder"] = {"db": round(dl, 1), "vs": src}
        elif dl < -5:
            out["notes"]["quieter"] = round(dl, 1)
    except Exception as e:
        log(f"couldn't compare loudness: {str(e)[:100]}")
    if bc and info.get("khz"):
        try:
            bw = bandwidth(decode(bc["url"], 30, 30, sr=44100), 44100)
            if bw and info["khz"] < bw - 1:
                out["flags"]["below_ref"] = {"khz": info["khz"], "ref": bw}
        except Exception as e:
            log(f"couldn't measure Bandcamp's stream: {str(e)[:100]}")
    return out
