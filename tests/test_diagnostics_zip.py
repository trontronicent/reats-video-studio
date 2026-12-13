"""Bug report ZIPs of studio (diag.py) and installer (installer/server.py): what goes in, what never does.
The GPU and RAM probes are mocked; nothing is sent anywhere."""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common as C  # noqa: E402
import diag  # noqa: E402
from installer import diagnostics as DG  # noqa: E402


def unzip(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n).decode("utf-8") for n in z.namelist()}


class TestStudioZip(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_diag_")
        self.env = os.path.join(self.td, ".env")
        with open(self.env, "w", encoding="utf-8") as f:
            f.write("HF_TOKEN=hf_supersecretvalue\nSTUDIO_PORT=8190\n")
        self.comfy_log = os.path.join(self.td, "comfy.log")
        with open(self.comfy_log, "w", encoding="utf-8") as f:
            f.write("loaded %s\\models\\x.safetensors\n" % os.path.expanduser("~"))

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def build(self, **probe):
        with mock.patch.object(diag.P, "probe_ram_and_os", **probe.get("ram", {"return_value": {"ram_gb": 64}})), \
                mock.patch.object(diag.P, "probe_gpu_and_cuda", **probe.get("gpu", {"return_value": {"name": "RTX"}})), \
                mock.patch.object(diag.config, "ENV_PATH", self.env), \
                mock.patch.dict(C.SRV, {"log_file": self.comfy_log}):
            return diag.build({"server": {"alive": False}})

    def test_contents_and_no_secrets(self):
        data, name = self.build()
        self.assertRegex(name, r"^reats-video-studio-diagnostics-.+\.zip$")
        files = unzip(data)
        for n in ("README.txt", "studio.json", "system.json", "packages.json", "env.txt", "settings.json", "comfyui_log.txt"):
            self.assertIn(n, files)
        blob = "\n".join(files.values())
        self.assertNotIn("hf_supersecretvalue", blob)
        self.assertNotIn(os.path.expanduser("~"), blob)
        self.assertIn("%USERPROFILE%", files["comfyui_log.txt"])
        self.assertIn("HF_TOKEN=<set, hidden>", files["env.txt"])
        system = json.loads(files["system.json"])
        self.assertEqual((system["ram_gb"], system["gpu"]["name"]), (64, "RTX"))
        self.assertIn("torch", json.loads(files["packages.json"]))
        studio = json.loads(files["studio.json"])
        self.assertEqual(studio["studio_version"], C.VERSION)

    def test_failing_probes_do_not_cost_the_report(self):
        data, _ = self.build(ram={"side_effect": OSError("no wmi")}, gpu={"side_effect": RuntimeError("no nvidia-smi")})
        system = json.loads(unzip(data)["system.json"])
        self.assertEqual((system["ram_probe_error"], system["gpu_probe_error"]), ("no wmi", "no nvidia-smi"))

    def test_without_comfy_log(self):
        with mock.patch.object(diag.P, "probe_ram_and_os", return_value={}), mock.patch.object(diag.P, "probe_gpu_and_cuda", return_value={}), \
                mock.patch.dict(C.SRV, {"log_file": ""}):
            self.assertNotIn("comfyui_log.txt", unzip(diag.build({}) [0]))


class TestHelpers(unittest.TestCase):
    def test_user_name_leftovers_are_hidden(self):
        with mock.patch.dict(os.environ, {"USERNAME": "Someone"}), mock.patch.object(DG, "_home_variants", return_value=[]):
            out = DG.anonymize(r"C:\Users\Someone\x and D:/Users/someone/y and C:\Users\SomeoneElse\z")
        self.assertEqual(out, r"C:\Users\%USERNAME%\x and D:/Users/%USERNAME%/y and C:\Users\SomeoneElse\z")
        with mock.patch.dict(os.environ, {"USERNAME": "ab"}), mock.patch.object(DG, "_home_variants", return_value=[]):
            self.assertEqual(DG.anonymize(r"C:\Users\ab\x"), r"C:\Users\ab\x")          # too short to replace safely

    def test_home_variants_without_home(self):
        with mock.patch.object(DG.os.path, "expanduser", return_value="~"):
            self.assertEqual(DG._home_variants(), [])

    def test_tail(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "log.txt")
            with open(p, "wb") as f:
                f.write(b"first line\n" + b"x" * 50 + b"\nlast line\n")
            self.assertTrue(DG.tail(p).startswith("first line"))
            cut = DG.tail(p, max_bytes=20)
            self.assertTrue(cut.startswith("[... only the last 0 KB ...]"))
            self.assertTrue(cut.endswith("last line\n"))
            self.assertNotIn("first line", cut)
        self.assertEqual(DG.tail(os.path.join(tempfile.gettempdir(), "does_not_exist_vs.log")), "")

    def test_masked_env_edge_cases(self):
        self.assertEqual(DG.masked_env(os.path.join(tempfile.gettempdir(), "no_such_dir_vs", ".env")), "# no .env file\n")
        with mock.patch.object(DG.envfile, "read_env_file", side_effect=ValueError("broken")):
            self.assertEqual(DG.masked_env("x"), "# .env could not be read: broken\n")
        with mock.patch.object(DG.envfile, "read_env_file", return_value=({"A": "1"}, ["line 3 ignored"], True)):
            self.assertEqual(DG.masked_env("x"), "A=1\n# warning: line 3 ignored\n")

    def test_filename_is_safe(self):
        name = DG.filename("p", "../1.0 beta\\x")                              # no separators, no spaces
        self.assertRegex(name, r"^p-\.\.1\.0betax-\d{8}-\d{6}\.zip$")
        self.assertRegex(DG.filename("p", ""), r"^p-x-")


class TestInstallerZip(unittest.TestCase):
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

    def boot(self):
        return {"versions": {}, "existing_env": {"HF_TOKEN": "hf_x***"}, "manifest": {"big": 1}, "gpu": {"name": "RTX"}}

    def test_zip_drops_secrets_and_manifest(self):
        cfg = {"hf_token": "hf_abc", "HF_TOKEN": "hf_def", "my_token_x": "z", "comfy_dir": os.path.expanduser("~") + "\\ComfyUI"}
        with mock.patch.object(self.S, "_bootstrap_payload", return_value=self.boot()):
            data, name = self.S._diagnostics_zip(cfg)
        files = unzip(data)
        self.assertRegex(name, r"^reats-video-studio-installer-diagnostics-")
        choices = json.loads(files["wizard_choices.json"])
        self.assertEqual(list(choices), ["comfy_dir"])
        self.assertTrue(choices["comfy_dir"].startswith("%USERPROFILE%"))
        probes = json.loads(files["installer.json"])["probes"]
        self.assertNotIn("existing_env", probes)
        self.assertNotIn("manifest", probes)
        self.assertIn("job.json", files)
        with mock.patch.object(self.S, "_bootstrap_payload", return_value=self.boot()):
            self.assertIn("wizard_choices.json", unzip(self.S._diagnostics_zip("not a dict")[0]))

    def post(self, path, body, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Installer-Token"] = self.S.SESSION_TOKEN
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, dict(r.getheaders()), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_route_needs_the_token_and_sends_a_zip(self):
        self.assertEqual(self.post("/api/diagnostics", {}, token=False)[0], 403)
        with mock.patch.object(self.S, "_diagnostics_zip", return_value=(b"PK\x03\x04", "x.zip")) as z:
            code, h, out = self.post("/api/diagnostics", {"cfg": {"mode": "fresh"}})
        self.assertEqual((code, h["Content-Type"], out), (200, "application/zip", b"PK\x03\x04"))
        self.assertIn('filename="x.zip"', h["Content-Disposition"])
        z.assert_called_once_with({"mode": "fresh"})


if __name__ == "__main__":
    unittest.main()
