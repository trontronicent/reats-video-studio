"""Zero-dependency Windows system, hardware, CUDA, Python/Venv, ComfyUI, port, and HF probes.

All probes are designed for Windows 10/11 (German or English locale) without ever parsing
localized CLI strings, and without requiring any third-party Python packages.
"""
from __future__ import annotations

import ctypes
import glob
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any

import platform_compat as PC
from installer import envfile

NOWIN = PC.NOWIN
INSTALLER_DIR = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.dirname(INSTALLER_DIR)
PARENT_DIR = os.path.dirname(STUDIO_DIR)
SYS_DRIVE = os.environ.get("SystemDrive", "C:") + os.sep


def load_manifest() -> dict[str, Any]:
    with open(os.path.join(INSTALLER_DIR, "manifest.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def read_versions() -> dict[str, str]:
    def _read(p: str, default: str) -> str:
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                v = f.read().strip()
                return v or default
        except OSError:
            return default

    return {
        "installer_version": _read(os.path.join(INSTALLER_DIR, "VERSION"), "1.0.0"),
        "studio_version": _read(os.path.join(STUDIO_DIR, "VERSION"), "0.8.0"),
    }


def _run(cmd: list[str], timeout: int = 12, cwd: str | None = None) -> tuple[int, str, str]:
    # Output goes to files, not pipes: a broken environment may leave a background process behind that keeps
    # the pipe open, and reading it would then block long after the probed program has ended.
    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=cwd, **PC.tree_kwargs())

            def text(f: Any) -> str:
                f.seek(0)
                return f.read(4_000_000).decode("utf-8", "replace").replace("\r\n", "\n")

            try:
                rc = proc.wait(timeout)
            except subprocess.TimeoutExpired:
                PC.kill_tree(proc)
                proc.wait(15)
                return -2, text(out), "timeout"
            return rc, text(out), text(err)
    except FileNotFoundError:
        return -1, "", "not_found"
    except Exception as e:
        return -3, "", str(e)


# ------------------------------------------------------------------ RAM & OS
class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _linux_cpu(cpuinfo: str) -> tuple[str, int]:
    """(model name, physical cores) from /proc/cpuinfo; cores 0 when the file names no core ids (VMs, many ARM boards)."""
    name, cores = "", set()
    phys = ""
    for line in cpuinfo.splitlines():
        key, _, val = line.partition(":")
        key, val = key.strip(), val.strip()
        if key == "model name" and not name:
            name = val
        elif key == "physical id":
            phys = val
        elif key == "core id":
            cores.add((phys, val))
    return name, len(cores)


def _linux_mem(meminfo: str) -> tuple[float, float]:
    """(total GB, available GB) from /proc/meminfo; kernels before 3.14 have no MemAvailable, then MemFree."""
    kb: dict[str, int] = {}
    for line in meminfo.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            kb[m.group(1)] = int(m.group(2))
    g = 1024 ** 2
    return round(kb.get("MemTotal", 0) / g, 1), round(kb.get("MemAvailable", kb.get("MemFree", 0)) / g, 1)


def _linux_os_name(os_release: str) -> str:
    vals = {}
    for line in os_release.splitlines():
        k, _, v = line.partition("=")
        vals[k.strip()] = v.strip().strip('"')
    return vals.get("PRETTY_NAME") or vals.get("NAME") or "Linux"


def _linux_nvidia_pci(lspci: str) -> str:
    """The NVIDIA display device lspci lists (a card without a working driver), or ""."""
    for line in lspci.splitlines():
        if "NVIDIA" in line and ("VGA" in line or "3D controller" in line):
            return line.split(": ", 1)[-1].strip()
    return ""


def package_install_cmd(pkg: str) -> str:
    """The command that installs a system package with the distribution's package manager, or "" if unknown."""
    for tool, cmd in (("apt-get", "sudo apt install"), ("dnf", "sudo dnf install"), ("pacman", "sudo pacman -S"),
                      ("zypper", "sudo zypper install")):
        if shutil.which(tool):
            return f"{cmd} {pkg}"
    return ""


def build_tools_cmd() -> str:
    """The command that installs a C compiler and the Python headers on this distribution, or "" if unknown."""
    for tool, cmd in (("apt-get", "sudo apt install build-essential python3-dev"), ("dnf", "sudo dnf install gcc python3-devel"),
                      ("pacman", "sudo pacman -S base-devel"), ("zypper", "sudo zypper install gcc python3-devel")):
        if shutil.which(tool):
            return cmd
    return ""


def missing_build_tools(py_exe: str = "") -> list[str]:
    """Linux only: what Triton (it comes with PyTorch) lacks to compile its module on the first GPU run:
    "compiler" and/or "headers" (Python.h of the venv's Python). Empty on Windows and when all is there."""
    if PC.IS_WIN:
        return []
    out = [] if PC.c_compiler() else ["compiler"]
    if py_exe:
        code = "import os,sysconfig;print(os.path.isfile(os.path.join(sysconfig.get_paths()['include'],'Python.h')))"
        rc, o, _ = _run([py_exe, "-I", "-c", code], timeout=20)
        if rc == 0 and o.strip() == "False":
            out.append("headers")
    return out


def probe_cpu() -> dict[str, Any]:
    """Probe CPU model name, logical threads, physical cores, and 64-bit capability."""
    if not PC.IS_WIN:
        name, physical = _linux_cpu(_read_text("/proc/cpuinfo"))
        logical = os.cpu_count() or 0
        return {"name": name or platform.processor() or "Unknown CPU", "physical_cores": physical or max(1, logical // 2),
                "logical_threads": logical, "is_64bit": platform.machine().endswith("64") or sys.maxsize > 2 ** 32}
    name = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            name, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            name = str(name).strip()
    except Exception:
        pass
    if not name:
        name = platform.processor() or "Unknown CPU"

    logical = os.cpu_count() or 0
    physical = 0
    rc, out, _ = _run([
        "powershell", "-NoProfile", "-Command",
        "(Get-CimInstance Win32_Processor | Measure-Object -Property NumberOfCores -Sum).Sum",
    ], timeout=6)
    if rc == 0 and out.strip().isdigit():
        physical = int(out.strip())

    is_64bit = platform.machine().endswith("64") or sys.maxsize > 2 ** 32
    return {
        "name": name,
        "physical_cores": physical or max(1, logical // 2),
        "logical_threads": logical,
        "is_64bit": is_64bit,
    }


def evaluate_requirements(
    gpu: dict[str, Any],
    sys_info: dict[str, Any],
    cpu: dict[str, Any],
    tools: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate hardware against Reat's Video Studio requirements and produce tailored recommendations."""
    checks: dict[str, dict[str, Any]] = {}
    recs: list[dict[str, Any]] = []

    # 1. GPU & VRAM (cross-checked with RAM because LTX-2.3 streams 27.5 GB + 12.3 GB Gemma)
    vram = float(gpu.get("vram_gb") or 0.0)
    ram = float(sys_info.get("ram_total_gb") or 0.0)
    nvidia = bool(gpu.get("nvidia_found"))
    if not nvidia:
        checks["gpu"] = {"level": "fail", "key": "req.gpu_none"}
        recs.append({"level": "fail", "key": "rec.gpu_none", "params": {}})
    elif vram >= 23.0:
        checks["gpu"] = {"level": "ok", "key": "req.gpu_optimal"}
        if ram >= 60.0:
            recs.append({"level": "ok", "key": "rec.gpu_24g", "params": {"vram": vram, "ram": ram}})
        else:
            recs.append({"level": "info", "key": "rec.gpu_24g_ram_cap", "params": {"vram": vram, "ram": ram}})
    elif vram >= 15.5:
        checks["gpu"] = {"level": "ok", "key": "req.gpu_good"}
        recs.append({"level": "ok", "key": "rec.gpu_16g", "params": {"vram": vram}})
    elif vram >= 11.5:
        checks["gpu"] = {"level": "warn", "key": "req.gpu_limited"}
        recs.append({"level": "warn", "key": "rec.gpu_12g", "params": {"vram": vram}})
    elif vram >= 7.5:
        checks["gpu"] = {"level": "warn", "key": "req.gpu_tight"}
        recs.append({"level": "warn", "key": "rec.gpu_8g", "params": {"vram": vram}})
    else:
        checks["gpu"] = {"level": "fail", "key": "req.gpu_low"}
        recs.append({"level": "fail", "key": "rec.gpu_low", "params": {"vram": vram}})

    # 2. Driver / CUDA
    drv_num = float(gpu.get("driver_num") or 0.0)
    if nvidia:
        if drv_num >= 580.0:
            checks["driver"] = {"level": "ok", "key": "req.drv_optimal"}
        elif drv_num >= 550.0:
            checks["driver"] = {"level": "ok", "key": "req.drv_ok"}
        else:
            checks["driver"] = {"level": "warn", "key": "req.drv_old"}
            recs.append({"level": "warn", "key": "rec.drv_old", "params": {"driver": gpu.get("driver_version", "?")}})
    else:
        checks["driver"] = {"level": "fail", "key": "req.drv_missing"}

    # 3. System RAM (critical for LTX-2.3)
    if ram >= 60.0:
        checks["ram"] = {"level": "ok", "key": "req.ram_optimal"}
    elif ram >= 30.0:
        checks["ram"] = {"level": "ok", "key": "req.ram_good"}
        recs.append({"level": "info", "key": "rec.ram_32g", "params": {"ram": ram}})
    elif ram >= 15.0:
        checks["ram"] = {"level": "warn", "key": "req.ram_low"}
        recs.append({"level": "warn", "key": "rec.ram_16g", "params": {"ram": ram}})
    else:
        checks["ram"] = {"level": "fail", "key": "req.ram_critical"}
        recs.append({"level": "fail", "key": "rec.ram_critical", "params": {"ram": ram}})

    # 4. CPU
    threads = int(cpu.get("logical_threads") or 0)
    if not cpu.get("is_64bit", True):
        checks["cpu"] = {"level": "fail", "key": "req.cpu_32bit"}
        recs.append({"level": "fail", "key": "rec.cpu_32bit", "params": {}})
    elif threads >= 8:
        checks["cpu"] = {"level": "ok", "key": "req.cpu_optimal"}
    elif threads >= 4:
        checks["cpu"] = {"level": "warn", "key": "req.cpu_moderate"}
        recs.append({"level": "info", "key": "rec.cpu_moderate", "params": {"threads": threads}})
    else:
        checks["cpu"] = {"level": "warn", "key": "req.cpu_low"}
        recs.append({"level": "warn", "key": "rec.cpu_low", "params": {"threads": threads}})

    # 5. VC++ & Tools
    if not sys_info.get("vcpp_needed", True):
        pass                                     # Linux has no Visual C++ runtime to check
    elif not sys_info.get("vcpp_ok", True):
        checks["vcpp"] = {"level": "warn", "key": "req.vcpp_missing"}
        recs.append({"level": "warn", "key": "rec.vcpp_missing", "params": {}})
    else:
        checks["vcpp"] = {"level": "ok", "key": "req.vcpp_ok"}

    if not tools.get("git", {}).get("installed"):
        recs.append({"level": "info", "key": "rec.git_missing", "params": {}})
    if not tools.get("ffmpeg", {}).get("installed"):
        recs.append({"level": "info", "key": "rec.ffmpeg_missing", "params": {}})
    # imageio-ffmpeg has no ffprobe; on Linux the distribution package is the simple way to get both
    if not PC.IS_WIN and not tools.get("ffprobe", {}).get("installed"):
        recs.append({"level": "warn", "key": "rec.ffprobe_missing", "params": {"cmd": package_install_cmd("ffmpeg") or "ffmpeg"}})
    if not PC.IS_WIN and nvidia and not PC.c_compiler():
        recs.append({"level": "warn", "key": "rec.build_tools_missing", "params": {"cmd": build_tools_cmd() or "gcc"}})

    # Overall tier
    tier_reasons = []
    if not nvidia:
        tier_reasons.append("no_gpu")
    if not cpu.get("is_64bit", True):
        tier_reasons.append("not_64bit")
    if nvidia and vram < 7.5:
        tier_reasons.append("low_vram")
    if ram < 15.0:
        tier_reasons.append("low_ram")

    if tier_reasons:
        tier = "unsupported"
    elif vram >= 23.0 and ram >= 60.0 and threads >= 8 and drv_num >= 550.0:
        tier = "optimal"
    elif vram >= 15.5 and ram >= 30.0 and drv_num >= 550.0:
        tier = "good"
    else:
        tier = "limited"

    # Tailored studio preset suggestion
    if tier == "optimal":
        preset = {"ltx_res": "960×544 / 1280×704", "ltx_dur": "8-16 s (warm)", "flux": "FLUX.2 Klein 4B"}
    elif tier == "good":
        preset = {"ltx_res": "960×544", "ltx_dur": "8-12 s", "flux": "FLUX.2 Klein 4B"}
    elif tier == "limited":
        preset = {"ltx_res": "768×448", "ltx_dur": "4-8 s", "flux": "FLUX.2 Klein 4B"}
    else:
        preset = {"ltx_res": "Editor / Library", "ltx_dur": "-", "flux": "-"}

    return {
        "tier": tier,
        "tier_reasons": tier_reasons,
        "checks": checks,
        "recommendations": recs,
        "preset": preset,
    }


def probe_ram_and_os() -> dict[str, Any]:
    if not PC.IS_WIN:
        total_gb, avail_gb = _linux_mem(_read_text("/proc/meminfo"))
        return {"os": platform.system(), "os_version": platform.version(), "os_release": platform.release(),
                "os_pretty": _linux_os_name(_read_text("/etc/os-release")), "arch": platform.machine(),
                "ram_total_gb": total_gb, "ram_avail_gb": avail_gb, "vcpp_ok": True, "vcpp_needed": False,
                "launcher": PC.launcher("install"), "is_windows": False}
    total_gb = 0.0
    avail_gb = 0.0
    try:
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            total_gb = round(st.ullTotalPhys / (1024 ** 3), 1)
            avail_gb = round(st.ullAvailPhys / (1024 ** 3), 1)
    except Exception:
        pass

    sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    vcpp_ok = os.path.isfile(os.path.join(sys32, "vcruntime140.dll")) and os.path.isfile(
        os.path.join(sys32, "msvcp140.dll")
    )

    return {
        "os": platform.system(),
        "os_version": platform.version(),
        "os_release": platform.release(),
        "arch": platform.machine(),
        "ram_total_gb": total_gb,
        "ram_avail_gb": avail_gb,
        "vcpp_ok": vcpp_ok,
        "vcpp_needed": True,
        "launcher": PC.launcher("install"),
        "is_windows": True,
    }


# ------------------------------------------------------------------ GPU & CUDA
def _select_cuda_wheel(driver_num: float, manifest: dict[str, Any]) -> dict[str, Any]:
    wheels = manifest.get("cuda_wheels") or []
    for w in wheels:
        if driver_num >= float(w.get("min_driver", 0.0)):
            return w
    return wheels[-1] if wheels else {"id": "cpu", "label": "CPU only", "index_url": "https://download.pytorch.org/whl/cpu"}


def probe_gpu_and_cuda(manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = manifest or load_manifest()
    res: dict[str, Any] = {
        "nvidia_found": False,
        "gpu_name": "",
        "vram_gb": 0.0,
        "driver_version": "",
        "driver_num": 0.0,
        "driver_cuda_max": "",
        "nvcc_installed": False,
        "nvcc_version": "",
        "recommended_wheel": None,
        "gpus": [],
        "status": "missing",  # ok | warn | missing
        "needs_driver_update": False,
    }

    # 1. Try nvidia-smi query
    smi = PC.nvidia_smi()
    rc, out, _ = _run([
        smi,
        "--query-gpu=name,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    ], timeout=10)
    if rc == 0 and out.strip():
        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                try:
                    vram = round(float(parts[1]) / 1024.0, 1)
                except ValueError:
                    vram = 0.0
                gpus.append({"name": parts[0], "vram_gb": vram, "driver": parts[2]})
        if gpus:
            res["nvidia_found"] = True
            res["gpus"] = gpus
            res["gpu_name"] = gpus[0]["name"]
            res["vram_gb"] = gpus[0]["vram_gb"]
            res["driver_version"] = gpus[0]["driver"]
            m = re.match(r"(\d+(?:\.\d+)?)", gpus[0]["driver"])
            if m:
                res["driver_num"] = float(m.group(1))

        # Extract max CUDA version from nvidia-smi header (always English/numeric)
        rc2, out2, _ = _run([smi], timeout=10)
        if rc2 == 0:
            mc = re.search(r"CUDA(?: UMD)? Version:\s*([0-9]+\.[0-9]+)", out2)
            if mc:
                res["driver_cuda_max"] = mc.group(1)

    # 2. Fallback if nvidia-smi failed (detects a GPU without driver): lspci on Linux, WMI on Windows
    if not res["nvidia_found"] and not PC.IS_WIN:
        rc_l, out_l, _ = _run(["lspci"], timeout=10)
        name = _linux_nvidia_pci(out_l) if rc_l == 0 else ""
        if name:
            res["gpu_name"] = name
            res["needs_driver_update"] = True
    elif not res["nvidia_found"]:
        rc_w, out_w, _ = _run([
            "powershell", "-NoProfile", "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
        ], timeout=10)
        if rc_w == 0 and out_w.strip():
            try:
                data = json.loads(out_w)
                if isinstance(data, dict):
                    data = [data]
                for item in data or []:
                    name = str(item.get("Name") or "")
                    if name and not res["gpu_name"]:
                        res["gpu_name"] = name
                    if "nvidia" in name.lower():
                        res["gpu_name"] = name
                        res["needs_driver_update"] = True
            except Exception:
                pass

    # 3. Check optional CUDA Toolkit (nvcc)
    nvcc = shutil.which("nvcc")
    if not nvcc:
        pat = r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v*\bin\nvcc.exe" if PC.IS_WIN else "/usr/local/cuda*/bin/nvcc"
        cands = sorted(glob.glob(pat), reverse=True)
        nvcc = cands[0] if cands else None
    if nvcc:
        rc_n, out_n, _ = _run([nvcc, "--version"], timeout=8)
        if rc_n == 0:
            res["nvcc_installed"] = True
            mv = re.search(r"release\s+([0-9]+\.[0-9]+)", out_n)
            res["nvcc_version"] = mv.group(1) if mv else "installed"

    # 4. Determine recommended wheel & status
    if res["nvidia_found"]:
        wheel = _select_cuda_wheel(res["driver_num"], manifest)
        res["recommended_wheel"] = wheel
        if res["driver_num"] < 550.0:
            res["needs_driver_update"] = True
            res["status"] = "warn"
        elif res["vram_gb"] < 12.0:
            res["status"] = "warn"
        else:
            res["status"] = "ok"
    else:
        res["recommended_wheel"] = _select_cuda_wheel(0.0, manifest)
        res["status"] = "missing"

    return res


# ------------------------------------------------------------------ Auxiliary Tools
def _find_bin(name: str) -> str:
    hit = shutil.which(name)
    if hit:
        return hit
    for pat in PC.tool_patterns(name, os.path.join(STUDIO_DIR, ".installer_runtime")):
        for p in glob.glob(pat, recursive=("**" in pat)):
            if os.path.isfile(p) and (PC.IS_WIN or os.access(p, os.X_OK)):
                return p
    return ""


def probe_tools() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, flag in (("git", "--version"), ("ffmpeg", "-version"), ("ffprobe", "-version"), ("uv", "--version")):
        p = _find_bin(name)
        ver = ""
        if p:
            rc, stdout, _ = _run([p, flag], timeout=6)
            if rc == 0 and stdout.strip():
                ver = stdout.strip().splitlines()[0][:80]
        out[name] = {"installed": bool(p), "path": p, "version": ver}
    return out


# ------------------------------------------------------------------ Path, Disk & Write Checks
def probe_path(path: str, *, warn_non_ascii: bool = False) -> dict[str, Any]:
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return {"valid": False, "exists": False, "writable": False, "free_gb": 0.0, "total_gb": 0.0, "warnings": ["empty"]}
    norm = os.path.normpath(os.path.abspath(raw))
    warnings: list[str] = []
    if len(norm) > 180:
        warnings.append("path_too_long")
    if warn_non_ascii:
        try:
            norm.encode("ascii")
        except UnicodeEncodeError:
            warnings.append("non_ascii_path")

    exists = os.path.isdir(norm)
    if PC.IS_WIN and any(c in os.path.splitdrive(norm)[1] for c in '<>:"|?*'):
        return {"valid": False, "path": norm, "exists": False, "writable": False, "free_gb": 0.0, "total_gb": 0.0,
                "drive": PC.volume_name(norm), "warnings": warnings + ["invalid_chars"]}
    # Find nearest existing ancestor for disk usage & write test
    anc = norm
    while anc and not os.path.exists(anc):
        parent = os.path.dirname(anc)
        if parent == anc:
            break
        anc = parent

    free_gb = 0.0
    total_gb = 0.0
    writable = False
    if anc and os.path.isdir(anc):
        try:
            du = shutil.disk_usage(anc)
            free_gb = round(du.free / (1024 ** 3), 1)
            total_gb = round(du.total / (1024 ** 3), 1)
        except OSError:
            pass
        try:
            probe_file = os.path.join(anc, f".vs_probe_{os.getpid()}_{os.urandom(4).hex()}")
            fd = os.open(probe_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            os.remove(probe_file)
            writable = True
        except OSError:
            writable = False
            warnings.append("not_writable")
    elif anc and os.path.isfile(anc):
        warnings.append("is_a_file")
    else:
        warnings.append("drive_not_found")

    return {
        "valid": bool(anc and os.path.isdir(anc) and writable),
        "path": norm,
        "exists": exists,
        "writable": writable,
        "free_gb": free_gb,
        "total_gb": total_gb,
        "drive": PC.volume_name(norm),
        "warnings": warnings,
    }


# ------------------------------------------------------------------ Port Check
def _port_free(port: int) -> bool:
    """Windows lets 127.0.0.1 be bound although a program listens on 0.0.0.0, so nobody may answer there either."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        return False
    finally:
        s.close()
    c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    c.settimeout(0.3)                                # a closed port is slow to refuse on Windows
    try:
        return c.connect_ex(("127.0.0.1", port)) != 0
    except OSError:
        return True
    finally:
        c.close()


def probe_port(port: int) -> dict[str, Any]:
    try:
        p = int(port)
    except (TypeError, ValueError):
        return {"port": port, "valid": False, "free": False, "service": "invalid"}
    if not (1024 <= p <= 65535):
        return {"port": p, "valid": False, "free": False, "service": "out_of_range"}

    if _port_free(p):
        return {"port": p, "valid": True, "free": True, "service": ""}

    # Port is in use: identify if it's ComfyUI or Reat's Video Studio
    service = "unknown"
    for endpoint, label in (
        (f"http://127.0.0.1:{p}/system_stats", "comfyui"),
        (f"http://127.0.0.1:{p}/api/status", "video_studio"),
    ):
        try:
            req = urllib.request.Request(endpoint, method="GET")
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                if resp.status == 200:
                    service = label
                    break
        except Exception:
            pass
    return {"port": p, "valid": True, "free": False, "service": service}


def find_free_port(start: int = 8199, end: int = 8260) -> int:
    for p in range(start, end + 1):
        if _port_free(p):
            return p
    return 0


# ------------------------------------------------------------------ ComfyUI requirements
# Also notices a package that is still registered although its files are gone (antivirus quarantine, aborted update):
# pip and uv would call it "already installed" and the metadata alone looks healthy.
_DIST_PROBE_SCRIPT = r"""
import csv, importlib.metadata, json, os, platform, sys
found, damaged = {}, []
for name in json.loads(sys.argv[1]):
    try:
        dist = importlib.metadata.distribution(name)
        found[name] = dist.version or ""
    except Exception:
        found[name] = None
        continue
    try:
        # read RECORD itself: since Python 3.12 dist.files silently leaves out files that no longer exist
        for row in csv.reader((dist.read_text("RECORD") or "").splitlines()):
            f = row[0] if row else ""
            if f.endswith((".py", ".pyd")) and ".." not in f.split("/") and not os.path.exists(dist.locate_file(f)):
                damaged.append(name)
                break
    except Exception:
        pass
env = {"sys_platform": sys.platform, "platform_system": platform.system(), "os_name": os.name,
       "platform_machine": platform.machine(), "python_version": "%d.%d" % sys.version_info[:2],
       "python_full_version": platform.python_version(), "implementation_name": sys.implementation.name,
       "platform_python_implementation": platform.python_implementation()}
print("\n@@dists " + json.dumps({"versions": found, "damaged": damaged, "env": env}), flush=True)
"""


def dist_info(py_exe: str, names: list[str]) -> dict[str, Any] | None:
    """{"versions": {name: version | None}, "damaged": [...], "env": marker values}, or None when the interpreter cannot be asked."""
    rc, out, _ = _run([py_exe, "-I", "-B", "-c", _DIST_PROBE_SCRIPT, json.dumps(names)], timeout=90)
    return _marked_json(out, "@@dists ")


def installed_versions(py_exe: str, names: list[str]) -> dict[str, str | None] | None:
    """Registered version per distribution (None = not installed), or None when the interpreter cannot be asked."""
    info = dist_info(py_exe, names)
    return None if info is None else info["versions"]


_SPEC_RE = re.compile(r"\s*(===|==|~=|!=|>=|<=|>|<)\s*([A-Za-z0-9.*+!_-]+)\s*$")


def parse_requirements(path: str) -> list[tuple[str, str, str, bool]]:
    """(name, specifiers, marker, essential) per plain line. ComfyUI marks its optional block with a comment."""
    items, essential = [], True
    try:
        lines = envfile.read_text(path).splitlines()
    except OSError:
        return []
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            if re.match(r"#\s*non[ -]essential", line, re.I):
                essential = False
            continue
        line = re.split(r"\s#", line)[0].strip()
        if not line or line.startswith("-") or "://" in line:
            continue
        line, _, marker = line.partition(";")
        if "@" in line:
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$", line.strip())
        if m:
            items.append((m.group(1), m.group(2).strip().strip("()"), marker.strip(), essential))
    return items


def _release(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", ver.split("+")[0])[:4]]
    return tuple(nums + [0] * (4 - len(nums)))


def version_satisfies(ver: str, specifiers: str) -> bool:
    """pip-style specifiers ("~=1.26", ">=9,<13", "==1.2.*"). A clause that cannot be read counts as satisfied."""
    have = _release(ver)
    for clause in (specifiers or "").split(","):
        m = _SPEC_RE.match(clause)
        if not m:
            continue
        op, want = m.group(1), m.group(2)
        wild = want.endswith(".*")
        base = want[:-2] if wild else want
        parts = len(re.findall(r"\d+", base.split("+")[0]))
        if not parts:
            continue
        target = _release(base)
        same = have[:parts] == target[:parts] if wild else have == target
        if op in ("==", "==="):
            ok = same
        elif op == "!=":
            ok = not same
        elif op == "~=":
            ok = have >= target and have[:max(1, parts - 1)] == target[:max(1, parts - 1)]
        else:
            ok = {">=": have >= target, "<=": have <= target, ">": have > target, "<": have < target}[op]
        if not ok:
            return False
    return True


_ATOM_RE = re.compile(r"""^\s*([a-z_]+|'[^']*'|"[^"]*")\s*(===|==|~=|!=|>=|<=|>|<|not\s+in|in)\s*([a-z_]+|'[^']*'|"[^"]*")\s*$""")


def marker_applies(marker: str, env: dict[str, str]) -> bool | None:
    """Evaluate an environment marker made of and/or comparisons. None = not understood (the line is then ignored)."""
    if not marker:
        return True
    if "(" in marker:
        return None

    def atom(text: str) -> bool | None:
        m = _ATOM_RE.match(text)
        if not m:
            return None
        left, op, right = m.groups()
        quoted = ("'", '"')
        var = left if left[0] not in quoted else right
        if var[0] in quoted or var not in env:
            return None
        a, b = (v[1:-1] if v[0] in quoted else env[var] for v in (left, right))
        if op.endswith("in"):
            return (a in b) != op.startswith("not")
        if var.startswith("python"):
            if left[0] in quoted:                 # '3.9' < python_version
                a, b = b, a
                op = {">": "<", "<": ">", ">=": "<=", "<=": ">="}.get(op, op)
            return version_satisfies(a, op + b)
        return {"==": a == b, "!=": a != b}.get(op)

    unknown = False
    for alternative in re.split(r"\s+or\s+", marker.strip()):
        results = [atom(t) for t in re.split(r"\s+and\s+", alternative)]
        if all(r is True for r in results):
            return True
        unknown = unknown or (False not in results)
    return None if unknown else False


def check_comfy_requirements(py_exe: str, comfy_dir: str) -> dict[str, list[str]]:
    """What ComfyUI's requirements.txt asks for and this interpreter does not have (the studio starts ComfyUI with it)."""
    res: dict[str, list[str]] = {"missing": [], "missing_optional": [], "damaged": []}
    reqs = parse_requirements(os.path.join(comfy_dir, "requirements.txt"))
    info = dist_info(py_exe, [r[0] for r in reqs]) if reqs else None
    if info is None:
        return res
    have, damaged, env = info["versions"], set(info.get("damaged") or []), info.get("env") or {}
    for name, spec, marker, essential in reqs:
        if marker_applies(marker, env) is not True:
            continue
        ver = have.get(name)
        if ver is None:
            label = name
        elif name in damaged:
            label = f"{name} {ver} (damaged)"
            res["damaged"].append(name)
        elif not version_satisfies(ver, spec):
            label = f"{name} {ver} ({spec})"
        else:
            continue
        res["missing" if essential else "missing_optional"].append(label)
    return res


# ------------------------------------------------------------------ Python & Venv Probe
_PY_PROBE_SCRIPT = r"""
import importlib.metadata, importlib.util, json, sys
pkgs = json.loads(sys.argv[1])
def present(name):
    # a folder without __init__.py still yields a spec (namespace package): that is a gutted installation
    spec = importlib.util.find_spec(name)
    return spec is not None and spec.origin not in (None, "namespace")

found = {}
for name in pkgs:
    found[name] = present(name)

dist_names = [
    "torch", "torchvision", "torchaudio", "numpy", "Pillow", "av", "aiohttp",
    "scipy", "psutil", "huggingface-hub", "diffusers", "transformers",
    "accelerate", "safetensors", "peft", "onnx", "onnxruntime", "onnxruntime-gpu", "imageio-ffmpeg",
]
versions = {}
for dn in dist_names:
    try:
        versions[dn] = importlib.metadata.version(dn)
    except Exception:
        pass

torch_info = {"installed": False, "version": "", "cuda_available": False, "cuda_version": ""}
def emit(tag):
    # marked lines: plugins may print their own text, and importing a damaged torch can kill the interpreter
    print("\n" + tag + json.dumps({
        "executable": sys.executable,
        "version": list(sys.version_info[:3]),
        "version_str": ".".join(str(x) for x in sys.version_info[:3]),
        "prefix": sys.prefix,
        "base_prefix": getattr(sys, "base_prefix", sys.prefix),
        "is_venv": sys.prefix != getattr(sys, "base_prefix", sys.prefix),
        "torch": torch_info,
        "packages": found,
        "versions": versions,
    }), flush=True)

emit("@@base ")
if present("torch"):
    try:
        import torch
        torch_info["installed"] = True
        torch_info["version"] = getattr(torch, "__version__", "")
        torch_info["cuda_version"] = getattr(torch.version, "cuda", "") or ""
        torch_info["cuda_available"] = bool(torch.cuda.is_available())
    except Exception as e:
        torch_info["error"] = str(e)[:180]
emit("@@full ")
"""

# find_spec only proves that a folder exists: really import each package to notice damaged files
_IMPORT_CHECK_SCRIPT = r"""
import importlib, json, sys
for name, module in json.loads(sys.argv[1]):
    print("\n@@try " + name, flush=True)
    try:
        if getattr(importlib.import_module(module), "__file__", None) is None:
            raise ImportError("the package folder has lost its files")
        print("\n@@ok " + name, flush=True)
    except BaseException as e:
        print("\n@@bad " + name + " " + json.dumps((type(e).__name__ + ": " + str(e))[:160]), flush=True)
"""


_DEPENDENCY_SCRIPT = r"""
import importlib.metadata as md, json, re, sys
norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
seen, todo = set(), [norm(n) for n in json.loads(sys.argv[1])]
found = []
while todo:
    name = todo.pop()
    if name in seen or name in ("torch", "torchvision", "torchaudio"):
        continue
    seen.add(name)
    try:
        requires = md.requires(name) or []
        md.version(name)
    except Exception:
        continue
    found.append(name)
    for line in requires:
        if "extra ==" not in line:
            m = re.match(r"[A-Za-z0-9._-]+", line.strip())
            if m:
                todo.append(norm(m.group(0)))
print("@@deps " + json.dumps(sorted(found)))
"""


def dependency_closure(exe: str, packages: list[str]) -> list[str]:
    """The installed packages and everything they need. PyTorch is left out: it must come from the CUDA index."""
    out = _run([exe, "-I", "-B", "-c", _DEPENDENCY_SCRIPT, json.dumps(packages)], timeout=60)[1]
    for line in out.splitlines():
        if line.startswith("@@deps "):
            return json.loads(line[7:])
    return []


def _marked_json(out: str, tag: str) -> dict[str, Any] | None:
    for line in out.splitlines():
        if line.startswith(tag):
            try:
                return json.JSONDecoder().raw_decode(line[len(tag):])[0]
            except ValueError:
                return None
    return None


def check_imports(exe: str, modules: list[tuple[str, str]], timeout: int = 120) -> dict[str, str]:
    """{package: error} for every (package, module) that cannot be imported. A crash or hang is blamed on the
    package being imported at that moment; the remaining ones are checked in a new process."""
    broken: dict[str, str] = {}
    todo = list(modules)
    while todo:
        rc, out, err = _run([exe, "-I", "-B", "-c", _IMPORT_CHECK_SCRIPT, json.dumps(todo)], timeout=timeout)
        current, finished = "", set()
        for line in out.splitlines():
            tag, _, rest = line.partition(" ")
            if tag == "@@try":
                current = rest.strip()
            elif tag == "@@ok":
                finished.add(rest.strip())
                current = ""
            elif tag == "@@bad":
                name, _, msg = rest.partition(" ")
                try:
                    broken[name] = json.loads(msg)
                except ValueError:
                    broken[name] = msg.strip()
                finished.add(name)
                current = ""
        if current:
            broken[current] = "import hangs" if rc == -2 else f"import crashes Python (exit code {rc})"
            finished.add(current)
        if not current or not finished:
            break
        todo = [m for m in todo if m[0] not in finished]
    return broken



def _parse_ver_tuple(ver_str: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (ver_str or "").split("+")[0])
    return tuple(int(x) for x in nums[:3])


def _cuda_tag(ver_str: str) -> str:
    m = re.search(r"\+(cu\d+|cpu|rocm[\d.]+)", (ver_str or "").lower())
    return m.group(1) if m else ""


def analyze_venv_conflicts(
    info: dict[str, Any],
    *,
    is_portable: bool = False,
    pip_check_lines: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect package version mismatches and environment risks in an existing Python/venv."""
    conflicts: list[dict[str, Any]] = []
    vers = info.get("versions") or {}
    torch_info = info.get("torch") or {}

    if not info.get("is_venv") and not is_portable:
        conflicts.append({"level": "warn", "code": "not_a_venv", "key": "venv.conflict_system_py", "params": {}})

    # Torch checks
    t_ver = torch_info.get("version") or vers.get("torch", "")
    t_tup = _parse_ver_tuple(t_ver)
    if torch_info.get("installed"):
        if not torch_info.get("cuda_available"):
            conflicts.append({"level": "warn", "code": "torch_cpu_only", "key": "venv.conflict_torch_cpu", "params": {"ver": t_ver}})
        if t_tup and t_tup < (2, 7):              # ComfyUI's minimum
            conflicts.append({"level": "warn", "code": "torch_too_old", "key": "venv.conflict_torch_old", "params": {"ver": t_ver}})
        t_tag = _cuda_tag(t_ver)
        for peer in ("torchvision", "torchaudio"):
            p_ver = vers.get(peer, "")
            p_tag = _cuda_tag(p_ver)
            if t_tag and p_tag and t_tag != p_tag:
                conflicts.append({
                    "level": "warn",
                    "code": "torch_abi_mismatch",
                    "key": "venv.conflict_torch_abi",
                    "params": {"torch": t_ver, "peer": f"{peer} {p_ver}"},
                })

    # ONNX Runtime CPU + GPU dual-install conflict
    if vers.get("onnxruntime") and vers.get("onnxruntime-gpu"):
        conflicts.append({
            "level": "warn",
            "code": "onnxruntime_dual",
            "key": "venv.conflict_onnx_dual",
            "params": {"cpu": vers["onnxruntime"], "gpu": vers["onnxruntime-gpu"]},
        })

    # NumPy 2.x + old Torch/ONNX ABI risk
    np_ver = vers.get("numpy", "")
    np_tup = _parse_ver_tuple(np_ver)
    if np_tup and np_tup >= (2, 0):
        if t_tup and t_tup < (2, 3):
            conflicts.append({"level": "warn", "code": "numpy_abi_risk", "key": "venv.conflict_numpy_abi", "params": {"numpy": np_ver, "other": f"torch {t_ver}"}})
        ort_ver = vers.get("onnxruntime-gpu") or vers.get("onnxruntime") or ""
        ort_tup = _parse_ver_tuple(ort_ver)
        if ort_tup and ort_tup < (1, 19):
            conflicts.append({"level": "warn", "code": "numpy_abi_risk", "key": "venv.conflict_numpy_abi", "params": {"numpy": np_ver, "other": f"onnxruntime {ort_ver}"}})

    # Existing pip check dependency conflicts
    for line in (pip_check_lines or [])[:5]:
        conflicts.append({"level": "warn", "code": "pip_check", "key": "venv.conflict_pip_check", "params": {"msg": line[:180]}})

    return conflicts


def _resolve_python_exe(path: str) -> str:
    """Accept either a python.exe path OR a venv/portable directory."""
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return ""
    if PC.is_python_file(raw):
        return os.path.normpath(os.path.abspath(raw))
    if os.path.isdir(raw):
        for cand in PC.python_candidates(raw):
            if os.path.isfile(cand):
                return os.path.normpath(os.path.abspath(cand))
    return ""


def _pip_check(exe: str) -> list[str]:
    """Broken requirements as pip reports them; venvs created by uv have no pip, so uv is asked instead."""
    rc, out, err = _run([exe, "-I", "-B", "-m", "pip", "check"], timeout=6)
    if rc != 0 and out.strip():
        return [ln.strip() for ln in out.strip().splitlines() if ln.strip() and "no broken" not in ln.lower()]
    uv = _find_bin("uv") if "No module named pip" in err else ""
    if not uv:
        return []
    rc, _, err = _run([uv, "pip", "check", "--python", exe], timeout=15)
    if rc == 0:
        return []
    return [ln.strip() for ln in err.splitlines() if ln.strip().startswith("The package ")]


def probe_python(path: str, manifest: dict[str, Any] | None = None, *, deep: bool = True) -> dict[str, Any]:
    """deep=False skips importing every package (used for the quick scan when the wizard starts)."""
    manifest = manifest or load_manifest()
    exe = _resolve_python_exe(path)
    if not exe or not os.path.isfile(exe):
        return {"ok": False, "exists": False, "path": path, "error": "python_not_found"}
    if "windowsapps" in exe.lower():
        return {"ok": False, "exists": True, "path": exe, "error": "ms_store_stub"}

    core_pkgs = [p["import"] for p in manifest.get("python_packages", {}).get("core", [])]
    extra_pkgs = [p["import"] for p in manifest.get("python_packages", {}).get("image_and_faceswap", [])]
    all_pkgs = list(dict.fromkeys(core_pkgs + extra_pkgs))

    # the first "import torch" after a reboot can take far longer than the other probes
    rc, out, err = _run([exe, "-I", "-B", "-c", _PY_PROBE_SCRIPT, json.dumps(all_pkgs)], timeout=90)
    info = _marked_json(out, "@@full ")
    if info is None:
        info = _marked_json(out, "@@base ")
        if info is None:
            error = (err or "probe_failed") if rc != 0 else "invalid_probe_output"
            return {"ok": False, "exists": True, "path": exe, "error": error[:240]}
        # the interpreter works, but "import torch" never came back
        why = "import torch hangs" if rc == -2 else f"import torch crashes Python (exit code {rc})"
        info["torch"] = {"installed": False, "version": "", "cuda_available": False, "cuda_version": "", "error": why}

    ver = tuple(info.get("version") or [0, 0, 0])
    min_v = tuple(manifest.get("min_python") or [3, 10])
    max_v = tuple(manifest.get("max_python") or [3, 12])
    version_ok = (min_v <= ver[:2] <= max_v)
    warnings = []
    if ver[:2] > max_v:
        warnings.append("python_too_new")
    elif ver[:2] < min_v:
        warnings.append("python_too_old")

    pkgs_map = info.get("packages") or {}
    tool_cache: dict[str, bool] = {}

    def _is_optional_satisfied(pkg: dict[str, Any]) -> bool:
        tool_name = pkg.get("optional_if_tool")
        if not tool_name:
            return False
        if tool_name not in tool_cache:
            tool_cache[tool_name] = bool(_find_bin(tool_name))
        return tool_cache[tool_name]

    missing_core = [
        p for p in manifest.get("python_packages", {}).get("core", [])
        if not pkgs_map.get(p["import"]) and not _is_optional_satisfied(p)
    ]
    missing_extra = [p for p in manifest.get("python_packages", {}).get("image_and_faceswap", []) if not pkgs_map.get(p["import"])]

    torch_ok = bool((info.get("torch") or {}).get("installed"))
    to_check: list[tuple[str, str]] = []
    pip_names: dict[str, str] = {}
    for p in [*manifest.get("python_packages", {}).get("core", []), *manifest.get("python_packages", {}).get("image_and_faceswap", [])]:
        if pkgs_map.get(p["import"]) and (torch_ok or p["import"] != "accelerate"):
            to_check.append((p["import"], p.get("check") or p["import"]))
            pip_names[p["import"]] = p["pip"]
    if torch_ok:
        for peer in ("torchvision", "torchaudio"):
            to_check.append((peer, peer))
            pip_names[peer] = peer
    errors = check_imports(exe, to_check) if deep and version_ok else {}
    broken = [pip_names.get(n, n) for n in errors]

    # Run fast `pip check` to surface pre-existing broken requirements in this venv
    pip_check_lines = _pip_check(exe)

    is_portable = "python_embeded" in exe.lower()
    conflicts = analyze_venv_conflicts(info, is_portable=is_portable, pip_check_lines=pip_check_lines)
    if broken:
        first = next(iter(errors.values()))
        conflicts.insert(0, {"level": "warn", "code": "broken_pkg", "key": "venv.conflict_broken_pkg",
                             "params": {"pkgs": ", ".join(broken), "msg": first}})

    return {
        "ok": version_ok,
        "exists": True,
        "path": exe,
        "version": info.get("version_str", ""),
        "version_tuple": list(ver),
        "version_ok": version_ok,
        "is_venv": bool(info.get("is_venv")),
        "is_portable": is_portable,
        "torch": info.get("torch") or {},
        "packages": pkgs_map,
        "versions": info.get("versions") or {},
        "missing_core": [p["pip"] for p in missing_core],
        "missing_extra": [p["pip"] for p in missing_extra],
        "broken": broken,
        "conflicts": conflicts,
        "warnings": warnings,
    }


def discover_venvs(existing_env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    candidates = []
    if existing_env and existing_env.get("STUDIO_PYTHON"):
        candidates.append(existing_env["STUDIO_PYTHON"])
    candidates.extend([
        PC.venv_python(os.path.join(STUDIO_DIR, "venv")),
        PC.venv_python(os.path.join(PARENT_DIR, "venv")),
        os.path.join(PARENT_DIR, "python_embeded", "python.exe"),
        PC.venv_python(os.path.join(STUDIO_DIR, ".venv")),
    ])
    seen: set[str] = set()
    found = []
    for c in candidates:
        exe = _resolve_python_exe(c)
        if not exe:
            continue
        k = os.path.normcase(exe)
        if k in seen:
            continue
        seen.add(k)
        found.append(probe_python(exe, deep=False))
    return found


def venv_root(python_exe: str) -> str:
    """Folder of the venv that python_exe belongs to, or "" if it is not a venv (system / portable Python).
    Works for broken venvs too: only the files are inspected, nothing is executed."""
    exe = os.path.abspath(python_exe) if python_exe else ""
    scripts = os.path.dirname(exe)
    root = os.path.dirname(scripts)
    if os.path.normcase(os.path.basename(scripts)) == os.path.normcase(PC.venv_bin()) and os.path.isfile(os.path.join(root, "pyvenv.cfg")):
        return root
    return ""


# ------------------------------------------------------------------ ComfyUI & Nodes Probe
def resolve_comfy_dir(path: str) -> str:
    """Normalize a ComfyUI path; a parent folder (ComfyUI_windows_portable) resolves to its ComfyUI subfolder."""
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return ""
    norm = os.path.normpath(os.path.abspath(raw))
    if not os.path.isfile(os.path.join(norm, "main.py")) and os.path.isfile(os.path.join(norm, "ComfyUI", "main.py")):
        norm = os.path.join(norm, "ComfyUI")
    return norm
def _check_native_nodes_static(comfy_dir: str, required_nodes: list[str]) -> dict[str, bool]:
    """Scan ComfyUI's nodes.py and comfy_extras/ for required LTX-2.3 node class names."""
    results = {n: False for n in required_nodes}
    search_files = []
    for base in (os.path.join(comfy_dir, "nodes.py"),):
        if os.path.isfile(base):
            search_files.append(base)
    extras_dir = os.path.join(comfy_dir, "comfy_extras")
    if os.path.isdir(extras_dir):
        for fn in os.listdir(extras_dir):
            if fn.endswith(".py"):
                search_files.append(os.path.join(extras_dir, fn))

    remaining = set(required_nodes)
    for fp in search_files:
        if not remaining:
            break
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            continue
        for node in list(remaining):
            if f'"{node}"' in txt or f"'{node}'" in txt or f"class {node}" in txt:
                results[node] = True
                remaining.discard(node)
    return results


def _clip_type_known(comfy_dir: str, clip_type: str) -> bool:
    """CLIPLoader lists its text encoder types in nodes.py; an older ComfyUI lacks "flux2"."""
    try:
        with open(os.path.join(comfy_dir, "nodes.py"), "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
    except OSError:
        return False
    return f'"{clip_type}"' in txt or f"'{clip_type}'" in txt


def probe_comfyui(path: str, port: int = 8189, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = manifest or load_manifest()
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return {"ok": False, "exists": False, "path": "", "error": "empty"}
    norm = resolve_comfy_dir(raw)

    main_py = os.path.join(norm, "main.py")
    comfy_pkg = os.path.join(norm, "comfy")
    if not (os.path.isfile(main_py) and os.path.isdir(comfy_pkg)):
        return {"ok": False, "exists": os.path.isdir(norm), "path": norm, "error": "not_comfyui_dir"}

    # Detect layout
    parent = os.path.dirname(norm)
    embedded_py = os.path.join(parent, "python_embeded", "python.exe")
    layout = "portable" if os.path.isfile(embedded_py) else ("git" if os.path.isdir(os.path.join(norm, ".git")) else "standard")

    # Version detection
    version = ""
    ver_file = os.path.join(norm, "comfyui_version.py")
    if os.path.isfile(ver_file):
        try:
            with open(ver_file, "r", encoding="utf-8", errors="ignore") as f:
                m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', f.read())
                if m:
                    version = m.group(1)
        except OSError:
            pass

    # Required native nodes check
    req_nodes = manifest.get("comfyui", {}).get("required_native_nodes", [])
    native_map = _check_native_nodes_static(norm, req_nodes)
    missing_native = [n for n, ok in native_map.items() if not ok]

    # Image Studio (FLUX.2 Klein) runs in this ComfyUI too, but only needs a newer core: missing pieces are a warning,
    # never a blocker for a video only setup. All of it is ComfyUI core, no custom node to fetch.
    img_cfg = manifest.get("comfyui", {})
    image_map = _check_native_nodes_static(norm, img_cfg.get("image_native_nodes", []))
    missing_image = [n for n, ok in image_map.items() if not ok]
    clip_type = img_cfg.get("image_clip_type", "")
    if clip_type and not _clip_type_known(norm, clip_type):
        missing_image.append(f"CLIPLoader type {clip_type}")

    # Custom nodes check
    cn_dir = os.path.join(norm, "custom_nodes")
    custom_nodes = []
    for cn in manifest.get("comfyui", {}).get("custom_nodes", []):
        cn_path = os.path.join(cn_dir, cn["dir_name"])
        try:
            installed = os.path.isdir(cn_path) and bool(os.listdir(cn_path))
        except OSError:
            installed = False
        custom_nodes.append({
            **cn,
            "installed": installed,
            "path": cn_path,
        })

    # Port check
    port_info = probe_port(port)

    return {
        "ok": len(missing_native) == 0,
        "exists": True,
        "path": norm,
        "layout": layout,
        "embedded_python": embedded_py if os.path.isfile(embedded_py) else "",
        "version": version,
        "native_nodes": native_map,
        "missing_native_nodes": missing_native,
        "image_nodes_ok": not missing_image,
        "missing_image_nodes": missing_image,
        "image_known_good_version": img_cfg.get("image_known_good_version", ""),
        "custom_nodes": custom_nodes,
        "models_dir": os.path.join(norm, "models"),
        "extra_model_paths_exists": os.path.isfile(os.path.join(norm, "extra_model_paths.yaml")),
        "port": port_info,
    }


def discover_comfyui(existing_env: dict[str, str] | None = None, port: int = 8189) -> list[dict[str, Any]]:
    candidates = []
    if existing_env and existing_env.get("COMFYUI_DIR"):
        candidates.append(existing_env["COMFYUI_DIR"])
    candidates.extend([
        os.path.join(PARENT_DIR, "ComfyUI"),
        os.path.join(STUDIO_DIR, "ComfyUI"),
        os.path.join(SYS_DRIVE, "ComfyUI"),                       # usual install spots of a standalone ComfyUI
        os.path.join(SYS_DRIVE, "ComfyUI_windows_portable", "ComfyUI"),
    ])
    seen: set[str] = set()
    out = []
    for c in candidates:
        res = probe_comfyui(c, port=port)
        if res.get("exists") and res.get("error") != "not_comfyui_dir":
            k = res["path"].lower()
            if k not in seen:
                seen.add(k)
                out.append(res)
    return out


# ------------------------------------------------------------------ HF Token Check (optional, explicit)
def test_hf_token(token: str) -> dict[str, Any]:
    tok = (token or "").strip()
    if not tok:
        return {"ok": False, "error": "empty_token"}
    req = urllib.request.Request(
        "https://huggingface.co/api/whoami-v2",
        headers={"Authorization": f"Bearer {tok}", "User-Agent": "ReatsVideoStudioInstaller/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {
                "ok": True,
                "name": data.get("name") or data.get("fullname") or "verified",
                "type": data.get("type", "user"),
            }
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}", "invalid_token": e.code in (401, 403)}
    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}
