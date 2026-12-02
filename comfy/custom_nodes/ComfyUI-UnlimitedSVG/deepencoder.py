import torch
import torch.nn as nn
import torch.nn.functional as F

import comfy.ops
from comfy.clip_model import CLIPEncoder
from comfy.ldm.modules.attention import optimized_attention_for_device
from comfy.ldm.sam3.sam import window_partition, window_unpartition


def rel_pos_table(rel_pos, size):
    length = 2 * size - 1
    if rel_pos.shape[0] != length:
        rel_pos = F.interpolate(rel_pos.float().T.unsqueeze(0), size=length, mode="linear").squeeze(0).T.to(rel_pos.dtype)
    coords = torch.arange(size, device=rel_pos.device)
    return rel_pos[coords[:, None] - coords[None, :] + size - 1]


def resize_grid(grid, size):
    if grid.shape[1:3] == size:
        return grid
    return F.interpolate(grid.permute(0, 3, 1, 2).float(), size=size, mode="bicubic", antialias=True, align_corners=False).permute(0, 2, 3, 1).to(grid.dtype)


class SamAttention(nn.Module):
    def __init__(self, dim, num_heads, input_size, device=None, dtype=None, operations=None):
        super().__init__()
        self.num_heads = num_heads
        self.qkv = operations.Linear(dim, dim * 3, device=device, dtype=dtype)
        self.proj = operations.Linear(dim, dim, device=device, dtype=dtype)
        self.rel_pos_h = nn.Parameter(torch.empty(2 * input_size - 1, dim // num_heads, device=device, dtype=dtype))
        self.rel_pos_w = nn.Parameter(torch.empty(2 * input_size - 1, dim // num_heads, device=device, dtype=dtype))

    def forward(self, x, optimized_attention):
        B, H, W, _ = x.shape
        q, k, v = self.qkv(x).view(B, H * W, 3, self.num_heads, -1).permute(2, 0, 3, 1, 4).unbind(0)
        rel_h = rel_pos_table(comfy.ops.cast_to_input(self.rel_pos_h, x), H)
        rel_w = rel_pos_table(comfy.ops.cast_to_input(self.rel_pos_w, x), W)
        out = []
        for head in range(self.num_heads):
            r_q = q[:, head].reshape(B, H, W, -1)
            bias = torch.einsum("bhwc,hkc->bhwk", r_q, rel_h).unsqueeze(-1) + torch.einsum("bhwc,wkc->bhwk", r_q, rel_w).unsqueeze(-2)
            out.append(optimized_attention(q[:, head:head + 1], k[:, head:head + 1], v[:, head:head + 1], 1, mask=bias.reshape(B, 1, H * W, H * W), skip_reshape=True))
        return self.proj(torch.cat(out, dim=-1).view(B, H, W, -1))


class SamBlock(nn.Module):
    def __init__(self, dim, num_heads, window_size, input_size, device=None, dtype=None, operations=None):
        super().__init__()
        self.window_size = window_size
        self.norm1 = operations.LayerNorm(dim, eps=1e-6, device=device, dtype=dtype)
        self.attn = SamAttention(dim, num_heads, window_size or input_size, device=device, dtype=dtype, operations=operations)
        self.norm2 = operations.LayerNorm(dim, eps=1e-6, device=device, dtype=dtype)
        self.lin1 = operations.Linear(dim, dim * 4, device=device, dtype=dtype)
        self.lin2 = operations.Linear(dim * 4, dim, device=device, dtype=dtype)

    def forward(self, x, optimized_attention):
        h = self.norm1(x)
        if self.window_size > 0:
            H, W = h.shape[1:3]
            h, pad_hw = window_partition(h, self.window_size)
            h = window_unpartition(self.attn(h, optimized_attention), self.window_size, pad_hw, (H, W))
        else:
            h = self.attn(h, optimized_attention)
        x = x + h
        return x + self.lin2(F.gelu(self.lin1(self.norm2(x))))


class SamEncoder(nn.Module):
    def __init__(self, device=None, dtype=None, operations=None):
        super().__init__()
        self.patch_embed = operations.Conv2d(3, 768, kernel_size=16, stride=16, device=device, dtype=dtype)
        self.pos_embed = nn.Parameter(torch.empty(1, 64, 64, 768, device=device, dtype=dtype))
        self.blocks = nn.ModuleList([SamBlock(768, 12, 0 if i in (2, 5, 8, 11) else 14, 64, device=device, dtype=dtype, operations=operations) for i in range(12)])
        self.neck = nn.ModuleList([
            operations.Conv2d(768, 256, kernel_size=1, bias=False, device=device, dtype=dtype),
            operations.LayerNorm(256, eps=1e-6, device=device, dtype=dtype),
            operations.Conv2d(256, 256, kernel_size=3, padding=1, bias=False, device=device, dtype=dtype),
            operations.LayerNorm(256, eps=1e-6, device=device, dtype=dtype),
        ])
        self.net_2 = operations.Conv2d(256, 512, kernel_size=3, stride=2, padding=1, bias=False, device=device, dtype=dtype)
        self.net_3 = operations.Conv2d(512, 1024, kernel_size=3, stride=2, padding=1, bias=False, device=device, dtype=dtype)

    def forward(self, x):
        x = self.patch_embed(x).permute(0, 2, 3, 1)
        x = x + resize_grid(comfy.ops.cast_to_input(self.pos_embed, x), x.shape[1:3])
        optimized_attention = optimized_attention_for_device(x.device, mask=True, small_input=True)
        for block in self.blocks:
            x = block(x, optimized_attention)
        x = self.neck[1](self.neck[0](x.permute(0, 3, 1, 2)).permute(0, 2, 3, 1))
        x = self.neck[3](self.neck[2](x.permute(0, 3, 1, 2)).permute(0, 2, 3, 1))
        return self.net_3(self.net_2(x.permute(0, 3, 1, 2)))


class ClipEncoder(nn.Module):
    def __init__(self, device=None, dtype=None, operations=None):
        super().__init__()
        self.class_embedding = nn.Parameter(torch.empty(1024, device=device, dtype=dtype))
        self.position_embedding = nn.Parameter(torch.empty(257, 1024, device=device, dtype=dtype))
        self.pre_layrnorm = operations.LayerNorm(1024, device=device, dtype=dtype)
        self.encoder = CLIPEncoder(24, 1024, 16, 4096, "quick_gelu", dtype, device, operations)

    def forward(self, x):
        B, C, H, W = x.shape
        pos = comfy.ops.cast_to_input(self.position_embedding, x)
        x = x.permute(0, 2, 3, 1) + resize_grid(pos[1:].view(1, 16, 16, C), (H, W))
        cls = comfy.ops.cast_to_input(self.class_embedding, x) + pos[0]
        x = torch.cat((cls.expand(B, 1, C), x.view(B, H * W, C)), dim=1)
        return self.encoder(self.pre_layrnorm(x))[0][:, 1:]


class DeepEncoder(nn.Module):
    def __init__(self, hidden_size, device=None, dtype=None, operations=None):
        super().__init__()
        self.sam = SamEncoder(device=device, dtype=dtype, operations=operations)
        self.clip = ClipEncoder(device=device, dtype=dtype, operations=operations)
        self.projector = operations.Linear(2048, hidden_size, device=device, dtype=dtype)
        self.image_newline = nn.Parameter(torch.empty(hidden_size, device=device, dtype=dtype))
        self.view_separator = nn.Parameter(torch.empty(hidden_size, device=device, dtype=dtype))

    def forward(self, x):
        sam = self.sam(x)
        H, W = sam.shape[2:]
        x = self.projector(torch.cat((self.clip(sam), sam.flatten(2).transpose(1, 2)), dim=-1))
        newline = comfy.ops.cast_to_input(self.image_newline, x).expand(H, 1, -1)
        x = torch.cat((x.view(H, W, -1), newline), dim=1).view(H * (W + 1), -1)
        return torch.cat((x, comfy.ops.cast_to_input(self.view_separator, x).unsqueeze(0)))
