"""Diagnostics ZIP for bug reports, shared by the studio (settings page) and the installer (stdlib only).

Nothing is sent anywhere: the user downloads the ZIP and decides whether to pass it on. Secrets never go in (the HF
token is only reported as set or not), and the user's home folder is replaced by %USERPROFILE% in every text, so paths
do not reveal the Windows user name. Prompts are not collected on purpose; log lines may still name files.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile
from typing import Any

import platform_compat as PC
from installer import envfile

TAIL_BYTES = 256 * 1024
SECRET_HINT = re.compile(r"(TOKEN|SECRET|PASSWORD|API_KEY|APIKEY)", re.I)

README = """Reat's Video Studio: diagnostics
=================================

Created {created} by the {source}.

This ZIP helps to find the cause of a problem. Nothing was sent anywhere:
you decide whether to pass it on (for example attached to a GitHub issue).

What is inside:
{contents}

What is NOT inside:
- the HuggingFace token or any other secret (only whether one is set)
- prompts, pictures, videos or your library
- your user name: the home folder is written as {home}

Log lines can still contain file names. Open the files and check them
before you share the ZIP if that matters to you.
"""


def _home_variants() -> list[str]:
    home = os.path.expanduser("~")
    if not home or home == "~":
        return []
    out = {home, home.replace("\\", "/"), home.replace("\\", "\\\\"), home.replace("/", "\\")}
    return sorted(out, key=len, reverse=True)


def home_mark() -> str:
    """What the home folder becomes: the Windows variable, or ~ as on a Linux shell."""
    return "%USERPROFILE%" if PC.IS_WIN else "~"


def anonymize(text: str) -> str:
    """The user's home folder (in every spelling a path can take) becomes %USERPROFILE%, case-insensitively."""
    for h in _home_variants():
        text = re.sub(re.escape(h), home_mark(), text, flags=re.I)
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(user) >= 3:            # leftovers such as C:/Users/<name> or /home/<name> in a log line written by another tool
        text = re.sub(r"(?i)([\\/](?:Users|home)[\\/]+)" + re.escape(user) + r"(?=[\\/\"'\s]|$)", r"\1%USERNAME%", text)
    return text


def tail(path: str, max_bytes: int = TAIL_BYTES) -> str:
    """The end of a text file ('' when it cannot be read)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read()
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="replace")
    if size > max_bytes:
        text = "[... only the last %d KB ...]\n" % (max_bytes // 1024) + text.split("\n", 1)[-1]
    return text


def masked_env(path: str) -> str:
    """The .env as written, with every secret value replaced ("<set, hidden>" / "<empty>")."""
    try:
        values, warnings, existed = envfile.read_env_file(path)
    except Exception as e:  # noqa: BLE001 - a diagnostics file must never fail because of a broken .env
        return "# .env could not be read: %s\n" % e
    if not existed:
        return "# no .env file\n"
    lines = []
    for k, v in values.items():
        if k in envfile.SECRET_KEYS or SECRET_HINT.search(k):
            v = "<set, hidden>" if v else "<empty>"
        lines.append("%s=%s" % (k, v))
    for w in warnings:
        lines.append("# warning: %s" % w)
    return "\n".join(lines) + "\n"


def build(parts: dict[str, Any], source: str) -> bytes:
    """ZIP bytes: every part as its own file (dict/list as JSON), all text anonymised, plus a README."""
    files: dict[str, str] = {}
    for name, value in parts.items():
        if value is None or value == "":
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1, default=str)
        files[name] = anonymize(text)
    created = time.strftime("%Y-%m-%d %H:%M:%S")
    contents = "\n".join("- " + n for n in sorted(files))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(created=created, source=source, contents=contents, home=home_mark()))
        for name, text in sorted(files.items()):
            z.writestr(name, text)
    return buf.getvalue()


def filename(prefix: str, version: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z.]+", "", version or "") or "x"
    return "%s-%s-%s.zip" % (prefix, safe, time.strftime("%Y%m%d-%H%M%S"))
