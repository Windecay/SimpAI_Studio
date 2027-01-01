"""Hardware auto-detection & recommended MAGI-2 configuration advisor (zero torch import)."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .paths import choices_for

GOALS = [
    "Balanced (Recommended)",
    "Fast 6 Steps (DMD2 LoRA)",
    "720p HD (1280x720)",
    "Zero SSD Streaming (Max RAM)",
]

MODEL_CHOICES = [
    "Auto (Recommend Best)",
    "QTIP 2-bit (~128 GB)",
    "QTIP-1.5-Mix (~105 GB)",
    "W4A8 int (~256 GB)",
    "Ternary, low-end PC (~115 GB)",
    "EntroPack Per-Expert 3.4b (~217 GB)",
    "EntroPack Per-Expert 3b (~193 GB)",
    "EntroPack Per-Expert 2.2b (~147 GB)",
    "EntroPack Per-Expert 1.8b (~124 GB)",
    "EntroPack 3.4b (~212 GB, exp)",
    "EntroPack 3b (~188 GB, exp)",
    "EntroPack 2.3b (~148 GB, exp)",
    "EntroPack 2b (~131 GB, exp)",
    "EntroPack 1.7b (~113 GB, exp)",
    "EntroPack 8b (~486 GB, exp)",
]

_QUANT_INFO = {
    "EntroPack 8b (~486 GB, exp)": {
        "key": "entropack_8b",
        "folder": "entropack_8b_sharded",
        "size_gb": 486.2,
        "download_cmd": "python download_models.py --quant entropack-8b",
    },
    "QTIP 2-bit (~128 GB)": {
        "key": "qtip2",
        "folder": "qtip_2bit_sharded",
        "size_gb": 128.0,
        "download_cmd": "python download_models.py --quant qtip2",
    },
    "QTIP-1.5-Mix (~105 GB)": {
        "key": "qtip15",
        "folder": "qtip_15_mix_sharded",
        "size_gb": 105.0,
        "download_cmd": "python download_models.py --quant qtip15",
    },
    "W4A8 int (~256 GB)": {
        "key": "w4a8",
        "folder": "w4a8_sharded",
        "size_gb": 256.0,
        "download_cmd": "python download_models.py --quant w4a8",
    },
    "Ternary, low-end PC (~115 GB)": {
        "key": "lf-ternary",
        "folder": "magi2_lf_non_moe_w6a8",
        "size_gb": 115.0,
        "download_cmd": "python download_models.py --quant lf-ternary",
    },
    "EntroPack Per-Expert 3.4b (~217 GB)": {
        "key": "entropack_perexpert_3.4b",
        "folder": "entropack_perexpert_3.4b_sharded",
        "size_gb": 216.5,
        "download_cmd": "python download_models.py --quant entropack-pe-3.4b",
    },
    "EntroPack Per-Expert 3b (~193 GB)": {
        "key": "entropack_perexpert_3b",
        "folder": "entropack_perexpert_3b_sharded",
        "size_gb": 193.3,
        "download_cmd": "python download_models.py --quant entropack-pe-3b",
    },
    "EntroPack Per-Expert 2.2b (~147 GB)": {
        "key": "entropack_perexpert_2.2b",
        "folder": "entropack_perexpert_2.2b_sharded",
        "size_gb": 147.0,
        "download_cmd": "python download_models.py --quant entropack-pe-2.2b",
    },
    "EntroPack Per-Expert 1.8b (~124 GB)": {
        "key": "entropack_perexpert_1.8b",
        "folder": "entropack_perexpert_1.8b_sharded",
        "size_gb": 123.8,
        "download_cmd": "python download_models.py --quant entropack-pe-1.8b",
    },
    "EntroPack 3.4b (~212 GB, exp)": {
        "key": "entropack_3.4b",
        "folder": "entropack_3.4b_sharded",
        "size_gb": 213.0,
        "download_cmd": "hf download Alissonerdx/MAGI-2-ComfyUI --include \"entropack_3.4b_sharded/*\"",
    },
    "EntroPack 3b (~188 GB, exp)": {
        "key": "entropack_3b",
        "folder": "entropack_3b_sharded",
        "size_gb": 189.8,
        "download_cmd": "hf download Alissonerdx/MAGI-2-ComfyUI --include \"entropack_3b_sharded/*\"",
    },
    "EntroPack 2.3b (~148 GB, exp)": {
        "key": "entropack_2.3b",
        "folder": "entropack_2.3b_sharded",
        "size_gb": 149.2,
        "download_cmd": "hf download Alissonerdx/MAGI-2-ComfyUI --include \"entropack_2.3b_sharded/*\"",
    },
    "EntroPack 2b (~131 GB, exp)": {
        "key": "entropack_2b",
        "folder": "entropack_2b_sharded",
        "size_gb": 131.3,
        "download_cmd": "hf download Alissonerdx/MAGI-2-ComfyUI --include \"entropack_2b_sharded/*\"",
    },
    "EntroPack 1.7b (~113 GB, exp)": {
        "key": "entropack_1.7b",
        "folder": "entropack_1.7b_sharded",
        "size_gb": 113.9,
        "download_cmd": "hf download Alissonerdx/MAGI-2-ComfyUI --include \"entropack_1.7b_sharded/*\"",
    },
}


def _detect_gpu() -> tuple[str, float]:
    """Detect primary NVIDIA GPU name and total VRAM (GiB) without importing torch."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 2:
                return parts[0], round(float(parts[1]) / 1024.0, 1)
    except Exception:
        pass

    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            if torch.cuda.is_available():
                props = torch.cuda.get_device_properties(0)
                return str(props.name), round(float(props.total_memory) / (1024**3), 1)
        except Exception:
            pass
    return "Unknown / CPU", 0.0


