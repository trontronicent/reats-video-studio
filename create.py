"""Create tab backend: builds the LTX-2.3 ComfyUI graph from every UI option, runs a job queue
(one job at a time, server started on demand), reports progress and keeps the video library.

User-facing texts are translation keys (Msg / label keys); the browser translates them, the log stays English."""
import importlib.util, json, math, os, random, re, subprocess, threading, time, uuid

import common as C
import config as CFG
import drafts
import joiner
import libstore
import modelpaths
import pose
from common import LK, Msg, log

LIB_FILE = os.path.join(C.HERE, "library.json")
THUMBS = os.path.join(C.HERE, "thumbs")

SIG8 = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
SIG_UP = "0.85, 0.7250, 0.4219, 0.0"
SAMPLERS = ["euler", "euler_cfg_pp", "euler_ancestral", "euler_ancestral_cfg_pp", "heun", "heunpp2", "dpm_2", "dpm_2_ancestral", "lms",
            "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde", "ddpm", "lcm", "ipndm", "ipndm_v", "deis",
            "res_multistep", "res_multistep_ancestral", "gradient_estimation", "er_sde", "seeds_2", "seeds_3", "sa_solver", "ddim", "uni_pc", "uni_pc_bh2"]
MAX_KEYFRAMES = 12

DEF = {
    "mode": "t2v", "prompt": "", "negative": "blurry, low quality, distorted, cartoon, silence, out of sync audio",
    "enhance": False, "enh_max_len": 512, "enh_temp": 0.7, "enh_top_k": 64, "enh_top_p": 0.95, "enh_min_p": 0.05, "enh_rep": 1.05, "enh_thinking": False,
    "enh_seed_follow": True, "enh_seed": 42,
    "width": 1280, "height": 704, "seconds": 5.0, "fps": 24, "audio": True, "length_mode": "seconds", "frames_in": 121,
    "seed": 42, "seed_random": True, "count": 1,
    "sampler": "euler", "cfg": 1.0, "sigmas": SIG8,
    "upscale": False, "up_sigmas": SIG_UP, "up_strength": 1.0,
    "image_start": "", "image_end": "", "fit_start": dict(drafts.FIT_DEF), "fit_end": dict(drafts.FIT_DEF),
    "strength_start": 0.7, "strength_end": 0.7, "img_compression": 18, "keyframes": [],
    "audio_file": "", "audio_start": 0.0, "audio_strength": 1.0, "audio_match_dur": True, "audio_bpm": 0.0,
    "source_video": "", "cont_overlap": 25, "strength_cont": 1.0,
    "pose": dict(pose.CTRL_DEF),
    "tile_size": 768, "overlap": 64, "temporal_size": 4096, "temporal_overlap": 4,
    "checkpoint": "ltx-2.3-22b-distilled-fp8.safetensors", "text_encoder": "gemma_3_12B_it_fp8_scaled.safetensors",
    "upscale_model": "ltx-2.3-spatial-upscaler-x2-1.1.safetensors", "te_device": "default",
    "lora1": "", "lora1_strength": 1.0, "lora2": "", "lora2_strength": 1.0,
    "container": "auto", "codec": "auto", "crf": 18, "prefix": "studio/ltx",
    "port": C.SRV["port"], "server_args": C.SRV["args"],          # from COMFYUI_PORT / COMFYUI_EXTRA_ARGS in .env
    "ram_guard": 0.5, "timeout": 3600, "idle_stop_min": 0,
}

JOBS = []          # newest last, capped
COND = threading.Condition()
LIB = {"items": [], "rev": 0}
LAST = {"activity": time.time()}


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def note(key, text, **params):
    return {"key": key, "params": params, "text": text.format(**params)}


