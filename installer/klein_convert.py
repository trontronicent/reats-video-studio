"""Turn an existing diffusers snapshot of black-forest-labs/FLUX.2-klein-4B into the ComfyUI files the Image Studio
loads, without downloading anything:

  transformer   -> diffusion_models/flux-2-klein-4b.safetensors  (diffusers keys mapped back to BFL/Comfy keys)
  text_encoder  -> text_encoders/qwen_3_4b.safetensors           (the two HF shards merged, keys unchanged)
  vae           -> vae/flux2-vae.safetensors                     (copied; ComfyUI converts diffusers VAE keys itself)

Run with the studio venv's Python (torch, safetensors) and the ComfyUI folder, whose comfy.utils holds the key map:
  python klein_convert.py --comfy <ComfyUI> --snapshot <snapshot dir> --out <models dir> [--part all|transformer|text_encoder|vae]
Every file is written to <name>.tmp first and renamed when complete, so a cancelled run never leaves a file that
looks finished. Prints one JSON line per written file and exits 0 on success.
"""
import argparse
import json
import os
import shutil
import struct
import sys

OUT_NAMES = {
    "transformer": ("diffusion_models", "flux-2-klein-4b.safetensors"),
    "text_encoder": ("text_encoders", "qwen_3_4b.safetensors"),
    "vae": ("vae", "flux2-vae.safetensors"),
}

# diffusers names that comfy.utils.flux_to_diffusers does not cover (Flux2 modulation and time embedder)
EXTRA_KEYS = {
    "double_stream_modulation_img.linear.weight": "double_stream_modulation_img.lin.weight",
    "double_stream_modulation_txt.linear.weight": "double_stream_modulation_txt.lin.weight",
    "single_stream_modulation.linear.weight": "single_stream_modulation.lin.weight",
    "time_guidance_embed.timestep_embedder.linear_1.weight": "time_in.in_layer.weight",
    "time_guidance_embed.timestep_embedder.linear_2.weight": "time_in.out_layer.weight",
    "time_guidance_embed.guidance_embedder.linear_1.weight": "guidance_in.in_layer.weight",
    "time_guidance_embed.guidance_embedder.linear_2.weight": "guidance_in.out_layer.weight",
}


def header(path):
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        h = json.loads(f.read(n))
    h.pop("__metadata__", None)
    return h


def count_blocks(keys, pattern):
    i = 0
    while any(k.startswith(pattern.format(i)) for k in keys):
        i += 1
    return i


def build_map(keys, hidden):
    import comfy.utils
    depth = count_blocks(keys, "transformer_blocks.{}.")
    single = count_blocks(keys, "single_transformer_blocks.{}.")
    m = comfy.utils.flux_to_diffusers({"depth": depth, "depth_single_blocks": single, "hidden_size": hidden})
    m.update(EXTRA_KEYS)
    return m


def convert_transformer_sd(keys, get_tensor, key_map):
    """diffusers state dict -> Comfy state dict. Split q/k/v (and fused MLP) parts are concatenated in offset order."""
    import torch
    unmapped = [k for k in keys if k not in key_map]
    if unmapped:
        raise ValueError("unmapped transformer keys: %s" % unmapped[:10])
    out, parts = {}, {}
    for k in keys:
        t = key_map[k]
        w = get_tensor(k)
        if isinstance(t, str):
            out[t] = w
            continue
        name, off = t[0], t[1]
        fun = t[2] if len(t) > 2 else (lambda a: a)
        if off is None:
            out[name] = fun(w)
        else:
            parts.setdefault(name, []).append((off[1], off[0], w))
    for name, lst in parts.items():
        lst.sort(key=lambda x: x[0])
        out[name] = torch.cat([x[2] for x in lst], dim=lst[0][1])
    return out


def _atomic_save(sd, dst):
    from safetensors.torch import save_file
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp"
    save_file({k: v.contiguous() for k, v in sd.items()}, tmp)
    os.replace(tmp, dst)


def convert_transformer(snapshot, dst):
    from safetensors import safe_open
    src = os.path.join(snapshot, "transformer", "diffusion_pytorch_model.safetensors")
    h = header(src)
    keys = list(h)
    key_map = build_map(keys, h["x_embedder.weight"]["shape"][0])
    with safe_open(src, "pt") as f:
        sd = convert_transformer_sd(keys, f.get_tensor, key_map)
    _atomic_save(sd, dst)
    return len(sd)


def merge_text_encoder(snapshot, dst):
    from safetensors import safe_open
    te = os.path.join(snapshot, "text_encoder")
    with open(os.path.join(te, "model.safetensors.index.json"), encoding="utf-8") as f:
        shards = sorted(set(json.load(f)["weight_map"].values()))
    sd = {}
    for shard in shards:
        with safe_open(os.path.join(te, shard), "pt") as f:
            for k in f.keys():
                sd[k] = f.get_tensor(k)
    _atomic_save(sd, dst)
    return len(sd)


def copy_vae(snapshot, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".tmp"
    shutil.copyfile(os.path.join(snapshot, "vae", "diffusion_pytorch_model.safetensors"), tmp)
    os.replace(tmp, dst)
    return 1


def snapshot_parts(snapshot):
    """Which parts this snapshot folder can provide."""
    return {
        "transformer": os.path.isfile(os.path.join(snapshot, "transformer", "diffusion_pytorch_model.safetensors")),
        "text_encoder": os.path.isfile(os.path.join(snapshot, "text_encoder", "model.safetensors.index.json")),
        "vae": os.path.isfile(os.path.join(snapshot, "vae", "diffusion_pytorch_model.safetensors")),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--comfy", required=True)
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--part", default="all", choices=["all", *OUT_NAMES])
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.abspath(a.comfy))
    have = snapshot_parts(a.snapshot)
    todo = list(OUT_NAMES) if a.part == "all" else [a.part]
    funcs = {"transformer": convert_transformer, "text_encoder": merge_text_encoder, "vae": copy_vae}
    for part in todo:
        if not have[part]:
            raise SystemExit("snapshot has no %s: %s" % (part, a.snapshot))
        sub, name = OUT_NAMES[part]
        dst = os.path.join(a.out, sub, name)
        n = funcs[part](a.snapshot, dst)
        print(json.dumps({"part": part, "file": dst, "tensors": n}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
