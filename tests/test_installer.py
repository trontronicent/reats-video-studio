"""Unit & smoke tests for the Reat's Video Studio Visual Browser Installer."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

STUDIO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if STUDIO_DIR not in sys.path:
    sys.path.insert(0, STUDIO_DIR)

from installer import actions as A, envfile, models as M, probes as P


class TestEnvFile(unittest.TestCase):
    def test_parse_quotes_comments_and_malformed(self):
        text = '\ufeff# header\nSTUDIO_PORT=8190 # inline\nCOMFYUI_DIR="C:\\My Folder\\ComfyUI"\nBAD_LINE_NO_EQ\n123BAD=x\nCUSTOM_KEY=hello_world\n'
        vals, warns = envfile.parse_env_text(text)
        self.assertEqual(vals["STUDIO_PORT"], "8190")
        self.assertEqual(vals["COMFYUI_DIR"], r"C:\My Folder\ComfyUI")
        self.assertEqual(vals["CUSTOM_KEY"], "hello_world")
        self.assertEqual(len(warns), 2)

    def test_atomic_write_preserves_custom_keys_and_creates_backup(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, ".env")
            with open(p, "w", encoding="utf-8") as f:
                f.write("STUDIO_PORT=8190\nMY_CUSTOM_VAR=keep_me\n")
            res = envfile.write_env_file(
                p,
                {
                    "STUDIO_PORT": "8195",
                    "MODEL_SEARCH_PATHS": r"D:\AI Models;E:\Shared\Models",
                    "HF_TOKEN": "hf_secret_1234567890",
                },
                installer_version="1.0.0",
                studio_version="0.8.0",
            )
            self.assertTrue(os.path.isfile(res["backup"]))
            vals, warns, existed = envfile.read_env_file(p)
            self.assertTrue(existed)
            self.assertEqual(warns, [])
            self.assertEqual(vals["STUDIO_PORT"], "8195")
            self.assertEqual(vals["MY_CUSTOM_VAR"], "keep_me")
            self.assertEqual(
                envfile.parse_search_paths(vals["MODEL_SEARCH_PATHS"]),
                [os.path.normpath(r"D:\AI Models"), os.path.normpath(r"E:\Shared\Models")],
            )
            masked = envfile.mask_secrets(vals)
            self.assertNotIn("secret", masked["HF_TOKEN"])

    def test_retired_keys_are_dropped_and_faceswap_dirs_kept(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, ".env")
            with open(p, "w", encoding="utf-8") as f:
                f.write("STUDIO_HOST=0.0.0.0\nSTUDIO_IMAGE_DIR=\nFACESWAP_MODEL_DIRS=D:\\A1111\\models\n")
            envfile.write_env_file(p, {}, create_backup=False)
            vals, _w, _e = envfile.read_env_file(p)
            for k in envfile.RETIRED_KEYS:
                self.assertNotIn(k, vals)
            self.assertEqual(vals["FACESWAP_MODEL_DIRS"], r"D:\A1111\models")


class TestModelsAndYaml(unittest.TestCase):
    def test_other_gemma_quantisation_counts_as_found(self):
        manifest = {"models": [{"id": "gemma3_text_encoder", "comfy_subdir": "text_encoders",
                                "filenames": ["gemma_3_12B_it_fp8_scaled.safetensors"], "size_gb": 12.3, "recommended": True}]}
        with tempfile.TemporaryDirectory() as td:
            res = M.scan_models([], td, "", manifest)
            self.assertFalse(res["models"][0]["found"])            # nothing there: the download stays preselected
            enc = os.path.join(td, "models", "text_encoders")
            os.makedirs(enc)
            with open(os.path.join(enc, "gemma-3-12b-it-Q4_K_M.safetensors"), "wb") as f:
                f.write(b"x" * 64)
            res = M.scan_models([], td, "", manifest)
            self.assertTrue(res["models"][0]["found"])
            self.assertIn("gemma-3-12b-it-Q4_K_M", res["models"][0]["matched_path"])
            self.assertTrue(os.path.isabs(res["models"][0]["matched_path"]))

    def test_scan_deduplication_and_part_ignore(self):
        manifest = {
            "models": [
                {
                    "id": "m1",
                    "name": "Test Model",
                    "filenames": ["test_model.safetensors"],
                    "size_gb": 10.0,
                    "min_bytes": 10,
                }
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            r1 = os.path.join(td, "dir1")
            r2 = os.path.join(td, "dir2")
            os.makedirs(r1)
            os.makedirs(r2)
            # Partial file should be ignored
            with open(os.path.join(r1, "test_model.safetensors.part"), "wb") as f:
                f.write(b"0" * 50)
            # Real files in both roots -> r1 wins by priority, 1 duplicate reported
            empty = b"\x02\x00\x00\x00\x00\x00\x00\x00{}"          # the smallest valid safetensors file
            with open(os.path.join(r1, "test_model.safetensors"), "wb") as f:
                f.write(empty)
            with open(os.path.join(r2, "test_model.safetensors"), "wb") as f:
                f.write(empty)

            res = M.scan_models([r1, r2], "", "", manifest)
            self.assertEqual(res["found_count"], 1)
            self.assertEqual(res["saved_gb"], 10.0)
            m = res["models"][0]
            self.assertTrue(m["found"])
            self.assertTrue(m["matched_path"].startswith(r1))
            self.assertEqual(m["duplicates"], 1)

    def test_extra_model_paths_preserves_existing_yaml(self):
        with tempfile.TemporaryDirectory() as td:
            comfy = os.path.join(td, "ComfyUI")
            ext = os.path.join(td, "SharedModels")
            os.makedirs(os.path.join(comfy, "models"))
            os.makedirs(os.path.join(ext, "checkpoints"))
            yaml_p = os.path.join(comfy, "extra_model_paths.yaml")
            with open(yaml_p, "w", encoding="utf-8") as f:
                f.write("a1111:\n    base_path: C:/SD/webui\n")

            r1 = M.sync_extra_model_paths(comfy, [ext])
            self.assertTrue(r1["ok"])
            self.assertTrue(os.path.isfile(r1["backup"]))
            with open(yaml_p, encoding="utf-8") as f:
                txt1 = f.read()
            self.assertIn("a1111:", txt1)
            self.assertIn("reats_video_studio_1:", txt1)

            # Re-run must replace block cleanly without duplicating it
            M.sync_extra_model_paths(comfy, [ext])
            with open(yaml_p, encoding="utf-8") as f:
                txt2 = f.read()
            self.assertEqual(txt2.count("reats_video_studio_1:"), 1)
            self.assertIn("a1111:", txt2)


class TestProbesAndI18n(unittest.TestCase):
    def test_i18n_parity(self):
        with open(os.path.join(STUDIO_DIR, "installer", "static", "i18n", "de.json"), encoding="utf-8") as f:
            de = json.load(f)
        with open(os.path.join(STUDIO_DIR, "installer", "static", "i18n", "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        self.assertEqual(set(de.keys()), set(en.keys()))

    def test_ram_and_port_probes(self):
        sys_info = P.probe_ram_and_os()
        self.assertGreater(sys_info["ram_total_gb"], 0.0)
        free_port = P.find_free_port(8220, 8260)
        self.assertGreater(free_port, 0)
        self.assertTrue(P.probe_port(free_port)["free"])
        import socket
        for host in ("0.0.0.0", "127.0.0.1"):
            with self.subTest(host=host), socket.socket() as s:
                s.bind((host, 0))
                s.listen()
                port = s.getsockname()[1]
                self.assertFalse(P._port_free(port))
                self.assertNotEqual(P.find_free_port(port, port), port)

    def test_search_paths_follow_the_file_system(self):
        same = ";".join([os.path.join("m", "Models"), os.path.join("m", "models")])
        self.assertEqual(len(envfile.parse_search_paths(same)), 1 if os.name == "nt" else 2)

    def test_comfyui_static_probe_on_local_install(self):
        local_comfy = os.path.join(os.path.dirname(STUDIO_DIR), "ComfyUI")
        if os.path.isdir(local_comfy):
            res = P.probe_comfyui(local_comfy)
            self.assertTrue(res["exists"])
            self.assertTrue(res["ok"], f"Missing native nodes: {res.get('missing_native_nodes')}")

    def test_live_installer_server_smoke(self):
        import threading
        import urllib.error
        import urllib.request
        from installer import server as S

        from unittest import mock
        gated = mock.patch.dict(S.MANIFEST, {"models": S.MANIFEST["models"] + [{"id": "test_gated", "name": "Gated Test Model", "category": "image_gen", "hf_repo": "org/gated", "hf_file": "g.safetensors",
                    "comfy_subdir": "checkpoints", "filenames": ["g.safetensors"], "size_gb": 1.0, "gated": True}]})
        gated.start()                                    # no gated model ships any more (Klein 9B is open), so bring one
        self.addCleanup(gated.stop)
        port = P.find_free_port(8230, 8260)
        srv = S.InstallerHTTPServer(("127.0.0.1", port), S.InstallerHandler)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            # 1. HTML loads with properly assigned window.__INSTALLER_TOKEN__
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                html = r.read().decode("utf-8")
                self.assertEqual(r.status, 200)
                self.assertIn(f'window.__INSTALLER_TOKEN__ = "{S.SESSION_TOKEN}";', html)
                self.assertNotIn("{{SESSION_TOKEN}}", html)

            # 2. Bootstrap endpoint returns versions + hardware + cpu + requirements + manifest
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/bootstrap", timeout=15) as r:
                boot = json.loads(r.read().decode("utf-8"))
                self.assertEqual(boot["versions"]["studio_version"], open(os.path.join(STUDIO_DIR, "VERSION"), encoding="utf-8").read().strip())
                self.assertEqual(boot["versions"]["installer_version"], "1.0.0")
                self.assertIn("gpu", boot)
                self.assertIn("cpu", boot)
                self.assertIn("requirements", boot)
                self.assertIn(boot["requirements"]["tier"], ("optimal", "good", "limited", "unsupported"))

            # 3. POST without token must be rejected with 403
            req_no_tok = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/probe/port",
                data=json.dumps({"port": port}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_no_tok, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            # 4. POST with valid token succeeds
            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/probe/port",
                data=json.dumps({"port": port}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Installer-Token": S.SESSION_TOKEN},
                method="POST",
            )
            with urllib.request.urlopen(req_ok, timeout=5) as r:
                res = json.loads(r.read().decode("utf-8"))
                self.assertFalse(res["free"])

            # 5. Pre-flight validation rejects colliding ports, missing ComfyUI, & gated model without HF token
            req_val = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/install/validate",
                data=json.dumps({
                    "mode": "manage_models",
                    "comfy_action": "existing",
                    "comfy_dir": r"C:\does_not_exist_comfy_xyz",
                    "studio_port": 8189,
                    "comfy_port": 8189,
                    "download_models": ["test_gated"],
                    "hf_token": "",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Installer-Token": S.SESSION_TOKEN},
                method="POST",
            )
            with urllib.request.urlopen(req_val, timeout=5) as r:
                vres = json.loads(r.read().decode("utf-8"))
                self.assertFalse(vres["ok"])
                keys = {e["key"] for e in vres["errors"]}
                self.assertIn("val.same_port", keys)
                self.assertIn("val.gated_needs_token", keys)
                self.assertIn("val.comfy_not_found", keys)
        finally:
            srv.shutdown()
            srv.server_close()


class TestRequirementsAndErrors(unittest.TestCase):
    def test_cpu_probe_and_requirement_tiers(self):
        cpu = P.probe_cpu()
        self.assertGreater(cpu["logical_threads"], 0)
        self.assertTrue(cpu["name"])

        tools_ok = {"git": {"installed": True}, "ffmpeg": {"installed": True}}
        # Optimal (24GB VRAM, 64GB RAM, 16 threads, driver 572)
        r_opt = P.evaluate_requirements(
            {"nvidia_found": True, "vram_gb": 24.0, "driver_num": 572.0, "driver_version": "572.10"},
            {"ram_total_gb": 64.0, "vcpp_ok": True},
            {"logical_threads": 16, "is_64bit": True},
            tools_ok,
        )
        self.assertEqual(r_opt["tier"], "optimal")

        # Limited (12GB VRAM, 32GB RAM)
        r_lim = P.evaluate_requirements(
            {"nvidia_found": True, "vram_gb": 12.0, "driver_num": 560.0, "driver_version": "560.0"},
            {"ram_total_gb": 32.0, "vcpp_ok": True},
            {"logical_threads": 8, "is_64bit": True},
            tools_ok,
        )
        self.assertEqual(r_lim["tier"], "limited")

        # Unsupported (no NVIDIA GPU)
        r_unsup = P.evaluate_requirements(
            {"nvidia_found": False, "vram_gb": 0.0, "driver_num": 0.0},
            {"ram_total_gb": 32.0, "vcpp_ok": False},
            {"logical_threads": 4, "is_64bit": True},
            {"git": {"installed": False}, "ffmpeg": {"installed": False}},
        )
        self.assertEqual(r_unsup["tier"], "unsupported")
        rec_keys = {r["key"] for r in r_unsup["recommendations"]}
        self.assertIn("rec.gpu_none", rec_keys)
        self.assertIn("rec.vcpp_missing", rec_keys)

    def test_error_classification(self):
        from installer import actions
        self.assertEqual(actions.classify_error(PermissionError("[WinError 32] file in use"))["error_code"], "file_locked")
        self.assertEqual(actions.classify_error(RuntimeError("HTTP 401 Unauthorized gated repo"))["error_code"], "hf_auth_required")
        self.assertEqual(actions.classify_error(RuntimeError("No space left on device (ENOSPC)"))["error_code"], "disk_full")
        self.assertEqual(actions.classify_error(TimeoutError("Connection timed out"))["error_code"], "network_error")
        self.assertEqual(actions.classify_error(RuntimeError("Git is required to auto-install ComfyUI"))["error_code"], "git_missing")

    def test_existing_venv_conflict_detection(self):
        fake_info = {
            "is_venv": False,
            "torch": {"installed": True, "version": "2.2.1+cu118", "cuda_available": False},
            "versions": {
                "torch": "2.2.1+cu118",
                "torchvision": "0.17.1+cpu",
                "numpy": "2.1.0",
                "onnxruntime": "1.18.0",
                "onnxruntime-gpu": "1.18.0",
            },
        }
        conflicts = P.analyze_venv_conflicts(fake_info, pip_check_lines=["foo 1.0 requires bar>=2.0, but you have bar 1.0."])
        codes = {c["code"] for c in conflicts}
        self.assertIn("not_a_venv", codes)
        self.assertIn("torch_cpu_only", codes)
        self.assertIn("torch_too_old", codes)
        self.assertIn("torch_abi_mismatch", codes)
        self.assertIn("onnxruntime_dual", codes)
        self.assertIn("numpy_abi_risk", codes)
        self.assertNotIn("diffusers_too_old", codes)              # diffusers is no longer used by the studio
        self.assertIn("pip_check", codes)


class TestInstallerRegressions(unittest.TestCase):
    def test_env_backslashes_and_utf16(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, ".env")
            value = r"\\server\share\new folder # 1"
            envfile.write_env_file(p, {"STUDIO_OUTPUT_DIR": value}, installer_version="1", studio_version="1")
            self.assertEqual(envfile.read_env_file(p)[0]["STUDIO_OUTPUT_DIR"], value)
            with open(p, "w", encoding="utf-16") as f:
                f.write("STUDIO_PORT=8333\n")
            self.assertEqual(envfile.read_env_file(p)[0]["STUDIO_PORT"], "8333")

    def test_ports_and_shapes_are_validated(self):
        from installer import actions
        manifest = P.load_manifest()
        self.assertIsNone(actions.parse_port("abc", 8190))
        self.assertIsNone(actions.parse_port(70000, 8190))
        self.assertEqual(actions.parse_port("", 8190), 8190)
        res = actions.validate_install_request({"mode": "wipe", "download_models": "x"}, manifest)
        self.assertEqual({e["key"] for e in res["errors"]}, {"val.bad_request"})

    def test_recreate_only_ever_deletes_real_venvs(self):
        from installer import actions
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "thesis.docx"), "w") as f:
                f.write("precious")
            root, key = actions.recreate_target({"venv_action": "create", "venv_dir": td})
            self.assertEqual((root, key), ("", "val.recreate_not_venv"))
        self.assertEqual(actions.recreate_target({"venv_action": "existing", "python_path": sys.executable})[0], "")

    def test_incomplete_download_never_becomes_a_model(self):
        import http.server
        import threading
        from installer import actions

        class Cut(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "1000")
                self.end_headers()
                self.wfile.write(b"x" * 100)
                self.close_connection = True

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cut)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as td:
                runner = A.JobRunner()
                runner.log = lambda text: None
                dest = os.path.join(td, "model.safetensors")
                with self.assertRaises(actions.InstallerError) as caught:
                    runner.download_file_resumable(f"http://127.0.0.1:{srv.server_address[1]}/m", dest, retries=1)
                self.assertEqual(caught.exception.code, "download_incomplete")
                self.assertFalse(os.path.exists(dest))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_token_wording_is_not_mistaken_for_a_login_problem(self):
        from installer import actions
        self.assertEqual(actions.classify_error(RuntimeError("download failed, hf_token was set"))["error_code"], "unexpected")

    def test_batch_files_are_ascii_with_crlf(self):
        from installer import actions
        with open(os.path.join(STUDIO_DIR, "install.bat"), "rb") as f:
            raw = f.read()
        raw.decode("ascii")
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        actions.LAUNCHER.encode("ascii")


class TestDamagedEnvironments(unittest.TestCase):
    def test_import_check_names_only_what_really_fails(self):
        broken = P.check_imports(sys.executable, [("fine", "json"), ("gone", "no_such_module_xyz"), ("also", "csv")])
        self.assertEqual(list(broken), ["gone"])
        self.assertIn("ModuleNotFoundError", broken["gone"])

    def test_marked_probe_output_survives_foreign_prints(self):
        out = "\n".join(["hello from a plugin", '@@base {"a": 1}', '@@full {"a": 2} trailing', "goodbye"])
        self.assertEqual(P._marked_json(out, "@@full "), {"a": 2})
        self.assertIsNone(P._marked_json("noise", "@@full "))

    def test_probe_does_not_wait_for_background_processes(self):
        import time
        code = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'], close_fds=False); "
                "print('done')")
        t = time.time()
        rc, out, _ = P._run([sys.executable, "-c", code], timeout=30)
        self.assertEqual((rc, out.strip()), (0, "done"))
        self.assertLess(time.time() - t, 6)

    def test_dependency_closure_never_contains_torch(self):
        deps = P.dependency_closure(sys.executable, ["aiohttp", "torch", "no-such-package"])
        self.assertNotIn("torch", deps)
        self.assertNotIn("no-such-package", deps)

    def test_launchers_guard_against_emptied_python(self):
        self.assertIn('if "%PY_SIZE%"=="0"', A.LAUNCHER)
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.bat"), encoding="ascii") as f:
            self.assertIn('if "%CAND_SIZE%"=="0"', f.read())


class TestRequirementsAudit(unittest.TestCase):
    def _comfy(self, root, requirements):
        os.makedirs(os.path.join(root, "comfy"))
        for name, text in (("main.py", ""), ("requirements.txt", requirements)):
            with open(os.path.join(root, name), "w", encoding="utf-8") as f:
                f.write(text)
        return root

    def test_existing_comfy_requirements_are_installed_for_a_new_or_repaired_venv(self):
        with tempfile.TemporaryDirectory() as td:
            comfy = self._comfy(os.path.join(td, "ComfyUI"), "einops\n")
            os.makedirs(os.path.join(comfy, "custom_nodes", "ComfyUI-SeedVR2_VideoUpscaler", "src"))
            cfg = {"comfy_action": "existing", "comfy_dir": comfy}
            for mode in ("fresh", "repair_venv"):
                steps = [s["id"] for s in A.JobRunner()._plan_steps(cfg, mode)]
                self.assertIn("comfyui", steps, mode)
                self.assertIn("nodes", steps, mode)           # SeedVR2 is already there and needs its packages too
            self.assertNotIn("comfyui", [s["id"] for s in A.JobRunner()._plan_steps(cfg, "config_only")])

    def test_health_check_names_missing_comfy_requirements(self):
        with tempfile.TemporaryDirectory() as td:
            comfy = self._comfy(td + "/c", "aiohttp>=1\nrvs-not-there\naiohttp==0.0.1\n\n#non essential dependencies:\nrvs-optional~=2.0\n")
            res = P.check_comfy_requirements(sys.executable, comfy)
            self.assertEqual(res["missing"][0], "rvs-not-there")
            self.assertTrue(res["missing"][1].startswith("aiohttp "), res)
            self.assertEqual(res["missing_optional"], ["rvs-optional"])

    def test_manifest_facts(self):
        man = P.load_manifest()
        wheels = {w["id"]: w["min_driver"] for w in man["cuda_wheels"]}
        self.assertEqual(wheels["cu130"], 580.0)              # CUDA 13.x applications need driver 580
        self.assertEqual(P._select_cuda_wheel(575.0, man)["id"], "cu128")
        extra = [p["pip"] for p in man["python_packages"]["image_and_faceswap"]]
        self.assertIn("onnxruntime-gpu", extra)
        self.assertFalse({"diffusers", "peft", "transformers", "accelerate"} & set(extra))   # FLUX.2 Klein runs in ComfyUI
        models = {m["id"]: m for m in man["models"]}
        self.assertNotIn("flux2_klein_9b", models)                       # open: no verified ComfyUI files yet
        for mid, part, fn in (("flux2_klein_4b", "transformer", "flux-2-klein-4b.safetensors"),
                              ("flux2_klein_qwen3_4b", "text_encoder", "qwen_3_4b.safetensors"), ("flux2_vae", "vae", "flux2-vae.safetensors")):
            m = models[mid]
            self.assertFalse(m["gated"])
            self.assertEqual((m["hf_repo"], m["filenames"], m["convert_from"]["part"]), ("Comfy-Org/Flux-2-Klein-4B", [fn], part))
            self.assertEqual(m["hf_file"], "split_files/%s/%s" % (m["comfy_subdir"], fn))
            self.assertNotIn("storage", m)
        import image_gen
        self.assertEqual({m["comfy_subdir"]: m["filenames"][0] for mid, m in models.items() if mid.startswith("flux2_")},
                         image_gen.KLEIN_MODELS["klein-4b"]["files"])     # the studio looks for exactly what the installer places
        with open(os.path.join(STUDIO_DIR, "image_gen.py"), encoding="utf-8") as f:
            img_src = f.read()
        for node in man["comfyui"]["image_native_nodes"]:
            self.assertIn(f'"{node}"', img_src, node)
        with open(os.path.join(STUDIO_DIR, "create.py"), encoding="utf-8") as f:
            src = f.read()
        for node in man["comfyui"]["required_native_nodes"]:
            self.assertIn(f'"{node}"', src, node)


class TestGemma(unittest.TestCase):
    def test_gemma_is_found_in_comfy_clip_and_search_paths(self):
        import modelpaths
        with tempfile.TemporaryDirectory() as td:
            comfy, extra = os.path.join(td, "ComfyUI"), os.path.join(td, "extra")
            for path in (os.path.join(comfy, "models", "text_encoders", "minimax.safetensors"),
                         os.path.join(comfy, "models", "clip", "q4", "gemma_3_12B.gguf"),
                         os.path.join(extra, "gemma_other.safetensors")):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").close()
            self.assertEqual(modelpaths.gemma_encoders(comfy), [os.path.join("q4", "gemma_3_12B.gguf")])
            self.assertIn("gemma_other.safetensors", modelpaths.gemma_encoders(comfy, [extra]))

    def test_enhancer_is_refused_without_gemma_and_defaults_are_complete(self):
        import create
        for key in ("port", "server_args", "ram_guard", "timeout", "idle_stop_min"):
            self.assertIn(key, create.DEF)
        saved = create._models
        try:
            create._models = lambda category: ["minimax.safetensors", "gemma_ok.safetensors"]
            create._require_gemma({"text_encoder": "gemma_ok.safetensors"})
            for name in ("minimax.safetensors", "gemma_gone.safetensors"):
                with self.assertRaises(create.Msg):
                    create._require_gemma({"text_encoder": name})
        finally:
            create._models = saved


class TestCleanupSuggestion(unittest.TestCase):
    """Step 5 suggests the settings page's cleanup thresholds; the installer may only create settings.json, never change it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = A.STUDIO_DIR
        A.STUDIO_DIR = self.tmp.name
        self.path = os.path.join(self.tmp.name, "settings.json")

    def tearDown(self):
        A.STUDIO_DIR = self.saved
        self.tmp.cleanup()

    def test_studio_and_installer_share_one_schema(self):
        from installer import cleanup_settings as CS
        with open(os.path.join(STUDIO_DIR, "settings.py"), encoding="utf-8") as f:
            self.assertIn("SCHEMA = CS.SCHEMA", f.read())
        self.assertEqual(CS.defaults()["history_keep"], 60)

    def test_bad_values_are_refused(self):
        manifest = P.load_manifest()
        for bad in ({"history_keep": 1}, {"history_keep": 59}, {"uploads_days": 3}, {"trash_days": True}, {"nope": 3}, {"proxy_days": "7"}, [1]):
            res = A.validate_install_request({"mode": "fresh", "cleanup": bad}, manifest)
            self.assertIn({"key": "val.bad_request", "params": {"field": "cleanup"}}, res["errors"], bad)

    def test_written_only_when_missing(self):
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"trash_days": 30}}, "fresh"), self.path)
        with open(self.path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["trash_days"], 30)
        self.assertEqual(d["history_keep"], 60)
        # a second run, even with lower values, leaves the file alone
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"trash_days": 1}}, "config_only"), "")
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["trash_days"], 30)

    def test_not_written_for_other_modes_or_bad_values(self):
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"trash_days": 30}}, "repair_venv"), "")
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"trash_days": -1}}, "fresh"), "")
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"input_days": 2}}, "fresh"), "")   # below the default
        self.assertEqual(A._write_cleanup_settings({"cleanup": None}, "fresh"), "")
        self.assertFalse(os.path.exists(self.path))

    def test_never_is_accepted(self):
        """0 means "do not delete automatically": it deletes nothing, so the installer may suggest it too."""
        never = {"uploads_days": 0, "history_keep": 0, "trash_days": 0}
        res = A.validate_install_request({"mode": "fresh", "cleanup": never}, P.load_manifest())
        self.assertNotIn({"key": "val.bad_request", "params": {"field": "cleanup"}}, res["errors"])
        self.assertEqual(A._write_cleanup_settings({"cleanup": never}, "fresh"), self.path)
        with open(self.path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual((d["uploads_days"], d["history_keep"], d["trash_days"], d["input_days"]), (0, 0, 0, 7))

    def test_read_file_marks_broken_files_as_existing(self):
        from installer import cleanup_settings as CS
        self.assertEqual(CS.read_file(self.tmp.name), (CS.defaults(), False))
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{oops")
        self.assertEqual(CS.read_file(self.tmp.name), (CS.defaults(), True))
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"history_keep": 9999, "trash_days": 3}, f)
        self.assertEqual(CS.read_file(self.tmp.name)[0], {**CS.defaults(), "trash_days": 3})


