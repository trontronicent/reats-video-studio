"""Stateful installation, repair, CUDA download, and configuration actions for Reat's Video Studio Installer."""
from __future__ import annotations

import collections
import errno
import glob
import hashlib
import json
import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable

import modelpaths
import platform_compat as PC
from installer import cleanup_settings as CS, envfile, models as M, probes as P

NOWIN = PC.NOWIN
INSTALLER_DIR = P.INSTALLER_DIR
STUDIO_DIR = P.STUDIO_DIR
KLEIN_CONVERTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "klein_convert.py")
RUNTIME_DIR = os.path.join(STUDIO_DIR, ".installer_runtime")
DOWNLOADS_DIR = os.path.join(RUNTIME_DIR, "downloads")
LOG_FILE = os.path.join(INSTALLER_DIR, "installer.log")

MODES = ("fresh", "config_only", "repair_venv", "manage_models")
GEMMA_ID = "gemma3_text_encoder"
DEFAULT_WHEEL_URL = "https://download.pytorch.org/whl/cu128"


class CancelledError(Exception):
    pass


class InstallerError(Exception):
    """Structured error carrying i18n keys and actionable hint for the UI."""
    def __init__(self, code: str, title_key: str, msg_key: str, hint_key: str = "", params: dict[str, Any] | None = None, detail: str = ""):
        self.code = code
        self.title_key = title_key
        self.msg_key = msg_key
        self.hint_key = hint_key
        self.params = params or {}
        self.detail = detail
        super().__init__(detail or code)


_ERR_KEYS = {"hf_auth_required": "hf_auth", "network_error": "network", "git_missing": "git", "unexpected": "generic"}


def make_error(code: str, params: dict[str, Any] | None = None, detail: str = "") -> InstallerError:
    base = _ERR_KEYS.get(code, code)
    return InstallerError(code, f"err.{base}_title", f"err.{base}_msg", f"err.{base}_hint", params, detail)


_AUTH_RE = re.compile(r"\b40[13]\b[^\n]{0,60}(unauthorized|forbidden|client error)|http error 40[13]|\bunauthorized\b|gated repo")
_DISK = ("no space left", "enospc", "disk full", "not enough space", "winerror 112", "os error 112")
_LOCKED = ("winerror 32", "winerror 5]", "os error 32", "os error 5)", "access is denied", "zugriff verweigert", "being used by another process")
_NETWORK = (
    "timed out", "getaddrinfo", "connection reset", "connection refused", "actively refused", "winerror 10054", "winerror 10060",
    "winerror 11001", "failed to fetch", "error sending request", "tcp connect error", "failed to establish a new connection",
    "newconnectionerror", "could not connect", "unable to access", "could not resolve host", "network is unreachable",
    "name resolution",
)


def _match_text(low: str) -> str:
    """Error code recognisable from a message or command output, or ""."""
    if any(k in low for k in _DISK):
        return "disk_full"
    if _AUTH_RE.search(low):
        return "hf_auth_required"
    if any(k in low for k in _LOCKED):
        return "file_locked"
    if any(k in low for k in _NETWORK):
        return "network_error"
    return ""


def classify_error(err: BaseException | str) -> dict[str, Any]:
    """Convert any exception or error string into a structured, user-friendly payload."""
    if isinstance(err, CancelledError):
        return {"error_code": "cancelled", "title_key": "err.cancelled_title", "msg_key": "err.cancelled_msg",
                "hint_key": "", "params": {}, "detail": str(err)[:400]}
    if not isinstance(err, InstallerError):
        raw = str(err or "").strip()
        low = raw.lower()
        if isinstance(err, urllib.error.HTTPError) and err.code in (401, 403):
            code = "hf_auth_required"
        elif isinstance(err, PermissionError):
            code = "file_locked"
        elif isinstance(err, OSError) and err.errno == errno.ENOSPC:
            code = "disk_full"
        else:
            code = _match_text(low)
            if not code and isinstance(err, (urllib.error.URLError, TimeoutError, ConnectionError)):
                code = "network_error"
            if not code and "git is required" in low:
                code = "git_missing"
        err = make_error(code or "unexpected", detail=raw)
    return {"error_code": err.code, "title_key": err.title_key, "msg_key": err.msg_key, "hint_key": err.hint_key,
            "params": err.params, "detail": err.detail[-1500:]}


