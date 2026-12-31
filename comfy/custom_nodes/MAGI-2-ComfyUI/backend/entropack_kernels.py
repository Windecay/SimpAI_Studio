"""High-throughput Triton kernels for EntroPack W8A8/ConvRot-256 on MAGI-2.

Addresses the concrete bottlenecks identified in ``entropack 0.1.10`` at large
video token counts:
1. ``convrot.py`` uses a dense ``256x256`` ``torch.matmul`` (``O(N*G^2)``).
   Here we exploit the exact Kronecker structure of EntroPack's 4x4 seed
   ``H_4 = 0.5 * (J_4 - 2*I_4)``: a 4-stage radix-4 butterfly in registers
   (``y_i = 0.5 * (sum(v) - 2*v_i)``), ``O(N)`` work and mathematically identical
   to ``entropack.linear.convrot.rotate_activation(..., group=256)``.
2. ``quantize_rows`` runs 2 full HBM passes with fixed ``BLOCK_K=1024`` (wasting
   half the tile on MAGI-2 ``W_gate_up`` where ``K=512``). Here we fuse
   ``ConvRot-256 + per-row INT8 quantize`` (and ``swiglu7 + ConvRot-256 + INT8``)
   into single-pass Triton kernels.
3. ``_int8_gemm_kernel`` caps tiles at ``128x128x64``. Here we add larger
   Blackwell/Ada-friendly configs (``128x256x64``, ``128x128x128``, ``256x128x64``)
   for massive video token batches.
"""

from __future__ import annotations

import torch

try:
    import triton
    import triton.language as tl
    import triton.language.extra.libdevice as libdevice

    _HAS_TRITON = True
except ImportError:
    _HAS_TRITON = False


