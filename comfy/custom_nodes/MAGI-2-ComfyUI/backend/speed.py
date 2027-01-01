"""How fast this PC is, and how long a video will take on it.

One step is the computation on the card plus the reading of the experts that did not fit in RAM or on the card. The
constants were measured on an RTX 5090 and are scaled by the speed of the card. Runs on this PC correct them."""

from __future__ import annotations

import json
import os
import random
import threading
import time
from pathlib import Path

from . import times

# Seconds per step on an RTX 5090: experts and norms grow with the tokens (in thousands), attention with their square.
LINEAR = 0.46
SQUARE = {"Default": 0.006, "Flash H8": 0.006, "Mamad Attention": 0.0021, "SageAttention": 0.00225, "Spark": 0.00078}
ENTROPACK = 1.15  # its weights are unpacked on the card in every step
RAM_TRIPS = 0.28  # per 1,000 tokens, when the state of a long video goes to RAM
REFERENCE_TFLOPS = 239.0  # what card_tflops gives on an RTX 5090
PCIE_GB_S = 20.0

_LOCK = threading.Lock()


def _file() -> Path:
    return times._file().with_name("magi2_speed.json")


def saved() -> dict:
    """The last measurement on this PC: ``disk_gb_s``, ``card_tflops``, ``card``, or nothing."""
    try:
        row = json.loads(_file().read_text(encoding="utf-8"))
        return row if isinstance(row, dict) else {}
    except (OSError, ValueError):
        return {}


def disk_gb_s(model: Path, seconds: float = 2.0) -> float | None:
    """GB/s of the files of ``model``, read in the same way as during a video. Reads only."""
    from .pread_safetensors import AlignedPinnedBuffer, _SingleSafetensors

    files = sorted(model.glob("*.safetensors")) if model.is_dir() else [model]
    if not files:
        return None
    buffer, read, spent = AlignedPinnedBuffer(pin_memory=False), 0, 0.0
    # A short warm-up on another file: the first request wakes the disk and starts the reading threads.
    for turn, path in enumerate(random.sample(files, min(len(files), 9))):
        reader = _SingleSafetensors(path)
        try:
            big = [(v["data_offsets"][1] - v["data_offsets"][0], k) for k, v in reader.header.items()]
            big = sorted(((n, k) for n, k in big if n >= 16 << 20), reverse=True)[:6]
            for size, name in big[:1] if turn == 0 and len(files) > 1 else big:
                buffer.ensure(size + 8192)
                start = time.perf_counter()
                reader.read_tensor_direct(name, buffer)
                if turn or len(files) == 1:
                    spent += time.perf_counter() - start
                    read += size
                if spent >= seconds:
                    break
        finally:
            reader.close()
        if spent >= seconds:
            break
    buffer.release()
    return round(read / spent / 1e9, 2) if spent > 0 else None


def card_tflops() -> float | None:
    """Speed of BF16 matrix products on the card, or None without a card or free memory."""
    import torch

    if not torch.cuda.is_available() or torch.cuda.mem_get_info()[0] < 1 << 30:
        return None
    n = 6144
    try:
        a = torch.randn(n, n, device="cuda", dtype=torch.bfloat16)
        out = torch.empty_like(a)
        for _ in range(8):
            torch.mm(a, a, out=out)
        torch.cuda.synchronize()
        start, turns = time.perf_counter(), 0
        while turns < 200 and time.perf_counter() - start < 0.4:
            for _ in range(10):
                torch.mm(a, a, out=out)
            torch.cuda.synchronize()
            turns += 10
        return round(2 * n**3 * turns / (time.perf_counter() - start) / 1e12, 1)
    except torch.cuda.OutOfMemoryError:
        return None
    finally:
        a = out = None
        torch.cuda.empty_cache()


def measure(model: Path | None) -> dict:
    """Measure the disk and the card, and keep the result for the next estimates."""
    with _LOCK:
        import torch

        row = {
            "disk_gb_s": disk_gb_s(model) if model is not None else None,
            "card_tflops": card_tflops(),
            "card": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "",
            "model": model.name if model is not None else "",
        }
        try:
            path = _file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(row), encoding="utf-8")
        except OSError:
            pass
        return row


