"""OpenPose skeletons for pose control: data model, DWPose-style rendering, reading pose pictures back,
keyframe interpolation, the control video for LTX-2.3 and the saved-pose library.

Video uses the LTX-2.3 union-control IC-LoRA (ComfyUI), images use the rendered skeleton as a FLUX.2 Klein
reference picture. Coordinates are pixels on the pose canvas (doc["w"] x doc["h"]); rendering at another size
scales the canvas uniformly and pads with black, so a pose is never stretched.

A person is {"body": [18 x [x,y] | None], "lhand": [21 x ...] | None, "rhand": ..., "face": [[x,y], ...]}."""
import base64
import colorsys
import hashlib
import io
import json
import math
import os
import re
import threading
import time
import uuid

from PIL import Image, ImageDraw

import common as C
import libstore
from common import Msg

LORA = "ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors"
LORA_TRACK = "ltx-2.3-22b-ic-lora-motion-track-control-ref0.5.safetensors"
DETECTOR = "sdpose_wholebody_fp16.safetensors"
LIB_FILE = os.path.join(C.HERE, "poses.json")
LIB_MAX = 200


def availability(loras=None, checkpoints=None):
    """Which optional pose models are installed in ComfyUI / MODEL_SEARCH_PATHS."""
    if loras is None or checkpoints is None:
        import modelpaths
        search = C.CFG.get_model_search_paths()
        if loras is None:
            loras = modelpaths.list_models("loras", C.COMFY, search)
        if checkpoints is None:
            checkpoints = modelpaths.list_models("checkpoints", C.COMFY, search)
    return {
        "lora": LORA in loras,
        "track_lora": LORA_TRACK in loras,
        "detector": DETECTOR in checkpoints,
        "lora_file": LORA,
        "track_file": LORA_TRACK,
        "detector_file": DETECTOR,
    }
LK = threading.RLock()
MAX_PEOPLE, MAX_KEYS, MAX_FACE = 8, 40, 80

# OpenPose COCO-18 order: 0 nose, 1 neck, 2-4 right arm, 5-7 left arm, 8-10 right leg, 11-13 left leg,
# 14/15 right/left eye, 16/17 right/left ear
HEAD_JOINTS = (0, 14, 15, 16, 17)   # nose, eyes, ears
LEG_JOINTS = (9, 10, 12, 13)        # knees and ankles; the hips stay, they carry the torso
TRACK_JOINTS = (4, 7)               # wrists: what the motion track guidance draws
LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13),
         (1, 0), (0, 14), (14, 16), (0, 15), (15, 17)]
COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0), (0, 255, 0),
          (0, 255, 85), (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255),
          (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85)]
HAND_EDGES = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (0, 9), (9, 10), (10, 11), (11, 12),
              (0, 13), (13, 14), (14, 15), (15, 16), (0, 17), (17, 18), (18, 19), (19, 20)]
HAND_COLORS = [tuple(int(c * 255) for c in colorsys.hsv_to_rgb(i / 20.0, 1.0, 1.0)) for i in range(20)]
HAND_DOT = (0, 0, 255)


# ---------------------------------------------------------------- data model
def _point(v):
    try:
        x, y = float(v[0]), float(v[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)) or abs(x) > 1e5 or abs(y) > 1e5:
        return None
    return [round(x, 2), round(y, 2)]


def _points(v, n):
    v = v if isinstance(v, list) else []
    return [_point(v[i]) if i < len(v) else None for i in range(n)]


def norm_person(p):
    p = p if isinstance(p, dict) else {}
    out = {"body": _points(p.get("body"), 18), "lhand": None, "rhand": None, "face": []}
    for k in ("lhand", "rhand"):
        pts = _points(p.get(k), 21)
        if any(pts):
            out[k] = pts
    face = p.get("face") if isinstance(p.get("face"), list) else []
    out["face"] = [q for q in (_point(f) for f in face[:MAX_FACE]) if q]
    return out


def has_content(person):
    return any(person["body"]) or bool(person["lhand"] or person["rhand"] or person["face"])