if _HAS_TRITON:

    @triton.jit
    def _convrot256_vec(v):
        """Apply exact ``H_4^{\\otimes 4}`` (EntroPack ConvRot-256) in registers.

        ``v`` must be a float32 tensor of shape ``(256,)``.
        EntroPack's 4x4 seed is ``H_4 = 0.5 * (J_4 - 2 * anti_I_4)``, so each
        radix-4 stage computes ``y_i = 0.5 * (sum_j v_j - 2 * v_{3-i})``.
        Since ``H_4`` is symmetric and orthogonal, forward == inverse.
        """
        x = tl.reshape(v, (4, 4, 4, 4))
        s = tl.sum(x, axis=0, keep_dims=True)
        x = 0.5 * (s - 2.0 * tl.flip(x, dim=0))
        s = tl.sum(x, axis=1, keep_dims=True)
        x = 0.5 * (s - 2.0 * tl.flip(x, dim=1))
        s = tl.sum(x, axis=2, keep_dims=True)
        x = 0.5 * (s - 2.0 * tl.flip(x, dim=2))
        s = tl.sum(x, axis=3, keep_dims=True)
        x = 0.5 * (s - 2.0 * tl.flip(x, dim=3))
        return tl.reshape(x, (256,))

    @triton.jit
    def _fast_convrot256_kernel(X, OUT, N_GROUPS, stride_g, out_stride_g):
        gid = tl.program_id(0).to(tl.int64)
        offs = tl.arange(0, 256)
        v = tl.load(X + gid * stride_g + offs).to(tl.float32)
        y = _convrot256_vec(v)
        tl.store(OUT + gid * out_stride_g + offs, y.to(OUT.dtype.element_ty))

    @triton.jit
    def _fused_convrot256_quant_int8_kernel(
        X,
        OUT,
        SCALE,
        stride_xm,
        N_GROUPS: tl.constexpr,
        EPS: tl.constexpr,
    ):
        """1-pass per-row ConvRot-256 + symmetric INT8 absmax quantization.

        For ``N_GROUPS=2`` (``K=512``, MAGI-2 ``W_gate_up``) keeps the full row in
        registers if unrolled; for larger ``N_GROUPS`` (e.g. ``8``, ``K=2048``)
        runs pass 1 to find ``amax`` and pass 2 to re-emit without HBM temp writes.
        """
        row = tl.program_id(0).to(tl.int64)
        base = X + row * stride_xm
        offs = tl.arange(0, 256)
        out_base = OUT + row * (N_GROUPS * 256)

        if N_GROUPS == 2:
            v0 = _convrot256_vec(tl.load(base + offs).to(tl.float32))
            v1 = _convrot256_vec(tl.load(base + 256 + offs).to(tl.float32))
            amax = tl.maximum(tl.max(tl.abs(v0)), tl.max(tl.abs(v1)))
            scale = tl.maximum(amax / 127.0, EPS)
            q0 = tl.minimum(tl.maximum(libdevice.rint(v0 / scale), -127.0), 127.0)
            q1 = tl.minimum(tl.maximum(libdevice.rint(v1 / scale), -127.0), 127.0)
            tl.store(out_base + offs, q0.to(tl.int8))
            tl.store(out_base + 256 + offs, q1.to(tl.int8))
            tl.store(SCALE + row, scale)
        else:
            amax = tl.zeros((), dtype=tl.float32)
            for g in tl.static_range(N_GROUPS):
                v = _convrot256_vec(tl.load(base + g * 256 + offs).to(tl.float32))
                amax = tl.maximum(amax, tl.max(tl.abs(v)))
            scale = tl.maximum(amax / 127.0, EPS)
            inv_scale = 1.0 / scale
            for g in tl.static_range(N_GROUPS):
                v = _convrot256_vec(tl.load(base + g * 256 + offs).to(tl.float32))
                q = tl.minimum(tl.maximum(libdevice.rint(v * inv_scale), -127.0), 127.0)
                tl.store(out_base + g * 256 + offs, q.to(tl.int8))
            tl.store(SCALE + row, scale)

    @triton.jit
    def _swiglu7_convrot256(gate_ptr, lin_ptr, offs):
        gate = tl.load(gate_ptr + offs).to(tl.float32)
        lin = tl.load(lin_ptr + offs).to(tl.float32)
        gate = tl.minimum(gate, 7.0)
        lin = tl.minimum(tl.maximum(lin, -7.0), 7.0)
        hid = gate * tl.sigmoid(1.702 * gate) * (lin + 1.0)
        return _convrot256_vec(hid)

    @triton.jit
    def _fused_swiglu7_convrot256_quant_int8_kernel(
        GU,
        OUT,
        SCALE,
        stride_gum,
        D_EXP: tl.constexpr,
        N_GROUPS: tl.constexpr,
        EPS: tl.constexpr,
    ):
        """Fused ``swiglu7 + ConvRot-256 + per-row INT8 quantize`` (0 BF16 intermediates!)."""
        row = tl.program_id(0).to(tl.int64)
        g_base = GU + row * stride_gum
        l_base = g_base + D_EXP
        out_base = OUT + row * D_EXP
        offs = tl.arange(0, 256)

        amax = tl.zeros((), dtype=tl.float32)
        for g in tl.static_range(N_GROUPS):
            v = _swiglu7_convrot256(g_base + g * 256, l_base + g * 256, offs)
            amax = tl.maximum(amax, tl.max(tl.abs(v)))
        scale = tl.maximum(amax / 127.0, EPS)
        inv_scale = 1.0 / scale
        for g in tl.static_range(N_GROUPS):
            v = _swiglu7_convrot256(g_base + g * 256, l_base + g * 256, offs)
            q = tl.minimum(tl.maximum(libdevice.rint(v * inv_scale), -127.0), 127.0)
            tl.store(out_base + g * 256 + offs, q.to(tl.int8))
        tl.store(SCALE + row, scale)

    _INT8_GEMM_LARGE_CONFIGS = [
        triton.Config({"BLOCK_M": 64, "BLOCK_N": 64, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=4, num_stages=3),
        triton.Config({"BLOCK_M": 64, "BLOCK_N": 128, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=4, num_stages=4),
        triton.Config({"BLOCK_M": 128, "BLOCK_N": 64, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=4, num_stages=4),
        triton.Config({"BLOCK_M": 128, "BLOCK_N": 128, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=8, num_stages=3),
        triton.Config({"BLOCK_M": 128, "BLOCK_N": 128, "BLOCK_K": 128, "GROUP_M": 8}, num_warps=8, num_stages=3),
        triton.Config({"BLOCK_M": 128, "BLOCK_N": 256, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=8, num_stages=3),
        triton.Config({"BLOCK_M": 256, "BLOCK_N": 128, "BLOCK_K": 64, "GROUP_M": 8}, num_warps=8, num_stages=3),
    ]

    @triton.autotune(configs=_INT8_GEMM_LARGE_CONFIGS, key=["M", "N", "K"], cache_results=True)
    @triton.jit
    def _int8_gemm_large_kernel(
        A,
        B,
        A_SCALE,
        B_SCALE,
        BIAS,
        C,
        M,
        N,
        K,
        stride_am,
        stride_bn,
        HAS_BIAS: tl.constexpr,
        BLOCK_M: tl.constexpr,
        BLOCK_N: tl.constexpr,
        BLOCK_K: tl.constexpr,
        GROUP_M: tl.constexpr,
    ):
        pid = tl.program_id(0)
        grid_m = tl.cdiv(M, BLOCK_M)
        grid_n = tl.cdiv(N, BLOCK_N)
        width = GROUP_M * grid_n
        group_id = pid // width
        group_size = tl.minimum(grid_m - group_id * GROUP_M, GROUP_M)
        pid_m = group_id * GROUP_M + (pid % group_size)
        pid_n = (pid % width) // group_size

        rm = pid_m * BLOCK_M + tl.arange(0, BLOCK_M)
        rn = pid_n * BLOCK_N + tl.arange(0, BLOCK_N)
        rk = tl.arange(0, BLOCK_K)
        mask_m = rm < M
        mask_n = rn < N

        a_ptr = A + rm[:, None].to(tl.int64) * stride_am + rk[None, :]
        b_ptr = B + rn[:, None].to(tl.int64) * stride_bn + rk[None, :]
        acc = tl.zeros((BLOCK_M, BLOCK_N), dtype=tl.int32)
        for k in range(0, K, BLOCK_K):
            mask_k = (k + rk) < K
            a = tl.load(a_ptr, mask=mask_m[:, None] & mask_k[None, :], other=0)
            b = tl.load(b_ptr, mask=mask_n[:, None] & mask_k[None, :], other=0)
            acc += tl.dot(a, tl.trans(b))
            a_ptr += BLOCK_K
            b_ptr += BLOCK_K

        out = acc.to(tl.float32)
        out = out * tl.load(A_SCALE + rm, mask=mask_m, other=0.0)[:, None]
        out = out * tl.load(B_SCALE + rn, mask=mask_n, other=0.0)[None, :]
        if HAS_BIAS:
            out += tl.load(BIAS + rn, mask=mask_n, other=0.0).to(tl.float32)[None, :]
        tl.store(
            C + rm[:, None].to(tl.int64) * N + rn[None, :],
            out.to(C.dtype.element_ty),
            mask=mask_m[:, None] & mask_n[None, :],
        )


def _require_triton() -> None:
    if not _HAS_TRITON:
        raise ImportError("Triton is required for backend.entropack_kernels fast paths.")


def fast_convrot_256(x: torch.Tensor) -> torch.Tensor:
    """Fast O(N) Triton butterfly equivalent to EntroPack ConvRot-256."""
    _require_triton()
    if x.shape[-1] % 256 != 0:
        raise ValueError(f"Expected last dim divisible by 256, got {x.shape[-1]}")
    flat = x.contiguous().reshape(-1, 256)
    n_groups = flat.shape[0]
    out = torch.empty_like(flat)
    _fast_convrot256_kernel[(n_groups,)](flat, out, n_groups, 256, 256, num_warps=1)
    return out.reshape(x.shape)


def fused_convrot256_quant_int8(x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Rotate activations with exact ConvRot-256 and quantize per-row to symmetric INT8."""
    _require_triton()
    if x.shape[-1] % 256 != 0:
        raise ValueError(f"Expected last dim divisible by 256, got {x.shape[-1]}")
    flat = x.contiguous().reshape(-1, x.shape[-1])
    rows, k = flat.shape
    n_groups = k // 256
    codes = torch.empty(rows, k, dtype=torch.int8, device=flat.device)
    scale = torch.empty(rows, dtype=torch.float32, device=flat.device)
    _fused_convrot256_quant_int8_kernel[(rows,)](
        flat,
        codes,
        scale,
        flat.stride(0),
        N_GROUPS=n_groups,
        EPS=torch.finfo(torch.float32).eps,
        num_warps=1 if n_groups <= 4 else 2,
    )
    return codes, scale


def fused_swiglu7_convrot256_quant_int8(gu: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Apply clamped ``swiglu7``, ConvRot-256, and per-row INT8 quantization in one kernel."""
    _require_triton()
    flat = gu.contiguous().reshape(-1, gu.shape[-1])
    rows, two_d = flat.shape
    if two_d % 512 != 0:
        raise ValueError(f"Expected gate_up dim divisible by 512, got {two_d}")
    d_exp = two_d // 2
    n_groups = d_exp // 256
    codes = torch.empty(rows, d_exp, dtype=torch.int8, device=flat.device)
    scale = torch.empty(rows, dtype=torch.float32, device=flat.device)
    _fused_swiglu7_convrot256_quant_int8_kernel[(rows,)](
        flat,
        codes,
        scale,
        flat.stride(0),
        D_EXP=d_exp,
        N_GROUPS=n_groups,
        EPS=torch.finfo(torch.float32).eps,
        num_warps=2,
    )
    return codes, scale


def int8_gemm_large(
    activation: torch.Tensor,
    codes: torch.Tensor,
    activation_scale: torch.Tensor,
    weight_scale: torch.Tensor,
    bias: torch.Tensor | None = None,
    out_dtype: torch.dtype = torch.bfloat16,
) -> torch.Tensor:
    """High-token-count INT8xINT8 Tensor Core GEMM tuned for Ada/Blackwell GPUs."""
    _require_triton()
    tokens, inner = activation.shape
    outer = codes.shape[0]
    out = torch.empty(tokens, outer, dtype=out_dtype, device=activation.device)
    grid = lambda meta: (triton.cdiv(tokens, meta["BLOCK_M"]) * triton.cdiv(outer, meta["BLOCK_N"]),)
    _int8_gemm_large_kernel[grid](
        activation,
        codes,
        activation_scale,
        weight_scale,
        bias,
        out,
        tokens,
        outer,
        inner,
        activation.stride(0),
        codes.stride(0),
        bias is not None,
    )
    return out
