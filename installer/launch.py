"""Starts Reat's Video Studio: used by start_video_studio.bat or .sh and by the installer's "launch" button.

Stdlib only. Reads .env the same way the studio does, never starts a second studio, explains a busy port and
opens the browser only once the studio really answers.

Exit codes: 0 fine, 2 port in use by another program, otherwise whatever the studio ended with.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from typing import Any

INSTALLER_DIR = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.dirname(INSTALLER_DIR)
if STUDIO_DIR not in sys.path:
    sys.path.insert(0, STUDIO_DIR)

import platform_compat as PC  # noqa: E402
from installer import envfile, probes as P  # noqa: E402

DEFAULT_PORT = 8190
EXIT_PORT_BUSY = 2


def settings(studio_dir: str) -> dict[str, Any]:
    """The port the studio will use, by the studio's own rule: the process environment wins over .env."""
    vals: dict[str, str] = {}
    for folder in (studio_dir, os.path.dirname(studio_dir)):
        vals, _, existed = envfile.read_env_file(os.path.join(folder, ".env"))
        if existed:
            break
    raw = (os.environ.get("STUDIO_PORT") or vals.get("STUDIO_PORT") or "").strip()
    warning = ""
    port = DEFAULT_PORT
    if raw:
        # tolerate leftovers after the number ("8190 # note"), refuse everything that is not a usable port
        digits = raw[:len(raw) - len(raw.lstrip("0123456789"))]
        if digits and 1024 <= int(digits) <= 65535:
            port = int(digits)
            if digits != raw:
                warning = f"STUDIO_PORT={raw!r}: using {port}."
        else:
            warning = f"STUDIO_PORT={raw!r} is not a usable port (1024-65535): using {port}."
    return {"port": port, "url": f"http://127.0.0.1:{port}", "python": vals.get("STUDIO_PYTHON", "").strip(), "warning": warning}


def python_problem(exe: str) -> str:
    """"" when exe is a working interpreter, else "python_not_found" or "python_broken"."""
    if not exe or not os.path.isfile(exe):
        return "python_not_found"
    # starting an emptied .exe can open a blocking Windows dialog; links also report size 0 and are fine
    if os.path.getsize(exe) == 0 and not os.path.islink(exe):
        return "python_broken"
    return "" if P._run([exe, "-I", "-c", "pass"], timeout=60)[0] == 0 else "python_broken"


def child_env(port: int) -> dict[str, str]:
    """A foreign PYTHONPATH or PYTHONHOME (set up for some other program) must not reach the studio."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    env["STUDIO_PORT"] = str(port)
    return env


def listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_until_up(proc: subprocess.Popen, port: int, timeout: float) -> str:
    """"up", "exited" or "starting" (still running, not listening yet)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return "exited"
        if listening(port):
            return "up"
        time.sleep(0.3)
    return "starting"


def say(text: str) -> None:
    try:
        print(f"[Reat's Video Studio] {text}", flush=True)
    except (OSError, UnicodeError):
        pass


def main(argv: list[str]) -> int:
    browser = "--no-browser" not in argv
    cfg = settings(STUDIO_DIR)
    port, url = cfg["port"], cfg["url"]
    if cfg["warning"]:
        say(cfg["warning"])

    state = P.probe_port(port)
    if not state.get("free"):
        if state.get("service") == "video_studio":
            say(f"Already running at {url}")
            if browser:
                webbrowser.open(url)
            return 0
        who = "ComfyUI" if state.get("service") == "comfyui" else "another program"
        say(f"Port {port} is already used by {who}. Close it, or set another STUDIO_PORT in .env.")
        say(f"Port {port} ist bereits durch {'ComfyUI' if who == 'ComfyUI' else 'ein anderes Programm'} belegt. "
            "Programm beenden oder in der .env einen anderen STUDIO_PORT setzen.")
        return EXIT_PORT_BUSY

    proc = subprocess.Popen([sys.executable, os.path.join(STUDIO_DIR, "server.py")], cwd=STUDIO_DIR, env=child_env(port))
    if browser:
        def open_when_up() -> None:
            if wait_until_up(proc, port, 180) == "up":
                webbrowser.open(url)
        threading.Thread(target=open_when_up, daemon=True).start()
    while True:
        try:
            rc = proc.wait()
            break
        except KeyboardInterrupt:           # Ctrl+C reaches the studio too: let it shut ComfyUI down first
            continue
    # Windows: closed with Ctrl+C. Linux: SIGINT (-2/130) or SIGTERM (-15/143)
    fine = (0, 0xC000013A, -1073741510) if PC.IS_WIN else (0, -2, 130, -15, 143)
    if rc not in fine:
        name = PC.launcher("install")
        say(f"The studio ended with exit code {rc}. If packages are missing or damaged, run {name} and choose 'Repair'.")
        say(f"Das Studio wurde mit Code {rc} beendet. Bei fehlenden oder defekten Paketen: {name} starten, 'Reparieren' wählen.")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
