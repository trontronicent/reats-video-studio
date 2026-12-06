"""Central .env loader and configuration helper for Reat's Video Studio.

Zero external dependencies. Loads video_studio/.env (or parent/.env as fallback)
into os.environ using setdefault so explicit process environment overrides always win.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# Make installer.envfile importable without requiring it to be installed as a package
try:
    from installer.envfile import parse_search_paths, read_env_file
except Exception:
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from installer.envfile import parse_search_paths, read_env_file

_LOADED = False
ENV_PATH = ""
LOADED: dict[str, str] = {}       # the .env values as read at start-up (the settings page compares them with the file)
OVERRIDDEN: set[str] = set()      # keys a real environment variable overrides: the .env value has no effect


def locate_env_file() -> str:
    """Return the active .env path (video_studio/.env preferred, then parent/.env)."""
    for cand in (os.path.join(HERE, ".env"), os.path.join(ROOT, ".env")):
        if os.path.isfile(cand):
            return cand
    return os.path.join(HERE, ".env")


def load_env(force: bool = False) -> str:
    global _LOADED, ENV_PATH
    if _LOADED and not force:
        return ENV_PATH
    ENV_PATH = locate_env_file()
    vals, _warns, existed = read_env_file(ENV_PATH)
    LOADED.clear()
    OVERRIDDEN.clear()
    if existed:
        LOADED.update(vals)
        for k, v in vals.items():
            if v != "":
                if k in os.environ and os.environ[k] != v:
                    OVERRIDDEN.add(k)
                try:
                    os.environ.setdefault(k, v)
                except (ValueError, OSError):
                    pass                            # a broken line must never stop the studio from starting
        # Bridge STUDIO_FLUX_PYTHON <-> VIDEO_STUDIO_FLUX_PYTHON for compatibility
        if vals.get("STUDIO_FLUX_PYTHON"):
            os.environ.setdefault("VIDEO_STUDIO_FLUX_PYTHON", vals["STUDIO_FLUX_PYTHON"])
    _LOADED = True
    return ENV_PATH


def get_str(key: str, default: str = "") -> str:
    load_env()
    val = os.environ.get(key, "").strip()
    return val if val else default


def get_int(key: str, default: int) -> int:
    raw = get_str(key, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def get_bool(key: str, default: bool = False) -> bool:
    raw = get_str(key, "").lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def get_model_search_paths() -> list[str]:
    load_env()
    return parse_search_paths(os.environ.get("MODEL_SEARCH_PATHS", ""))


# Auto-load on first import
load_env()
