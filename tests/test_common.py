"""common.py: error classification, the HTTP calls to ComfyUI (against a small fake ComfyUI server), process control
(Popen and psutil mocked, nothing is started or killed), the resource sampler and the websocket event handling."""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C  # noqa: E402

REAL_LOG = C.log                                     # the tests patch C.log to keep the output quiet


class FakeComfy(http.server.BaseHTTPRequestHandler):
    """Answers like ComfyUI: /system_stats, /free, /interrupt, a validation error and a non JSON error."""
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:                                  # /slow: the client gave up already
            pass

    def do_GET(self):
        FakeComfy.seen.append(("GET", self.path, None))
        if self.path == "/system_stats":
            self._send(200, {"system": {"os": "nt"}})
        elif self.path == "/empty":
            self._send(200, b"")
        elif self.path == "/slow":
            time.sleep(1.5)
            self._send(200, {})
        else:
            self._send(404, b"not here", "text/plain")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        FakeComfy.seen.append(("POST", self.path, body))
        if self.path == "/prompt":
            self._send(400, {"error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation",
                                       "details": "x"},
                             "node_errors": {"12": {"class_type": "LoadImage", "errors": [{"message": "Image not found", "details": "a.png"}]}}})
        elif self.path in ("/free", "/interrupt"):
            self._send(200, b"")
        else:
            self._send(200, {"ok": True})


class StateCase(unittest.TestCase):
    """Saves and restores the module's global dicts, so no test leaks a fake process or a busy owner."""

    def setUp(self):
        self.saved = {k: dict(getattr(C, k)) for k in ("SRV", "WS", "BUSY", "WATCH", "MON")}
        self.saved_samples = list(C.SAMPLES)
        self.saved_err = list(C.ERRORS)
        self.td = tempfile.mkdtemp(prefix="vs_test_common_")
        p = mock.patch.object(C, "log")
        self.log = p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        for k, v in self.saved.items():
            getattr(C, k).clear()
            getattr(C, k).update(v)
        C.SAMPLES.clear()
        C.SAMPLES.extend(self.saved_samples)
        C.ERRORS.clear()
        C.ERRORS.extend(self.saved_err)
        shutil.rmtree(self.td, ignore_errors=True)


class FakeProc:
    def __init__(self, alive=True, pid=4242):
        self.alive, self.pid, self.waited = alive, pid, False

    def poll(self):
        return None if self.alive else 1

    def wait(self, timeout=None):
        self.waited = True
        self.alive = False


class TestMessagesAndErrors(StateCase):
    def test_msg_formats_and_survives_bad_templates(self):
        self.assertEqual(str(C.Msg("k", "Hello {name}", name="A")), "Hello A")
        m = C.Msg("k", "Hello {missing}", hint_key="h", detail="d")
        self.assertEqual((m.text, m.hint_key, m.detail, m.hint_params), ("Hello {missing}", "h", "d", {}))

    def test_classify(self):
        cases = {
            "CUDA out of memory. Tried to allocate": "err.vram_oom",
            "Exception 0xC0000005 in torch_cpu.dll": "err.ram_oom",
            "FileNotFoundError: x": "err.model_missing",
            "RuntimeError: Failed to find C compiler. Please specify via CC": "err.build_tools",
            "fatal error: Python.h: No such file or directory": "err.build_tools",     # not a missing model
            "[WinError 10061] actively refused": "err.comfy_unreachable",
            "read timed out": "err.conn_timeout",
            "something else": "err.generic",
            "": "err.generic",
        }
        for raw, key in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(C.classify_error(RuntimeError(raw))["key"], key)
        long = C.classify_error("x" * 500)
        self.assertEqual((len(long["text"]), len(long["detail"])), (320, 500))
        self.assertEqual(C.classify_error(None)["params"]["m"], "Unknown error")
        msg = C.classify_error(C.Msg("err.x", "t {a}", hint_key="h", a=1))
        self.assertEqual((msg["key"], msg["category"], msg["params"]), ("err.x", "app", {"a": 1}))

    def test_record_error_keeps_a_ring(self):
        C.ERRORS.clear()
        C.record_error("http", {"error": "e", "detail": "d" * 2000})
        e = C.ERRORS[-1]
        self.assertEqual((e["source"], e["key"], e["text"], len(e["detail"]), e["category"]), ("http", "err.generic", "e", 1200, "unknown"))
        for i in range(50):
            C.record_error("x", {})
        self.assertEqual(len(C.ERRORS), 40)

    def test_log_and_touch(self):
        with mock.patch("builtins.print"):
            REAL_LOG("hello")
        self.assertTrue(C.LOG[-1].endswith("hello"))
        f = os.path.join(self.td, "a")
        open(f, "w").close()
        os.utime(f, (1, 1))
        C.touch(f, os.path.join(self.td, "missing"))
        self.assertGreater(os.path.getmtime(f), 1000)
        with mock.patch.object(C.os, "utime", side_effect=PermissionError):
            C.touch(f)

    def test_acquire_release(self):
        C.BUSY["owner"] = None
        self.assertTrue(C.acquire("create"))
        self.assertTrue(C.acquire("create"))                   # the owner may ask again
        self.assertFalse(C.acquire("tester"))
        C.release("tester")                                    # not the owner: nothing happens
        self.assertEqual(C.BUSY["owner"], "create")
        C.release("create")
        self.assertIsNone(C.BUSY["owner"])


