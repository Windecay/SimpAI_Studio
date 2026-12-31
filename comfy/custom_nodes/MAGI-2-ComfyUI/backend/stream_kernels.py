"""Triton kernels for the four residual streams around attention and experts: the same maths as ``HyperConnection``,
in two passes before a branch and one after it, instead of dozens of small PyTorch operations.

The projection keeps FP32 accuracy on tensor cores: its weight is the sum of two BF16 parts. That idea is from
Hearmeman24's HmAI nodes."""

from __future__ import annotations

import torch
from torch import Tensor

from .rocm_guard import skip_triton_bf16_gemm

try:
    import triton
    import triton.language as tl
except Exception:
    triton = None

POST = (512, 4)  # columns at a time, warps
ON = True  # False: the PyTorch version, to compare
N, LOGITS, PAD = 4, 24, 32  # streams; 4 pre + 4 post + 16 mixing; rounded up for the tensor cores

if triton is not None:
    @triton.jit
    def _logits_kernel(S, High, Low, Bias, Out, first, end, K: tl.constexpr, L: tl.constexpr, P: tl.constexpr,
                       BM: tl.constexpr, BK: tl.constexpr):
        """Out[row] = rms_norm(S[row]) @ W.T + bias. Dividing by the RMS after the product gives the same result."""
        row = (first + tl.program_id(0) * BM + tl.arange(0, BM)).to(tl.int64)
        ok, col, kk = row < end, tl.arange(0, P), tl.arange(0, BK)
        total, square = tl.zeros((BM, P), tl.float32), tl.zeros((BM,), tl.float32)
        for t in range(0, K // BK):
            at = t * BK + kk[None, :]
            x = tl.load(S + row[:, None] * K + at, mask=ok[:, None], other=0.0)
            total = tl.dot(x, tl.trans(tl.load(High + col[:, None] * K + at)), total)
            total = tl.dot(x, tl.trans(tl.load(Low + col[:, None] * K + at)), total)
            wide = x.to(tl.float32)
            square += tl.sum(wide * wide, axis=1)
        used = col < L
        out = total * tl.rsqrt(square / K + 1e-6)[:, None] + tl.load(Bias + col, mask=used, other=0.0)[None, :]
        tl.store(Out + row[:, None] * L + col[None, :], out, mask=ok[:, None] & used[None, :])

    @triton.jit
    def _pre_kernel(Logits, S, Post, Mix, Out, C: tl.constexpr, L: tl.constexpr, B: tl.constexpr, ROUNDS: tl.constexpr):
        """One token: its post gates, its doubly stochastic mixing matrix and the branch input."""
        row = tl.program_id(0).to(tl.int64)
        four, col = tl.arange(0, 4), tl.arange(0, B)
        cell = four[:, None] * 4 + four[None, :]
        at = Logits + row * L
        gate = tl.sigmoid(tl.load(at + four)).to(tl.bfloat16).to(tl.float32)
        tl.store(Post + row * 4 + four, (2.0 * tl.sigmoid(tl.load(at + 4 + four))).to(tl.bfloat16))
        m = tl.load(at + 8 + cell)
        m = tl.exp(m - tl.max(m, axis=1)[:, None])
        m = m / tl.sum(m, axis=1)[:, None] + 1e-12
        for _ in range(0, ROUNDS):
            m = m / (tl.sum(m, axis=0)[None, :] + 1e-12)
            m = m / (tl.sum(m, axis=1)[:, None] + 1e-12)
        tl.store(Mix + row * 16 + cell, m.to(tl.bfloat16))
        for b in range(0, C // B):
            x = tl.load(S + row * (4 * C) + four[:, None] * C + b * B + col[None, :]).to(tl.float32)
            tl.store(Out + row * C + b * B + col, tl.sum(x * gate[:, None], axis=0).to(tl.bfloat16))

    @triton.jit
    def _post_kernel(S, Branch, Post, Mix, Out, C: tl.constexpr, B: tl.constexpr):
        """Out[token, i] = sum_j mix[i, j] S[token, j] + post[i] branch[token]. Out may be S: a block is read first."""
        row = tl.program_id(0).to(tl.int64)
        col = tl.arange(0, B)
        source, mix, post = S + row * (4 * C), Mix + row * 16, Post + row * 4
        for b in range(0, C // B):
            at = b * B + col
            x0, x1 = tl.load(source + at).to(tl.float32), tl.load(source + C + at).to(tl.float32)
            x2, x3 = tl.load(source + 2 * C + at).to(tl.float32), tl.load(source + 3 * C + at).to(tl.float32)
            y = tl.load(Branch + row * C + at).to(tl.float32)
            for i in tl.static_range(4):
                out = y * tl.load(post + i).to(tl.float32)
                out += x0 * tl.load(mix + i * 4).to(tl.float32) + x1 * tl.load(mix + i * 4 + 1).to(tl.float32)
                out += x2 * tl.load(mix + i * 4 + 2).to(tl.float32) + x3 * tl.load(mix + i * 4 + 3).to(tl.float32)
                tl.store(Out + row * (4 * C) + i * C + at, out.to(tl.bfloat16))


def usable(s: Tensor, *others: Tensor) -> bool:
    return (ON and triton is not None and not skip_triton_bf16_gemm(s.device) and s.is_cuda and not torch.is_grad_enabled() and s.dtype == torch.bfloat16 and s.ndim == 3 and s.shape[1] == N
            and s.shape[2] % 256 == 0 and all(t.device == s.device and t.is_contiguous() for t in (s, *others)))


def _halves(weight: Tensor) -> tuple[Tensor, Tensor]:
    """FP32 [L, K] as two BF16 [PAD, K] whose sum keeps about 16 bits."""
    w = torch.nn.functional.pad(weight.float(), (0, 0, 0, PAD - LOGITS))
    high = w.bfloat16()
    return high.contiguous(), (w - high.float()).bfloat16().contiguous()


def pre(s: Tensor, weight: Tensor, bias: Tensor, sizes: list[int], rounds: int) -> tuple[Tensor, Tensor, Tensor]:
    """``HyperConnection.pre``: s [T, 4, C], weight [modalities, 24, 4 C] -> post [T, 4], mix [T, 4, 4], input [T, C]."""
    rows, _, c = s.shape
    logits = s.new_empty(rows, LOGITS, dtype=torch.float32)
    groups = list(sizes) if weight.shape[0] > 1 else [rows]
    first = 0
    for w, size in zip(weight, groups):
        if size > 0:
            high, low = _halves(w)
            _logits_kernel[((size + 63) // 64,)](s, high, low, bias.float(), logits, first, first + size, K=N * c,
                                                 L=LOGITS, P=PAD, BM=64, BK=64, num_warps=4, num_stages=3)
        first += size
    post, mix, out = s.new_empty(rows, N), s.new_empty(rows, N, N), s.new_empty(rows, c)
    _pre_kernel[(rows,)](logits, s, post, mix, out, C=c, L=LOGITS, B=256, ROUNDS=rounds, num_warps=4)
    return post, mix, out


def post(s: Tensor, branch: Tensor, h_post: Tensor, h_res: Tensor, reuse: bool = False) -> Tensor:
    """``HyperConnection.post``; with ``reuse`` the result is written over ``s``."""
    out = s if reuse else torch.empty_like(s)
    _post_kernel[(s.shape[0],)](s, branch, h_post, h_res, out, C=s.shape[2], B=POST[0], num_warps=POST[1])
    return out
