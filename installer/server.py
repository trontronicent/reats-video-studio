"""Pure-stdlib local HTTP + SSE server for the Reat's Video Studio Visual Browser Installer.

Binds strictly to 127.0.0.1 with a random per-session token for all mutating endpoints.
Zero third-party packages required so it runs on a freshly bootstrapped isolated Python.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import mimetypes
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# Ensure video_studio root is on sys.path
INSTALLER_DIR = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.dirname(INSTALLER_DIR)
if STUDIO_DIR not in sys.path:
    sys.path.insert(0, STUDIO_DIR)

import platform_compat as PC  # noqa: E402
from installer import actions, cleanup_settings as CS, diagnostics as DG, envfile, launch, lifecycle, models as M, probes as P, profile  # noqa: E402

STATIC_DIR = os.path.join(INSTALLER_DIR, "static")
LAST_PROFILE_PATH = os.path.join(STUDIO_DIR, ".installer_runtime", "last_profile.json")
SESSION_TOKEN = secrets.token_urlsafe(24)
RUNNER = actions.JobRunner()
LIFE = lifecycle.Lifecycle()
MANIFEST = P.load_manifest()
VERSIONS = P.read_versions()
NOWIN = PC.NOWIN


def _browse_tk(title: str, initial: str) -> str | None:
    """tkinter folder dialog: the chosen folder, "" when cancelled, None when tkinter cannot open a window."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(
            title=title or "Select Folder",
            initialdir=initial if (initial and os.path.isdir(initial)) else None,
        )
        root.destroy()
        return os.path.normpath(chosen) if chosen else ""
    except Exception:
        return None


def _browse_folder_windows(title: str = "Select Folder", initial: str = "") -> str:
    """Open a native Windows folder picker dialog (tkinter first, PowerShell fallback)."""
    # Try tkinter in a short-lived thread/call (fastest, cleanest native dialog on Windows)
    chosen = _browse_tk(title, initial)
    if chosen is not None:
        return chosen

    # Fallback: PowerShell Shell.Application BrowseForFolder
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        f"$d.Description = '{(title or 'Select Folder').replace(chr(39), '')}'; "
        "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=NOWIN,
        )
        out = (r.stdout or "").strip()
        return os.path.normpath(out) if out else ""
    except Exception:
        return ""


