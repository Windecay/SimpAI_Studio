"""Experimental two-stage E8 → INT8 path for EntroPack 0.1.10 on CUDA.

The rANS tiles can end in the middle of a row. Preserve each lattice point
as a signed byte in half units, then reconstruct the original BF16 rounding
in registers before the two Hadamard products and whole-row quantization.
"""

import hashlib
from functools import lru_cache

import torch
import triton
import triton.language as tl
from triton.language.extra.cuda import libdevice

# Instantiate the installed decoder's store template without changing its files.
# These internal interfaces are version specific. Unknown sources use regular INT8.
_SOURCE = "29fbac7df6e4be34958b916802d6d9368fd70cb443e7854c377b08237c6e0cbb"
_HEADER = "609c3113c0ff29022781f4bb65c9d2902384da049700f42454d356d740b03cd2"
_STORE = r"""
struct HalfUnits {
    using pointer = signed char*;
    __device__ static void put8_pair(pointer out, int64_t vector, const int* value,
                                    float half_offset, float, int) {
        uint2 packed;
        signed char* v = reinterpret_cast<signed char*>(&packed);
        int c = half_offset != 0.0f;
        #pragma unroll
        for (int j=0; j<8; ++j) v[j] = 2*value[j]+c;
        reinterpret_cast<uint2*>(out)[vector] = packed;
    }
};
extern "C" __global__ void magi_half_units(
    const uint16_t* payload, const uint32_t* offsets, const uint32_t* states,
    const uint8_t* sym, const uint32_t* fb, uint32_t freq0, const int* meta,
    const float* scales, signed char* out, int cols, int64_t count,
    int tile_size, int tiles, int entries, int* error) {
    e8_decode_shlut_body<HalfUnits>(payload, offsets, states, sym, fb, freq0, meta,
                                   scales, out, 0, cols, count, tile_size, tiles, entries, error);
}
"""


@lru_cache(None)
def prepare(device):
    import cupy
    from entropack.schemes.lattice_rans import cuda as cu

    src = cu._CUDA_PATH.read_text(encoding="utf-8")
    hdr = (cu._TILE_INCLUDE_PATH / "device.cuh").read_text(encoding="utf-8")
    if (
        hashlib.sha256(src.encode()).hexdigest() != _SOURCE
        or hashlib.sha256(hdr.encode()).hexdigest() != _HEADER
    ):
        raise ValueError("unrecognized EntroPack CUDA sources")
    with cupy.cuda.Device(device):
        module = cupy.RawModule(
            code=src + "\n" + _STORE,
            options=(
                "--std=c++17",
                f"-I{cu._TILE_INCLUDE_PATH}",
                "-DTILE_ANS_PROB_BITS=11",
            ),
        )
        return module.get_function("magi_half_units")


def fits(meta):
    """Prove the full alphabet fits, including both possible E8 parity bits."""
    if len(meta) != 17:
        return False
    for i, (_, lo, _, count) in enumerate(meta[1:]):
        if not count:
            continue
        hi = lo + count - 1
        if i >= 14:
            lo, hi = 2 * lo, 2 * hi + 1
        if 2 * lo + i % 2 < -128 or 2 * hi + i % 2 > 127:
            return False
    return True


@triton.jit
def _convert(W, S, H, Out, Scale, K: tl.constexpr, R: tl.constexpr):
    rows = tl.program_id(0) * R + tl.arange(0, R)
    small = tl.arange(0, 16)
    h = tl.load(H + small[:, None] * 16 + small[None, :])
    ix = rows[:, None] * K + tl.arange(0, K)[None, :]
    x = (
        (tl.load(W + ix).to(tl.float32) * 0.5 * tl.load(S + rows)[:, None])
        .to(tl.bfloat16)
        .to(tl.float16)
    )
    x = tl.dot(tl.reshape(x, (R * K // 16, 16)), h, out_dtype=tl.float16)
    x = tl.reshape(
        tl.permute(tl.reshape(x, (R * K // 256, 16, 16)), (0, 2, 1)), (R * K // 16, 16)
    )
    x = tl.dot(x, h, out_dtype=tl.float16)
    x = tl.reshape(
        tl.permute(tl.reshape(x, (R * K // 256, 16, 16)), (0, 2, 1)), (R, K)
    ).to(tl.float32)
    step = tl.maximum(tl.max(tl.abs(x), axis=1), 1e-20) / 127.0
    inv = 1.0 / step
    tl.store(Out + ix, libdevice.rint(x * inv[:, None]).to(tl.int8))
    tl.store(Scale + rows, step)


def decode(ct, shape, h, kernel):
    """Only for slabs that passed the reader’s CPU layout and range checks."""
    from entropack.schemes.lattice_rans import cuda as cu

    e, m, k = shape
    if (
        k not in (512, 2048)
        or e * m % 2
        or ct.dtype != torch.bfloat16
        or tuple(ct.shape) != (e * m, k)
    ):
        return None
    b = ct.buffers
    layout = b.get("layout")
    cached = getattr(layout, "_lattice_rans_decode_plan", None)
    if cached is None or cached[1].representation != "shared":
        return None
    plan = cached[1]
    out = torch.empty(shape, device=ct.device, dtype=torch.int8)
    scale = torch.empty((e, m), device=ct.device, dtype=torch.float32)
    # This view selects the native decoder ABI. Our store writes 8 bytes per vector.
    _, shared, args = cu._decode_launch(
        plan, cu.LatticeBuffers(**b), out.view(torch.bfloat16), e * m, k, True
    )
    with (
        cu.cupy.cuda.Device(ct.device.index),
        cu._external_stream(torch.cuda.current_stream(ct.device)),
    ):
        cu._ensure_dynamic_shared(kernel, shared)
        kernel(((plan.vector_tiles + 15) // 16,), (512,), args, shared_mem=shared)
    r = 2 if k == 512 else 1
    _convert[(e * m // r,)](out, b["scales"], h, out, scale, k, r, num_warps=1)
    return out, scale
