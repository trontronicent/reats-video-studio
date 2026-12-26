"""Video editor projects: storage (one JSON per project, rev-checked autosave), validation and asset resolution.

Time is always in integer frames at the project fps. A clip shows source frames [src_in, src_out) of its asset (source time
= frame / project fps) starting at timeline frame `start`. Tracks are listed top to bottom; the lowest video track is the base."""
import filecmp, json, math, os, re, shutil, threading, time, uuid

import common as C
import libstore
from common import Msg, log

DIR = os.path.join(C.HERE, "editor_projects")
LK = threading.RLock()
SCHEMA = 1                         # raise it with every new project field: an older studio must refuse the file, not trim it
FPS_CHOICES = (12, 15, 16, 20, 23.976, 24, 25, 29.97, 30, 48, 50, 60)
FITS = ("fit", "fill", "stretch")
SNAP_DIVS = ("bar", "1/2", "1/4", "1/8", "1/16", "1/4T", "1/8T")     # beat grid snap resolutions (static/editor_grid.js)
KINDS = {"video": ("video", "image", "title"), "audio": ("audio", "video_audio")}
# animatable clip parameters: name -> (min, max). Same table as EdModel.PARAMS
# crop_*: percent of the picture cut away at that edge (opposite edges together at most CROP_MAX); rot: degrees clockwise
PARAMS = {"video": {"opacity": (0.0, 1.0), "scale": (0.05, 8.0), "x": (-4000.0, 4000.0), "y": (-4000.0, 4000.0),
                    "crop_l": (0.0, 95.0), "crop_r": (0.0, 95.0), "crop_t": (0.0, 95.0), "crop_b": (0.0, 95.0), "rot": (-3600.0, 3600.0)},
          "audio": {"volume": (-60.0, 12.0), "pan": (-1.0, 1.0)}}
STATIC_PARAMS = {"opacity": 1.0, "scale": 1.0, "x": 0.0, "y": 0.0, "crop_l": 0.0, "crop_r": 0.0, "crop_t": 0.0, "crop_b": 0.0, "rot": 0.0}
CROP_MAX = 95.0
GAP_MAX = 200
# tile look (not animatable): name -> (min, max, default), in frame pixels at the tile's settled size. = EdModel.DECOR
DECOR = {"radius": (0.0, 400.0, 0.0), "border_w": (0.0, 100.0, 0.0), "shadow": (0.0, 1.0, 0.0),
         "shadow_blur": (0.0, 200.0, 24.0), "shadow_x": (-200.0, 200.0, 0.0), "shadow_y": (-200.0, 200.0, 12.0)}
BORDER_COLOR = "#ffffff"
EASES = ("linear", "inout", "in", "out", "hold", "bezier")
BEZ_DEF = (0.42, 0.0, 0.58, 1.0)
BEZ_Y = (-10.0, 10.0)              # bezier handles may overshoot far; the parameter range still applies
TITLE_POS = ("top", "center", "bottom")
TITLE_SIZE = (1.0, 40.0)           # font size in percent of the frame height
MAX_KEYS = 200
IMAGE_DEF_S = 3.0
# xfade transition names (video); audio cuts only know the equal-power crossfade
XF_TYPES = ("fade", "dissolve", "fadeblack", "fadewhite", "wipeleft", "wiperight", "wipeup", "wipedown", "slideleft", "slideright",
            "slideup", "slidedown", "circleopen", "circleclose", "radial", "smoothleft", "smoothright", "pixelize", "zoomin", "hblur")
AUDIO_XF = "crossfade"
DAMAGED = "err.ed_project_damaged"
MAX_FRAMES = 60 * 60 * 60          # 1 h at 60 fps


def _path(pid):
    if not re.fullmatch(r"p_[0-9a-f]{12}", pid or ""):
        raise Msg("err.ed_project_missing", "Project not found")
    return os.path.join(DIR, pid + ".json")


def _write(pid, data):
    os.makedirs(DIR, exist_ok=True)
    libstore.write(_path(pid), data)


