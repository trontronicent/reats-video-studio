"""installer/actions.py: the parts the other installer tests leave out. Error classification, request validation for
every mode, the resumable download against a scripted opener, CUDA download / launch, the pipeline thread, every
pipeline step (venv, packages, requirements, models, health check) and _execute_pipeline. Probes, pip, git and the
network are mocked; files live in temp folders and STUDIO_DIR points there too, so no .env is ever written for real."""
from __future__ import annotations

import email.message
import errno
import io
import json
import os
import queue
import shutil
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import platform_compat as PC  # noqa: E402
from installer import actions as A, probes as P  # noqa: E402

MANIFEST = {
    "ports": {"studio_default": 8190, "comfyui_default": 8189},
    "min_python": [3, 10], "max_python": [3, 12], "recommended_python": "3.12",
    "models": [
        {"id": "ltx", "name": "LTX", "hf_repo": "r/ltx", "hf_file": "ltx.safetensors", "size_gb": 20, "gated": True, "filenames": ["ltx.safetensors"],
         "min_bytes": 10},
        {"id": "local", "name": "Local only"},
        {"id": A.GEMMA_ID, "name": "Gemma", "hf_repo": "r/g", "hf_file": "g.safetensors", "size_gb": 10},
        {"id": "flux", "name": "Flux", "hf_repo": "r/flux", "storage": "hf_cache", "hf_ignore": ["*.md"]},
        {"id": "klein", "name": "Klein", "hf_repo": "Comfy-Org/K", "hf_file": "split_files/diffusion_models/k.safetensors",
         "comfy_subdir": "diffusion_models", "filenames": ["k.safetensors"], "min_bytes": 3,
         "convert_from": {"hf_repo": "bfl/K", "part": "transformer"}},
    ],
    "comfyui": {"repo_url": "https://github.com/c/ComfyUI", "custom_nodes": [{"id": "n1", "name": "Node1", "dir_name": "node1", "repo_url": "https://x/n1"},
                                                                              {"id": "n2", "name": "Node2", "dir_name": "node2", "repo_url": "https://x/n2"}]},
    "cuda_wheels": [{"id": "cu128", "index_url": "https://wheels/cu128"}],
    "cuda_downloads": {"toolkit_direct_win11": "https://nvidia/cuda_12.exe?x=1"},
    "python_packages": {"core": [{"pip": "numpy"}, {"pip": "av", "optional_if_tool": "ffmpeg"}], "image_and_faceswap": [{"pip": "onnx"}, {"pip": "onnxruntime-gpu"}]},
}


class Case(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_act_")
        self.addCleanup(shutil.rmtree, self.td, True)
        self.studio = self.p("studio")
        os.makedirs(self.studio)
        for name, val in (("LOG_FILE", self.p("installer.log")), ("STUDIO_DIR", self.studio), ("DOWNLOADS_DIR", self.p("downloads"))):
            self.patch(A, name, val)
        self.r = A.JobRunner()
        self.r._cancel.wait = lambda t=None: False           # no real back-off between download attempts

    def p(self, *parts):
        return os.path.join(self.td, *parts)

    def patch(self, obj, name, *a, **kw):
        pt = mock.patch.object(obj, name, *a, **kw)
        m = pt.start()
        self.addCleanup(pt.stop)
        return m

    def mkfile(self, *parts, data=b"x"):
        f = self.p(*parts)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(data)
        return f

    def ms(self):
        return [m["key"] for m in self.r.state["milestones"]]


# ---------------------------------------------------------------- errors and small helpers
class TestHelpers(Case):
    def test_classify(self):
        hdrs = email.message.Message()
        cases = [(A.CancelledError("x"), "cancelled"), (urllib.error.HTTPError("u", 401, "no", hdrs, None), "hf_auth_required"),
                 (PermissionError("x"), "file_locked"), (OSError(errno.ENOSPC, "full"), "disk_full"), ("[WinError 32] being used by another process", "file_locked"),
                 (urllib.error.URLError("weird"), "network_error"), (TimeoutError("weird"), "network_error"), ("Git is required to install X", "git_missing"),
                 ("something odd", "unexpected"), (A.make_error("pip_failed"), "pip_failed")]
        for err, code in cases:
            with self.subTest(err=err):
                self.assertEqual(A.classify_error(err)["error_code"], code)

    def test_ports_paths(self):
        self.assertEqual([A.parse_port(v, 8190) for v in (None, "", True, "abc", "80", " 8300 ")], [8190, 8190, None, None, None, 8300])
        with mock.patch.object(PC, "IS_WIN", True):
            self.assertTrue(A.is_full_path('"C:\\x"'))
            self.assertFalse(A.is_full_path("x\\y"))
        with mock.patch.object(PC, "IS_WIN", False):
            self.assertTrue(A.is_full_path('"/home/x"'))
            self.assertFalse(A.is_full_path("x/y"))
        with mock.patch.object(A.os, "scandir", side_effect=OSError("denied")):
            self.assertTrue(A._non_empty_dir(self.td))          # unreadable counts as "has something in it"

    def test_wrong_python(self):
        with mock.patch.object(P, "_run", return_value=(0, "@@ver 3.14\n", "")):
            self.assertEqual(A._wrong_python("py", MANIFEST), "3.14")
        with mock.patch.object(P, "_run", return_value=(0, "@@ver 3.12\n", "")):
            self.assertEqual(A._wrong_python("py", {}), "")
        with mock.patch.object(P, "_run", return_value=(1, "", "")):
            self.assertEqual(A._wrong_python("py", MANIFEST), "")

    def test_recreate_target(self):
        venv = self.p("v")
        self.mkfile("v", "pyvenv.cfg")
        with mock.patch.object(P, "venv_root", return_value=""), mock.patch.object(P, "_resolve_python_exe", return_value=""):
            self.assertEqual(A.recreate_target({"venv_action": "existing", "python_path": venv}), (os.path.abspath(venv), ""))
            self.assertEqual(A.recreate_target({"venv_action": "existing", "python_path": self.p("nothing")}), ("", "val.recreate_not_venv"))
        self.mkfile("full", "data.txt")
        self.assertEqual(A.recreate_target({"venv_dir": self.p("full")}), ("", "val.recreate_not_venv"))
        self.patch(A, "STUDIO_DIR", os.path.join(venv, "studio"))
        self.assertEqual(A.recreate_target({"venv_dir": venv}), ("", "val.recreate_in_use"))

    def test_no_auth_leak_on_redirect(self):
        h = A._NoAuthLeak()
        req = urllib.request.Request("https://huggingface.co/a", headers={"Authorization": "Bearer t"})
        new = h.redirect_request(req, None, 302, "Found", {}, "https://cdn.example/a")
        self.assertFalse(new.has_header("Authorization"))
        new = h.redirect_request(req, None, 302, "Found", {}, "https://huggingface.co/b")
        self.assertTrue(new.has_header("Authorization"))

    def test_force_rmtree_and_kill_tree(self):
        f = self.mkfile("ro", "f.txt")
        os.chmod(f, stat.S_IREAD)
        A._force_rmtree(self.p("ro"))
        self.assertFalse(os.path.exists(self.p("ro")))
        A._force_rmtree(self.p("never"))
        proc = mock.MagicMock(pid=5)
        proc.poll.return_value = None
        proc.kill.side_effect = OSError("gone")
        with mock.patch.object(PC, "IS_WIN", True), mock.patch.object(A.subprocess, "run", side_effect=OSError("no taskkill")) as run:
            A._kill_tree(proc)
        run.assert_called_once()
        proc.kill.assert_called_once()


# ---------------------------------------------------------------- runner basics
class TestRunner(Case):
    def test_subscribers_and_full_queue(self):
        q = self.r.subscribe()
        small: queue.Queue[str] = queue.Queue(maxsize=1)
        self.r.subscribers.append(small)
        self.r.log("one")
        self.r.log("two")
        self.assertIn("two", small.get_nowait())                # the oldest message made room
        self.assertEqual(q.qsize(), 2)
        self.r.unsubscribe(q)
        self.r.unsubscribe(q)
        self.assertEqual(self.r.subscribers, [small])
        with open(A.LOG_FILE, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 2)

    def test_log_survives_unwritable_file(self):
        self.patch(A, "LOG_FILE", self.td)                     # a folder: open() fails
        self.r.log("x")
        self.assertTrue(self.r.logs[-1].endswith("x"))

    def test_cancel_kills_active_process(self):
        self.r._active_proc = "proc"
        with mock.patch.object(A, "_kill_tree") as kt:
            self.assertTrue(self.r.cancel())
        kt.assert_called_once_with("proc")
        with self.assertRaises(A.CancelledError):
            self.r.check_cancelled()

    def test_run_cmd_real_process(self):
        rc = self.r.run_cmd([sys.executable, "-c", "import time; time.sleep(0.5); print('hello'); print(); print('hf_x')"], env={"X": "1"})
        self.assertEqual(rc, 0)
        self.assertTrue(any(l.endswith("hello") for l in self.r.logs))
        self.r.run_cmd([sys.executable, "-c", "pass", "hf_secret"])
        self.assertTrue(any("***" in l and "hf_secret" not in l for l in self.r.logs))
        with self.assertRaises(A.InstallerError) as cm:
            self.r.run_checked([sys.executable, "-c", "import sys; print('No space left on device'); sys.exit(3)"], "pip_failed", "thing")
        self.assertEqual((cm.exception.code, cm.exception.params["exit"]), ("disk_full", 3))

    def test_run_cmd_sets_patient_download_defaults_but_keeps_own_values(self):
        code = "import os; print('ENV', os.environ['UV_CONCURRENT_DOWNLOADS'], os.environ['UV_HTTP_TIMEOUT'], os.environ['PIP_DEFAULT_TIMEOUT'])"
        with mock.patch.dict(os.environ, {"UV_HTTP_TIMEOUT": "900"}):
            os.environ.pop("UV_CONCURRENT_DOWNLOADS", None); os.environ.pop("PIP_DEFAULT_TIMEOUT", None)
            self.assertEqual(self.r.run_cmd([sys.executable, "-c", code]), 0)
        self.assertTrue(any(l.endswith("ENV 4 900 120") for l in self.r.logs), list(self.r.logs)[-3:])

    def test_run_cmd_closes_the_pipe(self):
        procs = []
        real = A.subprocess.Popen

        def spy(*a, **kw):
            procs.append(real(*a, **kw))
            return procs[-1]
        with mock.patch.object(A.subprocess, "Popen", side_effect=spy):
            self.r.run_cmd([sys.executable, "-c", "print('x')"])
        self.assertTrue(procs[0].stdout.closed)


# ---------------------------------------------------------------- download_file_resumable
class Resp:
    def __init__(self, body=b"", status=200, ctype="application/octet-stream", length=None, crange=None):
        self.buf, self.status = io.BytesIO(body), status
        self.headers = email.message.Message()
        self.headers["Content-Type"] = ctype
        self.headers["Content-Length"] = str(len(body)) if length is None else length
        if crange:
            self.headers["Content-Range"] = crange

    def read(self, n):
        return self.buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, crange=None):
    h = email.message.Message()
    if crange:
        h["Content-Range"] = crange
    return urllib.error.HTTPError("https://x", code, "err", h, None)