def norm_doc(raw):
    """{w, h, keys: [{sec, people}]} - also accepts a single-pose document {w, h, people}."""
    raw = raw if isinstance(raw, dict) else {}
    try:
        w, h = int(float(raw.get("w", 0))), int(float(raw.get("h", 0)))
    except (TypeError, ValueError, OverflowError):
        w = h = 0
    w, h = (w, h) if 16 <= w <= 8192 and 16 <= h <= 8192 else (768, 768)
    keys = raw.get("keys") if isinstance(raw.get("keys"), list) else [{"sec": 0, "people": raw.get("people")}]
    out = []
    for k in keys[:MAX_KEYS]:
        if not isinstance(k, dict):
            continue
        try:
            sec = max(0.0, min(600.0, float(k.get("sec", 0))))
        except (TypeError, ValueError):
            sec = 0.0
        people = [norm_person(p) for p in (k.get("people") or [])[:MAX_PEOPLE]]
        out.append({"sec": round(sec, 3), "people": people})
    out.sort(key=lambda k: k["sec"])
    return {"w": w, "h": h, "keys": out or [{"sec": 0.0, "people": []}]}


def doc_has_content(doc):
    return any(has_content(p) for k in doc["keys"] for p in k["people"])


CTRL_DEF = {"on": False, "source": "editor", "doc": {}, "image": "", "video": "", "video_start": 0.0,
            "strength": 1.0, "hands": True, "face": True, "head": True,
            "anchors": False, "legs": True, "tracks": False}


def norm_control(raw, video=True):
    """The "pose" block of a video or image job."""
    c = dict(CTRL_DEF)
    c.update({k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k in CTRL_DEF})
    c["on"], c["hands"], c["face"], c["head"] = bool(c["on"]), bool(c["hands"]), bool(c["face"]), bool(c["head"])
    if c["source"] not in (("editor", "image", "video") if video else ("editor", "image")):
        c["source"] = "editor"
    c["tracks"] = bool(c["tracks"]) and video and c["source"] == "editor"
    c["anchors"] = bool(c["anchors"]) and video and c["source"] == "editor" and not c["tracks"]
    c["legs"] = bool(c["legs"])
    c["doc"] = norm_doc(c["doc"]) if c["doc"] else {}
    c["image"], c["video"] = str(c["image"] or ""), str(c["video"] or "")
    for k, lo, hi in (("video_start", 0.0, 3600.0), ("strength", 0.0, 2.0)):
        try:
            v = float(c[k])
        except (TypeError, ValueError):
            v = CTRL_DEF[k]
        c[k] = max(lo, min(hi, v)) if math.isfinite(v) else CTRL_DEF[k]
    if c["on"]:
        if c["source"] == "editor" and not (c["doc"] and doc_has_content(c["doc"])):
            raise Msg("err.pose_empty", "The pose is empty")
        if c["tracks"] and not any(p["body"][j] for k in c["doc"]["keys"] for p in k["people"] for j in TRACK_JOINTS):
            raise Msg("err.pose_no_wrists", "Hand tracks need at least one wrist in the pose")
        if c["source"] == "image" and not c["image"]:
            raise Msg("err.pose_image_missing", "Choose a pose picture")
        if c["source"] == "video" and not c["video"]:
            raise Msg("err.pose_video_missing", "Choose the video whose motion should be used")
    return c


def reference_prompt(prompt, index, has_refs):
    """FLUX.2 Klein has no ControlNet: the skeleton goes in as a reference picture and the prompt says what it is."""
    if re.search(r"\[(?:image\s*)?%d\]|\bimage\s*%d\b" % (index, index), prompt, re.I):
        return prompt
    keep = " Keep the people and style from the other reference images." if has_refs else ""
    return ("%s\n\nThe person has exactly the body pose shown by the stick figure skeleton in image %d, same position and "
            "size in the frame.%s Do not draw the skeleton, lines or dots." % (prompt.rstrip(), index, keep))


# ---------------------------------------------------------------- interpolation (mirrored in static/pose_model.js)
TREE = [(1, 0), (1, 2), (2, 3), (3, 4), (1, 5), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13),
        (0, 14), (14, 16), (0, 15), (15, 17)]       # parent before child


def _lerp(a, b, t):
    if a is None or b is None:
        return a if t < 0.5 else b
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]


def _mix_body(a, b, t):
    """Neck moves in a straight line, every other joint swings around its parent (bones keep their length)."""
    out = [_lerp(a[i], b[i], t) for i in range(18)]
    for parent, child in TREE:
        if not (a[parent] and b[parent] and a[child] and b[child] and out[parent]):
            continue
        ax, ay = a[child][0] - a[parent][0], a[child][1] - a[parent][1]
        bx, by = b[child][0] - b[parent][0], b[child][1] - b[parent][1]
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        a0, a1 = math.atan2(ay, ax), math.atan2(by, bx)
        d = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        ang, ln = a0 + d * t, la + (lb - la) * t
        out[child] = [out[parent][0] + math.cos(ang) * ln, out[parent][1] + math.sin(ang) * ln]
    return out


