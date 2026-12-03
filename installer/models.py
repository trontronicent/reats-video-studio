"""Multi-path model discovery, deduplication, and non-destructive ComfyUI extra_model_paths.yaml sync."""
from __future__ import annotations

import os
import re
import shutil
import time
from typing import Any

SKIP_DIRS = {".git", "__pycache__", "venv", ".venv", "node_modules", ".installer_runtime", "$recycle.bin", "system volume information"}
COMFY_SUBDIRS = [
    "checkpoints",
    "text_encoders",
    "clip",
    "latent_upscale_models",
    "loras",
    "vae",
    "diffusion_models",
    "unet",
    "upscale_models",
    "SEEDVR2",
]

MARKER_BEGIN = "# >>> REATS_VIDEO_STUDIO_BEGIN (managed by Reat's Video Studio Installer)"
MARKER_END = "# <<< REATS_VIDEO_STUDIO_END"


def _walk_files(root: str, target_names_lower: set[str], max_depth: int = 5) -> dict[str, list[tuple[str, int]]]:
    """Find matching filenames under root (case-insensitive), skipping temp/partial files."""
    hits: dict[str, list[tuple[str, int]]] = {}
    if not root or not os.path.isdir(root):
        return hits
    root_norm = os.path.normpath(root)
    base_depth = root_norm.count(os.sep)

    for dirpath, dirnames, filenames in os.walk(root_norm):
        depth = dirpath.count(os.sep) - base_depth
        # Prune irrelevant / deep directories in place
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in SKIP_DIRS and depth < max_depth
        ]
        for fn in filenames:
            low = fn.lower()
            if low.endswith((".part", ".tmp", ".incomplete")):
                continue
            if low in target_names_lower:
                fp = os.path.join(dirpath, fn)
                try:
                    sz = os.path.getsize(fp)
                except OSError:
                    continue
                hits.setdefault(low, []).append((fp, sz))
    return hits


def _find_hf_repo_in_roots(repo_id: str, roots: list[str]) -> list[str]:
    if not repo_id:
        return []
    sub = "models--" + repo_id.replace("/", "--")
    matches: list[str] = []
    seen: set[str] = set()
    for r in roots:
        if not r or not os.path.isdir(r):
            continue
        for cand in (os.path.join(r, sub), os.path.join(r, "hub", sub)):
            snaps = os.path.join(cand, "snapshots")
            try:
                if os.path.isdir(snaps) and any(os.scandir(snaps)):
                    norm = os.path.normpath(cand)
                    if norm.lower() not in seen:
                        seen.add(norm.lower())
                        matches.append(norm)
            except OSError:
                pass
    return matches


