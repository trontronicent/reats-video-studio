"""Seamless audio loop detection for a2v (CPU only, 0 VRAM).

Pure numpy + PyAV (no librosa: it would drag numba into the ComfyUI venv, which pins numpy).
Pipeline: decode mono 22.05 kHz -> log-mel -> onset envelope -> tempo (autocorr) -> beats (DP, Ellis 2007)
-> downbeat phase -> candidates on bar starts for 1/2/4/8 bars <= max_seconds -> score -> zero-cross snap -> dedup.

Loop length is the LTX clip length ((8n+1)/fps) closest to the musical length, because that is what the
generation actually trims. The musical/LTX mismatch is reported (drift_ms) and penalised, since the
seam is only clean when both agree.
"""
import os
import threading

import numpy as np

SR = 22050
HOP = 512
NFFT = 2048
N_MELS = 64
_cache = {}
_lock = threading.Lock()


def decode_mono(path, sr=SR):
    import av
    out = []
    with av.open(path) as c:
        rs = av.AudioResampler(format="flt", layout="mono", rate=sr)
        for fr in c.decode(audio=0):
            for r in rs.resample(fr):
                out.append(r.to_ndarray().reshape(-1))
        for r in rs.resample(None):
            out.append(r.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) if out else np.zeros(0, np.float32)


