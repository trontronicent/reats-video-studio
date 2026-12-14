"""Regression tests for the installer audit findings (B01-B27) and the studio launcher."""
from __future__ import annotations

import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

STUDIO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if STUDIO_DIR not in sys.path:
    sys.path.insert(0, STUDIO_DIR)

import platform_compat as PC  # noqa: E402
from installer import actions as A, envfile, models as M, probes as P  # noqa: E402


def write(path, data="", encoding="utf-8"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, bytes):
        with open(path, "wb") as f:
            f.write(data)
    else:
        with open(path, "w", encoding=encoding) as f:
            f.write(data)
    return path


def safetensors(size=4000):
    """A structurally valid safetensors file of exactly `size` bytes."""
    payload = size - 8 - 128
    head = json.dumps({"t": {"dtype": "U8", "shape": [payload], "data_offsets": [0, payload]}}).ljust(128).encode()
    return struct.pack("<Q", len(head)) + head + b"\x07" * payload


class Tmp(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="rvs_hard_")
        self.addCleanup(shutil.rmtree, self.td, True)
        log = mock.patch.object(A, "LOG_FILE", os.path.join(self.td, "installer.log"))   # not the real installer.log
        log.start()
        self.addCleanup(log.stop)

    def p(self, *parts):
        return os.path.join(self.td, *parts)


class TestNamespaceTrap(Tmp):                                   # B01
    def test_emptied_package_folder_is_reported_as_broken(self):
        os.makedirs(self.p("rvs_hollow"))
        code = P._IMPORT_CHECK_SCRIPT
        out = P._run([sys.executable, "-c", f"import sys; sys.path.insert(0, {self.td!r})\n" + code,
                      json.dumps([["rvs_hollow", "rvs_hollow"]])])[1]
        self.assertIn("@@bad rvs_hollow", out)

    def test_probe_script_does_not_count_a_namespace_folder_as_installed(self):
        os.makedirs(self.p("rvs_hollow"))
        out = P._run([sys.executable, "-c", f"import sys; sys.path.insert(0, {self.td!r})\n" + P._PY_PROBE_SCRIPT,
                      json.dumps(["rvs_hollow", "json"])])[1]
        info = P._marked_json(out, "@@base ")
        self.assertEqual(info["packages"], {"rvs_hollow": False, "json": True})


