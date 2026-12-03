"""Where ComfyUI finds its models: <ComfyUI>/models, the installer's MODEL_SEARCH_PATHS and extra_model_paths.yaml.

Stdlib only (PyYAML is used when present), shared by the studio and the installer."""
from __future__ import annotations

import os

MODEL_EXTS = (".safetensors", ".ckpt", ".gguf", ".pt")
ALIASES = {"text_encoders": ("text_encoders", "clip"), "diffusion_models": ("diffusion_models", "unet")}
MAX_DEPTH = 4


def _yaml_roots(comfy_dir: str, subs: tuple[str, ...]) -> list[str]:
    path = os.path.join(comfy_dir, "extra_model_paths.yaml")
    if not comfy_dir or not os.path.isfile(path):
        return []
    try:
        import yaml
        with open(path, "r", encoding="utf-8-sig") as f:
            conf = yaml.safe_load(f) or {}
        out = []
        for section in conf.values():
            if not isinstance(section, dict):
                continue
            base = os.path.expandvars(os.path.expanduser(str(section.get("base_path") or "")))
            if base and not os.path.isabs(base):
                base = os.path.join(comfy_dir, base)
            for sub in subs:
                for line in str(section.get(sub) or "").split("\n"):
                    if line.strip():
                        out.append(os.path.join(base or comfy_dir, line.strip()))
        return out
    except Exception:
        return []


def roots(category: str, comfy_dir: str, search_paths: list[str] | None = None) -> list[str]:
    """Existing folders that hold models of this category, in priority order."""
    subs = ALIASES.get(category, (category,))
    cands = [os.path.join(comfy_dir, "models", s) for s in subs] if comfy_dir else []
    for sp in search_paths or []:
        for s in subs:
            # same rule as the installer's extra_model_paths.yaml block: a folder without that subfolder is used flat
            d = os.path.join(sp, s)
            cands.append(d if os.path.isdir(d) else sp)
    cands += _yaml_roots(comfy_dir, subs)
    out, seen = [], set()
    for c in cands:
        k = os.path.normcase(os.path.normpath(c))
        if k not in seen and os.path.isdir(c):
            seen.add(k)
            out.append(os.path.normpath(c))
    return out


def list_models(category: str, comfy_dir: str, search_paths: list[str] | None = None) -> list[str]:
    """File names relative to their root, the way ComfyUI lists them (subfolders included)."""
    found = set()
    for root in roots(category, comfy_dir, search_paths):
        base = root.rstrip("\\/").count(os.sep)
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and dirpath.count(os.sep) - base < MAX_DEPTH]
            for fn in files:
                if fn.lower().endswith(MODEL_EXTS):
                    found.add(os.path.relpath(os.path.join(dirpath, fn), root))
    return sorted(found, key=str.lower)


def is_gemma(name: str) -> bool:
    return "gemma" in os.path.basename(str(name or "")).lower()


def gemma_encoders(comfy_dir: str, search_paths: list[str] | None = None) -> list[str]:
    return [n for n in list_models("text_encoders", comfy_dir, search_paths) if is_gemma(n)]
