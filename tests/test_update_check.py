r"""Update notice (update_check.py), without network.  Run: venv\Scripts\python.exe -m unittest tests.test_update_check"""
import os, shutil, sys, tempfile, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common as C  # noqa: E402
import drafts  # noqa: E402
import update_check as U  # noqa: E402

RELEASES = [{"tag_name": "v0.9.9", "body": "nine", "prerelease": True}, {"tag_name": "v0.9.10", "body": "ten", "prerelease": True},
            {"tag_name": "v2.0.0", "body": "secret", "draft": True}, {"tag_name": "nightly"}, "junk"]


class T(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        for p in (mock.patch.object(U, "FILE", os.path.join(td.name, "u.json")),
                  mock.patch.object(drafts, "PREFS", os.path.join(td.name, "prefs.json")),
                  mock.patch.dict(U.S, {"loaded": False, "checked": 0.0, "ok": True, "version": "", "notes": ""}),
                  mock.patch.dict(os.environ, {"STUDIO_UPDATE_CHECK": "1"}),
                  mock.patch.object(C, "VERSION", "0.9.4")):
            p.start()
            self.addCleanup(p.stop)
        self.fetch = mock.patch.object(U, "_fetch", return_value=RELEASES).start()
        self.addCleanup(mock.patch.stopall)

    def test_picks_the_highest_published_version(self):
        self.assertEqual(U.newest(RELEASES), ("0.9.10", "ten"))
        self.assertEqual(U.newest({"message": "rate limit"}), ("", ""))

    def test_asks_once_a_day_even_after_a_restart(self):
        self.assertEqual(U.check()["version"], "0.9.10")
        U.S.update(loaded=False, checked=0.0, version="")
        self.assertEqual(U.check()["version"], "0.9.10")
        self.assertEqual(self.fetch.call_count, 1)
        U.S["checked"] = time.time() - U.DAY - 1
        U.check()
        self.assertEqual(self.fetch.call_count, 2)

    def test_same_or_older_version_shows_nothing(self):
        for mine in ("0.9.10", "1.0.0", ""):
            with mock.patch.object(C, "VERSION", mine):
                U.check(force=True)
                self.assertEqual(U.available(), "")

    def test_switched_off_asks_only_on_request(self):
        drafts.prefs_set({"update_check": False})
        U.check()
        self.assertEqual(self.fetch.call_count, 0)
        self.assertEqual(U.check(force=True)["version"], "0.9.10")

    def test_test_copies_never_ask(self):
        with mock.patch.dict(os.environ, {"STUDIO_UPDATE_CHECK": "0"}):
            self.assertFalse(U.check(force=True)["allowed"])
        self.assertEqual(self.fetch.call_count, 0)

    def test_no_network_is_quiet_and_waits_a_day(self):
        self.fetch.side_effect = OSError("offline")
        self.assertFalse(U.check()["ok"])
        U.check()
        self.assertEqual(self.fetch.call_count, 1)

    def test_broken_cache_files_and_odd_answers(self):
        for text in ("", "[]", '{"checked": "x"}', '{"checked": NaN, "version": "9.0"}', '{"checked": Infinity}', '{"checked": 99999999999, "version": 5}'):
            with open(U.FILE, "w") as f:
                f.write(text)
            U.S.update(loaded=False, checked=0.0, version="")
            self.assertEqual(U.check()["version"], "0.9.10", text)
        for odd in (None, {}, [None, {"tag_name": 5}, {"tag_name": "v1.0-rc1"}, {"tag_name": "v" + "9" * 40}, {"tag_name": ["v1"]}]):
            self.assertEqual(U.newest(odd), ("", ""))

    def test_a_newer_studio_one_level_too_deep(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)

        def studio(name, version, files=("server.py", "editor.py", "static/editor.js")):
            for f in files + ("VERSION",):
                p = os.path.join(td.name, name, *f.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(version if f == "VERSION" else b"x")

        def look():
            U.NESTED["t"] = 0.0
            return U.nested()
        self.addCleanup(U.NESTED.update, t=0.0, found=None)
        with mock.patch.object(C, "HERE", td.name), mock.patch.object(C, "VERSION", "0.9.4"):
            self.assertIsNone(look())
            studio("old", b"0.9.3")
            studio("same", b"0.9.4")
            studio("installer", b"1.0.0", ("server.py", "static/index.html"))
            studio("half", b"0.9.9", ("server.py",))                  # still being unpacked
            studio("odd", b"\xff\xfe")
            studio("empty", b"")
            self.assertIsNone(look())
            studio("reats-video-studio", b"\xef\xbb\xbf0.9.5\r\n")
            studio("reats-video-studio-main", b"0.9.10")
            self.assertEqual(look(), {"name": "reats-video-studio-main", "version": "0.9.10"})
            shutil.rmtree(os.path.join(td.name, "reats-video-studio-main"))
            self.assertEqual(U.nested()["version"], "0.9.10")          # remembered for a moment
            self.assertEqual(look()["version"], "0.9.5")
        with mock.patch.object(C, "HERE", os.path.join(td.name, "gone")):
            self.assertIsNone(look())

    def test_the_real_folder_holds_no_second_studio(self):
        with mock.patch.object(C, "VERSION", "0.0.1"):
            U.NESTED["t"] = 0.0
            self.addCleanup(U.NESTED.update, t=0.0, found=None)
            self.assertIsNone(U.nested())

    def test_no_dot_while_switched_off(self):
        U.check()
        self.assertEqual(U.badge(), "0.9.10")
        drafts.prefs_set({"update_check": False})
        self.assertEqual(U.badge(), "")

    def test_the_request_names_neither_studio_version_nor_user(self):
        mock.patch.stopall()
        with mock.patch.object(U.urllib.request, "urlopen") as m:
            m.return_value.__enter__.return_value.read.return_value = b"[]"
            U._fetch()
        req = m.call_args[0][0]
        self.assertEqual((req.full_url, dict(req.header_items())), (U.API, {"Accept": "application/vnd.github+json", "User-agent": "video-studio"}))


if __name__ == "__main__":
    unittest.main()
