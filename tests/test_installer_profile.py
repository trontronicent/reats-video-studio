"""Unit tests for portable installer profiles and headless profile runner."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

from installer import profile, server as srv


class InstallerProfileTests(unittest.TestCase):
    def test_sanitize_strips_secrets_and_unknown_keys(self):
        cfg = {
            "mode": "fresh",
            "comfy_dir": "/content/ComfyUI",
            "download_models": ["ltx_distilled"],
            "hf_token": "hf_secret_123",
            "clear_hf_token": True,
            "unknown_ui_flag": "ignore",
        }
        clean = profile.sanitize_profile(cfg)
        self.assertEqual(clean["mode"], "fresh")
        self.assertEqual(clean["comfy_dir"], "/content/ComfyUI")
        self.assertEqual(clean["download_models"], ["ltx_distilled"])
        self.assertNotIn("hf_token", clean)
        self.assertNotIn("clear_hf_token", clean)
        self.assertNotIn("unknown_ui_flag", clean)

    def test_encode_decode_roundtrip_token_json_and_file(self):
        cfg = {
            "mode": "fresh",
            "venv_action": "create",
            "venv_dir": "/content/reats-video-studio/venv",
            "comfy_action": "install",
            "comfy_dir": "/content/ComfyUI",
            "download_models": ["ltx_distilled", "gemma_3_12b"],
            "hf_token": "hf_should_never_be_saved",
            "lang": "de",
        }
        tok = profile.encode_profile(cfg)
        self.assertTrue(tok.startswith("vs1:"))
        self.assertNotIn("hf_should_never_be_saved", tok)

        dec = profile.decode_profile(tok)
        self.assertEqual(dec["mode"], "fresh")
        self.assertEqual(dec["download_models"], ["ltx_distilled", "gemma_3_12b"])
        self.assertNotIn("hf_token", dec)

        # Raw JSON
        dec_json = profile.decode_profile(json.dumps({"v": 1, "cfg": cfg}))
        self.assertEqual(dec_json["lang"], "de")
        self.assertNotIn("hf_token", dec_json)

        # File path
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "prof.json")
            profile.save_profile(p, cfg)
            dec_file = profile.decode_profile(p)
            self.assertEqual(dec_file["comfy_dir"], "/content/ComfyUI")
            self.assertNotIn("hf_token", dec_file)

    def test_decode_rejects_invalid_inputs(self):
        for bad in ("", "   ", "vs1:not_valid_base64!", "{bad json", json.dumps({"v": 99, "cfg": {"mode": "fresh"}})):
            with self.assertRaises(ValueError):
                profile.decode_profile(bad)

    def test_prepare_headless_cfg_injects_hf_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            with open(env_path, "w", encoding="utf-8") as fh:
                fh.write("HF_TOKEN=hf_from_env_file\n")

            with mock.patch.dict(os.environ, {}, clear=True):
                c1 = profile.prepare_headless_cfg({"mode": "fresh"}, env_path)
                self.assertEqual(c1["hf_token"], "hf_from_env_file")

            with mock.patch.dict(os.environ, {"HF_TOKEN": "hf_from_os_env"}, clear=True):
                c2 = profile.prepare_headless_cfg({"mode": "fresh"}, env_path)
                self.assertEqual(c2["hf_token"], "hf_from_os_env")

    def test_headless_runner_validation_error_and_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof_path = os.path.join(tmp, "last_profile.json")
            tok = profile.encode_profile({"mode": "fresh", "comfy_dir": "/content/ComfyUI"})

            # Validation fails
            with mock.patch.object(srv.actions, "validate_install_request", return_value={"ok": False, "errors": [{"key": "val.bad", "params": {}}], "warnings": []}):
                rc = srv._run_headless_profile(tok)
                self.assertEqual(rc, 1)

            # Validation passes and pipeline finishes with done (using real SSE string format)
            q_mock = mock.MagicMock()
            q_mock.get.return_value = 'event: log\ndata: {"line": "Step 1 ok"}\n\n'
            q_mock.empty.return_value = True
            with mock.patch.object(srv, "LAST_PROFILE_PATH", prof_path), \
                 mock.patch.object(srv.actions, "validate_install_request", return_value={"ok": True, "errors": [], "warnings": []}), \
                 mock.patch.object(srv.RUNNER, "subscribe", return_value=q_mock), \
                 mock.patch.object(srv.RUNNER, "unsubscribe"), \
                 mock.patch.object(srv.RUNNER, "start_pipeline", return_value={"ok": True}), \
                 mock.patch.object(srv.RUNNER, "snapshot", return_value={"status": "done"}):
                rc = srv._run_headless_profile(tok)
                self.assertEqual(rc, 0)
                self.assertTrue(os.path.isfile(prof_path))

    def test_colab_notebook_is_valid_json(self):
        nb_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "colab.ipynb")
        with open(nb_path, "r", encoding="utf-8") as fh:
            nb = json.load(fh)
        self.assertIn("cells", nb)
        cell2_src = "".join(nb["cells"][2]["source"])
        self.assertIn("INSTALL_PROFILE", cell2_src)
        self.assertIn("--apply-profile", cell2_src)


if __name__ == "__main__":
    unittest.main()