class TestDownload(Case):
    def script(self, *answers):
        self.reqs = []
        it = iter(answers)

        class Opener:
            def open(o, req, timeout=None):
                self.reqs.append(req)
                a = next(it)
                if isinstance(a, BaseException):
                    raise a
                return a
        self.patch(A.urllib.request, "build_opener", return_value=Opener())

    def dl(self, **kw):
        return self.r.download_file_resumable("https://x/f.bin", self.p("f.bin"), **kw)

    def read(self):
        with open(self.p("f.bin"), "rb") as f:
            return f.read()

    def test_plain_and_progress(self):
        self.script(Resp(b"0123456789"))
        prog = []
        self.assertEqual(self.dl(on_progress=lambda d, t, s: prog.append((d, t))), self.p("f.bin"))
        self.assertEqual((self.read(), prog[-1]), (b"0123456789", (10, 10)))
        self.assertFalse(os.path.exists(self.p("f.bin.part")))

    def test_resume(self):
        for crange, total in (("bytes 4-9/10", 10), ("bytes 4-9/*", 10)):
            with self.subTest(crange=crange):
                self.mkfile("f.bin.part", data=b"0123")
                self.script(Resp(b"456789", status=206, crange=crange))
                self.dl()
                self.assertEqual(self.read(), b"0123456789")
                self.assertEqual(self.reqs[0].get_header("Range"), "bytes=4-")

    def test_resume_at_wrong_position_starts_over(self):
        self.mkfile("f.bin.part", data=b"0123")
        self.script(Resp(b"xx", status=206, crange="bytes 0-1/2"), Resp(b"abc"))
        self.dl()
        self.assertEqual(self.read(), b"abc")
        self.assertFalse(self.reqs[1].has_header("Range"))

    def test_refusals(self):
        for resp, code in ((Resp(b"<html>", ctype="text/html"), "download_invalid"), (Resp(b"x", length="abc"), "download_invalid"),
                           (Resp(b"<html>login</html>"), "download_invalid"), (http_error(401), "hf_auth_required"),
                           (http_error(404), "download_not_found")):
            with self.subTest(code=code, resp=resp):
                self.script(resp)
                with self.assertRaises(A.InstallerError) as cm:
                    self.dl()
                self.assertEqual(cm.exception.code, code)
                self.assertFalse(os.path.exists(self.p("f.bin.part")))

    def test_short_and_long_bodies(self):
        self.script(Resp(b"12345", length="10"))
        with self.assertRaises(A.InstallerError) as cm:
            self.dl(retries=1)
        self.assertEqual(cm.exception.code, "download_incomplete")
        self.assertTrue(os.path.exists(self.p("f.bin.part")))         # kept for a resume
        self.script(Resp(b"12345", length="3"), Resp(b"abc"))
        self.dl(retries=2)
        self.assertEqual(self.read(), b"abc")

    def test_416(self):
        self.mkfile("f.bin.part", data=b"done")
        self.script(http_error(416, "bytes */4"))
        self.dl()
        self.assertEqual(self.read(), b"done")
        self.mkfile("f.bin.part", data=b"done")
        self.script(http_error(416, "bytes */99"), Resp(b"fresh"))
        self.dl()
        self.assertEqual(self.read(), b"fresh")

    def test_network_errors(self):
        self.script(urllib.error.URLError("reset"), urllib.error.URLError("reset"))
        with self.assertRaises(urllib.error.URLError):
            self.dl(retries=2)
        self.assertTrue(any("attempt 1/2" in l for l in self.r.logs))
        self.script(OSError(errno.ENOSPC, "disk full"))
        with self.assertRaises(OSError):
            self.dl()
        with self.assertRaises(A.InstallerError) as cm:
            self.dl(retries=0)
        self.assertEqual(cm.exception.code, "download_incomplete")

    def test_cancel_keeps_part_file(self):
        class Slow(Resp):
            def read(s, n):
                self.r._cancel.set()
                return b"x"
        self.script(Slow(b"", length="10"))
        with self.assertRaises(A.CancelledError):
            self.dl()
        self.assertTrue(os.path.exists(self.p("f.bin.part")))


