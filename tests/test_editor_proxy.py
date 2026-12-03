"""Preview proxies: same frames at the same times, never upscaled, and never used by the export."""
import os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import editor, editor_export, editor_proxy as PX
from common import Msg


def lum(path, w, h):
    """mean brightness of every frame"""
    r = subprocess.run([C.find_bin("ffmpeg"), "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True)
    a = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, h, w)
    return a.mean(axis=(1, 2))


class Proxy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "ramp.mp4")           # portrait, one long GOP, brightness = frame number
        subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=480x640:r=24:d=2",
                        "-vf", "format=gray,geq=lum='20+N*4'", "-pix_fmt", "yuv420p", "-g", "48", "-bf", "2", self.src], check=True)
        self.patches = [mock.patch.object(editor_export, "CACHE", os.path.join(self.tmp, "cache")),
                        mock.patch.object(editor, "resolve", self.resolve)]
        for p in self.patches:
            p.start()
        PX.JOBS.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        PX.JOBS.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def resolve(self, asset):
        if asset["id"] != "ramp":
            raise Msg("err.ed_asset_offline", "gone")
        return {"path": self.src, "kind": "video", "dur": 2.0, "w": 480, "h": 640, "audio": False}

    def test_build_keeps_every_frame(self):
        s = PX.ensure(["ramp", "nope", "ramp"], 240)
        self.assertEqual((s["ramp"]["status"], s["nope"]["status"]), ("queued", "offline"))
        job = next(iter(PX.JOBS.values()))
        PX.run(job)
        s = PX.ensure(["ramp"], 240)["ramp"]
        self.assertEqual(s["status"], "ready")
        f = PX.file_path(s["url"].split("name=")[1])
        a, b = lum(self.src, 480, 640), lum(f, 240, 320)       # shorter side (the width) became 240
        self.assertEqual(len(a), len(b))
        np.testing.assert_allclose(b, a, atol=2.0)             # frame n of the proxy is frame n of the source (steps of ~4.7)
        times = lambda p: subprocess.run([C.find_bin("ffprobe"), "-v", "error", "-select_streams", "v", "-show_entries", "frame=best_effort_timestamp_time",
                                          "-of", "csv=p=0", p], capture_output=True, text=True, check=True).stdout.split()
        np.testing.assert_allclose([float(x.strip(",")) for x in times(f)], [float(x.strip(",")) for x in times(self.src)], atol=1e-3)
        self.assertEqual(PX.info()["count"], 1)
        self.assertEqual(PX.clear()["count"], 0)

    def test_small_sources_and_sizes(self):
        self.assertEqual(PX.ensure(["ramp"], 480)["ramp"]["status"], "small")     # never upscaled
        self.assertEqual(PX.ensure(["ramp"], 720)["ramp"]["status"], "small")
        self.assertEqual((PX.clean_height(10), PX.clean_height("361"), PX.clean_height(9999)), (144, 360, 1440))
        self.assertRaises(Msg, PX.clean_height, "x")
        self.assertIsNone(PX.file_path("../../library.json"))
        self.assertIsNone(PX.file_path("ramp_240_0000000000.mp4"))

    def test_changed_source_gets_a_new_proxy_and_failures_are_reported(self):
        a = PX.file_name("ramp", self.src, 240)
        os.utime(self.src, (1, 1))
        self.assertNotEqual(PX.file_name("ramp", self.src, 240), a)
        with open(self.src, "wb") as fh:
            fh.write(b"not a video")
        PX.ensure(["ramp"], 240)
        PX.run(next(iter(PX.JOBS.values())))
        s = PX.ensure(["ramp"], 240)["ramp"]
        self.assertEqual(s["status"], "error")
        self.assertTrue(s["error"])
        self.assertEqual(os.listdir(PX.folder()), [])                              # no half-written file left behind
        self.assertEqual(PX.ensure(["ramp"], 240, retry=True)["ramp"]["status"], "queued")

    def test_export_reads_the_original(self):
        PX.ensure(["ramp"], 240)
        PX.run(next(iter(PX.JOBS.values())))
        p = editor.normalize({"settings": {"w": 480, "h": 640, "fps": 24}, "tracks": [{"id": "v1", "kind": "video"}],
                              "clips": [{"id": "a", "track": "v1", "asset": {"type": "video", "id": "ramp"}, "src_in": 0, "src_out": 24, "start": 0}]})
        args, _, _ = editor_export.build(p, {"a": editor.resolve(p["clips"][0]["asset"])})
        self.assertIn(self.src, args)
        self.assertFalse([x for x in args if "proxy" in str(x)])


if __name__ == "__main__":
    unittest.main()
