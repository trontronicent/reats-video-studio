# Ported from Real-ESRGAN (Copyright (c) 2021, Xintao Wang, BSD 3-Clause License) and BasicSR (Apache License 2.0).
# Changes: rewritten without basicsr, with tiled inference. License texts: THIRD_PARTY_NOTICES.md.
"""Standalone zero-dependency RealESRGAN / RRDBNet / SRVGGNetCompact upscaler.

Loads `RealESRGAN_x4plus.pth`, `RealESRGAN_x2plus.pth`, `realesr-general-x4v3.pth`, etc.
with tiled inference so large images never OOM.
"""
from __future__ import annotations

import math
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
import numpy as np


class _ResidualDenseBlock(nn.Module):
    def __init__(self, num_feat: int = 64, num_grow_ch: int = 32):
        super().__init__()
        self.conv1 = nn.Conv2d(num_feat, num_grow_ch, 3, 1, 1)
        self.conv2 = nn.Conv2d(num_feat + num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv3 = nn.Conv2d(num_feat + 2 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv4 = nn.Conv2d(num_feat + 3 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv5 = nn.Conv2d(num_feat + 4 * num_grow_ch, num_feat, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x1 = self.lrelu(self.conv1(x))
        x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
        x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
        x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
        x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
        return x5 * 0.2 + x


class _RRDB(nn.Module):
    def __init__(self, num_feat: int, num_grow_ch: int = 32):
        super().__init__()
        self.rdb1 = _ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb2 = _ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb3 = _ResidualDenseBlock(num_feat, num_grow_ch)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = self.rdb1(x)
        out = self.rdb2(out)
        out = self.rdb3(out)
        return out * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, num_in_ch: int = 3, num_out_ch: int = 3, scale: int = 4, num_feat: int = 64, num_block: int = 23, num_grow_ch: int = 32):
        super().__init__()
        self.scale = scale
        if scale == 2:
            num_in_ch = num_in_ch * 4
        elif scale == 1:
            num_in_ch = num_in_ch * 16
        self.conv_first = nn.Conv2d(num_in_ch, num_feat, 3, 1, 1)
        self.body = nn.Sequential(*[_RRDB(num_feat, num_grow_ch) for _ in range(num_block)])
        self.conv_body = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up1 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up2 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_hr = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_last = nn.Conv2d(num_feat, num_out_ch, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.scale == 2:
            x = F.pixel_unshuffle(x, 2)
        elif self.scale == 1:
            x = F.pixel_unshuffle(x, 4)
        feat = self.conv_first(x)
        body_feat = self.conv_body(self.body(feat))
        feat = feat + body_feat
        feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
        feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
        return self.conv_last(self.lrelu(self.conv_hr(feat)))


class SRVGGNetCompact(nn.Module):
    def __init__(self, num_in_ch: int = 3, num_out_ch: int = 3, num_feat: int = 64, num_conv: int = 32, upscale: int = 4):
        super().__init__()
        self.upscale = upscale
        self.body = nn.ModuleList()
        self.body.append(nn.Conv2d(num_in_ch, num_feat, 3, 1, 1))
        self.body.append(nn.PReLU(num_parameters=num_feat))
        for _ in range(num_conv):
            self.body.append(nn.Conv2d(num_feat, num_feat, 3, 1, 1))
            self.body.append(nn.PReLU(num_parameters=num_feat))
        self.body.append(nn.Conv2d(num_feat, num_out_ch * upscale * upscale, 3, 1, 1))
        self.upsampler = nn.PixelShuffle(upscale)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = x
        for layer in self.body:
            out = layer(out)
        out = self.upsampler(out)
        base = F.interpolate(x, scale_factor=self.upscale, mode="nearest")
        return out + base


def load_upscaler(ckpt_path: str, device: str = "cpu") -> tuple[nn.Module, int]:
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    sd = ckpt.get("params_ema") or ckpt.get("params") or ckpt
    if "body.0.weight" in sd:
        # SRVGGNetCompact (e.g. realesr-general-x4v3)
        num_feat = sd["body.0.weight"].shape[0]
        max_idx = max(int(k.split('.')[1]) for k in sd if k.startswith('body.'))
        last_w = sd[f"body.{max_idx}.weight"]
        scale = int(round(math.sqrt(last_w.shape[0] // 3)))
        num_conv = (max_idx - 2) // 2
        model = SRVGGNetCompact(num_feat=num_feat, num_conv=num_conv, upscale=scale)
        model.load_state_dict(sd, strict=True)
    elif "conv_first.weight" in sd:
        in_ch = sd["conv_first.weight"].shape[1]
        num_feat = sd["conv_first.weight"].shape[0]
        num_block = max(int(k.split(".")[1]) for k in sd if k.startswith("body.")) + 1
        scale = 2 if in_ch == 12 else (1 if in_ch == 48 else 4)
        model = RRDBNet(scale=scale, num_feat=num_feat, num_block=num_block)
        model.load_state_dict(sd, strict=True)
    else:
        raise ValueError(f"Unsupported upscaler checkpoint format: {ckpt_path}")
    model.eval()
    return model.to(device), scale


def upscale_pil(img: Image.Image, ckpt_path: str, target_scale: float = 1.0, visibility: float = 0.5, device: str = "cpu", tile: int = 512) -> Image.Image:
    model, net_scale = load_upscaler(ckpt_path, device=device)
    try:
        rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
        h, w = rgb.shape[:2]
        t_in = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(device)
        # Pad to multiple of 16 for pixel_unshuffle
        pad_h = (16 - h % 16) % 16
        pad_w = (16 - w % 16) % 16
        if pad_h or pad_w:
            t_in = F.pad(t_in, (0, pad_w, 0, pad_h), mode="reflect")
        _, _, ph, pw = t_in.shape

        with torch.inference_mode():
            if ph <= tile and pw <= tile:
                t_out = model(t_in)
            else:
                t_out = torch.zeros((1, 3, ph * net_scale, pw * net_scale), dtype=torch.float32, device=device)
                pad_t = 16
                for y in range(0, ph, tile):
                    for x in range(0, pw, tile):
                        y0, y1 = max(0, y - pad_t), min(ph, y + tile + pad_t)
                        x0, x1 = max(0, x - pad_t), min(pw, x + tile + pad_t)
                        patch = model(t_in[:, :, y0:y1, x0:x1])
                        oy0, oy1 = (y - y0) * net_scale, (min(ph, y + tile) - y0) * net_scale
                        ox0, ox1 = (x - x0) * net_scale, (min(pw, x + tile) - x0) * net_scale
                        t_out[:, :, y * net_scale:min(ph, y + tile) * net_scale, x * net_scale:min(pw, x + tile) * net_scale] = patch[:, :, oy0:oy1, ox0:ox1]

        t_out = t_out[:, :, :h * net_scale, :w * net_scale]
        out_arr = (t_out.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0).astype(np.uint8)
        up_pil = Image.fromarray(out_arr)
        s = float(target_scale)
        if abs(s - 1.0) < 1e-3:
            up_pil = up_pil.resize((w, h), Image.LANCZOS)
            v = max(0.0, min(1.0, float(visibility)))
            return Image.blend(img.convert("RGB"), up_pil, v)
        new_w, new_h = max(1, round(w * s)), max(1, round(h * s))
        if up_pil.size != (new_w, new_h):
            up_pil = up_pil.resize((new_w, new_h), Image.LANCZOS)
        return up_pil
    finally:
        model.to("cpu")
        del model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
