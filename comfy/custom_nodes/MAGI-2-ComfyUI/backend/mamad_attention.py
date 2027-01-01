"""Native Mamad INT8 FlashAttention for MAGI-2 GQA with exact per-head learned sinks.

Uses the precompiled INT8 Tensor Core attention kernels (`attn.cubin`, `attn.sm86.cubin`,
`attn.sm80.cubin`) from `mamad8c/ComfyUI-MAGI2-Mamad` (credit: Mamad / mamad8c) loaded
directly through the NVIDIA driver (`libcuda.so.1` / `nvcuda.dll`) — zero external
packages, zero compiler required, works on RTX 30/40/50 and A100 on Linux & Windows.

Includes both a fast Triton packer (Linux / Triton-enabled Windows) and a pure-PyTorch
GPU packer fallback (so Windows without Triton still runs the full CUDA INT8 kernel).
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import torch
from torch import Tensor

try:
    import triton
    import triton.language as tl
    from triton.language.extra.cuda import libdevice
except Exception:
    triton = None

_CUBIN_DIR = Path(__file__).resolve().parent / "mamad_attn"
_DRV = None
_MODULES: dict[str, "_CudaModule"] = {}
_H128_CACHE: dict[torch.device, Tensor] = {}
_PACK_K_IDX_CACHE: dict[torch.device, Tensor] = {}
_PACK_V_IDX_CACHE: dict[torch.device, Tensor] = {}


def _cdiv(a: int, b: int) -> int:
    return -(-a // b)


def _driver():
    global _DRV
    if _DRV is None:
        _DRV = ctypes.WinDLL("nvcuda.dll") if sys.platform == "win32" else ctypes.CDLL("libcuda.so.1")
    return _DRV


def _ck(r: int, what: str) -> None:
    if r == 0:
        return
    if r == 2:
        raise torch.cuda.OutOfMemoryError(f"CUDA out of memory in {what}")
    raise RuntimeError(
        f"NVIDIA driver stopped {what} (code {r}). Update to driver 580+ and restart ComfyUI."
    )


class _CudaModule:
    """Minimal ctypes launcher for precompiled .cubin kernels on torch's current stream."""

    def __init__(self, image: bytes) -> None:
        torch.cuda.init()
        torch.cuda.current_stream().synchronize()
        self.m = ctypes.c_void_p()
        log = ctypes.create_string_buffer(8192)
        opts = (ctypes.c_int * 2)(5, 6)
        vals = (ctypes.c_void_p * 2)(ctypes.cast(log, ctypes.c_void_p), 8192)
        r = _driver().cuModuleLoadDataEx(ctypes.byref(self.m), image, 2, opts, vals)
        if r:
            if r == 2:
                raise torch.cuda.OutOfMemoryError("CUDA out of memory while loading Mamad INT8 attention cubin")
            raise RuntimeError(
                f"Failed to load Mamad INT8 attention cubin (code {r}, needs NVIDIA driver 580+): "
                f"{log.value.decode('utf-8', errors='replace')}"
            )
        self._fns: dict[str, ctypes.c_void_p] = {}
        self._smem: dict[str, int] = {}

    def _fn(self, name: str) -> ctypes.c_void_p:
        fn = self._fns.get(name)
        if fn is None:
            fn = ctypes.c_void_p()
            _ck(_driver().cuModuleGetFunction(ctypes.byref(fn), self.m, name.encode()), name)
            self._fns[name] = fn
        return fn

    def __call__(self, name: str, grid: int | tuple[int, ...], threads: int, smem: int, *args) -> None:
        fn = self._fn(name)
        if self._smem.get(name) != smem:
            _ck(_driver().cuFuncSetAttribute(fn, 8, smem), name)
            self._smem[name] = smem
        vals = [
            ctypes.c_void_p(a.data_ptr())
            if torch.is_tensor(a)
            else ctypes.c_void_p()
            if a is None
            else ctypes.c_float(a)
            if isinstance(a, float)
            else ctypes.c_int(a)
            for a in args
        ]
        ptrs = (ctypes.c_void_p * len(vals))(*[ctypes.addressof(v) for v in vals])
        g = (*grid, 1, 1)[:3] if isinstance(grid, tuple) else (grid, 1, 1)
        _ck(
            _driver().cuLaunchKernel(
                fn,
                g[0],
                g[1],
                g[2],
                threads,
                1,
                1,
                smem,
                ctypes.c_void_p(torch.cuda.current_stream().cuda_stream),
                ptrs,
                None,
            ),
            name,
        )


