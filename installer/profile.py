"""Portable, secret-free install profiles for headless / Colab re-runs."""
from __future__ import annotations

import base64
import json
import os
from typing import Any
import zlib

from installer import envfile

PROFILE_VERSION = 1
TOKEN_PREFIX = "vs1:"

_PROFILE_KEYS = (
    "mode",
    "venv_action",
    "venv_dir",
    "python_path",
    "venv_readonly",
    "recreate_venv",
    "reinstall_torch",
    "install_image_faceswap_pkgs",
    "comfy_action",
    "comfy_dir",
    "comfy_port",
    "comfy_extra_args",
    "install_custom_nodes",
    "model_search_paths",
    "download_models",
    "hf_home",
    "output_dir",
    "studio_port",
    "ffmpeg_path",
    "ffprobe_path",
    "cuda_wheel",
    "cleanup",
    "lang",
)

_SECRET_KEYS = ("hf_token", "clear_hf_token")


def sanitize_profile(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of cfg with only portable install fields and no secrets."""
    if not isinstance(cfg, dict):
        raise ValueError("Install profile must be a JSON object")
    out: dict[str, Any] = {}
    for k in _PROFILE_KEYS:
        if k in cfg and cfg[k] is not None:
            out[k] = cfg[k]
    for s in _SECRET_KEYS:
        out.pop(s, None)
    return out


def encode_profile(cfg: dict[str, Any]) -> str:
    """Encode a sanitized install profile into a compact single-line vs1: token."""
    payload = {"v": PROFILE_VERSION, "cfg": sanitize_profile(cfg)}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    comp = zlib.compress(raw, level=9)
    return TOKEN_PREFIX + base64.urlsafe_b64encode(comp).decode("ascii").rstrip("=")


def decode_profile(spec: str) -> dict[str, Any]:
    """Decode a vs1: token, raw JSON string, or path to a profile file."""
    text = (spec or "").strip()
    if not text:
        raise ValueError("Empty install profile")

    if not text.startswith(TOKEN_PREFIX) and not text.startswith("{") and os.path.isfile(text):
        with open(text, "r", encoding="utf-8") as fh:
            text = fh.read().strip()

    if text.startswith(TOKEN_PREFIX):
        b64 = text[len(TOKEN_PREFIX):].strip()
        pad = "=" * (-len(b64) % 4)
        try:
            raw_bytes = zlib.decompress(base64.urlsafe_b64decode(b64 + pad))
            obj = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Invalid vs1 profile token: {exc}") from exc
    elif text.startswith("{"):
        try:
            obj = json.loads(text)
        except Exception as exc:
            raise ValueError(f"Invalid JSON profile: {exc}") from exc
    else:
        raise ValueError("Profile must be a 'vs1:...' token, a JSON object, or an existing file path")

    if not isinstance(obj, dict):
        raise ValueError("Profile payload must be a JSON object")
    if "cfg" in obj and isinstance(obj["cfg"], dict):
        ver = obj.get("v", PROFILE_VERSION)
        if ver != PROFILE_VERSION:
            raise ValueError(f"Unsupported profile version: {ver}")
        return sanitize_profile(obj["cfg"])
    return sanitize_profile(obj)


def save_profile(path: str, cfg: dict[str, Any]) -> None:
    """Persist a sanitized install profile atomically to JSON."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {"v": PROFILE_VERSION, "cfg": sanitize_profile(cfg)}
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_saved_profile(path: str) -> dict[str, Any] | None:
    """Load a previously saved JSON profile if present and valid."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return decode_profile(fh.read())
    except Exception:
        return None


def prepare_headless_cfg(cfg: dict[str, Any], env_path: str) -> dict[str, Any]:
    """Fill runtime-only secrets (HF_TOKEN) from environment or existing .env."""
    out = sanitize_profile(cfg)
    env_token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    if env_token:
        out["hf_token"] = env_token
        return out
    if os.path.isfile(env_path):
        existing, _, _ = envfile.read_env_file(env_path)
        saved = (existing.get("HF_TOKEN") or "").strip()
        if saved:
            out["hf_token"] = saved
    return out
