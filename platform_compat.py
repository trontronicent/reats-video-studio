"""Everything that differs between Windows and Linux, in one place: venv layout, launchers, child process flags,
killing a process tree, "is there a desktop", where tools and fonts live outside PATH.

Stdlib only: the installer imports this from its bare bootstrap Python, before any package is installed.
On Windows every helper returns exactly what the code used before this module existed.
"""
from __future__ import annotations

import glob
import ntpath
import os
import posixpath
import shutil
import signal
import subprocess
from typing import Any

IS_WIN = os.name == "nt"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SIGKILL = getattr(signal, "SIGKILL", 9)


# ---------------------------------------------------------------- Python and venvs
def venv_bin() -> str:
    """Name of the folder inside a venv that holds the interpreter."""
    return "Scripts" if IS_WIN else "bin"


def venv_python(root: str) -> str:
    """The interpreter of the venv in root (it need not exist)."""
    return os.path.join(root, "Scripts", "python.exe") if IS_WIN else os.path.join(root, "bin", "python")


def python_candidates(base: str) -> list[str]:
    """Where an interpreter may sit when the user points at a folder instead of the interpreter itself."""
    if IS_WIN:
        rels = [os.path.join("Scripts", "python.exe"), "python.exe", os.path.join("python_embeded", "python.exe"),
                os.path.join("venv", "Scripts", "python.exe"), os.path.join(".venv", "Scripts", "python.exe")]
    else:
        rels = [os.path.join("bin", "python"), os.path.join("bin", "python3"),
                os.path.join("venv", "bin", "python"), os.path.join(".venv", "bin", "python")]
    return [os.path.join(base, r) for r in rels]


def is_python_file(path: str) -> bool:
    """A file that can be run as an interpreter: python.exe on Windows, any executable file on Linux."""
    if not os.path.isfile(path):
        return False
    return path.lower().endswith(".exe") if IS_WIN else os.access(path, os.X_OK)


def is_full_path(path: str) -> bool:
    """An absolute path the user typed (quotes allowed). Windows needs a drive and none of <>:"|?*."""
    p = (path or "").strip().strip('"').strip("'")
    if IS_WIN:
        drive, rest = ntpath.splitdrive(p)
        return bool(drive) and rest.startswith(("\\", "/")) and not any(c in rest for c in '<>:"|?*')
    return posixpath.isabs(p) and "\0" not in p


def client_name(name: str) -> str:
    """The bare file name a browser sent with an upload. Some send the whole path, with the separators of the
    browser's system, not the studio's: C:\\pics\\a.png reaches a studio on Linux too."""
    return ntpath.basename(name or "")


def volume_name(path: str) -> str:
    """What a disk space message names: the drive (D:) on Windows, the mount point (/, /home, /mnt/data) on Linux."""
    if IS_WIN:
        return ntpath.splitdrive(path)[0].upper()
    p = os.path.abspath(path or "/")
    while True:
        try:
            if os.path.ismount(p):
                return p
        except OSError:
            pass
        parent = os.path.dirname(p)
        if parent == p:
            return p
        p = parent


def launcher(name: str) -> str:
    """File name of a launcher script: install / start_video_studio with .bat or .sh."""
    return name + (".bat" if IS_WIN else ".sh")


# ---------------------------------------------------------------- child processes
def tree_kwargs() -> dict[str, Any]:
    """Popen arguments for a child whose whole tree kill_tree() must be able to end later."""
    return {"creationflags": NOWIN} if IS_WIN else {"start_new_session": True}


def detach_kwargs() -> dict[str, Any]:
    """Popen arguments for a child that must outlive the terminal or window that started it."""
    if IS_WIN:
        return {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def low_priority(cmd: list[str]) -> tuple[list[str], dict[str, Any]]:
    """(command, Popen arguments) to run cmd below normal priority. Linux uses nice in front of the command, because
    preexec_fn is not safe in a threaded server."""
    if IS_WIN:
        return cmd, {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)}
    nice = shutil.which("nice")
    return ([nice, "-n", "10", *cmd] if nice else cmd), {}


def kill_tree(proc: subprocess.Popen) -> None:
    """End proc and its children. Windows: taskkill /T. Linux: the process group, but only if proc leads its own
    group (started with tree_kwargs or detach_kwargs), never the group the studio itself belongs to."""
    if proc.poll() is None:
        if IS_WIN:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=15, creationflags=NOWIN)
            except Exception:
                pass
        else:
            try:
                if os.getpgid(proc.pid) == proc.pid:
                    os.killpg(proc.pid, _SIGKILL)
            except (OSError, AttributeError):
                pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def exit_on_term_signals() -> None:
    """Linux: SIGTERM (kill, systemd) and SIGHUP (terminal closed) end Python without running atexit, which would leave
    ComfyUI running. Turn them into SystemExit so the normal shutdown runs. Windows keeps its behaviour."""
    if IS_WIN:
        return

    def _exit(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)
    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, _exit)