class TestModelFiles(Tmp):                                      # B03, B08, B17
    def test_damaged_model_files_are_named(self):
        good = write(self.p("good.safetensors"), safetensors())
        self.assertEqual(M.model_file_problem(good), "")
        for name, data in (("empty.safetensors", b""), ("page.safetensors", b"<!DOCTYPE html>" + b" " * 5000),
                           ("junk.safetensors", b"MODELDATA" * 600), ("cut.safetensors", safetensors()[:-100]),
                           ("zeros.gguf", b"\0" * 5000)):
            self.assertTrue(M.model_file_problem(write(self.p(name), data)), name)
        self.assertEqual(M.model_file_problem(write(self.p("q.gguf"), b"GGUF" + b"\1" * 100)), "")
        self.assertTrue(M.model_file_problem(good, min_bytes=10_000))

    def test_scan_ignores_a_damaged_file(self):
        write(self.p("m", "a.safetensors"), b"<html>login</html>" + b" " * 5000)
        man = {"models": [{"id": "a", "name": "A", "filenames": ["a.safetensors"], "min_bytes": 100, "size_gb": 1}]}
        self.assertFalse(M.scan_models([self.p("m")], "", "", man)["models"][0]["found"])

    def test_health_check_reports_empty_main_models(self):
        comfy = self.p("ComfyUI")
        write(os.path.join(comfy, "models", "checkpoints", "ltx-2.3-22b-distilled-fp8.safetensors"), b"")
        write(os.path.join(comfy, "models", "text_encoders", "gemma_3_12B_it_fp8_scaled.safetensors"), b"")
        issues = A.JobRunner()._model_issues(comfy, [], P.load_manifest())
        keys = [k for k, _ in issues]
        self.assertEqual(keys, ["verify.no_checkpoint", "verify.no_gemma", "verify.broken_model"])

    def test_a_search_path_is_used_flat_only_without_model_subfolders(self):
        import modelpaths
        tidy, loose = self.p("tidy"), self.p("loose")
        write(os.path.join(tidy, "text_encoders", "g.safetensors"), b"x")
        write(os.path.join(tidy, "loras", "l.safetensors"), b"x")
        write(os.path.join(loose, "m.safetensors"), b"x")
        block = M.build_extra_model_paths_block(self.p("ComfyUI"), [tidy, loose])
        first, second = block.split("reats_video_studio_2:")
        self.assertIn("text_encoders: text_encoders", first)
        self.assertIn("loras: loras", first)
        self.assertNotIn(": .", first)                 # no "clip: ." that would list g a second time
        self.assertNotIn("checkpoints", first)
        self.assertIn("clip: .", second)
        self.assertIn("checkpoints: .", second)
        self.assertEqual(modelpaths.list_models("text_encoders", "", [tidy]), ["g.safetensors"])
        self.assertEqual(modelpaths.list_models("checkpoints", "", [tidy]), [])
        self.assertEqual(modelpaths.list_models("checkpoints", "", [loose]), ["m.safetensors"])

    def test_health_check_judges_the_copy_comfyui_loads(self):
        comfy, extra = self.p("ComfyUI"), self.p("more")
        gemma = write(os.path.join(comfy, "models", "text_encoders", "gemma-test.safetensors"), safetensors())
        write(os.path.join(extra, "text_encoders", "gemma-test.safetensors"), b"")          # shadowed: does not matter
        first = write(os.path.join(comfy, "models", "checkpoints", "ltx-test.safetensors"), safetensors()[:-50])
        write(os.path.join(extra, "checkpoints", "ltx-test.safetensors"), safetensors())    # intact, but never loaded
        runner = A.JobRunner()
        runner.log = lambda text: None
        issues = dict(runner._model_issues(comfy, [extra], P.load_manifest()))
        self.assertEqual(sorted(issues), ["verify.broken_model", "verify.no_checkpoint"])
        self.assertIn(first, issues["verify.broken_model"]["files"])
        self.assertIn("ignores the intact copy", issues["verify.broken_model"]["files"])
        os.remove(first)
        self.assertEqual(runner._model_issues(comfy, [extra], P.load_manifest()), [])
        self.assertTrue(os.path.isfile(gemma))

    def test_empty_hf_snapshot_is_not_a_model(self):
        repo = self.p("hub", "models--org--name")
        os.makedirs(os.path.join(repo, "snapshots", "abc"))
        self.assertEqual(M._find_hf_repo_in_roots("org/name", [self.td]), [])
        write(os.path.join(repo, "snapshots", "abc", "model_index.json"), "{}")
        self.assertEqual(len(M._find_hf_repo_in_roots("org/name", [self.td])), 1)
        write(os.path.join(repo, "blobs", "deadbeef.incomplete"), "x")
        self.assertEqual(M._find_hf_repo_in_roots("org/name", [self.td]), [])

    def test_a_complete_snapshot_counts_despite_a_stale_incomplete_blob(self):
        repo = self.p("hub", "models--org--name")
        snap = os.path.join(repo, "snapshots", "abc")
        write(os.path.join(repo, "blobs", "old.incomplete"), "x")
        write(os.path.join(snap, "model_index.json"), json.dumps(
            {"_class_name": "P", "vae": ["diffusers", "V"], "transformer": ["diffusers", "T"], "safety": [None, None]}))
        write(os.path.join(snap, "vae", "model.safetensors"), "x")
        write(os.path.join(snap, "transformer", "w.safetensors.index.json"),
              json.dumps({"weight_map": {"a": "w-1.safetensors", "b": "w-2.safetensors"}}))
        write(os.path.join(snap, "transformer", "w-1.safetensors"), "x")
        self.assertEqual(M._find_hf_repo_in_roots("org/name", [self.td]), [])          # a shard is missing
        write(os.path.join(snap, "transformer", "w-2.safetensors"), "x")
        self.assertEqual(len(M._find_hf_repo_in_roots("org/name", [self.td])), 1)
        shutil.rmtree(os.path.join(snap, "vae"))
        self.assertEqual(M._find_hf_repo_in_roots("org/name", [self.td]), [])          # a whole component is missing


class _Serve:
    def __init__(self, handler):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass
            do_GET = handler
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/m"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class TestDownload(Tmp):                                        # B18, B19
    def _runner(self):
        r = A.JobRunner()
        r.log = lambda text: None
        r._cancel.wait = lambda t: False
        return r

    def _reply(self, h, code, body, headers):
        h.send_response(code)
        for k, v in headers.items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(body)
        h.close_connection = True

    def test_206_with_unknown_range_restarts_instead_of_appending(self):
        blob = safetensors(6000)

        def get(h):
            if h.headers.get("Range"):
                self._reply(h, 206, blob, {"Content-Range": f"bytes 0-{len(blob) - 1}/*", "Content-Length": str(len(blob))})
            else:
                self._reply(h, 200, blob, {"Content-Length": str(len(blob))})
        s = _Serve(get)
        self.addCleanup(s.close)
        dest = self.p("m.safetensors")
        write(dest + ".part", blob[:2000])
        self._runner().download_file_resumable(s.url, dest)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), blob)

    def test_garbage_content_length_is_an_invalid_download(self):
        s = _Serve(lambda h: self._reply(h, 200, b"x" * 10, {"Content-Length": "not-a-number"}))
        self.addCleanup(s.close)
        with self.assertRaises(A.InstallerError) as c:
            self._runner().download_file_resumable(s.url, self.p("m.bin"), retries=1)
        self.assertEqual(c.exception.code, "download_invalid")


