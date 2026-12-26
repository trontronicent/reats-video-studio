"""Where everything came from: one graph over the video, image and audio libraries and the editor projects.

Nothing is stored for it - `build` reads what the entries already record. Node keys are "video:ID", "image:ID",
"audio:ID", "project:ID", "upload:NAME" (a picture that was only uploaded into a form) and "sound:NAME" (the same for
audio). An edge says "child was made from / uses parent".
"""
import json, os, re, threading, time, urllib.parse

import common as C
import libstore

ORIGINS = os.path.join(C.HERE, "drafts", "origins.json")     # draft uploads that came from somewhere (frame, timeline)
LK = threading.Lock()
FRAME_RE = re.compile(r"^frame_([0-9a-f]{10})_(\d+)ms\b")
UPLOAD_RE = re.compile(r"^u_[0-9a-f]{16}\.")                  # drafts.save_upload: u_<sha1 of the bytes>
LIB_RE = re.compile(r"^lib_([0-9a-f]{12})_")                  # img_library.add_upload: the same sha1, shorter
_LTX = ("t2v", "i2v", "flf", "a2v", "cont")
_BAD = (KeyError, TypeError, AttributeError, ValueError, IndexError)   # an entry of an unexpected shape
_reported = set()


def _skipped(kind, item, e):
    """One odd library entry must not take the whole graph down: leave it out and say so once."""
    ident = "%s:%s" % (kind, item.get("id", "?") if isinstance(item, dict) else "?")
    if ident not in _reported:
        _reported.add(ident)
        try:
            C.log("lineage: %s left out (%s: %s)" % (ident, type(e).__name__, e))
        except Exception:
            pass


_origins_cache = {"key": None, "data": {}}


def read_origins():
    try:
        st = os.stat(ORIGINS)
        key = (ORIGINS, st.st_mtime_ns, st.st_size)
        if _origins_cache["key"] == key:
            return dict(_origins_cache["data"])
        with open(ORIGINS, encoding="utf8") as fh:
            d = json.load(fh)
        data = d if isinstance(d, dict) else {}
        _origins_cache["key"], _origins_cache["data"] = key, data
        return dict(data)
    except (OSError, ValueError):
        return {}


def _origins_to_change():
    """For writing: a damaged file is set aside first, one that cannot be read right now is left alone (OSError)."""
    d = read_origins()
    if not d:                                         # really empty, or only not legible?
        d = libstore.read(ORIGINS, dict) or {}
        if libstore.blocked(ORIGINS):
            raise OSError("%s cannot be read" % os.path.basename(ORIGINS))
    return d


def _write_origins(d):
    os.makedirs(os.path.dirname(ORIGINS), exist_ok=True)
    libstore.write(ORIGINS, d, indent=None)
    try:
        st = os.stat(ORIGINS)
        _origins_cache["key"], _origins_cache["data"] = (ORIGINS, st.st_mtime_ns, st.st_size), dict(d)
    except OSError:
        _origins_cache["key"] = None


def record_origin(name, info):
    """Remember where a draft upload came from; never lets the upload itself fail."""
    try:
        with LK:
            d = _origins_to_change()
            old = d.get(name)
            if isinstance(old, dict) and all(old.get(k) == v for k, v in info.items()):
                return                                # the same bytes from the same place again: nothing new
            d[name] = {**info, "t": time.time()}
            _write_origins(d)
    except OSError as e:
        C.log("lineage: origin of %s not saved: %s" % (name, e))


def prune_origins(exists):
    """Forget the origins of draft uploads that are gone (drafts.gc deletes unused ones). Returns how many."""
    try:
        with LK:
            d = _origins_to_change()
            kept = {k: v for k, v in d.items() if exists(k)}
            if len(kept) != len(d):
                _write_origins(kept)
            return len(d) - len(kept)
    except OSError as e:
        C.log("lineage: origins not cleaned up: %s" % e)
        return 0


def frame_origin(file_name):
    """{"video", "sec"} for names the studio gives to grabbed video frames, else None."""
    m = FRAME_RE.match(os.path.basename(str(file_name or "")))
    return {"video": m.group(1), "sec": int(m.group(2)) / 1000.0} if m else None


def _q(name):
    return urllib.parse.quote(str(name))


