r"""Beat grid tests. Run: <STUDIO_PYTHON> -I video_studio\tests\test_beat_grid.py"""
import os, sys, time
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import beat_grid as BG

sr = BG.SR
HALF_FRAME_24 = 0.5 / 24


def render(times, secs, kick=True, seed=0):
    """drum-ish track: kick on every beat (accent on the bar), hat on the off-beat, a decaying tone per beat"""
    rng = np.random.default_rng(seed)
    n = int(secs * sr); y = np.zeros(n, np.float32)
    tk = np.arange(int(0.12 * sr)) / sr
    kk = (np.sin(2 * np.pi * 55 * tk) * np.exp(-tk * 30)).astype(np.float32)
    hat = (rng.standard_normal(int(0.03 * sr)) * np.exp(-np.arange(int(0.03 * sr)) / 200)).astype(np.float32) * 0.15
    notes = [220, 277, 330, 247]
    for k, t in enumerate(times):
        i = int(t * sr)
        if i >= n: break
        if kick:
            a = 1.0 if k % 4 == 0 else 0.6
            y[i:i + len(kk)] += a * kk[:n - i]
        nxt = times[k + 1] if k + 1 < len(times) else t + 0.5
        j = int((t + nxt) / 2 * sr)
        if j + len(hat) < n: y[j:j + len(hat)] += hat
        tt = np.arange(int((nxt - t) * sr)) / sr
        f = notes[(k // 4) % 4] * (1 if kick else 2)
        seg = (0.15 if kick else 0.5) * np.sin(2 * np.pi * f * tt).astype(np.float32) * np.exp(-tt * (3 if kick else 12))
        y[i:i + len(seg)] += seg[:n - i]
    return y + rng.normal(0, 0.002, n).astype(np.float32)


def cases():
    rng = np.random.default_rng(1)
    c = {}
    c["steady 120"] = list(np.arange(0.5, 40, 0.5))
    a = list(np.arange(0.5, 20, 0.5)); s = a[-1] + 60 / 140
    c["step 120->140"] = a + list(np.arange(s, 40, 60 / 140))
    t, ts = 0.5, []
    while t < 40:
        ts.append(t + rng.normal(0, 0.008)); t += 60 / (118 + 8 * t / 40)
    c["live ramp 118->126 jitter"] = ts
    a = list(np.arange(0.5, 20, 0.6)); s = a[-1] + 0.4
    c["step 100->150"] = a + list(np.arange(s, 40, 0.4))
    return c


def grid_error(g, truth, secs):
    """ms error of the grid's beat lines against the true beats; missed = true beats with no grid line within 60 ms"""
    b0, b1 = int(np.floor(BG.beat_of(g, 0))) - 1, int(np.ceil(BG.beat_of(g, secs))) + 1
    lines = np.array([BG.time_of(g, b) for b in range(b0, b1 + 1)])
    tr = np.array(truth)
    err = np.array([np.min(np.abs(lines - x)) for x in tr])
    return err, int((err > 0.060).sum())


def test_acceptance(verbose=True):
    ok = True
    for name, truth in cases().items():
        y = render(truth, 40.5)
        t = time.time()
        g = BG.analyze(y, sr)
        dt = time.time() - t
        err, miss = grid_error(g, truth, 40.5)
        med, p95 = np.median(err) * 1000, np.percentile(err, 95) * 1000
        good = med < 10 and p95 < HALF_FRAME_24 * 1000 and miss == 0
        ok &= good
        if verbose:
            print(f"{'OK ' if good else 'BAD'} {name:28s} anchors {len(g['anchors']):3d}  median {med:5.1f} ms  "
                  f"p95 {p95:5.1f} ms  missed {miss}  {dt:.1f}s")
    assert ok


def test_steady_few_anchors():
    g = BG.analyze(render(cases()["steady 120"], 40.5), sr)
    assert len(g["anchors"]) <= 3, g["anchors"]
    assert abs(BG.mean_bpm(g) - 120) < 0.3


def test_halftime_intro_no_octave_jump():
    """a half-time intro followed by a full-time drop must keep one consistent tempo instead of flipping octaves"""
    truth = list(np.arange(0.5, 40.5, 60.0 / 124.0))
    y_full = render(truth, 41.0)
    y_half = render(truth[::2], 41.0)
    cut = int(20.5 * sr)
    y = np.concatenate([y_half[:cut], y_full[cut:]])
    g = BG.analyze(y, sr)
    err, miss = grid_error(g, truth, 41.0)
    assert len(g["anchors"]) == 2, g["anchors"]
    assert abs(BG.mean_bpm(g) - 124.0) < 0.3, BG.mean_bpm(g)
    assert miss == 0 and np.percentile(err, 95) < HALF_FRAME_24


def test_breakdown_keeps_constant_tempo():
    """a fixed-tempo song with a quiet off-beat breakdown in the middle must stay a 2-anchor constant grid"""
    truth = list(np.arange(0.5, 40.5, 60.0 / 126.0))
    y = render(truth, 41.0)
    # silence the kick/melody in the middle 8 seconds and leave only faint off-beat clicks
    a, b = int(16.0 * sr), int(24.0 * sr)
    y[a:b] *= 0.08
    g = BG.analyze(y, sr)
    err, miss = grid_error(g, truth, 41.0)
    assert len(g["anchors"]) == 2, g["anchors"]
    assert abs(BG.mean_bpm(g) - 126.0) < 0.3, BG.mean_bpm(g)
    assert miss == 0 and np.percentile(err, 95) < HALF_FRAME_24


def test_no_kick():
    truth = list(np.arange(0.5, 30, 60 / 96))
    g = BG.analyze(render(truth, 30.5, kick=False), sr)
    err, miss = grid_error(g, truth, 30.5)
    print(f"    no kick 96: median {np.median(err)*1000:.1f} ms p95 {np.percentile(err,95)*1000:.1f} missed {miss}")
    assert miss == 0 and np.percentile(err, 95) < HALF_FRAME_24


def test_downbeat():
    truth = cases()["steady 120"]
    g = BG.analyze(render(truth, 40.5), sr)
    b = BG.beat_of(g, truth[0])                      # first true beat is a bar start (accented kick)
    assert abs(b - round(b)) < 0.1 and round(b) % 4 == 0, b


def test_downbeat_no_kick():
    """harmonic / chord changes every 4 beats must still identify beat 1 when there is no kick accent"""
    truth = cases()["steady 120"]
    g = BG.analyze(render(truth, 40.5, kick=False), sr)
    b = BG.beat_of(g, truth[0])
    assert abs(b - round(b)) < 0.15 and round(b) % 4 == 0, b


def test_locked_anchors_guide_octave():
    """re-analysing with locked anchors at half-time respects the user's chosen octave without spurious warnings"""
    truth = list(np.arange(0.5, 40.5, 60.0 / 136.0))
    y = render(truth, 41.0)
    # lock two anchors at 68 BPM (half-time of 136 BPM)
    old = {"anchors": [{"beat": 0, "t": truth[0], "lock": True}, {"beat": 20, "t": truth[40], "lock": True}],
           "meter": [{"beat": 0, "num": 4}]}
    g = BG.analyze(y, sr, old=old)
    assert "warn" not in g, g
    assert abs(BG.mean_bpm(g) - 68.0) < 0.5, BG.mean_bpm(g)


def test_no_micro_sections():
    """reduce() must not create 1-2 beat micro-sections between free knots"""
    idx = np.arange(0, 60, dtype=float)
    t = idx * 0.5
    t[20] += 0.12  # single displaced beat
    pts = BG.reduce(idx, t)
    for (b0, _), (b1, _) in zip(pts, pts[1:]):
        assert b1 - b0 >= 3, pts


def test_locked_anchors_survive():
    truth = cases()["step 120->140"]
    y = render(truth, 40.5)
    g = BG.analyze(y, sr)
    g["anchors"][0]["lock"] = True
    first = dict(g["anchors"][0])
    g2 = BG.analyze(y, sr, old=g)
    a0 = next(a for a in g2["anchors"] if a["beat"] == first["beat"])
    assert a0["lock"] and abs(a0["t"] - first["t"]) < 1e-6


def test_locked_mismatch_warns():
    truth = cases()["steady 120"]
    y = render(truth, 40.5)
    g = {"anchors": [{"beat": 0, "t": 0.5, "lock": True}, {"beat": 40, "t": 20.5, "lock": True}],   # 40 beats, really 40
         "meter": [{"beat": 0, "num": 4}]}
    assert "warn" not in BG.analyze(y, sr, old=g)
    g["anchors"][1]["beat"] = 38                                                                     # wrong count
    assert BG.analyze(y, sr, old=g).get("warn") == [[0, 38]]


def test_maths_and_validate():
    g = BG.validate({"anchors": [{"beat": 0, "t": 1.0}, {"beat": 8, "t": 5.0}, {"beat": 16, "t": 8.0}]})
    assert BG.time_of(g, 4) == 3.0 and BG.time_of(g, 12) == 6.5
    assert BG.time_of(g, -2) == 0.0 and abs(BG.time_of(g, 20) - 9.5) < 1e-9
    assert abs(BG.beat_of(g, 6.5) - 12) < 1e-9 and abs(BG.beat_of(g, 0.0) + 2) < 1e-9
    assert g["meter"] == [{"beat": 0, "num": 4}]
    one = BG.legacy(120, 0.25)
    assert BG.time_of(one, 4) == 2.25 and BG.validate(one)["bpm"] == 120
    for bad in ({"anchors": []}, {"anchors": [{"beat": 0, "t": 1}, {"beat": 0, "t": 2}]},
                {"anchors": [{"beat": 0, "t": 1}, {"beat": 4, "t": 0.5}]},
                {"anchors": [{"beat": 0, "t": 0}, {"beat": 100, "t": 1}]}, {"anchors": [{"beat": 0, "t": 0}]},
                {"anchors": [{"beat": 0, "t": 0}], "bpm": 120, "meter": [{"beat": 0, "num": 40}]}):
        try:
            BG.validate(bad)
        except (ValueError, KeyError, TypeError):
            continue
        raise AssertionError(f"accepted {bad}")


def test_store_and_project():
    """library store (legacy fallback, save, analyse keeps locks, typed bpm drops the grid) and project fields"""
    import shutil, tempfile, wave
    import audio_library as AL, editor, img_library
    tmp = tempfile.mkdtemp(prefix="vs_test_grid_")
    orig = (AL.LIB_FILE, AL.DIR, AL.PEAKS, list(AL.STATE["items"]), AL.STATE["rev"], img_library.STATE["categories"])
    try:
        AL.LIB_FILE, AL.DIR = os.path.join(tmp, "audio_library.json"), os.path.join(tmp, "audio_lib")
        AL.PEAKS = os.path.join(AL.DIR, "peaks")
        AL.STATE["items"], AL.STATE["rev"] = [], 0
        img_library.STATE["categories"] = [dict(c) for c in img_library.BUILTIN_CATEGORIES]
        truth = cases()["step 120->140"]
        y = (np.clip(render(truth, 40.5), -1, 1) * 32000).astype(np.int16)
        src = os.path.join(tmp, "song.wav")
        with wave.open(src, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(y.tobytes())
        it = AL.add_from_file(src, name="Song", bpm=120)
        next(i for i in AL.STATE["items"] if i["id"] == it["id"])["beat_offset"] = 0.5
        assert AL.get_grid("audio", it["id"])["anchors"][0]["t"] == 0.5          # legacy constant grid
        g = AL.analyze_grid("audio", it["id"])
        assert 2 <= len(g["anchors"]) <= 6 and g["source"] == "auto"
        assert abs(AL.get_item(it["id"])["beat_offset"] - BG.time_of(g, 0)) < 1e-3
        g["anchors"][1]["lock"] = True
        g["anchors"][1]["t"] += 0.01
        saved = AL.set_grid("audio", it["id"], g)
        assert saved["source"] == "edited"
        again = AL.analyze_grid("audio", it["id"])
        assert any(a["lock"] and abs(a["t"] - saved["anchors"][1]["t"]) < 1e-6 for a in again["anchors"])
        assert again["source"] == "edited"
        vals, dur = AL.onset("audio", it["id"], 1000)
        assert len(vals) == 1000 and abs(dur - 40.5) < 0.1 and max(vals) == 255
        try:
            AL.set_grid("audio", it["id"], {"anchors": []}); raise AssertionError("accepted empty grid")
        except Exception as e:
            assert getattr(e, "key", "") == "err.grid_invalid"
        locked = next(a for a in again["anchors"] if a["lock"])
        ra = AL.analyze(it["id"], force=True)["grid"]                            # library "analyse" keeps hand edits
        assert ra["source"] == "edited" and any(a["lock"] and abs(a["t"] - locked["t"]) < 1e-6 for a in ra["anchors"])
        AL.update_item(it["id"], bpm=100)                                         # typed tempo: an edited grid stays
        assert AL.get_item(it["id"])["grid"]["source"] == "edited"
        next(i for i in AL.STATE["items"] if i["id"] == it["id"])["grid"]["source"] = "auto"
        AL.update_item(it["id"], bpm=101)                                         # ... an analysed one is replaced
        assert "grid" not in AL.get_item(it["id"]) and AL.get_grid("audio", it["id"])["bpm"] == 101
        # a video's sound: grid stored on the video item, its generation tempo (`bpm`) untouched
        import create
        vorig = (create.LIB_FILE, list(create.LIB["items"]), AL._video_path)
        try:
            create.LIB_FILE = os.path.join(tmp, "library.json")
            vid = {"id": "vtest", "file": "x.mp4", "bpm": 97.0}
            create.LIB["items"] = [vid]
            AL._video_path = lambda v: (vid, src)
            assert AL.get_grid("video", "vtest") is None
            vg = AL.analyze_grid("video", "vtest")
            assert vid["grid"] == vg and vid["bpm"] == 97.0 and "beat_offset" not in vid
            vg["anchors"][0]["lock"] = True
            AL.set_grid("video", "vtest", vg)
            assert vid["grid"]["anchors"][0]["lock"] and vid["bpm"] == 97.0 and os.path.isfile(create.LIB_FILE)
            assert len(AL.onset("video", "vtest", 500)[0]) == 500
        finally:
            create.LIB_FILE, create.LIB["items"], AL._video_path = vorig
    finally:
        AL.LIB_FILE, AL.DIR, AL.PEAKS, AL.STATE["items"], AL.STATE["rev"], img_library.STATE["categories"] = orig
        shutil.rmtree(tmp, ignore_errors=True)
    base = {"tracks": [{"id": "a1", "kind": "audio"}], "clips": [{"id": "c1", "track": "a1", "asset": {"type": "audio", "id": "x"},
            "src_in": 0, "src_out": 100, "start": 0}]}
    p = editor.normalize({**base, "export_range": [10, 50], "grid": {"mode": "follow", "clip": "c1", "snap": "1/8T", "ruler": "bars"}})
    assert p["export_range"] == [10, 50] and p["grid"] == {"mode": "follow", "clip": "c1", "snap": "1/8T", "ruler": "bars"}
    p = editor.normalize({**base, "export_range": [50, 10], "grid": {"mode": "follow", "clip": "gone", "snap": "1/3"}})
    assert "export_range" not in p and p["grid"] == {"mode": "follow", "clip": None}
    p = editor.normalize({**base, "grid": {"mode": "free", "anchors": [{"beat": 0, "t": 0}], "bpm": 90}})
    assert p["grid"]["mode"] == "free" and p["grid"]["bpm"] == 90
    assert "grid" not in editor.normalize({**base, "grid": {"mode": "free", "anchors": []}})


def load_tests(loader, tests, pattern):
    """unittest discover finds no TestCase here: hand it the test_* functions, so the suite runs them too."""
    import unittest
    return unittest.TestSuite(unittest.FunctionTestCase(f) for k, f in list(globals().items())
                              if k.startswith("test_") and callable(f))


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            print(k); f()
    print("all ok")