def reuse_address() -> bool:
    """SO_REUSEADDR for our HTTP servers. Windows: off, there it lets a second server bind the same port. Linux: on,
    there it only skips the TIME_WAIT minute after a restart and never allows two listeners."""
    return not IS_WIN


# terminal programs, best first, with the option that runs a command
_TERMINALS = (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]), ("xfce4-terminal", ["-x"]),
              ("mate-terminal", ["-x"]), ("kitty", []), ("alacritty", ["-e"]), ("xterm", ["-e"]))


def terminal_command(argv: list[str]) -> list[str] | None:
    """A command that runs argv in a new terminal window on Linux, or None (Windows, or no terminal installed)."""
    if IS_WIN:
        return None
    for name, opt in _TERMINALS:
        exe = shutil.which(name)
        if exe:
            return [exe, *opt, *argv]
    return None


def has_desktop() -> bool:
    """False when nobody could see a window: a Windows service account, or Linux without X11/Wayland (SSH, systemd)."""
    if IS_WIN:
        return "systemprofile" not in os.environ.get("USERPROFILE", "").lower()
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# ---------------------------------------------------------------- tools and fonts outside PATH
WSL_LIB = "/usr/lib/wsl/lib"


def nvidia_smi() -> str:
    """The nvidia-smi to call. Under WSL it lives in /usr/lib/wsl/lib, which only the first shell gets on PATH:
    `su -`, `sudo -i`, cron and services start with a clean PATH and would report "no GPU"."""
    if IS_WIN:
        return "nvidia-smi"
    found = shutil.which("nvidia-smi")
    if found:
        return found
    wsl = os.path.join(WSL_LIB, "nvidia-smi")
    return wsl if os.path.isfile(wsl) and os.access(wsl, os.X_OK) else "nvidia-smi"


def c_compiler() -> str:
    """The C compiler Triton would find (CC, then cc, gcc, clang), or "" if there is none. PyTorch on Linux ships
    Triton, which compiles a small module on the first GPU run and fails without a compiler."""
    cc = os.environ.get("CC", "").strip()
    if cc:
        return shutil.which(cc) or (cc if os.path.isfile(cc) else "")
    for name in ("cc", "gcc", "clang"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _posix_dirs() -> list[str]:
    """Folders that hold programs but may be missing from PATH (service accounts, a fresh login, snap)."""
    return [os.path.join(os.path.expanduser("~"), ".local", "bin"), "/usr/local/bin", "/usr/bin", "/snap/bin"]


def ffmpeg_patterns(name: str) -> list[str]:
    """Glob patterns for ffmpeg/ffprobe after PATH and imageio-ffmpeg failed."""
    if not IS_WIN:
        return [os.path.join(d, name) for d in _posix_dirs()]
    pats = [os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "ffmpeg", "bin", name + ".exe")]
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:                            # winget installs ffmpeg per user, outside PATH until the next login
        winget = os.path.join(glob.escape(local_app), "Microsoft", "WinGet")
        pats[:0] = [os.path.join(winget, "Links", name + ".exe"),
                    os.path.join(winget, "Packages", "Gyan.FFmpeg*", "**", "bin", name + ".exe")]
    return pats


def tool_patterns(name: str, runtime_dir: str) -> list[str]:
    """Glob patterns the installer searches for git, uv, ffmpeg... after PATH; runtime_dir is its own .installer_runtime."""
    if not IS_WIN:
        return [os.path.join(runtime_dir, name), os.path.join(runtime_dir, "**", name)] + [os.path.join(d, name) for d in _posix_dirs()]
    sys_drive = os.environ.get("SystemDrive", "C:") + os.sep
    user = os.path.expanduser("~")
    exe = f"{name}.exe"
    return [
        os.path.join(runtime_dir, exe),
        os.path.join(runtime_dir, "**", exe),
        os.path.join(user, "AppData", "Local", "Microsoft", "WinGet", "Links", exe),
        os.path.join(user, "AppData", "Local", "Microsoft", "WinGet", "Packages", "**", exe),
        os.path.join(os.environ.get("ProgramFiles", sys_drive + "Program Files"), "Git", "cmd", exe),
        os.path.join(sys_drive, "ffmpeg", "bin", exe),
    ]


def title_fonts() -> list[str]:
    """Bold sans fonts for title clips, best first. On Linux the usual package paths, then whatever fontconfig picks."""
    if IS_WIN:
        return [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"]
    fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",          # Debian, Ubuntu
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",        # Fedora
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",                      # Arch
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
    ]
    fc = shutil.which("fc-match")
    if fc:
        try:
            r = subprocess.run([fc, "-f", "%{file}", "sans:bold"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                fonts.append(r.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    return fonts