def is_newer(p):
    """True for a project of a newer studio, whose unknown fields normalize() would drop."""
    v = p.get("schema") if isinstance(p, dict) else None
    return isinstance(v, (int, float)) and v > SCHEMA


def _refuse_newer(p):
    if is_newer(p):
        raise Msg("err.ed_project_newer", "This project was saved by a newer version of the studio. Please update the studio to open it.")


def peek(pid):
    """The file as it is, without the version check: for readers that only look (the origin view)."""
    f = _path(pid)
    for n in range(3):
        try:
            with open(f, encoding="utf8") as fh:
                p = json.load(fh)
            break
        except FileNotFoundError:
            raise Msg("err.ed_project_missing", "Project not found")
        except ValueError:
            p = None
            break
        except OSError:                                   # held by a virus scanner or backup program
            if n == 2:
                raise Msg("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.", name=os.path.basename(f))
            time.sleep(0.2)
    if not isinstance(p, dict):
        raise Msg(DAMAGED, "The project file {name} is damaged. It is kept, and an older copy may be in the backups folder.", name=os.path.basename(f))
    return p


def _unreadable(full, st, why):
    """The list entry of a project that is there but cannot be read: it must not just vanish from the list."""
    pid, name = os.path.basename(full)[:-5], ""
    try:
        with open(full, encoding="utf8", errors="replace") as fh:
            m = re.search(r'^ "name": (".*"),?$', fh.read(5000), re.M)       # near the top, often still legible
        name = str(json.loads(m.group(1))) if m else ""
    except (OSError, ValueError):
        pass
    return {"id": pid, "name": name or pid, "updated": st.st_mtime, "created": st.st_mtime, "clips": 0, "frames": 0, "fps": 24,
            "newer": False, "unreadable": why}


def _damaged_aside(pid):
    f = _path(pid)
    if any(filecmp.cmp(f, c, shallow=False) for c in libstore.damaged_copies(f)):
        return                         # kept by an earlier try
    dst = "%s.damaged-%s-%s" % (f, time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:4])
    shutil.copyfile(f, dst)            # a copy: if the new version cannot be written, the project is still there to try again
    log("editor: damaged project file kept as %s" % os.path.basename(dst))


def _read(pid):
    p = peek(pid)
    _refuse_newer(p)
    old = [c for c in p.get("clips") or [] if (c.get("asset") or {}).get("type") == "title" and not (c.get("title") or {}).get("wrap")]
    if old:
        import editor_titles                          # (it imports this module)
        for c in old:
            editor_titles.upgrade(c, p["settings"]["w"], p["settings"]["h"])
    return p


def new_project(name="", w=1280, h=704, fps=24):
    return {"id": "p_" + uuid.uuid4().hex[:12], "schema": SCHEMA, "name": (name or "").strip()[:80] or "Projekt",
            "created": time.time(), "updated": time.time(), "rev": 0,
            "settings": {"w": w, "h": h, "fps": fps, "sample_rate": 48000, "bg": "#000000"},
            "tracks": [{"id": "v1", "kind": "video", "name": "V1", "mute": False, "lock": False},
                       {"id": "a1", "kind": "audio", "name": "A1", "mute": False, "solo": False, "lock": False, "gain_db": 0.0, "pan": 0.0}],
            "clips": [], "transitions": [], "markers": []}


def _num(v, lo, hi, d):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return d
    return d if v != v else max(lo, min(hi, v))


def _int(v, lo, hi, d):
    return int(round(_num(v, lo, hi, d)))


