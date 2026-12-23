"""A copy of the libraries, projects and drafts before a new version touches them for the first time (no media files).

backups/last_version names the version that started last. It only moves on once the copy is complete, so a failed copy
is tried again at the next start."""
import glob
import os
import re
import shutil
import time

import common as C

KEEP = 5
FILES = ("library.json", "image_library.json", "audio_library.json", "poses.json", "settings.json")
PATTERNS = ("editor_projects/*.json", "drafts/*.json", "drafts/history/*.json", "drafts/named/*.json",
            "results/run_*.json")            # (the measured limits of the Limit Tester)
NAME = re.compile(r"(?:unknown|\d[0-9A-Za-z.]{0,20})_(\d{8}-\d{6})(?:_\d+)?")


def _sources(root):
    out = [f for f in FILES if os.path.isfile(os.path.join(root, f))]
    for p in PATTERNS:
        out += [os.path.relpath(f, root) for f in sorted(glob.glob(os.path.join(glob.escape(root), *p.split("/"))))]
    return out


def _has_data(root):
    return any(os.path.isfile(os.path.join(root, f)) for f in FILES[:4] + (os.path.join("drafts", "current.json"),)) \
        or any(glob.glob(os.path.join(glob.escape(root), *p.split("/"))) for p in (PATTERNS[0], PATTERNS[-1]))


def _last(folder):
    try:
        with open(os.path.join(folder, "last_version"), encoding="utf8") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ""


def _copy(src, dst):
    """A virus scanner or backup program may hold a file for a moment."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    for n in range(4):
        try:
            shutil.copy2(src, dst)
            return
        except FileNotFoundError:            # a history entry that was just cleaned up
            return
        except OSError:
            if n == 3:
                raise
            time.sleep(0.2)


def _prune(folder):
    """Only this module's own copies, oldest first. A failure here is no reason to give up the new copy."""
    try:
        own = sorted((m.group(1), n) for n in os.listdir(folder) for m in [NAME.fullmatch(n)] if m)
    except OSError as e:
        C.log("backup: old copies not tidied up (%s)" % e)
        return
    for _, n in own[:-KEEP]:
        shutil.rmtree(os.path.join(folder, n), ignore_errors=True)


def before_update(version, root=None, now=None):
    """Copy the data when `version` starts for the first time. Returns the new folder or "". Never raises."""
    root = root or C.HERE
    folder = os.path.join(root, "backups")
    tmp, dst = os.path.join(folder, "copying.tmp"), ""
    try:
        last = _last(folder)
        if not version or last == version:
            return ""
        os.makedirs(folder, exist_ok=True)
        label = last if re.fullmatch(r"\d[0-9A-Za-z.]{0,20}", last) else "unknown"
        if _has_data(root):
            shutil.rmtree(tmp, ignore_errors=True)
            for rel in _sources(root):
                _copy(os.path.join(root, rel), os.path.join(tmp, rel))
            # copied back together with the data after going back: the next update is then a first start again
            os.makedirs(os.path.join(tmp, "backups"), exist_ok=True)
            with open(os.path.join(tmp, "backups", "last_version"), "w", encoding="utf8") as f:
                f.write(label)
            base = dst = os.path.join(folder, "%s_%s" % (label, time.strftime("%Y%m%d-%H%M%S", time.localtime(now))))
            n = 1
            while os.path.exists(dst):
                n += 1
                dst = "%s_%d" % (base, n)
            os.replace(tmp, dst)
        with open(os.path.join(folder, "last_version"), "w", encoding="utf8") as f:
            f.write(version)
        _prune(folder)
        if dst:
            C.log("backup: libraries and projects copied to %s" % dst)
        return dst
    except OSError as e:
        for d in (tmp, dst):                 # without the marker the next start copies again: never pile up copies
            if d:
                shutil.rmtree(d, ignore_errors=True)
        C.log("backup before the update failed: %s" % e)
        C.record_error("library", {"key": "err.backup_failed", "text": "The copy of your libraries before the update failed. It is tried again at the next start.",
                                   "params": {}, "detail": str(e), "category": "app"})
        return ""
