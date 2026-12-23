r"""Copy of the libraries before an update (backup.py).  Run: venv\Scripts\python.exe -m unittest tests.test_backup"""
import os, shutil, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backup  # noqa: E402
import common as C  # noqa: E402

T0 = 1_760_000_000


class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = self.td.name

    def put(self, rel, text="{}"):
        f = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as fh:
            fh.write(text)

    def copies(self):
        d = os.path.join(self.root, "backups")
        return sorted(n for n in os.listdir(d) if n != "last_version") if os.path.isdir(d) else []

    def last(self):
        with open(os.path.join(self.root, "backups", "last_version")) as f:
            return f.read()

    def test_update_from_a_version_without_a_marker(self):
        for f in ("library.json", "editor_projects/p_1.json", "drafts/current.json", "drafts/named/n.json", ".env", "drafts/images/a.png"):
            self.put(f)
        dst = backup.before_update("0.9.4", self.root, T0)
        self.assertTrue(os.path.basename(dst).startswith("unknown_"))
        found = sorted(os.path.relpath(os.path.join(d, f), dst).replace(os.sep, "/") for d, _, fs in os.walk(dst) for f in fs)
        self.assertEqual(found, ["backups/last_version", "drafts/current.json", "drafts/named/n.json", "editor_projects/p_1.json", "library.json"])
        self.assertEqual(self.last(), "0.9.4")

    def test_same_version_copies_nothing(self):
        self.put("library.json")
        backup.before_update("0.9.4", self.root, T0)
        self.assertEqual(backup.before_update("0.9.4", self.root, T0 + 60), "")
        self.assertEqual(len(self.copies()), 1)

    def test_fresh_install_only_gets_the_marker(self):
        self.put("settings.json")
        self.assertEqual(backup.before_update("0.9.4", self.root, T0), "")
        self.assertEqual((self.copies(), self.last()), ([], "0.9.4"))

    def test_failed_copy_is_tried_again(self):
        self.put("library.json")
        with mock.patch.object(shutil, "copy2", side_effect=OSError("disk full")), mock.patch.object(C, "record_error") as err:
            self.assertEqual(backup.before_update("0.9.4", self.root, T0), "")
        err.assert_called_once()
        self.assertEqual(self.copies(), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "backups", "last_version")))
        self.assertTrue(backup.before_update("0.9.4", self.root, T0))

    def test_keeps_five_and_never_touches_other_folders(self):
        self.put("library.json")
        self.put("backups/mine/keep.txt")
        for n in range(7):
            backup.before_update("0.9.%d" % n, self.root, T0 + n * 60)
        self.assertEqual(self.copies()[-1], "mine")
        self.assertEqual([c.split("_")[0] for c in self.copies()[:-1]], ["0.9.1", "0.9.2", "0.9.3", "0.9.4", "0.9.5"])

    def test_the_measured_limits_are_copied_but_no_logs_or_videos(self):
        for f in ("results/run_a.json", "results/server_1.log", "results/x.mp4"):
            self.put(f)
        dst = backup.before_update("0.9.4", self.root, T0)
        self.assertEqual(os.listdir(os.path.join(dst, "results")), ["run_a.json"])

    def test_going_back_and_updating_again_copies_again(self):
        self.put("library.json", "[1]")
        dst = backup.before_update("0.9.4", self.root, T0)
        self.put("library.json", "[1, 2]")
        shutil.copytree(dst, self.root, dirs_exist_ok=True)           # what the README says; then 0.9.3 runs for a while
        self.put("library.json", "[1, 3]")
        again = backup.before_update("0.9.4", self.root, T0 + 60)
        with open(os.path.join(again, "library.json")) as f:
            self.assertEqual(f.read(), "[1, 3]")
        self.assertEqual((self.last(), backup.before_update("0.9.4", self.root, T0 + 90)), ("0.9.4", ""))

    def test_a_strange_version_name_does_not_copy_at_every_start(self):
        self.put("library.json")
        self.assertTrue(backup.before_update("nightly/../x", self.root, T0))
        self.assertEqual(backup.before_update("nightly/../x", self.root, T0 + 60), "")
        self.assertTrue(os.path.basename(backup.before_update("0.9.4", self.root, T0 + 120)).startswith("unknown_"))

    def test_marker_that_cannot_be_written_does_not_pile_up_copies(self):
        self.put("library.json")
        os.makedirs(os.path.join(self.root, "backups", "last_version"))        # a folder: open() fails
        with mock.patch.object(C, "record_error"):
            for n in range(3):
                self.assertEqual(backup.before_update("0.9.4", self.root, T0 + n), "")
        self.assertEqual(self.copies(), [])

    def test_old_copies_that_cannot_be_tidied_up_do_not_cost_the_new_one(self):
        self.put("library.json")
        with mock.patch.object(backup.os, "listdir", side_effect=PermissionError("locked")):
            dst = backup.before_update("0.9.4", self.root, T0)
        self.assertTrue(os.path.isfile(os.path.join(dst, "library.json")))
        self.assertEqual(self.last(), "0.9.4")

    def test_a_briefly_locked_file_is_copied_after_all(self):
        self.put("library.json", "[1]")
        real, calls = shutil.copy2, []

        def copy(a, b):
            calls.append(a)
            if len(calls) < 3:
                raise PermissionError("in use")
            return real(a, b)
        with mock.patch.object(shutil, "copy2", copy), mock.patch.object(backup.time, "sleep"):
            dst = backup.before_update("0.9.4", self.root, T0)
        with open(os.path.join(dst, "library.json")) as f:
            self.assertEqual(f.read(), "[1]")

    def test_two_copies_in_the_same_second_and_an_aborted_one(self):
        self.put("library.json")
        self.put("backups/copying.tmp/old.json")
        a = backup.before_update("0.9.4", self.root, T0)
        os.remove(os.path.join(self.root, "backups", "last_version"))
        b = backup.before_update("0.9.4", self.root, T0)
        self.assertNotEqual(a, b)
        self.assertEqual(sorted(os.listdir(b)), ["backups", "library.json"])


if __name__ == "__main__":
    unittest.main()