def _read_cgroup_limit_bytes() -> int | None:
    for cg_path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        p = Path(cg_path)
        if not p.is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8").strip()
            if raw == "max":
                return None
            val = int(raw)
            if 0 < val < (1 << 50):
                return val
        except Exception:
            continue
    return None


def _detect_ram() -> tuple[float, float]:
    """Return ``(total_gib, available_gib)`` without importing torch."""
    gib = float(1024**3)
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        total, avail = float(vm.total), float(vm.available)
        cg = _read_cgroup_limit_bytes()
        if cg is not None and cg < total:
            total = float(cg)
            avail = min(avail, total)
        return round(total / gib, 1), round(avail / gib, 1)
    except Exception:
        pass

    if os.name == "nt":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(float(stat.ullTotalPhys) / gib, 1), round(float(stat.ullAvailPhys) / gib, 1)
        except Exception:
            pass

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        vals: dict[str, int] = {}
        try:
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    vals[parts[0][:-1]] = int(parts[1]) * 1024
            total = float(vals.get("MemTotal", 0))
            avail = float(vals.get("MemAvailable", vals.get("MemFree", 0)))
            cg = _read_cgroup_limit_bytes()
            if cg is not None and cg < total:
                total = float(cg)
                avail = min(avail, total)
            if total > 0:
                return round(total / gib, 1), round(avail / gib, 1)
        except Exception:
            pass
    return 0.0, 0.0


def automatic_ram_gb() -> float:
    """What ``ram_gb = 0`` means: the RAM that is free now, less enough for the system and the text encoder."""
    from . import kept_ram

    total, free = _detect_ram()
    free += kept_ram.held() / 1024**3  # the experts of the last video: this one takes them over
    return float(int(max(0.0, free - max(20.0, 0.22 * total))))


def _detect_disk_free_gb() -> float:
    candidates = [
        Path.cwd() / "models",
        Path(__file__).resolve().parents[2] / "models",
        Path(__file__).resolve().parents[1],
        Path.cwd(),
    ]
    for p in candidates:
        if p.exists():
            try:
                usage = shutil.disk_usage(p)
                return round(float(usage.free) / (1024**3), 1)
            except Exception:
                continue
    return 0.0


def detect_hardware() -> dict[str, Any]:
    """Snapshot GPU VRAM, host RAM, free disk, and installed MAGI-2 assets."""
    gpu_name, vram_gb = _detect_gpu()
    ram_total_gb, ram_avail_gb = _detect_ram()
    disk_free_gb = _detect_disk_free_gb()

    def _safe_choices(kind: str) -> list[str]:
        try:
            vals = choices_for(kind)
            return [v for v in vals if not v.startswith("No ")]
        except Exception:
            return []

    installed_models = _safe_choices("model")
    installed_loras = _safe_choices("lora")
    has_qwen = bool(_safe_choices("text_encoder"))
    has_turbo_vae = bool(_safe_choices("video_decoder"))
    has_ear_vae = bool(_safe_choices("audio_decoder"))

    return {
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "ram_total_gb": ram_total_gb,
        "ram_avail_gb": ram_avail_gb,
        "disk_free_gb": disk_free_gb,
        "installed_models": installed_models,
        "installed_loras": installed_loras,
        "has_qwen": has_qwen,
        "has_turbo_vae": has_turbo_vae,
        "has_ear_vae": has_ear_vae,
    }


