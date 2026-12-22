"""Image Studio backend: generates images with FLUX.2 Klein 4B through the studio's own ComfyUI (API workflow,
one prompt per image, models unloaded after every job), with multi-reference [Index] prompting, unified categorized
Image Library storage, and standalone/inline Roop-equivalent Face Swap in a small separate process.
"""
import json
import os
import random
import re
import subprocess
import tempfile
import threading
import time
import uuid

import common as C
import config as CFG
import drafts
import img_library
import modelpaths
import platform_compat as PC
import pose
from common import LK, Msg, log
from PIL import Image, ImageOps

FACESWAP_SCRIPT = os.path.join(C.HERE, "faceswap_engine.py")
BACKEND = "comfyui"
IMG_TIMEOUT_S = 1800                  # one image; the first one of a cold ComfyUI loads ~16 GB of weights
REF_MAX_SIDE = 1536                   # same pre-scaling the diffusers path used: longest side first ...
REF_MAX_AREA = 1024 * 1024            # ... then at most 1 MP with both sides floored to /16 (Flux2 latent grid)

# Comfy-Org split files (huggingface.co/Comfy-Org/Flux-2-Klein-4B, split_files/...). The installer either downloads
# them or converts an existing diffusers snapshot of black-forest-labs/FLUX.2-klein-4B into exactly these names.
KLEIN_MODELS = {
    "klein-4b": {
        "label": "FLUX.2 Klein 4B",
        "files": {"diffusion_models": "flux-2-klein-4b.safetensors", "text_encoders": "qwen_3_4b.safetensors",
                  "vae": "flux2-vae.safetensors"},
        "min_ram_gb": 10.0, "min_vram_gb": 8.0,
    },
}
# FLUX.2 Klein 9B is open: ComfyUI can run it, but which Comfy files (text encoder name, quantisation) belong to it has
# not been verified, so it is listed as unavailable instead of guessing file names.
PENDING_MODELS = {"klein-9b": {"label": "FLUX.2 Klein 9B", "min_ram_gb": 22.0, "min_vram_gb": 12.0}}

IMG_DEF = {
    "prompt": "",
    "model": "klein-4b",
    "diffusion_model": "",
    "text_encoder": "",
    "vae": "",
    "width": 960,
    "height": 544,
    "count": 2,
    "steps": 4,
    "guidance": 3.5,                  # kept for old drafts; Klein 4B is step distilled, the graph runs cfg 1.0
    "seed": 42,
    "seed_random": True,
    "sigmas": "",
    "lora1": "",
    "lora1_strength": 1.0,
    "lora2": "",
    "lora2_strength": 1.0,
    "ref_ids": [],
    "pose": dict(pose.CTRL_DEF),
    "faceswap": {
        "enabled": False,
        "source_ids": [],
        "faces_index": [0],
        "face_order": "largest",
        "model_name": "inswapper_128.onnx",
        "face_restorer": "GFPGAN",
        "restore_visibility": 0.7,
        "codeformer_weight": 0.5,
        "upscaler": "None",
        "upscale_scale": 1.0,
        "upscale_visibility": 0.5,
        "blend_visibility": 1.0,
        "color_match": True,
        "keep_original": True,
        "swap_in_source": False,
        "swap_in_generated": True,
    },
}

IMG_JOBS = []
IMG_COND = threading.Condition()


class _Cancelled(Exception):
    pass


# ---------------------------------------------------------------- environment
def _faceswap_python():
    """Python for the Face Swap process: the studio venv (onnxruntime, scipy, torch for GFPGAN). STUDIO_FLUX_PYTHON in
    .env, which earlier versions used for the diffusers image worker, now only overrides the Face Swap interpreter."""
    for p in (os.environ.get("STUDIO_FLUX_PYTHON", ""), os.environ.get("VIDEO_STUDIO_FLUX_PYTHON", ""), C.PY):
        p = (p or "").strip().strip('"')
        if not p:
            continue
        if os.path.isdir(p):                    # a venv folder instead of the exe
            p = next((c for c in PC.python_candidates(p)[:2] if os.path.isfile(c)), "")
        if p and os.path.isfile(p):
            return p
    return ""


def _comfy_present():
    return os.path.isfile(os.path.join(C.COMFY, "main.py"))


def comfy_version():
    """ComfyUI version from comfyui_version.py (offline, no server needed); '' when unknown."""
    try:
        with open(os.path.join(C.COMFY, "comfyui_version.py"), encoding="utf-8", errors="ignore") as f:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', f.read())
            return m.group(1) if m else ""
    except OSError:
        return ""