# ---------------------------------------------------------------- input helpers
def parse_port(value: Any, default: int) -> int | None:
    """None means: the user entered something that is not a usable port."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return None
    try:
        p = int(str(value).strip())
    except ValueError:
        return None
    return p if 1024 <= p <= 65535 else None


def is_full_path(path: str) -> bool:
    return PC.is_full_path(path)


def _non_empty_dir(path: str) -> bool:
    try:
        if not os.path.isdir(path):
            return False
        with os.scandir(path) as it:
            return any(it)
    except OSError:
        return True


def _is_comfy(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "main.py")) and os.path.isdir(os.path.join(path, "comfy"))


def _is_under(child: str, parent: str) -> bool:
    c, p = os.path.normcase(os.path.realpath(child)), os.path.normcase(os.path.realpath(parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _runs(python_exe: str) -> bool:
    return os.path.isfile(python_exe) and P._run([python_exe, "-I", "-c", "pass"], timeout=30)[0] == 0


def _wrong_python(python_exe: str, manifest: dict[str, Any]) -> str:
    """Version of python_exe if the studio cannot use it, else ""."""
    rc, out, _ = P._run([python_exe, "-I", "-c", "import sys; print('@@ver %d.%d' % sys.version_info[:2])"], timeout=30)
    found = next((ln[6:].strip() for ln in out.splitlines() if ln.startswith("@@ver ")), "")
    if rc != 0 or not found:
        return ""
    ver = tuple(int(x) for x in found.split("."))
    ok = tuple(manifest.get("min_python") or [3, 10]) <= ver <= tuple(manifest.get("max_python") or [3, 12])
    return "" if ok else found


def default_venv_dir() -> str:
    return os.path.join(STUDIO_DIR, "venv")


def recreate_target(cfg: dict[str, Any]) -> tuple[str, str]:
    """(venv folder that "recreate" may delete, "") or ("", validation key). Only real venvs are ever deleted."""
    if cfg.get("venv_action") == "existing":
        raw = str(cfg.get("python_path") or "").strip().strip('"').strip("'")
        root = P.venv_root(P._resolve_python_exe(raw) or raw)
        if not root and os.path.isfile(os.path.join(raw, "pyvenv.cfg")):
            root = os.path.abspath(raw)
        if not root:
            return "", "val.recreate_not_venv"
    else:
        root = os.path.abspath(str(cfg.get("venv_dir") or default_venv_dir()).strip())
        if os.path.exists(root) and not os.path.isfile(os.path.join(root, "pyvenv.cfg")) and (os.path.isfile(root) or _non_empty_dir(root)):
            return "", "val.recreate_not_venv"
    if _is_under(sys.executable, root) or _is_under(sys.prefix, root) or _is_under(STUDIO_DIR, root):
        return "", "val.recreate_in_use"
    return root, ""


def validate_install_request(cfg: dict[str, Any], manifest: dict[str, Any], has_saved_hf_token: bool = False) -> dict[str, Any]:
    """Pre-flight validation before writing to disk or starting large downloads."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def err(key: str, **params: Any) -> None:
        errors.append({"key": key, "params": params})

    def warn(key: str, **params: Any) -> None:
        warnings.append({"key": key, "params": params})

    def result() -> dict[str, Any]:
        return {"ok": not errors, "errors": errors, "warnings": warnings}

    # 0. Shape of the request
    mode = cfg.get("mode", "fresh")
    if mode not in MODES:
        err("val.bad_request", field="mode")
    for k in ("venv_dir", "python_path", "comfy_dir", "output_dir", "hf_token", "hf_home", "flux_python", "ffmpeg_path",
              "ffprobe_path", "comfy_extra_args", "cuda_wheel", "lang"):
        if cfg.get(k) is not None and not isinstance(cfg.get(k), str):
            err("val.bad_request", field=k)
    for k in ("download_models", "model_search_paths", "install_custom_nodes"):
        v = cfg.get(k)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            err("val.bad_request", field=k)
    if cfg.get("venv_action", "create") not in ("create", "existing"):
        err("val.bad_request", field="venv_action")
    if cfg.get("comfy_action", "existing") not in ("existing", "install", "manual"):
        err("val.bad_request", field="comfy_action")
    if cfg.get("cleanup") is not None and CS.errors(cfg.get("cleanup"), floor_default=True):
        err("val.bad_request", field="cleanup")
    if errors:
        return result()

    def s(k: str) -> str:
        return (cfg.get(k) or "").strip().strip('"').strip("'")

    # 1. Ports
    studio_port = parse_port(cfg.get("studio_port"), int(manifest["ports"]["studio_default"]))
    comfy_port = parse_port(cfg.get("comfy_port"), int(manifest["ports"]["comfyui_default"]))
    if studio_port is None:
        err("val.port_invalid", port=str(cfg.get("studio_port"))[:40])
    if comfy_port is None:
        err("val.port_invalid", port=str(cfg.get("comfy_port"))[:40])
    if studio_port is not None and studio_port == comfy_port:
        err("val.same_port", port=studio_port)
    elif studio_port is not None:
        pt = P.probe_port(studio_port)
        if not pt.get("free") and pt.get("service") != "video_studio":     # a running studio is simply updated
            err("val.studio_port_busy", port=studio_port, service="ComfyUI" if pt.get("service") == "comfyui" else "")

    # 2. Output directory writeability & space
    out_dir = s("output_dir")
    if out_dir:
        if not is_full_path(out_dir):
            err("val.path_invalid", path=out_dir)
            err("val.out_not_writable", path=out_dir)
        else:
            op = P.probe_path(out_dir)
            if not op.get("writable"):
                err("val.out_not_writable", path=out_dir)
            elif op.get("free_gb", 0) < 10.0:
                warn("val.out_low_space", free=op["free_gb"], drive=op.get("drive", ""))

    # 3. Python / venv
    venv_action = cfg.get("venv_action", "create")
    py_path = s("python_path")
    if mode == "repair_venv" and cfg.get("recreate_venv"):
        root, key = recreate_target(cfg)
        if key:
            err(key, path=py_path if venv_action == "existing" else s("venv_dir"))
        else:
            warn("val.venv_recreate", path=root)
    elif mode in ("fresh", "repair_venv"):
        if venv_action == "create":
            raw = s("venv_dir") or default_venv_dir()
            if not is_full_path(raw):
                err("val.path_invalid", path=raw)
            else:
                vp = P.probe_path(raw, warn_non_ascii=True)
                if os.path.isfile(raw) or not vp.get("writable"):
                    err("val.venv_not_writable", path=vp.get("path", raw))
                elif _non_empty_dir(raw):
                    if not os.path.isfile(os.path.join(raw, "pyvenv.cfg")):
                        err("val.venv_dir_not_empty", path=vp["path"])
                    elif not _runs(PC.venv_python(raw)):
                        err("val.venv_broken", path=vp["path"])
                    elif (wrong := _wrong_python(PC.venv_python(raw), manifest)):
                        err("val.venv_wrong_python", path=vp["path"], ver=wrong)
                    else:
                        warn("val.venv_reuse", path=vp["path"])
                if "non_ascii_path" in (vp.get("warnings") or []):
                    warn("val.non_ascii_path", path=vp.get("path", ""))
                if "path_too_long" in (vp.get("warnings") or []):
                    warn("val.path_too_long", path=vp.get("path", ""))
        else:
            if not py_path or not P._resolve_python_exe(py_path):
                err("val.python_missing", path=py_path)
            else:
                probe = P.probe_python(py_path, manifest, deep=False)   # step 2 and the health check import everything
                if not probe.get("ok"):
                    err("val.python_incompatible", path=py_path, ver=probe.get("version") or str(probe.get("error", "?")).strip()[-160:])
                else:
                    readonly = bool(cfg.get("venv_readonly")) and mode != "repair_venv"
                    if not readonly:
                        warn("val.existing_venv_modify", path=probe["path"])
                    elif probe.get("missing_core"):
                        warn("val.readonly_missing_core", pkgs=", ".join(probe["missing_core"]))
                    if probe.get("conflicts"):
                        warn("val.existing_venv_conflicts", count=len(probe["conflicts"]))

    readonly = venv_action == "existing" and bool(cfg.get("venv_readonly")) and mode != "repair_venv"
    dl_ids = (cfg.get("download_models") or []) if mode in ("fresh", "manage_models") else []
    node_ids = (cfg.get("install_custom_nodes") or []) if mode in ("fresh", "manage_models") else []
    m_map = {m["id"]: m for m in manifest.get("models", [])}
    comfy_action = cfg.get("comfy_action", "existing")
    if mode in ("config_only", "manage_models") and venv_action == "existing" and py_path:
        needs_py = mode == "manage_models" and (any(m_map.get(i, {}).get("storage") == "hf_cache" for i in dl_ids)
                                               or comfy_action == "install" or node_ids)
        exe = P._resolve_python_exe(py_path)
        if not exe or not _runs(exe):
            (err if needs_py else warn)("val.python_missing", path=py_path)
    if readonly and (node_ids or (comfy_action == "install" and mode in ("fresh", "manage_models"))):
        warn("val.readonly_skips_reqs")

    # 4. ComfyUI
    comfy_raw = s("comfy_dir")
    comfy_dir = P.resolve_comfy_dir(comfy_raw)
    if mode in ("fresh", "manage_models", "config_only"):
        if not comfy_raw:
            err("val.comfy_not_found", path="(leer)")
        elif not is_full_path(comfy_raw):
            err("val.path_invalid", path=comfy_raw)
            err("val.comfy_not_found", path=comfy_raw)
        else:
            clone_needed = comfy_action == "install" and not _is_comfy(comfy_dir)
            if clone_needed:
                cp = P.probe_path(comfy_dir, warn_non_ascii=True)
                if os.path.isfile(comfy_dir) or not cp.get("writable"):
                    err("val.comfy_not_writable", path=comfy_raw)
                elif _non_empty_dir(comfy_dir):
                    err("val.comfy_dir_not_empty", path=comfy_dir)
                if "non_ascii_path" in (cp.get("warnings") or []):
                    warn("val.non_ascii_path", path=cp.get("path", ""))
                if mode in ("fresh", "manage_models") and not P._find_bin("git"):
                    err("val.git_required_comfy")
            else:
                probe = P.probe_comfyui(comfy_dir, port=comfy_port or 8189, manifest=manifest)
                if not probe.get("exists") or probe.get("error"):
                    err("val.comfy_not_found", path=comfy_raw)
                else:
                    if probe.get("missing_native_nodes"):
                        err("val.comfy_missing_nodes", nodes=", ".join(probe["missing_native_nodes"][:5]))
                    if probe.get("missing_image_nodes"):
                        warn("val.comfy_image_nodes", nodes=", ".join(probe["missing_image_nodes"][:5]),
                             ver=probe.get("image_known_good_version") or "?")
                    pt = probe.get("port") or {}
                    if comfy_port and not pt.get("free") and pt.get("service") != "comfyui":
                        err("val.comfy_port_busy", port=comfy_port)
        cn = {n["id"]: n for n in manifest.get("comfyui", {}).get("custom_nodes", [])}
        for i in node_ids:
            target = os.path.join(comfy_dir, "custom_nodes", cn[i]["dir_name"]) if i in cn else ""
            if target and os.path.isfile(target):
                err("val.node_target_is_file", path=target)
        if node_ids and not P._find_bin("git"):
            if any(i in cn and not _non_empty_dir(os.path.join(comfy_dir, "custom_nodes", cn[i]["dir_name"])) for i in node_ids):
                err("val.git_required_nodes")

    # 5. Model search paths
    search = [p for p in (cfg.get("model_search_paths") or []) if p.strip()]
    for p in search:
        if not os.path.isdir(p):
            warn("val.search_path_missing", path=p)

    # 6. Selected model downloads: disk space & gated HF token check
    if dl_ids:
        need_gb, gated = 0.0, []
        for mid in dl_ids:
            spec = m_map.get(mid)
            if not spec:
                err("val.bad_request", field=f"download_models: {mid}"[:60])
                continue
            if not has_download(spec):
                warn("val.model_local_only", name=spec.get("name", mid))
                continue
            need_gb += float(spec.get("size_gb") or 0.0)
            if spec.get("gated"):
                gated.append(spec["name"])
        if gated and not s("hf_token") and not has_saved_hf_token:
            err("val.gated_needs_token", models=", ".join(gated))
        target = os.path.join(comfy_dir, "models") if comfy_dir else STUDIO_DIR
        if is_full_path(target):
            mp = P.probe_path(target)
            if mp.get("valid") and mp.get("free_gb", 0.0) < need_gb + 3.0:
                err("val.models_disk_full", need=round(need_gb + 3.0, 1), free=mp.get("free_gb", 0.0), drive=mp.get("drive", ""))

    if mode in ("fresh", "manage_models") and GEMMA_ID not in dl_ids and not modelpaths.gemma_encoders(comfy_dir, search):
        warn("val.no_gemma")

    return result()


DIRECT_TMP = ".download_tmp"
DIRECT_HOSTS = ("github.com",)


def _direct_url_ok(url: str) -> bool:
    """Direct downloads only from the publishers' GitHub releases named in the manifest (https, no other host)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.netloc.lower() in DIRECT_HOSTS and "/releases/download/" in parts.path


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_members(archive: str, members: list[str], folder: str, min_bytes: int) -> list[str]:
    """Copies the named files (matched by file name, wherever they sit in the ZIP) into folder."""
    os.makedirs(folder, exist_ok=True)
    out = []
    with zipfile.ZipFile(archive) as z:
        by_name = {os.path.basename(i.filename).lower(): i for i in z.infolist() if not i.is_dir()}
        for member in members:
            info = by_name.get(member.lower())
            if info is None:
                raise make_error("download_invalid", {"name": member}, f"{archive}\n{member} is missing in the archive")
            dest = os.path.join(folder, member)
            with z.open(info) as src, open(dest + ".part", "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            problem = M.model_file_problem(dest + ".part", min_bytes, member)
            if problem:
                os.remove(dest + ".part")
                raise make_error("download_invalid", {"name": member}, f"{archive}\n{member}: {problem}")
            os.replace(dest + ".part", dest)
            out.append(dest)
    return out


def has_download(spec: dict[str, Any]) -> bool:
    return bool(spec.get("hf_repo") or spec.get("download"))


class _Incomplete(Exception):
    pass


class _NoAuthLeak(urllib.request.HTTPRedirectHandler):
    """The HuggingFace token belongs to huggingface.co only, not to the CDN it redirects to."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(new.full_url).netloc.lower() != urllib.parse.urlsplit(req.full_url).netloc.lower():
            new.remove_header("Authorization")
        return new


