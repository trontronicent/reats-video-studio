"""Zero-dependency, resilient .env parser and atomic writer for Reat's Video Studio Installer.

Features:
- Handles UTF-8 with or without BOM, CRLF/LF, single/double quotes, inline comments.
- Never crashes on malformed lines: collects structured warnings instead.
- Preserves unknown/custom user keys on update.
- Writes atomically (.tmp -> timestamped backup of existing .env -> os.replace).
"""
from __future__ import annotations

import errno
import os
import re
import shutil
import time
from typing import Any

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

SCHEMA_SECTIONS: list[tuple[str, list[str]]] = [
    ("Metadata", ["STUDIO_CONFIG_VERSION", "INSTALLER_VERSION", "STUDIO_LANG"]),
    ("Paths & Runtime", [
        "STUDIO_PYTHON",
        "STUDIO_FLUX_PYTHON",
        "COMFYUI_DIR",
        "COMFYUI_MANAGED",
        "FFMPEG_PATH",
        "FFPROBE_PATH",
    ]),
    ("Network & Ports", [
        "STUDIO_PORT",
        "COMFYUI_PORT",
        "COMFYUI_EXTRA_ARGS",
    ]),
    ("Storage & Output", [
        "STUDIO_OUTPUT_DIR",
    ]),
    ("Model Discovery & HuggingFace", [
        "MODEL_SEARCH_PATHS",
        "FACESWAP_MODEL_DIRS",
        "HF_HOME",
        "HF_TOKEN",
    ]),
]

KNOWN_KEYS = {k for _, keys in SCHEMA_SECTIONS for k in keys}
# Keys earlier templates wrote although nothing read them (the studio always binds to 127.0.0.1, it has no login).
# They are dropped on the next write instead of piling up as "custom" variables.
RETIRED_KEYS = {"STUDIO_HOST", "STUDIO_IMAGE_DIR", "STUDIO_AUDIO_DIR", "STUDIO_DRAFTS_DIR", "STUDIO_EDITOR_DIR"}
SECRET_KEYS = {"HF_TOKEN"}

DEFAULTS: dict[str, str] = {
    "STUDIO_CONFIG_VERSION": "1",
    "INSTALLER_VERSION": "1.0.0",
    "STUDIO_LANG": "en",
    "STUDIO_PYTHON": "",
    "STUDIO_FLUX_PYTHON": "",
    "COMFYUI_DIR": "",
    "COMFYUI_MANAGED": "true",
    "FFMPEG_PATH": "",
    "FFPROBE_PATH": "",
    "STUDIO_PORT": "8190",
    "COMFYUI_PORT": "8189",
    "COMFYUI_EXTRA_ARGS": "",
    "STUDIO_OUTPUT_DIR": "",
    "MODEL_SEARCH_PATHS": "",
    "FACESWAP_MODEL_DIRS": "",
    "HF_HOME": "",
    "HF_TOKEN": "",
}


