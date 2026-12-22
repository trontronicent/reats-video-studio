r"""Video uploads: probe (rotation, VFR, 10 bit), the keep/remux/audio/full plan, a real import run, duplicates, cancel, delete.
Run:  venv\Scripts\python.exe -I video_studio\tests\test_video_import.py"""
import os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import common as C
import create
import video_import as VI

FF = C.find_bin("ffmpeg")


def make(path, *args, audio="aac", d=1.5, size="320x180", rate=25):
    cmd = [FF, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=%s:r=%d:d=%s" % (size, rate, d)]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=f=330:d=%s" % d, "-c:a", audio, "-shortest"]
    subprocess.run(cmd + list(args) + [path], check=True)
    return path


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.tmp, name)

    def test_keep_h264_mp4(self):
        f = make(self.p("a.mp4"), "-c:v", "libx264", "-pix_fmt", "yuv420p")
        i = VI.probe(f)
        self.assertEqual((i["w"], i["h"], round(i["fps"]), i["vcodec"], i["acodec"], i["rotation"]), (320, 180, 25, "h264", "aac", 0))
        self.assertEqual(VI.plan(i, ".mp4"), "keep")

    def test_remux_mkv(self):
        f = make(self.p("b.mkv"), "-c:v", "libx264", "-pix_fmt", "yuv420p")
        self.assertEqual(VI.plan(VI.probe(f), ".mkv"), "remux")

    def test_audio_only_convert(self):
        f = make(self.p("c.mov"), "-c:v", "libx264", "-pix_fmt", "yuv420p", audio="pcm_s16le")
        self.assertEqual(VI.plan(VI.probe(f), ".mov"), "audio")

    def test_full_for_hevc_10bit(self):
        f = make(self.p("d.mp4"), "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error")
        i = VI.probe(f)
        self.assertEqual((i["vcodec"], i["bits"]), ("hevc", 10))
        self.assertEqual(VI.plan(i, ".mp4"), "full")

    def test_rotation_swaps_display_size(self):
        src = make(self.p("e0.mp4"), "-c:v", "libx264", "-pix_fmt", "yuv420p", audio=None)
        f = self.p("e.mp4")
        subprocess.run([FF, "-y", "-v", "error", "-display_rotation", "90", "-i", src, "-c", "copy", f], check=True)
        i = VI.probe(f)
        self.assertEqual(abs(i["rotation"]), 90)
        self.assertEqual((i["w"], i["h"]), (180, 320))
        self.assertEqual(i["acodec"], "")

    def test_vp8(self):
        i = VI.probe(make(self.p("v.mkv"), "-c:v", "libvpx", "-pix_fmt", "yuv420p", audio="libopus"))
        self.assertEqual((VI.plan(i, ".mkv"), VI.plan(i, ".webm")), ("full", "keep"))       # MP4 cannot hold VP8
        self.assertEqual(VI.plan({**i, "acodec": "pcm_s16le"}, ".webm"), "full")

    def test_odd_size_converts(self):
        src = make(self.p("odd.avi"), "-c:v", "ffv1", "-pix_fmt", "yuv444p", size="321x181")
        i = VI.probe(src)
        self.assertEqual(VI.plan(i, ".avi"), "full")
        out = self.p("odd.mp4")
        VI.convert(src, out, "full", i, {})
        r = VI.probe(out)
        self.assertEqual((r["w"], r["h"], r["vcodec"], r["pix_fmt"]), (320, 180, "h264", "yuv420p"))

    def test_not_a_video(self):
        f = self.p("x.mp4")
        with open(f, "wb") as fh:
            fh.write(b"nope" * 100)
        with self.assertRaises(C.Msg):
            VI.probe(f)


