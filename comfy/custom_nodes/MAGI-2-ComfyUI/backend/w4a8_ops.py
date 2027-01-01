"""ComfyUI W4A8 ConvRot Triton grouped kernels, comfy_kitchen CUDA fallback, SDPA sinks, and pinned-RAM prefetch."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import torch
from torch import Tensor

from . import expert_kernels, int8_experts, kept_ram, stream_kernels
from .rocm_guard import expert_spans, hide_fp8_from_triton, note_rocblas_gemm, on_rocm, skip_triton_bf16_gemm
from .attention import _tell_once, last_layer, without_flash

from .card_memory import tidy
from .head_stream import HeadStream
from .kitchen import function as kitchen
from .pread_safetensors import _DTYPE_MAP, AlignedPinnedBuffer, DirectRead, PreadSafetensors, alloc_exact_pinned

try:
    import triton
    import triton.language as tl
except (ImportError, OSError, RuntimeError):
    triton = None
    tl = None

_H4 = ((1.0, 1.0, 1.0, -1.0), (1.0, 1.0, -1.0, 1.0), (1.0, -1.0, 1.0, 1.0), (-1.0, 1.0, 1.0, 1.0))
_HADAMARD_CACHE: dict[tuple[int, str], Tensor] = {}
_TRITON_FAILED_DEVICES: set[str] = set()
_SWIGLU_FALLBACK_WARNED = False
LARGE_VIDEO = 30_000  # tokens; 1280x720 with 5 seconds has 61,000


def chunked_hyper_post(
    s: Tensor, out: Tensor, h_post: Tensor, h_res: Tensor, chunk: int = 4096, reuse: bool = False
) -> Tensor:
    """Bit-exact FP32 HyperConnection.post chunked along T to cut transient activation VRAM.

    ``reuse``: write the result over ``s``. Each row depends only on itself, and a long video saves a block of GBs."""
    t_len = s.shape[0]
    if stream_kernels.usable(s, out, h_post, h_res):
        return stream_kernels.post(s, out, h_post, h_res, reuse=reuse and not torch.is_grad_enabled())
    if t_len <= chunk and s.device == out.device:
        spread = torch.einsum("tn,tc->tnc", h_post.float(), out.float())
        return (torch.einsum("tij,tjc->tic", h_res.float(), s.float()) + spread).to(s.dtype)
    res = s if reuse and not torch.is_grad_enabled() else torch.empty_like(s)
    for c0 in range(0, t_len, chunk):
        c1 = min(c0 + chunk, t_len)
        spread = torch.einsum("tn,tc->tnc", h_post[c0:c1].float(), out[c0:c1].float())
        part = s[c0:c1].to(out.device, non_blocking=True)  # the state of a long video waits in RAM
        res[c0:c1].copy_((torch.einsum("tij,tjc->tic", h_res[c0:c1].float(), part.float()) + spread).to(s.dtype), non_blocking=True)
    return res


def chunked_hyper_pre(self, s: Tensor, ctx, chunk: int = 4096) -> tuple[Tensor, Tensor, Tensor]:
    """Bit-exact FP32 HyperConnection.pre chunked along T to avoid full [T, n*c] FP32 spikes."""
    from .native.transformer import rms_norm

    t_len, n, c = s.shape[0], self.n, s.shape[-1]
    sizes = list(ctx.sizes)
    num_mod = len(sizes)
    dev = self.bias.device
    if s.device == dev and n == stream_kernels.N and stream_kernels.usable(s):
        weight = self.proj.weight.view(self.proj.num_modality, -1, n * c)
        return stream_kernels.pre(s, weight, self.bias, sizes, self.SINKHORN_ITERS)
    h_post = s.new_empty(t_len, n, device=dev)
    h_res = s.new_empty(t_len, n, n, device=dev)
    mixed = s.new_empty(t_len, c, device=dev)
    offset = 0
    for j, sz in enumerate(sizes):
        if sz <= 0:
            continue
        for c0 in range(0, sz, chunk):
            c1 = min(c0 + chunk, sz)
            cnt = c1 - c0
            st, en = offset + c0, offset + c1
            sc = s[st:en].to(dev, non_blocking=True)
            sub_sizes = [cnt if k == j else 0 for k in range(num_mod)]
            # Offloaded rows should use the same projection and reductions as resident rows.
            if s.device != dev and stream_kernels.usable(sc):
                weights = self.proj.weight.view(self.proj.num_modality, -1, n * c)
                post, mix, inp = stream_kernels.pre(sc, weights, self.bias, sub_sizes, self.SINKHORN_ITERS)
                h_post[st:en], h_res[st:en], mixed[st:en] = post, mix, inp
                continue
            x = rms_norm(sc.flatten(1), None, [], 1e-6, torch.float32)
            h = self.proj(x, sub_sizes) + self.bias
            pre, post, res_l = h.split([n, n, n * n], dim=-1)
            m = torch.softmax(res_l.view(cnt, n, n), dim=-1) + self.EPS
            for _ in range(self.SINKHORN_ITERS):
                m = m / (m.sum(dim=-2, keepdim=True) + self.EPS)
                m = m / (m.sum(dim=-1, keepdim=True) + self.EPS)
            h_post[st:en] = (2 * torch.sigmoid(post)).to(s.dtype)
            h_res[st:en] = m.to(s.dtype)
            mixed[st:en] = torch.einsum("tn,tnc->tc", torch.sigmoid(pre).to(s.dtype).float(), sc.float()).to(s.dtype)
        offset += sz
    return h_post, h_res, mixed


def chunked_pre_adapter_forward(self, x: Tensor, text: Tensor, modality: Tensor, chunk: int = 4096) -> Tensor:
    """Bit-exact FP32 PreAdapter.forward chunked along sequence rows to eliminate 720p spikes."""
    from .native.transformer import AUDIO, TEXT, VIDEO

    out = torch.zeros(x.shape[0], self.width, dtype=torch.bfloat16, device=x.device)
    text_rows = (modality == TEXT).nonzero().flatten()
    for c0 in range(0, text_rows.numel(), chunk):
        c1 = min(c0 + chunk, text_rows.numel())
        out[text_rows[c0:c1]] = self.text_embedder(text[c0:c1].float()).to(out.dtype)
    for m, linear in ((AUDIO, self.audio_embedder), (VIDEO, self.video_embedder)):
        rows = (modality == m).nonzero().flatten()
        for c0 in range(0, rows.numel(), chunk):
            c1 = min(c0 + chunk, rows.numel())
            r = rows[c0:c1]
            out[r] = linear(x[r, : linear.in_features].float()).to(out.dtype)
    return out


def chunked_post_adapter_forward(self, x: Tensor, modality: Tensor, chunk: int = 4096) -> Tensor:
    """Bit-exact FP32 PostAdapter.forward chunked along sequence rows to eliminate 720p spikes."""
    from .native.transformer import AUDIO, VIDEO, rms_norm

    out = torch.zeros(x.shape[0], self.out_dim, dtype=torch.float32, device=x.device)
    for m, linear in ((VIDEO, self.final_linear_video), (AUDIO, self.final_linear_audio)):
        rows = (modality == m).nonzero().flatten()
        w_f = linear.weight.float()
        for c0 in range(0, rows.numel(), chunk):
            c1 = min(c0 + chunk, rows.numel())
            r = rows[c0:c1]
            y = torch.nn.functional.linear(rms_norm(x[r], None, [], 1e-6, torch.float32), w_f)
            out[r, : linear.out_features] = y
    return out


if triton is not None:
    @triton.jit
    def _unpack_w4a8_rotated_kernel(
        Q_ptr, SR_ptr, SC_ptr, CB_ptr, Out_ptr,
        N: tl.constexpr, K_HALF: tl.constexpr, N_GROUPS: tl.constexpr,
        GROUP_HALF: tl.constexpr, BLOCK_B: tl.constexpr,
    ):
        """Unpack 4-bit ComfyUI W4A8 packed bytes directly into BF16 in the rotated basis (zero Hadamard on W)."""
        pid_e = tl.program_id(0)
        pid_row = tl.program_id(1)
        pid_blk = tl.program_id(2)

        row_idx = (pid_e.to(tl.int64) * N) + pid_row
        sc = tl.load(SC_ptr + row_idx).to(tl.float32)

        byte_idx = pid_blk * BLOCK_B + tl.arange(0, BLOCK_B)
        mask = byte_idx < K_HALF
        b = tl.load(Q_ptr + row_idx * K_HALF + byte_idx, mask=mask, other=0).to(tl.uint8)
        lo = (b & 15).to(tl.int32)
        hi = (b >> 4).to(tl.int32)

        g_idx = byte_idx // GROUP_HALF
        sr = tl.load(SR_ptr + row_idx * N_GROUPS + g_idx, mask=mask, other=0.0).to(tl.float32)

        lv_lo = tl.load(CB_ptr + lo, mask=mask, other=0.0).to(tl.float32)
        lv_hi = tl.load(CB_ptr + hi, mask=mask, other=0.0).to(tl.float32)

        v_lo = tl.clamp(tl.extra.cuda.libdevice.rint(lv_lo * sr), -127.0, 127.0) * sc
        v_hi = tl.clamp(tl.extra.cuda.libdevice.rint(lv_hi * sr), -127.0, 127.0) * sc

        out_base = Out_ptr + row_idx * (K_HALF * 2)
        tl.store(out_base + byte_idx * 2, v_lo.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 2 + 1, v_hi.to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_prog_w2_rotated_kernel(
        B2_ptr, SR_ptr, SC_ptr, CB2_ptr, Out_ptr,
        N: tl.constexpr, K_QUARTER: tl.constexpr, N_GROUPS: tl.constexpr,
        GROUP_QUARTER: tl.constexpr, BLOCK_B: tl.constexpr,
    ):
        """Unpack 2-bit coarse bitplane (4 codes/byte, 2x smaller SSD read) directly to BF16 rotated."""
        pid_e = tl.program_id(0)
        pid_row = tl.program_id(1)
        pid_blk = tl.program_id(2)

        row_idx = (pid_e.to(tl.int64) * N) + pid_row
        sc = tl.load(SC_ptr + row_idx).to(tl.float32)

        byte_idx = pid_blk * BLOCK_B + tl.arange(0, BLOCK_B)
        mask = byte_idx < K_QUARTER
        b = tl.load(B2_ptr + row_idx * K_QUARTER + byte_idx, mask=mask, other=0).to(tl.uint8)
        g_idx = byte_idx // GROUP_QUARTER
        sr = tl.load(SR_ptr + row_idx * N_GROUPS + g_idx, mask=mask, other=0.0).to(tl.float32)

        out_base = Out_ptr + row_idx * (K_QUARTER * 4)
        c0 = (b & 3).to(tl.int32)
        c1 = ((b >> 2) & 3).to(tl.int32)
        c2 = ((b >> 4) & 3).to(tl.int32)
        c3 = ((b >> 6) & 3).to(tl.int32)

        v0 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB2_ptr + c0, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v1 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB2_ptr + c1, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v2 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB2_ptr + c2, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v3 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB2_ptr + c3, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc

        tl.store(out_base + byte_idx * 4, v0.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 1, v1.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 2, v2.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 3, v3.to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_qtip_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        LUT_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_BYTES: tl.constexpr,
    ):
        """Unpack QTIP bitshift trellis TCQ 2-bit codes (L=10, S=64, V=2, R=2) directly to BF16 rotated."""
        row = tl.program_id(0)
        b_blk = tl.program_id(1)
        nb = K // 4
        if row >= N_TOTAL:
            return
        j = b_blk * BLOCK_BYTES + tl.arange(0, BLOCK_BYTES)
        mask = j < nb
        row_pk = PK_ptr + row.to(tl.int64) * nb

        cur_b = tl.load(row_pk + j, mask=mask, other=0).to(tl.int32)
        prev_b = tl.load(row_pk + j - 1, mask=mask & (j >= 1), other=0).to(tl.int32)

        b_even = cur_b & 0xF
        b_odd = (cur_b >> 4) & 0xF
        prev_even = prev_b & 0xF
        prev_odd = (prev_b >> 4) & 0xF

        e_even = ((prev_even & 0x3) << 8) | (prev_odd << 4) | b_even
        e_odd = ((prev_odd & 0x3) << 8) | (b_even << 4) | b_odd

        v0 = tl.load(LUT_ptr + e_even * 2, mask=mask, other=0.0)
        v1 = tl.load(LUT_ptr + e_even * 2 + 1, mask=mask, other=0.0)
        v2 = tl.load(LUT_ptr + e_odd * 2, mask=mask, other=0.0)
        v3 = tl.load(LUT_ptr + e_odd * 2 + 1, mask=mask, other=0.0)

        ng = K // GROUP_SIZE
        gid = (j * 4) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc

        out_base = OUT_ptr + row.to(tl.int64) * K + j * 4
        tl.store(out_base + 0, (v0 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 1, (v1 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 2, (v2 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 3, (v3 * scale).to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_qtip15_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        LUT_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_TRIPLETS: tl.constexpr,
    ):
        """Unpack QTIP bitshift trellis TCQ 1.5-bit codes (L=10, S=128, V=2, R=1.5) MSB-first 3-byte triplets to BF16."""
        row = tl.program_id(0)
        t_blk = tl.program_id(1)
        n_triplets = K // 16
        if row >= N_TOTAL:
            return
        t = t_blk * BLOCK_TRIPLETS + tl.arange(0, BLOCK_TRIPLETS)
        mask = t < n_triplets
        row_pk = PK_ptr + row.to(tl.int64) * (n_triplets * 3)

        b0 = tl.load(row_pk + t * 3 + 0, mask=mask, other=0).to(tl.int32)
        b1 = tl.load(row_pk + t * 3 + 1, mask=mask, other=0).to(tl.int32)
        b2 = tl.load(row_pk + t * 3 + 2, mask=mask, other=0).to(tl.int32)
        prev_b2 = tl.load(row_pk + (t - 1) * 3 + 2, mask=mask & (t >= 1), other=0).to(tl.int32)
        prev_state = prev_b2 & 0x7F
        win = (prev_state << 24) | (b0 << 16) | (b1 << 8) | b2

        ng = K // GROUP_SIZE
        gid = (t * 16) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc

        out_base = OUT_ptr + row.to(tl.int64) * K + t * 16
        for step in tl.static_range(8):
            edge = (win >> (21 - 3 * step)) & 0x3FF
            v0 = tl.load(LUT_ptr + edge * 2, mask=mask, other=0.0)
            v1 = tl.load(LUT_ptr + edge * 2 + 1, mask=mask, other=0.0)
            tl.store(out_base + step * 2 + 0, (v0 * scale).to(tl.bfloat16), mask=mask)
            tl.store(out_base + step * 2 + 1, (v1 * scale).to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_1bit_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_BYTES: tl.constexpr,
    ):
        """Unpack 1.125 bpw signed binary weights (LSB-first bits, c_opt folded into SC) to BF16 rotated."""
        row = tl.program_id(0)
        b_blk = tl.program_id(1)
        nb = K // 8
        if row >= N_TOTAL:
            return
        j = b_blk * BLOCK_BYTES + tl.arange(0, BLOCK_BYTES)
        mask = j < nb
        byte = tl.load(PK_ptr + row.to(tl.int64) * nb + j, mask=mask, other=0).to(tl.int32)
        ng = K // GROUP_SIZE
        gid = (j * 8) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc
        out_base = OUT_ptr + row.to(tl.int64) * K + j * 8
        for lane in tl.static_range(8):
            pos = ((byte >> lane) & 1) != 0
            val = tl.where(pos, scale, -scale)
            tl.store(out_base + lane, val.to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_prog_w24_full_kernel(
        B2_ptr, R2_ptr, SR_ptr, SC_ptr, CB16_ptr, Out_ptr,
        N: tl.constexpr, K_QUARTER: tl.constexpr, N_GROUPS: tl.constexpr,
        GROUP_QUARTER: tl.constexpr, BLOCK_B: tl.constexpr,
    ):
        """Recombine 2-bit base + 2-bit residual planes into bit-exact 4-bit BF16 rotated weights."""
        pid_e = tl.program_id(0)
        pid_row = tl.program_id(1)
        pid_blk = tl.program_id(2)

        row_idx = (pid_e.to(tl.int64) * N) + pid_row
        sc = tl.load(SC_ptr + row_idx).to(tl.float32)

        byte_idx = pid_blk * BLOCK_B + tl.arange(0, BLOCK_B)
        mask = byte_idx < K_QUARTER
        b2 = tl.load(B2_ptr + row_idx * K_QUARTER + byte_idx, mask=mask, other=0).to(tl.uint8)
        r2 = tl.load(R2_ptr + row_idx * K_QUARTER + byte_idx, mask=mask, other=0).to(tl.uint8)
        g_idx = byte_idx // GROUP_QUARTER
        sr = tl.load(SR_ptr + row_idx * N_GROUPS + g_idx, mask=mask, other=0.0).to(tl.float32)

        c0 = (((b2 & 3) << 2) | (r2 & 3)).to(tl.int32)
        c1 = ((((b2 >> 2) & 3) << 2) | ((r2 >> 2) & 3)).to(tl.int32)
        c2 = ((((b2 >> 4) & 3) << 2) | ((r2 >> 4) & 3)).to(tl.int32)
        c3 = ((((b2 >> 6) & 3) << 2) | ((r2 >> 6) & 3)).to(tl.int32)

        v0 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB16_ptr + c0, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v1 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB16_ptr + c1, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v2 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB16_ptr + c2, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc
        v3 = tl.clamp(tl.extra.cuda.libdevice.rint(tl.load(CB16_ptr + c3, mask=mask, other=0.0).to(tl.float32) * sr), -127.0, 127.0) * sc

        out_base = Out_ptr + row_idx * (K_QUARTER * 4)
        tl.store(out_base + byte_idx * 4, v0.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 1, v1.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 2, v2.to(tl.bfloat16), mask=mask)
        tl.store(out_base + byte_idx * 4 + 3, v3.to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_qtip_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        LUT_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_BYTES: tl.constexpr,
    ):
        """Unpack QTIP bitshift trellis TCQ 2-bit codes (L=10, S=64, V=2, R=2) directly to BF16 rotated."""
        row = tl.program_id(0)
        b_blk = tl.program_id(1)
        nb = K // 4
        if row >= N_TOTAL:
            return
        j = b_blk * BLOCK_BYTES + tl.arange(0, BLOCK_BYTES)
        mask = j < nb
        row_pk = PK_ptr + row.to(tl.int64) * nb

        cur_b = tl.load(row_pk + j, mask=mask, other=0).to(tl.int32)
        prev_b = tl.load(row_pk + j - 1, mask=mask & (j >= 1), other=0).to(tl.int32)

        b_even = cur_b & 0xF
        b_odd = (cur_b >> 4) & 0xF
        prev_even = prev_b & 0xF
        prev_odd = (prev_b >> 4) & 0xF

        e_even = ((prev_even & 0x3) << 8) | (prev_odd << 4) | b_even
        e_odd = ((prev_odd & 0x3) << 8) | (b_even << 4) | b_odd

        v0 = tl.load(LUT_ptr + e_even * 2, mask=mask, other=0.0)
        v1 = tl.load(LUT_ptr + e_even * 2 + 1, mask=mask, other=0.0)
        v2 = tl.load(LUT_ptr + e_odd * 2, mask=mask, other=0.0)
        v3 = tl.load(LUT_ptr + e_odd * 2 + 1, mask=mask, other=0.0)

        ng = K // GROUP_SIZE
        gid = (j * 4) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc

        out_base = OUT_ptr + row.to(tl.int64) * K + j * 4
        tl.store(out_base + 0, (v0 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 1, (v1 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 2, (v2 * scale).to(tl.bfloat16), mask=mask)
        tl.store(out_base + 3, (v3 * scale).to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_qtip15_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        LUT_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_TRIPLETS: tl.constexpr,
    ):
        """Unpack QTIP bitshift trellis TCQ 1.5-bit codes (L=10, S=128, V=2, R=1.5) MSB-first 3-byte triplets to BF16."""
        row = tl.program_id(0)
        t_blk = tl.program_id(1)
        n_triplets = K // 16
        if row >= N_TOTAL:
            return
        t = t_blk * BLOCK_TRIPLETS + tl.arange(0, BLOCK_TRIPLETS)
        mask = t < n_triplets
        row_pk = PK_ptr + row.to(tl.int64) * (n_triplets * 3)

        b0 = tl.load(row_pk + t * 3 + 0, mask=mask, other=0).to(tl.int32)
        b1 = tl.load(row_pk + t * 3 + 1, mask=mask, other=0).to(tl.int32)
        b2 = tl.load(row_pk + t * 3 + 2, mask=mask, other=0).to(tl.int32)
        prev_b2 = tl.load(row_pk + (t - 1) * 3 + 2, mask=mask & (t >= 1), other=0).to(tl.int32)
        prev_state = prev_b2 & 0x7F
        win = (prev_state << 24) | (b0 << 16) | (b1 << 8) | b2

        ng = K // GROUP_SIZE
        gid = (t * 16) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc

        out_base = OUT_ptr + row.to(tl.int64) * K + t * 16
        for step in tl.static_range(8):
            edge = (win >> (21 - 3 * step)) & 0x3FF
            v0 = tl.load(LUT_ptr + edge * 2, mask=mask, other=0.0)
            v1 = tl.load(LUT_ptr + edge * 2 + 1, mask=mask, other=0.0)
            tl.store(out_base + step * 2 + 0, (v0 * scale).to(tl.bfloat16), mask=mask)
            tl.store(out_base + step * 2 + 1, (v1 * scale).to(tl.bfloat16), mask=mask)

    @triton.jit
    def _unpack_1bit_rotated_kernel(
        PK_ptr,
        SR_ptr,
        SC_ptr,
        OUT_ptr,
        N_TOTAL,
        K: tl.constexpr,
        GROUP_SIZE: tl.constexpr,
        BLOCK_BYTES: tl.constexpr,
    ):
        """Unpack 1.125 bpw signed binary weights (LSB-first bits, c_opt folded into SC) to BF16 rotated."""
        row = tl.program_id(0)
        b_blk = tl.program_id(1)
        nb = K // 8
        if row >= N_TOTAL:
            return
        j = b_blk * BLOCK_BYTES + tl.arange(0, BLOCK_BYTES)
        mask = j < nb
        byte = tl.load(PK_ptr + row.to(tl.int64) * nb + j, mask=mask, other=0).to(tl.int32)
        ng = K // GROUP_SIZE
        gid = (j * 8) // GROUP_SIZE
        sr = tl.load(SR_ptr + row.to(tl.int64) * ng + gid, mask=mask, other=0.0).to(tl.float32)
        sc = tl.load(SC_ptr + row.to(tl.int64)).to(tl.float32)
        scale = sr * sc
        out_base = OUT_ptr + row.to(tl.int64) * K + j * 8
        for lane in tl.static_range(8):
            pos = ((byte >> lane) & 1) != 0
            val = tl.where(pos, scale, -scale)
            tl.store(out_base + lane, val.to(tl.bfloat16), mask=mask)

    @triton.jit
    def _grouped_gemm_kernel(
        X, W, Y, Tiles,
        N: tl.constexpr, K: tl.constexpr,
        BM: tl.constexpr, BN: tl.constexpr, BK: tl.constexpr,
    ):
        """Tile-mapped grouped matmul: Y[row] = X[row] @ W[expert].T for rows already sorted by expert."""
        pid = tl.program_id(0)
        n_tiles = N // BN
        tile = pid // n_tiles
        col = (pid % n_tiles) * BN + tl.arange(0, BN)
        start = tl.load(Tiles + tile * 3)
        end = tl.load(Tiles + tile * 3 + 1)
        expert = tl.load(Tiles + tile * 3 + 2)
        row = start + tl.arange(0, BM)
        kk = tl.arange(0, BK)
        w_base = W + expert.to(tl.int64) * (N * K)
        acc = tl.zeros((BM, BN), tl.float32)
        for t in range(0, K // BK):
            a = tl.load(X + row[:, None] * K + (kk[None, :] + t * BK), mask=row[:, None] < end, other=0.0)
            b = tl.load(w_base + col[:, None] * K + (kk[None, :] + t * BK))
            acc = tl.dot(a, tl.trans(b), acc)
        tl.store(Y + row[:, None] * N + col[None, :], acc.to(tl.bfloat16), mask=row[:, None] < end)

    @triton.jit
    def _swiglu7_kernel(Pairs, Out, count, D: tl.constexpr, BLOCK: tl.constexpr):
        """Fused MAGI-2 clamped SwiGLU7 in FP32 returning BF16."""
        i = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
        src = i + (i // D) * D
        gate = tl.load(Pairs + src, mask=i < count, other=0.0).to(tl.float32)
        up = tl.load(Pairs + src + D, mask=i < count, other=0.0).to(tl.float32)
        gate = tl.minimum(gate, 7.0)
        up = tl.clamp(up, -7.0, 7.0)
        v = gate * tl.sigmoid(1.702 * gate) * (up + 1.0)
        tl.store(Out + i, v.to(tl.bfloat16), mask=i < count)


_SM89_CACHE: dict[int, bool] = {}


def _triton_safe_sr(sr: Tensor) -> Tensor:
    """Upcast FP8 E4M3 group scales to FP32 on GPUs older than SM 8.9 (Ampere lacks fp8e4nv in Triton)."""
    if hide_fp8_from_triton(sr):
        return sr.to(torch.float32).contiguous()
    if sr.dtype == torch.float8_e4m3fn and sr.is_cuda:
        idx = sr.device.index if sr.device.index is not None else 0
        has_fp8 = _SM89_CACHE.get(idx)
        if has_fp8 is None:
            has_fp8 = torch.cuda.get_device_capability(sr.device) >= (8, 9)
            _SM89_CACHE[idx] = has_fp8
        if not has_fp8:
            return sr.to(torch.float32).contiguous()
    return sr.contiguous()


def _unpack_w4a8_rotated_triton(
    q: Tensor, sr: Tensor, sc: Tensor, cb: Tensor, group_size: int = 16, out: Tensor | None = None
) -> Tensor:
    """Unpack ``[B, N, K//2]`` int8 W4A8 tensor into ``[B, N, K]`` bf16 in the rotated basis."""
    b_dim, n_dim, k_half = q.shape
    n_groups = sr.shape[-1]
    k_dim = k_half * 2
    if out is None or out.shape != (b_dim, n_dim, k_dim):
        out = torch.empty(b_dim, n_dim, k_dim, dtype=torch.bfloat16, device=q.device)
    group_half = group_size // 2
    block_b = 128 if k_half >= 128 else 64
    grid = (b_dim, n_dim, triton.cdiv(k_half, block_b))
    _unpack_w4a8_rotated_kernel[grid](
        q.view(torch.uint8).contiguous(), _triton_safe_sr(sr), sc.contiguous(), cb.contiguous(), out,
        N=n_dim, K_HALF=k_half, N_GROUPS=n_groups, GROUP_HALF=group_half, BLOCK_B=block_b,
        num_warps=4,
    )
    return out


def _swiglu7_fast(pair: Tensor) -> Tensor:
    global _SWIGLU_FALLBACK_WARNED
    if (
        triton is not None
        and pair.is_cuda
        and str(pair.device) not in _TRITON_FAILED_DEVICES
        and pair.dtype == torch.bfloat16
        and pair.is_contiguous()
        and 0 < pair.numel() < (1 << 31)
    ):
        d = pair.shape[-1] // 2
        out = pair.new_empty((*pair.shape[:-1], d))
        count = out.numel()
        try:
            _swiglu7_kernel[(triton.cdiv(count, 1024),)](pair, out, count, D=d, BLOCK=1024, num_warps=4)
            return out
        except Exception as exc:
            _TRITON_FAILED_DEVICES.add(str(pair.device))
            if not _SWIGLU_FALLBACK_WARNED:
                _SWIGLU_FALLBACK_WARNED = True
                print(
                    f"[MAGI2-W4A8] Triton SwiGLU7 kernel failed ({exc}); falling back to pure PyTorch.",
                    flush=True,
                )
    from .native.transformer import swiglu7

    return swiglu7(pair).to(pair.dtype)


def pack_w4_to_prog_w24(q_w4: Tensor) -> tuple[Tensor, Tensor]:
    """Losslessly split packed W4A8 bytes ``[..., N, K//2]`` into ``(b2, r2)`` each ``[..., N, K//4]`` uint8."""
    u8 = q_w4.view(torch.uint8)
    b0 = u8[..., 0::2]
    b1 = u8[..., 1::2]
    c0, c1 = b0 & 15, b0 >> 4
    c2, c3 = b1 & 15, b1 >> 4
    b2 = ((c0 >> 2) | ((c1 >> 2) << 2) | ((c2 >> 2) << 4) | ((c3 >> 2) << 6)).to(torch.uint8).contiguous()
    r2 = ((c0 & 3) | ((c1 & 3) << 2) | ((c2 & 3) << 4) | ((c3 & 3) << 6)).to(torch.uint8).contiguous()
    return b2, r2


def compute_coarse_codebook_b2(cb16: Tensor) -> Tensor:
    """Compute 4-entry optimal coarse codebook from a 16-entry codebook (exact 4-level bucket means)."""
    cb_f = cb16.detach().float().reshape(4, 4)
    return cb_f.mean(dim=-1).to(dtype=torch.float32, device=cb16.device).contiguous()


def _unpack_prog_w2_rotated_triton(
    b2: Tensor, sr: Tensor, sc: Tensor, cb2: Tensor, group_size: int = 16, out: Tensor | None = None
) -> Tensor:
    """Unpack ``[B, N, K//4]`` uint8 coarse 2-bit plane into ``[B, N, K]`` bf16 in the rotated basis."""
    b_dim, n_dim, k_q = b2.shape
    n_groups = sr.shape[-1]
    k_dim = k_q * 4
    if out is None or out.shape != (b_dim, n_dim, k_dim):
        out = torch.empty(b_dim, n_dim, k_dim, dtype=torch.bfloat16, device=b2.device)
    group_q = group_size // 4
    block_b = 128 if k_q >= 128 else 64
    grid = (b_dim, n_dim, triton.cdiv(k_q, block_b))
    _unpack_prog_w2_rotated_kernel[grid](
        b2.view(torch.uint8).contiguous(), _triton_safe_sr(sr), sc.contiguous(), cb2.contiguous(), out,
        N=n_dim, K_QUARTER=k_q, N_GROUPS=n_groups, GROUP_QUARTER=group_q, BLOCK_B=block_b,
        num_warps=4,
    )
    return out


def _unpack_prog_w24_full_triton(
    b2: Tensor, r2: Tensor, sr: Tensor, sc: Tensor, cb16: Tensor, group_size: int = 16, out: Tensor | None = None
) -> Tensor:
    """Recombine ``(b2, r2)`` ``[B, N, K//4]`` uint8 planes into bit-exact ``[B, N, K]`` bf16 rotated."""
    b_dim, n_dim, k_q = b2.shape
    n_groups = sr.shape[-1]
    k_dim = k_q * 4
    if out is None or out.shape != (b_dim, n_dim, k_dim):
        out = torch.empty(b_dim, n_dim, k_dim, dtype=torch.bfloat16, device=b2.device)
    group_q = group_size // 4
    block_b = 128 if k_q >= 128 else 64
    grid = (b_dim, n_dim, triton.cdiv(k_q, block_b))
    _unpack_prog_w24_full_kernel[grid](
        b2.view(torch.uint8).contiguous(), r2.view(torch.uint8).contiguous(),
        _triton_safe_sr(sr), sc.contiguous(), cb16.contiguous(), out,
        N=n_dim, K_QUARTER=k_q, N_GROUPS=n_groups, GROUP_QUARTER=group_q, BLOCK_B=block_b,
        num_warps=4,
    )
    return out


def _unpack_quip_e8p_rotated_triton(
    idx: Tensor, signs: Tensor, sr: Tensor, sc: Tensor, cb_e8p: Tensor, group_size: int = 64, out: Tensor | None = None
) -> Tensor:
    """Unpack QuIP# E8P 2-bit ``(idx, signs)`` ``[B, N, K//8]`` uint8 into ``[B, N, K]`` bf16 rotated."""
    b_dim, n_dim, k_oct = idx.shape
    n_groups = sr.shape[-1]
    k_dim = k_oct * 8
    if out is None or out.shape != (b_dim, n_dim, k_dim):
        out = torch.empty(b_dim, n_dim, k_dim, dtype=torch.bfloat16, device=idx.device)
    group_oct = max(1, group_size // 8)
    block_o = 64 if k_oct >= 64 else 32
    grid = (b_dim, n_dim, triton.cdiv(k_oct, block_o))
    _unpack_quip_e8p_rotated_kernel[grid](
        idx.view(torch.uint8).contiguous(), signs.view(torch.uint8).contiguous(),
        _triton_safe_sr(sr), sc.contiguous(), cb_e8p.contiguous(), out,
        N=n_dim, K_OCT=k_oct, N_GROUPS=n_groups, GROUP_OCT=group_oct, BLOCK_O=block_o,
        num_warps=4,
    )
    return out


def _decode_qtip_pytorch(
    packed: Tensor, sr: Tensor, sc: Tensor, lut: Tensor, group_size: int = 64
) -> Tensor:
    """Pure-PyTorch stateless decoder for QTIP L=10 S=64 V=2 R=2 packed bytes (CPU/fallback)."""
    orig_prefix = packed.shape[:-1]
    nb = packed.shape[-1]
    pk = packed.reshape(-1, nb).to(torch.int32)
    b = torch.empty(pk.shape[0], nb * 2, dtype=torch.int32, device=packed.device)
    b[:, 0::2] = pk & 0xF
    b[:, 1::2] = (pk >> 4) & 0xF
    b_m1 = torch.nn.functional.pad(b[:, :-1], (1, 0), value=0)
    b_m2 = torch.nn.functional.pad(b[:, :-2], (2, 0), value=0)
    edges = ((b_m2 & 0x3) << 8) | (b_m1 << 4) | b
    vals = lut.float()[edges.long()].reshape(pk.shape[0], nb * 4)
    sr_f = sr.reshape(pk.shape[0], (nb * 4) // group_size).float().repeat_interleave(group_size, dim=-1)
    sc_f = sc.reshape(pk.shape[0], 1).float()
    return (vals * (sr_f * sc_f)).reshape(*orig_prefix, nb * 4).to(torch.bfloat16)


def _unpack_qtip_rotated_triton(
    packed: Tensor, sr: Tensor, sc: Tensor, lut: Tensor, group_size: int = 64, out: Tensor | None = None
) -> Tensor:
    """Unpack QTIP TCQ 2-bit bytes ``[B, N, K//4]`` uint8 into ``[B, N, K]`` bf16 rotated."""
    if triton is None or not packed.is_cuda or str(packed.device) in _TRITON_FAILED_DEVICES:
        return _decode_qtip_pytorch(packed, sr, sc, lut, group_size=group_size)
    nb = packed.shape[-1]
    k_dim = nb * 4
    n_total = packed.numel() // nb
    out_shape = (*packed.shape[:-1], k_dim)
    if out is None or out.shape != out_shape:
        out = torch.empty(out_shape, dtype=torch.bfloat16, device=packed.device)
    block_bytes = 64
    grid = (n_total, triton.cdiv(nb, block_bytes))
    _unpack_qtip_rotated_kernel[grid](
        packed.view(torch.uint8).contiguous(),
        _triton_safe_sr(sr),
        sc.contiguous(),
        lut.contiguous(),
        out,
        n_total,
        K=k_dim,
        GROUP_SIZE=group_size,
        BLOCK_BYTES=block_bytes,
        num_warps=4,
    )
    return out


def _decode_qtip15_pytorch(
    packed: Tensor, sr: Tensor, sc: Tensor, lut: Tensor, group_size: int = 64
) -> Tensor:
    """Pure-PyTorch stateless decoder for QTIP L=10 S=128 V=2 R=1.5 MSB-first 3-byte triplets (CPU/fallback)."""
    orig_prefix = packed.shape[:-1]
    nb = packed.shape[-1]
    assert nb % 3 == 0
    n_triplets = nb // 3
    k_dim = n_triplets * 16
    pk = packed.reshape(-1, n_triplets, 3).to(torch.int32)
    b0, b1, b2 = pk[:, :, 0], pk[:, :, 1], pk[:, :, 2]
    prev_state = torch.nn.functional.pad(b2[:, :-1] & 0x7F, (1, 0), value=0)
    win = (prev_state << 24) | (b0 << 16) | (b1 << 8) | b2
    edges = torch.stack([(win >> (21 - 3 * s)) & 0x3FF for s in range(8)], dim=-1)
    vals = lut.float()[edges.long()].reshape(pk.shape[0], k_dim)
    sr_f = sr.reshape(pk.shape[0], k_dim // group_size).float().repeat_interleave(group_size, dim=-1)
    sc_f = sc.reshape(pk.shape[0], 1).float()
    return (vals * (sr_f * sc_f)).reshape(*orig_prefix, k_dim).to(torch.bfloat16)


def _unpack_qtip15_rotated_triton(
    packed: Tensor, sr: Tensor, sc: Tensor, lut: Tensor, group_size: int = 64, out: Tensor | None = None
) -> Tensor:
    """Unpack QTIP TCQ 1.5-bit bytes ``[B, N, K*3//16]`` uint8 into ``[B, N, K]`` bf16 rotated."""
    if triton is None or not packed.is_cuda or str(packed.device) in _TRITON_FAILED_DEVICES:
        return _decode_qtip15_pytorch(packed, sr, sc, lut, group_size=group_size)
    nb = packed.shape[-1]
    n_triplets = nb // 3
    k_dim = n_triplets * 16
    n_total = packed.numel() // nb
    out_shape = (*packed.shape[:-1], k_dim)
    if out is None or out.shape != out_shape:
        out = torch.empty(out_shape, dtype=torch.bfloat16, device=packed.device)
    block_triplets = 32
    grid = (n_total, triton.cdiv(n_triplets, block_triplets))
    _unpack_qtip15_rotated_kernel[grid](
        packed.view(torch.uint8).contiguous(),
        _triton_safe_sr(sr),
        sc.contiguous(),
        lut.contiguous(),
        out,
        n_total,
        K=k_dim,
        GROUP_SIZE=group_size,
        BLOCK_TRIPLETS=block_triplets,
        num_warps=4,
    )
    return out


def _decode_1bit_pytorch(packed: Tensor, sr: Tensor, sc: Tensor, group_size: int = 64) -> Tensor:
    """Pure-PyTorch decoder for 1.125 bpw signed binary weights (CPU/Windows fallback)."""
    orig_prefix = packed.shape[:-1]
    nb = packed.shape[-1]
    k_dim = nb * 8
    pk = packed.reshape(-1, nb).to(torch.uint8)
    shifts = torch.arange(8, device=packed.device, dtype=torch.uint8)
    bits = ((pk.unsqueeze(-1) >> shifts) & 1).bool().reshape(pk.shape[0], k_dim)
    sr_f = sr.reshape(pk.shape[0], k_dim // group_size).float().repeat_interleave(group_size, dim=-1)
    sc_f = sc.reshape(pk.shape[0], 1).float()
    scale = sr_f * sc_f
    return torch.where(bits, scale, -scale).reshape(*orig_prefix, k_dim).to(torch.bfloat16)


def _unpack_1bit_rotated_triton(
    packed: Tensor, sr: Tensor, sc: Tensor, group_size: int = 64, out: Tensor | None = None
) -> Tensor:
    """Unpack 1.125 bpw bytes ``[B, N, K//8]`` uint8 into ``[B, N, K]`` bf16 rotated."""
    if triton is None or not packed.is_cuda or str(packed.device) in _TRITON_FAILED_DEVICES:
        return _decode_1bit_pytorch(packed, sr, sc, group_size=group_size)
    nb = packed.shape[-1]
    k_dim = nb * 8
    n_total = packed.numel() // nb
    out_shape = (*packed.shape[:-1], k_dim)
    if out is None or out.shape != out_shape:
        out = torch.empty(out_shape, dtype=torch.bfloat16, device=packed.device)
    block_bytes = 64
    grid = (n_total, triton.cdiv(nb, block_bytes))
    _unpack_1bit_rotated_kernel[grid](
        packed.view(torch.uint8).contiguous(),
        _triton_safe_sr(sr),
        sc.contiguous(),
        out,
        n_total,
        K=k_dim,
        GROUP_SIZE=group_size,
        BLOCK_BYTES=block_bytes,
        num_warps=4,
    )
    return out


def _decode_w4a8_rotated_pytorch(q: Tensor, sr: Tensor, sc: Tensor, cb: Tensor, group_size: int = 16) -> Tensor:
    """Pure-PyTorch decoder for 4-bit ComfyUI W4A8 bytes in rotated basis (CPU/Windows fallback)."""
    u8 = q.view(torch.uint8)
    lo = (u8 & 15).long()
    hi = (u8 >> 4).long()
    codes = torch.stack([lo, hi], dim=-1).reshape(*q.shape[:-1], q.shape[-1] * 2)
    sr_exp = sr.float().repeat_interleave(group_size, dim=-1)
    lv = cb.float()[codes]
    val = torch.round(lv * sr_exp).clamp(-127.0, 127.0) * sc.float().unsqueeze(-1)
    return val.to(torch.bfloat16)


def _unpack_dyn124_rotated(
    tier_id_sub: Tensor,
    tier_slot_sub: Tensor,
    t4_q: Tensor, t4_sr: Tensor, t4_sc: Tensor, cb4: Tensor, gs4: int,
    t2_q: Tensor, t2_sr: Tensor, t2_sc: Tensor, cb2: Tensor, gs2: int,
    t1_q: Tensor, t1_sr: Tensor, t1_sc: Tensor, gs1: int,
    use_triton: bool = True,
) -> Tensor:
    """Unpack a mixed active expert subset of a single head from Dynamic {1,2,4}-bit banks into BF16 rotated."""
    dev = t4_q.device
    n_rows = int(t4_q.shape[1])
    k_dim = int(t4_q.shape[2]) * 2
    n_act = int(tier_id_sub.numel())
    out = torch.empty((n_act, n_rows, k_dim), dtype=torch.bfloat16, device=dev)
    can_triton = use_triton and triton is not None and dev.type == "cuda" and str(dev) not in _TRITON_FAILED_DEVICES

    for tid_val in (4, 2, 1):
        pos = (tier_id_sub == tid_val).nonzero().flatten()
        if pos.numel() == 0:
            continue
        slots = tier_slot_sub.index_select(0, pos).long()
        if tid_val == 4:
            q_s = t4_q.index_select(0, slots)
            sr_s = t4_sr.index_select(0, slots)
            sc_s = t4_sc.index_select(0, slots)
            u = _unpack_w4a8_rotated_triton(q_s, sr_s, sc_s, cb4, group_size=gs4) if can_triton else _decode_w4a8_rotated_pytorch(q_s, sr_s, sc_s, cb4, group_size=gs4)
        elif tid_val == 2:
            q_s = t2_q.index_select(0, slots)
            sr_s = t2_sr.index_select(0, slots)
            sc_s = t2_sc.index_select(0, slots)
            u = _unpack_qtip_rotated_triton(q_s, sr_s, sc_s, cb2, group_size=gs2) if can_triton else _decode_qtip_pytorch(q_s, sr_s, sc_s, cb2, group_size=gs2)
        else:
            q_s = t1_q.index_select(0, slots)
            sr_s = t1_sr.index_select(0, slots)
            sc_s = t1_sc.index_select(0, slots)
            u = _unpack_1bit_rotated_triton(q_s, sr_s, sc_s, group_size=gs1) if can_triton else _decode_1bit_pytorch(q_s, sr_s, sc_s, group_size=gs1)
        out.index_copy_(0, pos, u)
        del q_s, sr_s, sc_s, u
    return out


_DYN124_TENSOR_SFX = (
    "weight_t4", "weight_s_rel_t4", "weight_s_channel_t4", "weight_codebook_t4",
    "weight_t2", "weight_s_rel_t2", "weight_s_channel_t2", "weight_codebook_qtip",
    "weight_t1", "weight_s_rel_t1", "weight_s_channel_t1",
    "weight_tier_id", "weight_tier_slot",
)
_ALL_QUANT_SUFFIXES = (
    "weight", "weight_b2", "weight_r2", "weight_idx", "weight_signs",
    "weight_s_rel", "weight_s_channel", "weight_codebook",
    "weight_codebook_b2", "weight_codebook_e8p", "weight_codebook_qtip",
    *_DYN124_TENSOR_SFX, "comfy_quant",
)


def _grouped_mm_rocblas(x: Tensor, w: Tensor, tile_table: Tensor) -> Tensor:
    """``x @ w[expert].T`` per expert span. FP32 rocBLAS, stored back as BF16."""
    rows, k = x.shape
    _, n, _ = w.shape
    note_rocblas_gemm()
    out = torch.empty(rows, n, dtype=torch.bfloat16, device=x.device)
    xf = x.float()
    for start, end, expert in expert_spans(tile_table):
        out[start:end] = torch.mm(xf[start:end], w[expert].float().t())
    return out


def _grouped_mm_triton(x: Tensor, w: Tensor, tile_table: Tensor, bm: int) -> Tensor:
    """Compute grouped matmul using Triton. ``x`` is ``[rows, K]``, ``w`` is ``[B, N, K]`` bf16."""
    rows, k = x.shape
    _, n, _ = w.shape
    if skip_triton_bf16_gemm(x.device):
        return _grouped_mm_rocblas(x, w, tile_table)
    num_tiles = tile_table.shape[0]
    # ROCm capability major >= 10 is RDNA2/3/4, not Blackwell. Never pick the SM100 tile on it.
    cc_major = torch.cuda.get_device_capability(x.device)[0] if x.is_cuda and not on_rocm() else 0
    if cc_major >= 10 and n >= 128 and (n % 128 == 0) and (k % 64 == 0):
        # Verified fastest Blackwell SM120 config (RTX 5090 / RTX PRO 4500 / RTX PRO 6000)
        bn, bk, num_warps, num_stages = 128, 64, 8, 3
    else:
        bn = 64 if n >= 64 else 32
        bk = 64 if k >= 64 else 32
        num_warps, num_stages = 4, 2
    out = torch.empty(rows, n, dtype=torch.bfloat16, device=x.device)
    grid = (num_tiles * (n // bn),)
    _grouped_gemm_kernel[grid](
        x, w, out, tile_table,
        N=n, K=k, BM=bm, BN=bn, BK=bk,
        num_warps=num_warps, num_stages=num_stages,
    )
    return out


def _small_to_card(values: list, dtype: torch.dtype, device: torch.device) -> Tensor:
    """A short list on the card without waiting for the work queued there. The driver copies unpinned memory before
    the call returns, so the list may be freed at once."""
    return torch.tensor(values, dtype=dtype).to(device, non_blocking=True)


def _build_tile_table(counts: list[int], device: torch.device) -> tuple[Tensor, int]:
    total_rows = sum(counts)
    bm = 32 if total_rows <= max(1, len(counts)) * 32 else 64
    tiles: list[tuple[int, int, int]] = []
    offset = 0
    for idx, n in enumerate(counts):
        if n > 0:
            end = offset + n
            for start in range(offset, end, bm):
                tiles.append((start, end, idx))
            offset = end
    tab = torch.tensor(tiles, dtype=torch.int32, device="cpu", pin_memory=device.type == "cuda")
    return tab.to(device, non_blocking=True), bm


def hadamard(size: int, device: torch.device) -> Tensor:
    key = (size, str(device))
    if key not in _HADAMARD_CACHE:
        base = torch.tensor(_H4, device=device, dtype=torch.float32)
        matrix = base
        while matrix.shape[0] < size:
            matrix = torch.kron(matrix, base)
        if matrix.shape[0] != size:
            raise ValueError(f"ConvRot group size must be a power of 4, got {size}.")
        _HADAMARD_CACHE[key] = (matrix / (size**0.5)).to(torch.bfloat16)
    return _HADAMARD_CACHE[key]


def rotate_groups(x: Tensor, size: int) -> Tensor:
    if not size:
        return x
    if size == 256 and not on_rocm() and x.is_cuda and x.dtype == torch.bfloat16 and x.shape[-1] % 256 == 0 and x.numel() >= 524288:
        try:
            from .entropack_kernels import fast_convrot_256

            return fast_convrot_256(x)
        except Exception:
            pass
    grouped = x.reshape(*x.shape[:-1], x.shape[-1] // size, size)
    h = hadamard(size, x.device)
    if h.dtype != x.dtype:
        h = h.to(x.dtype)
    return (grouped @ h).reshape(x.shape)


def unrotate(w: Tensor, size: int) -> Tensor:
    """The weights before ``rotate_groups``."""
    if not size:
        return w
    return (w.reshape(*w.shape[:-1], w.shape[-1] // size, size) @ hadamard(size, w.device).to(w.dtype).t()).reshape(w.shape)


def _dequant_eager_2d_chunk(
    qdata: Tensor,
    s_rel: Tensor,
    s_channel: Tensor,
    level_table: Tensor,
    group_size: int,
    convrot_groupsize: int,
    bits: int,
    uniform: bool,
    out_dtype: torch.dtype,
) -> Tensor:
    from comfy_kitchen.backends.eager import w4a8_int8
    from comfy_kitchen.tensor.w4a8_packed import _unpack_codes

    n_rows = qdata.shape[0]
    n_groups = s_rel.shape[1]
    k_cols = n_groups * group_size
    codes = _unpack_codes(qdata, k_cols, bits)
    if uniform:
        codes = codes - 1
    levels = w4a8_int8._grid_levels(level_table, s_rel)
    back_rot = torch.gather(
        levels, -1, codes.reshape(n_rows, n_groups, group_size).long(),
    ).reshape(n_rows, k_cols) * s_channel.float().unsqueeze(-1)
    back = rotate_groups(back_rot, convrot_groupsize) if convrot_groupsize else back_rot
    return back.to(out_dtype)


def dequant_w4a8(
    qdata: Tensor,
    s_rel: Tensor,
    s_channel: Tensor,
    codebook: Tensor | None,
    group_size: int = 16,
    convrot_groupsize: int = 256,
    bits: int = 4,
    out_dtype: torch.dtype = torch.bfloat16,
    row_budget_elems: int = 1 << 24,
) -> Tensor:
    """Dequantize a 2D or 3D ComfyUI grouped W*A8 tensor via ``comfy_kitchen`` (CUDA for 4-bit, eager for 3/5/6-bit)."""
    orig_leading = qdata.shape[:-1]
    n_groups = s_rel.shape[-1]
    k_cols = n_groups * group_size
    q_flat = qdata.reshape(-1, qdata.shape[-1])
    sr_flat = s_rel.reshape(-1, n_groups)
    sc_flat = s_channel.reshape(-1)
    total_rows = q_flat.shape[0]

    if bits == 4 and q_flat.is_cuda:

        cb = codebook.to(device=q_flat.device, dtype=torch.float32) if codebook is not None else None
        out = kitchen("dequantize_w4a8_int8_weight", q_flat.device)(
            q_flat, sr_flat, sc_flat, codebook=cb,
            group_size=group_size, convrot_groupsize=convrot_groupsize, output_dtype=out_dtype,
        )
        return out.reshape(*orig_leading, k_cols)

    from comfy_kitchen.backends.eager import w4a8_int8

    uniform = bits in w4a8_int8._UNIFORM_LEVELS
    if uniform:
        top = w4a8_int8._UNIFORM_LEVELS[bits]
        level_table = torch.arange(-top, top + 1, device=q_flat.device, dtype=torch.float32)
    else:
        level_table = codebook.to(device=q_flat.device, dtype=torch.float32)

    chunk_rows = max(1, row_budget_elems // max(k_cols, 1))
    if total_rows <= chunk_rows:
        out = _dequant_eager_2d_chunk(
            q_flat, sr_flat, sc_flat, level_table, group_size, convrot_groupsize, bits, uniform, out_dtype
        )
    else:
        out = torch.empty(total_rows, k_cols, dtype=out_dtype, device=q_flat.device)
        for start in range(0, total_rows, chunk_rows):
            end = min(start + chunk_rows, total_rows)
            out[start:end] = _dequant_eager_2d_chunk(
                q_flat[start:end], sr_flat[start:end], sc_flat[start:end],
                level_table, group_size, convrot_groupsize, bits, uniform, out_dtype,
            )
    return out.reshape(*orig_leading, k_cols)


def attention_with_sinks_sdpa(
    q: Tensor, k: Tensor, v: Tensor, sinks: Tensor, valid: int
) -> Tensor:
    """Exact grouped-query attention with attention sinks using PyTorch native FlashAttention LSE."""
    S, H, D = q.shape
    G = k.shape[1]
    rep = H // G
    qv = q[:valid]
    kv = k[:valid]
    vv = v[:valid]
    scale = D**-0.5

    if q.is_cuda:
        try:
            # Heads do not depend on each other: a large video goes through in groups, with the same result.
            groups = 8 // rep if valid > LARGE_VIDEO and rep in (1, 2, 4, 8) else G
            out = torch.empty(S, H, D, dtype=q.dtype, device=q.device)
            out[valid:] = 0
            for g0 in range(0, G, groups):
                g1 = min(g0 + groups, G)
                heads = slice(g0 * rep, g1 * rep)
                qh = qv[:, heads].permute(1, 0, 2).unsqueeze(0).contiguous()
                kh = kv[:, g0:g1].repeat_interleave(rep, dim=1).permute(1, 0, 2).unsqueeze(0).contiguous()
                vh = vv[:, g0:g1].repeat_interleave(rep, dim=1).permute(1, 0, 2).unsqueeze(0).contiguous()
                out_fa, lse_fa, *_ = torch.ops.aten._scaled_dot_product_flash_attention(
                    qh, kh, vh, 0.0, False, False, scale=scale
                )
                weight = torch.sigmoid(lse_fa[0].float() - sinks[heads].float()[:, None])
                out[:valid, heads] = (out_fa[0].float() * weight[..., None]).permute(1, 0, 2).to(q.dtype)
                del qh, kh, vh, out_fa, lse_fa, weight
            return out
        except torch.cuda.OutOfMemoryError:
            raise
        except Exception:
            pass

    out = qh = kh = vh = None  # free what the attempt above made
    return without_flash(q, k, v, sinks, valid)


def _set_module_param(root: torch.nn.Module, dotted: str, tensor: Tensor) -> None:
    parent_name, _, attr = dotted.rpartition(".")
    parent = root.get_submodule(parent_name) if parent_name else root
    if attr in parent._buffers:
        parent._buffers[attr] = tensor
    else:
        setattr(parent, attr, torch.nn.Parameter(tensor, requires_grad=False))


def _clear_module_to_meta(module: torch.nn.Module) -> None:
    for name, p in list(module._parameters.items()):
        if p is not None and p.device.type != "meta":
            module._parameters[name] = torch.nn.Parameter(
                torch.empty(p.shape, dtype=p.dtype, device="meta"), requires_grad=False
            )
    for name, b in list(module._buffers.items()):
        if b is not None and b.device.type != "meta":
            module._buffers[name] = torch.empty(b.shape, dtype=b.dtype, device="meta")
    for child in module.children():
        _clear_module_to_meta(child)


def _tensor_bytes(t: Tensor | None) -> int:
    return 0 if t is None else t.numel() * t.element_size()


def _mem_available_bytes() -> int | None:
    """Free RAM, counting the experts kept from the last video: this one takes them over."""
    free = _really_free_bytes()
    return None if free is None else free + kept_ram.held()


def _really_free_bytes() -> int | None:
    avail: int | None = None
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) * 1024
                    break
    except OSError:
        pass
    if avail is None:
        try:
            import psutil  # type: ignore

            avail = int(psutil.virtual_memory().available)
        except Exception:
            if os.name == "nt":
                try:
                    import ctypes

                    class _MEMORYSTATUSEX(ctypes.Structure):
                        _fields_ = [
                            ("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                        ]

                    stat = _MEMORYSTATUSEX()
                    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                        avail = int(stat.ullAvailPhys)
                except Exception:
                    pass
    # Also honour Docker/container cgroup v2 or v1 memory limits (including reclaimable page cache)
    cg = Path("/sys/fs/cgroup")
    if cg.is_dir():
        try:
            if (cg / "memory.max").is_file():
                lim_s = (cg / "memory.max").read_text(encoding="utf-8").strip()
                if lim_s != "max":
                    limit = int(lim_s)
                    used = int((cg / "memory.current").read_text(encoding="utf-8").strip())
                    stats = dict(r.split() for r in (cg / "memory.stat").read_text(encoding="utf-8").splitlines() if len(r.split()) == 2)
                    reclaim = int(stats.get("file", 0)) or (int(stats.get("inactive_file", 0)) + int(stats.get("active_file", 0)))
                    cg_avail = max(0, limit - used + min(used, reclaim))
                    avail = cg_avail if avail is None else min(avail, cg_avail)
            elif (cg / "memory" / "memory.limit_in_bytes").is_file():
                cg1 = cg / "memory"
                limit = int((cg1 / "memory.limit_in_bytes").read_text(encoding="utf-8").strip())
                used = int((cg1 / "memory.usage_in_bytes").read_text(encoding="utf-8").strip())
                if limit < (1 << 60):
                    stats = dict(r.split() for r in (cg1 / "memory.stat").read_text(encoding="utf-8").splitlines() if len(r.split()) == 2)
                    reclaim = int(stats.get("total_cache", stats.get("cache", 0))) or int(stats.get("total_inactive_file", 0))
                    cg_avail = max(0, limit - used + min(used, reclaim))
                    avail = cg_avail if avail is None else min(avail, cg_avail)
        except (OSError, ValueError):
            pass
    return avail


LOCK_RAM = False


def may_lock_ram() -> bool:
    """Whether to page-lock the weights in RAM (MAGI2_LOCK_RAM=1). Later steps are a little faster, but locking 100 GB
    takes half a minute in the first one, and Windows and WSL allow only a part of the RAM."""
    return LOCK_RAM or os.environ.get("MAGI2_LOCK_RAM", "0") == "1"


def _can_use_triton(device: torch.device) -> bool:
    if triton is None or device.type != "cuda" or str(device) in _TRITON_FAILED_DEVICES:
        return False
    return torch.cuda.get_device_capability(device)[0] >= 8


EXPERT_REUSE_MODE = "Expert Reuse (1.5x, Live Attn)"

CACHE_MODES = [
    "Off (Exact)",
    "Fast (1.5x)",
    "Turbo (1.9x)",
    EXPERT_REUSE_MODE,
]


def moe_reuse_schedule(total_steps: int, warmup: int = 4) -> set[int]:
    """0-based steps that reuse the prior step's MoE routed output while keeping Attention + MLP + Audio live.

    For ``total_steps=16, warmup=4``, returns ``{4, 6, 8, 10, 12, 14}`` (10 full MoE SSD reads + 6 reuse steps).
    Warmup steps ``0..warmup-1`` and final step ``total_steps-1`` are always full exact.
    """
    last = max(0, int(total_steps) - 1)
    return {s for s in range(int(warmup), last) if (s - int(warmup)) % 2 == 0}

_CACHE_PRESETS: dict[str, tuple[int, int, int, float]] = {
    # mode: (warmup_steps, tail_steps, max_consecutive_skips, h2_rel_l1_threshold)
    "Fast (1.5x)": (4, 3, 1, 0.065),
    "Turbo (1.9x)": (3, 2, 2, 0.080),
}


class StreamingMagi2Wrapper:
    """Streams MAGI-2 W4A8 layers using Triton grouped GEMM + activation-side Hadamard (with ck CUDA fallback)."""

    _BITS_BY_FORMAT = {
        "quip_e8p_2bit": 2,
        "qtip_tcq_2bit": 2,
        "qtip_tcq_15bit": 2,
        "dyn_124_qtip": 2,
        "w3a8_int8": 3,
        "asym_w4a8_int8": 4,
        "prog_w24_int8": 4,
        "w5a8_int8": 5,
        "w6a8_int8": 6,
    }

    def __init__(
        self,
        model: torch.nn.Module,
        safetensors_path: str | Path,
        device: torch.device,
        ram_cache_gb: float = 0.0,
        vram_cache_gb: float = 0.0,
        top_k_override: int | None = None,
        experts_per_batch: int = 64,
        token_chunk: int = 1024,
        prefetch: bool = True,
        fast_grouped_mm: bool = True,
        interrupt_cb: Callable[[], None] | None = None,
        layer_progress_cb: Callable[[int, int], None] | None = None,
        direct_io: bool = True,
        cache_mode: str = "Off (Exact)",
        total_steps: int = 16,
        cache_alpha: float = 0.0,
        cache_threshold: float | None = None,
        batch_size: int = 1,
        loras: list[dict] | None = None,
        prog_full_tail_steps: int = 4,
        progressive_experts_dir: str | Path | None = None,
        progressive_bpw: str = "Off",
        direct_read: DirectRead | None = None,
    ) -> None:
        self.model = model
        self.direct_io = bool(direct_io)
        # Keep the original call shape for launchers wrapping the reader.
        options = {"direct_read": direct_read} if direct_read is not None else {}
        self.reader = PreadSafetensors(safetensors_path, direct_io=self.direct_io, **options)
        self._model_name = str(safetensors_path)
        kept_ram.drop(all_but=self._model_name)
        self.device = device
        self.ram_cache_bytes = int(max(0.0, ram_cache_gb) * (1024**3))
        self.vram_cache_bytes = int(max(0.0, vram_cache_gb) * (1024**3))
        self.top_k_override = top_k_override
        self.experts_per_batch = max(8, min(256, int(experts_per_batch)))
        self.token_chunk = max(256, int(token_chunk))
        self.prefetch = bool(prefetch) and device.type == "cuda"
        self.fast_grouped_mm = bool(fast_grouped_mm)
        self.interrupt_cb = interrupt_cb
        self.layer_progress_cb = layer_progress_cb
        self.cache_mode = cache_mode if (cache_mode in _CACHE_PRESETS or cache_mode == EXPERT_REUSE_MODE) else "Off (Exact)"
        self.total_steps = max(1, int(total_steps))
        self._expert_reuse_mode = self.cache_mode == EXPERT_REUSE_MODE
        self._reuse_steps: set[int] = moe_reuse_schedule(self.total_steps) if self._expert_reuse_mode else set()
        self._reuse_moe_this_step = False
        self._capture_moe_this_step = False
        self._moe_out_cache: dict[int, Tensor] = {}
        self._moe_out_cache_batch: dict[int, list[Tensor]] = {}
        self._lora_map: dict[str, list[tuple[Tensor, Tensor, float, int, int]]] = {}
        if loras:
            from .lora import load_lora_entries

            self._lora_map = load_lora_entries(loras)
        self.cache_alpha = float(cache_alpha)
        self.cache_threshold_override = cache_threshold
        self.batch_size = max(1, int(batch_size))
        self.prog_full_tail_steps = max(0, int(prog_full_tail_steps))

        # Auto-cap RAM cache so consumer machines always retain >= 8 GiB free RAM
        # (plus headroom for multi-clip CPU hidden states and First-Block Cache residuals)
        extra_clips = max(0, self.batch_size - 1)
        per_extra_gb = 2.8 if self.cache_mode in _CACHE_PRESETS else 1.4
        self._ram_reserve_bytes = int((8.0 + per_extra_gb * extra_clips) * (1024**3))
        if self.ram_cache_bytes > 0:
            avail = _mem_available_bytes()
            if avail is not None:
                safe_cap = max(0, avail - self._ram_reserve_bytes)
                if self.ram_cache_bytes > safe_cap:
                    print(
                        f"[MAGI2-W4A8] Capping ram_cache_gb from {self.ram_cache_bytes / (1024**3):.1f} GiB "
                        f"to {safe_cap / (1024**3):.1f} GiB (leaving {self._ram_reserve_bytes / (1024**3):.1f} GiB free host RAM for batch={self.batch_size}).",
                        flush=True,
                    )
                    self.ram_cache_bytes = safe_cap

        self._prog_reader = None
        if progressive_experts_dir and progressive_bpw and progressive_bpw != "Off":
            from .progressive_experts import PROGRESSIVE_BPW_PRESETS, ProgressiveExpertsReader

            target_bpw = PROGRESSIVE_BPW_PRESETS.get(progressive_bpw)
            if target_bpw is not None:
                p_main = Path(safetensors_path)
                non_moe_est = p_main.stat().st_size if p_main.is_file() else 0
                if non_moe_est > 45 * (1024**3):
                    non_moe_est = 36 * (1024**3)
                prog_ram_gb = max(0.0, (self.ram_cache_bytes - non_moe_est) / (1024**3))
                self._prog_reader = ProgressiveExpertsReader(
                    experts_dir=progressive_experts_dir,
                    device=device,
                    target_bpw=target_bpw,
                    ram_cache_gb=prog_ram_gb,
                    vram_cache_gb=self.vram_cache_bytes / 2**30,
                    direct_io=direct_io,
                    experts_per_batch=self.experts_per_batch,
                    token_chunk=self.token_chunk,
                    fast_grouped_mm=self.fast_grouped_mm,
                )

        self._layer_moe_vram: dict[int, dict[str, Tensor | None]] = {}
        self._layer_moe_vram_bytes = 0
        self._layer_moe_ram: dict[int, dict[str, Tensor | None]] = {}
        self._layer_moe_ram_bytes = 0
        self._reused_ram_bytes = 0
        self._layer_non_moe_cache: dict[int, dict[str, Tensor]] = {}
        self._layer_non_moe_cache_bytes = 0
        self._dense_on_card: set[int] = set()  # layers of _layer_non_moe_cache that are on the card
        self._dense_on_card_bytes = 0
        self._dense_total: int | None = None
        self._prefer_resident_experts = False
        self._copy_stream = torch.cuda.Stream(device=device) if device.type == "cuda" else None
        self._slot_events: list[torch.cuda.Event | None] = (
            [torch.cuda.Event(), torch.cuda.Event(), torch.cuda.Event()] if device.type == "cuda" else [None, None, None]
        )
        self._slot_pending: list[bool] = [False, False, False]
        self._io_pool = ThreadPoolExecutor(max_workers=1) if self.prefetch else None
        self._non_moe_pool = ThreadPoolExecutor(max_workers=1) if self.prefetch else None
        self._next_non_moe_fut = None
        self._next_non_moe_idx: int | None = None
        self._next_head0_fut = None
        self._next_head0_idx: int | None = None
        self._next_head0_range: tuple[int, int] | None = None
        self._pinned_stage: list[dict[str, Tensor]] = []
        self._direct_stage: list[dict[str, AlignedPinnedBuffer]] = []
        self._layer_keys: dict[int, list[str]] = {}
        self._layer_markers: dict[int, dict[str, dict]] = {}
        self._orig_linear_forwards: dict[tuple[int, str], Callable] = {}
        self._orig_mlp_forwards: dict[int, Callable] = {}
        self._triton_warned = False
        if triton is None and device.type == "cuda":
            _tell_once("Triton is not installed. The video is the same, but every step takes longer"
                       + (". Install it with: pip install triton-windows" if os.name == "nt" else ". Install it with: pip install triton"))
        self._first_step_t0: float | None = None
        self._first_step_done = False
        # From the second step on it is known which layers stay in memory: a thread then loads the others ahead.
        self._heads: HeadStream | None = None
        self._codebooks: dict[int, tuple[Tensor | None, Tensor | None]] = {}
        self._small_card = device.type != "cuda" or torch.cuda.get_device_properties(device).total_memory < 20 * 1024**3
        if (
            self.prefetch
            and self._prog_reader is None
            and self.batch_size == 1
            and self.cache_mode == "Off (Exact)"
            and os.environ.get("MAGI2_HEAD_STREAM", "1") != "0"
        ):
            self._heads = HeadStream(device, self._copy_stream, self._describe_head, self._fill_head, slots=3 if self._small_card else 5)
            self._few_slots = self._heads.count

        # First-Block Residual Caching state (kept on CPU -> 0.00 GiB extra VRAM!)
        moe_indices = [i for i, lyr in enumerate(self.model.block.layers) if hasattr(lyr.mlp, "moe_mlp")]
        self._moe_indices: list[int] = moe_indices
        self._moe_first: int | None = moe_indices[0] if moe_indices else None
        self._moe_last: int | None = moe_indices[-1] if moe_indices else None
        self._dense_indices: set[int] = set(range(len(self.model.block.layers))) - set(moe_indices)
        self._step_idx = 0
        self._consec_skips = 0
        self._total_skips = 0
        self._skip_moe_this_step = False
        self._cur_h2_cpu: Tensor | None = None
        self._prev_h2_cpu: Tensor | None = None
        self._prev_r_cpu: Tensor | None = None
        self._prev2_r_cpu: Tensor | None = None
        self._batch_prev_h2_cpu: list[Tensor] | None = None
        self._batch_prev_r_cpu: list[Tensor] | None = None
        self._batch_prev2_r_cpu: list[Tensor] | None = None
        # Active modality slice boundaries for audio/text W4A16 outlier protection (SGLang Day-0 insight)
        self._cur_v_len: int | None = None
        self._cur_total_s: int | None = None
        self.profile = None  # an ExpertsProfile or a ProfileRecorder
        self._profile_ctx = None
        self._change = None  # see _with_profile
        self._making_profile = False
        self._force_w4a16: bool = False

        for key in self.reader.keys():
            if key.startswith("block.layers."):
                li = int(key.split(".")[2])
                self._layer_keys.setdefault(li, []).append(key)
                if key.endswith(".comfy_quant"):
                    prefix = key.removesuffix(".comfy_quant")
                    self._layer_markers.setdefault(li, {})[prefix] = self.reader.read_quant_marker(prefix) or {}

        for key in self.reader.keys():
            if key.startswith(("pre_adapter.", "post_adapter.")):
                _set_module_param(self.model, key, self.reader.read_tensor(key, device))
        self.model.pre_adapter.rope.to_empty(device=device)
        self.model.reset_buffers()

        self._install_layer_wrappers()

    def supports_dynamic_cache(self) -> bool:
        """Only use the full-bank budget with the uniform QTIP streaming layout."""
        return self._prog_reader is None and bool(self._moe_indices) and all(
            self._layer_markers.get(i, {}).get(f"block.layers.{i}.mlp.moe_mlp.{bank}", {}).get("format")
            in ("qtip_tcq_2bit", "qtip_tcq_15bit")
            for i in self._moe_indices for bank in ("W_gate_up", "W_down")
        )

    def set_vram_cache_gb(self, gb: float, *, prefer_resident_experts: bool = False) -> None:
        """Plan resident weights and extra prefetch slots before the first step."""
        self.vram_cache_bytes = int(max(0.0, gb) * 1024**3)
        self._prefer_resident_experts = prefer_resident_experts
        if self._prog_reader is not None:
            self._prog_reader._gpu_budget = self.vram_cache_bytes

    _LAYER_SLOTS = 18  # a layer has 16 heads
    _few_slots = 0

    def _dense_bytes(self, layer_idx: int) -> int:
        """Bytes of a layer without its experts."""
        experts = tuple(f"block.layers.{layer_idx}.mlp.moe_mlp.{bank}." for bank in ("W_gate_up", "W_down"))
        spans = (self.reader.tensor_info(k)["data_offsets"] for k in self._layer_keys.get(layer_idx, ())
                 if not k.startswith(experts) and not k.endswith(".comfy_quant"))
        return sum(end - start for start, end in spans)

    def _expert_card_bytes(self) -> int:
        """Card memory for experts. The other weights go first: they are few, and every layer waits for them."""
        if self._prog_reader is not None or self.device.type != "cuda" or self.vram_cache_bytes <= 0:
            return self.vram_cache_bytes
        if self._dense_total is None:
            self._dense_total = sum(self._dense_bytes(i) for i in range(len(self.model.block.layers)))
        if self._prefer_resident_experts:
            # Keep the baseline stream slots. Allocate *extra* slots only after step one
            # has placed all complete banks that fit alongside the common weights.
            return max(0, self.vram_cache_bytes - self._dense_total)
        return max(0, self.vram_cache_bytes - self._dense_total - self._more_slots() * self._head_bytes())

    def _head_bytes(self) -> int:
        first = next((i for i, layer in enumerate(self.model.block.layers) if hasattr(layer.mlp, "moe_mlp")), None)
        if first is None:
            return 0
        return sum(torch.Size(shape).numel() * torch.empty(0, dtype=dtype).element_size() for _, shape, dtype in self._describe_head((first, 0)))

    def _more_slots(self) -> int:
        """Heads that may wait on the card beyond the usual few. With a whole layer waiting, the copies go on during
        the attention instead of stopping when the few places are full."""
        if self._heads is None or self._dense_total is None:
            return 0
        room = self.vram_cache_bytes - self._dense_total
        if self._prefer_resident_experts:
            room -= self._layer_moe_vram_bytes
        return min(self._LAYER_SLOTS - self._few_slots, max(0, room // max(1, self._head_bytes())))

    def _keep_dense_on_card(self, layer_idx: int, data: dict[str, Tensor]) -> dict[str, Tensor] | None:
        size = sum(_tensor_bytes(v) for v in data.values())
        if self._prog_reader is not None or self.device.type != "cuda":
            return None
        if self._dense_on_card_bytes + self._layer_moe_vram_bytes + size > self.vram_cache_bytes:
            return None
        kept = {k: v.to(self.device) for k, v in data.items()}
        self._layer_non_moe_cache[layer_idx] = kept
        self._dense_on_card.add(layer_idx)
        self._dense_on_card_bytes += size
        return kept

    def free_card(self) -> None:
        """After an out of memory error: no weights stay on the card any more."""
        self._drain_prefetches()
        if self._heads is not None and self._prefer_resident_experts:
            # stop() alone retains the expanded pinned and device buffers for the next pass.
            self._heads.close()
            self._heads = None
        for i in self._dense_on_card:
            self._layer_non_moe_cache.pop(i, None)
        self._dense_on_card.clear()
        self._dense_on_card_bytes = 0
        self._layer_moe_vram.clear()
        self._layer_moe_vram_bytes = 0
        self.set_vram_cache_gb(0.0)

    def keep_ram_free(self, extra_bytes: int) -> None:
        """Before the first step only: RAM that the model may not fill, because a long video needs it."""
        self._ram_reserve_bytes += int(extra_bytes)
        avail = _mem_available_bytes()
        if avail is not None:
            self.ram_cache_bytes = min(self.ram_cache_bytes, max(0, avail - self._ram_reserve_bytes))

    def set_part_sizes(self, experts: int, tokens: int) -> None:
        """Before the first step only: how much is computed at a time. Changes memory and speed, not the video."""
        for part in (self, self._prog_reader):
            if part is not None:
                part.experts_per_batch, part.token_chunk = max(8, int(experts)), max(256, int(tokens))

    def close(self) -> None:
        if self._heads is not None:
            self._heads.close()
            self._heads = None
        if self._next_non_moe_fut is not None:
            try:
                self._next_non_moe_fut.result()
            except Exception:
                pass
            self._next_non_moe_fut = None
            self._next_non_moe_idx = None
        if self._next_head0_fut is not None:
            try:
                self._next_head0_fut.result()
            except Exception:
                pass
            self._next_head0_fut = None
            self._next_head0_idx = None
            self._next_head0_range = None
        if self._io_pool is not None:
            self._io_pool.shutdown(wait=True)
            self._io_pool = None
        if self._non_moe_pool is not None:
            self._non_moe_pool.shutdown(wait=True)
            self._non_moe_pool = None
        self._slot_pending = [False, False, False]
        self._pinned_stage.clear()
        for slot_map in self._direct_stage:
            for abuf in slot_map.values():
                abuf.release()
        self._direct_stage.clear()
        self._layer_moe_vram.clear()
        kept_ram.put(self._model_name, self._layer_moe_ram)
        if kept_ram.KEEP:
            print(f"[MAGI2-W4A8] Expert RAM: reused={self._reused_ram_bytes / 2**30:.2f} GiB, "
                  f"retained={kept_ram.held() / 2**30:.2f} GiB for the next run", flush=True)
        self._layer_moe_ram.clear()
        self._layer_non_moe_cache.clear()
        self._layer_moe_vram_bytes = 0
        self._layer_moe_ram_bytes = 0
        self._layer_non_moe_cache_bytes = 0
        self._dense_on_card: set[int] = set()  # layers of _layer_non_moe_cache that are on the card
        self._dense_on_card_bytes = 0
        self._dense_total: int | None = None
        self._orig_linear_forwards.clear()
        self._orig_mlp_forwards.clear()
        self._cur_h2_cpu = None
        self._prev_h2_cpu = None
        self._prev_r_cpu = None
        self._prev2_r_cpu = None
        self._batch_prev_h2_cpu = None
        self._batch_prev_r_cpu = None
        self._batch_prev2_r_cpu = None
        self._moe_out_cache.clear()
        self._moe_out_cache_batch.clear()
        self._lora_map.clear()
        if hasattr(self, "_batch_head_bufs"):
            self._batch_head_bufs.clear()
        if self._prog_reader is not None:
            self._prog_reader.close()
            self._prog_reader = None
        self.reader.close()

    def _with_profile(self, run, li: int, moe: torch.nn.Module):
        """``run`` with an experts profile, or while one is made: it calls ``self._change`` for the hidden values."""
        def _run(*args):
            profile = self.profile
            if profile is None or not profile.works_in(self._step_idx):
                return run(*args)
            making = hasattr(profile, "groups")
            group = None
            if making:
                from .experts_profile import picture_groups

                ctx = self._profile_ctx
                group = picture_groups(ctx.sizes, getattr(ctx, "rows", None), profile.groups, self.device)

            def change(hid: Tensor, head: int, order: Tensor, ids: Tensor, probs: Tensor, down, clip: int | None = None) -> None:
                """``order``: which of the (token, choice) pairs of ``ids`` [tokens, top_k] the rows are."""
                more = {"down": down, "group": group} if making else {"total": ids.shape[0], "clip": clip or 0}
                profile.rows(hid, moe.head_start + head, ids.flatten()[order].long(), order // moe.top_k,
                             self._cur_v_len if clip is None else self._clip_pictures[clip], weights=probs.flatten()[order], **more)

            profile.begin_layer(li, self.device, moe.num_experts, moe.d_expert)
            self._change, self._making_profile = change, making
            try:
                out = run(*args)
                if not making:
                    # one clip: [tokens, heads, width]. Several: the heads of every clip were changed in place
                    clips = [out.transpose(0, 1)] if out is not None else args[3]
                    for b, heads in enumerate(clips):
                        for h in range(heads.shape[0]):
                            profile.finish(heads[h], moe.head_start + h, b)
                return out
            finally:
                self._change, self._making_profile = None, False
                profile.end_layer()

        return _run

    def _want_prog_full(self) -> bool:
        return self._step_idx >= max(0, self.total_steps - self.prog_full_tail_steps)

    def _read_moe_pack(
        self, gu_prefix: str, dn_prefix: str, is_prog: bool = False, is_e8p: bool = False, is_qtip: bool = False,
        lock: bool = False, pageable: bool = False,
    ) -> dict[str, Tensor | None]:
        """``lock``: into page-locked RAM, which the card reads by itself."""
        if pageable:
            # WDDM charges registered host pages against the shared GPU memory budget.
            # Only the existing per-head transfer slots need to be pinned, not every expert.
            return kept_ram.OwnedPack({
                f"{side}_{key}": self.reader.read_tensor_owned(f"{prefix}.{suffix}")
                for side, prefix in (("gu", gu_prefix), ("dn", dn_prefix))
                for key, suffix in (("q", "weight"), ("sr", "weight_s_rel"), ("sc", "weight_s_channel"),
                                    ("cb", "weight_codebook_qtip"))
            })
        read_big = (lambda n: self.reader.read_tensor_direct(n, AlignedPinnedBuffer(pin_memory=True))) if lock and self.reader.has_direct_io else self.reader.read_tensor_direct if self.reader.has_direct_io else (lambda n: self.reader.read_tensor(n, "cpu"))
        if is_e8p:
            return {
                "gu_q": read_big(f"{gu_prefix}.weight_idx"),
                "gu_sgn": read_big(f"{gu_prefix}.weight_signs"),
                "gu_sr": read_big(f"{gu_prefix}.weight_s_rel"),
                "gu_sc": self.reader.read_tensor(f"{gu_prefix}.weight_s_channel", "cpu"),
                "gu_cb": self.reader.read_tensor(f"{gu_prefix}.weight_codebook_e8p", "cpu"),
                "dn_q": read_big(f"{dn_prefix}.weight_idx"),
                "dn_sgn": read_big(f"{dn_prefix}.weight_signs"),
                "dn_sr": read_big(f"{dn_prefix}.weight_s_rel"),
                "dn_sc": self.reader.read_tensor(f"{dn_prefix}.weight_s_channel", "cpu"),
                "dn_cb": self.reader.read_tensor(f"{dn_prefix}.weight_codebook_e8p", "cpu"),
            }
        if is_qtip:
            return {
                "gu_q": read_big(f"{gu_prefix}.weight"),
                "gu_sr": read_big(f"{gu_prefix}.weight_s_rel"),
                "gu_sc": self.reader.read_tensor(f"{gu_prefix}.weight_s_channel", "cpu"),
                "gu_cb": self.reader.read_tensor(f"{gu_prefix}.weight_codebook_qtip", "cpu"),
                "dn_q": read_big(f"{dn_prefix}.weight"),
                "dn_sr": read_big(f"{dn_prefix}.weight_s_rel"),
                "dn_sc": self.reader.read_tensor(f"{dn_prefix}.weight_s_channel", "cpu"),
                "dn_cb": self.reader.read_tensor(f"{dn_prefix}.weight_codebook_qtip", "cpu"),
            }
        if is_prog:
            return {
                "gu_q": read_big(f"{gu_prefix}.weight_b2"),
                "gu_sr": read_big(f"{gu_prefix}.weight_s_rel"),
                "gu_sc": self.reader.read_tensor(f"{gu_prefix}.weight_s_channel", "cpu"),
                "gu_cb": self.reader.read_tensor(f"{gu_prefix}.weight_codebook_b2", "cpu"),
                "gu_cb16": self.reader.read_tensor(f"{gu_prefix}.weight_codebook", "cpu"),
                "dn_q": read_big(f"{dn_prefix}.weight_b2"),
                "dn_sr": read_big(f"{dn_prefix}.weight_s_rel"),
                "dn_sc": self.reader.read_tensor(f"{dn_prefix}.weight_s_channel", "cpu"),
                "dn_cb": self.reader.read_tensor(f"{dn_prefix}.weight_codebook_b2", "cpu"),
                "dn_cb16": self.reader.read_tensor(f"{dn_prefix}.weight_codebook", "cpu"),
            }
        return {
            "gu_q": read_big(f"{gu_prefix}.weight"),
            "gu_sr": read_big(f"{gu_prefix}.weight_s_rel"),
            "gu_sc": self.reader.read_tensor(f"{gu_prefix}.weight_s_channel", "cpu"),
            "gu_cb": self.reader.read_tensor(f"{gu_prefix}.weight_codebook", "cpu") if f"{gu_prefix}.weight_codebook" in self.reader else None,
            "dn_q": read_big(f"{dn_prefix}.weight"),
            "dn_sr": read_big(f"{dn_prefix}.weight_s_rel"),
            "dn_sc": self.reader.read_tensor(f"{dn_prefix}.weight_s_channel", "cpu"),
            "dn_cb": self.reader.read_tensor(f"{dn_prefix}.weight_codebook", "cpu") if f"{dn_prefix}.weight_codebook" in self.reader else None,
        }

    def _ensure_pinned_stage(self, slot: int, ref_pack: dict[str, Tensor | None], count: int) -> dict[str, Tensor]:
        while len(self._pinned_stage) <= slot:
            self._pinned_stage.append({})
        buf = self._pinned_stage[slot]
        keys = ("gu_q", "gu_sr", "gu_sc", "dn_q", "dn_sr", "dn_sc")
        if ref_pack.get("gu_sgn") is not None and ref_pack.get("dn_sgn") is not None:
            keys = (*keys, "gu_sgn", "dn_sgn")
        for k in keys:
            src = ref_pack[k]
            assert src is not None
            want_shape = (count, *src.shape[1:])
            cur = buf.get(k)
            if cur is None or cur.shape != want_shape or cur.dtype != src.dtype:
                buf[k] = alloc_exact_pinned(want_shape, src.dtype, pin_memory=True)
        return buf

    def _load_moe_batch_cpu(
        self,
        gu_prefix: str,
        dn_prefix: str,
        pack: dict[str, Tensor | None] | None,
        e0: int,
        e1: int,
        slot: int,
    ) -> dict[str, Tensor]:
        count = e1 - e0
        if pack is not None:
            pkeys = ("gu_q", "gu_sr", "gu_sc", "dn_q", "dn_sr", "dn_sc")
            if pack.get("gu_sgn") is not None and pack.get("dn_sgn") is not None:
                pkeys = (*pkeys, "gu_sgn", "dn_sgn")
            if self.prefetch:
                with torch.inference_mode():
                    stage = self._ensure_pinned_stage(slot, pack, count)
                    for k in pkeys:
                        stage[k].copy_(pack[k][e0:e1])
                return stage
            return {k: pack[k][e0:e1] for k in pkeys}

        # Zero-cache streaming directly from disk into reusable pinned buffers (minimal host RAM!)
        is_e8p = f"{gu_prefix}.weight_idx" in self.reader and f"{dn_prefix}.weight_idx" in self.reader
        is_prog = (not is_e8p) and f"{gu_prefix}.weight_b2" in self.reader and f"{dn_prefix}.weight_b2" in self.reader
        w_sfx = "weight_idx" if is_e8p else ("weight_b2" if is_prog else "weight")
        keys = {
            "gu_q": f"{gu_prefix}.{w_sfx}",
            "gu_sr": f"{gu_prefix}.weight_s_rel",
            "gu_sc": f"{gu_prefix}.weight_s_channel",
            "dn_q": f"{dn_prefix}.{w_sfx}",
            "dn_sr": f"{dn_prefix}.weight_s_rel",
            "dn_sc": f"{dn_prefix}.weight_s_channel",
        }
        if is_e8p:
            keys["gu_sgn"] = f"{gu_prefix}.weight_signs"
            keys["dn_sgn"] = f"{dn_prefix}.weight_signs"
        if self.reader.has_direct_io:
            while len(self._direct_stage) <= slot:
                self._direct_stage.append({})
            dstage = self._direct_stage[slot]
            pin = self.device.type == "cuda"
            reqs = []
            klist = list(keys.keys())
            for k in klist:
                abuf = dstage.get(k)
                if abuf is None:
                    abuf = AlignedPinnedBuffer(pin_memory=pin)
                    dstage[k] = abuf
                reqs.append((keys[k], e0, e1, abuf))
            tensors = self.reader.read_slice0_batch_direct(reqs)
            return dict(zip(klist, tensors))
        if self.prefetch:
            while len(self._pinned_stage) <= slot:
                self._pinned_stage.append({})
            stage = self._pinned_stage[slot]
            for k, tname in keys.items():
                info = self.reader.tensor_info(tname)
                want_shape = (count, *info["shape"][1:])
                cur = stage.get(k)
                dtype_map = {"I8": torch.int8, "U8": torch.uint8, "F8_E4M3": torch.float8_e4m3fn, "F32": torch.float32, "BF16": torch.bfloat16}
                dt = dtype_map[info["dtype"]]
                if cur is None or cur.shape != want_shape or cur.dtype != dt:
                    cur = alloc_exact_pinned(want_shape, dt, pin_memory=True)
                    stage[k] = cur
                self.reader.read_slice0_range(tname, e0, e1, device="cpu", out=cur)
            return stage
        return {k: self.reader.read_slice0_range(tname, e0, e1, device="cpu") for k, tname in keys.items()}

    def _codebooks_on_card(self, layer_idx: int, read) -> tuple[Tensor | None, Tensor | None]:
        """A few KB per layer, kept: a small copy would wait behind the large ones of the next heads."""
        if layer_idx not in self._codebooks:
            self._codebooks[layer_idx] = tuple(t.to(self.device, dtype=torch.float32) if t is not None else None for t in read())
        return self._codebooks[layer_idx]

    def _get_layer_moe_source(
        self, layer_idx: int, gu_prefix: str, dn_prefix: str
    ) -> tuple[dict[str, Tensor | None] | None, Tensor | None, Tensor | None]:
        """Returns ``(cached_pack_or_None, gu_cb_gpu, dn_cb_gpu)``."""
        if layer_idx in self._layer_moe_vram:
            p = self._layer_moe_vram[layer_idx]
            return p, p["gu_cb"], p["dn_cb"]
        if layer_idx in self._layer_moe_ram:
            p = self._layer_moe_ram[layer_idx]
            return p, *self._codebooks_on_card(layer_idx, lambda: (p["gu_cb"], p["dn_cb"]))

        # Check if layer fits in VRAM cache or RAM cache; otherwise stream per-head directly from disk!
        is_e8p = f"{gu_prefix}.weight_idx" in self.reader and f"{dn_prefix}.weight_idx" in self.reader
        is_qtip = (not is_e8p) and f"{gu_prefix}.weight_codebook_qtip" in self.reader and f"{dn_prefix}.weight_codebook_qtip" in self.reader
        is_prog = (not is_e8p) and (not is_qtip) and f"{gu_prefix}.weight_b2" in self.reader and f"{dn_prefix}.weight_b2" in self.reader
        cb_sfx = "weight_codebook_e8p" if is_e8p else ("weight_codebook_qtip" if is_qtip else ("weight_codebook_b2" if is_prog else "weight_codebook"))
        gu_cb, dn_cb = self._codebooks_on_card(layer_idx, lambda: tuple(
            self.reader.read_tensor(f"{p}.{cb_sfx}", "cpu") if f"{p}.{cb_sfx}" in self.reader else None for p in (gu_prefix, dn_prefix)
        ))

        if self._heads is not None and self._heads.active:  # the thread is already reading this layer
            return None, gu_cb, dn_cb

        want_vram = self.vram_cache_bytes > 0
        want_ram = self.ram_cache_bytes > 0
        if not want_vram and not want_ram:
            return None, gu_cb, dn_cb

        # Estimate packed layer byte size from safetensors header without reading it!
        est_bytes = 0
        w_sfxs = ("weight_idx", "weight_signs") if is_e8p else (("weight_b2",) if is_prog else ("weight",))
        for pfx in (gu_prefix, dn_prefix):
            for sfx in (*w_sfxs, "weight_s_rel", "weight_s_channel", "weight_codebook", "weight_codebook_b2", "weight_codebook_e8p", "weight_codebook_qtip"):
                k = f"{pfx}.{sfx}"
                if k in self.reader:
                    b0, b1 = self.reader.tensor_info(k)["data_offsets"]
                    est_bytes += b1 - b0

        can_vram = want_vram and (self._layer_moe_vram_bytes + est_bytes <= self._expert_card_bytes())
        can_ram = want_ram and (self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + est_bytes <= self.ram_cache_bytes)
        if not can_vram and not can_ram:
            return None, gu_cb, dn_cb

        pack = kept_ram.take(self._model_name, layer_idx) if can_ram and not can_vram else None
        if pack is not None:
            self._reused_ram_bytes += sum(_tensor_bytes(v) for v in pack.values())
        else:
            keep_cpu = can_ram and not can_vram
            pageable = keep_cpu and is_qtip and os.name == "nt" and kept_ram.KEEP
            pack = self._read_moe_pack(gu_prefix, dn_prefix, is_prog=is_prog, is_e8p=is_e8p, is_qtip=is_qtip,
                                       lock=keep_cpu and not pageable and may_lock_ram(), pageable=pageable)
        item_bytes = sum(_tensor_bytes(v) for v in pack.values())
        if can_vram and self._layer_moe_vram_bytes + item_bytes <= self._expert_card_bytes():
            gpu_pack = {
                k: (v.to(self.device, dtype=torch.float32 if k.endswith("_cb") else v.dtype) if v is not None else None)
                for k, v in pack.items()
            }
            self._layer_moe_vram[layer_idx] = gpu_pack
            self._layer_moe_vram_bytes += item_bytes
            return gpu_pack, gpu_pack["gu_cb"], gpu_pack["dn_cb"]

        if can_ram and self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + item_bytes <= self.ram_cache_bytes:
            # Double-check free RAM before retaining ~6.6 GiB layer (leave headroom for batch states)
            avail = _mem_available_bytes()
            if avail is None or avail - item_bytes >= self._ram_reserve_bytes:
                # When read via O_DIRECT, tensors are already standalone CPU RAM (no duplicate clone needed!)
                ram_pack = pack if self.reader.has_direct_io or isinstance(pack, kept_ram.OwnedPack) else {
                    k: (v.clone() if v is not None else None) for k, v in pack.items()}
                self._layer_moe_ram[layer_idx] = ram_pack
                self._layer_moe_ram_bytes += item_bytes
                return ram_pack, gu_cb, dn_cb

        return None, gu_cb, dn_cb

    def _to_gpu_async(self, batch: dict[str, Tensor], slot: int = 0):
        dev = self.device
        gs_b = batch.get("gu_sgn")
        ds_b = batch.get("dn_sgn")
        if batch["gu_q"].is_cuda:
            return batch["gu_q"], batch["gu_sr"], batch["gu_sc"], batch["dn_q"], batch["dn_sr"], batch["dn_sc"], gs_b, ds_b
        if self._copy_stream is not None:
            with torch.cuda.stream(self._copy_stream):
                out = (
                    batch["gu_q"].to(dev, non_blocking=True),
                    batch["gu_sr"].to(dev, non_blocking=True),
                    batch["gu_sc"].to(dev, non_blocking=True),
                    batch["dn_q"].to(dev, non_blocking=True),
                    batch["dn_sr"].to(dev, non_blocking=True),
                    batch["dn_sc"].to(dev, non_blocking=True),
                    gs_b.to(dev, non_blocking=True) if gs_b is not None else None,
                    ds_b.to(dev, non_blocking=True) if ds_b is not None else None,
                )
            ev = self._slot_events[slot]
            if ev is not None:
                ev.record(self._copy_stream)
                self._slot_pending[slot] = True
            return out
        return (
            batch["gu_q"].to(dev),
            batch["gu_sr"].to(dev),
            batch["gu_sc"].to(dev),
            batch["dn_q"].to(dev),
            batch["dn_sr"].to(dev),
            batch["dn_sc"].to(dev),
            gs_b.to(dev) if gs_b is not None else None,
            ds_b.to(dev) if ds_b is not None else None,
        )

    def _wait_slot(self, slot: int) -> None:
        if slot < len(self._slot_pending) and self._slot_pending[slot]:
            ev = self._slot_events[slot]
            if ev is not None:
                ev.synchronize()
            self._slot_pending[slot] = False

    def _unpack_moe_slice(
        self,
        q: Tensor,
        sr: Tensor,
        sc: Tensor,
        cb: Tensor,
        gs: int,
        is_prog: bool,
        prefix: str,
        e_abs0: int,
        e_abs1: int,
        active_indices: list[int] | None,
        cb16: Tensor | None,
        sgn: Tensor | None = None,
        is_qtip: bool = False,
        is_qtip15: bool = False,
    ) -> Tensor:
        if sgn is not None:
            return _unpack_quip_e8p_rotated_triton(q, sgn, sr, sc, cb, group_size=gs)
        if is_qtip15:
            return _unpack_qtip15_rotated_triton(q, sr, sc, cb, group_size=gs)
        if is_qtip:
            return _unpack_qtip_rotated_triton(q, sr, sc, cb, group_size=gs)
        if not is_prog:
            return _unpack_w4a8_rotated_triton(q, sr, sc, cb, group_size=gs)
        if self._want_prog_full() and cb16 is not None:
            r2_cpu = self.reader.read_slice0_range(f"{prefix}.weight_r2", e_abs0, e_abs1, device="cpu")
            r2_gpu = r2_cpu.to(q.device)
            if active_indices is not None:
                idx_t = torch.tensor(active_indices, dtype=torch.long, device=q.device)
                r2_gpu = r2_gpu.index_select(0, idx_t)
            out = _unpack_prog_w24_full_triton(q, r2_gpu, sr, sc, cb16, group_size=gs)
            del r2_gpu, r2_cpu
            return out
        return _unpack_prog_w2_rotated_triton(q, sr, sc, cb, group_size=gs)

    def _read_non_moe_dict(self, layer_idx: int) -> dict[str, Tensor]:
        markers = self._layer_markers.get(layer_idx, {})
        skip: set[str] = set()
        for prefix in markers:
            local_prefix = prefix.split(f"block.layers.{layer_idx}.", 1)[1]
            if local_prefix.endswith(("moe_mlp.W_gate_up", "moe_mlp.W_down")):
                for sfx in _ALL_QUANT_SUFFIXES:
                    skip.add(f"{prefix}.{sfx}")
            else:
                skip.add(f"{prefix}.comfy_quant")
        use_direct = self.reader.has_direct_io
        out: dict[str, Tensor] = {}
        for key in self._layer_keys.get(layer_idx, ()):
            if key in skip:
                continue
            out[key] = self.reader.read_tensor_direct(key) if use_direct else self.reader.read_tensor(key, "cpu")
        return out

    def _get_non_moe_dict(self, layer_idx: int) -> dict[str, Tensor]:
        cached = self._layer_non_moe_cache.get(layer_idx)
        if cached is not None:
            return cached

        if self._next_non_moe_fut is not None and self._next_non_moe_idx == layer_idx:
            data = self._next_non_moe_fut.result()
            self._next_non_moe_fut = None
            self._next_non_moe_idx = None
        else:
            if self._next_non_moe_fut is not None:
                try:
                    self._next_non_moe_fut.result()
                except Exception:
                    pass
                self._next_non_moe_fut = None
                self._next_non_moe_idx = None
            data = self._read_non_moe_dict(layer_idx)

        kept = self._keep_dense_on_card(layer_idx, data)
        if kept is not None:
            return kept

        # Prioritize MoE layers (6.82 GiB each, saves ~2.3s/step) over MoE non-MoE weights (OS page cache handles those).
        # Always cache the 4 tiny dense layers (1.75 GiB total) + cache MoE non-MoE only when RAM budget >= 160 GiB.
        should_cache_non_moe = (
            self.ram_cache_bytes > 0
            and (self._prog_reader is not None or layer_idx in self._dense_indices or self.ram_cache_bytes >= 160 * (1024**3))
        )
        if should_cache_non_moe:
            item_bytes = sum(_tensor_bytes(v) for v in data.values())
            reserved = self._prog_reader.ram_cache_bytes if self._prog_reader is not None else 0
            if self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + item_bytes <= self.ram_cache_bytes - reserved:
                avail = _mem_available_bytes()
                if avail is None or avail - item_bytes >= self._ram_reserve_bytes:
                    self._layer_non_moe_cache[layer_idx] = (
                        data if self.reader.has_direct_io else {k: v.clone() for k, v in data.items()}
                    )
                    self._layer_non_moe_cache_bytes += item_bytes
                    return self._layer_non_moe_cache[layer_idx]
        return data

    _HEAD_TENSORS = (
        ("gu_q", "W_gate_up", "weight"), ("gu_sr", "W_gate_up", "weight_s_rel"), ("gu_sc", "W_gate_up", "weight_s_channel"),
        ("dn_q", "W_down", "weight"), ("dn_sr", "W_down", "weight_s_rel"), ("dn_sc", "W_down", "weight_s_channel"),
    )

    def _describe_head(self, task: tuple[int, int]) -> list[tuple[str, tuple[int, ...], torch.dtype]]:
        experts = self.model.block.layers[task[0]].mlp.moe_mlp.num_experts
        out = []
        for name, bank, part in self._HEAD_TENSORS:
            info = self.reader.tensor_info(f"block.layers.{task[0]}.mlp.moe_mlp.{bank}.{part}")
            out.append((name, (experts, *info["shape"][1:]), _DTYPE_MAP[info["dtype"]][0]))
        return out

    def _fill_head(self, task: tuple[int, int], buffers: dict[str, AlignedPinnedBuffer]) -> dict[str, Tensor]:
        """One head of one layer into pinned memory, from the RAM cache or from the SSD."""
        layer_idx, head = task
        described = self._describe_head(task)
        first, last = head * described[0][1][0], (head + 1) * described[0][1][0]
        pack = self._layer_moe_ram.get(layer_idx)
        names = [f"block.layers.{layer_idx}.mlp.moe_mlp.{bank}.{part}" for _, bank, part in self._HEAD_TENSORS]
        if pack is None and self.reader.has_direct_io:
            read = self.reader.read_slice0_batch_direct([(n, first, last, buffers[d[0]]) for n, d in zip(names, described)])
            return {d[0]: t for d, t in zip(described, read)}
        out = {}
        for n, (name, shape, dtype) in zip(names, described):
            if pack is not None and pack[name].is_pinned():  # the card reads it from there: no second copy in RAM
                out[name] = pack[name][first:last]
                continue
            size = torch.Size(shape).numel() * torch.empty(0, dtype=dtype).element_size()
            dst = buffers[name].ensure(size)[:size].view(dtype).view(shape)
            if pack is not None:
                dst.copy_(pack[name][first:last])
            else:
                self.reader.read_slice0_range(n, first, last, device="cpu", out=dst)
            out[name] = dst
        return out

    def _start_heads(self) -> None:
        """Start loading for one pass through the model, when every expert bank has the plain layout."""
        if self._heads is None or not self._first_step_done:
            return
        tasks = []
        for i, layer in enumerate(self.model.block.layers):
            if not hasattr(layer.mlp, "moe_mlp") or i in self._layer_moe_vram:
                continue
            base = f"block.layers.{i}.mlp.moe_mlp"
            markers = [self.reader.read_quant_marker(f"{base}.{bank}") or {} for bank in ("W_gate_up", "W_down")]
            if any(m.get("format") not in ("qtip_tcq_2bit", "qtip_tcq_15bit", "asym_w4a8_int8") for m in markers):
                self._heads = None
                return
            moe = layer.mlp.moe_mlp
            tasks += [(i, h) for h in range(moe.local_heads) if moe.head_start + h < moe.num_heads]
        self._heads.count = max(self._heads.count, self._few_slots + self._more_slots())
        self._heads.start(tasks)

    def _prefetch_next_non_moe(self, next_idx: int) -> None:
        if (
            self._non_moe_pool is None
            or next_idx >= len(self.model.block.layers)
            or next_idx in self._layer_non_moe_cache
            or self._next_non_moe_idx == next_idx
        ):
            return
        self._next_non_moe_idx = next_idx
        self._next_non_moe_fut = self._non_moe_pool.submit(self._read_non_moe_dict, next_idx)

    def _prefetch_next_head0(self, next_idx: int, num_experts: int) -> None:
        if (
            self._io_pool is None
            or not self.reader.has_direct_io
            or next_idx >= len(self.model.block.layers)
            or next_idx in self._layer_moe_vram
            or next_idx in self._layer_moe_ram
            or self._next_head0_idx == next_idx
        ):
            return
        # On Step 1 while VRAM/RAM caches are still filling, skip head-0 prefetch for layers that will be fully read into cache
        gu_prefix = f"block.layers.{next_idx}.mlp.moe_mlp.W_gate_up"
        dn_prefix = f"block.layers.{next_idx}.mlp.moe_mlp.W_down"
        if f"{gu_prefix}.weight" not in self.reader or f"{dn_prefix}.weight" not in self.reader:
            return
        est_bytes = 0
        for pfx in (gu_prefix, dn_prefix):
            for sfx in ("weight", "weight_s_rel", "weight_s_channel", "weight_codebook"):
                k = f"{pfx}.{sfx}"
                if k in self.reader:
                    b0, b1 = self.reader.tensor_info(k)["data_offsets"]
                    est_bytes += b1 - b0
        if (self.vram_cache_bytes > 0 and self._layer_moe_vram_bytes + est_bytes <= self._expert_card_bytes()) or (
            self.ram_cache_bytes > 0 and self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + est_bytes <= self.ram_cache_bytes
        ):
            return

        self._next_head0_idx = next_idx
        self._next_head0_range = (0, num_experts)

        def _job() -> dict[str, Tensor]:
            self._wait_slot(2)
            return self._load_moe_batch_cpu(gu_prefix, dn_prefix, None, 0, num_experts, slot=2)

        self._next_head0_fut = self._io_pool.submit(_job)

    def _load_layer(self, layer_idx: int) -> None:

        layer = self.model.block.layers[layer_idx]
        last_layer.set(layer_idx == len(self.model.block.layers) - 1)
        markers = self._layer_markers.get(layer_idx, {})
        consumed: set[str] = set()
        use_cuda_w4a8 = self.device.type == "cuda"
        non_moe = self._get_non_moe_dict(layer_idx)
        dev = self.device

        lora_attached: set[str] = set()

        def _attach_lora(prefix_: str, local_prefix_: str) -> None:
            if not self._lora_map or prefix_ not in self._lora_map or prefix_ in lora_attached:
                return
            from .lora import active, apply_lora_delta

            now_ = active(self._lora_map[prefix_], self._step_idx)
            if not now_:
                return
            mod_ = layer.get_submodule(local_prefix_)
            key_fwd_ = (layer_idx, local_prefix_)
            if key_fwd_ not in self._orig_linear_forwards:
                self._orig_linear_forwards[key_fwd_] = mod_.forward
            base_fn_ = mod_.forward
            adapters_dev_ = [(a.to(dev), b.to(dev), sc_l) for a, b, sc_l in now_]

            def _make_lora_linear(m, fn, adps):
                def _lora_fwd(x: Tensor, sizes: list[int] | None = None) -> Tensor:
                    base_out = fn(x, sizes) if m.num_modality > 1 else fn(x)
                    return apply_lora_delta(base_out, x, sizes, m.num_modality, adps)

                return _lora_fwd

            mod_.forward = _make_lora_linear(mod_, base_fn_, adapters_dev_)
            lora_attached.add(prefix_)

        for prefix, marker in markers.items():
            for suffix in _ALL_QUANT_SUFFIXES:
                consumed.add(f"{prefix}.{suffix}")
            local_prefix = prefix.split(f"block.layers.{layer_idx}.", 1)[1]
            if local_prefix.endswith(("moe_mlp.W_gate_up", "moe_mlp.W_down")):
                continue
            fmt = marker.get("format", "")
            bits = self._BITS_BY_FORMAT.get(fmt)
            if bits is None:
                raise RuntimeError(f"Unsupported quantization format '{fmt}' at {prefix}")
            gs = int(marker.get("group_size", 16))
            rot = int(marker.get("convrot_groupsize", 256))
            q, sr, sc = (
                t.to(dev, non_blocking=not t.is_pinned())  # unpinned memory is copied before the call returns
                for t in (non_moe[f"{prefix}.{part}"] for part in ("weight", "weight_s_rel", "weight_s_channel"))
            )
            cb_t = non_moe.get(f"{prefix}.weight_codebook")
            cb = cb_t.to(dev, non_blocking=False) if cb_t is not None else None

            if use_cuda_w4a8 and bits == 4:
                mod = layer.get_submodule(local_prefix)
                cb_f = cb.float() if cb is not None else None
                key_fwd = (layer_idx, local_prefix)
                if key_fwd not in self._orig_linear_forwards:
                    self._orig_linear_forwards[key_fwd] = mod.forward

                def _w4a16_linear(rows: Tensor, q_: Tensor, sr_: Tensor, sc_: Tensor, cb_: Tensor | None, gs_: int, rot_: int) -> Tensor:
                    w_bf16 = dequant_w4a8(q_, sr_, sc_, cb_, group_size=gs_, convrot_groupsize=rot_, bits=4, out_dtype=torch.bfloat16)
                    res_w = torch.nn.functional.linear(rows.to(torch.bfloat16), w_bf16).to(rows.dtype)
                    del w_bf16
                    return res_w

                def _w4a8_linear(rows: Tensor, q_: Tensor, sr_: Tensor, sc_: Tensor, cb_: Tensor | None, gs_: int, rot_: int) -> Tensor:
                    if rows.shape[0] <= LARGE_VIDEO:
                        return kitchen("w4a8_int8_linear", rows.device)(rows, q_, sr_, sc_, codebook=cb_, group_size=gs_, convrot_groupsize=rot_, out_dtype=rows.dtype)
                    res = rows.new_empty(rows.shape[0], q_.shape[0])  # its INT32 copy of a long video would take GBs
                    for lo in range(0, rows.shape[0], LARGE_VIDEO):
                        res[lo : lo + LARGE_VIDEO] = _w4a8_linear(rows[lo : lo + LARGE_VIDEO], q_, sr_, sc_, cb_, gs_, rot_)
                    return res

                def _make_w4a8_linear(m, q_, sr_, sc_, cb_, gs_, rot_):
                    def _fwd(x: Tensor, sizes: list[int] | None = None) -> Tensor:
                        if m.num_modality == 1:
                            if self._force_w4a16:
                                return _w4a16_linear(x, q_, sr_, sc_, cb_, gs_, rot_)
                            v_len = self._cur_v_len
                            if v_len is not None and self._cur_total_s == x.shape[0] and 0 < v_len < x.shape[0]:
                                out = x.new_empty(x.shape[0], q_.shape[0])
                                out[:v_len].copy_(_w4a8_linear(x[:v_len], q_, sr_, sc_, cb_, gs_, rot_))
                                out[v_len:].copy_(_w4a16_linear(x[v_len:], q_, sr_, sc_, cb_, gs_, rot_))
                                return out
                            if sizes is not None and sizes[0] == 0 and sum(sizes) == x.shape[0]:  # a part with only audio or text
                                return _w4a16_linear(x, q_, sr_, sc_, cb_, gs_, rot_)
                            return _w4a8_linear(x, q_, sr_, sc_, cb_, gs_, rot_)
                        out = x.new_empty(x.shape[0], m.out_features)
                        for i, (rows, out_rows) in enumerate(zip(x.split(sizes), out.split(sizes))):
                            if rows.shape[0]:
                                r0, r1 = i * m.out_features, (i + 1) * m.out_features
                                # Modality 0 = VIDEO (fast W4A8 INT8); modalities > 0 = AUDIO & TEXT (~35x outliers -> exact W4A16/BF16!)
                                if i == 0 and not self._force_w4a16:
                                    out_rows.copy_(_w4a8_linear(rows, q_[r0:r1], sr_[r0:r1], sc_[r0:r1], cb_, gs_, rot_))
                                else:
                                    out_rows.copy_(_w4a16_linear(rows, q_[r0:r1], sr_[r0:r1], sc_[r0:r1], cb_, gs_, rot_))
                        return out
                    return _fwd

                mod.forward = _make_w4a8_linear(mod, q, sr, sc, cb_f, gs, rot)
            else:
                w = dequant_w4a8(q, sr, sc, cb, group_size=gs, convrot_groupsize=rot, bits=bits, out_dtype=torch.bfloat16)
                _set_module_param(layer, f"{local_prefix}.weight", w)
                del q, sr, sc, cb

            _attach_lora(prefix, local_prefix)

        for key in self._layer_keys.get(layer_idx, ()):
            if key in consumed:
                continue
            local_key = key.split(f"block.layers.{layer_idx}.", 1)[1]
            _set_module_param(layer, local_key, non_moe[key].to(dev, non_blocking=False))
            if self._lora_map and key.endswith(".weight"):
                _attach_lora(key.removesuffix(".weight"), local_key.removesuffix(".weight"))

        if hasattr(layer.mlp, "moe_mlp"):
            reuse_here = self._reuse_moe_this_step and (
                layer_idx in self._moe_out_cache or layer_idx in self._moe_out_cache_batch
            )
            if reuse_here:
                mlp_mod = layer.mlp
                if hasattr(mlp_mod, "shared_gate_up_proj") and hasattr(mlp_mod, "modality_gate_up_proj"):
                    self._orig_mlp_forwards[layer_idx] = mlp_mod.forward

                    def _make_reuse_moe_mlp(m, li: int):
                        def _reuse_moe_mlp(x: Tensor, ctx) -> Tensor:
                            sizes = list(ctx.sizes)
                            x_norm = m.pre_norm(x, sizes)
                            routed = self._moe_out_cache[li].to(device=x_norm.device, dtype=x_norm.dtype, non_blocking=False).clone()
                            return self._add_shared_and_modality_ffn(m, x_norm, routed, sizes)

                        return _reuse_moe_mlp

                    mlp_mod.forward = _make_reuse_moe_mlp(mlp_mod, layer_idx)
                self._prefetch_next_non_moe(layer_idx + 1)
                return

            from .native.transformer import swiglu7, swiglu7_pair

            moe = layer.mlp.moe_mlp
            if self.top_k_override is not None:
                moe.top_k = max(1, min(int(self.top_k_override), moe.num_experts))
            if self._prog_reader is not None:
                prog_r = self._prog_reader
                li_prog = layer_idx
                moe_mod = moe

                def _prog_experts(x: Tensor, probs: Tensor, ids: Tensor) -> Tensor:
                    lH = x.shape[1]
                    active_heads = [h for h in range(lH) if moe_mod.head_start + h < moe_mod.num_heads]
                    if not active_heads:
                        return torch.zeros_like(x)
                    x_rot_by_head = [rotate_groups(x[:, h].to(torch.bfloat16), 256).contiguous() for h in active_heads]
                    return prog_r.run_layer_experts(
                        li=li_prog,
                        x_rot_by_head=x_rot_by_head,
                        probs=probs,
                        ids=ids,
                        active_heads=active_heads,
                        head_start=moe_mod.head_start,
                        num_experts=moe_mod.num_experts,
                        top_k=moe_mod.top_k,
                        swiglu_fn=_swiglu7_fast,
                    ).to(x.dtype)

                moe._experts = self._with_profile(_prog_experts, layer_idx, moe)
                self._prefetch_next_non_moe(layer_idx + 1)
                mlp_mod = layer.mlp
                if hasattr(mlp_mod, "shared_gate_up_proj") and hasattr(mlp_mod, "modality_gate_up_proj"):
                    self._orig_mlp_forwards[layer_idx] = mlp_mod.forward

                    def _make_chunked_moe_mlp_prog(m, li: int):
                        def _chunked_moe_mlp(x: Tensor, ctx) -> Tensor:
                            sizes = list(ctx.sizes)
                            x_norm = m.pre_norm(x, sizes)
                            routed = m.merge_linear(m.moe_mlp(m.split_linear(x_norm)))
                            if self._capture_moe_this_step:
                                need_b = routed.numel() * 2
                                avail = _mem_available_bytes()
                                if avail is None or avail - need_b >= 4 * (1024**3):
                                    self._moe_out_cache[li] = routed.detach().to(device="cpu", dtype=torch.bfloat16)
                            return self._add_shared_and_modality_ffn(m, x_norm, routed, sizes)

                        return _chunked_moe_mlp

                    mlp_mod.forward = _make_chunked_moe_mlp_prog(mlp_mod, layer_idx)
                return
            gu_prefix = f"block.layers.{layer_idx}.mlp.moe_mlp.W_gate_up"
            dn_prefix = f"block.layers.{layer_idx}.mlp.moe_mlp.W_down"
            gu_marker = markers[gu_prefix]
            dn_marker = markers[dn_prefix]
            gu_bits = self._BITS_BY_FORMAT[gu_marker["format"]]
            dn_bits = self._BITS_BY_FORMAT[dn_marker["format"]]
            gu_gs = int(gu_marker.get("group_size", 16))
            dn_gs = int(dn_marker.get("group_size", 16))
            gu_rot = int(gu_marker.get("convrot_groupsize", 256))
            dn_rot = int(dn_marker.get("convrot_groupsize", 256))
            is_prog = gu_marker.get("format") == "prog_w24_int8" and dn_marker.get("format") == "prog_w24_int8"
            is_e8p = gu_marker.get("format") == "quip_e8p_2bit" and dn_marker.get("format") == "quip_e8p_2bit"
            is_qtip2 = gu_marker.get("format") == "qtip_tcq_2bit" and dn_marker.get("format") == "qtip_tcq_2bit"
            is_qtip15 = gu_marker.get("format") == "qtip_tcq_15bit" and dn_marker.get("format") == "qtip_tcq_15bit"
            is_qtip = is_qtip2 or is_qtip15
            is_dyn124 = gu_marker.get("format") == "dyn_124_qtip" and dn_marker.get("format") == "dyn_124_qtip"
            if is_dyn124:
                self._install_dyn124_experts(layer_idx, moe, gu_prefix, dn_prefix, gu_marker, dn_marker)
                self._prefetch_next_non_moe(layer_idx + 1)
                mlp_mod = layer.mlp
                if hasattr(mlp_mod, "shared_gate_up_proj") and hasattr(mlp_mod, "modality_gate_up_proj"):
                    self._orig_mlp_forwards[layer_idx] = mlp_mod.forward

                    def _make_chunked_moe_mlp_d124(m, li: int):
                        def _chunked_moe_mlp(x: Tensor, ctx) -> Tensor:
                            sizes = list(ctx.sizes)
                            x_norm = m.pre_norm(x, sizes)
                            routed = m.merge_linear(m.moe_mlp(m.split_linear(x_norm)))
                            if self._capture_moe_this_step:
                                need_b = routed.numel() * 2
                                avail = _mem_available_bytes()
                                if avail is None or avail - need_b >= 4 * (1024**3):
                                    self._moe_out_cache[li] = routed.detach().to(device="cpu", dtype=torch.bfloat16)
                            return self._add_shared_and_modality_ffn(m, x_norm, routed, sizes)

                        return _chunked_moe_mlp

                    mlp_mod.forward = _make_chunked_moe_mlp_d124(mlp_mod, layer_idx)
                return
            pack, gu_cb, dn_cb = self._get_layer_moe_source(layer_idx, gu_prefix, dn_prefix)
            gu_cb16 = (
                pack["gu_cb16"] if (is_prog and pack is not None and "gu_cb16" in pack and pack["gu_cb16"] is not None)
                else (self.reader.read_tensor(f"{gu_prefix}.weight_codebook", dev).float() if is_prog else None)
            )
            dn_cb16 = (
                pack["dn_cb16"] if (is_prog and pack is not None and "dn_cb16" in pack and pack["dn_cb16"] is not None)
                else (self.reader.read_tensor(f"{dn_prefix}.weight_codebook", dev).float() if is_prog else None)
            )
            f_dim = moe.d_expert
            dev = self.device
            copy_stream = self._copy_stream
            io_pool = self._io_pool
            epb = self.experts_per_batch
            use_4bit_cuda = use_cuda_w4a8 and (
                (gu_bits == 4 and dn_bits == 4)
                or (gu_marker.get("format") == "quip_e8p_2bit" and dn_marker.get("format") == "quip_e8p_2bit")
                or is_qtip
            )
            want_triton = self.fast_grouped_mm and use_4bit_cuda and gu_cb is not None and dn_cb is not None and _can_use_triton(dev)

            def _batched_experts(x: Tensor, probs: Tensor, ids: Tensor) -> Tensor:
                S, lH, d = x.shape
                E = moe.num_experts
                active_heads = [h for h in range(lH) if moe.head_start + h < moe.num_heads]
                # A long video has no room for a second tensor of this size. Every head reads only its own part of x and
                # is written when it is finished, so the result can take the place of the input.
                out = x if S > LARGE_VIDEO and len(active_heads) == lH else torch.zeros(S, lH, d, dtype=x.dtype, device=x.device)
                if not active_heads:
                    return out

                is_vram_pack = pack is not None and pack["gu_q"].is_cuda
                heads = self._heads if self._heads is not None and self._heads.active and not is_vram_pack else None
                use_triton_now = want_triton and _can_use_triton(dev) and x.dtype == torch.bfloat16

                # Build list of (head_idx, e_start, e_end) batches
                # Note: for VRAM-cached layers, slice directly on GPU without any staging/copy!
                # For CPU/NVMe layers, pipeline I/O (slot ping-pong) + H2D copy stream!
                tasks: list[tuple[int, int, int]] = []
                for h in active_heads:
                    base = h * E
                    # Read 1 full head per I/O op (contiguous ~183 MB sequential read on NVMe!)
                    tasks.append((h, base, base + E))

                def _fetch_task_cpu(t_idx: int, slot: int) -> dict[str, Tensor]:
                    # Wait until any prior CUDA DMA reading this slot's pinned buffer has finished!
                    self._wait_slot(slot)
                    _, e0, e1 = tasks[t_idx]
                    return self._load_moe_batch_cpu(gu_prefix, dn_prefix, pack, e0, e1, slot)

                # Prime pipeline (reuse cross-layer head-0 prefetch when available!)
                pending_fut = None
                cur_gpu = None
                if is_vram_pack or heads is not None:
                    self._prefetch_next_non_moe(layer_idx + 1)
                elif io_pool is not None:
                    if (
                        self._next_head0_fut is not None
                        and self._next_head0_idx == layer_idx
                        and self._next_head0_range == (tasks[0][1], tasks[0][2])
                        and pack is None
                    ):
                        b0 = self._next_head0_fut.result()
                        self._next_head0_fut = None
                        self._next_head0_idx = None
                        self._next_head0_range = None
                        cur_gpu = self._to_gpu_async(b0, slot=2)
                    else:
                        if self._next_head0_fut is not None:
                            try:
                                self._next_head0_fut.result()
                            except Exception:
                                pass
                            self._next_head0_fut = None
                            self._next_head0_idx = None
                            self._next_head0_range = None
                        b0 = _fetch_task_cpu(0, 0)
                        cur_gpu = self._to_gpu_async(b0, slot=0)
                    if len(tasks) > 1:
                        pending_fut = io_pool.submit(_fetch_task_cpu, 1, 1)
                    else:
                        self._prefetch_next_non_moe(layer_idx + 1)
                        self._prefetch_next_head0(layer_idx + 1, E)
                else:
                    cur_gpu = self._to_gpu_async(_fetch_task_cpu(0, 0), slot=0)

                # The routed token lists and the FP32 sum exist for one head at a time: for all heads of a long video
                # they would take 10 GB.
                # When Triton grouped MoE is active, rotate x[:, h] ONCE per head BEFORE index_select
                # (top_k=8x less Hadamard work than rotating routed rows!)
                shifted = (ids[:lH] + torch.arange(lH, device=ids.device, dtype=ids.dtype).view(-1, 1, 1) * E).flatten()
                counts_card = torch.bincount(shifted, minlength=lH * E).view(lH, E)
                all_head_counts = counts_card.tolist()

                orders: list[Tensor | None] = [None]

                int8_now = (use_triton_now and is_qtip and not is_qtip15 and gu_rot == dn_rot == int8_experts.G
                            and gu_gs == dn_gs == 64 and int8_experts.ON and int8_experts.usable(dev)
                            and not self._making_profile)  # a profile that is being made needs the 16-bit weights
                h16 = hadamard(16, dev).to(torch.float16).contiguous() if int8_now else None

                def _head_routing(h: int) -> tuple[Tensor, Tensor, Tensor, Tensor | None, list[int]]:
                    flat = ids[h].flatten()
                    order = torch.argsort(flat, stable=True)
                    tokens = order // moe.top_k
                    orders[0] = order
                    weights = probs[h].flatten()[order]
                    counts = all_head_counts[h]
                    head_x = x[:, h]
                    head_x_rot = rotate_groups(head_x, gu_rot).contiguous() if use_triton_now and not int8_now else None
                    return tokens, weights, head_x, head_x_rot, counts

                hot_limit = max(2048, self.token_chunk * (8 if self._small_card else 32))
                rounded: tuple[int, Tensor, Tensor] | None = None  # head, its tokens in INT8, their scales

                head_now, head_out = -1, None
                for t_idx, (h, e0, e1) in enumerate(tasks):
                    if t_idx % 4 == 0:
                        tidy(dev, wanted_gb=1.0)
                    if self.interrupt_cb is not None:
                        self.interrupt_cb()
                    local_e0 = e0 - h * E
                    local_e1 = e1 - h * E
                    if h != head_now:
                        if head_out is not None:
                            out[:, head_now] = head_out
                        tokens = weights = head_x = head_x_rot = None  # free the last head first
                        head_out = None
                        tokens, weights, head_x, head_x_rot, all_counts = _head_routing(h)
                        head_now = h
                    tok_offset = sum(all_counts[:local_e0])
                    sub_counts = all_counts[local_e0:local_e1]
                    sub_tokens_n = sum(sub_counts)

                    if is_vram_pack:
                        gu_q = pack["gu_q"][e0:e1]
                        gu_sr = pack["gu_sr"][e0:e1]
                        gu_sc = pack["gu_sc"][e0:e1]
                        dn_q = pack["dn_q"][e0:e1]
                        dn_sr = pack["dn_sr"][e0:e1]
                        dn_sc = pack["dn_sc"][e0:e1]
                        gu_sgn = pack["gu_sgn"][e0:e1] if pack.get("gu_sgn") is not None else None
                        dn_sgn = pack["dn_sgn"][e0:e1] if pack.get("dn_sgn") is not None else None
                    elif heads is not None:
                        got = heads.get((layer_idx, h))
                        gu_q, gu_sr, gu_sc = got["gu_q"], got["gu_sr"], got["gu_sc"]
                        dn_q, dn_sr, dn_sc = got["dn_q"], got["dn_sr"], got["dn_sc"]
                        gu_sgn = dn_sgn = None
                    else:
                        if copy_stream is not None:
                            torch.cuda.current_stream(dev).wait_stream(copy_stream)
                            # The previous head's buffers belong to the copy stream and are freed there once the
                            # names below are rebound: order that free after the compute work that reads them.
                            copy_stream.wait_stream(torch.cuda.current_stream(dev))
                        gu_q, gu_sr, gu_sc, dn_q, dn_sr, dn_sc, gu_sgn, dn_sgn = cur_gpu
                        if t_idx + 1 < len(tasks):
                            next_slot = (t_idx + 1) % 2
                            if pending_fut is not None:
                                next_cpu = pending_fut.result()
                                cur_gpu = self._to_gpu_async(next_cpu, slot=next_slot)
                                if t_idx + 2 < len(tasks):
                                    pending_fut = io_pool.submit(_fetch_task_cpu, t_idx + 2, t_idx % 2)
                                else:
                                    pending_fut = None
                                    self._prefetch_next_non_moe(layer_idx + 1)
                            else:
                                cur_gpu = self._to_gpu_async(_fetch_task_cpu(t_idx + 1, 0), slot=0)
                        else:
                            cur_gpu = None
                            self._prefetch_next_non_moe(layer_idx + 1)
                            if pack is None:
                                self._prefetch_next_head0(layer_idx + 1, E)

                    if sub_tokens_n == 0:
                        continue

                    sub_toks = tokens[tok_offset : tok_offset + sub_tokens_n]
                    sub_wts = weights[tok_offset : tok_offset + sub_tokens_n]
                    sub_outputs: Tensor | None = None

                    if use_triton_now and (int8_now or head_x_rot is not None):
                        try:
                            # Process at most `epb` experts at a time so unpacked BF16 stays bounded (~180 MB @ 64, ~360 MB @ 128)
                            sub_outputs = torch.empty(sub_tokens_n, d, dtype=x.dtype, device=dev)
                            rel_tok = 0
                            for lo in range(0, local_e1 - local_e0, epb):
                                hi = min(lo + epb, local_e1 - local_e0)
                                c_slice = sub_counts[lo:hi]
                                n_tok = sum(c_slice)
                                if n_tok == 0:
                                    continue
                                active_local = [idx for idx, cnt in enumerate(c_slice) if cnt > 0]
                                active_counts = [c_slice[idx] for idx in active_local]
                                if int8_now or len(active_local) == len(c_slice):  # INT8: unpacking an unused expert costs less than a copy
                                    if int8_now:
                                        active_counts = c_slice
                                    gq, gsr, gsc = gu_q[lo:hi], gu_sr[lo:hi], gu_sc[lo:hi]
                                    dq, dsr, dsc = dn_q[lo:hi], dn_sr[lo:hi], dn_sc[lo:hi]
                                    gsn = gu_sgn[lo:hi] if gu_sgn is not None else None
                                    dsn = dn_sgn[lo:hi] if dn_sgn is not None else None
                                    act_rel = None
                                else:
                                    idx_t = _small_to_card([lo + a for a in active_local], torch.long, dev)
                                    gq, gsr, gsc = gu_q.index_select(0, idx_t), gu_sr.index_select(0, idx_t), gu_sc.index_select(0, idx_t)
                                    dq, dsr, dsc = dn_q.index_select(0, idx_t), dn_sr.index_select(0, idx_t), dn_sc.index_select(0, idx_t)
                                    gsn = gu_sgn.index_select(0, idx_t) if gu_sgn is not None else None
                                    dsn = dn_sgn.index_select(0, idx_t) if dn_sgn is not None else None
                                    act_rel = active_local

                                if int8_now:
                                    w_gu_i8, gu_step = int8_experts.decode(gq, gsr, gsc, gu_cb, gu_gs)
                                    w_dn_i8, dn_step = int8_experts.decode(dq, dsr, dsc, dn_cb, dn_gs)
                                    if rounded is None or rounded[0] != h:
                                        rounded = (h, *int8_experts.round_rows(head_x, h16))
                                else:
                                    w_gu_rot = self._unpack_moe_slice(gq, gsr, gsc, gu_cb, gu_gs, is_prog, gu_prefix, e0 + lo, e0 + hi, act_rel, gu_cb16, sgn=gsn, is_qtip=is_qtip, is_qtip15=is_qtip15)
                                    w_dn_rot = self._unpack_moe_slice(dq, dsr, dsc, dn_cb, dn_gs, is_prog, dn_prefix, e0 + lo, e0 + hi, act_rel, dn_cb16, sgn=dsn, is_qtip=is_qtip, is_qtip15=is_qtip15)

                                # Bound FP32/BF16 SwiGLU intermediates when a hot expert attracts many tokens
                                for s_off in range(0, n_tok, hot_limit):
                                    s_end = min(s_off + hot_limit, n_tok)
                                    if n_tok > hot_limit:
                                        s_counts: list[int] = []
                                        cursor = 0
                                        for n in active_counts:
                                            s_counts.append(max(0, min(cursor + n, s_end) - max(cursor, s_off)))
                                            cursor += n
                                    else:
                                        s_counts = active_counts
                                    bm = 32 if s_end - s_off <= len(s_counts) * 32 else 64
                                    if int8_now:
                                        tile_table = expert_kernels.tiles_on_card(
                                            counts_card[h, local_e0 + lo : local_e0 + hi], s_off, s_end, bm, sum(-(-n // bm) for n in s_counts))
                                    else:
                                        tile_table = expert_kernels.tiles(s_counts, bm, dev)
                                    picked = sub_toks[rel_tok + s_off : rel_tok + s_end]
                                    if int8_now:
                                        hidden = int8_experts.hidden(rounded[1], rounded[2], picked.int(), w_gu_i8, gu_step, tile_table, bm)
                                        if self._change is not None:
                                            at = tok_offset + rel_tok
                                            self._change(hidden, h, orders[0][at + s_off : at + s_end], ids[h], probs[h], None)
                                        hidden, step = int8_experts.round_rows(hidden, h16)
                                        sub_outputs[rel_tok + s_off : rel_tok + s_end] = int8_experts.output(hidden, step, w_dn_i8, dn_step, tile_table, bm)
                                        del hidden, step, tile_table
                                        continue
                                    hidden = expert_kernels.gate_up(head_x_rot.index_select(0, picked), w_gu_rot, s_counts)
                                    if self._change is not None:
                                        at = tok_offset + rel_tok
                                        self._change(hidden, h, orders[0][at + s_off : at + s_end], ids[h], probs[h],
                                                     lambda w=w_dn_rot: ([local_e0 + lo + a for a in active_local], unrotate(w, dn_rot)))
                                    hidden_rot = rotate_groups(hidden, dn_rot).contiguous()
                                    del hidden
                                    sub_outputs[rel_tok + s_off : rel_tok + s_end] = _grouped_mm_triton(hidden_rot, w_dn_rot, tile_table, bm)
                                    del hidden_rot, tile_table
                                w_gu_rot = w_dn_rot = w_gu_i8 = w_dn_i8 = None
                                rel_tok += n_tok
                        except torch.cuda.OutOfMemoryError:
                            raise
                        except Exception as exc:
                            _TRITON_FAILED_DEVICES.add(str(dev))
                            use_triton_now = False
                            sub_outputs = None
                            if not self._triton_warned:
                                self._triton_warned = True
                                print(f"[MAGI2-W4A8] Triton grouped MoE failed ({exc}); falling back to comfy-kitchen.", flush=True)

                    if sub_outputs is None:
                        sub_inputs = head_x.index_select(0, sub_toks)
                        sub_outputs = torch.empty_like(sub_inputs)
                        start = 0
                        if is_qtip:
                            _qdec = _decode_qtip15_pytorch if is_qtip15 else _decode_qtip_pytorch
                            for e, n in enumerate(sub_counts):
                                if n:
                                    rows_rot = rotate_groups(sub_inputs[start : start + n], gu_rot)
                                    w_gu_e = _qdec(
                                        gu_q[e : e + 1], gu_sr[e : e + 1], gu_sc[e : e + 1], gu_cb, group_size=gu_gs
                                    )[0].to(x.dtype)
                                    w_dn_e = _qdec(
                                        dn_q[e : e + 1], dn_sr[e : e + 1], dn_sc[e : e + 1], dn_cb, group_size=dn_gs
                                    )[0].to(x.dtype)
                                    hidden = swiglu7(rows_rot @ w_gu_e.t()).to(x.dtype)
                                    if self._change is not None:
                                        self._change(hidden, h, orders[0][tok_offset + start : tok_offset + start + n], ids[h], probs[h],
                                                     lambda w=w_dn_e: ([local_e0 + e], unrotate(w[None], dn_rot)))
                                    hidden_rot = rotate_groups(hidden, dn_rot)
                                    sub_outputs[start : start + n] = hidden_rot @ w_dn_e.t()
                                    start += n
                        elif use_4bit_cuda and not is_e8p:
                            for e, n in enumerate(sub_counts):
                                if n:
                                    rows = sub_inputs[start : start + n]
                                    gu_out = kitchen("w4a8_int8_linear", dev)(
                                        rows, gu_q[e], gu_sr[e], gu_sc[e], codebook=gu_cb,
                                        group_size=gu_gs, convrot_groupsize=gu_rot, out_dtype=x.dtype,
                                    )
                                    hidden = swiglu7(gu_out).to(x.dtype)
                                    if self._change is not None:
                                        self._change(hidden, h, orders[0][tok_offset + start : tok_offset + start + n], ids[h], probs[h],
                                                     lambda: ([local_e0 + e], dequant_w4a8(
                                                         dn_q[e : e + 1], dn_sr[e : e + 1], dn_sc[e : e + 1], dn_cb, group_size=dn_gs,
                                                         convrot_groupsize=dn_rot, bits=dn_bits, out_dtype=x.dtype)))
                                    sub_outputs[start : start + n] = kitchen("w4a8_int8_linear", dev)(
                                        hidden, dn_q[e], dn_sr[e], dn_sc[e], codebook=dn_cb,
                                        group_size=dn_gs, convrot_groupsize=dn_rot, out_dtype=x.dtype,
                                    )
                                    start += n
                        else:
                            w_gu = dequant_w4a8(
                                gu_q, gu_sr, gu_sc, gu_cb,
                                group_size=gu_gs, convrot_groupsize=gu_rot, bits=gu_bits, out_dtype=x.dtype,
                            )
                            w_dn = dequant_w4a8(
                                dn_q, dn_sr, dn_sc, dn_cb,
                                group_size=dn_gs, convrot_groupsize=dn_rot, bits=dn_bits, out_dtype=x.dtype,
                            )
                            for e, n in enumerate(sub_counts):
                                if n:
                                    rows = sub_inputs[start : start + n]
                                    hidden = swiglu7_pair(rows @ w_gu[e, :f_dim].t(), rows @ w_gu[e, f_dim:].t()).to(x.dtype)
                                    if self._change is not None:
                                        self._change(hidden, h, orders[0][tok_offset + start : tok_offset + start + n], ids[h], probs[h],
                                                     lambda w=w_dn: ([local_e0 + e], w[e : e + 1]))
                                    sub_outputs[start : start + n] = hidden @ w_dn[e].t()
                                    start += n
                            del w_gu, w_dn

                    if use_triton_now:  # one kernel, straight into the result
                        expert_kernels.weighted_sum(sub_outputs, orders[0], probs[h], out[:, h])
                        del sub_outputs
                        continue
                    head_out = torch.zeros(S, d, dtype=torch.float32, device=x.device)
                    for lo in range(0, sub_tokens_n, 1 << 19):  # FP32 copies of a long video would take GBs
                        part = slice(lo, lo + (1 << 19))
                        head_out.index_add_(0, sub_toks[part], sub_outputs[part].float() * sub_wts[part, None])
                    del sub_outputs

                if heads is not None:
                    heads.done()
                elif copy_stream is not None:
                    copy_stream.wait_stream(torch.cuda.current_stream(dev))  # same for the last head
                if head_out is not None:
                    out[:, head_now] = head_out
                return out

            moe._experts = self._with_profile(_batched_experts, layer_idx, moe)

            # Also chunk MoE shared & modality-specific FFNs to cap peak VRAM on 16-32 GB GPUs
            mlp_mod = layer.mlp
            if hasattr(mlp_mod, "shared_gate_up_proj") and hasattr(mlp_mod, "modality_gate_up_proj"):
                self._orig_mlp_forwards[layer_idx] = mlp_mod.forward
                tchunk = self.token_chunk

                def _make_chunked_moe_mlp(m, li: int):
                    def _chunked_moe_mlp(x: Tensor, ctx) -> Tensor:
                        sizes = list(ctx.sizes)
                        x_norm = m.pre_norm(x, sizes)
                        routed = m.merge_linear(m.moe_mlp(m.split_linear(x_norm)))
                        if self._capture_moe_this_step:
                            need_b = routed.numel() * 2
                            avail = _mem_available_bytes()
                            if avail is None or avail - need_b >= 4 * (1024**3):
                                self._moe_out_cache[li] = routed.detach().to(device="cpu", dtype=torch.bfloat16)
                        return self._add_shared_and_modality_ffn(m, x_norm, routed, sizes)

                    return _chunked_moe_mlp

                mlp_mod.forward = _make_chunked_moe_mlp(mlp_mod, layer_idx)
        elif hasattr(layer.mlp, "gate_up_proj") and hasattr(layer.mlp, "down_proj"):
            from .native.transformer import swiglu7

            mlp_mod = layer.mlp
            self._orig_mlp_forwards[layer_idx] = mlp_mod.forward
            tchunk = self.token_chunk

            def _make_chunked_mlp(m):
                def _chunked_mlp(x: Tensor, ctx) -> Tensor:
                    sizes = list(ctx.sizes)
                    num_mod = len(sizes)
                    x_norm = m.pre_norm(x, sizes)
                    out = torch.empty_like(x_norm)
                    offset = 0
                    for j, sz in enumerate(sizes):
                        if sz <= 0:
                            continue
                        for c0 in range(0, sz, tchunk):
                            c1 = min(c0 + tchunk, sz)
                            n = c1 - c0
                            sub_sizes = [n if k == j else 0 for k in range(num_mod)]
                            gu = m.gate_up_proj(x_norm[offset + c0 : offset + c1], sub_sizes)
                            h = swiglu7(gu).to(x_norm.dtype)
                            del gu
                            out[offset + c0 : offset + c1] = m.down_proj(h, sub_sizes)
                            del h
                        offset += sz
                    return out

                return _chunked_mlp

            mlp_mod.forward = _make_chunked_mlp(mlp_mod)
            self._prefetch_next_non_moe(layer_idx + 1)

    def _unload_layer(self, layer_idx: int) -> None:
        layer = self.model.block.layers[layer_idx]
        if hasattr(layer.mlp, "moe_mlp"):
            layer.mlp.moe_mlp._experts = None
        if layer_idx in self._orig_mlp_forwards:
            layer.mlp.forward = self._orig_mlp_forwards.pop(layer_idx)
        for (li, local_prefix), orig_fwd in list(self._orig_linear_forwards.items()):
            if li == layer_idx:
                layer.get_submodule(local_prefix).forward = orig_fwd
                del self._orig_linear_forwards[(li, local_prefix)]
        _clear_module_to_meta(layer)

    def _drain_prefetches(self) -> None:
        if self._next_non_moe_fut is not None:
            try:
                self._next_non_moe_fut.result()
            except Exception:
                pass
            self._next_non_moe_fut = None
            self._next_non_moe_idx = None
        if self._next_head0_fut is not None:
            try:
                self._next_head0_fut.result()
            except Exception:
                pass
            self._next_head0_fut = None
            self._next_head0_idx = None
            self._next_head0_range = None

    @staticmethod
    def _modality_rel_l1(cur: Tensor, prev: Tensor, ctx=None) -> tuple[float, float]:
        """Compute (video_rel_l1, audio_rel_l1) ignoring text & padding tokens."""
        sizes = getattr(ctx, "sizes", None) if ctx is not None else None
        if sizes and len(sizes) >= 1 and 0 < int(sizes[0]) <= cur.shape[0]:
            v_len = int(sizes[0])
            cv, pv = cur[:v_len].float(), prev[:v_len].float()
            v_delta = float((cv - pv).abs().mean() / pv.abs().mean().clamp(min=1e-6))
            a_delta = 0.0
            if len(sizes) >= 2 and int(sizes[1]) > 0 and v_len + int(sizes[1]) <= cur.shape[0]:
                a_len = int(sizes[1])
                ca, pa = cur[v_len : v_len + a_len].float(), prev[v_len : v_len + a_len].float()
                a_delta = float((ca - pa).abs().mean() / pa.abs().mean().clamp(min=1e-6))
            return v_delta, a_delta
        cf, pf = cur.float(), prev.float()
        return float((cf - pf).abs().mean() / pf.abs().mean().clamp(min=1e-6)), 0.0

    def _maybe_skip_moe(self, x_in: Tensor, ctx=None) -> Tensor | None:
        """Modality-aware audio-guarded First-Block Residual Cache: skips MoE only when BOTH video and audio drift are small."""
        if self.cache_mode not in _CACHE_PRESETS or self._moe_first is None or self._moe_last is None:
            return None
        warmup, tail, max_consec, thr_default = _CACHE_PRESETS[self.cache_mode]
        thr = thr_default if self.cache_threshold_override is None else float(self.cache_threshold_override)
        step = self._step_idx
        can_check = (
            step >= warmup
            and step < (self.total_steps - tail)
            and self._consec_skips < max_consec
            and self._prev_h2_cpu is not None
            and self._prev_r_cpu is not None
        )
        if not can_check:
            return None
        cur_h2 = x_in.detach().to(device="cpu", dtype=torch.bfloat16)
        v_delta, a_delta = self._modality_rel_l1(cur_h2, self._prev_h2_cpu, ctx)
        a_thr = thr * 1.15
        if v_delta > thr or a_delta > a_thr:
            return None
        self._drain_prefetches()
        self._skip_moe_this_step = True
        self._consec_skips += 1
        self._total_skips += 1
        r_pred = self._prev_r_cpu.float()
        if self.cache_alpha != 0.0 and self._prev2_r_cpu is not None:
            r_pred = r_pred + self.cache_alpha * (r_pred - self._prev2_r_cpu.float())
        print(
            f"[MAGI2-W4A8]   Step {step + 1:02d}/{self.total_steps:02d}: First-Block Cache HIT "
            f"(v_delta={v_delta:.4f} <= {thr:.3f}, a_delta={a_delta:.4f} <= {a_thr:.3f}, "
            f"skip {self._moe_first}..{self._moe_last}, skips={self._total_skips})",
            flush=True,
        )
        return (x_in.float() + r_pred.to(device=x_in.device, dtype=torch.float32)).to(x_in.dtype)

    def _install_layer_wrappers(self) -> None:
        total_layers = len(self.model.block.layers)
        cache_on = self.cache_mode in _CACHE_PRESETS and self._moe_first is not None and self._moe_last is not None

        for i, layer in enumerate(self.model.block.layers):
            orig_forward = layer.forward
            layer.__dict__["_magi2_orig_fwd"] = orig_forward

            def _make_wrapped(idx: int, fn: Callable):
                def _wrapped(*args, **kwargs):
                    if self.interrupt_cb is not None:
                        self.interrupt_cb()
                    if not self._first_step_done and idx == 0:
                        self._first_step_t0 = time.time()
                    if self._expert_reuse_mode and idx == 0:
                        self._reuse_moe_this_step = (
                            self._step_idx in self._reuse_steps
                            and len(self._moe_out_cache) == len(self._moe_indices)
                        )
                        self._capture_moe_this_step = (self._step_idx + 1) in self._reuse_steps
                        if self._reuse_moe_this_step:
                            self._drain_prefetches()
                            self._total_skips += 1
                            print(
                                f"[MAGI2-W4A8]   Step {self._step_idx + 1:02d}/{self.total_steps:02d}: "
                                f"Expert Reuse HIT (live Attention + Shared/Modality MLP + Audio, 0 MoE SSD reads, skips={self._total_skips})",
                                flush=True,
                            )
                    ctx_arg = args[2] if len(args) >= 3 else kwargs.get("ctx")

                    # First-Block Residual Cache: decide at first MoE layer whether to skip the MoE stack
                    if cache_on and idx == self._moe_first:
                        self._skip_moe_this_step = False
                        skipped_out = self._maybe_skip_moe(args[0], ctx=ctx_arg)
                        if skipped_out is not None:
                            if self.layer_progress_cb is not None:
                                self.layer_progress_cb(idx + 1, total_layers)
                            return skipped_out
                        self._cur_h2_cpu = args[0].detach().to(device="cpu", dtype=torch.bfloat16)
                        self._consec_skips = 0
                    elif cache_on and self._skip_moe_this_step and self._moe_first < idx <= self._moe_last:
                        if self.layer_progress_cb is not None:
                            self.layer_progress_cb(idx + 1, total_layers)
                        return args[0]

                    prev_v, prev_s = self._cur_v_len, self._cur_total_s
                    if ctx_arg is not None and getattr(ctx_arg, "sizes", None):
                        self._cur_v_len = int(ctx_arg.sizes[0])
                        self._profile_ctx = ctx_arg
                        self._cur_total_s = int(args[0].shape[0])
                    try:
                        if idx == 0:
                            self._start_heads()
                        tidy(self.device, wanted_gb=max(2.0, 0.2 * args[0].shape[0] / 1000))
                        self._load_layer(idx)
                        res = fn(*args, **kwargs)
                    except BaseException:
                        if self._heads is not None:
                            self._heads.stop()
                        raise
                    finally:
                        self._unload_layer(idx)
                        self._cur_v_len, self._cur_total_s = prev_v, prev_s

                    if cache_on and idx == self._moe_last and not self._skip_moe_this_step and self._cur_h2_cpu is not None:
                        r_new = (res.detach().to(device="cpu", dtype=torch.bfloat16).float() - self._cur_h2_cpu.float()).to(torch.bfloat16)
                        self._prev_h2_cpu = self._cur_h2_cpu
                        self._cur_h2_cpu = None
                        self._prev2_r_cpu = self._prev_r_cpu if self.cache_alpha != 0.0 else None
                        self._prev_r_cpu = r_new

                    if idx == total_layers - 1:
                        if self._heads is not None:
                            self._heads.stop()
                        self._skip_moe_this_step = False
                        self._reuse_moe_this_step = False
                        self._capture_moe_this_step = False
                        self._step_idx += 1

                    if self.layer_progress_cb is not None:
                        self.layer_progress_cb(idx + 1, total_layers)
                    if not self._first_step_done and ((idx + 1) % 10 == 0 or idx + 1 == total_layers):
                        elapsed = time.time() - (self._first_step_t0 or time.time())
                        vram_cur = torch.cuda.memory_allocated(self.device) / (1024**3) if self.device.type == "cuda" else 0.0
                        vram_pk = torch.cuda.max_memory_allocated(self.device) / (1024**3) if self.device.type == "cuda" else 0.0
                        print(
                            f"[MAGI2-W4A8]   Step 1 layer {idx + 1:02d}/{total_layers:02d} ({elapsed:.1f}s elapsed) | "
                            f"VRAM={vram_cur:.2f}/{vram_pk:.2f} GiB | cached={len(self._layer_moe_vram)} VRAM / {len(self._layer_moe_ram)} RAM, common weights of {len(self._dense_on_card)} layers on the card",
                            flush=True,
                        )
                        if idx + 1 == total_layers:
                            self._first_step_done = True
                            if self._prefer_resident_experts:
                                extra = self._more_slots()
                                print(f"[MAGI2-W4A8] Auto resident: common={self._dense_on_card_bytes / 2**30:.2f} GiB, "
                                      f"experts={self._layer_moe_vram_bytes / 2**30:.2f} GiB "
                                      f"({len(self._layer_moe_vram)} layers), extra prefetch slots={extra}", flush=True)
                            kept_ram.drop()  # what this video had no use for
                    return res
                return _wrapped

            layer.forward = _make_wrapped(i, orig_forward)

    def _add_shared_and_modality_ffn(self, mlp_mod: torch.nn.Module, x_norm: Tensor, routed: Tensor, sizes: list[int]) -> Tensor:
        """Add chunked shared FFN + chunked modality FFN (with W4A16 audio/text outlier protection) into ``routed``."""
        tchunk = self.token_chunk
        num_mod = len(sizes)
        n_all = x_norm.shape[0]
        v_split = int(sizes[0]) if sizes and 0 < int(sizes[0]) < n_all else n_all
        for c0 in range(0, v_split, tchunk):
            c1 = min(c0 + tchunk, v_split)
            gu = mlp_mod.shared_gate_up_proj(x_norm[c0:c1])
            h = _swiglu7_fast(gu).to(x_norm.dtype)
            del gu
            routed[c0:c1].add_(mlp_mod.shared_down_proj(h))
            del h
        if v_split < n_all:
            prev_f = self._force_w4a16
            self._force_w4a16 = True
            try:
                for c0 in range(v_split, n_all, tchunk):
                    c1 = min(c0 + tchunk, n_all)
                    gu = mlp_mod.shared_gate_up_proj(x_norm[c0:c1])
                    h = _swiglu7_fast(gu).to(x_norm.dtype)
                    del gu
                    routed[c0:c1].add_(mlp_mod.shared_down_proj(h))
                    del h
            finally:
                self._force_w4a16 = prev_f
        offset = 0
        for j, sz in enumerate(sizes):
            if sz <= 0:
                continue
            for c0 in range(0, sz, tchunk):
                c1 = min(c0 + tchunk, sz)
                n = c1 - c0
                sub_sizes = [n if k == j else 0 for k in range(num_mod)]
                gu = mlp_mod.modality_gate_up_proj(x_norm[offset + c0 : offset + c1], sub_sizes)
                h = _swiglu7_fast(gu).to(x_norm.dtype)
                del gu
                routed[offset + c0 : offset + c1].add_(mlp_mod.modality_down_proj(h, sub_sizes))
                del h
            offset += sz
        return routed

    def _run_chunked_moe_mlp_tail(self, mlp_mod: torch.nn.Module, x_norm: Tensor, moe_out_flat: Tensor, sizes: list[int]) -> Tensor:
        """Compute ``merge_linear(moe_out) + chunked shared FFN + chunked modality FFN``."""
        routed = mlp_mod.merge_linear(moe_out_flat)
        return self._add_shared_and_modality_ffn(mlp_mod, x_norm, routed, sizes)

    def _get_dyn124_layer_source(self, layer_idx: int, gu_prefix: str, dn_prefix: str) -> dict[str, Tensor] | None:
        """Return full cached Dynamic {1,2,4}-bit layer pack (VRAM or RAM), or None to stream per-head."""
        if layer_idx in self._layer_moe_vram:
            return self._layer_moe_vram[layer_idx]
        if layer_idx in self._layer_moe_ram:
            return self._layer_moe_ram[layer_idx]
        if self.vram_cache_bytes <= 0 and self.ram_cache_bytes <= 0:
            return None

        est_bytes = 0
        for pfx in (gu_prefix, dn_prefix):
            for sfx in _DYN124_TENSOR_SFX:
                k = f"{pfx}.{sfx}"
                if k in self.reader:
                    b0, b1 = self.reader.tensor_info(k)["data_offsets"]
                    est_bytes += b1 - b0
        can_vram = self.vram_cache_bytes > 0 and (self._layer_moe_vram_bytes + est_bytes <= self._expert_card_bytes())
        can_ram = self.ram_cache_bytes > 0 and (self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + est_bytes <= self.ram_cache_bytes)
        if not can_vram and not can_ram:
            return None

        read_big = self.reader.read_tensor_direct if self.reader.has_direct_io else (lambda n: self.reader.read_tensor(n, "cpu"))
        pack: dict[str, Tensor] = {}
        for side, pfx in (("gu", gu_prefix), ("dn", dn_prefix)):
            for sfx in _DYN124_TENSOR_SFX:
                k = f"{pfx}.{sfx}"
                big = sfx in ("weight_t4", "weight_t2", "weight_t1", "weight_s_rel_t4", "weight_s_rel_t2", "weight_s_rel_t1")
                pack[f"{side}_{sfx}"] = read_big(k) if big else self.reader.read_tensor(k, "cpu")
        item_bytes = sum(_tensor_bytes(v) for v in pack.values())
        if can_vram and self._layer_moe_vram_bytes + item_bytes <= self._expert_card_bytes():
            gpu_pack = {
                k: v.to(self.device, dtype=torch.float32 if "codebook" in k else v.dtype)
                for k, v in pack.items()
            }
            self._layer_moe_vram[layer_idx] = gpu_pack
            self._layer_moe_vram_bytes += item_bytes
            return gpu_pack
        if can_ram and self._layer_moe_ram_bytes + self._layer_non_moe_cache_bytes + item_bytes <= self.ram_cache_bytes:
            avail = _mem_available_bytes()
            if avail is None or avail - item_bytes >= self._ram_reserve_bytes:
                ram_pack = pack if self.reader.has_direct_io else {k: v.clone() for k, v in pack.items()}
                self._layer_moe_ram[layer_idx] = ram_pack
                self._layer_moe_ram_bytes += item_bytes
                return ram_pack
        return None

    def _fetch_dyn124_head_gpu(
        self, pack: dict[str, Tensor] | None, gu_prefix: str, dn_prefix: str, h: int, n4: int, n2: int, n1: int, E: int
    ) -> dict[str, Tensor]:
        dev = self.device
        out: dict[str, Tensor] = {}
        slices = {
            "t4": (h * n4, (h + 1) * n4),
            "t2": (h * n2, (h + 1) * n2),
            "t1": (h * n1, (h + 1) * n1),
            "meta": (h * E, (h + 1) * E),
        }
        if pack is not None:
            for side in ("gu", "dn"):
                for tier, (a, b) in (("t4", slices["t4"]), ("t2", slices["t2"]), ("t1", slices["t1"])):
                    for stem in ("weight", "weight_s_rel", "weight_s_channel"):
                        src = pack[f"{side}_{stem}_{tier}"][a:b]
                        out[f"{side}_{stem}_{tier}"] = src if src.is_cuda else src.to(dev, non_blocking=False)
                for mkey in ("weight_tier_id", "weight_tier_slot"):
                    src = pack[f"{side}_{mkey}"][slices["meta"][0] : slices["meta"][1]]
                    out[f"{side}_{mkey}"] = src if src.is_cuda else src.to(dev, non_blocking=False)
                for cbk in ("weight_codebook_t4", "weight_codebook_qtip"):
                    src = pack[f"{side}_{cbk}"]
                    out[f"{side}_{cbk}"] = src if src.is_cuda else src.to(dev, dtype=torch.float32)
            return out

        for side, pfx in (("gu", gu_prefix), ("dn", dn_prefix)):
            for tier, (a, b) in (("t4", slices["t4"]), ("t2", slices["t2"]), ("t1", slices["t1"])):
                for stem in ("weight", "weight_s_rel", "weight_s_channel"):
                    out[f"{side}_{stem}_{tier}"] = self.reader.read_slice0_range(f"{pfx}.{stem}_{tier}", a, b, device=dev)
            for mkey in ("weight_tier_id", "weight_tier_slot"):
                a, b = slices["meta"]
                out[f"{side}_{mkey}"] = self.reader.read_slice0_range(f"{pfx}.{mkey}", a, b, device=dev)
            for cbk in ("weight_codebook_t4", "weight_codebook_qtip"):
                out[f"{side}_{cbk}"] = self.reader.read_tensor(f"{pfx}.{cbk}", dev).float()
        return out

    def _install_dyn124_experts(
        self, layer_idx: int, moe: torch.nn.Module, gu_prefix: str, dn_prefix: str, gu_marker: dict, dn_marker: dict
    ) -> None:
        from .native.transformer import swiglu7

        dev = self.device
        epb = self.experts_per_batch
        n4, n2, n1 = int(gu_marker["n4"]), int(gu_marker["n2"]), int(gu_marker["n1"])
        gs4, gs2, gs1 = int(gu_marker.get("group_size_t4", 16)), int(gu_marker.get("group_size_t2", 64)), int(gu_marker.get("group_size_t1", 64))
        gu_rot = int(gu_marker.get("convrot_groupsize", 256))
        dn_rot = int(dn_marker.get("convrot_groupsize", 256))
        pack = self._get_dyn124_layer_source(layer_idx, gu_prefix, dn_prefix)

        def _dyn_experts(x: Tensor, probs: Tensor, ids: Tensor) -> Tensor:
            S, lH, d = x.shape
            E = moe.num_experts
            out = torch.zeros(S, lH, d, dtype=torch.float32, device=dev)
            use_triton_now = self.fast_grouped_mm and _can_use_triton(dev) and x.dtype == torch.bfloat16
            hot_limit = max(2048, self.token_chunk * 8)

            for h in range(lH):
                if moe.head_start + h >= moe.num_heads:
                    continue
                if self.interrupt_cb is not None:
                    self.interrupt_cb()
                hd = self._fetch_dyn124_head_gpu(pack, gu_prefix, dn_prefix, h, n4, n2, n1, E)
                flat = ids[h].flatten()
                order = torch.argsort(flat, stable=True)
                tokens = order // moe.top_k
                weights = probs[h].flatten()[order]
                counts = torch.bincount(flat, minlength=E).tolist()
                head_x = x[:, h]
                head_x_rot = rotate_groups(head_x, gu_rot).contiguous() if use_triton_now else None

                sub_out_all = torch.empty(tokens.numel(), d, dtype=x.dtype, device=dev)
                tok_cursor = 0
                for lo in range(0, E, epb):
                    hi = min(lo + epb, E)
                    c_slice = counts[lo:hi]
                    n_tok = sum(c_slice)
                    if n_tok == 0:
                        continue
                    active_local = [lo + i for i, c in enumerate(c_slice) if c > 0]
                    active_counts = [counts[e_i] for e_i in active_local]
                    act_t = torch.tensor(active_local, dtype=torch.long, device=dev)
                    w_gu_rot = _unpack_dyn124_rotated(
                        hd["gu_weight_tier_id"].index_select(0, act_t),
                        hd["gu_weight_tier_slot"].index_select(0, act_t),
                        hd["gu_weight_t4"], hd["gu_weight_s_rel_t4"], hd["gu_weight_s_channel_t4"], hd["gu_weight_codebook_t4"], gs4,
                        hd["gu_weight_t2"], hd["gu_weight_s_rel_t2"], hd["gu_weight_s_channel_t2"], hd["gu_weight_codebook_qtip"], gs2,
                        hd["gu_weight_t1"], hd["gu_weight_s_rel_t1"], hd["gu_weight_s_channel_t1"], gs1,
                        use_triton=use_triton_now,
                    )
                    w_dn_rot = _unpack_dyn124_rotated(
                        hd["dn_weight_tier_id"].index_select(0, act_t),
                        hd["dn_weight_tier_slot"].index_select(0, act_t),
                        hd["dn_weight_t4"], hd["dn_weight_s_rel_t4"], hd["dn_weight_s_channel_t4"], hd["dn_weight_codebook_t4"], gs4,
                        hd["dn_weight_t2"], hd["dn_weight_s_rel_t2"], hd["dn_weight_s_channel_t2"], hd["dn_weight_codebook_qtip"], gs2,
                        hd["dn_weight_t1"], hd["dn_weight_s_rel_t1"], hd["dn_weight_s_channel_t1"], gs1,
                        use_triton=use_triton_now,
                    )
                    if use_triton_now and head_x_rot is not None:
                        for s_off in range(0, n_tok, hot_limit):
                            s_end = min(s_off + hot_limit, n_tok)
                            if n_tok > hot_limit:
                                s_counts, cur = [], 0
                                for n in active_counts:
                                    s_counts.append(max(0, min(cur + n, s_end) - max(cur, s_off)))
                                    cur += n
                            else:
                                s_counts = active_counts
                            tile_table, bm = _build_tile_table(s_counts, dev)
                            rows_rot = head_x_rot.index_select(0, tokens[tok_cursor + s_off : tok_cursor + s_end]).contiguous()
                            gu_out = _grouped_mm_triton(rows_rot, w_gu_rot, tile_table, bm)
                            hidden = _swiglu7_fast(gu_out)
                            if self._change is not None:
                                self._change(hidden, h, order[tok_cursor + s_off : tok_cursor + s_end], ids[h], probs[h],
                                             lambda w=w_dn_rot: (active_local, unrotate(w, dn_rot)))
                            hidden_rot = rotate_groups(hidden, dn_rot).contiguous()
                            sub_out_all[tok_cursor + s_off : tok_cursor + s_end] = _grouped_mm_triton(hidden_rot, w_dn_rot, tile_table, bm)
                            del rows_rot, gu_out, hidden, hidden_rot, tile_table
                    else:
                        sub_in = head_x.index_select(0, tokens[tok_cursor : tok_cursor + n_tok])
                        c_pos = 0
                        for ai, n in enumerate(active_counts):
                            rr = rotate_groups(sub_in[c_pos : c_pos + n], gu_rot)
                            hh = swiglu7(rr @ w_gu_rot[ai].t()).to(x.dtype)
                            if self._change is not None:
                                self._change(hh, h, order[tok_cursor + c_pos : tok_cursor + c_pos + n], ids[h], probs[h],
                                             lambda w=w_dn_rot: ([active_local[ai]], unrotate(w[ai : ai + 1], dn_rot)))
                            sub_out_all[tok_cursor + c_pos : tok_cursor + c_pos + n] = rotate_groups(hh, dn_rot) @ w_dn_rot[ai].t()
                            c_pos += n
                    del w_gu_rot, w_dn_rot, act_t
                    tok_cursor += n_tok
                out[:, h].index_add_(0, tokens, sub_out_all.float() * weights[:, None])
                del sub_out_all, hd
            return out.to(x.dtype)

        moe._experts = self._with_profile(_dyn_experts, layer_idx, moe)

    def _run_moe_heads_batched_dyn124(
        self,
        layer_idx: int,
        moe: torch.nn.Module,
        gu_prefix: str,
        dn_prefix: str,
        gu_marker: dict,
        dn_marker: dict,
        clip_heads: list[Tensor],
        clip_probs: list[Tensor],
        clip_ids: list[Tensor],
    ) -> None:
        from .native.transformer import swiglu7
        from .progressive_experts import _build_tile_table_indexed

        B = len(clip_heads)
        dev = self.device
        dtype = clip_heads[0].dtype
        d = clip_heads[0].shape[-1]
        E = moe.num_experts
        lH = moe.local_heads
        epb = self.experts_per_batch
        n4, n2, n1 = int(gu_marker["n4"]), int(gu_marker["n2"]), int(gu_marker["n1"])
        gs4, gs2, gs1 = int(gu_marker.get("group_size_t4", 16)), int(gu_marker.get("group_size_t2", 64)), int(gu_marker.get("group_size_t1", 64))
        gu_rot = int(gu_marker.get("convrot_groupsize", 256))
        dn_rot = int(dn_marker.get("convrot_groupsize", 256))
        pack = self._get_dyn124_layer_source(layer_idx, gu_prefix, dn_prefix)
        use_triton_now = self.fast_grouped_mm and _can_use_triton(dev) and dtype == torch.bfloat16
        hot_limit = max(2048, self.token_chunk * 8)

        for h in range(lH):
            if moe.head_start + h >= moe.num_heads:
                continue
            if self.interrupt_cb is not None:
                self.interrupt_cb()
            hd = self._fetch_dyn124_head_gpu(pack, gu_prefix, dn_prefix, h, n4, n2, n1, E)
            clip_routings, clip_order = [], []
            for b in range(B):
                flat = clip_ids[b][h].to(dev).flatten()
                order = torch.argsort(flat, stable=True)
                counts = torch.bincount(flat, minlength=E).tolist()
                toks = order // moe.top_k
                wts = clip_probs[b][h].to(dev).flatten()[order]
                clip_routings.append((toks, wts, counts))
                clip_order.append(order)
            head_outs = [torch.zeros(clip_heads[b].shape[1], d, dtype=torch.float32, device=dev) for b in range(B)]

            for lo in range(0, E, epb):
                hi = min(lo + epb, E)
                union_active = [lo + i for i in range(hi - lo) if any(r[2][lo + i] > 0 for r in clip_routings)]
                if not union_active:
                    continue
                act_t = torch.tensor(union_active, dtype=torch.long, device=dev)
                w_gu_rot = _unpack_dyn124_rotated(
                    hd["gu_weight_tier_id"].index_select(0, act_t),
                    hd["gu_weight_tier_slot"].index_select(0, act_t),
                    hd["gu_weight_t4"], hd["gu_weight_s_rel_t4"], hd["gu_weight_s_channel_t4"], hd["gu_weight_codebook_t4"], gs4,
                    hd["gu_weight_t2"], hd["gu_weight_s_rel_t2"], hd["gu_weight_s_channel_t2"], hd["gu_weight_codebook_qtip"], gs2,
                    hd["gu_weight_t1"], hd["gu_weight_s_rel_t1"], hd["gu_weight_s_channel_t1"], gs1,
                    use_triton=use_triton_now,
                )
                w_dn_rot = _unpack_dyn124_rotated(
                    hd["dn_weight_tier_id"].index_select(0, act_t),
                    hd["dn_weight_tier_slot"].index_select(0, act_t),
                    hd["dn_weight_t4"], hd["dn_weight_s_rel_t4"], hd["dn_weight_s_channel_t4"], hd["dn_weight_codebook_t4"], gs4,
                    hd["dn_weight_t2"], hd["dn_weight_s_rel_t2"], hd["dn_weight_s_channel_t2"], hd["dn_weight_codebook_qtip"], gs2,
                    hd["dn_weight_t1"], hd["dn_weight_s_rel_t1"], hd["dn_weight_s_channel_t1"], gs1,
                    use_triton=use_triton_now,
                )
                upos = {e_id: p for p, e_id in enumerate(union_active)}
                for b in range(B):
                    toks, wts, counts = clip_routings[b]
                    c_slice = counts[lo:hi]
                    n_tok = sum(c_slice)
                    if n_tok == 0:
                        continue
                    tok_start = sum(counts[:lo])
                    hx = clip_heads[b][h].to(dev, non_blocking=True)
                    active_rem = [(upos[lo + i], cnt) for i, cnt in enumerate(c_slice) if cnt > 0]
                    sub_out = torch.empty(n_tok, d, dtype=dtype, device=dev)
                    if use_triton_now:
                        hx_rot = rotate_groups(hx, gu_rot).contiguous()
                        for s_off in range(0, n_tok, hot_limit):
                            s_end = min(s_off + hot_limit, n_tok)
                            s_pairs, cur = [], 0
                            for ep_i, cnt in active_rem:
                                ov = max(0, min(cur + cnt, s_end) - max(cur, s_off))
                                if ov > 0:
                                    s_pairs.append((ep_i, ov))
                                cur += cnt
                            tile_table, bm = _build_tile_table_indexed(s_pairs, dev)
                            rr = hx_rot.index_select(0, toks[tok_start + s_off : tok_start + s_end]).contiguous()
                            hh = _swiglu7_fast(_grouped_mm_triton(rr, w_gu_rot, tile_table, bm))
                            if self._change is not None:
                                self._change(hh, h, clip_order[b][tok_start + s_off : tok_start + s_end], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                            sub_out[s_off:s_end] = _grouped_mm_triton(rotate_groups(hh, dn_rot).contiguous(), w_dn_rot, tile_table, bm)
                            del rr, hh, tile_table
                        del hx_rot
                    else:
                        sub_in = hx.index_select(0, toks[tok_start : tok_start + n_tok])
                        c_pos = 0
                        for ep_i, cnt in active_rem:
                            rr = rotate_groups(sub_in[c_pos : c_pos + cnt], gu_rot)
                            hh = swiglu7(rr @ w_gu_rot[ep_i].t()).to(dtype)
                            if self._change is not None:
                                self._change(hh, h, clip_order[b][tok_start + c_pos : tok_start + c_pos + cnt], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                            sub_out[c_pos : c_pos + cnt] = rotate_groups(hh, dn_rot) @ w_dn_rot[ep_i].t()
                            c_pos += cnt
                    head_outs[b].index_add_(0, toks[tok_start : tok_start + n_tok], sub_out.float() * wts[tok_start : tok_start + n_tok, None])
                    del hx, sub_out
                del w_gu_rot, w_dn_rot, act_t
            for b in range(B):
                clip_heads[b][h].copy_(head_outs[b].to(dtype))
            del head_outs, hd

    def _run_moe_heads_batched(
        self,
        layer_idx: int,
        moe: torch.nn.Module,
        markers: dict[str, dict],
        clip_heads: list[Tensor],
        clip_probs: list[Tensor],
        clip_ids: list[Tensor],
    ) -> None:
        """Stream each MoE head ONCE from SSD/cache and apply to all B clips (in-place into contiguous ``[lH, S, d]`` ``clip_heads``)."""
        from .native.transformer import swiglu7, swiglu7_pair

        B = len(clip_heads)
        lH, S, d = clip_heads[0].shape
        E = moe.num_experts
        dtype = clip_heads[0].dtype
        dev = self.device
        active_heads = [h for h in range(lH) if moe.head_start + h < moe.num_heads]
        if not active_heads:
            for b in range(B):
                clip_heads[b].zero_()
            return

        gu_prefix = f"block.layers.{layer_idx}.mlp.moe_mlp.W_gate_up"
        dn_prefix = f"block.layers.{layer_idx}.mlp.moe_mlp.W_down"
        gu_marker = markers[gu_prefix]
        dn_marker = markers[dn_prefix]
        gu_bits = self._BITS_BY_FORMAT[gu_marker["format"]]
        dn_bits = self._BITS_BY_FORMAT[dn_marker["format"]]
        gu_gs = int(gu_marker.get("group_size", 16))
        dn_gs = int(dn_marker.get("group_size", 16))
        gu_rot = int(gu_marker.get("convrot_groupsize", 256))
        dn_rot = int(dn_marker.get("convrot_groupsize", 256))
        is_prog = gu_marker.get("format") == "prog_w24_int8" and dn_marker.get("format") == "prog_w24_int8"
        is_e8p = gu_marker.get("format") == "quip_e8p_2bit" and dn_marker.get("format") == "quip_e8p_2bit"
        is_qtip2 = gu_marker.get("format") == "qtip_tcq_2bit" and dn_marker.get("format") == "qtip_tcq_2bit"
        is_qtip15 = gu_marker.get("format") == "qtip_tcq_15bit" and dn_marker.get("format") == "qtip_tcq_15bit"
        is_qtip = is_qtip2 or is_qtip15
        is_dyn124 = gu_marker.get("format") == "dyn_124_qtip" and dn_marker.get("format") == "dyn_124_qtip"
        if is_dyn124:
            self._run_moe_heads_batched_dyn124(
                layer_idx, moe, gu_prefix, dn_prefix, gu_marker, dn_marker, clip_heads, clip_probs, clip_ids
            )
            return
        pack, gu_cb, dn_cb = self._get_layer_moe_source(layer_idx, gu_prefix, dn_prefix)
        gu_cb16 = (
            pack["gu_cb16"] if (is_prog and pack is not None and "gu_cb16" in pack and pack["gu_cb16"] is not None)
            else (self.reader.read_tensor(f"{gu_prefix}.weight_codebook", self.device).float() if is_prog else None)
        )
        dn_cb16 = (
            pack["dn_cb16"] if (is_prog and pack is not None and "dn_cb16" in pack and pack["dn_cb16"] is not None)
            else (self.reader.read_tensor(f"{dn_prefix}.weight_codebook", self.device).float() if is_prog else None)
        )
        f_dim = moe.d_expert
        copy_stream = self._copy_stream
        io_pool = self._io_pool
        epb = self.experts_per_batch
        use_cuda_w4a8 = dev.type == "cuda"
        use_4bit_cuda = use_cuda_w4a8 and (
            (gu_bits == 4 and dn_bits == 4)
            or (gu_marker.get("format") == "quip_e8p_2bit" and dn_marker.get("format") == "quip_e8p_2bit")
            or is_qtip
        )
        want_triton = self.fast_grouped_mm and use_4bit_cuda and gu_cb is not None and dn_cb is not None and _can_use_triton(dev)
        use_triton_now = want_triton and _can_use_triton(dev) and dtype == torch.bfloat16
        is_vram_pack = pack is not None and pack["gu_q"].is_cuda

        tasks: list[tuple[int, int, int]] = []
        for h in active_heads:
            base = h * E
            # Keep 1 full-head task even for VRAM-cached packs: the inner
            # `for lo in range(0, n_exp, epb)` loop already chunks expert unpacking
            # by `epb`, whereas splitting tasks forces `is_full_head=False` and
            # round-trips unpinned float32 accumulators over PCIe on every chunk.
            tasks.append((h, base, base + E))

        def _fetch_task_cpu(t_idx: int, slot: int) -> dict[str, Tensor]:
            self._wait_slot(slot)
            _, e0, e1 = tasks[t_idx]
            return self._load_moe_batch_cpu(gu_prefix, dn_prefix, pack, e0, e1, slot)

        pending_fut = None
        cur_gpu = None
        if is_vram_pack:
            self._prefetch_next_non_moe(layer_idx + 1)
        elif io_pool is not None:
            if (
                self._next_head0_fut is not None
                and self._next_head0_idx == layer_idx
                and self._next_head0_range == (tasks[0][1], tasks[0][2])
                and pack is None
            ):
                b0 = self._next_head0_fut.result()
                self._next_head0_fut = None
                self._next_head0_idx = None
                self._next_head0_range = None
                cur_gpu = self._to_gpu_async(b0, slot=2)
            else:
                if self._next_head0_fut is not None:
                    try:
                        self._next_head0_fut.result()
                    except Exception:
                        pass
                    self._next_head0_fut = None
                    self._next_head0_idx = None
                    self._next_head0_range = None
                cur_gpu = self._to_gpu_async(_fetch_task_cpu(0, 0), slot=0)
            if len(tasks) > 1:
                pending_fut = io_pool.submit(_fetch_task_cpu, 1, 1)
            else:
                self._prefetch_next_non_moe(layer_idx + 1)
                self._prefetch_next_head0(layer_idx + 1, E)
        else:
            cur_gpu = self._to_gpu_async(_fetch_task_cpu(0, 0), slot=0)

        hot_limit = max(2048, self.token_chunk * 8)
        # Keep per-head float32 accumulator on CPU only when VRAM-pack splits a head across multiple tasks
        head_accums: dict[int, list[Tensor]] = {}

        for t_idx, (h, e0, e1) in enumerate(tasks):
            if self.interrupt_cb is not None:
                self.interrupt_cb()
            local_e0 = e0 - h * E
            local_e1 = e1 - h * E

            if is_vram_pack:
                gu_q, gu_sr, gu_sc = pack["gu_q"][e0:e1], pack["gu_sr"][e0:e1], pack["gu_sc"][e0:e1]
                dn_q, dn_sr, dn_sc = pack["dn_q"][e0:e1], pack["dn_sr"][e0:e1], pack["dn_sc"][e0:e1]
                gu_sgn = pack["gu_sgn"][e0:e1] if pack.get("gu_sgn") is not None else None
                dn_sgn = pack["dn_sgn"][e0:e1] if pack.get("dn_sgn") is not None else None
            else:
                if copy_stream is not None:
                    torch.cuda.current_stream(dev).wait_stream(copy_stream)
                    # The previous head's buffers belong to the copy stream and are freed there once the
                    # names below are rebound: order that free after the compute work that reads them.
                    copy_stream.wait_stream(torch.cuda.current_stream(dev))
                gu_q, gu_sr, gu_sc, dn_q, dn_sr, dn_sc, gu_sgn, dn_sgn = cur_gpu
                if t_idx + 1 < len(tasks):
                    next_slot = (t_idx + 1) % 2
                    if pending_fut is not None:
                        next_cpu = pending_fut.result()
                        cur_gpu = self._to_gpu_async(next_cpu, slot=next_slot)
                        if t_idx + 2 < len(tasks):
                            pending_fut = io_pool.submit(_fetch_task_cpu, t_idx + 2, t_idx % 2)
                        else:
                            pending_fut = None
                            self._prefetch_next_non_moe(layer_idx + 1)
                    else:
                        cur_gpu = self._to_gpu_async(_fetch_task_cpu(t_idx + 1, 0), slot=0)
                else:
                    cur_gpu = None
                    self._prefetch_next_non_moe(layer_idx + 1)
                    if pack is None:
                        self._prefetch_next_head0(layer_idx + 1, E)

            is_full_head = (local_e0 == 0 and local_e1 == E)
            if not is_full_head and h not in head_accums:
                head_accums[h] = [torch.zeros(clip_heads[b].shape[1], d, dtype=torch.float32, device="cpu") for b in range(B)]

            # Prepare per-clip routing metadata for this (head, expert range)
            clip_routings: list[tuple[Tensor, Tensor, list[int], int] | None] = []
            clip_order: list[Tensor] = []  # of the rows of this (head, expert range)
            for b in range(B):
                flat = clip_ids[b][h].to(dev).flatten()
                order = torch.argsort(flat, stable=True)
                counts_all = torch.bincount(flat, minlength=E).tolist()
                sub_counts = counts_all[local_e0:local_e1]
                sub_n = sum(sub_counts)
                tok_off = sum(counts_all[:local_e0])
                clip_order.append(order[tok_off : tok_off + sub_n])
                if sub_n == 0:
                    clip_routings.append(None)
                    continue
                sub_toks = (order // moe.top_k)[tok_off : tok_off + sub_n]
                sub_wts = clip_probs[b][h].to(dev).flatten()[order][tok_off : tok_off + sub_n]
                clip_routings.append((sub_toks, sub_wts, sub_counts, sub_n))

            head_outs_gpu = [torch.zeros(clip_heads[b].shape[1], d, dtype=torch.float32, device=dev) for b in range(B)] if is_full_head else None
            # Process expert chunks (`epb` experts): unpack ONCE on GPU, then run all B clips!
            n_exp = local_e1 - local_e0
            for lo in range(0, n_exp, epb):
                hi = min(lo + epb, n_exp)
                # Union of experts active in ANY clip for this chunk
                union_active = [idx for idx in range(hi - lo) if any(r is not None and r[2][lo + idx] > 0 for r in clip_routings)]
                if not union_active:
                    continue

                if use_triton_now:
                    try:
                        if len(union_active) == (hi - lo):
                            gq, gsr, gsc = gu_q[lo:hi], gu_sr[lo:hi], gu_sc[lo:hi]
                            dq, dsr, dsc = dn_q[lo:hi], dn_sr[lo:hi], dn_sc[lo:hi]
                            gsn = gu_sgn[lo:hi] if gu_sgn is not None else None
                            dsn = dn_sgn[lo:hi] if dn_sgn is not None else None
                            act_rel = None
                        else:
                            idx_t = torch.tensor([lo + a for a in union_active], dtype=torch.long, device=dev)
                            gq, gsr, gsc = gu_q.index_select(0, idx_t), gu_sr.index_select(0, idx_t), gu_sc.index_select(0, idx_t)
                            dq, dsr, dsc = dn_q.index_select(0, idx_t), dn_sr.index_select(0, idx_t), dn_sc.index_select(0, idx_t)
                            gsn = gu_sgn.index_select(0, idx_t) if gu_sgn is not None else None
                            dsn = dn_sgn.index_select(0, idx_t) if dn_sgn is not None else None
                            act_rel = union_active

                        # Unpack ONCE and reuse across all B clips!
                        w_gu_rot = self._unpack_moe_slice(gq, gsr, gsc, gu_cb, gu_gs, is_prog, gu_prefix, e0 + lo, e0 + hi, act_rel, gu_cb16, sgn=gsn, is_qtip=is_qtip, is_qtip15=is_qtip15)
                        w_dn_rot = self._unpack_moe_slice(dq, dsr, dsc, dn_cb, dn_gs, is_prog, dn_prefix, e0 + lo, e0 + hi, act_rel, dn_cb16, sgn=dsn, is_qtip=is_qtip, is_qtip15=is_qtip15)
                        union_pos = {a: p for p, a in enumerate(union_active)}

                        for b in range(B):
                            rt = clip_routings[b]
                            if rt is None:
                                continue
                            sub_toks, sub_wts, sub_counts, _ = rt
                            c_slice = sub_counts[lo:hi]
                            n_tok = sum(c_slice)
                            if n_tok == 0:
                                continue
                            tok_start = sum(sub_counts[:lo])
                            head_x_b = clip_heads[b][h].to(dev, non_blocking=True)
                            head_x_rot = rotate_groups(head_x_b, gu_rot).contiguous()
                            del head_x_b

                            # Build remapped counts matching union-packed expert slice
                            active_remapped: list[tuple[int, int]] = [(union_pos[idx], cnt) for idx, cnt in enumerate(c_slice) if cnt > 0]
                            sub_out = torch.empty(n_tok, d, dtype=dtype, device=dev)
                            for s_off in range(0, n_tok, hot_limit):
                                s_end = min(s_off + hot_limit, n_tok)
                                tiles_spec: list[tuple[int, int, int]] = []
                                bm = 32 if (s_end - s_off) <= max(1, len(active_remapped)) * 32 else 64
                                cursor = 0
                                out_off = 0
                                for exp_p, cnt in active_remapped:
                                    take = max(0, min(cursor + cnt, s_end) - max(cursor, s_off))
                                    if take > 0:
                                        end_o = out_off + take
                                        for st in range(out_off, end_o, bm):
                                            tiles_spec.append((st, end_o, exp_p))
                                        out_off = end_o
                                    cursor += cnt
                                tile_table = torch.tensor(tiles_spec, dtype=torch.int32, device="cpu", pin_memory=dev.type == "cuda").to(dev, non_blocking=True)
                                rows_rot = head_x_rot.index_select(0, sub_toks[tok_start + s_off : tok_start + s_end]).contiguous()
                                gu_out = _grouped_mm_triton(rows_rot, w_gu_rot, tile_table, bm)
                                del rows_rot
                                hidden = _swiglu7_fast(gu_out)
                                del gu_out
                                if self._change is not None:
                                    self._change(hidden, h, clip_order[b][tok_start + s_off : tok_start + s_end], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                                hidden_rot = rotate_groups(hidden, dn_rot).contiguous()
                                del hidden
                                sub_out[s_off:s_end] = _grouped_mm_triton(hidden_rot, w_dn_rot, tile_table, bm)
                                del hidden_rot, tile_table

                            del head_x_rot
                            if is_full_head:
                                head_outs_gpu[b].index_add_(0, sub_toks[tok_start : tok_start + n_tok], sub_out.float() * sub_wts[tok_start : tok_start + n_tok, None])
                            else:
                                acc_gpu = head_accums[h][b].to(dev)
                                acc_gpu.index_add_(0, sub_toks[tok_start : tok_start + n_tok], sub_out.float() * sub_wts[tok_start : tok_start + n_tok, None])
                                head_accums[h][b] = acc_gpu.cpu()
                                del acc_gpu
                            del sub_out
                        del w_gu_rot, w_dn_rot
                        continue
                    except torch.cuda.OutOfMemoryError:
                        raise
                    except Exception as exc:
                        _TRITON_FAILED_DEVICES.add(str(dev))
                        use_triton_now = False
                        if not self._triton_warned:
                            self._triton_warned = True
                            print(f"[MAGI2-W4A8] Triton batched MoE failed ({exc}); falling back to ck/eager.", flush=True)

                # Non-Triton fallback (QTIP PyTorch, ck CUDA, or eager dequant)
                use_ck_w4 = use_4bit_cuda and not is_qtip and not is_e8p
                if is_qtip:
                    _qdec = _decode_qtip15_pytorch if is_qtip15 else _decode_qtip_pytorch
                    w_gu = _qdec(gu_q[lo:hi], gu_sr[lo:hi], gu_sc[lo:hi], gu_cb, group_size=gu_gs).to(dtype)
                    w_dn = _qdec(dn_q[lo:hi], dn_sr[lo:hi], dn_sc[lo:hi], dn_cb, group_size=dn_gs).to(dtype)
                elif not use_ck_w4:
                    w_gu = dequant_w4a8(gu_q[lo:hi], gu_sr[lo:hi], gu_sc[lo:hi], gu_cb, group_size=gu_gs, convrot_groupsize=gu_rot, bits=gu_bits, out_dtype=dtype)
                    w_dn = dequant_w4a8(dn_q[lo:hi], dn_sr[lo:hi], dn_sc[lo:hi], dn_cb, group_size=dn_gs, convrot_groupsize=dn_rot, bits=dn_bits, out_dtype=dtype)
                for b in range(B):
                    rt = clip_routings[b]
                    if rt is None:
                        continue
                    sub_toks, sub_wts, sub_counts, _ = rt
                    c_slice = sub_counts[lo:hi]
                    n_tok = sum(c_slice)
                    if n_tok == 0:
                        continue
                    tok_start = sum(sub_counts[:lo])
                    head_x_b = clip_heads[b][h].to(dev, non_blocking=True)
                    sub_in = head_x_b.index_select(0, sub_toks[tok_start : tok_start + n_tok])
                    sub_out = torch.empty_like(sub_in)
                    cur_o = 0
                    for e, n in enumerate(c_slice):
                        if n:
                            rows = sub_in[cur_o : cur_o + n]
                            if is_qtip:
                                rows_rot = rotate_groups(rows, gu_rot)
                                hidden = swiglu7(rows_rot @ w_gu[e].t()).to(dtype)
                                if self._change is not None:
                                    self._change(hidden, h, clip_order[b][tok_start + cur_o : tok_start + cur_o + n], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                                hidden_rot = rotate_groups(hidden, dn_rot)
                                sub_out[cur_o : cur_o + n] = hidden_rot @ w_dn[e].t()
                            elif use_ck_w4:
                                gu_out = kitchen("w4a8_int8_linear", rows.device)(rows, gu_q[lo + e], gu_sr[lo + e], gu_sc[lo + e], codebook=gu_cb, group_size=gu_gs, convrot_groupsize=gu_rot, out_dtype=dtype)
                                hidden = swiglu7(gu_out).to(dtype)
                                if self._change is not None:
                                    self._change(hidden, h, clip_order[b][tok_start + cur_o : tok_start + cur_o + n], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                                sub_out[cur_o : cur_o + n] = kitchen("w4a8_int8_linear", hidden.device)(hidden, dn_q[lo + e], dn_sr[lo + e], dn_sc[lo + e], codebook=dn_cb, group_size=dn_gs, convrot_groupsize=dn_rot, out_dtype=dtype)
                            else:
                                hidden = swiglu7_pair(rows @ w_gu[e, :f_dim].t(), rows @ w_gu[e, f_dim:].t()).to(dtype)
                                if self._change is not None:
                                    self._change(hidden, h, clip_order[b][tok_start + cur_o : tok_start + cur_o + n], clip_ids[b][h].to(dev), clip_probs[b][h].to(dev), None, b)
                                sub_out[cur_o : cur_o + n] = hidden @ w_dn[e].t()
                            cur_o += n
                    if is_full_head:
                        head_outs_gpu[b].index_add_(0, sub_toks[tok_start : tok_start + n_tok], sub_out.float() * sub_wts[tok_start : tok_start + n_tok, None])
                    else:
                        acc_gpu = head_accums[h][b].to(dev)
                        acc_gpu.index_add_(0, sub_toks[tok_start : tok_start + n_tok], sub_out.float() * sub_wts[tok_start : tok_start + n_tok, None])
                        head_accums[h][b] = acc_gpu.cpu()
                        del acc_gpu
                    del head_x_b, sub_in, sub_out
                if not use_ck_w4:
                    del w_gu, w_dn

            if is_full_head and head_outs_gpu is not None:
                for b in range(B):
                    clip_heads[b][h].copy_(head_outs_gpu[b].to(dtype), non_blocking=True)
                if dev.type == "cuda":
                    torch.cuda.current_stream(dev).synchronize()
                del head_outs_gpu
            elif local_e1 == E and h in head_accums:
                acc_list = head_accums.pop(h)
                for b in range(B):
                    clip_heads[b][h].copy_(acc_list[b].to(dtype))
                del acc_list

        if copy_stream is not None:
            copy_stream.wait_stream(torch.cuda.current_stream(dev))  # same for the last head

    def _maybe_skip_moe_batch(self, hiddens_cpu: list[Tensor], ctxs: list | None = None) -> list[Tensor] | None:
        if self.cache_mode not in _CACHE_PRESETS or self._moe_first is None or self._moe_last is None:
            return None
        warmup, tail, max_consec, thr_default = _CACHE_PRESETS[self.cache_mode]
        thr = thr_default if self.cache_threshold_override is None else float(self.cache_threshold_override)
        step = self._step_idx
        if not (
            step >= warmup
            and step < (self.total_steps - tail)
            and self._consec_skips < max_consec
            and self._batch_prev_h2_cpu is not None
            and self._batch_prev_r_cpu is not None
            and len(self._batch_prev_h2_cpu) == len(hiddens_cpu)
        ):
            return None
        pairs = [
            self._modality_rel_l1(h, ph, ctxs[b] if ctxs is not None and b < len(ctxs) else None)
            for b, (h, ph) in enumerate(zip(hiddens_cpu, self._batch_prev_h2_cpu))
        ]
        max_v = max(p[0] for p in pairs)
        max_a = max(p[1] for p in pairs)
        a_thr = thr * 1.15
        if max_v > thr or max_a > a_thr:
            return None
        self._drain_prefetches()
        self._consec_skips += 1
        self._total_skips += 1
        print(
            f"[MAGI2-W4A8]   Step {step + 1:02d}/{self.total_steps:02d}: Batch First-Block Cache HIT "
            f"(max_v={max_v:.4f} <= {thr:.3f}, max_a={max_a:.4f} <= {a_thr:.3f}, "
            f"skip {self._moe_first}..{self._moe_last} for {len(hiddens_cpu)} clips, skips={self._total_skips})",
            flush=True,
        )
        out: list[Tensor] = []
        for b, h in enumerate(hiddens_cpu):
            r_pred = self._batch_prev_r_cpu[b].float()
            if self.cache_alpha != 0.0 and self._batch_prev2_r_cpu is not None:
                r_pred = r_pred + self.cache_alpha * (r_pred - self._batch_prev2_r_cpu[b].float())
            out.append((h.float() + r_pred).to(h.dtype))
        return out

    @torch.inference_mode()
    def run_batched_step(self, hiddens_cpu: list[Tensor], rope, ctx) -> list[Tensor]:
        """Run all B clips (shared or per-clip variable-length rope/ctx) loading each layer/head ONCE per step (~0 extra VRAM)."""
        B = len(hiddens_cpu)
        ropes = rope if isinstance(rope, list) else [rope] * B
        ctxs = ctx if isinstance(ctx, list) else [ctx] * B
        total_layers = len(self.model.block.layers)
        cache_on = self.cache_mode in _CACHE_PRESETS and self._moe_first is not None and self._moe_last is not None
        dev = self.device
        if not self._first_step_done:
            self._first_step_t0 = time.time()

        cur_h2_batch: list[Tensor] | None = None
        skip_moe = False
        reuse_batch = (
            self._expert_reuse_mode
            and self._step_idx in self._reuse_steps
            and len(self._moe_out_cache_batch) == len(self._moe_indices)
        )
        capture_batch = self._expert_reuse_mode and ((self._step_idx + 1) in self._reuse_steps)
        if reuse_batch:
            self._drain_prefetches()
            self._total_skips += 1
            print(
                f"[MAGI2-W4A8]   Step {self._step_idx + 1:02d}/{self.total_steps:02d}: "
                f"Batch Expert Reuse HIT (live Attention + Shared/Modality MLP + Audio, 0 MoE SSD reads for {B} clips, skips={self._total_skips})",
                flush=True,
            )
        pin_ok = dev.type == "cuda"
        # Reuse pre-allocated pinned CPU head buffers across all 36 MoE layers (eliminates 30x unpinned D2H stall!)
        if not hasattr(self, "_batch_head_bufs"):
            self._batch_head_bufs: list[Tensor] = []
        idx = 0
        while idx < total_layers:
            if self.interrupt_cb is not None:
                self.interrupt_cb()
            if cache_on and idx == self._moe_first:
                skipped = self._maybe_skip_moe_batch(hiddens_cpu, ctxs=ctxs)
                if skipped is not None:
                    for b in range(B):
                        hiddens_cpu[b].copy_(skipped[b])
                    skip_moe = True
                    for s_i in range(self._moe_first, self._moe_last + 1):
                        if self.layer_progress_cb is not None:
                            self.layer_progress_cb(s_i + 1, total_layers)
                    idx = self._moe_last + 1
                    continue
                cur_h2_batch = [h.to(dtype=torch.bfloat16).clone() for h in hiddens_cpu]
                self._consec_skips = 0

            layer = self.model.block.layers[idx]
            orig_fwd = layer.__dict__.get("_magi2_orig_fwd")
            if orig_fwd is None:
                orig_fwd = layer.forward.__closure__[0].cell_contents if layer.forward.__closure__ else layer.forward
            self._reuse_moe_this_step = reuse_batch
            self._load_layer(idx)
            try:
                if hasattr(layer.mlp, "moe_mlp") and reuse_batch and idx in self._moe_out_cache_batch:
                    # Live Attention + cached MoE routed output + live Shared/Modality MLP (0 MoE SSD reads!)
                    cached_list = self._moe_out_cache_batch[idx]
                    for b in range(B):
                        ctx_b = ctxs[b]
                        rope_b = ropes[b]
                        sizes_b = list(ctx_b.sizes)
                        self._cur_v_len = int(sizes_b[0]) if sizes_b else None
                        h_gpu = hiddens_cpu[b].to(dev, non_blocking=pin_ok)
                        S = h_gpu.shape[0]
                        self._cur_total_s = S
                        s = h_gpu.view(S, layer.n, -1)
                        h_post_a, h_res_a, inp_a = layer.mhc_attn.pre(s, ctx_b)
                        s = chunked_hyper_post(s, layer.attention(inp_a, rope_b, ctx_b), h_post_a, h_res_a)
                        h_post_m, h_res_m, inp_m = layer.mhc_mlp.pre(s, ctx_b)
                        x_norm = layer.mlp.pre_norm(inp_m, sizes_b)
                        routed = cached_list[b].to(dev, dtype=x_norm.dtype, non_blocking=pin_ok).clone()
                        routed = self._add_shared_and_modality_ffn(layer.mlp, x_norm, routed, sizes_b)
                        s = chunked_hyper_post(s, routed, h_post_m, h_res_m)
                        hiddens_cpu[b].copy_(s.reshape(S, -1), non_blocking=pin_ok)
                        del h_gpu, s, h_post_a, h_res_a, inp_a, h_post_m, h_res_m, inp_m, x_norm, routed
                    if pin_ok:
                        torch.cuda.current_stream(dev).synchronize()
                elif hasattr(layer.mlp, "moe_mlp"):
                    moe = layer.mlp.moe_mlp
                    markers = self._layer_markers.get(idx, {})
                    clip_heads: list[Tensor] = []
                    clip_probs: list[Tensor] = []
                    clip_ids: list[Tensor] = []
                    # Pass 1: attention + pre-MLP + router (1 clip on GPU at a time, pinned async D2H/H2D -> 30x faster!)
                    for b in range(B):
                        ctx_b = ctxs[b]
                        rope_b = ropes[b]
                        sizes_b = list(ctx_b.sizes)
                        self._cur_v_len = int(sizes_b[0]) if sizes_b else None
                        h_gpu = hiddens_cpu[b].to(dev, non_blocking=pin_ok)
                        S = h_gpu.shape[0]
                        self._cur_total_s = S
                        s = h_gpu.view(S, layer.n, -1)
                        h_post_a, h_res_a, inp_a = layer.mhc_attn.pre(s, ctx_b)
                        s = chunked_hyper_post(s, layer.attention(inp_a, rope_b, ctx_b), h_post_a, h_res_a)
                        hiddens_cpu[b].copy_(s.reshape(S, -1), non_blocking=pin_ok)
                        _, _, inp_m = layer.mhc_mlp.pre(s, ctx_b)
                        x_norm = layer.mlp.pre_norm(inp_m, sizes_b)
                        heads = layer.mlp.split_linear(x_norm).view(S, moe.num_heads, moe.d_head)
                        probs, ids = moe._route(heads)
                        # Store contiguous head-major [H, S, d] in reusable pinned CPU buffer
                        want_shape = (moe.num_heads, S, moe.d_head)
                        if len(self._batch_head_bufs) <= b or self._batch_head_bufs[b].shape != want_shape or self._batch_head_bufs[b].dtype != heads.dtype:
                            buf_b = alloc_exact_pinned(want_shape, heads.dtype, pin_memory=pin_ok)
                            if len(self._batch_head_bufs) <= b:
                                self._batch_head_bufs.append(buf_b)
                            else:
                                self._batch_head_bufs[b] = buf_b
                        self._batch_head_bufs[b].copy_(heads.permute(1, 0, 2).contiguous(), non_blocking=pin_ok)
                        clip_heads.append(self._batch_head_bufs[b])
                        clip_probs.append(probs.detach().cpu())
                        clip_ids.append(ids.detach().cpu())
                        del h_gpu, s, h_post_a, h_res_a, inp_a, inp_m, x_norm, heads, probs, ids
                    if pin_ok:
                        torch.cuda.current_stream(dev).synchronize()

                    # Pass 2: shared MoE head streaming (1 SSD read + 1 Triton unpack for ALL B clips!)
                    self._clip_pictures = [int(c.sizes[0]) for c in ctxs]
                    self._with_profile(self._run_moe_heads_batched, idx, moe)(idx, moe, markers, clip_heads, clip_probs, clip_ids)
                    del clip_probs, clip_ids

                    # Pass 3: merge + shared/modality FFN + mhc_mlp.post (1 clip on GPU at a time, pinned async!)
                    cap_list: list[Tensor] = [] if capture_batch else []
                    cap_ok = capture_batch
                    for b in range(B):
                        ctx_b = ctxs[b]
                        sizes_b = list(ctx_b.sizes)
                        self._cur_v_len = int(sizes_b[0]) if sizes_b else None
                        h_gpu = hiddens_cpu[b].to(dev, non_blocking=pin_ok)
                        S = h_gpu.shape[0]
                        self._cur_total_s = S
                        s = h_gpu.view(S, layer.n, -1)
                        h_post_m, h_res_m, inp_m = layer.mhc_mlp.pre(s, ctx_b)
                        x_norm = layer.mlp.pre_norm(inp_m, sizes_b)
                        moe_hsd = clip_heads[b].to(dev, non_blocking=pin_ok)
                        moe_flat = moe_hsd.permute(1, 0, 2).contiguous().reshape(S, -1)
                        del moe_hsd
                        routed = layer.mlp.merge_linear(moe_flat)
                        if cap_ok:
                            need_b = routed.numel() * 2
                            avail = _mem_available_bytes()
                            if avail is None or avail - need_b >= 4 * (1024**3):
                                cap_list.append(routed.detach().to(device="cpu", dtype=torch.bfloat16))
                            else:
                                cap_ok = False
                        routed = self._add_shared_and_modality_ffn(layer.mlp, x_norm, routed, sizes_b)
                        s = chunked_hyper_post(s, routed, h_post_m, h_res_m)
                        hiddens_cpu[b].copy_(s.reshape(S, -1), non_blocking=pin_ok)
                        del h_gpu, s, h_post_m, h_res_m, inp_m, x_norm, moe_flat, routed
                    if capture_batch and cap_ok and len(cap_list) == B:
                        self._moe_out_cache_batch[idx] = cap_list
                    if pin_ok:
                        torch.cuda.current_stream(dev).synchronize()
                    del clip_heads
                else:
                    # Dense layer (0, 1, 38, 39): run all B clips while weights are loaded!
                    for b in range(B):
                        sizes_b = list(ctxs[b].sizes) if getattr(ctxs[b], "sizes", None) else []
                        self._cur_v_len = int(sizes_b[0]) if sizes_b else None
                        h_gpu = hiddens_cpu[b].to(dev, non_blocking=pin_ok)
                        self._cur_total_s = h_gpu.shape[0]
                        out_gpu = orig_fwd(h_gpu, ropes[b], ctxs[b])
                        hiddens_cpu[b].copy_(out_gpu, non_blocking=pin_ok)
                        del h_gpu, out_gpu
                    if pin_ok:
                        torch.cuda.current_stream(dev).synchronize()
            finally:
                self._reuse_moe_this_step = False
                self._cur_v_len = None
                self._cur_total_s = None
                self._unload_layer(idx)

            if cache_on and idx == self._moe_last and not skip_moe and cur_h2_batch is not None:
                r_batch = [(hiddens_cpu[b].float() - cur_h2_batch[b].float()).to(torch.bfloat16) for b in range(B)]
                self._batch_prev_h2_cpu = cur_h2_batch
                cur_h2_batch = None
                self._batch_prev2_r_cpu = self._batch_prev_r_cpu if self.cache_alpha != 0.0 else None
                self._batch_prev_r_cpu = r_batch

            if self.layer_progress_cb is not None:
                self.layer_progress_cb(idx + 1, total_layers)
            if not self._first_step_done and ((idx + 1) % 10 == 0 or idx + 1 == total_layers):
                elapsed = time.time() - (self._first_step_t0 or time.time())
                vram_cur = torch.cuda.memory_allocated(dev) / (1024**3) if dev.type == "cuda" else 0.0
                vram_pk = torch.cuda.max_memory_allocated(dev) / (1024**3) if dev.type == "cuda" else 0.0
                print(
                    f"[MAGI2-W4A8]   Step 1 layer {idx + 1:02d}/{total_layers:02d} ({elapsed:.1f}s elapsed, batch={B}) | "
                    f"VRAM={vram_cur:.2f}/{vram_pk:.2f} GiB | cached={len(self._layer_moe_vram)} VRAM / {len(self._layer_moe_ram)} RAM, common weights of {len(self._dense_on_card)} layers on the card",
                    flush=True,
                )
                if idx + 1 == total_layers:
                    self._first_step_done = True
            idx += 1

        self._step_idx += 1
        return hiddens_cpu
