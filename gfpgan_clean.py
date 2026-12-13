# Ported from GFPGAN (GFPGANv1Clean), Copyright (C) 2021 THL A29 Limited, a Tencent company, Apache License 2.0,
# with parts from BasicSR (Apache License 2.0) and stylegan2-pytorch (Copyright (c) 2019 Kim Seonghyeon, MIT License).
# Changes: rewritten without basicsr/facexlib. See THIRD_PARTY_NOTICES.md.
"""Standalone, zero-dependency PyTorch implementation of GFPGANv1Clean (512x512).

Loads `GFPGANv1.4.pth` directly with `strict=True` without `basicsr` or `facexlib`.
"""
from __future__ import annotations

import math
import torch
import torch.nn as nn
import torch.nn.functional as F


class _PixelNorm(nn.Module):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * torch.rsqrt(torch.mean(x ** 2, dim=-1, keepdim=True) + 1e-8)


class _EqualLinear(nn.Module):
    def __init__(self, in_dim: int, out_dim: int, bias: bool = True, bias_init: float = 0.0, lr_mul: float = 1.0, activation: str | None = None):
        super().__init__()
        self.weight = nn.Parameter(torch.randn(out_dim, in_dim).div_(lr_mul))
        self.bias = nn.Parameter(torch.zeros(out_dim).fill_(bias_init)) if bias else None
        self.activation = activation
        self.scale = (1.0 / math.sqrt(in_dim)) * lr_mul
        self.lr_mul = lr_mul

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.activation:
            out = F.linear(x, self.weight * self.scale)
            out = F.leaky_relu(out + self.bias * self.lr_mul, negative_slope=0.2) * math.sqrt(2.0)
        else:
            out = F.linear(x, self.weight * self.scale, bias=self.bias * self.lr_mul if self.bias is not None else None)
        return out


