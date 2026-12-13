# Follows the InsightFace python package (SCRFD decoding, face alignment, INSwapper use), MIT License.
# Rewritten without the insightface package. See THIRD_PARTY_NOTICES.md. The InsightFace models themselves are for
# non-commercial research only and are not part of this project.
"""Standalone Roop-equivalent Face Swap Engine (zero external repo or insightface/basicsr dependencies).

Uses ONNX Runtime + NumPy + SciPy + Pillow with local models:
  - SCRFD 10G (`det_10g.onnx`) for face detection & 5-point landmarks
  - ArcFace R50 (`w600k_r50.onnx`) for 512-d identity embeddings (supports multi-source averaging)
  - INSwapper 128 (`inswapper_128.onnx`) for face swapping (extracts & caches `buff2fs` emap)
  - GFPGAN v1.4 (`GFPGANv1.4.pth` via `gfpgan_clean.py`) for 512x512 face restoration

Runs as its own small process from the Video Studio server (stdin/stdout JSON, ops status, detect, swap and
swap_batch), started with the studio venv's Python. Image generation itself runs in ComfyUI.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageFilter, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))

# Standard 112x112 ArcFace 5-point reference landmarks
ARCFACE_DST_112 = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)
ARCFACE_DST_128 = ARCFACE_DST_112 * (128.0 / 112.0)
ARCFACE_DST_512 = ARCFACE_DST_112 * (512.0 / 112.0)


def _find_model(env_var: str, candidates: list[str]) -> str:
    env_p = os.environ.get(env_var, "").strip()
    if env_p and os.path.isfile(env_p):
        return env_p
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def _extra_search_dirs(subdirs: tuple[str, ...]) -> list[str]:
    # FACESWAP_MODEL_DIRS feeds only face swap, restore and upscale models (e.g. an A1111/Forge "models" folder)
    # without leaking them into the video model menus the way MODEL_SEARCH_PATHS would.
    raw = ";".join(os.environ.get(k, "").strip() for k in ("FACESWAP_MODEL_DIRS", "MODEL_SEARCH_PATHS"))
    # ComfyUI's own models folder last: the installer checks and places these models in <ComfyUI>\models\<subdir>
    comfy = os.environ.get("COMFYUI_DIR", "").strip() or os.path.join(os.path.dirname(HERE), "ComfyUI")
    raw += ";" + os.path.join(comfy, "models")
    out = []
    for base in raw.split(";"):
        b = base.strip().strip('"').strip("'")
        if not b or not os.path.isdir(b):
            continue
        out.append(b)
        for sub in subdirs:
            cand = os.path.join(b, sub)
            if os.path.isdir(cand):
                out.append(cand)
    return out


def _find_upscalers() -> dict[str, str]:
    out = {}
    dirs = [
        os.path.join(HERE, "models", "upscalers"),
        *_extra_search_dirs(("upscale_models", "upscalers", "RealESRGAN", "ESRGAN")),
    ]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith((".pth", ".pt")) and fn not in out:
                if any(k in fn.lower() for k in ("realesr", "esrgan")):
                    out[fn] = os.path.join(d, fn)
    return out


def _find_swappers() -> dict[str, str]:
    out = {}
    dirs = [
        os.path.join(HERE, "models", "faceswap"),
        *_extra_search_dirs(("faceswap", "insightface", "roop", "faceswaplab")),
    ]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith(".onnx") and "inswapper" in fn.lower() and fn not in out:
                out[fn] = os.path.join(d, fn)
    return out


def discover_models() -> dict:
    home = os.path.expanduser("~")
    local_dir = os.path.join(HERE, "models", "faceswap")
    extra_fs = _extra_search_dirs(("faceswap", "insightface", "buffalo_l", "facerestore_models", "GFPGAN", "Codeformer"))
    swappers = _find_swappers()
    upscalers = _find_upscalers()
    return {
        "det": _find_model("VIDEO_STUDIO_DET_MODEL", [
            os.path.join(local_dir, "buffalo_l", "det_10g.onnx"),
            *(os.path.join(d, "buffalo_l", "det_10g.onnx") for d in extra_fs),
            *(os.path.join(d, "det_10g.onnx") for d in extra_fs),
            os.path.join(home, ".insightface", "models", "buffalo_l", "det_10g.onnx"),
        ]),
        "rec": _find_model("VIDEO_STUDIO_REC_MODEL", [
            os.path.join(local_dir, "buffalo_l", "w600k_r50.onnx"),
            *(os.path.join(d, "buffalo_l", "w600k_r50.onnx") for d in extra_fs),
            *(os.path.join(d, "w600k_r50.onnx") for d in extra_fs),
            os.path.join(home, ".insightface", "models", "buffalo_l", "w600k_r50.onnx"),
        ]),
        "swapper": _find_model("VIDEO_STUDIO_SWAPPER_MODEL", list(swappers.values())),
        "swappers": swappers,
        "gfpgan": _find_model("VIDEO_STUDIO_GFPGAN_MODEL", [
            os.path.join(local_dir, "GFPGANv1.4.pth"),
            *(os.path.join(d, "GFPGANv1.4.pth") for d in extra_fs),
        ]),
        "codeformer": _find_model("VIDEO_STUDIO_CODEFORMER_MODEL", [
            os.path.join(local_dir, "codeformer-v0.1.0.pth"),
            *(os.path.join(d, "codeformer-v0.1.0.pth") for d in extra_fs),
        ]),
        "upscalers": upscalers,
    }


def model_status() -> dict:
    m = discover_models()
    restorers = ["None"]
    if m["gfpgan"]:
        restorers.append("GFPGAN")
    if m["codeformer"]:
        restorers.append("CodeFormer")
    return {
        "available": bool(m["det"] and m["rec"] and m["swapper"]),
        "gfpgan_available": bool(m["gfpgan"]),
        "codeformer_available": bool(m["codeformer"]),
        "restorers": restorers,
        "swappers": list(m["swappers"].keys()),
        "upscalers": ["None"] + list(m["upscalers"].keys()),
        "models": {k: bool(v) for k, v in m.items() if k not in ("swappers", "upscalers")},
    }


def umeyama(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Estimate 2D similarity transform matrix M (2x3) mapping src (Nx2) -> dst (Nx2)."""
    num = src.shape[0]
    dim = src.shape[1]
    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_demean = src - src_mean
    dst_demean = dst - dst_mean
    A = (dst_demean.T @ src_demean) / num
    d = np.ones((dim,), dtype=np.float64)
    if np.linalg.det(A) < 0:
        d[dim - 1] = -1
    T = np.eye(dim + 1, dtype=np.float64)
    U, S, Vt = np.linalg.svd(A)
    rank = np.linalg.matrix_rank(A)
    if rank == 0:
        return np.eye(2, 3, dtype=np.float64)
    elif rank == dim - 1:
        if np.linalg.det(U) * np.linalg.det(Vt) > 0:
            T[:dim, :dim] = U @ Vt
        else:
            s = d[dim - 1]
            d[dim - 1] = -1
            T[:dim, :dim] = U @ np.diag(d) @ Vt
            d[dim - 1] = s
    else:
        T[:dim, :dim] = U @ np.diag(d) @ Vt
    var = src_demean.var(axis=0).sum()
    scale = 1.0 / var * (S @ d) if var > 1e-12 else 1.0
    T[:dim, dim] = dst_mean - scale * (T[:dim, :dim] @ src_mean.T)
    T[:dim, :dim] *= scale
    return T[:2, :]