def normalize(p):
    """Clamp and clean a project coming from the browser (unknown keys dropped, ids kept). Raises on structural garbage."""
    if not isinstance(p, dict):
        raise Msg("err.bad_request", "Missing field: {k}", k="project")
    s = p.get("settings") or {}
    fps = _num(s.get("fps"), 1, 120, 24)
    fps = min(FPS_CHOICES, key=lambda f: abs(f - fps))
    out = {"id": p.get("id"), "schema": SCHEMA, "name": str(p.get("name") or "Projekt").strip()[:80] or "Projekt",
           "created": _num(p.get("created"), 0, 1e11, time.time()), "updated": time.time(), "rev": _int(p.get("rev"), 0, 1e12, 0),
           "settings": {"w": _int(s.get("w"), 64, 3840, 1280) // 2 * 2, "h": _int(s.get("h"), 64, 3840, 704) // 2 * 2, "fps": fps,
                        "sample_rate": 48000, "bg": s.get("bg") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(s.get("bg") or "")) else "#000000",
                        "gap": _int(s.get("gap"), 0, GAP_MAX, 0)},
           "tracks": [], "clips": [], "transitions": [], "markers": []}
    ids = set()
    for t in (p.get("tracks") or [])[:32]:
        kind = t.get("kind")
        tid = str(t.get("id") or "")
        if kind not in KINDS or not re.fullmatch(r"[a-z0-9_]{1,24}", tid) or tid in ids:
            continue
        ids.add(tid)
        tr = {"id": tid, "kind": kind, "name": str(t.get("name") or tid.upper())[:24], "mute": bool(t.get("mute")), "lock": bool(t.get("lock"))}
        if kind == "audio":
            tr.update(solo=bool(t.get("solo")), gain_db=_num(t.get("gain_db"), -60, 12, 0.0), pan=_num(t.get("pan"), -1, 1, 0.0))
        out["tracks"].append(tr)
    tkind = {t["id"]: t["kind"] for t in out["tracks"]}
    cids = set()
    for c in (p.get("clips") or [])[:2000]:
        a = c.get("asset") or {}
        cid = str(c.get("id") or "")
        tr = c.get("track")
        if tr not in tkind or a.get("type") not in KINDS[tkind[tr]] or not re.fullmatch(r"[A-Za-z0-9_]{1,32}", cid) or cid in cids:
            continue
        cids.add(cid)
        src_in = _int(c.get("src_in"), 0, MAX_FRAMES, 0)
        src_out = _int(c.get("src_out"), src_in + 1, MAX_FRAMES, src_in + 1)
        cl = {"id": cid, "track": tr, "asset": {"type": a["type"], "id": str(a.get("id") or "")[:64]},
              "src_in": src_in, "src_out": src_out, "start": _int(c.get("start"), 0, MAX_FRAMES, 0)}
        if c.get("link") and re.fullmatch(r"[A-Za-z0-9_]{1,32}", str(c["link"])):
            cl["link"] = str(c["link"])
        if c.get("name"):
            cl["name"] = str(c["name"])[:80]
        if tkind[tr] == "video":
            cl["fit"] = c.get("fit") if c.get("fit") in FITS else "fit"
            for k, dflt in STATIC_PARAMS.items():                   # stored only when they differ from the default
                if c.get(k) is not None:
                    v = _num(c.get(k), *PARAMS["video"][k], dflt)
                    if v != dflt:
                        cl[k] = v
            for k, (lo, hi, dflt) in DECOR.items():
                if c.get(k) is not None:
                    v = _num(c.get(k), lo, hi, dflt)
                    if v != dflt:
                        cl[k] = v
            if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get("border_color") or "")) and c["border_color"].lower() != BORDER_COLOR:
                cl["border_color"] = c["border_color"].lower()
            if a["type"] == "title":
                cl["title"] = _title(c.get("title"))
        else:
            dur = src_out - src_in
            cl.update(gain_db=_num(c.get("gain_db"), -60, 12, 0.0), pan=_num(c.get("pan"), -1, 1, 0.0),
                      fade_in=_int(c.get("fade_in"), 0, dur, 0), fade_out=_int(c.get("fade_out"), 0, dur, 0))
        curves = _curves(c.get("curves"), tkind[tr])
        if curves:
            cl["curves"] = curves
        out["clips"].append(cl)
    clip_ids = {c["id"] for c in out["clips"]}
    for x in (p.get("transitions") or [])[:2000]:
        tr = x.get("track")
        a, b = x.get("a") or None, x.get("b") or None      # one of them may be missing: a one-sided effect
        if tr not in tkind or not (a or b) or (a and a not in clip_ids) or (b and b not in clip_ids):
            continue
        typ = x.get("type") if tkind[tr] == "video" and x.get("type") in XF_TYPES else ("fade" if tkind[tr] == "video" else AUDIO_XF)
        t = {"id": str(x.get("id") or "")[:32] or uuid.uuid4().hex[:8], "track": tr, "a": a, "b": b, "type": typ,
             "dur": _int(x.get("dur"), 2, MAX_FRAMES, 12)}
        if x.get("link") and re.fullmatch(r"[A-Za-z0-9_]{1,32}", str(x["link"])):
            t["link"] = str(x["link"])
        out["transitions"].append(t)
    out["transitions"] = prune(out)
    for m in (p.get("markers") or [])[:500]:
        out["markers"].append({"t": _int(m.get("t"), 0, MAX_FRAMES, 0), "label": str(m.get("label") or "")[:40]})
    out["markers"].sort(key=lambda m: m["t"])
    r = p.get("range")
    if isinstance(r, list) and len(r) == 2:
        a = _int(r[0], 0, MAX_FRAMES, 0)
        b = _int(r[1], 0, MAX_FRAMES, 0)
        if b > a:
            out["range"] = [a, b]
    r = p.get("export_range")                                   # own export start/end, independent of the I/O range
    if isinstance(r, list) and len(r) == 2:
        a = _int(r[0], 0, MAX_FRAMES, 0)
        b = _int(r[1], 0, MAX_FRAMES, 0)
        if b > a:
            out["export_range"] = [a, b]
    g = _project_grid(p.get("grid"), clip_ids)
    if g:
        out["grid"] = g
    return out


