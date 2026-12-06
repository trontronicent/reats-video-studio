"""Import songs from the local music generators into the audio library:

* the ACE-Step Music Studio (MUSIC_STUDIO_DB in .env, else its default per-user location): its history database, opened strictly read-only, with titles, captions and BPM;
* ComfyUI (MiniMax Music 3, YuE2, ...): the audio files below ComfyUI/output/audio.

Nothing in the sources is ever written, moved or deleted: importing copies a file into the audio library
(source "generated"; the same file twice gives the same item)."""
import hashlib, json, os, pathlib, sqlite3, threading, time

import audio_library
import common as C
from common import Msg, log

MUSIC_DB = C.CFG.get_str("MUSIC_STUDIO_DB") or os.environ.get("VS_MUSIC_DB") or os.path.join(os.path.expanduser("~"), ".reatsmusicstudio", "reatsmusicstudio.db")
COMFY_AUDIO = os.path.join(C.OUT, "audio")
SOURCES = ("musicstudio", "comfy")
SCAN_TTL = 20
MAX_IMPORT = 100
LK = threading.RLock()
_scan = {"at": 0.0, "entries": [], "errors": {}}
_dur = {}                                     # (path, mtime_ns) -> seconds


def key_of(path):
    return hashlib.sha1(os.path.normcase(path).encode("utf8")).hexdigest()[:16]


def _entry(source, path, name, created, **kw):
    return dict({"key": key_of(path), "source": source, "path": path, "name": name[:80], "created": created, "caption": "", "bpm": None,
                 "starred": False, "history_id": None}, **kw)


def _bpm(params):
    """the tempo asked for, only when it was set by hand (an "auto" value says nothing about the result)"""
    try:
        v = float(params.get("bpm") or 0)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if 20 <= v <= 400 and params.get("bpmAuto") is False else None


def _ts(text):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def scan_music_studio():
    if not os.path.isfile(MUSIC_DB):
        return []
    db = sqlite3.connect(pathlib.Path(MUSIC_DB).as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        rows = db.execute("select id, timestamp, title, custom_name, caption, audio_file_paths, gen_params, starred from history "
                          "where status = 'completed' and deleted_at is null and coalesce(archived, 0) = 0").fetchall()
    finally:
        db.close()
    out = []
    for hid, ts, title, custom, caption, paths, params, starred in rows:
        try:
            files = [f for f in json.loads(paths or "[]") if isinstance(f, str)]
        except ValueError:
            continue
        try:
            params = json.loads(params or "{}")
        except ValueError:
            params = {}
        base = str(custom or title or caption or "").strip() or "Song"
        for n, f in enumerate(files):
            if os.path.splitext(f)[1].lower() not in audio_library.EXTS or not os.path.isfile(f):
                continue                       # the history keeps rows whose audio was cleaned up
            out.append(_entry("musicstudio", os.path.abspath(f), base if len(files) == 1 else "%s (%d)" % (base, n + 1), _ts(ts),
                              caption=str(caption or "")[:300], bpm=_bpm(params if isinstance(params, dict) else {}),
                              starred=bool(starred), history_id=str(hid)))
    return out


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
            out.append(_entry("comfy", f, os.path.splitext(n)[0], created, caption=_comfy_label(rel)))
    return out


def scan(force=False):
    """All songs of all sources, newest first. A source that cannot be read is reported, not fatal."""
    with LK:
        if not force and time.time() - _scan["at"] < SCAN_TTL:
            return _scan
        entries, errors = [], {}
        for name, fn in (("musicstudio", scan_music_studio), ("comfy", scan_comfy)):
            try:
                entries += fn()
            except (sqlite3.Error, OSError) as e:
                errors[name] = str(e)
                log("music import: %s cannot be read: %s" % (name, e))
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


def listing(source="all", q="", offset=0, limit=40, force=False):
    s = scan(force)
    words = str(q or "").lower().split()
    hit = [e for e in s["entries"] if (source not in SOURCES or e["source"] == source)
           and all(w in (e["name"] + " " + e["caption"]).lower() for w in words)]
    offset, limit = max(0, int(offset)), max(1, min(100, int(limit)))
    done = _imported()
    items = [{"key": e["key"], "source": e["source"], "name": e["name"], "caption": e["caption"], "created": e["created"], "bpm": e["bpm"],
              "starred": e["starred"], "duration": _duration(e["path"]), "imported": done.get(os.path.normcase(e["path"]))}
             for e in hit[offset:offset + limit]]
    counts = {n: sum(1 for e in s["entries"] if e["source"] == n) for n in SOURCES}
    return {"items": items, "total": len(hit), "offset": offset, "counts": counts, "errors": s["errors"],
            "where": {"musicstudio": MUSIC_DB, "comfy": COMFY_AUDIO}}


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
        origin = {"generator": e["caption"] if e["source"] == "comfy" else "Music Studio (ACE-Step)", "path": e["path"]}
        if e["history_id"]:
            origin["history_id"] = e["history_id"]
        try:
            items.append(audio_library.add_from_file(e["path"], name=e["name"], source="generated", bpm=e["bpm"], origin=origin))
        except (Msg, OSError) as ex:
            errors.append({"name": e["name"], "error": str(ex)})
    return {"items": items, "errors": errors}
