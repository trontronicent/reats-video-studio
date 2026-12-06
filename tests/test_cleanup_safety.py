"""The automatic cleanup only touches the studio's own helper files, never takes a reused file from a running job, and
the small helpers around it (ComfyUI arguments, .env backups) behave on Windows paths."""
import base64
import io
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C  # noqa: E402
import drafts  # noqa: E402
import lineage  # noqa: E402

H12, H14, H16 = "a" * 12, "b" * 14, "c" * 16
OLD = time.time() - 30 * 86400


class Sandbox(unittest.TestCase):
    """Every folder drafts.gc reads or writes points into a temp dir (it also cleans lineage's origins.json)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_cleanup_")
        d = os.path.join(self.tmp, "drafts")
        self.saved = (C.INP, C.HERE, drafts.DIR, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED, drafts.CUR, lineage.ORIGINS)
        C.INP = os.path.join(self.tmp, "input")
        C.HERE = self.tmp
        drafts.DIR, drafts.IMG, drafts.AUD = d, os.path.join(d, "images"), os.path.join(d, "audio")
        drafts.HIST, drafts.NAMED, drafts.CUR = os.path.join(d, "history"), os.path.join(d, "named"), os.path.join(d, "current.json")
        lineage.ORIGINS = os.path.join(d, "origins.json")
        import settings, trash
        self.saved_more = (settings.FILE, trash.DIR, trash.INDEX)
        settings.FILE = os.path.join(self.tmp, "settings.json")
        trash.DIR = os.path.join(self.tmp, "trash")
        trash.INDEX = os.path.join(trash.DIR, "index.json")
        for p in (C.INP, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED):
            os.makedirs(p)

    def tearDown(self):
        (C.INP, C.HERE, drafts.DIR, drafts.IMG, drafts.AUD, drafts.HIST, drafts.NAMED, drafts.CUR, lineage.ORIGINS) = self.saved
        import settings, trash
        settings.FILE, trash.DIR, trash.INDEX = self.saved_more
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, folder, name, age=OLD):
        p = os.path.join(folder, name)
        with open(p, "wb") as f:
            f.write(b"x")
        os.utime(p, (age, age))
        return p


class TestStudioInputFiles(Sandbox):
    STUDIO = ["studio_p_%s.png" % H16, "a2v_%s.wav" % H12, "pose_%s.mp4" % H14, "pose_%s.mp4.png" % H14,
              "pose_%s.png" % H14, "posepic_%s.mp4" % H14, "posetrack_%s.mp4" % H14, "posedet_%s.png" % H14,
              "motion_%s.mp4" % H14, "motion_%s.mp4.n" % H14, "cont_%s.mp4" % H12, "up_%s.mov" % H12]
    USER = ["pose_reference.png", "cont_src.mp4", "studio_5b0246ef_a.png", "motion_capture.mp4", "a2v_song.wav",
            "upload-test-2560.png", "Terminator.mp3", "up_%s.mp4" % H14]

    def test_upper_case_hex_is_not_ours(self):              # (Windows names ignore case, so not in the folder test)
        self.assertFalse(drafts.STUDIO_INPUT_RE.fullmatch("pose_%s.mp4" % H14.upper()))

    def test_pattern(self):
        for n in self.STUDIO:
            self.assertTrue(drafts.STUDIO_INPUT_RE.fullmatch(n), n)
        for n in self.USER:
            self.assertFalse(drafts.STUDIO_INPUT_RE.fullmatch(n), n)

    def test_gc_keeps_the_users_own_files_and_fresh_studio_files(self):
        for n in self.STUDIO + self.USER:
            self.put(C.INP, n)
        fresh = self.put(C.INP, "a2v_%s.wav" % ("d" * 12), age=time.time())
        drafts.gc()
        left = set(os.listdir(C.INP))
        self.assertEqual(left, set(self.USER) | {os.path.basename(fresh)})


class TestReuseRefreshesTheDate(Sandbox):
    def test_reupload_keeps_the_derived_file_and_refreshes_it(self):
        # The upload's mtime is part of the name of every file made from it (studio_p_, a2v_, posedet_, posepic_):
        # the upload itself must keep its date, else each re-upload makes a new copy in ComfyUI's input folder.
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 20, 30)).save(buf, "PNG")
        url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        fn = drafts.save_upload("a.png", url)["file"]
        src = os.path.join(drafts.IMG, fn)
        os.utime(src, (OLD, OLD))
        first = drafts.process(fn, None, 8, 8)
        out = os.path.join(C.INP, first)
        os.utime(out, (OLD, OLD))
        drafts.save_upload("a.png", url)                # the same picture again
        self.assertEqual(os.path.getmtime(src), OLD)
        self.assertEqual(drafts.process(fn, None, 8, 8), first)
        self.assertEqual(os.listdir(C.INP), [first])
        self.assertGreater(os.path.getmtime(out), time.time() - 60)   # in use again: the cleanup leaves it

    def test_reused_pose_file_is_touched(self):
        import pose
        name, path = pose._comfy_input("pose", "key", ".mp4")
        self.put(C.INP, name)
        self.put(C.INP, name + ".n")
        pose._comfy_input("pose", "key", ".mp4")
        self.assertGreater(os.path.getmtime(path), time.time() - 60)
        self.assertGreater(os.path.getmtime(path + ".n"), time.time() - 60)

    def test_touch_ignores_missing_files(self):
        C.touch(os.path.join(self.tmp, "nope"), "")


class TestSplitArgs(unittest.TestCase):
    def test_windows_paths_survive(self):
        sa = C.split_args
        self.assertEqual(sa(r"--output-directory D:\out --lowvram"), ["--output-directory", r"D:\out", "--lowvram"])
        self.assertEqual(sa(r'--output-directory "D:\my videos\out"'), ["--output-directory", r"D:\my videos\out"])
        self.assertEqual(sa(r"--x='C:\a b'  --y"), [r"--x=C:\a b", "--y"])
        self.assertEqual(sa(r"\\server\share\x"), [r"\\server\share\x"])
        self.assertEqual(sa('--empty ""'), ["--empty", ""])
        self.assertEqual(sa(""), [])
        self.assertEqual(sa(None), [])


class TestEnvBackups(unittest.TestCase):
    def test_only_the_newest_three_stay(self):
        from installer import envfile
        tmp = tempfile.mkdtemp(prefix="vs_test_bak_")
        try:
            env = os.path.join(tmp, ".env")
            names = [".env.bak.20261201-100000", ".env.bak.20261202-100000", ".env.bak.20261203-100000",
                     ".env.bak.20261203-100000_1", ".env.bak.20261203-100000_2", ".env.bak", ".env.bak.mine", ".envx.bak.20261209-100000"]
            for n in names:
                open(os.path.join(tmp, n), "w").close()
            gone = envfile.prune_backups(env)
            self.assertEqual(sorted(gone), [".env.bak.20261201-100000", ".env.bak.20261202-100000"])
            self.assertEqual(sorted(os.listdir(tmp)), sorted(set(names) - set(gone)))
            with open(env, "w") as f:
                f.write("A=1\n")
            bak = envfile.backup_env_file(env)            # a new one pushes the oldest stamped one out
            left = [n for n in os.listdir(tmp) if n.startswith(".env.bak.2")]
            self.assertEqual(len(left), 3)
            self.assertIn(os.path.basename(bak), left)
            self.assertNotIn(".env.bak.20261203-100000", left)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