def _mix_attached(a, b, t, ra, rb, root):
    """Points that hang on a body joint (hand on wrist, face on nose) blend relative to that joint."""
    if a is None or b is None or len(a) != len(b):
        pick, base = (a, ra) if t < 0.5 else (b, rb)
        if pick is None:
            return None
        if not (base and root):
            return pick
        return [[q[0] + root[0] - base[0], q[1] + root[1] - base[1]] if q else None for q in pick]
    if not (ra and rb and root):
        return [_lerp(x, y, t) for x, y in zip(a, b)]
    out = []
    for x, y in zip(a, b):
        if x is None or y is None:
            q, base = (x, ra) if t < 0.5 else (y, rb)
            out.append([q[0] + root[0] - base[0], q[1] + root[1] - base[1]] if q else None)
        else:
            m = _lerp([x[0] - ra[0], x[1] - ra[1]], [y[0] - rb[0], y[1] - rb[1]], t)
            out.append([m[0] + root[0], m[1] + root[1]])
    return out


def mix_person(a, b, t):
    body = _mix_body(a["body"], b["body"], t)
    return {"body": body,
            "rhand": _mix_attached(a["rhand"], b["rhand"], t, a["body"][4], b["body"][4], body[4]),
            "lhand": _mix_attached(a["lhand"], b["lhand"], t, a["body"][7], b["body"][7], body[7]),
            "face": _mix_attached(a["face"] or None, b["face"] or None, t, a["body"][0], b["body"][0], body[0]) or []}


def people_at(doc, sec, ease=True):
    keys = doc["keys"]
    if sec <= keys[0]["sec"]:
        return keys[0]["people"]
    if sec >= keys[-1]["sec"]:
        return keys[-1]["people"]
    i = next(i for i in range(1, len(keys)) if keys[i]["sec"] >= sec)
    a, b = keys[i - 1], keys[i]
    t = (sec - a["sec"]) / max(b["sec"] - a["sec"], 1e-9)
    if ease:
        t = t * t * (3 - 2 * t)
    n = max(len(a["people"]), len(b["people"]))
    out = []
    for k in range(n):
        if k < len(a["people"]) and k < len(b["people"]):
            out.append(mix_person(a["people"][k], b["people"][k], t))
        else:                                       # a person that only exists in one keyframe switches half way
            src = a["people"] if t < 0.5 else b["people"]
            if k < len(src):
                out.append(src[k])
    return out


# ---------------------------------------------------------------- rendering
def fit_transform(w, h, W, H):
    s = min(W / w, H / h)
    return s, (W - w * s) / 2.0, (H - h * s) / 2.0


def _ellipse(a, b, half):
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    ln = math.hypot(a[0] - b[0], a[1] - b[1]) / 2.0
    ang = math.atan2(a[1] - b[1], a[0] - b[0])
    c, s = math.cos(ang), math.sin(ang)
    pts = []
    for k in range(48):
        th = 2 * math.pi * k / 48
        x, y = ln * math.cos(th), half * math.sin(th)
        pts.append((mx + x * c - y * s, my + x * s + y * c))
    return pts