def _pick_quant(hw: dict[str, Any], goal: str, model_choice: str) -> str:
    if model_choice in _QUANT_INFO:
        return model_choice
    # The same choice as the table in docs/YOUR_PC.md. Weights that are already on the disk need no new download.
    vram, ram = float(hw.get("vram_gb", 0.0) or 0.0), float(hw.get("ram_total_gb", 0.0) or 0.0)
    small = 0.0 < ram < 50.0 or (0.0 < vram < 20.0 and 0.0 < ram < 100.0)
    best = "QTIP-1.5-Mix (~105 GB)" if small else "QTIP 2-bit (~128 GB)"
    installed = [str(m).lower() for m in (hw.get("installed_models") or [])]
    order = [
        best,
        "QTIP 2-bit (~128 GB)",
        "QTIP-1.5-Mix (~105 GB)",
        "W4A8 int (~256 GB)",
        "EntroPack Per-Expert 3.4b (~217 GB)",
        "EntroPack Per-Expert 3b (~193 GB)",
        "EntroPack Per-Expert 2.2b (~147 GB)",
        "EntroPack Per-Expert 1.8b (~124 GB)",
        "EntroPack 3.4b (~212 GB, exp)",
        "EntroPack 3b (~188 GB, exp)",
        "EntroPack 2.3b (~148 GB, exp)",
        "EntroPack 2b (~131 GB, exp)",
        "EntroPack 1.7b (~113 GB, exp)",
        "EntroPack 8b (~486 GB, exp)",
    ]
    # Never Ternary: QTIP-1.5-Mix is smaller and keeps more detail. It can still be chosen by hand.
    for name in order:
        if any(_QUANT_INFO[name]["folder"] in m or _QUANT_INFO[name]["key"] in m for m in installed):
            return name
    return best