# ---------------------------------------------------------------- CUDA download / launch, pipeline thread
class TestJobs(Case):
    def join(self):
        self.r._thread.join(10)
        self.assertFalse(self.r._thread.is_alive())

    @mock.patch.object(PC, "IS_WIN", True)             # Linux answers windows_only (test_installer_linux)
    def test_cuda_download(self):
        self.assertEqual(self.r.start_cuda_download({}), {"ok": False, "error": "no_cuda_url"})

        def fake(url, dest, on_progress, min_bytes):
            on_progress(5 * 2 ** 20, 10 * 2 ** 20, 2 ** 20)
            on_progress(5 * 2 ** 20, 0, 2 ** 20)
            open(dest, "wb").close() if os.path.isdir(os.path.dirname(dest)) else None
            return dest
        with mock.patch.object(self.r, "download_file_resumable", side_effect=fake):
            self.assertEqual(self.r.start_cuda_download(MANIFEST), {"ok": True})
            self.join()
        self.assertEqual(self.r.state["status"], "done")
        self.assertTrue(self.r.cuda_download_path.endswith("cuda_12.exe"))
        for exc, status in ((A.CancelledError("x"), "cancelled"), (RuntimeError("net"), "error")):
            with mock.patch.object(self.r, "download_file_resumable", side_effect=exc):
                self.r.start_cuda_download(MANIFEST)
                self.join()
            self.assertEqual(self.r.state["status"], status)
        self.r.state["status"] = "running"
        self.assertEqual(self.r.start_cuda_download(MANIFEST)["error"], "job_already_running")

    @mock.patch.object(PC, "IS_WIN", True)
    def test_launch_cuda_installer(self):
        self.assertEqual(self.r.launch_cuda_installer()["error"], "installer_not_downloaded")
        self.r.cuda_download_path = self.mkfile("cuda.exe")
        with mock.patch.object(A.os, "startfile", create=True) as sf:
            self.assertTrue(self.r.launch_cuda_installer()["ok"])
        sf.assert_called_once()
        with mock.patch.object(A.os, "startfile", side_effect=OSError("uac"), create=True):
            self.assertEqual(self.r.launch_cuda_installer(), {"ok": False, "error": "uac"})

    def test_start_pipeline(self):
        self.patch(self.r, "_plan_steps", return_value=[])
        for effect, status, key in (({"x": 1}, "done", "ms.pipeline_done"), (A.CancelledError("x"), "cancelled", "ms.pipeline_cancelled"),
                                    (RuntimeError("boom"), "error", "ms.pipeline_error")):
            with self.subTest(status=status), mock.patch.object(self.r, "_execute_pipeline", **({"side_effect": effect} if isinstance(effect, BaseException) else {"return_value": effect})):
                self.assertTrue(self.r.start_pipeline({"mode": "config_only"}, MANIFEST)["ok"])
                self.join()
                self.assertEqual(self.r.state["status"], status)
                self.assertEqual(self.ms()[-1], key)
        self.r.state["status"] = "running"
        self.assertEqual(self.r.start_pipeline({}, MANIFEST)["error"], "job_already_running")

    def test_fail_marks_running_step(self):
        self.r._begin("fresh", [{"id": "venv", "status": "running"}])
        self.r.state["current_step"] = "venv"
        self.r._fail(RuntimeError(""))
        self.assertEqual(self.r.state["steps"][0]["status"], "error")
        self.assertEqual(self.r.state["steps"][0]["detail"], "unexpected")

    def test_plan_steps(self):
        self.patch(A, "_pipeline_comfy_dir", return_value=self.p("comfy"))
        self.patch(A, "_is_comfy", return_value=True)
        self.patch(A, "_node_ids", return_value=["n1"])
        ids = [s["id"] for s in self.r._plan_steps({"download_models": ["ltx"]}, "fresh")]
        self.assertEqual(ids, ["venv", "packages", "comfyui", "nodes", "models", "config", "verify"])
        A._node_ids.return_value = []
        A._is_comfy.return_value = False
        self.assertEqual([s["id"] for s in self.r._plan_steps({}, "config_only")], ["config", "verify"])

    def test_node_ids(self):
        comfy = self.p("comfy")
        self.mkfile("comfy", "custom_nodes", "node2", "x.py")
        with mock.patch.object(P, "load_manifest", return_value=MANIFEST):
            self.assertEqual(A._node_ids({"install_custom_nodes": ["n1"]}, "fresh", comfy), ["n1", "n2"])
            self.assertEqual(A._node_ids({"install_custom_nodes": ["n1"]}, "repair_venv", comfy), ["n2"])
            self.assertEqual(A._node_ids({"install_custom_nodes": ["n1"]}, "config_only", comfy), [])


