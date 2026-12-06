"""Image Studio backend: generates images via FLUX.2-klein-4B/9B (separate Python set by STUDIO_FLUX_PYTHON,
weights from the HuggingFace cache) with multi-reference [Index] prompting, unified categorized Image Library storage,
and standalone/inline Roop-equivalent Face Swap.
"""
import collections
import json
import os
import subprocess
import tempfile
import threading
import time
import uuid

import common as C
import drafts
import img_library
import pose
from common import LK, Msg, log

WORKER_SCRIPT = os.path.join(C.HERE, "img_worker.py")
FACESWAP_SCRIPT = os.path.join(C.HERE, "faceswap_engine.py")
EVENT_PREFIX = "__IMG_EVENT__:"

KLEIN_MODELS = {
    "klein-4b": {"repo": "black-forest-labs/FLUX.2-klein-4B", "label": "FLUX.2 Klein 4B", "min_ram_gb": 10.0, "min_vram_gb": 8.0},
    "klein-9b": {"repo": "black-forest-labs/FLUX.2-klein-9B", "label": "FLUX.2 Klein 9B", "min_ram_gb": 22.0, "min_vram_gb": 12.0},
}

IMG_DEF = {
    "prompt": "",
    "model": "klein-4b",
    "width": 960,
    "height": 544,
    "count": 2,
    "steps": 4,
    "guidance": 3.5,
    "seed": 42,
    "seed_random": True,
    "sigmas": "",
    "max_sequence_length": 512,
    "text_encoder_out_layers": "9, 18, 27",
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
ACTIVE_PROC = {"proc": None}


def _find_flux_python():
    """Locate the Python interpreter that has diffusers + onnxruntime + scipy."""
    candidates = [
        os.environ.get("STUDIO_FLUX_PYTHON", ""),
        os.environ.get("VIDEO_STUDIO_FLUX_PYTHON", ""),
        os.environ.get("STUDIO_PYTHON", ""),
        C.PY,
    ]
    for p in candidates:
        p = (p or "").strip().strip('"')
        if not p:
            continue
        if os.path.isdir(p):                    # the installer's picker stores the venv folder, not the exe
            p = next((c for c in (os.path.join(p, "Scripts", "python.exe"), os.path.join(p, "python.exe"))
                      if os.path.isfile(c)), "")
        if p and os.path.isfile(p):
            return p
    return ""


def _hf_hub_roots():
    roots = []
    if os.environ.get("HF_HUB_CACHE"):
        roots.append(os.environ["HF_HUB_CACHE"])
    if os.environ.get("HF_HOME"):
        roots.append(os.path.join(os.environ["HF_HOME"], "hub"))
    for sp in C.CFG.get_model_search_paths():
        roots.append(sp)
        roots.append(os.path.join(sp, "hub"))
    # Under a service account (e.g. NT AUTHORITY\SYSTEM) "~" is the system profile: set HF_HOME in .env there.
    roots.append(os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub"))
    return list(dict.fromkeys(os.path.normpath(r) for r in roots if r))


def _hf_cache_dir(repo_id):
    sub = "models--" + repo_id.replace("/", "--")
    roots = _hf_hub_roots()
    for root in roots:
        cand = os.path.join(root, sub)
        snaps = os.path.join(cand, "snapshots")
        try:
            if os.path.isdir(snaps) and any(os.scandir(snaps)):
                return cand
        except OSError:
            pass
    return os.path.join(roots[0], sub)


def _is_model_cached(repo_id):
    snaps = os.path.join(_hf_cache_dir(repo_id), "snapshots")
    try:
        return os.path.isdir(snaps) and any(os.scandir(snaps))
    except OSError:
        return False


def _worker_env(repo_id):
    env = os.environ.copy()
    hub = os.path.dirname(_hf_cache_dir(repo_id))
    env.setdefault("HF_HUB_CACHE", hub)
    env.setdefault("HF_HOME", os.path.dirname(hub))
    return env


def _faceswap_status():
    import faceswap_engine
    return faceswap_engine.model_status()


def _scan_loras():
    out = []
    seen = set()
    for base in (os.path.join(C.HERE, "models", "loras"), os.path.join(C.COMFY, "models", "loras")):
        if not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for fn in sorted(files):
                if fn.lower().endswith(".safetensors"):
                    rel = os.path.relpath(os.path.join(root, fn), base).replace("\\", "/")
                    if rel not in seen:
                        seen.add(rel)
                        out.append({"name": rel, "path": os.path.join(root, fn)})
    return out


def _resolve_lora(name):
    if not name:
        return ""
    for item in _scan_loras():
        if item["name"] == name:
            return item["path"]
    return ""


def options():
    res = C.current_resources()
    py = _find_flux_python()
    models = []
    for k, meta in KLEIN_MODELS.items():
        cached = _is_model_cached(meta["repo"])
        models.append({
            "key": k,
            "label": meta["label"],
            "repo": meta["repo"],
            "cached": cached,
            "min_ram_gb": meta["min_ram_gb"],
            "min_vram_gb": meta["min_vram_gb"],
            "low_ram": res["ram_avail"] < meta["min_ram_gb"],
        })
    return {
        "available": bool(py),
        "python": py,
        "models": models,
        "loras": [x["name"] for x in _scan_loras()],
        "defaults": IMG_DEF,
        "faceswap": _faceswap_status(),
        "pose": pose.availability(),
    }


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
    p["seed_random"] = bool(p["seed_random"])

    sig_raw = str(p.get("sigmas") or "").strip()
    if sig_raw:
        sig_list = []
        for s in sig_raw.split(","):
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
    else:
        p["sigmas"] = ""
        p["sigmas_list"] = []

    p["max_sequence_length"] = max(128, min(1024, int(float(p.get("max_sequence_length") or 512))))
    layers_raw = str(p.get("text_encoder_out_layers") or "9, 18, 27")
    layers = []
    for s in layers_raw.split(","):
        s = s.strip()
        if s.lstrip("-").isdigit():
            iv = int(s)
            if 0 <= iv <= 64:
                layers.append(iv)
    p["text_encoder_out_layers_list"] = layers or [9, 18, 27]
    p["text_encoder_out_layers"] = ", ".join(str(x) for x in p["text_encoder_out_layers_list"])

    p["lora1"] = str(p.get("lora1") or "").strip()
    p["lora1_strength"] = max(-2.0, min(2.0, float(p.get("lora1_strength", 1.0))))
    p["lora2"] = str(p.get("lora2") or "").strip()
    p["lora2_strength"] = max(-2.0, min(2.0, float(p.get("lora2_strength", 1.0))))

    raw_refs = raw.get("ref_ids") or []
    ref_ids = [str(x).strip() for x in raw_refs if str(x).strip()][:6]
    p["ref_ids"] = ref_ids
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


def submit(raw):
    py = _find_flux_python()
    if not py:
        raise Msg(
            "err.flux_venv_missing",
            "No Python environment for image generation found (STUDIO_FLUX_PYTHON)",
            hint_key="err.hint_flux_venv",
        )
    p = normalize(raw)
    meta = KLEIN_MODELS[p["model"]]
    if not _is_model_cached(meta["repo"]):
        raise Msg(
            "err.flux_model_missing",
            "Model {model} is not in the local HuggingFace cache",
            hint_key="err.hint_flux_model",
            model=meta["label"],
        )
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
        del IMG_JOBS[:-30]
        IMG_COND.notify_all()
    return {"id": j["id"]}


def cancel(job_id="all"):
    with IMG_COND:
        for j in IMG_JOBS:
            if job_id in ("all", j["id"]) or (job_id == "queued" and j["status"] == "queued"):
                if j["status"] == "queued":
                    j["status"], j["label"] = "cancelled", "job.cancelled"
                elif j["status"] == "running" and job_id != "queued":
                    j["cancel"] = True
                    p = ACTIVE_PROC.get("proc")
                    if p is not None:
                        C.kill_tree(p)
        IMG_COND.notify_all()


def _run_job(j):
    p = j["params"]
    meta = KLEIN_MODELS[p["model"]]
    py = _find_flux_python()
    cur = {"active": True, "vram_peak": 0.0, "ram_peak": 0.0, "rss_peak": 0.0, "swap_peak": 0.0}
    j.update(status="running", t0=time.time(), label="img.phase_orch", pct=2)
    status = "error"
    stderr_lines = collections.deque(maxlen=60)
    tmp_dir = tempfile.mkdtemp(prefix="vs_img_%s_" % j["id"])
    try:
        C.WATCH["cur"] = cur
        C.prepare_for_image_gen(min_ram_gb=meta["min_ram_gb"], min_vram_gb=meta["min_vram_gb"])
        if j.get("cancel"):
            status = "cancelled"
            return

        ref_images = []
        ref_meta = []
        for idx, rid in enumerate(p.get("ref_ids") or [], start=1):
            it = img_library.get_item(rid)
            if not it:
                continue
            try:
                rpath = img_library.safe_file_path(it["file"])
                ref_images.append({"index": idx, "id": rid, "path": rpath})
                ref_meta.append({"index": idx, "id": rid, "file": it["file"], "name": it.get("name", "")})
            except Msg:
                pass

        fs_cfg = dict(p["faceswap"])
        fs_source_paths = []
        if fs_cfg.get("enabled"):
            for sid in fs_cfg.get("source_ids") or []:
                sit = img_library.get_item(sid)
                if sit:
                    try:
                        fs_source_paths.append(img_library.safe_file_path(sit["file"]))
                    except Msg:
                        pass
        fs_payload = {**fs_cfg, "source_paths": fs_source_paths}

        gen_prompt, pose_ref, pose_meta = p["prompt"], None, None
        pc = p.get("pose") or {}
        if pc.get("on"):
            if pc["source"] == "editor":
                doc = pc["doc"]
                im = pose.render(pose.people_at(doc, 0.0), doc["w"], doc["h"], p["width"], p["height"], pc["hands"], pc["face"], pc["head"])
                pose_meta = {"w": doc["w"], "h": doc["h"], "people": pose.people_at(doc, 0.0)}
            else:
                im = pose.fit_picture(drafts.img_path(pc["image"]), p["width"], p["height"])
                pose_meta = {"image": pc["image"]}
            index = max([r["index"] for r in ref_images] or [0]) + 1
            pose_path = os.path.join(tmp_dir, "pose_ref.png")
            im.save(pose_path, "PNG")
            pose_ref = {"index": index, "path": pose_path}
            gen_prompt = pose.reference_prompt(p["prompt"], index, bool(ref_images))

        loras_payload = []
        for l_key, s_key in (("lora1", "lora1_strength"), ("lora2", "lora2_strength")):
            lpath = _resolve_lora(p.get(l_key))
            if lpath:
                loras_payload.append({"path": lpath, "name": p[l_key], "strength": p[s_key]})

        payload = json.dumps({
            "job_id": j["id"],
            "prompt": gen_prompt,
            "pose_ref": pose_ref,
            "model_key": p["model"],
            "count": p["count"],
            "width": p["width"],
            "height": p["height"],
            "steps": p["steps"],
            "guidance": p["guidance"],
            "seed": p["seed"],
            "seed_random": p["seed_random"],
            "sigmas": p.get("sigmas_list") or None,
            "max_sequence_length": p.get("max_sequence_length", 512),
            "text_encoder_out_layers": p.get("text_encoder_out_layers_list") or [9, 18, 27],
            "loras": loras_payload,
            "out_dir": tmp_dir,
            "ref_images": ref_images,
            "faceswap": fs_payload,
        })

        j["label"] = "img.phase_loading"
        log("image_gen: starting %s batch (%dx %dx%d, refs=%d, faceswap=%s)" % (
            p["model"], p["count"], p["width"], p["height"], len(ref_images), fs_cfg.get("enabled")
        ))
        proc = subprocess.Popen(
            [py, WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_worker_env(meta["repo"]),
            creationflags=C.NOWIN,
        )
        ACTIVE_PROC["proc"] = proc
        proc.stdin.write(payload)
        proc.stdin.close()

        def _drain_err():
            for line in proc.stderr:
                stderr_lines.append(line.rstrip("\r\n"))

        et = threading.Thread(target=_drain_err, daemon=True)
        et.start()

        err_msg = ""
        for raw_line in proc.stdout:
            if j.get("cancel"):
                C.kill_tree(proc)
                status = "cancelled"
                break
            line = raw_line.rstrip("\r\n")
            if not line.startswith(EVENT_PREFIX):
                continue
            try:
                evt = json.loads(line[len(EVENT_PREFIX):])
            except ValueError:
                continue
            et_type = evt.get("type")
            j["vram_peak"] = round(cur["vram_peak"], 2)
            j["ram_peak"] = round(cur["ram_peak"], 1)
            if et_type == "progress":
                j["label"] = evt.get("label_key", j["label"])
                j["pct"] = float(evt.get("pct", j["pct"]))
                if "img_idx" in evt:
                    j["img_idx"] = evt["img_idx"]
                if "step" in evt:
                    j["step"] = evt["step"]
            elif et_type == "image_done":
                it = evt.get("item") or {}
                src_file = it.get("path") or os.path.join(tmp_dir, it.get("file", ""))
                if os.path.isfile(src_file):
                    is_sw = bool(it.get("is_swapped"))
                    item_meta = {
                        "prompt": p["prompt"],
                        "model": p["model"],
                        "seed": it.get("seed"),
                        "steps": p["steps"],
                        "guidance": p["guidance"],
                        "wall_s": it.get("wall_s", 0),
                        "batch_id": j["id"],
                    }
                    if ref_meta:
                        item_meta["refs"] = ref_meta
                    if pose_meta:
                        item_meta["pose"] = pose_meta
                    if is_sw:
                        item_meta["faceswap"] = {
                            "source_ids": fs_cfg.get("source_ids", []),
                            "faces_index": fs_cfg.get("faces_index", [0]),
                            "restore_visibility": fs_cfg.get("restore_visibility", 0.7),
                            "info": it.get("faceswap_info") or {},
                        }
                    entry = img_library.add_from_file(
                        src_file,
                        category="generated",
                        source="faceswap" if is_sw else "generated",
                        meta=item_meta,
                        move=not bool(it.get("keep_for_fs")),
                    )
                    j["items"].append(entry)
            elif et_type == "unloaded":
                log("image_gen: %s unloaded inside worker" % p["model"])
            elif et_type == "error":
                err_msg = evt.get("message") or "Image generation failed"
            elif et_type == "result":
                status = "ok"

        et.join(timeout=2.0)
        rc = proc.wait(timeout=15)
        if j.get("cancel"):
            status = "cancelled"
        elif err_msg:
            status = "error"
            info = C.classify_error(err_msg, context="image_gen")
            j.update(error=info["text"], error_key=info["key"], error_params=info["params"], hint_key=info["hint_key"], detail=info["detail"])
            C.record_error("image_gen", info)
        elif rc != 0:
            status = "error"
            rc_hex = "0x%08x" % (rc & 0xFFFFFFFF)
            tail = "\n".join(list(stderr_lines)[-8:])
            raw_err = "Image worker crashed (exit %s). %s" % (rc_hex, tail[-300:] if tail else "")
            info = C.classify_error(raw_err, context="image_gen")
            j.update(error=info["text"], error_key=info["key"], error_params=info["params"], hint_key=info["hint_key"], detail=tail or raw_err)
            C.record_error("image_gen", info)
    except Exception as e:
        status = "error"
        info = C.classify_error(e, context="image_gen")
        j.update(error=info["text"], error_key=info["key"], error_params=info["params"], hint_key=info["hint_key"], detail=info["detail"])
        C.record_error("image_gen", info)
    finally:
        ACTIVE_PROC["proc"] = None
        cur["active"] = False
        C.WATCH["cur"] = None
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


def _run_faceswap_cli(payload: dict) -> dict:
    py = _find_flux_python()
    if not py:
        raise Msg("err.flux_venv_missing", "Python environment for Face Swap not found")
    res = subprocess.run(
        [py, FACESWAP_SCRIPT],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=C.NOWIN,
    )
    out = (res.stdout or "").strip().splitlines()
    if out:
        try:
            data = json.loads(out[-1])
            if data.get("ok"):
                return data
            raise Msg("err.faceswap_failed", data.get("error") or "Face Swap failed")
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
        for j in IMG_JOBS[-15:]:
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
