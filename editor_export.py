"""Editor export: renders a project to MP4 with ffmpeg and adds it to the video library (mode 'edit').

Video: one ffmpeg input per clip, each normalised in the filter graph (fps -> trim -> scale/pad -> sar/format); every video
track becomes a full-length concat of clips and gaps (black on the base track, transparent above) and the tracks are
overlaid bottom to top. Audio: mixed in numpy (same maths as the browser preview) and fed to ffmpeg as raw float32.
The graph goes to ffmpeg as a file (-/filter_complex) so long projects never hit the Windows command-line limit."""
import math, os, subprocess, threading, time, uuid

import common as C
import editor
import editor_titles
from common import LK, Msg, log

CACHE = os.path.join(C.HERE, "editor_cache")
SR = 48000
JOBS = []
COND = threading.Condition()
FPS_EXPR = {23.976: "24000/1001", 29.97: "30000/1001"}


def fps_expr(fps):
    return FPS_EXPR.get(fps) or ("%d" % fps if float(fps).is_integer() else "%g" % fps)


def db2lin(db):
    return 10 ** (float(db) / 20.0)


def pan_gains(pan):
    """Constant-power pan, normalised so the centre is unity on both channels."""
    a = (max(-1.0, min(1.0, float(pan))) + 1) * math.pi / 4
    return math.cos(a) * math.sqrt(2), math.sin(a) * math.sqrt(2)


def _dur(c):
    return c["src_out"] - c["src_in"]


# ---------------------------------------------------------------- video graph (pure, deterministic)
def _scale(fit, w, h, alpha):
    pad_col = "black@0" if alpha else "black"
    if fit == "fill":
        return "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d" % (w, h, w, h)
    if fit == "stretch":
        return "scale=%d:%d" % (w, h)
    return "scale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=%s" % (w, h, w, h, pad_col)


def _num(v):
    return ("%.6f" % v).rstrip("0").rstrip(".") or "0"


BEZ_PIECES = 1200                    # budget of linear pieces for the bezier segments of one curve (at least 240 per segment)