class TestFindBin(StateCase):
    def test_order_of_lookup(self):
        exe = os.path.join(self.td, "ffmpeg.exe")
        open(exe, "w").close()
        with mock.patch.object(C.CFG, "get_str", return_value=exe):
            self.assertEqual(C.find_bin("ffmpeg"), exe)
        with mock.patch.object(C.CFG, "get_str", return_value=""), mock.patch("shutil.which", return_value="C:\\p\\ffprobe.exe"):
            self.assertEqual(C.find_bin("ffprobe"), "C:\\p\\ffprobe.exe")
        fake_iio = mock.Mock(get_ffmpeg_exe=mock.Mock(return_value=exe))
        with mock.patch.object(C.CFG, "get_str", return_value=""), mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": fake_iio}):
            self.assertEqual(C.find_bin("ffmpeg"), exe)

    @unittest.skipUnless(os.name == "nt", "winget folders exist only on Windows; Linux patterns: test_platform_compat")
    def test_winget_folder_and_fallback(self):
        pkg = os.path.join(self.td, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg_1", "ffmpeg-7", "bin")
        os.makedirs(pkg)
        exe = os.path.join(pkg, "ffprobe.exe")
        open(exe, "w").close()
        env = {"LOCALAPPDATA": self.td, "SystemDrive": "Q:"}
        with mock.patch.object(C.CFG, "get_str", return_value=""), mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(os.environ, env):
            self.assertEqual(C.find_bin("ffprobe"), exe)
            self.assertEqual(C.find_bin("sox"), "sox")                         # nothing found: the bare name
        broken = mock.Mock(get_ffmpeg_exe=mock.Mock(side_effect=RuntimeError))
        with mock.patch.object(C.CFG, "get_str", return_value=""), mock.patch("shutil.which", return_value=None), \
                mock.patch.dict(sys.modules, {"imageio_ffmpeg": broken}), mock.patch.dict(os.environ, {"LOCALAPPDATA": "", "SystemDrive": "Q:"}):
            self.assertEqual(C.find_bin("ffmpeg"), "ffmpeg")


class TestFilterScriptOpt(unittest.TestCase):
    def test_by_ffmpeg_version(self):
        for banner, want in (("ffmpeg version 6.1.1-3ubuntu5 Copyright", "-filter_complex_script"),
                             ("ffmpeg version 5.1.6-0+deb12u1", "-filter_complex_script"),
                             ("ffmpeg version n7.1 Copyright", "-/filter_complex"),
                             ("ffmpeg version 8.0-full_build-www.gyan.dev", "-/filter_complex"),
                             ("ffmpeg version N-118000-g1234abcd", "-/filter_complex"), ("", "-/filter_complex")):
            with mock.patch.dict(C._FILTER_OPT, clear=True), \
                    mock.patch.object(C.subprocess, "run", return_value=mock.Mock(stdout=banner)):
                self.assertEqual(C.filter_script_opt("ff"), want, banner)
        with mock.patch.dict(C._FILTER_OPT, clear=True), mock.patch.object(C.subprocess, "run", side_effect=OSError("gone")) as run:
            self.assertEqual(C.filter_script_opt("ff"), "-/filter_complex")
            C.filter_script_opt("ff")
        run.assert_called_once()                                  # asked once per ffmpeg, then remembered


class TestApi(StateCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeComfy)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        super().setUp()
        C.SRV["port"] = self.port
        FakeComfy.seen.clear()

    def test_get_post_and_empty_body(self):
        self.assertEqual(C.api("/system_stats"), {"system": {"os": "nt"}})
        self.assertEqual(C.api("/empty"), {})
        self.assertEqual(C.api("/other", {"a": 1}), {"ok": True})
        self.assertEqual(C.api("/free", {}), {})
        self.assertIn(("POST", "/other", {"a": 1}), FakeComfy.seen)

    def test_validation_error_is_readable(self):
        with self.assertRaises(C.Msg) as cm:
            C.api("/prompt", {"prompt": {}})
        e = cm.exception
        self.assertEqual((e.key, e.params["code"]), ("err.comfy_http", 400))
        self.assertIn("Prompt outputs failed validation (x)", e.params["m"])
        self.assertIn("LoadImage: Image not found: a.png", e.params["m"])
        with self.assertRaises(C.Msg) as cm:
            C.api("/missing")
        self.assertEqual(cm.exception.params["m"], "not here")

    def test_unreachable_and_timeout(self):
        with self.assertRaises(C.Msg) as cm:
            C.api("/system_stats", port=1, timeout=2)
        self.assertEqual(cm.exception.key, "err.comfy_unreachable")
        with self.assertRaises(C.Msg) as cm:
            C.api("/slow", timeout=0.3)
        self.assertIn(cm.exception.key, ("err.conn_timeout", "err.comfy_unreachable"))
        with mock.patch.object(C.urllib.request, "urlopen", side_effect=TimeoutError("t")):
            with self.assertRaises(C.Msg) as cm:
                C.api("/x")
        self.assertEqual(cm.exception.key, "err.conn_timeout")

    def test_http_error_without_readable_body(self):
        err = C.urllib.error.HTTPError("u", 500, "x", {}, None)
        with mock.patch.object(err, "read", side_effect=OSError), mock.patch.object(C.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(C.Msg) as cm:
                C.api("/x")
        self.assertEqual(cm.exception.params["m"], "HTTP 500")

    def test_parse_error_shapes(self):
        self.assertEqual(C._parse_comfy_http_error(b"", 502)[0], "HTTP 502")
        self.assertEqual(C._parse_comfy_http_error(b'{"error": "plain"}', 400)[0], "plain")
        self.assertEqual(C._parse_comfy_http_error(b'{"error": {"type": "t"}}', 400)[0], "t")
        self.assertEqual(C._parse_comfy_http_error(b'{"node_errors": {"3": "weird"}}', 400)[0], '{"node_errors": {"3": "weird"}}')
        self.assertEqual(C._parse_comfy_http_error(b'{"x": 1}', 400)[0], '{"x": 1}')

    def test_online_interrupt_and_free(self):
        C.SRV["proc"] = FakeProc()
        self.assertTrue(C.server_online())
        C.interrupt()
        self.assertIn(("POST", "/interrupt", {}), FakeComfy.seen)
        with mock.patch.object(C, "current_resources", return_value={"vram_used": 10, "ram_avail": 20}), mock.patch.object(C.time, "sleep"):
            self.assertTrue(C.free_comfy_vram())
        self.assertIn(("POST", "/free", {"unload_models": True, "free_memory": True}), FakeComfy.seen)
        C.SRV["port"] = 1
        self.assertFalse(C.server_online())
        C.interrupt()                                                     # unreachable: swallowed
        C.SRV["proc"] = None
        self.assertFalse(C.server_online())
        self.assertFalse(C.free_comfy_vram())

    def test_free_failure_is_logged(self):
        with mock.patch.object(C, "server_online", return_value=True), mock.patch.object(C, "current_resources", return_value={}), \
                mock.patch.object(C, "api", side_effect=C.Msg("err.x", "nope")):
            self.assertFalse(C.free_comfy_vram())
        self.assertIn("failed", self.log.call_args.args[0])


class TestProbes(StateCase):
    def test_gpu(self):
        ok = C.subprocess.CompletedProcess([], 0, "8192, 24576, 55\n", "")
        with mock.patch.object(C.subprocess, "run", return_value=ok):
            self.assertEqual(C.gpu(), (8.0, 24.0, 55.0))
        self.assertTrue(C.MON["gpu_ok"])
        with mock.patch.object(C.subprocess, "run", return_value=C.subprocess.CompletedProcess([], 9, "", "NVIDIA-SMI has failed")):
            v, vt, u = C.gpu()
        self.assertEqual((v, u, C.MON["gpu_ok"], C.MON["gpu_error"]), (0.0, 0.0, False, "NVIDIA-SMI has failed"))
        with mock.patch.object(C.subprocess, "run", side_effect=FileNotFoundError("nvidia-smi")):
            C.gpu()
        self.assertFalse(C.MON["gpu_ok"])

    def test_current_resources_from_sample_and_live(self):
        C.SAMPLES.clear()
        C.SAMPLES.append({"t": 1, "vram": 10.0, "util": 50.0, "ram": 30.0, "avail": 34.0, "rss": 5.0, "swap": 1.0})
        C.MON.update(vram_total=24.0, ram_total=64.0)
        r = C.current_resources()
        self.assertEqual((r["vram_free"], r["ram_avail"], r["comfy_rss"]), (14.0, 34.0, 5.0))
        C.SAMPLES.clear()
        with mock.patch.object(C, "gpu", return_value=(2.0, 24.0, 1.0)), mock.patch.object(C, "server_rss", return_value=0.0):
            r = C.current_resources()
        self.assertEqual(r["vram_used"], 2.0)

    def test_server_rss(self):
        C.SRV["proc"] = None
        self.assertEqual(C.server_rss(), 0.0)
        C.SRV["proc"] = FakeProc()
        child = mock.Mock(memory_info=mock.Mock(return_value=mock.Mock(rss=C.G)))
        pr = mock.Mock(memory_info=mock.Mock(return_value=mock.Mock(rss=C.G)), children=mock.Mock(return_value=[child]))
        with mock.patch.object(C.psutil, "Process", return_value=pr):
            self.assertEqual(C.server_rss(), 2.0)
        with mock.patch.object(C.psutil, "Process", side_effect=C.psutil.NoSuchProcess(1)):
            self.assertEqual(C.server_rss(), 0.0)

    def test_baseline(self):
        with mock.patch.object(C, "gpu", return_value=(3.0, 24.0, 0.0)), mock.patch.object(C.time, "sleep"):
            b = C.baseline(n=2)
        self.assertEqual(b["vram"], 3.0)


class Stop(Exception):
    pass


class TestSampler(StateCase):
    def one_round(self, avail, guard, cur):
        C.WATCH.update(cur=cur, guard=guard)
        vm = mock.Mock(total=64 * C.G, available=avail * C.G)
        with mock.patch.object(C, "gpu", return_value=(12.0, 24.0, 80.0)), mock.patch.object(C.psutil, "virtual_memory", return_value=vm), \
                mock.patch.object(C.psutil, "swap_memory", return_value=mock.Mock(used=C.G)), mock.patch.object(C, "server_rss", return_value=6.0), \
                mock.patch.object(C.time, "sleep", side_effect=Stop), mock.patch.object(C.threading, "Thread") as th:
            with self.assertRaises(Stop):
                C.sampler()
        return th

    def test_peaks_and_ram_guard(self):
        cur = {"active": True, "vram_peak": 20.0}
        th = self.one_round(avail=4.0, guard=8.0, cur=cur)
        self.assertEqual((cur["vram_peak"], cur["ram_peak"], cur["rss_peak"], cur["util_n"]), (20.0, 60.0, 6.0, 1))
        self.assertTrue(cur["guard"])
        th.assert_called_once()                                           # interrupt is sent in the background
        self.assertEqual(C.MON["vram_total"], 24.0)
        self.assertEqual(C.SAMPLES[-1]["avail"], 4.0)

    def test_no_guard_when_enough_ram_or_inactive(self):
        cur = {"active": True}
        self.assertFalse(self.one_round(avail=40.0, guard=8.0, cur=cur).called)
        self.assertNotIn("guard", cur)
        idle = {"active": False}
        self.one_round(avail=1.0, guard=8.0, cur=idle)
        self.assertEqual(idle, {"active": False})

    def test_a_failing_probe_does_not_stop_the_loop(self):
        with mock.patch.object(C, "gpu", side_effect=RuntimeError), mock.patch.object(C.time, "sleep", side_effect=Stop):
            with self.assertRaises(Stop):
                C.sampler()


class TestWebsocket(StateCase):
    def test_event_handling(self):
        C.ws_reset("p1")
        C._ws_handle({"type": "executing", "data": {"node": "3", "prompt_id": "p1"}})
        C._ws_handle({"type": "progress", "data": {"value": 4, "max": 8, "node": "3"}})
        self.assertEqual((C.WS["node"], C.WS["value"], C.WS["max"]), ("3", 4, 8))
        C._ws_handle({"type": "executing", "data": {"node": "5"}})
        self.assertEqual(C.WS["done"], {"3"})
        C._ws_handle({"type": "executed", "data": {"node": "5", "output": {"videos": [1]}}})
        C._ws_handle({"type": "executed", "data": {"node": "6"}})
        self.assertEqual(C.WS["outputs"], {"5": {"videos": [1]}})
        C._ws_handle({"type": "execution_cached", "data": {"nodes": ["1", "2"]}})
        self.assertEqual(C.WS["done"], {"1", "2", "3"})
        C._ws_handle({"type": "execution_error", "data": {"exception_type": "OOM", "exception_message": "x" * 400}})
        self.assertTrue(C.WS["error"].startswith("OOM: x") and len(C.WS["error"]) == 305)
        before = C.WS["events"]
        C._ws_handle({"type": "progress", "data": {"prompt_id": "other", "value": 99}})   # another prompt: ignored
        self.assertEqual((C.WS["events"], C.WS["value"]), (before, 0))                    # 0 since node 5 started
        C._ws_handle({"type": "executing", "data": {"node": None}})                       # end of the prompt
        self.assertEqual(C.WS["node"], "5")

    def test_ws_main_reads_messages_until_closed(self):
        import asyncio

        class Msg:
            def __init__(self, t, data=""):
                self.type, self.data = t, data

        TEXT, CLOSED, ERROR = "text", "closed", "error"
        msgs = [Msg(TEXT, json.dumps({"type": "progress", "data": {"value": 2, "max": 4}})), Msg(TEXT, "{broken"), Msg(CLOSED)]

        class WS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def __aiter__(self):
                self.i = iter(msgs)
                return self

            async def __anext__(self):
                try:
                    return next(self.i)
                except StopIteration:
                    raise StopAsyncIteration

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            def ws_connect(self, url, heartbeat):
                C.WS["stop"] = True                           # one connection, then the loop ends
                return WS()

        fake = mock.Mock(ClientSession=Session, WSMsgType=mock.Mock(TEXT=TEXT, CLOSED=CLOSED, ERROR=ERROR))
        C.ws_reset(None)
        C.WS["stop"] = False
        C.SRV.update(proc=FakeProc(), port=8189)
        with mock.patch.dict(sys.modules, {"aiohttp": fake}), mock.patch.object(C.asyncio, "sleep", new=mock.AsyncMock()):
            asyncio.run(C._ws_main(8189))
        self.assertEqual((C.WS["value"], C.WS["max"], C.WS["connected"]), (2, 4, False))

    def test_start_ws_runs_a_thread(self):
        with mock.patch.object(C.threading, "Thread") as th:
            C.start_ws(8189)
        th.return_value.start.assert_called_once()
        self.assertFalse(C.WS["stop"])


class TestProcessControl(StateCase):
    def test_split_args(self):
        self.assertEqual(C.split_args('--a 1  --out "D:\\my out" \'x y\' ""'), ["--a", "1", "--out", "D:\\my out", "x y", ""])
        self.assertEqual(C.split_args(None), [])
        self.assertEqual(C.split_args("--p C:\\x\\y"), ["--p", "C:\\x\\y"])

    def test_kill_tree_and_stop(self):
        child, pr = mock.Mock(), mock.Mock()
        child.kill.side_effect = C.psutil.NoSuchProcess(1)
        pr.children.return_value = [child]
        with mock.patch.object(C.psutil, "Process", return_value=pr):
            C.kill_tree(FakeProc())
        pr.kill.assert_called_once()
        with mock.patch.object(C.psutil, "Process", side_effect=C.psutil.AccessDenied()):
            C.kill_tree(FakeProc())
        p = FakeProc()
        C.SRV.update(proc=p, startup_s=3, since=1)
        with mock.patch.object(C, "kill_tree") as kt:
            C.stop_server()
        kt.assert_called_once_with(p)
        self.assertTrue(p.waited)
        self.assertEqual((C.SRV["proc"], C.SRV["since"], C.WS["stop"]), (None, None, True))

    def test_is_ours(self):
        venv_exe = os.path.join(C.ROOT, "venv", "Scripts", "python.exe")
        self.assertTrue(C._is_ours(mock.Mock(exe=mock.Mock(return_value=venv_exe))))
        self.assertTrue(C._is_ours(mock.Mock(exe=mock.Mock(return_value="C:\\Python\\python.exe"), cwd=mock.Mock(return_value=C.COMFY))))
        self.assertFalse(C._is_ours(mock.Mock(exe=mock.Mock(return_value="C:\\other.exe"), cwd=mock.Mock(return_value="C:\\"))))
        self.assertFalse(C._is_ours(mock.Mock(exe=mock.Mock(side_effect=C.psutil.AccessDenied()))))

    def test_free_port(self):
        conn = mock.Mock(pid=77, laddr=mock.Mock(port=8189), status="LISTEN")
        with mock.patch.object(C.psutil, "net_connections", return_value=[conn, mock.Mock(laddr=mock.Mock(port=1), status="LISTEN", pid=1)]):
            self.assertEqual(C._listeners(8189), [conn])
        with mock.patch.object(C, "_listeners", return_value=[]):
            C.free_port(8189)
        foreign = mock.Mock(exe=mock.Mock(return_value="C:\\nginx.exe"))
        with mock.patch.object(C, "_listeners", return_value=[conn]), mock.patch.object(C.psutil, "Process", return_value=foreign), \
                mock.patch.object(C, "_is_ours", return_value=False):
            with self.assertRaises(C.Msg) as cm:
                C.free_port(8189)
        self.assertEqual(cm.exception.key, "err.port_foreign")
        foreign.kill.assert_not_called()
        ours = mock.Mock()
        ours.kill.side_effect = C.psutil.NoSuchProcess(77)
        with mock.patch.object(C, "_listeners", side_effect=[[conn], []]), mock.patch.object(C.psutil, "Process", return_value=ours), \
                mock.patch.object(C, "_is_ours", return_value=True), mock.patch.object(C.time, "sleep"):
            C.free_port(8189)
        ours.kill.assert_called_once()
        clock = iter([0, 31, 31])
        with mock.patch.object(C, "_listeners", return_value=[conn]), mock.patch.object(C.psutil, "Process", return_value=mock.Mock()), \
                mock.patch.object(C, "_is_ours", return_value=True), mock.patch.object(C.time, "time", side_effect=lambda: next(clock)):
            with self.assertRaises(C.Msg) as cm:
                C.free_port(8189)
        self.assertEqual(cm.exception.key, "err.port_busy")

    def test_listener_of_another_user_is_foreign(self):
        """Linux hides the pid of sockets owned by other users: such a port must not look free or ours."""
        hidden = mock.Mock(pid=None, laddr=mock.Mock(port=8189), status="LISTEN")
        with mock.patch.object(C.psutil, "net_connections", return_value=[hidden]):
            self.assertEqual(C._listeners(8189), [hidden])
        with mock.patch.object(C, "_listeners", return_value=[hidden]), mock.patch.object(C.psutil, "Process") as proc:
            with self.assertRaises(C.Msg) as cm:
                C.free_port(8189)
        self.assertEqual(cm.exception.key, "err.port_foreign")
        proc.assert_not_called()
        with mock.patch.object(C.psutil, "net_connections", side_effect=C.psutil.AccessDenied()):
            self.assertEqual(C._listeners(8189), [])                # no right to look: ComfyUI reports a busy port itself

    def fake_comfy_dir(self):
        d = os.path.join(self.td, "ComfyUI")
        os.makedirs(d)
        open(os.path.join(d, "main.py"), "w").close()
        return d

    def start(self, alive=True, api_side=None, out=None, args="", clock=None):
        comfy = self.fake_comfy_dir()
        proc = FakeProc(alive=alive)
        patches = [mock.patch.object(C, "COMFY", comfy), mock.patch.object(C, "OUT", out or os.path.realpath(os.path.join(comfy, "output"))),
                   mock.patch.object(C, "RESULTS", os.path.join(self.td, "results")), mock.patch.object(C, "stop_server"),
                   mock.patch.object(C, "free_port"), mock.patch.object(C.subprocess, "Popen", return_value=proc),
                   mock.patch.object(C, "api", side_effect=api_side), mock.patch.object(C, "start_ws"),
                   mock.patch.object(C.time, "sleep")]
        if clock:
            patches.append(mock.patch.object(C.time, "time", side_effect=clock))
        ms = [p.start() for p in patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])
        return ms[5], ms[7]

    def test_start_server_happy_path_with_custom_output(self):
        out = os.path.join(self.td, "myout")
        popen, ws = self.start(api_side=[C.Msg("x"), {}], out=out, args='--lowvram --x "a b"')
        C.start_server(8190, '--lowvram --x "a b"')
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[1:], ["main.py", "--port", "8190", "--lowvram", "--x", "a b", "--output-directory", out])
        self.assertTrue(os.path.isdir(out))
        ws.assert_called_once_with(8190)
        self.assertEqual((C.SRV["port"], C.SRV["args"]), (8190, '--lowvram --x "a b"'))
        self.assertTrue(C.SRV["log_file"].endswith(".log"))

    def test_start_server_respects_a_given_output_directory(self):
        popen, _ = self.start(api_side=[{}], out=os.path.join(self.td, "o2"), args="--output-directory=X")
        C.start_server(8190, "--output-directory=X")
        self.assertEqual(popen.call_args.args[0].count("--output-directory"), 0)

    def test_start_server_without_comfyui(self):
        with mock.patch.object(C, "COMFY", os.path.join(self.td, "nothing")):
            with self.assertRaises(C.Msg) as cm:
                C.start_server(8190)
        self.assertEqual(cm.exception.key, "err.comfy_not_found")

    def test_start_server_crash_and_timeout(self):
        self.start(alive=False)
        with mock.patch.object(C, "tail_server_log", return_value="Traceback ..."):
            with self.assertRaises(C.Msg) as cm:
                C.start_server(8190)
        self.assertEqual((cm.exception.key, cm.exception.detail), ("err.start_failed", "Traceback ..."))

    def test_start_server_timeout(self):
        clock = iter([0.0] + [300.0] * 10)
        self.start(api_side=C.Msg("x"), clock=lambda: next(clock))
        with mock.patch.object(C, "stop_server") as stop, self.assertRaises(C.Msg) as cm:
            C.start_server(8190)
        self.assertEqual(cm.exception.key, "err.start_timeout")
        self.assertEqual(stop.call_count, 2)                    # before the start, and again for the one that hangs

    def test_ensure_server(self):
        C.SRV.update(proc=FakeProc(), port=8189, args="--a")
        with mock.patch.object(C, "start_server") as st:
            self.assertFalse(C.ensure_server(8189, "--a"))
            self.assertTrue(C.ensure_server(8189, "--b"))
        st.assert_called_once_with(8189, "--b")

    def test_tail_server_log(self):
        res = os.path.join(self.td, "results")
        os.makedirs(res)
        with mock.patch.object(C, "RESULTS", res):
            C.SRV["log_file"] = ""
            self.assertEqual(C.tail_server_log(), "")
            with open(os.path.join(res, "server_20260101_000000.log"), "w") as f:
                f.write("".join("l%d\n" % i for i in range(40)))
            self.assertEqual(C.tail_server_log(2), "l38\nl39")
            with mock.patch("builtins.open", side_effect=OSError):
                self.assertEqual(C.tail_server_log(), "")

    def test_prepare_for_image_gen(self):
        C.SRV["proc"] = None
        with mock.patch.object(C, "current_resources", return_value={"vram_free": 1, "ram_avail": 1}):
            self.assertEqual(C.prepare_for_image_gen()["action"], "none")
        C.SRV["proc"] = FakeProc()
        roomy = {"vram_free": 20, "ram_avail": 40}
        with mock.patch.object(C, "free_comfy_vram"), mock.patch.object(C, "current_resources", return_value=roomy):
            self.assertEqual(C.prepare_for_image_gen()["action"], "freed")
        tight = {"vram_free": 1, "ram_avail": 1}
        with mock.patch.object(C, "free_comfy_vram"), mock.patch.object(C, "current_resources", return_value=tight), \
                mock.patch.object(C, "stop_server") as stop, mock.patch.object(C.time, "sleep"):
            self.assertEqual(C.prepare_for_image_gen()["action"], "stopped_comfy")
        stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
