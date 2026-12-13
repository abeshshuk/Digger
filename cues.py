"""Find tempo, downbeats and 8-bar phrases in a track, and place DJ cue points on them.

Plain numpy (no librosa): an onset envelope from spectral flux gives the tempo (autocorrelation)
and beat phase; low-end energy per bar finds the downbeat and the sections. Cues land on phrase
starts: Start, Mix in, Break, Drop (repeated for later breaks/drops) and Outro.
"""
import numpy as np

SR = 11025
HOP = 256
NFFT = 1024
FPS = SR / HOP
OFFSET = NFFT / 2 / SR          # a frame's time is the middle of its window


def _stft_mag(x):
    frames = 1 + (len(x) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(frames)[:, None]
    win = np.hanning(NFFT).astype("float32")
    out = np.empty((frames, NFFT // 2 + 1), dtype="float32")
    step = 4000                                     # chunk to keep memory low on long tracks
    for a in range(0, frames, step):
        b = min(frames, a + step)
        out[a:b] = np.abs(np.fft.rfft(x[idx[a:b]] * win, axis=1))
    return out


def tempo_and_beats(onset, lo=86, hi=165, prefer=(112, 136)):
    """Returns (bpm, beat_times_in_frames as float array)."""
    o = onset - onset.mean()
    n = len(o)
    ac = np.correlate(o, o, mode="full")[n - 1:]
    best, best_lag = -1e18, None
    for bpm in np.arange(lo, hi, 0.05):
        lag = 60.0 * FPS / bpm
        i = int(lag)
        f = lag - i
        if i + 1 >= len(ac):
            continue
        v = ac[i] * (1 - f) + ac[i + 1] * f
        # add the 2x and 4x lags so the bar-level periodicity backs up the beat period
        for m in (2, 4):
            j = int(lag * m)
            if j + 1 < len(ac):
                v += 0.5 * ac[j]
        if prefer[0] <= bpm <= prefer[1]:
            v *= 1.08                                   # dance music: favour the usual range
        if v > best:
            best, best_lag = v, lag
    coarse = 60.0 * FPS / best_lag
    # refine tempo and phase together: the beat comb that collects the most onset energy over the
    # whole track (a 0.1 BPM error drifts a beat in a few minutes, so this matters for cue placement)
    xs = np.arange(n, dtype="float64")
    best = (-1.0, coarse, 0.0)
    for bpm in np.arange(coarse - 1.2, coarse + 1.2, 0.01):
        period = 60.0 * FPS / bpm
        phases = np.arange(0, period, 0.5)
        k = np.arange(int((n - 2) / period))
        pos = phases[:, None] + k[None, :] * period
        pos = pos[:, :]
        valid = pos < n - 1
        val = np.interp(np.where(valid, pos, 0), xs, onset) * valid
        sc = val.sum(axis=1)
        i = int(np.argmax(sc))
        if sc[i] > best[0]:
            best = (sc[i], bpm, phases[i])
    _, bpm, ph = best
    period = 60.0 * FPS / bpm
    beats = np.arange(ph, n - 1, period)
    return bpm, beats


def analyse(x):
    """x: mono float32 at SR. Returns dict(bpm, downbeat, bars, cues=[(name, seconds)])."""
    S = _stft_mag(x)
    freqs = np.fft.rfftfreq(NFFT, 1 / SR)
    L = np.log1p(S * 10)
    flux = np.maximum(0, np.diff(L, axis=0)).sum(axis=1)
    flux = np.concatenate([[0], flux])
    # emphasise the kick/bass band for tempo and downbeats
    low = (freqs >= 30) & (freqs <= 160)
    lowflux = np.concatenate([[0], np.maximum(0, np.diff(L[:, low], axis=0)).sum(axis=1)])
    onset = flux / (flux.max() + 1e-9) + lowflux / (lowflux.max() + 1e-9)
    bpm, beats = tempo_and_beats(onset)
    # on the beat or on the off-beat? House has the kick on the beat and hats (and often the bass)
    # on the off-beats, so pick the half-period phase with the most low-end punch and least hi-hat
    high = freqs >= 3000
    hiflux = np.concatenate([[0], np.maximum(0, np.diff(L[:, high], axis=0)).sum(axis=1)])
    kick = np.concatenate([[0], np.maximum(0, np.diff(L[:, (freqs >= 30) & (freqs <= 100)], axis=0)).sum(axis=1)])
    period = 60.0 * FPS / bpm
    xs = np.arange(len(onset), dtype="float64")

    def at(sig, pos):
        pos = pos[pos < len(sig) - 1]
        return np.interp(pos, xs, sig / (sig.max() + 1e-9)).mean()
    if at(kick, beats) - at(hiflux, beats) < at(kick, beats + period / 2) - at(hiflux, beats + period / 2):
        beats = beats - period / 2 if beats[0] >= period / 2 else beats + period / 2
    # a beat right at the very start can sit just before frame 0: extend the grid back to it
    while beats[0] - period > -(OFFSET * FPS) - 1:
        beats = np.concatenate([[beats[0] - period], beats])
    beats = np.maximum(beats, 0)
    nb = len(beats)
    if nb < 32:
        return {"bpm": round(float(bpm), 2), "downbeat": float(beats[0] / FPS + OFFSET) if nb else 0.0, "bars": [], "cues": []}

    rms = np.sqrt((S ** 2).mean(axis=1))
    lowE = S[:, low].mean(axis=1)
    beat_idx = np.round(beats).astype(int)
    seg_low = np.array([lowE[beat_idx[i]:beat_idx[i + 1]].mean() for i in range(nb - 1)])
    seg_rms = np.array([rms[beat_idx[i]:beat_idx[i + 1]].mean() for i in range(nb - 1)])
    seg_on = np.array([lowflux[max(0, beat_idx[i] - 2):beat_idx[i] + 3].max() for i in range(nb - 1)])

    # downbeat: which of the 4 beat phases best lines up with changes in the low end (bars and phrases
    # start on beat 1, so energy changes land there)
    lowd = np.abs(np.diff(np.log(seg_low + 1e-6), prepend=np.log(seg_low[0] + 1e-6)))
    db_scores = [lowd[k::4].mean() + 0.5 * seg_on[k::4].mean() / (seg_on.mean() + 1e-9) * lowd.mean() for k in range(4)]
    k0 = int(np.argmax(db_scores))

    # where the music starts (skip silence/lead-in): first beat whose level is within 30 dB of the loud part
    loud = np.percentile(seg_rms, 90)
    first = next((i for i in range(nb - 1) if seg_rms[i] > loud * 0.03), 0)
    back = first - ((first - k0) % 4)                   # the bar start at or before it
    first = back if (first - back) <= 1 and back >= 0 else first + ((k0 - first) % 4)
    bar_starts = list(range(first, nb - 1, 4))
    bars = [float(beats[i] / FPS + OFFSET) for i in bar_starts]

    def block(i0, nbeats=32):
        a, b = i0, min(nb - 1, i0 + nbeats)
        if b <= a:
            return 0.0, 0.0
        return float(seg_low[a:b].mean()), float(seg_rms[a:b].mean())

    # 8-bar phrases from the first downbeat, up to where the music ends
    last_loud = max([i for i in range(nb - 1) if seg_rms[i] > loud * 0.03], default=nb - 2)
    phrase_starts = [i for i in bar_starts[::8] if i < last_loud - 8]
    lows = np.array([block(i)[0] for i in phrase_starts])
    full = np.percentile(lows, 75) if len(lows) else 0
    has_bass = lows > full * 0.45
    t = lambda i: round(float(beats[i] / FPS + OFFSET), 3)
    cues = [("Start", t(first))]
    nph = len(phrase_starts)

    # Mix in: where the groove is fully in. If the track opens with a thin intro, that's the first
    # phrase where the low end comes in properly; if the bass is there from the start, the Start cue
    # already covers that, so mark 32 bars in (16 on short tracks) as the usual point to blend across
    if lows[0] > full * 0.7:
        mix = 4 if nph >= 16 else 2
    else:
        mix = next((j for j in range(1, nph) if has_bass[j] and lows[j] > full * 0.7
                    and lows[j] > lows[j - 1] * 1.25), None)
        if mix is None or mix > nph // 2:
            mix = next((j for j in range(1, nph // 2 + 1) if lows[j] > full * 0.7), min(2, nph - 1))
    mix = min(mix, nph - 1)
    if mix > 0:
        cues.append(("Mix in", t(phrase_starts[mix])))

    # Breaks and drops: phrases where the low end falls away after a full section, and where it comes back
    j = mix + 1
    seen_full = True
    while j < nph - 1 and len(cues) < 7:
        if seen_full and not has_bass[j] and j < nph - 2:
            cues.append(("Break", t(phrase_starts[j])))
            seen_full = False
            # the drop is the next phrase with the bass back (also check bar by bar inside the break)
            k = j + 1
            while k < nph and not has_bass[k]:
                k += 1
            if k < nph:
                # refine to the bar where the low end jumps, within the phrase before
                hi_bar = bar_starts.index(phrase_starts[k])
                brk_bar = bar_starts.index(phrase_starts[j])
                lo_bar = max(hi_bar - 8, brk_bar + 4)          # a drop at least 4 bars into the break
                best_bar, best_jump = hi_bar, 0
                for bb in range(max(lo_bar, 1), hi_bar + 1):
                    a = bar_starts[bb]
                    prev = seg_low[bar_starts[bb - 1]:a].mean() if a > bar_starts[bb - 1] else 0
                    nxt = seg_low[a:a + 4].mean()
                    jump = nxt - prev
                    if jump > best_jump and (hi_bar - bb) % 4 == 0:      # stay on 4-bar boundaries
                        best_bar, best_jump = bb, jump
                cues.append(("Drop", t(bar_starts[best_bar])))
                seen_full = True
                j = k + 1
                continue
        j += 1

    # Outro: the last phrase start after which the low end thins out for good; else 32 bars from the end
    # Outro: in the last 40%, the last phrase where the low end drops clearly and stays down;
    # otherwise 32 bars before the music ends
    out_j = None
    for jj in range(nph - 1, max(mix, int(nph * 0.6)) - 1, -1):
        if jj >= 1 and lows[jj] < lows[jj - 1] * 0.8 and all(lows[q] < lows[jj - 1] * 0.88 for q in range(jj, nph)):
            out_j = jj
            break
    if out_j is None:
        out_j = max(mix + 1, nph - 4)
    if 0 < out_j < nph and t(phrase_starts[out_j]) > cues[-1][1] + 8:
        cues.append(("Outro", t(phrase_starts[out_j])))

    # keep order, drop anything too close to the previous cue, and never two Breaks (or two Drops)
    # in a row: a dip inside a breakdown is still the same breakdown
    out = []
    for name, sec in sorted(cues, key=lambda c: c[1]):
        if out and sec - out[-1][1] < 60.0 / bpm * 16:          # under 4 bars apart
            continue
        if out and name in ("Break", "Drop") and out[-1][0] == name:
            continue
        if name == "Drop" and not any(n == "Break" for n, _ in out):
            continue
        out.append((name, sec))
    return {"bpm": round(float(bpm), 2), "downbeat": t(first), "bars": bars[:4], "cues": out[:8],
            "phrases": [[t(i), round(float(l / (full + 1e-9)), 2)] for i, l in zip(phrase_starts, lows)]}