class TestRequirements(Tmp):                                    # B07, B12, B22
    def _check(self, text, have, encoding="utf-8", env=None):
        write(self.p("requirements.txt"), text, encoding)
        info = {"versions": have, "damaged": [], "env": env or {"sys_platform": "win32", "python_version": "3.12"}}
        with mock.patch.object(P, "dist_info", lambda exe, names: info):
            return P.check_comfy_requirements("py", self.td)

    def test_all_operators_are_honoured(self):
        res = self._check("numpy~=1.26\nscipy<1.10\nav!=2.0\npillow>=9,<13\neinops==1.2.*\n",
                          {"numpy": "2.3.0", "scipy": "1.16.0", "av": "2.0", "pillow": "11.0", "einops": "1.2.7"})
        self.assertEqual([m.split()[0] for m in res["missing"]], ["numpy", "scipy", "av"])

    def test_environment_markers_are_evaluated(self):
        res = self._check("win-only; sys_platform == 'win32'\nnix-only; sys_platform == 'linux'\n"
                          "old-py ; python_version < '3.9'\nboth; sys_platform == \"win32\" and python_version >= '3.10'\n",
                          {"win-only": None, "nix-only": None, "old-py": None, "both": None})
        self.assertEqual(res["missing"], ["win-only", "both"])

    def test_utf16_requirements_are_read(self):
        res = self._check("numpy\nmissing-utf16-pkg\n", {"numpy": "2.0", "missing-utf16-pkg": None}, encoding="utf-16")
        self.assertEqual(res["missing"], ["missing-utf16-pkg"])

    def test_registered_but_deleted_package_is_noticed(self):
        site = self.p("site")
        write(os.path.join(site, "rvsdemo-1.0.dist-info", "METADATA"), "Metadata-Version: 2.1\nName: rvsdemo\nVersion: 1.0\n")
        write(os.path.join(site, "rvsdemo-1.0.dist-info", "RECORD"), "rvsdemo/__init__.py,,\nrvsdemo-1.0.dist-info/RECORD,,\n")
        script = f"import sys; sys.path.insert(0, {site!r})\n" + P._DIST_PROBE_SCRIPT
        out = P._run([sys.executable, "-c", script, json.dumps(["rvsdemo"])])[1]
        self.assertEqual(P._marked_json(out, "@@dists ")["damaged"], ["rvsdemo"])
        write(os.path.join(site, "rvsdemo", "__init__.py"))
        out = P._run([sys.executable, "-c", script, json.dumps(["rvsdemo"])])[1]
        self.assertEqual(P._marked_json(out, "@@dists ")["damaged"], [])