class Import(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "out")
        os.makedirs(self.out)
        self._saved = (C.OUT, create._lib_save, create.THUMBS, list(create.LIB["items"]))
        C.OUT = self.out
        create._lib_save = lambda: None
        create.THUMBS = os.path.join(self.tmp, "thumbs")

    def tearDown(self):
        C.OUT, create._lib_save, create.THUMBS, items = self._saved
        create.LIB["items"][:] = items
        shutil.rmtree(self.tmp, ignore_errors=True)

    def upload(self, src):
        tmp = VI.tmp_path()
        shutil.copy(src, tmp)
        return tmp

    def job(self, src, name):
        j = {"id": "j" + name[:6], "name": name, "tmp": self.upload(src), "size": os.path.getsize(src), "cancel": False, "pct": 0}
        VI.run(j)
        return j

    def test_full_import_dupe_and_delete(self):
        src = make(os.path.join(self.tmp, "clip.mkv"), "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error")
        j = self.job(src, "Mein Clip.mkv")
        it = create.LIB["items"][-1]
        self.assertEqual(it["id"], j["item_id"])
        self.assertEqual((it["mode"], it["w"], it["h"], it["frames"], it["audio"]), ("upload", 320, 180, 38, True))
        self.assertEqual(it["upload"]["how"], "full")
        self.assertTrue(it["file"].startswith("studio/uploads/Mein_Clip_") and it["file"].endswith(".mp4"))
        f = os.path.join(self.out, *it["file"].split("/"))
        i = VI.probe(f)
        self.assertEqual((i["vcodec"], i["pix_fmt"], i["acodec"]), ("h264", "yuv420p", "aac"))
        self.assertTrue(os.path.isfile(os.path.join(create.THUMBS, it["id"] + ".jpg")))
        self.assertFalse([x for x in os.listdir(VI.updir()) if x.startswith(".up_") or x.endswith(".part.mp4")])
        # same bytes again -> existing item, nothing new on disk
        n = len(create.LIB["items"])
        j2 = self.job(src, "copy.mkv")
        self.assertTrue(j2["dupe"])
        self.assertEqual(j2["item_id"], it["id"])
        self.assertEqual(len(create.LIB["items"]), n)
        # deleting the library item removes the uploaded file
        create.lib_remove_many([it["id"]])
        self.assertFalse(os.path.isfile(f))

    def test_rotated_phone_clip_keeps_rotation_info(self):
        raw = make(os.path.join(self.tmp, "r0.mkv"), "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error")
        src = os.path.join(self.tmp, "phone.mkv")
        subprocess.run([FF, "-y", "-v", "error", "-display_rotation", "90", "-i", raw, "-c", "copy", src], check=True)
        self.job(src, "phone.mkv")
        it = create.LIB["items"][-1]
        self.assertEqual((it["w"], it["h"], abs(it["upload"]["rotation"]), it["upload"]["how"]), (180, 320, 90, "full"))
        i = VI.probe(os.path.join(self.out, *it["file"].split("/")))
        self.assertEqual((i["w"], i["h"], i["rotation"]), (180, 320, 0))    # pixels upright, no rotation flag left

    def test_keep_moves_file_and_cancel(self):
        src = make(os.path.join(self.tmp, "k.mp4"), "-c:v", "libx264", "-pix_fmt", "yuv420p")
        self.job(src, "k.mp4")
        it = create.LIB["items"][-1]
        self.assertEqual((it["upload"]["how"], it["file"][-4:]), ("keep", ".mp4"))
        big = make(os.path.join(self.tmp, "big.mov"), "-c:v", "libx264", "-pix_fmt", "yuv444p", d=6, size="1280x720")
        j = {"id": "jc", "name": "big.mov", "tmp": self.upload(big), "size": 1, "cancel": True, "pct": 0}
        with self.assertRaises(C.Msg):
            VI.run(j)                                   # cancel is honoured during hashing already
        self.assertEqual(len([x for x in os.listdir(VI.updir()) if x.endswith(".mov")]), 0)

    def test_type_check(self):
        tmp = VI.tmp_path()
        open(tmp, "wb").close()
        with self.assertRaises(C.Msg):
            VI.submit(tmp, "notes.txt")
        self.assertFalse(os.path.exists(tmp))


if __name__ == "__main__":
    unittest.main()