def render(people, w, h, W, H, hands=True, face=True, head=True, legs=True):
    """DWPose look on black: limbs at 60 % brightness, joints at full colour, rainbow hand bones, white face dots.
    head=False leaves out nose, eyes, ears and face dots (the neck stays): the model is then free to move head and mouth."""
    s, ox, oy = fit_transform(w, h, W, H)

    def tr(q):
        return (q[0] * s + ox, q[1] * s + oy) if q else None

    unit = max(0.5, min(W, H) / 512.0)
    stick, rad = 4.0 * unit, 4.0 * unit
    # no antialiasing on purpose: control pictures use exact palette colours (and can be read back by parse_picture)
    im = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(im)
    up = lambda q: (q[0], q[1])

    def dot(q, r, col):
        d.ellipse((q[0] - r, q[1] - r, q[0] + r, q[1] + r), fill=col)

    skip = (() if head else HEAD_JOINTS) + (() if legs else LEG_JOINTS)
    joints = lambda p: [None if i in skip else tr(q) for i, q in enumerate(p["body"])]
    for p in people:
        body = joints(p)
        for i, (a, b) in enumerate(LIMBS):
            if body[a] and body[b] and math.dist(body[a], body[b]) >= 1:
                d.polygon([up(q) for q in _ellipse(body[a], body[b], stick)], fill=tuple(int(c * 0.6) for c in COLORS[i]))
    for p in people:
        body = joints(p)
        for i, q in enumerate(body):
            if q:
                dot(q, rad, COLORS[i])
        if hands:
            for key, wrist in (("rhand", 4), ("lhand", 7)):
                if not p.get(key):
                    continue
                pts = [tr(q) for q in p[key]]
                for ie, (a, b) in enumerate(HAND_EDGES):
                    if pts[a] and pts[b]:
                        d.line((up(pts[a]), up(pts[b])), fill=HAND_COLORS[ie], width=max(1, round(2 * unit)))
                for q in pts:
                    if q:
                        dot(q, 2.5 * unit, HAND_DOT)
        if face and head:
            for q in p.get("face") or []:
                dot(tr(q), 1.8 * unit, (255, 255, 255))
    return im


