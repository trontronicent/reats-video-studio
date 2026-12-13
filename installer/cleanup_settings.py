"""The cleanup thresholds of the settings page: one schema for the studio (settings.py) and the installer, with no
imports beyond the standard library, so the installer can read and suggest them without loading the studio."""
from __future__ import annotations

import json
import os
from typing import Any

# key: (default, min, max)
SCHEMA = {
    "uploads_days": (14, 1, 365),     # unused uploaded images / audio (drafts/images, drafts/audio)
    "input_days": (7, 1, 365),        # the studio's helper files in ComfyUI's input folder
    "history_keep": (60, 5, 500),     # autosave history entries of the Create form
    "proxy_days": (30, 1, 365),       # editor proxies nobody asked for
    "trash_days": (14, 1, 365),       # studio trash entries
}
FILE_NAME = "settings.json"
NEVER = 0                             # "do not delete automatically" (history_keep: keep every entry)


def is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def in_range(key: str, v: Any, floor_default: bool = False) -> bool:
    """A whole number within the key's range, or NEVER. NEVER deletes nothing, so it is safe even with floor_default."""
    if not is_int(v) or key not in SCHEMA:
        return False
    d, lo, hi = SCHEMA[key]
    return v == NEVER or (d if floor_default else lo) <= v <= hi


def never(v: Any) -> bool:
    return v == NEVER and is_int(v)


def defaults() -> dict[str, int]:
    return {k: v[0] for k, v in SCHEMA.items()}


def schema() -> dict[str, dict[str, int]]:
    return {k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in SCHEMA.items()}


def clean(d: Any) -> dict[str, int]:
    """Defaults with every valid value of `d` laid over them."""
    out = defaults()
    if isinstance(d, dict):
        for k in SCHEMA:
            v = d.get(k)
            if in_range(k, v):
                out[k] = v
    return out


def read_file(studio_dir: str) -> tuple[dict[str, int], bool]:
    """(values, exists) of the studio's settings.json; a broken file counts as existing, so nothing overwrites it
    without the user seeing that it is there."""
    path = os.path.join(studio_dir, FILE_NAME)
    try:
        with open(path, encoding="utf8") as fh:
            d = json.load(fh)
    except FileNotFoundError:
        return defaults(), False
    except (OSError, ValueError):
        return defaults(), True
    return clean(d), True


def errors(values: Any, floor_default: bool = False) -> list[str]:
    """Keys of `values` that are unknown, not whole numbers or out of range. With floor_default, below the default
    counts as out of range too: the installer may only suggest keeping files at least as long as the defaults, because
    the studio deletes for good at start-up and only its settings page previews what a lower value removes."""
    if not isinstance(values, dict):
        return ["_"]
    return [k for k, v in values.items() if not in_range(k, v, floor_default)]