def _unquote(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        inner = s[1:-1]
        if s[0] == '"':
            # Backslashes are literal: Windows paths (also UNC \\\\server\\share) must read the same in the .bat launchers.
            inner = inner.replace('\\"', '"')
        return inner
    # Strip unquoted inline comment preceded by whitespace
    m = re.search(r"\s+#", s)
    if m:
        s = s[: m.start()].rstrip()
    return s


def _format_value(val: Any) -> str:
    s = "" if val is None else str(val)
    # Remove CR/LF to prevent .env injection / corruption
    s = s.replace("\r", "").replace("\n", "")
    if not s:
        return ""
    needs_quote = any(c in s for c in (" ", "\t", "#", ";", '"', "'")) or s != s.strip()
    if needs_quote:
        escaped = s.replace('"', '\\"')
        return f'"{escaped}"'
    return s


def parse_env_text(text: str) -> tuple[dict[str, str], list[str]]:
    """Parse .env text into (values_dict, warnings_list)."""
    values: dict[str, str] = {}
    warnings: list[str] = []
    text = (text or "").lstrip("\ufeff")
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        if "\x00" in raw_line:
            warnings.append(f"Line {idx}: contains binary data (ignored)")
            continue
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            warnings.append(f"Line {idx}: missing '=' (ignored)")
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not KEY_RE.match(key):
            warnings.append(f"Line {idx}: invalid key '{key[:32]}' (ignored)")
            continue
        values[key] = _unquote(raw_val)
    return values, warnings


def decode_text(raw: bytes) -> str:
    """Text of a config file however a Windows editor saved it: UTF-8 (with or without BOM), UTF-16 or ANSI."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):              # Notepad "Unicode"
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def read_text(path: str) -> str:
    with open(path, "rb") as f:
        return decode_text(f.read()).replace("\r\n", "\n")


def replace_file(path: str, content: str, *, backup: Any = None) -> str:
    """Write content to path atomically; backup(path) runs only once the new text is safely on disk.
    A failure leaves neither a temporary file nor a useless backup behind. Returns the backup path."""
    existed = os.path.isfile(path)
    if existed and not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, "Access is denied (the file is read-only)", path)
    tmp = f"{path}.tmp.{os.getpid()}"
    saved = ""
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if existed and backup:
            saved = backup(path)
        os.replace(tmp, path)
    except BaseException:
        for leftover in (tmp, saved):
            if leftover:
                try:
                    os.remove(leftover)
                except OSError:
                    pass
        raise
    return saved


def read_env_file(path: str) -> tuple[dict[str, str], list[str], bool]:
    """Read an existing .env file. Returns (values, warnings, existed)."""
    if not path or not os.path.isfile(path):
        return {}, [], False
    try:
        vals, warns = parse_env_text(read_text(path))
        return vals, warns, True
    except OSError as e:
        return {}, [f"Could not read {path}: {e}"], False


def parse_search_paths(raw: str) -> list[str]:
    """Split semicolon-separated model search paths (Windows and Linux), deduplicating while preserving order."""
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.split(";"):
        p = part.strip().strip('"').strip("'")
        if not p:
            continue
        norm = os.path.normpath(p)
        key = os.path.normcase(norm)                 # Linux: /Models and /models are two folders
        if key not in seen:
            seen.add(key)
            out.append(norm)
    return out


def format_search_paths(paths: list[str]) -> str:
    clean = parse_search_paths(";".join(paths or []))
    return ";".join(clean)


def mask_secrets(values: dict[str, str]) -> dict[str, str]:
    out = dict(values)
    for k in SECRET_KEYS:
        v = out.get(k, "")
        if v:
            out[k] = (v[:4] + "…" + v[-4:]) if len(v) > 10 else "••••••"
    return out


def backup_env_file(path: str) -> str:
    """Create a timestamped backup of path if it exists. Returns backup path or ''."""
    if not path or not os.path.isfile(path):
        return ""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = f"{path}.bak.{stamp}"
    # Avoid collision if called twice in the same second
    n = 1
    while os.path.exists(bak):
        bak = f"{path}.bak.{stamp}_{n}"
        n += 1
    shutil.copy2(path, bak)
    prune_backups(path)
    return bak


BACKUP_KEEP = 3
_BAK_RE = re.compile(r"\.bak\.\d{8}-\d{6}(_\d+)?")


def prune_backups(path: str, keep: int = BACKUP_KEEP) -> list[str]:
    """Delete all but the newest `keep` timestamped backups of path. Other files (e.g. a hand-made .env.bak) stay."""
    folder, base = os.path.split(os.path.abspath(path))
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    mine = [n for n in names if n.startswith(base) and _BAK_RE.fullmatch(n[len(base):])]
    # newest first: by stamp, then by the collision counter (_1, _2, ...) of the same second
    mine.sort(key=lambda n: (n[len(base) + 5:len(base) + 20], int((n.rsplit("_", 1)[1]) if "_" in n[len(base) + 5:] else 0)),
              reverse=True)
    gone = []
    for n in mine[keep:]:
        try:
            os.remove(os.path.join(folder, n))
            gone.append(n)
        except OSError:
            pass
    return gone


def write_env_file(
    path: str,
    updates: dict[str, Any],
    *,
    installer_version: str = "1.0.0",
    studio_version: str = "",
    preserve_unknown: bool = True,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Atomically write .env file, preserving unknown custom keys and backing up previous .env."""
    existing, warnings, existed = read_env_file(path)
    merged: dict[str, str] = dict(DEFAULTS)
    if existed:
        for k, v in existing.items():
            if k in RETIRED_KEYS:
                continue
            if k in KNOWN_KEYS or preserve_unknown:
                merged[k] = v
    for k, v in (updates or {}).items():
        if not KEY_RE.match(str(k)):
            continue
        merged[str(k)] = "" if v is None else str(v)

    merged["STUDIO_CONFIG_VERSION"] = merged.get("STUDIO_CONFIG_VERSION") or "1"
    merged["INSTALLER_VERSION"] = installer_version

    lines: list[str] = [
        "# =============================================================================",
        "# Reat's Video Studio: Environment Configuration",
        f"# Generated by Reat's Video Studio Installer v{installer_version}"
        + (f" (Studio v{studio_version})" if studio_version else ""),
        f"# Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "# =============================================================================",
        "",
    ]
    for title, keys in SCHEMA_SECTIONS:
        lines.append(f"# --- {title} ---")
        for k in keys:
            lines.append(f"{k}={_format_value(merged.get(k, ''))}")
        lines.append("")

    extras = [k for k in merged.keys() if k not in KNOWN_KEYS]
    if extras:
        lines.append("# --- Custom User Variables (preserved) ---")
        for k in sorted(extras):
            lines.append(f"{k}={_format_value(merged[k])}")
        lines.append("")

    content = "\n".join(lines)
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    backup_path = replace_file(path, content, backup=backup_env_file if create_backup else None)
    return {
        "path": path,
        "backup": backup_path,
        "warnings": warnings,
        "keys_written": len(merged),
    }
