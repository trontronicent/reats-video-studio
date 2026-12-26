"""Reading and writing the JSON libraries (videos, images, audio, poses) so that a bad moment never costs the library.

A damaged file is moved aside (<name>.damaged-<date>) before anything new is written. A file that exists but cannot be
read right now (locked by a backup or virus scanner) is "blocked": nothing is written over it until it can be read."""
import glob
import json
import os
import time

import common as C

BLOCKED = set()                      # files that exist but could not be read


def blocked(path):
    return path in BLOCKED


def damaged_copies(path):
    return sorted(glob.glob(glob.escape(path) + ".damaged-*"))


def _report(key, text, path, detail, **params):
    name = os.path.basename(path)
    C.log("%s: %s (%s)" % (name, text.format(name=name, **params), detail))
    C.record_error("library", {"key": key, "text": text, "params": {"name": name, **params}, "detail": str(detail), "category": "app"})


def _block(path, err):
    if path not in BLOCKED:
        BLOCKED.add(path)
        _report("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.", path, err)


def _set_aside(path, err):
    base = dst = "%s.damaged-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = "%s_%d" % (base, n)
    try:
        os.replace(path, dst)
    except OSError as e:
        _block(path, e)
        return
    BLOCKED.discard(path)
    _report("err.lib_damaged", "{name} was damaged. It was kept as {copy} and a new, empty library was started.", path, err,
            copy=os.path.basename(dst))


def read(path, kinds, tries=5):
    """The parsed file, or None when it is missing, damaged (then moved aside) or unreadable (then blocked)."""
    err = None
    for n in range(tries):
        if n:
            time.sleep(0.2)
        try:
            with open(path, encoding="utf8") as f:
                data = json.load(f)
        except FileNotFoundError:
            BLOCKED.discard(path)
            return None
        except ValueError as e:                       # not JSON or not UTF-8
            return _set_aside(path, e)
        except OSError as e:
            err = e
            continue
        if not isinstance(data, kinds):
            return _set_aside(path, "unexpected content: %s" % type(data).__name__)
        BLOCKED.discard(path)
        return data
    return _block(path, err)


def write(path, data, indent=1, tries=5):
    """Complete on disk before it replaces the old file, so a power cut leaves the old or the new one, never half of it.
    Windows refuses to replace a file that a virus scanner or backup program holds: tried again, as in read()."""
    tmp = path + ".tmp"
    for n in range(tries):
        try:
            with open(tmp, "w", encoding="utf8") as f:
                json.dump(data, f, indent=indent, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(0.2)


def merged(disk, mine):
    """Items of a file that is readable again, plus those added while it was not."""
    have = {i.get("id") for i in disk}
    return disk + [i for i in mine if i.get("id") not in have]