def scan_models(
    search_paths: list[str],
    comfy_dir: str,
    hf_home: str,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """Scan all search paths (ordered by priority) + ComfyUI models + HF cache for compatible models."""
    ordered_roots: list[str] = []
    seen_roots: set[str] = set()

    def _add_root(p: str) -> None:
        if not p:
            return
        norm = os.path.normpath(os.path.abspath(p.strip().strip('"').strip("'")))
        k = norm.lower()
        if k not in seen_roots and os.path.isdir(norm):
            seen_roots.add(k)
            ordered_roots.append(norm)

    # User-defined X search paths first (in priority order)
    for sp in search_paths or []:
        _add_root(sp)
    # ComfyUI's own models folder
    if comfy_dir:
        _add_root(os.path.join(comfy_dir, "models"))
    # Video Studio local models & standard InsightFace user cache (for FaceSwap/CodeFormer/GFPGAN)
    studio_models = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
    _add_root(studio_models)
    _add_root(os.path.join(os.path.expanduser("~"), ".insightface", "models"))
    # HF cache roots
    hf_roots: list[str] = list(ordered_roots)
    if hf_home:
        _add_root(hf_home)
        hf_roots.insert(0, os.path.normpath(hf_home))
    default_hf = os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")
    if os.path.isdir(default_hf):
        hf_roots.append(os.path.normpath(default_hf))

    models_spec = manifest.get("models") or []
    target_names_lower = {
        fn.lower()
        for m in models_spec
        for fn in (m.get("filenames") or [])
    }

    # Walk each root once
    per_root_hits: list[tuple[str, dict[str, list[tuple[str, int]]]]] = []
    for r in ordered_roots:
        per_root_hits.append((r, _walk_files(r, target_names_lower)))

    results = []
    total_saved_gb = 0.0
    for m in models_spec:
        min_bytes = int(m.get("min_bytes") or 1024)
        matches: list[dict[str, Any]] = []

        if m.get("storage") == "hf_cache":
            for mp in _find_hf_repo_in_roots(m.get("hf_repo", ""), hf_roots):
                matches.append({"path": mp, "size_gb": float(m.get("size_gb") or 0.0)})
        else:
            seen_files: set[str] = set()
            for root_path, hit_map in per_root_hits:
                for fn in m.get("filenames") or []:
                    for fp, sz in hit_map.get(fn.lower(), []):
                        if sz < min_bytes:
                            continue
                        fk = os.path.normpath(fp).lower()
                        if fk not in seen_files:
                            seen_files.add(fk)
                            matches.append({
                                "path": os.path.normpath(fp),
                                "root": root_path,
                                "size_gb": round(sz / (1024 ** 3), 2),
                            })

        found = len(matches) > 0
        saved = float(m.get("size_gb") or 0.0) if found else 0.0
        total_saved_gb += saved
        results.append({
            **m,
            "found": found,
            "matched_path": matches[0]["path"] if found else "",
            "size_gb_actual": matches[0]["size_gb"] if found else 0.0,
            "duplicates": len(matches) - 1 if len(matches) > 1 else 0,
            "all_matches": matches,
        })

    return {
        "scanned_roots": ordered_roots,
        "models": results,
        "found_count": sum(1 for r in results if r["found"]),
        "total_count": len(results),
        "saved_gb": round(total_saved_gb, 1),
    }


def _yaml_quote(p: str) -> str:
    # Forward slashes in ComfyUI extra_model_paths.yaml avoid YAML backslash escape issues on Windows
    clean = p.replace("\\", "/")
    return f'"{clean}"' if any(c in clean for c in (" ", ":", "#", "'", '"')) else clean


def build_extra_model_paths_block(comfy_dir: str, search_paths: list[str]) -> str:
    """Build the managed YAML section for ComfyUI's extra_model_paths.yaml."""
    comfy_models = os.path.normpath(os.path.abspath(os.path.join(comfy_dir, "models"))).lower() if comfy_dir else ""
    external_roots: list[str] = []
    seen: set[str] = set()
    for p in search_paths or []:
        if not p:
            continue
        norm = os.path.normpath(os.path.abspath(p.strip().strip('"').strip("'")))
        low = norm.lower()
        if low == comfy_models or low in seen or not os.path.isdir(norm):
            continue
        seen.add(low)
        external_roots.append(norm)

    if not external_roots:
        return ""

    lines = [MARKER_BEGIN]
    for idx, root in enumerate(external_roots, start=1):
        lines.append(f"reats_video_studio_{idx}:")
        lines.append(f"    base_path: {_yaml_quote(root)}")
        for sub in COMFY_SUBDIRS:
            sub_dir = os.path.join(root, sub)
            if os.path.isdir(sub_dir):
                lines.append(f"    {sub}: {sub}")
            else:
                # Also allow flat model folders (models placed directly in root)
                lines.append(f"    {sub}: .")
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


def sync_extra_model_paths(comfy_dir: str, search_paths: list[str]) -> dict[str, Any]:
    """Non-destructively insert or update the managed block in ComfyUI/extra_model_paths.yaml."""
    if not comfy_dir or not os.path.isdir(comfy_dir):
        return {"ok": False, "skipped": True, "reason": "comfy_dir_missing"}

    yaml_path = os.path.join(comfy_dir, "extra_model_paths.yaml")
    existing_text = ""
    existed = os.path.isfile(yaml_path)
    if existed:
        with open(yaml_path, "r", encoding="utf-8-sig", errors="replace") as f:
            existing_text = f.read()

    # Strip previous managed block if present
    pattern = re.compile(
        re.escape(MARKER_BEGIN) + r".*?" + re.escape(MARKER_END) + r"\r?\n?",
        re.DOTALL,
    )
    cleaned = pattern.sub("", existing_text).rstrip()
    block = build_extra_model_paths_block(comfy_dir, search_paths)

    if not block and not existed:
        return {"ok": True, "skipped": True, "path": yaml_path, "reason": "no_external_paths"}
    if not block and cleaned == existing_text.rstrip():
        return {"ok": True, "skipped": True, "path": yaml_path, "reason": "unchanged"}

    new_text = (cleaned + ("\n\n" if cleaned and block else "") + block).lstrip("\n")
    backup = ""
    if existed:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = f"{yaml_path}.bak.{stamp}"
        shutil.copy2(yaml_path, backup)

    # ComfyUI crashes on startup when the file parses to nothing ("'NoneType' object is not iterable"), so drop it instead
    if not any(ln.strip() and not ln.lstrip().startswith("#") for ln in new_text.splitlines()):
        os.remove(yaml_path)
        return {"ok": True, "skipped": False, "path": yaml_path, "backup": backup, "removed": True}

    tmp = f"{yaml_path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, yaml_path)
    return {"ok": True, "skipped": False, "path": yaml_path, "backup": backup}
