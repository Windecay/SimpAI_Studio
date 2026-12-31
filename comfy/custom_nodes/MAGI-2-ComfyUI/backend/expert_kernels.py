"""Triton kernels for the experts: input matrix with SwiGLU in one step, and the weighted sum of every token's experts.

The rows are sorted by expert. A tile is up to ``BM`` rows of one expert: (first row, end row, expert)."""

from __future__ import annotations

import numpy as np
import torch
from torch import Tensor

from .rocm_guard import note_rocblas_gemm, skip_triton_bf16_gemm

try:
    import triton
    import triton.language as tl
except Exception:
    triton = None


if triton is not None:
    @triton.jit
    def _swiglu(gate, up):
        gate = tl.minimum(gate, 7.0)
        return (gate * tl.sigmoid(1.702 * gate) * (tl.clamp(up, -7.0, 7.0) + 1.0)).to(tl.bfloat16)

    @triton.jit
    def _gate_up_kernel(X, W, Y, Tiles, F: tl.constexpr, K: tl.constexpr, BM: tl.constexpr, BN: tl.constexpr, BK: tl.constexpr):
        """Y[row] = swiglu(X[row] @ W[expert].T); W has F gate rows, then F up rows."""
        pid = tl.program_id(0)
        blocks = F // BN
        tile, col = pid // blocks, (pid % blocks) * BN + tl.arange(0, BN)
        end, expert = tl.load(Tiles + tile * 3 + 1), tl.load(Tiles + tile * 3 + 2).to(tl.int64)
        row, kk = tl.load(Tiles + tile * 3) + tl.arange(0, BM), tl.arange(0, BK)
        ok = row < end
        w = W + expert * (2 * F * K)
        gate, up = tl.zeros((BM, BN), tl.float32), tl.zeros((BM, BN), tl.float32)
        for t in range(0, K // BK):
            at = kk[None, :] + t * BK
            a = tl.load(X + row[:, None] * K + at, mask=ok[:, None], other=0.0)
            gate = tl.dot(a, tl.trans(tl.load(w + col[:, None] * K + at)), gate)
            up = tl.dot(a, tl.trans(tl.load(w + (col[:, None] + F) * K + at)), up)
        tl.store(Y + row[:, None] * F + col[None, :], _swiglu(gate, up), mask=ok[:, None])

    @triton.jit
    def _sum_kernel(Y, Place, Weight, Out, stride, D: tl.constexpr, TOP: tl.constexpr, BD: tl.constexpr):
        """Out[token] = sum of its TOP rows of Y, weighted."""
        token = tl.program_id(0).to(tl.int64)
        col = tl.program_id(1) * BD + tl.arange(0, BD)
        total = tl.zeros((BD,), tl.float32)
        for j in range(TOP):
            row = tl.load(Place + token * TOP + j)
            total += tl.load(Y + row * D + col).to(tl.float32) * tl.load(Weight + token * TOP + j)
        tl.store(Out + token * stride + col, total.to(tl.bfloat16))


def tiles(counts: list[int], rows: int, device: torch.device) -> Tensor | list[tuple[int, int, int]]:
    """The tiles for ``counts[e]`` rows of each expert."""
    if skip_triton_bf16_gemm(device):
        # One CPU span per expert. A fine tile table would turn the rocBLAS path into one
        # tiny GEMM per 32 or 64 rows.
        spans: list[tuple[int, int, int]] = []
        offset = 0
        for expert, n in enumerate(counts):
            n = int(n)
            if n > 0:
                spans.append((offset, offset + n, expert))
                offset += n
        return spans
    n = np.asarray(counts, dtype=np.int64)
    first = np.concatenate(([0], np.cumsum(n)[:-1]))
    each = -(-n // rows)
    expert = np.repeat(np.arange(len(n)), each)
    index = np.arange(len(expert)) - np.repeat(np.cumsum(each) - each, each)
    start = first[expert] + index * rows
    table = np.stack([start, np.minimum(start + rows, (first + n)[expert]), expert], axis=1).astype(np.int32)
    out = torch.from_numpy(table)
    return (out.pin_memory() if device.type == "cuda" else out).to(device, non_blocking=True)


def tiles_on_card(counts: Tensor, first_row: int, end_row: int, rows: int, total: int) -> Tensor:
    """``tiles`` of the rows [first_row, end_row) from counts that are on the card, without a copy to it. ``total`` is
    the number of tiles."""
    ends = counts.cumsum(0)
    starts, ends = (ends - counts).clamp(first_row, end_row) - first_row, ends.clamp(first_row, end_row) - first_row
    each = (ends - starts + rows - 1) // rows
    expert = torch.repeat_interleave(torch.arange(len(counts), device=counts.device), each, output_size=total)
    start = starts[expert] + (torch.arange(total, device=counts.device) - (each.cumsum(0) - each)[expert]) * rows
    return torch.stack([start, torch.minimum(start + rows, ends[expert]), expert], dim=1).int()


def gate_up(x: Tensor, w: Tensor, counts: list[int]) -> Tensor:
    """``swiglu(x @ w[expert].T)`` for BF16 rows sorted by expert; ``w`` is [experts, 2 F, K]."""
    rows, k = x.shape
    f = w.shape[1] // 2
    if skip_triton_bf16_gemm(x.device):
        # Same clamps as ``_swiglu``. rocBLAS in FP32: gfx10 has no safe BF16 Triton GEMM.
        note_rocblas_gemm()
        out, xf = x.new_empty(rows, f), x.float()
        offset = 0
        for expert, n in enumerate(counts):
            if n <= 0:
                continue
            gate, up = torch.mm(xf[offset : offset + n], w[expert].float().t()).split(f, dim=1)
            gate = gate.clamp(max=7.0)
            out[offset : offset + n] = gate * torch.sigmoid(1.702 * gate) * (up.clamp(-7.0, 7.0) + 1.0)
            offset += n
        return out
    bm = 32 if rows <= len(counts) * 32 else 64
    table, out = tiles(counts, bm, x.device), x.new_empty(rows, f)
    _gate_up_kernel[(table.shape[0] * (f // 64),)](x, w, out, table, F=f, K=k, BM=bm, BN=64, BK=64, num_warps=4, num_stages=3)
    return out


def weighted_sum(y: Tensor, order: Tensor, probs: Tensor, out: Tensor) -> None:
    """``out[token]`` [tokens, D] (rows may be apart) = the sum of the token's experts. ``order`` sorted the flat
    [tokens, top_k] list of experts, ``y`` [tokens * top_k, D] has their results in that order."""
    tokens, top = probs.shape
    place = torch.empty_like(order)
    place[order] = torch.arange(order.shape[0], device=order.device)
    d = y.shape[1]
    bd = 256 if d % 256 == 0 else 64
    _sum_kernel[(tokens, d // bd)](y, place, probs.contiguous().float(), out, out.stride(0), D=d, TOP=top, BD=bd, num_warps=4)