# ---------------------------------------------------------------- parameter handling
def normalize(raw, need_prompt=True):
    """Fill defaults, cast, clamp and snap. Returns (params, notes). Raises Msg on unusable input."""
    p = {k: (json.loads(json.dumps(v)) if isinstance(v, (dict, list)) else v) for k, v in DEF.items()}
    p.update({k: raw[k] for k in raw if k in DEF})
    notes = []
    if "cont_overlap" not in raw and "overlap" in raw:
        # Older drafts / library entries: "overlap" was one shared field for the continuation overlap (frames) AND the VAE decode
        # overlap (pixels). That clash made the tiled decoder overlap 25 px instead of 64 and left visible seams (row 768 at 768x1152).
        if raw.get("mode") == "cont":
            p["cont_overlap"] = raw["overlap"]
        p["overlap"] = DEF["overlap"]
    for k in ("width", "height", "fps", "seed", "enh_seed", "count", "enh_max_len", "enh_top_k", "img_compression", "tile_size", "overlap",
              "temporal_size", "temporal_overlap", "port", "timeout", "idle_stop_min", "frames_in", "crf", "cont_overlap"):
        p[k] = int(float(p[k]))
    for k in ("seconds", "cfg", "enh_temp", "enh_top_p", "enh_min_p", "enh_rep", "strength_start", "strength_end", "up_strength",
              "lora1_strength", "lora2_strength", "ram_guard", "strength_cont", "audio_start", "audio_strength", "audio_bpm"):
        p[k] = float(p[k])
    for k in ("enhance", "enh_thinking", "audio", "seed_random", "upscale", "enh_seed_follow", "audio_match_dur"):
        p[k] = bool(p[k])
    if p["mode"] not in ("t2v", "i2v", "flf", "cont", "a2v"):
        raise Msg("err.bad_mode", "Unknown mode")
    if need_prompt and not str(p["prompt"]).strip():
        raise Msg("err.prompt_empty", "The prompt is empty")
    if p["mode"] in ("i2v", "flf") and not p["image_start"]:
        raise Msg("err.start_missing", "Start image is missing")
    if p["mode"] == "flf" and not p["image_end"]:
        raise Msg("err.end_missing", "End image is missing")
    if p["mode"] == "a2v":
        if not p["audio_file"]:
            raise Msg("err.audio_none", "No audio file selected")
        p["audio"] = True
        p["audio_start"] = max(0.0, p["audio_start"])
        p["audio_strength"] = clamp(p["audio_strength"], 0.0, 2.0)
        p["audio_bpm"] = max(0.0, p["audio_bpm"])
    src = None
    if p["mode"] == "cont":
        src = source_info(p["source_video"])
        if p["fps"] != round(src["fps"]):
            notes.append(note("note.cont_fps", "Frame rate set to {f} fps to match the source video", f=round(src["fps"])))
            p["fps"] = int(round(src["fps"]))
        if p["upscale"]:
            p["upscale"] = False
            notes.append(note("note.cont_no_upscale", "2-stage upscale is not supported when continuing a video - turned off"))
        p["src_rel"], p["src_frames"] = src["rel"], src["frames"]
    p["fit_start"], p["fit_end"] = drafts.norm_fit(p["fit_start"]), drafts.norm_fit(p["fit_end"])
    kfs = []
    for k in (p["keyframes"] or [])[:MAX_KEYFRAMES]:
        if isinstance(k, dict) and k.get("image"):
            kfs.append({"image": str(k["image"]), "sec": max(0.0, float(k.get("sec", 1.0))), "strength": clamp(float(k.get("strength", 0.7)), 0.0, 1.0),
                        "fit": drafts.norm_fit(k.get("fit"))})
    p["keyframes"] = kfs
    if p["keyframes"] and p["upscale"]:
        p["upscale"] = False
        notes.append(note("note.kf_no_upscale", "2-stage upscale is not supported with extra keyframes - turned off"))
    if (p["mode"] == "flf" or (p["mode"] == "a2v" and p["image_end"])) and p["upscale"]:
        p["upscale"] = False
        notes.append(note("note.flf_no_upscale", "2-stage upscale is not supported in First + Last mode - turned off"))
    p["pose"] = pose.norm_control(p["pose"])
    if p["pose"]["on"]:
        if p["mode"] == "cont":
            p["pose"]["on"] = False
            notes.append(note("note.pose_no_cont", "Pose control is not supported when continuing a video - turned off"))
        elif p["upscale"]:
            p["upscale"] = False
            notes.append(note("note.pose_no_upscale", "2-stage upscale is not supported with pose control - turned off"))
        if p["pose"]["on"] and p["pose"]["source"] == "video":
            p["pose_src_rel"] = source_info(p["pose"]["video"])["rel"]
    # the pose IC-LoRA reads its guide at half size, so the latent must have even sides
    q = 64 if p["upscale"] or p["pose"]["on"] else 32
    w, h = max(q, round(p["width"] / q) * q), max(q, round(p["height"] / q) * q)
    if (w, h) != (p["width"], p["height"]):
        notes.append(note("note.size_rounded", "Size rounded to {w}x{h} (multiple of {q})", w=w, h=h, q=q))
    p["width"], p["height"] = w, h
    p["fps"] = clamp(p["fps"], 8, 60)
    if p["mode"] == "cont":
        ov = 8 * max(1, round((p["cont_overlap"] - 1) / 8.0)) + 1
        ov = min(ov, 8 * ((src["frames"] - 1) // 8) + 1, 65)
        if ov != p["cont_overlap"]:
            notes.append(note("note.cont_overlap", "Overlap changed to {n} frames (8n+1, at most the source length)", n=ov))
        p["cont_overlap"] = ov
        new = 8 * max(1, round((p["frames_in"] if p["length_mode"] == "frames" else clamp(p["seconds"], 0.3, 20.0) * p["fps"]) / 8.0))
        p["new_frames"], p["frames"] = new, ov + new
        p["seconds"] = round(new / p["fps"], 3)
    elif p["length_mode"] == "frames":
        p["frames_in"] = clamp(p["frames_in"], 9, 8 * 20 * 3 + 1)
        p["frames"] = 8 * max(1, round((p["frames_in"] - 1) / 8.0)) + 1
        if p["frames"] != p["frames_in"]:
            notes.append(note("note.frames_snapped", "Frame count {a} changed to {b} (must be 8n+1)", a=p["frames_in"], b=p["frames"]))
        p["seconds"] = round(p["frames"] / p["fps"], 3)
    else:
        p["length_mode"] = "seconds"
        p["seconds"] = clamp(p["seconds"], 0.3, 20.0)
        if p["mode"] == "a2v":
            p["frames"] = _a2v_gen_frames(p["seconds"], p["fps"])
        else:
            p["frames"] = 8 * max(1, round(p["seconds"] * p["fps"] / 8.0)) + 1
    min_idx = p["cont_overlap"] if p["mode"] == "cont" else (8 if (p["mode"] in ("i2v", "flf") or (p["mode"] == "a2v" and p["image_start"])) else 0)
    max_idx = max(min_idx, p["frames"] - (9 if (p["mode"] == "flf" or (p["mode"] == "a2v" and p["image_end"])) else 1))
    for k in p["keyframes"]:
        k["idx"] = int(clamp(8 * round(k["sec"] * p["fps"] / 8.0), min_idx, max_idx))
    if len({k["idx"] for k in p["keyframes"]}) != len(p["keyframes"]):
        raise Msg("err.kf_duplicate", "Two keyframes land on the same frame - move one of them")
    p["count"] = clamp(p["count"], 1, 16)
    p["cfg"] = clamp(p["cfg"], 0.0, 30.0)
    p["sampler"] = p["sampler"] if p["sampler"] in SAMPLERS else "euler"
    p["container"] = p["container"] if p["container"] in ("auto", "mp4", "mkv", "webm") else "auto"
    p["codec"] = p["codec"] if p["codec"] in ("auto", "h264", "av1") else "auto"
    if p["container"] == "webm" and p["codec"] == "h264":
        p["codec"] = "av1"
        notes.append(note("note.webm_av1", "WebM supports AV1 only - codec changed to AV1"))
    p["crf"] = clamp(p["crf"], 0, 63 if p["codec"] == "av1" else 51)
    p["prefix"] = re.sub(r"[^A-Za-z0-9_\-/]", "_", str(p["prefix"]).strip() or "studio/ltx").strip("/") or "studio/ltx"
    for k in ("sigmas", "up_sigmas"):
        try:
            vals = [float(x) for x in str(p[k]).replace("\n", ",").split(",") if x.strip()]
            if len(vals) < 2:
                raise ValueError
            p[k] = ", ".join(repr(v) for v in vals)
        except ValueError:
            raise Msg("err.sigmas", "Invalid sigmas ({field}): comma-separated numbers, at least 2", field=k)
    return p, notes


def _a2v_gen_frames(seconds, fps):
    """Smallest valid LTX 8n+1 frame count covering `seconds` at `fps`, so post-trim always has enough video."""
    need = max(9, math.ceil(float(seconds) * float(fps) - 1e-6))
    return 8 * max(1, math.ceil((need - 1) / 8.0)) + 1


def _copyable_video(path):
    """True when the first video stream has no B-frames, so cutting its end by packet count keeps exactly the first
    frames in display order. Any doubt (probe failed, odd answer) counts as False: then the video is re-encoded."""
    try:
        r = subprocess.run([C.find_bin("ffprobe"), "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=has_b_frames", "-of", "json", path],
                           capture_output=True, text=True, timeout=30)
        st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
        return r.returncode == 0 and st.get("has_b_frames") == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _trim_a2v_output(video_path, audio_file, audio_start, target_sec, fps, crf=18):
    """Trim an a2v output video and re-mux the exact original audio slice to `target_sec` for seamless looping.
    Keeps clean integer `fps` by capping video to floor(target_sec * fps) frames (<= target_sec) while audio
    runs the exact `target_sec`, so container duration equals `target_sec` with no trailing silence or double-beat.
    Only the end is cut, so a video without B-frames is copied as it is (no second encode); one with B-frames is
    re-encoded, because there the packet order differs from the display order."""
    target_sec = float(target_sec)
    fps = float(fps)
    v_frames = max(1, int(math.floor(target_sec * fps + 1e-6)))
    aud_src = drafts.audio_path(audio_file)
    ext = os.path.splitext(video_path)[1].lower()
    tmp = video_path + ".trim" + (ext or ".mp4")
    if ext == ".webm":
        vcodec = ["-c:v", "libsvtav1", "-crf", str(clamp(int(crf), 0, 63)), "-pix_fmt", "yuv420p"]
        acodec = ["-c:a", "libopus", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        extra = []
    else:
        vcodec = ["-c:v", "libx264", "-preset", "fast", "-crf", str(clamp(int(crf), 0, 51)), "-pix_fmt", "yuv420p"]
        acodec = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        extra = ["-movflags", "+faststart+use_metadata_tags"] if ext in (".mp4", ".mov") else []
    if _copyable_video(video_path):
        vcut = ["-c:v", "copy", "-frames:v", str(v_frames)]
    else:
        vcut = ["-vf", "trim=end_frame=%d" % v_frames, *vcodec]
    cmd = [
        C.find_bin("ffmpeg"), "-y", "-v", "error",
        "-i", video_path,
        "-ss", "%.4f" % max(0.0, float(audio_start)), "-t", "%.4f" % target_sec, "-i", aud_src,
        "-map", "0:v:0", "-map", "1:a:0",
        *vcut, *acodec,
        "-map_metadata", "0", *extra,
        tmp,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=max(180, int(v_frames * 0.6)))
    if r.returncode != 0 or not os.path.isfile(tmp):
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError((r.stderr or "ffmpeg trim error")[:240])
    os.replace(tmp, video_path)
    return v_frames


def prepare_images(p):
    """Process (rotate / crop / fill / fit) every source image (and trim audio for a2v) to final size/duration."""
    W, H = p["width"], p["height"]
    pr = {"start": "", "end": "", "kf": [], "cont": "", "audio": ""}
    if p["mode"] == "cont":
        src = os.path.join(C.OUT, p["src_rel"])
        ext = os.path.splitext(src)[1] or ".mp4"
        pr["cont"] = "cont_%s%s" % (drafts.hashlib.sha1(("%s|%s" % (p["src_rel"], os.path.getmtime(src))).encode()).hexdigest()[:12], ext)
        dst = os.path.join(C.INP, pr["cont"])
        C.touch(dst)
        if not os.path.exists(dst):
            os.makedirs(C.INP, exist_ok=True)
            drafts.shutil.copyfile(src, dst)
    if p["mode"] in ("i2v", "flf") or (p["mode"] == "a2v" and p["image_start"]):
        pr["start"] = drafts.process(p["image_start"], p["fit_start"], W, H)
    if p["mode"] == "flf" or (p["mode"] == "a2v" and p["image_end"]):
        pr["end"] = drafts.process(p["image_end"], p["fit_end"], W, H)
    if p["mode"] == "a2v" and p["audio_file"]:
        pr["audio"] = drafts.prepare_audio(p["audio_file"], p["audio_start"], p["frames"] / float(p["fps"]))
    pr["kf"] = [drafts.process(k["image"], k["fit"], W, H) for k in p["keyframes"]]
    if p["pose"]["on"]:
        prepare_pose(p, pr)
    p["proc"] = pr
    return p


def prepare_pose(p, pr):
    """Turn the pose settings into the control video ComfyUI loads (and a still of it for the library)."""
    c, W, H, n, fps = p["pose"], p["width"], p["height"], p["frames"], p["fps"]
    still = None
    if c["source"] == "editor":
        show = (c["hands"], c["face"], c["head"])
        legs = c["legs"] or not c["anchors"]          # leaving out legs only does something with keyframe anchors
        if c["tracks"]:
            pr["pose"] = pose.track_video(c["doc"], W, H, n, fps)
        elif c["anchors"]:
            pr["pose_anchors"] = pose.anchor_pictures(c["doc"], W, H, n, fps, *show, legs)
            pr["pose"] = pr["pose_anchors"][0]["file"]
        else:
            pr["pose"] = pose.control_video(c["doc"], W, H, n, fps, *show)
        still = pose.render(pose.people_at(c["doc"], 0.0), c["doc"]["w"], c["doc"]["h"], W, H, *show, legs)
    elif c["source"] == "image":
        path = drafts.img_path(c["image"])
        pr["pose"] = pose.control_picture_video(path, W, H, n, fps)
        still = pose.fit_picture(path, W, H)
    else:
        m = pose.motion_source(os.path.join(C.OUT, p["pose_src_rel"]), c["video_start"], W, H, n, fps)
        if m["frames"] < 9:
            raise Msg("err.pose_video_short", "The source video is shorter than the chosen start time")
        pr["pose"], pr["pose_crop"], pr["pose_frames"] = m["file"], m["crop"], min(m["frames"], n)
    if still is not None:
        pr["pose_still"] = pr["pose"] + ".png"
        still.save(os.path.join(C.INP, pr["pose_still"]), "PNG")


def _pose_lora(c):
    return pose.LORA_TRACK if c.get("tracks") else pose.LORA


def _require_pose_models(p):
    c = p["pose"]
    if not c["on"]:
        return
    if _pose_lora(c) not in _models("loras"):
        raise Msg("err.pose_lora_missing", "Pose model missing: models/loras/{m}", m=_pose_lora(c))
    if c["source"] == "video" and pose.DETECTOR not in _models("checkpoints"):
        raise Msg("err.pose_detector_missing", "Pose detector missing: models/checkpoints/{m}", m=pose.DETECTOR)


def _enh_seed(p):
    return int(p["seed"]) if p["enh_seed_follow"] else int(p["enh_seed"])


def _enhancer(add, p, te, img_raw):
    e = {"clip": [te, 0], "prompt": p["prompt"], "max_length": p["enh_max_len"], "sampling_mode": "on",
         "sampling_mode.temperature": p["enh_temp"], "sampling_mode.top_k": p["enh_top_k"], "sampling_mode.top_p": p["enh_top_p"],
         "sampling_mode.min_p": p["enh_min_p"], "sampling_mode.repetition_penalty": p["enh_rep"], "sampling_mode.seed": _enh_seed(p),
         "thinking": p["enh_thinking"], "use_default_template": True}
    if img_raw:
        e["image"] = img_raw
    tg = add("TextGenerateLTX2Prompt", e, "node.enhance")
    return tg, add("PreviewAny", {"source": [tg, 0]}, "node.preview_text")


def build_graph(p):
    """Returns (graph, labels, ids). Mirrors the official LTX-2.3 templates; distilled checkpoint, no dev LoRA needed.
    Labels are translation keys."""
    n, lab, cnt = {}, {}, [0]

    def add(cls, inputs, label):
        cnt[0] += 1
        k = str(cnt[0])
        n[k], lab[k] = {"class_type": cls, "inputs": inputs}, label
        return k

    W, H, L, fps, seed = p["width"], p["height"], p["frames"], float(p["fps"]), int(p["seed"])
    w1, h1 = (W // 2, H // 2) if p["upscale"] else (W, H)
    pr = p.get("proc") or {"start": p.get("image_start", ""), "end": p.get("image_end", ""), "kf": [], "audio": p.get("audio_file", "")}
    ck = add("CheckpointLoaderSimple", {"ckpt_name": p["checkpoint"]}, "node.checkpoint")
    te = add("LTXAVTextEncoderLoader", {"text_encoder": p["text_encoder"], "ckpt_name": p["checkpoint"], "device": p["te_device"]}, "node.text_encoder")
    av = add("LTXVAudioVAELoader", {"ckpt_name": p["checkpoint"]}, "node.audio_vae")
    model, vae = [ck, 0], [ck, 2]
    iclora = None
    if (p.get("pose") or {}).get("on") and p["mode"] != "cont":      # directly on the checkpoint: its metadata is read below
        ic = add("LoraLoaderModelOnly", {"model": model, "lora_name": _pose_lora(p["pose"]), "strength_model": 1.0}, "node.pose_lora")
        model = [ic, 0]
        iclora = add("GetICLoRAParameters", {"iclora_model": [ic, 0]}, "node.pose_params")
    for i in (1, 2):
        if p["lora%d" % i]:
            k = add("LoraLoaderModelOnly", {"model": model, "lora_name": p["lora%d" % i], "strength_model": p["lora%d_strength" % i]}, "node.lora%d" % i)
            model = [k, 0]

    def load_img(name, w, h):
        li = add("LoadImage", {"image": name}, "node.load_image")
        sc = add("ImageScale", {"image": [li, 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}, "node.scale_image")
        pp = add("LTXVPreprocess", {"image": [sc, 0], "img_compression": p["img_compression"]}, "node.prep_image")
        return [sc, 0], [pp, 0]

    img_start_raw = img_start = img_end = None
    if p["mode"] in ("i2v", "flf") or (p["mode"] == "a2v" and pr.get("start")):
        img_start_raw, img_start = load_img(pr["start"], w1, h1)
    if p["mode"] == "flf" or (p["mode"] == "a2v" and pr.get("end")):
        _r, img_end = load_img(pr["end"], w1, h1)
    kf_imgs = [load_img(nm, w1, h1)[1] for nm in pr["kf"]]
    pc = p.get("pose") or {}
    posing = bool(pc.get("on")) and p["mode"] != "cont"
    guided = p["mode"] in ("flf", "cont") or bool(kf_imgs) or (p["mode"] == "a2v" and img_end is not None) or posing

    text, ids = p["prompt"], {}
    if p["enhance"]:
        tg, ids["text"] = _enhancer(add, p, te, img_start_raw)
        text = [tg, 0]
    pos = add("CLIPTextEncode", {"text": text, "clip": [te, 0]}, "node.encode_prompt")
    neg = add("CLIPTextEncode", {"text": p["negative"], "clip": [te, 0]}, "node.encode_negative")
    cond = add("LTXVConditioning", {"positive": [pos, 0], "negative": [neg, 0], "frame_rate": fps}, "node.conditioning")
    posr, negr = [cond, 0], [cond, 1]
    lat = add("EmptyLTXVLatentVideo", {"width": w1, "height": h1, "length": L, "batch_size": 1}, "node.latent")
    latent = [lat, 0]
    if p["mode"] == "i2v" or (p["mode"] == "a2v" and img_start is not None):
        k = add("LTXVImgToVideoInplace", {"vae": vae, "image": img_start, "latent": latent, "strength": p["strength_start"], "bypass": False}, "node.set_start")
        latent = [k, 0]

    def guide(img, idx, strength, label, params=None):
        nonlocal posr, negr, latent
        inp = {"positive": posr, "negative": negr, "vae": vae, "latent": latent, "image": img, "frame_idx": idx, "strength": strength}
        if params:
            inp["iclora_parameters"] = params
        g = add("LTXVAddGuide", inp, label)
        posr, negr, latent = [g, 0], [g, 1], [g, 2]

    if p["mode"] == "flf":
        guide(img_start, 0, p["strength_start"], "node.set_first")
        guide(img_end, -1, p["strength_end"], "node.set_last")
    elif p["mode"] == "a2v" and img_end is not None:
        guide(img_end, -1, p["strength_end"], "node.set_last")
    for img, kf in zip(kf_imgs, p["keyframes"]):
        guide(img, kf["idx"], kf["strength"], "node.set_keyframe")
    if p["mode"] == "cont":       # the last `cont_overlap` frames of the source video become the first frames of the new clip
        lv = add("LoadVideo", {"file": pr.get("cont") or "x.mp4"}, "node.load_video")
        gv = add("GetVideoComponents", {"video": [lv, 0]}, "node.video_frames")
        n_src = int(p.get("src_frames") or p["cont_overlap"])
        ib = add("ImageFromBatch", {"image": [gv, 0], "batch_index": max(0, n_src - p["cont_overlap"]), "length": p["cont_overlap"]}, "node.pick_frames")
        sc = add("ImageScale", {"image": [ib, 0], "upscale_method": "lanczos", "width": w1, "height": h1, "crop": "center"}, "node.scale_image")
        guide([sc, 0], 0, p["strength_cont"], "node.set_overlap")
    if posing and pr.get("pose_anchors"):            # keyframe anchors: one single-frame pose guide per keyframe
        for a in pr["pose_anchors"]:
            li = add("LoadImage", {"image": a["file"]}, "node.load_pose")
            guide([li, 0], a["idx"], pc["strength"], "node.set_pose", [iclora, 0])
    elif posing:
        lv = add("LoadVideo", {"file": pr.get("pose") or "x.mp4"}, "node.load_pose")
        frames = [add("GetVideoComponents", {"video": [lv, 0]}, "node.video_frames"), 0]
        if pc["source"] == "video":                  # skeletons of every source frame, then back to the picture area
            x, y, cw, ch = pr.get("pose_crop") or (0, 0, W, H)
            sd = add("CheckpointLoaderSimple", {"ckpt_name": pose.DETECTOR}, "node.pose_detector")
            ex = add("SDPoseKeypointExtractor", {"model": [sd, 0], "vae": [sd, 2], "image": frames, "batch_size": 16}, "node.pose_detect")
            stick = int(clamp(round(4 * min(W, H) / 512.0), 2, 10))
            dr = add("SDPoseDrawKeypoints", {"keypoints": [ex, 0], "draw_body": True, "draw_hands": pc["hands"], "draw_face": pc["face"] and pc["head"],
                                             "draw_feet": False, "stick_width": stick, "face_point_size": max(1, stick // 2),
                                             "score_threshold": 0.4, "draw_head": pc["head"]}, "node.pose_draw")
            frames = [add("ImageCrop", {"image": [dr, 0], "width": cw, "height": ch, "x": x, "y": y}, "node.pose_crop"), 0]
        guide(frames, 0, pc["strength"], "node.set_pose", [iclora, 0])
    la = None
    if p["mode"] == "a2v":
        la = add("LoadAudio", {"audio": pr.get("audio") or "x.wav"}, "node.load_audio")
        ae = add("LTXVAudioVAEEncode", {"audio": [la, 0], "audio_vae": [av, 0]}, "node.encode_audio")
        noise_val = round(max(0.0, 1.0 - min(1.0, p["audio_strength"])), 3)
        sm = add("SolidMask", {"value": noise_val, "width": 1, "height": 1}, "node.audio_mask")
        nm = add("SetLatentNoiseMask", {"samples": [ae, 0], "mask": [sm, 0]}, "node.audio_lock")
        aud_lat = [nm, 0]
        if p["audio_strength"] > 1.0:
            mg = add("LTXVModalityGuidance", {"model": model, "modality_scale": round(1.0 + (p["audio_strength"] - 1.0) * 2.0, 2),
                                              "start_percent": 0.0, "end_percent": 1.0}, "node.av_guidance")
            model = [mg, 0]
    else:
        aud = add("LTXVEmptyLatentAudio", {"frames_number": L, "frame_rate": fps, "batch_size": 1, "audio_vae": [av, 0]}, "node.audio_latent")
        aud_lat = [aud, 0]
    cat = add("LTXVConcatAVLatent", {"video_latent": latent, "audio_latent": aud_lat}, "node.join_av")
    samp = add("KSamplerSelect", {"sampler_name": p["sampler"]}, "node.sampler")
    sig = add("ManualSigmas", {"sigmas": p["sigmas"]}, "node.sigmas")
    gd = add("CFGGuider", {"model": model, "positive": posr, "negative": negr, "cfg": p["cfg"]}, "node.guider")
    nz = add("RandomNoise", {"noise_seed": seed}, "node.noise")
    s1 = add("SamplerCustomAdvanced", {"noise": [nz, 0], "guider": [gd, 0], "sampler": [samp, 0], "sigmas": [sig, 0], "latent_image": [cat, 0]},
             "node.sampling1" if p["upscale"] else "node.sampling")
    sep = add("LTXVSeparateAVLatent", {"av_latent": [s1, 0]}, "node.split_av")
    vid, auda = [sep, 0], [sep, 1]
    if guided:
        cr = add("LTXVCropGuides", {"positive": posr, "negative": negr, "latent": vid}, "node.crop_guides")
        vid = [cr, 2]
    if p["upscale"]:
        um = add("LatentUpscaleModelLoader", {"model_name": p["upscale_model"]}, "node.upscaler")
        up = add("LTXVLatentUpsampler", {"samples": vid, "upscale_model": [um, 0], "vae": vae}, "node.upsample")
        lat2 = [up, 0]
        if p["mode"] == "i2v" or (p["mode"] == "a2v" and pr.get("start")):
            _r, img2 = load_img(pr["start"], W, H)
            k = add("LTXVImgToVideoInplace", {"vae": vae, "image": img2, "latent": lat2, "strength": p["up_strength"], "bypass": False}, "node.set_start2")
            lat2 = [k, 0]
        cat2 = add("LTXVConcatAVLatent", {"video_latent": lat2, "audio_latent": auda}, "node.join_av2")
        gd2 = add("CFGGuider", {"model": model, "positive": posr, "negative": negr, "cfg": p["cfg"]}, "node.guider2")
        nz2 = add("RandomNoise", {"noise_seed": (seed + 1) % (2 ** 63)}, "node.noise2")
        sg2 = add("ManualSigmas", {"sigmas": p["up_sigmas"]}, "node.sigmas2")
        s2 = add("SamplerCustomAdvanced", {"noise": [nz2, 0], "guider": [gd2, 0], "sampler": [samp, 0], "sigmas": [sg2, 0], "latent_image": [cat2, 0]}, "node.sampling2")
        sep2 = add("LTXVSeparateAVLatent", {"av_latent": [s2, 0]}, "node.split_av2")
        vid, auda = [sep2, 0], [sep2, 1]
    dec = add("VAEDecodeTiled", {"samples": vid, "vae": vae, "tile_size": p["tile_size"], "overlap": p["overlap"],
                                 "temporal_size": p["temporal_size"], "temporal_overlap": p["temporal_overlap"]}, "node.decode_video")
    cv_in = {"images": [dec, 0], "fps": fps}
    if p["mode"] == "a2v" and la is not None:
        cv_in["audio"] = [la, 0]
    elif p["audio"]:
        ad = add("LTXVAudioVAEDecode", {"samples": auda, "audio_vae": [av, 0]}, "node.decode_audio")
        cv_in["audio"] = [ad, 0]
    cv = add("CreateVideo", cv_in, "node.assemble")
    save = {"video": [cv, 0], "filename_prefix": p["prefix"], "format": p["container"], "format.codec": p["codec"]}
    if p["codec"] != "auto":
        save["format.codec.encoding"] = "re-encode"
        save["format.codec.encoding.crf"] = float(p["crf"])
    ids["save"] = add("SaveVideo", save, "node.save")
    return n, lab, ids


def build_upscale_graph(p):
    """Standalone SeedVR2 diffusion video upscaler graph: LoadVideo -> GetVideoComponents -> SeedVR2VideoUpscaler -> CreateVideo -> SaveVideo."""
    n, lab, cnt = {}, {}, [0]

    def add(cls, inputs, label):
        cnt[0] += 1
        k = str(cnt[0])
        n[k], lab[k] = {"class_type": cls, "inputs": inputs}, label
        return k

    lv = add("LoadVideo", {"file": p["src_inp"]}, "node.load_video")
    gv = add("GetVideoComponents", {"video": [lv, 0]}, "node.video_frames")
    dit_in = {"model": p["seedvr2_model"], "device": "cuda:0", "blocks_to_swap": p["seedvr2_blocks_to_swap"],
              "offload_device": "cpu" if p["seedvr2_blocks_to_swap"] > 0 else "none",
              "attention_mode": p.get("seedvr2_attention", "sdpa")}
    dit = add("SeedVR2LoadDiTModel", dit_in, "node.load_dit")
    tile = int(p.get("seedvr2_vae_tile") or 768)
    ovl = int(p.get("seedvr2_vae_overlap") or (64 if tile <= 768 else 128))
    vae = add("SeedVR2LoadVAEModel", {"model": "ema_vae_fp16.safetensors", "device": "cuda:0",
                                      "encode_tiled": True, "encode_tile_size": tile, "encode_tile_overlap": ovl,
                                      "decode_tiled": True, "decode_tile_size": tile, "decode_tile_overlap": ovl}, "node.load_vae")
    up = add("SeedVR2VideoUpscaler", {
        "image": [gv, 0], "dit": [dit, 0], "vae": [vae, 0],
        "seed": int(p["seed"]), "resolution": int(p["up_target_res"]), "max_resolution": 0,
        "batch_size": int(p["seedvr2_batch"]), "uniform_batch_size": True,
        "temporal_overlap": int(p.get("seedvr2_temporal_overlap", 2)), "prepend_frames": 0,
        "color_correction": str(p.get("seedvr2_color") or "lab"),
        "offload_device": str(p.get("seedvr2_offload") or "cpu"),
    }, "node.seedvr2")
    cv_in = {"images": [up, 0], "fps": [gv, 2]}
    if p.get("audio"):
        cv_in["audio"] = [gv, 1]
    cv = add("CreateVideo", cv_in, "node.assemble")
    save = {"video": [cv, 0], "filename_prefix": p["prefix"] + "_up", "format": p["container"], "format.codec": p["codec"]}
    if p["codec"] != "auto":
        save["format.codec.encoding"] = "re-encode"
        save["format.codec.encoding.crf"] = float(p["crf"])
    sid = add("SaveVideo", save, "node.save")
    return n, lab, {"save": sid}


def build_preview_graph(p):
    """Only the Gemma step: text encoder (+ start image) -> TextGenerateLTX2Prompt -> PreviewAny."""
    n, lab, cnt = {}, {}, [0]

    def add(cls, inputs, label):
        cnt[0] += 1
        k = str(cnt[0])
        n[k], lab[k] = {"class_type": cls, "inputs": inputs}, label
        return k

    te = add("LTXAVTextEncoderLoader", {"text_encoder": p["text_encoder"], "ckpt_name": p["checkpoint"], "device": p["te_device"]}, "node.text_encoder")
    img = None
    if (p["mode"] in ("i2v", "flf") or (p["mode"] == "a2v" and p.get("image_start"))) and (p.get("proc") or {}).get("start"):
        li = add("LoadImage", {"image": p["proc"]["start"]}, "node.load_image")
        img = [add("ImageScale", {"image": [li, 0], "upscale_method": "lanczos", "width": p["width"], "height": p["height"], "crop": "center"}, "node.scale_image"), 0]
    _tg, pv = _enhancer(add, p, te, img)
    return n, lab, {"text": pv}


# ---------------------------------------------------------------- continuation source
def source_info(src):
    """Resolve a library id or an output-relative path to a video file and probe it. Returns {rel, frames, fps, w, h, audio}."""
    if not src:
        raise Msg("err.source_missing", "Choose the video to continue")
    rel = next((i["file"] for i in LIB["items"] if i["id"] == src), src)
    f = os.path.realpath(os.path.join(C.OUT, rel.replace("\\", "/")))     # a library written on Windows works on Linux too
    if not (f.startswith(C.OUT + os.sep) and os.path.isfile(f)):
        raise Msg("err.source_unknown", "Source video not found: {name}", name=str(src)[:60])
    try:
        info = joiner.probe(f)
    except Exception:
        raise Msg("err.source_unreadable", "Source video cannot be read: {name}", name=str(src)[:60])
    return {**info, "rel": rel.replace("\\", "/")}


def extract_last_frame(video_id, frame=None):
    """Extract the exact last decodable frame of a library video (or frame number `frame`, counted from 0, when the
    timeline shows the video only up to there) into drafts/images/ (recording lineage)."""
    src = source_info(video_id)
    vid_path = os.path.realpath(os.path.join(C.OUT, src["rel"]))
    n = max(1, int(src["frames"] or 1))
    k = n - 1 if frame is None else max(0, min(n - 1, int(frame)))
    # the origin names the time the frame is shown at: frame k starts at k/fps, not at the clip's end
    last_ms = int(round(k / max(float(src["fps"] or 24), 1.0) * 1000))
    os.makedirs(drafts.IMG, exist_ok=True)
    tmp = os.path.join(drafts.IMG, ".lf_%s.png" % uuid.uuid4().hex[:10])
    try:
        if k < n - 1:                     # an inner frame: picked by number, decoding from the start (exact, no seeking)
            cmd = [C.find_bin("ffmpeg"), "-y", "-v", "error", "-i", vid_path, "-vf", "select=eq(n\\,%d)" % k, "-frames:v", "1", tmp]
        else:
            cmd = [C.find_bin("ffmpeg"), "-y", "-v", "error", "-sseof", "-0.5", "-i", vid_path, "-update", "1", tmp]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if (r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0) and k == n - 1:
            r = subprocess.run(
                [C.find_bin("ffmpeg"), "-y", "-v", "error", "-i", vid_path, "-update", "1", tmp],
                capture_output=True, text=True, timeout=30,
            )
        if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            raise Msg("err.source_unreadable", "Source video cannot be read: {name}", name=str(video_id)[:60])
        with open(tmp, "rb") as fh:
            raw = fh.read()
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return drafts.save_image_bytes("frame_%s_%dms.png" % (video_id, last_ms), raw, ".png")


def ffprobe_info(path):
    """Extract container, video, and audio stream metadata via ffprobe."""
    try:
        out = subprocess.check_output(
            [C.find_bin("ffprobe"), "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
            stderr=subprocess.DEVNULL, timeout=10,
        )
        data = json.loads(out.decode("utf-8", "replace"))
    except Exception:
        return None
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), None)
    aus = next((s for s in streams if s.get("codec_type") == "audio"), None)
    def _fps(s):
        r = (s or {}).get("r_frame_rate") or (s or {}).get("avg_frame_rate") or ""
        if "/" in r:
            a, b = r.split("/", 1)
            return round(int(a) / max(int(b), 1), 2)
        return round(float(r), 2) if r else None
    info = {
        "format": (fmt.get("format_name") or "").split(",")[0] or None,
        "duration": round(float(fmt["duration"]), 2) if fmt.get("duration") else None,
        "bitrate_kbps": round(int(fmt["bit_rate"]) / 1000) if fmt.get("bit_rate") else None,
    }
    if vs:
        vcodec = vs.get("codec_name") or ""
        if vs.get("profile"):
            vcodec = f"{vcodec} ({vs['profile']})"
        info.update(
            vcodec=vcodec or None,
            pix_fmt=vs.get("pix_fmt"),
            v_fps=_fps(vs),
            v_bitrate_kbps=round(int(vs["bit_rate"]) / 1000) if vs.get("bit_rate") else None,
        )
    if aus:
        info.update(
            acodec=aus.get("codec_name"),
            sample_rate=int(aus["sample_rate"]) if aus.get("sample_rate") else None,
            channels=aus.get("channels"),
        )
    return info


def probe_item(item_id):
    """Return cached or freshly probed ffprobe metadata for a library item."""
    with LK:
        it = next((i for i in LIB["items"] if i["id"] == item_id), None)
    if not it:
        raise Msg("err.source_unknown", "Source video not found: {name}", name=str(item_id)[:60])
    if it.get("ffprobe"):
        return it["ffprobe"]
    f = os.path.realpath(os.path.join(C.OUT, it["file"]))
    if not (f.startswith(C.OUT + os.sep) and os.path.isfile(f)):
        return None
    info = ffprobe_info(f)
    if info:
        with LK:
            it["ffprobe"] = info
            _lib_save()
    return info


_ATTN_CAPS = None


def _attention_caps():
    """Detect installed attention acceleration backends once via importlib.util.find_spec + import check."""
    global _ATTN_CAPS
    if _ATTN_CAPS is not None:
        return _ATTN_CAPS
    sa = importlib.util.find_spec("sageattention") is not None
    if sa:
        try:
            import sageattention
            sa = hasattr(sageattention, "sageattn_varlen") and hasattr(sageattention, "sageattn")
        except Exception:
            sa = False
    fa = importlib.util.find_spec("flash_attn") is not None
    if fa:
        try:
            import flash_attn  # noqa: F401
        except Exception:
            fa = False
    _ATTN_CAPS = {"sdpa": True, "sageattn_2": sa, "flash_attn_2": fa}
    return _ATTN_CAPS


def _resolve_attention(requested):
    caps = _attention_caps()
    mode = str(requested or ("sageattn_2" if caps["sageattn_2"] else "sdpa"))
    if mode not in ("sdpa", "flash_attn_2", "sageattn_2") or not caps.get(mode):
        return "sdpa"
    return mode


# ---------------------------------------------------------------- options / library
def _models(category):
    return modelpaths.list_models(category, C.COMFY, CFG.get_model_search_paths())


def _require_gemma(p):
    """The prompt optimizer (TextGenerateLTX2Prompt) only works with a Gemma text encoder that is really there."""
    name = str(p["text_encoder"])
    if not modelpaths.is_gemma(name) or name not in _models("text_encoders"):
        raise Msg("err.gemma_missing", "Prompt enhancement needs a Gemma text encoder, but '{name}' is not an available one", name=name[:80])


def options():
    caps = _attention_caps()
    encoders = _models("text_encoders")
    checkpoints, loras = _models("checkpoints"), _models("loras")
    return {"pose": pose.availability(loras, checkpoints),
            "checkpoints": [m for m in checkpoints if m != pose.DETECTOR], "text_encoders": encoders, "upscale_models": _models("latent_upscale_models"),
            "gemma_encoders": [n for n in encoders if modelpaths.is_gemma(n)],
            "loras": [m for m in loras if m not in (pose.LORA, pose.LORA_TRACK)], "samplers": SAMPLERS, "max_keyframes": MAX_KEYFRAMES,
            "attention_caps": caps, "default_attention": "sageattn_2" if caps["sageattn_2"] else "sdpa"}


def _lib_load():
    LIB["items"] = libstore.read(LIB_FILE, list) or []


def _lib_save():
    LIB["rev"] += 1
    if libstore.blocked(LIB_FILE):                     # not readable at the start: never write over it, try again now
        LIB["items"] = libstore.merged(libstore.read(LIB_FILE, list, tries=1) or [], LIB["items"])
        if libstore.blocked(LIB_FILE):
            return
    libstore.write(LIB_FILE, LIB["items"])


def make_thumb(rel, tid):
    """First decodable frame as a 360 px wide jpg; returns True on success."""
    try:
        import av
        os.makedirs(THUMBS, exist_ok=True)
        c = av.open(os.path.join(C.OUT, rel))
        try:
            for fr in c.decode(video=0):
                im = fr.to_image()
                im.thumbnail((360, 360))
                im.save(os.path.join(THUMBS, tid + ".jpg"), quality=82)
                return True
        finally:
            c.close()
    except Exception as e:
        log("thumbnail failed: %s" % e)
    return False


def library():
    import lineage
    origins = lineage.read_origins()
    with LK:
        out = []
        for it in reversed(LIB["items"]):
            au = (it.get("inputs") or {}).get("audio")
            ori = origins.get(au.get("file")) if isinstance(au, dict) else None
            if isinstance(ori, dict) and ori.get("project") and ori.get("sec") is not None:
                it = {**it, "inputs": {**it["inputs"], "audio": {**au, "origin": {"project": ori["project"], "sec": ori["sec"]}}}}
            out.append(it)
        return {"items": out, "rev": LIB["rev"]}


def lib_remove(item_id):
    lib_remove_many([item_id])


def lib_remove_many(ids):
    ids = set(ids)
    with LK:
        gone = [i for i in LIB["items"] if i["id"] in ids]
        LIB["items"] = [i for i in LIB["items"] if i["id"] not in ids]
        _lib_save()
    import video_import
    video_import.remove_files(gone)
    for item_id in [i["id"] for i in gone]:             # ids from the library only: they become file names
        for f in (os.path.join(THUMBS, item_id + ".jpg"), os.path.join(drafts.LIBIMG, item_id + "_start.png"), os.path.join(drafts.LIBIMG, item_id + "_end.png"),
                  os.path.join(drafts.LIBIMG, item_id + "_pose.png"), *[os.path.join(drafts.LIBIMG, "%s_kf%d.png" % (item_id, n)) for n in range(MAX_KEYFRAMES)]):
            try:
                os.remove(f)
            except OSError:
                pass


def lib_rate(item_id, rating):
    """rating: 1 = keep (star), -1 = reject, 0 = unrated."""
    rating = max(-1, min(1, int(rating or 0)))
    with LK:
        it = next((i for i in LIB["items"] if i["id"] == item_id), None)
        if it is None:
            raise Msg("err.lib_missing", "Video {id} is not in the library", id=item_id)
        if rating:
            it["rating"] = rating
        else:
            it.pop("rating", None)
        _lib_save()


def lib_rename(item_id, title):
    """Update a library item's display title."""
    title = str(title or "").strip()[:120]
    if not title:
        raise Msg("err.bad_request", "Missing field: {k}", k="title")
    with LK:
        it = next((i for i in LIB["items"] if i["id"] == item_id), None)
        if it is None:
            raise Msg("err.lib_missing", "Video {id} is not in the library", id=item_id)
        it["title"] = title
        _lib_save()
    return title


def _clean_tags(tags):
    if isinstance(tags, str):
        tags = tags.split(",")
    out, seen = [], set()
    for t in (tags or []):
        s = str(t or "").strip()[:40]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def lib_update(item_id, title=None, category=None, tags=None):
    """Update a video library item's title, category, and/or tags."""
    with LK:
        it = next((i for i in LIB["items"] if i["id"] == item_id), None)
        if it is None:
            raise Msg("err.lib_missing", "Video {id} is not in the library", id=item_id)
        if title is not None:
            t = str(title).strip()[:120]
            if t:
                it["title"] = t
        if category is not None:
            cat = str(category).strip()[:40]
            if cat:
                it["category"] = cat
            else:
                it.pop("category", None)
        if tags is not None:
            cleaned = _clean_tags(tags)
            if cleaned:
                it["tags"] = cleaned
            else:
                it.pop("tags", None)
        _lib_save()
        return {"title": it.get("title", ""), "category": it.get("category", ""), "tags": it.get("tags", [])}


def lib_bulk(ids, action, category=None, tags=None, rating=None):
    """Bulk update or delete video library items."""
    id_set = set(ids or [])
    if not id_set:
        return {"ok": True, "count": 0}
    if action == "delete":
        lib_remove_many(id_set)
        return {"ok": True, "count": len(id_set)}
    with LK:
        count = 0
        for it in LIB["items"]:
            if it["id"] not in id_set:
                continue
            count += 1
            if action == "category":
                cat = str(category or "").strip()[:40]
                if cat:
                    it["category"] = cat
                else:
                    it.pop("category", None)
            elif action == "tag":
                add = _clean_tags(tags)
                cur = list(it.get("tags") or [])
                seen = {x.lower() for x in cur}
                for a in add:
                    if a.lower() not in seen:
                        seen.add(a.lower())
                        cur.append(a)
                if cur:
                    it["tags"] = cur
            elif action == "rate":
                r = max(-1, min(1, int(rating or 0)))
                if r:
                    it["rating"] = r
                else:
                    it.pop("rating", None)
        _lib_save()
        return {"ok": True, "count": count}


# ---------------------------------------------------------------- jobs
def _summary(j):
    p = j["params"]
    s = {k: j.get(k) for k in ("id", "kind", "status", "label", "pct", "value", "max", "error", "error_key", "error_params",
                              "hint_key", "hint_params", "detail", "file", "file_mb", "wall_s", "dl_gb", "dl_file",
                              "vram_peak", "ram_peak", "rss_peak", "swap_peak", "util_avg", "final_prompt", "t_submit", "t0", "t1", "notes", "cancel", "pose")}
    s.update(mode=p["mode"], w=p["width"], h=p["height"], sec=round(p["frames"] / p["fps"], 2), frames=p["frames"], fps=p["fps"], seed=p["seed"],
             prompt=p["prompt"][:140], upscale=p["upscale"], audio=p["audio"], enhance=p["enhance"],
             up_target_res=p.get("up_target_res"), seedvr2_model=p.get("seedvr2_model"), posed=bool((p.get("pose") or {}).get("on")))
    return s


def submit(raw):
    base, notes = normalize(raw)
    if C.BUSY["owner"] == "tester":
        raise Msg("err.tester_busy", "The Limit Tester is using ComfyUI right now - stop it first")
    if base["enhance"]:
        _require_gemma(base)
    _require_pose_models(base)
    prepare_images(base)
    have = base["proc"].get("pose_frames")
    if base["pose"]["on"] and have and have < base["frames"]:
        notes.append(note("note.pose_short", "The motion source covers only {n} of {m} frames - the rest moves freely", n=have, m=base["frames"]))
    drafts.snapshot(raw, "submitted")
    ids = []
    with COND:
        for i in range(base["count"]):
            p = dict(base)
            p["seed"] = random.randrange(2 ** 32) if base["seed_random"] else (base["seed"] + i)
            j = {"id": uuid.uuid4().hex[:10], "kind": "video", "params": p, "status": "queued", "t_submit": time.time(), "label": "job.waiting", "pct": 0, "notes": notes}
            JOBS.append(j)
            ids.append(j["id"])
        C.trim_jobs(JOBS, 60)
        LAST["activity"] = time.time()
        COND.notify_all()
    return {"ids": ids, "notes": notes}


def submit_preview(raw):
    """Run only the Gemma prompt enhancement and return its text (shown in the form, editable before generating)."""
    base, notes = normalize({**raw, "enhance": True})
    if C.BUSY["owner"] == "tester":
        raise Msg("err.tester_busy", "The Limit Tester is using ComfyUI right now - stop it first")
    _require_gemma(base)
    base["pose"] = {**base["pose"], "on": False}          # the Gemma step does not need the control video
    base["seed"] = random.randrange(2 ** 32) if base["seed_random"] else base["seed"]
    base["enh_seed_used"] = _enh_seed(base)
    prepare_images(base)
    with COND:
        j = {"id": uuid.uuid4().hex[:10], "kind": "preview", "params": base, "status": "queued", "t_submit": time.time(), "label": "job.waiting", "pct": 0, "notes": notes}
        JOBS.append(j)
        C.trim_jobs(JOBS, 60)
        LAST["activity"] = time.time()
        COND.notify_all()
    return {"id": j["id"], "seed": base["seed"]}


def submit_detect(raw):
    """Read the skeleton(s) of one photo with SDPose (queued like any other ComfyUI job)."""
    from PIL import Image, ImageOps
    if C.BUSY["owner"] == "tester":
        raise Msg("err.tester_busy", "The Limit Tester is using ComfyUI right now - stop it first")
    if pose.DETECTOR not in _models("checkpoints"):
        raise Msg("err.pose_detector_missing", "Pose detector missing: models/checkpoints/{m}", m=pose.DETECTOR)
    name = str(raw.get("file") or "")
    src = drafts.img_path(name)
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    w, h = im.size
    s = min(1.0, 1536.0 / max(w, h))
    if s < 1.0:
        im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
    PW, PH, left, top = pose.detection_canvas(*im.size)
    pad = Image.new("RGB", (PW, PH), (0, 0, 0))
    pad.paste(im, (left, top))
    os.makedirs(C.INP, exist_ok=True)
    inp = "posedet_%s.png" % drafts.hashlib.sha1(("%s|%s" % (name, os.path.getmtime(src))).encode()).hexdigest()[:14]
    pad.save(os.path.join(C.INP, inp), "PNG")
    p = {"mode": "pose", "prompt": str(raw.get("name") or name)[:80], "width": w, "height": h, "frames": 1, "fps": 1, "seed": 0,
         "upscale": False, "audio": False, "enhance": False, "det_input": inp, "det_offset": [left, top], "det_scale": s,
         "port": int(raw.get("port") or DEF["port"]), "server_args": str(raw.get("server_args") or ""),
         "ram_guard": DEF["ram_guard"], "timeout": 900, "idle_stop_min": 0}
    with COND:
        j = {"id": uuid.uuid4().hex[:10], "kind": "pose", "params": p, "status": "queued", "t_submit": time.time(), "label": "job.waiting", "pct": 0, "notes": []}
        JOBS.append(j)
        C.trim_jobs(JOBS, 60)
        LAST["activity"] = time.time()
        COND.notify_all()
    return {"id": j["id"]}


def build_detect_graph(p):
    n, lab, cnt = {}, {}, [0]

    def add(cls, inputs, label):
        cnt[0] += 1
        k = str(cnt[0])
        n[k], lab[k] = {"class_type": cls, "inputs": inputs}, label
        return k

    li = add("LoadImage", {"image": p["det_input"]}, "node.load_image")
    sd = add("CheckpointLoaderSimple", {"ckpt_name": pose.DETECTOR}, "node.pose_detector")
    ex = add("SDPoseKeypointExtractor", {"model": [sd, 0], "vae": [sd, 2], "image": [li, 0], "batch_size": 1}, "node.pose_detect")
    pv = add("PreviewAny", {"source": [ex, 0]}, "node.preview_text")
    return n, lab, {"pose": pv}


def _detect_result(p, text):
    frames = json.loads(text)
    left, top = p["det_offset"]
    people = pose.from_openpose(frames[0], left, top)
    s = p["det_scale"] or 1.0
    if s != 1.0:
        up = lambda q: [q[0] / s, q[1] / s] if q else None
        people = [{"body": [up(q) for q in x["body"]], "face": [up(q) for q in x["face"]],
                   **{k: ([up(q) for q in x[k]] if x[k] else None) for k in ("lhand", "rhand")}} for x in people]
    if not people:
        raise Msg("err.pose_nobody", "No person was found in this picture")
    return {"w": p["width"], "h": p["height"], "people": [pose.norm_person(x) for x in people]}


def submit_upscale(raw):
    """Enqueue a standalone SeedVR2 video upscale job for an existing library video."""
    if C.BUSY["owner"] == "tester":
        raise Msg("err.tester_busy", "The Limit Tester is using ComfyUI right now - stop it first")
    src_id = str(raw.get("source_video") or "").strip()
    src = source_info(src_id)
    src_item = next((i for i in LIB["items"] if i["id"] == src_id), None)
    src_path = os.path.join(C.OUT, src["rel"])
    ext = os.path.splitext(src_path)[1] or ".mp4"
    inp_name = "up_%s%s" % (drafts.hashlib.sha1(("%s|%s" % (src["rel"], os.path.getmtime(src_path))).encode()).hexdigest()[:12], ext)
    dst = os.path.join(C.INP, inp_name)
    C.touch(dst)
    if not os.path.exists(dst):
        os.makedirs(C.INP, exist_ok=True)
        drafts.shutil.copyfile(src_path, dst)
    res = clamp(int(raw.get("resolution") or 2160), 480, 4320)
    res = res + (res % 2)
    model = str(raw.get("seedvr2_model") or "seedvr2_ema_3b_fp8_e4m3fn.safetensors")
    is_7b = "7b" in model.lower()
    raw_swap = raw.get("blocks_to_swap")
    blocks_swap = clamp(int(raw_swap), 0, 36) if raw_swap is not None and raw_swap != "" else (12 if is_7b and res >= 1440 else 0)
    raw_batch = raw.get("batch_size")
    batch = clamp(int(raw_batch), 1, 33) if raw_batch is not None and raw_batch != "" else (5 if is_7b else 13)
    batch = ((batch - 1) // 4) * 4 + 1
    attn = _resolve_attention(raw.get("attention_mode"))
    vae_tile = clamp(int(raw.get("vae_tile_size") or 768), 256, 2048)
    vae_ovl = clamp(int(raw.get("vae_tile_overlap") or (64 if vae_tile <= 768 else 128)), 0, 512)
    t_ovl = clamp(int(raw.get("temporal_overlap") if raw.get("temporal_overlap") is not None else 2), 0, 16)
    offload = str(raw.get("offload_device") or "cpu")
    if offload not in ("cpu", "none", "cuda:0"):
        offload = "cpu"
    color = str(raw.get("color_correction") or "lab")
    if color not in ("lab", "wavelet", "wavelet_adaptive", "hsv", "adain", "none"):
        color = "lab"
    p = {
        "mode": "upscale",
        "prompt": ((src_item or {}).get("title") or os.path.basename(src["rel"])),
        "width": src["w"], "height": src["h"], "frames": src["frames"], "fps": round(src["fps"]),
        "audio": bool(src["audio"]), "upscale": False, "enhance": False,
        "seed": int(raw.get("seed") or random.randrange(2 ** 32)),
        "source_video": src_id, "src_rel": src["rel"], "src_inp": inp_name,
        "up_target_res": res, "seedvr2_model": model, "seedvr2_blocks_to_swap": blocks_swap, "seedvr2_batch": batch,
        "seedvr2_attention": attn, "seedvr2_vae_tile": vae_tile, "seedvr2_vae_overlap": vae_ovl,
        "seedvr2_temporal_overlap": t_ovl, "seedvr2_offload": offload, "seedvr2_color": color,
        "container": str(raw.get("container") or "auto"), "codec": str(raw.get("codec") or "auto"),
        "crf": int(raw.get("crf") or 18), "prefix": DEF["prefix"],
        "port": int(raw.get("port") or DEF["port"]), "server_args": str(raw.get("server_args") or ""),
        "ram_guard": float(raw.get("ram_guard") or DEF["ram_guard"]), "timeout": int(raw.get("timeout") or 3600),
    }
    with COND:
        j = {"id": uuid.uuid4().hex[:10], "kind": "upscale", "params": p, "status": "queued", "t_submit": time.time(), "label": "job.waiting", "pct": 0, "notes": []}
        JOBS.append(j)
        C.trim_jobs(JOBS, 60)
        LAST["activity"] = time.time()
        COND.notify_all()
    return {"id": j["id"]}


def cancel(job_id):
    need_int = False
    with COND:
        for j in JOBS:
            if job_id in ("all", j["id"]) or (job_id == "queued" and j["status"] == "queued"):
                if j["status"] == "queued":
                    j["status"], j["label"] = "cancelled", "job.cancelled"
                elif j["status"] == "running" and job_id != "queued":
                    j["cancel"] = True
                    need_int = True
        COND.notify_all()
    if need_int:
        threading.Thread(target=C.interrupt, daemon=True).start()


def move(job_id, to):
    """Reorder the queue: to = "up" / "down" (swap with the neighbouring queued job) or "top" (run next). The worker takes the first queued job in JOBS."""
    with COND:
        q = [k for k, j in enumerate(JOBS) if j["status"] == "queued"]
        pos = next((n for n, k in enumerate(q) if JOBS[k]["id"] == job_id), None)
        if pos is None:
            raise Msg("err.job_not_queued", "This job is no longer waiting")
        if to == "top":
            j = JOBS.pop(q[pos])
            JOBS.insert(q[0], j)
        else:
            other = pos - 1 if to == "up" else pos + 1
            if 0 <= other < len(q):
                a, b = q[pos], q[other]
                JOBS[a], JOBS[b] = JOBS[b], JOBS[a]
        COND.notify_all()


def _progress(j, labels, total, cur, ids):
    j["vram_peak"], j["ram_peak"] = round(cur["vram_peak"], 2), round(cur["ram_peak"], 1)
    node = C.WS["node"]
    done = len(C.WS["done"] | ({node} if node else set()))
    j["label"] = labels.get(node, "job.starting") if node else j.get("label", "job.starting")
    j["value"], j["max"] = C.WS["value"], C.WS["max"]
    j["pct"] = round(100.0 * min(done, total) / max(total, 1))
    j.pop("dl_gb", None)
    j.pop("dl_file", None)
    if j["kind"] == "upscale" and not C.WS["max"]:
        sdir = os.path.join(C.COMFY, "models", "SEEDVR2")
        try:
            dls = [f for f in os.listdir(sdir) if f.endswith(".download")]
            if dls:
                dp = os.path.join(sdir, dls[0])
                j["label"] = "job.downloading"
                j["dl_gb"] = round(os.path.getsize(dp) / (1024 ** 3), 2)
                j["dl_file"] = dls[0][:-9]
        except OSError:
            pass
    if "text" in ids:                                     # the Gemma text is readable as soon as that node has run
        out = C.WS["outputs"].get(ids["text"])
        if out and out.get("text"):
            j["final_prompt"] = out["text"][0]


class _Cancelled(Exception):
    pass


def _err(j, key, text, hint_key="", hint_params=None, detail="", **params):
    try:
        rendered = text.format(**params)
    except (KeyError, IndexError, ValueError):
        rendered = text
    j["error"], j["error_key"], j["error_params"] = rendered, key, params
    j["hint_key"], j["hint_params"], j["detail"] = hint_key or "", hint_params or {}, detail or ""


def _err_classified(j, err, source="create"):
    info = C.classify_error(err, context=source)
    j["error"], j["error_key"], j["error_params"] = info["text"], info["key"], info["params"]
    j["hint_key"], j["hint_params"], j["detail"] = info["hint_key"], info["hint_params"], info["detail"]
    C.record_error(source, info)


def run_job(j):
    p = j["params"]
    cur = {"active": True, "vram_peak": 0, "ram_peak": 0, "rss_peak": 0, "swap_peak": 0}
    j.update(status="running", t0=time.time(), label="job.starting_comfy", pct=0)
    graph = labels = ids = None
    status, hist = "error", None
    try:
        C.WATCH["guard"] = p["ram_guard"]
        C.WATCH["cur"] = cur
        C.ensure_server(p["port"], p["server_args"])
        if j.get("cancel"):                      # cancelled while ComfyUI was still starting
            raise _Cancelled()
        for _attempt in range(2):
            hist = None
            builder = {"preview": build_preview_graph, "upscale": build_upscale_graph, "pose": build_detect_graph}.get(j["kind"], build_graph)
            graph, labels, ids = builder(p)
            pid = C.api("/prompt", {"prompt": graph, "client_id": C.CLIENT_ID}, timeout=30)["prompt_id"]
            C.ws_reset(pid)
            j["label"] = "job.queued_comfy"
            while True:
                if j.get("cancel"):
                    C.interrupt()
                    try:
                        C.api("/queue", {"clear": True}, timeout=2)
                    except Exception:
                        pass
                    stopped = False
                    for _ in range(15):
                        if not C.server_alive():
                            stopped = True
                            break
                        try:
                            q = C.api("/queue", timeout=2)
                            if not q.get("queue_running"):
                                stopped = True
                                break
                        except Exception:
                            pass
                        time.sleep(0.4)
                    if not stopped and C.server_alive():
                        log("cancel: ComfyUI still running after 6 s - stopping ComfyUI")
                        C.stop_server()
                        C.free_port(p["port"])
                    status = "cancelled"
                    _err(j, "job.cancelled", "cancelled")
                    break
                if not C.server_alive():
                    tail = C.tail_server_log(15)
                    _err(j, "err.comfy_exited", "ComfyUI process exited", hint_key="err.hint_comfy_exited", detail=tail)
                    C.record_error("create", {"key": "err.comfy_exited", "text": "ComfyUI process exited", "hint_key": "err.hint_comfy_exited", "detail": tail, "category": "crash"})
                    break
                if time.time() - j["t0"] > p["timeout"]:
                    C.interrupt()
                    _err(j, "err.timeout", "Timeout > {s} s", hint_key="err.hint_timeout", s=p["timeout"])
                    break
                if cur.get("guard") and time.time() - cur.get("guard_t", time.time()) > 45 and C.server_alive():
                    log("!! interrupt had no effect after 45 s - killing ComfyUI")
                    C.kill_tree(C.SRV["proc"])
                _progress(j, labels, len(graph), cur, ids)
                try:
                    h = C.api("/history/" + pid, timeout=5)
                    if pid in h:
                        hist = h[pid]
                        break
                except Exception:
                    pass
                time.sleep(0.4)
            if hist is not None and hist["status"]["status_str"] != "success" and j["kind"] == "upscale" and p.get("seedvr2_attention", "sdpa") != "sdpa" and not j.get("cancel"):
                msgs = {m[0]: m[1] for m in hist["status"]["messages"] if isinstance(m[1], dict)}
                ee = msgs.get("execution_error") or {}
                emsg = ("%s %s" % (ee.get("exception_type", ""), ee.get("exception_message", ""))).lower()
                if any(k in emsg for k in ("sageattn", "flash_attn", "triton", "attention", "head_dim", "sm80", "sm89", "kernel")):
                    log("upscale attention backend '%s' failed (%s) - falling back to sdpa" % (p["seedvr2_attention"], emsg[:120]))
                    p["seedvr2_attention"] = "sdpa"
                    j.setdefault("notes", []).append("attention fallback -> sdpa")
                    continue
            break
    except _Cancelled:
        status = "cancelled"
        _err(j, "job.cancelled", "cancelled")
    except Msg as e:
        _err_classified(j, e, "create")
    except Exception as e:
        _err_classified(j, e, "create")
    finally:
        cur["active"] = False
        C.WATCH["cur"] = None
        C.WATCH["guard"] = 0.0
    j["t1"] = time.time()
    j.update(wall_s=round(j["t1"] - j["t0"], 1), vram_peak=round(cur["vram_peak"], 2), ram_peak=round(cur["ram_peak"], 1),
             rss_peak=round(cur["rss_peak"], 1), swap_peak=round(cur["swap_peak"], 1),
             util_avg=round(cur["util_sum"] / cur["util_n"]) if cur.get("util_n") else 0)
    if hist is not None:
        st = hist["status"]
        msgs = {m[0]: m[1] for m in st["messages"] if isinstance(m[1], dict)}
        if st["status_str"] == "success":
            status = "ok"
            try:
                if j["kind"] == "preview":
                    j["final_prompt"] = hist["outputs"].get(ids["text"], {}).get("text", [""])[0]
                elif j["kind"] == "pose":
                    j["pose"] = _detect_result(p, hist["outputs"][ids["pose"]]["text"][0])
                else:
                    o = hist["outputs"][ids["save"]]["images"][0]
                    rel = (o["subfolder"] + "/" + o["filename"]) if o.get("subfolder") else o["filename"]
                    j["file"] = rel
                    j["file_mb"] = round(os.path.getsize(os.path.join(C.OUT, rel)) / 2 ** 20, 1)
                    if "text" in ids:
                        j["final_prompt"] = hist["outputs"].get(ids["text"], {}).get("text", [""])[0]
                    if p["mode"] == "a2v" and p.get("length_mode") == "seconds" and p.get("audio_file") and p["frames"] / float(p["fps"]) > p["seconds"] + 0.001:
                        try:
                            j["trimmed_frames"] = _trim_a2v_output(
                                os.path.join(C.OUT, rel), p["audio_file"], p["audio_start"], p["seconds"], p["fps"], p.get("crf", 18)
                            )
                            j["trimmed_sec"] = round(float(p["seconds"]), 4)
                            j["file_mb"] = round(os.path.getsize(os.path.join(C.OUT, rel)) / 2 ** 20, 1)
                        except Exception as e:
                            j["trim_failed"] = True             # the library says why this loop is a few frames long
                            log("a2v exact loop trim failed, keeping untrimmed output: %s" % e)
                    if p["mode"] == "cont":
                        j["label"] = "job.joining"
                        j["part_file"] = rel
                        joined = os.path.splitext(rel)[0] + "_joined.mp4"
                        try:
                            j["total_frames"] = joiner.join(os.path.join(C.OUT, p["src_rel"]), os.path.join(C.OUT, rel), p["cont_overlap"], os.path.join(C.OUT, joined))
                            j["file"], j["file_mb"] = joined, round(os.path.getsize(os.path.join(C.OUT, joined)) / 2 ** 20, 1)
                        except Exception as e:
                            log("joining failed, keeping the new part only: %s" % e)
                            j["join_failed"] = True
            except Msg as e:
                status = "error"
                _err_classified(j, e, "create")
            except Exception as e:
                status = "error"
                _err(j, "err.output_missing", "Output not found: {m}", m=str(e))
        else:
            e = msgs.get("execution_error")
            if e:
                node_type = e.get("node_type") or ""
                raw_e = ("%s%s: %s" % (("[%s] " % node_type) if node_type else "", e.get("exception_type", ""), str(e.get("exception_message", "")))).strip()
                _err_classified(j, raw_e, "create")
            else:
                _err(j, "err.interrupted", "interrupted")
            status = "cancelled" if j.get("cancel") else "error"
    if cur.get("guard") and status != "ok":
        status = "error"
        _err(j, "err.ram_guard", "RAM guard (available < {g:.2f} GiB) - try a shorter duration, smaller size or 2-stage upscale",
             hint_key="err.hint_ram_oom", g=p["ram_guard"])
        C.record_error("create", {"key": "err.ram_guard", "params": {"g": p["ram_guard"]}, "text": j["error"], "hint_key": "err.hint_ram_oom", "category": "ram_guard"})
    j.update(status=status, label={"ok": "job.done", "cancelled": "job.cancelled"}.get(status, "job.failed"), pct=100 if status == "ok" else j.get("pct", 0))
    if status != "ok" and not j.get("error"):
        _err(j, "err.generic", "{m}", m="error")
    if status == "cancelled":
        C.free_comfy_vram(unload_models=True, free_memory=True)
    if status == "error" and (cur.get("guard") or "out of memory" in (j.get("error") or "").lower() or j.get("error_key") in ("err.vram_oom", "err.ram_oom")):
        # After a memory abort ComfyUI keeps its half-filled caches: the next job then spent 9 min in "Model Initializing" (swapping).
        # A fresh process is much faster, so the next job starts ComfyUI anew.
        log("memory error - restarting ComfyUI before the next job")
        C.stop_server()
    if status == "ok" and j["kind"] in ("video", "upscale"):
        tid = j["id"]
        thumb = make_thumb(j["file"], tid)
        inputs = {}
        pr = p.get("proc") or {}
        if pr.get("start"):
            inputs["start"] = {"orig": p["image_start"], "kept": drafts.keep_for_library(pr["start"], tid + "_start"), "fit": p["fit_start"]}
        if pr.get("end"):
            inputs["end"] = {"orig": p["image_end"], "kept": drafts.keep_for_library(pr["end"], tid + "_end"), "fit": p["fit_end"]}
        if (p.get("pose") or {}).get("on"):
            still = pr.get("pose_still")
            inputs["pose"] = {"source": p["pose"]["source"], "strength": p["pose"]["strength"],
                              "kept": drafts.keep_for_library(still, tid + "_pose") if still else ""}
        w, h, frames, fps = p["width"], p["height"], j.get("trimmed_frames") or p["frames"], p["fps"]
        out_sec = round(j["trimmed_sec"], 3) if j.get("trimmed_sec") else round(frames / max(fps, 1), 2)
        if p["mode"] == "a2v" and p.get("audio_file"):
            a_start = round(float(p.get("audio_start") or 0), 4)
            # exact to the sample-ish: the editor puts the picture where its sound is, and continuations start from here
            a_dur = round(j["trimmed_sec"], 4) if j.get("trimmed_sec") else round(frames / max(fps, 1), 4)
            au_in = {"file": p["audio_file"], "start": a_start, "end": round(a_start + a_dur, 4), "duration": a_dur, "strength": p["audio_strength"]}
            if (p.get("audio_bpm") or 0) > 0:
                au_in["bpm"] = round(float(p["audio_bpm"]), 2)
            inputs["audio"] = au_in
        if p.get("keyframes") and pr.get("kf"):
            inputs["kf"] = [{"orig": k["image"], "kept": drafts.keep_for_library(f, "%s_kf%d" % (tid, n))}
                            for n, (k, f) in enumerate(zip(p["keyframes"], pr["kf"]))]
        title = p["prompt"].strip().split("\n")[0][:70]
        if j["kind"] == "upscale":
            try:
                out_info = joiner.probe(os.path.join(C.OUT, j["file"]))
                w, h, frames, fps = out_info["w"], out_info["h"], out_info["frames"], round(out_info["fps"])
            except Exception:
                pass
            tag = "4K" if p["up_target_res"] >= 2160 else ("%dp" % p["up_target_res"])
            title = ("[%s] %s" % (tag, title))[:70]
        ff = ffprobe_info(os.path.join(C.OUT, j["file"]))
        entry = {"id": tid, "created": time.time(), "title": title, "thumb": thumb, "file": j["file"],
                 "file_mb": j["file_mb"], "params": p, "final_prompt": j.get("final_prompt", ""), "wall_s": j["wall_s"], "inputs": inputs,
                 "enh_seed": _enh_seed(p) if p["enhance"] else None,
                 "vram_peak": j["vram_peak"], "ram_peak": j["ram_peak"], "rss_peak": j["rss_peak"], "util_avg": j["util_avg"],
                 "w": w, "h": h, "sec": round(out_sec, 2), "frames": frames, "fps": fps,
                 "mode": p["mode"], "seed": p["seed"], "audio": p["audio"], "upscale": p["upscale"]}
        if j.get("trim_failed"):
            entry["trim_failed"] = True
        if ff:
            entry["ffprobe"] = ff
        if inputs.get("audio", {}).get("bpm"):
            entry["bpm"] = inputs["audio"]["bpm"]
        if j["kind"] == "upscale":
            entry["upscaled_from"] = p["source_video"]
            if j.get("notes"):
                entry["notes"] = list(j["notes"])
        if p["mode"] == "cont":
            total = j.get("total_frames") or p["new_frames"]
            entry.update(frames=total, sec=round(total / p["fps"], 2), cont={"source_id": p["source_video"], "source_file": p["src_rel"], "overlap": p["cont_overlap"],
                         "new_frames": p["new_frames"], "part_file": j.get("part_file"), "joined": not j.get("join_failed")})
        with LK:
            LIB["items"].append(entry)
            _lib_save()
    log("Job %s (%s): %s (%.1f s, VRAM %.1f, RAM %.1f) %s" % (j["id"], j["kind"], status, j["wall_s"], j["vram_peak"], j["ram_peak"], j.get("error") or ""))
    LAST["activity"] = time.time()


def worker():
    while True:
        with COND:
            job = next((j for j in JOBS if j["status"] == "queued"), None)
            while job is None:
                COND.wait(timeout=2.0)
                job = next((j for j in JOBS if j["status"] == "queued"), None)
        if not C.acquire("create"):
            time.sleep(2)
            continue
        try:
            run_job(job)
        except Exception as e:
            job.update(status="error", label="job.failed")
            _err(job, "err.generic", "{m}", m=str(e))
            log("job error: %s" % e)
        finally:
            if not any(j["status"] == "queued" for j in JOBS):
                C.release("create")


def idle_watch():
    """Optional: stop ComfyUI after N idle minutes to give the RAM back (setting 'idle_stop_min')."""
    while True:
        time.sleep(10)
        try:
            mins = max([j["params"]["idle_stop_min"] for j in JOBS[-3:]] or [0])
            if mins > 0 and C.server_alive() and C.BUSY["owner"] is None and time.time() - LAST["activity"] > mins * 60:
                log("idle > %d min - stopping ComfyUI" % mins)
                C.stop_server()
        except Exception:
            pass


def state():
    with LK:
        jobs = [_summary(j) for j in C.recent_jobs(JOBS, 30)]
        running = next((j for j in JOBS if j["status"] == "running"), None)
    return {"jobs": list(reversed(jobs)), "running": running["id"] if running else None, "queued": sum(1 for j in JOBS if j["status"] == "queued"),
            "lib_rev": LIB["rev"]}


_lib_load()
