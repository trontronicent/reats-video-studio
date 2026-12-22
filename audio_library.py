"""Audio Library for Reat's Video Studio (mirror of img_library.py).

Files live in `video_studio/audio_lib/` (NOT under drafts/, so drafts.gc() never touches them), items in
`audio_library.json`, waveform peaks cached in `audio_lib/peaks/`. Categories are shared with the image library.
"""
import glob
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import numpy as np

import beat_grid
import common as C
import libstore
from common import LK, Msg, log

LIB_FILE = os.path.join(C.HERE, "audio_library.json")
DIR = os.path.join(C.HERE, "audio_lib")
PEAKS = os.path.join(DIR, "peaks")
EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus")
MAX_UPLOAD = 500 * 2 ** 20
SOURCES = ("upload", "extracted", "loop", "generated", "draft_import")
PEAK_SR = 16000

STATE = {"items": [], "rev": 0}
_peak_sem = threading.Semaphore(2)


def _ensure_dirs():
    os.makedirs(DIR, exist_ok=True)
    os.makedirs(PEAKS, exist_ok=True)


def _save():
    _ensure_dirs()
    STATE["rev"] += 1
    if libstore.blocked(LIB_FILE):                     # not readable at the start: never write over it, try again now
        mine = STATE["items"]
        load(tries=1)
        STATE["items"] = libstore.merged(STATE["items"], mine)
        if libstore.blocked(LIB_FILE):
            return
    libstore.write(LIB_FILE, {"version": 1, "items": STATE["items"]})


def load(tries=5):
    raw = libstore.read(LIB_FILE, (dict, list), tries)
    items = raw.get("items") if isinstance(raw, dict) else raw
    STATE["items"] = [it for it in (items or []) if isinstance(it, dict) and it.get("id") and it.get("file")]


def list_all():
    with LK:
        return {"items": list(reversed(STATE["items"])), "rev": STATE["rev"]}


def get_item(item_id):
    with LK:
        return next((dict(i) for i in STATE["items"] if i["id"] == item_id), None)


def safe_file_path(name):
    if not re.fullmatch(r"au_[0-9a-f]{16}\.(wav|mp3|flac|ogg|m4a|aac|opus)", name or ""):
        raise Msg("err.bad_audio", "Unknown audio file")
    f = os.path.join(DIR, name)
    if not os.path.isfile(f):
        raise Msg("err.audio_missing", "Audio file is missing: {name}", name=name)
    return f


def item_file_path(item_id):
    it = get_item(item_id)
    if not it:
        raise Msg("err.not_found", "Not found")
    return safe_file_path(it["file"])


def _clean_tags(tags):
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    if not isinstance(tags, list):
        return []
    seen, out = set(), []
    for t in tags:
        s = str(t or "").strip()[:30]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:15]


def _valid_category(cat_id):
    cat_id = str(cat_id or "").strip()
    if not cat_id:
        return ""
    import img_library
    return cat_id if any(c["id"] == cat_id for c in img_library.STATE["categories"]) else ""


def _rating(r):
    r = int(r or 0)
    return 1 if r > 0 else (-1 if r < 0 else 0)


def _sha_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _probe(path):
    import drafts
    info = drafts._probe_audio(path)
    codec = ""
    try:
        with C.av_open(path) as c:
            codec = c.streams.audio[0].codec_context.name or ""
    except Exception:
        pass
    return {**info, "codec": codec}


