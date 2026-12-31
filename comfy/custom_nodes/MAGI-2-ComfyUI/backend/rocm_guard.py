"""ROCm vs NVIDIA dispatch. A CUDA build never enters these branches: ``torch.version.hip`` is None there.

ROCm's ``get_device_capability()`` is a GCN version, not an NVIDIA SM number. RDNA2 (gfx1030)
reports ``(10, 3)``. Read as an NVIDIA capability, that is Blackwell, so the SM100 tile shape
and the "this GPU has FP8" check both fire on cards that have neither.
"""

from __future__ import annotations

import os

import torch
from torch import Tensor

_told = False
_skip_cache: dict[tuple[str, int | None], bool] = {}


def on_rocm() -> bool:
    return bool(getattr(torch.version, "hip", None))


def gcn_arch(device: torch.device | int | None = None) -> str:
    """``gfx1030`` and the like, or "" if this build does not expose it."""
    if not on_rocm():
        return ""
    try:
        index = device if isinstance(device, int) else getattr(device, "index", None)
        props = torch.cuda.get_device_properties(0 if index is None else index)
        name = str(getattr(props, "gcnArchName", "") or "")
    except Exception:
        return ""
    return name.split(":", 1)[0]


def skip_triton_bf16_gemm(device: torch.device | int | None = None) -> bool:
    """BF16 ``tl.dot`` must not be launched here: on gfx10 it can abort the process.

    ``MAGI2_ROCM_GEMM=rocblas`` forces that fallback on every AMD arch.
    ``MAGI2_ROCM_GEMM=triton`` forces Triton even on gfx10 (the process may die).
    Default: rocBLAS on gfx10 and on ROCm builds that do not report an arch; Triton elsewhere.
    """
    if not on_rocm():
        return False
    mode = os.environ.get("MAGI2_ROCM_GEMM", "").strip().lower()
    index = device if isinstance(device, int) else getattr(device, "index", None)
    key = (mode, index)
    cached = _skip_cache.get(key)
    if cached is not None:
        return cached
    if mode == "rocblas":
        result = True
    elif mode == "triton":
        result = False
    else:
        arch = gcn_arch(device)
        result = (not arch) or arch.startswith("gfx10")
    _skip_cache[key] = result
    return result


def hide_fp8_from_triton(sr: Tensor) -> bool:
    """True when an FP8 E4M3 scale must be upcast before Triton sees it.

    Every ROCm arch for now. Capability ``>= (8, 9)`` is true on RDNA2 because it reports
    ``(10, 3)``, which is not SM 8.9. Upcasting is cheap (scales only) and keeps the unpack
    kernels on the FP32 path. Narrow this once a given gfx target is known to have ``fp8e4nv``.
    """
    return sr.dtype == torch.float8_e4m3fn and bool(sr.is_cuda) and on_rocm()


def note_rocblas_gemm() -> None:
    global _told
    if _told:
        return
    _told = True
    arch = gcn_arch() or "unknown arch"
    print(
        f"[MAGI2] ROCm {arch}: expert GEMMs use rocBLAS FP32. Triton BF16 GEMM is not used on this GPU. "
        "MAGI2_ROCM_GEMM=triton forces Triton (unsafe on RDNA1/RDNA2).",
        flush=True,
    )


def expert_spans(tile_table: Tensor | list) -> list[tuple[int, int, int]]:
    """One ``(first row, last row, expert)`` per expert.

    Two tile layouts exist. ``tiles()`` stores each tile's own end, so those ends differ.
    ``_build_tile_table`` stores the expert end on every tile, so those ends match.
    Merging consecutive rows of the same expert covers both: the span runs from the first
    tile's start to the last tile's end.
    """
    if isinstance(tile_table, torch.Tensor):
        if tile_table.numel() == 0:
            return []
        rows = tile_table.detach().to(device="cpu", dtype=torch.int64).tolist()
    else:
        rows = tile_table
    spans: list[tuple[int, int, int]] = []
    current: list[int] | None = None
    for start, end, expert in rows:
        start_i, end_i, expert_i = int(start), int(end), int(expert)
        if current is None or expert_i != current[2]:
            if current is not None:
                spans.append((current[0], current[1], current[2]))
            current = [start_i, end_i, expert_i]
        else:
            current[1] = end_i
    if current is not None:
        spans.append((current[0], current[1], current[2]))
    return spans