def _project_grid(g, clip_ids):
    """project grid: {"mode": "follow", "clip": id|None} (ruler follows a song clip) or a free grid of its own"""
    if not isinstance(g, dict):
        return None
    snap = g.get("snap") if g.get("snap") in SNAP_DIVS else None
    if g.get("mode") == "free":
        import beat_grid
        try:
            out = beat_grid.validate(g)
        except (ValueError, KeyError, TypeError):
            return None
        out["mode"] = "free"
    else:
        c = g.get("clip")
        out = {"mode": "follow", "clip": c if c in clip_ids else None}
    if snap:
        out["snap"] = snap
    if g.get("ruler") == "bars":
        out["ruler"] = "bars"
    return out


def _title(t):
    t = t if isinstance(t, dict) else {}
    col = str(t.get("color") or "")
    return {"text": str(t.get("text") or "")[:500], "size": _num(t.get("size"), *TITLE_SIZE, 12.0), "wrap": bool(t.get("wrap")),
            "color": col if re.fullmatch(r"#[0-9a-fA-F]{6}", col) else "#ffffff",
            "pos": t.get("pos") if t.get("pos") in TITLE_POS else "center", "box": bool(t.get("box"))}


def _curves(curves, kind):
    """Keyframes per parameter, sorted and clamped; t = frames relative to the clip start (may lie outside the clip)."""
    out = {}
    if not isinstance(curves, dict):
        return out
    for name, (lo, hi) in PARAMS[kind].items():
        keys = {}
        for k in (curves.get(name) or [])[:MAX_KEYS]:
            if isinstance(k, dict):
                t = _int(k.get("t"), -MAX_FRAMES, MAX_FRAMES, 0)
                keys[t] = {"t": t, "v": _num(k.get("v"), lo, hi, 0.0), "ease": k.get("ease") if k.get("ease") in EASES else "linear"}
                if keys[t]["ease"] == "bezier":
                    keys[t]["cp"] = clamp_cp(k.get("cp"))
        if keys:
            out[name] = [keys[t] for t in sorted(keys)]
    return out


def clamp_cp(cp):
    """Bezier handles [x1, y1, x2, y2]: x in 0..1 (time must stay monotonic), y may overshoot."""
    if not (isinstance(cp, (list, tuple)) and len(cp) == 4 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in cp)):
        return list(BEZ_DEF)
    return [max(BEZ_Y[0], min(BEZ_Y[1], float(v))) if i % 2 else max(0.0, min(1.0, float(v))) for i, v in enumerate(cp)]