def _ingest(src, name="", source="upload", bpm=None, origin=None, tags=None, category="", move=False, ext=None):
    """Copy/move `src` into the library (dedup by SHA-1). Returns (item, created). Heavy work runs without the lock."""
    if not os.path.isfile(src):
        raise Msg("err.audio_missing", "Audio file is missing: {name}", name=os.path.basename(src))
    ext = (ext or os.path.splitext(src)[1]).lower()
    if ext not in EXTS:
        if move:
            _rm(src)
        raise Msg("err.audio_lib_type", "Only WAV / MP3 / FLAC / OGG / M4A / AAC / OPUS audio files are accepted")
    fname = "au_%s%s" % (_sha_file(src)[:16], ext)
    with LK:
        hit = next((dict(i) for i in STATE["items"] if i["file"] == fname), None)
    dest = os.path.join(DIR, fname)
    if hit and os.path.isfile(dest):
        if move:
            _rm(src)
        return hit, False
    _ensure_dirs()
    if not os.path.isfile(dest):
        if move:
            shutil.move(src, dest)
        else:
            shutil.copy2(src, dest)
    elif move:
        _rm(src)
    try:
        info = _probe(dest)
    except Exception:
        if not hit:
            _rm(dest)
        raise Msg("err.audio_lib_type", "Only WAV / MP3 / FLAC / OGG / M4A / AAC / OPUS audio files are accepted")
    if hit:                                   # item listed but file had vanished: restored
        return hit, False
    clean_name = str(name or "").strip()[:80] or os.path.splitext(fname)[0]
    entry = {"id": "au_" + uuid.uuid4().hex[:12], "file": fname, "name": clean_name, "created": time.time(),
             "duration": info["duration"], "sample_rate": info["sample_rate"], "channels": info["channels"], "codec": info["codec"],
             "bpm": round(float(bpm), 2) if bpm else None, "rating": 0, "tags": _clean_tags(tags), "category": _valid_category(category),
             "source": source if source in SOURCES else "upload", "origin": dict(origin or {}),
             "size": os.path.getsize(dest)}
    with LK:
        dup = next((dict(i) for i in STATE["items"] if i["file"] == fname), None)
        if dup:
            return dup, False
        STATE["items"].append(entry)
        _save()
    return dict(entry), True


def _rm(path):
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def add_upload(raw_path, name, category="", tags=None):
    """`raw_path` is a temp file already streamed to disk; it is always consumed (moved or deleted)."""
    base = os.path.basename(str(name or "audio"))
    ext = os.path.splitext(base)[1].lower()
    title = os.path.splitext(base)[0][:80] or "Audio"
    return _ingest(raw_path, title, "upload", tags=tags, category=category, move=True, ext=ext)[0]


def add_from_file(src_path, name="", source="generated", bpm=None, origin=None, tags=None, category="", move=False):
    return _ingest(src_path, name, source, bpm=bpm, origin=origin, tags=tags, category=category, move=move)[0]


def upload_tmp_path():
    _ensure_dirs()
    return os.path.join(DIR, ".up_%s.part" % uuid.uuid4().hex[:12])


def update_item(item_id, name=None, category=None, tags=None, rating=None, bpm=None):
    with LK:
        it = next((i for i in STATE["items"] if i["id"] == item_id), None)
        if not it:
            raise Msg("err.not_found", "Not found")
        if name is not None:
            it["name"] = str(name).strip()[:80] or it["name"]
        if category is not None:
            it["category"] = _valid_category(category)
        if tags is not None:
            it["tags"] = _clean_tags(tags)
        if rating is not None:
            it["rating"] = _rating(rating)
        if bpm is not None:
            b = float(bpm or 0)
            nb = round(b, 2) if 20 <= b <= 400 else None
            if nb != it.get("bpm"):
                it["bpm"] = nb
                if (it.get("grid") or {}).get("source") != "edited":
                    it.pop("grid", None)              # a typed tempo replaces an analysed grid; a hand-edited one stays
        _save()
        return dict(it)


def bulk_update(ids, category=None, add_tags=None, rating=None):
    id_set = set(ids or [])
    if not id_set:
        return 0
    extra = _clean_tags(add_tags) if add_tags is not None else []
    count = 0
    with LK:
        cat = _valid_category(category) if category is not None else None
        for it in STATE["items"]:
            if it["id"] not in id_set:
                continue
            if cat is not None:
                it["category"] = cat
            if extra:
                it["tags"] = _clean_tags(list(it.get("tags") or []) + extra)
            if rating is not None:
                it["rating"] = _rating(rating)
            count += 1
        if count:
            _save()
    return count


