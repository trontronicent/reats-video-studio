"""Installer: direct model downloads from the publishers' GitHub releases (size + SHA256 checked, ZIP members by name)
and the cleanup suggestion in the install request. The network is mocked: download_file_resumable writes fixed bytes."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from installer import actions as A, cleanup_settings as CS, probes as P  # noqa: E402

GH = "https://github.com/org/repo/releases/download/v1/"
MODEL = b"\x08\x01" + b"m" * 2000                     # not a web page, not only zeros


def sha(b):
    return hashlib.sha256(b).hexdigest()


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("pack/", "")
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class Runner(A.JobRunner):
    """JobRunner with the network replaced by a dict url -> bytes; records what was fetched."""

    def __init__(self, served):
        super().__init__()
        self.served, self.fetched, self.events = served, [], []
        self.log = lambda text: self.events.append(("log", text))
        self.milestone = lambda status, key, **k: self.events.append((status, key))
        self._set_step = lambda step, **k: None

    def download_file_resumable(self, url, dest, *, headers=None, on_progress=None, retries=4, min_bytes=0):
        self.fetched.append((url, headers))
        data = self.served[url]
        if on_progress:
            on_progress(len(data) // 2, len(data), 1024.0)
            on_progress(len(data), 0, 1024.0)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        return dest


class Tmp(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_dl_")
        self.comfy = os.path.join(self.td, "ComfyUI")
        log = mock.patch.object(A, "LOG_FILE", os.path.join(self.td, "installer.log"))
        log.start()
        self.addCleanup(log.stop)

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def models(self, *parts):
        return os.path.join(self.comfy, "models", *parts)

    def run_dl(self, runner, specs, ids=None, cfg=None):
        manifest = {"models": specs}
        runner._download_models({"download_models": ids or [s["id"] for s in specs], **(cfg or {})}, manifest, "py", self.comfy)


class TestUrlRules(unittest.TestCase):
    def test_only_https_github_release_assets(self):
        self.assertTrue(A._direct_url_ok(GH + "x.onnx"))
        self.assertTrue(A._direct_url_ok("https://GitHub.com/o/r/releases/download/t/x"))
        for bad in ("http://github.com/o/r/releases/download/t/x", "https://github.com/o/r/blob/main/x",
                    "https://evil.example/o/r/releases/download/t/x", "https://github.com.evil.example/releases/download/x",
                    "file:///c:/x", "https://user@github.com:8443/releases/download/x"):
            self.assertFalse(A._direct_url_ok(bad), bad)

    def test_has_download(self):
        self.assertTrue(A.has_download({"hf_repo": "a/b"}))
        self.assertTrue(A.has_download({"download": [{"url": GH}]}))
        self.assertFalse(A.has_download({"hf_repo": "", "download": []}))

    def test_manifest_direct_downloads_are_well_formed(self):
        for m in P.load_manifest()["models"]:
            for item in m.get("download") or []:
                self.assertTrue(A._direct_url_ok(item["url"]), item["url"])
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(item["bytes"], 0)
                self.assertTrue(item.get("file") or item.get("extract"), m["id"])


class TestDirectFiles(Tmp):
    def spec(self, data=MODEL, **item):
        return {"id": "m1", "name": "Model One", "comfy_subdir": "faceswap", "min_bytes": 100,
                "download": [{"url": GH + "m1.onnx", "file": "m1.onnx", "bytes": len(data), "sha256": sha(data), **item}]}

    def test_file_is_fetched_without_the_hf_token_and_kept(self):
        r = Runner({GH + "m1.onnx": MODEL})
        self.run_dl(r, [self.spec()], cfg={"hf_token": "hf_secret"})
        with open(self.models("faceswap", "m1.onnx"), "rb") as f:
            self.assertEqual(f.read(), MODEL)
        self.assertEqual(r.fetched, [(GH + "m1.onnx", {})])
        self.assertIn(("done", "ms.model_done"), r.events)
        self.assertFalse(os.path.exists(self.models(A.DIRECT_TMP)))

    def test_present_file_is_not_fetched_again(self):
        os.makedirs(self.models("faceswap"))
        with open(self.models("faceswap", "m1.onnx"), "wb") as f:
            f.write(MODEL)
        r = Runner({})
        self.run_dl(r, [self.spec()])
        self.assertEqual(r.fetched, [])
        self.assertTrue(any(e[0] == "log" and "Already present" in e[1] for e in r.events))

    def test_wrong_checksum_deletes_the_file(self):
        r = Runner({GH + "m1.onnx": MODEL[:-1] + b"X"})
        with self.assertRaises(A.InstallerError) as cm:
            self.run_dl(r, [self.spec()])
        self.assertIn("checksum does not match", cm.exception.detail)
        self.assertFalse(os.path.exists(self.models("faceswap", "m1.onnx")))

    def test_wrong_size_deletes_the_file(self):
        r = Runner({GH + "m1.onnx": MODEL + b"extra"})
        with self.assertRaises(A.InstallerError):
            self.run_dl(r, [self.spec(sha256="")])
        self.assertFalse(os.path.exists(self.models("faceswap", "m1.onnx")))

    def test_without_checksum_size_alone_decides(self):
        r = Runner({GH + "m1.onnx": MODEL})
        self.run_dl(r, [self.spec(sha256="")])
        self.assertTrue(os.path.isfile(self.models("faceswap", "m1.onnx")))

    def test_disallowed_url_is_never_fetched(self):
        r = Runner({})
        with self.assertRaises(A.InstallerError) as cm:
            self.run_dl(r, [self.spec(url="https://evil.example/m1.onnx")])
        self.assertIn("not an allowed download address", cm.exception.detail)
        self.assertEqual(r.fetched, [])

    def test_verified_file_already_at_dest_skips_the_download(self):
        r = Runner({})
        dest = os.path.join(self.td, "a.bin")
        with open(dest, "wb") as f:
            f.write(MODEL)
        r._fetch_verified(GH + "a.bin", dest, {"sha256": sha(MODEL)}, lambda *a: None, 0)
        self.assertEqual(r.fetched, [])

    def test_model_without_any_source_is_skipped(self):
        r = Runner({})
        self.run_dl(r, [{"id": "x", "name": "X", "hf_repo": ""}, {"id": "y", "name": "Y"}], ids=["x", "gone", "y"])
        self.assertEqual([e for e in r.events if e[0] == "skip"], [("skip", "ms.model_local_only")] * 2)


class TestArchives(Tmp):
    def specs(self, data, det=("det.onnx",), rec=("rec.onnx",)):
        item = {"url": GH + "pack.zip", "bytes": len(data), "sha256": sha(data)}
        return [{"id": "det", "name": "Det", "comfy_subdir": "faceswap/buffalo_l", "min_bytes": 100, "download": [{**item, "extract": list(det)}]},
                {"id": "rec", "name": "Rec", "comfy_subdir": "faceswap/buffalo_l", "min_bytes": 100, "download": [{**item, "extract": list(rec)}]}]

    def test_one_zip_serves_two_models_and_only_named_members_land(self):
        data = zip_bytes({"pack/det.onnx": MODEL, "pack/rec.onnx": MODEL + b"r", "pack/README.md": b"x" * 500,
                          "../evil.onnx": MODEL})
        r = Runner({GH + "pack.zip": data})
        self.run_dl(r, self.specs(data))
        self.assertEqual(len(r.fetched), 1)                                    # fetched once for both models
        self.assertEqual(sorted(os.listdir(self.models("faceswap", "buffalo_l"))), ["det.onnx", "rec.onnx"])
        self.assertFalse(os.path.exists(os.path.join(self.comfy, "evil.onnx")))
        self.assertFalse(os.path.exists(self.models(A.DIRECT_TMP)))           # the archive is removed afterwards

    def test_member_names_match_case_insensitively(self):
        data = zip_bytes({"x/DET.ONNX": MODEL, "rec.onnx": MODEL})
        r = Runner({GH + "pack.zip": data})
        self.run_dl(r, self.specs(data))
        self.assertTrue(os.path.isfile(self.models("faceswap", "buffalo_l", "det.onnx")))

    def test_missing_member_fails_and_archive_is_still_removed(self):
        data = zip_bytes({"pack/rec.onnx": MODEL})
        r = Runner({GH + "pack.zip": data})
        with self.assertRaises(A.InstallerError) as cm:
            self.run_dl(r, self.specs(data))
        self.assertIn("det.onnx is missing", cm.exception.detail)
        self.assertFalse(os.path.exists(self.models(A.DIRECT_TMP)))

    def test_unusable_member_is_not_left_behind(self):
        data = zip_bytes({"det.onnx": b"\0" * 500, "rec.onnx": MODEL})
        r = Runner({GH + "pack.zip": data})
        with self.assertRaises(A.InstallerError):
            self.run_dl(r, self.specs(data), ids=["det"])
        folder = self.models("faceswap", "buffalo_l")
        self.assertEqual(os.listdir(folder), [])

    def test_present_members_skip_the_archive(self):
        folder = self.models("faceswap", "buffalo_l")
        os.makedirs(folder)
        for n in ("det.onnx", "rec.onnx"):
            with open(os.path.join(folder, n), "wb") as f:
                f.write(MODEL)
        r = Runner({})
        self.run_dl(r, self.specs(b"unused"))
        self.assertEqual(r.fetched, [])

    def test_cleanup_tolerates_a_locked_archive(self):
        data = zip_bytes({"det.onnx": MODEL, "rec.onnx": MODEL})
        r = Runner({GH + "pack.zip": data})
        real_remove = os.remove

        def remove(p):
            if p.endswith("pack.zip"):
                raise PermissionError(p)
            real_remove(p)

        with mock.patch.object(A.os, "remove", side_effect=remove):
            self.run_dl(r, self.specs(data))
        self.assertTrue(os.path.isfile(self.models(A.DIRECT_TMP, "pack.zip")))   # left, but the install went on


class TestCleanupInRequest(unittest.TestCase):
    def validate(self, cleanup):
        return A.validate_install_request({"mode": "config_only", "cleanup": cleanup}, P.load_manifest(), has_saved_hf_token=False)

    def test_values_below_default_are_refused(self):
        res = self.validate({"history_keep": 10})
        self.assertIn({"key": "val.bad_request", "params": {"field": "cleanup"}}, res["errors"])
        self.assertIn({"key": "val.bad_request", "params": {"field": "cleanup"}}, self.validate("x")["errors"])

    def test_defaults_and_never_pass_the_shape_check(self):
        for ok in (CS.defaults(), {"trash_days": 0}, None):
            res = self.validate(ok)
            self.assertNotIn({"key": "val.bad_request", "params": {"field": "cleanup"}}, res["errors"])


class TestWriteCleanupSettings(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp(prefix="vs_test_cs_")
        self.p = mock.patch.object(A, "STUDIO_DIR", self.td)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.td, ignore_errors=True)

    def test_written_only_for_fresh_and_config_only_without_a_file(self):
        vals = {**CS.defaults(), "trash_days": 30}
        self.assertEqual(A._write_cleanup_settings({"cleanup": vals}, "repair_venv"), "")
        self.assertEqual(A._write_cleanup_settings({"cleanup": None}, "fresh"), "")
        self.assertEqual(A._write_cleanup_settings({"cleanup": {"trash_days": 1}}, "fresh"), "")
        path = A._write_cleanup_settings({"cleanup": vals}, "fresh")
        with open(path, encoding="utf8") as f:
            self.assertEqual(json.load(f)["trash_days"], 30)
        self.assertEqual(A._write_cleanup_settings({"cleanup": CS.defaults()}, "config_only"), "")   # exists: untouched
        with open(path, encoding="utf8") as f:
            self.assertEqual(json.load(f)["trash_days"], 30)

    def test_race_and_unwritable_folder_fall_back_to_defaults(self):
        with mock.patch("builtins.open", side_effect=FileExistsError):
            self.assertEqual(A._write_cleanup_settings({"cleanup": CS.defaults()}, "fresh"), "")


if __name__ == "__main__":
    unittest.main()
