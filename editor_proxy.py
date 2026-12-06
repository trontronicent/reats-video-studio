"""Preview proxies for the editor: small copies of library videos with a short GOP, so that scrubbing and stacked tracks
stay smooth. Only the browser preview uses them; export, frame grabs and sound always read the original.

A proxy keeps the source's frame timing exactly (same frame count and timestamps), has no audio and is cached in
editor_cache/proxy/<id>_<short side>_<source key>.mp4. One worker thread, no GPU lock."""
import hashlib, os, re, subprocess, threading

import common as C
import editor
import editor_export
from common import Msg, log

MIN_H, MAX_H = 144, 1440
LK = threading.RLock()
WAKE = threading.Event()
JOBS = {}                    # file name -> {name, src, h, dur, status: queued|running|error, pct, error, proc, drop}


def folder():
    return os.path.join(editor_export.CACHE, "proxy")


def clean_height(h):
    try:
        h = int(h)
    except (TypeError, ValueError):
        raise Msg("err.ed_proxy_size", "Invalid proxy size")
    return max(MIN_H, min(MAX_H, h)) // 2 * 2


def file_name(vid, path, h):
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d" % (path, st.st_mtime_ns, st.st_size)).encode("utf8")).hexdigest()[:10]
    return "%s_%d_%s.mp4" % (re.sub(r"[^A-Za-z0-9-]", "-", str(vid))[:64], h, key)


def file_path(name):
    """Path of a finished proxy for the server, or None (also for anything that is not a plain proxy name)."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,64}_\d{3,4}_[0-9a-f]{10}\.mp4", name or ""):
        return None
    f = os.path.join(folder(), name)
    return f if os.path.isfile(f) else None


def command(src, dst, h):
    """ffmpeg call: scale the shorter side down to h (never up), keep every frame at its timestamp, short GOP."""
    scale = "scale=w='if(gt(iw,ih),-2,min(%d,iw))':h='if(gt(iw,ih),min(%d,ih),-2)':flags=bilinear,format=yuv420p" % (h, h)
    return [C.find_bin("ffmpeg"), "-y", "-v", "error", "-nostdin", "-i", src, "-map", "0:v:0", "-an", "-sn", "-vf", scale,
            "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "6", "-bf", "0",
            "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-f", "mp4", dst]


def ensure(ids, h, retry=False):
    """-> {video id: {status: ready|queued|running|error|small|offline, url?, pct?, error?}}; missing proxies are queued."""
    h = clean_height(h)
    out = {}
    for vid in list(dict.fromkeys(str(i) for i in (ids or [])))[:200]:
        try:
            a = editor.resolve({"type": "video", "id": vid})
            name = file_name(vid, a["path"], h)
        except (Msg, OSError, TypeError):
            out[vid] = {"status": "offline"}
            continue
        if a.get("w") and a.get("h") and min(int(a["w"]), int(a["h"])) <= h:
            out[vid] = {"status": "small"}                     # the original is already that small
            continue
        f = os.path.join(folder(), name)
        with LK:
            j = JOBS.get(name)
            if os.path.isfile(f):
                try:
                    os.utime(f)                                # "last used", for the clean-up
                except OSError:
                    pass
                out[vid] = {"status": "ready", "url": "/api/editor/proxy/file?name=" + name}
                continue
            if j is None or (retry and j["status"] == "error"):
                j = JOBS[name] = {"name": name, "src": a["path"], "h": h, "dur": a.get("dur") or 0, "status": "queued", "pct": 0.0,
                                  "error": None, "proc": None, "drop": False}
                WAKE.set()
            out[vid] = {"status": j["status"], "pct": round(j["pct"], 1)}
            if j["error"]:
                out[vid]["error"] = j["error"]
    return out


def info():
    try:
        fs = [os.path.join(folder(), f) for f in os.listdir(folder()) if f.endswith(".mp4")]
        return {"count": len(fs), "bytes": sum(os.path.getsize(f) for f in fs)}
    except OSError:
        return {"count": 0, "bytes": 0}


def clear():
    """Delete every proxy and forget the queue (they are rebuilt when asked for again)."""
    with LK:
        for j in JOBS.values():
            j["drop"] = True
            if j["proc"]:
                j["proc"].kill()
        JOBS.clear()
    _sweep(lambda f: True)
    return info()


def _sweep(gone):
    try:
        names = os.listdir(folder())
    except OSError:
        return
    for n in names:
        f = os.path.join(folder(), n)
        try:
            if gone(f):
                os.remove(f)
        except OSError:
            pass                                               # being served right now: next time


def sweep_old(now=None):
    """Start-up clean-up: half-written files and proxies nobody asked for in settings proxy_days."""
    import cleanup                                    # (late: cleanup imports this module)
    cleanup.execute(cleanup.plan(now=now, rules=("proxy",)))


def run(j):
    """Build one proxy (blocking)."""
    os.makedirs(folder(), exist_ok=True)
    dst = os.path.join(folder(), j["name"])
    part = dst + ".part"
    with LK:
        if j["drop"]:
            return
        j["status"] = "running"
        p = j["proc"] = subprocess.Popen(command(j["src"], part, j["h"]), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    err = []
    t = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    t.start()
    for line in p.stdout:
        m = re.match(rb"out_time_us=(\d+)", line)
        if m and j["dur"]:
            j["pct"] = min(99.0, int(m.group(1)) / 1e4 / j["dur"])
    p.wait()
    t.join(5)
    p.stdout.close()
    p.stderr.close()
    with LK:
        j["proc"] = None
        try:
            if j["drop"]:
                if os.path.exists(part):
                    os.remove(part)
            elif p.returncode == 0:
                os.replace(part, dst)
                JOBS.pop(j["name"], None)
                log("editor: proxy %s ready" % j["name"])
            else:
                raise OSError((b"".join(err).decode("utf8", "replace").strip() or "ffmpeg %d" % p.returncode)[-400:])
        except OSError as e:
            j.update(status="error", error=str(e))
            log("editor: proxy %s failed: %s" % (j["name"], e))
            if os.path.exists(part):
                os.remove(part)


def worker():
    sweep_old()
    while True:
        with LK:
            j = next((x for x in JOBS.values() if x["status"] == "queued"), None)
        if not j:
            WAKE.wait(5)
            WAKE.clear()
            continue
        try:
            run(j)
        except Exception as e:                                  # a broken source must not end the worker
            j.update(status="error", error=str(e), proc=None)
            log("editor: proxy %s failed: %s" % (j["name"], e))