def curve_expr(keys, var, rng=None):
    """ffmpeg expression for a keyframe list; `var` is the clip-relative frame. Same shapes as editor.curve_at.
    A bezier has no closed form, so it is written as one linear piece per frame (coarser only for segments of many seconds).
    The pieces are searched as a balanced tree: the nesting stays shallow however many there are."""
    nbez = sum(1 for a, b in zip(keys, keys[1:]) if a.get("ease") == "bezier" and a["v"] != b["v"])
    cap = max(240, BEZ_PIECES // max(1, nbez))
    pieces = []                                  # (end frame, expression)
    for a, b in zip(keys, keys[1:]):
        u = "((%s-(%d))/%d)" % (var, a["t"], b["t"] - a["t"])
        ease = a.get("ease")
        if ease == "hold" or a["v"] == b["v"]:
            pieces.append((b["t"], _num(a["v"])))
        elif ease == "bezier":
            marks = list(range(a["t"], b["t"], max(1, -(-(b["t"] - a["t"]) // cap)))) + [b["t"]]
            vals = [editor.curve_at([a, b], m, 0.0, rng) for m in marks]
            for t0, t1, v0, v1 in zip(marks, marks[1:], vals, vals[1:]):
                pieces.append((t1, "(%s+(%s)*(%s-(%d))/%d)" % (_num(v0), _num(v1 - v0), var, t0, t1 - t0)))
        else:
            f = {"in": "pow(%s,2)" % u, "out": "(1-pow(1-%s,2))" % u, "inout": "(pow(%s,2)*(3-2*%s))" % (u, u)}.get(ease, u)
            pieces.append((b["t"], "(%s+(%s)*%s)" % (_num(a["v"]), _num(b["v"] - a["v"]), f)))

    def tree(lo, hi):
        if hi - lo == 1:
            return pieces[lo][1]
        mid = (lo + hi) // 2
        return "if(lt(%s,%d),%s,%s)" % (var, pieces[mid - 1][0], tree(lo, mid), tree(mid, hi))

    last = _num(keys[-1]["v"])
    expr = "if(lt(%s,%d),%s,%s)" % (var, keys[-1]["t"], tree(0, len(pieces)), last) if pieces else last
    return "if(lt(%s,%d),%s,%s)" % (var, keys[0]["t"], _num(keys[0]["v"]), expr)


def needs_compose(c):
    """True when a video clip has to be drawn onto a canvas: titles and images (they may be transparent), transform or opacity."""
    if c.get("asset", {}).get("type") in ("title", "image"):
        return True
    if any(c.get(k) is not None and c[k] != d for k, d in editor.STATIC_PARAMS.items()):
        return True
    return any((c.get("curves") or {}).get(k) for k in editor.PARAMS["video"])


def _compose(c, head, lab, pre, take, W, H, F, fx, fmt, tb, bg):
    """Graph lines for a transformed clip: scaled / faded foreground overlaid on a canvas of the track's background."""
    curves = c.get("curves") or {}

    def param(name, var):
        """-> (constant, None) or (None, expression)"""
        keys = curves.get(name)
        if keys:
            return None, curve_expr(keys, var, editor.PARAMS["video"][name])
        return c.get(name, editor.STATIC_PARAMS[name]), None

    # clip-relative frame from the timestamp: the `n` of scale / overlay with eval=frame runs one frame ahead
    frame = "(floor(t*%.9f+0.5)-%d)" % (F, pre)
    chain = head + ",format=yuva420p,%s,setsar=1" % _scale(c.get("fit", "fit"), W, H, True)
    keys = curves.get("opacity")
    if keys:                                     # lutyuv has no frame variable: one command per frame where the value changes
        cmds, last = [], None
        for n in range(take):
            v = _num(editor.curve_at(keys, n - pre, 1.0, (0.0, 1.0)))
            if v != last:
                cmds.append("%.6f lutyuv@op_%s a val*%s" % (max(0.0, (n - 0.5) / F), lab, v))
                last = v
        first = _num(editor.curve_at(keys, -pre, 1.0, (0.0, 1.0)))
        chain += ",sendcmd=c='%s',lutyuv@op_%s=a='val*%s'" % (";".join(cmds), lab, first)
    elif c.get("opacity", 1.0) != 1.0:
        chain += ",lutyuv=a='val*%s'" % _num(c["opacity"])
    s, sx = param("scale", frame)
    if sx or s != 1.0:
        e = sx or _num(s)
        chain += ",scale=w='max(2,trunc(iw*(%s)/2)*2)':h='max(2,trunc(ih*(%s)/2)*2)':eval=frame" % (e, e)
    pos = []
    for name in ("x", "y"):
        v, e = param(name, frame)
        pos.append(e or _num(v))
    col = "black@0" if bg is None else bg
    return [chain + "[%s_fg]" % lab,
            "color=c=%s:s=%dx%d:r=%s:d=%.6f,format=%s,trim=end_frame=%d,setsar=1,settb=%s[%s_bg]" % (col, W, H, fx, (take + 1) / F, fmt, take, tb, lab),
            "[%s_fg]settb=%s[%s_f2]" % (lab, tb, lab),
            "[%s_bg][%s_f2]overlay=x='(W-w)/2+(%s)':y='(H-h)/2+(%s)':eval=frame:eof_action=repeat:format=auto,trim=end_frame=%d,format=%s,setsar=1,settb=%s[%s]"
            % (lab, lab, pos[0], pos[1], take, fmt, tb, lab)]


def _effects(lines, lab, ein, eout, n, W, H, F, fx, fmt, tb, bg):
    """One-sided effects: the xfade of clip segment `lab` (n frames) from / to nothing, so its length stays. On the base
    track nothing is the background colour (bg); on an upper track (bg None) a fully transparent copy of the clip itself,
    which keeps the colours while it fades and lets wipes and slides uncover the tracks below. -> new label"""
    todo = [(k, x) for k, x in (("in", ein), ("out", eout)) if x]
    blanks = {}
    if bg is None:
        main = lab + "_m"
        lines.append("[%s]split=%d[%s]%s" % (lab, len(todo) + 1, main, "".join("[%s_%s0]" % (lab, k) for k, _ in todo)))
        for k, x in todo:
            first = 0 if k == "in" else n - x["dur"]
            blanks[k] = "%s_%s" % (lab, k)
            lines.append("[%s_%s0]trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS,lutyuv=a=0,settb=%s[%s]"
                         % (lab, k, first, first + x["dur"], tb, blanks[k]))
        lab = main
    else:
        for k, x in todo:
            blanks[k] = "%s_%s" % (lab, k)
            lines.append("color=c=%s:s=%dx%d:r=%s:d=%.6f,format=%s,trim=end_frame=%d,setsar=1,settb=%s[%s]"
                         % (bg, W, H, fx, (x["dur"] + 1) / F, fmt, x["dur"], tb, blanks[k]))
    for k, x in todo:
        typ = x["type"]
        if bg is None and typ in ("fadeblack", "fadewhite"):
            typ = "fade"                                    # a colour dip would black out the tracks underneath
        pair = (blanks[k], lab) if k == "in" else (lab, blanks[k])
        out = "%s_x%s" % (lab, k)
        lines.append("[%s][%s]xfade=transition=%s:duration=%.6f:offset=%.6f,settb=%s[%s]"
                     % (pair[0], pair[1], typ, x["dur"] / F, 0 if k == "in" else (n - x["dur"]) / F, tb, out))
        lab = out
    return lab


def build(project, assets, total=None, rng=None):
    """-> (input_args, graph_text, total_frames). `assets` maps clip id -> resolved asset ({path, kind}).
    `rng` = (a, b) renders only timeline frames [a, b); the clips are built as for the whole timeline up to b and then cut."""
    s = project["settings"]
    W, H, F = s["w"], s["h"], s["fps"]
    fx = fps_expr(F)
    tb = "1/%s" % fx if "/" not in fx else "%s/%s" % tuple(reversed(fx.split("/")))
    T = rng[1] if rng else total if total is not None else editor.end_frame(project)
    if T <= 0 or (rng and not 0 <= rng[0] < rng[1]):
        raise Msg("err.ed_empty", "The timeline is empty")
    vtracks = [t for t in project["tracks"] if t["kind"] == "video" and not t.get("mute")]
    vtracks.reverse()                                   # bottom (base) first
    args, lines, layers = [], [], []
    for ti, tr in enumerate(vtracks):
        alpha = ti > 0
        fmt = "yuva420p" if alpha else "yuv420p"
        clips = sorted((c for c in project["clips"] if c["track"] == tr["id"]), key=lambda c: c["start"])
        if alpha and not clips:
            continue
        sp = editor.spans(project)
        mine = [x for x in project.get("transitions") or [] if x["track"] == tr["id"]]
        xin = {x["b"]: x for x in mine if x.get("a") and x.get("b")}
        fx_in = {x["b"]: x for x in mine if not x.get("a")}          # effects on one clip: against nothing
        fx_out = {x["a"]: x for x in mine if not x.get("b")}
        segs, pos = [], 0
        for c in clips:
            if c["start"] >= T:
                break
            if c["start"] > pos:
                segs.append({"kind": "gap", "n": c["start"] - pos})
            n = min(_dur(c), T - c["start"])
            ein, eout = fx_in.get(c["id"]), fx_out.get(c["id"])
            if eout and c["start"] + _dur(c) - eout["dur"] >= T:
                eout = None                                      # begins behind what is rendered
            # an effect is timed against the whole clip: where it reaches past T, build all of it and cut afterwards
            full = _dur(c) if eout or (ein and ein["dur"] > n) else n
            segs.append({"kind": "clip", "c": c, "n": full, "cut": n, "ein": ein, "eout": eout})
            pos = c["start"] + n
        if pos < T:
            segs.append({"kind": "gap", "n": T - pos})
        cur, curlen, k_out = None, 0, 0
        for si, sg in enumerate(segs):
            lab = "t%ds%d" % (ti, si)
            if sg["kind"] == "gap":
                n = sg["n"]
                col = "black@0" if alpha else s.get("bg", "#000000").replace("#", "0x")
                lines.append("color=c=%s:s=%dx%d:r=%s:d=%.6f,format=%s,trim=end_frame=%d,setsar=1,settb=%s[%s]" % (col, W, H, fx, (n + 1) / F, fmt, n, tb, lab))
                seglen = n
            else:
                c, n = sg["c"], sg["n"]
                a = assets[c["id"]]
                pre, post = sp[c["id"]]["pre"], sp[c["id"]]["post"]
                still = a["kind"] == "image"
                src_len = None if still or not a.get("dur") else int(a["dur"] * F + 1e-6)
                pre_take = pre if still else min(pre, c["src_in"])                      # real frames before src_in ...
                post_take = post if still or src_len is None else max(0, min(post, src_len - c["src_out"]))
                pad_pre, pad_post = pre - pre_take, post - post_take                     # ... the rest is a frozen frame
                take = pre_take + n + post_take
                k = _count_inputs(args)
                if still:
                    args += ["-loop", "1", "-framerate", fx, "-t", "%.6f" % ((take + 2) / F), "-i", a["path"]]
                else:
                    args += ["-ss", "%.6f" % ((c["src_in"] - pre_take) / F), "-t", "%.6f" % ((take + 2) / F), "-i", a["path"]]
                tpad = (",tpad=start=%d:stop=%d:start_mode=clone:stop_mode=clone" % (pad_pre, pad_post)) if pad_pre or pad_post else ""
                head = "[%d:v]setpts=PTS-STARTPTS,fps=%s,trim=end_frame=%d,setpts=PTS-STARTPTS%s" % (k, fx, take, tpad)
                if needs_compose(c):
                    bg = None if alpha else s.get("bg", "#000000").replace("#", "0x")
                    lines += _compose(c, head, lab, pre, n + pre + post, W, H, F, fx, fmt, tb, bg)
                else:
                    lines.append("%s,format=%s,%s,setsar=1,format=%s,settb=%s[%s]" % (head, fmt, _scale(c.get("fit", "fit"), W, H, alpha), fmt, tb, lab))
                seglen = n + pre + post
                if sg["ein"] or sg["eout"]:
                    lab = _effects(lines, lab, sg["ein"], sg["eout"], seglen, W, H, F, fx, fmt, tb, None if alpha else s.get("bg", "#000000").replace("#", "0x"))
                    if sg["cut"] < n:
                        seglen = sg["cut"] + pre + post
                        lines.append("[%s]trim=end_frame=%d,settb=%s[%s_c]" % (lab, seglen, tb, lab))
                        lab += "_c"
            if cur is None:
                cur, curlen = lab, seglen
                continue
            nxt = "t%dj%d" % (ti, k_out)
            k_out += 1
            x = xin.get(sg["c"]["id"]) if sg["kind"] == "clip" else None
            if x:
                d = x["dur"]
                lines.append("[%s][%s]xfade=transition=%s:duration=%.6f:offset=%.6f,settb=%s[%s]" % (cur, lab, x["type"], d / F, (curlen - d) / F, tb, nxt))
                curlen += seglen - d
            else:
                lines.append("[%s][%s]concat=n=2:v=1:a=0,settb=%s[%s]" % (cur, lab, tb, nxt))     # concat outputs 1/1000000; xfade needs equal timebases
                curlen += seglen
            cur = nxt
        out = "trk%d" % ti
        lines.append("[%s]null[%s]" % (cur, out))
        layers.append(out)
    if not layers:
        lines.append("color=c=%s:s=%dx%d:r=%s:d=%.6f,format=yuv420p,trim=end_frame=%d,setsar=1[trk0]"
                     % (s.get("bg", "#000000").replace("#", "0x"), W, H, fx, (T + 1) / F, T))
        layers.append("trk0")
    cur = layers[0]
    for i, up in enumerate(layers[1:]):
        nxt = "ov%d" % i
        lines.append("[%s][%s]overlay=0:0:format=auto:eof_action=pass[%s]" % (cur, up, nxt))
        cur = nxt
    cut = "trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS," % tuple(rng) if rng else ""
    lines.append("[%s]%sformat=yuv420p[vout]" % (cur, cut))
    return args, ";\n".join(lines) + "\n", (T - rng[0] if rng else T)


def _count_inputs(args):
    return sum(1 for a in args if a == "-i")


# ---------------------------------------------------------------- audio mix (numpy)
def _bezier_np(cp, u):
    """editor.ease_u("bezier") for an array."""
    import numpy as np
    x1, y1, x2, y2 = editor.clamp_cp(cp)
    lo, hi = np.zeros(u.shape), np.ones(u.shape)
    for _ in range(24):
        mid = (lo + hi) / 2
        below = editor._bz(mid, x1, x2) < u
        lo = np.where(below, mid, lo)
        hi = np.where(below, hi, mid)
    return editor._bz((lo + hi) / 2, y1, y2)


def curve_np(keys, k, default, rng=None):
    """editor.curve_at for a numpy array of clip-relative frames."""
    import numpy as np
    if not keys:
        return np.full(k.shape, float(default))
    out = np.full(k.shape, float(keys[-1]["v"]))
    out[k <= keys[0]["t"]] = keys[0]["v"]
    for a, b in zip(keys, keys[1:]):
        m = (k >= a["t"]) & (k < b["t"]) & (k > keys[0]["t"])
        u = (k[m] - a["t"]) / (b["t"] - a["t"])
        ease = a.get("ease")
        if ease == "bezier":
            u = _bezier_np(a.get("cp"), u)
        else:
            u = u * 0 if ease == "hold" else u * u if ease == "in" else 1 - (1 - u) ** 2 if ease == "out" else u * u * (3 - 2 * u) if ease == "inout" else u
        v = a["v"] + (b["v"] - a["v"]) * u
        out[m] = np.clip(v, rng[0], rng[1]) if rng else v
    return out


def envelope(c, k, sp):
    """Linear gain of clip c at clip-relative frames k (numpy array; may run into transition handles below 0 / past the end).
    Clip gain, volume keyframes, linear fades on the clip body, equal-power crossfades over transitions. Same maths as EdModel.envAt."""
    import numpy as np
    k = np.asarray(k, dtype=np.float64)
    d = _dur(c)
    g = np.full(k.shape, db2lin(c.get("gain_db", 0)), dtype=np.float64)
    vol = (c.get("curves") or {}).get("volume")
    if vol:
        g *= 10 ** (curve_np(vol, k, 0.0, editor.PARAMS["audio"]["volume"]) / 20.0)
    fi, fo = c.get("fade_in", 0) or 0, c.get("fade_out", 0) or 0
    body = (k >= 0) & (k < d)
    if fi > 0:
        m = body & (k < fi)
        g[m] *= k[m] / fi
    if fo > 0:
        m = body & (k > d - fo)
        g[m] *= (d - k[m]) / fo
    if sp.get("tin"):
        left, right = editor.window(sp["tin"])
        m = k < right
        g[m] *= np.sin(np.clip((k[m] + left) / sp["tin"]["dur"], 0, 1) * np.pi / 2)
    if sp.get("tout"):
        left, right = editor.window(sp["tout"])
        m = k >= d - left
        g[m] *= np.cos(np.clip((k[m] - (d - left)) / sp["tout"]["dur"], 0, 1) * np.pi / 2)
    g[(k < -sp.get("pre", 0)) | (k >= d + sp.get("post", 0))] = 0
    return g


def mix(project, assets, decode, total):
    """Float32 (2, n) mix of all audible audio clips over `total` frames. `decode(path)` -> float32 (2, m) at 48 kHz or None."""
    import numpy as np
    F = project["settings"]["fps"]
    n_total = int(round(total / F * SR))
    out = np.zeros((2, n_total), dtype=np.float32)
    atracks = [t for t in project["tracks"] if t["kind"] == "audio"]
    solo = any(t.get("solo") for t in atracks)
    cache = {}
    spans = editor.spans(project)
    for tr in atracks:
        if tr.get("mute") or (solo and not tr.get("solo")):
            continue
        tl, trr = pan_gains(tr.get("pan", 0))
        tg = db2lin(tr.get("gain_db", 0))
        for c in project["clips"]:
            if c["track"] != tr["id"]:
                continue
            path = assets[c["id"]]["path"]
            if path not in cache:
                cache[path] = decode(path)
            src = cache[path]
            if src is None:
                continue
            sp = spans[c["id"]]
            pre, post = sp["pre"], sp["post"]
            # samples of the clip incl. transition handles: k (frames, clip-relative) runs from -pre to dur+post
            first = int(round((c["start"] - pre) / F * SR))
            n = int(round((_dur(c) + pre + post) / F * SR))
            lo, hi = max(0, first), min(n_total, first + n)
            if hi <= lo:
                continue
            idx = np.arange(lo - first, hi - first)
            k = idx / SR * F - pre
            s_src = int(round((c["src_in"] - pre) / F * SR)) + idx          # source sample per output sample (may be < 0 or past the end)
            ok = (s_src >= 0) & (s_src < src.shape[1])
            seg = np.zeros((2, idx.size), dtype=np.float32)
            seg[:, ok] = src[:, s_src[ok]]
            env = (envelope(c, k, sp) * tg).astype(np.float32)
            pan = (c.get("curves") or {}).get("pan")
            if pan:
                ang = (np.clip(curve_np(pan, k, c.get("pan", 0)), -1, 1) + 1) * np.pi / 4
                cl, cr = (np.cos(ang) * math.sqrt(2)).astype(np.float32), (np.sin(ang) * math.sqrt(2)).astype(np.float32)
            else:
                cl, cr = pan_gains(c.get("pan", 0))
            out[0, lo:hi] += seg[0] * env * cl * tl
            out[1, lo:hi] += seg[1] * env * cr * trr
    return out


# ---------------------------------------------------------------- jobs
def _summary(j):
    return {k: j.get(k) for k in ("id", "project_id", "name", "status", "label", "pct", "error", "out_id", "t0", "t1", "wall_s", "frames", "preview", "range")}


def _range(v):
    """[a, b] in timeline frames, or None for the whole timeline."""
    if isinstance(v, (list, tuple)) and len(v) == 2:
        a, b = editor._int(v[0], 0, editor.MAX_FRAMES, 0), editor._int(v[1], 0, editor.MAX_FRAMES, 0)
        if b > a:
            return [a, b]
    return None


def preview_file(jid):
    """Path of a finished range preview, or None."""
    import re
    if not re.fullmatch(r"[0-9a-f]{10}", jid or ""):
        return None
    f = os.path.join(CACHE, "preview_%s.mp4" % jid)
    return f if os.path.isfile(f) else None


def _trim_previews(keep=4):
    try:
        fs = sorted((os.path.join(CACHE, f) for f in os.listdir(CACHE) if f.startswith("preview_")), key=os.path.getmtime)
        for f in fs[:-keep]:
            os.remove(f)
    except OSError:
        pass


def state():
    with LK:
        return {"jobs": [_summary(j) for j in reversed(JOBS[-10:])]}


def submit(pid, opts=None):
    p = editor.get(pid)
    o = opts or {}
    j = {"id": uuid.uuid4().hex[:10], "project_id": pid, "name": p["name"], "status": "queued", "label": "ed.ph_wait", "pct": 0,
         "crf": int(editor._num(o.get("crf"), 10, 35, 18)), "preset": o.get("preset") if o.get("preset") in ("veryfast", "fast", "medium", "slow") else "medium",
         "range": _range(o.get("range")), "preview": bool(o.get("preview")),
         "cancel": False, "proc": None, "t_submit": time.time()}
    with COND:
        JOBS.append(j)
        del JOBS[:-30]
        COND.notify_all()
    return {"id": j["id"]}


def cancel(jid):
    with LK:
        for j in JOBS:
            if j["id"] == jid and j["status"] in ("queued", "running"):
                j["cancel"] = True
                if j["status"] == "queued":
                    j.update(status="cancelled", label="job.s_cancelled")
                elif j.get("proc"):
                    try:
                        j["proc"].terminate()
                    except Exception:
                        pass


def _decode(path):
    import joiner
    return joiner._audio(path)


def _assets(p):
    """Resolve every clip of the project (titles are painted into the cache)."""
    s = p["settings"]
    os.makedirs(CACHE, exist_ok=True)
    assets = {}
    for c in p["clips"]:
        a = editor.resolve(c["asset"])
        if a["kind"] == "title":
            a = {"path": editor_titles.cache_file(c.get("title"), s["w"], s["h"], CACHE), "kind": "image", "dur": None, "audio": False}
        assets[c["id"]] = a
    return assets


# ---------------------------------------------------------------- timeline range -> LTX audio-to-video
A2V_FPS = (24, 25, 48, 50)


def a2v_source(project, rng, fps, frames):
    """Input files for generating a video to a stretch of the timeline: the mix of range `rng` (project frames) as a WAV
    that lasts exactly `frames` / `fps` seconds (the LTX length, usually a little past the Out point) and, when a clip
    is visible at the In point, that picture - rendered like the export, from the originals.
    Returns {"audio": drafts audio info, "image": drafts image info or None}."""
    import base64, io, wave
    import numpy as np
    import drafts
    p = editor.normalize(project)
    s = p["settings"]
    F = s["fps"]
    rng = _range(rng)
    fps, frames = int(editor._num(fps, 1, 120, 0)), int(editor._num(frames, 0, 100000, 0))
    if not rng or fps not in A2V_FPS or not 9 <= frames <= 481 or frames % 8 != 1:
        raise Msg("err.ed_a2v_range", "This range cannot be used for video generation")
    if editor.overlaps(p):
        raise Msg("err.ed_overlap", "Clips overlap on a track")
    a, b = rng
    assets = _assets(p)
    s0, n = int(round(a / F * SR)), int(round(frames / fps * SR))
    part = mix(p, assets, _decode, a + frames / fps * F)[:, s0:s0 + n]
    part = np.pad(part, ((0, 0), (0, n - part.shape[1])))
    heard = part[:, :int(round((b - a) / F * SR))]
    if not heard.size or float(np.abs(heard).max()) < 1e-4:
        raise Msg("err.ed_a2v_silent", "There is nothing to hear in this range")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(part, -1.0, 1.0).T * 32767).astype("<i2").tobytes())
    audio = drafts.save_audio_upload("timeline.wav", "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode())
    return {"audio": audio, "image": _still(p, assets, a)}


def _still(p, assets, f):
    """The picture at timeline frame f as a drafts image, or None when no clip is visible there."""
    import base64
    import drafts
    shown = {t["id"] for t in p["tracks"] if t["kind"] == "video" and not t.get("mute")}
    if not any(c["track"] in shown and c["start"] <= f < c["start"] + _dur(c) for c in p["clips"]):
        return None
    tag = uuid.uuid4().hex[:10]
    gfile, out = os.path.join(CACHE, "still_%s.txt" % tag), os.path.join(CACHE, "still_%s.png" % tag)
    try:
        args, graph, _ = build(p, assets, editor.end_frame(p), [f, f + 1])
        with open(gfile, "w", encoding="utf8") as fh:
            fh.write(graph)
        r = subprocess.run([C.find_bin("ffmpeg"), "-y", "-v", "error"] + args + ["-/filter_complex", gfile, "-map", "[vout]", "-frames:v", "1", out],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=C.NOWIN)
        if r.returncode != 0 or not os.path.isfile(out):
            raise Msg("err.ed_render", "Render failed: {m}", m=(r.stderr or "ffmpeg %d" % r.returncode)[-300:])
        with open(out, "rb") as fh:
            return drafts.save_upload("timeline.png", "data:image/png;base64," + base64.b64encode(fh.read()).decode())
    finally:
        for x in (gfile, out):
            try:
                os.remove(x)
            except OSError:
                pass


def run(j):
    import numpy as np
    import create
    p = editor.get(j["project_id"])
    if editor.overlaps(p):
        raise Msg("err.ed_overlap", "Clips overlap on a track")
    s = p["settings"]
    F = s["fps"]
    assets = _assets(p)
    T = editor.end_frame(p)
    if T <= 0:
        raise Msg("err.ed_empty", "The timeline is empty")
    rng = j.get("range")
    if rng:
        rng = [min(rng[0], T), min(rng[1], T)]
        if rng[1] <= rng[0]:
            raise Msg("err.ed_range", "The range lies behind the end of the timeline")
    n_out = rng[1] - rng[0] if rng else T
    raw = os.path.join(CACHE, "exp_%s.f32" % j["id"])
    gfile = os.path.join(CACHE, "exp_%s.txt" % j["id"])
    if j.get("preview"):
        rel, out = None, os.path.join(CACHE, "preview_%s.mp4" % j["id"])
    else:
        rel = "studio/edit_%s_%s.mp4" % (time.strftime("%Y%m%d_%H%M%S"), j["id"][:4])
        out = os.path.join(C.OUT, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(out), exist_ok=True)
    try:
        j.update(label="ed.ph_audio", pct=1)
        a = mix(p, assets, _decode, rng[1] if rng else T)
        if rng:
            a = a[:, int(round(rng[0] / F * SR)):].copy()
        peak = float(np.abs(a).max()) if a.size else 0.0
        if peak > 1.0:
            log("editor export: mix peaks at %.2f (%.1f dBFS) - clipped" % (peak, 20 * math.log10(peak)))
        np.clip(a, -1.0, 1.0, out=a)
        a.T.astype("<f4").tofile(raw)
        if j["cancel"]:
            raise Msg("ed.cancelled", "Cancelled")
        args, graph, _ = build(p, assets, T, rng)
        vmap, crf, preset = "[vout]", j["crf"], j["preset"]
        if j.get("preview"):                       # quick and small: same graph, scaled down at the very end
            crf, preset = 23, "veryfast"
            if max(s["w"], s["h"]) > 960:
                graph = graph.rstrip("\n") + ";\n[vout]scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2[vsmall]\n"
                vmap = "[vsmall]"
        with open(gfile, "w", encoding="utf8") as fh:
            fh.write(graph)
        na = _count_inputs(args)
        cmd = [C.find_bin("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1"] + args + \
              ["-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", raw, "-/filter_complex", gfile,
               "-map", vmap, "-map", "%d:a" % na, "-frames:v", str(n_out), "-r", fps_expr(F),
               "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "256k", "-t", "%.6f" % (n_out / F), "-movflags", "+faststart", out]
        j.update(label="ed.ph_render", pct=2, frames=n_out)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=C.NOWIN)
        j["proc"] = proc
        err_lines = []
        et = threading.Thread(target=lambda: err_lines.extend(proc.stderr.read().splitlines()[-20:]), daemon=True)
        et.start()
        total_us = (rng[1] if rng else T) / F * 1e6
        for line in proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    j["pct"] = max(j["pct"], min(99, 2 + 97 * int(line.split("=", 1)[1]) / total_us))
                except ValueError:
                    pass
        rc = proc.wait()
        et.join(5)
        proc.stdout.close()
        proc.stderr.close()
        if j["cancel"]:
            raise Msg("ed.cancelled", "Cancelled")
        if rc != 0 or not os.path.isfile(out):
            raise Msg("err.ed_render", "Render failed: {m}", m=(" | ".join(err_lines[-4:]) or "ffmpeg %d" % rc)[:300])
    except BaseException:
        if os.path.isfile(out):
            try:
                os.remove(out)
            except OSError:
                pass
        raise
    finally:
        for f in (raw, gfile):
            try:
                os.remove(f)
            except OSError:
                pass
    tid = j["id"]
    if j.get("preview"):
        _trim_previews()
        return
    thumb = create.make_thumb(rel, tid)
    ff = create.ffprobe_info(out) or {}
    entry = {"id": tid, "created": time.time(), "title": ("✂ " + p["name"])[:70], "thumb": thumb, "file": rel,
             "file_mb": round(os.path.getsize(out) / 2 ** 20, 2), "params": dict(create.DEF, prompt=p["name"], fps=s["fps"], width=s["w"], height=s["h"],
             editor={"project_id": p["id"], "rev": p["rev"]}), "final_prompt": "", "wall_s": round(time.time() - j["t0"], 1), "inputs": {},
             "enh_seed": None, "vram_peak": 0, "ram_peak": 0, "rss_peak": 0, "util_avg": 0,
             "w": s["w"], "h": s["h"], "sec": round(n_out / F, 2), "frames": n_out, "fps": round(F) if float(F).is_integer() else F,
             "mode": "edit", "seed": 0, "audio": True, "upscale": False, "ffprobe": ff, "editor": {"project_id": p["id"], "rev": p["rev"]}}
    with LK:
        create.LIB["items"].append(entry)
        create._lib_save()
    j["out_id"] = tid


def worker():
    while True:
        with COND:
            j = next((x for x in JOBS if x["status"] == "queued"), None)
            while j is None:
                COND.wait(timeout=2.0)
                j = next((x for x in JOBS if x["status"] == "queued"), None)
        if not C.acquire("editor"):            # LTX / image jobs own the machine (RAM) - wait for them
            time.sleep(2)
            continue
        j.update(status="running", label="ed.ph_audio", t0=time.time())
        try:
            run(j)
            j.update(status="ok", label="job.s_ok", pct=100)
            log("editor export %s: %s (%.1f s)" % (j["id"], j["name"], time.time() - j["t0"]))
        except Msg as e:
            if j["cancel"]:
                j.update(status="cancelled", label="job.s_cancelled")
            else:
                j.update(status="error", label="job.s_error", error={"key": e.key, "text": e.text, "params": e.params})
            log("editor export %s: %s" % (j["id"], e.text))
        except Exception as e:
            j.update(status="error", label="job.s_error", error={"key": "err.generic", "text": "{m}", "params": {"m": str(e)[:300]}})
            log("editor export %s error: %s" % (j["id"], e))
        finally:
            j["proc"] = None
            j["t1"] = time.time()
            j["wall_s"] = round(j["t1"] - j.get("t0", j["t1"]), 1)
            C.release("editor")
