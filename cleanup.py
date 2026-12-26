"""What the automatic cleanup removes, as one plan. The start-up executes it (for good, as always); the settings page
shows the difference between the plan for the new values and the plan for the current ones, and moves exactly those
files into the studio trash once the user confirms."""
import glob, hashlib, os, time

import common as C
import drafts
import editor_proxy
import libstore
import settings
import trash

RULES = ("history", "uploads", "input", "proxy", "trash")


def _entry(path, rule):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"path": path, "rule": rule, "size": st.st_size, "mtime": st.st_mtime}


def _older(e, days, now):
    return e is not None and not settings.never(days) and now - e["mtime"] > days * 86400


def _history(keep):
    files = sorted(glob.glob(os.path.join(drafts.HIST, "*.json")))
    if settings.never(keep):                          # keep every entry
        return files, []
    return files[-keep:], files[:-keep]


def _reference_blob(history_files):
    """Everything that may name an upload, as one text. None when that is not known for sure: a library could not be
    read or lies next to its replacement as a damaged copy, whose uploads the user may still want back."""
    libs = [os.path.join(C.HERE, n) for n in ("library.json", "image_library.json", "audio_library.json", "poses.json")]
    if any(libstore.blocked(f) or libstore.damaged_copies(f) for f in libs):
        return None
    blob = []
    for f in [drafts.CUR, *libs] \
            + history_files + glob.glob(os.path.join(drafts.NAMED, "*.json")) + glob.glob(os.path.join(C.HERE, "editor_projects", "*.json")):
        try:
            with open(f, encoding="utf8", errors="replace") as fh:
                blob.append(fh.read())
        except FileNotFoundError:
            pass
        except OSError:
            return None
    return "\n".join(blob)


def plan(values=None, now=None, rules=RULES):
    v = settings.merged(values) if values else settings.limits()
    now = now or time.time()
    out = []
    kept, dropped = _history(v["history_keep"])
    if "history" in rules:
        out += [e for e in (_entry(f, "history") for f in dropped) if e]
    if "uploads" in rules:
        blob = _reference_blob(kept)
        for f in glob.glob(os.path.join(drafts.IMG, "u_*")) + glob.glob(os.path.join(drafts.AUD, "a_*")):
            e = _entry(f, "uploads")
            if blob is not None and os.path.basename(f) not in blob and _older(e, v["uploads_days"], now):
                out.append(e)
    if "input" in rules:
        out += [e for e in (_entry(f, "input") for f in drafts.studio_input_files()) if _older(e, v["input_days"], now)]
    if "proxy" in rules:
        try:
            names = os.listdir(editor_proxy.folder())
        except OSError:
            names = []
        for n in names:
            e = _entry(os.path.join(editor_proxy.folder(), n), "proxy")
            if e and (n.endswith(".part") or _older(e, v["proxy_days"], now)):
                out.append(e)
    if "trash" in rules and not settings.never(v["trash_days"]):
        for t in trash.entries():
            if now - t["trashed"] > v["trash_days"] * 86400:
                out.append({"path": trash.file_of(t), "rule": "trash", "size": t["size"], "mtime": t["trashed"],
                            "trash_id": t["id"], "name": t["name"]})
    return out


def preview(values, now=None):
    """Only what the new values would remove and the current ones would not."""
    now = now or time.time()
    cur = {os.path.normcase(e["path"]) for e in plan(None, now)}
    return [e for e in plan(values, now) if os.path.normcase(e["path"]) not in cur]


def signature(entries):
    return hashlib.sha1("\n".join(sorted(os.path.normcase(e["path"]) for e in entries)).encode("utf8")).hexdigest()


def summary(entries):
    rules = {}
    for e in entries:
        r = rules.setdefault(e["rule"], {"count": 0, "bytes": 0, "examples": []})
        r["count"] += 1
        r["bytes"] += e["size"]
        if len(r["examples"]) < 5:
            r["examples"].append(e.get("name") or os.path.basename(e["path"]))
    for r in rules.values():
        r["mb"] = round(r.pop("bytes") / 2 ** 20, 1)
    return {"rules": rules, "count": len(entries), "mb": round(sum(e["size"] for e in entries) / 2 ** 20, 1),
            "expect": signature(entries)}


def execute(entries):
    """Delete for good (start-up). -> how many are gone."""
    n = 0
    for e in entries:
        try:
            os.remove(e["path"])
        except FileNotFoundError:
            pass
        except OSError:
            continue
        n += 1
        if e.get("trash_id"):
            trash.forget(e["trash_id"])
    return n


def apply(entries):
    """Settings page: into the studio trash; entries already in the trash are deleted for good."""
    gone = [e for e in entries if e["rule"] == "trash"]
    res = trash.move([e for e in entries if e["rule"] != "trash"])
    return {"trashed": len(res["moved"]), "deleted": execute(gone), "failed": res["failed"]}


def restore(ids):
    """trash.restore, but history entries only while they fit into history_keep: a restored entry is the oldest one, so
    the next snapshot() would cut it again, for good. Those stay in the trash and are reported in history_full."""
    ids = [i for i in ids if isinstance(i, str)]
    hist = [e["id"] for e in trash.summary()["items"] if e["id"] in ids and e.get("rule") == "history"]
    blocked = []
    keep = settings.limits()["history_keep"]
    if hist and not settings.never(keep) and len(glob.glob(os.path.join(drafts.HIST, "*.json"))) + len(hist) > keep:
        blocked = hist
    res = trash.restore([i for i in ids if i not in blocked])
    res["history_full"] = blocked
    return res


def busy():
    import create, editor_export, image_gen, video_import
    jobs = list(create.JOBS) + list(image_gen.IMG_JOBS) + list(editor_export.JOBS) + list(video_import.JOBS) \
        + list(editor_proxy.JOBS.values())
    return C.BUSY.get("owner") is not None or any(j.get("status") in ("queued", "running") for j in jobs)


def save_settings(body):
    values = body.get("values") if isinstance(body.get("values"), dict) else {}
    errs = settings.validate(values)
    if errs:
        return 400, {"key": "err.settings_invalid", "error": "Some settings are not valid", "params": {}, "errors": errs}
    entries = preview(values)
    result = {"trashed": 0, "deleted": 0, "failed": []}
    if entries:
        if busy():
            return 409, {"key": "err.settings_busy", "error": "A job is running or waiting", "params": {}, "busy": True}
        if not body.get("confirm") or body.get("expect") != signature(entries):
            return 409, {"key": "err.settings_confirm", "error": "Please confirm", "params": {}, "preview": summary(entries)}
        result = apply(entries)
    return 200, {"values": settings.save(values), "result": result}
