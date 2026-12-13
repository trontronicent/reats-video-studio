"""Beat grid analysis and grid maths (CPU only, numpy).

A grid maps beat numbers to song time with anchors {"beat", "t", "lock"}: linear between anchors, extrapolated with the
nearest section's tempo outside them. A steady song needs two anchors, a live recording one every few bars. Beat 0 is a
downbeat; "meter" lists where bars of `num` beats start.

Pipeline of analyze(): broadband onset envelope (hop 128) -> tempo per 8 s window, Viterbi over windows so tempo steps
are followed but octave flips are not -> dynamic-programming beat tracker (Ellis 2007) with a time-varying period, run
twice (second pass with the period measured from the first) -> gaps and doubles repaired -> every beat pulled onto the
transient of a fine envelope -> downbeat phase -> greedy piecewise-linear fit (least squares, knots added where the
locally averaged residual exceeds the tolerance). Locked anchors survive re-analysis unchanged.
"""
import math

import numpy as np

SR = 22050
HOP = 128                     # 5.8 ms: tempo & tracking envelope
NFFT = 1024
FINE_HOP = 32                 # 1.45 ms: transient refinement envelope
FINE_NFFT = 256
TOL = 1.0 / 60.0              # half a frame at 30 fps: grids are shared by projects of any frame rate
MIN_BPM, MAX_BPM = 55.0, 215.0
OCT_COST, JUMP_COST = 6.0, 12.0  # tempo-curve Viterbi: per octave of change, extra for a half/double-time flip
TIGHT1, TIGHT2 = 60.0, 400.0     # DP tightness: first pass loose (finds tempo steps), second pass firm (no phase slips)
CONST_SHARE = 0.9                # constant grid wins when it puts this share of the clear beats within 25 ms
STRONG = 0.5                     # beats weaker than this (x the typical beat's onset) do not shape the grid
REFINE_WIN = 0.015               # transient refinement window (s): wider windows grab neighbouring hats and snares
LATENCY = 0.0                 # seconds the fine envelope peaks after the transient (measured ~1 ms on synthetic drums)


# ---------------------------------------------------------------- grid maths (mirrors static/editor_grid.js)
def _anchors(g):
    return sorted(g.get("anchors") or [], key=lambda a: a["beat"])


def section_spb(g, i=None):
    """seconds per beat of section i (between anchor i and i+1); one-anchor grids use g["bpm"]"""
    A = _anchors(g)
    if len(A) < 2:
        return 60.0 / float(g.get("bpm") or 120.0)
    i = 0 if i is None else max(0, min(len(A) - 2, i))
    return (A[i + 1]["t"] - A[i]["t"]) / (A[i + 1]["beat"] - A[i]["beat"])


def time_of(g, beat):
    A = _anchors(g)
    if not A:
        return None
    if len(A) == 1:
        return A[0]["t"] + (beat - A[0]["beat"]) * section_spb(g)
    i = 0
    while i < len(A) - 2 and beat > A[i + 1]["beat"]:
        i += 1
    a, b = A[i], A[i + 1]
    return a["t"] + (beat - a["beat"]) * (b["t"] - a["t"]) / (b["beat"] - a["beat"])


def beat_of(g, t):
    A = _anchors(g)
    if not A:
        return None
    if len(A) == 1:
        return A[0]["beat"] + (t - A[0]["t"]) / section_spb(g)
    i = 0
    while i < len(A) - 2 and t > A[i + 1]["t"]:
        i += 1
    a, b = A[i], A[i + 1]
    return a["beat"] + (t - a["t"]) * (b["beat"] - a["beat"]) / (b["t"] - a["t"])


def mean_bpm(g):
    A = _anchors(g)
    if len(A) < 2:
        return float(g.get("bpm") or 0) or None
    return 60.0 * (A[-1]["beat"] - A[0]["beat"]) / (A[-1]["t"] - A[0]["t"])


def legacy(bpm, offset):
    """grid of an item analysed before grids existed (constant tempo, first beat taken as a downbeat)"""
    if not bpm or offset is None:
        return None
    return {"anchors": [{"beat": 0, "t": round(float(offset), 4), "lock": False}], "bpm": float(bpm),
            "meter": [{"beat": 0, "num": 4}], "source": "legacy"}


