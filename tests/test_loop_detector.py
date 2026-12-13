r"""Loop detector tests. Run: <STUDIO_PYTHON> -I video_studio\tests\test_loop_detector.py"""
import os, sys, time
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import loop_detector as LD

sr = LD.SR
rng = np.random.default_rng(0)


def synth(bpm=120.0, secs=40.0):
    n = int(secs * sr); y = np.zeros(n, np.float32); beat = 60.0 / bpm
    t = np.arange(int(0.12 * sr)) / sr
    kick = (np.sin(2 * np.pi * 60 * t) * np.exp(-t * 30)).astype(np.float32)
    hat = (rng.standard_normal(int(0.03 * sr)) * np.exp(-np.arange(int(0.03 * sr)) / 200)).astype(np.float32) * 0.2
    notes = [220, 277, 330, 247]
    for k in range(int(secs / beat)):
        i = int(k * beat * sr)
        if k % 4 == 0 and i + len(kick) < n: y[i:i + len(kick)] += kick
        j = int((k + 0.5) * beat * sr)
        if j + len(hat) < n: y[j:j + len(hat)] += hat
        tt = np.arange(int(beat * sr)) / sr
        f = notes[(k // 4) % 4]
        if i + len(tt) < n: y[i:i + len(tt)] += 0.15 * np.sin(2 * np.pi * f * tt).astype(np.float32) * np.exp(-tt * 3)
    return y


def main():
    y = synth()
    t0 = time.time(); r = LD.detect(y, sr, max_seconds=8.0, fps=24); dt = time.time() - t0
    print("bpm", r["bpm"], "beats", r["beats"], "loops", len(r["loops"]), "%.2fs" % dt)
    assert r["bpm"] in (120.0, 60.0, 240.0), r["bpm"]
    assert r["loops"], "no loops"
    for lp in r["loops"]:
        assert lp["length"] <= 8.0 + 0.011 and lp["drift_ms"] == 0.0, lp
        assert lp["ltx_frames"] == LD.ltx_frames(lp["musical_length"], 24), lp
        assert (lp["ltx_frames"] - 1) % 8 == 0, lp
    top = r["loops"][0]; print("top", top)

    # 128 BPM: 4 bars = 7.500 s -> 185 frames (8n+1 ceiling covering 180f), drift_ms = 0.0
    y128 = synth(bpm=128.0, secs=40.0)
    r128 = LD.detect(y128, sr, max_seconds=8.0, fps=24)
    print("128bpm", r128["bpm"], "top", r128["loops"][0])
    assert r128["bpm"] == 128.0, r128["bpm"]
    top128 = r128["loops"][0]
    assert top128["bars"] == 4 and abs(top128["musical_length"] - 7.5) < 1e-4, top128
    assert abs(top128["length"] - 7.5) < 0.011 and top128["ltx_frames"] == 185 and top128["drift_ms"] == 0.0, top128

    # max_seconds=4.5 caps to 2 bars at 120 bpm (4.000 s)
    r2 = LD.detect(y, sr, max_seconds=4.5, fps=24)
    assert all(lp["length"] <= 4.511 for lp in r2["loops"]), r2["loops"][:2]
    # silence yields no loops
    assert not LD.detect(np.zeros(sr * 20, np.float32), sr)["loops"]
    aud = os.path.join(os.path.dirname(LD.__file__), "drafts", "audio")
    real = [f for f in os.listdir(aud)][:2] if os.path.isdir(aud) else []
    for f in real:
        t0 = time.time(); r = LD.detect_file(os.path.join(aud, f), 8.0, 24)
        print(f, "bpm", r["bpm"], "dur", r["duration"], "loops", len(r["loops"]), "%.2fs" % (time.time() - t0))
        for lp in r["loops"][:3]: print("  ", lp)
    print("OK")


main()
