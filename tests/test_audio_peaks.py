r"""Waveform peak tests: known sine amplitude, bucket count, cache + invalidation on mtime.
Run: J:\ComfyUI-LTX\venv\Scripts\python.exe -I video_studio\tests\test_audio_peaks.py"""
import os
import shutil
import sys
import tempfile
import time
import unittest

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audio_library as AL
from test_audio_library import write_wav


class TestAudioPeaks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_peaks_")
        self.orig = (AL.LIB_FILE, AL.DIR, AL.PEAKS, list(AL.STATE["items"]), AL.STATE["rev"])
        AL.LIB_FILE = os.path.join(self.tmp, "audio_library.json")
        AL.DIR = os.path.join(self.tmp, "audio_lib")
        AL.PEAKS = os.path.join(AL.DIR, "peaks")
        AL.STATE["items"] = []

    def tearDown(self):
        AL.LIB_FILE, AL.DIR, AL.PEAKS, AL.STATE["items"], AL.STATE["rev"] = self.orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sine_amplitude(self):
        p = write_wav(os.path.join(self.tmp, "s.wav"), secs=2.0, freq=440, amp=0.5, sr=48000, ch=2)
        arr = AL.compute_peaks(p, 100)
        self.assertEqual(arr.dtype, np.int8)
        self.assertEqual(len(arr), 200)
        mins, maxs = arr[0::2].astype(int), arr[1::2].astype(int)
        self.assertTrue(np.all(np.abs(maxs - 63) <= 3), maxs)
        self.assertTrue(np.all(np.abs(mins + 63) <= 3), mins)

    def test_silence_then_loud(self):
        sr = 16000
        p = os.path.join(self.tmp, "sl.wav")
        import wave
        y = np.zeros(sr * 2, np.int16)
        y[sr:] = (0.9 * np.sin(2 * np.pi * 200 * np.arange(sr) / sr) * 32767).astype(np.int16)
        with wave.open(p, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(y.tobytes())
        arr = AL.compute_peaks(p, 10)
        maxs = arr[1::2]
        self.assertTrue(np.all(np.abs(maxs[:4]) <= 1), maxs)
        self.assertTrue(np.all(maxs[6:] >= 110), maxs)

    def test_short_file_fewer_buckets(self):
        import wave
        p = os.path.join(self.tmp, "tiny.wav")
        with wave.open(p, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.ones(5, np.int16) * 16000).tobytes())
        arr = AL.compute_peaks(p, 2000)
        self.assertTrue(0 < len(arr) // 2 <= 5)

    def test_cache_and_mtime_invalidation(self):
        p = write_wav(os.path.join(self.tmp, "c.wav"), secs=1.0, amp=0.25)
        it = AL.add_from_file(p)
        a1, dur = AL.peaks(it["id"], 50)
        self.assertAlmostEqual(dur, 1.0, delta=0.02)
        caches = os.listdir(AL.PEAKS)
        self.assertEqual(len(caches), 1)
        self.assertTrue(caches[0].startswith(it["file"]) and caches[0].endswith(".50.bin"))
        # cache hit: compute is not called again
        orig = AL.compute_peaks
        AL.compute_peaks = lambda *a, **k: (_ for _ in ()).throw(AssertionError("cache miss"))
        try:
            a2, _ = AL.peaks(it["id"], 50)
        finally:
            AL.compute_peaks = orig
        self.assertTrue(np.array_equal(a1, a2))
        # rewrite the library file with a louder signal + newer mtime -> new peaks, stale cache removed
        lib_file = os.path.join(AL.DIR, it["file"])
        write_wav(lib_file, secs=1.0, amp=0.9)
        st = os.stat(lib_file)
        os.utime(lib_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        a3, _ = AL.peaks(it["id"], 50)
        self.assertGreater(int(a3[1::2].max()), int(a1[1::2].max()) + 50)
        self.assertEqual(len([f for f in os.listdir(AL.PEAKS) if f.endswith(".50.bin")]), 1)
        AL.peaks(it["id"], 20)
        self.assertEqual(len(os.listdir(AL.PEAKS)), 2, "bucket count is part of the key")

    def test_video_audio_track(self):
        import subprocess
        import common as C
        import create
        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir)
        vid = os.path.join(out_dir, "v.mp4")
        subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=8:duration=1",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", vid], check=True, capture_output=True, timeout=60)
        silent = os.path.join(out_dir, "s.mp4")
        subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=8:duration=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", silent], check=True, capture_output=True, timeout=60)
        orig_out, orig_items = C.OUT, create.LIB["items"]
        C.OUT = os.path.realpath(out_dir)
        create.LIB["items"] = [{"id": "vid1", "file": "v.mp4", "title": "V"}, {"id": "vid2", "file": "s.mp4"},
                               {"id": "vid3", "file": "../../server.py"}]
        try:
            arr, _ = AL.peaks("vid1", 32, kind="video")
            self.assertEqual(len(arr), 64)
            self.assertGreater(int(arr[1::2].max()), 10)
            with self.assertRaises(C.Msg) as cm:
                AL.peaks("vid2", 32, kind="video")
            self.assertEqual(cm.exception.key, "err.no_audio_stream")
            with self.assertRaises(C.Msg) as cm:
                AL.peaks("vid3", 32, kind="video")
            self.assertEqual(cm.exception.key, "err.source_unknown")
            ex = AL.extract_from_video("vid1")
            self.assertEqual((ex["source"], ex["origin"]["video_id"], ex["codec"]), ("extracted", "vid1", "flac"))
            self.assertEqual(AL.extract_from_video("vid1")["id"], ex["id"], "second extract returns the same item")
            with self.assertRaises(C.Msg) as cm:
                AL.extract_from_video("vid2")
            self.assertEqual(cm.exception.key, "err.no_audio_stream")
        finally:
            C.OUT, create.LIB["items"] = orig_out, orig_items


if __name__ == "__main__":
    unittest.main()