def remove_many(ids):
    id_set = set(ids or [])
    if not id_set:
        return 0
    with LK:
        removed = [it for it in STATE["items"] if it["id"] in id_set]
        STATE["items"] = [it for it in STATE["items"] if it["id"] not in id_set]
        if removed:
            _save()
        still = {it["file"] for it in STATE["items"]}
    for it in removed:
        fn = it.get("file") or ""
        if fn and fn not in still and re.fullmatch(r"au_[0-9a-f]{16}\.\w+", fn):
            _rm(os.path.join(DIR, fn))
            for p in glob.glob(os.path.join(PEAKS, glob.escape(fn) + ".*")):
                _rm(p)
    return len(removed)


# ---------------------------------------------------------------- analysis / import
def analyze(item_id, force=False):
    it = get_item(item_id)
    if not it:
        raise Msg("err.not_found", "Not found")
    if it.get("grid") and it.get("bpm") and it.get("beats") is not None and it.get("beat_offset") is not None and not force:
        return it
    import loop_detector
    path = safe_file_path(it["file"])
    res = loop_detector.detect_file(path)
    old = it.get("grid")
    try:
        g = beat_grid.analyze_file(path, old)                         # locked anchors of an edited grid survive
        if g and old and old.get("source") == "edited":
            g["source"] = "edited"
    except Exception as e:                                             # the loop finder's numbers still help
        log(f"beat grid analysis failed for {item_id}: {e}")
        g = None
    with LK:
        cur = next((i for i in STATE["items"] if i["id"] == item_id), None)
        if not cur:
            raise Msg("err.not_found", "Not found")
        cur["bpm"] = round(float(res.get("bpm") or 0), 2) or None
        cur["beats"] = int(res.get("beats") or 0)
        cur["beat_offset"] = float(res.get("offset") or 0)             # time of the first beat (legacy constant grid)
        if g:
            _apply_grid(cur, g)
        _save()
        return dict(cur)


# ---------------------------------------------------------------- beat grids (see beat_grid.py)
def _apply_grid(it, g, short=True):
    """store a grid on an item and keep the short bpm/offset info in step with it (audio items only: on a video item
    `bpm` is the tempo its sound was generated with)"""
    g = dict(g)
    g.pop("duration", None)
    it["grid"] = g
    if not short:
        return
    b = beat_grid.mean_bpm(g)
    if b:
        it["bpm"] = round(b, 2)
    it["beat_offset"] = round(beat_grid.time_of(g, 0), 4)


def _grid_host(kind, item_id):
    """(item dict to read/write under LK, save function, media path) for an audio item or a video's sound"""
    if kind == "video":
        import create
        it = next((i for i in create.LIB["items"] if i["id"] == item_id), None)
        if not it:
            raise Msg("err.not_found", "Not found")
        return it, create._lib_save, _video_path(item_id)[1]
    it = next((i for i in STATE["items"] if i["id"] == item_id), None)
    if not it:
        raise Msg("err.not_found", "Not found")
    return it, _save, safe_file_path(it["file"])


def get_grid(kind, item_id):
    """the item's grid, a constant grid from legacy bpm/offset, or None"""
    with LK:
        it, _, _ = _grid_host(kind, item_id)
        g = it.get("grid")
        return dict(g) if g else beat_grid.legacy(it.get("bpm"), it.get("beat_offset"))


def set_grid(kind, item_id, g):
    try:
        g = beat_grid.validate(g)
    except (ValueError, KeyError, TypeError) as e:
        raise Msg("err.grid_invalid", "Invalid beat grid: {msg}", msg=str(e)[:120])
    g["source"] = "edited"
    with LK:
        it, save, _ = _grid_host(kind, item_id)
        _apply_grid(it, g, kind == "audio")
        save()
        return dict(it["grid"])


def analyze_grid(kind, item_id, t0=None, t1=None):
    """(re)analyse; locked anchors stay, with t0/t1 only that stretch is redone"""
    with LK:
        it, _, path = _grid_host(kind, item_id)
        old = it.get("grid")
    if t0 is not None and (t1 is None or float(t1) <= float(t0)):
        raise Msg("err.grid_invalid", "Invalid beat grid: {msg}", msg="t1 <= t0")
    g = beat_grid.analyze_file(path, old, None if t0 is None else float(t0), None if t1 is None else float(t1))
    if not g:
        raise Msg("err.grid_no_beats", "No steady beat found in this audio")
    with LK:
        it, save, _ = _grid_host(kind, item_id)
        if old and t0 is None and old.get("source") == "edited":
            g["source"] = "edited"                                       # locked edits survive, keep the mark
        _apply_grid(it, g, kind == "audio")
        save()
        return dict(it["grid"])