class TestRepairPlan(Tmp):                                      # B05, B06, B09, B10, B11
    def _info(self, **versions):
        v = {"torch": "2.9.0+cu128", "torchvision": "0.24.0+cu128", "torchaudio": "2.9.0+cu128", **versions}
        return {"torch": {"installed": True, "version": v["torch"], "cuda_version": "12.8" if "+cu" in v["torch"] else ""},
                "versions": v, "broken": [], "missing_core": [], "missing_extra": [],
                "conflicts": P.analyze_venv_conflicts({"is_venv": True, "versions": v,
                                                       "torch": {"installed": True, "version": v["torch"], "cuda_available": True}})}

    def _run_packages(self, info, cfg=None, mode="repair_venv"):
        calls = []
        r = A.JobRunner()
        r.log = lambda text: None
        r.run_checked = lambda cmd, *a, **k: calls.append(cmd)
        with mock.patch.object(P, "probe_python", lambda *a, **k: info):
            r._packages_step(cfg or {"cuda_wheel": "cu128"}, P.load_manifest(), mode, "uv", "py")
        return [" ".join(c) for c in calls]

    def _settle(self, have, uv="uv"):
        calls = []
        r = A.JobRunner()
        r.log = lambda text: None
        r.run_checked = lambda cmd, *a, **k: calls.append(cmd)
        with mock.patch.object(P, "installed_versions", lambda exe, names: have):
            r._settle_onnxruntime(uv, "py")
        return [" ".join(c) for c in calls]

    def test_dual_onnxruntime_is_resolved(self):
        calls = self._settle({"onnxruntime": "1.23.0", "onnxruntime-gpu": "1.22.0"})
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].endswith("pip uninstall --python py onnxruntime"), calls)
        self.assertIn("--reinstall-package onnxruntime-gpu onnxruntime-gpu==1.22.0", calls[1])
        pip = self._settle({"onnxruntime": "1.23.0", "onnxruntime-gpu": "1.22.0"}, uv="")
        self.assertIn("--force-reinstall --no-deps onnxruntime-gpu==1.22.0", pip[1])
        self.assertEqual(self._settle({"onnxruntime-gpu": "1.22.0", "onnxruntime": None}), [])

    def test_onnxruntime_is_settled_after_the_custom_node_requirements(self):
        """a node's requirements.txt may bring the CPU build back: the clean-up must come after it"""
        order = []
        r = A.JobRunner()
        r.log = lambda text: None
        r._set_step = r.milestone = lambda *a, **k: None
        r._find_uv = lambda: "uv"
        r._venv_step = lambda *a: self.p("python.exe")
        r._packages_step = lambda *a: order.append("packages")
        r._requirements = lambda uv, py, folder, name, ro, required: order.append("reqs " + name) or True
        r._settle_onnxruntime = lambda uv, py: order.append("onnx")
        write(self.p("python.exe"), b"x")
        os.makedirs(self.p("ComfyUI", "custom_nodes", "x"))
        node = P.load_manifest()["comfyui"]["custom_nodes"][0]
        with mock.patch.object(A, "_pipeline_comfy_dir", lambda cfg: self.p("ComfyUI")), \
                mock.patch.object(A, "_is_comfy", lambda d: True), mock.patch.object(A, "_installs_comfy", lambda c, m: False), \
                mock.patch.object(A, "_node_ids", lambda c, m, d: [node["id"]]), mock.patch.object(A, "_non_empty_dir", lambda d: True), \
                mock.patch.object(A, "STUDIO_DIR", self.td):          # the config step must never write the real .env
            try:
                r._execute_pipeline({"python_path": self.p("python.exe")}, P.load_manifest(), "repair_venv")
            except Exception:
                pass                                  # the config step after it needs a real setup
        self.assertEqual(order[-1], "onnx", order)
        self.assertEqual(order.index("onnx"), len(order) - 1)
        self.assertIn("reqs " + node["name"], order)

    def test_old_onnxruntime_with_numpy2_is_upgraded(self):
        calls = self._run_packages(self._info(**{"numpy": "2.3.0", "onnxruntime-gpu": "1.17.0"}))
        self.assertTrue(any("onnxruntime-gpu>=1.19" in c for c in calls), calls)

    def test_cpu_only_torch_is_replaced_by_the_selected_cuda_build(self):
        info = self._info(torch="2.9.0+cpu", torchvision="0.24.0+cpu", torchaudio="2.9.0+cpu")
        self.assertTrue(any("download.pytorch.org/whl/cu128" in c for c in self._run_packages(info)))
        self.assertFalse(any("download.pytorch.org" in c for c in self._run_packages(info, {"cuda_wheel": "cpu"})))

    def test_requirements_wanting_a_newer_torch_upgrade_it_from_the_cuda_index(self):
        write(self.p("requirements.txt"), "torch>=2.9.5\n")
        calls = []
        r = A.JobRunner()
        r.log = lambda text: None
        r.wheel_url = "https://download.pytorch.org/whl/cu128"
        r.run_checked = lambda cmd, *a, **k: calls.append(" ".join(cmd))
        state = {"torch": "2.9.0+cu128"}
        r.milestone = lambda *a, **k: None
        py = write(self.p("python.exe"), "x")
        with mock.patch.object(P, "installed_versions", lambda exe, names: dict(state)), \
             mock.patch.object(P, "dist_info", lambda exe, names: {"versions": dict(state), "damaged": [], "env": {}}):
            r._requirements("uv", py, self.td, "ComfyUI", False, required=True)
        self.assertIn("torch>=2.9.5", calls[0])
        self.assertIn("download.pytorch.org/whl/cu128", calls[0])

    def test_a_torch_the_cuda_index_does_not_have_is_named(self):
        write(self.p("requirements.txt"), "torch>=2.9.5\n")
        r = A.JobRunner()
        r.log = lambda text: None

        def fail(cmd, *a, **k):
            raise A.make_error("pip_failed", detail="No solution found")
        r.run_checked = fail
        py = write(self.p("python.exe"), "x")
        with mock.patch.object(P, "dist_info", lambda exe, names: {"versions": {"torch": "2.9.0+cu128"}, "damaged": [], "env": {}}):
            with self.assertRaises(A.InstallerError) as c:
                r._requirements("uv", py, self.td, "ComfyUI", False, required=True)
        self.assertEqual(c.exception.code, "torch_update_failed")
        self.assertEqual(c.exception.params["spec"], "torch>=2.9.5")

    def test_child_processes_never_inherit_pythonpath(self):
        r = A.JobRunner()
        lines = []
        r.log = lines.append
        with mock.patch.dict(os.environ, {"PYTHONPATH": "C:\\poison", "PYTHONHOME": ""}):
            r.run_cmd([sys.executable, "-c", "import os; print('PP=' + os.environ.get('PYTHONPATH', '-'))"])
        self.assertTrue(any("PP=-" in ln for ln in lines), lines)


