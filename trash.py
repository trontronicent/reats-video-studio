"""Studio trash: files the settings page cleans up wait here, restorable, until the trash expiry (settings trash_days).
Not the Windows recycle bin: the studio also runs as SYSTEM (autostart), whose recycle bin the user never sees."""
import json, os, re, shutil, threading, time, uuid

import common as C
import libstore

DIR = os.path.join(C.HERE, "trash")
INDEX = os.path.join(DIR, "index.json")
LK = threading.RLock()


def _valid(e):
    return isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("id", "name", "orig")) \
        and all(isinstance(e.get(k), (int, float)) for k in ("size", "trashed"))


def _load(tries=3):
    """The index as a list. ValueError when it is damaged, OSError when it cannot be read right now."""
    for n in range(tries):
        try:
            with open(INDEX, encoding="utf8") as fh:
                d = json.load(fh)
            break
        except FileNotFoundError:
            return []
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(0.2)
    if not isinstance(d, list) or not all(_valid(e) for e in d):
        raise ValueError("unexpected content")
    return d


def _items():
    """The index for everything that writes it afterwards: a damaged one is rebuilt first, and an unreadable one stops the
    caller before it touches a file, or the places the files came from would be written over."""
    try:
        return _load()
    except ValueError as e:
        return _rebuild(e)
    except OSError as e:
        C.log("trash: index cannot be read (%s)" % e)
        raise C.Msg("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.", name="trash/index.json")


def _rebuild(err):
    """A new index from what is still legible in the damaged one (kept as index.json.damaged-<date>) and the files."""
    try:
        with open(INDEX, encoding="utf8", errors="replace") as fh:
            text = fh.read()
        kept = "%s.damaged-%s-%s" % (INDEX, time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:4])
        shutil.copyfile(INDEX, kept)
        items, seen = [], set()
        for m in re.finditer(r"\{[^{}]*\}", text):
            try:
                e = json.loads(m.group())
            except ValueError:
                continue
            if _valid(e) and e["id"] not in seen:
                seen.add(e["id"])
                items.append(e)
        items = _adopt(items)
        _save(items)
    except OSError as e:
        C.log("trash: damaged index cannot be rebuilt (%s)" % e)
        raise C.Msg("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.", name="trash/index.json")
    C.log("trash: index was damaged (%s), kept as %s; %d of %d files can still be restored"
          % (err, os.path.basename(kept), sum(1 for e in items if e["orig"]), len(items)))
    return items


def _adopt(items):
    """Drop entries without a file and take in files without an entry. Their time in the trash starts now: the date of the
    file is the one from before it was moved here, and going by that would delete it at once."""
    items = [e for e in items if os.path.isfile(file_of(e))]
    known = {os.path.basename(file_of(e)) for e in items}
    for n in os.listdir(DIR):
        p = os.path.join(DIR, n)
        if n.startswith("index.json") or n in known or "_" not in n or not os.path.isfile(p):
            continue
        tid, name = n.split("_", 1)
        items.append({"id": tid, "orig": "", "name": name, "size": os.path.getsize(p), "rule": "", "trashed": time.time()})
    return items


def _save(items):
    os.makedirs(DIR, exist_ok=True)
    libstore.write(INDEX, items)


def _save_after(items):
    """After the files are already moved or deleted: a failure here only leaves entries without a file, which repair() drops."""
    try:
        _save(items)
    except OSError as e:
        C.log("trash: index not updated (%s)" % e)


def file_of(e):
    return os.path.join(DIR, "%s_%s" % (e["id"], e["name"]))


def entries():
    """What is in the trash; empty while the index cannot be read."""
    with LK:
        try:
            return _load()
        except (OSError, ValueError):
            return []


def holds(name):
    """Also true while the index cannot be read: the caller forgets things about files that are gone."""
    with LK:
        try:
            return any(e["name"] == name for e in _load())
        except (OSError, ValueError):
            return True


def move(plan_entries):
    """Move cleanup-plan entries into the trash. -> {moved: [ids], failed: [paths]}
    The index is written first: whatever happens in between, no file lies here without the place it came from."""
    with LK:
        items = _items()
        new = [{"id": uuid.uuid4().hex[:10], "orig": e["path"], "name": os.path.basename(e["path"]), "size": int(e.get("size") or 0),
                "rule": e.get("rule", ""), "trashed": time.time()} for e in plan_entries]
        if not new:
            return {"moved": [], "failed": []}
        _save(items + new)
        moved, failed = [], []
        for e in new:
            try:
                shutil.move(e["orig"], file_of(e))
                moved.append(e)
            except OSError:
                failed.append(e["orig"])
                if os.path.exists(e["orig"]):                  # another drive: copied, but the original could not be removed
                    try:
                        os.remove(file_of(e))
                    except OSError:
                        pass
        if failed:
            _save_after(items + moved)
    return {"moved": [e["id"] for e in moved], "failed": failed}


def restore(ids):
    """Put entries back where they came from; never overwrites. -> {restored, conflict, failed}"""
    ids = set(ids or [])
    res = {"restored": [], "conflict": [], "failed": []}
    with LK:
        keep = []
        for e in _items():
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
        _save_after(keep)
    return res


def forget(tid):
    with LK:
        _save_after([e for e in _items() if e["id"] != tid])


def empty(ids=None):
    """Delete for good: all entries, or those in `ids`. -> how many."""
    n = 0
    with LK:
        keep = []
        for e in _items():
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
        _save_after(keep)
    return n


def repair():
    """Start-up: rebuild a damaged index, adopt files without an entry, drop entries without a file."""
    with LK:
        if not os.path.isdir(DIR):
            return
        _save(_adopt(_items()))


def summary():
    with LK:
        items = _items()
    return {"items": [{k: e[k] for k in ("id", "name", "size", "rule", "trashed")} | {"restorable": bool(e.get("orig"))}
                      for e in sorted(items, key=lambda e: -e["trashed"])],
            "count": len(items), "mb": round(sum(e["size"] for e in items) / 2 ** 20, 1)}
