"""Multi-path model discovery, deduplication, and non-destructive ComfyUI extra_model_paths.yaml sync."""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import time
from typing import Any

import modelpaths
import platform_compat as PC
from installer import envfile

SKIP_DIRS = {".git", "__pycache__", "venv", ".venv", "node_modules", ".installer_runtime", "$recycle.bin", "system volume information"}
COMFY_SUBDIRS = list(modelpaths.MODEL_SUBDIRS)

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


def model_file_problem(path: str, min_bytes: int = 0, name: str = "") -> str:
    """"" if path can be a model file, else why not. name: the final file name when path is still a .part file."""
    try:
        size = os.path.getsize(path)
        if size < max(1, min_bytes):
            return f"only {size} bytes"
        with open(path, "rb") as f:
            head = f.read(64)
            if head.lstrip().lower().startswith((b"<html", b"<!doctype")):
                return "a web page, not a model"
            if not head.strip(b"\0"):
                return "starts with nothing but zero bytes"
            if not (name or path).lower().endswith(".safetensors"):
                return ""
            # safetensors states its own length: 8 bytes header size, JSON header, then exactly the tensor data
            f.seek(0)
            length = struct.unpack("<Q", f.read(8).ljust(8, b"\0"))[0]
            if not 2 <= length <= min(size - 8, 100_000_000):
                return "not a safetensors file"
            header = json.loads(f.read(length).decode("utf-8"))
        end = max((t["data_offsets"][1] for k, t in header.items() if k != "__metadata__"), default=0)
        if 8 + length + end != size:
            return f"cut off or damaged: {size} bytes instead of {8 + length + end}"
        return ""
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return "unreadable or not a safetensors file"


def _filled(path: str) -> bool:
    try:
        return os.path.getsize(path) > 0            # follows links; a dangling one raises
    except OSError:
        return False


def _snapshot_usable(snap: str, unfinished: bool) -> bool:
    """Every component and every weight shard the snapshot itself announces is there. unfinished: the cache also holds
    a download that never ended. That may be a stale leftover, so it only counts against a snapshot without weights."""
    files = [os.path.join(d, fn) for d, _, names in os.walk(snap) for fn in names]
    if not any(_filled(f) for f in files):
        return False
    try:
        for f in files:
            name = os.path.basename(f)
            if name == "model_index.json":
                with open(f, "r", encoding="utf-8") as fh:
                    parts = json.load(fh)
                for key, value in parts.items():
                    if not key.startswith("_") and isinstance(value, list) and any(value):
                        folder = os.path.join(os.path.dirname(f), key)
                        if not os.path.isdir(folder) or not os.listdir(folder):
                            return False
            elif name.endswith(".index.json"):
                with open(f, "r", encoding="utf-8") as fh:
                    shards = set((json.load(fh).get("weight_map") or {}).values())
                if not all(_filled(os.path.join(os.path.dirname(f), s)) for s in shards):
                    return False
    except (OSError, ValueError, AttributeError, TypeError):
        return False
    weights = (".safetensors", ".bin", ".gguf", ".ckpt", ".pt", ".pth", ".onnx")
    return not unfinished or any(f.lower().endswith(weights) and _filled(f) for f in files)


def _hf_snapshot_complete(repo_dir: str) -> bool:
    try:
        blobs = os.path.join(repo_dir, "blobs")
        unfinished = os.path.isdir(blobs) and any(n.endswith(".incomplete") for n in os.listdir(blobs))
        snaps = os.path.join(repo_dir, "snapshots")
        return any(_snapshot_usable(os.path.join(snaps, s), unfinished) for s in os.listdir(snaps))
    except OSError:
        return False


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
            if _hf_snapshot_complete(cand):
                norm = os.path.normpath(cand)
                if os.path.normcase(norm) not in seen:
                    seen.add(os.path.normcase(norm))
                    matches.append(norm)
    return matches


# files a diffusers snapshot must hold for each part installer/klein_convert.py can turn into a ComfyUI file
CONVERT_PART_FILES = {
    "transformer": os.path.join("transformer", "diffusion_pytorch_model.safetensors"),
    "text_encoder": os.path.join("text_encoder", "model.safetensors.index.json"),
    "vae": os.path.join("vae", "diffusion_pytorch_model.safetensors"),
}