def _mel_fb(sr, nfft, n_mels, fmin=30.0, fmax=None):
    fmax = fmax or sr / 2
    hz2mel = lambda f: 2595.0 * np.log10(1.0 + f / 700.0)
    mel2hz = lambda m: 700.0 * (10 ** (m / 2595.0) - 1.0)
    pts = mel2hz(np.linspace(hz2mel(fmin), hz2mel(fmax), n_mels + 2))
    freqs = np.linspace(0, sr / 2, nfft // 2 + 1)
    fb = np.zeros((n_mels, len(freqs)), np.float32)
    for i in range(n_mels):
        l, c, r = pts[i], pts[i + 1], pts[i + 2]
        fb[i] = np.clip(np.minimum((freqs - l) / (c - l), (r - freqs) / (r - c)), 0, None)
    return fb, freqs


def analyse(y, sr=SR):
    """Return power spectrogram features shared by every stage."""
    if len(y) < NFFT:
        y = np.pad(y, (0, NFFT - len(y)))
    yp = np.pad(y, (NFFT // 2, NFFT // 2), mode="reflect")
    n = 1 + (len(yp) - NFFT) // HOP
    frames = np.lib.stride_tricks.as_strided(yp, (n, NFFT), (yp.strides[0] * HOP, yp.strides[0]))
    S = np.abs(np.fft.rfft(frames * np.hanning(NFFT).astype(np.float32), axis=1)) ** 2  # (T, F)
    fb, freqs = _mel_fb(sr, NFFT, N_MELS)
    mel = S @ fb.T
    logmel = 10 * np.log10(np.maximum(mel, 1e-10))
    logmel = np.maximum(logmel, logmel.max() - 80.0)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    voc = (freqs >= 300) & (freqs <= 3400)
    vratio = S[:, voc].sum(1) / (S.sum(1) + 1e-12)
    flux = np.maximum(0, np.diff(logmel, axis=0)).mean(1)
    onset = np.concatenate([[0], flux])
    w = int(round(0.5 * sr / HOP))
    onset = np.maximum(0, onset - np.convolve(onset, np.ones(w) / w, mode="same"))
    return {"logmel": logmel, "rms": rms, "vratio": vratio, "onset": onset, "fps": sr / HOP}


def estimate_tempo(onset, fr, lo=60.0, hi=200.0):
    o = onset - onset.mean()
    ac = np.correlate(o, o, mode="full")[len(o) - 1:]
    lags = np.arange(len(ac))
    bpm = 60.0 * fr / np.maximum(lags, 1)
    ok = (bpm >= lo) & (bpm <= hi)
    prior = np.exp(-0.5 * (np.log2(np.maximum(bpm, 1) / 120.0) / 1.0) ** 2)
    sc = np.where(ok, ac * prior, -np.inf)
    lag = int(np.argmax(sc))
    # parabolic refinement for a non-integer period
    if 1 <= lag < len(ac) - 1:
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        d = a - 2 * b + c
        off = 0.5 * (a - c) / d if d else 0.0
    else:
        off = 0.0
    period = lag + float(np.clip(off, -0.5, 0.5))
    return 60.0 * fr / period, period


def track_beats(onset, period, tightness=100.0):
    """Dynamic-programming beat tracker (Ellis 2007)."""
    n = len(onset)
    norm = onset / (onset.std() + 1e-9)
    score = norm.copy()
    back = -np.ones(n, int)
    lo, hi = int(round(period * 0.5)), int(round(period * 2.0))
    for t in range(lo, n):
        a, b = max(0, t - hi), t - lo + 1
        if b <= a:
            continue
        prev = np.arange(a, b)
        pen = -tightness * np.log((t - prev) / period) ** 2
        cand = score[a:b] + pen
        k = int(np.argmax(cand))
        if cand[k] > 0:
            score[t] = norm[t] + cand[k]
            back[t] = a + k
    tail = max(1, int(period))
    t = n - tail + int(np.argmax(score[-tail:]))
    beats = []
    while t >= 0:
        beats.append(t)
        t = back[t]
    return np.array(beats[::-1], int)


def _zero_cross(y, idx, win):
    a, b = max(1, idx - win), min(len(y) - 1, idx + win)
    seg = y[a - 1:b]
    zc = np.where((seg[:-1] <= 0) & (seg[1:] > 0))[0]  # rising crossings keep the phase consistent
    if not len(zc):
        return idx
    zc = zc + a
    return int(zc[np.argmin(np.abs(zc - idx))])


def _patch(m, f0, n):
    f0 = int(max(0, f0))
    return m[f0:f0 + n]


def _corr(a, b):
    if a.shape != b.shape or a.size == 0:
        return 0.0
    a = a - a.mean(); b = b - b.mean()
    d = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / d) if d > 0 else 0.0


def ltx_frames(sec, fps):
    return max(9, 8 * max(1, int(round(sec * fps / 8.0))) + 1)


def detect(y, sr=SR, max_seconds=8.0, fps=24, top_n=12):
    dur = len(y) / float(sr)
    if dur < 2.0:
        return {"bpm": 0, "duration": round(dur, 3), "beats": 0, "loops": [], "reason": "too_short"}
    F = analyse(y, sr)
    fr = F["fps"]
    bpm, period = estimate_tempo(F["onset"], fr)
    beats = track_beats(F["onset"], period)
    if len(beats) < 8:
        return {"bpm": round(bpm, 1), "duration": round(dur, 3), "beats": int(len(beats)), "loops": [], "reason": "no_beats"}
    # local beat period from the tracked grid is more precise than the global estimate
    # (least-squares slope avoids the integer-frame quantisation of median(diff))
    d = np.diff(beats)
    keep = np.abs(d - np.median(d)) <= 0.25 * np.median(d)
    idx = np.concatenate([[0], np.cumsum(np.where(keep, 1, np.round(d / np.median(d))))])
    bp = float(np.polyfit(idx, beats, 1)[0])
    bpm = 60.0 * fr / bp
    # downbeat phase: low-band energy + onset strength on every 4th beat
    low = F["logmel"][:, :8].mean(1)
    strength = F["onset"] / (F["onset"].max() + 1e-9) + (low - low.min()) / (np.ptp(low) + 1e-9)
    phase = int(np.argmax([strength[beats[k::4]].mean() for k in range(4)]))
    bar_starts = beats[phase::4]

    rms, vr, lm = F["rms"], F["vratio"], F["logmel"]
    med_rms = float(np.median(rms[rms > 1e-4])) if np.any(rms > 1e-4) else 1e-4
    v_base = float(np.percentile(vr, 30)); v_med = float(np.median(vr))
    q = max(2, int(round(0.25 * fr)))  # 250 ms patch
    zwin = int(0.005 * sr)

    lengths = []
    for bars in (8, 4, 2, 1):
        musical = bars * 4 * bp / fr
        fr_n = ltx_frames(musical, fps)
        while fr_n > 9 and fr_n / fps > max_seconds + 1e-6:
            fr_n -= 8
        L = fr_n / float(fps)
        if musical <= max_seconds + 0.25 and L >= 1.0 and abs(L - musical) < 0.25 * musical:
            lengths.append((bars, musical, fr_n, L))
    cands = []
    for bars, musical, fr_n, L in lengths:
        nL = int(round(L * fr))
        bar_f = int(round(4 * bp))
        drift = L - musical
        for s in bar_starts:
            e = s + nL
            if e + q >= len(rms) or s - q < 0:
                continue
            seg = rms[s:e]
            if seg.mean() < 0.12 * med_rms or 20 * np.log10(seg.mean() + 1e-12) < -45:
                continue  # silence
            # what follows the loop end should sound like the loop start, and what precedes them both should match too
            sim = 0.65 * _corr(_patch(lm, e, q), _patch(lm, s, q)) + 0.35 * _corr(_patch(lm, e - q, q), _patch(lm, s - q, q))
            b = min(bar_f, nL // 2)
            r1, r2 = rms[s:s + b].mean(), rms[e - b:e].mean()
            rdrift = abs(20 * np.log10((r1 + 1e-9) / (r2 + 1e-9)))
            # fade-in/out or drop inside the loop: large energy swing between halves
            h1, h2 = seg[:len(seg) // 2].mean(), seg[len(seg) // 2:].mean()
            swing = abs(20 * np.log10((h1 + 1e-9) / (h2 + 1e-9)))
            vloop = float(vr[s:e].mean())
            vthr = max(0.45, v_base + 0.12)
            has_vocals = bool(vloop > vthr)
            cw = max(1, int(0.1 * fr))
            # band ratio also spikes on snares/hats, so only judge the cut when the loop actually carries vocals
            clean = (not has_vocals) or bool(max(vr[max(0, s - cw):s + cw].mean(), vr[max(0, e - cw):e + cw].mean()) <= vthr)
            score = (0.55 * max(0.0, sim)
                     + 0.2 * (1 - min(1.0, rdrift / 6.0))
                     + 0.1 * (1 - min(1.0, swing / 9.0))
                     + 0.1 * (1 - min(1.0, abs(drift) / 0.1))
                     + 0.05 * clean)
            cands.append(dict(s=int(s), e=int(e), bars=bars, frames=int(fr_n), L=float(L), musical=float(musical), drift=float(drift),
                              score=float(score), sim=float(sim), rdrift=float(rdrift), has_vocals=has_vocals, clean=clean))
    cands.sort(key=lambda c: -c["score"])
    picked = []
    for c in cands:
        if any(min(c["e"], p["e"]) - max(c["s"], p["s"]) > 0.5 * min(c["e"] - c["s"], p["e"] - p["s"]) for p in picked):
            continue
        picked.append(c)
        if len(picked) >= top_n:
            break
    loops = []
    for c in picked:
        s_smp = _zero_cross(y, int(round(c["s"] * HOP)), zwin)
        e_smp = _zero_cross(y, s_smp + int(round(c["L"] * sr)), zwin)
        loops.append({
            "start": round(s_smp / sr, 4), "end": round(e_smp / sr, 4), "length": round((e_smp - s_smp) / sr, 4),
            "ltx_length": round(c["L"], 4), "ltx_frames": c["frames"], "bars": c["bars"], "beats": c["bars"] * 4,
            "musical_length": round(c["musical"], 4), "drift_ms": round(c["drift"] * 1000, 1),
            "score": round(100 * c["score"], 1), "similarity": round(c["sim"], 3), "rms_drift_db": round(c["rdrift"], 2),
            "has_vocals": c["has_vocals"], "clean_cut": c["clean"],
        })
    return {"bpm": round(bpm, 2), "duration": round(dur, 3), "beats": int(len(beats)), "loops": loops,
            "lengths": [{"bars": b, "frames": f, "seconds": round(L, 3)} for b, _, f, L in lengths]}


def detect_file(path, max_seconds=8.0, fps=24, top_n=12):
    max_seconds = float(min(20.0, max(1.0, max_seconds)))
    fps = int(fps) if int(fps) > 0 else 24
    top_n = int(min(50, max(1, top_n)))
    key = (path, os.path.getmtime(path), max_seconds, fps, top_n)
    with _lock:
        if key in _cache:
            return _cache[key]
    res = detect(decode_mono(path), SR, max_seconds, fps, top_n)
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = res
    return res


def export_loops(path, loops, out_dir, sr=44100):
    """Optional: write each loop as 44.1 kHz stereo WAV via ffmpeg. Returns file names."""
    import subprocess
    import common as C
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(path))[0]
    names = []
    for i, lp in enumerate(loops):
        fn = "%s_loop%02d_%.3f.wav" % (base, i + 1, lp["start"])
        out = os.path.join(out_dir, fn)
        if not os.path.exists(out):
            subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-ss", "%.4f" % lp["start"], "-i", path,
                            "-t", "%.4f" % lp["length"], "-vn", "-acodec", "pcm_s16le", "-ar", str(sr), "-ac", "2", out],
                           capture_output=True, timeout=60, check=True)
        names.append(fn)
    return names
