"""The .env values the settings page may change: checks, consequences, and writing through installer/envfile.py
(backup, at most 3 backups, the user's own variables kept). Python paths and the ComfyUI folder stay installer-only."""
import hashlib, os, socket, subprocess

import common as C
import config
from common import Msg
from installer import envfile

EDITABLE = ["STUDIO_PORT", "COMFYUI_PORT", "COMFYUI_EXTRA_ARGS", "COMFYUI_MANAGED", "STUDIO_OUTPUT_DIR", "MUSIC_STUDIO_DB",
            "MODEL_SEARCH_PATHS", "FACESWAP_MODEL_DIRS", "FFMPEG_PATH", "FFPROBE_PATH", "HF_HOME", "HF_TOKEN"]
INSTALLER_ONLY = ["STUDIO_PYTHON", "STUDIO_FLUX_PYTHON", "COMFYUI_DIR"]
SECRET = "HF_TOKEN"


def path():
    return config.ENV_PATH or config.locate_env_file()


def _raw():
    try:
        with open(path(), "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _base(raw):
    return hashlib.sha1(raw).hexdigest() if raw is not None else ""


def _values():
    return envfile.read_env_file(path())[0]


def restart_needed(vals=None):
    vals = _values() if vals is None else vals
    return any(vals.get(k, "") != config.LOADED.get(k, "") for k in EDITABLE)


def load():
    raw = _raw()
    if raw is None:
        return {"exists": False}
    vals = _values()
    shown = {k: vals.get(k, "") for k in EDITABLE + INSTALLER_ONLY if k != SECRET}
    return {"exists": True, "base": _base(raw), "values": shown, "has_token": bool(vals.get(SECRET)),
            "editable": EDITABLE, "installer_only": INSTALLER_ONLY,
            "overridden": sorted(k for k in config.OVERRIDDEN if k in EDITABLE), "restart_needed": restart_needed(vals)}


def _clean(changes):
    out = {}
    for k, v in (changes or {}).items():
        if k not in EDITABLE:
            raise Msg("err.env_key", "This value cannot be changed here: {name}", name=k)
        if k == SECRET and v is None:
            continue                                   # "unchanged": the page never sees the token
        out[k] = "" if v is None else str(v).strip()
    return out


def _port(v):
    try:
        p = int(v)
    except (TypeError, ValueError):
        return None
    return p if 1024 <= p <= 65535 else None


def _port_free(p):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _program_problem(p):
    if not p:
        return None                                    # empty: the studio searches itself
    if p.startswith("\\\\") or p.startswith("//"):
        return "env.err_unc"
    if not os.path.isfile(p):
        return "env.err_missing"
    try:
        r = subprocess.run([p, "-version"], capture_output=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return "env.err_program"
    return None if r.returncode == 0 else "env.err_program"


def _orphans(new_out):
    """Library items whose file is in the current output folder but not in the new one."""
    import create
    old = C.OUT
    new = os.path.realpath(new_out or os.path.join(C.COMFY, "output"))
    if os.path.normcase(old) == os.path.normcase(new):
        return 0
    return sum(1 for it in list(create.LIB["items"]) if it.get("file")
               and os.path.isfile(os.path.join(old, it["file"])) and not os.path.isfile(os.path.join(new, it["file"])))


def _listens_outside(args):
    a = C.split_args(args)
    if "--listen" not in a:
        return False
    i = a.index("--listen")
    val = a[i + 1] if i + 1 < len(a) and not a[i + 1].startswith("--") else "0.0.0.0"
    return val not in ("127.0.0.1", "localhost")


def _mask(k, v):
    return ("●" * 8 if v else "") if k == SECRET else v


def preview(base, changes):
    raw = _raw()
    if raw is None:
        raise Msg("err.env_missing", "There is no .env file yet: run the installer")
    if base != _base(raw):
        raise Msg("err.env_changed", "The .env file was changed meanwhile: reload the page")
    ch = _clean(changes)
    cur = _values()
    ch = {k: v for k, v in ch.items() if v != cur.get(k, "")}
    new = {**cur, **ch}
    errors = {}
    own = {C.CFG.get_int("STUDIO_PORT", 8190), int(C.SRV["port"])}
    for k in ("STUDIO_PORT", "COMFYUI_PORT"):
        if k in ch:
            p = _port(ch[k])
            if p is None:
                errors[k] = {"key": "env.err_port", "params": {}}
            elif p not in own and not _port_free(p):
                errors[k] = {"key": "env.err_port_busy", "params": {"port": p}}
    if "COMFYUI_PORT" not in errors and new.get("STUDIO_PORT") and new.get("STUDIO_PORT") == new.get("COMFYUI_PORT"):
        errors["COMFYUI_PORT"] = {"key": "env.err_port_same", "params": {}}
    if "COMFYUI_MANAGED" in ch and ch["COMFYUI_MANAGED"] not in ("true", "false"):
        errors["COMFYUI_MANAGED"] = {"key": "env.err_bool", "params": {}}
    for k in ("STUDIO_OUTPUT_DIR", "HF_HOME"):
        if ch.get(k) and not os.path.isdir(ch[k]):
            errors[k] = {"key": "env.err_dir", "params": {}}
    if ch.get("MUSIC_STUDIO_DB") and not os.path.isfile(ch["MUSIC_STUDIO_DB"]):
        errors["MUSIC_STUDIO_DB"] = {"key": "env.err_file", "params": {}}
    for k in ("MODEL_SEARCH_PATHS", "FACESWAP_MODEL_DIRS"):
        if ch.get(k):
            bad = [d for d in envfile.parse_search_paths(ch[k]) if not os.path.isdir(d)]
            if bad:
                errors[k] = {"key": "env.err_dirs", "params": {"paths": ", ".join(bad)}}
    for k in ("FFMPEG_PATH", "FFPROBE_PATH"):
        if k in ch:
            prob = _program_problem(ch[k])
            if prob:
                errors[k] = {"key": prob, "params": {}}
    rows = []
    for k, v in ch.items():
        notes = []
        if k in config.OVERRIDDEN:
            notes.append({"key": "env.note_overridden", "params": {}})
        if k == "STUDIO_PORT" and k not in errors:
            notes.append({"key": "env.note_address", "params": {"url": "http://127.0.0.1:%s" % v}})
        if k == "STUDIO_OUTPUT_DIR" and k not in errors:
            n = _orphans(v)
            if n:
                notes.append({"key": "env.note_orphans", "params": {"n": n}})
        if k == "MODEL_SEARCH_PATHS" and k not in errors:
            notes.append({"key": "env.note_yaml", "params": {}})
        if k == "COMFYUI_EXTRA_ARGS" and _listens_outside(v):
            notes.append({"key": "env.note_listen", "params": {}})
        rows.append({"key": k, "old": _mask(k, cur.get(k, "")), "new": _mask(k, v), "notes": notes})
    return {"rows": rows, "errors": errors, "changes": ch}


def save(base, changes):
    pv = preview(base, changes)
    if pv["errors"]:
        raise Msg("err.env_invalid", "Some values are not valid")
    yaml = None
    if pv["changes"]:
        cur = _values()
        envfile.write_env_file(path(), pv["changes"], installer_version=cur.get("INSTALLER_VERSION") or "1.0.0")
        if "MODEL_SEARCH_PATHS" in pv["changes"]:
            from installer import models as M
            try:
                yaml = M.sync_extra_model_paths(cur.get("COMFYUI_DIR") or C.COMFY,
                                                envfile.parse_search_paths(pv["changes"]["MODEL_SEARCH_PATHS"]))
            except (OSError, ValueError) as e:       # the .env is written already: report, never undo
                yaml = {"ok": False, "error": str(e)}
    return {"saved": bool(pv["changes"]), "yaml": yaml, **load()}