_onset_cache = {}


def onset(kind, item_id, n=8000):
    """onset envelope for the grid editor: n uint8 values over the whole file (max per bucket), cached by file state"""
    n = max(64, min(200000, int(n or 8000)))
    with LK:
        _, _, path = _grid_host(kind, item_id)
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size, n)
    if key in _onset_cache:
        return _onset_cache[key]
    import loop_detector
    with _peak_sem:
        y = loop_detector.decode_mono(path, beat_grid.SR)
        env = beat_grid.fine_envelope(y)
    dur = len(y) / beat_grid.SR
    edges = np.linspace(0, len(env), n + 1).astype(int)
    vals = np.array([env[a:b].max() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])])
    top = np.percentile(vals, 99.5) or 1.0
    out = (np.clip(vals / top, 0, 1) * 255).astype(np.uint8).tolist(), round(dur, 4)
    if len(_onset_cache) > 16:
        _onset_cache.clear()
    _onset_cache[key] = out
    return out


def _video_path(video_id):
    import create
    with LK:
        it = next((dict(i) for i in create.LIB["items"] if i["id"] == video_id), None)
    if not it:
        raise Msg("err.source_unknown", "Source video not found: {name}", name=str(video_id)[:60])
    f = os.path.realpath(os.path.join(C.OUT, it["file"]))
    if not (f.startswith(C.OUT + os.sep) and os.path.isfile(f)):
        raise Msg("err.source_unknown", "Source video not found: {name}", name=str(video_id)[:60])
    return it, f


def extract_from_video(video_id):
    with LK:
        hit = next((dict(i) for i in STATE["items"] if i.get("source") == "extracted" and (i.get("origin") or {}).get("video_id") == video_id), None)
    if hit and os.path.isfile(os.path.join(DIR, hit["file"])):
        return hit
    it, src = _video_path(video_id)
    _ensure_dirs()
    tmp = os.path.join(DIR, ".ex_%s.flac" % uuid.uuid4().hex[:12])
    r = subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-i", src, "-map", "0:a:0", "-vn", "-c:a", "flac", "-map_metadata", "-1", tmp],
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        _rm(tmp)
        if "matches no streams" in (r.stderr or "") or "Stream map" in (r.stderr or ""):
            raise Msg("err.no_audio_stream", "This video has no audio track")
        raise Msg("err.audio_extract", "Audio extraction failed: {m}", m=(r.stderr or "ffmpeg error")[:200])
    name = str(it.get("title") or video_id)[:70]
    return add_from_file(tmp, name=name, source="extracted", origin={"video_id": video_id}, move=True)


def save_loop(draft_file, start, length, bpm=None, name=""):
    """Cut one a2v loop out of a draft audio and store it in the library (source 'loop')."""
    import drafts
    src = drafts.audio_path(draft_file)
    start, length = max(0.0, float(start)), float(length)
    if not 0.05 <= length <= 120:
        raise Msg("err.bad_request", "Missing required field: {k}", k="length")
    _ensure_dirs()
    tmp = os.path.join(DIR, ".lp_%s.flac" % uuid.uuid4().hex[:12])
    r = subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-ss", "%.4f" % start, "-i", src, "-t", "%.4f" % length,
                        "-vn", "-c:a", "flac", "-map_metadata", "-1", tmp], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not os.path.isfile(tmp):
        _rm(tmp)
        raise Msg("err.audio_extract", "Audio extraction failed: {m}", m=(r.stderr or "ffmpeg error")[:200])
    base = os.path.splitext(draft_file)[0]
    nm = str(name or "").strip() or "%s · loop %.2fs" % (base[:40], length)
    return add_from_file(tmp, name=nm, source="loop", bpm=bpm, origin={"draft_audio": draft_file, "start": round(start, 4), "length": round(length, 4)}, move=True)