def _warp_rgb(img_rgb: np.ndarray, M_2x3: np.ndarray, out_h: int, out_w: int, order: int = 1) -> np.ndarray:
    """Warp HxWx3 RGB uint8/float32 image using forward affine matrix M_2x3 -> (out_h, out_w, 3)."""
    from scipy.ndimage import affine_transform
    M3 = np.vstack([M_2x3, [0.0, 0.0, 1.0]])
    inv = np.linalg.inv(M3)
    # scipy affine_transform uses (row, col) = (y, x), while M maps (x, y) -> (x', y')
    # Swap x/y axes in the inverse matrix:
    P = np.array([[0, 1, 0], [1, 0, 0], [0, 0, 1]], dtype=np.float64)
    inv_rc = P @ inv @ P
    mat = inv_rc[:2, :2]
    off = inv_rc[:2, 2]
    out = np.empty((out_h, out_w, 3), dtype=np.float32)
    for c in range(3):
        affine_transform(
            img_rgb[:, :, c].astype(np.float32),
            mat,
            offset=off,
            output_shape=(out_h, out_w),
            output=out[:, :, c],
            order=order,
            mode="nearest",
        )
    return out


def _nms(dets: np.ndarray, thresh: float = 0.4) -> list[int]:
    x1, y1, x2, y2, scores = dets[:, 0], dets[:, 1], dets[:, 2], dets[:, 3], dets[:, 4]
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1 + 1)
        h = np.maximum(0.0, yy2 - yy1 + 1)
        inter = w * h
        ovr = inter / (areas[i] + areas[order[1:]] - inter + 1e-6)
        inds = np.where(ovr <= thresh)[0]
        order = order[inds + 1]
    return keep