def recommend_config(
    hw: dict[str, Any],
    goal: str = "Balanced (Recommended)",
    model_choice: str = "Auto (Recommend Best)",
) -> dict[str, Any]:
    """Compute safe, optimal MAGI-2 parameters for the given hardware snapshot."""
    if goal not in GOALS:
        goal = GOALS[0]
    if model_choice not in MODEL_CHOICES:
        model_choice = MODEL_CHOICES[0]

    vram_gb = max(0.0, float(hw.get("vram_gb", 0.0)))
    ram_total = max(0.0, float(hw.get("ram_total_gb", 0.0)))
    disk_free = float(hw.get("disk_free_gb", 0.0))

    picked_quant = _pick_quant(hw, goal, model_choice)
    qinfo = _QUANT_INFO[picked_quant]
    q_size_gb = float(qinfo["size_gb"])

    warnings: list[str] = []

    # Host RAM cache with generous headroom so OS + ComfyUI + Qwen/activations never swap
    if ram_total < 24.0:
        ram_gb = 0.0
    elif ram_total >= 220.0 and q_size_gb <= 135.0:
        # 256 GB RAM + QTIP 2-bit (or 1.5-Mix): pin full model + zero SSD reads after step 1
        ram_gb = 176.0 if goal == "Zero SSD Streaming (Max RAM)" else 160.0
    elif ram_total >= 120.0 and ram_total < 220.0:
        reserve = max(18.0, round(ram_total * 0.22))
        ram_gb = round(min(ram_total - reserve, q_size_gb + 24.0), 0)
    else:
        reserve = max(24.0, round(ram_total * 0.22))
        ram_gb = round(max(0.0, min(ram_total - reserve, q_size_gb + 16.0)), 0)

    ram_free = float(hw.get("ram_avail_gb", 0.0) or 0.0)
    if 0.0 < ram_free < ram_total and ram_gb > ram_free - 12.0:  # other programs use the rest
        ram_gb = float(int(max(4.0, ram_free - 12.0)))

    if picked_quant == "W4A8 int (~256 GB)" and ram_total < 320.0:
        warnings.append(
            f"W4A8 int (~256 GiB) cannot fit 100% in {ram_total:.0f} GiB RAM with OS/activations; "
            "use QTIP 2-bit (~128 GiB) for zero SSD streaming after step 1."
        )

    if ram_gb >= q_size_gb:
        storage_mode = "All in RAM: fast after step 1"
        storage_short = "ALL_RAM"
    elif ram_gb >= q_size_gb * 0.55:
        pct = int(round(min(99.0, 100.0 * ram_gb / max(1.0, q_size_gb))))
        storage_mode = f"About {pct}% in RAM, the rest from the SSD"
        storage_short = "HYBRID"
    else:
        storage_mode = "Reads from the SSD in every step"
        storage_short = "STREAM"

    # Auto measures the free memory in every run and leaves room for the video that was asked for. A fixed preset
    # chosen here cannot know the video, and stops with an out of memory error when it is too large.
    vram_preset, vram_cache_gb, tile_size = "Auto (Detect GPU)", 0.0, -1
    if vram_gb < 14.0:
        experts_per_batch, token_chunk = 16, 512
    elif vram_gb < 20.0:
        experts_per_batch, token_chunk = 64, 512
    else:
        experts_per_batch, token_chunk = 64 if vram_gb < 28.0 else 128, 1024
    if goal == "720p HD (1280x720)":
        width, height = 1280, 720
        attention_backend = "Mamad Attention" if _supports_mamad_gpu(str(hw.get("gpu_name", ""))) else "Flash H8"
        if 0.0 < vram_gb < 12.0:
            warnings.append("1280x720 on <12 GB VRAM may be slow or OOM; 640x352 or 896x512 is safer.")
    else:
        width, height = (896, 512) if (vram_gb >= 28.0 and goal == "Balanced (Recommended)") else (640, 352)
        if _supports_mamad_gpu(str(hw.get("gpu_name", ""))):
            attention_backend = "Mamad Attention"
        else:
            attention_backend = "Flash H8" if vram_gb < 24.0 else "Default"

    installed_models = list(hw.get("installed_models") or [])
    installed_loras = list(hw.get("installed_loras") or [])
    model_installed = any(qinfo["folder"] in m or qinfo["key"] in m.lower() for m in installed_models)
    has_dmd2 = any("dmd2" in lr.lower() for lr in installed_loras)

    few = goal == "Fast 6 Steps (DMD2 LoRA)"
    steps = 6 if few else 8
    use_dmd2_lora = few  # 8 steps look good without it
    if not model_installed and installed_models:
        warnings.append(f"Recommended folder '{qinfo['folder']}' not detected locally (found: {', '.join(installed_models[:3])}).")
    elif not model_installed and not installed_models:
        warnings.append(f"No MAGI-2 checkpoint found yet. Run: {qinfo['download_cmd']}")
    if picked_quant.startswith("Ternary"):
        warnings.append("Ternary has less fine detail. QTIP-1.5-Mix is a smaller download (105 GiB) and keeps more of it.")
    if few and not has_dmd2:
        warnings.append("6 steps need the DMD2 LoRA, and none was found in models/loras/. Download the 109 MB g0042 file, or choose Balanced for 8 steps without a LoRA.")
    if not hw.get("has_qwen", True):
        warnings.append("Missing Qwen3.5-27B text encoder in models/text_encoders/.")
    if not hw.get("has_turbo_vae", True) or not hw.get("has_ear_vae", True):
        warnings.append("Missing TurboVAED and/or EAR_VAE in models/vae/.")
    if 0.0 < disk_free < q_size_gb + 20.0 and not model_installed:
        warnings.append(f"Low free disk ({disk_free:.0f} GiB) for {picked_quant} + ~20 GiB aux models.")

    is_entropack = qinfo["key"].startswith("entropack")
    entropack_compute = (
        "INT8 (Fast)" if (is_entropack and _supports_int8_moe_gpu(str(hw.get("gpu_name", "")))) else "BF16 (Exact)"
    )

    rec = {
        "goal": goal,
        "model_choice": model_choice,
        "quant_label": picked_quant,
        "quant_key": qinfo["key"],
        "quant_folder": qinfo["folder"],
        "quant_size_gb": q_size_gb,
        "model_installed": model_installed,
        "download_cmd": str(qinfo["download_cmd"]),
        "storage_mode": storage_mode,
        "storage_short": storage_short,
        "ram_gb": float(ram_gb),
        "vram_preset": vram_preset,
        "vram_cache_gb": float(vram_cache_gb),
        "experts_per_batch": int(experts_per_batch),
        "token_chunk": int(token_chunk),
        "prefetch": True,
        "fast_grouped_mm": True,
        "direct_io": True,
        "entropack_compute": entropack_compute,
        "attention_backend": attention_backend,
        "tile_size": int(tile_size),
        "width": int(width),
        "height": int(height),
        "steps": int(steps),
        "use_dmd2_lora": use_dmd2_lora,
        "sampler_name": "unipc2_bh2_shifted" if few else "unipc2_bh2_logsnr",  # LogSNR can cause ghosting with few steps
        "scheduler": "magi2_shifted",
        "video_shift": 7.0,
        "audio_shift": 3.0,
        "warnings": warnings,
    }

    ep_compute_note = f", entropack_compute={entropack_compute}" if is_entropack else ""
    lines = [
        f"MAGI-2 Hardware Advisor — {hw.get('gpu_name', 'GPU')} ({vram_gb:.1f} GiB VRAM | {ram_total:.0f} GiB RAM)",
        f"Goal: {goal}",
        f"Recommended Quant: {picked_quant} [{storage_mode}]",
        f"Load Model: ram_gb=0 (automatic, {ram_gb:g} GB now), vram_preset={vram_preset}{ep_compute_note}, direct_io=True, prefetch=True",
        f"Sampler: {width}x{height}, steps={steps} ({_LORA_WORDS[few]}), attention={attention_backend}, v_shift=7.0, a_shift=3.0",
        f"Decode: tile_size={tile_size} (automatic)",
        f"Download: {qinfo['download_cmd']}",
    ]
    if warnings:
        lines.append("Warnings:")
        for w in warnings:
            lines.append(f"  - {w}")
    rec["summary_text"] = "\n".join(lines)
    return rec


