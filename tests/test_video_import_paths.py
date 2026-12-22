"""video_import.py paths the ffmpeg based tests in test_video_import.py do not reach: odd ffprobe answers, the ffmpeg runner
(progress, cancel, failure), every conversion recipe, the thumbnail fallback, cancelling and clearing jobs, cleanup after a
failed import and the worker loop. ffprobe / ffmpeg are mocked, files live in a temp OUT folder."""
import io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import create
import video_import as V
from common import Msg


def ffprobe(streams, fmt=None):
    return json.dumps({"streams": streams, "format": fmt if fmt is not None else {"duration": "4.0"}}).encode()


VIDEO = {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 1920, "height": 1080, "avg_frame_rate": "30/1", "r_frame_rate": "30/1"}


class Case(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, True)
        for obj, name, val in ((C, "OUT", self.td), (V, "log", lambda *a, **k: None), (create, "THUMBS", os.path.join(self.td, "thumbs")),
                               (create, "LIB_FILE", os.path.join(self.td, "library.json"))):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self._jobs, self._lib = list(V.JOBS), dict(create.LIB)
        V.JOBS[:] = []
        create.LIB.update(items=[], rev=0)

    def tearDown(self):
        V.JOBS[:] = self._jobs
        create.LIB.clear()
        create.LIB.update(self._lib)

    def probe_with(self, *streams, fmt=None):
        with mock.patch.object(V.subprocess, "check_output", return_value=ffprobe(list(streams), fmt)):
            return V.probe("x.mp4")


class TestProbe(Case):
    def test_odd_answers(self):
        for out in (OSError("no ffprobe"), b"not json"):
            with mock.patch.object(V.subprocess, "check_output", **({"side_effect": out} if isinstance(out, Exception) else {"return_value": out})), \
                    self.assertRaises(Msg):
                V.probe("x")
        with self.assertRaises(Msg):
            self.probe_with({**VIDEO, "disposition": {"attached_pic": 1}})                   # only a cover picture
        with self.assertRaises(Msg):
            self.probe_with(VIDEO, fmt={"duration": "0"})
        i = self.probe_with({**VIDEO, "tags": {"rotate": "90"}, "avg_frame_rate": "0/0", "r_frame_rate": "25", "pix_fmt": "yuv420p10le",
                             "duration": "3"}, fmt={})
        self.assertEqual((i["w"], i["h"], i["rotation"], i["fps"], i["bits"], i["duration"], i["vfr"]), (1080, 1920, -90, 25.0, 10, 3.0, False))
        i = self.probe_with({**VIDEO, "avg_frame_rate": "1000/1", "r_frame_rate": "0/0"})
        self.assertEqual(i["fps"], 24.0)
        self.assertEqual(V._rate(None), 0.0)

    def test_plan(self):
        base = {"vcodec": "vp9", "pix_fmt": "yuv420p", "hdr": False, "acodec": "opus"}
        self.assertEqual(V.plan(base, ".webm"), "keep")
        self.assertEqual(V.plan(base, ".mkv"), "remux")
        self.assertEqual(V.plan({**base, "acodec": "pcm_s16le"}, ".webm"), "audio")
        self.assertEqual(V.plan({**base, "hdr": True}, ".webm"), "full")


class FakeProc:
    def __init__(self, out, rc=0, err=""):
        self.stdout, self.stderr, self.rc = io.StringIO(out), io.StringIO(err), rc
        self.terminated = False

    def wait(self):
        return self.rc

    def terminate(self):
        self.terminated = True


