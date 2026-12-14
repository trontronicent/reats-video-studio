"""The installer's Linux side: hardware probes from /proc and lspci, tool hints, path checks, folder picker chain,
venv-in-use guard, job cleanup on signals and the home folder redaction. IS_WIN is switched per test, so all of
this runs on Windows too; nothing real is started."""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import platform_compat as PC  # noqa: E402
from installer import actions as A, diagnostics as DG, probes as P, server as S  # noqa: E402

CPUINFO = """processor\t: 0
model name\t: AMD Ryzen 9 7950X 16-Core Processor
physical id\t: 0
core id\t\t: 0

processor\t: 1
model name\t: AMD Ryzen 9 7950X 16-Core Processor
physical id\t: 0
core id\t\t: 0

processor\t: 2
model name\t: AMD Ryzen 9 7950X 16-Core Processor
physical id\t: 0
core id\t\t: 1
"""
MEMINFO = "MemTotal:       65536000 kB\nMemFree:         1000 kB\nMemAvailable:   32768000 kB\n"
OS_RELEASE = 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\nID=ubuntu\n'
LSPCI = ("00:02.0 VGA compatible controller: Intel Corporation Raptor Lake-S GT1 [UHD Graphics 770]\n"
         "01:00.0 VGA compatible controller: NVIDIA Corporation AD102 [GeForce RTX 4090] (rev a1)\n")


def linux():
    return mock.patch.object(PC, "IS_WIN", False)


def files(mapping):
    return mock.patch.object(P, "_read_text", side_effect=lambda p: mapping.get(p, ""))


class TestParsers(unittest.TestCase):
    def test_cpuinfo(self):
        self.assertEqual(P._linux_cpu(CPUINFO), ("AMD Ryzen 9 7950X 16-Core Processor", 2))
        self.assertEqual(P._linux_cpu(""), ("", 0))
        self.assertEqual(P._linux_cpu("processor : 0\nmodel name : ARM\n"), ("ARM", 0))   # no core ids (VMs, ARM)

    def test_meminfo(self):
        self.assertEqual(P._linux_mem(MEMINFO), (62.5, 31.2))
        self.assertEqual(P._linux_mem("MemTotal: 8000000 kB\nMemFree: 4000000 kB\n"), (7.6, 3.8))  # old kernels
        self.assertEqual(P._linux_mem("garbage"), (0.0, 0.0))

    def test_os_release_and_lspci(self):
        self.assertEqual(P._linux_os_name(OS_RELEASE), "Ubuntu 24.04.1 LTS")
        self.assertEqual(P._linux_os_name('NAME="Arch Linux"\n'), "Arch Linux")
        self.assertEqual(P._linux_os_name(""), "Linux")
        self.assertEqual(P._linux_nvidia_pci(LSPCI), "NVIDIA Corporation AD102 [GeForce RTX 4090] (rev a1)")
        self.assertEqual(P._linux_nvidia_pci(LSPCI.splitlines()[0]), "")


class TestProbes(unittest.TestCase):
    def test_cpu_on_linux(self):
        with linux(), files({"/proc/cpuinfo": CPUINFO}), mock.patch.object(P, "_run") as run:
            cpu = P.probe_cpu()
        run.assert_not_called()                                   # no powershell on Linux
        self.assertEqual((cpu["name"], cpu["physical_cores"]), ("AMD Ryzen 9 7950X 16-Core Processor", 2))

    def test_ram_and_os_on_linux(self):
        with linux(), files({"/proc/meminfo": MEMINFO, "/etc/os-release": OS_RELEASE}):
            info = P.probe_ram_and_os()
        self.assertEqual((info["ram_total_gb"], info["ram_avail_gb"]), (62.5, 31.2))
        self.assertEqual((info["os_pretty"], info["vcpp_needed"], info["launcher"], info["is_windows"]),
                         ("Ubuntu 24.04.1 LTS", False, "install.sh", False))
        req = P.evaluate_requirements({"nvidia_found": True, "vram_gb": 24, "driver_num": 580}, info,
                                      {"logical_threads": 16, "is_64bit": True}, {"git": {"installed": True},
                                      "ffmpeg": {"installed": True}, "ffprobe": {"installed": True}})
        self.assertNotIn("vcpp", req["checks"])                   # no Visual C++ runtime on Linux

    def test_windows_payload_keeps_vcpp(self):
        with mock.patch.object(PC, "IS_WIN", True):
            info = P.probe_ram_and_os()
        self.assertTrue(info["vcpp_needed"])
        self.assertNotIn("os_pretty", info)                        # the page keeps "Windows <release>"

    def test_gpu_without_driver_on_linux(self):
        def run(cmd, timeout=12, cwd=None):
            return (0, LSPCI, "") if cmd[0] == "lspci" else (-1, "", "not_found")
        with linux(), mock.patch.object(P, "_run", side_effect=run), mock.patch.object(P.shutil, "which", return_value=None), \
                mock.patch.object(P.glob, "glob", return_value=[]):
            g = P.probe_gpu_and_cuda({"cuda_wheels": []})
        self.assertEqual((g["nvidia_found"], g["needs_driver_update"]), (False, True))
        self.assertIn("RTX 4090", g["gpu_name"])

    def test_nvcc_on_linux(self):
        seen = []

        def run(cmd, timeout=12, cwd=None):
            seen.append(cmd[0])
            return (0, "Cuda compilation tools, release 12.8, V12.8.93", "") if cmd[0].endswith("nvcc") else (-1, "", "")
        with linux(), mock.patch.object(P, "_run", side_effect=run), mock.patch.object(P.shutil, "which", return_value=None), \
                mock.patch.object(P.glob, "glob", return_value=["/usr/local/cuda-12.8/bin/nvcc"]) as gl:
            g = P.probe_gpu_and_cuda({"cuda_wheels": []})
        self.assertEqual((g["nvcc_installed"], g["nvcc_version"]), (True, "12.8"))
        self.assertTrue(any("/usr/local/cuda" in c.args[0] for c in gl.call_args_list))
        self.assertNotIn("powershell", seen)


