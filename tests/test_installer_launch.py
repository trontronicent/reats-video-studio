"""installer/launch.py with every outside effect mocked: port rules from .env and the environment, the Python check,
the child environment, waiting for the studio and main() for every exit path."""
import os, shutil, socket, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from installer import launch as L


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, True)
        self.studio = os.path.join(self.td, "video_studio")
        os.makedirs(self.studio)
        env = mock.patch.dict(os.environ, {"STUDIO_PORT": ""})
        env.start()
        self.addCleanup(env.stop)

    def env(self, folder, text):
        with open(os.path.join(folder, ".env"), "w", encoding="utf8") as f:
            f.write(text)

    def test_default(self):
        self.assertEqual(L.settings(self.studio), {"port": 8190, "url": "http://127.0.0.1:8190", "python": "", "warning": ""})

    def test_env_file_and_parent_folder(self):
        self.env(self.td, "STUDIO_PORT=8300\nSTUDIO_PYTHON= C:/py/python.exe \n")
        s = L.settings(self.studio)
        self.assertEqual((s["port"], s["python"], s["warning"]), (8300, "C:/py/python.exe", ""))
        self.env(self.studio, "STUDIO_PORT=8400x\n")        # the studio's own .env wins over the parent's
        s = L.settings(self.studio)
        self.assertEqual(s["port"], 8400)
        self.assertIn("using 8400", s["warning"])

    def test_bad_ports_and_environment(self):
        for raw in ("80", "99999", "abc"):
            with self.subTest(raw=raw), mock.patch.dict(os.environ, {"STUDIO_PORT": raw}):
                s = L.settings(self.studio)
                self.assertEqual(s["port"], 8190)
                self.assertIn("not a usable port", s["warning"])
        self.env(self.studio, "STUDIO_PORT=8300\n")
        with mock.patch.dict(os.environ, {"STUDIO_PORT": "8500"}):
            self.assertEqual(L.settings(self.studio)["port"], 8500)


class TestPython(unittest.TestCase):
    def test_python_problem(self):
        td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, td, True)
        self.assertEqual(L.python_problem(""), "python_not_found")
        self.assertEqual(L.python_problem(os.path.join(td, "nope.exe")), "python_not_found")
        empty = os.path.join(td, "python.exe")
        open(empty, "w").close()
        self.assertEqual(L.python_problem(empty), "python_broken")
        with open(empty, "w") as f:
            f.write("x")
        with mock.patch.object(L.P, "_run", return_value=(0, "", "")) as run:
            self.assertEqual(L.python_problem(empty), "")
        self.assertEqual(run.call_args.args[0], [empty, "-I", "-c", "pass"])
        with mock.patch.object(L.P, "_run", return_value=(1, "", "boom")):
            self.assertEqual(L.python_problem(empty), "python_broken")

    def test_child_env(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": "x", "pythonhome": "y", "KEEP": "1"}):
            env = L.child_env(8300)
        self.assertEqual((env["STUDIO_PORT"], env["KEEP"]), ("8300", "1"))
        self.assertFalse({"PYTHONPATH", "PYTHONHOME", "pythonhome"} & set(env))


class TestWaiting(unittest.TestCase):
    def test_listening(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        try:
            self.assertTrue(L.listening(port))
        finally:
            s.close()

    def test_wait_until_up(self):
        proc = mock.MagicMock()
        proc.poll.return_value = None
        with mock.patch.object(L, "listening", side_effect=[False, True]), mock.patch.object(L.time, "sleep"):
            self.assertEqual(L.wait_until_up(proc, 1, 60), "up")
        proc.poll.return_value = 1
        self.assertEqual(L.wait_until_up(proc, 1, 60), "exited")
        self.assertEqual(L.wait_until_up(proc, 1, -1), "starting")

    def test_say_survives_a_broken_console(self):
        with mock.patch("builtins.print", side_effect=UnicodeError("cp850")):
            L.say("Grüsse")
        with mock.patch("builtins.print") as pr:
            L.say("hi")
        self.assertEqual(pr.call_args.args[0], "[Reat's Video Studio] hi")


class TestMain(unittest.TestCase):
    def setUp(self):
        self.said = []
        for name, kw in (("settings", {"return_value": {"port": 8190, "url": "http://127.0.0.1:8190", "python": "", "warning": "careful"}}),
                         ("say", {"side_effect": self.said.append})):
            p = mock.patch.object(L, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(L.webbrowser, "open")
        self.browser = p.start()
        self.addCleanup(p.stop)

    def test_already_running(self):
        with mock.patch.object(L.P, "probe_port", return_value={"free": False, "service": "video_studio"}):
            self.assertEqual(L.main([]), 0)
            self.browser.assert_called_once_with("http://127.0.0.1:8190")
            self.assertEqual(L.main(["--no-browser"]), 0)
        self.assertEqual(self.browser.call_count, 1)
        self.assertEqual(self.said[0], "careful")

    def test_port_busy(self):
        for service, who in (("comfyui", "ComfyUI"), (None, "another program")):
            self.said.clear()
            with self.subTest(service=service), mock.patch.object(L.P, "probe_port", return_value={"free": False, "service": service}):
                self.assertEqual(L.main([]), L.EXIT_PORT_BUSY)
            self.assertIn(who, self.said[1])

    def run_main(self, rc, argv=(), up="up", interrupts=0):
        proc = mock.MagicMock()
        proc.wait.side_effect = [KeyboardInterrupt()] * interrupts + [rc]
        threads = []

        class SyncThread:
            def __init__(self, target, daemon):
                threads.append(target)

            def start(self):
                threads[-1]()
        with mock.patch.object(L.P, "probe_port", return_value={"free": True}), mock.patch.object(L.subprocess, "Popen", return_value=proc) as po, \
                mock.patch.object(L, "wait_until_up", return_value=up), mock.patch.object(L.threading, "Thread", SyncThread):
            r = L.main(list(argv))
        return r, po, threads

    def test_starts_the_studio(self):
        r, po, threads = self.run_main(0, interrupts=2)
        self.assertEqual(r, 0)
        self.assertEqual(po.call_args.args[0][1], os.path.join(L.STUDIO_DIR, "server.py"))
        self.assertEqual(po.call_args.kwargs["env"]["STUDIO_PORT"], "8190")
        self.assertEqual(len(threads), 1)
        self.browser.assert_called_once()
        self.assertEqual(len(self.said), 1)                       # only the .env warning, no exit message

    def test_browser_only_when_up(self):
        self.run_main(0, up="exited")
        self.browser.assert_not_called()
        _r, _po, threads = self.run_main(0, ["--no-browser"])
        self.assertEqual(threads, [])

    def test_exit_codes(self):
        for rc in ((0xC000013A, -1073741510) if L.PC.IS_WIN else (130, 143)):      # Ctrl+C / closed window, SIGINT / SIGTERM
            self.said.clear()
            self.assertEqual(self.run_main(rc)[0], rc)
            self.assertEqual(len(self.said), 1)
        self.said.clear()
        self.assertEqual(self.run_main(3)[0], 3)
        self.assertTrue(any("exit code 3" in s for s in self.said))


if __name__ == "__main__":
    unittest.main()
