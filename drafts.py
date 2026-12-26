"""Drafts: the Create form is autosaved on the server (survives refresh, browser change and studio restart), with a rolling
history, named drafts, preferences, uploaded source images and the image fitting (crop / scale / pad) used for image modes."""
import base64, glob, hashlib, io, json, os, re, shutil, subprocess, time, uuid

import common as C
import libstore
import platform_compat as PC
from common import LK, Msg, log

DIR = os.path.join(C.HERE, "drafts")
IMG = os.path.join(DIR, "images")
AUD = os.path.join(DIR, "audio")
HIST = os.path.join(DIR, "history")
NAMED = os.path.join(DIR, "named")
LIBIMG = os.path.join(C.HERE, "lib_images")
CUR = os.path.join(DIR, "current.json")
PREFS = os.path.join(DIR, "prefs.json")
UI_STATE = os.path.join(DIR, "ui_state.json")

SNAP_EVERY = 300          # seconds between automatic history snapshots while editing
D = {"rev": 0, "data": {}, "saved": 0.0, "snap_t": 0.0, "snap_sig": ""}
FIT_DEF = {"mode": "fill", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "rot": 0, "pad": "blur", "color": "#000000"}


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    libstore.write(path, obj, indent=None)


def _read(path, default=None):
    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load(tries=5):
    d = libstore.read(CUR, dict, tries)
    if d:
        D.update(rev=d.get("rev", 0), data=d.get("data", {}), saved=d.get("saved", 0.0))
        D["snap_sig"] = _sig(D["data"])


def _sig(data):
    keep = {k: v for k, v in data.items() if k not in ("seed",)}
    return hashlib.sha1(json.dumps(keep, sort_keys=True).encode()).hexdigest()


def _readable():
    """A draft that could not be read at the start is not an empty one: read it now, or change nothing."""
    if libstore.blocked(CUR):
        load(tries=1)
        if libstore.blocked(CUR):
            raise Msg("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.", name="drafts/current.json")


def get():
    with LK:
        _readable()
        return {"rev": D["rev"], "data": D["data"], "saved": D["saved"]}


def put(data, base_rev=None, force=False, by=None, closing=False):
    """Autosave. If another window saved in between (base_rev differs) nothing is written unless force=True. A window that
    is closing cannot ask any more: what it still had goes into the history. by: see common.own_save."""
    if not isinstance(data, dict):
        raise Msg("err.bad_draft", "Draft must be an object")
    with LK:
        _readable()
        if C.already_have("draft", by):
            return {"stale": False, "rev": D["rev"], "saved": D["saved"]}
        if base_rev is not None and base_rev != D["rev"] and not force and not C.own_save("draft", by):
            if closing and _sig(data) != _sig(D["data"]):
                snapshot(data, "closed")
                C.seen("draft", by)
            return {"stale": True, "rev": D["rev"], "saved": D["saved"]}
        D["rev"] += 1
        D["data"], D["saved"] = data, time.time()
        C.wrote("draft", by)
        _write(CUR, {"rev": D["rev"], "data": data, "saved": D["saved"]})
        sig = _sig(data)
        if data.get("prompt", "").strip() and sig != D["snap_sig"] and time.time() - D["snap_t"] > SNAP_EVERY:
            snapshot(data, "auto")
        return {"stale": False, "rev": D["rev"], "saved": D["saved"]}


# ---------------------------------------------------------------- history
def settings_keep():
    import settings                                   # (late: keeps this module's imports as they were)
    return settings.limits()["history_keep"]


def snapshot(data, label="auto"):
    with LK:
        sid = "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), uuid.uuid4().hex[:4])
        _write(os.path.join(HIST, sid + ".json"), {"id": sid, "saved": time.time(), "label": label, "data": data})
        D["snap_t"], D["snap_sig"] = time.time(), _sig(data)
        keep = settings_keep()
        for old in (sorted(glob.glob(os.path.join(HIST, "*.json")))[:-keep] if keep else []):     # 0: keep every entry
            try:
                os.remove(old)
            except OSError:
                pass
        return sid