_LORA_WORDS = {False: "no LoRA needed", True: "with the DMD2 LoRA"}


def _supports_mamad_gpu(gpu_name: str) -> bool:
    """True for NVIDIA Ampere/Ada/Hopper/Blackwell GPUs supported by bundled Mamad Attention cubins."""
    g = gpu_name.lower()
    if any(bad in g for bad in ("amd", "radeon", "intel", "apple", "cpu")):
        return False
    return any(
        tok in g
        for tok in (
            "rtx 30", "rtx 40", "rtx 50",
            "a100", "h100", "h200", "b100", "b200",
            "l40", "rtx a", "rtx 6000 ada", "rtx pro 6000", "rtx 5000 ada", "rtx 4000 ada",
        )
    )


def _supports_int8_moe_gpu(gpu_name: str) -> bool:
    """True for Ada/Blackwell/Hopper GPUs (sm_89+) where EntroPack INT8 (Fast) MoE runs on INT8 Tensor Cores."""
    g = gpu_name.lower()
    if any(bad in g for bad in ("amd", "radeon", "intel", "apple", "cpu")):
        return False
    return any(
        tok in g
        for tok in (
            "rtx 40", "rtx 50",
            "h100", "h200", "b100", "b200",
            "l40", "rtx 6000 ada", "rtx pro 6000", "rtx 5000 ada", "rtx 4000 ada",
        )
    )


def _installed_model(folder: str) -> Path | None:
    """The folder of an installed model: the one that was asked for, or the first."""
    from .paths import discover_models

    found = discover_models("model")
    for name, path in found.items():
        if folder and folder in name:
            return path
    return next(iter(found.values()), None)


