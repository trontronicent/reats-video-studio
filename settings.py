"""Cleanup thresholds the user can change on the settings page, kept in settings.json next to the studio."""
import json, os, threading

import common as C
from common import Msg

FILE = os.path.join(C.HERE, "settings.json")
LK = threading.Lock()
# key: (default, min, max)
SCHEMA = {
    "uploads_days": (14, 1, 365),     # unused uploaded images / audio (drafts/images, drafts/audio)
    "input_days": (7, 1, 365),        # the studio's helper files in ComfyUI's input folder
    "history_keep": (60, 5, 500),     # autosave history entries of the Create form
    "proxy_days": (30, 1, 365),       # editor proxies nobody asked for
    "trash_days": (14, 1, 365),       # studio trash entries
}
STATE = {"broken": False}


def defaults():
    return {k: v[0] for k, v in SCHEMA.items()}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _read():
    try:
        with open(FILE, encoding="utf8") as fh:
            d = json.load(fh)
    except FileNotFoundError:
        STATE["broken"] = False
        return {}
    except (OSError, ValueError):
        STATE["broken"] = True
        return {}
    STATE["broken"] = not isinstance(d, dict)
    return d if isinstance(d, dict) else {}


def current():
    d, out = _read(), defaults()
    for k, (_, lo, hi) in SCHEMA.items():
        v = d.get(k)
        if _is_int(v) and lo <= v <= hi:
            out[k] = v
    return out


def get(key):
    return current()[key]


def schema():
    return {k: {"default": d, "min": lo, "max": hi} for k, (d, lo, hi) in SCHEMA.items()}


def validate(values):
    """{key: {"key": i18n key, "params": {...}}} for every bad value; {} when all are fine."""
    if not isinstance(values, dict):
        return {"_": {"key": "set.err_int", "params": {}}}
    errs = {}
    for k, v in values.items():
        if k not in SCHEMA:
            errs[k] = {"key": "set.err_unknown", "params": {}}
        elif not _is_int(v):
            errs[k] = {"key": "set.err_int", "params": {}}
        elif not SCHEMA[k][1] <= v <= SCHEMA[k][2]:
            errs[k] = {"key": "set.err_range", "params": {"min": SCHEMA[k][1], "max": SCHEMA[k][2]}}
    return errs


def merged(values=None):
    """The current values with `values` (already validated) laid over them."""
    out = current()
    out.update({k: v for k, v in (values or {}).items() if k in SCHEMA})
    return out


def save(values):
    if validate(values):
        raise Msg("err.settings_invalid", "Some settings are not valid")
    full = merged(values)
    with LK:
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf8") as fh:
            json.dump(full, fh, indent=1)
        os.replace(tmp, FILE)
    STATE["broken"] = False
    return full
