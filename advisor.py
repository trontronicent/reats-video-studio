"""LTX-2.3 VRAM & RAM Advisor: computes ideal image sizes, video lengths, VAE tile sizes,
and safety assessments based on LTX-2.3 preferences (/32 or /64 grid, 8n+1 frames, 24 fps)
and live GPU VRAM + system RAM availability.

Calibrated to real RTX 4090 (24 GB VRAM) / 64 GB RAM measurements for ltx-2.3-22b-distilled-fp8:
  - 768x448  warm: 20 s ok (51.0 GiB RAM peak)
  - 960x544  warm: 20 s ok (60.9 GiB RAM peak)
  - 1280x704 warm: 16 s ok (60.9 GiB RAM peak), 18 s hits 63.8 GiB RAM guard
  - Cold start spikes ~55-60 GiB RAM on the very first job; shorter first clip recommended.
"""
import math

import common as C
import tester

ASPECTS = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "1:1": (1, 1),
    "4:3": (4, 3),
    "3:4": (3, 4),
    "21:9": (21, 9),
    "9:21": (9, 21),
}

# Target pixel budgets (long side for 16:9 equivalent) for LTX-2.3
TIERS = [
    {"id": "fast", "mp": 0.345, "upscale": False, "ideal_s": 8.0, "max_s_cap": 20.0},
    {"id": "balanced", "mp": 0.525, "upscale": False, "ideal_s": 6.0, "max_s_cap": 20.0},
    {"id": "hd", "mp": 0.905, "upscale": False, "ideal_s": 5.0, "max_s_cap": 16.0},
    {"id": "fhd_up", "mp": 2.089, "upscale": True, "ideal_s": 4.0, "max_s_cap": 8.0},
]
UNKNOWN_GPU_VRAM = 8.0      # GiB assumed when nvidia-smi cannot be read (the minimum the installer supports)


def snap(val, q):
    return max(q, int(round(val / float(q))) * q)


def dims_for_aspect(aspect, target_mp, upscale=False):
    """Compute exact LTX-compliant (width, height) for an aspect ratio and megapixel budget."""
    a, b = ASPECTS.get(aspect, (16, 9))
    q = 64 if upscale else 32
    px = target_mp * 1e6
    h = math.sqrt(px * b / a)
    w = h * a / b
    return snap(w, q), snap(h, q)


def snap_frames(sec, fps=24):
    n = max(1, int(round(sec * fps / 8.0)))
    return 8 * n + 1


def floor_frames(sec, fps=24):
    n = max(1, int(math.floor(sec * fps / 8.0)))
    return 8 * n + 1


def estimate_ram_peak_gb(w, h, frames, upscale=False, warm=True):
    """Empirical RAM peak model (GiB) calibrated to LTX-2.3 distilled-fp8 measurements.
    Base ComfyUI + LTX-2.3 streamed weights ≈ 36 GiB warm (≈ 46 GiB cold first job),
    plus ~0.072 GiB per (MP * frames) for latent/activation buffers.
    With 2-stage upscale, stage 1 runs at 1/4 pixels and stage 2 runs only 3-4 steps (~0.62x peak)."""
    work = (w * h / 1e6) * frames
    factor = 0.62 if upscale else 1.0
    base = 35.5 if warm else 45.5
    return round(base + 0.073 * work * factor, 1)


def recommended_tile_size(eff_vram_gb):
    if eff_vram_gb >= 18.0:
        return 768
    if eff_vram_gb >= 12.0:
        return 512
    return 384


def _max_safe_seconds(w, h, fps, upscale, ram_budget_gb, eff_vram_gb, warm, cap_s):
    """Find the longest 8n+1 duration (in seconds) that stays within RAM and VRAM headroom."""
    # VRAM scale: if another app occupies a lot of VRAM (e.g. only 10-14 GiB free), shorten max length
    vram_factor = 1.0 if eff_vram_gb >= 18.0 else (0.7 if eff_vram_gb >= 13.0 else (0.45 if eff_vram_gb >= 9.0 else 0.25))
    vram_cap = max(2.0, cap_s * vram_factor)
    best_s = 2.0
    for sec_x2 in range(4, int(min(cap_s, vram_cap) * 2) + 1):
        s = sec_x2 / 2.0
        f = snap_frames(s, fps)
        est = estimate_ram_peak_gb(w, h, f, upscale=upscale, warm=warm)
        if est <= ram_budget_gb:
            best_s = s
        else:
            break
    # Snap down to exact 8n+1 frame duration
    f = floor_frames(best_s, fps)
    return round(f / float(fps), 1), f


