"""tester.py without ComfyUI: plan building, one measured step against a scripted fake API, the sweep rules,
saved runs on disk (temp folder) and the CSV export."""
import json, os, shutil, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C
import tester
from common import Msg

CFG = {"resolutions": "512x320, 768x448", "orient": "as_entered", "outer": "res", "dur_start": 2, "dur_step": 2, "dur_max": 6, "fps": 24,
       "on_fail": "next_outer", "prune": False, "warmup": False, "restart_on_fail": False, "restart_each": False, "ram_guard": 0.5, "port": 8189,
       "max_total_min": 0, "max_steps": 0, "step_timeout": 60, "seed": 1, "prompt": "x"}


class TesterCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self._t, self._watch, self._srv = dict(tester.T), dict(C.WATCH), dict(C.SRV)
        tester.T.update(status="idle", cfg=None, axes=None, steps=[], cur=None, base=None, t_start=None, stop=False, run_id="20260101_120000", note=None)
        for obj, name, val in ((C, "RESULTS", os.path.join(self.td, "results")), (C, "OUT", self.td), (tester, "log", lambda *a, **k: None)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        tester.T.clear()
        tester.T.update(self._t)
        C.WATCH.clear()
        C.WATCH.update(self._watch)
        C.SRV.clear()
        C.SRV.update(self._srv)
        shutil.rmtree(self.td, ignore_errors=True)


class TestPlan(TesterCase):
    def test_small_helpers(self):
        self.assertEqual((tester.snap32(10), tester.snap32("1000")), (64, 992))
        self.assertEqual((tester.frames_for(5, 24), tester.frames_for(0, 24)), (121, 9))

    def test_text_encoder(self):
        with mock.patch.object(tester.modelpaths, "gemma_encoders", return_value=[]):
            self.assertEqual(tester.text_encoder(), tester.TE)
        with mock.patch.object(tester.modelpaths, "gemma_encoders", return_value=["gemma_q4.gguf", tester.TE]):
            self.assertEqual(tester.text_encoder(), tester.TE)
        with mock.patch.object(tester.modelpaths, "gemma_encoders", return_value=["gemma_q4.gguf"]):
            self.assertEqual(tester.text_encoder(), "gemma_q4.gguf")

    def test_parse_res(self):
        txt = "1280×704; 512x320\n704x1280, junk, axb, 1x2x3"
        self.assertEqual(tester.parse_res(txt), [(512, 320), (1280, 704), (704, 1280)])
        self.assertEqual(tester.parse_res(txt, "landscape"), [(512, 320), (1280, 704)])
        self.assertEqual(tester.parse_res(txt, "portrait"), [(320, 512), (704, 1280)])
        self.assertEqual(tester.parse_res("512x320", "both"), [(512, 320), (320, 512)])

    def test_make_axes_and_combo(self):
        a = tester.make_axes(CFG)
        self.assertEqual(a["outer_kind"], "res")
        self.assertEqual([o["label"] for o in a["outer"]], ["512x320", "768x448"])
        self.assertEqual([i["frames"] for i in a["inner"]], [49, 97, 145])
        self.assertEqual(tester.combo(a, 1, 2), {"w": 768, "h": 448, "sec": round(145 / 24, 2), "frames": 145})
        d = tester.make_axes({**CFG, "outer": "dur", "dur_step": 0.01, "dur_start": 2, "dur_max": 2.1, "orient": "portrait"})
        self.assertEqual((d["outer_kind"], len(d["outer"])), ("dur", 1))           # same frame count counted once
        self.assertTrue(d["inner"][0]["portrait"])
        self.assertEqual(tester.combo(d, 0, 1)["w"], 448)
        for bad in ({"resolutions": "nothing"}, {"dur_start": 9}):
            with self.subTest(bad=bad), self.assertRaises(Msg) as cm:
                tester.make_axes({**CFG, **bad})
            self.assertEqual(cm.exception.key, "err.no_axes")

    def test_graph(self):
        with mock.patch.object(tester, "text_encoder", return_value="te"):
            g = tester.graph(CFG, {"w": 512, "h": 320, "frames": 49}, "tag")
        self.assertEqual(g["7"]["inputs"]["length"], 49)
        self.assertEqual(g["19"]["inputs"]["filename_prefix"], "limittest/tag")
        self.assertEqual(g["2"]["inputs"]["text_encoder"], "te")


def ok_hist(rel="limittest/a.mp4", start=1000, end=4500):
    sub, fn = rel.rsplit("/", 1) if "/" in rel else ("", rel)
    msgs = [["execution_start", {"timestamp": start}], ["execution_success", {"timestamp": end}], ["status", "x"]]
    return {"status": {"status_str": "success", "messages": msgs}, "outputs": {"19": {"images": [{"filename": fn, "subfolder": sub}]}}}


class FakeApi:
    """/prompt gives "p1"; the first /history poll raises, the second is empty, then hist(cur) answers (None = still running)."""

    def __init__(self, hist, submit_error=None):
        self.hist, self.submit_error, self.polls = hist, submit_error, 0

    def __call__(self, path, data=None, timeout=10, port=None):
        if path == "/prompt":
            if self.submit_error:
                raise self.submit_error
            return {"prompt_id": "p1"}
        self.polls += 1
        if self.polls == 1:
            raise OSError("not yet")
        if self.polls == 2:
            return {}
        h = self.hist(C.WATCH["cur"])
        return {"p1": h} if h is not None else {}


class TestRunStep(TesterCase):
    def setUp(self):
        super().setUp()
        self.axes = tester.make_axes(CFG)
        self.m = {}
        for name, kw in (("server_alive", {"return_value": True}), ("interrupt", {}), ("kill_tree", {})):
            p = mock.patch.object(C, name, **kw)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        for name, kw in (("save_results", {}), ("text_encoder", {"return_value": "te"})):
            p = mock.patch.object(tester, name, **kw)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(tester.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def step(self, hist, cfg=None, **kw):
        with mock.patch.object(C, "api", FakeApi(hist, **kw)):
            return tester.run_step(cfg or CFG, self.axes, 0, 1, 3)

    def test_ok_with_file(self):
        with open(os.path.join(self.td, "a.mp4"), "wb") as f:
            f.write(b"x" * 2 ** 20)

        def hist(cur):
            cur.update(vram_peak=10.123, ram_peak=20.04, util_sum=150, util_n=2)
            return ok_hist("a.mp4")
        r = self.step(hist, {**CFG, "_warmup": True})
        self.assertEqual((r["status"], r["exec_s"], r["file"], r["file_mb"], r["util_avg"], r["vram_peak"]), ("ok", 3.5, "a.mp4", 1.0, 75, 10.12))
        self.assertTrue(r["warmup"])
        self.assertNotIn("error_key", r)
        self.assertEqual(tester.T["steps"], [r])
        self.assertIsNone(tester.T["cur"])
        self.assertIsNone(C.WATCH["cur"])
        self.m["save_results"].assert_called_once()

    def test_ok_without_readable_output(self):
        h = ok_hist("limittest/missing.mp4")
        h["status"]["messages"] = []
        r = self.step(lambda cur: h)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["file"], "limittest/missing.mp4")
        self.assertNotIn("file_mb", r)
        self.assertNotIn("exec_s", r)

    def test_soft_limits(self):
        cases = [({"slow_s": 50}, {"t0": 0}, "tst.err.slow"), ({"soft_vram": 5}, {"vram_peak": 6}, "tst.err.vram"),
                 ({"soft_ram": 5}, {"ram_peak": 9}, "tst.err.ram"), ({"soft_vram": 50, "soft_ram": 50, "slow_s": 999}, {}, None)]
        for extra, peaks, key in cases:
            with self.subTest(extra=extra):
                r = self.step(lambda cur: cur.update(peaks) or ok_hist(), {**CFG, **extra})
                self.assertEqual(r.get("error_key"), key)
                self.assertEqual(r["status"], "limit" if key else "ok")

    def test_failures(self):
        oom = {"status": {"status_str": "error", "messages": [["execution_error", {"exception_type": "torch.OutOfMemoryError", "exception_message": "x"}]]}}
        r = self.step(lambda cur: oom)
        self.assertEqual((r["status"], r["error_key"]), ("oom", "err.generic"))
        other = {"status": {"status_str": "error", "messages": [["execution_error", {"exception_type": "ValueError", "exception_message": "bad"}]]}}
        r = self.step(lambda cur: other)
        self.assertEqual((r["status"], r["error"]), ("error", "ValueError: bad"))
        r = self.step(lambda cur: {"status": {"status_str": "error", "messages": []}})
        self.assertEqual((r["status"], r["error_key"]), ("error", "err.interrupted"))
        r = self.step(lambda cur: None, submit_error=OSError("refused"))
        self.assertEqual((r["status"], r["error"]), ("error", "submit: refused"))

    def test_stop_exit_timeout(self):
        tester.T["stop"] = True
        r = self.step(lambda cur: None)
        self.assertEqual((r["status"], r["error_key"]), ("stopped", "tst.err.user_stop"))
        self.m["interrupt"].assert_called_once()
        tester.T["stop"] = False
        self.m["server_alive"].return_value = False
        C.SRV["proc"] = mock.MagicMock(returncode=3)
        r = self.step(lambda cur: None)
        self.assertEqual((r["status"], r["error_params"]), ("error", {"code": 3}))
        C.SRV["proc"] = None
        r = self.step(lambda cur: None)
        self.assertEqual(r["error_params"], {"code": "?"})
        self.m["server_alive"].return_value = True
        r = self.step(lambda cur: None, {**CFG, "step_timeout": -1})
        self.assertEqual((r["status"], r["error_key"]), ("timeout", "err.timeout"))

    def test_guard(self):
        def hist(cur):
            cur.update(guard=True, guard_t=0)
            return None if hist.n == 0 else {"status": {"status_str": "error", "messages": []}}
        hist.n = 0

        def counted(cur):
            r = hist(cur)
            hist.n += 1
            return r
        r = self.step(counted)
        self.assertEqual((r["status"], r["error_params"]), ("guard", {"g": "0.50"}))
        self.m["kill_tree"].assert_called()


class TestWarmupAndBoot(TesterCase):
    def test_warmup(self):
        calls = []

        def api(path, data=None, timeout=10):
            calls.append(path)
            if path == "/prompt":
                return {"prompt_id": "w"}
            return {} if len(calls) == 2 else {"w": {"status": {"status_str": "success"}}}
        with mock.patch.object(C, "api", side_effect=api), mock.patch.object(C, "server_alive", return_value=True), \
                mock.patch.object(tester, "text_encoder", return_value="te"), mock.patch.object(tester.time, "sleep"):
            tester.warmup(CFG)
        self.assertEqual(calls, ["/prompt", "/history/w", "/history/w"])
        with mock.patch.object(C, "api", side_effect=OSError("x")), mock.patch.object(tester, "text_encoder", return_value="te"):
            tester.warmup(CFG)                                  # swallowed and logged

    def test_boot(self):
        with mock.patch.object(C, "start_server") as ss, mock.patch.object(tester, "warmup") as wu:
            tester._boot({**CFG, "warmup": True, "server_args": "--x"})
            ss.assert_called_once_with(8189, "--x")
            wu.assert_called_once()
            tester._boot({**CFG, "warmup": True, "restart_each": True})
            tester._boot(CFG)
            self.assertEqual(wu.call_count, 1)


class TestSweep(TesterCase):
    def setUp(self):
        super().setUp()
        self.m = {}
        for name, kw in (("free_port", {}), ("stop_server", {}), ("baseline", {"return_value": {"vram": 1.0, "ram": 2.0}}),
                         ("server_alive", {"return_value": True}), ("release", {})):
            p = mock.patch.object(C, name, **kw)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        for name in ("_boot", "save_results"):
            p = mock.patch.object(tester, name)
            self.m[name] = p.start()
            self.addCleanup(p.stop)
        tester.T["status"] = "running"

    def sweep(self, fail, cfg=None, **extra):
        """fail: {(oi, ii): status}; every other step is ok"""
        ran = []

        def step(cfg, axes, oi, ii, idx):
            ran.append((oi, ii))
            r = {"idx": idx, "oi": oi, "ii": ii, "status": fail.get((oi, ii), "ok")}
            tester.T["steps"].append(r)
            return r
        with mock.patch.object(tester, "run_step", side_effect=step):
            tester.run_sweep({**(cfg or CFG), **extra})
        return ran, [(s["oi"], s["ii"], s.get("error_key")) for s in tester.T["steps"] if s["status"] == "skipped"]

    def test_all_ok(self):
        ran, skipped = self.sweep({})
        self.assertEqual(len(ran), 6)
        self.assertEqual((tester.T["status"], tester.T["base"]), ("finished", {"vram": 1.0, "ram": 2.0}))
        self.m["release"].assert_called_once_with("tester")
        self.assertEqual(C.WATCH["guard"], 0.0)

    def test_next_outer_skips_longer_values(self):
        ran, skipped = self.sweep({(0, 1): "oom"}, restart_on_fail=True)
        self.assertEqual(ran, [(0, 0), (0, 1), (1, 0)])
        self.assertEqual(skipped, [(1, 1, "tst.err.exclusive"), (1, 2, "tst.err.exclusive")])
        self.assertEqual(self.m["_boot"].call_count, 2)        # start plus the restart after the oom

    def test_nothing_shorter_left(self):
        ran, _ = self.sweep({(0, 0): "error"})
        self.assertEqual(ran, [(0, 0)])
        self.assertEqual(tester.T["note"]["key"], "tst.note.nothing_shorter")

    def test_stop_all_and_prune(self):
        ran, _ = self.sweep({(0, 1): "limit"}, on_fail="stop_all")
        self.assertEqual(ran, [(0, 0), (0, 1)])
        tester.T["steps"] = []
        ran, skipped = self.sweep({(0, 1): "error"}, on_fail="continue", prune=True)
        self.assertEqual(ran, [(0, 0), (0, 1), (1, 0)])
        self.assertEqual([s[:2] for s in skipped], [(0, 2), (1, 1), (1, 2)])
        self.assertEqual(skipped[0][2], "tst.err.pruned")

    def test_limits(self):
        ran, _ = self.sweep({}, max_steps=2)
        self.assertEqual((len(ran), tester.T["note"]["key"]), (2, "tst.note.max_steps"))
        tester.T.update(steps=[], note=None)
        with mock.patch.object(tester.time, "time", side_effect=[0] + [10 ** 6] * 50):
            ran, _ = self.sweep({}, max_total_min=1)
        self.assertEqual((ran, tester.T["note"]["key"]), ([], "tst.note.max_total"))

    def test_user_stop(self):
        ran, _ = self.sweep({(0, 1): "stopped"})
        self.assertEqual(ran, [(0, 0), (0, 1), (1, 0), (1, 1), (1, 2)])   # "stopped" ends only the inner loop
        tester.T.update(steps=[], stop=True)
        ran, _ = self.sweep({})
        self.assertEqual((ran, tester.T["status"]), ([], "stopped"))

    def test_stop_during_inner_loop(self):
        def step(cfg, axes, oi, ii, idx):
            tester.T["stop"] = True
            return {"status": "ok"}
        with mock.patch.object(tester, "run_step", side_effect=step) as rs:
            tester.run_sweep(CFG)
        self.assertEqual((rs.call_count, tester.T["status"]), (1, "stopped"))

    def test_restarts(self):
        self.m["server_alive"].return_value = False
        self.sweep({}, max_steps=2)
        self.assertEqual(self.m["_boot"].call_count, 3)        # first start, then a dead server before each step
        self.m["_boot"].reset_mock()
        self.m["server_alive"].return_value = True
        tester.T["steps"] = []
        self.sweep({}, restart_each=True, max_steps=3)
        self.assertEqual(self.m["_boot"].call_count, 3)

    def test_failure_is_reported(self):
        self.sweep({}, resolutions="")
        self.assertEqual((tester.T["status"], tester.T["note"]["key"]), ("failed", "err.no_axes"))
        self.m["baseline"].side_effect = RuntimeError("nvml")
        self.sweep({})
        self.assertEqual(tester.T["note"], {"key": "err.generic", "params": {"m": "nvml"}})
        self.m["stop_server"].assert_called()
        self.m["release"].assert_called_with("tester")


    def test_no_new_sweep_while_the_old_one_cleans_up(self):
        seen = []

        def stopping():
            if tester.T["cur"] is None and tester.T["steps"]:       # the call at the end, not the one before the first step
                with self.assertRaises(Msg) as e:
                    tester.start(CFG)
                seen.append(e.exception.key)
        self.m["stop_server"].side_effect = stopping
        self.sweep({})
        self.assertEqual(seen, ["tst.err.running"])
        self.assertEqual(tester.T["status"], "finished")
        self.m["save_results"].assert_called_with("finished")

    def test_lock_is_released_when_the_cleanup_fails(self):
        self.m["stop_server"].side_effect = [None, RuntimeError("kill")]
        with self.assertRaises(RuntimeError):
            self.sweep({})
        self.assertEqual(tester.T["status"], "finished")
        self.m["release"].assert_called_once_with("tester")


class TestRuns(TesterCase):
    def save(self, run_id, **kw):
        tester.T.update(run_id=run_id, **kw)
        tester.save_results()

    def test_save_list_load(self):
        self.save("20260101_100000", status="finished", cfg={"resolutions": "512x320"}, steps=[{"idx": 0}])
        self.save("20260102_100000", status="running", cfg=None, steps=[{"idx": 0}, {"idx": 1}], note={"key": "n"})
        self.save("20260103_100000", status="finished", steps=[])
        with open(os.path.join(C.RESULTS, "run_bad.json"), "w") as f:
            f.write("{nope")
        runs = tester.list_runs()
        self.assertEqual([r["id"] for r in runs], ["20260103_100000", "20260102_100000", "20260101_100000"])
        self.assertEqual((runs[2]["res"], runs[1]["steps"]), ("512x320", 2))
        tester.T.update(status="idle", steps=[])
        tester.restore_latest()                                 # newest with steps, and "running" on disk means it was cut off
        self.assertEqual((tester.T["run_id"], tester.T["status"], tester.T["note"]), ("20260102_100000", "stopped", {"key": "n"}))
        tester.load_run("20260101_100000")
        self.assertEqual(tester.T["status"], "finished")
        tester.T["status"] = "running"
        with self.assertRaises(Msg):
            tester.load_run("20260101_100000")

    def test_only_hardware_failures_are_limits(self):
        step = lambda st, err="", key="", **k: {"w": 512, "h": 320, "frames": 25, "status": st, "error": err, "error_key": key, **k}
        for hard, s in ((True, step("oom")), (True, step("guard")), (True, step("timeout")),
                        (True, step("error", "ComfyUI process exited (exit 1)", "err.comfy_exited_code")),
                        (True, step("error", "RuntimeError: DefaultCPUAllocator: not enough memory", "err.generic")),
                        (False, step("error", "submit: HTTP 400 value_not_in_list", "err.generic")),
                        (False, step("error", "ValueError: model not found", "err.generic")),
                        (False, step("error", "interrupted", "err.interrupted")), (False, step("stopped")), (False, step("ok"))):
            with self.subTest(s=s):
                tester.T.update(run_id="20260105_100000", status="finished", steps=[s])
                self.assertEqual(len(tester.measured_limits()["fails"]), int(hard))

    def test_restore_with_nothing_saved(self):
        tester.restore_latest()
        self.assertEqual(tester.T["status"], "idle")

    def test_save_results_swallows_errors(self):
        with mock.patch.object(tester.os, "makedirs", side_effect=OSError("read only")):
            tester.save_results()
        self.assertFalse(os.path.exists(C.RESULTS))


class TestControl(TesterCase):
    def test_start(self):
        with mock.patch.object(C, "acquire", return_value=True), mock.patch.object(tester.threading, "Thread") as th:
            tester.start(CFG)
        th.assert_called_once()
        th.return_value.start.assert_called_once()
        self.assertEqual((tester.T["status"], tester.T["cfg"]), ("running", CFG))
        with self.assertRaises(Msg) as cm:
            tester.start(CFG)
        self.assertEqual(cm.exception.key, "tst.err.running")
        tester.T["status"] = "idle"
        with mock.patch.object(C, "acquire", return_value=False), self.assertRaises(Msg) as cm:
            tester.start(CFG)
        self.assertEqual(cm.exception.key, "err.create_busy")
        with self.assertRaises(Msg):
            tester.start({**CFG, "resolutions": ""})

    def test_stop_and_clear(self):
        with mock.patch.object(C, "interrupt") as it:
            tester.stop()
            it.assert_not_called()
            tester.T["status"] = "running"
            tester.stop()
            it.assert_called_once()
        self.assertTrue(tester.T["stop"])
        tester.T["steps"] = [{"idx": 0}]
        tester.clear()
        self.assertEqual(tester.T["steps"], [{"idx": 0}])        # never while running
        tester.T["status"] = "finished"
        tester.clear()
        self.assertEqual((tester.T["steps"], tester.T["status"]), ([], "idle"))

    def test_state_and_csv(self):
        self.assertIsNone(tester.state()["cur"])
        tester.T["cur"] = {"idx": 2, "w": 512, "guard": True, "secret": 1}
        tester.T["steps"] = [{"idx": 0, "w": 512, "h": 320, "status": "ok", "error": ""}, {"idx": 1, "status": "oom", "error": "a;b"}]
        s = tester.state()
        self.assertEqual((s["cur"]["idx"], s["cur"]["guard"], "secret" in s["cur"]), (2, True, False))
        raw = tester.csv_export()
        self.assertTrue(raw.startswith("﻿".encode("utf-8")))
        lines = raw.decode("utf-8-sig").splitlines()
        self.assertEqual(lines[0].split(";")[:3], ["idx", "w", "h"])
        self.assertEqual(lines[1].split(";")[:6], ["0", "512", "320", "", "", "ok"])
        self.assertTrue(lines[2].endswith('"a;b"'))

    def test_conservative_limits_and_run_path(self):
        with self.assertRaises(Msg):
            tester._run_path("../secret")
        tester.T["steps"] = [
            {"w": 1280, "h": 704, "frames": 385, "status": "ok", "ram_peak": 59.5, "vram_peak": 21.0},
            {"w": 1280, "h": 704, "frames": 433, "status": "guard", "ram_peak": 63.8, "vram_peak": 22.0},
        ]
        self.assertEqual(tester.safe_max_frames(1280, 704), 425)
        self.assertEqual(tester.assess_target(1280, 704, 433, 62.0)["risk"], "risky")
        self.assertEqual(tester.assess_target(1280, 704, 385, 61.0)["risk"], "tight")
        self.assertEqual(tester.assess_target(768, 448, 121, 62.0)["risk"], "ok")


if __name__ == "__main__":
    unittest.main()