def validate(g):
    """normalised copy of a grid, or ValueError"""
    if not isinstance(g, dict):
        raise ValueError("grid must be an object")
    A = []
    for a in g.get("anchors") or []:
        A.append({"beat": int(a["beat"]), "t": round(float(a["t"]), 4), "lock": bool(a.get("lock"))})
    A.sort(key=lambda a: a["beat"])
    if not A or len(A) > 5000:
        raise ValueError("grid needs 1..5000 anchors")
    for p, q in zip(A, A[1:]):
        if q["beat"] <= p["beat"] or q["t"] <= p["t"]:
            raise ValueError("anchors must rise in beat and time")
        bpm = 60.0 * (q["beat"] - p["beat"]) / (q["t"] - p["t"])
        if not 20 <= bpm <= 400:
            raise ValueError("tempo out of range")
    out = {"anchors": A, "source": "edited" if g.get("source") == "edited" else str(g.get("source") or "auto")[:12]}
    if len(A) == 1:
        bpm = float(g.get("bpm") or 0)
        if not 20 <= bpm <= 400:
            raise ValueError("one-anchor grid needs bpm 20..400")
        out["bpm"] = round(bpm, 4)
    M = []
    for m in g.get("meter") or []:
        num = int(m["num"])
        if not 1 <= num <= 16:
            raise ValueError("meter 1..16")
        M.append({"beat": int(m["beat"]), "num": num})
    M.sort(key=lambda m: m["beat"])
    dedup = []
    for m in M:
        if dedup and dedup[-1]["beat"] == m["beat"]:
            dedup[-1] = m
        else:
            dedup.append(m)
    if not dedup or dedup[0]["beat"] > min(0, A[0]["beat"]):
        dedup.insert(0, {"beat": min(0, A[0]["beat"]) if not dedup else min(0, A[0]["beat"], dedup[0]["beat"]),
                         "num": dedup[0]["num"] if dedup else 4})
    out["meter"] = dedup
    warn = [[int(a), int(b)] for a, b in (g.get("warn") or [])][:500]
    if warn:
        out["warn"] = warn
    return out