def build(videos, images, audios, projects, origins=None, has_file=lambda kind, name: True):
    """{"nodes": {key: node}, "edges": [{"c", "p", "role", ...}]}.
    has_file(kind, name) says whether a draft / kept file still exists; kinds: img, input, aud, libimg."""
    origins = origins if isinstance(origins, dict) else {}
    nodes, edges, seen = {}, [], set()
    videos = [v for v in videos if isinstance(v, dict) and isinstance(v.get("id"), str)]
    images = [i for i in images if isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("file"), str)]
    audios = [a for a in audios if isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("file"), str)]
    projects = [p for p in projects if isinstance(p, dict) and isinstance(p.get("id"), str)]
    img_by_file = {i["file"]: i for i in images}
    img_by_hash = {m.group(1): i for i in images for m in [LIB_RE.match(i["file"])] if m}
    aud_by_file = {a["file"]: a for a in audios}

    for v in videos:
        try:
            nodes["video:" + v["id"]] = {"type": "video", "id": v["id"], "name": v.get("title") or v.get("file", ""), "created": v.get("created", 0),
                                         "thumb": "/thumb/%s.jpg" % v["id"] if v.get("thumb") else "",
                                         "url": "/out/" + "/".join(_q(x) for x in str(v.get("file", "")).split("/")),
                                         "w": v.get("w"), "h": v.get("h"), "sec": v.get("sec"), "mode": v.get("mode", ""),
                                         "seed": v.get("seed"), "prompt": (v.get("params") or {}).get("prompt", "") if v.get("mode") in _LTX else ""}
        except _BAD as e:
            _skipped("video", v, e)
    for i in images:
        try:
            meta = i.get("meta") or {}
            nodes["image:" + i["id"]] = {"type": "image", "id": i["id"], "name": i.get("name") or i["file"], "created": i.get("created", 0),
                                         "thumb": "/imgthumb/" + _q(i.get("thumb", "")), "url": "/imglib/" + _q(i["file"]),
                                         "w": i.get("w"), "h": i.get("h"), "source": i.get("source", ""),
                                         "seed": meta.get("seed"), "prompt": meta.get("prompt", "")}
        except _BAD as e:
            _skipped("image", i, e)
    for a in audios:
        try:
            nodes["audio:" + a["id"]] = {"type": "audio", "id": a["id"], "name": a.get("name") or a["file"], "created": a.get("created", 0),
                                         "thumb": "", "url": "/audlib/" + _q(a["file"]), "sec": a.get("duration"), "source": a.get("source", "")}
        except _BAD as e:
            _skipped("audio", a, e)
    for p in projects:
        try:
            nodes["project:" + p["id"]] = {"type": "project", "id": p["id"], "name": p.get("name") or p["id"], "created": p.get("created", 0),
                                           "thumb": "", "url": ""}
        except _BAD as e:
            _skipped("project", p, e)

    def add(child, parent, role, **info):
        if not parent or child == parent:
            return
        sig = (child, parent, role, info.get("sec"), info.get("index"))
        if sig in seen:
            return
        seen.add(sig)
        edges.append({"c": child, "p": parent, "role": role, **{k: v for k, v in info.items() if v not in (None, "")}})

    def gone(kind, ident, name=""):
        key = "%s:%s" % (kind, ident)
        nodes.setdefault(key, {"type": kind, "id": ident, "name": name or ident, "thumb": "", "url": "", "missing": True})
        return key

    def ref(kind, ident):
        if not ident:
            return ""
        key = "%s:%s" % (kind, ident)
        return key if key in nodes else gone(kind, ident)

    def picture(name):
        """The node a picture file name stands for."""
        if not name:
            return ""
        if name in img_by_file:
            return "image:" + img_by_file[name]["id"]
        adopted = img_by_hash.get(name[2:14]) if UPLOAD_RE.match(name) else None
        if adopted:                               # the same bytes were later taken into the image library
            came_from("image:" + adopted["id"], origins.get(name))
            return "image:" + adopted["id"]
        key = "upload:" + name
        if key not in nodes:
            kind = "input" if name.startswith("studio_") else "img"
            there = has_file(kind, name)
            url = ("/input/" if kind == "input" else "/img/") + _q(name) if there else ""
            nodes[key] = {"type": "upload", "id": name, "name": name, "thumb": url, "url": url, "missing": not there}
            came_from(key, origins.get(name))
        return key

    def sound(name):
        if not name:
            return ""
        stem, ext = os.path.splitext(name)
        lib = aud_by_file.get("au_" + stem[2:] + ext.lower()) if stem.startswith("a_") else aud_by_file.get(name)
        if lib:                                   # same content hash: the draft upload is that library file
            key = "audio:" + lib["id"]
        else:
            key = "sound:" + name
            if key not in nodes:
                there = has_file("aud", name)
                nodes[key] = {"type": "sound", "id": name, "name": name, "thumb": "", "url": "/aud/" + _q(name) if there else "", "missing": not there}
        came_from(key, origins.get(name))
        return key

    def came_from(key, o):
        if not o:
            return
        if o.get("video"):
            add(key, ref("video", o["video"]), "frame", sec=o.get("sec"))
        elif o.get("project"):
            add(key, ref("project", o["project"]), "timeline", sec=o.get("sec"))

    def used_picture(kept, proc):
        if kept and has_file("libimg", kept):
            return "/libimg/" + _q(kept)
        if proc and has_file("input", proc):
            return "/input/" + _q(proc)
        return ""

    for v in videos:
        try:
            key, mode = "video:" + v["id"], v.get("mode", "")
            p, inp = v.get("params") or {}, v.get("inputs") or {}
            proc = p.get("proc") or {}
            if v.get("upscaled_from") or mode == "upscale":
                add(key, ref("video", v.get("upscaled_from") or p.get("source_video")), "upscaled")
            if v.get("cont"):
                add(key, ref("video", v["cont"].get("source_id")), "continued")
            ed = v.get("editor") or {}
            if ed.get("project_id"):
                add(key, ref("project", ed["project_id"]), "export")
                for kind, ident in ed.get("assets") or []:
                    add(key, ref(kind, ident), "clip")
            if mode not in _LTX:
                continue                              # the form fields of uploads, exports and upscales mean nothing
            # the form keeps fields of other modes around: only what this mode really used counts
            for slot, active in (("start", mode in ("i2v", "flf", "a2v")), ("end", mode in ("flf", "a2v"))):
                rec = inp.get(slot) or {}
                name = rec.get("orig") or (p.get("image_" + slot) if active else "")
                if name and (rec or active):
                    add(key, picture(name), slot, sec=0.0 if slot == "start" else v.get("sec"), used=used_picture(rec.get("kept"), proc.get(slot)),
                        strength=p.get("strength_" + slot))
            kept = inp.get("kf") or []
            for n, kf in enumerate(p.get("keyframes") or []):
                rec = kept[n] if n < len(kept) else {}
                procs = proc.get("kf") or []
                idx = kf.get("idx")
                sec = idx / float(v.get("fps") or p.get("fps") or 24) if idx is not None else kf.get("sec")
                add(key, picture(kf.get("image")), "keyframe", index=n + 1, sec=sec, frame=idx, strength=kf.get("strength"),
                    used=used_picture(rec.get("kept"), procs[n] if n < len(procs) else ""))
            pose = p.get("pose") or {}
            if pose.get("on"):
                used = used_picture((inp.get("pose") or {}).get("kept"), "")
                if pose.get("source") == "image":
                    add(key, picture(pose.get("image")), "pose_image", used=used, strength=pose.get("strength"))
                elif pose.get("source") == "video":
                    add(key, ref("video", pose.get("video")), "pose_video", used=used, strength=pose.get("strength"))
            if mode == "a2v":
                au = inp.get("audio") or {}
                add(key, sound(au.get("file") or p.get("audio_file")), "audio", start=au.get("start", p.get("audio_start")),
                    end=au.get("end"), strength=au.get("strength", p.get("audio_strength")))
        except _BAD as e:
            _skipped("video", v, e)

    for i in images:
        try:
            key, meta = "image:" + i["id"], i.get("meta") or {}
            for r in meta.get("refs") or []:
                add(key, ref("image", r.get("id")), "ref", index=r.get("index"))
            fs = meta.get("faceswap") or {}
            add(key, ref("image", fs.get("target_id")), "fs_target")
            for sid in fs.get("source_ids") or []:
                add(key, ref("image", sid), "fs_source")
            pi = (meta.get("pose") or {}).get("image")
            if pi:
                add(key, picture(pi), "pose_image")
            grabbed = frame_origin(meta.get("original_name"))
            if grabbed:
                add(key, ref("video", grabbed["video"]), "frame", sec=grabbed["sec"])
        except _BAD as e:
            _skipped("image", i, e)

    for a in audios:
        try:
            key, o = "audio:" + a["id"], a.get("origin") or {}
            if o.get("video_id"):
                add(key, ref("video", o["video_id"]), "extracted")
            if o.get("draft_audio"):
                add(key, sound(o["draft_audio"]), "loop", start=o.get("start"))
        except _BAD as e:
            _skipped("audio", a, e)

    for p in projects:
        try:
            for c in p.get("clips") or []:
                a = c.get("asset") or {}
                kind = {"video": "video", "video_audio": "video", "image": "image", "audio": "audio"}.get(a.get("type"))
                if kind:
                    add("project:" + p["id"], ref(kind, a.get("id")), "clip")
        except _BAD as e:
            _skipped("project", p, e)
    return {"nodes": nodes, "edges": edges}


def graph():
    """The graph of what is in the studio right now."""
    import audio_library, create, drafts, editor, img_library
    with create.LK:
        videos = list(create.LIB["items"])
    with img_library.LK:
        images = list(img_library.STATE["items"])
    with audio_library.LK:
        audios = list(audio_library.STATE["items"])
    projects = []
    for s in editor.list_projects():
        try:
            projects.append(editor.peek(s["id"]))          # also those of a newer studio
        except C.Msg:
            pass
    roots = {"img": (drafts.IMG, C.INP), "input": (C.INP,), "aud": (drafts.AUD, C.INP), "libimg": (drafts.LIBIMG,)}

    def has_file(kind, name):
        return os.path.basename(name) == name and any(os.path.isfile(os.path.join(d, name)) for d in roots[kind])

    return build(videos, images, audios, projects, read_origins(), has_file)
