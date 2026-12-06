"""Studio trash: files the settings page cleans up wait here, restorable, until the trash expiry (settings trash_days).
Not the Windows recycle bin: the studio also runs as SYSTEM (autostart), whose recycle bin the user never sees."""
import json, os, shutil, threading, time, uuid

import common as C

DIR = os.path.join(C.HERE, "trash")
INDEX = os.path.join(DIR, "index.json")
LK = threading.RLock()


def _load():
    """The index as a list; None when the file is damaged."""
    try:
        with open(INDEX, encoding="utf8") as fh:
            d = json.load(fh)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    return d if isinstance(d, list) else None


def _save(items):
    os.makedirs(DIR, exist_ok=True)
    tmp = INDEX + ".tmp"
    with open(tmp, "w", encoding="utf8") as fh:
        json.dump(items, fh, indent=1)
    os.replace(tmp, INDEX)


def file_of(e):
    return os.path.join(DIR, "%s_%s" % (e["id"], e["name"]))


def entries():
    with LK:
        return _load() or []


def holds(name):
    return any(e["name"] == name for e in entries())


def move(plan_entries):
    """Move cleanup-plan entries into the trash. -> {moved: [ids], failed: [paths]}"""
    moved, failed = [], []
    with LK:
        items = _load() or []
        os.makedirs(DIR, exist_ok=True)
        for e in plan_entries:
            src = e["path"]
            name = os.path.basename(src)
            tid = uuid.uuid4().hex[:10]
            try:
                shutil.move(src, os.path.join(DIR, "%s_%s" % (tid, name)))
            except OSError:
                failed.append(src)
                continue
            items.append({"id": tid, "orig": src, "name": name, "size": int(e.get("size") or 0), "rule": e.get("rule", ""),
                          "trashed": time.time()})
            moved.append(tid)
        _save(items)
    return {"moved": moved, "failed": failed}


def restore(ids):
    """Put entries back where they came from; never overwrites. -> {restored, conflict, failed}"""
    ids = set(ids or [])
    res = {"restored": [], "conflict": [], "failed": []}
    with LK:
        keep = []
        for e in _load() or []:
            if e["id"] not in ids:
                keep.append(e)
            elif not e.get("orig"):
                res["failed"].append(e["id"])
                keep.append(e)
            elif os.path.exists(e["orig"]):
                res["conflict"].append(e["id"])
                keep.append(e)
            else:
                try:
                    os.makedirs(os.path.dirname(e["orig"]), exist_ok=True)
                    shutil.move(file_of(e), e["orig"])
                    res["restored"].append(e["id"])
                    # A fresh grace period, else the next start-up deletes it for good. Deliberate also for u_/a_ uploads,
                    # whose mtime keys the derived helper files: one recompute is cheaper than losing the upload.
                    try:
                        os.utime(e["orig"], None)
                    except OSError:
                        pass
                except OSError:
                    res["failed"].append(e["id"])
                    keep.append(e)
        _save(keep)
    return res


def forget(tid):
    with LK:
        _save([e for e in _load() or [] if e["id"] != tid])


def empty(ids=None):
    """Delete for good: all entries, or those in `ids`. -> how many."""
    n = 0
    with LK:
        keep = []
        for e in _load() or []:
            if ids is not None and e["id"] not in ids:
                keep.append(e)
                continue
            try:
                os.remove(file_of(e))
            except FileNotFoundError:
                pass
            except OSError:
                keep.append(e)
                continue
            n += 1
        _save(keep)
    return n


def repair():
    """Start-up: rebuild a damaged index from the files, adopt files without an entry, drop entries without a file."""
    with LK:
        if not os.path.isdir(DIR):
            return
        items = [e for e in (_load() or []) if os.path.isfile(file_of(e))]
        known = {os.path.basename(file_of(e)) for e in items}
        for n in os.listdir(DIR):
            p = os.path.join(DIR, n)
            if n.startswith("index.json") or n in known or "_" not in n or not os.path.isfile(p):
                continue
            tid, name = n.split("_", 1)
            items.append({"id": tid, "orig": "", "name": name, "size": os.path.getsize(p), "rule": "", "trashed": os.path.getmtime(p)})
        _save(items)


def summary():
    items = entries()
    return {"items": [{k: e[k] for k in ("id", "name", "size", "rule", "trashed")} | {"restorable": bool(e.get("orig"))}
                      for e in sorted(items, key=lambda e: -e["trashed"])],
            "count": len(items), "mb": round(sum(e["size"] for e in items) / 2 ** 20, 1)}