def _bz(s, a, b):
    return 3 * (1 - s) * (1 - s) * s * a + 3 * (1 - s) * s * s * b + s * s * s


def ease_u(ease, u, cp=None):
    if ease == "bezier":
        x1, y1, x2, y2 = clamp_cp(cp)
        lo, hi = 0.0, 1.0
        for _ in range(24):                  # same bisection as EdModel and editor_export.curve_np
            mid = (lo + hi) / 2
            if _bz(mid, x1, x2) < u:
                lo = mid
            else:
                hi = mid
        return _bz((lo + hi) / 2, y1, y2)
    if ease == "hold":
        return 0.0
    if ease == "in":
        return u * u
    if ease == "out":
        return 1 - (1 - u) * (1 - u)
    if ease == "inout":
        return u * u * (3 - 2 * u)
    return u


def curve_at(keys, t, default, rng=None):
    """Value of a keyframe list at clip-relative frame t; `rng` = (lo, hi) limits an overshoot. Same maths as EdModel.curveAt."""
    if not keys:
        return default
    if t <= keys[0]["t"]:
        return keys[0]["v"]
    for a, b in zip(keys, keys[1:]):
        if t < b["t"]:
            v = a["v"] + (b["v"] - a["v"]) * ease_u(a.get("ease"), (t - a["t"]) / (b["t"] - a["t"]), a.get("cp"))
            return max(rng[0], min(rng[1], v)) if rng else v
    return keys[-1]["v"]


def param_at(c, name, k):
    """Value of video parameter `name` of clip c at clip-relative frame k (keys, else the static value). = EdModel.valueAt"""
    keys = (c.get("curves") or {}).get(name)
    base = c.get(name, STATIC_PARAMS[name])
    return curve_at(keys, k, base, PARAMS["video"][name]) if keys else base


def crop_at(c, k):
    """Crop of clip c at frame k as fractions {l, r, t, b}; the second edge of a pair gives way (l + r <= CROP_MAX). = EdModel.cropAt"""
    v = {e: max(0.0, min(CROP_MAX, param_at(c, "crop_" + e, k))) for e in "lrtb"}
    v["r"] = min(v["r"], CROP_MAX - v["l"])
    v["b"] = min(v["b"], CROP_MAX - v["t"])
    return {e: v[e] / 100.0 for e in "lrtb"}


def decor(c):
    """the clip's tile look with defaults filled in, or None when it has none (no corners, border or shadow). = EdModel.decorOf"""
    d = {k: float(c.get(k, v[2])) for k, v in DECOR.items()}
    if d["radius"] <= 0 and d["border_w"] <= 0 and d["shadow"] <= 0:
        return None
    d["border_color"] = c.get("border_color") or BORDER_COLOR
    return d


def settled(c, name):
    """the value a tile settles at, for sizes that cannot follow keys (corners, border, shadow): the static value, or with
    keys the largest key value for the scale (motion presets start or end tiny) and the last key value otherwise. = EdModel.settled"""
    keys = (c.get("curves") or {}).get(name)
    if not keys:
        return c.get(name, STATIC_PARAMS[name])
    return max(k["v"] for k in keys) if name == "scale" else keys[-1]["v"]


def overlaps(project):
    """[(track, clip_a, clip_b)] for clips sharing time on one track (not allowed in phase 1: no transitions yet)."""
    res = []
    by = {}
    for c in project["clips"]:
        by.setdefault(c["track"], []).append(c)
    for tr, cs in by.items():
        cs = sorted(cs, key=lambda c: c["start"])
        for a, b in zip(cs, cs[1:]):
            if a["start"] + a["src_out"] - a["src_in"] > b["start"]:
                res.append((tr, a["id"], b["id"]))
    return res


def halves(d):
    """A transition of d frames is centred on the cut: L frames before it, R after (L + R = d)."""
    left = d // 2
    return left, d - left


def window(x):
    """(L, R): frames before and after the anchor. Between two clips centred on the cut; with one clip only (a or b None)
    an effect inside that clip: in from its start, or out up to its end."""
    if not x.get("a"):
        return 0, x["dur"]
    if not x.get("b"):
        return x["dur"], 0
    return halves(x["dur"])


