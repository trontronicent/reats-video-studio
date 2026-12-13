r"""Audio Library tests (CRUD, dedup, bulk, categories, gc independence, path whitelist).
Run: <STUDIO_PYTHON> -I video_studio\tests\test_audio_library.py"""
import os
import shutil
import sys
import tempfile
import unittest
import wave

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import audio_library as AL
import common as C
import drafts
import img_library


def write_wav(path, secs=1.0, freq=440.0, amp=0.5, sr=22050, ch=1):
    t = np.arange(int(secs * sr)) / sr
    y = (amp * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)
    if ch > 1:
        y = np.repeat(y[:, None], ch, axis=1)
    with wave.open(path, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(y.tobytes())
    return path


class TestAudioLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_audlib_")
        self.orig = (AL.LIB_FILE, AL.DIR, AL.PEAKS, dict(AL.STATE), list(AL.STATE["items"]), drafts.AUD,
                     img_library.STATE["categories"])
        AL.LIB_FILE = os.path.join(self.tmp, "audio_library.json")
        AL.DIR = os.path.join(self.tmp, "audio_lib")
        AL.PEAKS = os.path.join(AL.DIR, "peaks")
        AL.STATE["items"] = []
        AL.STATE["rev"] = 0
        drafts.AUD = os.path.join(self.tmp, "drafts_audio")
        os.makedirs(os.path.join(drafts.AUD, "loops"), exist_ok=True)
        img_library.STATE["categories"] = [dict(c) for c in img_library.BUILTIN_CATEGORIES]
        self.src = os.path.join(self.tmp, "src")
        os.makedirs(self.src)

    def tearDown(self):
        AL.LIB_FILE, AL.DIR, AL.PEAKS, st, items, drafts.AUD, img_library.STATE["categories"] = self.orig
        AL.STATE.update(st)
        AL.STATE["items"] = items
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wav(self, name="tone.wav", **kw):
        return write_wav(os.path.join(self.src, name), **kw)

    def test_add_from_file_and_persist(self):
        it = AL.add_from_file(self.wav(secs=1.5, ch=2), name="Tone", source="generated", bpm=120, tags="a, b, A")
        self.assertTrue(it["id"].startswith("au_"))
        self.assertRegex(it["file"], r"^au_[0-9a-f]{16}\.wav$")
        self.assertAlmostEqual(it["duration"], 1.5, delta=0.02)
        self.assertEqual((it["channels"], it["sample_rate"], it["source"], it["bpm"]), (2, 22050, "generated", 120.0))
        self.assertEqual(it["tags"], ["a", "b"])
        self.assertTrue(it["codec"].startswith("pcm"))
        self.assertTrue(os.path.isfile(os.path.join(AL.DIR, it["file"])))
        self.assertTrue(os.path.isfile(os.path.join(self.src, "tone.wav")), "copy, not move")
        AL.STATE["items"] = []
        AL.load()
        self.assertEqual([i["id"] for i in AL.STATE["items"]], [it["id"]])
        self.assertFalse(os.path.exists(AL.LIB_FILE + ".tmp"))

    def test_dedup(self):
        p = self.wav()
        a = AL.add_from_file(p, name="one")
        dup = os.path.join(self.src, "copy.wav")
        shutil.copy(p, dup)
        b = AL.add_from_file(dup, name="two")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(AL.STATE["items"]), 1)
        c = AL.add_from_file(self.wav("other.wav", freq=220))
        self.assertNotEqual(a["id"], c["id"])

    def test_upload_consumes_temp_and_checks_type(self):
        raw = AL.upload_tmp_path()
        shutil.copy(self.wav(), raw)
        it = AL.add_upload(raw, "My Song.wav", category="styles")
        self.assertEqual((it["name"], it["source"], it["category"]), ("My Song", "upload", "styles"))
        self.assertFalse(os.path.exists(raw))
        raw2 = AL.upload_tmp_path()
        with open(raw2, "wb") as f:
            f.write(b"not audio at all")
        with self.assertRaises(C.Msg) as cm:
            AL.add_upload(raw2, "evil.exe")
        self.assertEqual(cm.exception.key, "err.audio_lib_type")
        self.assertFalse(os.path.exists(raw2))
        raw3 = AL.upload_tmp_path()
        with open(raw3, "wb") as f:
            f.write(b"garbage" * 100)
        with self.assertRaises(C.Msg):
            AL.add_upload(raw3, "fake.mp3")
        self.assertEqual(len(AL.STATE["items"]), 1)
        self.assertEqual(sorted(os.listdir(AL.DIR)), sorted(["peaks", it["file"]]))

    def test_update_bulk_category_validation(self):
        a = AL.add_from_file(self.wav("a.wav"), name="A")
        b = AL.add_from_file(self.wav("b.wav", freq=330), name="B")
        u = AL.update_item(a["id"], name="  New  ", category="nope", tags=["x"], rating=5, bpm=128)
        self.assertEqual((u["name"], u["category"], u["tags"], u["rating"], u["bpm"]), ("New", "", ["x"], 1, 128.0))
        self.assertEqual(AL.update_item(a["id"], category="scenes")["category"], "scenes")
        img_library.STATE["categories"].append({"id": "music", "name": "Music", "builtin": False, "color": "#123456"})
        self.assertEqual(AL.bulk_update([a["id"], b["id"]], category="music", add_tags="y", rating=-1), 2)
        for i in AL.STATE["items"]:
            self.assertEqual((i["category"], i["rating"]), ("music", -1))
            self.assertIn("y", i["tags"])
        self.assertEqual(AL.bulk_update([b["id"]], category="bogus"), 1)
        self.assertEqual(AL.get_item(b["id"])["category"], "")
        with self.assertRaises(C.Msg):
            AL.update_item("au_missing", name="x")

    def test_remove_many_deletes_files_and_peaks(self):
        a = AL.add_from_file(self.wav("a.wav"))
        b = AL.add_from_file(self.wav("b.wav", freq=330))
        AL.peaks(a["id"], 64)
        self.assertTrue(any(f.startswith(a["file"]) for f in os.listdir(AL.PEAKS)))
        self.assertEqual(AL.remove_many([a["id"], "nope"]), 1)
        self.assertFalse(os.path.exists(os.path.join(AL.DIR, a["file"])))
        self.assertFalse(any(f.startswith(a["file"]) for f in os.listdir(AL.PEAKS)))
        self.assertTrue(os.path.exists(os.path.join(AL.DIR, b["file"])))
        self.assertEqual([i["id"] for i in AL.list_all()["items"]], [b["id"]])

    def test_path_whitelist(self):
        for bad in ("../library.json", "..\\server.py", "au_0123456789abcdef.exe", "a_0123456789abcdef.wav",
                    "au_0123456789abcdef.wav/../../x.wav", "", None, "/etc/passwd", "C:\\Windows\\win.ini", "au_0123456789ABCDEF.wav"):
            with self.assertRaises(C.Msg, msg=repr(bad)) as cm:
                AL.safe_file_path(bad)
            self.assertEqual(cm.exception.key, "err.bad_audio")
        with self.assertRaises(C.Msg) as cm:
            AL.safe_file_path("au_0123456789abcdef.wav")
        self.assertEqual(cm.exception.key, "err.audio_missing")
        it = AL.add_from_file(self.wav())
        self.assertEqual(AL.safe_file_path(it["file"]), os.path.join(AL.DIR, it["file"]))

    def test_gc_independence(self):
        it = AL.add_from_file(self.wav())
        real_dir = os.path.realpath(self.orig[1])
        real_aud = os.path.realpath(self.orig[5])
        self.assertFalse((real_dir + os.sep).startswith(real_aud + os.sep), "audio_lib must not live under drafts/audio")
        self.assertFalse((real_dir + os.sep).startswith(os.path.realpath(drafts.DIR) + os.sep))
        self.assertFalse(it["file"].startswith("a_"), "gc() deletes drafts/audio/a_*")
        # simulate gc's selection rule against the library dir: nothing of ours matches its globs
        import glob
        self.assertEqual(glob.glob(os.path.join(AL.DIR, "a_*")), [])

    def test_import_drafts_copies_and_dedups(self):
        a = write_wav(os.path.join(drafts.AUD, "a_1111111111111111.wav"))
        lp = write_wav(os.path.join(drafts.AUD, "loops", "a_1111_loop01_0.000.wav"), freq=660, secs=0.5)
        with open(os.path.join(drafts.AUD, "a_2222222222222222.txt"), "w") as f:
            f.write("x")
        r = AL.import_drafts()
        self.assertEqual((r["added"], r["skipped"]), (2, 0))
        self.assertTrue(os.path.isfile(a) and os.path.isfile(lp), "copy, not move")
        srcs = sorted(i["source"] for i in AL.STATE["items"])
        self.assertEqual(srcs, ["draft_import", "loop"])
        r2 = AL.import_drafts()
        self.assertEqual((r2["added"], r2["skipped"]), (0, 2))

    def test_save_loop(self):
        write_wav(os.path.join(drafts.AUD, "a_3333333333333333.wav"), secs=3.0, sr=44100)
        it = AL.save_loop("a_3333333333333333.wav", 0.5, 1.25, bpm=96)
        self.assertEqual((it["source"], it["bpm"]), ("loop", 96.0))
        self.assertTrue(it["file"].endswith(".flac"))
        self.assertAlmostEqual(it["duration"], 1.25, delta=0.03)
        self.assertEqual(it["origin"]["draft_audio"], "a_3333333333333333.wav")
        self.assertEqual([f for f in os.listdir(AL.DIR) if f.startswith(".")], [], "temp files cleaned")



