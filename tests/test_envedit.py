"""The .env part of the settings page: what may change, checks, consequences, writing through installer.envfile."""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import config  # noqa: E402


class TestConfigMemory(unittest.TestCase):
    def test_load_env_remembers_values_and_overrides(self):
        tmp = tempfile.mkdtemp(prefix="vs_test_cfg_")
        saved = (config._LOADED, config.ENV_PATH, dict(config.LOADED), set(config.OVERRIDDEN), config.locate_env_file)
        env = os.path.join(tmp, ".env")
        with open(env, "w") as f:
            f.write("VS_TEST_A=1\nVS_TEST_B=2\n")
        os.environ["VS_TEST_B"] = "from-windows"
        try:
            config.locate_env_file = lambda: env
            config.load_env(force=True)
            self.assertEqual(config.LOADED["VS_TEST_A"], "1")
            self.assertIn("VS_TEST_B", config.OVERRIDDEN)
            self.assertNotIn("VS_TEST_A", config.OVERRIDDEN)
        finally:
            for k in ("VS_TEST_A", "VS_TEST_B"):
                os.environ.pop(k, None)
            config._LOADED, config.ENV_PATH, config.locate_env_file = saved[0], saved[1], saved[4]
            config.LOADED.clear(); config.LOADED.update(saved[2])
            config.OVERRIDDEN.clear(); config.OVERRIDDEN.update(saved[3])
            shutil.rmtree(tmp, ignore_errors=True)


import common as C  # noqa: E402
import envedit  # noqa: E402
from installer import envfile  # noqa: E402


class EnvSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vs_test_envedit_")
        self.env = os.path.join(self.tmp, ".env")
        self.comfy = os.path.join(self.tmp, "ComfyUI")
        os.makedirs(os.path.join(self.comfy, "output"))
        envfile.write_env_file(self.env, {"COMFYUI_DIR": self.comfy, "STUDIO_PORT": "8190", "COMFYUI_PORT": "8189",
                                          "HF_TOKEN": "hf_secret", "MY_VAR": "keep me"}, create_backup=False)
        self.saved = (envedit.path, dict(config.LOADED), set(config.OVERRIDDEN))
        envedit.path = lambda: self.env
        config.LOADED.clear(); config.LOADED.update(envfile.read_env_file(self.env)[0])
        config.OVERRIDDEN.clear()

    def tearDown(self):
        envedit.path = self.saved[0]
        config.LOADED.clear(); config.LOADED.update(self.saved[1])
        config.OVERRIDDEN.clear(); config.OVERRIDDEN.update(self.saved[2])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def base(self):
        with open(self.env, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()


class TestEnvEdit(EnvSandbox):
    def test_load_hides_the_token(self):
        d = envedit.load()
        self.assertTrue(d["has_token"])
        self.assertNotIn("HF_TOKEN", d["values"])
        self.assertNotIn("hf_secret", str(d))
        self.assertEqual(d["values"]["COMFYUI_DIR"], self.comfy)
        self.assertIn("COMFYUI_DIR", d["installer_only"])
        self.assertFalse(d["restart_needed"])

    def test_checks(self):
        busy = __import__("socket").socket()
        busy.bind(("127.0.0.1", 0))
        busy_port = busy.getsockname()[1]
        try:
            pv = envedit.preview(self.base(), {"STUDIO_PORT": str(busy_port), "COMFYUI_PORT": "80",
                                               "STUDIO_OUTPUT_DIR": os.path.join(self.tmp, "nope"),
                                               "FFMPEG_PATH": r"\\server\share\ffmpeg.exe", "FFPROBE_PATH": os.path.join(self.tmp, "nope.exe"),
                                               "COMFYUI_MANAGED": "maybe"})
        finally:
            busy.close()
        e = {k: v["key"] for k, v in pv["errors"].items()}
        self.assertEqual(e, {"STUDIO_PORT": "env.err_port_busy", "COMFYUI_PORT": "env.err_port", "STUDIO_OUTPUT_DIR": "env.err_dir",
                             "FFMPEG_PATH": "env.err_unc", "FFPROBE_PATH": "env.err_missing", "COMFYUI_MANAGED": "env.err_bool"})
        pv = envedit.preview(self.base(), {"STUDIO_PORT": "8190", "COMFYUI_PORT": "8190"})
        self.assertEqual(pv["errors"]["COMFYUI_PORT"]["key"], "env.err_port_same")

    def test_installer_only_and_unknown_keys_are_refused(self):
        with self.assertRaises(C.Msg):
            envedit.preview(self.base(), {"STUDIO_PYTHON": "C:/x/python.exe"})
        with self.assertRaises(C.Msg):
            envedit.preview(self.base(), {"MY_VAR": "x"})

    def test_stale_base_is_refused(self):
        with self.assertRaises(C.Msg) as cm:
            envedit.preview("0" * 40, {"COMFYUI_EXTRA_ARGS": "--lowvram"})
        self.assertEqual(cm.exception.key, "err.env_changed")

    def test_consequences(self):
        out2 = os.path.join(self.tmp, "out2")
        os.makedirs(out2)
        import create
        saved = (C.OUT, list(create.LIB["items"]))
        C.OUT = os.path.join(self.comfy, "output")
        open(os.path.join(C.OUT, "a.mp4"), "w").close()
        create.LIB["items"][:] = [{"id": "1", "file": "a.mp4"}, {"id": "2", "file": "gone.mp4"}]
        try:
            pv = envedit.preview(self.base(), {"STUDIO_OUTPUT_DIR": out2, "COMFYUI_EXTRA_ARGS": "--listen 0.0.0.0",
                                               "MODEL_SEARCH_PATHS": self.tmp, "STUDIO_PORT": "8290"})
        finally:
            C.OUT = saved[0]
            create.LIB["items"][:] = saved[1]
        self.assertEqual(pv["errors"], {})
        notes = {r["key"]: [n["key"] for n in r["notes"]] for r in pv["rows"]}
        self.assertEqual(notes["STUDIO_OUTPUT_DIR"], ["env.note_orphans"])
        self.assertEqual(pv["rows"][[r["key"] for r in pv["rows"]].index("STUDIO_OUTPUT_DIR")]["notes"][0]["params"], {"n": 1})
        self.assertEqual(notes["COMFYUI_EXTRA_ARGS"], ["env.note_listen"])
        self.assertEqual(notes["MODEL_SEARCH_PATHS"], ["env.note_yaml"])
        self.assertEqual(notes["STUDIO_PORT"], ["env.note_address"])

    def test_overridden_value_is_flagged(self):
        config.OVERRIDDEN.add("COMFYUI_EXTRA_ARGS")
        pv = envedit.preview(self.base(), {"COMFYUI_EXTRA_ARGS": "--lowvram"})
        self.assertEqual(pv["rows"][0]["notes"][0]["key"], "env.note_overridden")

    def test_save_keeps_token_and_own_variables_and_syncs_yaml(self):
        ext = os.path.join(self.tmp, "Shared Models")
        os.makedirs(os.path.join(ext, "checkpoints"))
        res = envedit.save(self.base(), {"COMFYUI_EXTRA_ARGS": r"--output-directory D:\out", "HF_TOKEN": None,
                                         "MODEL_SEARCH_PATHS": ext})
        self.assertTrue(res["saved"])
        vals = envfile.read_env_file(self.env)[0]
        self.assertEqual(vals["HF_TOKEN"], "hf_secret")
        self.assertEqual(vals["MY_VAR"], "keep me")
        self.assertEqual(vals["COMFYUI_EXTRA_ARGS"], r"--output-directory D:\out")
        self.assertTrue(res["restart_needed"])
        with open(os.path.join(self.comfy, "extra_model_paths.yaml"), encoding="utf8") as f:
            self.assertIn("Shared Models", f.read())
        self.assertEqual(len([n for n in os.listdir(self.tmp) if n.startswith(".env.bak.")]), 1)
        envedit.save(self.base(), {"HF_TOKEN": ""})
        self.assertEqual(envfile.read_env_file(self.env)[0]["HF_TOKEN"], "")

    def test_broken_yaml_does_not_undo_the_saved_env(self):
        ext = os.path.join(self.tmp, "Shared Models")
        os.makedirs(os.path.join(ext, "checkpoints"))
        with open(os.path.join(self.comfy, "extra_model_paths.yaml"), "wb") as f:
            f.write(b"a: 1\n\0binary")
        res = envedit.save(self.base(), {"MODEL_SEARCH_PATHS": ext})
        self.assertTrue(res["saved"])
        self.assertFalse(res["yaml"]["ok"])
        self.assertEqual(envfile.read_env_file(self.env)[0]["MODEL_SEARCH_PATHS"], ext)

    def test_save_with_errors_writes_nothing(self):
        before = self.base()
        with self.assertRaises(C.Msg):
            envedit.save(before, {"COMFYUI_PORT": "1"})
        self.assertEqual(self.base(), before)

    def test_ffmpeg_must_answer(self):
        bad = os.path.join(self.tmp, "fake.exe")
        with open(bad, "wb") as f:
            f.write(b"not a program")
        pv = envedit.preview(self.base(), {"FFMPEG_PATH": bad})
        self.assertEqual(pv["errors"]["FFMPEG_PATH"]["key"], "env.err_program")
        real = C.find_bin("ffmpeg")
        if real and os.path.isfile(real):
            self.assertEqual(envedit.preview(self.base(), {"FFMPEG_PATH": real})["errors"], {})


import http.client  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402


class TestEnvEndpoints(EnvSandbox):
    @classmethod
    def setUpClass(cls):
        import server
        cls.srv = server.Server(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, p, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        c.request(method, p, body=json.dumps(body) if body is not None else None, headers={"Content-Type": "application/json"})
        r = c.getresponse()
        d = json.loads(r.read() or b"{}")
        c.close()
        return r.status, d

    def test_flow(self):
        code, d = self.call("GET", "/api/settings/env")
        self.assertEqual(code, 200)
        self.assertNotIn("hf_secret", json.dumps(d))
        code, pv = self.call("POST", "/api/settings/env/preview", {"base": d["base"], "changes": {"COMFYUI_EXTRA_ARGS": "--lowvram"}})
        self.assertEqual((code, pv["rows"][0]["new"]), (200, "--lowvram"))
        code, res = self.call("POST", "/api/settings/env/save", {"base": d["base"], "changes": {"COMFYUI_EXTRA_ARGS": "--lowvram"}})
        self.assertEqual((code, res["saved"]), (200, True))
        code, err = self.call("POST", "/api/settings/env/save", {"base": d["base"], "changes": {"COMFYUI_EXTRA_ARGS": "--x"}})
        self.assertEqual((code, err["key"]), (400, "err.env_changed"))

    def test_bad_request_shapes(self):
        base = self.base()
        code, err = self.call("POST", "/api/settings/env/save", {"base": base, "changes": ["COMFYUI_PORT", "1"]})
        self.assertEqual((code, err["key"]), (400, "err.env_invalid"))
        code, err = self.call("POST", "/api/settings/env/preview", {"base": 5, "changes": {}})
        self.assertEqual((code, err["key"]), (400, "err.env_changed"))
        self.assertEqual(self.base(), base)

    def test_open_installer_refuses_without_desktop(self):
        import platform_compat as PC
        with mock.patch.object(PC, "has_desktop", return_value=False), mock.patch("subprocess.Popen") as popen:
            code, err = self.call("POST", "/api/settings/open_installer", {})
        self.assertEqual((code, err["key"]), (400, "err.installer_no_desktop"))
        self.assertEqual(err["params"]["launcher"], PC.launcher("install"))
        popen.assert_not_called()

    def test_open_installer_on_linux(self):
        import platform_compat as PC
        with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC, "has_desktop", return_value=True), \
                mock.patch.object(PC, "terminal_command", return_value=None), mock.patch("subprocess.Popen") as popen:
            code, err = self.call("POST", "/api/settings/open_installer", {})
        self.assertEqual((code, err["key"], err["params"]["launcher"]), (400, "err.installer_no_terminal", "install.sh"))
        popen.assert_not_called()
        with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC, "has_desktop", return_value=True), \
                mock.patch.object(PC, "terminal_command", side_effect=lambda argv: ["term", "-e", *argv]), \
                mock.patch("subprocess.Popen") as popen:
            code, body = self.call("POST", "/api/settings/open_installer", {})
        self.assertEqual((code, body), (200, {"ok": True}))
        argv = popen.call_args.args[0]
        self.assertEqual(argv[:3], ["term", "-e", "bash"])
        self.assertTrue(argv[3].endswith("install.sh"))
        self.assertTrue(popen.call_args.kwargs.get("start_new_session"))

    def test_platform_route(self):
        import platform_compat as PC
        code, body = self.call("GET", "/api/platform")
        self.assertEqual((code, body["launcher"]), (200, PC.launcher("install")))


if __name__ == "__main__":
    unittest.main()