def _meta(d):
    x = d.get("data", {})
    return {"id": d["id"], "saved": d.get("saved", 0), "label": d.get("label", ""), "name": d.get("name", ""), "mode": x.get("mode", "t2v"),
            "title": (x.get("prompt", "").strip().split("\n") or [""])[0][:90], "w": x.get("width"), "h": x.get("height"), "seconds": x.get("seconds"),
            "images": bool(x.get("image_start") or x.get("image_end"))}


def history():
    out = []
    for f in sorted(glob.glob(os.path.join(HIST, "*.json")), reverse=True):
        d = _read(f)
        if d:
            out.append(_meta(d))
    return out


def _path(folder, item_id):
    if not re.fullmatch(r"[0-9A-Za-z_\-]+", item_id or ""):
        raise Msg("err.not_found", "Not found")
    return os.path.join(folder, item_id + ".json")


def history_get(item_id):
    d = _read(_path(HIST, item_id))
    if not d:
        raise Msg("err.not_found", "Not found")
    return d["data"]


def history_delete(item_id):
    try:
        os.remove(_path(HIST, item_id))
    except OSError:
        pass


# ---------------------------------------------------------------- named drafts
def named_list():
    out = []
    for f in sorted(glob.glob(os.path.join(NAMED, "*.json")), key=os.path.getmtime, reverse=True):
        d = _read(f)
        if d:
            out.append(_meta(d))
    return out


def named_save(name, data, item_id=None):
    name = str(name or "").strip()[:80]
    if not name:
        raise Msg("err.name_empty", "Please enter a name")
    item_id = item_id or uuid.uuid4().hex[:10]
    _write(_path(NAMED, item_id), {"id": item_id, "saved": time.time(), "name": name, "data": data})
    return item_id


def named_get(item_id):
    d = _read(_path(NAMED, item_id))
    if not d:
        raise Msg("err.not_found", "Not found")
    return d["data"]


def named_delete(item_id):
    try:
        os.remove(_path(NAMED, item_id))
    except OSError:
        pass


def named_rename(item_id, name):
    d = _read(_path(NAMED, item_id))
    if not d:
        raise Msg("err.not_found", "Not found")
    named_save(name, d["data"], item_id)


# ---------------------------------------------------------------- preferences (language, player loop, ...)
PREF_DEF = {"lang": "en", "loop": False, "update_check": True}


def prefs_get():
    return {**PREF_DEF, **(_read(PREFS) or {})}


def prefs_set(upd):
    p = prefs_get()
    for k in PREF_DEF:
        if k in upd:
            p[k] = upd[k]
    if not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z]{2,4})?", str(p["lang"])):
        p["lang"] = "en"
    p["loop"], p["update_check"] = bool(p["loop"]), bool(p["update_check"])
    _write(PREFS, p)
    return p


# ---------------------------------------------------------------- GUI state (panels, open sections, last tab, ...)
# A copy of the page's vs_* localStorage values, so the layout survives another browser, another port or cleared
# browser data. Only short layout values: the page leaves out form contents, which have their own drafts.
UI_KEY = re.compile(r"vs_[a-z0-9_]{1,60}")
UI_MAX_VALUE, UI_MAX_KEYS = 20000, 200


def ui_state_get():
    d = _read(UI_STATE) or {}
    vals = d.get("values") if isinstance(d.get("values"), dict) else {}
    ts = d.get("ts") if isinstance(d.get("ts"), (int, float)) and not isinstance(d.get("ts"), bool) else 0
    return {"ts": ts, "values": {k: v for k, v in vals.items() if UI_KEY.fullmatch(str(k)) and isinstance(v, str)}}


def ui_state_set(body):
    vals, ts = body.get("values"), body.get("ts")
    if not isinstance(vals, dict) or not isinstance(ts, (int, float)) or isinstance(ts, bool):
        raise Msg("err.bad_request", "Missing required field: {k}", k="values")
    clean = {k: v for k, v in vals.items()
             if isinstance(k, str) and UI_KEY.fullmatch(k) and isinstance(v, str) and len(v) <= UI_MAX_VALUE}
    if len(clean) > UI_MAX_KEYS:
        raise Msg("err.ui_state_too_many", "Too many layout values: {n} (at most {max})", n=len(clean), max=UI_MAX_KEYS)
    with LK:
        if ts < ui_state_get()["ts"]:          # an older tab must not overwrite what a newer one saved
            return ui_state_get()
        _write(UI_STATE, {"ts": ts, "values": clean})
    return {"ts": ts, "values": clean}