class FaceSwapEngine:
    """Lazy-loading pure-ONNX face detector, recognizer, swapper & GFPGAN restorer."""

    def __init__(self):
        self._paths = discover_models()
        self._det_sess = None
        self._rec_sess = None
        self._swap_sess = None
        self._swap_path = None
        self._emap = None
        self._gfpgan = None
        self._gfpgan_device = "cpu"
        self._codeformer = None
        self._codeformer_device = "cpu"

    def _get_det(self):
        if self._det_sess is None:
            if not self._paths["det"]:
                raise FileNotFoundError("SCRFD face detector (det_10g.onnx) not found")
            import onnxruntime as ort
            self._det_sess = ort.InferenceSession(self._paths["det"], providers=["CPUExecutionProvider"])
        return self._det_sess

    def _get_rec(self):
        if self._rec_sess is None:
            if not self._paths["rec"]:
                raise FileNotFoundError("ArcFace recognizer (w600k_r50.onnx) not found")
            import onnxruntime as ort
            self._rec_sess = ort.InferenceSession(self._paths["rec"], providers=["CPUExecutionProvider"])
        return self._rec_sess

    def _get_swapper(self, model_name: str | None = None):
        target_path = self._paths["swappers"].get(model_name or "", "") or self._paths["swapper"]
        if not target_path:
            raise FileNotFoundError("inswapper_128.onnx not found")
        if self._swap_sess is None or self._swap_path != target_path:
            import onnxruntime as ort
            self._swap_sess = ort.InferenceSession(target_path, providers=["CPUExecutionProvider"])
            self._swap_path = target_path
            self._emap = None
        if self._emap is None:
            cache_dir = os.path.join(HERE, "img_library", ".cache")
            os.makedirs(cache_dir, exist_ok=True)
            emap_cache = os.path.join(cache_dir, "inswapper_emap.npy")
            if os.path.isfile(emap_cache):
                self._emap = np.load(emap_cache)
            else:
                import onnx
                from onnx import numpy_helper
                model = onnx.load(target_path)
                init = model.graph.initializer[-1]
                arr = numpy_helper.to_array(init).astype(np.float32)
                if arr.shape != (512, 512):
                    for t in model.graph.initializer:
                        a = numpy_helper.to_array(t)
                        if a.shape == (512, 512):
                            arr = a.astype(np.float32)
                            break
                np.save(emap_cache, arr)
                self._emap = arr
        return self._swap_sess, self._emap

    def _get_gfpgan(self, device: str = "cpu"):
        if not self._paths["gfpgan"]:
            return None
        if self._gfpgan is None or self._gfpgan_device != device:
            from gfpgan_clean import load_gfpgan
            self._gfpgan = load_gfpgan(self._paths["gfpgan"], device=device)
            self._gfpgan_device = device
        return self._gfpgan

    def _get_codeformer(self, device: str = "cpu"):
        if not self._paths["codeformer"]:
            return None
        if self._codeformer is None or self._codeformer_device != device:
            from codeformer_clean import load_codeformer
            self._codeformer = load_codeformer(self._paths["codeformer"], device=device)
            self._codeformer_device = device
        return self._codeformer

    def unload_gfpgan(self):
        for attr in ("_gfpgan", "_codeformer"):
            m = getattr(self, attr, None)
            if m is not None:
                try:
                    m.to("cpu")
                except Exception:
                    pass
                setattr(self, attr, None)
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def detect_faces(self, img: Image.Image, det_size: tuple[int, int] = (640, 640), thresh: float = 0.5, face_order: str = "largest") -> list[dict]:
        """Detect faces in a PIL image, sorted left-to-right by bbox x1."""
        rgb = np.asarray(ImageOps.exif_transpose(img).convert("RGB"))
        ih, iw = rgb.shape[:2]
        dw, dh = det_size
        im_ratio = ih / float(iw)
        model_ratio = dh / float(dw)
        if im_ratio > model_ratio:
            new_h = dh
            new_w = max(1, int(new_h / im_ratio))
        else:
            new_w = dw
            new_h = max(1, int(new_w * im_ratio))
        det_scale = new_h / float(ih)
        resized = np.asarray(Image.fromarray(rgb).resize((new_w, new_h), Image.BILINEAR), dtype=np.float32)
        det_img = np.zeros((dh, dw, 3), dtype=np.float32)
        det_img[:new_h, :new_w, :] = resized
        blob = ((det_img - 127.5) / 128.0).transpose(2, 0, 1)[None, ...]

        sess = self._get_det()
        in_name = sess.get_inputs()[0].name
        outs = sess.run(None, {in_name: blob})

        strides = [8, 16, 32]
        fmc = 3
        num_anchors = 2
        scores_list, bboxes_list, kpss_list = [], [], []
        for idx, stride in enumerate(strides):
            scores = outs[idx]
            bbox_preds = outs[idx + fmc] * stride
            kps_preds = outs[idx + fmc * 2] * stride
            height, width = dh // stride, dw // stride
            anchor_centers = np.stack(np.mgrid[:height, :width][::-1], axis=-1).astype(np.float32)
            anchor_centers = (anchor_centers * stride).reshape((-1, 2))
            anchor_centers = np.stack([anchor_centers] * num_anchors, axis=1).reshape((-1, 2))

            pos_inds = np.where(scores[:, 0] >= thresh)[0]
            if pos_inds.size == 0:
                continue
            bboxes = np.stack([
                anchor_centers[:, 0] - bbox_preds[:, 0],
                anchor_centers[:, 1] - bbox_preds[:, 1],
                anchor_centers[:, 0] + bbox_preds[:, 2],
                anchor_centers[:, 1] + bbox_preds[:, 3],
            ], axis=-1)[pos_inds]
            kps = kps_preds[pos_inds].reshape((-1, 5, 2))
            kps += anchor_centers[pos_inds][:, None, :]
            scores_list.append(scores[pos_inds])
            bboxes_list.append(bboxes)
            kpss_list.append(kps)

        if not scores_list:
            if det_size[0] > 320 and det_size[1] > 320:
                return self.detect_faces(img, det_size=(det_size[0] // 2, det_size[1] // 2), thresh=thresh, face_order=face_order)
            return []

        scores = np.vstack(scores_list)
        bboxes = np.vstack(bboxes_list) / det_scale
        kpss = np.vstack(kpss_list) / det_scale
        pre_det = np.hstack([bboxes, scores]).astype(np.float32)
        order = pre_det[:, 4].argsort()[::-1]
        pre_det = pre_det[order]
        kpss = kpss[order]
        keep = _nms(pre_det, 0.4)
        faces = []
        for k in keep:
            b = pre_det[k, :4]
            faces.append({
                "bbox": [float(b[0]), float(b[1]), float(b[2]), float(b[3])],
                "score": float(pre_det[k, 4]),
                "kps": kpss[k].astype(np.float32),
            })
        if face_order == "left_to_right":
            faces.sort(key=lambda f: f["bbox"][0])
        else:
            # Sort largest face first so #0 is always the main foreground subject (not a tiny background face)
            faces.sort(key=lambda f: (f["bbox"][2] - f["bbox"][0]) * (f["bbox"][3] - f["bbox"][1]), reverse=True)
        for i, f in enumerate(faces):
            f["index"] = i
        return faces

    def get_embedding(self, img: Image.Image, kps: np.ndarray) -> np.ndarray:
        rgb = np.asarray(ImageOps.exif_transpose(img).convert("RGB"))
        M = umeyama(kps, ARCFACE_DST_112)
        aligned = _warp_rgb(rgb, M, 112, 112, order=1)
        blob = ((aligned - 127.5) / 127.5).transpose(2, 0, 1)[None, ...].astype(np.float32)
        sess = self._get_rec()
        emb = sess.run(None, {sess.get_inputs()[0].name: blob})[0][0]
        norm = np.linalg.norm(emb)
        return (emb / norm) if norm > 1e-8 else emb

    def _restore_face_512(self, crop_rgb: np.ndarray, kps: np.ndarray, restorer: str = "GFPGAN", codeformer_weight: float = 0.5, device: str = "cpu") -> np.ndarray | None:
        if restorer == "CodeFormer":
            net = self._get_codeformer(device=device)
        elif restorer == "GFPGAN":
            net = self._get_gfpgan(device=device)
        else:
            return None
        if net is None:
            return None
        import torch
        M = umeyama(kps, ARCFACE_DST_512)
        aligned = _warp_rgb(crop_rgb, M, 512, 512, order=1)
        t_in = (torch.from_numpy(aligned).permute(2, 0, 1).unsqueeze(0) / 255.0 - 0.5) / 0.5
        t_in = t_in.to(device=device, dtype=torch.float32)
        with torch.inference_mode():
            if restorer == "CodeFormer":
                t_out = net(t_in, w=float(max(0.0, min(1.0, codeformer_weight))), adain=True)
            else:
                t_out = net(t_in)
        out = ((t_out.squeeze(0).permute(1, 2, 0).clamp(-1, 1).cpu().numpy() + 1.0) * 127.5).astype(np.float32)

        ch, cw = crop_rgb.shape[:2]
        M3 = np.vstack([M, [0.0, 0.0, 1.0]])
        inv = np.linalg.inv(M3)[:2, :]
        warped = _warp_rgb(out, inv, ch, cw, order=1)
        white = np.ones((512, 512), dtype=np.float32)
        mask = _warp_mask(white, inv, ch, cw)
        mask = _feather_mask(mask, k_erode=6, sigma=8.0)
        return np.clip(warped * mask[:, :, None] + crop_rgb * (1.0 - mask[:, :, None]), 0, 255).astype(np.float32)

    def swap_faces(
        self,
        source_imgs: list[Image.Image],
        target_img: Image.Image,
        faces_index: Iterable[int] | None = None,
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
        device: str = "cpu",
    ) -> tuple[Image.Image, dict]:
        """Swap face(s) from source_imgs onto target_img (A1111 Roop compatible). Returns (result_pil, info_dict)."""
        if not source_imgs:
            raise ValueError("At least one source image is required")

        embs = []
        for simg in source_imgs:
            s_faces = self.detect_faces(simg, face_order=face_order)
            if s_faces:
                embs.append(self.get_embedding(simg, s_faces[0]["kps"]))
        if not embs:
            raise ValueError("No face detected in source image(s)")

        avg_emb = np.mean(np.stack(embs, axis=0), axis=0)
        avg_emb = avg_emb / (np.linalg.norm(avg_emb) + 1e-8)

        swap_sess, emap = self._get_swapper(model_name=model_name)
        latent = avg_emb.reshape(1, -1) @ emap
        latent = (latent / (np.linalg.norm(latent) + 1e-8)).astype(np.float32)

        t_pil = ImageOps.exif_transpose(target_img).convert("RGB")
        t_faces = self.detect_faces(t_pil, face_order=face_order)
        if not t_faces:
            return t_pil, {"swapped": 0, "detected": 0}

        if faces_index is None:
            wanted = list(range(len(t_faces)))
        else:
            idx_list = list(faces_index)
            wanted = list(range(len(t_faces))) if (-1 in idx_list or not idx_list) else idx_list

        result = np.asarray(t_pil, dtype=np.float32).copy()
        H, W = result.shape[:2]
        swapped_count = 0

        for idx in wanted:
            if idx < 0 or idx >= len(t_faces):
                continue
            tf = t_faces[idx]
            kps = tf["kps"]
            bx1, by1, bx2, by2 = tf["bbox"]
            bw, bh = max(32.0, bx2 - bx1), max(32.0, by2 - by1)
            pad = int(max(bw, bh) * 0.65)
            cx1 = max(0, int(bx1) - pad)
            cy1 = max(0, int(by1) - pad)
            cx2 = min(W, int(bx2) + pad)
            cy2 = min(H, int(by2) + pad)

            crop = result[cy1:cy2, cx1:cx2].copy()
            kps_crop = kps - np.array([[cx1, cy1]], dtype=np.float32)

            M = umeyama(kps_crop, ARCFACE_DST_128)
            aimg = _warp_rgb(crop, M, 128, 128, order=1)
            blob = (aimg / 255.0).transpose(2, 0, 1)[None, ...].astype(np.float32)
            pred = swap_sess.run(None, {"target": blob, "source": latent})[0][0]
            fake_128 = np.clip(pred.transpose(1, 2, 0) * 255.0, 0, 255).astype(np.float32)

            if color_match:
                fake_128 = _match_color(fake_128, aimg)

            M3 = np.vstack([M, [0.0, 0.0, 1.0]])
            inv = np.linalg.inv(M3)[:2, :]
            ch, cw = crop.shape[:2]
            warped_face = _warp_rgb(fake_128, inv, ch, cw, order=1)
            mask = _warp_mask(np.ones((128, 128), dtype=np.float32), inv, ch, cw)
            mask = _feather_mask(mask, k_erode=max(3, int(min(bw, bh) * 0.04)), sigma=max(4.0, min(bw, bh) * 0.06))

            swapped_crop = warped_face * mask[:, :, None] + crop * (1.0 - mask[:, :, None])

            if face_restorer != "None" and restore_visibility > 0.01:
                restored_crop = self._restore_face_512(
                    swapped_crop, kps_crop, restorer=face_restorer, codeformer_weight=codeformer_weight, device=device
                )
                if restored_crop is not None:
                    v = float(max(0.0, min(1.0, restore_visibility)))
                    swapped_crop = restored_crop * v + swapped_crop * (1.0 - v)

            bv = float(max(0.0, min(1.0, blend_visibility)))
            result[cy1:cy2, cx1:cx2] = swapped_crop * bv + crop * (1.0 - bv)
            swapped_count += 1

        out_pil = Image.fromarray(np.clip(result, 0, 255).astype(np.uint8))
        if swapped_count > 0 and upscaler and upscaler != "None":
            up_path = self._paths["upscalers"].get(upscaler)
            if up_path:
                from upscaler_clean import upscale_pil
                out_pil = upscale_pil(
                    out_pil, up_path,
                    target_scale=float(upscale_scale),
                    visibility=float(upscale_visibility),
                    device=device,
                )
        return out_pil, {"swapped": swapped_count, "detected": len(t_faces)}


def _warp_mask(mask_2d: np.ndarray, M_2x3: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    from scipy.ndimage import affine_transform
    M3 = np.vstack([M_2x3, [0.0, 0.0, 1.0]])
    inv = np.linalg.inv(M3)
    P = np.array([[0, 1, 0], [1, 0, 0], [0, 0, 1]], dtype=np.float64)
    inv_rc = P @ inv @ P
    out = np.zeros((out_h, out_w), dtype=np.float32)
    affine_transform(
        mask_2d.astype(np.float32),
        inv_rc[:2, :2],
        offset=inv_rc[:2, 2],
        output_shape=(out_h, out_w),
        output=out,
        order=1,
        mode="constant",
        cval=0.0,
    )
    return out


def _feather_mask(mask: np.ndarray, k_erode: int = 4, sigma: float = 6.0) -> np.ndarray:
    from scipy.ndimage import binary_erosion, gaussian_filter
    b = mask > 0.5
    if k_erode > 1 and b.any():
        b = binary_erosion(b, iterations=k_erode)
    f = gaussian_filter(b.astype(np.float32), sigma=sigma)
    mx = f.max()
    return (f / mx) if mx > 1e-6 else f


def _match_color(src: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Subtle mean/std skin-tone alignment on central face region."""
    h, w = src.shape[:2]
    y0, y1 = int(h * 0.2), int(h * 0.85)
    x0, x1 = int(w * 0.2), int(w * 0.8)
    s_patch = src[y0:y1, x0:x1]
    r_patch = ref[y0:y1, x0:x1]
    s_mean = s_patch.mean(axis=(0, 1), keepdims=True)
    s_std = s_patch.std(axis=(0, 1), keepdims=True) + 1e-5
    r_mean = r_patch.mean(axis=(0, 1), keepdims=True)
    r_std = r_patch.std(axis=(0, 1), keepdims=True) + 1e-5
    # Blend 50% towards target lighting/color so identity tone isn't washed out
    matched = (src - s_mean) * (r_std / s_std) + r_mean
    return np.clip(0.55 * matched + 0.45 * src, 0, 255)


def _open_rgb(path: str) -> Image.Image:
    """Load a picture fully and close the file again, so Windows does not keep it locked."""
    with Image.open(path) as im:
        im.load()
        return im.copy()


def _cli_main() -> None:
    req = json.loads(sys.stdin.read())
    op = req.get("op", "swap")
    eng = FaceSwapEngine()
    try:
        if op == "status":
            print(json.dumps(model_status()), flush=True)
            return
        if op == "detect":
            img = Image.open(req["image_path"])
            faces = eng.detect_faces(img, face_order=str(req.get("face_order", "largest")))
            out = [
                {
                    "index": f["index"],
                    "bbox": [round(v, 1) for v in f["bbox"]],
                    "score": round(f["score"], 3),
                }
                for f in faces
            ]
            print(json.dumps({"ok": True, "faces": out, "w": img.size[0], "h": img.size[1]}), flush=True)
            return
        if op == "swap_batch":
            # several targets with one set of loaded models (inline swap after a generation batch)
            device = str(req.get("device", "cpu"))
            if device == "auto":
                try:
                    import torch
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                except Exception:
                    device = "cpu"
            src_imgs = [_open_rgb(p) for p in (req.get("source_paths") or []) if os.path.isfile(p)]
            if not src_imgs:
                raise ValueError("No usable source face image")
            results = []
            for t in req.get("targets") or []:
                try:
                    out_pil, info = eng.swap_faces(
                        src_imgs,
                        _open_rgb(t["target_path"]),
                        faces_index=req.get("faces_index"),
                        face_order=str(req.get("face_order", "largest")),
                        model_name=req.get("model_name"),
                        face_restorer=str(req.get("face_restorer", "GFPGAN")),
                        restore_visibility=float(req.get("restore_visibility", 0.7)),
                        codeformer_weight=float(req.get("codeformer_weight", 0.5)),
                        upscaler=str(req.get("upscaler", "None")),
                        upscale_scale=float(req.get("upscale_scale", 1.0)),
                        upscale_visibility=float(req.get("upscale_visibility", 0.5)),
                        blend_visibility=float(req.get("blend_visibility", 1.0)),
                        color_match=bool(req.get("color_match", True)),
                        device=device,
                    )
                    out_path = t["out_path"]
                    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
                    tmp = out_path + ".tmp"
                    out_pil.save(tmp, "PNG")
                    os.replace(tmp, out_path)
                    results.append({"ok": True, "out_path": out_path, **info})
                except Exception as exc:
                    results.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            print(json.dumps({"ok": True, "results": results}), flush=True)
            return
        if op == "swap":
            src_imgs = [Image.open(p) for p in (req.get("source_paths") or []) if os.path.isfile(p)]
            tgt_img = Image.open(req["target_path"])
            faces_idx = req.get("faces_index")
            out_pil, info = eng.swap_faces(
                src_imgs,
                tgt_img,
                faces_index=faces_idx,
                face_order=str(req.get("face_order", "largest")),
                model_name=req.get("model_name"),
                face_restorer=str(req.get("face_restorer", "GFPGAN")),
                restore_visibility=float(req.get("restore_visibility", 0.7)),
                codeformer_weight=float(req.get("codeformer_weight", 0.5)),
                upscaler=str(req.get("upscaler", "None")),
                upscale_scale=float(req.get("upscale_scale", 1.0)),
                upscale_visibility=float(req.get("upscale_visibility", 0.5)),
                blend_visibility=float(req.get("blend_visibility", 1.0)),
                color_match=bool(req.get("color_match", True)),
                device=str(req.get("device", "cpu")),
            )
            out_path = req["out_path"]
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            tmp = out_path + ".tmp"
            out_pil.save(tmp, "PNG")
            os.replace(tmp, out_path)
            print(json.dumps({"ok": True, "out_path": out_path, **info}), flush=True)
            return
        raise ValueError(f"Unknown op: {op!r}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}), flush=True)
        sys.exit(1)
    finally:
        eng.unload_gfpgan()


if __name__ == "__main__":
    _cli_main()
