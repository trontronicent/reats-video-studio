"""Import songs from the music generators in ComfyUI (MiniMax Music 3, YuE2, ...) into the audio library: the audio
files below ComfyUI/output/audio.

Nothing there is ever written, moved or deleted: importing copies a file into the audio library
(source "generated"; the same file twice gives the same item)."""
import hashlib, os, threading, time

import audio_library
import common as C
from common import Msg, log

COMFY_AUDIO = os.path.join(C.OUT, "audio")
SCAN_TTL = 20
MAX_IMPORT = 100
LK = threading.RLock()
_scan = {"at": 0.0, "entries": [], "errors": {}}
_dur = {}                                     # (path, mtime_ns) -> seconds


def key_of(path):
    return hashlib.sha1(os.path.normcase(path).encode("utf8")).hexdigest()[:16]


def _entry(path, name, created, caption):
    return {"key": key_of(path), "path": path, "name": name[:80], "created": created, "caption": caption}


def _comfy_label(rel):
    low = rel.lower().replace("\\", "/")
    return "MiniMax Music" if "minimax" in low else "YuE2" if "yue2" in low else "ComfyUI"


def scan_comfy():
    out = []
    for root, _dirs, files in os.walk(COMFY_AUDIO):
        for n in files:
            if os.path.splitext(n)[1].lower() not in audio_library.EXTS:
                continue
            f = os.path.abspath(os.path.join(root, n))
            try:
                created = os.path.getmtime(f)
            except OSError:
                continue
            rel = os.path.relpath(f, COMFY_AUDIO)
            out.append(_entry(f, os.path.splitext(n)[0], created, _comfy_label(rel)))
    return out


def scan(force=False):
    """All songs, newest first. A folder that cannot be read is reported, not fatal."""
    with LK:
        if not force and time.time() - _scan["at"] < SCAN_TTL:
            return _scan
        entries, errors = [], {}
        try:
            entries = scan_comfy()
        except OSError as e:
            errors["comfy"] = str(e)
            log("music import: %s cannot be read: %s" % (COMFY_AUDIO, e))
        entries.sort(key=lambda e: e["created"], reverse=True)
        _scan.update(at=time.time(), entries=entries, errors=errors)
        return _scan


def _duration(path):
    try:
        k = (path, os.stat(path).st_mtime_ns)
        if k not in _dur:
            import drafts
            _dur[k] = drafts._probe_audio(path)["duration"]
        return _dur[k]
    except Exception:
        return None


def _imported():
    """source path -> audio library item id"""
    out = {}
    for it in audio_library.list_all()["items"]:
        p = (it.get("origin") or {}).get("path")
        if p:
            out[os.path.normcase(p)] = it["id"]
    return out


def listing(q="", offset=0, limit=40, force=False):
    s = scan(force)
    words = str(q or "").lower().split()
    hit = [e for e in s["entries"] if all(w in (e["name"] + " " + e["caption"]).lower() for w in words)]
    offset, limit = max(0, int(offset)), max(1, min(100, int(limit)))
    done = _imported()
    items = [{"key": e["key"], "name": e["name"], "caption": e["caption"], "created": e["created"],
              "duration": _duration(e["path"]), "imported": done.get(os.path.normcase(e["path"]))}
             for e in hit[offset:offset + limit]]
    return {"items": items, "total": len(hit), "offset": offset, "errors": s["errors"], "where": COMFY_AUDIO}


def _find(key):
    for force in (False, True):
        e = next((e for e in scan(force)["entries"] if e["key"] == key), None)
        if e:
            return e
    return None


def file_path(key):
    """Audio file behind a listed key (for listening before importing), or None. Only scanned files can be reached."""
    e = _find(str(key or ""))
    return e["path"] if e and os.path.isfile(e["path"]) else None


def import_items(keys):
    """Copy the songs into the audio library -> {items, errors: [{name, error}]}"""
    keys = list(dict.fromkeys(str(k) for k in (keys or [])))
    if not keys:
        raise Msg("err.bad_request", "Missing field: {k}", k="keys")
    if len(keys) > MAX_IMPORT:
        raise Msg("err.music_too_many", "At most {n} songs per import", n=MAX_IMPORT)
    items, errors = [], []
    for k in keys:
        e = _find(k)
        if not e:
            errors.append({"name": k, "error": "not found"})
            continue
        origin = {"generator": e["caption"], "path": e["path"]}
        try:
            items.append(audio_library.add_from_file(e["path"], name=e["name"], source="generated", origin=origin))
        except (Msg, OSError) as ex:
            errors.append({"name": e["name"], "error": str(ex)})
    return {"items": items, "errors": errors}