def recommend(aspect="16:9", fps=24, current=None):
    """Compute live LTX-2.3 size/length recommendations + assessment of current form settings."""
    if aspect not in ASPECTS:
        aspect = "16:9"
    fps = max(8, min(60, int(fps or 24)))
    res = C.current_resources()
    warm = bool(res["comfy_alive"])

    # Effective VRAM available to LTX:
    # If ComfyUI is already running, it owns the GPU VRAM itself; only subtract non-ComfyUI overhead if offline.
    external_vram = 0.0 if warm else max(0.0, res["vram_used"] - 1.5)
    eff_vram = round(max(4.0, res["vram_total"] - external_vram), 1)
    if not res.get("gpu_ok", True):
        eff_vram = min(eff_vram, UNKNOWN_GPU_VRAM)      # GPU not readable: plan for a small card, not a placeholder

    # Effective RAM budget for LTX peak:
    # Total RAM minus non-ComfyUI OS/app usage minus 2.0 GiB safety margin.
    non_comfy_ram = max(0.0, res["ram_used"] - (res["comfy_rss"] if warm else 0.0))
    ram_budget = round(max(16.0, res["ram_total"] - non_comfy_ram - 2.0), 1)
    # Since estimate_ram_peak_gb models total system RAM peak (including ~20 GiB baseline),
    # adjust budget relative to baseline 20 GiB OS usage:
    os_delta = non_comfy_ram - 20.0
    eff_ram_ceiling = round(res["ram_total"] - 2.0 - max(0.0, os_delta), 1)

    tile_rec = recommended_tile_size(eff_vram)

    presets = []
    for tr in TIERS:
        w, h = dims_for_aspect(aspect, tr["mp"], upscale=tr["upscale"])
        max_s, max_f = _max_safe_seconds(w, h, fps, tr["upscale"], eff_ram_ceiling, eff_vram, warm, tr["max_s_cap"])
        if not tr["upscale"]:
            cap_f = tester.safe_max_frames(w, h)
            if cap_f is not None and cap_f < max_f:
                max_f = max(9, ((cap_f - 1) // 8) * 8 + 1)
                max_s = round(max_f / float(fps), 1)
        ideal_s = min(tr["ideal_s"], max_s)
        ideal_f = snap_frames(ideal_s, fps)
        ideal_s = round(ideal_f / float(fps), 1)
        est_ram = estimate_ram_peak_gb(w, h, ideal_f, upscale=tr["upscale"], warm=warm)

        if eff_vram < 10.0 and tr["id"] in ("hd", "fhd_up"):
            status = "risky"
        elif est_ram > eff_ram_ceiling or max_s < 3.0:
            status = "risky"
        elif est_ram > eff_ram_ceiling - 5.0 or (eff_vram < 15.0 and tr["id"] in ("hd", "fhd_up")):
            status = "tight"
        else:
            status = "ok"
        if not tr["upscale"]:
            ta = tester.assess_target(w, h, ideal_f, eff_ram_ceiling, eff_vram)
            if ta["risk"] == "risky":
                status = "risky"
            elif ta["risk"] == "tight" and status == "ok":
                status = "tight"

        presets.append({
            "id": tr["id"],
            "width": w,
            "height": h,
            "mp": round(w * h / 1e6, 2),
            "upscale": tr["upscale"],
            "ideal_sec": ideal_s,
            "ideal_frames": ideal_f,
            "max_sec": max_s,
            "max_frames": max_f,
            "est_ram_gb": est_ram,
            "tile_size": tile_rec,
            "status": status,
            "recommended": False,
        })

    # Pick the best recommended tier for current live hardware state
    preferred_order = ["hd", "balanced", "fast"] if (eff_vram >= 18.0 and eff_ram_ceiling >= 56.0 and warm) else (
        ["balanced", "fast", "hd"] if (eff_vram >= 13.0 and eff_ram_ceiling >= 48.0) else ["fast", "balanced"]
    )
    chosen = None
    for pid in preferred_order:
        cand = next((p for p in presets if p["id"] == pid and p["status"] == "ok"), None)
        if cand:
            chosen = cand
            break
    if chosen is None:
        chosen = presets[0]
    chosen["recommended"] = True

    # Live assessment of current Create settings (optional)
    assess = None
    if isinstance(current, dict) and current.get("width") and current.get("height"):
        cw, ch = int(current["width"]), int(current["height"])
        cfps = max(8, int(current.get("fps") or fps))
        cframes = int(current.get("frames") or snap_frames(float(current.get("seconds") or 5.0), cfps))
        cup = bool(current.get("upscale"))
        cest = estimate_ram_peak_gb(cw, ch, cframes, upscale=cup, warm=warm)
        reasons = []
        if not warm and (cw * ch * cframes) > (1280 * 704 * 145):
            reasons.append("adv.reason_cold")
        if eff_vram < 14.0:
            reasons.append("adv.reason_vram_low")
        if cest > eff_ram_ceiling:
            risk = "risky"
            reasons.append("adv.reason_ram_high")
        elif cest > eff_ram_ceiling - 5.0 or (eff_vram < 14.0 and cw * ch >= 900000):
            risk = "tight"
            if "adv.reason_vram_low" not in reasons:
                reasons.append("adv.reason_ram_tight")
        else:
            risk = "ok"
        if not cup:
            ta = tester.assess_target(cw, ch, cframes, eff_ram_ceiling, eff_vram)
            if ta["risk"] == "risky":
                risk = "risky"
            elif ta["risk"] == "tight" and risk == "ok":
                risk = "tight"
            for rsn in ta["reasons"]:
                if rsn not in reasons:
                    reasons.append(rsn)
        assess = {
            "risk": risk,
            "est_ram_gb": cest,
            "ram_ceiling_gb": eff_ram_ceiling,
            "tile_size_rec": tile_rec,
            "reasons": reasons,
        }

    return {
        "aspect": aspect,
        "fps": fps,
        "resources": {
            **res,
            "eff_vram_gb": eff_vram,
            "ram_budget_gb": ram_budget,
            "ram_ceiling_gb": eff_ram_ceiling,
            "warm": warm,
            "tile_size_rec": tile_rec,
        },
        "presets": presets,
        "recommended": chosen,
        "assessment": assess,
    }