def hf_cache_roots(hf_home: str = "", search_paths: list[str] | None = None) -> list[str]:
    roots = [hf_home] if hf_home else []
    roots += [p for p in (search_paths or []) if isinstance(p, str) and p.strip()]
    roots.append(os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub"))
    return roots


def find_convert_snapshot(spec: dict[str, Any], hf_home: str = "", search_paths: list[str] | None = None) -> str:
    """Snapshot folder of an already downloaded diffusers repo that can be converted into this model's file, or ''."""
    conv = spec.get("convert_from") or {}
    rel = CONVERT_PART_FILES.get(conv.get("part", ""))
    if not rel:
        return ""
    for repo_dir in _find_hf_repo_in_roots(conv.get("hf_repo", ""), hf_cache_roots(hf_home, search_paths)):
        snaps = os.path.join(repo_dir, "snapshots")
        try:
            names = sorted(os.listdir(snaps), key=lambda n: os.path.getmtime(os.path.join(snaps, n)), reverse=True)
        except OSError:
            continue
        for n in names:
            snap = os.path.join(snaps, n)
            if _snapshot_usable(snap, False) and _filled(os.path.join(snap, rel)):
                return snap
    return ""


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
        if not isinstance(p, str):
            return
        raw = p.strip().strip('"').strip("'")
        # "\\" or "." would silently mean a whole drive or the current folder: Windows needs a drive, Linux a leading /
        if not (os.path.splitdrive(raw)[0] if PC.IS_WIN else os.path.isabs(raw)):
            return
        norm = os.path.normpath(os.path.abspath(raw))
        k = os.path.normcase(norm)
        if k not in seen_roots and os.path.isdir(norm):
            seen_roots.add(k)
            ordered_roots.append(norm)

    # User-defined X search paths first (in priority order)
    for sp in search_paths if isinstance(search_paths, list) else []:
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
                        if model_file_problem(fp, min_bytes):
                            continue
                        fk = os.path.normcase(os.path.normpath(fp))
                        if fk not in seen_files:
                            seen_files.add(fk)
                            matches.append({
                                "path": os.path.normpath(fp),
                                "root": root_path,
                                "size_gb": round(sz / (1024 ** 3), 2),
                            })

        found = len(matches) > 0
        if not found and m.get("id") == "gemma3_text_encoder":
            # any Gemma 3 quantisation already in text_encoders does the job: do not push a 12 GB download onto it
            other = modelpaths.gemma_encoders(comfy_dir, search_paths if isinstance(search_paths, list) else [])
            if other:
                found = True
                fp = os.path.join(comfy_dir or "", "models", "text_encoders", other[0])
                matches = [{"path": os.path.normpath(fp) if os.path.isfile(fp) else os.path.join("text_encoders", other[0]),
                            "root": "", "size_gb": 0.0}]
        convert_source = "" if found or not m.get("convert_from") else find_convert_snapshot(
            m, hf_home, search_paths if isinstance(search_paths, list) else [])
        saved = float(m.get("size_gb") or 0.0) if found else 0.0
        total_saved_gb += saved
        results.append({
            **m,
            "found": found,
            "matched_path": matches[0]["path"] if found else "",
            "size_gb_actual": matches[0]["size_gb"] if found else 0.0,
            "duplicates": len(matches) - 1 if len(matches) > 1 else 0,
            "all_matches": matches,
            "convert_source": convert_source,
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
    comfy_models = os.path.normcase(os.path.normpath(os.path.abspath(os.path.join(comfy_dir, "models")))) if comfy_dir else ""
    external_roots: list[str] = []
    seen: set[str] = set()
    for p in search_paths or []:
        if not p:
            continue
        norm = os.path.normpath(os.path.abspath(p.strip().strip('"').strip("'")))
        low = os.path.normcase(norm)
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
        flat = modelpaths.is_flat(root)
        for sub in COMFY_SUBDIRS:
            if flat:
                lines.append(f"    {sub}: .")          # models placed loose in the folder: it serves every category
            elif os.path.isdir(os.path.join(root, sub)):
                lines.append(f"    {sub}: {sub}")
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


def _strip_broken_block(text: str) -> str:
    """Remove what is left of a managed block whose begin or end marker got lost: our sections and stray markers."""
    out, ours = [], False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped in (MARKER_BEGIN, MARKER_END):
            ours = False
            continue
        if re.match(r"reats_video_studio_\d+\s*:", line):
            ours = True
            continue
        if ours and (not stripped or line[0] in " \t"):
            continue
        ours = False
        out.append(line)
    return "\n".join(out)


def sync_extra_model_paths(comfy_dir: str, search_paths: list[str]) -> dict[str, Any]:
    """Non-destructively insert or update the managed block in ComfyUI/extra_model_paths.yaml."""
    if not comfy_dir or not os.path.isdir(comfy_dir):
        return {"ok": False, "skipped": True, "reason": "comfy_dir_missing"}

    yaml_path = os.path.join(comfy_dir, "extra_model_paths.yaml")
    existing_text = ""
    existed = os.path.isfile(yaml_path)
    if existed:
        existing_text = envfile.read_text(yaml_path)
        if "\0" in existing_text:
            raise ValueError(f"{yaml_path} contains binary data; it is left untouched")

    # Strip previous managed block if present
    pattern = re.compile(
        re.escape(MARKER_BEGIN) + r".*?" + re.escape(MARKER_END) + r"\r?\n?",
        re.DOTALL,
    )
    cleaned = _strip_broken_block(pattern.sub("", existing_text)).rstrip()
    block = build_extra_model_paths_block(comfy_dir, search_paths)

    if not block and not existed:
        return {"ok": True, "skipped": True, "path": yaml_path, "reason": "no_external_paths"}
    if not block and cleaned == existing_text.rstrip():
        return {"ok": True, "skipped": True, "path": yaml_path, "reason": "unchanged"}

    new_text = (cleaned + ("\n\n" if cleaned and block else "") + block).lstrip("\n")

    def make_backup(path: str) -> str:
        target = f"{path}.bak.{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, target)
        return target

    # ComfyUI crashes on startup when the file parses to nothing ("'NoneType' object is not iterable"), so drop it instead
    if not any(ln.strip() and not ln.lstrip().startswith("#") for ln in new_text.splitlines()):
        backup = make_backup(yaml_path)
        os.remove(yaml_path)
        return {"ok": True, "skipped": False, "path": yaml_path, "backup": backup, "removed": True}

    backup = envfile.replace_file(yaml_path, new_text, backup=make_backup)
    return {"ok": True, "skipped": False, "path": yaml_path, "backup": backup}