def _cubin_name(device: torch.device) -> str | None:
    chip = tuple(torch.cuda.get_device_capability(device))
    if chip[0] >= 12:
        return "attn.cubin"
    if chip == (8, 0):
        return "attn.sm80.cubin"
    if chip in ((8, 6), (8, 9)):
        return "attn.sm86.cubin"
    return None


def usable(device: torch.device) -> bool:
    if getattr(torch.version, "hip", None):
        return False
    if device.type != "cuda":
        return False
    name = _cubin_name(device)
    return name is not None and (_CUBIN_DIR / name).is_file()


def _load_module(device: torch.device) -> tuple[_CudaModule, str, int, int]:
    name = _cubin_name(device)
    if name is None:
        raise RuntimeError(
            f"Mamad INT8 attention supports RTX 30/40/50 and A100 (got chip {torch.cuda.get_device_capability(device)})."
        )
    mod = _MODULES.get(name)
    if mod is None:
        path = _CUBIN_DIR / name
        if not path.is_file():
            raise FileNotFoundError(f"Missing Mamad INT8 attention cubin: {path}")
        mod = _CudaModule(path.read_bytes())
        _MODULES[name] = mod
    if name == "attn.cubin":
        return mod, "attend", 256, 100160
    return mod, "attend2", 512, 99840


if triton is not None:

    @triton.jit
    def _reverse_four(y):
        # Studio's Triton only supports flip on the last dimension.
        return tl.permute(tl.flip(tl.permute(y, (0, 2, 1)), 2), (0, 2, 1))

    @triton.jit
    def _h128(x, R: tl.constexpr):
        """Orthogonal +-1 / sqrt(128) Hadamard-like rotation matching Mamad's attn.cu."""
        y = tl.reshape(x, (R, 4, 32))
        y = tl.sum(y, axis=1, keep_dims=True) - 2.0 * _reverse_four(y)
        y = tl.reshape(y, (R * 4, 4, 8))
        y = tl.sum(y, axis=1, keep_dims=True) - 2.0 * _reverse_four(y)
        y = tl.reshape(y, (R * 16, 4, 2))
        y = tl.sum(y, axis=1, keep_dims=True) - 2.0 * _reverse_four(y)
        y = tl.reshape(y, (R * 64, 2))
        j = tl.arange(0, 2)
        y = (
            tl.sum(y, axis=1, keep_dims=True) * tl.where(j == 0, 1.0, 0.0)[None, :]
            + tl.where(j == 1, 1.0, 0.0)[None, :]
            * (2.0 * tl.sum(tl.where(j[None, :] == 0, y, 0.0), axis=1, keep_dims=True) - tl.sum(y, axis=1, keep_dims=True))
        )
        return tl.reshape(y, (R, 128)) * 0.08838834764831845

    @triton.jit
    def _quant_q_kernel(X, Q, S, T, stride_xs, stride_xh):
        """Rotate Q [T, H, 128] -> Q_i8 [H, n*128, 128] + per-row scale S [H, n*128]."""
        t, h = tl.program_id(0).to(tl.int64), tl.program_id(1).to(tl.int64)
        i, d = tl.arange(0, 128), tl.arange(0, 128)
        m = (t * 128 + i < T)[:, None]
        x = tl.load(
            X + (t * 128 + i[:, None]) * stride_xs + h * stride_xh + d[None, :],
            mask=m,
            other=0.0,
        ).to(tl.float32)
        x = _h128(x, 128)
        n = tl.cdiv(T, 128)
        s = tl.maximum(tl.max(tl.abs(x), axis=1), 1e-30) / 127.0
        tl.store(S + h * n * 128 + t * 128 + i, s)
        x = x * (1.0 / s)[:, None]
        tl.store(Q + (h * n * 128 + t * 128 + i[:, None]) * 128 + d[None, :], libdevice.rint(x).to(tl.int8))

    @triton.jit
    def _pack_kv_kernel(X, Q, S, SV, T, n, stride_xs, stride_xh, VALUES: tl.constexpr):
        """Pack K [T, G, 128] (rotated, tile scale) or V [T, G, 128] (channel scale) into attn.cu tile layout."""
        t, h = tl.program_id(0).to(tl.int64), tl.program_id(1).to(tl.int64)
        i, d = tl.arange(0, 128), tl.arange(0, 128)
        m = (t * 128 + i < T)[:, None]
        x = tl.load(
            X + (t * 128 + i[:, None]) * stride_xs + h * stride_xh + d[None, :],
            mask=m,
            other=0.0,
        ).to(tl.float32)
        base = Q + (h * n + t) * 16384
        if VALUES:
            x = x * (1.0 / tl.load(SV + h * 128 + d))[None, :]
            j = i >> 3
            s = (j >> 2) * 32 + ((j >> 1) & 1) * 16 + ((i >> 1) & 3) * 4 + (j & 1) * 2 + (i & 1)
            at = d[None, :] * 128 + ((s[:, None] >> 4) ^ (d[None, :] & 7)) * 16 + (s[:, None] & 15)
        else:
            x = _h128(x, 128)
            f = tl.maximum(tl.max(tl.max(tl.abs(x), axis=1), axis=0), 1e-30) / 127.0
            tl.store(S + h * n + t, f)
            x = x * (1.0 / f)
            at = i[:, None] * 128 + ((d[None, :] >> 4) ^ (i[:, None] & 7)) * 16 + (d[None, :] & 15)
        tl.store(base + at, libdevice.rint(x).to(tl.int8))


