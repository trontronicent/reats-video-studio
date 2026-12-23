r"""Fingerprint of the running code (build_info.py).  Run: venv\Scripts\python.exe -m unittest tests.test_build_info"""
import builtins, os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build_info  # noqa: E402


class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        os.makedirs(os.path.join(self.td.name, "installer"))
        os.makedirs(os.path.join(self.td.name, "static"))
        self.put("a.py", "1")
        self.put("installer/b.py", "1")
        self.w = build_info.Watch(self.td.name)

    def put(self, name, text):
        with open(os.path.join(self.td.name, *name.split("/")), "w") as f:
            f.write(text)

    def test_unchanged_files_are_not_stale(self):
        self.assertEqual(self.w.status(), {"build": self.w.build, "stale": False})
        os.utime(os.path.join(self.td.name, "a.py"), (1, 1))        # touched, same content
        self.assertFalse(self.w.status()["stale"])

    def test_changed_new_and_removed_python_files_are_stale(self):
        self.put("installer/b.py", "22")
        self.assertTrue(self.w.status()["stale"])
        self.put("installer/b.py", "1")
        self.assertFalse(self.w.status()["stale"])
        self.put("c.py", "1")
        self.assertTrue(self.w.status()["stale"])
        os.remove(os.path.join(self.td.name, "c.py"))
        os.remove(os.path.join(self.td.name, "a.py"))
        self.assertTrue(self.w.status()["stale"])

    def test_page_files_do_not_count(self):
        self.put("static/x.js", "1")
        self.assertFalse(self.w.status()["stale"])

    def test_a_file_locked_during_the_start_is_no_change(self):
        real, calls = builtins.open, []

        def locked(*a, **k):
            calls.append(a)
            if len(calls) < 4:
                raise PermissionError("locked")
            return real(*a, **k)
        with mock.patch.object(builtins, "open", locked), mock.patch.object(build_info.time, "sleep"):
            w = build_info.Watch(self.td.name)
        self.assertEqual(w.status(), {"build": self.w.build, "stale": False})

    def test_a_file_that_stays_locked_neither_blocks_the_start_nor_counts_as_a_change(self):
        with mock.patch.object(builtins, "open", side_effect=PermissionError("locked")), mock.patch.object(build_info.time, "sleep") as nap:
            w = build_info.Watch(self.td.name)
            self.assertFalse(w.status()["stale"])
        self.assertEqual(nap.call_count, 9)

    def test_a_locked_file_keeps_its_last_value(self):
        os.utime(os.path.join(self.td.name, "a.py"), (1, 1))
        with mock.patch.object(builtins, "open", side_effect=PermissionError("locked")):
            self.assertFalse(self.w.status()["stale"])


if __name__ == "__main__":
    unittest.main()