def with_estimate(hw: dict[str, Any], rec: dict[str, Any], width: int = 0, height: int = 0, seconds: float = 0.0, fps: float = 0.0, steps: int = 0) -> dict[str, Any]:
    """``rec`` for the video that was asked for, with the time it takes on this PC. 0 keeps the recommended value."""
    from . import speed

    width, height = int(width) // 16 * 16 or rec["width"], int(height) // 16 * 16 or rec["height"]
    seconds, fps = float(seconds) or 5.0, float(fps) or 12.5
    steps = int(steps) or rec["steps"]
    measured = speed.saved()
    vram_free = max(0.0, float(hw.get("vram_gb", 0.0)) - 1.5)  # the desktop and other programs
    can_run = speed.attentions()
    kept = [a for a in dict.fromkeys([rec.get("attention_backend", "Default"), "Default", *can_run]) if a in speed.SQUARE]
    options = [
        speed.estimate(width, height, seconds, fps, steps, a, rec["quant_folder"], rec["quant_size_gb"], vram_free, rec["ram_gb"], measured)
        for a in kept
    ]
    best = options[0]
    # Mamad Attention is fast dense INT8 with exact sinks on RTX 30/40/50 & A100; otherwise use SageAttention on long clips.
    mamad = next((o for o in options if o["attention"] == "Mamad Attention"), None)
    sage = next((o for o in options if o["attention"] == "SageAttention"), None)
    if mamad is not None and "Mamad Attention" in can_run:
        best = mamad
        rec["attention_backend"] = "Mamad Attention"
    elif sage is not None and sage["tokens"] > 60000:
        best = sage
        rec["attention_backend"] = "SageAttention"
    elif rec.get("attention_backend") == "Mamad Attention" and "Mamad Attention" not in can_run:
        rec["attention_backend"] = "Flash H8" if float(hw.get("vram_gb", 0.0)) < 24.0 else "Default"
        best = next((o for o in options if o["attention"] == rec["attention_backend"]), options[0])
    rec.update(width=width, height=height, video_seconds=seconds, fps=fps, estimate=best, estimates=options, speed=measured)
    warnings = rec["warnings"]
    if vram_free > 0 and not best["fits"]:
        warnings.append(f"This video needs about {best['vram_needed_gb']:.0f} GB on the card. At {width}x{height}, about {best['longest_seconds']:g} s fit.")
    disk = float(measured.get("disk_gb_s") or 0.0)
    if 0.0 < disk < 2.0:
        warnings.append(f"The disk with the models reads {disk:g} GB/s. An NVMe SSD makes every step much faster.")
    lines = [
        f"Sampler: {width}x{height}, steps={rec['steps']} ({_LORA_WORDS[rec['use_dmd2_lora']]}), attention={rec['attention_backend']}, v_shift=7.0, a_shift=3.0"
        if line.startswith("Sampler:") else line for line in rec["summary_text"].split("\n")
    ]
    where = "measured on this PC" if best["from_runs"] else "estimate" if best["measured"] else "rough estimate, press Measure Speed"
    lines.insert(2, f"Video: {width}x{height}, {seconds:g} s at {fps:g} fps, {steps} steps -> about {speed.words(best['seconds'])} ({where})")
    if disk:
        lines.insert(2, f"Speed: disk {disk:g} GB/s, card {float(measured.get('card_tflops') or 0):g} TFLOPS")
    rec["summary_text"] = "\n".join(lines)
    return rec


_ROUTES_REGISTERED = False


def register_routes() -> None:
    """Attach ``GET /magi2/hardware_advisor`` on ComfyUI's aiohttp server (safe outside ComfyUI)."""
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return
    try:
        from aiohttp import web  # type: ignore
        from server import PromptServer  # type: ignore

        server = PromptServer.instance
        if server is None:
            return
        routes = server.routes

        @routes.post("/magi2/measure_speed")
        async def _speed_handler(request):
            import asyncio

            from . import speed

            if server.prompt_queue.get_tasks_remaining() > 0:  # both the video and the result would suffer
                return web.json_response({"error": "A workflow is running. Measure when the queue is empty."}, status=409)
            model = _installed_model(request.rel_url.query.get("folder", ""))
            try:
                row = await asyncio.get_running_loop().run_in_executor(None, speed.measure, model)
            except Exception as exc:
                return web.json_response({"error": f"{type(exc).__name__}: {exc}"}, status=500)
            return web.json_response(row)

        @routes.get("/magi2/hardware_advisor")
        async def _advisor_handler(request):
            hw = detect_hardware()
            q = request.rel_url.query
            ov_vram = q.get("override_vram_gb", "")
            ov_ram = q.get("override_ram_gb", "")
            try:
                if ov_vram and float(ov_vram) > 0:
                    hw["vram_gb"] = float(ov_vram)
                    hw["gpu_name"] = f"Override ({hw['vram_gb']:.0f} GiB VRAM)"
            except ValueError:
                pass
            try:
                if ov_ram and float(ov_ram) > 0:
                    hw["ram_total_gb"] = float(ov_ram)
                    hw["ram_avail_gb"] = float(ov_ram)
            except ValueError:
                pass
            goal = q.get("goal", GOALS[0])
            model_choice = q.get("model_choice", MODEL_CHOICES[0])
            rec = recommend_config(hw, goal=goal, model_choice=model_choice)

            def number(name: str) -> float:
                try:
                    return max(0.0, float(q.get(name, 0) or 0))
                except ValueError:
                    return 0.0

            rec = with_estimate(hw, rec, int(number("width")), int(number("height")), number("seconds"), number("fps"), int(number("steps")))
            return web.json_response({"hardware": hw, "recommendation": rec})

        _ROUTES_REGISTERED = True
    except Exception:
        return