class TestToolsAndPaths(unittest.TestCase):
    def test_find_bin_needs_executable_on_linux(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "uv")
            open(f, "w").close()
            with linux(), mock.patch.object(P.shutil, "which", return_value=None), \
                    mock.patch.object(PC, "tool_patterns", return_value=[f]):
                with mock.patch.object(P.os, "access", return_value=False):
                    self.assertEqual(P._find_bin("uv"), "")
                with mock.patch.object(P.os, "access", return_value=True):
                    self.assertEqual(P._find_bin("uv"), f)

    def test_probe_path_allows_linux_characters(self):
        with tempfile.TemporaryDirectory() as td:
            with linux():
                self.assertNotIn("invalid_chars", P.probe_path(os.path.join(td, "a:b?c|d"))["warnings"])
            with mock.patch.object(PC, "IS_WIN", True):
                self.assertIn("invalid_chars", P.probe_path(os.path.join(td, "a|b"))["warnings"])

    def test_install_hint(self):
        with mock.patch.object(P.shutil, "which", side_effect=lambda n: "/usr/bin/dnf" if n == "dnf" else None):
            self.assertEqual(P.package_install_cmd("ffmpeg"), "sudo dnf install ffmpeg")
        with mock.patch.object(P.shutil, "which", side_effect=lambda n: "/usr/bin/apt-get" if n == "apt-get" else None):
            self.assertEqual(P.package_install_cmd("ffmpeg"), "sudo apt install ffmpeg")
        with mock.patch.object(P.shutil, "which", return_value=None):
            self.assertEqual(P.package_install_cmd("ffmpeg"), "")

    def test_ffprobe_missing_is_a_warning_on_linux(self):
        tools = {"git": {"installed": True}, "ffmpeg": {"installed": False}, "ffprobe": {"installed": False}}
        gpu = {"nvidia_found": True, "vram_gb": 24, "driver_num": 580}
        cpu = {"logical_threads": 16, "is_64bit": True}
        with linux(), mock.patch.object(P, "package_install_cmd", return_value="sudo apt install ffmpeg"):
            recs = P.evaluate_requirements(gpu, {"ram_total_gb": 64, "vcpp_needed": False}, cpu, tools)["recommendations"]
        hit = [r for r in recs if r["key"] == "rec.ffprobe_missing"]
        self.assertEqual(hit[0]["params"]["cmd"], "sudo apt install ffmpeg")
        self.assertEqual(hit[0]["level"], "warn")
        with mock.patch.object(PC, "IS_WIN", True):
            recs = P.evaluate_requirements(gpu, {"ram_total_gb": 64}, cpu, tools)["recommendations"]
        self.assertFalse([r for r in recs if r["key"] == "rec.ffprobe_missing"])     # Windows unchanged

    def test_missing_compiler_is_a_warning_with_a_gpu(self):
        tools = {"git": {"installed": True}, "ffmpeg": {"installed": True}, "ffprobe": {"installed": True}}
        gpu = {"nvidia_found": True, "vram_gb": 24, "driver_num": 580}
        cpu = {"logical_threads": 16, "is_64bit": True}
        keys = lambda g: [r for r in P.evaluate_requirements(g, {"ram_total_gb": 64, "vcpp_needed": False}, cpu, tools)["recommendations"]
                          if r["key"] == "rec.build_tools_missing"]
        with linux(), mock.patch.object(PC, "c_compiler", return_value=""), \
             mock.patch.object(P, "build_tools_cmd", return_value="sudo apt install build-essential python3-dev"):
            hit = keys(gpu)
            self.assertEqual((hit[0]["level"], hit[0]["params"]["cmd"]), ("warn", "sudo apt install build-essential python3-dev"))
            self.assertEqual(keys({"nvidia_found": False, "vram_gb": 0}), [])        # CPU only: Triton never runs
        with linux(), mock.patch.object(PC, "c_compiler", return_value="/usr/bin/gcc"):
            self.assertEqual(keys(gpu), [])

    def test_build_tools_cmd_and_missing(self):
        with mock.patch.object(P.shutil, "which", side_effect=lambda n: "/usr/bin/dnf" if n == "dnf" else None):
            self.assertEqual(P.build_tools_cmd(), "sudo dnf install gcc python3-devel")
        with mock.patch.object(P.shutil, "which", return_value=None):
            self.assertEqual(P.build_tools_cmd(), "")
        with mock.patch.object(PC, "IS_WIN", True):
            self.assertEqual(P.missing_build_tools("py"), [])
        with linux(), mock.patch.object(PC, "c_compiler", return_value=""), mock.patch.object(P, "_run", return_value=(0, "False\n", "")):
            self.assertEqual(P.missing_build_tools("py"), ["compiler", "headers"])
        with linux(), mock.patch.object(PC, "c_compiler", return_value="/usr/bin/cc"), mock.patch.object(P, "_run", return_value=(0, "True\n", "")):
            self.assertEqual(P.missing_build_tools("py"), [])


