"""The fast kernels of comfy-kitchen, also with a PyTorch for CUDA 12.

ComfyUI turns the CUDA kernels of comfy-kitchen off when PyTorch was built for CUDA 12 or older. The quantized layers
then run as about 15 separate PyTorch operations and take many times longer, although the two kernels used here work
there too. They are called directly, after one small test on this card has given the result of the slow version."""

from __future__ import annotations

from functools import lru_cache

import torch

_NAMES = ("w4a8_int8_linear", "dequantize_w4a8_int8_weight")


def _matches(native, slow, device: torch.device) -> bool:
    """Both functions on a small random layer. The largest sizes MAGI-2 uses have the same code path."""
    made = torch.Generator().manual_seed(0)
    rows, n, k, group = 600, 512, 2048, 16
    weight = torch.randint(-128, 128, (n, k // 2), generator=made, dtype=torch.int8).to(device)
    scale = (torch.rand(n, k // group, generator=made) * 8 + 8).to(torch.float8_e4m3fn).to(device)
    channel = (torch.rand(n, generator=made) * 0.01 + 0.001).to(device)
    codebook = torch.linspace(-7.5, 7.5, 16, device=device)
    x = torch.randn(rows, k, generator=made).to(device, torch.bfloat16)
    for name in _NAMES:
        args = (x, weight, scale, channel) if name == "w4a8_int8_linear" else (weight, scale, channel)
        a, b = (getattr(m, name)(*args, codebook=codebook, group_size=group, convrot_groupsize=256).float() for m in (native, slow))
        if a.shape != b.shape or not torch.isfinite(a).all() or (a - b).norm() > 0.01 * b.norm():
            return False
    return True


@lru_cache(maxsize=None)
def _native(device: str):
    """The module with the CUDA kernels, if ComfyUI turned them off and they work on this card, or None."""
    import comfy_kitchen as ck

    known = ck.list_backends().get("cuda", {})
    if not (known.get("available") and known.get("disabled")):
        return None  # already in use, or not there at all
    try:
        from comfy_kitchen.backends import cuda, eager

        if not _matches(cuda, eager, torch.device(device)):
            return None
    except Exception:  # an older or newer library: its own choice is always right, only slower
        return None
    print("[MAGI2-W4A8] Fast 8-bit kernels: on (this PyTorch is for CUDA 12, where ComfyUI leaves them off)", flush=True)
    return cuda


@lru_cache(maxsize=None)
def cuda_kernels(device: str):
    """Comfy Kitchen's CUDA module with ``sol_key_order``, also where ComfyUI turned it off, or None."""
    try:
        import comfy_kitchen as ck
        from comfy_kitchen.backends import cuda

        if not callable(getattr(cuda, "sol_key_order", None)) or 128 not in cuda.SOL_ATTN_HEAD_DIMS:
            return None
        if torch.cuda.get_device_capability(torch.device(device)) < (7, 5):
            return None
        return cuda if ck.list_backends().get("cuda", {}).get("available") else None
    except Exception:  # another library version, or no such card
        return None


def function(name: str, device: torch.device):
    """``comfy_kitchen.<name>``, or its CUDA version where ComfyUI turned that off."""
    import comfy_kitchen as ck

    module = _native(str(device)) if device.type == "cuda" else None
    return getattr(module if module is not None else ck, name)