def _studio_version():
    try:
        with open(os.path.join(C.HERE, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _search_paths():
    return CFG.get_model_search_paths()


def _find_model_name(category, filename):
    """The name exactly as ComfyUI lists it (subfolders with the OS separator, which its combo check compares
    literally), or '' when it is not installed."""
    want = filename.lower()
    for name in modelpaths.list_models(category, C.COMFY, _search_paths()):
        if os.path.basename(name).lower() == want:
            return name
    return ""


def _model_files(meta):
    """{category: comfy name or ''} for one Klein model."""
    return {cat: _find_model_name(cat, fn) for cat, fn in meta["files"].items()}


def _faceswap_status():
    import faceswap_engine
    return faceswap_engine.model_status()


def _scan_loras():
    """LoRAs as ComfyUI sees them: its loras folders plus MODEL_SEARCH_PATHS and extra_model_paths.yaml."""
    return modelpaths.list_models("loras", C.COMFY, _search_paths())


def _scan_category(category, tokens):
    """Compatible model files for FLUX.2 Klein in a ComfyUI category (filtered by basename keywords)."""
    out = []
    for name in modelpaths.list_models(category, C.COMFY, _search_paths()):
        base = os.path.basename(name).lower()
        if any(tok in base for tok in tokens):
            out.append(name)
    return out


def _scan_diffusion_models():
    return _scan_category("diffusion_models", ("klein", "flux"))


def _scan_text_encoders():
    return _scan_category("text_encoders", ("qwen",))


def _scan_vaes():
    return _scan_category("vae", ("flux", "klein"))


def _resolve_in_category(category, name):
    """The model name as ComfyUI lists it in a category; separators and case may differ from browser input."""
    if not name:
        return ""
    want = name.replace("\\", "/").lower()
    for item in modelpaths.list_models(category, C.COMFY, _search_paths()):
        if item.replace("\\", "/").lower() == want:
            return item
    return ""


def _resolve_model_files(meta, p=None):
    """{category: comfy name or ''} for one Klein model, applying optional user overrides when present on disk."""
    files = _model_files(meta)
    if not p:
        return files
    for cat, key in (("diffusion_models", "diffusion_model"), ("text_encoders", "text_encoder"), ("vae", "vae")):
        wanted = str(p.get(key) or "").strip()
        if wanted:
            found = _resolve_in_category(cat, wanted)
            if found:
                files[cat] = found
            else:
                log("image_gen: %s %s not found in ComfyUI - falling back to default" % (cat, wanted))
    return files


def _resolve_lora(name):
    """The LoRA name as ComfyUI lists it; separators may differ in what the browser sends back."""
    return _resolve_in_category("loras", name)


def options():
    res = C.current_resources()
    comfy_ok = _comfy_present()
    models = []
    for k, meta in KLEIN_MODELS.items():
        files = _model_files(meta)
        models.append({
            "key": k,
            "label": meta["label"],
            "cached": all(files.values()),
            "missing": [meta["files"][c] for c, v in files.items() if not v],
            "min_ram_gb": meta["min_ram_gb"],
            "min_vram_gb": meta["min_vram_gb"],
            "low_ram": res["ram_avail"] < meta["min_ram_gb"],
        })
    for k, meta in PENDING_MODELS.items():
        models.append({"key": k, "label": meta["label"], "cached": False, "pending": True, "missing": [],
                       "min_ram_gb": meta["min_ram_gb"], "min_vram_gb": meta["min_vram_gb"],
                       "low_ram": res["ram_avail"] < meta["min_ram_gb"]})
    return {
        "available": comfy_ok,
        "backend": BACKEND,
        "comfy_version": comfy_version() if comfy_ok else "",
        "models": models,
        "diffusion_models": _scan_diffusion_models(),
        "text_encoders": _scan_text_encoders(),
        "vaes": _scan_vaes(),
        "loras": _scan_loras(),
        "defaults": IMG_DEF,
        "faceswap": _faceswap_status(),
        "pose": pose.availability(),
    }


# ---------------------------------------------------------------- parameters
def _parse_faces_index(raw_val):
    if isinstance(raw_val, list):
        out = []
        for v in raw_val:
            try:
                iv = int(v)
                if iv == -1:
                    return [-1]
                if iv >= 0:
                    out.append(iv)
            except (TypeError, ValueError):
                pass
        return out or [0]
    s = str(raw_val or "0").strip().lower()
    if s in ("all", "*"):
        return [-1]
    out = []
    for part in s.split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            iv = int(part)
            if iv == -1:
                return [-1]
            if iv >= 0:
                out.append(iv)
    return out or [0]


def normalize(raw):
    p = dict(IMG_DEF)
    p.update({k: raw[k] for k in raw if k in IMG_DEF})
    p["prompt"] = str(p["prompt"] or "").strip()
    if not p["prompt"]:
        raise Msg("err.prompt_empty", "The prompt is empty")
    if p["model"] not in KLEIN_MODELS:
        p["model"] = "klein-4b"
    # Snap to multiples of 32 so generated images match LTX-2.3's native grid without cropping!
    p["width"] = max(256, min(2048, int(round(float(p["width"]) / 32.0)) * 32))
    p["height"] = max(256, min(2048, int(round(float(p["height"]) / 32.0)) * 32))
    p["count"] = max(1, min(16, int(float(p["count"]))))
    p["steps"] = max(1, min(12, int(float(p["steps"]))))
    p["guidance"] = max(0.0, min(15.0, float(p["guidance"])))
    p["seed"] = int(float(p["seed"]))
    if p["seed"] < 0:                                  # RandomNoise takes 0 ... 2^64-1; old drafts may hold negatives
        p["seed"] %= 2 ** 32
    p["seed"] = min(p["seed"], 2 ** 64 - 17)
    p["seed_random"] = bool(p["seed_random"])

    sig_raw = str(p.get("sigmas") or "").strip()
    sig_list = []
    for s in sig_raw.split(",") if sig_raw else []:
        s = s.strip()
        if not s:
            continue
        try:
            v = float(s)
            if 0.0 <= v <= 100.0:
                sig_list.append(v)
        except ValueError:
            pass
    p["sigmas"] = ", ".join(str(v) for v in sig_list)
    p["sigmas_list"] = sig_list

    p["lora1"] = str(p.get("lora1") or "").strip()
    p["lora1_strength"] = max(-2.0, min(2.0, float(p.get("lora1_strength", 1.0))))
    p["lora2"] = str(p.get("lora2") or "").strip()
    p["lora2_strength"] = max(-2.0, min(2.0, float(p.get("lora2_strength", 1.0))))
    p["diffusion_model"] = str(p.get("diffusion_model") or "").strip()
    p["text_encoder"] = str(p.get("text_encoder") or "").strip()
    p["vae"] = str(p.get("vae") or "").strip()

    raw_refs = raw.get("ref_ids") or []
    p["ref_ids"] = [str(x).strip() for x in raw_refs if str(x).strip()][:6]
    p["pose"] = pose.norm_control(raw.get("pose"), video=False)

    fs_raw = raw.get("faceswap") if isinstance(raw.get("faceswap"), dict) else {}
    fs_enabled = bool(fs_raw.get("enabled"))
    fs_sources = [str(x).strip() for x in (fs_raw.get("source_ids") or []) if str(x).strip()][:4]
    if fs_enabled and not fs_sources:
        raise Msg("err.faceswap_no_source", "Please select a source face image for Face Swap")
    p["faceswap"] = {
        "enabled": fs_enabled,
        "source_ids": fs_sources,
        "faces_index": _parse_faces_index(fs_raw.get("faces_index", [0])),
        "face_order": fs_raw.get("face_order") if fs_raw.get("face_order") in ("largest", "left_to_right") else "largest",
        "model_name": str(fs_raw.get("model_name") or "inswapper_128.onnx").strip(),
        "face_restorer": fs_raw.get("face_restorer") if fs_raw.get("face_restorer") in ("GFPGAN", "CodeFormer", "None") else "GFPGAN",
        "restore_visibility": max(0.0, min(1.0, float(fs_raw.get("restore_visibility", 0.7)))),
        "codeformer_weight": max(0.0, min(1.0, float(fs_raw.get("codeformer_weight", 0.5)))),
        "upscaler": str(fs_raw.get("upscaler") or "None").strip(),
        "upscale_scale": max(1.0, min(4.0, float(fs_raw.get("upscale_scale", 1.0)))),
        "upscale_visibility": max(0.0, min(1.0, float(fs_raw.get("upscale_visibility", 0.5)))),
        "blend_visibility": max(0.0, min(1.0, float(fs_raw.get("blend_visibility", 1.0)))),
        "color_match": bool(fs_raw.get("color_match", True)),
        "keep_original": bool(fs_raw.get("keep_original", True)),
        "swap_in_source": bool(fs_raw.get("swap_in_source", False)),
        "swap_in_generated": bool(fs_raw.get("swap_in_generated", True)),
    }
    return p


def normalize_ref_prompt(prompt, valid_indices):
    """Convert `[1]`, `[2]` (or `[image 1]`) references to natural `image 1`, `image 2` for FLUX.2 Klein."""
    if not valid_indices:
        return prompt

    def _repl(m):
        idx = int(m.group(1))
        return "image %d" % idx if idx in valid_indices else m.group(0)

    return re.sub(r"\[(?:image\s*)?(\d+)\]", _repl, prompt, flags=re.IGNORECASE)


# ---------------------------------------------------------------- jobs
def submit(raw):
    if not _comfy_present():
        raise Msg("err.flux_venv_missing", "ComfyUI for image generation not found (COMFYUI_DIR)",
                  hint_key="err.hint_flux_venv")
    p = normalize(raw)
    meta = KLEIN_MODELS[p["model"]]
    files = _resolve_model_files(meta, p)
    missing = [meta["files"][c] for c, v in files.items() if not v]
    if missing:
        raise Msg("err.flux_model_missing", "Model {model} is missing in ComfyUI: {files}",
                  hint_key="err.hint_flux_model", model=meta["label"], files=", ".join(missing))
    if C.BUSY["owner"] == "tester":
        raise Msg("err.tester_busy", "The Limit Tester is using the GPU right now - stop it first")
    j = {
        "id": uuid.uuid4().hex[:10],
        "params": p,
        "status": "queued",
        "label": "job.waiting",
        "pct": 0,
        "img_idx": 0,
        "count": p["count"],
        "step": 0,
        "steps": p["steps"],
        "items": [],
        "t_submit": time.time(),
        "t0": None,
        "t1": None,
        "wall_s": 0.0,
        "vram_peak": 0.0,
        "ram_peak": 0.0,
        "error": "",
        "error_key": "",
        "error_params": {},
        "hint_key": "",
        "detail": "",
        "cancel": False,
    }
    with IMG_COND:
        IMG_JOBS.append(j)
        C.trim_jobs(IMG_JOBS, 30)
        IMG_COND.notify_all()
    return {"id": j["id"]}


def cancel(job_id="all"):
    with IMG_COND:
        hit_running = False
        for j in IMG_JOBS:
            if job_id in ("all", j["id"]) or (job_id == "queued" and j["status"] == "queued"):
                if j["status"] == "queued":
                    j["status"], j["label"] = "cancelled", "job.cancelled"
                elif j["status"] == "running" and job_id != "queued":
                    j["cancel"] = True
                    hit_running = True
        IMG_COND.notify_all()
    if hit_running:
        C.interrupt()


def prepare_ref_image(src, dst, max_side=REF_MAX_SIDE, max_area=REF_MAX_AREA):
    """Scale a reference the way Flux2KleinPipeline did before encoding: longest side <= 1536, area <= 1 MP,
    both sides floored to a multiple of 16 (center crop). Saves a PNG and returns its size."""
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0).convert("RGB")
    w, h = im.size
    if max(w, h) > max_side:
        s = max_side / float(max(w, h))
        w, h = max(1, round(w * s)), max(1, round(h * s))
        im = im.resize((w, h), Image.LANCZOS)
    if w * h > max_area:
        s = (max_area / float(w * h)) ** 0.5
        w, h = max(16, int(w * s)), max(16, int(h * s))
        im = im.resize((w, h), Image.LANCZOS)
    cw, ch = max(16, w // 16 * 16), max(16, h // 16 * 16)
    if (cw, ch) != (w, h):
        left, top = (w - cw) // 2, (h - ch) // 2
        im = im.crop((left, top, left + cw, top + ch))
    im.save(dst, "PNG")
    return im.size


def build_graph(meta_files, prompt, seed, width, height, steps, refs=(), loras=(), sigmas=None, prefix="studio_img/klein"):
    """ComfyUI API graph for FLUX.2 Klein: prompt, reference latents (chained ReferenceLatent on both conditionings),
    LoRAs, seed, steps or manual sigmas. Klein 4B is step distilled (no guidance embedder), so CFGGuider runs cfg 1.0."""
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": meta_files["diffusion_models"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": meta_files["text_encoders"], "type": "flux2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": meta_files["vae"]}},
    }
    model = ["1", 0]
    for i, (name, strength) in enumerate(loras):
        nid = str(20 + i)
        g[nid] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": model, "lora_name": name, "strength_model": float(strength)}}
        model = [nid, 0]
    g["4"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}}
    g["5"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}}
    pos, neg = ["4", 0], ["5", 0]
    for i, img in enumerate(refs):
        li, ei, rp, rn = (str(40 + 4 * i + k) for k in range(4))
        g[li] = {"class_type": "LoadImage", "inputs": {"image": img}}
        g[ei] = {"class_type": "VAEEncode", "inputs": {"pixels": [li, 0], "vae": ["3", 0]}}
        g[rp] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": pos, "latent": [ei, 0]}}
        g[rn] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": neg, "latent": [ei, 0]}}
        pos, neg = [rp, 0], [rn, 0]
    g["6"] = {"class_type": "CFGGuider", "inputs": {"model": model, "positive": pos, "negative": neg, "cfg": 1.0}}
    g["7"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}}
    if sigmas:
        g["8"] = {"class_type": "ManualSigmas", "inputs": {"sigmas": ", ".join(str(s) for s in sigmas)}}
    else:
        g["8"] = {"class_type": "Flux2Scheduler", "inputs": {"steps": int(steps), "width": int(width), "height": int(height)}}
    g["9"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}}
    g["10"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}}
    g["11"] = {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["10", 0], "guider": ["6", 0], "sampler": ["9", 0], "sigmas": ["8", 0], "latent_image": ["7", 0]}}
    g["12"] = {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}}
    g["13"] = {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": prefix}}
    return g, {"sampler": "11", "save": "13"}


def _stop_comfy_run():
    """Same cancel path as the Create tab: interrupt, clear the queue, and stop ComfyUI if it does not react."""
    C.interrupt()
    try:
        C.api("/queue", {"clear": True}, timeout=2)
    except Exception:
        pass
    for _ in range(15):
        if not C.server_alive():
            return
        try:
            if not C.api("/queue", timeout=2).get("queue_running"):
                return
        except Exception:
            pass
        time.sleep(0.4)
    if C.server_alive():
        log("image_gen cancel: ComfyUI still running after 6 s - stopping ComfyUI")
        C.stop_server()


def _wait_image(j, pid, ids, img_idx, gen_span):
    """Poll /history until this prompt is done; returns its history entry. Raises _Cancelled or Msg."""
    t0 = time.time()
    p = j["params"]
    while True:
        if j.get("cancel"):
            _stop_comfy_run()
            raise _Cancelled()
        if not C.server_alive():
            raise Msg("err.comfy_exited", "ComfyUI process exited", hint_key="err.hint_comfy_exited", detail=C.tail_server_log(15))
        if time.time() - t0 > IMG_TIMEOUT_S:
            C.interrupt()
            raise Msg("err.timeout", "Timeout > {s} s", hint_key="err.hint_timeout", s=IMG_TIMEOUT_S)
        cur = C.WATCH.get("cur") or {}
        j["vram_peak"], j["ram_peak"] = round(cur.get("vram_peak", 0.0), 2), round(cur.get("ram_peak", 0.0), 1)
        node = C.WS.get("node")
        if node == ids["sampler"] and C.WS.get("max"):
            j["label"] = "img.phase_generating"
            j["step"] = int(C.WS.get("value") or 0)
            frac = (img_idx + j["step"] / float(max(1, C.WS["max"]))) / float(p["count"])
            j["pct"] = round(10 + frac * gen_span, 1)
        elif node and j["label"] not in ("img.phase_generating",):
            j["label"] = "img.phase_loading"
        try:
            h = C.api("/history/" + pid, timeout=5)
            if pid in h:
                return h[pid]
        except Exception:
            pass
        time.sleep(0.4)


def _history_error(hist):
    msgs = {m[0]: m[1] for m in (hist.get("status") or {}).get("messages", []) if isinstance(m, (list, tuple)) and len(m) > 1 and isinstance(m[1], dict)}
    e = msgs.get("execution_error")
    if e:
        node_type = e.get("node_type") or ""
        return ("%s%s: %s" % (("[%s] " % node_type) if node_type else "", e.get("exception_type", ""), str(e.get("exception_message", "")))).strip()
    return "interrupted"


def _run_faceswap_batch(fs_cfg, targets, device="auto"):
    """Swap faces on [(target_path, out_path)] in one Face Swap process (models load once). Returns per target info."""
    if not targets:
        return []
    payload = {
        "op": "swap_batch",
        "targets": [{"target_path": t, "out_path": o} for t, o in targets],
        "source_paths": fs_cfg.get("source_paths") or [],
        "faces_index": fs_cfg.get("faces_index") or [0],
        "face_order": str(fs_cfg.get("face_order", "largest")),
        "model_name": fs_cfg.get("model_name"),
        "face_restorer": str(fs_cfg.get("face_restorer", "GFPGAN")),
        "restore_visibility": float(fs_cfg.get("restore_visibility", 0.7)),
        "codeformer_weight": float(fs_cfg.get("codeformer_weight", 0.5)),
        "upscaler": str(fs_cfg.get("upscaler", "None")),
        "upscale_scale": float(fs_cfg.get("upscale_scale", 1.0)),
        "upscale_visibility": float(fs_cfg.get("upscale_visibility", 0.5)),
        "blend_visibility": float(fs_cfg.get("blend_visibility", 1.0)),
        "color_match": bool(fs_cfg.get("color_match", True)),
        "device": device,
    }
    data = _run_faceswap_cli(payload, timeout=120 + 60 * len(targets))
    return data.get("results") or []


def _keep_generated(j, generated):
    """Images finished before a cancel or an error, still waiting for the face swap, go to the library as they are."""
    for src, item_meta in generated:
        if os.path.isfile(src):
            try:
                j["items"].append(img_library.add_from_file(src, category="generated", source="generated", meta=item_meta, move=True))
            except Exception as e:
                log("image_gen: could not keep %s: %s" % (src, e))


def _run_job(j):
    p = j["params"]
    meta = KLEIN_MODELS[p["model"]]
    cur = {"active": True, "vram_peak": 0.0, "ram_peak": 0.0, "rss_peak": 0.0, "swap_peak": 0.0}
    j.update(status="running", t0=time.time(), label="img.phase_orch", pct=2)
    status = "error"
    tmp_dir = tempfile.mkdtemp(prefix="vs_img_%s_" % j["id"])
    staged = []                           # our files in ComfyUI's input folder, removed afterwards
    fs_cfg = dict(p["faceswap"])
    swap_in_source = fs_cfg.get("enabled") and fs_cfg.get("swap_in_source")
    swap_in_generated = fs_cfg.get("enabled") and fs_cfg.get("swap_in_generated", True)
    keep_original = bool(fs_cfg.get("keep_original", True))
    gen_span = 75.0 if swap_in_generated else 85.0
    used_comfy = False
    generated = []                        # finished images waiting for the face swap
    try:
        C.WATCH["cur"] = cur
        files = _resolve_model_files(meta, p)
        missing = [meta["files"][c] for c, v in files.items() if not v]
        if missing:
            raise Msg("err.flux_model_missing", "Model {model} is missing in ComfyUI: {files}",
                      hint_key="err.hint_flux_model", model=meta["label"], files=", ".join(missing))

        fs_source_paths = []
        if fs_cfg.get("enabled"):
            for sid in fs_cfg.get("source_ids") or []:
                sit = img_library.get_item(sid)
                if sit:
                    try:
                        fs_source_paths.append(img_library.safe_file_path(sit["file"]))
                    except Msg:
                        pass
        fs_cfg["source_paths"] = fs_source_paths

        refs, ref_meta = [], []
        for idx, rid in enumerate(p.get("ref_ids") or [], start=1):
            it = img_library.get_item(rid)
            if not it:
                continue
            try:
                refs.append({"index": idx, "path": img_library.safe_file_path(it["file"])})
                ref_meta.append({"index": idx, "id": rid, "file": it["file"], "name": it.get("name", "")})
            except Msg:
                pass

        if swap_in_source and refs and fs_source_paths:
            j["label"] = "img.phase_faceswap"
            outs = [os.path.join(tmp_dir, "ref_fs_%d.png" % r["index"]) for r in refs]
            try:
                res = _run_faceswap_batch(fs_cfg, [(r["path"], o) for r, o in zip(refs, outs)], device="cpu")
            except Exception as e:                       # the references stay unswapped, the job goes on
                log("image_gen: face swap on references failed: %s" % e)
                res = []
            for r, o, info in zip(refs, outs, res + [None] * (len(refs) - len(res))):
                if info and info.get("ok") and os.path.isfile(o):
                    r["path"] = o

        gen_prompt, pose_meta = p["prompt"], None
        pc = p.get("pose") or {}
        pose_entry = None
        if pc.get("on"):
            if pc["source"] == "editor":
                doc = pc["doc"]
                im = pose.render(pose.people_at(doc, 0.0), doc["w"], doc["h"], p["width"], p["height"], pc["hands"], pc["face"], pc["head"])
                pose_meta = {"w": doc["w"], "h": doc["h"], "people": pose.people_at(doc, 0.0)}
            else:
                im = pose.fit_picture(drafts.img_path(pc["image"]), p["width"], p["height"])
                pose_meta = {"image": pc["image"]}
            index = max([r["index"] for r in refs] or [0]) + 1
            pose_path = os.path.join(tmp_dir, "pose_ref.png")
            im.save(pose_path, "PNG")
            pose_entry = {"index": index, "path": pose_path}         # skeleton picture, never face swapped
            gen_prompt = pose.reference_prompt(p["prompt"], index, bool(refs))

        # stage every reference in ComfyUI's input folder, pre-scaled like the diffusers pipeline did
        os.makedirs(C.INP, exist_ok=True)
        ref_names, valid = [], set()
        for n, r in enumerate(refs + ([pose_entry] if pose_entry else [])):
            name = "studio_img_%s_%d.png" % (j["id"], n)
            dst = os.path.join(C.INP, name)
            prepare_ref_image(r["path"], dst)
            staged.append(dst)
            ref_names.append(name)
            valid.add(int(r["index"]))
        prompt = normalize_ref_prompt(gen_prompt, valid)

        loras = []
        for l_key, s_key in (("lora1", "lora1_strength"), ("lora2", "lora2_strength")):
            if p.get(l_key):
                name = _resolve_lora(p[l_key])
                if name:
                    loras.append((name, p[s_key]))
                else:
                    log("image_gen: LoRA %s not found in ComfyUI's loras folders - skipped" % p[l_key])
        if j.get("cancel"):
            raise _Cancelled()

        j["label"] = "img.phase_loading"
        log("image_gen: starting %s batch in ComfyUI (%dx %dx%d, refs=%d, loras=%d, faceswap=%s)" % (
            p["model"], p["count"], p["width"], p["height"], len(refs), len(loras), fs_cfg.get("enabled")))
        if C.server_alive():
            C.free_comfy_vram(unload_models=True, free_memory=True)     # drop LTX before Klein comes in
        C.ensure_server(C.SRV["port"], C.SRV["args"])                    # current port/args: never restart a running server
        used_comfy = True
        version = comfy_version()
        base_meta = {"prompt": p["prompt"], "model": p["model"], "steps": p["steps"], "guidance": p["guidance"],
                     "batch_id": j["id"], "backend": BACKEND, "backend_version": version, "studio_version": _studio_version()}
        if p.get("diffusion_model") and files.get("diffusion_models"):
            base_meta["diffusion_model"] = files["diffusion_models"]
        if p.get("text_encoder") and files.get("text_encoders"):
            base_meta["text_encoder"] = files["text_encoders"]
        if p.get("vae") and files.get("vae"):
            base_meta["vae"] = files["vae"]
        if p.get("sigmas_list"):
            base_meta["sigmas"] = p["sigmas"]
        if loras:
            base_meta["loras"] = [{"name": n, "strength": s} for n, s in loras]
        if ref_meta:
            base_meta["refs"] = ref_meta
        if pose_meta:
            base_meta["pose"] = pose_meta

        for i in range(p["count"]):
            if j.get("cancel"):
                raise _Cancelled()
            seed = random.randint(0, 2 ** 32 - 1) if p["seed_random"] else p["seed"] + i
            t_img = time.time()
            j.update(img_idx=i + 1, step=0, pct=round(10 + (i / float(p["count"])) * gen_span, 1))
            graph, ids = build_graph(files, prompt, seed, p["width"], p["height"], p["steps"], ref_names, loras,
                                     p.get("sigmas_list") or None, prefix="studio_img/%s_%d" % (j["id"], i))
            pid = C.api("/prompt", {"prompt": graph, "client_id": C.CLIENT_ID}, timeout=30)["prompt_id"]
            C.ws_reset(pid)
            hist = _wait_image(j, pid, ids, i, gen_span)
            if (hist.get("status") or {}).get("status_str") != "success":
                if j.get("cancel"):
                    raise _Cancelled()
                raise RuntimeError(_history_error(hist))
            try:
                o = hist["outputs"][ids["save"]]["images"][0]
            except (KeyError, IndexError, TypeError):
                raise Msg("err.output_missing", "Output not found: {m}", m="SaveImage")
            out_path = os.path.join(C.OUT, o.get("subfolder") or "", o["filename"])
            item_meta = dict(base_meta, seed=seed, wall_s=round(time.time() - t_img, 1))
            if swap_in_generated:
                generated.append((out_path, item_meta))
            else:
                j["items"].append(img_library.add_from_file(out_path, category="generated", source="generated", meta=item_meta, move=True))

        j["label"] = "img.phase_unloading"
        C.free_comfy_vram(unload_models=True, free_memory=True)
        used_comfy = False
        if j.get("cancel"):
            raise _Cancelled()

        if generated:
            j.update(label="img.phase_faceswap", pct=88)
            outs = [os.path.join(tmp_dir, "gen_fs_%d.png" % n) for n in range(len(generated))]
            try:
                res = _run_faceswap_batch(fs_cfg, [(g[0], o) for g, o in zip(generated, outs)], device="auto")
            except Exception as e:                       # keep every generated image when the swap process fails
                log("image_gen: face swap on generated images failed: %s" % e)
                info = C.classify_error(e, context="image_gen")
                j["detail"] = info["text"]
                res = []
            for n, ((src, item_meta), o) in enumerate(zip(generated, outs)):
                info = res[n] if n < len(res) else None
                if keep_original or not (info and info.get("ok")):
                    j["items"].append(img_library.add_from_file(src, category="generated", source="generated", meta=item_meta, move=True))
                if info and info.get("ok") and os.path.isfile(o):
                    sw_meta = dict(item_meta, faceswap={
                        "source_ids": fs_cfg.get("source_ids", []),
                        "faces_index": fs_cfg.get("faces_index", [0]),
                        "restore_visibility": fs_cfg.get("restore_visibility", 0.7),
                        "info": {k: v for k, v in info.items() if k not in ("ok", "out_path", "target_path")},
                    })
                    j["items"].append(img_library.add_from_file(o, category="generated", source="faceswap", meta=sw_meta, move=True))
                elif info and not info.get("ok"):
                    log("image_gen: face swap failed on image %d: %s" % (n + 1, info.get("error")))
                if os.path.isfile(src):
                    try:
                        os.remove(src)
                    except OSError:
                        pass
            generated = []
        status = "cancelled" if j.get("cancel") else "ok"   # a cancel during the swap cannot stop it, but is reported
    except _Cancelled:
        status = "cancelled"
        _keep_generated(j, generated)
    except Exception as e:
        status = "error"
        info = C.classify_error(e, context="image_gen")
        j.update(error=info["text"], error_key=info["key"], error_params=info["params"], hint_key=info["hint_key"], detail=info["detail"])
        C.record_error("image_gen", info)
        _keep_generated(j, generated)
    finally:
        if used_comfy:
            C.free_comfy_vram(unload_models=True, free_memory=True)
        cur["active"] = False
        C.WATCH["cur"] = None
        for f in staged:
            try:
                os.remove(f)
            except OSError:
                pass
        try:
            for fn in os.listdir(tmp_dir):
                os.remove(os.path.join(tmp_dir, fn))
            os.rmdir(tmp_dir)
        except OSError:
            pass
        j["t1"] = time.time()
        j["wall_s"] = round(j["t1"] - (j["t0"] or j["t1"]), 1)
        j["vram_peak"] = round(cur["vram_peak"], 2)
        j["ram_peak"] = round(cur["ram_peak"], 1)
        j["status"] = status
        j["label"] = {"ok": "job.done", "cancelled": "job.cancelled"}.get(status, "job.failed")
        if status == "ok":
            j["pct"] = 100
        after = C.current_resources()
        log("image_gen: batch %s %s (%.1f s, %d imgs, VRAM peak %.1f -> now %.1f GiB, RAM avail %.1f GiB)"
            % (j["id"], status, j["wall_s"], len(j["items"]), j["vram_peak"], after["vram_used"], after["ram_avail"]))


def worker():
    while True:
        with IMG_COND:
            job = next((j for j in IMG_JOBS if j["status"] == "queued"), None)
            while job is None:
                IMG_COND.wait(timeout=2.0)
                job = next((j for j in IMG_JOBS if j["status"] == "queued"), None)
        if not C.acquire("image"):
            time.sleep(1.5)
            continue
        try:
            _run_job(job)
        finally:
            C.release("image")


# ---------------------------------------------------------------- Face Swap (separate small process)
def _run_faceswap_cli(payload: dict, timeout: int = 120) -> dict:
    py = _faceswap_python()
    if not py:
        raise Msg("err.faceswap_python_missing", "Python environment for Face Swap not found")
    res = subprocess.run(
        [py, FACESWAP_SCRIPT],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=C.NOWIN,
    )
    out = (res.stdout or "").strip().splitlines()
    if out:
        try:
            data = json.loads(out[-1])
            if data.get("ok"):
                return data
            if data.get("error"):
                raise Msg("err.faceswap_failed_reason", "Face Swap failed: {reason}", reason=str(data["error"]))
            raise Msg("err.faceswap_failed", "Face Swap failed")
        except json.JSONDecodeError:
            pass
    err_tail = (res.stderr or "")[-400:]
    raise Msg("err.faceswap_failed", "Face Swap failed", detail=err_tail)


def faceswap_detect(item_id: str, face_order: str = "largest") -> dict:
    fpath = img_library.item_file_path(item_id)
    return _run_faceswap_cli({"op": "detect", "image_path": fpath, "face_order": face_order})


def faceswap_run(
    target_id: str,
    source_ids: list[str],
    faces_index=None,
    face_order: str = "largest",
    model_name: str | None = None,
    face_restorer: str = "GFPGAN",
    restore_visibility: float = 0.7,
    codeformer_weight: float = 0.5,
    upscaler: str = "None",
    upscale_scale: float = 1.0,
    upscale_visibility: float = 0.5,
    blend_visibility: float = 1.0,
    color_match: bool = True,
) -> dict:
    tgt = img_library.get_item(target_id)
    if not tgt:
        raise Msg("err.not_found", "Target image not found")
    tgt_path = img_library.safe_file_path(tgt["file"])
    src_paths = []
    clean_sids = []
    for sid in (source_ids or [])[:4]:
        sit = img_library.get_item(str(sid))
        if sit:
            src_paths.append(img_library.safe_file_path(sit["file"]))
            clean_sids.append(sit["id"])
    if not src_paths:
        raise Msg("err.faceswap_no_source", "Please select a source face image for Face Swap")

    tmp_fd, tmp_out = tempfile.mkstemp(prefix="vs_fs_", suffix=".png")
    os.close(tmp_fd)
    try:
        info = _run_faceswap_cli({
            "op": "swap",
            "target_path": tgt_path,
            "source_paths": src_paths,
            "out_path": tmp_out,
            "faces_index": _parse_faces_index(faces_index),
            "face_order": face_order if face_order in ("largest", "left_to_right") else "largest",
            "model_name": model_name,
            "face_restorer": face_restorer if face_restorer in ("GFPGAN", "CodeFormer", "None") else "GFPGAN",
            "restore_visibility": max(0.0, min(1.0, float(restore_visibility))),
            "codeformer_weight": max(0.0, min(1.0, float(codeformer_weight))),
            "upscaler": str(upscaler or "None"),
            "upscale_scale": max(1.0, min(4.0, float(upscale_scale))),
            "upscale_visibility": max(0.0, min(1.0, float(upscale_visibility))),
            "blend_visibility": max(0.0, min(1.0, float(blend_visibility))),
            "color_match": bool(color_match),
            "device": "cpu",
        })
        if info.get("swapped", 0) == 0:
            raise Msg("err.faceswap_no_target_face", "No matching face detected in target image")
        entry = img_library.add_from_file(
            tmp_out,
            category=tgt.get("category") or "generated",
            name="%s (Face Swap)" % (tgt.get("name") or "Image"),
            source="faceswap",
            tags=tgt.get("tags") or [],
            meta={
                **(tgt.get("meta") or {}),
                "faceswap": {
                    "target_id": target_id,
                    "source_ids": clean_sids,
                    "faces_index": _parse_faces_index(faces_index),
                    "restore_visibility": float(restore_visibility),
                },
            },
            move=True,
        )
        return {"item": entry, "info": info}
    finally:
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass


def state():
    with LK:
        jobs = []
        cur = C.WATCH.get("cur")
        for j in C.recent_jobs(IMG_JOBS, 15):
            p = j["params"]
            vp = round(cur["vram_peak"], 2) if j["status"] == "running" and cur and cur.get("active") else j["vram_peak"]
            rp = round(cur["ram_peak"], 1) if j["status"] == "running" and cur and cur.get("active") else j["ram_peak"]
            jobs.append({
                "id": j["id"], "status": j["status"], "label": j["label"], "pct": j["pct"],
                "img_idx": j["img_idx"], "count": j["count"], "step": j["step"], "steps": j["steps"],
                "w": p["width"], "h": p["height"], "model": p["model"], "prompt": p["prompt"][:120],
                "items": j["items"], "wall_s": j["wall_s"], "vram_peak": vp, "ram_peak": rp,
                "t0": j["t0"], "t1": j["t1"], "error": j["error"], "error_key": j["error_key"],
                "error_params": j["error_params"], "hint_key": j["hint_key"], "detail": j["detail"],
            })
        running = next((j["id"] for j in IMG_JOBS if j["status"] == "running"), None)
        queued = sum(1 for j in IMG_JOBS if j["status"] == "queued")
    return {"jobs": list(reversed(jobs)), "running": running, "queued": queued, "lib_rev": img_library.STATE["rev"]}
