"""The routed experts in INT8: two multiplications per expert instead of BF16, for the 2-bit QTIP weights.

A token is rotated and rounded once, although eight experts read it. Rows and columns have their own FP32 scales, so
the sums inside a block are exact integers. The order of the work (decode to INT8, gather inside the first
multiplication, one scale per 256 rotated columns) follows Hearmeman24's HmAI nodes; the kernels are our own."""

from __future__ import annotations

import torch
from torch import Tensor

try:
    import triton
    import triton.language as tl
    from triton.language.extra.cuda import libdevice
except Exception:
    triton = None

ON = True  # False: BF16 as before, to compare
G = 256  # columns that are rotated together and share a scale

if triton is not None:
    @triton.jit
    def _decode_kernel(Packed, Rel, Chan, Lut, Out, Scale, K: tl.constexpr, GROUP: tl.constexpr):
        """One row of 2-bit trellis codes -> INT8 with one scale."""
        row, j = tl.program_id(0).to(tl.int64), tl.arange(0, K // 4)
        now = tl.load(Packed + row * (K // 4) + j).to(tl.int32)
        before = tl.load(Packed + row * (K // 4) + j - 1, mask=j > 0, other=0).to(tl.int32)
        low, high = now & 15, now >> 4
        a = (((before & 3) << 8) | (before & 240) | low) * 2
        b = ((((before >> 4) & 3) << 8) | (low << 4) | high) * 2
        rel = tl.load(Rel + row * (K // GROUP) + (j * 4) // GROUP).to(tl.float32)
        first = tl.interleave(tl.load(Lut + a).to(tl.float32) * rel, tl.load(Lut + b).to(tl.float32) * rel)
        second = tl.interleave(tl.load(Lut + a + 1).to(tl.float32) * rel, tl.load(Lut + b + 1).to(tl.float32) * rel)
        value = tl.interleave(first, second)
        step = tl.maximum(tl.max(tl.abs(value), axis=0), 1e-20) / 127.0
        tl.store(Out + row * K + tl.arange(0, K), libdevice.rint(value / step).to(tl.int8))
        tl.store(Scale + row, step * tl.load(Chan + row).to(tl.float32))

    @triton.jit
    def _round_kernel(X, H, Out, Scale, rows, stride, K: tl.constexpr, R: tl.constexpr):
        """Rotate 256 columns of R rows (as two products with a 16 x 16 matrix) and round them to INT8."""
        blocks: tl.constexpr = K // 256
        block = tl.program_id(0) % blocks
        row = ((tl.program_id(0) // blocks) * R + tl.arange(0, R)).to(tl.int64)
        ok, col, small = row < rows, tl.arange(0, 256), tl.arange(0, 16)
        h = tl.load(H + small[:, None] * 16 + small[None, :])
        x = tl.load(X + row[:, None] * stride + block * 256 + col[None, :], mask=ok[:, None], other=0.0).to(tl.float16)
        x = tl.dot(tl.reshape(x, (R * 16, 16)), h, out_dtype=tl.float16)
        x = tl.reshape(tl.permute(tl.reshape(x, (R, 16, 16)), (0, 2, 1)), (R * 16, 16))
        x = tl.dot(x, h, out_dtype=tl.float16)
        x = tl.reshape(tl.permute(tl.reshape(x, (R, 16, 16)), (0, 2, 1)), (R, 256)).to(tl.float32)
        step = tl.maximum(tl.max(tl.abs(x), axis=1), 1e-20) / 127.0
        tl.store(Out + row[:, None] * K + block * 256 + col[None, :], libdevice.rint(x / step[:, None]).to(tl.int8), mask=ok[:, None])
        tl.store(Scale + row * blocks + block, step, mask=ok)

    @triton.jit
    def _hidden_kernel(X, XScale, Token, W, WScale, Tiles, Out, F: tl.constexpr, K: tl.constexpr,
                       BM: tl.constexpr, BN: tl.constexpr, BK: tl.constexpr):
        """Out[row] = swiglu(X[Token[row]] @ W[expert].T); W has F gate rows, then F up rows."""
        parts = F // BN
        tile, col = tl.program_id(0) // parts, (tl.program_id(0) % parts) * BN + tl.arange(0, BN)
        end, expert = tl.load(Tiles + tile * 3 + 1), tl.load(Tiles + tile * 3 + 2).to(tl.int64)
        row, kk = tl.load(Tiles + tile * 3) + tl.arange(0, BM), tl.arange(0, BK)
        ok = row < end
        token = tl.load(Token + row, mask=ok, other=0).to(tl.int64)
        base = W + expert * (2 * F * K)
        gate, up = tl.zeros((BM, BN), tl.float32), tl.zeros((BM, BN), tl.float32)
        for g in tl.static_range(K // 256):
            gi, ui = tl.zeros((BM, BN), tl.int32), tl.zeros((BM, BN), tl.int32)
            for t in range(0, 256 // BK):
                at = g * 256 + t * BK + kk[None, :]
                a = tl.load(X + token[:, None] * K + at, mask=ok[:, None], other=0)
                gi = tl.dot(a, tl.trans(tl.load(base + col[:, None] * K + at)), gi, out_dtype=tl.int32)
                ui = tl.dot(a, tl.trans(tl.load(base + (col[:, None] + F) * K + at)), ui, out_dtype=tl.int32)
            step = tl.load(XScale + token * (K // 256) + g, mask=ok, other=0.0)[:, None]
            gate += gi.to(tl.float32) * step
            up += ui.to(tl.float32) * step
        gate = tl.minimum(gate * tl.load(WScale + expert * (2 * F) + col)[None, :], 7.0)
        up = tl.clamp(up * tl.load(WScale + expert * (2 * F) + F + col)[None, :], -7.0, 7.0)
        out = gate * tl.sigmoid(1.702 * gate) * (up + 1.0)
        tl.store(Out + row[:, None] * F + col[None, :], out.to(tl.bfloat16), mask=ok[:, None])

    @triton.jit
    def _output_kernel(X, XScale, W, WScale, Tiles, Out, D: tl.constexpr, K: tl.constexpr,
                       BM: tl.constexpr, BN: tl.constexpr, BK: tl.constexpr):
        """Out[row] = X[row] @ W[expert].T"""
        parts = D // BN
        tile, col = tl.program_id(0) // parts, (tl.program_id(0) % parts) * BN + tl.arange(0, BN)
        end, expert = tl.load(Tiles + tile * 3 + 1), tl.load(Tiles + tile * 3 + 2).to(tl.int64)
        row, kk = tl.load(Tiles + tile * 3) + tl.arange(0, BM), tl.arange(0, BK)
        ok = row < end
        base, out = W + expert * (D * K), tl.zeros((BM, BN), tl.float32)
        for t in range(0, K // BK):
            at = t * BK + kk[None, :]
            a = tl.load(X + row[:, None] * K + at, mask=ok[:, None], other=0)
            part = tl.dot(a, tl.trans(tl.load(base + col[:, None] * K + at)), out_dtype=tl.int32)
            out += part.to(tl.float32) * tl.load(XScale + row * (K // 256) + (t * BK) // 256, mask=ok, other=0.0)[:, None]
        out = out * tl.load(WScale + expert * D + col)[None, :]
        tl.store(Out + row[:, None] * D + col[None, :], out.to(tl.bfloat16), mask=ok[:, None])


    @triton.jit
    def _rotate_quant_weights_kernel(W, H, Out, Scale, rows, K: tl.constexpr, R: tl.constexpr):
        """Rotate every 256-col block of BF16 W[rows, K] by H16 (x) H16 and quantize per-row to INT8."""
        blocks: tl.constexpr = K // 256
        row = (tl.program_id(0) * R + tl.arange(0, R)).to(tl.int64)
        ok, col, small = row < rows, tl.arange(0, 256), tl.arange(0, 16)
        h = tl.load(H + small[:, None] * 16 + small[None, :])
        if blocks == 2:
            x0 = tl.load(W + row[:, None] * K + col[None, :], mask=ok[:, None], other=0.0).to(tl.float16)
            x0 = tl.dot(tl.reshape(x0, (R * 16, 16)), h, out_dtype=tl.float16)
            x0 = tl.reshape(tl.permute(tl.reshape(x0, (R, 16, 16)), (0, 2, 1)), (R * 16, 16))
            x0 = tl.dot(x0, h, out_dtype=tl.float16)
            x0 = tl.reshape(tl.permute(tl.reshape(x0, (R, 16, 16)), (0, 2, 1)), (R, 256)).to(tl.float32)

            x1 = tl.load(W + row[:, None] * K + 256 + col[None, :], mask=ok[:, None], other=0.0).to(tl.float16)
            x1 = tl.dot(tl.reshape(x1, (R * 16, 16)), h, out_dtype=tl.float16)
            x1 = tl.reshape(tl.permute(tl.reshape(x1, (R, 16, 16)), (0, 2, 1)), (R * 16, 16))
            x1 = tl.dot(x1, h, out_dtype=tl.float16)
            x1 = tl.reshape(tl.permute(tl.reshape(x1, (R, 16, 16)), (0, 2, 1)), (R, 256)).to(tl.float32)

            amax = tl.maximum(tl.max(tl.abs(x0), axis=1), tl.max(tl.abs(x1), axis=1))
            step = tl.maximum(amax, 1e-20) / 127.0
            inv = 1.0 / step
            tl.store(Out + row[:, None] * K + col[None, :], libdevice.rint(x0 * inv[:, None]).to(tl.int8), mask=ok[:, None])
            tl.store(Out + row[:, None] * K + 256 + col[None, :], libdevice.rint(x1 * inv[:, None]).to(tl.int8), mask=ok[:, None])
            tl.store(Scale + row, step, mask=ok)
        else:
            amax = tl.zeros((R,), dtype=tl.float32)
            for b in tl.static_range(blocks):
                xb = tl.load(W + row[:, None] * K + b * 256 + col[None, :], mask=ok[:, None], other=0.0).to(tl.float16)
                xb = tl.dot(tl.reshape(xb, (R * 16, 16)), h, out_dtype=tl.float16)
                xb = tl.reshape(tl.permute(tl.reshape(xb, (R, 16, 16)), (0, 2, 1)), (R * 16, 16))
                xb = tl.dot(xb, h, out_dtype=tl.float16)
                xb = tl.reshape(tl.permute(tl.reshape(xb, (R, 16, 16)), (0, 2, 1)), (R, 256)).to(tl.float32)
                amax = tl.maximum(amax, tl.max(tl.abs(xb), axis=1))
            step = tl.maximum(amax, 1e-20) / 127.0
            inv = 1.0 / step
            for b in tl.static_range(blocks):
                xb = tl.load(W + row[:, None] * K + b * 256 + col[None, :], mask=ok[:, None], other=0.0).to(tl.float16)
                xb = tl.dot(tl.reshape(xb, (R * 16, 16)), h, out_dtype=tl.float16)
                xb = tl.reshape(tl.permute(tl.reshape(xb, (R, 16, 16)), (0, 2, 1)), (R * 16, 16))
                xb = tl.dot(xb, h, out_dtype=tl.float16)
                xb = tl.reshape(tl.permute(tl.reshape(xb, (R, 16, 16)), (0, 2, 1)), (R, 256)).to(tl.float32)
                tl.store(
                    Out + row[:, None] * K + b * 256 + col[None, :],
                    libdevice.rint(xb * inv[:, None]).to(tl.int8),
                    mask=ok[:, None],
                )
            tl.store(Scale + row, step, mask=ok)


def usable(device: torch.device) -> bool:
    # These kernels call NVIDIA libdevice. AMD also reports a GCN version here, not an SM
    # (RDNA2 is (10, 3)), so the SM 8.9 test would enable them on every recent ROCm card.
    if getattr(torch.version, "hip", None):
        return False
    return triton is not None and device.type == "cuda" and torch.cuda.get_device_capability(device) >= (8, 9)


def decode(packed: Tensor, rel: Tensor, chan: Tensor, lut: Tensor, group: int = 64) -> tuple[Tensor, Tensor]:
    """[E, N, K / 4] codes -> INT8 [E, N, K] and scales [E, N]."""
    e, n, k = *packed.shape[:2], packed.shape[2] * 4
    out, scale = packed.new_empty((e, n, k), dtype=torch.int8), packed.new_empty((e, n), dtype=torch.float32)
    _decode_kernel[(e * n,)](packed.view(torch.uint8), rel, chan, lut, out, scale, K=k, GROUP=group, num_warps=4)
    return out, scale


def rotate_quant_weights(w: Tensor, h16: Tensor) -> tuple[Tensor, Tensor]:
    """BF16 [E, N, K] -> H256-rotated INT8 [E, N, K] and per-row FP32 scales [E, N]."""
    e, n, k = w.shape
    flat = w.contiguous().view(e * n, k)
    out = flat.new_empty((e * n, k), dtype=torch.int8)
    scale = flat.new_empty((e * n,), dtype=torch.float32)
    _rotate_quant_weights_kernel[((e * n) + 15) // 16,](flat, h16, out, scale, e * n, K=k, R=16, num_warps=4)
    return out.view(e, n, k), scale.view(e, n)


def round_rows(x: Tensor, h16: Tensor) -> tuple[Tensor, Tensor]:
    """BF16 [rows, K] (rows may be apart) -> rotated INT8 and one scale per 256 columns."""
    rows, k = x.shape
    out, scale = x.new_empty((rows, k), dtype=torch.int8), x.new_empty((rows, k // G), dtype=torch.float32)
    _round_kernel[((rows + 15) // 16 * (k // G),)](x, h16, out, scale, rows, x.stride(0), K=k, R=16, num_warps=4)
    return out, scale


def hidden(x: Tensor, step: Tensor, token: Tensor, w: Tensor, w_step: Tensor, table: Tensor, bm: int) -> Tensor:
    f = w.shape[1] // 2
    out = x.new_empty((token.shape[0], f), dtype=torch.bfloat16)
    _hidden_kernel[(table.shape[0] * (f // 64),)](x, step, token, w, w_step, table, out, F=f, K=x.shape[1], BM=bm, BN=64, BK=64,
                                                 num_warps=4, num_stages=3)
    return out


def output(x: Tensor, step: Tensor, w: Tensor, w_step: Tensor, table: Tensor, bm: int) -> Tensor:
    d = w.shape[1]
    out = x.new_empty((x.shape[0], d), dtype=torch.bfloat16)
    _output_kernel[(table.shape[0] * (d // 128),)](x, step, w, w_step, table, out, D=d, K=x.shape[1], BM=bm, BN=128, BK=64,
                                                  num_warps=4, num_stages=3)
    return out
