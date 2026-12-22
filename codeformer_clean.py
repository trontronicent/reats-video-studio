# NOT covered by the Apache License of Reat's Video Studio. Ported from CodeFormer
# (https://github.com/sczhou/CodeFormer) and therefore under its license, non-commercial use only:
#
# S-Lab License 1.0
#
# Copyright 2022 S-Lab
#
# Redistribution and use for non-commercial purpose in source and
# binary forms, with or without modification, are permitted provided
# that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright
#    notice, this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright
#    notice, this list of conditions and the following disclaimer in
#    the documentation and/or other materials provided with the
#    distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived
#    from this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
#
# In the event that redistribution and/or use for commercial purpose in
# source or binary forms, with or without modification is required,
# please contact the contributor(s) of the work.
#
# Changes: rewritten without basicsr/facexlib so that codeformer-v0.1.0.pth loads with strict=True.
"""Standalone zero-dependency PyTorch implementation of CodeFormer (512x512).

Loads `codeformer-v0.1.0.pth` directly with `strict=True` without `basicsr` or `facexlib`.
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


def _normalize(x: torch.Tensor) -> nn.GroupNorm:
    return nn.GroupNorm(num_groups=32, num_channels=x, eps=1e-6, affine=True)


def _swish(x: torch.Tensor) -> torch.Tensor:
    return x * torch.sigmoid(x)


def _calc_mean_std(feat: torch.Tensor, eps: float = 1e-5) -> tuple[torch.Tensor, torch.Tensor]:
    b, c = feat.size()[:2]
    feat_var = feat.view(b, c, -1).var(dim=2) + eps
    feat_std = feat_var.sqrt().view(b, c, 1, 1)
    feat_mean = feat.view(b, c, -1).mean(dim=2).view(b, c, 1, 1)
    return feat_mean, feat_std


def _adaptive_instance_normalization(content_feat: torch.Tensor, style_feat: torch.Tensor) -> torch.Tensor:
    size = content_feat.size()
    style_mean, style_std = _calc_mean_std(style_feat)
    content_mean, content_std = _calc_mean_std(content_feat)
    normalized_feat = (content_feat - content_mean.expand(size)) / content_std.expand(size)
    return normalized_feat * style_std.expand(size) + style_mean.expand(size)


class _ResBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int | None = None):
        super().__init__()
        self.in_channels = in_ch
        self.out_channels = in_ch if out_ch is None else out_ch
        self.norm1 = _normalize(in_ch)
        self.conv1 = nn.Conv2d(in_ch, self.out_channels, 3, 1, 1)
        self.norm2 = _normalize(self.out_channels)
        self.conv2 = nn.Conv2d(self.out_channels, self.out_channels, 3, 1, 1)
        self.conv_out = nn.Conv2d(in_ch, self.out_channels, 1, 1, 0) if in_ch != self.out_channels else nn.Identity()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.conv1(_swish(self.norm1(x)))
        h = self.conv2(_swish(self.norm2(h)))
        return self.conv_out(x) + h


class _Downsample(nn.Module):
    def __init__(self, in_ch: int):
        super().__init__()
        self.conv = nn.Conv2d(in_ch, in_ch, 3, 2, 0)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv(F.pad(x, (0, 1, 0, 1), mode="constant", value=0))


class _Upsample(nn.Module):
    def __init__(self, in_ch: int):
        super().__init__()
        self.conv = nn.Conv2d(in_ch, in_ch, 3, 1, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv(F.interpolate(x, scale_factor=2.0, mode="nearest"))


class _AttnBlock(nn.Module):
    def __init__(self, in_ch: int):
        super().__init__()
        self.norm = _normalize(in_ch)
        self.q = nn.Conv2d(in_ch, in_ch, 1, 1, 0)
        self.k = nn.Conv2d(in_ch, in_ch, 1, 1, 0)
        self.v = nn.Conv2d(in_ch, in_ch, 1, 1, 0)
        self.proj_out = nn.Conv2d(in_ch, in_ch, 1, 1, 0)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h_ = self.norm(x)
        q, k, v = self.q(h_), self.k(h_), self.v(h_)
        b, c, h, w = q.shape
        q = q.reshape(b, c, h * w).permute(0, 2, 1)
        k = k.reshape(b, c, h * w)
        w_ = F.softmax(torch.bmm(q, k) * (c ** -0.5), dim=2)
        v = v.reshape(b, c, h * w)
        h_ = torch.bmm(v, w_.permute(0, 2, 1)).reshape(b, c, h, w)
        return x + self.proj_out(h_)


class _Encoder(nn.Module):
    def __init__(self, nf: int = 64, emb_dim: int = 256, ch_mult=(1, 2, 2, 4, 4, 8), num_res_blocks: int = 2, res=512, attn_res=(16,)):
        super().__init__()
        blocks = [nn.Conv2d(3, nf, 3, 1, 1)]
        in_ch = nf
        cur_res = res
        for i, m in enumerate(ch_mult):
            out_ch = nf * m
            for _ in range(num_res_blocks):
                blocks.append(_ResBlock(in_ch, out_ch))
                in_ch = out_ch
                if cur_res in attn_res:
                    blocks.append(_AttnBlock(in_ch))
            if i != len(ch_mult) - 1:
                blocks.append(_Downsample(in_ch))
                cur_res //= 2
        blocks.extend([_ResBlock(in_ch, in_ch), _AttnBlock(in_ch), _ResBlock(in_ch, in_ch), _normalize(in_ch), nn.Conv2d(in_ch, emb_dim, 3, 1, 1)])
        self.blocks = nn.ModuleList(blocks)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, dict[str, torch.Tensor]]:
        enc_feats = {}
        for block in self.blocks:
            if isinstance(block, _Downsample):
                enc_feats[str(x.shape[2])] = x
            x = block(x)                              # no activation after the final norm, as in the original
        return x, enc_feats


class _Generator(nn.Module):
    def __init__(self, nf: int = 64, emb_dim: int = 256, ch_mult=(1, 2, 2, 4, 4, 8), num_res_blocks: int = 2, res=512, attn_res=(16,)):
        super().__init__()
        in_ch = nf * ch_mult[-1]
        blocks = [nn.Conv2d(emb_dim, in_ch, 3, 1, 1), _ResBlock(in_ch, in_ch), _AttnBlock(in_ch), _ResBlock(in_ch, in_ch)]
        cur_res = 16
        for i in range(len(ch_mult) - 1, -1, -1):
            out_ch = nf * ch_mult[i]
            for _ in range(num_res_blocks):
                blocks.append(_ResBlock(in_ch, out_ch))
                in_ch = out_ch
                if cur_res in attn_res:
                    blocks.append(_AttnBlock(in_ch))
            if i != 0:
                blocks.append(_Upsample(in_ch))
                cur_res *= 2
        blocks.extend([_normalize(in_ch), nn.Conv2d(in_ch, 3, 3, 1, 1)])
        self.blocks = nn.ModuleList(blocks)


class _VectorQuantizer(nn.Module):
    def __init__(self, n_e: int = 1024, e_dim: int = 256):
        super().__init__()
        self.embedding = nn.Embedding(n_e, e_dim)


class _FuseSFT(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.encode_enc = _ResBlock(2 * out_ch, out_ch)
        self.scale = nn.Sequential(nn.Conv2d(out_ch, out_ch, 3, 1, 1), nn.LeakyReLU(0.2, True), nn.Conv2d(out_ch, out_ch, 3, 1, 1))
        self.shift = nn.Sequential(nn.Conv2d(out_ch, out_ch, 3, 1, 1), nn.LeakyReLU(0.2, True), nn.Conv2d(out_ch, out_ch, 3, 1, 1))

    def forward(self, enc_feat: torch.Tensor, dec_feat: torch.Tensor, w: float = 1.0) -> torch.Tensor:
        enc_feat = self.encode_enc(torch.cat([enc_feat, dec_feat], dim=1))
        scale = self.scale(enc_feat)
        shift = self.shift(enc_feat)
        residual = w * (dec_feat * scale + shift)
        return dec_feat + residual


class _TransformerSALayer(nn.Module):
    def __init__(self, embed_dim: int = 512, nhead: int = 8, dim_mlp: int = 1024):
        super().__init__()
        self.self_attn = nn.MultiheadAttention(embed_dim, nhead, dropout=0.0)
        self.linear1 = nn.Linear(embed_dim, dim_mlp)
        self.linear2 = nn.Linear(dim_mlp, embed_dim)
        self.norm1 = nn.LayerNorm(embed_dim)
        self.norm2 = nn.LayerNorm(embed_dim)

    def forward(self, tgt: torch.Tensor, query_pos: torch.Tensor) -> torch.Tensor:
        tgt2 = self.norm1(tgt)
        q = k = tgt2 + query_pos
        tgt2 = self.self_attn(q, k, value=tgt2)[0]
        tgt = tgt + tgt2
        tgt2 = self.norm2(tgt)
        tgt2 = self.linear2(F.gelu(self.linear1(tgt2)))
        return tgt + tgt2


class CodeFormer(nn.Module):
    def __init__(self):
        super().__init__()
        self.position_emb = nn.Parameter(torch.zeros(256, 512))
        self.encoder = _Encoder()
        self.quantize = _VectorQuantizer(1024, 256)
        self.generator = _Generator()
        self.feat_emb = nn.Linear(256, 512)
        self.ft_layers = nn.ModuleList([_TransformerSALayer(512, 8, 1024) for _ in range(9)])
        self.idx_pred_layer = nn.Sequential(nn.LayerNorm(512), nn.Linear(512, 1024, bias=False))
        self.fuse_convs_dict = nn.ModuleDict({
            "32": _FuseSFT(512, 256),
            "64": _FuseSFT(512, 256),
            "128": _FuseSFT(256, 128),
            "256": _FuseSFT(256, 128),
        })
        self.connect_list = ["32", "64", "128", "256"]

    def forward(self, x: torch.Tensor, w: float = 0.5, adain: bool = True) -> torch.Tensor:
        x_feat, enc_feat_dict = self.encoder(x)
        # VQ + Transformer
        lq_feat = x_feat.flatten(2).permute(2, 0, 1)  # (256, B, 256)
        query_emb = self.feat_emb(lq_feat)
        pos_emb = self.position_emb.unsqueeze(1).repeat(1, x.shape[0], 1)
        for layer in self.ft_layers:
            query_emb = layer(query_emb, query_pos=pos_emb)
        logits = self.idx_pred_layer(query_emb).permute(1, 0, 2)  # (B, 256, 1024)
        top_idx = logits.argmax(dim=-1)  # (B, 256)
        quant_feat = self.quantize.embedding(top_idx).permute(0, 2, 1).view(-1, 256, 16, 16)
        if adain:
            quant_feat = _adaptive_instance_normalization(quant_feat, x_feat)

        out = quant_feat
        fuse = False
        for block in self.generator.blocks:
            out = block(out)
            if fuse and w > 0:                        # right after the first residual block of each size
                res = str(out.shape[2])
                if res in self.connect_list:
                    out = self.fuse_convs_dict[res](enc_feat_dict[res], out, w=w)
            fuse = isinstance(block, _Upsample)
        return out


def load_codeformer(ckpt_path: str, device: str = "cpu") -> CodeFormer:
    model = CodeFormer()
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    sd = ckpt.get("params_ema") or ckpt.get("params") or ckpt
    model.load_state_dict(sd, strict=True)
    model.eval()
    return model.to(device)