class TestFfmpeg(Case):
    def test_progress_failure_cancel(self):
        j = {}
        with mock.patch.object(V.subprocess, "Popen", return_value=FakeProc("out_time_us=2000000\nout_time_us=bad\nprogress=end\n")):
            V._ffmpeg(["ffmpeg"], j, 4.0)
        self.assertEqual((j["pct"], j["proc"]), (50.0, None))
        with mock.patch.object(V.subprocess, "Popen", return_value=FakeProc("", rc=1, err="a\nb\nInvalid data\n")), self.assertRaises(Msg) as cm:
            V._ffmpeg(["ffmpeg"], {}, 4.0)
        self.assertEqual((cm.exception.key, cm.exception.params["m"]), ("err.vu_convert", "a | b | Invalid data"))
        with mock.patch.object(V.subprocess, "Popen", return_value=FakeProc("", rc=2)), self.assertRaises(Msg) as cm:
            V._ffmpeg(["ffmpeg"], {}, 4.0)
        self.assertEqual(cm.exception.params["m"], "ffmpeg 2")
        with mock.patch.object(V.subprocess, "Popen", return_value=FakeProc("", rc=1)), self.assertRaises(Msg) as cm:
            V._ffmpeg(["ffmpeg"], {"cancel": True}, 4.0)
        self.assertEqual(cm.exception.key, "vu.cancelled")

    def test_recipes(self):
        info = {"hdr": False, "acodec": "aac", "vfr": False, "fps": 30.0, "duration": 4.0}
        cmds = []
        with mock.patch.object(V, "_ffmpeg", side_effect=lambda cmd, j, dur: cmds.append(cmd)), mock.patch.object(C, "find_bin", return_value="ffmpeg"):
            V.convert("in", "out", "remux", info, {})
            V.convert("in", "out", "audio", info, {})
            V.convert("in", "out", "full", info, {})
            V.convert("in", "out", "full", {**info, "hdr": True, "acodec": "pcm", "vfr": True, "fps": 29.97}, {})
        self.assertIn("copy", cmds[0][cmds[0].index("-c") + 1])
        self.assertEqual(cmds[1][cmds[1].index("-c:a") + 1], "aac")
        self.assertEqual((cmds[2][cmds[2].index("-vf") + 1], cmds[2][cmds[2].index("-c:a") + 1]), ("crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0,format=yuv420p", "copy"))
        self.assertTrue(cmds[3][cmds[3].index("-vf") + 1].startswith("crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0,zscale"))
        self.assertEqual(cmds[3][cmds[3].index("-r") + 1], "29.97")
        self.assertEqual(cmds[3][-1], "out")

    def test_thumb(self):
        with mock.patch.object(V.subprocess, "run", return_value=mock.MagicMock(returncode=1)) as run:
            self.assertFalse(V.thumb("v.mp4", "t", 6.0))
        self.assertEqual([c.args[0][c.args[0].index("-ss") + 1] for c in run.call_args_list], ["1.000", "0.000"])

        def ok(cmd, **kw):
            open(cmd[-1], "wb").close()
            return mock.MagicMock(returncode=0)
        with mock.patch.object(V.subprocess, "run", side_effect=ok):
            self.assertTrue(V.thumb("v.mp4", "t", 0.3))