class TestFolderPicker(unittest.TestCase):
    def test_zenity_first(self):
        done = mock.Mock(returncode=0, stdout="/home/a/models\n")
        with linux(), mock.patch.object(PC, "has_desktop", return_value=True), \
                mock.patch.object(S.shutil, "which", side_effect=lambda n: "/usr/bin/zenity" if n == "zenity" else None), \
                mock.patch.object(S.subprocess, "run", return_value=done) as run:
            self.assertEqual(S.browse_folder("Pick", "/home/a"), {"path": os.path.normpath("/home/a/models")})
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["/usr/bin/zenity", "--file-selection", "--directory"])

    def test_cancel_and_no_dialog(self):
        with linux(), mock.patch.object(PC, "has_desktop", return_value=True), \
                mock.patch.object(S.shutil, "which", side_effect=lambda n: "/usr/bin/kdialog" if n == "kdialog" else None), \
                mock.patch.object(S.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="")):
            self.assertEqual(S.browse_folder("Pick", ""), {"path": ""})               # cancelled: nothing, no hint
        with linux(), mock.patch.object(PC, "has_desktop", return_value=False):
            self.assertEqual(S.browse_folder("Pick", ""), {"path": "", "no_dialog": True})
        with linux(), mock.patch.object(PC, "has_desktop", return_value=True), mock.patch.object(S.shutil, "which", return_value=None), \
                mock.patch.object(S, "_browse_tk", return_value=None):
            self.assertEqual(S.browse_folder("Pick", ""), {"path": "", "no_dialog": True})

    def test_windows_unchanged(self):
        with mock.patch.object(PC, "IS_WIN", True), mock.patch.object(S, "_browse_folder_windows", return_value="C:\\x") as w:
            self.assertEqual(S.browse_folder("Pick", "C:\\"), {"path": "C:\\x"})
        w.assert_called_once_with("Pick", "C:\\")


class TestCuda(unittest.TestCase):
    def test_no_cuda_installer_on_linux(self):
        runner = A.JobRunner()
        with linux():
            self.assertEqual(runner.start_cuda_download({"cuda_downloads": {"toolkit_direct_win11": "https://x/y.exe"}}),
                             {"ok": False, "error": "windows_only"})
            runner.cuda_download_path = __file__
            self.assertEqual(runner.launch_cuda_installer()["error"], "windows_only")


class TestVenvInUse(unittest.TestCase):
    def test_running_python_blocks_recreate(self):
        with tempfile.TemporaryDirectory() as td:
            exe = PC.venv_python(td)
            me = mock.Mock(info={"pid": 1, "exe": exe, "cmdline": [exe, "server.py"]})
            other = mock.Mock(info={"pid": 2, "exe": "/usr/bin/python3", "cmdline": ["python3"]})
            with mock.patch.object(A, "_process_iter", return_value=[other, me]):
                self.assertEqual(A.venv_users(td), [1])
            with mock.patch.object(A, "_process_iter", return_value=[other]):
                self.assertEqual(A.venv_users(td), [])
            with mock.patch.object(A, "_process_iter", return_value=None):              # cannot tell: say nothing
                self.assertEqual(A.venv_users(td), [])


class TestSignals(unittest.TestCase):
    def test_signal_ends_the_active_job(self):
        runner = A.JobRunner()
        proc = mock.Mock()
        runner._active_proc = proc
        with mock.patch.object(A, "_kill_tree") as kt:
            runner.kill_active()
        kt.assert_called_once_with(proc)
        with mock.patch.object(A, "_kill_tree") as kt:
            runner._active_proc = None
            runner.kill_active()
        kt.assert_not_called()


class TestRedaction(unittest.TestCase):
    def test_linux_home(self):
        with linux(), mock.patch.object(DG.os.path, "expanduser", return_value="/home/sam"):
            out = DG.anonymize("log /home/sam/vs/a.txt and /home/sam")
        self.assertEqual(out, "log ~/vs/a.txt and ~")
        self.assertNotIn("sam", out)


if __name__ == "__main__":
    unittest.main()