# ---------------------------------------------------------------- envelopes
def _frames(y, nfft, hop):
    yp = np.pad(y, (nfft // 2, nfft // 2), mode="reflect" if len(y) > nfft else "constant")
    n = 1 + (len(yp) - nfft) // hop
    return np.lib.stride_tricks.as_strided(yp, (n, nfft), (yp.strides[0] * hop, yp.strides[0]), writeable=False)


def onset_envelope(y, sr=SR, hop=HOP, nfft=NFFT):
    """log-mel spectral flux weighted by region (bass > mids > highs); frame i is time i*hop/sr"""
    from loop_detector import _mel_fb
    fb, _ = _mel_fb(sr, nfft, 40, fmin=30.0, fmax=min(8000.0, sr / 2))
    centers = np.linspace(2595 * np.log10(1 + 30 / 700), 2595 * np.log10(1 + min(8000.0, sr / 2) / 700), 42)[1:-1]
    hz = 700 * (10 ** (centers / 2595) - 1)
    # each region counts as a whole, whatever its band count: bass (kick) leads, mids (snare, chords) follow, the highs
    # (hats, often on the off-beat) only help - a plain broadband flux would lock the grid onto the off-beat
    regions = [(hz < 200, 0.6), ((hz >= 200) & (hz < 2500), 0.3), (hz >= 2500, 0.1)]
    w = sum(np.where(m, wt / max(1, m.sum()), 0.0) for m, wt in regions)
    F = _frames(y.astype(np.float32), nfft, hop)
    win = np.hanning(nfft).astype(np.float32)
    out, prev = [], None
    for s in range(0, len(F), 4096):                     # chunks keep memory flat for long songs
        S = np.abs(np.fft.rfft(F[s:s + 4096] * win, axis=1)) ** 2
        lm = 10 * np.log10(np.maximum(S @ fb.T, 1e-10))
        if prev is not None:
            lm = np.vstack([prev, lm])
        out.append(np.maximum(0, np.diff(lm, axis=0)) @ w / w.sum() if len(lm) > 1 else np.zeros(0))
        prev = lm[-1:]
    flux = np.concatenate([[0.0]] + out)
    top = flux.max() if len(flux) else 0
    flux = np.minimum(flux, top)
    k = max(3, int(round(0.3 * sr / hop)))
    loc = np.convolve(flux, np.ones(k) / k, mode="same")
    return np.maximum(0, flux - loc)


def fine_envelope(y, sr=SR, hop=FINE_HOP, nfft=FINE_NFFT):
    """linear-power broadband flux on a short window: its peak sits on the transient (no log early bias)"""
    F = _frames(y.astype(np.float32), nfft, hop)
    win = np.hanning(nfft).astype(np.float32)
    e = np.concatenate([(F[s:s + 16384] ** 2) @ (win ** 2) for s in range(0, len(F), 16384)])
    e = np.sqrt(e)
    return np.concatenate([[0.0], np.maximum(0, np.diff(e))])


# ---------------------------------------------------------------- tempo curve
def tempo_curve(onset, fr, win_s=8.0, step_s=1.0, hint_bpm=None):
    """(centers_in_frames, period_in_frames) per window; Viterbi keeps the tempo continuous unless the music jumps"""
    lmin, lmax = int(math.floor(60 * fr / MAX_BPM)), int(math.ceil(60 * fr / MIN_BPM))
    L = np.arange(lmin, lmax + 1)
    W, S = int(win_s * fr), max(1, int(step_s * fr))
    n = len(onset)
    starts = list(range(0, max(1, n - W + 1), S)) or [0]
    if starts[-1] + W < n:
        starts.append(max(0, n - W))
    bpm = 60.0 * fr / L
    if hint_bpm and MIN_BPM <= hint_bpm <= MAX_BPM:
        prior = np.exp(-0.5 * (np.log2(bpm / float(hint_bpm)) / 0.45) ** 2)
    else:
        prior = np.exp(-0.5 * (np.log2(bpm / 120.0) / 0.85) ** 2)
    raw_obs, pks, cen = [], [], []
    for s in starts:
        o = onset[s:s + W] - onset[s:s + W].mean()
        e = float(o @ o) + 1e-9
        ac = np.array([o[:-l] @ o[l:] / (len(o) - l) for l in range(1, 2 * lmax + 2)]) * len(o) / e
        sc = ac[L - 1] + 0.5 * ac[np.minimum(2 * L - 1, len(ac) - 1)]      # a beat period also repeats at 2x
        sc = np.maximum(sc, 0) * prior
        pk = float(sc.max())
        pks.append(pk)
        raw_obs.append(sc / (pk + 1e-9))
        cen.append(s + min(W, n - s) / 2)
    raw_obs = np.array(raw_obs)
    # weight windows by rhythmic clarity so quiet / beatless intros and breakdowns carry the neighbouring tempo
    med_pk = float(np.median(pks)) if pks else 1.0
    weights = np.clip(np.array(pks) / (med_pk + 1e-9), 0.15, 1.0)
    obs = raw_obs * weights[:, None]
    lg = np.log2(L)
    dl = np.abs(lg[:, None] - lg[None, :])
    # cost of a tempo change between windows; a jump of about an octave (the tracker flipping to half / double time)
    # costs extra, real tempo changes (even 100 -> 150) do not
    trans = OCT_COST * dl + JUMP_COST * (np.abs(dl - 1) < 0.15)
    cost = -obs[0].copy()
    back = np.zeros(obs.shape, int)
    for i in range(1, len(obs)):
        tot = cost[:, None] + trans                                      # [from, to]
        back[i] = np.argmin(tot, axis=0)
        cost = tot[back[i], np.arange(len(L))] - obs[i]
    path = [int(np.argmin(cost))]
    for i in range(len(obs) - 1, 0, -1):
        path.append(back[i][path[-1]])
    path = path[::-1]
    # octave consolidation: if the path split between half-time and full-time (e.g. half-time intro -> full drop),
    # fold the whole song onto whichever single octave scores better globally
    p_arr = np.array([float(L[k]) for k in path])
    if len(p_arr) >= 4 and abs(math.log2(p_arr.max() / p_arr.min()) - 1.0) < 0.18:
        mid = math.sqrt(p_arr.min() * p_arr.max())
        fast_med = float(np.median(p_arr[p_arr <= mid]))
        slow_med = float(np.median(p_arr[p_arr > mid]))
        if abs(math.log2(slow_med / fast_med) - 1.0) < 0.15:
            def _fold(to_fast):
                tot, folded = 0.0, []
                for i, k in enumerate(path):
                    p = L[k]
                    p2 = p / 2.0 if (to_fast and p > mid) else (p * 2.0 if (not to_fast and p <= mid) else p)
                    k2 = int(np.argmin(np.abs(L - p2)))
                    tot += float(obs[i, k2])
                    folded.append(k2)
                return tot, folded
            sf, pf = _fold(True)
            ss, ps = _fold(False)
            fast_bpm = 60.0 * fr / fast_med
            slow_bpm = 60.0 * fr / slow_med
            if hint_bpm and MIN_BPM <= hint_bpm <= MAX_BPM:
                path = pf if abs(math.log2(fast_bpm / hint_bpm)) <= abs(math.log2(slow_bpm / hint_bpm)) else ps
            else:
                path = pf if sf >= ss * (0.95 if 85.0 <= fast_bpm <= 170.0 else 1.0) else ps
    per = []
    for i, k in enumerate(path):                                         # parabolic refinement on the window's score
        o = raw_obs[i]
        off = 0.0
        if 0 < k < len(L) - 1:
            a, b, c = o[k - 1], o[k], o[k + 1]
            d = a - 2 * b + c
            off = float(np.clip(0.5 * (a - c) / d, -0.5, 0.5)) if d else 0.0
        per.append(L[k] + off)
    return np.array(cen), np.array(per)


# ---------------------------------------------------------------- beat tracking
def track(onset, period, tightness=TIGHT1):
    """Ellis DP with a period per frame (array, same length as onset)"""
    n = len(onset)
    norm = onset / (onset.std() + 1e-9)
    score = norm.copy()
    back = -np.ones(n, int)
    for t in range(1, n):
        p = period[t]
        a, b = max(0, int(t - 2 * p)), int(t - 0.5 * p) + 1
        if b <= a:
            continue
        prev = np.arange(a, b)
        cand = score[a:b] - tightness * np.log((t - prev) / p) ** 2
        k = int(np.argmax(cand))
        if cand[k] > 0:
            score[t] = norm[t] + cand[k]
            back[t] = a + k
    tail = max(1, int(period[-1]))
    t = n - tail + int(np.argmax(score[-tail:]))
    out = []
    while t >= 0:
        out.append(t)
        t = back[t]
    return np.array(out[::-1], float)


def _local_period(beats, n):
    """per-frame period from tracked beats (median of nearby intervals)"""
    d = np.diff(beats)
    med = np.array([np.median(d[max(0, i - 3):i + 4]) for i in range(len(d))])
    mid = (beats[:-1] + beats[1:]) / 2
    return np.interp(np.arange(n), mid, med)


def repair(beats, period_at, onset=None):
    """insert beats into gaps of ~k periods, drop weaker of two beats closer than 0.65 periods"""
    out = [beats[0]]
    def _strength(x):
        if onset is None:
            return 1.0
        ix = int(round(x))
        return float(onset[max(0, ix - 2):ix + 3].max())
    for b in beats[1:]:
        p = period_at(out[-1])
        r = (b - out[-1]) / p
        if r < 0.65:
            if onset is not None and _strength(b) > _strength(out[-1]):
                out[-1] = b
            continue
        if r > 1.6:
            k = int(round(r))
            a = out[-1]                         # fixed first: extending `out` moves out[-1] while the beats go in
            out.extend(a + (b - a) * j / k for j in range(1, k))
        out.append(b)
    return np.array(out)


def refine(times, fine, fine_fr, spb):
    """pull each beat (seconds) onto the strongest transient within +-min(REFINE_WIN, spb/8)"""
    out = []
    for t, s in zip(times, spb):
        w = min(REFINE_WIN, s / 8)
        a, b = max(1, int((t - w) * fine_fr)), min(len(fine) - 1, int((t + w) * fine_fr) + 1)
        if b - a < 3:
            out.append(t)
            continue
        k = a + int(np.argmax(fine[a:b]))
        off = 0.0
        if 0 < k < len(fine) - 1:
            p, q, r = fine[k - 1], fine[k], fine[k + 1]
            d = p - 2 * q + r
            off = float(np.clip(0.5 * (p - r) / d, -0.5, 0.5)) if d else 0.0
        out.append((k + off) / fine_fr - LATENCY)
    return np.array(out)


def downbeat_phase(y, sr, times, num=4):
    """bar-start phase in 0..num-1: combines kick accent (<120 Hz) with beat-synchronous log-mel spectral novelty
    so 4-on-the-floor songs (equal kicks on every beat, chords/bass changing on bar 1) are detected too"""
    w80 = max(16, int(round(0.080 * sr)))
    mask = np.fft.rfftfreq(w80, 1.0 / sr) < 120.0
    win = np.hanning(w80).astype(np.float32)
    bass = np.zeros(len(times))
    for i, t in enumerate(times):
        i0 = int(round(t * sr))
        if 0 <= i0 and i0 + w80 <= len(y):
            bass[i] = float((np.abs(np.fft.rfft(y[i0:i0 + w80] * win)) ** 2)[mask].sum())
    if len(times) < num * 2:
        return int(np.argmax([bass[k::num].mean() if len(bass[k::num]) else 0 for k in range(num)]))
    from loop_detector import _mel_fb
    hop, nfft = 512, 2048
    fb, _ = _mel_fb(sr, nfft, 24, fmin=40.0, fmax=min(4000.0, sr / 2))
    F = _frames(y.astype(np.float32), nfft, hop)
    w2 = np.hanning(nfft).astype(np.float32)
    specs = []
    for s in range(0, len(F), 2048):
        S = np.abs(np.fft.rfft(F[s:s + 2048] * w2, axis=1)) ** 2
        specs.append(10.0 * np.log10(np.maximum(S @ fb.T, 1e-10)))
    lm = np.vstack(specs) if specs else np.zeros((1, 24))
    fr = sr / hop
    B = np.zeros((len(times), 24))
    for i, t in enumerate(times):
        t1 = times[i + 1] if i + 1 < len(times) else t + (times[i] - times[i - 1])
        a = max(0, min(len(lm) - 1, int(round(t * fr))))
        b = max(a + 1, min(len(lm), int(round((t + 0.85 * (t1 - t)) * fr))))
        B[i] = lm[a:b].mean(axis=0)
    nov = np.concatenate([[0.0], np.abs(np.diff(B, axis=0)).mean(axis=1)])

    def _contrast(arr):
        m = np.array([arr[k::num].mean() if len(arr[k::num]) else 0.0 for k in range(num)])
        s = float(m.std())
        return (m - m.mean()) / (s + 1e-9), s / (float(m.mean()) + 1e-9)

    bm, bc = _contrast(bass)
    nm, nc = _contrast(nov)
    comb = bm * min(1.0, bc * 4.0) + nm * min(1.0, nc * 4.0)
    return int(np.argmax(comb))


# ---------------------------------------------------------------- piecewise-linear fit
def _fit(idx, t, knots, fixed):
    """least-squares times for the knots (continuous piecewise-linear in beat index); fixed: {knot: time}"""
    K = np.array(knots, float)
    B = np.zeros((len(idx), len(K)))
    for j in range(len(K)):
        if j > 0:
            m = (idx >= K[j - 1]) & (idx <= K[j])
            B[m, j] = (idx[m] - K[j - 1]) / (K[j] - K[j - 1])
        if j < len(K) - 1:
            m = (idx >= K[j]) & (idx <= K[j + 1])
            B[m, j] = np.maximum(B[m, j], (K[j + 1] - idx[m]) / (K[j + 1] - K[j]))
    if len(K) == 1:
        B[:, 0] = 1
    free = [j for j, k in enumerate(knots) if k not in fixed]
    rhs = t - sum(B[:, j] * fixed[k] for j, k in enumerate(knots) if k in fixed) if fixed else t.copy()
    T = np.array([fixed.get(k, 0.0) for k in knots])
    if free:
        sol = np.linalg.lstsq(B[:, free], rhs, rcond=None)[0]
        T[free] = sol
    return T, B @ T


def _run_median(r, k):
    """running median over k beats: a lasting deviation is a tempo change, a single stray beat (a fill, a beat the
    tracker misplaced in a breakdown) is not"""
    h = k // 2
    p = np.pad(r, h, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(p, 2 * h + 1), axis=1)


def reduce(idx, t, tol=TOL, fixed=None, downbeats=None, avg=5, min_gap=3):
    """fewest knots whose fit keeps the running-median residual within tol. Returns [(beat, time)]"""
    fixed = dict(fixed or {})
    k = min(avg, len(idx))
    # knot times for the search: each beat's time from a line through its +-2 neighbours (removes playing jitter,
    # keeps a sharp step within one beat)
    ts = np.array([np.polyval(np.polyfit(idx[max(0, i - 2):i + 3], t[max(0, i - 2):i + 3], 1), idx[i])
                   if len(idx) >= 3 else t[i] for i in range(len(idx))])

    def worst(knots):
        """index and size of the worst running-median residual outside the knots"""
        # interpolate through the (locally smoothed) beats at the knots, like Douglas-Peucker: a least-squares line
        # would spread a kink's error over the whole stretch and make the ends look worst
        kt = [fixed[kn] if kn in fixed else ts[int(np.searchsorted(idx, kn))] for kn in knots]
        r = t - np.interp(idx, knots, kt)
        e = np.abs(_run_median(r, k))
        for kn in knots:
            e[np.abs(idx - kn) < min_gap] = 0                       # prevent 1-2 beat micro-sections
        i = int(np.argmax(e))
        return i, e[i]

    knots = sorted(set([int(idx[0]), int(idx[-1])] + list(fixed)))
    for _ in range(len(idx)):
        i, e = worst(knots)
        if e <= tol or int(idx[i]) in knots:
            break
        knots = sorted(knots + [int(idx[i])])

    def final_ok(kn):
        """the real test: least-squares fit with these knots stays within tolerance"""
        _, pred = _fit(idx, t, kn, fixed)
        r = t - pred
        return np.abs(_run_median(r, k)).max() <= tol

    changed = True                         # prune knots the greedy search needed only on the way
    while changed and len(knots) > 2:
        changed = False
        for kn in list(knots[1:-1]):
            if kn in fixed:
                continue
            trial = [x for x in knots if x != kn]
            if final_ok(trial):
                knots, changed = trial, True
    if downbeats is not None:                  # then move free knots onto a bar start within 2 beats where that still fits
        dset = set(downbeats) & set(int(i) for i in idx)       # knots must sit on data points
        for j, kn in enumerate(list(knots)):
            if kn in fixed or kn in dset or j in (0, len(knots) - 1):
                continue
            for d in sorted((d for d in dset if abs(d - kn) <= 2), key=lambda d: abs(d - kn)):
                if d in knots or any(abs(d - ok) < min_gap for ok in knots if ok != kn):
                    continue
                trial = sorted(set(knots) - {kn} | {d})
                if final_ok(trial):
                    knots = trial
                    break
    T, _ = _fit(idx, t, knots, fixed)
    return list(zip(knots, T))


# ---------------------------------------------------------------- constant-tempo model
def constant_fit(times, hit=0.025, p0=None):
    """best constant grid for beat times: (seconds per beat, time of a beat line, share of times within `hit`).
    Phase coherence ignores how the tracker numbered the beats, so a slipped or lost beat does not hurt it."""
    if len(times) < 8:
        return None
    if p0 is None:
        p0 = float(np.median(np.diff(times)))
    # adapt coarse step density to song length so long tracks never step over the narrow phase-coherence peak
    span_beats = max(1.0, (float(times[-1]) - float(times[0])) / max(p0, 1e-3))
    n_coarse = max(601, min(2401, int(math.ceil(0.08 * span_beats / 0.06)) | 1))
    best = (-1.0, p0, 0.0)
    for spb in np.linspace(p0 * 0.96, p0 * 1.04, n_coarse):
        ang = 2 * np.pi * (times % spb) / spb
        c, s_ = np.cos(ang).mean(), np.sin(ang).mean()
        R = math.hypot(c, s_)
        if R > best[0]:
            best = (R, spb, math.atan2(s_, c) / (2 * np.pi) * spb)
    _, spb0, _ = best
    for spb in np.linspace(spb0 * 0.9985, spb0 * 1.0015, 201):
        ang = 2 * np.pi * (times % spb) / spb
        c, s_ = np.cos(ang).mean(), np.sin(ang).mean()
        R = math.hypot(c, s_)
        if R > best[0]:
            best = (R, spb, math.atan2(s_, c) / (2 * np.pi) * spb)
    _, spb, ph = best
    d0 = np.abs((times - ph) / spb - np.round((times - ph) / spb)) * spb
    share0 = float(np.mean(d0 < hit))
    k = np.round((times - ph) / spb)
    ok = np.abs(times - ph - k * spb) < 2 * hit
    if ok.sum() >= 8:                                                 # least squares on the inliers
        spb1, ph1 = np.polyfit(k[ok], times[ok], 1)
        d1 = np.abs((times - ph1) / spb1 - np.round((times - ph1) / spb1)) * spb1
        share1 = float(np.mean(d1 < hit))
        if share1 >= share0:
            return float(spb1), float(ph1), share1
    return float(spb), float(ph), share0


def _use_constant(g, times, sure, spb, ph, share, hit=0.025):
    """True when a single constant grid explains the song without hiding a genuine tempo step or drift."""
    ts = times[sure]
    if share >= CONST_SHARE and share >= grid_hits(g, ts) - 0.03:
        return True
    if share < 0.75:
        return False
    # allow brief off-beat slips in breakdowns only when local intervals and both halves agree with the constant tempo
    err = ((ts - ph) / spb + 0.5) % 1.0 - 0.5
    on_beat = np.abs(err) * spb < hit
    off_beat = np.abs(np.abs(err) - 0.5) * spb < hit * 1.2
    phase_lock = float(np.mean(on_beat | off_beat))
    dt = np.diff(times)
    tempo_ok = float(np.mean(np.abs(dt - spb) / spb < 0.06)) if len(dt) else 0.0
    mid = len(ts) // 2
    h1 = float(np.mean((on_beat | off_beat)[:mid])) if mid else 0.0
    h2 = float(np.mean((on_beat | off_beat)[mid:])) if mid else 0.0
    if tempo_ok >= 0.75 and phase_lock >= 0.85 and min(h1, h2) >= 0.65:
        return True
    A = g["anchors"]
    if len(A) > 2 and share >= 0.82:
        sec_spbs = [(q["t"] - p["t"]) / (q["beat"] - p["beat"]) for p, q in zip(A, A[1:])]
        if all(abs(s - spb) / spb < 0.05 for s in sec_spbs):
            return True
    return False


def grid_hits(g, times, hit=0.025):
    return float(np.mean([abs(x - time_of(g, round(beat_of(g, x)))) < hit for x in times])) if len(times) else 0.0


# ---------------------------------------------------------------- analysis
def track_times(y, sr=SR, hint_bpm=None, on=None):
    """beat times in seconds (repaired and refined), per-beat seconds-per-beat, and per-beat strength (onset at the
    beat relative to the song's typical beat; inserted beats have ~0). on: onset_envelope(y, sr) when already known"""
    if on is None:
        on = onset_envelope(y, sr)
    fr = sr / HOP
    if len(on) < fr * 3:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    cen, per = tempo_curve(on, fr, hint_bpm=hint_bpm)
    period = np.interp(np.arange(len(on)), cen, per)
    b = track(on, period)
    if len(b) < 8:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    period = _local_period(b, len(on))
    b = track(on, period, TIGHT2)          # second pass knows the local period well: hold the phase firmly
    # the DP runs into silence and noise at both ends: drop edge beats far weaker than the song's typical beat
    st = np.array([on[max(0, int(x) - 2):int(x) + 3].max() for x in b])
    med = float(np.median(st))
    lo, hi = 0, len(b)
    while lo < hi and st[lo] < 0.25 * med:
        lo += 1
    while hi > lo and st[hi - 1] < 0.25 * med:
        hi -= 1
    b = b[lo:hi]
    if len(b) < 8:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    b = repair(b, lambda x: period[min(len(period) - 1, int(x))], on)
    times = b / fr
    spb = np.array([period[min(len(period) - 1, int(x))] / fr for x in b])
    fine = fine_envelope(y, sr)
    strength = np.array([on[max(0, int(round(x)) - 2):int(round(x)) + 3].max() for x in b]) / (med or 1.0)
    return refine(times, fine, sr / FINE_HOP, spb), spb, strength


def _prefer_onbeat(y, sr, ph, spb, t_start, t_end, on=None):
    """if the half-beat offset (ph + spb/2) sits on significantly stronger bass-weighted onsets, shift ph by spb/2"""
    if on is None:
        on = onset_envelope(y, sr)
    fr = sr / HOP
    w = max(1, int(round(0.025 * fr)))
    k0, k1 = math.ceil((t_start - ph) / spb), math.floor((t_end - ph) / spb)
    if k1 - k0 < 4:
        return ph
    def _score(phase):
        vals = []
        for k in range(k0, k1 + 1):
            i = int(round((phase + k * spb) * fr))
            if w <= i < len(on) - w:
                vals.append(float(on[i - w:i + w + 1].max()))
        return float(np.mean(vals)) if vals else 0.0
    if _score(ph + 0.5 * spb) > 1.25 * _score(ph):
        return ph + 0.5 * spb
    return ph


def analyze(y, sr=SR, old=None, t0=None, t1=None, tol=TOL):
    """grid for a song. old: previous grid (its locked anchors stay; with t0/t1 only that stretch is redone)"""
    meter = (old or {}).get("meter") or [{"beat": 0, "num": 4}]
    keep = [a for a in _anchors(old or {}) if a.get("lock") or (t0 is not None and not (t0 <= a["t"] <= t1))]
    hint_bpm = None
    if keep and old:
        if t0 is not None and t1 is not None:
            b_mid = beat_of(old, 0.5 * (t0 + t1))
            if b_mid is not None:
                A = _anchors(old)
                i = 0
                while i < len(A) - 2 and b_mid > A[i + 1]["beat"]:
                    i += 1
                hint_bpm = 60.0 / section_spb(old, i)
        if hint_bpm is None:
            hint_bpm = mean_bpm(old)
    on = onset_envelope(y, sr)                     # computed once: the tracker and the on-beat check both read it
    times, _, strength = track_times(y, sr, hint_bpm=hint_bpm, on=on)
    if len(times) < 8:
        return None
    # only beats with a clear transient shape the grid: in breakdowns and fills the tracker's beats are guesses, and
    # each guess would otherwise cost an anchor. Numbering still counts every beat.
    sure = strength >= STRONG
    if sure.sum() < 8:
        sure[:] = True
    if keep:
        # number the tracked beats from the kept anchors: nearest kept anchor wins
        ref = old
        nums = np.array([round(beat_of(ref, x)) if ok else -10 ** 9 for x, ok in zip(times, sure)])
        fixed = {int(a["beat"]): float(a["t"]) for a in keep}
        warn = []
        ka = sorted(keep, key=lambda a: a["beat"])
        for p, q in zip(ka, ka[1:]):
            inside = (times > p["t"] + 0.02) & (times < q["t"] - 0.02)
            if int(inside.sum()) != q["beat"] - p["beat"] - 1:
                warn.append([p["beat"], q["beat"]])
                nums = np.where(inside, -10 ** 9, nums)                  # drop: the locked anchors rule there
        if t0 is not None:
            lo, hi = t0, t1
            win = (times >= lo) & (times <= hi)
            nums = np.where(win | np.isin(nums, list(fixed)), nums, -10 ** 9)
        m = nums > -10 ** 9
        idx, tt = nums[m].astype(float), times[m]
        idx, u = np.unique(idx, return_index=True)
        tt = tt[u]
        for k, v in fixed.items():                                       # kept anchors are data points too
            if k not in idx:
                pos = np.searchsorted(idx, k)
                idx, tt = np.insert(idx, pos, k), np.insert(tt, pos, v)
        num = meter[0]["num"]
        downs = [int(k) for k in idx if k % num == 0]
        pts = reduce(idx, tt, tol, fixed, downs)
        anchors = [{"beat": int(b), "t": round(float(x), 4), "lock": int(b) in fixed and any(
            a["beat"] == b and a.get("lock") for a in keep)} for b, x in pts]
        g = {"anchors": anchors, "meter": meter, "source": "auto"}
        if warn:
            g["warn"] = warn
    else:
        num = meter[0]["num"] if old else 4
        ph = downbeat_phase(y, sr, times, num)
        idx = np.arange(len(times), dtype=float) - ph
        downs = [int(k) for k in idx if k % num == 0]
        pts = reduce(idx[sure], times[sure], tol, None, downs)
        g = {"anchors": [{"beat": int(b), "t": round(float(x), 4), "lock": False} for b, x in pts],
             "meter": meter if old else [{"beat": 0, "num": num}], "source": "auto"}
        # most produced songs keep one tempo: if a single constant grid explains the clear beats as well, it wins over
        # a grid that bends around the tracker's slips
        p0 = float(np.median(np.diff(times)))
        cf = constant_fit(times[sure], p0=p0)
        if cf and len(g["anchors"]) > 2:
            spb, ph, share = cf
            if _use_constant(g, times, sure, spb, ph, share):
                ph = _prefer_onbeat(y, sr, ph, spb, times[0], times[-1], on)
                k0, k1 = math.floor((times[0] - ph) / spb), math.ceil((times[-1] - ph) / spb)
                lines = ph + spb * np.arange(k0, k1 + 1)
                dp = downbeat_phase(y, sr, lines, num)
                b0 = -dp                                               # beat number of line k0
                n = k1 - k0
                g["anchors"] = [{"beat": b0, "t": round(float(lines[0]), 4), "lock": False},
                                {"beat": b0 + n, "t": round(float(lines[-1]), 4), "lock": False}]
    if len(g["anchors"]) == 1:
        g["bpm"] = 60.0 / float(np.median(np.diff(times)))
    return validate(g) if len(g["anchors"]) else None


def analyze_file(path, old=None, t0=None, t1=None):
    from loop_detector import decode_mono
    y = decode_mono(path, SR)
    g = analyze(y, SR, old, t0, t1)
    if g:
        g["duration"] = round(len(y) / SR, 3)
    return g