# ---------------------------------------------------------------- validation
class TestValidate(Case):
    def setUp(self):
        super().setUp()
        self.comfy = self.p("comfy")
        os.makedirs(self.comfy)
        self.m = {}
        for name, kw in (("probe_port", {"return_value": {"free": True}}),
                         ("probe_path", {"side_effect": lambda path, **k: {"writable": True, "free_gb": 500.0, "path": path, "valid": True, "warnings": []}}),
                         ("_resolve_python_exe", {"side_effect": lambda x: x or ""}), ("probe_python", {"return_value": {"ok": True, "path": "py"}}),
                         ("resolve_comfy_dir", {"side_effect": lambda x: x}), ("probe_comfyui", {"return_value": {"exists": True, "port": {"free": True}}}),
                         ("_find_bin", {"return_value": "git.exe"})):
            self.m[name] = self.patch(P, name, **kw)
        self.patch(A.modelpaths, "gemma_encoders", return_value=["g.safetensors"])
        self.patch(A, "_runs", return_value=True)

    def v(self, **cfg):
        base = {"mode": "config_only", "comfy_dir": self.comfy}
        r = A.validate_install_request({**base, **cfg}, MANIFEST, has_saved_hf_token=cfg.pop("_saved", False) if "_saved" in cfg else False)
        return [e["key"] for e in r["errors"]], [w["key"] for w in r["warnings"]]

    def test_request_shape(self):
        for cfg in ({"venv_dir": 5}, {"download_models": "x"}, {"download_models": [1]}, {"venv_action": "x"}, {"comfy_action": "x"},
                    {"cleanup": {"uploads_days": -5}}, {"mode": "nope"}):
            with self.subTest(cfg=cfg):
                self.assertEqual(self.v(**cfg)[0], ["val.bad_request"])

    def test_ports(self):
        self.assertEqual(self.v(studio_port="x", comfy_port="80")[0], ["val.port_invalid", "val.port_invalid"])
        self.assertEqual(self.v(studio_port=8300, comfy_port=8300)[0], ["val.same_port"])
        self.m["probe_port"].return_value = {"free": False, "service": "comfyui"}
        self.assertEqual(self.v()[0], ["val.studio_port_busy"])
        self.m["probe_port"].return_value = {"free": False, "service": "video_studio"}
        self.assertEqual(self.v()[0], [])

    def test_output_dir(self):
        self.assertEqual(self.v(output_dir="rel")[0], ["val.path_invalid", "val.out_not_writable"])
        self.m["probe_path"].side_effect = lambda path, **k: {"writable": False}
        self.assertEqual(self.v(output_dir=self.p("o"))[0], ["val.out_not_writable"])
        self.m["probe_path"].side_effect = lambda path, **k: {"writable": True, "free_gb": 2.0, "drive": "D:"}
        self.assertEqual(self.v(output_dir=self.p("o"))[1], ["val.out_low_space"])

    def test_recreate(self):
        with mock.patch.object(A, "recreate_target", return_value=("", "val.recreate_in_use")):
            self.assertEqual(self.v(mode="repair_venv", recreate_venv=True)[0], ["val.recreate_in_use"])
        with mock.patch.object(A, "recreate_target", return_value=("/v", "")):
            self.assertEqual(self.v(mode="repair_venv", recreate_venv=True)[1], ["val.venv_recreate"])

    def test_create_venv(self):
        fresh = dict(mode="repair_venv", venv_action="create")
        self.assertEqual(self.v(venv_dir="rel", **fresh)[0], ["val.path_invalid"])
        self.mkfile("vfile")
        self.assertEqual(self.v(venv_dir=self.p("vfile"), **fresh)[0], ["val.venv_not_writable"])
        self.mkfile("full", "a.txt")
        self.assertEqual(self.v(venv_dir=self.p("full"), **fresh)[0], ["val.venv_dir_not_empty"])
        self.mkfile("venv", "pyvenv.cfg")
        A._runs.return_value = False
        self.assertEqual(self.v(venv_dir=self.p("venv"), **fresh)[0], ["val.venv_broken"])
        A._runs.return_value = True
        with mock.patch.object(A, "_wrong_python", return_value="3.14"):
            self.assertEqual(self.v(venv_dir=self.p("venv"), **fresh)[0], ["val.venv_wrong_python"])
        with mock.patch.object(A, "_wrong_python", return_value=""):
            self.assertEqual(self.v(venv_dir=self.p("venv"), **fresh)[1], ["val.venv_reuse"])
        self.m["probe_path"].side_effect = lambda path, **k: {"writable": True, "path": path, "warnings": ["non_ascii_path", "path_too_long"]}
        self.assertEqual(self.v(venv_dir=self.p("new"), **fresh)[1], ["val.non_ascii_path", "val.path_too_long"])

    def test_existing_venv(self):
        ex = dict(mode="repair_venv", venv_action="existing")
        self.assertEqual(self.v(python_path="", **ex)[0], ["val.python_missing"])
        self.m["probe_python"].return_value = {"ok": False, "error": "too new"}
        self.assertEqual(self.v(python_path="py", **ex)[0], ["val.python_incompatible"])
        self.m["probe_python"].return_value = {"ok": True, "path": "py", "conflicts": [{"code": "x"}]}
        self.assertEqual(self.v(python_path="py", **ex)[1], ["val.existing_venv_modify", "val.existing_venv_conflicts"])
        self.m["probe_python"].return_value = {"ok": True, "path": "py", "missing_core": ["av"]}
        self.assertEqual(self.v(python_path="py", mode="fresh", venv_action="existing", venv_readonly=True, comfy_dir=self.comfy)[1],
                         ["val.readonly_missing_core"])

    def test_python_for_other_modes(self):
        A._runs.return_value = False
        self.assertEqual(self.v(venv_action="existing", python_path="py")[1], ["val.python_missing"])
        self.assertIn("val.python_missing", self.v(mode="manage_models", venv_action="existing", python_path="py", install_custom_nodes=["n1"])[0])
        errs, warns = self.v(mode="fresh", venv_action="existing", python_path="py", venv_readonly=True, install_custom_nodes=["n1"])
        self.assertIn("val.readonly_skips_reqs", warns)

    def test_comfy(self):
        self.assertEqual(self.v(comfy_dir="")[0], ["val.comfy_not_found"])
        self.assertEqual(self.v(comfy_dir="rel")[0], ["val.path_invalid", "val.comfy_not_found"])
        inst = dict(mode="manage_models", comfy_action="install")
        self.mkfile("cfile")
        self.assertEqual(self.v(comfy_dir=self.p("cfile"), **inst)[0], ["val.comfy_not_writable"])
        self.mkfile("cfull", "x")
        self.assertEqual(self.v(comfy_dir=self.p("cfull"), **inst)[0], ["val.comfy_dir_not_empty"])
        self.m["probe_path"].side_effect = lambda path, **k: {"writable": True, "path": path, "warnings": ["non_ascii_path"]}
        self.m["_find_bin"].return_value = ""
        errs, warns = self.v(comfy_dir=self.p("cnew"), **inst)
        self.assertEqual((errs, warns[0]), (["val.git_required_comfy"], "val.non_ascii_path"))
        self.m["probe_comfyui"].return_value = {"exists": False}
        self.assertEqual(self.v()[0], ["val.comfy_not_found"])
        self.m["probe_comfyui"].return_value = {"exists": True, "missing_native_nodes": ["A", "B"], "port": {"free": False, "service": "x"}}
        self.assertEqual(self.v()[0], ["val.comfy_missing_nodes", "val.comfy_port_busy"])

    def test_custom_nodes(self):
        self.mkfile("comfy", "custom_nodes", "node1")
        errs, _ = self.v(mode="manage_models", install_custom_nodes=["n1", "n2", "zz"])
        self.assertEqual(errs, ["val.node_target_is_file"])
        self.m["_find_bin"].return_value = ""
        self.assertIn("val.git_required_nodes", self.v(mode="manage_models", install_custom_nodes=["n2"])[0])

    def test_search_paths_and_models(self):
        _, warns = self.v(model_search_paths=[self.p("nope"), " "])
        self.assertEqual(warns, ["val.search_path_missing"])
        errs, warns = self.v(mode="manage_models", download_models=["ltx", "local", "zz"])
        self.assertEqual(errs, ["val.bad_request", "val.gated_needs_token"])
        self.assertIn("val.model_local_only", warns)
        self.assertEqual(self.v(mode="manage_models", download_models=["ltx"], hf_token="hf_x")[0], [])
        self.m["probe_path"].side_effect = lambda path, **k: {"valid": True, "free_gb": 5.0, "drive": "C:"}
        self.assertEqual(self.v(mode="manage_models", download_models=[A.GEMMA_ID])[0], ["val.models_disk_full"])
        A.modelpaths.gemma_encoders.return_value = []
        self.assertIn("val.no_gemma", self.v(mode="manage_models")[1])