# ---------------------------------------------------------------- images
def img_path(name):
    """Uploaded originals live in drafts/images; library images in img_library/; legacy files (studio_*) in ComfyUI input."""
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(png|jpg|jpeg|webp)", name or ""):
        raise Msg("err.bad_image", "Unknown image")
    for base in (IMG, os.path.join(C.HERE, "img_library"), C.INP, LIBIMG):
        f = os.path.join(base, name)
        if os.path.isfile(f):
            return f
    raise Msg("err.image_missing", "Image file is missing: {name}", name=name)


def save_upload(name, data_url):
    m = re.match(r"data:image/(png|jpeg|jpg|webp);base64,(.+)$", data_url or "", re.S)
    if not m:
        raise Msg("err.upload_type", "Only PNG / JPEG / WEBP images are accepted")
    raw = base64.b64decode(m.group(2))
    if len(raw) > 30 * 2 ** 20:
        raise Msg("err.upload_size", "Image is larger than 30 MB")
    return save_image_bytes(name, raw, ".jpg" if m.group(1) in ("jpeg", "jpg") else "." + m.group(1))


def save_image_bytes(name, raw, ext):
    """An image the studio made itself (a grabbed frame) or an upload, stored in drafts/images under its hash.
    The upload size limit is the caller's: the studio's own frames may be larger (a 4K PNG)."""
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        w, h = im.size
    except Exception:
        raise Msg("err.upload_type", "Only PNG / JPEG / WEBP images are accepted")
    fn = "u_%s%s" % (hashlib.sha1(raw).hexdigest()[:16], ext)
    os.makedirs(IMG, exist_ok=True)
    f = os.path.join(IMG, fn)
    if not os.path.exists(f):
        with open(f, "wb") as fh:
            fh.write(raw)
    import lineage                                    # (it reads this module's folders)
    grabbed = lineage.frame_origin(name)
    if grabbed:
        lineage.record_origin(fn, grabbed)
    return {"file": fn, "w": w, "h": h, "name": (PC.client_name(name) or "image")[:60]}


def image_info(name):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(img_path(name)))
    return {"file": name, "w": im.size[0], "h": im.size[1]}


def norm_fit(fit):
    f = {**FIT_DEF, **(fit or {})}
    f["mode"] = f["mode"] if f["mode"] in ("fill", "fit", "stretch") else "fill"
    f["pad"] = f["pad"] if f["pad"] in ("blur", "black", "color") else "blur"
    f["rot"] = int(round(float(f["rot"]) / 90.0)) * 90 % 360
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(f["color"])):
        f["color"] = "#000000"
    x, y = max(0.0, min(0.99, float(f["x"]))), max(0.0, min(0.99, float(f["y"])))
    f["x"], f["y"] = x, y
    f["w"], f["h"] = max(0.01, min(1.0 - x, float(f["w"]))), max(0.01, min(1.0 - y, float(f["h"])))
    return f


