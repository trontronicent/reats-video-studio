"""Standalone subprocess worker for FLUX.2-klein image generation + optional inline Face Swap.

Executed with Reat's Music Studio venv (F:\\acestep\\ACE-Step-1.5\\.venv\\Scripts\\python.exe)
which already has diffusers (Flux2KleinPipeline), torch, onnxruntime, scipy, and PIL.

Because this runs in a dedicated child process and explicitly unloads all sub-models before exiting,
100% of VRAM and system RAM is guaranteed to be released immediately after each batch.
"""
from __future__ import annotations

import gc
import json
import os
import re
import sys
import time
from pathlib import Path

EVENT_PREFIX = "__IMG_EVENT__:"

MODELS = {
    "klein-4b": "black-forest-labs/FLUX.2-klein-4B",
    "klein-9b": "black-forest-labs/FLUX.2-klein-9B",
}


def emit(evt: dict) -> None:
    print(EVENT_PREFIX + json.dumps(evt, ensure_ascii=False), flush=True)


def _is_cached_locally(repo_id: str) -> bool:
    try:
        from huggingface_hub import scan_cache_dir
        return any(r.repo_id == repo_id for r in scan_cache_dir().repos)
    except Exception:
        cache_dir = Path.home() / ".cache" / "huggingface" / "hub" / ("models--" + repo_id.replace("/", "--"))
        return (cache_dir / "snapshots").is_dir()


def _load_hf_token():
    token = os.environ.get("HF_TOKEN")
    if not token:
        try:
            from huggingface_hub import HfFolder
            token = HfFolder.get_token()
        except Exception:
            pass
    return token


def normalize_ref_prompt(prompt: str, valid_indices: set[int]) -> str:
    """Convert `[1]`, `[2]` (or `[image 1]`) references to natural `image 1`, `image 2` for FLUX.2 Klein."""
    if not valid_indices:
        return prompt

    def _repl(m: re.Match) -> str:
        idx = int(m.group(1))
        if idx in valid_indices:
            return f"image {idx}"
        return m.group(0)

    out = re.sub(r"\[(?:image\s*)?(\d+)\]", _repl, prompt, flags=re.IGNORECASE)
    return out


def _prepare_ref_image(path: str, max_side: int = 1536):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    w, h = im.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    return im


