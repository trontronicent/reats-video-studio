r"""The installer stops with its browser page.  Run: venv\Scripts\python.exe -m unittest tests.test_installer_lifecycle"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from installer.lifecycle import Lifecycle  # noqa: E402


class T(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.life = Lifecycle(grace=4, clock=lambda: self.now)

    def after(self, seconds):
        self.now += seconds
        return self.life.verdict()

    def test_nothing_happens_before_the_first_page(self):
        self.assertEqual(self.after(10000), "")

    def test_closing_the_page_stops_even_a_running_job(self):
        self.life.connect("a")
        self.life.goodbye("a")                          # the dead stream may still be registered
        self.assertEqual(self.after(3), "")
        self.assertEqual(self.after(2), "closed")

    def test_a_reload_keeps_the_installer(self):
        self.life.connect("a")
        self.life.goodbye("a")
        self.now += 1
        self.life.page_loaded()
        self.life.connect("b")
        self.life.disconnect("a")
        self.assertEqual(self.after(600), "")

    def test_a_second_tab_keeps_the_installer(self):
        self.life.connect("a"); self.life.connect("b")
        self.life.goodbye("a")
        self.assertEqual(self.after(600), "")

    def test_a_frozen_or_discarded_tab_keeps_the_installer(self):
        self.life.connect("a")
        self.life.disconnect("a")                       # stream dropped without goodbye: the tab may come back
        self.assertEqual(self.after(6 * 3600), "")
        self.life.page_loaded(); self.life.connect("a2")
        self.life.goodbye("a2"); self.life.disconnect("a2")
        self.assertEqual(self.after(5), "closed")


if __name__ == "__main__":
    unittest.main()