def browse_folder(title: str, initial: str) -> dict[str, Any]:
    """{"path": chosen or ""}; {"path": "", "no_dialog": True} when no dialog can be shown, so the page asks the user to
    type the path. Linux tries zenity (GNOME and most others), kdialog (KDE), then tkinter."""
    if PC.IS_WIN:
        return {"path": _browse_folder_windows(title, initial)}
    if not PC.has_desktop():
        return {"path": "", "no_dialog": True}
    start = initial if initial and os.path.isdir(initial) else os.path.expanduser("~")
    for name, argv in (("zenity", ["--file-selection", "--directory", f"--title={title}", f"--filename={start.rstrip('/')}/"]),
                       ("kdialog", ["--getexistingdirectory", start, "--title", title])):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            r = subprocess.run([exe, *argv], capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            out = (r.stdout or "").strip()
            return {"path": os.path.normpath(out) if out else ""}
        if r.returncode == 1:                       # the user cancelled
            return {"path": ""}
    chosen = _browse_tk(title, initial)
    if chosen is None:
        return {"path": "", "no_dialog": True}
    return {"path": chosen}


def _saved_token(env: dict[str, str]) -> str:
    return (env.get("HF_TOKEN") or "").strip()


class BadRequest(Exception):
    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


def _text(body: dict[str, Any], key: str, default: str = "") -> str:
    value = body.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise BadRequest(key)
    return value


def _texts(body: dict[str, Any], key: str) -> list[str]:
    value = body.get(key)
    if value is None:
        return []
    if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
        raise BadRequest(key)
    return value


def _bootstrap_payload() -> dict[str, Any]:
    env_path = os.path.join(STUDIO_DIR, ".env")
    existing_env, env_warnings, env_existed = envfile.read_env_file(env_path)
    env_warnings = list(env_warnings)
    for key, default_key in (("COMFYUI_PORT", "comfyui_default"), ("STUDIO_PORT", "studio_default")):
        if existing_env.get(key) and actions.parse_port(existing_env[key], 0) is None:
            env_warnings.append(f"{key}={existing_env[key][:40]!r} is not a valid port; using {MANIFEST['ports'][default_key]}.")
            existing_env[key] = str(MANIFEST["ports"][default_key])
    comfy_port = actions.parse_port(existing_env.get("COMFYUI_PORT"), int(MANIFEST["ports"]["comfyui_default"]))

    # Run independent hardware/tool/venv/ComfyUI probes in parallel to cut startup time
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_gpu = pool.submit(P.probe_gpu_and_cuda, MANIFEST)
        f_tools = pool.submit(P.probe_tools)
        f_venvs = pool.submit(P.discover_venvs, existing_env)
        f_comfys = pool.submit(P.discover_comfyui, existing_env, port=comfy_port)
        sys_info = P.probe_ram_and_os()
        cpu = P.probe_cpu()
        gpu = f_gpu.result()
        tools = f_tools.result()
        venvs = f_venvs.result()
        comfys = f_comfys.result()

    requirements = P.evaluate_requirements(gpu, sys_info, cpu, tools)
    cleanup_values, cleanup_exists = CS.read_file(STUDIO_DIR)

    return {
        "versions": VERSIONS,
        "studio_dir": STUDIO_DIR,
        "env_path": env_path,
        "env_existed": env_existed,
        "env_warnings": env_warnings,
        "existing_env": envfile.mask_secrets(existing_env),
        "has_hf_token": bool(_saved_token(existing_env)),
        "cleanup": {"schema": CS.schema(), "values": cleanup_values, "exists": cleanup_exists},
        "system": sys_info,
        "cpu": cpu,
        "gpu": gpu,
        "tools": tools,
        "requirements": requirements,
        "discovered_venvs": venvs,
        "discovered_comfyui": comfys,
        "manifest": MANIFEST,
        "job": RUNNER.snapshot(),
    }


def _diagnostics_zip(page_cfg: Any) -> tuple[bytes, str]:
    """Bug report ZIP of the installer: probes, the wizard's choices, the job with its log, .env without secrets."""
    boot = _bootstrap_payload()
    boot.pop("existing_env", None)          # masked there only partly; env.txt below hides secrets completely
    boot.pop("manifest", None)              # the same for everyone; its version is in versions
    cfg = {k: v for k, v in (page_cfg if isinstance(page_cfg, dict) else {}).items()
           if not envfile.SECRET_KEYS.intersection({k.upper()}) and "token" not in k.lower()}
    parts = {
        "installer.json": {"versions": VERSIONS, "studio_dir": STUDIO_DIR, "probes": boot},
        "wizard_choices.json": cfg,
        "job.json": RUNNER.snapshot(),
        "installer_log.txt": DG.tail(os.path.join(INSTALLER_DIR, "installer.log")),
        "env.txt": DG.masked_env(os.path.join(STUDIO_DIR, ".env")),
    }
    return DG.build(parts, "installer"), DG.filename("reats-video-studio-installer-diagnostics", VERSIONS.get("installer_version", ""))


def _tail(path: str, lines: int = 12) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:]).strip()[-1500:]
    except OSError:
        return ""


def _launch_video_studio() -> dict[str, Any]:
    cfg = launch.settings(STUDIO_DIR)
    port, url = cfg["port"], cfg["url"]
    py = cfg["python"] or P._resolve_python_exe(os.path.join(STUDIO_DIR, "venv"))
    if py and os.path.isdir(py):
        py = P._resolve_python_exe(py)
    port_check = P.probe_port(port)
    if not port_check.get("free"):
        if port_check.get("service") == "video_studio":
            return {"ok": True, "already_running": True, "url": url}
        return {"ok": False, "error": "port_busy", "port": port}
    problem = launch.python_problem(py)
    if problem:
        return {"ok": False, "error": problem, "detail": py}
    log_path = os.path.join(actions.RUNTIME_DIR, "studio_launch.log")
    os.makedirs(actions.RUNTIME_DIR, exist_ok=True)
    env = {**launch.child_env(port), "PYTHONIOENCODING": "utf-8:replace", "PYTHONUNBUFFERED": "1"}
    try:
        with open(log_path, "wb") as log:
            proc = subprocess.Popen(
                [py, os.path.join(STUDIO_DIR, "server.py")], cwd=STUDIO_DIR, env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                **PC.detach_kwargs(),
            )
    except OSError as e:
        return {"ok": False, "error": "python_broken", "detail": f"{py}\n{e}"}
    # a studio that cannot start (missing package, broken .env) dies early; a cold start may take a while
    state = launch.wait_until_up(proc, port, 30)
    if state == "exited":
        return {"ok": False, "error": "studio_crashed", "exit": proc.returncode, "detail": _tail(log_path), "log": log_path}
    return {"ok": True, "already_running": False, "starting": state == "starting", "url": url}


class InstallerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _send_json(self, code: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 2 * 1024 * 1024:
            self.close_connection = True        # the body stays unread: do not parse it as the next request
            return {}
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _check_host(self) -> bool:
        """Reject DNS-rebinding: a foreign web page may reach 127.0.0.1, but only under its own host name."""
        port = self.server.server_address[1]
        if (self.headers.get("Host") or "").strip().lower() in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self.close_connection = True
        self._send_json(403, {"ok": False, "error": "forbidden_host"})
        return False

    def _check_token(self, query: dict[str, list[str]]) -> bool:
        hdr = self.headers.get("X-Installer-Token", "")
        qtok = (query.get("token") or [""])[0]
        return secrets.compare_digest(hdr, SESSION_TOKEN) or secrets.compare_digest(qtok, SESSION_TOKEN)

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "index.html"
        rel_path = rel_path.lstrip("/")
        # Allow serving video_studio/static/logo.svg directly so the installer shares the exact studio logo
        if rel_path == "logo.svg":
            cand = os.path.join(STUDIO_DIR, "static", "logo.svg")
        else:
            cand = os.path.realpath(os.path.join(STATIC_DIR, rel_path))
            base = os.path.realpath(STATIC_DIR)
            if not (cand == base or cand.startswith(base + os.sep)):
                self._send_json(403, {"error": "forbidden"})
                return
        if not os.path.isfile(cand):
            self._send_json(404, {"error": "not_found"})
            return
        ctype = mimetypes.guess_type(cand)[0] or "application/octet-stream"
        if cand.endswith(".svg"):
            ctype = "image/svg+xml"
        elif cand.endswith(".js"):
            ctype = "application/javascript; charset=utf-8"
        elif cand.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        elif cand.endswith(".html"):
            ctype = "text/html; charset=utf-8"
        elif cand.endswith(".json"):
            ctype = "application/json; charset=utf-8"

        with open(cand, "rb") as f:
            data = f.read()
        # Inject session token cleanly into index.html (placeholder distinct from JS property name)
        if os.path.samefile(cand, os.path.join(STATIC_DIR, "index.html")):
            data = data.replace(b"{{SESSION_TOKEN}}", SESSION_TOKEN.encode("utf-8"))
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._check_host():
            return

        try:
            if path == "/api/bootstrap":
                self._send_json(200, _bootstrap_payload())
                return
            if path == "/api/probe/system":
                sys_info = P.probe_ram_and_os()
                cpu = P.probe_cpu()
                gpu = P.probe_gpu_and_cuda(MANIFEST)
                tools = P.probe_tools()
                self._send_json(200, {
                    "system": sys_info,
                    "cpu": cpu,
                    "gpu": gpu,
                    "tools": tools,
                    "requirements": P.evaluate_requirements(gpu, sys_info, cpu, tools),
                })
                return
            if path == "/api/install/state":
                self._send_json(200, RUNNER.snapshot())
                return
            if path == "/api/install/profile":
                saved = profile.load_saved_profile(LAST_PROFILE_PATH)
                if not saved:
                    self._send_json(404, {"ok": False, "error": "no_profile"})
                    return
                self._send_json(200, {"ok": True, "profile": saved, "token": profile.encode_profile(saved)})
                return
            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = RUNNER.subscribe()
                client = (urllib.parse.parse_qs(parsed.query).get("client") or [""])[0][:64]
                LIFE.connect(client)
                try:
                    init = f"event: state\ndata: {json.dumps(RUNNER.snapshot(), ensure_ascii=False)}\n\n"
                    self.wfile.write(init.encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except OSError:
                    pass
                finally:
                    RUNNER.unsubscribe(q)
                    LIFE.disconnect(client)
                return

            if path in ("", "/", "/index.html"):
                LIFE.page_loaded()
            self._serve_static(path)
        except Exception as e:
            RUNNER.log(f"GET {path} error: {e}")
            self._send_json(500, {"ok": False, **actions.classify_error(e)})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        body = self._read_json()
        if not self._check_host():
            return
        if not self._check_token(query):
            self._send_json(403, {"ok": False, "error": "invalid_session_token"})
            return

        try:
            if path == "/api/probe/python":
                self._send_json(200, P.probe_python(_text(body, "path"), MANIFEST))
                return
            if path == "/api/probe/comfyui":
                port = actions.parse_port(body.get("port"), 8189) or 8189
                self._send_json(200, P.probe_comfyui(str(body.get("path") or ""), port, MANIFEST))
                return
            if path == "/api/probe/path":
                self._send_json(200, P.probe_path(_text(body, "path"), warn_non_ascii=bool(body.get("warn_non_ascii"))))
                return
            if path == "/api/probe/port":
                self._send_json(200, P.probe_port(body.get("port", 8189)))
                return
            if path == "/api/probe/models":
                res = M.scan_models(
                    _texts(body, "search_paths"),
                    _text(body, "comfy_dir"),
                    _text(body, "hf_home"),
                    MANIFEST,
                )
                self._send_json(200, res)
                return
            if path == "/api/probe/hf_token":
                self._send_json(200, P.test_hf_token(_text(body, "token")))
                return
            if path == "/api/browse_folder":
                self._send_json(200, browse_folder(_text(body, "title", "Select Folder"), _text(body, "initial")))
                return
            if path == "/api/cuda/download":
                self._send_json(200, RUNNER.start_cuda_download(MANIFEST))
                return
            if path == "/api/cuda/launch":
                self._send_json(200, RUNNER.launch_cuda_installer())
                return
            if path == "/api/diagnostics":
                data, name = _diagnostics_zip(body.get("cfg"))
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass
                return
            if path == "/api/install/validate":
                existing, _, _ = envfile.read_env_file(os.path.join(STUDIO_DIR, ".env"))
                res = actions.validate_install_request(body, MANIFEST, has_saved_hf_token=bool(_saved_token(existing)))
                self._send_json(200, res)
                return
            if path == "/api/install/start":
                existing, _, _ = envfile.read_env_file(os.path.join(STUDIO_DIR, ".env"))
                has_saved = bool(_saved_token(existing))
                if not body.get("hf_token") and not body.get("clear_hf_token") and has_saved:
                    body["hf_token"] = _saved_token(existing)
                val = actions.validate_install_request(body, MANIFEST, has_saved_hf_token=has_saved)
                if not val["ok"]:
                    self._send_json(400, {"ok": False, "validation": val})
                    return
                profile.save_profile(LAST_PROFILE_PATH, body)
                self._send_json(200, RUNNER.start_pipeline(body, MANIFEST))
                return
            if path == "/api/install/cancel":
                self._send_json(200, {"ok": RUNNER.cancel()})
                return
            if path == "/api/bye":          # beacon of a page that is being closed
                LIFE.goodbye((query.get("client") or [""])[0][:64])
                self._send_json(200, {"ok": True})
                return
            if path == "/api/studio/launch":
                self._send_json(200, _launch_video_studio())
                return

            self._send_json(404, {"ok": False, "error": "unknown_endpoint"})
        except BadRequest as e:
            self._send_json(400, {"ok": False, "error": "bad_request", "field": e.field})
        except Exception as e:
            RUNNER.log(f"POST {path} error: {e}")
            self._send_json(500, {"ok": False, **actions.classify_error(e)})


class InstallerHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = PC.reuse_address()
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):      # a closing page drops its connections: not an error
            super().handle_error(request, client_address)


def _stop_with_page(srv: ThreadingHTTPServer) -> None:
    """Stop the server (and so install.bat) once its page is gone; closing it on purpose also ends a running job."""
    while True:
        time.sleep(0.5)
        why = LIFE.verdict()
        if not why:
            continue
        if RUNNER.snapshot().get("status") == "running":
            print("\nBrowser window closed - cancelling the running installation...", flush=True)
            RUNNER.cancel()
            deadline = time.monotonic() + 20
            while RUNNER.snapshot().get("status") == "running" and time.monotonic() < deadline:
                time.sleep(0.3)
        print("\nBrowser window closed - installer stops.", flush=True)
        srv.shutdown()
        return


def _print_sse_log(msg: Any) -> None:
    """Print log lines from a JobRunner SSE event string."""
    if not isinstance(msg, str) or not msg.startswith("event: log\n"):
        return
    for part in msg.splitlines():
        if part.startswith("data: "):
            try:
                obj = json.loads(part[6:])
                if obj.get("line"):
                    print(obj["line"], flush=True)
            except Exception:
                pass


def _run_headless_profile(spec: str) -> int:
    """Run the installer pipeline non-interactively from a saved/encoded profile."""
    try:
        raw_cfg = profile.decode_profile(spec)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    cfg = profile.prepare_headless_cfg(raw_cfg, os.path.join(STUDIO_DIR, ".env"))
    val = actions.validate_install_request(cfg, MANIFEST, has_saved_hf_token=bool(cfg.get("hf_token")))
    for w in val.get("warnings") or []:
        print(f"[WARN] {w.get('key')}: {w.get('params') or {}}", flush=True)
    if not val.get("ok"):
        for err in val.get("errors") or []:
            print(f"[ERROR] {err.get('key')}: {err.get('params') or {}}", file=sys.stderr)
        return 1

    q = RUNNER.subscribe()
    try:
        res = RUNNER.start_pipeline(cfg, MANIFEST)
        if not res.get("ok"):
            print(f"ERROR: Failed to start pipeline: {res.get('error')}", file=sys.stderr)
            return 1
        while True:
            try:
                _print_sse_log(q.get(timeout=0.3))
            except queue.Empty:
                pass
            snap = RUNNER.snapshot()
            if snap.get("status") in ("done", "error", "cancelled"):
                while not q.empty():
                    _print_sse_log(q.get_nowait())
                if snap.get("status") == "done":
                    profile.save_profile(LAST_PROFILE_PATH, cfg)
                    return 0
                err_info = snap.get("error_info") or {}
                print(f"ERROR: Installation ended with status={snap.get('status')} ({err_info.get('error_code', '')})", file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        RUNNER.cancel()
        RUNNER.kill_active()
        print("\nHeadless installation cancelled.", file=sys.stderr)
        return 130
    finally:
        RUNNER.unsubscribe(q)


def main() -> None:
    ap = argparse.ArgumentParser(description="Reat's Video Studio Visual Browser Installer")
    ap.add_argument("--port", type=int, default=int(MANIFEST["ports"]["installer_default"]))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--apply-profile", default="", help="Run non-interactively from a vs1:... token, JSON string, or profile file path")
    args = ap.parse_args()

    if args.apply_profile:
        sys.exit(_run_headless_profile(args.apply_profile))

    port = args.port
    if not P.probe_port(port).get("free"):
        port = P.find_free_port(port + 1, port + 60)
    if not port:
        print("ERROR: No free local port found for installer.", file=sys.stderr)
        sys.exit(1)

    srv = InstallerHTTPServer(("127.0.0.1", port), InstallerHandler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Reat's Video Studio Installer v{VERSIONS['installer_version']} (Studio v{VERSIONS['studio_version']})", flush=True)
    print(f"Local URL: {url}", flush=True)
    print("Closing the browser page (or Ctrl+C) stops the installer.", flush=True)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    threading.Thread(target=_stop_with_page, args=(srv,), daemon=True).start()
    PC.exit_on_term_signals()           # Linux: kill or a closed terminal ends like Ctrl+C
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nInstaller stopped.")
    finally:
        RUNNER.kill_active()            # uv, pip and git run in their own process group and would keep going
        srv.server_close()


if __name__ == "__main__":
    main()