class TestFiles(Tmp):                                           # B13, B14, B16, B21
    def _comfy(self):
        os.makedirs(self.p("ComfyUI", "models"))
        os.makedirs(self.p("ext", "checkpoints"))
        return self.p("ComfyUI"), self.p("ext"), self.p("ComfyUI", "extra_model_paths.yaml")

    def test_utf16_yaml_keeps_the_users_content(self):
        comfy, ext, y = self._comfy()
        write(y, "mine:\n    base_path: C:/Modelle/Bär\n", "utf-16")
        self.assertTrue(M.sync_extra_model_paths(comfy, [ext])["ok"])
        with open(y, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("C:/Modelle/Bär", txt)
        self.assertNotIn("\0", txt)

    def test_ansi_yaml_keeps_umlauts(self):
        comfy, ext, y = self._comfy()
        write(y, "mine:\n    base_path: C:/Modelle/Bär\n", "cp1252")
        M.sync_extra_model_paths(comfy, [ext])
        with open(y, encoding="utf-8") as f:
            self.assertIn("C:/Modelle/Bär", f.read())

    def test_half_a_managed_block_does_not_duplicate_keys(self):
        comfy, ext, y = self._comfy()
        write(y, M.MARKER_BEGIN + "\nreats_video_studio_1:\n    base_path: C:/old\n    loras: .\n\nmine:\n    base_path: C:/keep\n")
        M.sync_extra_model_paths(comfy, [ext])
        with open(y, encoding="utf-8") as f:
            txt = f.read()
        self.assertEqual(txt.count("reats_video_studio_1:"), 1)
        self.assertEqual(txt.count(M.MARKER_BEGIN), 1)
        self.assertNotIn("C:/old", txt)
        self.assertIn("C:/keep", txt)

    def test_failed_writes_leave_no_tmp_or_extra_backup(self):
        comfy, ext, y = self._comfy()
        os.makedirs(self.p("envdir", ".env"))
        with self.assertRaises(OSError):
            envfile.write_env_file(self.p("envdir", ".env"), {})
        self.assertEqual(os.listdir(self.p("envdir")), [".env"])
        ro = write(self.p("ro", ".env"), "STUDIO_PORT=8190\n")
        os.chmod(ro, 0o444)
        self.addCleanup(os.chmod, ro, 0o666)
        with self.assertRaises(PermissionError):
            envfile.write_env_file(ro, {})
        self.assertEqual(os.listdir(self.p("ro")), [".env"])
        write(y, "mine:\n    base_path: C:/keep\n")
        os.chmod(y, 0o444)
        self.addCleanup(os.chmod, y, 0o666)
        with self.assertRaises(PermissionError):
            M.sync_extra_model_paths(comfy, [ext])
        self.assertEqual(sorted(os.listdir(comfy)), ["extra_model_paths.yaml", "models"])

    def test_empty_node_folder_is_not_installed_and_a_file_is_refused(self):
        man = P.load_manifest()
        comfy = self.p("c")
        os.makedirs(os.path.join(comfy, "comfy"))
        write(os.path.join(comfy, "main.py"))
        node = man["comfyui"]["custom_nodes"][0]
        target = os.path.join(comfy, "custom_nodes", node["dir_name"])
        os.makedirs(target)
        self.assertFalse(P.probe_comfyui(comfy, 8555, man)["custom_nodes"][0]["installed"])
        os.rmdir(target)
        write(target, "x")
        res = A.validate_install_request({"mode": "manage_models", "comfy_dir": comfy, "comfy_port": 8555, "studio_port": 8556,
                                          "install_custom_nodes": [node["id"]]}, man)
        self.assertIn("val.node_target_is_file", [e["key"] for e in res["errors"]])


class TestValidation(Tmp):                                      # B25, B27, t22
    def test_busy_studio_port_is_an_error(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()
        self.addCleanup(s.close)
        res = A.validate_install_request({"mode": "config_only", "comfy_dir": self.td, "studio_port": s.getsockname()[1]},
                                         P.load_manifest())
        self.assertIn("val.studio_port_busy", [e["key"] for e in res["errors"]])

    def test_local_only_model_is_announced(self):
        man = {**P.load_manifest(), "models": [{"id": "local", "name": "Local", "hf_repo": ""}]}
        res = A.validate_install_request({"mode": "manage_models", "download_models": ["local"], "comfy_dir": self.td}, man)
        self.assertIn("val.model_local_only", [w["key"] for w in res["warnings"]])


class TestInstallerServer(Tmp):                                 # B04, B23, B24, B25
    @classmethod
    def setUpClass(cls):
        from installer import server as S
        cls.S = S
        cls.srv = S.InstallerHTTPServer(("127.0.0.1", 0), S.InstallerHandler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Installer-Token": self.S.SESSION_TOKEN, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    @unittest.skipUnless(os.name == "nt", "only Windows serves INDEX.HTML for index.html; Linux answers 404")
    def test_uppercase_index_still_gets_the_token(self):
        for path in ("/INDEX.HTML", "/Index.html"):
            code, body = self.req(path)
            self.assertEqual(code, 200)
            self.assertNotIn(b"{{SESSION_TOKEN}}", body)

    def test_wrong_types_are_a_bad_request(self):
        for path, body in (("/api/probe/python", {"path": 12345}), ("/api/probe/path", {"path": ["a"]}),
                           ("/api/probe/hf_token", {"token": 999}), ("/api/probe/models", {"search_paths": "C:\\models"}),
                           ("/api/probe/models", {"search_paths": [1]}), ("/api/probe/models", {"comfy_dir": 5})):
            self.assertEqual(self.req(path, body)[0], 400, (path, body))

    def test_scan_never_walks_a_drive_root_from_a_stray_string(self):
        self.assertEqual(M.scan_models("\\", "", "", {"models": []})["scanned_roots"].count(os.path.abspath("\\")), 0)
        self.assertNotIn(os.path.abspath("\\"), M.scan_models(["\\"], "", "", {"models": []})["scanned_roots"])

    def test_blank_hf_token_does_not_count(self):
        write(self.p(".env"), 'HF_TOKEN="   "\n')
        gated = {"id": "test_gated", "name": "Gated", "hf_repo": "org/gated", "hf_file": "g.safetensors", "comfy_subdir": "checkpoints",
                 "filenames": ["g.safetensors"], "size_gb": 1.0, "gated": True}
        with mock.patch.object(self.S, "STUDIO_DIR", self.td), mock.patch.dict(self.S.MANIFEST, {"models": self.S.MANIFEST["models"] + [gated]}):
            body = self.req("/api/install/validate", {"mode": "manage_models", "download_models": ["test_gated"]})[1]
        self.assertIn("val.gated_needs_token", [e["key"] for e in json.loads(body)["errors"]])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


FAKE_SERVER = """import os, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'launched.txt'), 'w', encoding='utf8') as f:
    f.write('%s|%s|%s' % (sys.prefix, os.environ.get('STUDIO_PORT'), os.environ.get('PYTHONPATH', '-')))
sys.exit(int(os.environ.get('FAKE_RC', '0')))
"""


class Studio(Tmp):
    """A throwaway studio folder with the generated launcher and a fake server.py."""
    def setUp(self):
        super().setUp()
        self.studio = self.p("Bär & Söhne", "video_studio")
        shutil.copytree(os.path.join(STUDIO_DIR, "installer"), os.path.join(self.studio, "installer"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.log"))
        shutil.copy2(os.path.join(STUDIO_DIR, "platform_compat.py"), self.studio)   # the installer imports it
        write(os.path.join(self.studio, "server.py"), FAKE_SERVER)
        write(os.path.join(self.studio, "install.bat"), "@echo off\r\necho REPAIR-STARTED\r\n")
        write(os.path.join(self.studio, "install.sh"), "#!/usr/bin/env bash\necho REPAIR-STARTED\n")
        A._write_studio_launcher(self.studio)

    @staticmethod
    def desktop():
        """Environment of someone sitting at the machine (the repair installer may open)."""
        return {"USERPROFILE": os.environ["USERPROFILE"]} if os.name == "nt" else {"DISPLAY": ":99"}

    def env_file(self, text, encoding="utf-8"):
        write(os.path.join(self.studio, ".env"), text, encoding)

    def launch(self, **extra):
        """Run the generated launcher without a desktop (autostart), unless extra says otherwise."""
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("STUDIO_", "PYTHON"))}
        if os.name == "nt":
            env.update({"USERPROFILE": r"C:\Windows\system32\config\systemprofile", **extra})
            argv = ["cmd.exe", "/d", "/c", ".\\start_video_studio.bat"]
        else:
            env = {k: v for k, v in env.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
            env.update(extra)
            argv = ["bash", "start_video_studio.sh"]
        p = subprocess.run(argv, cwd=self.studio, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")

    def launched(self):
        path = os.path.join(self.studio, "launched.txt")
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as f:
            return f.read().split("|")


class TestLauncher(Studio):                                     # B15, B20
    def test_spaces_comments_and_utf16_in_env(self):
        port = free_port()
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            self.env_file(f"STUDIO_PYTHON = {sys.executable}\nSTUDIO_PORT = {port} # comment\n", encoding)
            rc, out = self.launch(PYTHONPATH="C:\\poison")
            self.assertEqual(rc, 0, out)
            self.assertNotIn("REPAIR-STARTED", out)
            self.assertEqual(self.launched()[1:], [str(port), "-"], out)

    def test_port_value_is_never_executed(self):
        port = free_port()                                      # never the default: a real studio may be running there
        self.env_file(f"STUDIO_PYTHON={sys.executable}\nSTUDIO_PORT={port}&echo PWNED>pwn.txt\n")
        rc, out = self.launch()
        self.assertFalse(os.path.exists(os.path.join(self.studio, "pwn.txt")), out)
        self.assertEqual(self.launched()[1], str(port), out)

    def test_broken_python_opens_the_installer(self):
        for bad in (b"", b"not a program"):
            exe = write(os.path.join(self.studio, "broken", "python.exe"), bad) if not bad else \
                write(os.path.join(self.studio, "gone", "python.txt"), bad)
            self.env_file(f"STUDIO_PYTHON={exe}\n")
            rc, out = self.launch(**self.desktop())
            self.assertIn("REPAIR-STARTED", out)

    def test_autostart_without_desktop_fails_instead_of_waiting_in_the_installer(self):
        self.env_file(f"STUDIO_PYTHON={os.path.join(self.studio, 'nowhere', 'python.exe')}\n")
        rc, out = self.launch()
        self.assertEqual(rc, 1, out)
        self.assertNotIn("REPAIR-STARTED", out)

    def test_venv_folder_is_accepted(self):
        venv = os.path.dirname(os.path.dirname(sys.executable))
        if not os.path.isfile(os.path.join(venv, "pyvenv.cfg")):
            self.skipTest("test runner is not a venv")
        self.env_file(f'STUDIO_PYTHON="{venv}"\nSTUDIO_PORT={free_port()}\n')
        rc, out = self.launch()
        self.assertEqual(os.path.normcase(self.launched()[0]), os.path.normcase(venv), out)

    def test_busy_port_is_explained_and_nothing_is_started(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen()
        self.addCleanup(s.close)
        port = s.getsockname()[1]
        self.env_file(f"STUDIO_PYTHON={sys.executable}\nSTUDIO_PORT={port}\n")
        rc, out = self.launch()
        self.assertEqual(rc, 2, out)
        self.assertIn(str(port), out)
        self.assertIsNone(self.launched())

    def test_running_studio_is_not_started_twice(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/api/status" else 404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.env_file(f"STUDIO_PYTHON={sys.executable}\nSTUDIO_PORT={srv.server_address[1]}\n")
        rc, out = self.launch()
        self.assertEqual(rc, 0, out)
        self.assertIsNone(self.launched())

    def test_crash_exit_code_is_passed_on_with_a_hint(self):
        self.env_file(f"STUDIO_PYTHON={sys.executable}\nSTUDIO_PORT={free_port()}\n")
        rc, out = self.launch(FAKE_RC="7")
        self.assertEqual(rc, 7, out)
        self.assertIn(PC.launcher("install"), out)


class TestStudioLaunchApi(Studio):                              # B26
    def _launch(self):
        from installer import server as S
        # a STUDIO_PORT that an earlier import copied from the real .env into os.environ would win over the test's .env
        with mock.patch.object(S, "STUDIO_DIR", self.studio), mock.patch.object(A, "RUNTIME_DIR", self.p("rt")), \
                mock.patch.dict(os.environ):
            os.environ.pop("STUDIO_PORT", None)
            return S._launch_video_studio()

    def test_emptied_or_garbage_python_is_a_clean_error(self):
        for data in (b"", b"MZ garbage"):
            exe = write(self.p("bad", "python.exe"), data) if not data else self.p("bad", "python.exe")
            if data:
                continue                                        # starting a corrupt exe may open a Windows dialog
            self.env_file(f"STUDIO_PYTHON={exe}\nSTUDIO_PORT={free_port()}\n")
            res = self._launch()
            self.assertEqual((res["ok"], res["error"]), (False, "python_broken"), res)


class TestInstallSh(unittest.TestCase):
    """The Linux scripts: LF only, plain ASCII, nothing from .env is ever executed."""
    def read(self, *parts):
        with open(os.path.join(STUDIO_DIR, *parts), "rb") as f:
            return f.read()

    def test_files(self):
        for parts in (("install.sh",), ("installer", "read_env.sh")):
            raw = self.read(*parts)
            raw.decode("ascii")
            self.assertNotIn(b"\r", raw, parts)
        A.LAUNCHER_SH.encode("ascii")
        sh = self.read("install.sh").decode()
        self.assertTrue(sh.startswith("#!/usr/bin/env bash\n"))
        self.assertIn('. "$DIR/installer/read_env.sh"', sh)
        for text in (sh, A.LAUNCHER_SH, self.read("installer", "read_env.sh").decode()):
            self.assertNotIn("eval ", text)
            self.assertNotIn('source "$ENV_FILE"', text)
            self.assertNotIn('. "$ENV_FILE"', text)

    def test_generated_launcher_on_linux(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(PC, "IS_WIN", False):
            path = A._write_studio_launcher(td)
            with open(path, "rb") as f:
                raw = f.read()
        self.assertEqual(os.path.basename(path), "start_video_studio.sh")
        self.assertNotIn(b"\r", raw)
        self.assertIn(b'"$DIR/installer/launch.py"', raw)

    @unittest.skipIf(os.name == "nt", "bash on Windows may be WSL's or Git's; the Linux run covers this")
    def test_env_value_rules(self):
        cases = [("K=plain\n", "plain"), ("export K = 'a b' # c\n", "'a b'"), ("export K = 'a b'\n", "a b"), ('K="x # y"\n', "x # y"),
                 ("K=1\nK=2\n", "2"), ("K=v # note\n", "v"), ("\ufeffK=bom\n", "bom"), ("KX=no\n", ""),
                 ("K=$(touch pwned)\n", "$(touch pwned)"), ("K=a\r\n", "a")]
        with tempfile.TemporaryDirectory() as td:
            for i, (text, want) in enumerate(cases):
                f = os.path.join(td, f"{i}.env")
                with open(f, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                out = subprocess.run(["bash", "-c", '. "$1"; env_value "$2" K', "x", os.path.join(STUDIO_DIR, "installer", "read_env.sh"), f],
                                     capture_output=True, text=True, cwd=td, timeout=20).stdout
                self.assertEqual(out, want, text)
                self.assertEqual(out, envfile.read_env_file(f)[0].get("K", ""), text)     # the same rule as envfile.py
            f = os.path.join(td, "u16.env")
            with open(f, "w", encoding="utf-16") as fh:
                fh.write("K=wide\n")
            out = subprocess.run(["bash", "-c", '. "$1"; env_value "$2" K', "x", os.path.join(STUDIO_DIR, "installer", "read_env.sh"), f],
                                 capture_output=True, text=True, timeout=20).stdout
            self.assertEqual(out, "wide")
            self.assertFalse(os.path.exists(os.path.join(td, "pwned")))


class TestInstallBat(unittest.TestCase):                        # B02, B15
    def test_guards(self):
        with open(os.path.join(STUDIO_DIR, "install.bat"), encoding="ascii") as f:
            bat = f.read()
        uv = bat.split("\n:check_uv", 1)[1].split("\n:candidate", 1)[0]
        self.assertIn('"%%~zU"=="0"', uv)
        self.assertIn("read_env.ps1", bat)
        self.assertNotIn('delims==" %%A in (".env")', bat)


class TestDirectDownloads(Tmp):
    """Face swap, restore and upscale models from the publishers' GitHub releases, checked by size and SHA256."""
    ZIP_URL = "https://github.com/deepinsight/insightface/releases/download/model-zoo/buffalo_l.zip"
    PTH_URL = "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth"

    def _runner(self, served):
        r = A.JobRunner()
        r.log = lambda text: None
        r.calls = []

        def fake(url, dest, headers=None, on_progress=None, retries=4, min_bytes=0):
            r.calls.append((url, headers))
            write(dest, served[url])
            return dest
        r.download_file_resumable = fake
        return r

    @staticmethod
    def _sha(data):
        import hashlib
        return hashlib.sha256(data).hexdigest()

    def _zip(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("buffalo_l/det_10g.onnx", b"D" * 3000)
            z.writestr("w600k_r50.onnx", b"R" * 4000)
            z.writestr("../evil.onnx", b"E" * 100)
        return buf.getvalue()

    def test_only_https_github_release_addresses(self):
        self.assertTrue(A._direct_url_ok(self.PTH_URL))
        for bad in ("http://github.com/a/b/releases/download/v1/x.pth", "https://evil.com/a/b/releases/download/v1/x.pth",
                    "https://github.com/a/b/raw/main/x.pth", "https://github.com.evil.com/a/b/releases/download/v1/x.pth"):
            self.assertFalse(A._direct_url_ok(bad), bad)

    def test_zip_serves_two_models_once_and_is_removed(self):
        data = self._zip()
        item = {"url": self.ZIP_URL, "bytes": len(data), "sha256": self._sha(data)}
        manifest = {"models": [
            {"id": "det", "name": "det", "comfy_subdir": "faceswap/buffalo_l", "min_bytes": 1000,
             "download": [{**item, "extract": ["det_10g.onnx"]}]},
            {"id": "rec", "name": "rec", "comfy_subdir": "faceswap/buffalo_l", "min_bytes": 1000,
             "download": [{**item, "extract": ["w600k_r50.onnx"]}]}]}
        r = self._runner({self.ZIP_URL: data})
        r._download_models({"download_models": ["det", "rec"], "hf_token": "hf_secret"}, manifest, "", self.td)
        folder = self.p("models", "faceswap", "buffalo_l")
        self.assertEqual(sorted(os.listdir(folder)), ["det_10g.onnx", "w600k_r50.onnx"])
        self.assertEqual(len(r.calls), 1, "the ZIP is downloaded once for both models")
        self.assertEqual(r.calls[0][1], {}, "GitHub never gets the HuggingFace token")
        self.assertFalse(os.path.exists(self.p("evil.onnx")) or os.path.exists(self.p("models", "evil.onnx")))
        self.assertFalse(os.path.exists(self.p("models", A.DIRECT_TMP)), "the archive is cleaned up")

    def test_wrong_checksum_is_refused_and_deleted(self):
        good = b"P" * 5000
        manifest = {"models": [{"id": "g", "name": "GFPGAN", "comfy_subdir": "faceswap", "min_bytes": 1000,
                                "download": [{"url": self.PTH_URL, "file": "GFPGANv1.4.pth", "bytes": len(good),
                                              "sha256": self._sha(good)}]}]}
        r = self._runner({self.PTH_URL: b"Q" * 5000})
        with self.assertRaises(A.InstallerError) as c:
            r._download_models({"download_models": ["g"]}, manifest, "", self.td)
        self.assertEqual(c.exception.code, "download_invalid")
        self.assertFalse(os.path.exists(self.p("models", "faceswap", "GFPGANv1.4.pth")))
        r = self._runner({self.PTH_URL: good})
        r._download_models({"download_models": ["g"]}, manifest, "", self.td)
        self.assertTrue(os.path.isfile(self.p("models", "faceswap", "GFPGANv1.4.pth")))

    def test_manifest_downloads_are_pinned_and_match_the_scan(self):
        for m in P.load_manifest()["models"]:
            for item in m.get("download") or []:
                self.assertTrue(A._direct_url_ok(item["url"]), item["url"])
                self.assertRegex(item.get("sha256", ""), r"^[0-9a-f]{64}$", m["id"])
                self.assertGreater(int(item.get("bytes") or 0), int(m.get("min_bytes") or 0), m["id"])
                names = item.get("extract") or [item["file"]]
                for n in names:
                    self.assertIn(n.lower(), [f.lower() for f in m["filenames"]], m["id"])
        ids = {m["id"] for m in P.load_manifest()["models"] if A.has_download(m)}
        for mid in ("faceswap_inswapper", "faceswap_det", "faceswap_rec", "faceswap_gfpgan", "faceswap_codeformer",
                    "image_realesrgan"):
            self.assertIn(mid, ids)


if __name__ == "__main__":
    unittest.main()
