"""Where ComfyUI finds its models: <ComfyUI>/models, the installer's MODEL_SEARCH_PATHS and extra_model_paths.yaml.

Stdlib only (PyYAML is used when present), shared by the studio and the installer."""
from __future__ import annotations

import os

MODEL_EXTS = (".safetensors", ".ckpt", ".gguf", ".pt")
ALIASES = {"text_encoders": ("text_encoders", "clip"), "diffusion_models": ("diffusion_models", "unet")}
MAX_DEPTH = 4
# the model folders the installer maps from a search path into extra_model_paths.yaml
MODEL_SUBDIRS = ("checkpoints", "text_encoders", "clip", "latent_upscale_models", "loras", "vae", "diffusion_models", "unet",
                 "upscale_models", "SEEDVR2")


def is_flat(folder: str) -> bool:
    """A search path without any model subfolder holds its models loose: it then stands for every model category.
    One with subfolders is used only through them, or every file would be listed a second time under its
    subfolder name (ComfyUI walks the folders recursively)."""
    return not any(os.path.isdir(os.path.join(folder, s)) for s in MODEL_SUBDIRS)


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
        # same rule as the installer's extra_model_paths.yaml block: subfolders if there are any, else the folder itself
        if is_flat(sp):
            cands.append(sp)
        else:
            cands += [os.path.join(sp, s) for s in subs]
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


def model_copies(category: str, comfy_dir: str, search_paths: list[str] | None = None) -> list[list[str]]:
    """Per name list_models gives: the full paths of every copy, in the order ComfyUI searches its folders.
    ComfyUI loads the first one; the others are shadowed by it."""
    folders = roots(category, comfy_dir, search_paths)
    out = []
    for name in list_models(category, comfy_dir, search_paths):
        copies = [p for p in (os.path.join(r, name) for r in folders) if os.path.isfile(p)]
        if copies:
            out.append(copies)
    return out


def model_files(category: str, comfy_dir: str, search_paths: list[str] | None = None) -> list[str]:
    """Full path of the copy ComfyUI loads, per name list_models gives."""
    return [copies[0] for copies in model_copies(category, comfy_dir, search_paths)]


def is_gemma(name: str) -> bool:
    return "gemma" in os.path.basename(str(name or "")).lower()


def gemma_encoders(comfy_dir: str, search_paths: list[str] | None = None) -> list[str]:
    return [n for n in list_models("text_encoders", comfy_dir, search_paths) if is_gemma(n)]