def png_bytes(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def fit_picture(path, W, H):
    """An existing pose picture, letterboxed on black (no blurred bars: they would smear limb colours into the control)."""
    with Image.open(path) as src:
        src = src.convert("RGB")
        s, ox, oy = fit_transform(src.width, src.height, W, H)
        im = Image.new("RGB", (W, H), (0, 0, 0))
        im.paste(src.resize((max(1, round(src.width * s)), max(1, round(src.height * s))), Image.LANCZOS), (round(ox), round(oy)))
    return im


# ---------------------------------------------------------------- reading a pose picture back into a skeleton
def _components(mask):
    """8-connected pixel groups as [(ys, xs)], biggest first."""
    import numpy as np
    from scipy import ndimage
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if not n:
        return []
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        ys, xs = np.nonzero(lab[sl] == i)
        out.append((ys + sl[0].start, xs + sl[1].start))
    out.sort(key=lambda c: -len(c[0]))
    return out


def _axis(pts):
    import numpy as np
    mean = pts.mean(0)
    _w, v = np.linalg.eigh(np.cov((pts - mean).T))
    return mean, v[:, -1]


def _segment(mask):
    """Both ends of the one straight stroke in `mask` (pieces cut apart by crossing lines are joined again).
    Returns (end1, end2, half_width, other_strokes)."""
    import numpy as np
    comps = _components(mask)
    if not comps or len(comps[0][0]) < 4:
        return None
    pts = np.stack([comps[0][1], comps[0][0]], 1).astype(float)
    others = 0
    for ys, xs in comps[1:]:
        if len(ys) < 3:
            continue
        mean, ax = _axis(pts)
        cand = np.stack([xs, ys], 1).astype(float)
        nrm = np.array([-ax[1], ax[0]])
        half = max(1.0, np.percentile(np.abs((pts - mean) @ nrm), 95))
        if np.abs((cand - mean) @ nrm).mean() <= max(2.5, half * 1.2):
            pts = np.concatenate([pts, cand])
        elif len(ys) > 0.5 * len(comps[0][0]):
            others += 1
    mean, ax = _axis(pts)
    proj = (pts - mean) @ ax
    nrm = np.array([-ax[1], ax[0]])
    half = float(np.percentile(np.abs((pts - mean) @ nrm), 95))
    return mean + ax * proj.min(), mean + ax * proj.max(), half, others


def _near(img, color, tol):
    import numpy as np
    return (np.abs(img - np.array(color, np.int16)).max(axis=2) <= tol)


def parse_picture(im):
    """Recover an editable skeleton from an OpenPose/DWPose picture (one figure). Returns {"w","h","people","warnings"}."""
    import numpy as np
    im = im.convert("RGB")
    w, h = im.size
    if w * h > 4096 * 4096:
        raise Msg("err.pose_picture", "This does not look like an OpenPose picture")
    img = np.asarray(im, np.int16)
    if (img.max(axis=2) < 40).mean() < 0.6:
        raise Msg("err.pose_picture", "This does not look like an OpenPose picture")
    # two common styles: limbs darkened to 60 % (controlnet_aux) or at full colour (ComfyUI SDPose)
    dim = [_near(img, [int(c * 0.6) for c in COLORS[i]], 14) for i in range(len(LIMBS))]
    full = [_near(img, COLORS[i], 14) for i in range(len(LIMBS))]
    limb_masks = dim if sum(m.sum() for m in dim) >= 0.25 * sum(m.sum() for m in full) else full
    segs, warnings = {}, []
    for i in range(len(LIMBS)):
        s = _segment(limb_masks[i])
        if s:
            segs[i] = s
    if len(segs) < 3:
        raise Msg("err.pose_picture", "This does not look like an OpenPose picture")
    if sum(s[3] for s in segs.values()) >= 4:
        warnings.append("pose.warn_multi")

    body = [None] * 18
    at_neck = [segs[i] for i, (a, _b) in enumerate(LIMBS) if a == 1 and i in segs]
    if at_neck:                                    # the neck is the end all neck limbs have in common
        ends = [e for s in at_neck for e in s[:2]]
        body[1] = min(ends, key=lambda e: sum(min(np.linalg.norm(e - s[0]), np.linalg.norm(e - s[1])) for s in at_neck))
    order = [12, 0, 2, 3, 1, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16]
    for i in order:
        if i not in segs:
            continue
        a, b = LIMBS[i]
        e1, e2 = segs[i][0], segs[i][1]
        if body[a] is None:                        # parent unknown: decide by the joint dots
            def cost(j, e):
                ys, xs = np.nonzero(_near(img, COLORS[j], 14))
                return float(np.hypot(xs - e[0], ys - e[1]).min()) if len(xs) else 1e6
            if cost(a, e1) + cost(b, e2) > cost(a, e2) + cost(b, e1):
                e1, e2 = e2, e1
            body[a], body[b] = e1, e2
        else:
            near, far = (e1, e2) if np.linalg.norm(e1 - body[a]) <= np.linalg.norm(e2 - body[a]) else (e2, e1)
            body[b] = far
    width = float(np.median([s[2] for s in segs.values()]))
    reach = max(3.0, width * 1.8)
    for j in range(18):                            # snap to the joint dot when there is one close by
        if body[j] is None:
            continue
        ys, xs = np.nonzero(_near(img, COLORS[j], 14))
        if len(xs):
            dist = np.hypot(xs - body[j][0], ys - body[j][1])
            sel = dist <= reach
            if sel.sum():
                body[j] = np.array([xs[sel].mean(), ys[sel].mean()])

    person = {"body": [[float(q[0]), float(q[1])] if q is not None else None for q in body]}
    limb_len = [float(np.linalg.norm(body[a] - body[b])) for a, b in LIMBS[:12] if body[a] is not None and body[b] is not None]
    scale = float(np.median(limb_len)) if limb_len else h / 8.0

    comps = {}
    for ie in range(20):
        found = []
        for ys, xs in _components(_near(img, HAND_COLORS[ie], 6)):
            if len(ys) < 2:
                continue
            pts = np.stack([xs, ys], 1).astype(float)
            mean, ax = _axis(pts)
            proj = (pts - mean) @ ax
            if proj.max() - proj.min() >= 2:
                found.append((mean + ax * proj.min(), mean + ax * proj.max()))
        comps[ie] = found
    for key, wrist in (("rhand", 4), ("lhand", 7)):
        if body[wrist] is None:
            continue
        pts = [None] * 21
        pts[0] = body[wrist]
        used = 0
        for finger in range(5):
            prev = body[wrist]
            for seg in range(4):
                ie = finger * 4 + seg
                best, bd = None, scale * (0.55 if seg == 0 else 0.3)
                for e1, e2 in comps[ie]:
                    for near, far in ((e1, e2), (e2, e1)):
                        dd = float(np.linalg.norm(near - prev))
                        if dd < bd:
                            best, bd = (near, far), dd
                if not best:
                    break
                if seg == 0 and finger == 0:
                    pts[0] = best[0]
                pts[HAND_EDGES[ie][1]] = best[1]
                prev = best[1]
                used += 1
        if used >= 8:
            person[key] = [[float(q[0]), float(q[1])] if q is not None else None for q in pts]

    face = []
    if body[0] is not None:
        white = (img.min(axis=2) >= 215)
        for ys, xs in _components(white):
            if len(ys) <= 80:
                q = (float(xs.mean()), float(ys.mean()))
                if math.dist(q, body[0]) <= scale * 1.1:
                    face.append(list(q))
    person["face"] = face[:MAX_FACE] if len(face) >= 8 else []
    return {"w": w, "h": h, "people": [norm_person(person)], "warnings": warnings}


def parse_upload(name):
    import drafts
    path = drafts.img_path(name)
    with Image.open(path) as im:
        return parse_picture(im)


# ---------------------------------------------------------------- SDPose results (ComfyUI POSE_KEYPOINT frames)
def from_openpose(frame, dx=0.0, dy=0.0, threshold=0.3):
    """One OpenPose frame ({canvas_width, canvas_height, people}) -> person list; (dx, dy) is subtracted."""
    people = []
    for p in (frame.get("people") or [])[:MAX_PEOPLE]:
        def pts(key, n):
            flat = p.get(key) or []
            out = []
            for i in range(n):
                if len(flat) >= 3 * i + 3 and flat[3 * i + 2] >= threshold and flat[3 * i] >= 0:
                    out.append([flat[3 * i] - dx, flat[3 * i + 1] - dy])
                else:
                    out.append(None)
            return out
        person = norm_person({"body": pts("pose_keypoints_2d", 18), "rhand": pts("hand_right_keypoints_2d", 21),
                              "lhand": pts("hand_left_keypoints_2d", 21), "face": [q for q in pts("face_keypoints_2d", 68) if q]})
        for k in ("lhand", "rhand"):
            if person[k] and sum(1 for q in person[k] if q) < 8:
                person[k] = None
        if has_content(person):
            people.append(person)
    return people


def detection_canvas(w, h):
    """SDPose squeezes its input to 3:4, so pictures are padded to that shape first. Returns (W, H, left, top)."""
    W, H = (w, round(w * 4 / 3)) if h * 3 < w * 4 else (round(h * 3 / 4), h)
    W, H = max(W, w), max(H, h)
    return W, H, (W - w) // 2, (H - h) // 2


# ---------------------------------------------------------------- files for ComfyUI
def _comfy_input(prefix, key, ext):
    os.makedirs(C.INP, exist_ok=True)
    name = "%s_%s%s" % (prefix, hashlib.sha1(key.encode()).hexdigest()[:14], ext)
    path = os.path.join(C.INP, name)
    C.touch(path, path + ".n")                    # reused: the cleanup must not take it from a running job
    return name, path


def write_video(frames, path, fps):
    """Lossless RGB H.264: chroma subsampling would wash the thin coloured limbs out."""
    import av
    out = None
    tmp = path + ".tmp.mp4"
    c = av.open(tmp, "w")
    try:
        for im in frames:
            if out is None:
                out = c.add_stream("libx264rgb", rate=int(round(fps)))
                out.width, out.height, out.pix_fmt = im.width, im.height, "rgb24"
                out.options = {"crf": "0", "preset": "veryfast"}
            for pkt in out.encode(av.VideoFrame.from_image(im)):
                c.mux(pkt)
        if out is None:
            raise Msg("err.pose_empty", "The pose is empty")
        for pkt in out.encode():
            c.mux(pkt)
    finally:
        c.close()
    os.replace(tmp, path)


def control_video(doc, W, H, frames, fps, hands, face, head=True):
    """Render the (animated) editor pose as exactly `frames` frames into ComfyUI's input folder."""
    key = json.dumps([doc, W, H, frames, fps, hands, face, head, 1], sort_keys=True)
    name, path = _comfy_input("pose", key, ".mp4")
    if not os.path.isfile(path):
        cache = {}

        def gen():
            for i in range(frames):
                people = people_at(doc, i / float(fps))
                k = json.dumps(people)
                if k not in cache:
                    cache.clear()
                    cache[k] = render(people, doc["w"], doc["h"], W, H, hands, face, head)
                yield cache[k]
        write_video(gen(), path, fps)
    return name


def anchor_pictures(doc, W, H, frames, fps, hands, face, head, legs):
    """One still skeleton per keyframe inside the clip: [{"file", "idx"}]. Used as single-frame guides, so the
    model is free between the keyframes (and, with legs=False, can move the legs)."""
    by_idx = {}
    for k in doc["keys"]:
        if k["sec"] <= frames / float(fps) + 0.05:
            by_idx[min(frames - 1, int(round(k["sec"] * fps)))] = k["people"]
    out = []
    for idx, people in sorted(by_idx.items()):
        key = json.dumps([people, doc["w"], doc["h"], W, H, hands, face, head, legs], sort_keys=True)
        name, path = _comfy_input("pose", key, ".png")
        if not os.path.isfile(path):
            render(people, doc["w"], doc["h"], W, H, hands, face, head, legs).save(path, "PNG")
        out.append({"file": name, "idx": idx})
    if not out:
        raise Msg("err.pose_keys_late", "All keyframes lie after the end of the clip")
    return out


# ---------------------------------------------------------------- motion tracks (Motion Track Control IC-LoRA)
# Black picture, one dot per sample, a tail of the last 50 frames growing from 2 to 8 px and running blue - green -
# yellow - red towards the newest dot; sizes refer to a short side of 1080, channels are swapped (BGR) like the
# data the LoRA was trained on.
TRACK_TAIL = 50
TRACK_RAMP = ((0, 0, 1), (0, 1, 0), (1, 1, 0), (1, 0, 0))     # oldest .. newest


def _track_colour(r):
    x = min(r * 3.0, 2.999999)
    i = int(x)
    return [a + (b - a) * (x - i) for a, b in zip(TRACK_RAMP[i], TRACK_RAMP[i + 1])]


def _shrink(a, W, H):
    """Plain bilinear sampling without antialiasing (pixel centres aligned)."""
    import numpy as np
    for axis, n in ((0, H), (1, W)):
        src = a.shape[axis]
        x = np.clip((np.arange(n) + 0.5) * (src / float(n)) - 0.5, 0, None)
        lo = np.minimum(x.astype(int), src - 1)
        w = (x - lo).astype(np.float32).reshape((-1, 1, 1) if axis == 0 else (1, -1, 1))
        a = a.take(lo, axis=axis) * (1 - w) + a.take(np.minimum(lo + 1, src - 1), axis=axis) * w
    return a


def track_points(doc, W, H, frames, fps):
    """Per frame the wrist positions in picture pixels, {(person, joint): (x, y)}."""
    s, ox, oy = fit_transform(doc["w"], doc["h"], W, H)
    out = []
    for i in range(frames):
        out.append({(n, j): (p["body"][j][0] * s + ox, p["body"][j][1] * s + oy)
                    for n, p in enumerate(people_at(doc, i / float(fps))) for j in TRACK_JOINTS if p["body"][j]})
    return out


def track_frames(doc, W, H, frames, fps):
    import numpy as np
    pts = track_points(doc, W, H, frames, fps)
    rw, rh = (int(W * 1080 / H), 1080) if H <= W else (1080, int(H * 1080 / W))
    for t in range(frames):
        cv = np.zeros((rh, rw, 3), np.float32)
        for tau in range(max(0, t - TRACK_TAIL), t + 1):         # oldest first, the newest dot ends up on top
            r = 1.0 - (t - tau) / float(TRACK_TAIL)
            rad, col = 2 + 6 * r, _track_colour(r)
            for px, py in pts[tau].values():
                x, y = int(round(px * rw / W)), int(round(py * rh / H))
                x0, x1, y0, y1 = max(0, x - 9), min(rw, x + 10), max(0, y - 9), min(rh, y + 10)
                if x0 < x1 and y0 < y1:
                    yy, xx = np.mgrid[y0:y1, x0:x1]
                    cv[y0:y1, x0:x1][(xx - x) ** 2 + (yy - y) ** 2 <= rad * rad] = col
        small = _shrink(cv, W, H)[:, :, ::-1]
        yield Image.fromarray((np.clip(small, 0, 1) * 255 + 0.5).astype(np.uint8))


def track_video(doc, W, H, frames, fps):
    """The wrist tracks of the editor keyframes as a control video in ComfyUI's input folder."""
    name, path = _comfy_input("posetrack", json.dumps([doc, W, H, frames, fps, 1], sort_keys=True), ".mp4")
    if not os.path.isfile(path):
        write_video(track_frames(doc, W, H, frames, fps), path, fps)
    return name


def control_picture_video(src_path, W, H, frames, fps):
    name, path = _comfy_input("posepic", "%s|%s|%d|%d|%d|%s" % (src_path, os.path.getmtime(src_path), W, H, frames, fps), ".mp4")
    if not os.path.isfile(path):
        im = fit_picture(src_path, W, H)
        write_video((im for _ in range(frames)), path, fps)
    return name


def motion_source(src_path, start, W, H, frames, fps):
    """Cut `frames` frames at `fps` from a video (starting at `start` s), centre-crop to W:H and pad to 3:4 for
    the detector. Returns {file, crop: [x, y, w, h], frames}; frames is the largest 8n+1 the source covers."""
    import av
    PW, PH, left, top = detection_canvas(W, H)
    key = "%s|%s|%.3f|%d|%d|%d|%s" % (src_path, os.path.getmtime(src_path), start, W, H, frames, fps)
    name, path = _comfy_input("motion", key, ".mp4")

    def sampled():
        with av.open(src_path) as c:
            n, last, t0 = 0, None, None
            for fr in c.decode(video=0):
                t = float(fr.time or 0.0)
                t0 = t if t0 is None else t0
                t -= t0
                im = None
                while n < frames and t + 1e-4 >= start + n / float(fps):
                    if im is None:
                        src = fr.to_image()
                        s = max(W / src.width, H / src.height)
                        src = src.resize((max(W, round(src.width * s)), max(H, round(src.height * s))), Image.BILINEAR)
                        x, y = (src.width - W) // 2, (src.height - H) // 2
                        im = Image.new("RGB", (PW, PH), (0, 0, 0))
                        im.paste(src.crop((x, y, x + W, y + H)), (left, top))
                    last, n = im, n + 1
                    yield im
                if n >= frames:
                    return
    count_name = path + ".n"
    if not (os.path.isfile(path) and os.path.isfile(count_name)):
        got = [0]

        def counted():
            for im in sampled():
                got[0] += 1
                yield im
        try:
            write_video(counted(), path, fps)
        except Msg:
            raise Msg("err.pose_video_short", "The source video is shorter than the chosen start time")
        except (OSError, ValueError) as e:
            raise Msg("err.source_unreadable", "Source video cannot be read: {name}", name=os.path.basename(src_path), detail=str(e))
        with open(count_name, "w") as f:
            f.write(str(got[0]))
    with open(count_name) as f:
        n = int(f.read() or 0)
    return {"file": name, "crop": [left, top, W, H], "frames": 8 * ((n - 1) // 8) + 1 if n > 0 else 0}


# ---------------------------------------------------------------- saved poses
def _load():
    items = libstore.read(LIB_FILE, list, tries=3) or []
    if libstore.blocked(LIB_FILE):
        raise Msg("err.lib_blocked", "{name} cannot be read. Nothing is written to it until it can be read again.",
                  name=os.path.basename(LIB_FILE))
    return items


def _save(items):
    libstore.write(LIB_FILE, items, indent=None)


def library():
    with LK:
        return {"items": list(reversed(_load()))}


def lib_save(name, doc):
    doc = norm_doc(doc)
    if not doc_has_content(doc):
        raise Msg("err.pose_empty", "The pose is empty")
    name = str(name or "").strip()[:60] or time.strftime("Pose %Y-%m-%d %H:%M")
    with LK:
        items = _load()
        old = next((i for i in items if i["name"].lower() == name.lower()), None)
        if old:
            old.update(doc=doc, saved=time.time())
        else:
            if len(items) >= LIB_MAX:                             # never push out an older one unasked
                raise Msg("err.pose_full", "The pose library is full ({n} poses). Delete one you no longer need first.", n=LIB_MAX)
            old = {"id": uuid.uuid4().hex[:10], "name": name, "doc": doc, "saved": time.time()}
            items.append(old)
        _save(items)
    return old


def lib_delete(item_id):
    with LK:
        _save([i for i in _load() if i["id"] != item_id])


def render_data(raw):
    """PNG of one moment of a posted document (export button)."""
    doc = norm_doc(raw.get("doc"))
    try:
        W, H = int(raw.get("width") or doc["w"]), int(raw.get("height") or doc["h"])
        sec = float(raw.get("sec") or 0)
    except (TypeError, ValueError):
        raise Msg("err.bad_request", "Missing field: {k}", k="width")
    W, H = max(64, min(4096, W)), max(64, min(4096, H))
    im = render(people_at(doc, sec), doc["w"], doc["h"], W, H, bool(raw.get("hands", True)), bool(raw.get("face", True)),
                bool(raw.get("head", True)), bool(raw.get("legs", True)))
    return {"png": base64.b64encode(png_bytes(im)).decode()}