def process(name, fit, W, H):
    """Rotate -> crop -> fill/fit/stretch to W x H. Returns the file name written to the ComfyUI input folder."""
    from PIL import Image, ImageFilter, ImageOps
    f = norm_fit(fit)
    src = img_path(name)
    key = hashlib.sha1(json.dumps([name, os.path.getmtime(src), f, W, H], sort_keys=True).encode()).hexdigest()[:16]
    out_name = "studio_p_%s.png" % key
    out = os.path.join(C.INP, out_name)
    if os.path.exists(out):
        C.touch(out)
        return out_name
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    if f["rot"]:
        im = im.rotate(-f["rot"], expand=True)
    iw, ih = im.size
    box = (round(f["x"] * iw), round(f["y"] * ih), round((f["x"] + f["w"]) * iw), round((f["y"] + f["h"]) * ih))
    box = (box[0], box[1], max(box[0] + 1, box[2]), max(box[1] + 1, box[3]))
    im = im.crop(box)
    cw, ch = im.size
    if f["mode"] == "stretch":
        res = im.resize((W, H), Image.LANCZOS)
    elif f["mode"] == "fit":
        s = min(W / cw, H / ch)
        fg = im.resize((max(1, round(cw * s)), max(1, round(ch * s))), Image.LANCZOS)
        if f["pad"] == "blur":
            s2 = max(W / cw, H / ch)
            bg = im.resize((max(W, round(cw * s2)), max(H, round(ch * s2))), Image.BILINEAR)
            l, t = (bg.size[0] - W) // 2, (bg.size[1] - H) // 2
            res = bg.crop((l, t, l + W, t + H)).filter(ImageFilter.GaussianBlur(max(W, H) / 30.0))
        else:
            res = Image.new("RGB", (W, H), f["color"] if f["pad"] == "color" else "#000000")
        res.paste(fg, ((W - fg.size[0]) // 2, (H - fg.size[1]) // 2))
    else:
        s = max(W / cw, H / ch)
        big = im.resize((max(W, round(cw * s)), max(H, round(ch * s))), Image.LANCZOS)
        l, t = (big.size[0] - W) // 2, (big.size[1] - H) // 2
        res = big.crop((l, t, l + W, t + H))
    os.makedirs(C.INP, exist_ok=True)
    res.save(out, "PNG")
    return out_name


def keep_for_library(proc_name, tag):
    """Copy a processed input image next to the library so entries do not depend on the ComfyUI input folder."""
    os.makedirs(LIBIMG, exist_ok=True)
    fn = "%s.png" % tag
    try:
        shutil.copyfile(os.path.join(C.INP, proc_name), os.path.join(LIBIMG, fn))
        return fn
    except OSError:
        return ""


# Helper files the studio itself writes into ComfyUI's input folder: <prefix>_<sha1 hex> plus the studio's extensions.
# Exact names only: the folder belongs to ComfyUI and holds the user's own files too (e.g. "pose_reference.png").
STUDIO_INPUT_RE = re.compile(
    r"(studio_p_[0-9a-f]{16}\.png"
    r"|a2v_[0-9a-f]{12}\.wav"
    r"|(pose|posepic|posetrack|posedet|motion)_[0-9a-f]{14}\.(mp4|png)(\.png|\.n)?"
    r"|(cont|up)_[0-9a-f]{12}\.[A-Za-z0-9]{2,5})")


def studio_input_files():
    try:
        names = os.listdir(C.INP)
    except OSError:
        return []
    return [os.path.join(C.INP, n) for n in names if STUDIO_INPUT_RE.fullmatch(n) and os.path.isfile(os.path.join(C.INP, n))]


def gc():
    """Start-up cleanup: unused uploads, the studio's old helper files in ComfyUI's input folder and expired studio trash,
    as computed by cleanup.plan with the values of the settings page. History is cut by snapshot(), proxies by
    editor_proxy.sweep_old()."""
    try:
        import cleanup, lineage, trash                    # (late: they read this module's folders)
        trash.repair()
        n = cleanup.execute(cleanup.plan(rules=("uploads", "input", "trash")))
        if n:
            log("cleanup: %d unused media files removed" % n)
        lineage.prune_origins(lambda name: os.path.basename(name) == name
                              and (any(os.path.isfile(os.path.join(d, name)) for d in (IMG, AUD, C.INP)) or trash.holds(name)))
    except Exception as e:
        log("cleanup failed: %s" % e)


# ---------------------------------------------------------------- audio
_AUD_EXT = {"wav": ".wav", "x-wav": ".wav", "wave": ".wav", "mpeg": ".mp3", "mp3": ".mp3",
            "flac": ".flac", "x-flac": ".flac", "ogg": ".ogg", "vorbis": ".ogg"}


def audio_path(name):
    """Uploaded audio originals live in drafts/audio/; legacy files in ComfyUI input."""
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(wav|mp3|flac|ogg)", name or "", re.I):
        raise Msg("err.bad_audio", "Unknown audio file")
    for base in (AUD, C.INP):
        f = os.path.join(base, name)
        if os.path.isfile(f):
            return f
    raise Msg("err.audio_missing", "Audio file is missing: {name}", name=name)


def _probe_audio(path):
    """Return {duration, sample_rate, channels} via PyAV (with ffprobe fallback)."""
    try:
        import av
        with C.av_open(path) as c:
            if not c.streams.audio:
                raise ValueError("no audio stream")
            st = c.streams.audio[0]
            dur = float(c.duration / av.time_base) if c.duration else (float(st.duration * st.time_base) if st.duration and st.time_base else 0.0)
            if dur <= 0:
                total = sum(fr.samples for fr in c.decode(audio=0))
                dur = total / float(st.sample_rate or 48000)
            return {"duration": round(max(0.0, dur), 3), "sample_rate": int(st.sample_rate or 48000), "channels": int(st.channels or 2)}
    except Exception:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels:format=duration", "-of", "json", path],
            text=True, timeout=15,
        )
        info = json.loads(out)
        st = (info.get("streams") or [{}])[0]
        dur = float((info.get("format") or {}).get("duration") or 0.0)
        return {"duration": round(max(0.0, dur), 3), "sample_rate": int(st.get("sample_rate") or 48000), "channels": int(st.get("channels") or 2)}


def save_audio_upload(name, data_url):
    m = re.match(r"data:(?:audio|application)/([A-Za-z0-9.+-]+);base64,(.+)$", data_url or "", re.S)
    ext = _AUD_EXT.get(m.group(1).lower()) if m else None
    if not ext:
        ext_from_name = os.path.splitext(name or "")[1].lower()
        if m and ext_from_name in (".wav", ".mp3", ".flac", ".ogg"):
            ext = ext_from_name
        else:
            raise Msg("err.audio_type", "Only WAV / MP3 / FLAC / OGG audio files are accepted")
    raw = base64.b64decode(m.group(2))
    if len(raw) > 100 * 2 ** 20:
        raise Msg("err.audio_size", "Audio file is larger than 100 MB")
    fn = "a_%s%s" % (hashlib.sha1(raw).hexdigest()[:16], ext)
    os.makedirs(AUD, exist_ok=True)
    f = os.path.join(AUD, fn)
    if not os.path.exists(f):
        with open(f, "wb") as fh:
            fh.write(raw)
    try:
        info = _probe_audio(f)
    except Exception:
        if os.path.exists(f):
            os.remove(f)
        raise Msg("err.audio_type", "Only WAV / MP3 / FLAC / OGG audio files are accepted")
    return {"file": fn, "name": (PC.client_name(name) or "audio")[:60], **info}


def audio_info(name):
    f = audio_path(name)
    return {"file": name, **_probe_audio(f)}


def prepare_audio(name, start_s, duration_s):
    """Trim/slice audio cleanly via ffmpeg to 48 kHz stereo PCM WAV in ComfyUI input/ so frame count & audio match 1:1."""
    src = audio_path(name)
    start_s = max(0.0, float(start_s))
    duration_s = max(0.1, float(duration_s))
    key = hashlib.sha1(("%s|%s|%.4f|%.4f" % (name, os.path.getmtime(src), start_s, duration_s)).encode()).hexdigest()[:12]
    out_name = "a2v_%s.wav" % key
    os.makedirs(C.INP, exist_ok=True)
    out = os.path.join(C.INP, out_name)
    C.touch(out)
    if not os.path.exists(out):
        cmd = [C.find_bin("ffmpeg"), "-y", "-v", "error", "-ss", "%.4f" % start_s, "-i", src,
               "-t", "%.4f" % duration_s, "-vn", "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "2", out]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not os.path.isfile(out):
            raise Msg("err.audio_trim", "Audio trimming failed: {m}", m=(r.stderr or "ffmpeg error")[:200])
    return out_name


load()