class TestWavProbeMisread(unittest.TestCase):
    """A 48 kHz WAV that opens with a 1 kHz tone at full start makes FFmpeg's format guess fail ("End of file"),
    although the file is fine. Every reader must fall back to the format named by the file extension."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_wavprobe_")
        sr = 48000
        t = np.arange(sr) / sr
        y = np.round(0.8 / np.sqrt(2) * np.sin(2 * np.pi * 1000 * t) * ((t % 0.5) < 0.03) * 32767).astype("<i2")
        self.path = os.path.join(self.tmp, "click.wav")
        with wave.open(self.path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(np.repeat(y, 2).tobytes())
        import av
        try:                                   # guard: the file must still fool the plain probe, else this tests nothing
            av.open(self.path).close()
            self.skipTest("this FFmpeg build reads the file without a hint")
        except EOFError:
            pass

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_peaks(self):
        pk = AL.compute_peaks(self.path, 100)
        self.assertEqual(len(pk), 200)
        self.assertGreater(int(pk.max()), 50)

    def test_probe(self):
        info = AL._probe(self.path)
        self.assertAlmostEqual(info["duration"], 1.0, places=2)
        self.assertEqual(info["sample_rate"], 48000)
        self.assertEqual(info["codec"], "pcm_s16le")

    def test_editor_mix_decoder(self):
        import joiner
        y = joiner._audio(self.path)
        self.assertEqual(y.shape, (2, 48000))

    def test_decode_mono(self):
        import loop_detector
        y = loop_detector.decode_mono(self.path, 22050)
        self.assertAlmostEqual(len(y) / 22050, 1.0, places=1)
        self.assertGreater(float(np.abs(y).max()), 0.3)


if __name__ == "__main__":
    unittest.main()
