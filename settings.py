"""Cleanup thresholds the user can change on the settings page, kept in settings.json next to the studio."""
import json, os, threading

import common as C
from common import Msg
from installer import cleanup_settings as CS

FILE = os.path.join(C.HERE, CS.FILE_NAME)
LK = threading.Lock()
SCHEMA = CS.SCHEMA                     # key: (default, min, max), shared with the installer
STATE = {"broken": False}


defaults = CS.defaults
schema = CS.schema
never = CS.never                       # 0: the rule deletes nothing (history: keeps every entry)
_is_int = CS.is_int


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
    return CS.clean(_read())


def limits():
    """The values the automatic deletion goes by. A setting that cannot be read deletes nothing: the user may have
    chosen "never", and the defaults would then remove files for good."""
    raw = _read()
    if STATE["broken"]:
        return {k: CS.NEVER for k in SCHEMA}
    return {k: v if k not in raw or CS.in_range(k, raw[k]) else CS.NEVER for k, v in CS.clean(raw).items()}


def get(key):
    return current()[key]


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
        elif not CS.in_range(k, v):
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