def _h128_matrix(device: torch.device) -> Tensor:
    m = _H128_CACHE.get(device)
    if m is None:
        h4 = torch.tensor(
            [[1, 1, 1, -1], [1, 1, -1, 1], [1, -1, 1, 1], [-1, 1, 1, 1]],
            dtype=torch.float32,
            device=device,
        )
        h2 = torch.tensor([[1, 1], [1, -1]], dtype=torch.float32, device=device)
        m = torch.kron(torch.kron(torch.kron(h4, h4), h4), h2) * (128.0 ** -0.5)
        _H128_CACHE[device] = m.contiguous()
    return _H128_CACHE[device]


def _pack_indices(device: torch.device, values: bool) -> Tensor:
    cache = _PACK_V_IDX_CACHE if values else _PACK_K_IDX_CACHE
    idx = cache.get(device)
    if idx is None:
        i = torch.arange(128, device=device, dtype=torch.int64)[:, None]
        d = torch.arange(128, device=device, dtype=torch.int64)[None, :]
        if values:
            j = i >> 3
            s = (j >> 2) * 32 + ((j >> 1) & 1) * 16 + ((i >> 1) & 3) * 4 + (j & 1) * 2 + (i & 1)
            at = d * 128 + ((s >> 4) ^ (d & 7)) * 16 + (s & 15)
        else:
            at = i * 128 + ((d >> 4) ^ (i & 7)) * 16 + (d & 15)
        idx = at.reshape(-1).contiguous()
        cache[device] = idx
    return idx


def _pack_qkv_pytorch(q: Tensor, k: Tensor, v: Tensor, valid: int) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor, Tensor]:
    """Pure-PyTorch GPU fallback for Q/K/V quantization & tile packing (Windows without Triton)."""
    dev = q.device
    _, H, _ = q.shape
    _, G, _ = k.shape
    n = _cdiv(valid, 128)
    pad = n * 128 - valid
    h128 = _h128_matrix(dev)

    # Q: [H, n*128, 128]
    qf = q[:valid].transpose(0, 1).float()
    if pad:
        qf = torch.nn.functional.pad(qf, (0, 0, 0, pad))
    qf = qf @ h128.t()
    sq = qf.abs().amax(dim=-1).clamp(min=1e-30) / 127.0
    q_i8 = (qf / sq.unsqueeze(-1)).round().clamp(-127, 127).to(torch.int8).contiguous()

    # K: [G, n, 128, 128] swizzled
    kf = k[:valid].transpose(0, 1).float()
    if pad:
        kf = torch.nn.functional.pad(kf, (0, 0, 0, pad))
    kf = (kf @ h128.t()).view(G, n, 128, 128)
    sk = kf.abs().amax(dim=(-2, -1)).clamp(min=1e-30) / 127.0
    k_flat = (kf / sk[:, :, None, None]).round().clamp(-127, 127).to(torch.int8).view(G * n, 16384)
    k_i8 = torch.empty_like(k_flat)
    k_i8.scatter_(1, _pack_indices(dev, False).unsqueeze(0).expand(G * n, -1), k_flat)
    k_i8 = k_i8.view(G, n, 128, 128)

    # V: [G, n, 128, 128] swizzled + per-channel sv [G, 128]
    vf = v[:valid].transpose(0, 1).float()
    sv = vf.abs().amax(dim=1).clamp(min=1e-30) / 127.0
    if pad:
        vf = torch.nn.functional.pad(vf, (0, 0, 0, pad))
    v_flat = (vf / sv[:, None, :]).round().clamp(-127, 127).to(torch.int8).view(G * n, 16384)
    v_i8 = torch.empty_like(v_flat)
    v_i8.scatter_(1, _pack_indices(dev, True).unsqueeze(0).expand(G * n, -1), v_flat)
    v_i8 = v_i8.view(G, n, 128, 128)

    return q_i8, sq.contiguous(), k_i8, sk.contiguous(), v_i8, sv.contiguous()


