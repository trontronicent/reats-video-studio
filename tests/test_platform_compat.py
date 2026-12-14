"""platform_compat.py: every helper on both sides. IS_WIN is switched per test, so the Linux branch is checked on
Windows too (and the other way round); nothing is started or killed, subprocess and os calls are mocked."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import platform_compat as PC  # noqa: E402


def win(on):
    return mock.patch.object(PC, "IS_WIN", on)


class TestPython(unittest.TestCase):
    def test_venv_python(self):
        with win(True):
            self.assertEqual(PC.venv_python("v"), os.path.join("v", "Scripts", "python.exe"))
            self.assertEqual(PC.venv_bin(), "Scripts")
        with win(False):
            self.assertEqual(PC.venv_python("v"), os.path.join("v", "bin", "python"))
            self.assertEqual(PC.venv_bin(), "bin")

    def test_candidates_keep_the_windows_order(self):
        with win(True):
            self.assertEqual(PC.python_candidates("b"), [
                os.path.join("b", "Scripts", "python.exe"), os.path.join("b", "python.exe"),
                os.path.join("b", "python_embeded", "python.exe"), os.path.join("b", "venv", "Scripts", "python.exe"),
                os.path.join("b", ".venv", "Scripts", "python.exe")])
        with win(False):
            got = PC.python_candidates("b")
            self.assertEqual(got[0], os.path.join("b", "bin", "python"))
            self.assertIn(os.path.join("b", ".venv", "bin", "python"), got)
            self.assertFalse(any(c.endswith(".exe") for c in got))

    def test_is_python_file(self):
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "python.exe")
            plain = os.path.join(td, "python")
            for p in (exe, plain):
                open(p, "w").close()
            with win(True):
                self.assertTrue(PC.is_python_file(exe))
                self.assertFalse(PC.is_python_file(plain))
            with win(False):
                with mock.patch.object(PC.os, "access", return_value=True):
                    self.assertTrue(PC.is_python_file(plain))
                with mock.patch.object(PC.os, "access", return_value=False):
                    self.assertFalse(PC.is_python_file(plain))      # not executable
                self.assertFalse(PC.is_python_file(td))              # a folder never is


class TestPaths(unittest.TestCase):
    def test_full_path_windows(self):
        with win(True):
            self.assertTrue(PC.is_full_path(r"C:\x\y"))
            self.assertTrue(PC.is_full_path('"D:/a b"'))
            self.assertFalse(PC.is_full_path(r"x\y"))
            self.assertFalse(PC.is_full_path(r"C:\a|b"))
            self.assertFalse(PC.is_full_path(""))

    def test_full_path_linux(self):
        with win(False):
            self.assertTrue(PC.is_full_path("/home/a/studio"))
            self.assertTrue(PC.is_full_path("'/opt/a b'"))
            self.assertFalse(PC.is_full_path("home/a"))
            self.assertFalse(PC.is_full_path(r"C:\x"))
            self.assertFalse(PC.is_full_path("/a\0b"))
            self.assertFalse(PC.is_full_path(""))


class TestClientName(unittest.TestCase):
    def test_both_separators_on_every_system(self):
        for sent, want in (("C:\\pics\\a.png", "a.png"), ("/home/x/b.wav", "b.wav"), ("c.mp4", "c.mp4"),
                           ("folder/sub\\d.jpg", "d.jpg"), ("", ""), (None, "")):
            self.assertEqual(PC.client_name(sent), want, sent)


class TestNvidiaSmi(unittest.TestCase):
    def test_windows_keeps_the_bare_name(self):
        with mock.patch.object(PC, "IS_WIN", True), mock.patch.object(PC.shutil, "which", side_effect=AssertionError):
            self.assertEqual(PC.nvidia_smi(), "nvidia-smi")

    def test_linux_prefers_path(self):
        with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC.shutil, "which", return_value="/usr/bin/nvidia-smi"):
            self.assertEqual(PC.nvidia_smi(), "/usr/bin/nvidia-smi")

    def test_linux_falls_back_to_the_wsl_folder(self):
        with tempfile.TemporaryDirectory() as d:
            smi = os.path.join(d, "nvidia-smi")
            open(smi, "w").close()
            os.chmod(smi, 0o755)
            with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC.shutil, "which", return_value=None), \
                 mock.patch.object(PC, "WSL_LIB", d), mock.patch.object(PC.os, "access", return_value=True):
                self.assertEqual(PC.nvidia_smi(), smi)
            with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC.shutil, "which", return_value=None), \
                 mock.patch.object(PC, "WSL_LIB", os.path.join(d, "missing")):
                self.assertEqual(PC.nvidia_smi(), "nvidia-smi")


class TestCCompiler(unittest.TestCase):
    def test_cc_variable_then_path(self):
        with mock.patch.dict(os.environ, {"CC": "clang-18"}), mock.patch.object(PC.shutil, "which", side_effect=lambda n: "/usr/bin/" + n):
            self.assertEqual(PC.c_compiler(), "/usr/bin/clang-18")
        with mock.patch.dict(os.environ, {"CC": ""}), mock.patch.object(PC.shutil, "which", side_effect=lambda n: "/usr/bin/gcc" if n == "gcc" else None):
            self.assertEqual(PC.c_compiler(), "/usr/bin/gcc")
        with mock.patch.dict(os.environ, {"CC": ""}), mock.patch.object(PC.shutil, "which", return_value=None):
            self.assertEqual(PC.c_compiler(), "")


class TestVolumeName(unittest.TestCase):
    def test_drive_on_windows(self):
        with mock.patch.object(PC, "IS_WIN", True):
            self.assertEqual(PC.volume_name("d:\\AI\\out"), "D:")

    def test_mount_point_on_linux(self):
        mounts = {"/", "/mnt/data"}
        with mock.patch.object(PC, "IS_WIN", False), mock.patch.object(PC.os.path, "ismount", side_effect=lambda p: p in mounts), \
                mock.patch.object(PC.os.path, "abspath", side_effect=lambda p: p), mock.patch.object(PC.os.path, "dirname", side_effect=lambda p: p.rsplit("/", 1)[0] or "/"):
            self.assertEqual(PC.volume_name("/mnt/data/studio/out"), "/mnt/data")
            self.assertEqual(PC.volume_name("/home/x/out"), "/")


class TestProcesses(unittest.TestCase):
    def proc(self):
        p = mock.MagicMock(pid=4321)
        p.poll.return_value = None
        return p

    def test_kwargs(self):
        with win(True):
            self.assertEqual(PC.tree_kwargs(), {"creationflags": PC.NOWIN})
            self.assertEqual(PC.detach_kwargs(), {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0)
                                                  | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)})
            cmd, kw = PC.low_priority(["ffmpeg", "-i", "a"])
            self.assertEqual((cmd, kw), (["ffmpeg", "-i", "a"], {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)}))
        with win(False):
            self.assertEqual(PC.tree_kwargs(), {"start_new_session": True})
            self.assertEqual(PC.detach_kwargs(), {"start_new_session": True})
            with mock.patch.object(PC.shutil, "which", return_value="/usr/bin/nice"):
                self.assertEqual(PC.low_priority(["ffmpeg"]), (["/usr/bin/nice", "-n", "10", "ffmpeg"], {}))
            with mock.patch.object(PC.shutil, "which", return_value=None):
                self.assertEqual(PC.low_priority(["ffmpeg"]), (["ffmpeg"], {}))

    def test_kill_tree_windows(self):
        p = self.proc()
        with win(True), mock.patch.object(PC.subprocess, "run") as run:
            PC.kill_tree(p)
        self.assertEqual(run.call_args[0][0], ["taskkill", "/F", "/T", "/PID", "4321"])
        p.kill.assert_called_once()

    def test_kill_tree_linux_own_group(self):
        p = self.proc()
        with win(False), mock.patch.object(PC.os, "getpgid", create=True, return_value=4321), \
                mock.patch.object(PC.os, "killpg", create=True) as killpg, mock.patch.object(PC.subprocess, "run") as run:
            PC.kill_tree(p)
        killpg.assert_called_once_with(4321, PC._SIGKILL)
        run.assert_not_called()
        p.kill.assert_called_once()                         # poll() still says running in the mock

    def test_kill_tree_linux_shared_group_kills_only_the_child(self):
        p = self.proc()
        with win(False), mock.patch.object(PC.os, "getpgid", create=True, return_value=1), \
                mock.patch.object(PC.os, "killpg", create=True) as killpg:
            PC.kill_tree(p)
        killpg.assert_not_called()                          # that group is ours: never kill it
        p.kill.assert_called_once()

    def test_kill_tree_ended_and_errors(self):
        p = self.proc()
        p.poll.return_value = 0
        with win(True), mock.patch.object(PC.subprocess, "run") as run:
            PC.kill_tree(p)
        run.assert_not_called()
        p.kill.assert_not_called()
        p = self.proc()
        p.kill.side_effect = OSError("gone")
        with win(False), mock.patch.object(PC.os, "getpgid", create=True, side_effect=OSError("gone")):
            PC.kill_tree(p)                                 # no exception


class TestDesktop(unittest.TestCase):
    def test_windows(self):
        with win(True):
            with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\a"}):
                self.assertTrue(PC.has_desktop())
            with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Windows\system32\config\systemprofile"}):
                self.assertFalse(PC.has_desktop())

    def test_linux(self):
        with win(False):
            with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
                self.assertTrue(PC.has_desktop())
            with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}):
                os.environ.pop("DISPLAY", None)
                self.assertTrue(PC.has_desktop())
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertFalse(PC.has_desktop())

    def test_launcher(self):
        with win(True):
            self.assertEqual((PC.launcher("install"), PC.launcher("start_video_studio")), ("install.bat", "start_video_studio.bat"))
        with win(False):
            self.assertEqual((PC.launcher("install"), PC.launcher("start_video_studio")), ("install.sh", "start_video_studio.sh"))


class TestSearchPatterns(unittest.TestCase):
    def test_ffmpeg_windows(self):
        with win(True), mock.patch.dict(os.environ, {"LOCALAPPDATA": r"Q:\L", "SystemDrive": "Q:"}):
            pats = PC.ffmpeg_patterns("ffprobe")
        self.assertEqual(pats[0], os.path.join(r"Q:\L", "Microsoft", "WinGet", "Links", "ffprobe.exe"))
        self.assertIn(os.path.join(r"Q:\L", "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "**", "bin", "ffprobe.exe"), pats)
        self.assertEqual(pats[-1], os.path.join("Q:" + os.sep, "ffmpeg", "bin", "ffprobe.exe"))
        with win(True), mock.patch.dict(os.environ, {"LOCALAPPDATA": "", "SystemDrive": "Q:"}):
            self.assertEqual(PC.ffmpeg_patterns("ffmpeg"), [os.path.join("Q:" + os.sep, "ffmpeg", "bin", "ffmpeg.exe")])

    def test_ffmpeg_linux(self):
        with win(False):
            pats = PC.ffmpeg_patterns("ffprobe")
        self.assertIn(os.path.join("/usr/bin", "ffprobe"), pats)
        self.assertIn(os.path.join(os.path.expanduser("~"), ".local", "bin", "ffprobe"), pats)
        self.assertFalse(any(p.endswith(".exe") for p in pats))

    def test_tools(self):
        with win(True):
            pats = PC.tool_patterns("git", "RT")
        self.assertEqual(pats[:2], [os.path.join("RT", "git.exe"), os.path.join("RT", "**", "git.exe")])
        self.assertTrue(any(os.path.join("Git", "cmd", "git.exe") in p for p in pats))
        with win(False):
            pats = PC.tool_patterns("uv", "RT")
        self.assertEqual(pats[:2], [os.path.join("RT", "uv"), os.path.join("RT", "**", "uv")])
        self.assertIn(os.path.join("/usr/bin", "uv"), pats)

    def test_fonts(self):
        with win(True):
            self.assertEqual(PC.title_fonts()[0], r"C:\Windows\Fonts\segoeuib.ttf")
        with win(False), mock.patch.object(PC.shutil, "which", return_value=None):
            fonts = PC.title_fonts()
        self.assertTrue(any("DejaVuSans-Bold.ttf" in f for f in fonts))
        self.assertFalse(any(f.startswith("C:") for f in fonts))
        done = mock.Mock(returncode=0, stdout="/x/Found.ttf")
        with win(False), mock.patch.object(PC.shutil, "which", return_value="/usr/bin/fc-match"), \
                mock.patch.object(PC.subprocess, "run", return_value=done):
            self.assertEqual(PC.title_fonts()[-1], "/x/Found.ttf")


class TestTerminalAndSignals(unittest.TestCase):
    def test_terminal_command(self):
        with win(True):
            self.assertIsNone(PC.terminal_command(["bash", "x.sh"]))
        found = {"gnome-terminal": "/usr/bin/gnome-terminal"}
        with win(False), mock.patch.object(PC.shutil, "which", side_effect=found.get):
            self.assertEqual(PC.terminal_command(["bash", "x.sh"]), ["/usr/bin/gnome-terminal", "--", "bash", "x.sh"])
        found = {"xterm": "/usr/bin/xterm", "konsole": "/usr/bin/konsole"}
        with win(False), mock.patch.object(PC.shutil, "which", side_effect=found.get):
            self.assertEqual(PC.terminal_command(["bash", "x.sh"]), ["/usr/bin/konsole", "-e", "bash", "x.sh"])
        with win(False), mock.patch.object(PC.shutil, "which", return_value=None):
            self.assertIsNone(PC.terminal_command(["bash", "x.sh"]))

    def test_term_signals(self):
        with win(True), mock.patch.object(PC.signal, "signal") as sig:
            PC.exit_on_term_signals()
        sig.assert_not_called()                                     # Windows keeps its behaviour
        with win(False), mock.patch.object(PC.signal, "SIGHUP", 1, create=True), mock.patch.object(PC.signal, "signal") as sig:
            PC.exit_on_term_signals()
        self.assertEqual({c.args[0] for c in sig.call_args_list}, {PC.signal.SIGTERM, 1})
        handler = sig.call_args_list[0].args[1]
        with self.assertRaises(SystemExit) as cm:
            handler(15, None)
        self.assertEqual(cm.exception.code, 143)                     # so atexit stops ComfyUI

    def test_reuse_address(self):
        with win(True):
            self.assertFalse(PC.reuse_address())
        with win(False):
            self.assertTrue(PC.reuse_address())


if __name__ == "__main__":
    unittest.main()