def prune(project):
    """Valid transitions only: clips exist on the transition's track and touch (end(a) == start(b)), one per clip side,
    duration clamped so neighbouring transitions never overlap inside a clip. One-sided effects follow their clip to
    another track. Same rules as EdModel.prune."""
    clips = {c["id"]: c for c in project["clips"]}
    end = lambda c: c["start"] + c["src_out"] - c["src_in"]
    cand = []
    for x in project.get("transitions") or []:
        ia, ib = x.get("a"), x.get("b")
        a, b = clips.get(ia) if ia else None, clips.get(ib) if ib else None
        if not (ia or ib) or (ia and not a) or (ib and not b):
            continue
        if a and b and not (a["track"] == x["track"] == b["track"] and end(a) == b["start"]):
            continue
        cand.append((b["start"] if b else end(a), (b or a)["track"], x, a, b))
    keep, used_a, used_b = [], set(), set()
    for _, track, x, a, b in sorted(cand, key=lambda t: (t[0], t[1])):
        if (a and a["id"] in used_a) or (b and b["id"] in used_b):
            continue
        d = int(x["dur"])
        if a:
            inc = next((y for y in keep if y["b"] == a["id"]), None)
            room = (a["src_out"] - a["src_in"]) - (window(inc)[1] if inc else 0)
            d = min(d, 2 * room if b else room)
        if b:
            n = b["src_out"] - b["src_in"]
            d = min(d, 2 * n if a else n)
        if d < 2:
            continue
        keep.append(dict(x, track=track, a=a["id"] if a else None, b=b["id"] if b else None, dur=d))
        if a:
            used_a.add(a["id"])
        if b:
            used_b.add(b["id"])
    return keep


def spans(project):
    """clip id -> {pre, post, tin, tout}: frames a clip shows before its start / after its end because of transitions."""
    out = {c["id"]: {"pre": 0, "post": 0, "tin": None, "tout": None} for c in project["clips"]}
    for x in project.get("transitions") or []:
        left, right = window(x)
        if x["a"] in out:
            out[x["a"]].update(post=right, tout=x)
        if x["b"] in out:
            out[x["b"]].update(pre=left, tin=x)
    return out


def end_frame(project):
    return max([c["start"] + c["src_out"] - c["src_in"] for c in project["clips"]] or [0])


# ---------------------------------------------------------------- storage
_list_cache = {}


def list_projects():
    out = []
    if os.path.isdir(DIR):
        seen = set()
        for f in os.listdir(DIR):
            if not f.endswith(".json"):
                continue
            full, st = os.path.join(DIR, f), None
            seen.add(full)
            try:
                st = os.stat(full)
                key = (st.st_mtime_ns, st.st_size)
                with LK:
                    cached = _list_cache.get(full)
                    if cached and cached[0] == key:
                        out.append(dict(cached[1]))
                        continue
                with open(full, encoding="utf8") as fh:
                    p = json.load(fh)
                newer = is_newer(p)
                summary = {"id": p["id"], "name": p.get("name", ""), "updated": p.get("updated", 0), "created": p.get("created", 0),
                           "clips": len(p.get("clips") or []), "frames": 0 if newer else end_frame(p),
                           "fps": (p.get("settings") or {}).get("fps", 24), "newer": newer}
                with LK:
                    _list_cache[full] = (key, summary)
                out.append(dict(summary))
            except Exception as e:
                if st and re.fullmatch(r"p_[0-9a-f]{12}\.json", f):
                    out.append(_unreadable(full, st, "locked" if isinstance(e, OSError) else "damaged"))
        with LK:
            for k in list(_list_cache):
                if k not in seen:
                    del _list_cache[k]
    return sorted(out, key=lambda x: -x["updated"])


def get(pid):
    with LK:
        return _read(pid)