def run_batch(req: dict) -> list[dict]:
    import torch
    from PIL import Image

    model_key = req.get("model_key", "klein-4b")
    if model_key not in MODELS:
        raise ValueError(f"Unknown model key: {model_key!r}")
    model_id = MODELS[model_key]
    raw_prompt = str(req["prompt"])
    count = max(1, min(16, int(req.get("count", 1))))
    width = max(256, int(req.get("width", 960)))
    height = max(256, int(req.get("height", 544)))
    steps = max(1, min(20, int(req.get("steps", 4))))
    guidance = float(req.get("guidance", 3.5))
    seed = int(req.get("seed", 42))
    seed_random = bool(req.get("seed_random", True))
    out_dir = Path(req["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    job_id = str(req["job_id"])

    raw_refs = req.get("ref_images") or []
    ref_imgs = []
    valid_indices = set()
    for entry in raw_refs:
        if isinstance(entry, str):
            rp = entry
            idx = len(ref_imgs) + 1
        elif isinstance(entry, dict):
            rp = str(entry.get("path") or "")
            idx = int(entry.get("index") or (len(ref_imgs) + 1))
        else:
            continue
        if rp and os.path.isfile(rp):
            ref_imgs.append(_prepare_ref_image(rp))
            valid_indices.add(idx)

    prompt = normalize_ref_prompt(raw_prompt, valid_indices)
    faceswap_cfg = req.get("faceswap") or {}
    fs_enabled = bool(faceswap_cfg.get("enabled")) and bool(faceswap_cfg.get("source_paths"))
    swap_in_source = fs_enabled and bool(faceswap_cfg.get("swap_in_source", False))
    swap_in_generated = fs_enabled and bool(faceswap_cfg.get("swap_in_generated", True))
    keep_original = bool(faceswap_cfg.get("keep_original", True))

    if swap_in_source and ref_imgs:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from faceswap_engine import FaceSwapEngine
        _src_eng = FaceSwapEngine()
        _src_imgs = [Image.open(p) for p in faceswap_cfg["source_paths"] if os.path.isfile(p)]
        if _src_imgs:
            try:
                ref_imgs = [
                    _src_eng.swap_faces(
                        _src_imgs, rim,
                        faces_index=faceswap_cfg.get("faces_index") or [0],
                        face_order=str(faceswap_cfg.get("face_order", "largest")),
                        model_name=faceswap_cfg.get("model_name"),
                        face_restorer=str(faceswap_cfg.get("face_restorer", "GFPGAN")),
                        restore_visibility=float(faceswap_cfg.get("restore_visibility", 0.7)),
                        codeformer_weight=float(faceswap_cfg.get("codeformer_weight", 0.5)),
                        blend_visibility=float(faceswap_cfg.get("blend_visibility", 1.0)),
                        color_match=bool(faceswap_cfg.get("color_match", True)),
                        device="cpu",
                    )[0]
                    for rim in ref_imgs
                ]
            finally:
                _src_eng.unload_gfpgan()

    pose_ref = req.get("pose_ref") or {}
    if pose_ref.get("path") and os.path.isfile(pose_ref["path"]):      # skeleton picture, never face swapped
        ref_imgs.append(_prepare_ref_image(pose_ref["path"]))
        valid_indices.add(int(pose_ref.get("index") or len(ref_imgs)))
        prompt = normalize_ref_prompt(raw_prompt, valid_indices)

    pipe = None
    results = []
    fs_queue = []
    try:
        emit({"type": "progress", "phase": "loading", "label_key": "img.phase_loading", "pct": 5})
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        from diffusers import Flux2KleinPipeline

        is_cached = _is_cached_locally(model_id)
        token = _load_hf_token()
        pipe = Flux2KleinPipeline.from_pretrained(
            model_id,
            torch_dtype=torch.bfloat16,
            token=token,
            low_cpu_mem_usage=True,
            local_files_only=is_cached,
        )
        pipe.enable_model_cpu_offload()
        pipe.enable_attention_slicing()
        if hasattr(pipe, "safety_checker") and pipe.safety_checker is not None:
            pipe.safety_checker = None

        loras = req.get("loras") or []
        if loras:
            adapter_names = []
            adapter_weights = []
            for idx_l, linfo in enumerate(loras):
                lpath = linfo.get("path") or ""
                if lpath and os.path.isfile(lpath):
                    aname = f"lora_{idx_l}"
                    pipe.load_lora_weights(lpath, adapter_name=aname)
                    adapter_names.append(aname)
                    adapter_weights.append(float(linfo.get("strength", 1.0)))
            if adapter_names:
                pipe.set_adapters(adapter_names, adapter_weights=adapter_weights)

        sigmas = req.get("sigmas") or None
        max_seq_len = int(req.get("max_sequence_length", 512))
        te_layers = tuple(int(x) for x in (req.get("text_encoder_out_layers") or [9, 18, 27]))

        gen_device = "cuda" if torch.cuda.is_available() else "cpu"
        gen_pct_span = 75.0 if fs_enabled else 85.0

        for i in range(count):
            actual_seed = int(torch.randint(0, 2**32, (1,)).item()) if seed_random else (seed + i)
            t_img = time.time()

            def _make_cb(img_idx: int):
                def _cb(_pipe, step, _timestep, kwargs):
                    frac = (img_idx * steps + step + 1) / float(count * steps)
                    pct = round(10 + frac * gen_pct_span, 1)
                    emit({
                        "type": "progress",
                        "phase": "generating",
                        "label_key": "img.phase_generating",
                        "img_idx": img_idx + 1,
                        "count": count,
                        "step": step + 1,
                        "steps": steps,
                        "pct": pct,
                    })
                    return kwargs
                return _cb

            emit({
                "type": "progress",
                "phase": "generating",
                "label_key": "img.phase_generating",
                "img_idx": i + 1,
                "count": count,
                "step": 0,
                "steps": steps,
                "pct": round(10 + (i / float(count)) * gen_pct_span, 1),
            })

            with torch.inference_mode():
                call_kw = dict(
                    prompt=prompt,
                    image=ref_imgs if ref_imgs else None,
                    height=height,
                    width=width,
                    num_inference_steps=steps,
                    guidance_scale=guidance,
                    max_sequence_length=max_seq_len,
                    text_encoder_out_layers=te_layers,
                    generator=torch.Generator(gen_device).manual_seed(actual_seed),
                    callback_on_step_end=_make_cb(i),
                )
                if sigmas:
                    call_kw["sigmas"] = sigmas
                out = pipe(**call_kw)
            im = out.images[0]
            fname = f"gen_{job_id}_{i}.png"
            out_path = out_dir / fname
            tmp_path = out_dir / f".{fname}.tmp"
            im.save(str(tmp_path), "PNG")
            os.replace(str(tmp_path), str(out_path))
            item = {
                "file": fname,
                "path": str(out_path),
                "w": im.size[0],
                "h": im.size[1],
                "seed": actual_seed,
                "wall_s": round(time.time() - t_img, 1),
                "is_swapped": False,
                "keep_for_fs": swap_in_generated,
            }
            if not swap_in_generated or keep_original:
                results.append(item)
                emit({"type": "image_done", "item": item})
            if swap_in_generated:
                fs_queue.append(item)
            del out, im
    finally:
        emit({"type": "progress", "phase": "unloading", "label_key": "img.phase_unloading", "pct": 87 if swap_in_generated else 97})
        if pipe is not None:
            for sub in ("transformer", "vae", "text_encoder", "text_encoder_2"):
                m = getattr(pipe, sub, None)
                if m is not None and hasattr(m, "to"):
                    try:
                        m.to("cpu")
                    except Exception:
                        pass
            del pipe
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
        emit({"type": "unloaded"})

    if swap_in_generated and fs_queue:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from faceswap_engine import FaceSwapEngine

        eng = FaceSwapEngine()
        src_imgs = [Image.open(p) for p in faceswap_cfg["source_paths"] if os.path.isfile(p)]
        if src_imgs:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            try:
                for idx, base_item in enumerate(fs_queue):
                    emit({
                        "type": "progress",
                        "phase": "faceswap",
                        "label_key": "img.phase_faceswap",
                        "img_idx": idx + 1,
                        "count": len(fs_queue),
                        "pct": round(88 + ((idx + 1) / float(len(fs_queue))) * 9, 1),
                    })
                    t_fs = time.time()
                    tgt_pil = Image.open(base_item["path"])
                    swapped_pil, fs_info = eng.swap_faces(
                        src_imgs,
                        tgt_pil,
                        faces_index=faceswap_cfg.get("faces_index") or [0],
                        face_order=str(faceswap_cfg.get("face_order", "largest")),
                        model_name=faceswap_cfg.get("model_name"),
                        face_restorer=str(faceswap_cfg.get("face_restorer", "GFPGAN")),
                        restore_visibility=float(faceswap_cfg.get("restore_visibility", 0.7)),
                        codeformer_weight=float(faceswap_cfg.get("codeformer_weight", 0.5)),
                        upscaler=str(faceswap_cfg.get("upscaler", "None")),
                        upscale_scale=float(faceswap_cfg.get("upscale_scale", 1.0)),
                        upscale_visibility=float(faceswap_cfg.get("upscale_visibility", 0.5)),
                        blend_visibility=float(faceswap_cfg.get("blend_visibility", 1.0)),
                        color_match=bool(faceswap_cfg.get("color_match", True)),
                        device=device,
                    )
                    sw_fname = f"gen_{job_id}_{idx}_fs.png"
                    sw_path = out_dir / sw_fname
                    tmp_sw = out_dir / f".{sw_fname}.tmp"
                    swapped_pil.save(str(tmp_sw), "PNG")
                    os.replace(str(tmp_sw), str(sw_path))
                    if not keep_original:
                        try:
                            os.remove(base_item["path"])
                        except OSError:
                            pass
                    sw_item = {
                        "file": sw_fname,
                        "path": str(sw_path),
                        "w": swapped_pil.size[0],
                        "h": swapped_pil.size[1],
                        "seed": base_item["seed"],
                        "wall_s": round(base_item["wall_s"] + (time.time() - t_fs), 1),
                        "is_swapped": True,
                        "faceswap_info": fs_info,
                    }
                    results.append(sw_item)
                    emit({"type": "image_done", "item": sw_item})
            finally:
                eng.unload_gfpgan()

    return results


def main() -> None:
    try:
        req = json.loads(sys.stdin.read())
        items = run_batch(req)
        emit({"type": "result", "items": items})
    except Exception as exc:
        emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        sys.exit(1)


if __name__ == "__main__":
    main()
