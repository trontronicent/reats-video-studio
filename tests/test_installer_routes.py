"""installer/server.py: host and token guards, every route with its probes mocked, static files, the event stream and
the studio launch. RUNNER never starts a real job here and the real .env is never read."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from installer import server as S  # noqa: E402

P, M, A = S.P, S.M, S.actions


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = S.InstallerHTTPServer(("127.0.0.1", 0), S.InstallerHandler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, token=True, host=None, raw=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", host or "127.0.0.1:%d" % self.port)
        if token:
            c.putheader("X-Installer-Token", S.SESSION_TOKEN)
        for k, v in (headers or {}).items():
            c.putheader(k, v)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        if method == "POST":
            c.putheader("Content-Type", "application/json")
            c.putheader("Content-Length", str(len(data)))
        c.endheaders(data if method == "POST" else None)
        r = c.getresponse()
        out = r.read()
        c.close()
        try:
            return r.status, json.loads(out), dict(r.getheaders())
        except ValueError:
            return r.status, out, dict(r.getheaders())


class TestGuards(Base):
    def test_foreign_host_is_refused(self):
        for host in ("evil.example:%d" % self.port, "127.0.0.1:1", "127.0.0.1"):
            with self.subTest(host=host):
                self.assertEqual(self.call("GET", "/api/install/state", host=host)[1]["error"], "forbidden_host")
        self.assertEqual(self.call("GET", "/api/install/state", host="LOCALHOST:%d" % self.port)[0], 200)

    def test_post_needs_the_token_in_header_or_query(self):
        self.assertEqual(self.call("POST", "/api/install/cancel", {}, token=False)[1]["error"], "invalid_session_token")
        with mock.patch.object(S.RUNNER, "cancel", return_value=True):
            self.assertEqual(self.call("POST", "/api/install/cancel?token=" + S.SESSION_TOKEN, {}, token=False)[1], {"ok": True})

    def test_bodies_that_are_not_json_objects_count_as_empty(self):
        with mock.patch.object(P, "probe_port", return_value={"free": True}) as pp:
            for raw in (b"{nope", b"[1,2]", b"\xff\xfe"):
                self.assertEqual(self.call("POST", "/api/probe/port", raw=raw)[0], 200)
        self.assertEqual(pp.call_args.args, (8189,))

    def test_oversized_body_is_not_read(self):
        with mock.patch.object(P, "probe_port", return_value={"free": True}):
            code, _, _ = self.call("POST", "/api/probe/port", raw=b"", headers={})
        self.assertEqual(code, 200)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        # patched before the headers go out: the server may answer before getresponse() is even called
        with mock.patch.object(P, "probe_port", return_value={"free": True}) as pp:
            c.putrequest("POST", "/api/probe/port", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.putheader("X-Installer-Token", S.SESSION_TOKEN)
            c.putheader("Content-Length", str(3 * 1024 * 1024))
            c.endheaders()
            r = c.getresponse()
            self.assertEqual(r.status, 200)
            r.read()
        pp.assert_called_once_with(8189)                     # the 3 MB were never parsed as the request's body
        c.close()


class TestPostRoutes(Base):
    def test_probe_routes(self):
        cases = [
            ("/api/probe/python", {"path": "C:\\py"}, P, "probe_python", ("C:\\py", S.MANIFEST)),
            ("/api/probe/comfyui", {"path": "C:\\c", "port": "bad"}, P, "probe_comfyui", ("C:\\c", 8189, S.MANIFEST)),
            ("/api/probe/comfyui", {"port": 8200}, P, "probe_comfyui", ("", 8200, S.MANIFEST)),
            ("/api/probe/path", {"path": "D:\\x", "warn_non_ascii": 1}, P, "probe_path", ("D:\\x",)),
            ("/api/probe/port", {"port": 9000}, P, "probe_port", (9000,)),
            ("/api/probe/models", {"search_paths": ["a"], "comfy_dir": "c"}, M, "scan_models", (["a"], "c", "", S.MANIFEST)),
            ("/api/probe/hf_token", {"token": "hf_x"}, P, "test_hf_token", ("hf_x",)),
        ]
        for path, body, mod, fn, args in cases:
            with self.subTest(path=path), mock.patch.object(mod, fn, return_value={"ok": 1}) as m:
                code, d, _ = self.call("POST", path, body)
                self.assertEqual((code, d), (200, {"ok": 1}))
                self.assertEqual(m.call_args.args, args)

    def test_browse_and_cuda(self):
        with mock.patch.object(S.PC, "IS_WIN", True), mock.patch.object(S, "_browse_folder_windows", return_value="D:\\picked") as b:
            self.assertEqual(self.call("POST", "/api/browse_folder", {"initial": "D:\\"})[1], {"path": "D:\\picked"})
        b.assert_called_once_with("Select Folder", "D:\\")
        with mock.patch.object(S.RUNNER, "start_cuda_download", return_value={"ok": True}) as d, \
                mock.patch.object(S.RUNNER, "launch_cuda_installer", return_value={"ok": False}) as la:
            self.assertEqual(self.call("POST", "/api/cuda/download", {})[1], {"ok": True})
            self.assertEqual(self.call("POST", "/api/cuda/launch", {})[1], {"ok": False})
        d.assert_called_once()
        la.assert_called_once()

    def test_validate_and_start_use_the_saved_token(self):
        env = ({"HF_TOKEN": "hf_saved"}, [], True)
        ok = {"ok": True, "errors": [], "warnings": []}
        with mock.patch.object(S.envfile, "read_env_file", return_value=env), \
                mock.patch.object(A, "validate_install_request", return_value=ok) as val, \
                mock.patch.object(S.RUNNER, "start_pipeline", return_value={"ok": True, "job": 1}) as start:
            self.assertEqual(self.call("POST", "/api/install/validate", {"mode": "fresh"})[1], ok)
            self.assertTrue(val.call_args.kwargs["has_saved_hf_token"])
            self.assertEqual(self.call("POST", "/api/install/start", {"mode": "fresh"})[1], {"ok": True, "job": 1})
            self.assertEqual(start.call_args.args[0]["hf_token"], "hf_saved")
            self.call("POST", "/api/install/start", {"mode": "fresh", "clear_hf_token": True})
            self.assertNotIn("hf_token", start.call_args.args[0])

    def test_start_refuses_an_invalid_request(self):
        bad = {"ok": False, "errors": [{"key": "val.x"}], "warnings": []}
        with mock.patch.object(S.envfile, "read_env_file", return_value=({}, [], False)), \
                mock.patch.object(A, "validate_install_request", return_value=bad), \
                mock.patch.object(S.RUNNER, "start_pipeline") as start:
            code, d, _ = self.call("POST", "/api/install/start", {})
        self.assertEqual((code, d["validation"]), (400, bad))
        start.assert_not_called()

    def test_bye_launch_unknown_and_errors(self):
        with mock.patch.object(S.LIFE, "goodbye") as bye:
            self.assertEqual(self.call("POST", "/api/bye?client=" + "c" * 100, {})[0], 200)
        bye.assert_called_once_with("c" * 64)
        with mock.patch.object(S, "_launch_video_studio", return_value={"ok": True, "url": "u"}):
            self.assertEqual(self.call("POST", "/api/studio/launch", {})[1]["url"], "u")
        self.assertEqual(self.call("POST", "/api/nowhere", {})[1]["error"], "unknown_endpoint")
        with mock.patch.object(P, "probe_port", side_effect=RuntimeError("boom")), mock.patch.object(S.RUNNER, "log"):
            code, d, _ = self.call("POST", "/api/probe/port", {})
        self.assertEqual((code, d["ok"]), (500, False))


class TestGetRoutes(Base):
    def probes(self):
        return mock.patch.multiple(P, probe_gpu_and_cuda=mock.Mock(return_value={"name": "RTX"}), probe_tools=mock.Mock(return_value={}),
                                   discover_venvs=mock.Mock(return_value=[]), discover_comfyui=mock.Mock(return_value=[]),
                                   probe_ram_and_os=mock.Mock(return_value={"ram": 64}), probe_cpu=mock.Mock(return_value={}),
                                   evaluate_requirements=mock.Mock(return_value={"ok": True}))

    def test_bootstrap_masks_and_repairs_ports(self):
        env = ({"HF_TOKEN": "hf_abcdefghijkl", "COMFYUI_PORT": "nope", "STUDIO_PORT": "8190"}, [], True)
        with self.probes(), mock.patch.object(S.envfile, "read_env_file", return_value=env):
            d = self.call("GET", "/api/bootstrap")[1]
        self.assertTrue(d["has_hf_token"])
        self.assertNotIn("hf_abcdefghijkl", json.dumps(d))
        self.assertEqual(d["existing_env"]["COMFYUI_PORT"], str(S.MANIFEST["ports"]["comfyui_default"]))
        self.assertTrue(any("COMFYUI_PORT" in w for w in d["env_warnings"]))
        self.assertIn("schema", d["cleanup"])

    def test_probe_system_and_state(self):
        with self.probes():
            d = self.call("GET", "/api/probe/system")[1]
        self.assertEqual((d["gpu"]["name"], d["requirements"]), ("RTX", {"ok": True}))
        self.assertIn("status", self.call("GET", "/api/install/state")[1])
        with mock.patch.object(S.RUNNER, "snapshot", side_effect=RuntimeError("x")), mock.patch.object(S.RUNNER, "log"):
            self.assertEqual(self.call("GET", "/api/install/state")[0], 500)

    def test_static_files(self):
        code, body, h = self.call("GET", "/")
        self.assertEqual((code, h["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn(S.SESSION_TOKEN.encode(), body)
        for path, ctype in (("/installer.js", "application/javascript; charset=utf-8"), ("/installer.css", "text/css; charset=utf-8"),
                            ("/i18n/de.json", "application/json; charset=utf-8"), ("/logo.svg", "image/svg+xml")):
            with self.subTest(path=path):
                code, _, h = self.call("GET", path)
                self.assertEqual((code, h["Content-Type"]), (200, ctype))
        self.assertEqual(self.call("GET", "/nope.js")[0], 404)
        self.assertEqual(self.call("GET", "/..%2F..%2Fserver.py".replace("%2F", "/"))[0], 403)

    def test_event_stream_sends_the_state_first(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        with mock.patch.object(S.LIFE, "connect") as con, mock.patch.object(S.LIFE, "disconnect") as dis:
            c.putrequest("GET", "/api/events?client=tab1", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.endheaders()
            r = c.getresponse()
            self.assertEqual(r.getheader("Content-Type"), "text/event-stream; charset=utf-8")
            first = r.fp.readline()
            self.assertEqual(first, b"event: state\n")
            r.close()
            c.close()
            con.assert_called_once_with("tab1")
            for _ in range(100):                                   # the server notices the closed socket on its next write
                if dis.called:
                    break
                threading.Event().wait(0.05)


class TestHelpers(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_inst_")

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_text_and_texts(self):
        self.assertEqual(S._text({}, "a", "d"), "d")
        self.assertEqual(S._texts({}, "a"), [])
        with self.assertRaises(S.BadRequest):
            S._text({"a": 1}, "a")
        with self.assertRaises(S.BadRequest):
            S._texts({"a": ["x", 2]}, "a")

    def test_tail(self):
        p = os.path.join(self.td, "l.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("".join("line %d\n" % i for i in range(30)))
        out = S._tail(p, lines=3)
        self.assertEqual(out.split("\n"), ["line 27", "line 28", "line 29"])
        self.assertEqual(S._tail(os.path.join(self.td, "none")), "")

    def test_browse_falls_back_to_powershell(self):
        import subprocess
        with mock.patch.dict(sys.modules, {"tkinter": None}), \
                mock.patch.object(S.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "D:\\Videos\n", "")) as run:
            self.assertEqual(S._browse_folder_windows("Pick 'it'"), os.path.normpath("D:\\Videos"))
        self.assertIn("Pick it", run.call_args.args[0][-1])
        with mock.patch.dict(sys.modules, {"tkinter": None}), \
                mock.patch.object(S.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            self.assertEqual(S._browse_folder_windows(), "")
        with mock.patch.dict(sys.modules, {"tkinter": None}), mock.patch.object(S.subprocess, "run", side_effect=OSError):
            self.assertEqual(S._browse_folder_windows(), "")

    def launch(self, port=None, problem="", popen=None, state="up", py="C:\\py\\python.exe"):
        cfg = {"port": 8190, "url": "http://127.0.0.1:8190/", "python": py}
        return mock.patch.multiple(
            S, launch=mock.Mock(settings=mock.Mock(return_value=cfg), python_problem=mock.Mock(return_value=problem),
                                child_env=mock.Mock(return_value={}), wait_until_up=mock.Mock(return_value=state)),
        ), mock.patch.object(P, "probe_port", return_value=port or {"free": True}), \
            mock.patch.object(S.subprocess, "Popen", **({"side_effect": popen} if popen else {"return_value": mock.Mock(returncode=3)})), \
            mock.patch.object(A, "RUNTIME_DIR", self.td)

    def run_launch(self, **kw):
        a, b, c, d = self.launch(**kw)
        with a, b, c, d:
            return S._launch_video_studio()

    def test_launch_paths(self):
        self.assertEqual(self.run_launch(port={"free": False, "service": "video_studio"})["already_running"], True)
        self.assertEqual(self.run_launch(port={"free": False, "service": "other"}), {"ok": False, "error": "port_busy", "port": 8190})
        self.assertEqual(self.run_launch(problem="python_missing")["error"], "python_missing")
        self.assertEqual(self.run_launch(popen=OSError("denied"))["error"], "python_broken")
        crashed = self.run_launch(state="exited")
        self.assertEqual((crashed["error"], crashed["exit"]), ("studio_crashed", 3))
        self.assertEqual(self.run_launch(state="starting"), {"ok": True, "already_running": False, "starting": True,
                                                              "url": "http://127.0.0.1:8190/"})

    def test_launch_resolves_a_venv_folder(self):
        with mock.patch.object(P, "_resolve_python_exe", return_value="C:\\v\\Scripts\\python.exe") as res:
            out = self.run_launch(py=self.td)
        res.assert_called_with(self.td)
        self.assertTrue(out["ok"])

    def test_stop_with_page(self):
        srv = mock.Mock()
        verdicts = iter(["", "closed"])
        states = iter([{"status": "running"}, {"status": "running"}, {"status": "done"}])
        with mock.patch.object(S.time, "sleep"), mock.patch.object(S.LIFE, "verdict", side_effect=lambda: next(verdicts)), \
                mock.patch.object(S.RUNNER, "snapshot", side_effect=lambda: next(states)), \
                mock.patch.object(S.RUNNER, "cancel") as cancel, mock.patch("builtins.print"):
            S._stop_with_page(srv)
        cancel.assert_called_once()
        srv.shutdown.assert_called_once()

    def test_handle_error_ignores_dropped_connections(self):
        srv = S.InstallerHTTPServer.__new__(S.InstallerHTTPServer)
        with mock.patch.object(S.ThreadingHTTPServer, "handle_error") as base:
            try:
                raise ConnectionResetError()
            except ConnectionResetError:
                srv.handle_error(None, None)
            base.assert_not_called()
            try:
                raise ValueError()
            except ValueError:
                srv.handle_error(None, None)
            base.assert_called_once()


if __name__ == "__main__":
    unittest.main()