def import_drafts():
    """Copy (not move) drafts/audio/a_* and drafts/audio/loops/* into the library. Dedup makes repeats a no-op."""
    import drafts
    files = [(f, "draft_import") for f in sorted(glob.glob(os.path.join(drafts.AUD, "a_*")))]
    files += [(f, "loop") for f in sorted(glob.glob(os.path.join(drafts.AUD, "loops", "*")))]
    added = skipped = failed = 0
    for f, src in files:
        if not os.path.isfile(f) or os.path.splitext(f)[1].lower() not in EXTS:
            continue
        try:
            _, created = _ingest(f, os.path.splitext(os.path.basename(f))[0], src, move=False)
            added += created
            skipped += not created
        except Exception as e:
            failed += 1
            log("audio_library: import of %s failed: %s" % (os.path.basename(f), e))
    return {"added": added, "skipped": skipped, "failed": failed}


# ---------------------------------------------------------------- waveform peaks
def compute_peaks(path, n):
    """Min/max envelope over all channels per bucket as int8 [min0, max0, min1, max1, ...] (no downmix gain, so a
    0.5 sine stays at ~63). Fewer buckets if the file is shorter than n samples."""
    import av
    out = []
    try:
        with C.av_open(path) as c:
            if not c.streams.audio:
                raise Msg("err.no_audio_stream", "This video has no audio track")
            st = c.streams.audio[0]
            rs = av.AudioResampler(format="fltp", layout=st.layout.name if st.layout else "stereo", rate=PEAK_SR)
            for fr in c.decode(st):
                out.extend(r.to_ndarray() for r in rs.resample(fr))
            out.extend(r.to_ndarray() for r in rs.resample(None))
    except Msg:
        raise
    except Exception as e:
        raise Msg("err.audio_decode", "Audio could not be decoded: {m}", m=str(e)[:160])
    y = np.concatenate(out, axis=1).astype(np.float32) if out else np.zeros((1, 0), np.float32)
    L = y.shape[1]
    n = max(1, min(int(n), L)) if L else 0
    if not n:
        return np.zeros(0, np.int8)
    pad = (-L) % n
    if pad:
        y = np.concatenate([y, np.repeat(y[:, -1:], pad, axis=1)], axis=1)
    blk = y.reshape(y.shape[0], n, -1)
    mm = np.stack([blk.min(axis=(0, 2)), blk.max(axis=(0, 2))], axis=1).reshape(-1)
    return np.clip(np.round(mm * 127.0), -127, 127).astype(np.int8)


def peaks(item_id, n=2000, kind="audio"):
    """Cached peaks for an audio item (id 'au_*') or the audio track of a video item. Returns (int8 array, duration)."""
    n = max(16, min(20000, int(n or 2000)))
    if kind == "video":
        _, path = _video_path(item_id)
        st = os.stat(path)
        key = "v_" + hashlib.sha1(("%s|%d|%d" % (path, st.st_mtime_ns, st.st_size)).encode()).hexdigest()[:16]
        dur = None
    else:
        it = get_item(item_id)
        if not it:
            raise Msg("err.not_found", "Not found")
        path = safe_file_path(it["file"])
        st = os.stat(path)
        key = "%s.%x" % (it["file"], st.st_mtime_ns)
        dur = it.get("duration")
    _ensure_dirs()
    cache = os.path.join(PEAKS, "%s.%d.bin" % (key, n))
    if os.path.isfile(cache):
        with open(cache, "rb") as fh:
            return np.frombuffer(fh.read(), np.int8), dur
    with _peak_sem:
        if os.path.isfile(cache):
            with open(cache, "rb") as fh:
                return np.frombuffer(fh.read(), np.int8), dur
        arr = compute_peaks(path, n)
        stem = key.rsplit(".", 1)[0] if kind != "video" else None
        if stem:                                      # drop stale caches of the same file (older mtime)
            for old in glob.glob(os.path.join(PEAKS, glob.escape(stem) + ".*.%d.bin" % n)):
                if old != cache:
                    _rm(old)
        tmp = cache + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(arr.tobytes())
        os.replace(tmp, cache)
    return arr, dur


load()