class TestJobs(Case):
    def tmp(self, data=b"video"):
        f = V.tmp_path()
        with open(f, "wb") as fh:
            fh.write(data)
        return f

    def test_submit_cancel_clear(self):
        t1, t2 = self.tmp(), self.tmp()
        a, b = V.submit(t1, "C:\\x\\clip.MOV"), V.submit(t2, "two.mp4")
        self.assertEqual((a["name"], a["status"], a["size"]), ("clip.MOV", "queued", 5))
        V.cancel(a["id"])
        self.assertEqual(V.JOBS[0]["status"], "cancelled")
        self.assertFalse(os.path.exists(t1))
        proc = FakeProc("")
        V.JOBS[1].update(status="running", proc=proc)
        V.cancel(b["id"])
        self.assertTrue(proc.terminated and V.JOBS[1]["cancel"])
        V.JOBS[1]["proc"] = mock.MagicMock(terminate=mock.MagicMock(side_effect=OSError("gone")))
        V.cancel(b["id"])                                            # a process that is already gone is fine
        V.cancel("zz")
        V.clear_done()
        self.assertEqual([j["id"] for j in V.JOBS], [b["id"]])
        self.assertEqual(V.state()["jobs"][0]["id"], b["id"])
        with self.assertRaises(Msg):
            V.submit(self.tmp(), "notes.txt")

    def test_sha_cancel_and_rm(self):
        t = self.tmp(b"x" * 100)
        j = {"cancel": True}
        with self.assertRaises(Msg):
            V._sha(t, j)
        self.assertEqual(j["pct"], 100.0)
        with mock.patch.object(V.os, "remove", side_effect=OSError("locked")):
            V._rm(t)
        self.assertTrue(os.path.exists(t))

    def test_failed_conversion_leaves_nothing(self):
        t = self.tmp()
        j = {"tmp": t, "name": "clip.mkv", "size": 5}
        info = {"vcodec": "hevc", "pix_fmt": "yuv420p", "hdr": False, "acodec": "aac", "w": 64, "h": 48, "fps": 24.0, "duration": 1.0, "vfr": False,
                "rotation": 0, "bits": 8}
        with mock.patch.object(V, "probe", return_value=info), mock.patch.object(V, "convert", side_effect=Msg("err.vu_convert", "x")), \
                self.assertRaises(Msg):
            V.run(j)
        self.assertEqual(j["how"], "full")
        self.assertEqual([f for f in os.listdir(V.updir()) if not f.startswith(".up_")], [])

        def boom(path, tid, dur):
            raise RuntimeError("thumb crash")
        t = self.tmp(b"other")
        j = {"tmp": t, "name": "clip.mp4", "size": 5}
        with mock.patch.object(V, "probe", return_value={**info, "vcodec": "h264"}), mock.patch.object(V, "thumb", side_effect=boom), \
                self.assertRaises(RuntimeError):
            V.run(j)
        self.assertEqual([f for f in os.listdir(V.updir()) if not f.startswith(".up_")], [])   # the kept file is removed again
        # (the .up_ upload itself is deleted by the worker's finally, see test_worker)

    def test_worker(self):
        class Stop(BaseException):
            pass
        V.JOBS[:] = [{"id": i, "name": i, "status": "queued", "tmp": None} for i in ("ok", "msg", "cancelled", "crash")]
        V.JOBS[2]["cancel"] = True
        effects = {"ok": None, "msg": Msg("err.vu_not_video", "Not a video"), "cancelled": Msg("vu.cancelled", "Cancelled"), "crash": RuntimeError("disk")}

        def run(j):
            e = effects[j["id"]]
            if e:
                raise e

        def wait(timeout):
            raise Stop()
        with mock.patch.object(V, "run", side_effect=run), mock.patch.object(V.COND, "wait", side_effect=wait), self.assertRaises(Stop):
            V.worker()
        st = {j["id"]: (j["status"], (j.get("error") or {}).get("key")) for j in V.JOBS}
        self.assertEqual(st, {"ok": ("ok", None), "msg": ("error", "err.vu_not_video"), "cancelled": ("cancelled", None), "crash": ("error", "err.generic")})

    def test_remove_files(self):
        inside = os.path.join(V.updir(), "a.mp4")
        open(inside, "wb").close()
        V.remove_files([{"mode": "upload", "file": V.SUB + "/a.mp4"}, {"mode": "upload", "file": V.SUB + "/../../x.mp4"},
                        {"mode": "t2v", "file": V.SUB + "/a.mp4"}])
        self.assertFalse(os.path.exists(inside))

    def test_find_dupe(self):
        create.LIB["items"] = [{"id": "a"}, {"id": "b", "upload": {"sha": "s1"}}]
        self.assertEqual(V.find_dupe("s1")["id"], "b")
        self.assertIsNone(V.find_dupe("s2"))


if __name__ == "__main__":
    unittest.main()