# ---------------------------------------------------------------- venv and package steps
class TestVenvSteps(Case):
    def test_ensure_pip(self):
        with mock.patch.object(self.r, "run_cmd", return_value=0) as rc:
            self.r._ensure_pip("py")
        self.assertEqual(rc.call_count, 1)
        site = self.p("venv", "Lib", "site-packages")
        self.mkfile("venv", "Lib", "site-packages", "pip", "__init__.py")
        self.mkfile("venv", "Lib", "site-packages", "pip-24.0.dist-info", "METADATA")
        self.mkfile("venv", "Lib", "site-packages", "numpy", "__init__.py")
        self.patch(P, "venv_root", return_value=self.p("venv"))
        with mock.patch.object(self.r, "run_cmd", return_value=1), mock.patch.object(self.r, "run_checked"):
            self.r._ensure_pip("py")
        self.assertEqual(sorted(os.listdir(site)), ["numpy"])          # damaged pip moved aside and removed
        self.mkfile("venv", "Lib", "site-packages", "pip", "__init__.py")
        with mock.patch.object(self.r, "run_cmd", return_value=1), \
                mock.patch.object(self.r, "run_checked", side_effect=A.make_error("pip_failed")), self.assertRaises(A.InstallerError):
            self.r._ensure_pip("py")
        self.assertEqual(sorted(os.listdir(site)), ["numpy", "pip"])   # put back after the failure
        # the layout of a Linux venv
        site = self.p("lvenv", "lib", "python3.12", "site-packages")
        self.mkfile("lvenv", "lib", "python3.12", "site-packages", "pip", "__init__.py")
        self.mkfile("lvenv", "lib", "python3.12", "site-packages", "numpy", "__init__.py")
        with mock.patch.object(P, "venv_root", return_value=self.p("lvenv")), mock.patch.object(self.r, "run_cmd", return_value=1), \
                mock.patch.object(self.r, "run_checked"):
            self.r._ensure_pip("py")
        self.assertEqual(sorted(os.listdir(site)), ["numpy"])

    def test_clone(self):
        target = self.p("ComfyUI")
        with mock.patch.object(P, "_find_bin", return_value=""), self.assertRaises(A.InstallerError) as cm:
            self.r._clone("url", target, "ComfyUI")
        self.assertEqual(cm.exception.code, "git_missing")
        self.patch(P, "_find_bin", return_value="git")
        self.mkfile("ComfyUI", "x")
        with self.assertRaises(A.InstallerError) as cm:
            self.r._clone("url", target, "ComfyUI")
        self.assertEqual(cm.exception.code, "target_not_empty")
        shutil.rmtree(target)
        os.makedirs(target)

        def clone(cmd, code, what):
            os.makedirs(cmd[-1])
            open(os.path.join(cmd[-1], "main.py"), "w").close()
        with mock.patch.object(self.r, "run_checked", side_effect=clone):
            self.r._clone("url", target, "ComfyUI")
        self.assertTrue(os.path.isfile(os.path.join(target, "main.py")))
        self.assertFalse(os.path.exists(target + ".cloning"))

        def broken(cmd, code, what):
            os.makedirs(cmd[-1])
            raise A.make_error("clone_failed")
        with mock.patch.object(self.r, "run_checked", side_effect=broken), self.assertRaises(A.InstallerError):
            self.r._clone("url", self.p("Other"), "X")
        self.assertFalse(os.path.exists(self.p("Other.cloning")))

    def test_create_venv(self):
        with mock.patch.object(self.r, "run_checked") as rc:
            self.r._create_venv("uv", self.p("v"), MANIFEST)
            self.assertEqual(rc.call_args.args[0][:4], ["uv", "venv", "--python", "3.12"])
            self.r._create_venv("", self.p("v"), {"max_python": [3, 99]})
            self.assertEqual(rc.call_args.args[0][:3], [sys.executable, "-m", "venv"])
        with self.assertRaises(A.InstallerError) as cm:
            self.r._create_venv("", self.p("v"), {"max_python": [3, 8]})
        self.assertEqual(cm.exception.code, "venv_failed")

    def test_venv_step(self):
        self.r._begin("repair_venv", [{"id": "venv", "status": "running"}])
        root = self.p("venv")
        self.mkfile("venv", "pyvenv.cfg")
        cfg = {"recreate_venv": True, "venv_dir": root}
        with mock.patch.object(A, "recreate_target", return_value=("", "val.recreate_in_use")), self.assertRaises(A.InstallerError):
            self.r._venv_step(cfg, MANIFEST, "repair_venv", "uv", "")
        self.patch(A, "recreate_target", return_value=(root, ""))
        with mock.patch.object(self.r, "_create_venv", side_effect=lambda uv, d, m: os.makedirs(d)):
            self.assertEqual(self.r._venv_step(cfg, MANIFEST, "repair_venv", "uv", ""), PC.venv_python(root))
        self.assertEqual(os.listdir(self.td).count("venv"), 1)
        self.assertFalse(any(n.startswith("venv.old-") for n in os.listdir(self.td)))
        self.mkfile("venv", "pyvenv.cfg")

        def fail(uv, d, m):
            os.makedirs(d)
            raise A.make_error("venv_failed")
        with mock.patch.object(self.r, "_create_venv", side_effect=fail), self.assertRaises(A.InstallerError):
            self.r._venv_step(cfg, MANIFEST, "repair_venv", "uv", "")
        self.assertTrue(os.path.isfile(os.path.join(root, "pyvenv.cfg")))   # the old venv is back

    def test_venv_step_create_and_existing(self):
        venv = self.p("v2")
        self.mkfile("v2", "pyvenv.cfg")
        with mock.patch.object(A, "_runs", return_value=True):
            self.assertEqual(self.r._venv_step({"venv_dir": venv}, MANIFEST, "fresh", "", ""), PC.venv_python(venv))
        with mock.patch.object(A, "_runs", return_value=False), self.assertRaises(A.InstallerError) as cm:
            self.r._venv_step({"venv_dir": venv}, MANIFEST, "fresh", "", "")
        self.assertEqual(cm.exception.code, "venv_unsafe")
        with mock.patch.object(self.r, "_create_venv") as cv:
            self.r._venv_step({"venv_dir": self.p("empty")}, MANIFEST, "fresh", "", "")
        cv.assert_called_once()
        with self.assertRaises(A.InstallerError):
            self.r._venv_step({"venv_action": "existing"}, MANIFEST, "fresh", "", self.p("nope.exe"))
        exe = self.mkfile("py.exe")
        self.assertEqual(self.r._venv_step({"venv_action": "existing"}, MANIFEST, "fresh", "", exe), exe)


