"""Video uploads: external clips become normal video-library items (mode 'upload') under ComfyUI/output/studio/uploads/,
so Create (continuation / upscale), the media library and the editor all use them like generated clips.

Import runs as a background job per file: hash (duplicates return the existing item) -> ffprobe (rotation, VFR, HDR,
codecs) -> make it browser-playable (keep / remux / re-encode audio / full re-encode, HDR tonemapped to SDR) -> thumbnail
-> library entry. Re-encodes are visually lossless H.264 (CRF 15) and replace the upload, so every consumer sees one file."""
import hashlib, json, os, re, shutil, subprocess, threading, time, uuid

import common as C
import platform_compat as PC
from common import LK, Msg, log

SUB = "studio/uploads"
MAX_UPLOAD = 8 * 2 ** 30
EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".flv", ".ogv")
WEB_V = {"h264", "vp8", "vp9", "av1"}
WEB_A = {"aac", "mp3", "opus", "vorbis", "flac"}
WEB_PIX = {"yuv420p", "yuvj420p"}
HDR_TRC = {"smpte2084", "arib-std-b67"}
JOBS = []
COND = threading.Condition()


def updir():
    d = os.path.join(C.OUT, *SUB.split("/"))
    os.makedirs(d, exist_ok=True)
    return d


def tmp_path():
    return os.path.join(updir(), ".up_%s.part" % uuid.uuid4().hex[:12])


def _rm(f):
    try:
        if f and os.path.isfile(f):
            os.remove(f)
    except OSError:
        pass


def _sha(path, j=None):
    h = hashlib.sha1()
    size, done = os.path.getsize(path) or 1, 0
    with open(path, "rb") as fh:
        while True:
            b = fh.read(8 << 20)
            if not b:
                break
            h.update(b)
            done += len(b)
            if j is not None:
                j["pct"] = round(100 * done / size, 1)
                if j.get("cancel"):
                    raise Msg("vu.cancelled", "Cancelled")
    return h.hexdigest()


def _rate(r):
    if not r or "/" not in str(r):
        return float(r or 0)
    a, b = str(r).split("/", 1)
    return int(a) / int(b) if int(b) else 0.0