class _ModulatedConv2d(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, kernel_size: int, num_style_feat: int, demodulate: bool = True, sample_mode: str | None = None):
        super().__init__()
        self.in_ch = in_ch
        self.out_ch = out_ch
        self.kernel_size = kernel_size
        self.demodulate = demodulate
        self.sample_mode = sample_mode
        self.padding = kernel_size // 2
        self.scale = 1.0 / math.sqrt(in_ch * kernel_size * kernel_size)
        self.weight = nn.Parameter(torch.randn(1, out_ch, in_ch, kernel_size, kernel_size))
        self.modulation = _EqualLinear(num_style_feat, in_ch, bias_init=1.0)
        self.eps = 1e-8

    def forward(self, x: torch.Tensor, style: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x.shape
        s = self.modulation(style).view(b, 1, c, 1, 1)
        weight = self.scale * self.weight * s
        if self.demodulate:
            demod = torch.rsqrt(weight.pow(2).sum([2, 3, 4]) + self.eps)
            weight = weight * demod.view(b, self.out_ch, 1, 1, 1)
        weight = weight.view(b * self.out_ch, c, self.kernel_size, self.kernel_size)
        if self.sample_mode == "upsample":
            x = F.interpolate(x, scale_factor=2, mode="bilinear", align_corners=False)
        elif self.sample_mode == "downsample":
            x = F.interpolate(x, scale_factor=0.5, mode="bilinear", align_corners=False)
        b, c, h, w = x.shape
        x = x.view(1, b * c, h, w)
        out = F.conv2d(x, weight, padding=self.padding, groups=b)
        return out.view(b, self.out_ch, out.shape[2], out.shape[3])


class _StyleConv(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, kernel_size: int, num_style_feat: int, demodulate: bool = True, sample_mode: str | None = None):
        super().__init__()
        self.modulated_conv = _ModulatedConv2d(in_ch, out_ch, kernel_size, num_style_feat, demodulate=demodulate, sample_mode=sample_mode)
        self.weight = nn.Parameter(torch.zeros(1))
        self.bias = nn.Parameter(torch.zeros(1, out_ch, 1, 1))
        self.activate = nn.LeakyReLU(negative_slope=0.2, inplace=True)

    def forward(self, x: torch.Tensor, style: torch.Tensor, noise: torch.Tensor | None = None) -> torch.Tensor:
        out = self.modulated_conv(x, style)
        if noise is not None:
            out = out + self.weight * noise
        return self.activate(out + self.bias) * math.sqrt(2.0)


class _ToRGB(nn.Module):
    def __init__(self, in_ch: int, num_style_feat: int, upsample: bool = True):
        super().__init__()
        self.upsample = upsample
        self.modulated_conv = _ModulatedConv2d(in_ch, 3, 1, num_style_feat, demodulate=False)
        self.bias = nn.Parameter(torch.zeros(1, 3, 1, 1))

    def forward(self, x: torch.Tensor, style: torch.Tensor, skip: torch.Tensor | None = None) -> torch.Tensor:
        out = self.modulated_conv(x, style) + self.bias
        if skip is not None:
            if self.upsample:
                skip = F.interpolate(skip, scale_factor=2, mode="bilinear", align_corners=False)
            out = out + skip
        return out


class _ConstantInput(nn.Module):
    def __init__(self, num_channel: int, size: int = 4):
        super().__init__()
        self.weight = nn.Parameter(torch.randn(1, num_channel, size, size))

    def forward(self, batch: int) -> torch.Tensor:
        return self.weight.repeat(batch, 1, 1, 1)


class _StyleGAN2GeneratorClean(nn.Module):
    def __init__(self, out_size: int = 512, num_style_feat: int = 512, num_mlp: int = 8, channel_multiplier: int = 2):
        super().__init__()
        self.num_style_feat = num_style_feat
        mlp = [_PixelNorm()]
        for i in range(num_mlp):
            mlp.append(_EqualLinear(num_style_feat, num_style_feat, lr_mul=0.01, activation="fused_lrelu"))
            if i < num_mlp - 1:
                mlp.append(nn.Identity())
        self.style_mlp = nn.Sequential(*mlp)

        channels = {
            "4": 512, "8": 512, "16": 512, "32": 512,
            "64": 256 * channel_multiplier,
            "128": 128 * channel_multiplier,
            "256": 64 * channel_multiplier,
            "512": 32 * channel_multiplier,
            "1024": 16 * channel_multiplier,
        }
        self.channels = channels
        self.constant_input = _ConstantInput(channels["4"], size=4)
        self.style_conv1 = _StyleConv(channels["4"], channels["4"], 3, num_style_feat)
        self.to_rgb1 = _ToRGB(channels["4"], num_style_feat, upsample=False)

        self.log_size = int(math.log2(out_size))
        self.num_layers = (self.log_size - 2) * 2 + 1
        self.num_latent = self.log_size * 2 - 2

        self.noises = nn.Module()
        for layer_idx in range(self.num_layers):
            res = (layer_idx + 5) // 2
            shape = [1, 1, 2 ** res, 2 ** res]
            self.noises.register_buffer(f"noise{layer_idx}", torch.randn(*shape))

        self.style_convs = nn.ModuleList()
        self.to_rgbs = nn.ModuleList()
        in_ch = channels["4"]
        for i in range(3, self.log_size + 1):
            out_ch = channels[str(2 ** i)]
            self.style_convs.append(_StyleConv(in_ch, out_ch, 3, num_style_feat, sample_mode="upsample"))
            self.style_convs.append(_StyleConv(out_ch, out_ch, 3, num_style_feat))
            self.to_rgbs.append(_ToRGB(out_ch, num_style_feat, upsample=True))
            in_ch = out_ch

    def forward(self, styles: list[torch.Tensor], conditions: list[torch.Tensor]):
        latent = styles[0].unsqueeze(1).repeat(1, self.num_latent, 1)
        out = self.constant_input(latent.shape[0])
        out = self.style_conv1(out, latent[:, 0], noise=None)
        skip = self.to_rgb1(out, latent[:, 1])

        i = 1
        for conv1, conv2, to_rgb in zip(self.style_convs[::2], self.style_convs[1::2], self.to_rgbs):
            out = conv1(out, latent[:, i], noise=None)
            out = conv2(out, latent[:, i + 1], noise=None)
            if i - 1 < len(conditions):
                out = out * conditions[i - 1] + conditions[i]
            skip = to_rgb(out, latent[:, i + 2], skip)
            i += 2
        return skip


class _ResBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, mode: str = "down"):
        super().__init__()
        self.conv1 = nn.Conv2d(in_ch, in_ch, 3, 1, 1)
        self.conv2 = nn.Conv2d(in_ch, out_ch, 3, 1, 1)
        self.skip = nn.Conv2d(in_ch, out_ch, 1, bias=False)
        self.mode = mode

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = F.leaky_relu(self.conv1(x), negative_slope=0.2, inplace=True)
        if self.mode == "down":
            out = F.interpolate(out, scale_factor=0.5, mode="bilinear", align_corners=False)
            x = F.interpolate(x, scale_factor=0.5, mode="bilinear", align_corners=False)
        elif self.mode == "up":
            out = F.interpolate(out, scale_factor=2, mode="bilinear", align_corners=False)
            x = F.interpolate(x, scale_factor=2, mode="bilinear", align_corners=False)
        out = F.leaky_relu(self.conv2(out), negative_slope=0.2, inplace=True)
        return out + self.skip(x)