class TestPackages(Case):
    def setUp(self):
        super().setUp()
        self.r._begin("fresh", [{"id": "packages", "status": "pending"}])
        self.pips = []
        self.patch(self.r, "_pip", side_effect=lambda uv, py, args, what: self.pips.append(list(args)))
        self.ensure = self.patch(self.r, "_ensure_pip")
        self.probe = self.patch(P, "probe_python")
        self.patch(P, "_find_bin", return_value="")

    def info(self, **kw):
        base = {"torch": {"installed": True, "version": "2.7.0+cu128", "cuda_version": "12.8"},
                "versions": {"torch": "2.7.0", "torchvision": "0.22", "torchaudio": "2.7", "onnxruntime-gpu": "1.18"}}
        base.update(kw)
        self.probe.return_value = base

    def test_probe_failure(self):
        self.probe.return_value = {"error": "dead"}
        with self.assertRaises(A.InstallerError) as cm:
            self.r._packages_step({}, MANIFEST, "fresh", "uv", "py")
        self.assertEqual(cm.exception.code, "venv_failed")

    def test_all_there(self):
        self.info()
        self.r._packages_step({}, MANIFEST, "fresh", "", "py")
        self.ensure.assert_called_once()
        self.assertEqual(self.pips, [["numpy", "av", "onnx", "onnxruntime-gpu"]])
        self.assertEqual(self.ms(), ["ms.pkgs_done"])
        self.pips.clear()
        self.r._packages_step({"ffmpeg_path": "ff.exe", "install_image_faceswap_pkgs": False}, MANIFEST, "fresh", "uv", "py")
        self.assertEqual(self.pips, [["numpy"]])

    def test_torch_reinstall(self):
        self.info()
        self.r._packages_step({"reinstall_torch": True}, MANIFEST, "repair_venv", "uv", "py")
        self.assertEqual(self.pips[0][:2], ["--reinstall-package", "torch"])
        self.assertIn("https://wheels/cu128", self.pips[0])
        self.pips.clear()
        self.info(torch={"installed": True, "version": "2.7.0+cpu"})
        self.r._packages_step({}, MANIFEST, "repair_venv", "", "py")
        self.assertEqual(self.pips[0][0], "--force-reinstall")
        self.pips.clear()
        self.info(torch={"installed": False}, versions={})
        self.r._packages_step({}, MANIFEST, "fresh", "uv", "py")
        self.assertEqual(self.pips[0][:3], ["torch", "torchvision", "torchaudio"])
        self.assertIn("ms.torch_done", self.ms())

    def test_minimums_and_damaged(self):
        self.info(conflicts=[{"code": "diffusers_too_old"}, {"code": "numpy_abi_risk"}], broken=["numpy"])   # an old probe code: ignored
        with mock.patch.object(self.r, "_repair_dependencies") as rd:
            self.r._packages_step({}, MANIFEST, "fresh", "uv", "py")
        rd.assert_called_once()
        self.assertEqual(self.pips[-1], ["--reinstall-package", "numpy", "numpy", "av", "onnx", "onnxruntime-gpu>=1.19"])
        self.pips.clear()
        self.info(missing_extra=["onnx"], versions={"torch": "2.7", "torchvision": "1", "torchaudio": "1", "onnx": "1.10"})
        with mock.patch.object(self.r, "_repair_dependencies"):
            self.r._packages_step({}, MANIFEST, "fresh", "", "py")
        self.assertEqual(self.pips[0], ["--force-reinstall", "--no-deps", "onnx"])

    def test_onnx_and_dependencies(self):
        with mock.patch.object(P, "installed_versions", return_value={"onnxruntime": "1.20", "onnxruntime-gpu": "1.20"}), \
                mock.patch.object(self.r, "_uninstall") as un:
            self.r._settle_onnxruntime("uv", "py")
            un.assert_called_once_with("uv", "py", ["onnxruntime"])
            self.r._settle_onnxruntime("", "py")
        self.assertEqual(self.pips, [["--reinstall-package", "onnxruntime-gpu", "onnxruntime-gpu==1.20"],
                                     ["--force-reinstall", "--no-deps", "onnxruntime-gpu==1.20"]])
        self.pips.clear()
        with mock.patch.object(P, "installed_versions", return_value={"onnxruntime-gpu": "1.20"}):
            self.r._settle_onnxruntime("uv", "py")
        self.assertEqual(self.pips, [])
        self.probe.return_value = {"broken": ["av", "other"]}
        with mock.patch.object(P, "dependency_closure", return_value=["libx"]):
            self.r._repair_dependencies("uv", "py", MANIFEST, ["av"])
            self.r._repair_dependencies("", "py", MANIFEST, ["av"])
        self.assertEqual(self.pips, [["--reinstall-package", "libx", "av"], ["--force-reinstall", "--no-deps", "libx"]])
        with mock.patch.object(P, "dependency_closure", return_value=[]):
            self.r._repair_dependencies("uv", "py", MANIFEST, ["av"])
        self.assertEqual(len(self.pips), 2)

    def test_uninstall_command(self):
        self.patch(self.r, "run_checked")
        self.r._uninstall("uv", "py", ["a"])
        self.assertEqual(self.r.run_checked.call_args.args[0], ["uv", "pip", "uninstall", "--python", "py", "a"])
        self.r._uninstall("", "py", ["a"])
        self.assertEqual(self.r.run_checked.call_args.args[0], ["py", "-m", "pip", "uninstall", "-y", "a"])


class TestRequirements(Case):
    def setUp(self):
        super().setUp()
        self.pips = []
        self.patch(self.r, "_pip", side_effect=lambda uv, py, args, what: self.pips.append(list(args)))
        self.folder = self.p("node")
        self.req = self.mkfile("node", "requirements.txt", data=b"torch>=2.9\nav\n")
        self.exe = self.mkfile("py.exe")

    def test_requirements(self):
        self.assertTrue(self.r._requirements("uv", self.exe, self.p("none"), "X", False, required=True))
        self.assertFalse(self.r._requirements("uv", self.exe, self.folder, "X", True, required=True))
        self.assertIn("ms.reqs_skipped", self.ms())
        pins = self.mkfile("pins.txt")
        with mock.patch.object(self.r, "_prepare_requirements", return_value=["--reinstall-package", "av"]), \
                mock.patch.object(self.r, "_torch_pins", return_value=pins), mock.patch.object(self.r, "_ensure_pip") as ep:
            self.assertTrue(self.r._requirements("", self.exe, self.folder, "X", False, required=True))
        ep.assert_called_once()
        self.assertEqual(self.pips[-1], ["--reinstall-package", "av", "-r", self.req, "-c", pins])
        self.assertFalse(os.path.exists(pins))
        with mock.patch.object(self.r, "_prepare_requirements", side_effect=A.make_error("pip_failed")), \
                mock.patch.object(self.r, "_torch_pins", return_value=""):
            self.assertFalse(self.r._requirements("uv", self.exe, self.folder, "X", False, required=False))
            self.assertIn("ms.node_req_failed", self.ms())
            with self.assertRaises(A.InstallerError):
                self.r._requirements("uv", self.exe, self.folder, "X", False, required=True)

    def test_prepare_requirements(self):
        self.patch(P, "parse_requirements", return_value=[("torch", ">=2.9", "", False), ("av", "", "", False)])
        self.patch(P, "marker_applies", return_value=True)
        self.patch(P, "version_satisfies", side_effect=lambda have, spec: False)
        with mock.patch.object(P, "dist_info", return_value=None):
            self.assertEqual(self.r._prepare_requirements("uv", "py", self.req, True), [])
        info = {"versions": {"torch": "2.7", "av": "12"}, "damaged": ["av", "torch"]}
        with mock.patch.object(P, "dist_info", return_value=info):
            self.assertEqual(self.r._prepare_requirements("uv", "py", self.req, True), ["--reinstall-package", "av"])
            self.assertEqual(self.pips[0][:2], ["--upgrade", "torch>=2.9"])
            self.pips.clear()
            self.assertEqual(self.r._prepare_requirements("", "py", self.req, False), [])     # optional node: PyTorch untouched
            self.assertEqual(self.pips, [["--force-reinstall", "--no-deps", "av==12"]])
        info["damaged"] = []
        with mock.patch.object(P, "dist_info", return_value=info):
            self.r._pip.side_effect = A.make_error("pip_failed", detail="no match")
            with self.assertRaises(A.InstallerError) as cm:
                self.r._prepare_requirements("uv", "py", self.req, True)
            self.assertEqual(cm.exception.code, "torch_update_failed")
            self.r._pip.side_effect = A.make_error("network_error")
            with self.assertRaises(A.InstallerError) as cm:
                self.r._prepare_requirements("uv", "py", self.req, True)
            self.assertEqual(cm.exception.code, "network_error")

    def test_torch_pins(self):
        with mock.patch.object(P, "installed_versions", return_value=None):
            self.assertEqual(self.r._torch_pins("py"), "")
        with mock.patch.object(P, "installed_versions", return_value={"torch": "2.7.0+cu128", "torchvision": None}):
            path = self.r._torch_pins("py")
        self.addCleanup(os.remove, path)
        with open(path, encoding="ascii") as f:
            self.assertEqual(f.read(), "torch==2.7.0+cu128\n")

    def test_pip_command(self):
        r = A.JobRunner()                                       # a runner whose _pip is not mocked
        with mock.patch.object(r, "run_checked") as rc:
            r._pip("uv", "py", ["a"], "x")
            self.assertEqual(rc.call_args.args[0], ["uv", "pip", "install", "--python", "py", "a"])
            r._pip("", "py", ["a"], "x")
            self.assertEqual(rc.call_args.args[0], ["py", "-m", "pip", "install", "a"])


