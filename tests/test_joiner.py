"""joiner.py on real tiny clips written with PyAV in a temp folder: probe (and its cache), audio decode, the crossfade and join."""
import os, shutil, sys, tempfile, unittest
from fractions import Fraction
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import joiner


def write_clip(path, frames, color, audio_s=None, fps=24, size=(64, 48), tone=0.3):
    import av
    o = av.open(path, "w")
    vs = o.add_stream("libx264", rate=fps)
    vs.width, vs.height, vs.pix_fmt = size[0], size[1], "yuv420p"
    st = None
    if audio_s:
        st = o.add_stream("aac", rate=48000)
        st.layout = "stereo"
    for i in range(frames):
        img = np.zeros((size[1], size[0], 3), np.uint8)
        img[:] = color
        f = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
        f.pts, f.time_base = i, Fraction(1, fps)
        for pk in vs.encode(f):
            o.mux(pk)
    for pk in vs.encode():
        o.mux(pk)
    if st is not None:
        n, pos = int(audio_s * 48000), 0
        data = np.full((2, n), tone, np.float32)
        for s in range(0, n, 1024):
            chunk = np.ascontiguousarray(data[:, s:s + 1024])
            fr = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
            fr.sample_rate, fr.pts, fr.time_base = 48000, pos, Fraction(1, 48000)
            pos += chunk.shape[1]
            for pk in st.encode(fr):
                o.mux(pk)
        for pk in st.encode():
            o.mux(pk)
    o.close()
    return path


class TestJoiner(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, True)
        joiner._PROBE.clear()

    def p(self, name):
        return os.path.join(self.td, name)

    def test_probe_and_cache(self):
        f = write_clip(self.p("a.mp4"), 12, (255, 0, 0), audio_s=0.5)
        r = joiner.probe(f)
        self.assertEqual((r["frames"], r["fps"], r["w"], r["h"], r["audio"]), (12, 24.0, 64, 48, True))
        with mock.patch("av.open", side_effect=AssertionError("cached, must not open again")):
            self.assertIs(joiner.probe(f), r)
        self.assertFalse(joiner.probe(write_clip(self.p("b.mp4"), 3, (0, 0, 0)))["audio"])

    def test_audio(self):
        self.assertIsNone(joiner._audio(write_clip(self.p("silent.mp4"), 3, (0, 0, 0))))
        a = joiner._audio(write_clip(self.p("tone.mp4"), 3, (0, 0, 0), audio_s=0.5))
        self.assertEqual(a.shape[0], 2)
        self.assertGreater(a.shape[1], 0.45 * 48000)
        self.assertAlmostEqual(float(np.median(a)), 0.3, delta=0.05)

    def test_audio_with_no_decodable_frames(self):
        fake = mock.MagicMock()
        fake.streams.audio = [object()]
        fake.decode.return_value = []
        rs = mock.MagicMock()
        rs.resample.return_value = None
        with mock.patch("av.open", return_value=fake), mock.patch("av.AudioResampler", return_value=rs):
            self.assertIsNone(joiner._audio("x.mp4"))

    def test_mixed_audio(self):
        a, b = np.full((2, 48000), 0.5, np.float32), np.full((2, 48000), -0.5, np.float32)
        with mock.patch.object(joiner, "_audio", side_effect=[a, b]):
            m = joiner._mixed_audio("s", "n", 12, 24)
        xf = int(joiner.XFADE_S * joiner.RATE)
        cut = int(12 / 24 * 48000) - xf
        self.assertEqual(m.shape, (2, 48000 + 48000 - cut - xf))
        self.assertAlmostEqual(float(m[0, 0]), 0.5)
        self.assertAlmostEqual(float(m[0, -1]), -0.5)
        self.assertTrue(m.flags["C_CONTIGUOUS"])
        short = np.full((2, 10), 2.0, np.float32)                 # too short for a crossfade: plain concatenation, clipped
        with mock.patch.object(joiner, "_audio", side_effect=[short, short]):
            self.assertEqual(joiner._mixed_audio("s", "n", 0, 24).tolist()[0], [1.0] * 20)
        with mock.patch.object(joiner, "_audio", side_effect=[None, None]):
            self.assertIsNone(joiner._mixed_audio("s", "n", 0, 24))

    def test_join_with_audio(self):
        src = write_clip(self.p("src.mp4"), 16, (255, 0, 0), audio_s=16 / 24)
        new = write_clip(self.p("new.mp4"), 17, (0, 0, 255), audio_s=17 / 24, tone=-0.3)
        out = self.p("out.mp4")
        self.assertEqual(joiner.join(src, new, 9, out), 16 + 8)
        r = joiner.probe(out)
        self.assertEqual((r["frames"], r["w"], r["h"], r["audio"]), (24, 64, 48, True))
        import av
        with av.open(out) as c:
            fr = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
        self.assertGreater(fr[0][..., 0].mean(), 200)             # source first ...
        self.assertGreater(fr[-1][..., 2].mean(), 200)            # ... then the new part

    def test_join_with_one_silent_part(self):
        loud = write_clip(self.p("loud.mp4"), 24, (0, 255, 0), audio_s=1.0)
        mute = write_clip(self.p("mute.mp4"), 24, (0, 0, 255))
        level = lambda x: float(np.abs(x).mean())
        for src, new, sound_first in ((loud, mute, True), (mute, loud, False)):
            out = self.p("one%d.mp4" % sound_first)
            self.assertEqual(joiner.join(src, new, 0, out), 48)
            self.assertTrue(joiner.probe(out)["audio"])
            a = joiner._audio(out)
            self.assertAlmostEqual(a.shape[1] / 48000, 2.0, delta=0.1)
            first, second = level(a[:, 10000:40000]), level(a[:, 58000:88000])
            on, off = (first, second) if sound_first else (second, first)
            self.assertGreater(on, 0.1)
            self.assertLess(off, 0.01)

    def test_join_without_audio(self):
        src = write_clip(self.p("src.mp4"), 8, (0, 255, 0))
        new = write_clip(self.p("new.mp4"), 9, (0, 255, 0), size=(32, 32))     # other size: scaled to the source
        out = self.p("out.mp4")
        self.assertEqual(joiner.join(src, new, 1, out), 16)
        r = joiner.probe(out)
        self.assertEqual((r["w"], r["audio"]), (64, False))


if __name__ == "__main__":
    unittest.main()