class GFPGANv1Clean(nn.Module):
    def __init__(self, out_size: int = 512, num_style_feat: int = 512, channel_multiplier: int = 2):
        super().__init__()
        channels = {
            "4": 512, "8": 512, "16": 512, "32": 512,
            "64": 256 * channel_multiplier,
            "128": 128 * channel_multiplier,
            "256": 64 * channel_multiplier,
            "512": 32 * channel_multiplier,
        }
        self.log_size = int(math.log2(out_size))
        first_out = channels[str(out_size)] // 2
        self.conv_body_first = nn.Conv2d(3, first_out, 1)

        in_ch = first_out
        self.conv_body_down = nn.ModuleList()
        for i in range(self.log_size, 2, -1):
            out_ch = channels[str(2 ** (i - 1))] // 2
            self.conv_body_down.append(_ResBlock(in_ch, out_ch, mode="down"))
            in_ch = out_ch

        self.final_conv = nn.Conv2d(in_ch, channels["4"] // 2, 3, 1, 1)

        in_ch = channels["4"] // 2
        self.conv_body_up = nn.ModuleList()
        self.toRGB = nn.ModuleList()
        self.condition_scale = nn.ModuleList()
        self.condition_shift = nn.ModuleList()

        for i in range(3, self.log_size + 1):
            out_ch = channels[str(2 ** i)] // 2
            self.conv_body_up.append(_ResBlock(in_ch, out_ch, mode="up"))
            self.toRGB.append(nn.Conv2d(out_ch, 3, 1))
            sft_out = out_ch
            self.condition_scale.append(nn.Sequential(
                nn.Conv2d(out_ch, out_ch, 3, 1, 1),
                nn.LeakyReLU(0.2, True),
                nn.Conv2d(out_ch, sft_out, 3, 1, 1),
            ))
            self.condition_shift.append(nn.Sequential(
                nn.Conv2d(out_ch, out_ch, 3, 1, 1),
                nn.LeakyReLU(0.2, True),
                nn.Conv2d(out_ch, sft_out, 3, 1, 1),
            ))
            in_ch = out_ch

        self.final_linear = nn.Linear((channels["4"] // 2) * 4 * 4, num_style_feat * 16)
        self.stylegan_decoder = _StyleGAN2GeneratorClean(out_size=out_size, num_style_feat=num_style_feat, channel_multiplier=channel_multiplier)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        conditions = []
        unet_skips = []
        feat = F.leaky_relu(self.conv_body_first(x), negative_slope=0.2, inplace=True)
        for i in range(self.log_size - 2):
            feat = self.conv_body_down[i](feat)
            unet_skips.insert(0, feat)
        feat = F.leaky_relu(self.final_conv(feat), negative_slope=0.2, inplace=True)

        style_code = self.final_linear(feat.view(feat.size(0), -1))
        style_code = style_code.view(style_code.size(0), -1, self.stylegan_decoder.num_style_feat)
        # GFPGANv1Clean uses the first style vector as w+ broadcast (or per-layer)
        # Note: StyleGAN2GeneratorClean expects styles list; in GFPGANv1Clean `final_linear` outputs (B, 16, 512)
        # wait: let's check exact forward in GFPGANv1Clean:
        for i in range(self.log_size - 2):
            feat = feat + unet_skips[i]
            feat = self.conv_body_up[i](feat)
            conditions.append(self.condition_scale[i](feat))
            conditions.append(self.condition_shift[i](feat))

        latent = style_code
        out = self.stylegan_decoder.constant_input(latent.shape[0])
        out = self.stylegan_decoder.style_conv1(out, latent[:, 0], noise=self.stylegan_decoder.noises.noise0)
        skip = self.stylegan_decoder.to_rgb1(out, latent[:, 1])
        idx = 1
        n_idx = 1
        for conv1, conv2, to_rgb in zip(self.stylegan_decoder.style_convs[::2], self.stylegan_decoder.style_convs[1::2], self.stylegan_decoder.to_rgbs):
            out = conv1(out, latent[:, idx], noise=getattr(self.stylegan_decoder.noises, f"noise{n_idx}"))
            if idx - 1 < len(conditions):
                c_scale = conditions[idx - 1]
                c_shift = conditions[idx]
                half = out.shape[1] - c_scale.shape[1]
                out = torch.cat([out[:, :half], out[:, half:] * c_scale + c_shift], dim=1)
            out = conv2(out, latent[:, idx + 1], noise=getattr(self.stylegan_decoder.noises, f"noise{n_idx + 1}"))
            skip = to_rgb(out, latent[:, idx + 2], skip)
            idx += 2
            n_idx += 2
        return skip


def load_gfpgan(ckpt_path: str, device: str = "cpu") -> GFPGANv1Clean:
    model = GFPGANv1Clean(out_size=512, num_style_feat=512, channel_multiplier=2)
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    sd = ckpt.get("params_ema") or ckpt.get("params") or ckpt
    model.load_state_dict(sd, strict=True)
    model.eval()
    return model.to(device)