def attentions() -> list[str]:
    """The attention backends that this PC can run, the exact ones first."""
    found = ["Default"]
    try:
        import torch

        from . import mamad_attention

        if torch.cuda.is_available() and mamad_attention.usable(torch.device("cuda")):
            found.append("Mamad Attention")
    except Exception:
        pass
    try:
        from importlib.metadata import version

        if int(version("sageattention").split(".")[0]) >= 2:
            found.append("SageAttention")
    except Exception:
        pass
    try:
        import comfy_kitchen as ck
        import inspect
        import torch

        from .attention import _sol_attn_available

        if "key_order_from" in inspect.signature(ck.sol_attn).parameters and _sol_attn_available(ck, torch.device("cuda"), 128):
            found.append("Spark")
    except Exception:
        pass
    return found


def step_seconds(size: int, attention: str, model_gb: float, kept_gb: float, disk: float, card: float, ram_trips: bool) -> tuple[float, float]:
    """Seconds for the computation and for the reading in one step. ``card`` is the speed next to an RTX 5090."""
    k = size / 1000
    compute = (LINEAR * k + SQUARE.get(attention, SQUARE["Default"]) * k * k) / card + (RAM_TRIPS * k if ram_trips else 0.0)
    kept = min(model_gb, max(0.0, kept_gb))
    return compute, (model_gb - kept) / disk + kept / PCIE_GB_S


def estimate(width: int, height: int, seconds: float, fps: float, steps: int, attention: str, model: str, model_gb: float,
             vram_gb: float, ram_gb: float, measured: dict | None = None) -> dict:
    """Time and memory for one video. ``vram_gb`` is what is free on the card, ``ram_gb`` the RAM for the experts."""
    from . import long_video
    from .pipeline import cache_that_fits, longest_seconds, memory_needed

    measured = saved() if measured is None else measured
    disk = float(measured.get("disk_gb_s") or 0.0)
    tflops = float(measured.get("card_tflops") or 0.0)
    card = tflops / REFERENCE_TFLOPS if tflops > 0 else 1.0
    size = times.tokens(width, height, seconds, fps)
    in_parts = memory_needed(size) > vram_gb
    state_gb = size * 24576 * 2 / 2**30
    trips = in_parts and long_video.needed_gb(size) + state_gb + 2.0 > vram_gb
    needed = long_video.needed_gb(size) + (0.0 if trips or not in_parts else state_gb) if in_parts else memory_needed(size)
    on_card = 0.0 if in_parts else cache_that_fits(78.0, vram_gb, size)
    in_ram = max(0.0, ram_gb - (state_gb if trips else 0.0))
    compute, read = step_seconds(size, attention, model_gb, on_card + in_ram, disk or 4.0, card, trips)
    packed = model.startswith("entropack")
    compute *= ENTROPACK if packed else 1.0
    step = compute + read
    if packed and os.name != "nt":
        # The disk reads while the card computes: measured on Linux with 33, 63 and 87 GB of RAM for a 128 GB model.
        step = max(compute, read) + 0.05 * read
    first = compute + model_gb / (disk or 4.0)
    total = first + (steps - 1) * step
    fix = _correction(model, attention, size, steps, total)
    other = 25 + 0.15 * size / 1000 / card  # text, loading, decoding
    return {
        "tokens": size, "attention": attention, "steps": steps,
        "seconds": round(total * fix + other, 0), "first_step": round(first * fix, 1), "step": round(step * fix, 1),
        "compute": round(compute * fix, 1), "reading": round(read * fix, 1), "vram_needed_gb": round(needed, 1),
        "fits": needed <= vram_gb, "longest_seconds": longest_seconds(vram_gb, width, height, fps),
        "from_runs": fix != 1.0, "measured": disk > 0 and tflops > 0,
    }


def _correction(model: str, attention: str, size: int, steps: int, total: float) -> float:
    """What similar runs on this PC took, next to the estimate for them. 1 without a similar run."""
    rows = [r for r in times._load() if r.get("model") == model and r.get("attention") == attention and r.get("steps") == steps
            and r.get("speed_mode") == "Exact" and r.get("batch", 1) == 1 and r.get("s_per_step") and 0.8 <= r.get("tokens", 0) / size <= 1.25]
    if not rows or total <= 0:
        return 1.0
    ratio = rows[-1]["s_per_step"] * steps * (size / rows[-1]["tokens"]) / total
    return min(3.0, max(0.33, ratio))


def words(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds} s" if seconds < 90 else f"{seconds // 60} min {seconds % 60:02d} s" if seconds < 600 else f"{round(seconds / 60)} min"