def probe(path):
    """Everything the import needs to know about a clip (display size after rotation, fps, VFR, HDR, codecs)."""
    try:
        out = subprocess.check_output([C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
                                      stderr=subprocess.DEVNULL, timeout=60, creationflags=C.NOWIN)
        d = json.loads(out.decode("utf-8", "replace"))
    except Exception:
        raise Msg("err.vu_not_video", "Not a readable video file")
    vs = next((s for s in d.get("streams", []) if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not vs:
        raise Msg("err.vu_not_video", "Not a readable video file")
    au = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    rot = 0
    for sd in vs.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"])))
    if not rot and (vs.get("tags") or {}).get("rotate"):
        rot = -int((vs["tags"])["rotate"])
    rot = ((rot + 180) % 360) - 180
    w, h = int(vs.get("width") or 0), int(vs.get("height") or 0)
    if abs(rot) == 90:
        w, h = h, w
    avg, r = _rate(vs.get("avg_frame_rate")), _rate(vs.get("r_frame_rate"))
    fps = avg if 1 <= avg <= 240 else (r if 1 <= r <= 240 else 24.0)
    fmt = d.get("format") or {}
    dur = float(fmt.get("duration") or vs.get("duration") or 0)
    if dur <= 0:
        raise Msg("err.vu_not_video", "Not a readable video file")
    return {"w": w, "h": h, "fps": fps, "vfr": bool(avg and r and abs(avg - r) / r > 0.01), "rotation": rot, "duration": dur,
            "vcodec": vs.get("codec_name") or "", "pix_fmt": vs.get("pix_fmt") or "", "hdr": (vs.get("color_transfer") or "") in HDR_TRC,
            "bits": 10 if re.search(r"(10|12)(le|be)$", vs.get("pix_fmt") or "") else 8,
            "acodec": (au or {}).get("codec_name") or "", "format": fmt.get("format_name") or ""}


def plan(info, ext):
    """keep | remux | audio | full - the cheapest way to make the file play in the browser (and stay seekable)."""
    v_ok = info["vcodec"] in WEB_V and info["pix_fmt"] in WEB_PIX and not info["hdr"]
    a_ok = not info["acodec"] or info["acodec"] in WEB_A
    if not v_ok or info["vcodec"] == "vp8" and not (ext == ".webm" and a_ok):       # MP4 cannot hold VP8
        return "full"
    if not a_ok:
        return "audio"
    if ext in (".mp4", ".m4v", ".mov") and info["vcodec"] == "h264" or ext == ".webm" and info["vcodec"] in ("vp8", "vp9", "av1"):
        return "keep"
    return "remux"


def _ffmpeg(cmd, j, dur):
    """Run ffmpeg with -progress, update j['pct'] (0..100 of this step), honour cancel."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=C.NOWIN)
    j["proc"] = proc
    err = []
    et = threading.Thread(target=lambda: err.extend(proc.stderr.read().splitlines()[-12:]), daemon=True)
    et.start()
    for line in proc.stdout:
        if line.startswith("out_time_us="):
            try:
                j["pct"] = round(min(99.0, int(line.split("=", 1)[1]) / 1e4 / max(dur, 0.01)), 1)
            except ValueError:
                pass
    rc = proc.wait()
    et.join(5)
    proc.stdout.close()
    proc.stderr.close()
    j["proc"] = None
    if j.get("cancel"):
        raise Msg("vu.cancelled", "Cancelled")
    if rc != 0:
        raise Msg("err.vu_convert", "Conversion failed: {m}", m=(" | ".join(err[-3:]) or "ffmpeg %d" % rc)[:240])


def convert(src, dst, how, info, j):
    base = [C.find_bin("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
            "-map_metadata", "0", "-movflags", "+faststart"]
    if how == "remux":
        cmd = base + ["-c", "copy"]
    elif how == "audio":
        cmd = base + ["-c:v", "copy", "-c:a", "aac", "-b:a", "256k"]
    else:
        vf = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p" \
            if info["hdr"] else "format=yuv420p"
        vf = "crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0," + vf              # H.264 4:2:0 needs even sizes: drop the odd line
        cmd = base + ["-vf", vf, "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-profile:v", "high", "-pix_fmt", "yuv420p",
                      "-c:a", "aac" if info["acodec"] and info["acodec"] != "aac" else "copy", "-b:a", "256k"]
        if info["vfr"]:
            cmd += ["-fps_mode", "cfr", "-r", "%.6g" % info["fps"]]
    _ffmpeg(cmd + [dst], j, info["duration"])


def thumb(path, tid, dur):
    """360 px jpg a little into the clip (first frames are often black); ffmpeg applies rotation."""
    import create
    os.makedirs(create.THUMBS, exist_ok=True)
    out = os.path.join(create.THUMBS, tid + ".jpg")
    for ss in (min(1.0, dur / 3), 0):
        r = subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error", "-ss", "%.3f" % ss, "-i", path, "-frames:v", "1",
                            "-vf", "scale='min(360,iw)':-2", "-q:v", "4", out], capture_output=True, timeout=60, creationflags=C.NOWIN)
        if r.returncode == 0 and os.path.isfile(out):
            return True
    return False


def find_dupe(sha):
    import create
    with LK:
        return next((dict(i) for i in create.LIB["items"] if (i.get("upload") or {}).get("sha") == sha), None)


# ---------------------------------------------------------------- jobs
def _summary(j):
    return {k: j.get(k) for k in ("id", "name", "status", "phase", "pct", "error", "item_id", "dupe", "size", "how", "t0")}


def state():
    with LK:
        return {"jobs": [_summary(j) for j in C.recent_jobs(JOBS, 40)]}


def submit(tmp, name):
    name = (PC.client_name(name) or "video")[:120]
    if os.path.splitext(name)[1].lower() not in EXTS:
        _rm(tmp)
        raise Msg("err.vu_type", "Unsupported video type: {name}", name=name)
    j = {"id": uuid.uuid4().hex[:10], "name": name, "tmp": tmp, "status": "queued", "phase": "vu.ph_queued", "pct": 0,
         "size": os.path.getsize(tmp), "cancel": False, "proc": None, "t0": time.time()}
    with COND:
        JOBS.append(j)
        C.trim_jobs(JOBS, 60)
        COND.notify_all()
    return _summary(j)


def cancel(jid):
    with LK:
        for j in JOBS:
            if j["id"] == jid and j["status"] in ("queued", "running"):
                j["cancel"] = True
                if j["status"] == "queued":
                    j.update(status="cancelled", phase="vu.cancelled")
                    _rm(j["tmp"])
                elif j.get("proc"):
                    try:
                        j["proc"].terminate()
                    except Exception:
                        pass


def clear_done():
    with LK:
        JOBS[:] = [j for j in JOBS if j["status"] in ("queued", "running")]


def run(j):
    import create
    tmp, ext = j["tmp"], os.path.splitext(j["name"])[1].lower()
    j.update(phase="vu.ph_hash", pct=0)
    sha = _sha(tmp, j)
    dupe = find_dupe(sha)
    if dupe:
        _rm(tmp)
        j.update(item_id=dupe["id"], dupe=True)
        return
    j.update(phase="vu.ph_probe", pct=0)
    info = probe(tmp)
    how = plan(info, ext)
    j["how"] = how
    tid = uuid.uuid4().hex[:10]
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(j["name"])[0])[:40].strip("_") or "clip"
    final_ext = ext if how == "keep" else ".mp4"
    rel = "%s/%s_%s%s" % (SUB, stem, tid[:6], final_ext)
    dst = os.path.join(C.OUT, *rel.split("/"))
    try:
        if how == "keep":
            os.replace(tmp, dst)
        else:
            j.update(phase="vu.ph_" + how, pct=0)
            part = dst + ".part.mp4"
            try:
                convert(tmp, part, how, info, j)
                os.replace(part, dst)
            finally:
                _rm(part)
            _rm(tmp)
            info2 = probe(dst)
            info.update(w=info2["w"], h=info2["h"], fps=info2["fps"], duration=info2["duration"])   # keep the original rotation for the info card
        j.update(phase="vu.ph_thumb", pct=0)
        has_thumb = thumb(dst, tid, info["duration"])
        ff = create.ffprobe_info(dst) or {}
        fps = round(info["fps"], 3)
        frames = max(1, int(round(info["duration"] * fps)))
        title = os.path.splitext(j["name"])[0][:70]
        entry = {"id": tid, "created": time.time(), "title": title, "thumb": has_thumb, "file": rel,
                 "file_mb": round(os.path.getsize(dst) / 2 ** 20, 2), "params": dict(create.DEF, prompt=title, width=info["w"], height=info["h"], fps=fps),
                 "final_prompt": "", "wall_s": 0, "inputs": {}, "enh_seed": None, "vram_peak": 0, "ram_peak": 0, "rss_peak": 0, "util_avg": 0,
                 "w": info["w"], "h": info["h"], "sec": round(info["duration"], 2), "frames": frames, "fps": int(fps) if float(fps).is_integer() else fps,
                 "mode": "upload", "seed": "", "audio": bool(info["acodec"]), "upscale": False, "ffprobe": ff,
                 "upload": {"orig_name": j["name"], "orig_mb": round(j["size"] / 2 ** 20, 2), "sha": sha, "how": how, "vcodec": info["vcodec"],
                            "acodec": info["acodec"], "vfr": info["vfr"], "hdr": info["hdr"], "bits": info["bits"], "rotation": info["rotation"]}}
    except BaseException:
        _rm(dst)
        raise
    with LK:
        create.LIB["items"].append(entry)
        create._lib_save()
    j["item_id"] = tid
    log("video upload %s -> %s (%s, %.1f MB)" % (j["name"], rel, how, j["size"] / 2 ** 20))


def worker():
    while True:
        with COND:
            j = next((x for x in JOBS if x["status"] == "queued"), None)
            while j is None:
                COND.wait(timeout=2.0)
                j = next((x for x in JOBS if x["status"] == "queued"), None)
            j["status"] = "running"
        try:
            run(j)
            j.update(status="ok", phase="vu.ph_done", pct=100)
        except Msg as e:
            if j.get("cancel"):
                j.update(status="cancelled", phase="vu.cancelled")
            else:
                j.update(status="error", phase="vu.ph_error", error={"key": e.key, "text": e.text, "params": e.params})
            log("video upload %s: %s" % (j["name"], e.text))
        except Exception as e:
            j.update(status="error", phase="vu.ph_error", error={"key": "err.generic", "text": "{m}", "params": {"m": str(e)[:240]}})
            log("video upload %s error: %s" % (j["name"], e))
        finally:
            _rm(j.get("tmp"))
            j["proc"] = None


def remove_files(items):
    """Delete the files of removed upload items (generated clips are kept on disk as before)."""
    for it in items:
        if it.get("mode") == "upload" and str(it.get("file", "")).startswith(SUB + "/"):
            f = os.path.realpath(os.path.join(C.OUT, *it["file"].split("/")))
            if f.startswith(os.path.realpath(updir()) + os.sep):
                _rm(f)
