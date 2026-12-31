"""How much of the graphics card is really free, and keeping this program inside it."""

from __future__ import annotations

import subprocess
import sys

import torch

_LIMIT: dict[str, float] = {}  # GiB this program may hold on a card during one video


def free_gb(device: torch.device) -> float:
    """GiB this program can use on the card, with what it already holds.

    On Windows and WSL PyTorch reports the memory without the other programs, and a full card does not give an error:
    the driver moves memory to RAM and everything becomes slow. nvidia-smi knows the real number."""
    if device.type != "cuda":
        return 0.0
    own = torch.cuda.memory_reserved(device) / 2**30
    free = torch.cuda.mem_get_info(device)[0] / 2**30
    try:
        flags = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # no window
        out = subprocess.run(
            ["nvidia-smi", f"--id=GPU-{str(torch.cuda.get_device_properties(device).uuid).removeprefix('GPU-')}",
             "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True, **flags).stdout
        free = min(free, float(out.split()[0]) / 1024)
    except Exception:
        pass  # no nvidia-smi: PyTorch's number
    return free + own


def set_limit(device: torch.device, gb: float) -> None:
    _LIMIT[str(device)] = float(gb)


def tidy(device: torch.device, wanted_gb: float) -> None:
    """Give unused blocks back when ``wanted_gb`` more would not fit. PyTorch and the allocator of ComfyUI both keep
    freed blocks, and after some layers these can fill the card although nobody needs them."""
    if device.type != "cuda":
        return
    held = torch.cuda.memory_reserved(device)
    unused = held - torch.cuda.memory_allocated(device)
    if unused < 2**30:
        return
    free = torch.cuda.mem_get_info(device)[0]
    limit = _LIMIT.get(str(device))
    if limit is not None:
        free = min(free, limit * 2**30 - held)
    if free < wanted_gb * 2**30:
        torch.cuda.empty_cache()