def _pack_qkv_triton(q: Tensor, k: Tensor, v: Tensor, valid: int) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor, Tensor]:
    dev = q.device
    _, H, _ = q.shape
    _, G, _ = k.shape
    n = _cdiv(valid, 128)

    q_i8 = torch.empty((H, n * 128, 128), dtype=torch.int8, device=dev)
    sq = torch.empty((H, n * 128), dtype=torch.float32, device=dev)
    _quant_q_kernel[(n, H)](q, q_i8, sq, valid, q.stride(0), q.stride(1), num_warps=8)

    k_i8 = torch.empty((G, n, 128, 128), dtype=torch.int8, device=dev)
    sk = torch.empty((G, n), dtype=torch.float32, device=dev)
    _pack_kv_kernel[(n, G)](k, k_i8, sk, sk, valid, n, k.stride(0), k.stride(1), VALUES=False, num_warps=8)

    sv = v[:valid].abs().amax(dim=0).float().clamp_(min=1e-30).div_(127.0).contiguous()  # [G, 128]
    v_i8 = torch.empty((G, n, 128, 128), dtype=torch.int8, device=dev)
    _pack_kv_kernel[(n, G)](v, v_i8, sv, sv, valid, n, v.stride(0), v.stride(1), VALUES=True, num_warps=8)

    return q_i8, sq, k_i8, sk, v_i8, sv


def _run_group(
    mod: _CudaModule,
    kernel: str,
    threads: int,
    smem: int,
    q_slice: Tensor,
    k_slice: Tensor,
    v_slice: Tensor,
    sinks_slice: Tensor,
    valid: int,
    empty_gate: Tensor,
) -> Tensor:
    """Pack and attend one slice of KV heads ([S, h, 128] x [S, g, 128]) -> [h, valid, 128]."""
    _, h, _ = q_slice.shape
    _, g, _ = k_slice.shape
    packed = (
        _pack_qkv_triton(q_slice, k_slice, v_slice, valid)
        if triton is not None
        else _pack_qkv_pytorch(q_slice, k_slice, v_slice, valid)
    )
    y_htd = torch.empty((h, valid, 128), dtype=torch.bfloat16, device=q_slice.device)
    mod(kernel, h * _cdiv(valid, 128), threads, smem, *packed, sinks_slice, empty_gate, y_htd, valid, h, h // g)
    return y_htd


_CHUNK_THRESHOLD = 2_000_000


def attention(
    q: Tensor,
    k: Tensor,
    v: Tensor,
    sinks: Tensor,
    valid: int,
    out: Tensor | None = None,
) -> Tensor:
    """Run Mamad's precompiled INT8 Tensor Core GQA attention on MAGI-2 [S, H, 128] tensors.

    For large sequences (e.g. 720p / 10-20 s), processes one KV group (8 query heads) at a time
    just like Flash H8 / SageAttention, cutting temporary VRAM by 8x (~4.6 GiB -> ~0.57 GiB at
    172k tokens) so 24-32 GB cards never spill into slow WDDM/WSL2 shared system memory.
    """
    if not usable(q.device):
        raise RuntimeError("Mamad INT8 attention requires an NVIDIA RTX 30/40/50 or A100 GPU.")
    _, H, D = q.shape
    _, G, _ = k.shape
    if D != 128 or H % G:
        raise ValueError(f"Mamad INT8 attention requires D=128 and H % G == 0 (got H={H}, G={G}, D={D})")

    mod, kernel, threads, smem = _load_module(q.device)
    sinks_f = sinks.float().contiguous()
    empty_gate = torch.empty(0, device=q.device)
    result = torch.empty_like(q) if out is None else out

    # Chunk by KV head groups when full-head temp buffers (q_i8 + y_htd) would exceed ~0.5 GiB.
    repeat = H // G
    if G > 1 and H * valid > _CHUNK_THRESHOLD:
        for g in range(G):
            q_lo, q_hi = g * repeat, (g + 1) * repeat
            y_htd = _run_group(
                mod, kernel, threads, smem,
                q[:, q_lo:q_hi], k[:, g:g + 1], v[:, g:g + 1],
                sinks_f[q_lo:q_hi].contiguous(), valid, empty_gate,
            )
            result[:valid, q_lo:q_hi].copy_(y_htd.transpose(0, 1))
            del y_htd
    else:
        y_htd = _run_group(mod, kernel, threads, smem, q, k, v, sinks_f, valid, empty_gate)
        result[:valid].copy_(y_htd.transpose(0, 1))
        del y_htd

    if valid < result.shape[0]:
        result[valid:].zero_()
    return result