# ---------------------------------------------------------------- models and health check
class TestModels(Case):
    def setUp(self):
        super().setUp()
        self.r._begin("manage_models", [{"id": "models", "status": "pending"}])
        self.m_map = {m["id"]: m for m in MANIFEST["models"]}

    def each(self, ids, py="", token="", hf_home=""):
        return self.r._download_each(ids, self.m_map, self.p("models"), py, token, hf_home, {}, {})

    def test_hf_cache(self):
        with self.assertRaises(A.InstallerError) as cm:
            self.each(["flux"])
        self.assertEqual(cm.exception.code, "hub_missing")
        exe = self.mkfile("py.exe")
        with mock.patch.object(self.r, "run_cmd", return_value=1), self.assertRaises(A.InstallerError):
            self.each(["flux"], py=exe)
        with mock.patch.object(self.r, "run_cmd", return_value=0), mock.patch.object(self.r, "run_checked") as rc:
            self.assertEqual(self.each(["flux", "zz", "local"], py=exe, token="hf_t", hf_home="H:/hf"), 1)
        self.assertEqual(rc.call_args.kwargs["env"], {"HF_TOKEN": "hf_t", "HF_HOME": "H:/hf"})
        self.assertIn("snapshot_download('r/flux', ignore_patterns=['*.md'])", rc.call_args.args[0][-1])
        self.assertIn("ms.model_local_only", self.ms())

    def test_hf_file(self):
        dest = self.p("models", "ltx.safetensors")
        good = mock.patch.object(A.M, "model_file_problem", return_value="")
        self.mkfile("models", "ltx.safetensors")
        with good, mock.patch.object(self.r, "download_file_resumable") as dl:
            self.assertEqual(self.each(["ltx"]), 0)
        dl.assert_not_called()
        self.assertIn("ms.model_present", self.ms())
        prog = []
        with mock.patch.object(A.M, "model_file_problem", return_value="only 1 bytes"), \
                mock.patch.object(self.r, "download_file_resumable", side_effect=lambda url, d, headers, on_progress, min_bytes: (
                    on_progress(1, 2 * 1024 ** 3, 1e6), on_progress(1, 0, 1e6), prog.append(url))):
            self.assertEqual(self.each(["ltx"]), 1)
        self.assertEqual(prog, ["https://huggingface.co/r/ltx/resolve/main/ltx.safetensors"])
        self.assertTrue(any("damaged" in l for l in self.r.logs))
        self.m_map["nofile"] = {"id": "nofile", "name": "N", "hf_repo": "r/n"}
        self.assertEqual(self.each(["nofile"]), 0)
        self.assertTrue(os.path.isfile(dest))

    def test_convert_instead_of_download(self):
        exe = self.mkfile("py.exe")
        self.mkfile("comfy", "utils.py")                               # models base is <td>\models, so ComfyUI is <td>
        dest = self.p("models", "diffusion_models", "k.safetensors")
        snap = self.p("hf", "snap")
        find = self.patch(A.M, "find_convert_snapshot", return_value=snap)
        self.patch(A.M, "model_file_problem", side_effect=lambda path, min_bytes=0, name="": (
            "" if os.path.isfile(path) and os.path.getsize(path) >= min_bytes else "missing"))   # no real safetensors here
        self.r._dl_search = ["S:/models"]

        def convert(cmd, **kw):
            self.assertEqual(cmd[:6], [exe, "-I", "-X", "utf8", "-u", A.KLEIN_CONVERTER])
            self.assertEqual(cmd[6:], ["--comfy", self.td, "--snapshot", snap, "--out", self.p("models"), "--part", "transformer"])
            self.mkfile("models", "diffusion_models", "k.safetensors", data=b"weights")
            return 0
        with mock.patch.object(self.r, "run_cmd", side_effect=convert), mock.patch.object(self.r, "download_file_resumable") as dl:
            self.assertEqual(self.each(["klein"], py=exe, hf_home="H:/hf"), 1)
        dl.assert_not_called()
        self.assertEqual(find.call_args.args[1:], ("H:/hf", ["S:/models"]))
        self.assertIn("ms.model_converted", self.ms())
        # already there: nothing converted, the normal path reports it present
        with mock.patch.object(self.r, "run_cmd") as rc, mock.patch.object(self.r, "download_file_resumable") as dl:
            self.assertEqual(self.each(["klein"], py=exe), 0)
        rc.assert_not_called()
        self.assertIn("ms.model_present", self.ms())
        os.remove(dest)

        def broken(cmd, **kw):
            self.mkfile("models", "diffusion_models", "k.safetensors.tmp")
            return 1
        with mock.patch.object(self.r, "run_cmd", side_effect=broken), mock.patch.object(self.r, "download_file_resumable") as dl:
            self.assertEqual(self.each(["klein"], py=exe), 1)                # conversion failed: downloaded instead
        self.assertEqual(dl.call_args.args[0], "https://huggingface.co/Comfy-Org/K/resolve/main/split_files/diffusion_models/k.safetensors")
        self.assertFalse(os.path.exists(dest + ".tmp"))
        self.assertTrue(any("downloading it instead" in l for l in self.r.logs))
        for no_snap, py in ((True, exe), (False, ""), (False, self.p("nope.exe"))):
            find.return_value = "" if no_snap else snap
            with mock.patch.object(self.r, "run_cmd") as rc, mock.patch.object(self.r, "download_file_resumable") as dl:
                self.each(["klein"], py=py)
            rc.assert_not_called()
            dl.assert_called_once()
        os.remove(self.p("comfy", "utils.py"))                          # no ComfyUI next to the models: download
        find.return_value = snap
        with mock.patch.object(self.r, "run_cmd") as rc, mock.patch.object(self.r, "download_file_resumable") as dl:
            self.each(["klein"], py=exe)
        rc.assert_not_called()

    def test_download_models_cleans_archives(self):
        tmp = self.p("models", A.DIRECT_TMP)

        def each(ids, m_map, base, py, token, hf_home, headers, archives):
            self.assertEqual(headers, {"Authorization": "Bearer hf_x"})
            archives["u"] = self.mkfile("models", A.DIRECT_TMP, "a.zip")
            archives["gone"] = self.p("nothing.zip")
            return 2
        with mock.patch.object(self.r, "_download_each", side_effect=each):
            self.r._download_models({"download_models": ["ltx"], "hf_token": "hf_x"}, MANIFEST, "py", self.td)
        self.assertFalse(os.path.exists(tmp))                      # archives and the temp folder are gone
        self.assertEqual(self.r.state["steps"][0]["detail"], "2 model(s) downloaded")
        with mock.patch.object(self.r, "_download_each", return_value=0) as de:
            self.r._download_models({}, MANIFEST, "py", "")
        self.assertEqual(de.call_args.args[2], os.path.join(self.studio, "models"))   # without ComfyUI: next to the studio

    def test_health_check(self):
        self.patch(self.r, "_model_issues", return_value=[])
        self.patch(P, "probe_comfyui", return_value={"exists": True, "path": "c"})
        self.patch(P, "check_comfy_requirements", return_value={"missing": list("abcdefgh"), "missing_optional": []})
        with mock.patch.object(P, "probe_python", return_value={"ok": True, "broken": ["av"], "missing_core": ["np"],
                                                                "conflicts": [{"code": "torch_too_old", "params": {"v": 1}}, {"code": "onnxruntime_dual"}],
                                                                "torch": {"installed": True, "cuda_available": False, "version": "2.7"}}):
            _py, _c, issues = self.r._health_check({}, MANIFEST, "py", "c", 8189)
        self.assertEqual([k for k, _ in issues], ["verify.broken_pkgs", "verify.torch_old", "verify.onnx_dual", "verify.missing_pkgs",
                                                  "verify.no_cuda", "verify.comfy_reqs"])
        self.assertEqual(issues[1][1], {"v": 1})
        self.assertTrue(issues[-1][1]["pkgs"].endswith("+2"))
        self.patch(P, "check_comfy_requirements", return_value={"missing": [], "missing_optional": []})
        with mock.patch.object(P, "probe_python", return_value={"ok": True, "torch": {"installed": True, "cuda_available": True}}), \
             mock.patch.object(P, "missing_build_tools", return_value=["compiler"]), mock.patch.object(P, "build_tools_cmd", return_value="x"):
            _py, _c, issues = self.r._health_check({}, MANIFEST, "py", "c", 8189)
        self.assertEqual(issues, [("verify.build_tools", {"cmd": "x"})])
        with mock.patch.object(P, "probe_python", return_value={"ok": True, "torch": {}}):
            _py, _c, issues = self.r._health_check({}, MANIFEST, "py", "", 8189)
        self.assertEqual([k for k, _ in issues], ["verify.no_torch", "verify.no_comfy"])
        P.probe_comfyui.return_value = {"exists": True, "missing_native_nodes": ["X"]}
        _py, _c, issues = self.r._health_check({}, MANIFEST, "", "c", 8189)
        self.assertEqual([k for k, _ in issues], ["verify.python", "verify.nodes"])
        P.probe_comfyui.return_value = {"exists": True, "missing_image_nodes": ["Flux2Scheduler"], "image_known_good_version": "0.42.0"}
        _py, _c, issues = self.r._health_check({}, MANIFEST, "", "c", 8189)
        self.assertEqual(issues[-1], ("verify.image_nodes", {"nodes": "Flux2Scheduler", "ver": "0.42.0"}))

    def test_model_issues(self):
        good = self.mkfile("a", "ltx.safetensors")
        bad = self.mkfile("b", "ltx.safetensors")
        gem = self.mkfile("a", "gemma.safetensors")
        problems = {bad: "only 1 bytes", gem: "zero"}
        self.patch(A.M, "model_file_problem", side_effect=lambda path, min_bytes=0, name="": problems.get(path, ""))
        copies = {"checkpoints": [[bad, good], [self.mkfile("a", "other.safetensors")]], "text_encoders": [[gem]]}
        with mock.patch.object(A.modelpaths, "model_copies", side_effect=lambda cat, comfy, search: copies[cat]):
            issues = self.r._model_issues("c", [], MANIFEST)
        keys = [k for k, _ in issues]
        self.assertEqual(keys, ["verify.no_checkpoint", "verify.no_gemma", "verify.broken_model"])
        self.assertIn("ignores the intact copy", issues[-1][1]["files"])
        with mock.patch.object(A.modelpaths, "model_copies", return_value=[[good]]), \
                mock.patch.object(A.modelpaths, "is_gemma", return_value=True):
            self.assertEqual(self.r._model_issues("c", [], MANIFEST), [])