def create(name="", settings=None):
    s = settings or {}
    p = new_project(name, _int(s.get("w"), 64, 3840, 1280) // 2 * 2, _int(s.get("h"), 64, 3840, 704) // 2 * 2, s.get("fps") or 24)
    p = dict(normalize(p), id=p["id"], rev=1)
    with LK:
        _write(p["id"], p)
    return p


def _same(a, b):
    """equal but for the bookkeeping: the same save once more, after a restart of the studio"""
    a, b = ({k: v for k, v in p.items() if k not in ("id", "rev", "created", "updated")} for p in (a, b))
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def save(data, base_rev=None, force=False, by=None):
    """Store the browser's project. Conflict (someone saved in between) -> {conflict: True, project: <stored>}.
    by: see common.own_save."""
    pid = (data or {}).get("id")
    _refuse_newer(data)
    with LK:
        damaged = False
        try:
            cur = _read(pid)
        except Msg as e:
            if e.key != DAMAGED:
                raise
            # the browser still has the whole project: it takes the place of the damaged file, which is kept
            damaged, cur = True, {"rev": int(base_rev or 0), "created": data.get("created") or time.time()}
        have = {"ok": True, "rev": cur.get("rev", 0), "updated": cur.get("updated", 0)}
        if C.already_have(pid, by):
            return have
        p = normalize(data)
        if not force and base_rev is not None and int(base_rev) != int(cur.get("rev", 0)) and not C.own_save(pid, by):
            return have if _same(p, cur) else {"conflict": True, "project": cur}
        p.update(id=pid, created=cur.get("created", time.time()), rev=int(cur.get("rev", 0)) + 1)
        if damaged:
            _damaged_aside(pid)
        _write(pid, p)
        C.wrote(pid, by)
    return {"ok": True, "rev": p["rev"], "updated": p["updated"]}


def rename(pid, name):
    with LK:
        p = _read(pid)
        p.update(name=str(name or "").strip()[:80] or p["name"], rev=p.get("rev", 0) + 1, updated=time.time())
        _write(pid, p)
        C.wrote(pid)
    return p


def duplicate(pid, name=None):
    with LK:
        p = _read(pid)
        p.update(id="p_" + uuid.uuid4().hex[:12], name=(name or (p["name"] + " (2)"))[:80], rev=1, created=time.time(), updated=time.time())
        _write(p["id"], p)
    return p


def delete(pid):
    with LK:
        f = _path(pid)
        if os.path.isfile(f):
            os.remove(f)
            log("editor: project %s deleted" % pid)


# ---------------------------------------------------------------- assets
def resolve(asset):
    """Asset ref -> {path, kind, frames_s (duration in s or None = unlimited), w, h, fps, audio}. Raises Msg if offline."""
    import audio_library, create, img_library
    typ, aid = asset.get("type"), asset.get("id")
    if typ == "title":                                   # rendered from the clip's own text (editor_titles)
        return {"path": None, "kind": "title", "dur": None, "audio": False, "name": ""}
    if typ in ("video", "video_audio"):
        it, f = audio_library._video_path(aid)
        ff = it.get("ffprobe") or {}
        has_audio = bool(ff.get("acodec")) if ff else bool(it.get("audio"))
        if typ == "video_audio" and not has_audio:
            raise Msg("err.no_audio_stream", "This video has no audio track")
        return {"path": f, "kind": typ, "dur": float(ff.get("duration") or it.get("sec") or 0) or None, "w": it.get("w"), "h": it.get("h"),
                "fps": it.get("fps"), "audio": has_audio, "name": it.get("title") or ""}
    if typ == "image":
        it = img_library.get_item(aid)
        if not it:
            raise Msg("err.ed_asset_offline", "Media missing: {name}", name=aid)
        return {"path": img_library.item_file_path(aid), "kind": "image", "dur": None, "w": it.get("w"), "h": it.get("h"), "audio": False,
                "name": it.get("name") or ""}
    if typ == "audio":
        it = audio_library.get_item(aid)
        if not it:
            raise Msg("err.ed_asset_offline", "Media missing: {name}", name=aid)
        return {"path": audio_library.safe_file_path(it["file"]), "kind": "audio", "dur": float(it.get("duration") or 0) or None,
                "audio": True, "name": it.get("name") or ""}
    raise Msg("err.ed_asset_offline", "Media missing: {name}", name=str(aid))