class TestDiagnostics(unittest.TestCase):
    """Bug report ZIPs of studio and installer: no secrets, no Windows user name."""

    def test_home_folder_and_user_name_are_hidden(self):
        from installer import diagnostics as DG
        home = os.path.expanduser("~")
        text = "a " + home + "\\x b " + home.replace("\\", "/") + "/y c " + home.upper() + "\\z"
        out = DG.anonymize(text)
        self.assertNotIn(os.path.basename(home), out.replace(DG.home_mark(), ""))
        self.assertEqual(out.count(DG.home_mark()), 3)

    def test_user_name_in_foreign_home_paths_is_hidden(self):
        from unittest import mock
        from installer import diagnostics as DG
        for var in ("USERNAME", "USER"):
            env = {k: v for k, v in os.environ.items() if k not in ("USERNAME", "USER")}
            env[var] = "kasimir"
            with mock.patch.dict(os.environ, env, clear=True):
                out = DG.anonymize("C:/Users/kasimir/x and /home/kasimir/.cache and /home/kasimirx/y")
            self.assertEqual(out, "C:/Users/%USERNAME%/x and /home/%USERNAME%/.cache and /home/kasimirx/y", var)

    def test_env_secrets_are_hidden(self):
        from installer import diagnostics as DG
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            with open(p, "w", encoding="utf-8") as f:
                f.write("HF_TOKEN=hf_abcdefghijklmnop\nSTUDIO_PORT=8190\nMY_API_KEY=xyz123\nEMPTY_TOKEN=\n")
            out = DG.masked_env(p)
        self.assertNotIn("hf_abcdefghijklmnop", out)
        self.assertNotIn("xyz123", out)
        self.assertIn("HF_TOKEN=<set, hidden>", out)
        self.assertIn("EMPTY_TOKEN=<empty>", out)
        self.assertIn("STUDIO_PORT=8190", out)

    def test_zip_has_readme_and_skips_empty_parts(self):
        import io
        import zipfile
        from installer import diagnostics as DG
        data = DG.build({"a.json": {"x": 1}, "b.txt": "", "c.txt": "log line"}, "test")
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        self.assertEqual(sorted(names), ["README.txt", "a.json", "c.txt"])
        self.assertTrue(DG.filename("p", "0.8.5").startswith("p-0.8.5-"))


if __name__ == "__main__":
    unittest.main()