# ---------------------------------------------------------------- the whole pipeline with every step mocked
class TestExecutePipeline(Case):
    def setUp(self):
        super().setUp()
        self.comfy = self.p("ComfyUI")
        self.exe = self.mkfile("venv", "Scripts", "python.exe")
        self.m = {}
        for name, kw in (("_find_uv", {"return_value": "uv"}), ("_venv_step", {"return_value": self.exe}), ("_packages_step", {}),
                         ("_clone", {}), ("_requirements", {"return_value": True}), ("_settle_onnxruntime", {}), ("_download_models", {}),
                         ("_health_check", {"return_value": ({"ok": True}, {"exists": True}, [])})):
            self.m[name] = self.patch(self.r, name, **kw)
        for name, kw in (("_pipeline_comfy_dir", {"return_value": self.comfy}), ("_is_comfy", {"return_value": False}),
                         ("_node_ids", {"return_value": []}), ("_write_studio_launcher", {"return_value": "start.bat"}),
                         ("_write_cleanup_settings", {"return_value": ""})):
            self.m[name] = self.patch(A, name, **kw)
        self.patch(P, "read_versions", return_value={"installer_version": "1", "studio_version": "2"})
        self.patch(P, "_resolve_python_exe", side_effect=lambda x: x or "")
        self.env = self.patch(A.envfile, "write_env_file", return_value={"ok": True})
        self.patch(A.M, "sync_extra_model_paths", return_value={"ok": True})

    def run_p(self, mode, **cfg):
        steps = [{"id": i, "status": "pending"} for i in ("venv", "packages", "comfyui", "nodes", "models", "config", "verify")]
        self.r._begin(mode, steps)
        res = self.r._execute_pipeline({"mode": mode, **cfg}, MANIFEST, mode)
        return res, self.env.call_args.args[1]

    def test_fresh_full(self):
        A._node_ids.return_value = ["n1", "zz", "n2"]
        self.mkfile("ComfyUI", "custom_nodes", "node2", "x.py")
        self.m["_requirements"].side_effect = [True, True, False]
        self.m["_health_check"].return_value = ({}, {}, [("verify.no_cuda", {})])
        out = self.p("out")
        res, env = self.run_p("fresh", comfy_action="install", download_models=["ltx"], output_dir=out, ffprobe_path="", comfy_managed=False,
                              hf_token=" hf_x ", lang="de", model_search_paths=[" ", "D:/m"])
        self.m["_packages_step"].assert_called_once()
        self.assertEqual(self.m["_clone"].call_args_list[0].args[:2], (MANIFEST["comfyui"]["repo_url"], self.comfy))
        self.assertEqual(self.m["_clone"].call_count, 2)                  # ComfyUI and node1; node2 is already there
        self.m["_settle_onnxruntime"].assert_called_once()
        self.m["_download_models"].assert_called_once()
        self.assertTrue(os.path.isdir(out))
        self.assertEqual((env["STUDIO_PYTHON"], env["COMFYUI_MANAGED"], env["HF_TOKEN"], env["STUDIO_LANG"]), (self.exe, "false", "hf_x", "de"))
        self.assertNotIn("FFPROBE_PATH", env)
        self.assertEqual([i["key"] for i in res["issues"]], ["verify.node_reqs", "verify.no_cuda"])
        self.assertIn("ms.verify_issues", self.ms())
        self.assertIn("ms.comfy_done", self.ms())

    def test_readonly_existing_venv(self):
        A._is_comfy.return_value = True
        self.m["_requirements"].return_value = False
        res, env = self.run_p("fresh", venv_action="existing", venv_readonly=True, python_path=self.exe, ffprobe_path="ffprobe.exe")
        self.m["_packages_step"].assert_not_called()
        self.m["_settle_onnxruntime"].assert_not_called()
        self.assertIn("ms.pkgs_skipped", self.ms())
        self.assertNotIn("ms.comfy_reqs_done", self.ms())
        self.assertEqual(env["FFPROBE_PATH"], "ffprobe.exe")

    def test_config_only(self):
        res, env = self.run_p("config_only", venv_dir=self.p("venv"), clear_hf_token=True)
        self.m["_venv_step"].assert_not_called()
        self.assertEqual(env["HF_TOKEN"], "")
        self.assertIn("ms.verify_done", self.ms())
        self.assertEqual(res["studio_url"], "http://127.0.0.1:8190")
        self.assertNotIn("COMFYUI_MANAGED", env)

    def test_repair_reinstalls_existing_comfy_requirements(self):
        A._is_comfy.return_value = True
        self.run_p("repair_venv")
        self.m["_clone"].assert_not_called()
        self.assertIn("ms.comfy_reqs_done", self.ms())


if __name__ == "__main__":
    unittest.main()