def _force_rmtree(path: str) -> None:
    def _writable(fn, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            fn(p)
        except OSError:
            pass
    if os.path.isdir(path):
        shutil.rmtree(path, onerror=_writable)


def _process_iter() -> list[Any] | None:
    """Running processes as objects with .info {pid, exe, cmdline}, or None when this system cannot tell. The installer
    has no psutil, so Linux is read from /proc; Windows needs nothing, there the rename of a venv in use fails."""
    if PC.IS_WIN or not os.path.isdir("/proc"):
        return None
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            exe = os.readlink(f"/proc/{d}/exe")
        except OSError:
            exe = ""
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                cmd = [c.decode("utf-8", "replace") for c in f.read().split(b"\0") if c]
        except OSError:
            cmd = []
        out.append(type("Proc", (), {"info": {"pid": int(d), "exe": exe, "cmdline": cmd}})())
    return out


def venv_users(root: str) -> list[int]:
    """Pids of processes running from the venv in root. On Linux the venv python is a link to the system one, so the
    process shows the system exe; the command line still names the venv. [] when nothing runs or nobody can tell."""
    procs = _process_iter()
    if not procs:
        return []
    base = os.path.normcase(os.path.abspath(root)) + os.sep
    me = os.getpid()
    hits = []
    for p in procs:
        info = getattr(p, "info", None) or {}
        cands = [info.get("exe") or ""] + list((info.get("cmdline") or [])[:1])
        if info.get("pid") != me and any(c and os.path.normcase(os.path.abspath(c)).startswith(base) for c in cands):
            hits.append(info["pid"])
    return hits


def _kill_tree(proc: subprocess.Popen) -> None:
    """uv and git start child processes; terminating only the parent leaves them running and holding the output pipe."""
    PC.kill_tree(proc)


class JobRunner:
    """Thread-safe background job runner with SSE event broadcasting and reload resilience."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.state: dict[str, Any] = self._new_state("idle", "", [])
        self.logs: collections.deque[str] = collections.deque(maxlen=1500)
        self.subscribers: list[queue.Queue[str]] = []
        self._cancel = threading.Event()
        self._active_proc: subprocess.Popen[str] | None = None
        self._tail: collections.deque[str] = collections.deque(maxlen=30)
        self._thread: threading.Thread | None = None
        self.cuda_download_path: str = ""
        self.wheel_url = DEFAULT_WHEEL_URL

    @staticmethod
    def _new_state(status: str, mode: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        return {"status": status, "mode": mode, "started_at": time.time() if status == "running" else 0.0, "finished_at": 0.0,
                "steps": steps, "milestones": [], "current_step": "", "error": "", "error_info": None, "result": {}}

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=1000)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def _emit(self, event: str, payload: Any) -> None:
        msg = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self.lock:
            for q in self.subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    # drop the oldest message instead of the subscriber, else a burst of pip output freezes the page
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except (queue.Empty, queue.Full):
                        pass

    def log(self, text: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {text}"
        with self.lock:
            self.logs.append(line)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        self._emit("log", {"line": line})

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                **self.state,
                "steps": [dict(s) for s in self.state["steps"]],
                "milestones": list(self.state.get("milestones") or []),
                "logs": list(self.logs)[-300:],
                "cuda_download_path": self.cuda_download_path,
            }

    def milestone(self, status: str, key: str, *, params: dict[str, Any] | None = None, detail: str = "", log_text: str = "") -> None:
        """Record a structured user-facing completion/status milestone and mirror it into the log."""
        entry = {"ts": time.strftime("%H:%M:%S"), "status": status,  # done | skip | warn | error | info
                 "key": key, "params": params or {}, "detail": detail}
        with self.lock:
            self.state.setdefault("milestones", []).append(entry)
        if log_text:
            self.log(log_text)
        self._emit("state", self.snapshot())

    def _set_step(self, step_id: str, **updates: Any) -> None:
        with self.lock:
            for s in self.state["steps"]:
                if s["id"] == step_id:
                    s.update(updates)
                    break
            if updates.get("status") == "running":
                self.state["current_step"] = step_id
        self._emit("state", self.snapshot())

    def cancel(self) -> bool:
        self._cancel.set()
        with self.lock:
            proc = self._active_proc
        self.log("Cancellation requested by user.")
        if proc:
            _kill_tree(proc)
        return True

    def kill_active(self) -> None:
        """End the running command's process tree (the installer itself is ending)."""
        with self.lock:
            proc = self._active_proc
        if proc:
            _kill_tree(proc)

    def check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise CancelledError("Cancelled by user")

    def run_cmd(self, cmd: list[str], *, cwd: str | None = None, env: dict[str, str] | None = None) -> int:
        self.check_cancelled()
        self.log("$ " + " ".join("***" if c.startswith("hf_") else c for c in cmd))
        proc_env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
        proc_env["PYTHONIOENCODING"] = "utf-8:replace"
        # On a slow line uv's defaults (50 parallel downloads, 30 s without data) make large wheels such as the CUDA
        # libraries time out and start again from zero, over and over. Fewer streams and more patience; own values win.
        for k, v in (("UV_CONCURRENT_DOWNLOADS", "4"), ("UV_HTTP_TIMEOUT", "300"), ("PIP_DEFAULT_TIMEOUT", "120")):
            proc_env.setdefault(k, v)
        if env:
            proc_env.update(env)
        proc = subprocess.Popen(cmd, cwd=cwd, env=proc_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **PC.tree_kwargs())
        self._tail.clear()
        with self.lock:
            self._active_proc = proc
        try:
            self.check_cancelled()
            assert proc.stdout is not None
            lines: queue.Queue[str | None] = queue.Queue()

            def read(stream: Any) -> None:
                try:
                    for raw_line in stream:
                        lines.put(raw_line)
                except (OSError, ValueError):
                    pass
                lines.put(None)

            threading.Thread(target=read, args=(proc.stdout,), daemon=True).start()
            ended = 0.0
            while True:
                try:
                    raw = lines.get(timeout=0.2)
                except queue.Empty:
                    raw = ""
                if raw is None:
                    break
                line = raw.rstrip()
                if line:
                    self._tail.append(line)
                    self.log(line)
                self.check_cancelled()
                if proc.poll() is not None:
                    ended = ended or time.monotonic()
                    if time.monotonic() - ended > 5:    # someone else still holds the output open
                        break
            rc = proc.wait()
            self.check_cancelled()          # a killed process ends the loop silently: report "cancelled", not "failed"
            return rc
        finally:
            if self._cancel.is_set():
                _kill_tree(proc)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            with self.lock:
                if self._active_proc is proc:
                    self._active_proc = None

    def _command_error(self, code: str, what: str, rc: int) -> InstallerError:
        tail = "\n".join(self._tail)
        return make_error(_match_text(tail.lower()) or code, {"what": what, "path": what, "name": what, "exit": rc}, f"{what} (exit {rc})\n{tail}")

    def run_checked(self, cmd: list[str], code: str, what: str, **kw: Any) -> None:
        rc = self.run_cmd(cmd, **kw)
        if rc != 0:
            raise self._command_error(code, what, rc)

    def download_file_resumable(self, url: str, dest_path: str, *, headers: dict[str, str] | None = None,
                                on_progress: Callable[[int, int, float], None] | None = None,
                                retries: int = 4, min_bytes: int = 0) -> str:
        """Download url to dest_path using .part file + HTTP Range resume. dest_path only ever holds a complete file."""
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
        part_path = dest_path + ".part"
        opener = urllib.request.build_opener(_NoAuthLeak)
        name = os.path.basename(dest_path)

        def _drop() -> None:
            try:
                os.remove(part_path)
            except OSError:
                pass

        def _finish() -> str:
            problem = M.model_file_problem(part_path, min_bytes, name)
            if problem:
                _drop()
                raise make_error("download_invalid", {"name": name}, f"{url}\nthe received file is not usable: {problem}")
            os.replace(part_path, dest_path)
            return dest_path

        for attempt in range(1, retries + 1):
            self.check_cancelled()
            existing = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
            req_headers = {"User-Agent": "ReatsVideoStudioInstaller/1.0", **(headers or {})}
            if existing > 0:
                req_headers["Range"] = f"bytes={existing}-"
            req = urllib.request.Request(url, headers=req_headers, method="GET")
            try:
                with opener.open(req, timeout=30) as resp:
                    if resp.headers.get_content_type() == "text/html":
                        raise make_error("download_invalid", {"name": name}, f"{url}\nserver answered with a web page (login / captive portal / proxy?)")
                    raw_length = (resp.headers.get("Content-Length") or "0").strip()
                    if not raw_length.isdigit():
                        raise make_error("download_invalid", {"name": name}, f"{url}\nserver sent an unreadable Content-Length: {raw_length[:40]}")
                    length = int(raw_length)
                    if getattr(resp, "status", 200) == 206:
                        # appending is only safe when the server says exactly where its bytes belong
                        m = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", resp.headers.get("Content-Range") or "")
                        if not m or int(m.group(1)) != existing:
                            _drop()
                            raise _Incomplete("server resumed at the wrong position")
                        mode, done = "ab", existing
                        total = int(m.group(2)) + 1 if m.group(3) == "*" else int(m.group(3))
                    else:
                        mode, done, total = "wb", 0, length
                    t0, last_emit, received = time.monotonic(), 0.0, 0
                    with open(part_path, mode) as f:
                        while True:
                            self.check_cancelled()
                            chunk = resp.read(1024 * 256)
                            if not chunk:
                                break
                            f.write(chunk)
                            done += len(chunk)
                            received += len(chunk)
                            now = time.monotonic()
                            if on_progress and (now - last_emit >= 0.35 or (total and done >= total)):
                                on_progress(done, total, received / max(0.05, now - t0))
                                last_emit = now
                # http.client ends a cut-off body silently, so the size has to be checked here
                if total and done != total:
                    if done > total:
                        _drop()
                    raise _Incomplete(f"connection closed after {done} of {total} bytes")
                return _finish()
            except (CancelledError, InstallerError):
                if not self._cancel.is_set():
                    _drop()
                raise
            except Exception as e:
                if isinstance(e, urllib.error.HTTPError):
                    if e.code == 416 and existing:
                        m = re.search(r"/(\d+)", e.headers.get("Content-Range") or "")
                        if m and int(m.group(1)) == existing:
                            return _finish()        # everything was already there, only the rename was missing
                        _drop()
                    elif e.code in (401, 403):
                        raise make_error("hf_auth_required", {"code": e.code}, f"{url}\n{e}") from e
                    elif e.code == 404:
                        raise make_error("download_not_found", {"name": name}, f"{url}\n{e}") from e
                if isinstance(e, OSError) and e.errno == errno.ENOSPC:
                    raise
                self.log(f"Download attempt {attempt}/{retries} failed: {e}")
                if attempt >= retries:
                    if isinstance(e, _Incomplete):
                        raise make_error("download_incomplete", {"name": name}, f"{url}\n{e}") from e
                    raise
                self._cancel.wait(min(8, attempt * 2))
        raise make_error("download_incomplete", {"name": name}, url)

    # ------------------------------------------------------------------ job lifecycle
    def _begin(self, mode: str, steps: list[dict[str, Any]]) -> bool:
        """Claim the single job slot; check and claim must happen under one lock."""
        with self.lock:
            if self.state["status"] == "running":
                return False
            self._cancel.clear()
            self.state = self._new_state("running", mode, steps)
            return True

    def _finish_job(self, status: str, **updates: Any) -> None:
        with self.lock:
            self.state.update(status=status, finished_at=time.time(), **updates)

    def _fail(self, e: BaseException) -> dict[str, Any]:
        info = classify_error(e)
        self.log(f"ERROR [{info['error_code']}]: {e}")
        with self.lock:
            for s in self.state["steps"]:
                if s["id"] == self.state.get("current_step") and s["status"] == "running":
                    s["status"] = "error"
                    s["detail"] = str(e).strip().splitlines()[0][:240] if str(e).strip() else info["error_code"]
        self._finish_job("error", error=str(e)[:600], error_info=info)
        return info

    # ------------------------------------------------------------------ CUDA Download & Launch
    def start_cuda_download(self, manifest: dict[str, Any]) -> dict[str, Any]:
        if not PC.IS_WIN:                       # Linux: the driver comes from the distribution, PyTorch brings its CUDA
            return {"ok": False, "error": "windows_only"}
        url = (manifest.get("cuda_downloads") or {}).get("toolkit_direct_win11", "")
        if not url:
            return {"ok": False, "error": "no_cuda_url"}
        filename = os.path.basename(url.split("?")[0]) or "cuda_installer.exe"
        dest = os.path.join(DOWNLOADS_DIR, filename)
        if not self._begin("cuda_download", [{"id": "cuda_dl", "label": filename, "status": "running", "pct": 0, "detail": ""}]):
            return {"ok": False, "error": "job_already_running"}
        self.cuda_download_path = ""
        with self.lock:
            self.state["current_step"] = "cuda_dl"

        def _worker() -> None:
            self._emit("state", self.snapshot())
            try:
                self.log(f"Downloading CUDA installer from {url} ...")

                def _prog(done: int, total: int, speed: float) -> None:
                    mb = 1024 ** 2
                    self._set_step("cuda_dl", pct=int(done * 100 / total) if total else 0,
                                   detail=f"{done / mb:.1f} / {total / mb:.1f} MB ({speed / mb:.1f} MB/s)" if total else f"{done / mb:.1f} MB")

                path = self.download_file_resumable(url, dest, on_progress=_prog, min_bytes=1_000_000)
                self.cuda_download_path = path
                self._set_step("cuda_dl", status="done", pct=100, detail=path)
                self._finish_job("done", result={"cuda_installer_path": path})
                self.log(f"CUDA installer ready: {path}")
            except CancelledError:
                self._finish_job("cancelled")
            except Exception as e:
                self._fail(e)
            self._emit("state", self.snapshot())

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return {"ok": True}

    def launch_cuda_installer(self) -> dict[str, Any]:
        p = self.cuda_download_path
        if not PC.IS_WIN:
            return {"ok": False, "error": "windows_only"}
        if not p or not os.path.isfile(p):
            return {"ok": False, "error": "installer_not_downloaded"}
        try:
            os.startfile(p)  # Cleanly triggers Windows UAC prompt for the NVIDIA installer
            self.log(f"Launched NVIDIA CUDA installer: {p}")
            return {"ok": True, "path": p}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------------ Main Install / Maintenance Pipeline
    def start_pipeline(self, cfg: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
        mode = cfg.get("mode", "fresh")  # fresh | config_only | repair_venv | manage_models
        steps = self._plan_steps(cfg, mode)
        if not self._begin(mode, steps):
            return {"ok": False, "error": "job_already_running"}

        def _worker() -> None:
            self._emit("state", self.snapshot())
            self.log(f"=== Starting pipeline (mode={mode}) ===")
            try:
                res = self._execute_pipeline(cfg, manifest, mode)
                self._finish_job("done", result=res)
                self.milestone("done", "ms.pipeline_done", log_text="=== Installation completed ===")
            except CancelledError:
                self._finish_job("cancelled")
                self.milestone("skip", "ms.pipeline_cancelled", log_text="=== Installation cancelled by user ===")
            except Exception as e:
                info = self._fail(e)
                self.milestone("error", "ms.pipeline_error", detail=info["error_code"])
            self._emit("state", self.snapshot())

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return {"ok": True, "steps": steps}

    def _plan_steps(self, cfg: dict[str, Any], mode: str) -> list[dict[str, Any]]:
        ids = []
        if mode in ("fresh", "repair_venv"):
            ids += ["venv", "packages"]
        comfy_dir = _pipeline_comfy_dir(cfg)
        if _installs_comfy(cfg, mode) or (mode in ("fresh", "repair_venv") and _is_comfy(comfy_dir)):
            ids.append("comfyui")
        if _node_ids(cfg, mode, comfy_dir):
            ids.append("nodes")
        if mode in ("fresh", "manage_models"):
            if cfg.get("download_models"):
                ids.append("models")
        ids += ["config", "verify"]
        return [{"id": i, "label_key": f"step.{i}", "status": "pending", "pct": 0, "detail": ""} for i in ids]

    def _find_uv(self) -> str:
        return P._find_bin("uv")

    def _pip(self, uv: str, py_exe: str, args: list[str], what: str) -> None:
        cmd = [uv, "pip", "install", "--python", py_exe, *args] if uv else [py_exe, "-m", "pip", "install", *args]
        self.run_checked(cmd, "pip_failed", what)

    def _uninstall(self, uv: str, py_exe: str, names: list[str]) -> None:
        cmd = [uv, "pip", "uninstall", "--python", py_exe] if uv else [py_exe, "-m", "pip", "uninstall", "-y"]
        self.run_checked([*cmd, *names], "pip_failed", f"uninstall {', '.join(names)}")

    def _ensure_pip(self, py_exe: str) -> None:
        """venvs created by uv have no pip; add it when uv itself is not available any more."""
        check = [py_exe, "-I", "-m", "pip", "--version"]
        ensure = [py_exe, "-I", "-m", "ensurepip", "--upgrade"]
        if self.run_cmd(check) == 0 or (self.run_cmd(ensure) == 0 and self.run_cmd(check) == 0):
            return
        # a damaged pip of the same version counts as installed for ensurepip: move it aside first (venvs only)
        root = P.venv_root(py_exe)
        sites = [os.path.join(root, "Lib", "site-packages"),                                       # Windows, then Linux
                 *glob.glob(os.path.join(glob.escape(root), "lib", "python*", "site-packages"))] if root else []
        site = next((d for d in sites if os.path.isdir(d)), "")
        moved: list[tuple[str, str]] = []
        try:
            for entry in os.listdir(site) if os.path.isdir(site) else []:
                if entry == "pip" or (entry.startswith("pip-") and entry.endswith(".dist-info")):
                    aside = os.path.join(site, f"{entry}.broken-{int(time.time())}")
                    os.rename(os.path.join(site, entry), aside)
                    moved.append((aside, os.path.join(site, entry)))
            self.run_checked(ensure, "pip_failed", "ensurepip")
        except BaseException:
            for aside, original in moved:
                if not os.path.exists(original):
                    os.rename(aside, original)
            raise
        for aside, _ in moved:
            _force_rmtree(aside)

    def _clone(self, repo: str, target: str, name: str) -> None:
        """Clone next to the target and rename, so a cancelled or failed clone never leaves half a program behind."""
        git = P._find_bin("git")
        if not git:
            raise make_error("git_missing", detail=f"Git is required to install {name}.")
        if _non_empty_dir(target) or os.path.isfile(target):
            raise make_error("target_not_empty", {"path": target}, target)
        tmp = target.rstrip("\\/") + ".cloning"
        _force_rmtree(tmp)
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        try:
            self.run_checked([git, "clone", "--depth", "1", repo, tmp], "clone_failed", name)
            if os.path.isdir(target):
                os.rmdir(target)
            os.rename(tmp, target)
        finally:
            _force_rmtree(tmp)

    def _create_venv(self, uv: str, venv_dir: str, manifest: dict[str, Any]) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(venv_dir)), exist_ok=True)
        if uv:
            cmd = [uv, "venv", "--python", manifest.get("recommended_python", "3.12"), venv_dir]
        else:
            max_v = tuple(manifest.get("max_python") or [3, 12])
            if sys.version_info[:2] > max_v:
                raise make_error("venv_failed", {"path": venv_dir}, f"The installer runs on Python {sys.version.split()[0]}, "
                                 f"which is too new, and uv is not available. Install Python {max_v[0]}.{max_v[1]}.")
            cmd = [sys.executable, "-m", "venv", venv_dir]
        self.run_checked(cmd, "venv_failed", venv_dir)

    def _venv_step(self, cfg: dict[str, Any], manifest: dict[str, Any], mode: str, uv: str, py_exe: str) -> str:
        venv_dir = os.path.abspath(str(cfg.get("venv_dir") or default_venv_dir()).strip())
        if mode == "repair_venv" and cfg.get("recreate_venv"):
            root, key = recreate_target(cfg)
            if key:
                raise make_error("venv_unsafe", {"path": venv_dir}, key)
            self._set_step("venv", detail=root)
            users = venv_users(root)            # Linux renames a venv in use without complaint: ask first
            if users:
                raise make_error("venv_in_use", {"path": root}, f"still used by process {', '.join(map(str, users))}")
            old = f"{root}.old-{int(time.time())}"
            if os.path.isdir(root):
                self.log(f"Moving old venv aside for a clean recreate: {root}")
                os.rename(root, old)            # fails as a whole (nothing deleted) while a program still uses the venv
            try:
                self._create_venv(uv, root, manifest)
            except BaseException:
                if os.path.isdir(old):
                    _force_rmtree(root)
                    os.rename(old, root)
                raise
            _force_rmtree(old)
            return PC.venv_python(root)
        if cfg.get("venv_action", "create") == "create":
            exe = PC.venv_python(venv_dir)
            if os.path.isfile(os.path.join(venv_dir, "pyvenv.cfg")) and _runs(exe):
                self.log(f"Reusing the existing venv: {venv_dir}")
                return exe
            if _non_empty_dir(venv_dir):
                raise make_error("venv_unsafe", {"path": venv_dir}, f"{venv_dir} is not empty and not a working venv")
            self._create_venv(uv, venv_dir, manifest)
            return exe
        if not py_exe or not os.path.isfile(py_exe):
            raise make_error("venv_failed", {"path": py_exe}, f"Selected Python executable not found: {py_exe}")
        return py_exe

    def _packages_step(self, cfg: dict[str, Any], manifest: dict[str, Any], mode: str, uv: str, py_exe: str) -> None:
        wheel = cfg.get("cuda_wheel") or "cu128"
        wheel_url = _wheel_url(cfg, manifest)
        self._set_step("packages", status="running", pct=10, detail=f"PyTorch ({wheel})")
        if not uv:
            self._ensure_pip(py_exe)
        info = P.probe_python(py_exe, manifest)
        if "torch" not in info:
            raise make_error("venv_failed", {"path": py_exe}, str(info.get("error", "python probe failed")))
        torch, versions = info.get("torch") or {}, info.get("versions") or {}
        trio = ["torch", "torchvision", "torchaudio"]
        broken = set(info.get("broken") or [])
        codes = {c.get("code") for c in info.get("conflicts") or []}
        tag = P._cuda_tag(torch.get("version", ""))
        cpu_build = bool(torch.get("installed")) and (tag == "cpu" or (not tag and not torch.get("cuda_version")))
        outdated = bool(codes & {"torch_abi_mismatch", "torch_too_old"}) or (cpu_build and wheel != "cpu")
        # a package that is still registered but damaged or gone would be skipped as "already installed"
        reinstall = ((mode == "repair_venv" and (bool(cfg.get("reinstall_torch")) or outdated)) or bool(torch.get("error"))
                     or bool(broken.intersection(trio)) or (bool(versions.get("torch")) and not torch.get("installed")))
        if reinstall or not torch.get("installed") or any(not versions.get(n) for n in trio):
            self._set_step("packages", pct=20, detail=f"Installing PyTorch ({wheel})...")
            force: list[str] = []
            if reinstall:
                force = [a for n in trio for a in ("--reinstall-package", n)] if uv else ["--force-reinstall"]
            self._pip(uv, py_exe, [*force, *trio, "--index-url", wheel_url], f"PyTorch ({wheel})")
            self.milestone("done", "ms.torch_done", params={"wheel": wheel}, log_text=f"✓ PyTorch ({wheel}) done")

        has_ffmpeg = bool((cfg.get("ffmpeg_path") or "").strip() or P._find_bin("ffmpeg"))
        pkgs = [p["pip"] for p in manifest.get("python_packages", {}).get("core", [])
                if not (p.get("optional_if_tool") == "ffmpeg" and has_ffmpeg)]
        if cfg.get("install_image_faceswap_pkgs", True):
            pkgs.extend(p["pip"] for p in manifest.get("python_packages", {}).get("image_and_faceswap", []))
        minimum = {}
        ort = versions.get("onnxruntime-gpu")
        if "numpy_abi_risk" in codes and ort and P._parse_ver_tuple(ort) < (1, 19):
            minimum["onnxruntime-gpu"] = "onnxruntime-gpu>=1.19"
        damaged = broken | {n for n in [*(info.get("missing_core") or []), *(info.get("missing_extra") or [])] if versions.get(n)}
        redo = [n for n in pkgs if n in damaged]
        force = []
        if redo:
            self.log(f"Reinstalling damaged packages: {', '.join(redo)}")
            if uv:
                force = [a for n in redo for a in ("--reinstall-package", n)]
            else:
                self._pip(uv, py_exe, ["--force-reinstall", "--no-deps", *redo], "damaged packages")
        self._set_step("packages", pct=60, detail=f"Installing {len(pkgs)} packages...")
        self._pip(uv, py_exe, [*force, *(minimum.get(n, n) for n in pkgs)], "Python packages")
        if redo:
            self._repair_dependencies(uv, py_exe, manifest, pkgs)
        self._set_step("packages", status="done", pct=100, detail=f"{len(pkgs)} packages OK")
        self.milestone("done", "ms.pkgs_done", params={"count": len(pkgs)}, detail=wheel, log_text=f"✓ Python packages done ({len(pkgs)} packages)")

    def _settle_onnxruntime(self, uv: str, py_exe: str) -> None:
        """CPU and GPU build of ONNX Runtime share one folder, and whichever was installed last wins. Requirements of
        ComfyUI or a custom node may pull the CPU build back in, so this runs after every package step: remove the
        CPU build, then restore the GPU files it took with it."""
        have = P.installed_versions(py_exe, ["onnxruntime", "onnxruntime-gpu"]) or {}
        gpu = have.get("onnxruntime-gpu")
        if not (have.get("onnxruntime") and gpu):
            return
        self.log(f"Both ONNX Runtime builds are installed (CPU {have['onnxruntime']}, GPU {gpu}): removing the CPU build")
        self._uninstall(uv, py_exe, ["onnxruntime"])
        args = ["--reinstall-package", "onnxruntime-gpu"] if uv else ["--force-reinstall", "--no-deps"]
        self._pip(uv, py_exe, [*args, f"onnxruntime-gpu=={gpu}"], "ONNX Runtime GPU")

    def _repair_dependencies(self, uv: str, py_exe: str, manifest: dict[str, Any], pkgs: list[str]) -> None:
        """A package can still fail although it was just reinstalled: then something it depends on is damaged."""
        still = [n for n in (P.probe_python(py_exe, manifest).get("broken") or []) if n in pkgs]
        deps = P.dependency_closure(py_exe, still) if still else []
        if not deps:
            return
        self.log(f"Still not loadable: {', '.join(still)}. Reinstalling their dependencies: {', '.join(deps)}")
        if uv:
            self._pip(uv, py_exe, [*(a for n in deps for a in ("--reinstall-package", n)), *still], "package dependencies")
        else:
            self._pip(uv, py_exe, ["--force-reinstall", "--no-deps", *deps], "package dependencies")

    def _requirements(self, uv: str, py_exe: str, folder: str, name: str, readonly: bool, *, required: bool) -> bool:
        """Install folder/requirements.txt. False = failed or skipped for a reason the user should see."""
        req = os.path.join(folder, "requirements.txt")
        if not os.path.isfile(req):
            return True
        if readonly or not py_exe or not os.path.isfile(py_exe):
            self.milestone("skip", "ms.reqs_skipped", params={"name": name}, detail=req, log_text=f"↷ Requirements of {name} skipped")
            return False
        if not uv:
            self._ensure_pip(py_exe)
        pins = ""
        try:
            force = self._prepare_requirements(uv, py_exe, req, required)
            pins = self._torch_pins(py_exe)
            self._pip(uv, py_exe, [*force, "-r", req, *(["-c", pins] if pins else [])], f"{name} requirements")
        except InstallerError as e:
            if required:
                raise
            self.milestone("warn", "ms.node_req_failed", params={"name": name}, detail=req, log_text=f"! {e}")
            return False
        finally:
            if pins:
                try:
                    os.remove(pins)
                except OSError:
                    pass
        return True

    def _prepare_requirements(self, uv: str, py_exe: str, req: str, required: bool) -> list[str]:
        """What "pip install -r" would get wrong: a PyTorch that is too old for the file, and damaged packages that
        are still registered. Returns extra arguments for the install."""
        reqs = P.parse_requirements(req)
        info = P.dist_info(py_exe, [r[0] for r in reqs]) if reqs else None
        if not info:
            return []
        have, env = info["versions"], info.get("env") or {}
        trio = ("torch", "torchvision", "torchaudio")
        active = [(n, spec) for n, spec, marker, _ in reqs if P.marker_applies(marker, env) is True]
        newer = {n.lower(): spec for n, spec in active
                 if n.lower() in trio and have.get(n) and not P.version_satisfies(have[n], spec)}
        if newer and required:                      # ComfyUI itself needs it; an optional custom node never moves PyTorch
            specs = [n + newer.get(n, "") for n in trio]
            self.log(f"Updating PyTorch for the requirements: {' '.join(specs)}")
            try:
                self._pip(uv, py_exe, ["--upgrade", *specs, "--index-url", self.wheel_url], "PyTorch update")
            except InstallerError as e:
                if e.code != "pip_failed":
                    raise
                wanted = ", ".join(n + s for n, s in newer.items())
                raise make_error("torch_update_failed", {"spec": wanted, "index": self.wheel_url}, e.detail) from e
        damaged = [n for n in info.get("damaged") or [] if n.lower() not in trio]
        if not damaged:
            return []
        self.log(f"Reinstalling damaged packages: {', '.join(damaged)}")
        if uv:
            return [a for n in damaged for a in ("--reinstall-package", n)]
        self._pip(uv, py_exe, ["--force-reinstall", "--no-deps", *(f"{n}=={have[n]}" for n in damaged)], "damaged packages")
        return []

    def _torch_pins(self, py_exe: str) -> str:
        """Constraints file holding PyTorch at the installed build: a requirements file must never swap the CUDA wheels for PyPI's."""
        have = P.installed_versions(py_exe, ["torch", "torchvision", "torchaudio"]) or {}
        lines = [f"{n}=={v}" for n, v in have.items() if v]
        if not lines:
            return ""
        fd, path = tempfile.mkstemp(prefix="rvs_torch_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write("\n".join(lines) + "\n")
        return path

    def _download_models(self, cfg: dict[str, Any], manifest: dict[str, Any], py_exe: str, comfy_dir: str) -> None:
        dl_ids = cfg.get("download_models") or []
        self._set_step("models", status="running", pct=0, detail=f"0 / {len(dl_ids)}")
        m_map = {m["id"]: m for m in manifest.get("models", [])}
        token = (cfg.get("hf_token") or "").strip()
        hf_home = (cfg.get("hf_home") or "").strip()
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        models_base = os.path.join(comfy_dir, "models") if comfy_dir else os.path.join(STUDIO_DIR, "models")
        count = 0
        archives: dict[str, str] = {}       # one ZIP can serve several models (buffalo_l: detector and recognizer)
        self._dl_search = [p for p in (cfg.get("model_search_paths") or []) if isinstance(p, str) and p.strip()]
        try:
            count = self._download_each(dl_ids, m_map, models_base, py_exe, token, hf_home, headers, archives)
        finally:
            for path in archives.values():
                try:
                    os.remove(path)
                except OSError:
                    pass
            try:
                os.rmdir(os.path.join(models_base, DIRECT_TMP))
            except OSError:
                pass
        self._set_step("models", status="done", pct=100, detail=f"{count} model(s) downloaded")

    def _download_direct(self, spec: dict[str, Any], models_base: str, idx: int, total_models: int,
                         archives: dict[str, str]) -> str:
        """Files from the original publisher (GitHub releases), checked against the size and SHA256 in the manifest.
        Files inside a ZIP are extracted by name only, nothing else from the archive lands on disk."""
        folder = os.path.join(models_base, spec.get("comfy_subdir", ""))
        min_bytes = int(spec.get("min_bytes") or 0)
        name = spec["name"]

        def _progress(done: int, total: int, speed: float) -> None:
            gb = 1024 ** 3
            frac = (done / total) if total else 0.0
            self._set_step("models", pct=int(((idx - 1) + frac) * 100 / total_models),
                           detail=f"{name}: {done / gb:.2f} / {total / gb:.2f} GB ({speed / 1024 ** 2:.1f} MB/s)" if total else f"{name}: {done / gb:.2f} GB")

        written: list[str] = []
        for item in spec["download"]:
            url = item["url"]
            members = list(item.get("extract") or [])
            targets = [os.path.join(folder, m) for m in members] if members else [os.path.join(folder, item["file"])]
            if all(os.path.isfile(t) and not M.model_file_problem(t, min_bytes) for t in targets):
                self.log(f"↷ Already present: {', '.join(targets)}")
                written += targets
                continue
            if not members:
                self._fetch_verified(url, targets[0], item, _progress, min_bytes)
                written.append(targets[0])
                continue
            archive = archives.get(url)
            if not archive:
                archive = os.path.join(models_base, DIRECT_TMP, os.path.basename(urllib.parse.urlsplit(url).path))
                self._fetch_verified(url, archive, item, _progress, 0)
                archives[url] = archive
            written += _extract_members(archive, members, folder, min_bytes)
        return " · ".join(written)

    def _fetch_verified(self, url: str, dest: str, item: dict[str, Any],
                        on_progress: Callable[[int, int, float], None], min_bytes: int) -> None:
        if not _direct_url_ok(url):
            raise make_error("download_invalid", {"name": os.path.basename(dest)}, f"{url}\nnot an allowed download address")
        want = (item.get("sha256") or "").lower()
        if os.path.isfile(dest) and want and _sha256(dest) == want:
            return
        # no token here: these hosts never get the HuggingFace token
        self.download_file_resumable(url, dest, headers={}, on_progress=on_progress, min_bytes=min_bytes)
        size, got = os.path.getsize(dest), (_sha256(dest) if want else "")
        if (item.get("bytes") and size != int(item["bytes"])) or (want and got != want):
            try:
                os.remove(dest)
            except OSError:
                pass
            raise make_error("download_invalid", {"name": os.path.basename(dest)},
                             f"{url}\nchecksum does not match (size {size}, sha256 {got or '-'}), the file was deleted")

    def _download_each(self, dl_ids: list[str], m_map: dict[str, Any], models_base: str, py_exe: str, token: str,
                       hf_home: str, headers: dict[str, str], archives: dict[str, str]) -> int:
        count = 0
        for idx, mid in enumerate(dl_ids, start=1):
            spec = m_map.get(mid)
            if not spec:
                continue
            self.check_cancelled()
            name = spec["name"]
            if spec.get("download"):
                self._set_step("models", pct=int((idx - 1) * 100 / len(dl_ids)), detail=name)
                detail = self._download_direct(spec, models_base, idx, len(dl_ids), archives)
                count += 1
                self.milestone("done", "ms.model_done", params={"name": name}, detail=detail, log_text=f"✓ Model done: {name}")
                continue
            if spec.get("convert_from") and self._convert_model(spec, models_base, py_exe, hf_home, idx, len(dl_ids)):
                count += 1
                continue
            if not spec.get("hf_repo"):
                self.milestone("skip", "ms.model_local_only", params={"name": name}, log_text=f"↷ {name} has no download source")
                continue
            if spec.get("storage") == "hf_cache":
                if not py_exe or not os.path.isfile(py_exe) or self.run_cmd([py_exe, "-I", "-c", "import huggingface_hub"]) != 0:
                    raise make_error("hub_missing", {"name": name}, f"huggingface_hub cannot be imported by {py_exe or '(no Python)'}")
                self._set_step("models", pct=int((idx - 1) * 100 / len(dl_ids)), detail=name)
                env = {}
                if token:
                    env["HF_TOKEN"] = token
                if hf_home:
                    env["HF_HOME"] = hf_home
                code = ("from huggingface_hub import snapshot_download; "
                        f"snapshot_download({spec['hf_repo']!r}, ignore_patterns={list(spec.get('hf_ignore') or [])!r})")
                self.run_checked([py_exe, "-I", "-X", "utf8", "-u", "-c", code], "download_failed", name, env=env)
                detail = spec["hf_repo"]
            else:
                if not spec.get("hf_file"):
                    continue
                dest = os.path.join(models_base, spec.get("comfy_subdir", ""), os.path.basename(spec["hf_file"]))
                min_bytes = int(spec.get("min_bytes") or 0)
                detail = dest
                if os.path.isfile(dest):
                    problem = M.model_file_problem(dest, min_bytes)
                    if not problem:
                        self.milestone("skip", "ms.model_present", params={"name": name}, detail=dest, log_text=f"↷ Already present: {name}")
                        continue
                    self.log(f"{dest} is damaged ({problem}): downloading it again")

                def _progress(done: int, total: int, speed: float, _i: int = idx, _name: str = name) -> None:
                    gb = 1024 ** 3
                    frac = (done / total) if total else 0.0
                    self._set_step("models", pct=int(((_i - 1) + frac) * 100 / len(dl_ids)),
                                   detail=f"{_name}: {done / gb:.2f} / {total / gb:.2f} GB ({speed / 1024 ** 2:.1f} MB/s)" if total else f"{_name}: {done / gb:.2f} GB")

                url = f"https://huggingface.co/{spec['hf_repo']}/resolve/main/{spec['hf_file']}"
                self.download_file_resumable(url, dest, headers=headers, on_progress=_progress, min_bytes=min_bytes)
            count += 1
            self.milestone("done", "ms.model_done", params={"name": name}, detail=detail, log_text=f"✓ Model done: {name}")
        return count

    def _convert_model(self, spec: dict[str, Any], models_base: str, py_exe: str, hf_home: str, idx: int, total: int) -> bool:
        """Build a ComfyUI model file from a diffusers snapshot that is already on disk instead of downloading it again
        (FLUX.2 Klein: transformer, text encoder, VAE). True when the file is there afterwards; False means download it."""
        name = spec["name"]
        dest = os.path.join(models_base, spec.get("comfy_subdir", ""), (spec.get("filenames") or [""])[0])
        min_bytes = int(spec.get("min_bytes") or 0)
        if os.path.isfile(dest) and not M.model_file_problem(dest, min_bytes):
            return False                        # present: the normal path reports it as already there
        comfy_dir = os.path.dirname(models_base)
        if not os.path.isfile(os.path.join(comfy_dir, "comfy", "utils.py")) or not py_exe or not os.path.isfile(py_exe):
            return False
        snap = M.find_convert_snapshot(spec, hf_home, getattr(self, "_dl_search", []))
        if not snap:
            return False
        self._set_step("models", pct=int((idx - 1) * 100 / max(1, total)), detail=f"{name}: converting")
        self.log(f"Converting {name} from the existing snapshot {snap} (no download)")
        part = spec["convert_from"]["part"]
        rc = self.run_cmd([py_exe, "-I", "-X", "utf8", "-u", KLEIN_CONVERTER, "--comfy", comfy_dir, "--snapshot", snap,
                           "--out", models_base, "--part", part])
        if rc == 0 and os.path.isfile(dest) and not M.model_file_problem(dest, min_bytes):
            self.milestone("done", "ms.model_converted", params={"name": name}, detail=dest, log_text=f"✓ Converted: {name}")
            return True
        self.log(f"Conversion of {name} failed (exit {rc}), downloading it instead")
        try:
            os.remove(dest + ".tmp")
        except OSError:
            pass
        return False

    def _health_check(self, cfg: dict[str, Any], manifest: dict[str, Any], py_exe: str, comfy_dir: str, comfy_port: int) -> tuple[dict, dict, list]:
        issues: list[tuple[str, dict[str, Any]]] = []
        py = P.probe_python(py_exe, manifest) if py_exe else {"ok": False, "error": "no_python"}
        if not py.get("ok"):
            issues.append(("verify.python", {"path": py_exe or "-"}))
        else:
            torch = py.get("torch") or {}
            if py.get("broken"):
                issues.append(("verify.broken_pkgs", {"pkgs": ", ".join(py["broken"])}))
            found = {c.get("code") for c in py.get("conflicts") or []}
            for code, key in (("torch_abi_mismatch", "verify.torch_mismatch"), ("torch_too_old", "verify.torch_old"),
                              ("onnxruntime_dual", "verify.onnx_dual"),
                              ("numpy_abi_risk", "verify.numpy_abi")):
                if code in found:
                    params = next((c.get("params") or {} for c in py.get("conflicts") or [] if c.get("code") == code), {})
                    issues.append((key, params))
            if py.get("missing_core"):
                issues.append(("verify.missing_pkgs", {"pkgs": ", ".join(py["missing_core"])}))
            if not torch.get("installed"):
                issues.append(("verify.no_torch", {}))
            elif not torch.get("cuda_available"):
                issues.append(("verify.no_cuda", {"ver": torch.get("version", "?")}))
            elif P.missing_build_tools(py_exe):
                issues.append(("verify.build_tools", {"cmd": P.build_tools_cmd() or "gcc"}))
        comfy = P.probe_comfyui(comfy_dir, port=comfy_port, manifest=manifest) if comfy_dir else {"ok": False, "error": "empty"}
        if not comfy.get("exists") or comfy.get("error"):
            issues.append(("verify.no_comfy", {"path": comfy_dir or "-"}))
        elif comfy.get("missing_native_nodes"):
            issues.append(("verify.nodes", {"nodes": ", ".join(comfy["missing_native_nodes"][:5])}))
        if comfy.get("exists") and not comfy.get("error") and comfy.get("missing_image_nodes"):
            issues.append(("verify.image_nodes", {"nodes": ", ".join(comfy["missing_image_nodes"][:5]),
                                                  "ver": comfy.get("image_known_good_version") or "?"}))
        if py.get("ok") and comfy.get("exists") and not comfy.get("error"):
            reqs = P.check_comfy_requirements(py_exe, comfy["path"])
            for kind, key in (("missing", "verify.comfy_reqs"), ("missing_optional", "verify.comfy_reqs_opt")):
                if reqs[kind]:
                    more = f" +{len(reqs[kind]) - 6}" if len(reqs[kind]) > 6 else ""
                    issues.append((key, {"pkgs": ", ".join(reqs[kind][:6]) + more}))
        issues += self._model_issues(comfy_dir, cfg.get("model_search_paths") or [], manifest)
        return py, comfy, issues

    def _model_issues(self, comfy_dir: str, search: list[str], manifest: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        """The two models nothing works without must exist and be intact - judged by the copy ComfyUI really loads:
        with the same file name in several model folders, only the first one in its search order counts."""
        sizes = {fn.lower(): int(m.get("min_bytes") or 0) for m in manifest.get("models", []) for fn in m.get("filenames") or []}
        issues: list[tuple[str, dict[str, Any]]] = []
        broken: list[str] = []
        for category, wanted, key in (("checkpoints", lambda n: "ltx" in n.lower(), "verify.no_checkpoint"),
                                      ("text_encoders", modelpaths.is_gemma, "verify.no_gemma")):
            usable = False
            for copies in modelpaths.model_copies(category, comfy_dir, search):
                path, base = copies[0], os.path.basename(copies[0])
                if not wanted(base):
                    continue
                min_bytes = sizes.get(base.lower(), 0)
                problem = M.model_file_problem(path, min_bytes)
                if not problem:
                    usable = True
                    continue
                intact = next((c for c in copies[1:] if not M.model_file_problem(c, min_bytes)), "")
                if intact:      # the good copy is hidden behind the damaged one
                    problem += f"; ComfyUI loads {path} and ignores the intact copy in {os.path.dirname(intact)}"
                broken.append(f"{base} ({problem})")
                self.log(f"Damaged model: {path}: {problem}")
            if not usable:
                issues.append((key, {}))
        if broken:
            issues.append(("verify.broken_model", {"files": ", ".join(broken[:4])}))
        return issues

    def _execute_pipeline(self, cfg: dict[str, Any], manifest: dict[str, Any], mode: str) -> dict[str, Any]:
        raw_py = (cfg.get("python_path") or "").strip()
        py_exe = P._resolve_python_exe(raw_py) or raw_py.strip('"').strip("'")
        if cfg.get("venv_action", "create") == "create" and mode in ("config_only", "manage_models"):
            py_exe = P._resolve_python_exe(cfg.get("venv_dir") or "") or py_exe
        comfy_dir = _pipeline_comfy_dir(cfg)
        studio_port = parse_port(cfg.get("studio_port"), 8190) or 8190
        comfy_port = parse_port(cfg.get("comfy_port"), 8189) or 8189
        readonly = cfg.get("venv_action") == "existing" and bool(cfg.get("venv_readonly")) and mode != "repair_venv"
        uv = self._find_uv()
        self.wheel_url = _wheel_url(cfg, manifest)

        # 1./2. Venv + packages
        if mode in ("fresh", "repair_venv"):
            self._set_step("venv", status="running", pct=10, detail=cfg.get("venv_dir") or py_exe)
            py_exe = self._venv_step(cfg, manifest, mode, uv, py_exe)
            self._set_step("venv", status="done", pct=100, detail=py_exe)
            self.milestone("done", "ms.venv_done", detail=py_exe, log_text=f"✓ Python venv ready ({py_exe})")
            if readonly:
                self._set_step("packages", status="done", pct=100, detail="Skipped (read-only existing venv)")
                self.milestone("skip", "ms.pkgs_skipped", detail=py_exe, log_text="↷ Python packages skipped (read-only existing venv)")
            else:
                self._packages_step(cfg, manifest, mode, uv, py_exe)

        # 3. ComfyUI: install it if asked. The studio starts ComfyUI with its own Python, so a new or repaired
        #    venv also needs the requirements of a ComfyUI that was already there.
        install = _installs_comfy(cfg, mode)
        if install or (mode in ("fresh", "repair_venv") and _is_comfy(comfy_dir)):
            self._set_step("comfyui", status="running", pct=10, detail=comfy_dir)
            if install and not _is_comfy(comfy_dir):
                self._clone(manifest["comfyui"]["repo_url"], comfy_dir, "ComfyUI")
            self._set_step("comfyui", pct=60, detail="Installing ComfyUI requirements...")
            ready = self._requirements(uv, py_exe, comfy_dir, "ComfyUI", readonly, required=True)
            self._set_step("comfyui", status="done", pct=100, detail=comfy_dir)
            if install or ready:
                key = "ms.comfy_done" if install else "ms.comfy_reqs_done"
                self.milestone("done", key, detail=comfy_dir, log_text=f"✓ ComfyUI done ({comfy_dir})")

        # 4. Custom Nodes
        node_issues: list[tuple[str, dict[str, Any]]] = []
        node_ids = _node_ids(cfg, mode, comfy_dir)
        if node_ids:
            self._set_step("nodes", status="running", pct=10, detail=", ".join(node_ids))
            cn_root = os.path.join(comfy_dir, "custom_nodes")
            os.makedirs(cn_root, exist_ok=True)
            cn_map = {n["id"]: n for n in manifest.get("comfyui", {}).get("custom_nodes", [])}
            for idx, nid in enumerate(node_ids, start=1):
                spec = cn_map.get(nid)
                if not spec:
                    continue
                target = os.path.join(cn_root, spec["dir_name"])
                self._set_step("nodes", pct=int(idx * 90 / max(1, len(node_ids))), detail=spec["name"])
                if not _non_empty_dir(target):
                    self._clone(spec["repo_url"], target, spec["name"])
                if self._requirements(uv, py_exe, target, spec["name"], readonly, required=False):
                    self.milestone("done", "ms.node_done", params={"name": spec["name"]}, log_text=f"✓ Custom Node done: {spec['name']}")
                else:
                    node_issues.append(("verify.node_reqs", {"name": spec["name"]}))
            self._set_step("nodes", status="done", pct=100, detail=f"{len(node_ids)} node(s)")

        # after every step that installs packages, so no later requirements file can bring the CPU build back
        if not readonly and (mode in ("fresh", "repair_venv") or node_ids) and py_exe and os.path.isfile(py_exe):
            self._settle_onnxruntime(uv, py_exe)

        # 5. Model downloads
        if mode in ("fresh", "manage_models") and cfg.get("download_models"):
            self._download_models(cfg, manifest, py_exe, comfy_dir)

        # 6. Write .env, extra_model_paths.yaml & start_video_studio.bat
        self._set_step("config", status="running", pct=20, detail="Writing .env")
        vers = P.read_versions()
        search_paths = [p for p in (cfg.get("model_search_paths") or []) if p.strip()]
        out_dir = (cfg.get("output_dir") or "").strip()
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        env_updates = {
            "STUDIO_LANG": cfg.get("lang") or "en",
            "COMFYUI_DIR": comfy_dir,
            "FFMPEG_PATH": (cfg.get("ffmpeg_path") or "").strip(),
            "FFPROBE_PATH": (cfg.get("ffprobe_path") or "").strip(),
            "STUDIO_PORT": str(studio_port),
            "COMFYUI_PORT": str(comfy_port),
            "COMFYUI_EXTRA_ARGS": (cfg.get("comfy_extra_args") or "").strip(),
            "STUDIO_OUTPUT_DIR": out_dir,
            "MODEL_SEARCH_PATHS": envfile.format_search_paths(search_paths),
            "HF_HOME": (cfg.get("hf_home") or "").strip(),
        }
        # settings the wizard does not show (or the user left empty on purpose) keep their current value in .env
        if py_exe:
            env_updates["STUDIO_PYTHON"] = py_exe
        if not cfg.get("ffprobe_path"):
            env_updates.pop("FFPROBE_PATH")
        if "comfy_managed" in cfg:
            env_updates["COMFYUI_MANAGED"] = "true" if cfg["comfy_managed"] else "false"
        if (cfg.get("hf_token") or "").strip() or cfg.get("clear_hf_token"):
            env_updates["HF_TOKEN"] = (cfg.get("hf_token") or "").strip()
        env_res = envfile.write_env_file(os.path.join(STUDIO_DIR, ".env"), env_updates, installer_version=vers["installer_version"],
                                         studio_version=vers["studio_version"], preserve_unknown=True, create_backup=True)
        settings_res = _write_cleanup_settings(cfg, mode)
        self._set_step("config", pct=65, detail="Syncing extra_model_paths.yaml")
        yaml_res = M.sync_extra_model_paths(comfy_dir, search_paths)
        start_name = PC.launcher("start_video_studio")
        self._set_step("config", pct=90, detail=f"Generating {start_name}")
        launcher = _write_studio_launcher(STUDIO_DIR)
        self._set_step("config", status="done", pct=100, detail=".env & launcher updated")
        self.milestone("done", "ms.config_done", detail=f".env · extra_model_paths.yaml · {start_name}",
                       log_text=f"✓ Configuration & launcher done (.env, extra_model_paths.yaml, {start_name})")

        # 7. Final health check: report what is still missing instead of always claiming success
        self._set_step("verify", status="running", pct=50, detail="Verifying installation...")
        py_check, comfy_check, issues = self._health_check(cfg, manifest, py_exe, comfy_dir, comfy_port)
        issues = node_issues + issues
        url = f"http://127.0.0.1:{studio_port}"
        if issues:
            self._set_step("verify", status="done", pct=100, detail=f"{len(issues)} warning(s)")
            self.milestone("warn", "ms.verify_issues", params={"count": len(issues)}, log_text=f"! Health check: {len(issues)} warning(s)")
            for key, params in issues:
                self.milestone("warn", key, params=params, log_text=f"!   {key} {params}")
        else:
            self._set_step("verify", status="done", pct=100, detail="OK")
            self.milestone("done", "ms.verify_done", detail=url, log_text="✓ Health check passed - ready to launch")

        return {"env": env_res, "settings": settings_res, "extra_model_paths": yaml_res, "launcher": launcher, "python_check": py_check,
                "comfy_check": comfy_check, "issues": [{"key": k, "params": p} for k, p in issues], "studio_url": url}


def _write_cleanup_settings(cfg: dict[str, Any], mode: str) -> str:
    """The cleanup thresholds the user picked on step 5, written to the studio's settings.json, but only when there is
    none yet. An existing file is never touched: the studio deletes for good at start-up by these values, and only its
    settings page shows beforehand what a lowered value would remove."""
    values = cfg.get("cleanup")
    if mode not in ("fresh", "config_only") or not isinstance(values, dict) or CS.errors(values, floor_default=True):
        return ""
    path = os.path.join(STUDIO_DIR, CS.FILE_NAME)
    if os.path.exists(path):
        return ""
    try:
        with open(path, "x", encoding="utf8") as fh:      # "x": a file that appeared meanwhile is never overwritten
            json.dump(CS.clean(values), fh, indent=1)
    except OSError:            # already there, or not writable: the studio then starts with its defaults
        return ""
    return path


def _wheel_url(cfg: dict[str, Any], manifest: dict[str, Any]) -> str:
    wheel = cfg.get("cuda_wheel") or "cu128"
    return next((w["index_url"] for w in manifest.get("cuda_wheels", []) if w["id"] == wheel), DEFAULT_WHEEL_URL)


def _pipeline_comfy_dir(cfg: dict[str, Any]) -> str:
    return P.resolve_comfy_dir(cfg.get("comfy_dir") or "") or os.path.join(os.path.dirname(STUDIO_DIR), "ComfyUI")


def _installs_comfy(cfg: dict[str, Any], mode: str) -> bool:
    return mode in ("fresh", "manage_models") and cfg.get("comfy_action") == "install"


def _node_ids(cfg: dict[str, Any], mode: str, comfy_dir: str) -> list[str]:
    """Selected custom nodes; for a new or repaired venv also the known ones already in ComfyUI (they need their requirements)."""
    ids = list(cfg.get("install_custom_nodes") or []) if mode in ("fresh", "manage_models") else []
    if mode in ("fresh", "repair_venv"):
        for node in P.load_manifest().get("comfyui", {}).get("custom_nodes", []):
            if node["id"] not in ids and _non_empty_dir(os.path.join(comfy_dir, "custom_nodes", node["dir_name"])):
                ids.append(node["id"])
    return ids


LAUNCHER = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

rem Under the SYSTEM account (autostart before login) there is no desktop: no browser, no pause
set "INTERACTIVE=1"
if /i not "%USERPROFILE:systemprofile=%"=="%USERPROFILE%" set "INTERACTIVE="

set "STUDIO_PYTHON="
set "ENV_FILE=%~dp0.env"
if not exist "%ENV_FILE%" set "ENV_FILE=%~dp0..\.env"
if not exist "%ENV_FILE%" goto find_python
set "ENV_OUT=%TEMP%\rvs_env_%RANDOM%%RANDOM%.txt"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\read_env.ps1" -Path "%ENV_FILE%" -Key STUDIO_PYTHON -Out "%ENV_OUT%" >nul
if exist "%ENV_OUT%" set /p "STUDIO_PYTHON=" <"%ENV_OUT%"
if exist "%ENV_OUT%" del /f /q "%ENV_OUT%" >nul 2>&1

:find_python
if not defined STUDIO_PYTHON if exist "%~dp0venv\Scripts\python.exe" set "STUDIO_PYTHON=%~dp0venv\Scripts\python.exe"
if not defined STUDIO_PYTHON if exist "%~dp0..\venv\Scripts\python.exe" set "STUDIO_PYTHON=%~dp0..\venv\Scripts\python.exe"
if not defined STUDIO_PYTHON set "REASON=no Python environment is configured" & goto repair
rem STUDIO_PYTHON may also name the venv folder
if exist "%STUDIO_PYTHON%\Scripts\python.exe" set "STUDIO_PYTHON=%STUDIO_PYTHON%\Scripts\python.exe"

set "REASON=this Python does not exist"
if not exist "%STUDIO_PYTHON%" goto repair
set "PY_EXT="
for %%F in ("%STUDIO_PYTHON%") do (set "PY_EXT=%%~xF" & set "PY_SIZE=%%~zF" & set "PY_ATTR=%%~aF")
set "REASON=this is not a working Python"
if /i not "%PY_EXT%"==".exe" goto repair
rem an emptied python.exe would make cmd open a blocking Windows dialog (links also report size 0, they are fine)
if "%PY_SIZE%"=="0" if "%PY_ATTR:l=%"=="%PY_ATTR%" goto repair
"%STUDIO_PYTHON%" -I -c "pass" >nul 2>&1
if not "%errorlevel%"=="0" goto repair

set "LAUNCH_ARGS="
if not defined INTERACTIVE set "LAUNCH_ARGS=--no-browser"
"%STUDIO_PYTHON%" -I "%~dp0installer\launch.py" %LAUNCH_ARGS%
set "RC=%errorlevel%"
if defined INTERACTIVE pause
exit /b %RC%

:repair
echo [Reat's Video Studio] Cannot start: %REASON%.
if defined STUDIO_PYTHON echo     "%STUDIO_PYTHON%"
echo [Reat's Video Studio] Opening the visual installer to repair it...
if not defined INTERACTIVE exit /b 1
call "%~dp0install.bat"
exit /b %errorlevel%
"""


LAUNCHER_SH = r"""#!/usr/bin/env bash
# Starts Reat's Video Studio (written by the installer; it reads .env on every start, so it never goes stale).
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1
export LC_ALL="${LC_ALL:-C.UTF-8}"
. "$DIR/installer/read_env.sh" || exit 1

# Without a desktop (SSH, systemd, autostart) nobody sees a browser or answers the repair installer.
INTERACTIVE=""
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || [ -t 0 ]; then INTERACTIVE=1; fi

repair() {
    echo "[Reat's Video Studio] Cannot start: $1."
    [ -n "${STUDIO_PYTHON:-}" ] && echo "    "$STUDIO_PYTHON""
    [ -n "$INTERACTIVE" ] || exit 1
    echo "[Reat's Video Studio] Opening the visual installer to repair it..."
    exec bash "$DIR/install.sh"
}

ENV_FILE="$DIR/.env"
[ -f "$ENV_FILE" ] || ENV_FILE="$DIR/../.env"
STUDIO_PYTHON="$(env_value "$ENV_FILE" STUDIO_PYTHON)"
if [ -z "$STUDIO_PYTHON" ]; then
    for c in "$DIR/venv/bin/python" "$DIR/../venv/bin/python"; do
        if [ -e "$c" ]; then STUDIO_PYTHON="$c"; break; fi
    done
fi
[ -n "$STUDIO_PYTHON" ] || repair "no Python environment is configured"
# STUDIO_PYTHON may also name the venv folder
[ -d "$STUDIO_PYTHON" ] && [ -e "$STUDIO_PYTHON/bin/python" ] && STUDIO_PYTHON="$STUDIO_PYTHON/bin/python"
[ -e "$STUDIO_PYTHON" ] || repair "this Python does not exist"
[ -f "$STUDIO_PYTHON" ] && [ -x "$STUDIO_PYTHON" ] || repair "this is not a working Python"
"$STUDIO_PYTHON" -I -c "pass" >/dev/null 2>&1 || repair "this is not a working Python"

ARGS=()
# without a display Python's webbrowser would start a text browser (lynx, w3m) inside this terminal
[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || ARGS+=(--no-browser)
exec "$STUDIO_PYTHON" -I "$DIR/installer/launch.py" "${ARGS[@]}"
"""


def _write_studio_launcher(studio_dir: str) -> str:
    """Generate a portable start_video_studio.bat (Windows) or start_video_studio.sh (Linux, executable) inside
    video_studio/ that reads .env dynamically."""
    if PC.IS_WIN:
        bat_path = os.path.join(studio_dir, "start_video_studio.bat")
        with open(bat_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(LAUNCHER)
        return bat_path
    sh_path = os.path.join(studio_dir, "start_video_studio.sh")
    with open(sh_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(LAUNCHER_SH)
    os.chmod(sh_path, 0o755)
    return sh_path
