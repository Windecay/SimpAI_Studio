"""Execution stages for MAGI-2 W4A8 streaming.

Modified by SimpAI Studio: native Qwen3.5 multimodal reference and prompt encoding.
"""

from __future__ import annotations

import functools
import gc
import hashlib
import importlib.machinery
import math
import os
import re
try:
    import resource
except ImportError:
    resource = None  # Windows
import sys
import tempfile
import time
import types
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import torch
from PIL import Image, ImageDraw

from . import card_memory, long_video
from .lora import for_size
from .lora import schedule as lora_schedule
from .paths import find_audio_stats, find_tokenizer_dir
from .pread_safetensors import DirectRead
from .prompt_format import maybe_render_enhancer_json, normalize_r2v_tags
from .qwen_w4a8 import W4A8JointTextEncoder
from .w4a8_ops import (
    StreamingMagi2Wrapper,
    attention_with_sinks_sdpa,
    chunked_hyper_post,
    chunked_hyper_pre,
    chunked_post_adapter_forward,
    chunked_pre_adapter_forward,
)

normalize_r2v_prompt = normalize_r2v_tags

VRAM_PRESETS = [
    "Auto (Detect GPU)",
    "8-12 GB (Ultra Low VRAM)",
    "16 GB (Low VRAM)",
    "24 GB (Balanced)",
    "32 GB (Fast)",
    "Manual",
]


@dataclass(frozen=True)
class SwapConfig:
    """Memory, streaming, and kernel settings passed from MAGI2W4A8BlockSwap to Loader."""

    vram_preset: str = "Auto (Detect GPU)"
    experts_per_batch: int = 64
    token_chunk: int = 1024
    prefetch: bool = True
    fast_grouped_mm: bool = True
    ram_cache_gb: float = 0.0
    vram_cache_gb: float = 0.0
    direct_io: bool = True
    keep_in_ram: bool = False
    entropack_compute: str = "BF16 (Exact)"


NATIVE_CONFIG = Path(__file__).resolve().parent / "native" / "magi2.json"


def _sdpa_flash_attn_func(
    q: torch.Tensor, k: torch.Tensor, v: torch.Tensor, softmax_scale=None, **kwargs
) -> torch.Tensor:
    out = torch.nn.functional.scaled_dot_product_attention(
        q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2),
        scale=softmax_scale, enable_gqa=(q.shape[2] != k.shape[2]),
    )
    return out.transpose(1, 2)


def ensure_magi2_imports(_code_dir: Path | str | None = None) -> None:
    """Prepare the bundled MAGI-2 model code: exact SDPA attention without flash_attn, chunked low-VRAM layers."""
    os.environ.setdefault("TORCH_COMPILE_DISABLE", "1")
    injected_stub = False
    if "flash_attn" not in sys.modules:
        try:
            import flash_attn  # noqa: F401
        except ImportError:
            stub = types.ModuleType("flash_attn")
            stub.__spec__ = importlib.machinery.ModuleSpec("flash_attn", loader=None)
            stub.flash_attn_func = _sdpa_flash_attn_func
            sys.modules["flash_attn"] = stub
            injected_stub = True
    try:
        from .native import transformer as magi2_mod
        from .native import ear_vae as ear_vae_mod
    finally:
        if injected_stub:
            sys.modules.pop("flash_attn", None)

    if not getattr(magi2_mod, "_magi2_w4a8_sinks_patched", False):
        if injected_stub or getattr(sys.modules.get("flash_attn"), "flash_attn_func", None) is None:
            magi2_mod.attention_with_sinks = attention_with_sinks_sdpa
            ear_vae_mod.flash_attn_func = _sdpa_flash_attn_func
        from .attention import dispatch
        magi2_mod.attention_with_sinks = dispatch(magi2_mod.attention_with_sinks)
        magi2_mod._magi2_w4a8_sinks_patched = True

    if not getattr(magi2_mod, "_magi2_w4a8_mhc_patched", False):
        magi2_mod.HyperConnection.post = staticmethod(functools.partial(chunked_hyper_post, reuse=True))
        magi2_mod.HyperConnection.pre = chunked_hyper_pre
        magi2_mod._magi2_w4a8_mhc_patched = True

    if not getattr(magi2_mod, "_magi2_w4a8_adapter_patched", False):
        magi2_mod.PreAdapter.forward = chunked_pre_adapter_forward
        magi2_mod.PostAdapter.forward = chunked_post_adapter_forward
        magi2_mod._magi2_w4a8_adapter_patched = True


def _get_comfy_mm():
    try:
        import comfy.model_management as mm  # type: ignore

        return mm
    except ImportError:
        return None


def _sampling_oom(error: RuntimeError) -> bool:
    # cudaMallocAsync can surface a CUDA allocation error as AcceleratorError instead
    # of OutOfMemoryError. Comfy also clears the pending CUDA error before retrying.
    if isinstance(error, torch.cuda.OutOfMemoryError):
        return True
    is_oom = getattr(_get_comfy_mm(), "is_oom", None)
    return bool(is_oom and is_oom(error))


def get_device() -> torch.device:
    mm = _get_comfy_mm()
    if mm is not None:
        return mm.get_torch_device()
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def check_interrupted() -> None:
    mm = _get_comfy_mm()
    if mm is not None:
        mm.throw_exception_if_processing_interrupted()


def free_memory(device: torch.device, unload_models: bool = True) -> None:
    mm = _get_comfy_mm()
    if mm is not None:
        if unload_models:
            try:
                mm.unload_all_models()
            except Exception:
                pass
        try:
            mm.soft_empty_cache()
        except Exception:
            pass
    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()


def mem_str(device: torch.device) -> str:
    rss_gib = 0.0
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss_gib = int(line.split()[1]) / (1024**2)
                    break
    except OSError:
        try:
            import psutil  # type: ignore

            rss_gib = psutil.Process().memory_info().rss / (1024**3)
        except Exception:
            pass
    peak_ram_gib = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2)) if resource is not None else rss_gib
    if device.type == "cuda":
        cur_vram = torch.cuda.memory_allocated(device) / (1024**3)
        peak_vram = torch.cuda.max_memory_allocated(device) / (1024**3)
        return f"VRAM={cur_vram:.2f}/{peak_vram:.2f} GiB (cur/peak) | RAM={rss_gib:.2f}/{peak_ram_gib:.2f} GiB (rss/peak)"
    return f"RAM={rss_gib:.2f}/{peak_ram_gib:.2f} GiB (rss/peak)"


def resolve_swap(swap: SwapConfig, device: torch.device) -> tuple[float, int, int, int]:
    """Return ``(vram_cache_gb, experts_per_batch, token_chunk, recommended_tile_size)``."""
    preset = swap.vram_preset
    if preset == "Manual":
        return float(swap.vram_cache_gb), int(swap.experts_per_batch), int(swap.token_chunk), 0
    if preset == "8-12 GB (Ultra Low VRAM)":
        return 0.0, 16, 512, 256
    if preset == "16 GB (Low VRAM)":
        return 0.0, 64, 512, 512
    if preset == "24 GB (Balanced)":
        return 7.0, 64, 1024, 512
    if preset == "32 GB (Fast)":
        return 21.0, 128, 1024, 0

    free_gb = 0.0
    if device.type == "cuda":
        mm = _get_comfy_mm()
        if mm is not None:
            try:
                free_gb = mm.get_free_memory(device) / (1024**3)
            except Exception:
                free_gb = 0.0
        if free_gb <= 0.0:
            try:
                free_gb = torch.cuda.get_device_properties(device).total_memory / (1024**3)
            except Exception:
                free_gb = 16.0
    if device.type == "cuda":
        free_gb = min(free_gb, card_memory.free_gb(device))
        print(f"[MAGI2-W4A8] Auto: {free_gb:.2f} GiB available for tier selection", flush=True)
    if free_gb < 14.0:
        return 0.0, 16, 512, 256
    if free_gb < 20.0:
        return 0.0, 64, 512, 512
    if free_gb < 28.0:
        return 7.0, 64, 1024, 512
    if free_gb < 40.0:
        return 21.0, 128, 1024, 0
    return float(min(78, int(free_gb - 14))), 128, 1024, 0


def cache_that_fits(cache_gb: float, free_gb: float, tokens: int, clips: int = 1) -> float:
    """The part of ``cache_gb`` that leaves room for the computation. Measured on an RTX 5090: 5.3 GiB for 15,400
    tokens (640x352, 5 s) and 14.0 GiB for 61,600 tokens (1280x720, 5 s), plus 1 GiB for the weights on their way."""
    return max(0.0, min(float(cache_gb), float(int(free_gb - memory_needed(tokens, clips) - 1.5))))


def memory_needed(tokens: int, clips: int = 1) -> float:
    """GiB on the card for the computation of one step, without the weights that stay there."""
    return 3.5 + tokens / 1000 * (0.21 + 0.1 * (max(1, clips) - 1))


def longest_seconds(free_gb: float, width: int, height: int, fps: float, clips: int = 1) -> float:
    """About the longest video of this size that fits, rounded down to half a second. One long video keeps a part of
    its working memory in RAM (``long_video``) and needs less of the card."""
    if clips <= 1:
        tokens = max(0.0, free_gb - 2.5) * 1000 / long_video.GB_PER_1000_TOKENS
    else:
        tokens = max(0.0, free_gb - 3.5) * 1000 / (0.21 + 0.1 * (clips - 1))
    frames = int(tokens / ((width // 16) * (height // 16))) * 4 - 3
    return min(30.0, max(0.0, int(frames / fps * 2) / 2))  # the nodes make up to 30 s


_MAGI2_RULES = (
    "以下是本次请求的参考素材。ref_N 是全局槽位编号；figure_N、video_N、\n"
    "audio_N 是各模态内的槽位编号。同一行两个编号指同一个参考槽位。\n"
    "请结合参考素材理解后面的 User Prompt。\n\n"
)
_MAGI2_USER_PROMPT_LABEL = "User Prompt:"
_MAGI2_MAX_PROMPT_TOKENS = 16384


def _flatten_clip_tokens(tok_dict: dict) -> tuple[str, list]:
    key_name = next(iter(tok_dict))
    flat = [tok for chunk in tok_dict[key_name] for tok in chunk]
    return key_name, flat


def parse_prompt_batch(prompts_text: str, separator: str = "---") -> list[str]:
    """Split stacked multi-prompt text into 1..16 non-empty prompts."""
    if separator == "---":
        raw_parts = re.split(r"(?m)^\s*---+\s*$", prompts_text)
    elif separator == "blank_line":
        raw_parts = re.split(r"\r?\n\s*\r?\n+", prompts_text)
    elif separator == "newline":
        raw_parts = prompts_text.splitlines()
    else:
        raise ValueError(f"Unsupported prompt separator: {separator!r}")
    prompts = [p.strip() for p in raw_parts if p.strip()]
    if not prompts:
        raise ValueError("Prompt Batch requires at least 1 non-empty prompt.")
    if len(prompts) > 16:
        raise ValueError(f"Prompt Batch supports at most 16 prompts per run (got {len(prompts)}).")
    return prompts


def merge_conds(base: dict | None, extra: dict) -> dict:
    """Concatenate two MAGI2_COND dicts into a single multi-prompt cond (<= 16 clips)."""
    def _unpack(d: dict) -> tuple[list[torch.Tensor], list[str]]:
        texts = list(d.get("texts") or [d["text"]])
        prompts = list(d.get("prompts") or [d.get("prompt", "")] * len(texts))
        return texts, prompts

    texts: list[torch.Tensor] = []
    prompts: list[str] = []
    if base is not None:
        bt, bp = _unpack(base)
        texts.extend(bt)
        prompts.extend(bp)
    et, ep = _unpack(extra)
    texts.extend(et)
    prompts.extend(ep)
    if len(texts) > 16:
        raise ValueError(f"Merged prompt batch exceeds 16 clips (got {len(texts)}).")
    return {"text": texts[0], "texts": texts, "prompt": prompts[0], "prompts": prompts}


def _native_reference_image(path: str) -> torch.Tensor:
    """Use the same full frame as the Wan VAE, on Qwen's merged 32 px patch grid."""
    from comfy.text_encoders.qwen_vl import resize_8bit
    from .native.references import load_image, reference_image_size

    image = load_image(path)
    w, h = reference_image_size(*image.size, multiple=32)
    pixels = torch.from_numpy(np.array(image)).unsqueeze(0).float().div_(255)
    if (h, w) != (image.height, image.width):
        pixels = resize_8bit(pixels, h, w)
    return pixels


def _native_video_frames(path):
    from comfy.text_encoders.qwen_vl import qwen2vl_video_smart_resize
    from .native.references import media_seconds, video_size, MAX_REFERENCE_SECONDS
    from .native.text_encoder import QWEN_VIDEO_FPS, decode_qwen_frames

    seconds = media_seconds(path)
    if not seconds or not math.isfinite(seconds):
        raise ValueError("MAGI-2: cannot determine reference video duration.")
    width, height = video_size(path)
    count = max(2, math.ceil(min(seconds, MAX_REFERENCE_SECONDS) * QWEN_VIDEO_FPS))
    h, w = qwen2vl_video_smart_resize(count, height, width)
    frames = decode_qwen_frames(path, max(w, 32), max(h, 32), QWEN_VIDEO_FPS, count)
    return torch.from_numpy(np.stack(frames)).float().div_(255)


def _native_reference_tokens(clip, references):
    from .native.references import parse_groups
    from .native.text_encoder import AUDIO_PLACEHOLDER, QWEN_VIDEO_FPS

    groups = parse_groups(references["groups"]) if references is not None else []
    prefix = f"<|im_start|>user\n{_MAGI2_RULES}"
    images, video_embeds = [], []
    counts = {"figure": 0, "video": 0, "audio": 0}
    for ordinal, group in enumerate(groups, 1):
        check_interrupted()
        if "image_path" in group:
            kind = "figure"
            images.append(_native_reference_image(group["image_path"]))
            content = "<|vision_start|><|image_pad|><|vision_end|>"
        elif "video_path" in group:
            kind = "video"
            frames = _native_video_frames(group["video_path"])
            # Comfy supplies the exact timestamp text and one temporal patch per pair.
            content, pairs = clip.tokenizer.video_embeds(frames, QWEN_VIDEO_FPS)
            video_embeds.extend(pairs)
        else:
            # EAR encodes the waveform. A video's own audio shares its video slot.
            kind, content = "audio", AUDIO_PLACEHOLDER
        counts[kind] += 1
        prefix += f"ref_{ordinal} / {kind}_{counts[kind]}: {content}\n"
    key, tokens = _flatten_clip_tokens(clip.tokenize(prefix + _MAGI2_USER_PROMPT_LABEL, skip_template=True, images=images))
    if video_embeds:
        indices = [i for i, tok in enumerate(tokens) if tok[0] == clip.tokenizer.video_token_id]
        if len(indices) != len(video_embeds):
            raise ValueError("MAGI-2: Qwen did not bind every reference video frame pair.")
        for i, pair in zip(indices, video_embeds):
            tokens[i] = (pair, *tokens[i][1:])
    if sum(isinstance(t[0], dict) and t[0].get("type") == "image" for t in tokens) != len(images):
        raise ValueError("MAGI-2: Qwen did not bind every reference image.")
    grids = [im.shape[1:3] for im in images] + [pair["size"] for pair in video_embeds]
    return key, tokens, counts, len(grids), sum((h // 32) * (w // 32) for h, w in grids)


def encode_text_native_clip(clip, prompt: str, unload_after: bool = True, *, references=None) -> dict:
    """Encode prompt via a native ComfyUI CLIP (Load CLIP -> Qwen3.5-27B W4A8).

    The ordered references and prompt share one chat turn. Keep only the
    prompt suffix from layer -3 (decoder block 61, without final norm).
    """
    for attr in ("clone", "tokenize", "encode_from_tokens"):
        if not callable(getattr(clip, attr, None)):
            raise TypeError(
                f"Expected a native ComfyUI CLIP object with .{attr}() "
                f"(connect Load CLIP with qwen3.5_27b_w4a8_int.safetensors)."
            )

    device = get_device()
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)
    t0 = time.time()

    prompt, was_json = maybe_render_enhancer_json(prompt)
    if was_json:
        print("[MAGI2-W4A8] Rendered MAGI-2 enhancer JSON to official Markdown.", flush=True)

    key_name, prefix_toks, counts, spans, visual_tokens = _native_reference_tokens(clip, references)
    if references is not None:
        prompt = normalize_r2v_tags(prompt)
    _, delim_toks = _flatten_clip_tokens(clip.tokenize("\n", skip_template=True))
    _, prompt_toks = _flatten_clip_tokens(clip.tokenize(prompt, skip_template=True)) if prompt else (key_name, [])
    if len(prompt_toks) > _MAGI2_MAX_PROMPT_TOKENS:
        raise ValueError(
            f"at most {_MAGI2_MAX_PROMPT_TOKENS} prompt tokens are supported, got {len(prompt_toks)}"
        )
    _, suffix_toks = _flatten_clip_tokens(clip.tokenize("<|im_end|>\n", skip_template=True))

    tokens = {key_name: [prefix_toks + delim_toks + prompt_toks + suffix_toks]}
    c = clip.clone()
    c.clip_layer(-3)
    try:
        out = c.encode_from_tokens(tokens)
        cond = out[0] if isinstance(out, (tuple, list)) else out
        if cond.ndim == 3 and cond.shape[0] == 1:
            cond = cond[0]
        if cond.ndim != 2 or cond.shape[1] != 5120:
            raise ValueError(f"MAGI-2 requires Qwen3.5-27B features [L, 5120], got {tuple(cond.shape)}.")
        # Each image / temporal pair expands into a grid. Only keep the prompt suffix.
        tail = len(prompt_toks) + len(suffix_toks)
        if references is not None:
            actual = cond.shape[0] - len(tokens[key_name][0]) + spans
            if actual != visual_tokens:
                raise ValueError(f"MAGI-2: expected {visual_tokens} Qwen visual tokens, got {actual}.")
            print(f"[MAGI2-W4A8] Native Qwen vision: images={counts['figure']}, videos={counts['video']}, "
                  f"audio_slots={counts['audio']}, visual_tokens={actual}, suffix_tokens={tail}", flush=True)
        feature = cond[-tail:].to(device="cpu", dtype=torch.bfloat16, copy=True).contiguous()
        stats = mem_str(device)
        del cond, out
    finally:
        if unload_after:
            free_memory(device, unload_models=True)

    if not torch.isfinite(feature).all():
        raise ValueError("the ComfyUI CLIP text encoder returned nonfinite features")

    print(
        f"[MAGI2-W4A8] Text encoded (ComfyUI CLIP): {tuple(feature.shape)} in {time.time() - t0:.1f}s | {stats}",
        flush=True,
    )
    return {"text": feature, "prompt": prompt}


def encode_text_batch(
    text_encoder_path: Path | None,
    prompts: list[str],
    code_dir: Path | None,
    tokenizer_override: str = "",
    clip=None,
) -> dict:
    """Encode 1..16 prompts in a single text-encoder load session (built-in W4A8 or native ComfyUI CLIP)."""
    if not prompts:
        raise ValueError("Prompt Batch requires at least 1 prompt.")
    if len(prompts) > 16:
        raise ValueError(f"Prompt Batch supports at most 16 prompts per run (got {len(prompts)}).")

    prompts_norm: list[str] = []
    for p in prompts:
        p_norm, was_json = maybe_render_enhancer_json(p)
        if was_json:
            print("[MAGI2-W4A8] Rendered MAGI-2 enhancer JSON to official Markdown.", flush=True)
        prompts_norm.append(p_norm)
    prompts = prompts_norm

    device = get_device()
    if clip is not None:
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats(device)
        t0 = time.time()
        texts = [encode_text_native_clip(clip, p, unload_after=False)["text"] for p in prompts]
        stats = mem_str(device)
        free_memory(device, unload_models=True)
        print(
            f"[MAGI2-W4A8] Prompt batch encoded ({len(prompts)} prompts, CLIP): "
            f"shapes={[tuple(t.shape) for t in texts]} in {time.time() - t0:.1f}s | {stats}",
            flush=True,
        )
        return {"text": texts[0], "texts": texts, "prompt": prompts[0], "prompts": list(prompts)}

    if text_encoder_path is None or code_dir is None:
        raise ValueError("text_encoder_path and code_dir are required when no native CLIP wire is connected.")

    ensure_magi2_imports(code_dir)
    from .native.text_encoder import JointTextEncoder

    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    t0 = time.time()
    is_w4a8 = text_encoder_path.is_file() and text_encoder_path.suffix.lower() == ".safetensors"
    texts: list[torch.Tensor] = []
    if is_w4a8:
        tok_dir = find_tokenizer_dir(text_encoder_path, code_dir, tokenizer_override)
        encoder = W4A8JointTextEncoder(
            qwen_w4a8_path=text_encoder_path,
            tokenizer_dir=tok_dir,
            device=device,
            stream_layers=True,
        )
        try:
            for p in prompts:
                texts.append(encoder.encode(p, []).detach().cpu())
            stats = mem_str(device)
        finally:
            encoder.close()
            del encoder
    else:
        encoder = JointTextEncoder(str(text_encoder_path), device=device, offload=True)
        try:
            for p in prompts:
                texts.append(encoder.encode(p, []).detach().cpu())
            stats = mem_str(device)
        finally:
            del encoder

    free_memory(device, unload_models=False)
    tag = "W4A8" if is_w4a8 else "BF16"
    print(
        f"[MAGI2-W4A8] Prompt batch encoded ({len(prompts)} prompts, {tag}): "
        f"shapes={[tuple(t.shape) for t in texts]} in {time.time() - t0:.1f}s | {stats}",
        flush=True,
    )
    return {"text": texts[0], "texts": texts, "prompt": prompts[0], "prompts": list(prompts)}


def _ref_temp_dir() -> Path:
    try:
        import folder_paths  # type: ignore

        d = Path(folder_paths.get_temp_directory()) / "magi2_refs"
    except Exception:
        d = Path(tempfile.gettempdir()) / "magi2_refs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_ref_image_tensor(image: torch.Tensor) -> str:
    arr = (image[0].detach().cpu().clamp(0.0, 1.0).numpy() * 255.0).round().astype(np.uint8)
    h = hashlib.sha256()
    h.update(str(arr.shape).encode("utf-8"))
    h.update(arr.tobytes())
    out = _ref_temp_dir() / f"img_{h.hexdigest()[:16]}.png"
    if not out.is_file():
        Image.fromarray(arr, mode="RGB").save(out)
    return str(out.resolve())


def _save_ref_audio_dict(audio: dict) -> str:
    wav = audio["waveform"]
    sr = int(audio["sample_rate"])
    if isinstance(wav, torch.Tensor):
        w = wav.detach().cpu().float()
    else:
        w = torch.as_tensor(wav, dtype=torch.float32)
    if w.ndim == 3:
        w = w[0]
    if w.ndim == 1:
        w = w.unsqueeze(0)
    # [C, S] -> [S, C]
    w_np = w.transpose(0, 1).contiguous().numpy().astype(np.float32)
    h = hashlib.sha256()
    h.update(f"{sr}:{w_np.shape}".encode("utf-8"))
    h.update(w_np.tobytes())
    out = _ref_temp_dir() / f"aud_{h.hexdigest()[:16]}.wav"
    if not out.is_file():
        try:
            import soundfile as sf  # type: ignore

            sf.write(str(out), w_np, sr, subtype="FLOAT")
        except ImportError:
            pcm = np.clip(w_np, -1.0, 1.0)
            pcm16 = (pcm * 32767.0).round().astype("<i2")
            with wave.open(str(out), "wb") as wf:
                wf.setnchannels(pcm16.shape[1])
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm16.tobytes())
    return str(out.resolve())


def _save_ref_video_input(video) -> str:
    if isinstance(video, (str, Path)):
        p = Path(video).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Reference video not found: {p}")
        return str(p.resolve())
    if hasattr(video, "get_stream_source"):
        trim = (0, 0)
        if hasattr(video, "get_active_trim_window"):
            try:
                trim = tuple(video.get_active_trim_window())
            except Exception:
                trim = (0, 0)
        src = video.get_stream_source()
        if isinstance(src, (str, Path)) and Path(src).is_file() and tuple(trim) == (0, 0):
            return str(Path(src).resolve())
    if hasattr(video, "save_to"):
        out = _ref_temp_dir() / f"vid_{uuid.uuid4().hex[:16]}.mp4"
        video.save_to(str(out))
        return str(out.resolve())
    raise TypeError(
        f"Unsupported VIDEO reference input of type {type(video).__name__}; connect ComfyUI Load Video or use video_path."
    )


def build_reference_spec(
    prev_refs: dict | None = None,
    image: torch.Tensor | None = None,
    image_2: torch.Tensor | None = None,
    image_3: torch.Tensor | None = None,
    image_4: torch.Tensor | None = None,
    video=None,
    audio: dict | None = None,
    image_path: str = "",
    video_path: str = "",
    audio_path: str = "",
    include_video_audio: bool = True,
) -> dict:
    """Append reference slots (up to 4 images, video[+audio], standalone audio) in official MAGI-2 slot order."""
    groups: list[dict] = list(prev_refs["groups"]) if prev_refs is not None else []

    if image is not None:
        groups.append({"image_path": _save_ref_image_tensor(image)})
    else:
        img_p = image_path.strip()
        if img_p:
            if not Path(img_p).expanduser().is_file():
                raise FileNotFoundError(f"Reference image not found: {img_p}")
            groups.append({"image_path": str(Path(img_p).expanduser().resolve())})

    for extra_img in (image_2, image_3, image_4):
        if extra_img is not None:
            groups.append({"image_path": _save_ref_image_tensor(extra_img)})

    if audio is not None:
        aud_p = _save_ref_audio_dict(audio)
    else:
        aud_p = audio_path.strip()
        if aud_p and not Path(aud_p).expanduser().is_file():
            raise FileNotFoundError(f"Reference audio not found: {aud_p}")
        if aud_p:
            aud_p = str(Path(aud_p).expanduser().resolve())

    if video is not None:
        vid_p = _save_ref_video_input(video)
    else:
        vid_p = video_path.strip()
        if vid_p:
            if not Path(vid_p).expanduser().is_file():
                raise FileNotFoundError(f"Reference video not found: {vid_p}")
            vid_p = str(Path(vid_p).expanduser().resolve())

    if vid_p:
        g: dict[str, str] = {"video_path": vid_p}
        if aud_p:
            g["audio_path"] = aud_p
        elif include_video_audio:
            g["audio_path"] = vid_p
        groups.append(g)
    elif aud_p:
        groups.append({"audio_path": aud_p})

    if not groups:
        raise ValueError("Provide at least one reference image, video, or audio.")

    n_img = sum(1 for g in groups if "image_path" in g)
    n_vid = sum(1 for g in groups if "video_path" in g)
    n_aud = sum(1 for g in groups if "audio_path" in g and "video_path" not in g)
    if n_img > 50:
        raise ValueError(f"MAGI-2 supports at most 50 reference images (got {n_img}).")
    if n_vid > 10:
        raise ValueError(f"MAGI-2 supports at most 10 reference videos (got {n_vid}).")
    if n_aud > 10:
        raise ValueError(f"MAGI-2 supports at most 10 standalone reference audios (got {n_aud}).")
    return {"groups": groups}


def encode_references(
    references: dict,
    vae_path: Path | None,
    audio_decoder_path: Path | None,
    code_dir: Path,
    audio_stats_override: str = "",
) -> dict:
    """Encode R2V image/video references with Wan2.2 VAE and audio references with EAR_VAE."""
    ensure_magi2_imports(code_dir)
    from .native.sampling import _vae_input
    from .native.references import (
        load_reference_audio,
        parse_groups,
        prepare_reference_image,
        prepare_reference_video,
        split_groups,
    )

    groups = parse_groups(references["groups"])
    images, videos, audios, parents = split_groups(groups)
    own_track = [p >= 0 and path == videos[p] for path, p in zip(audios, parents)]

    device = get_device()
    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)
    check_interrupted()
    t0 = time.time()

    ref_images: list[torch.Tensor] = []
    ref_videos: list[torch.Tensor] = []
    if images or videos:
        if vae_path is None:
            raise ValueError("vae_path is required to encode reference images or videos.")
        from .native.vae2_2 import get_vae2_2

        vae = get_vae2_2(str(vae_path), device, weight_dtype=torch.float32)
        try:
            for p in images:
                check_interrupted()
                ref_images.append(vae.encode(_vae_input(prepare_reference_image(p), device))[0].detach().cpu())
            for p in videos:
                check_interrupted()
                ref_videos.append(vae.encode(_vae_input(prepare_reference_video(p), device))[0].detach().cpu())
        finally:
            del vae
            free_memory(device, unload_models=False)

    ref_audios: list[torch.Tensor] = []
    if audios:
        if audio_decoder_path is None:
            raise ValueError("audio_decoder_path is required to encode reference audio.")
        from .native.ear_vae import AudioVAE

        audio_dir = audio_decoder_path.parent.parent if audio_decoder_path.is_file() else audio_decoder_path
        stats_path = find_audio_stats(audio_dir, code_dir, audio_stats_override)
        audio_vae = AudioVAE(str(audio_dir), str(stats_path), device=device)
        try:
            for path, own in zip(audios, own_track):
                check_interrupted()
                wav = torch.from_numpy(load_reference_audio(path, own_track=own))
                ref_audios.append(audio_vae.encode(wav).detach().cpu())
        finally:
            del audio_vae
            free_memory(device, unload_models=False)

    print(
        f"[MAGI2-W4A8] Encoded R2V references: images={len(ref_images)}, videos={len(ref_videos)}, "
        f"audios={len(ref_audios)} in {time.time() - t0:.1f}s | {mem_str(device)}",
        flush=True,
    )
    return {
        "ref_images": ref_images,
        "ref_videos": ref_videos,
        "ref_audios": ref_audios,
        "audio_parents": list(parents),
        "groups": groups,
    }


def encode_plain(text_encoder_path: Path, prompts: list[str], code_dir: Path) -> list[torch.Tensor]:
    """The prompts as the refiner reads them: no chat template (needs the W4A8 text encoder)."""
    device = get_device()
    free_memory(device, unload_models=True)
    start = time.time()
    encoder = W4A8JointTextEncoder(
        qwen_w4a8_path=text_encoder_path, tokenizer_dir=find_tokenizer_dir(text_encoder_path, code_dir, ""),
        device=device, stream_layers=True,
    )
    try:
        texts = [encoder.encode_plain(p) for p in prompts]
    finally:
        encoder.close()
    print(f"[MAGI2-W4A8] Text for the refiner in {time.time() - start:.1f}s", flush=True)
    return texts


def encode_text(
    text_encoder_path: Path,
    prompt: str,
    code_dir: Path,
    tokenizer_override: str = "",
    reference_groups: list[dict] | None = None,
) -> dict:
    """Encode prompt (+ optional R2V reference media) with W4A8 Qwen3.5-27B (0.90 GiB VRAM) or BF16 fallback."""
    ensure_magi2_imports(code_dir)
    from .native.text_encoder import JointTextEncoder

    prompt, was_json = maybe_render_enhancer_json(prompt)
    if was_json:
        print("[MAGI2-W4A8] Rendered MAGI-2 enhancer JSON to official Markdown.", flush=True)

    groups: list[dict] = []
    if reference_groups:
        from .native.references import parse_groups

        groups = parse_groups(reference_groups)
        norm_prompt = normalize_r2v_tags(prompt)
        if norm_prompt != prompt:
            print("[MAGI2-W4A8] Normalized R2V prompt tags (@Image/@Video/@Audio/@Figure/@Ref -> figure_/video_/audio_/ref_).", flush=True)
            prompt = norm_prompt

    device = get_device()
    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    t0 = time.time()
    is_w4a8 = text_encoder_path.is_file() and text_encoder_path.suffix.lower() == ".safetensors"
    if is_w4a8:
        tok_dir = find_tokenizer_dir(text_encoder_path, code_dir, tokenizer_override)
        encoder = W4A8JointTextEncoder(
            qwen_w4a8_path=text_encoder_path,
            tokenizer_dir=tok_dir,
            device=device,
            stream_layers=True,
        )
        try:
            text = encoder.encode(prompt, groups)
            stats = mem_str(device)
        finally:
            encoder.close()
            del encoder
    else:
        encoder = JointTextEncoder(str(text_encoder_path), device=device, offload=True)
        text = encoder.encode(prompt, groups)
        stats = mem_str(device)
        del encoder

    free_memory(device, unload_models=False)
    tag = "W4A8" if is_w4a8 else "BF16"
    rtag = f", refs={len(groups)}" if groups else ""
    print(f"[MAGI2-W4A8] Text encoded ({tag}{rtag}): {tuple(text.shape)} in {time.time() - t0:.1f}s | {stats}", flush=True)
    return {"text": text.detach().cpu(), "prompt": prompt}


def encode_first_frame(
    vae_path: Path,
    image: torch.Tensor | Image.Image,
    width: int,
    height: int,
    code_dir: Path,
) -> torch.Tensor:
    """Encode an opening frame to a CPU Wan2.2 VAE latent ``[C, 1, H//16, W//16]``."""
    ensure_magi2_imports(code_dir)
    from .native.vae2_2 import get_vae2_2
    from .native.sampling import resizecrop

    device = get_device()
    free_memory(device, unload_models=True)
    check_interrupted()

    if isinstance(image, Image.Image):
        pil_img = image.convert("RGB")
    else:
        arr = (image[0].detach().cpu().clamp(0, 1).numpy() * 255.0).round().astype(np.uint8)
        pil_img = Image.fromarray(arr, mode="RGB")

    vae = get_vae2_2(str(vae_path), device, weight_dtype=torch.float32)
    cropped = resizecrop(pil_img, height, width).resize((width, height), Image.Resampling.LANCZOS)
    img_t = torch.from_numpy(np.asarray(cropped, dtype=np.float32) / 255.0).permute(2, 0, 1)
    img_t = (2.0 * img_t - 1.0)[None, :, None].to(device, dtype=torch.float32)
    lat = vae.encode(img_t)[0].detach().cpu()
    del vae, img_t
    free_memory(device, unload_models=False)
    return lat


def _default_checkpoint_dir() -> Path:
    try:
        import folder_paths  # type: ignore

        base = Path(folder_paths.get_output_directory())
        return base / "magi2_checkpoints"
    except Exception:
        return Path.home() / ".cache" / "magi2_checkpoints"


def _hash_tensor(h, t: torch.Tensor) -> None:
    tc = t.detach().cpu().contiguous()
    h.update(str(tuple(tc.shape)).encode())
    raw = tc.view(-1).view(torch.uint8)
    if raw.numel() > 4096:
        step = max(1, raw.numel() // 4096)
        raw = raw[::step]
    h.update(raw.numpy().tobytes())


def _make_checkpoint_path(
    model_path: Path,
    width: int,
    height: int,
    seconds: float,
    fps: float,
    steps: int,
    seed: int,
    batch_n: int,
    prompt_texts: list[torch.Tensor],
    first_frame: torch.Tensor | None,
    cache_mode: str,
    checkpoint_dir: str | Path | None = None,
    video_shift: float = 7.0,
    audio_shift: float = 3.0,
    sampler_name: str = "euler",
    scheduler: str = "magi2_shifted",
    top_k: int = 8,
    attention_backend: str = "Default",
    ref_latents: dict | None = None,
    loras: list | None = None,
    guide_audio: torch.Tensor | None = None,
    profile: str = "",
) -> Path:
    h = hashlib.sha256()
    h.update(
        (
            f"{Path(model_path).name}|{width}x{height}|{seconds:g}|{fps:g}|{steps}|{seed}|{batch_n}|{cache_mode}"
            f"|vshift={float(video_shift):g}|ashift={float(audio_shift):g}"
            f"|sampler={sampler_name}|sched={scheduler}|topk={int(top_k)}|attn={attention_backend}"
        ).encode()
    )
    for t in prompt_texts:
        _hash_tensor(h, t)
    if first_frame is not None:
        _hash_tensor(h, first_frame)
    if guide_audio is not None:
        h.update(b"|guide_audio")
        _hash_tensor(h, guide_audio)
    for item in loras or []:
        if isinstance(item, dict) and item.get("skip_layers"):
            h.update(f"|skip={item['skip_layers']}".encode())
        if isinstance(item, dict) and (item.get("first_step", 1) != 1 or item.get("last_step")):
            h.update(f"|lsteps={item.get('first_step', 1)}-{item.get('last_step', 0)}".encode())
    if ref_latents:
        for rk in ("ref_audios", "ref_images", "ref_videos"):
            items = ref_latents.get(rk) or []
            h.update(f"|{rk}={len(items)}".encode())
            for rt in items:
                if torch.is_tensor(rt):
                    _hash_tensor(h, rt)
        h.update(f"|ap={list(ref_latents.get('audio_parents') or [])}".encode())
    if loras:
        for item in loras:
            if isinstance(item, dict):
                lpath = Path(str(item.get("path", ""))).name
                lstr = item.get("strength", item.get("scale", 1.0))
                h.update(f"|lora={lpath}:{float(lstr):g}".encode())
            else:
                h.update(f"|lora={item!r}".encode())
    if profile:  # steps made with another style must not be continued
        h.update(f"|profile={profile}".encode())
    base = Path(checkpoint_dir) if checkpoint_dir else _default_checkpoint_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base / f"magi2_ckpt_{h.hexdigest()[:16]}.pt"


def _save_step_checkpoint(
    path: Path,
    step_done: int,
    videos_cpu: list[torch.Tensor],
    audios_cpu: list[torch.Tensor],
    meta: dict,
    solvers=(),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = {
        "version": 1,
        "step_done": int(step_done),
        "videos": [v.detach().cpu().contiguous() for v in videos_cpu],
        "audios": [a.detach().cpu().contiguous() for a in audios_cpu],
        "meta": dict(meta),
    }
    if solvers:
        payload["unipc"] = [solver.state for solver in solvers]
    torch.save(payload, str(tmp))
    os.replace(str(tmp), str(path))


def _load_step_checkpoint(
    path: Path,
    expected_steps: int,
    batch_n: int,
    video_shape: tuple[int, ...],
    audio_shape: tuple[int, ...],
    solvers=(),
    device=None,
) -> tuple[int, list[torch.Tensor], list[torch.Tensor]] | None:
    if not path.is_file():
        return None
    try:
        payload = torch.load(str(path), map_location="cpu", weights_only=False)
        if not isinstance(payload, dict) or payload.get("version") != 1:
            return None
        step_done = int(payload.get("step_done", 0))
        meta = payload.get("meta", {}) or {}
        if int(meta.get("steps", -1)) != int(expected_steps) or int(meta.get("batch_n", -1)) != int(batch_n):
            return None
        if not (0 < step_done < int(expected_steps)):
            return None
        vids = payload.get("videos")
        auds = payload.get("audios")
        if not isinstance(vids, list) or not isinstance(auds, list) or len(vids) != batch_n or len(auds) != batch_n:
            return None
        if any(tuple(v.shape) != tuple(video_shape) for v in vids):
            return None
        if any(tuple(a.shape) != tuple(audio_shape) for a in auds):
            return None
        if solvers:
            states = payload.get("unipc", [])
            if len(states) != len(solvers):
                return None
            restored = [{k: v.to(device) if torch.is_tensor(v) else v for k, v in state.items()} for state in states]
            for solver, state in zip(solvers, restored):
                solver.state = state
        return step_done, vids, auds
    except Exception:
        return None


def _latent_preview_rgb(frame_chw: torch.Tensor) -> Image.Image:
    """Zero-VRAM deterministic latent-to-RGB fallback preview for [C, H, W] video latent."""
    f = frame_chw.detach().float().cpu()
    c, lh, lw = f.shape
    if c == 48:
        from .film import _colours, _size
        rgb = _colours(f[:, None])[0]
        height, width = _size(lh, lw)
        return Image.fromarray((rgb * 255).round().byte().numpy()).resize((width, height), Image.Resampling.BICUBIC)
    # Group channels into 3 balanced bands and normalize per-channel robustly (2nd..98th percentile)
    b1 = max(1, c // 3)
    b2 = max(b1 + 1, (2 * c) // 3)
    rgb = torch.stack([f[:b1].mean(dim=0), f[b1:b2].mean(dim=0), f[b2:].mean(dim=0)], dim=-1)
    lo = torch.quantile(rgb.reshape(-1, 3), 0.02, dim=0)
    hi = torch.quantile(rgb.reshape(-1, 3), 0.98, dim=0)
    rgb = ((rgb - lo) / (hi - lo).clamp(min=1e-5)).clamp(0.0, 1.0)
    arr = (rgb.numpy() * 255.0).round().astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    target_w = max(320, lw * 16)
    target_h = max(180, int(round(lh * (target_w / max(1, lw)))))
    return img.resize((target_w, target_h), Image.Resampling.BILINEAR)


def _render_step_preview(
    x0_video_chw: torch.Tensor,
    code_dir: Path,
    device: torch.device,
    step_num: int,
    out_dir: str | Path | None = None,
) -> Image.Image:
    """Send a standard Comfy preview without loading the full video VAE during sampling."""
    from .film import _sharp

    mid = x0_video_chw.shape[1] // 2
    img = None
    # Include a short lead-in for the causal tiny decoder, regardless of clip length.
    if device.type == "cuda" and torch.cuda.mem_get_info(device)[0] >= 1024**3:
        try:
            window = x0_video_chw[:, max(0, mid - 2):mid + 1].detach()
            frames = _sharp(window.to(device))
            if frames is not None:
                img = Image.fromarray((frames[-1] * 255).round().byte().numpy())
        except Exception as exc:
            print(f"[MAGI-2] Tiny preview unavailable, using latent RGB: {exc}", flush=True)
    if img is None:
        img = _latent_preview_rgb(x0_video_chw[:, mid])

    if out_dir is not None:
        try:
            pdir = Path(out_dir)
            pdir.mkdir(parents=True, exist_ok=True)
            img.save(str(pdir / f"magi2_preview_step{int(step_num):02d}.jpg"), format="JPEG", quality=90)
        except Exception:
            pass
    return img


def _render_batch_preview(
    x0_videos: list[torch.Tensor],
    seeds: list[int],
    code_dir: Path,
    device: torch.device,
    step_num: int,
    out_dir: str | Path | None = None,
) -> Image.Image:
    """Render all clips of a multi-clip batch into one labeled contact-sheet preview image."""
    if len(x0_videos) == 1:
        return _render_step_preview(x0_videos[0], code_dir, device, step_num, out_dir=out_dir)

    tiles: list[Image.Image] = []
    for idx, x0_v in enumerate(x0_videos):
        img = _render_step_preview(x0_v, code_dir, device, step_num)
        draw = ImageDraw.Draw(img)
        lbl = f"#{idx} s={seeds[idx]}"
        draw.rectangle((4, 4, 8 + len(lbl) * 7, 22), fill=(0, 0, 0))
        draw.text((8, 7), lbl, fill=(255, 255, 0))
        tiles.append(img)

    n_b = len(tiles)
    cols = math.ceil(math.sqrt(n_b))
    rows = math.ceil(n_b / cols)
    tw, th = tiles[0].size
    grid = Image.new("RGB", (cols * tw, rows * th), (16, 16, 16))
    for idx, tile in enumerate(tiles):
        if tile.size != (tw, th):
            tile = tile.resize((tw, th), Image.Resampling.BILINEAR)
        r_i, c_i = divmod(idx, cols)
        grid.paste(tile, (c_i * tw, r_i * th))

    if out_dir is not None:
        try:
            pdir = Path(out_dir)
            pdir.mkdir(parents=True, exist_ok=True)
            grid.save(str(pdir / f"magi2_preview_step{int(step_num):02d}.jpg"), format="JPEG", quality=90)
        except Exception:
            pass
    return grid


def _emit_preview(
    progress_cb: Callable | None,
    preview_cb: Callable | None,
    cur: int,
    total: int,
    preview: tuple,
) -> None:
    if preview_cb is not None:
        try:
            preview_cb(cur, total, preview)
        except Exception:
            pass
    if progress_cb is not None:
        try:
            progress_cb(cur, total, preview=preview)
        except TypeError:
            try:
                progress_cb(cur, total, preview)
            except TypeError:
                pass


def sample_latents(
    model_bundle: dict,
    cond: dict,
    width: int,
    height: int,
    seconds: float,
    fps: float,
    steps: int,
    top_k: int,
    seed: int,
    first_frame: torch.Tensor | None = None,
    progress_cb: Callable | None = None,
    cache_mode: str = "Off (Exact)",
    batch_size: int = 1,
    sampler_name: str = "euler",
    scheduler: str = "magi2_shifted",
    video_shift: float = 7.0,
    audio_shift: float = 3.0,
    sampler=None,
    sigmas=None,
    ref_latents: dict | None = None,
    attention_backend: str = "Default",
    save_resume_checkpoint: bool = False,
    preview_step: int = 0,
    checkpoint_dir: str | Path | None = None,
    preview_cb: Callable | None = None,
    spark_keep_percent: float = 30.0,
    guide_audio: dict | None = None,
    film_cb: Callable | None = None,
    show_simulations: bool = False,
    sim_cb: Callable | None = None,
    plan_cb: Callable | None = None,
    spark_warmup: str = "Flash H8",
    local_seconds: tuple[float, float, int] | None = None,
    small_steps: list[tuple[int, float]] | None = None,
    vae_path: str | Path | None = None,
    *,
    direct_read: DirectRead | None = None,
) -> dict:
    """Run joint video + stereo audio denoising with layer-streamed W4A8 MAGI-2.

    ``direct_read``: optional PreadSafetensors callback for direct reads of the main
    streaming model only. EntroPack, buffered reads and auxiliary models bypass it.
    ``guide_audio``: result of ``encode_guide_audio``; its latents stay clean, so the video follows that sound.
    ``film_cb(step, video_x0)``: called after every step with the clip as it looks so far, [C, T, H, W].
    ``plan_cb(dict)``: called once before the first step with the memory settings of this run.
    ``local_seconds``: (window, start of the video, steps in full size with full attention first), see ``local_attention``.
    ``small_steps``: [(number of first steps, scale), ...] to begin at a smaller size, see ``small_start``.
    ``vae_path``: the Wan 2.2 VAE that enlarges the video after these steps."""
    code_dir: Path = model_bundle["code_dir"]
    ensure_magi2_imports(code_dir)
    from .native.config import load_config
    from .native.transformer import Magi2Transformer
    from .native.sequence import References, Sequence
    from .native.sampling import denoise, latent_lengths, sample_noise

    device = get_device()
    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    swap: SwapConfig = model_bundle["swap"]
    vram_cache_gb, epb, tchunk, rec_tile = resolve_swap(swap, device)
    model_path: Path = model_bundle["model_path"]
    cfg = load_config(str(NATIVE_CONFIG))
    ec = cfg.evaluation_config

    T, A = latent_lengths(float(seconds), float(fps), ec.vae_stride[0])
    loras = for_size(model_bundle.get("loras"), width, height)
    guide = None if guide_audio is None else guide_audio["latents"][:A].float().to(device)
    G = 0 if guide is None else int(guide.shape[0])

    def _hold_audio(x: torch.Tensor) -> torch.Tensor:
        """The given sound stays as it is; the model makes only what comes after it."""
        return x if G == 0 else torch.cat([guide.to(x), x[G:]], dim=0)

    def _audio_time(t):
        """Noise level of every sound token: 0 for the given sound."""
        if G == 0:
            return float(t)
        levels = torch.full((A,), float(t), dtype=torch.float32, device=device)
        levels[:G] = 0.0
        return levels

    def _film(step: int, x0: torch.Tensor) -> None:
        if film_cb is None:
            return
        try:
            film_cb(step, x0)
        except Exception as exc:
            print(f"[MAGI2-W4A8] Moving preview failed at step {step} (non-fatal): {exc}", flush=True)

    if first_frame is not None and tuple(first_frame.shape[-2:]) != (height // ec.vae_stride[1], width // ec.vae_stride[2]):
        lh, lw = first_frame.shape[-2:]
        raise ValueError(
            f"First frame is {lw * ec.vae_stride[2]}x{lh * ec.vae_stride[1]}, sampler is {width}x{height}. "
            "Match width/height between Encode First Frame and Sampler."
        )

    from .samplers import build_video_sigmas, run_comfy_sampler

    sigmas_sched = build_video_sigmas(int(steps), scheduler=scheduler, video_shift=float(video_shift), sigmas_override=sigmas)
    eff_steps = max(1, int(sigmas_sched.numel()) - 1)
    from . import unipc_rf
    use_unipc = sampler is None and sampler_name in (unipc_rf.NAME, unipc_rf.SHIFTED)
    if use_unipc:
        if sigmas is not None or scheduler != "magi2_shifted":
            raise ValueError(f"{sampler_name} requires magi2_shifted. Disconnect SIGMAS.")
        if sampler_name == unipc_rf.SHIFTED:
            sigmas_sched, shifted_audio = unipc_rf.shifted_pair(eff_steps, video_shift, audio_shift, loras)
        else:
            sigmas_sched = unipc_rf.schedule(eff_steps, float(video_shift))
    use_official_euler = (
        sampler is None
        and sigmas is None
        and sampler_name == "euler"
        and scheduler == "magi2_shifted"
        and abs(float(video_shift) - float(ec.shift)) < 1e-6
        and abs(float(audio_shift) - float(ec.audio_shift)) < 1e-6
    )

    use_native = use_official_euler or use_unipc
    prompt_texts = list(cond.get("texts") or [cond["text"]])
    per_prompt_batch = max(1, int(batch_size))
    clip_prompt_idx = [u for u in range(len(prompt_texts)) for _ in range(per_prompt_batch)]
    batch_n = len(clip_prompt_idx)
    solvers = [unipc_rf.UniPC2() for _ in range(2 * batch_n)] if use_unipc else []

    def native_times():
        if use_unipc and sampler_name == unipc_rf.SHIFTED:
            return sigmas_sched, shifted_audio
        if use_unipc:
            from .samplers import coupled_audio_sigma
            audio = [coupled_audio_sigma(float(v), video_shift, audio_shift)[0] for v in sigmas_sched]
            return sigmas_sched, torch.tensor(audio, dtype=torch.float64)
        from .native.sampling import _shift
        times = lora_schedule(loras, eff_steps)
        return _shift(times, float(video_shift)), _shift(times, float(audio_shift))

    if batch_n > 16:
        raise ValueError(
            f"Total batch size (num_prompts={len(prompt_texts)} x batch_size={per_prompt_batch} = {batch_n}) exceeds 16."
        )
    if len(prompt_texts) > 1:
        print(
            f"[MAGI2-W4A8] Multi-prompt batch: {len(prompt_texts)} prompts x {per_prompt_batch} = {batch_n} clips "
            f"(seeds {int(seed)}..{int(seed) + batch_n - 1})",
            flush=True,
        )
    print(
        f"[MAGI2-W4A8] {width}x{height} @ {fps:g} fps, {seconds:g}s = {4 * T - 3} frames ({T} vid / {A} aud latents), "
        f"steps={eff_steps}, sampler={'custom' if sampler is not None else sampler_name}, "
        f"scheduler={'custom' if sigmas is not None else scheduler} (v_shift={video_shift:g}, a_shift={audio_shift:g}), "
        f"top_k={top_k}, seed={seed}, batch={batch_n}, prompts={len(prompt_texts)}, cache={cache_mode} | preset={swap.vram_preset} "
        f"(initial_cache={vram_cache_gb:.0f}G, ram_cache={swap.ram_cache_gb:.0f}G, epb={epb}, chunk={tchunk})",
        flush=True,
    )

    with torch.device("meta"):
        model = Magi2Transformer(cfg.arch_config)
    model.reset_buffers()

    total_layers = len(model.block.layers)
    ticks = [0]
    _sim_tel = None
    _sim_prev_t = [0.0]
    _sim_step_t0 = [0.0]

    from .entropack_ops import EntroPackMagi2Wrapper, is_entropack_dir

    from . import mhc_cache

    _is_ep = is_entropack_dir(model_path)
    profile = model_bundle.get("experts_profile")
    if profile is not None:
        from .entropack_dynamic import is_dynamic_entropack_dir
        from .experts_profile import expert_order

        if is_dynamic_entropack_dir(model_path):
            raise ValueError("Experts profiles do not work with a folder that mixes several EntroPack sizes. Choose one EntroPack model.")
        profile.order = expert_order(model_path)
    if _is_ep and cache_mode not in ("Off (Exact)", "mHC Cache"):
        print("[MAGI2-W4A8] Balanced, Fast and Turbo do not work with EntroPack models: this video is made in Exact mode", flush=True)
        cache_mode = "Off (Exact)"
    if cache_mode == "mHC Cache":
        mhc_cache.check_settings(_is_ep, use_native, eff_steps, batch_n, bool(small_steps), bool(loras), f"{sampler_name}, {scheduler}")
    if show_simulations and sim_cb is not None and not _is_ep:
        import time as _time
        from .entropack_telemetry import EntroPackTelemetry

        from . import advisor as _advisor
        _ram_tot_gb, _ram_avail_gb = _advisor._detect_ram()
        _ram_tot = int(round(_ram_tot_gb * (1024**3)))
        _ram_avail = int(round(_ram_avail_gb * (1024**3)))
        _v_free = 0
        _v_tot = 0
        _cc_i8 = False
        _dev_name = "GPU"
        if device.type == "cuda" and torch.cuda.is_available():
            _v_free, _v_tot = (int(x) for x in torch.cuda.mem_get_info(device))
            _p = torch.cuda.get_device_properties(device)
            _dev_name = _p.name
            _cc_i8 = (int(_p.major), int(_p.minor)) >= (8, 0)
        _est_b = 0
        try:
            mp = Path(model_path)
            if mp.is_file():
                _est_b = mp.stat().st_size
            elif mp.is_dir():
                _est_b = sum(f.stat().st_size for f in mp.glob("*.safetensors"))
        except OSError:
            pass
        _lbl = "QTIP 2-BIT" if "qtip" in str(model_path).lower() else ("W4A8" if "w4a8" in str(model_path).lower() else "MAGI-2")
        _sim_tel = EntroPackTelemetry(
            enabled=True,
            target_bpp=2.0 if "qtip" in str(model_path).lower() else 4.0,
            total_steps=eff_steps,
            total_layers=total_layers,
            moe_total_bytes=_est_b,
            model_name=Path(model_path).name,
            model_size_bytes=_est_b,
            ram_total_bytes=_ram_tot,
            ram_available_bytes=_ram_avail,
            vram_total_bytes=_v_tot,
            vram_free_bytes=_v_free,
            supports_int8_tc=_cc_i8,
            ping_pong_enabled=True,
            device_name=_dev_name,
            backend_label=_lbl,
            has_breakdown=False,
            sim_cb=sim_cb,
        )
        _sim_prev_t[0] = _time.perf_counter()

    def _on_layer(_idx: int, _tot: int) -> None:
        ticks[0] += 1
        if _sim_tel is not None:
            import time as _time

            _now = _time.perf_counter()
            _dt_ms = max(0.1, (_now - _sim_prev_t[0]) * 1000.0)
            _sim_prev_t[0] = _now
            _cur_step = (ticks[0] - 1) // total_layers + 1
            _cur_layer = (ticks[0] - 1) % total_layers
            if _cur_layer == 0:
                _sim_step_t0[0] = _now
                _sim_tel.begin_step(_cur_step)
            _sim_tel.record_layer(step_idx=_cur_step, layer_idx=_cur_layer, total_ms=_dt_ms)
            if _cur_layer == total_layers - 1:
                _sim_tel.end_step(max(_dt_ms, (_now - _sim_step_t0[0]) * 1000.0))
        if progress_cb is not None:
            progress_cb(ticks[0], eff_steps * total_layers)

    from . import kept_ram, pread_safetensors, w4a8_ops

    kept_ram.KEEP = bool(swap.keep_in_ram)
    w4a8_ops.LOCK_RAM = pread_safetensors.FILL_FIRST = kept_ram.KEEP and os.name != "nt"
    if not swap.keep_in_ram:
        kept_ram.drop()
    elif os.name == "nt" and not _is_ep:
        print("[MAGI2-W4A8] QTIP expert cache: pageable RAM, pinned transfer buffers only", flush=True)
    joined = batch_n > 1 and cache_mode == "Off (Exact)"  # all clips in one pass, see clips.py
    if _is_ep:
        wrapper = EntroPackMagi2Wrapper(
            model,
            model_path,
            device=device,
            ram_cache_gb=swap.ram_cache_gb,
            vram_cache_gb=vram_cache_gb,
            top_k_override=int(top_k),
            experts_per_batch=epb,
            token_chunk=tchunk,
            interrupt_cb=check_interrupted,
            layer_progress_cb=_on_layer,
            total_steps=eff_steps,
            loras=loras,
            show_simulations=bool(show_simulations),
            sim_cb=sim_cb,
            direct_io=swap.direct_io,
            entropack_compute=swap.entropack_compute,
        )
        if cache_mode == "mHC Cache":
            wrapper.stream_cache = mhc_cache.StreamCache(eff_steps)
    else:
        wrapper = StreamingMagi2Wrapper(
            model,
            model_path,
            device=device,
            ram_cache_gb=swap.ram_cache_gb,
            vram_cache_gb=vram_cache_gb,
            top_k_override=int(top_k),
            experts_per_batch=epb,
            token_chunk=tchunk,
            prefetch=swap.prefetch,
            fast_grouped_mm=swap.fast_grouped_mm,
            interrupt_cb=check_interrupted,
            layer_progress_cb=_on_layer,
            direct_io=swap.direct_io,
            direct_read=direct_read,
            cache_mode=cache_mode,
            total_steps=eff_steps,
            batch_size=1 if joined else batch_n,
            loras=loras,
            progressive_experts_dir=model_bundle.get("progressive_experts_dir"),
            progressive_bpw=model_bundle.get("progressive_bpw", "Off"),
        )
    wrapper.profile = profile

    from .attention import layout, local_parts, sparse_now
    refs_rows = [0]

    local, small_count = None, 0
    step_counter = [0]
    step_t0 = [time.time()]
    run_model = [model.forward]
    normal_forward = run_model[0]

    rescues = [0]
    run_clips = [None]  # JoinedClips, once the memory plan is known

    def _use_less_memory(error: Exception | None = None) -> bool:
        """The card is full: keep the finished steps and prepare to repeat only this one."""
        nonlocal cache_mode
        if device.type == "cuda":
            print(f"[MAGI2-W4A8] OOM before recovery: step={step_counter[0] + 1}, "
                  f"torch allocated/peak={torch.cuda.memory_allocated(device) / 2**30:.2f}/"
                  f"{torch.cuda.max_memory_allocated(device) / 2**30:.2f} GiB, "
                  f"reserved/peak={torch.cuda.memory_reserved(device) / 2**30:.2f}/"
                  f"{torch.cuda.max_memory_reserved(device) / 2**30:.2f} GiB", flush=True)
        if swap.vram_preset == "Manual" or (batch_n != 1 and not joined) or rescues[0] == 2:
            return False
        if error is not None:
            print(f"[MAGI2-W4A8] {str(error).splitlines()[0]}", flush=True)
        had_copy = _is_ep and wrapper.stream_cache is not None
        if had_copy:
            wrapper.stream_cache, cache_mode = None, "Off (Exact)"
            print("[MAGI2-W4A8] mHC Cache is off for the rest of this video: its copy does not fit on the card", flush=True)
        had_cache = (_is_ep or dynamic_cache) and wrapper.vram_cache_bytes > 0
        wrapper.free_card()
        if had_cache:  # often enough, and working memory in RAM costs 10 s and more in every step
            gc.collect()
            torch.cuda.empty_cache()
            print(f"[MAGI2-W4A8] The card is full. Step {step_counter[0] + 1} starts again without model parts on the card; the finished steps are kept", flush=True)
            return True
        if had_copy:
            gc.collect()
            torch.cuda.empty_cache()
            return True
        rescues[0] += 1
        if rescues[0] == 1 and joined:
            run_clips[0].keep_state_on(None)
        elif rescues[0] == 1 and cache_mode == "Off (Exact)":
            run_model[0] = long_video.enable(model)  # nothing new if the video already works this way
        else:
            wrapper.set_part_sizes(16, 512)
        gc.collect()
        if device.type == "cuda":
            torch.cuda.empty_cache()
        print(f"[MAGI2-W4A8] The card is full. Step {step_counter[0] + 1} starts again with less memory; the finished steps are kept", flush=True)
        return True

    def _timed_forward(*args, **kwargs):
        check_interrupted()
        t_s = time.time()
        sparse = attention_backend == "Similar" and step_counter[0] >= steps // 2
        sparse_now.set(sparse)
        if small_count:  # the rows of the video in this step's size
            size = step_seqs[step_grids[min(step_counter[0], len(step_grids) - 1)]]
            layout.set((size.V, refs_rows[0]))
        if local is not None:  # the first steps decide what is in the picture: there the whole video has to agree
            local_parts.set(None if sparse or step_counter[0] < small_count + local_seconds[2] else local)
        out = None
        step_ticks = ticks[0]
        while out is None:
            try:
                out = run_model[0](*args, **kwargs)
            except RuntimeError as exc:
                if not _sampling_oom(exc) or not _use_less_memory(exc):
                    raise
                ticks[0] = step_ticks
        step_counter[0] += 1
        print(f"[MAGI2-W4A8] Step {step_counter[0]:02d}/{steps:02d} in {time.time() - t_s:.1f}s | {mem_str(device)}", flush=True)
        return out

    def _forward_clips(hiddens, ropes, ctxs):
        sparse_now.set(attention_backend == "Similar" and wrapper._step_idx >= steps // 2)
        if not joined:
            return wrapper.run_batched_step(hiddens, ropes, ctxs)
        out = None
        while out is None:
            try:
                out = run_clips[0](hiddens, ropes, ctxs)
            except RuntimeError as exc:
                if not _sampling_oom(exc) or not _use_less_memory(exc):
                    raise
        return out

    model.forward = _timed_forward

    grid = (T, height // ec.vae_stride[1], width // ec.vae_stride[2])
    if ref_latents is not None:
        refs_obj = References(
            audios=[t.to(device) for t in ref_latents.get("ref_audios", [])],
            images=[t.to(device) for t in ref_latents.get("ref_images", [])],
            videos=[t.to(device) for t in ref_latents.get("ref_videos", [])],
            audio_parents=list(ref_latents.get("audio_parents", [])),
        )
    else:
        refs_obj = References(audios=[], images=[], videos=[], audio_parents=[])
    seqs_unique = [
        Sequence(
            ec.data_proxy_config,
            grid=grid,
            fps=float(fps),
            stride=ec.vae_stride[0],
            audio_len=A,
            text=t.to(device),
            refs=refs_obj,
            device=device,
        )
        for t in prompt_texts
    ]
    clip_seqs = [seqs_unique[u] for u in clip_prompt_idx]
    step_grids, step_seqs = [], {}
    if small_steps:
        from . import small_start

        step_grids = small_start.grids(grid, small_steps, eff_steps)
        small_count = sum(g != grid for g in step_grids)
    if small_count:
        if not use_native or batch_n > 1:
            raise ValueError("Grow works with euler or UniPC2 BH2, scheduler magi2_shifted, the default shifts, one prompt and batch_size 1.")
        save_resume_checkpoint = False
        for g in dict.fromkeys(step_grids):
            step_seqs[g] = clip_seqs[0] if g == grid else Sequence(
                ec.data_proxy_config, grid=g, fps=float(fps) * (0.5 if g[0] != grid[0] else 1.0), stride=ec.vae_stride[0], audio_len=A,
                text=prompt_texts[0].to(device), refs=refs_obj, device=device)
        print("[MAGI2-W4A8] Small start: " + ", ".join(
            f"{step_grids.count(g)} step(s) at {g[2] * ec.vae_stride[2]}x{g[1] * ec.vae_stride[1]}" for g in step_seqs), flush=True)
        if vae_path is None:
            print("[MAGI2-W4A8] Small start: Wan2.2_VAE.pth is not in models/vae. Without it, latent bicubic resizing "
                  "can cause double-exposure ghosting (amplified by the Refiner). "
                  "Download: hf download Wan-AI/Wan2.2-TI2V-5B Wan2.2_VAE.pth --local-dir models/vae", flush=True)

    def _enlarged(clean: torch.Tensor, frames: int, height: int, width: int, t: float) -> torch.Tensor:
        t_s = time.time()
        # Almost pure noise comes on top: the blocks that a direct enlargement leaves are not visible under it.
        by_picture = vae_path is not None and (t < 0.95 or frames != clean.shape[1])
        for attempt in range(2 if by_picture else 0):
            try:
                out = small_start.enlarge_picture(clean, height, width, vae_path, ec.vae_stride[1], frames)
                print(f"[MAGI2-W4A8] Enlarged to {width * ec.vae_stride[2]}x{height * ec.vae_stride[1]} in {time.time() - t_s:.1f}s", flush=True)
                return out
            except torch.cuda.OutOfMemoryError:
                if attempt == 0:
                    wrapper.free_card()
                gc.collect()
                torch.cuda.empty_cache()
        return small_start.resize(small_start.retime(clean, frames), height, width)

    seq_lens = [s.valid for s in seqs_unique]
    tok_desc = str(seq_lens[0]) if len(set(seq_lens)) == 1 else f"{min(seq_lens)}-{max(seq_lens)} (var)"
    print(f"[MAGI2-W4A8] Denoising {tok_desc} tokens (batch={batch_n}, prompts={len(seqs_unique)}) ...", flush=True)
    _tel_obj = wrapper.telemetry if _is_ep else _sim_tel
    if _is_ep:
        wrapper.reader.long_video = max(seq_lens) > 60000
    if _tel_obj is not None:
        _attn_str = str(attention_backend)
        if _attn_str == "Spark":
            _attn_str = f"Spark {float(spark_keep_percent):g}% ({spark_warmup})"
        elif _attn_str == "Similar":
            _attn_str = f"Similar {float(spark_keep_percent):g}%"
        _lora_str = ", ".join(
            f"{Path(item['path']).stem} ({float(item.get('strength', 1.0)):g})"
            for item in (loras or [])
            if isinstance(item, dict) and item.get("path") and float(item.get("strength", 1.0)) != 0.0
        )
        _grow_str = f"{len(small_steps) + 1} sizes" if small_steps else ""
        _tel_obj.attention = _attn_str
        _tel_obj.tokens = int(max(seq_lens))
        _tel_obj.sampler_name = str(sampler_name)
        _tel_obj.speed_mode = "Exact" if cache_mode == "Off (Exact)" else str(cache_mode)
        _tel_obj.lora_summary = _lora_str
        _tel_obj.profile_summary = "" if profile is None else profile.summary()
        _tel_obj.grow_summary = _grow_str
    auto = swap.vram_preset != "Manual"
    if local_seconds is not None:
        if batch_n > 1 or cache_mode != "Off (Exact)" or device.type != "cuda":
            raise ValueError("Long Video needs an NVIDIA card, speed_mode Exact, one prompt and batch_size 1.")
        from . import local_attention

        near, start = (max(1, round(s * float(fps) / ec.vae_stride[0])) if s > 0 else 0 for s in local_seconds[:2])
        seq = clip_seqs[0]
        local = local_attention.plan(T, seq.V // T, seq.A, seq.valid, near, start)
        print("[MAGI2-W4A8] Long video: " + (f"every part looks at {local_seconds[0]:g} s around it and the first {local_seconds[1]:g} s, after {local_seconds[2]} full-size step(s) with the whole video"
              if local else f"{seconds:g} s fit in one attention window"), flush=True)
    if device.type == "cuda":
        free_gb = card_memory.free_gb(device)
        card_memory.set_limit(device, free_gb - 0.7)
    if cache_mode == "mHC Cache" and device.type == "cuda":
        tokens = max(seq_lens)
        if not mhc_cache.fits(tokens, memory_needed(tokens), free_gb):
            # A full card does not always stop with an error: under Windows it goes on in RAM until the computer hangs.
            cache_mode, wrapper.stream_cache = "Off (Exact)", None
            print(f"[MAGI2-W4A8] mHC Cache is off for this video: its copy needs {mhc_cache.copy_gb(tokens):.0f} GB more on the card, and together "
                  f"that is {memory_needed(tokens) + mhc_cache.copy_gb(tokens):.0f} of {free_gb:.0f} GB free. The video is made without it (Exact). "
                  "For the cache choose a smaller or shorter video, or fewer fps.", flush=True)
    dynamic_cache = False
    if joined:
        from .clips import JoinedClips

        tokens = sum(seq.total for seq in clip_seqs)
        state_gb = tokens * 24576 * 2 / 2**30
        needed = long_video.needed_gb(tokens) + state_gb + 2.0
        on_card = device.type == "cuda" and needed <= free_gb
        run_clips[0] = JoinedClips(model, device, device if on_card else None)
        if not on_card:
            wrapper.keep_ram_free(tokens * 24576 * 2)
        # EntroPack unpacks 64 whole experts at a time, two parts under way. A full card is several times slower.
        spare = 3.0 + (2.5 if _is_ep else 0.0) + (1.0 if profile is not None else 0.0)
        fitting = min(vram_cache_gb, max(0.0, free_gb - needed - spare)) if on_card else 0.0
        if auto and device.type == "cuda" and fitting < vram_cache_gb:
            wrapper.set_vram_cache_gb(fitting)
            vram_cache_gb = fitting
        print(f"[MAGI2-W4A8] {batch_n} clips in one pass, {tokens} tokens" + ("" if on_card else f", {state_gb:.0f} GB of working memory in RAM"), flush=True)
    elif auto and device.type == "cuda":
        tokens = max(seq_lens)
        if cache_mode == "mHC Cache":
            free_gb -= mhc_cache.copy_gb(tokens)
        fitting = cache_that_fits(vram_cache_gb, free_gb, tokens, batch_n)
        in_ram = batch_n == 1 and cache_mode == "Off (Exact)" and (memory_needed(tokens) > free_gb or local is not None)
        on_card = False
        state_gb = 0.0
        ep_extra = (3.5 if _is_ep else 0.0) + (1.0 if profile is not None else 0.0)
        if in_ram:
            state_gb = tokens * 24576 * 2 / 2**30
            on_card = long_video.needed_gb(tokens) + state_gb + 2.0 + ep_extra <= free_gb
            run_model[0] = long_video.enable(model, device if on_card else None)
            # the common weights of all layers are waited for in every step, so they get the room that is left
            fitting = min(vram_cache_gb, max(0.0, free_gb - long_video.needed_gb(tokens) - state_gb - 4.0 - ep_extra)) if on_card else 0.0
            if not on_card:
                wrapper.keep_ram_free(tokens * 24576 * 2)
            epb, tchunk = min(epb, 64), 4096  # there is room now, and small parts would be slow
            wrapper.set_part_sizes(epb, tchunk)
            print("[MAGI2-W4A8] Long video: computed in parts" + ("" if on_card else f", and {state_gb:.0f} GB of working memory go to RAM. It fits, but every step takes longer"), flush=True)
        elif (swap.vram_preset == "Auto (Detect GPU)" and not _is_ep and batch_n == 1
              and cache_mode == "Off (Exact)" and free_gb >= 14.0 and wrapper.supports_dynamic_cache()):
            # At this point the complete sequence (including references) is known. The GPU tier
            # still selects kernel and tile sizes, but its fixed cache cap wastes room between tiers.
            dynamic_cache = True
            mm = _get_comfy_mm()
            reserve = max(2.5 if os.name == "nt" else 1.5, getattr(mm, "extra_reserved_memory", lambda: 0)() / 2**30)
            if profile is not None:
                reserve += 1.0
            # card_memory includes this process's allocator pool. Only recycle the unused part.
            available = max(0.0, free_gb - torch.cuda.memory_allocated(device) / 2**30)
            work = memory_needed(tokens)
            fitting = min(78.0, max(0.0, available - work - reserve))
            print(f"[MAGI2-W4A8] Auto cache: available={available:.2f} GiB, compute={work:.2f} GiB, "
                  f"reserve={reserve:.2f} GiB, weights={fitting:.2f} GiB", flush=True)
        if _is_ep:  # EntroPack unpacks 64 whole experts at a time, two parts under way
            base_vram = (long_video.needed_gb(tokens) + (state_gb if on_card else 0.0)) if in_ram else memory_needed(tokens)
            prof_extra = 1.0 if profile is not None else 0.0
            # Leave extra headroom for cudaMallocAsync pool fragmentation and variable-size per-expert slabs.
            ep_margin = 7.5 + prof_extra + (3.0 if on_card else 0.0)
            fitting = max(0.0, min(fitting, float(int(free_gb - base_vram - ep_margin))))
            if in_ram and fitting < 4.0:
                fitting = 0.0  # <4 GiB cache on a ~200 GB model saves <2% I/O while risking Step-2 OOM/trimming
        needed = long_video.needed_gb(tokens) if in_ram else memory_needed(tokens, batch_n)
        if needed > free_gb:
            print(
                f"[MAGI2-W4A8] WARNING: this video needs about {needed:.0f} GB on the card and "
                f"{free_gb:.0f} GB are free. At {width}x{height}, about {longest_seconds(free_gb, width, height, fps, batch_n):g} "
                "seconds fit. If it stops with an out of memory error, choose a shorter or smaller video.", flush=True)
        if dynamic_cache:
            wrapper.set_vram_cache_gb(fitting, prefer_resident_experts=True)
            vram_cache_gb = fitting
        elif fitting < vram_cache_gb:
            print(f"[MAGI2-W4A8] This size needs more memory: vram_cache {vram_cache_gb:.0f}G -> {fitting:.0f}G", flush=True)
            wrapper.set_vram_cache_gb(fitting)
            vram_cache_gb = fitting
        if not in_ram and free_gb - memory_needed(tokens, batch_n) < 2.5 and epb > 16:
            epb, tchunk = 16, min(tchunk, 512)  # a tight fit: smaller parts at a time, the same result
            wrapper.set_part_sizes(epb, tchunk)
            print(f"[MAGI2-W4A8] Tight fit: {epb} experts at a time", flush=True)
    if local is not None and run_model[0] is normal_forward:
        run_model[0] = long_video.enable(model, device)
    if device.type == "cuda":
        print(f"[MAGI2-W4A8] Sampling plan: longest clip={max(seq_lens)} tokens, "
              f"weight cache budget={vram_cache_gb:.2f} GiB VRAM / {wrapper.ram_cache_bytes / 2**30:.2f} GiB RAM, "
              f"experts per batch={epb}, chunk={tchunk}", flush=True)
    if plan_cb is not None:
        plan_cb({"auto": auto, "vram_cache_gb": round(float(vram_cache_gb), 1), "ram_cache_gb": round(wrapper.ram_cache_bytes / 2**30, 1),
                 "experts_per_batch": int(epb), "token_chunk": int(tchunk)})
    from .attention import backend, spark_keep, step_backend
    sparse_token = sparse_now.set(True)
    local_token = local_parts.set(local)
    attention_token = backend.set(attention_backend)
    spark_token = spark_keep.set(float(spark_keep_percent) / 100)
    attention_label = attention_backend
    if attention_backend == "Spark":
        attention_label = f"Spark (keep {float(spark_keep_percent):g}%, first 20% {spark_warmup})"
    elif attention_backend == "Similar":
        attention_label = f"Similar (keep {float(spark_keep_percent):g}%)"
    seq0 = clip_seqs[0]
    refs_rows[0] = seq0.valid - seq0.V - seq0.A - prompt_texts[clip_prompt_idx[0]].shape[0]
    layout_token = layout.set((seq0.V, refs_rows[0]))
    ckpt_path: Path | None = None
    if save_resume_checkpoint and use_native:
        ckpt_path = _make_checkpoint_path(
            model_path, width, height, seconds, fps, eff_steps, seed, batch_n,
            prompt_texts, first_frame, cache_mode, checkpoint_dir=checkpoint_dir,
            video_shift=float(video_shift), audio_shift=float(audio_shift),
            sampler_name=sampler_name, scheduler=scheduler, top_k=int(top_k),
            attention_backend=attention_label, ref_latents=ref_latents,
            loras=loras, guide_audio=guide, profile=getattr(profile, "label", ""),
        )
    preview_out_dir: Path | None = Path(checkpoint_dir) if checkpoint_dir else (ckpt_path.parent if ckpt_path is not None else None)
    try:
        print(f"[MAGI2-W4A8] Attention: {attention_label}", flush=True)
        if use_native and batch_n == 1:
            video_ts, audio_ts = native_times()
            ff_dev = None if first_frame is None else first_frame.to(device)

            def _hold_single(x: torch.Tensor) -> torch.Tensor:
                if ff_dev is None:
                    return x
                first = small_start.resize(ff_dev, *x.shape[-2:]) if small_count else ff_dev
                return torch.cat([first.to(x), x[:, 1:]], dim=1)

            video_lat = sample_noise((1, ec.z_dim, *grid), seed=int(seed), stream="base_video", device=device)[0]
            audio_lat = sample_noise((1, A, 64), seed=int(seed), stream="base_audio", device=device)[0]
            if small_count:
                video_lat = sample_noise((1, ec.z_dim, *step_grids[0]), seed=int(seed), stream="base_video", device=device)[0]
            start_step = 0
            if ckpt_path is not None:
                loaded = _load_step_checkpoint(ckpt_path, eff_steps, 1, tuple(video_lat.shape), tuple(audio_lat.shape), solvers, device)
                if loaded is not None:
                    start_step, l_vids, l_auds = loaded
                    video_lat = l_vids[0].to(device)
                    audio_lat = l_auds[0].to(device)
                    wrapper._step_idx = start_step
                    ticks[0] = start_step * total_layers
                    step_counter[0] = start_step
                    print(f"[MAGI2-W4A8] Resuming from checkpoint at step {start_step + 1}/{eff_steps} ({ckpt_path.name})", flush=True)

            for i in range(start_step, eff_steps):
                check_interrupted()
                backend.set(step_backend(attention_backend, spark_warmup, sigmas_sched, step=i))
                video_lat = _hold_single(video_lat)
                audio_lat = _hold_audio(audio_lat)
                video_t = video_ts[i].repeat(step_grids[i][0] if small_count else T)
                if ff_dev is not None:
                    video_t[0] = 0
                v_video, v_audio = (step_seqs[step_grids[i]] if small_count else clip_seqs[0]).forward(model, video_lat, video_t, audio_lat, audio_t=_audio_time(audio_ts[i]))
                if film_cb is not None:
                    _film(i + 1, _hold_single(video_lat - v_video * video_ts[i].to(video_lat.device)))
                if int(preview_step) > 0 and (
                    i + 1 == int(preview_step)
                    or (i + 1 > int(preview_step) and (i + 1 - int(preview_step)) % 2 == 0)
                ):
                    try:
                        x0_hat = _hold_single(video_lat - v_video * video_ts[i].to(video_lat.device))
                        p_img = _render_step_preview(x0_hat, code_dir, device, i + 1, out_dir=preview_out_dir)
                        _emit_preview(progress_cb, preview_cb, ticks[0], eff_steps * total_layers, ("JPEG", p_img, 512))
                        print(f"[MAGI2-W4A8] Preview rendered at step {i + 1:02d}/{eff_steps:02d}", flush=True)
                    except Exception as exc:
                        print(f"[MAGI2-W4A8] Preview failed at step {i + 1:02d} (non-fatal): {exc}", flush=True)
                if small_count and i + 1 < eff_steps and step_grids[i + 1] != step_grids[i]:
                    size = step_grids[i + 1]
                    clean = _enlarged(_hold_single(video_lat - v_video * video_ts[i].to(video_lat.device)), *size, float(video_ts[i + 1]))
                    noise = sample_noise((1, ec.z_dim, *size), seed=int(seed), stream="base_video", device=device)[0]
                    video_lat = small_start.add_noise(clean, noise, float(video_ts[i + 1]))
                    del clean, noise
                    if use_unipc:
                        for solver in solvers:
                            solver.reset()
                elif use_unipc:
                    video_lat = solvers[0].advance(video_lat, v_video, video_ts[i], video_ts[i + 1])
                else:
                    video_lat = video_lat - v_video * (video_ts[i] - video_ts[i + 1]).to(video_lat.device)
                video_lat = _hold_single(video_lat)
                if use_unipc:
                    audio_lat = _hold_audio(solvers[1].advance(audio_lat, v_audio, audio_ts[i], audio_ts[i + 1]))
                else:
                    audio_lat = _hold_audio(audio_lat - v_audio * (audio_ts[i] - audio_ts[i + 1]).to(audio_lat.device))
                print(f"[magi2] step {i + 1}/{eff_steps}", flush=True)
                if ckpt_path is not None:
                    _save_step_checkpoint(
                        ckpt_path,
                        i + 1,
                        [video_lat],
                        [audio_lat],
                        {"steps": eff_steps, "batch_n": 1, "seed": int(seed), "width": int(width), "height": int(height)},
                        solvers,
                    )
            if ckpt_path is not None:
                ckpt_path.unlink(missing_ok=True)
            video_cpus = [video_lat.detach().cpu()]
            audio_cpus = [audio_lat.detach().cpu()]
        elif not use_native:
            # Native ComfyUI SAMPLER & SIGMAS path (supports batch_size=1..16 + multi-prompt + all samplers!)
            from .native.transformer import ForwardContext, TEXT
            from .native.sequence import sinusoidal_embedding_1d, tokens

            ff_dev = None if first_frame is None else first_frame.to(device)
            videos = [
                sample_noise((1, ec.z_dim, *grid), seed=int(seed) + b, stream="base_video", device=device)[0]
                for b in range(batch_n)
            ]
            audios = [
                sample_noise((1, A, 64), seed=int(seed) + b, stream="base_audio", device=device)[0]
                for b in range(batch_n)
            ]
            if batch_n > 1:
                ropes_u = [model.pre_adapter.rope(s.coords) for s in seqs_unique]
                ctxs_u = [ForwardContext(s.modality, s.valid) for s in seqs_unique]
                trows_u = [s.text[: int((s.modality == TEXT).sum())] for s in seqs_unique]
                ropes = [ropes_u[u] for u in clip_prompt_idx]
                ctxs = [ctxs_u[u] for u in clip_prompt_idx]
                text_rows_list = [trows_u[u] for u in clip_prompt_idx]
            else:
                ropes_u = ctxs_u = trows_u = ropes = ctxs = text_rows_list = None
            t_grid, h_grid, w_grid = clip_seqs[0].grid
            nfe_counter = [0]

            def _eval_vel(v_list: list[torch.Tensor], sigma_v: float, a_list: list[torch.Tensor], sigma_a: float):
                check_interrupted()
                backend.set(step_backend(attention_backend, spark_warmup, sigmas_sched, sigma=sigma_v))
                t_s = time.time()
                video_t = torch.full((T,), float(sigma_v), dtype=torch.float32, device=device)
                if ff_dev is not None:
                    video_t[0] = 0.0
                if batch_n == 1:
                    vv, av = clip_seqs[0].forward(model, v_list[0], video_t, a_list[0], audio_t=_audio_time(sigma_a))
                    nfe_counter[0] += 1
                    return [vv], [av]

                hiddens_cpu: list[torch.Tensor] = []
                pin_ok = device.type == "cuda"
                tf_cache: dict[int, torch.Tensor] = {}
                for b in range(batch_n):
                    u = clip_prompt_idx[b]
                    seq_b = clip_seqs[b]
                    if u not in tf_cache:
                        raw_t = torch.zeros(seq_b.total, device=device)
                        raw_t[: seq_b.V] = video_t.repeat_interleave(seq_b.V // video_t.numel())
                        if seq_b.A:
                            raw_t[seq_b.V : seq_b.V + seq_b.A] = _audio_time(sigma_a)
                        tf_u = sinusoidal_embedding_1d(ec.data_proxy_config.time_channel_dim, raw_t)
                        tf_u[seq_b.valid :] = 0
                        tf_cache[u] = tf_u
                    time_features = tf_cache[u]
                    x_b = seq_b.static_x.clone()
                    x_b[: seq_b.V, : v_list[b].shape[0]] = tokens(v_list[b]).float()
                    if seq_b.A:
                        x_b[seq_b.V : seq_b.V + seq_b.A, : a_list[b].shape[1]] = a_list[b].float()
                    hid_b = model.pre_adapter(x_b, text_rows_list[b], seq_b.modality)
                    hid_b[:, : time_features.shape[-1]] = time_features.to(hid_b.dtype)
                    hp = hid_b[ctxs[b].perm]
                    hb_cpu = torch.empty(hp.shape, dtype=hp.dtype, device="cpu", pin_memory=pin_ok)
                    hb_cpu.copy_(hp, non_blocking=pin_ok)
                    hiddens_cpu.append(hb_cpu)
                    del x_b, hid_b, hp
                del tf_cache
                if pin_ok:
                    torch.cuda.current_stream(device).synchronize()

                hiddens_cpu = _forward_clips(hiddens_cpu, ropes, ctxs)
                vv_out: list[torch.Tensor] = []
                av_out: list[torch.Tensor] = []
                for b in range(batch_n):
                    seq_b = clip_seqs[b]
                    hid_b = hiddens_cpu[b].to(device)[ctxs[b].inv_perm]
                    out_b = model.post_adapter(hid_b, seq_b.modality)
                    vv_out.append(out_b[: seq_b.V, : v_list[b].shape[0]].reshape(t_grid, h_grid, w_grid, -1).permute(3, 0, 1, 2))
                    av_out.append(out_b[seq_b.V : seq_b.V + seq_b.A])
                    del hid_b, out_b
                del hiddens_cpu
                nfe_counter[0] += 1
                dt = time.time() - t_s
                print(
                    f"[MAGI2-W4A8] NFE {nfe_counter[0]:02d} ({batch_n} clips, sigma={sigma_v:.4f}) in {dt:.1f}s "
                    f"({dt / batch_n:.1f}s/clip) | {mem_str(device)}",
                    flush=True,
                )
                return vv_out, av_out

            out_vids, out_auds = run_comfy_sampler(
                eval_velocity_fn=_eval_vel,
                videos=videos,
                audios=audios,
                sigmas=sigmas_sched,
                video_shift=float(video_shift),
                audio_shift=float(audio_shift),
                first_frame=ff_dev,
                guide_audio=guide,
                film_cb=_film if film_cb is not None else None,
                sampler_name=sampler_name,
                sampler_override=sampler,
                seed=int(seed),
                device=device,
            )
            video_cpus = [v.detach().cpu() for v in out_vids]
            audio_cpus = [a.detach().cpu() for a in out_auds]
            del videos, audios, out_vids, out_auds, ropes_u, ctxs_u, trows_u, ropes, ctxs, text_rows_list
        else:
            from .native.transformer import ForwardContext, TEXT
            from .native.sequence import sinusoidal_embedding_1d, tokens
            video_ts, audio_ts = native_times()
            ff_dev = None if first_frame is None else first_frame.to(device)

            def _hold(x: torch.Tensor) -> torch.Tensor:
                return x if ff_dev is None else torch.cat([ff_dev.to(x), x[:, 1:]], dim=1)

            videos = [
                _hold(sample_noise((1, ec.z_dim, *grid), seed=int(seed) + b, stream="base_video", device=device)[0])
                for b in range(batch_n)
            ]
            audios = [
                sample_noise((1, A, 64), seed=int(seed) + b, stream="base_audio", device=device)[0]
                for b in range(batch_n)
            ]
            ropes_u = [model.pre_adapter.rope(s.coords) for s in seqs_unique]
            ctxs_u = [ForwardContext(s.modality, s.valid) for s in seqs_unique]
            trows_u = [s.text[: int((s.modality == TEXT).sum())] for s in seqs_unique]
            ropes = [ropes_u[u] for u in clip_prompt_idx]
            ctxs = [ctxs_u[u] for u in clip_prompt_idx]
            text_rows_list = [trows_u[u] for u in clip_prompt_idx]
            audios = [_hold_audio(a) for a in audios]
            t_grid, h_grid, w_grid = clip_seqs[0].grid
            start_step = 0
            if ckpt_path is not None:
                loaded = _load_step_checkpoint(ckpt_path, int(steps), batch_n, tuple(videos[0].shape), tuple(audios[0].shape), solvers, device)
                if loaded is not None:
                    start_step, l_vids, l_auds = loaded
                    videos = [v.to(device) for v in l_vids]
                    audios = [a.to(device) for a in l_auds]
                    wrapper._step_idx = start_step
                    ticks[0] = start_step * total_layers
                    print(f"[MAGI2-W4A8] Resuming batched run from checkpoint at step {start_step + 1}/{steps} ({ckpt_path.name})", flush=True)

            clean = getattr(profile, "clean", None)  # videos an experts profile learns from
            if clean is not None:
                if len(clean) != batch_n or any(c.shape != v.shape for c, v in zip(clean, videos)):
                    raise ValueError(f"The videos do not fit this run: {[tuple(c.shape) for c in clean]} for {batch_n} x {tuple(videos[0].shape)}.")
                from .small_start import add_noise

                clean, half = [c.to(videos[0]) for c in clean], batch_n // 2
                # Both looks of a scene get the same noise: what is left to measure is the look.
                noises = [videos[k % half] if batch_n == 2 * half else videos[k] for k in range(batch_n)]

            for i in range(start_step, int(steps)):
                check_interrupted()
                backend.set(step_backend(attention_backend, spark_warmup, sigmas_sched, step=i))
                t_s = time.time()
                if clean is not None:  # the model only looks at them: every step starts from the video itself, with its noise
                    videos = [add_noise(c, n, float(video_ts[i])) for c, n in zip(clean, noises)]
                video_t = video_ts[i].repeat(T)
                if ff_dev is not None:
                    video_t[0] = 0
                vt_dev = video_t.float().to(device)

                # Build all B pre-adapter hidden states in pinned CPU RAM (29x faster D2H/H2D!)
                pin_ok = device.type == "cuda"
                hiddens_cpu: list[torch.Tensor] = []
                tf_cache: dict[int, torch.Tensor] = {}
                for b in range(batch_n):
                    u = clip_prompt_idx[b]
                    seq_b = clip_seqs[b]
                    if u not in tf_cache:
                        raw_t = torch.zeros(seq_b.total, device=device)
                        raw_t[: seq_b.V] = vt_dev.repeat_interleave(seq_b.V // vt_dev.numel())
                        if seq_b.A:
                            raw_t[seq_b.V : seq_b.V + seq_b.A] = _audio_time(audio_ts[i])
                        tf_u = sinusoidal_embedding_1d(ec.data_proxy_config.time_channel_dim, raw_t)
                        tf_u[seq_b.valid :] = 0
                        tf_cache[u] = tf_u
                    time_features = tf_cache[u]
                    x_b = seq_b.static_x.clone()
                    x_b[: seq_b.V, : videos[b].shape[0]] = tokens(videos[b]).float()
                    if seq_b.A:
                        x_b[seq_b.V : seq_b.V + seq_b.A, : audios[b].shape[1]] = audios[b].float()
                    hid_b = model.pre_adapter(x_b, text_rows_list[b], seq_b.modality)
                    hid_b[:, : time_features.shape[-1]] = time_features.to(hid_b.dtype)
                    hp = hid_b[ctxs[b].perm]
                    hb_cpu = torch.empty(hp.shape, dtype=hp.dtype, device="cpu", pin_memory=pin_ok)
                    hb_cpu.copy_(hp, non_blocking=pin_ok)
                    hiddens_cpu.append(hb_cpu)
                    del x_b, hid_b, hp
                del tf_cache
                if pin_ok:
                    torch.cuda.current_stream(device).synchronize()

                # Run ALL B clips through every layer loading each layer/head from SSD ONCE!
                hiddens_cpu = _forward_clips(hiddens_cpu, ropes, ctxs)

                # Post-adapter and native sampler update per clip
                dv = (video_ts[i] - video_ts[i + 1]).to(device)
                da = (audio_ts[i] - audio_ts[i + 1]).to(device)
                want_preview = int(preview_step) > 0 and (
                    i + 1 == int(preview_step)
                    or (i + 1 > int(preview_step) and (i + 1 - int(preview_step)) % 2 == 0)
                )
                x0_hats: list[torch.Tensor] = []
                for b in range(batch_n):
                    seq_b = clip_seqs[b]
                    hid_b = hiddens_cpu[b].to(device)[ctxs[b].inv_perm]
                    out_b = model.post_adapter(hid_b, seq_b.modality)
                    v_vel = out_b[: seq_b.V, : videos[b].shape[0]].reshape(t_grid, h_grid, w_grid, -1).permute(3, 0, 1, 2)
                    a_vel = out_b[seq_b.V : seq_b.V + seq_b.A]
                    if b == 0 and film_cb is not None:
                        _film(i + 1, _hold(videos[b] - v_vel * video_ts[i].to(device)))
                    if want_preview:
                        x0_hats.append(_hold(videos[b] - v_vel * video_ts[i].to(device)).detach().cpu())
                    if use_unipc:
                        videos[b] = _hold(solvers[2 * b].advance(videos[b], v_vel, video_ts[i], video_ts[i + 1]))
                        audios[b] = _hold_audio(solvers[2 * b + 1].advance(audios[b], a_vel, audio_ts[i], audio_ts[i + 1]))
                    else:
                        videos[b] = _hold(videos[b] - v_vel * dv)
                        audios[b] = _hold_audio(audios[b] - a_vel * da)
                    del hid_b, out_b, v_vel, a_vel
                del hiddens_cpu
                if want_preview and x0_hats:
                    try:
                        p_img = _render_batch_preview(
                            x0_hats,
                            [int(seed) + b for b in range(batch_n)],
                            code_dir,
                            device,
                            i + 1,
                            out_dir=preview_out_dir,
                        )
                        _emit_preview(
                            progress_cb,
                            preview_cb,
                            ticks[0],
                            eff_steps * total_layers,
                            ("JPEG", p_img, 768 if batch_n > 1 else 512),
                        )
                        print(f"[MAGI2-W4A8] Preview rendered ({batch_n} clip(s)) at step {i + 1:02d}/{steps:02d}", flush=True)
                    except Exception as exc:
                        print(f"[MAGI2-W4A8] Preview failed at step {i + 1:02d} (non-fatal): {exc}", flush=True)
                del x0_hats

                if ckpt_path is not None:
                    _save_step_checkpoint(
                        ckpt_path,
                        i + 1,
                        videos,
                        audios,
                        {"steps": int(steps), "batch_n": batch_n, "seed": int(seed), "width": int(width), "height": int(height)},
                        solvers,
                    )
                dt = time.time() - t_s
                print(
                    f"[MAGI2-W4A8] Step {i + 1:02d}/{steps:02d} ({batch_n} clips) in {dt:.1f}s "
                    f"({dt / batch_n:.1f}s/clip) | {mem_str(device)}",
                    flush=True,
                )
            if ckpt_path is not None:
                ckpt_path.unlink(missing_ok=True)
            video_cpus = [v.detach().cpu() for v in (videos if clean is None else clean)]
            audio_cpus = [a.detach().cpu() for a in audios]
            del videos, audios, ropes_u, ctxs_u, trows_u, ropes, ctxs, text_rows_list
    except BaseException:
        # close() normally hands expert banks to the next run. On failure or cancellation
        # discard both the partial banks and any unused banks left from an earlier run.
        kept_ram.KEEP = False
        kept_ram.drop()
        raise
    finally:
        backend.reset(attention_token)
        local_parts.reset(local_token)
        layout.reset(layout_token)
        sparse_now.reset(sparse_token)
        spark_keep.reset(spark_token)
        wrapper.close()
        step_seqs.clear()
        del clip_seqs, seqs_unique, model, wrapper
        free_memory(device, unload_models=False)

    print(f"[MAGI2-W4A8] Denoising finished in {(time.time() - step_t0[0]) / 60:.1f} min | {mem_str(device)}.", flush=True)
    return {
        "video_lat": video_cpus[0],
        "audio_lat": audio_cpus[0],
        "video_lats": video_cpus,
        "audio_lats": audio_cpus,
        "batch_size": batch_n,
        "fps": float(fps),
        "width": int(width),
        "height": int(height),
        "model_path": model_path,
        "code_dir": code_dir,
        "recommended_tile_size": rec_tile,
        "guide_audio": guide_audio,
    }


def _tile_weight_1d(length: int, overlap: int, is_start: bool, is_end: bool) -> torch.Tensor:
    w = torch.ones(length, dtype=torch.float32)
    ov = min(overlap, length // 2)
    if ov > 0:
        ramp = torch.linspace(0.0, 1.0, ov + 2, dtype=torch.float32)[1:-1]
        if not is_start:
            w[:ov] = ramp
        if not is_end:
            w[-ov:] = ramp.flip(0)
    return w


def _video_decoder(path: str | Path, device: torch.device):
    """The small TurboVAED, or the full Wan 2.2 decoder for a ``.pth`` file."""
    if Path(path).suffix.lower() == ".pth":
        from .native.vae2_2 import get_vae2_2

        return get_vae2_2(str(path), device, torch.bfloat16)
    from .native.turbo_vaed import get_turbo_vaed

    return get_turbo_vaed(str(path), device, torch.bfloat16)


def _decode_video_tiled(
    turbo,
    video_lat: torch.Tensor,
    device: torch.device,
    spatial_stride: int = 16,
    tile_size: int = 0,
) -> torch.Tensor:
    """Spatial tiled TurboVAED decode with feathered overlap blending and OOM auto-retry."""
    _, _, _, h_lat, w_lat = video_lat.shape
    h_px, w_px = h_lat * spatial_stride, w_lat * spatial_stride
    cur_tile = int(tile_size)

    while True:
        check_interrupted()
        try:
            if cur_tile <= 0 or (h_px <= cur_tile and w_px <= cur_tile):
                return turbo.decode(video_lat.to(device, torch.bfloat16))[0].detach().cpu()

            tile_lat = max(4, cur_tile // spatial_stride)
            ov_lat = max(2, tile_lat // 8)
            step_lat = max(1, tile_lat - ov_lat)

            y_starts = list(range(0, max(1, h_lat - tile_lat + 1), step_lat))
            if y_starts[-1] + tile_lat < h_lat:
                y_starts.append(max(0, h_lat - tile_lat))
            x_starts = list(range(0, max(1, w_lat - tile_lat + 1), step_lat))
            if x_starts[-1] + tile_lat < w_lat:
                x_starts.append(max(0, w_lat - tile_lat))

            accum: torch.Tensor | None = None
            weight_acc: torch.Tensor | None = None
            for yi, y0 in enumerate(y_starts):
                y1 = min(y0 + tile_lat, h_lat)
                wy = _tile_weight_1d((y1 - y0) * spatial_stride, ov_lat * spatial_stride, yi == 0, yi == len(y_starts) - 1)
                for xi, x0 in enumerate(x_starts):
                    check_interrupted()
                    x1 = min(x0 + tile_lat, w_lat)
                    wx = _tile_weight_1d((x1 - x0) * spatial_stride, ov_lat * spatial_stride, xi == 0, xi == len(x_starts) - 1)
                    patch = turbo.decode(video_lat[:, :, :, y0:y1, x0:x1].to(device, torch.bfloat16))[0].detach().float().cpu()
                    w2d = (wy[:, None] * wx[None, :])[None, None, :, :]
                    if accum is None:
                        accum = torch.zeros(patch.shape[0], patch.shape[1], h_px, w_px, dtype=torch.float32)
                        weight_acc = torch.zeros(1, 1, h_px, w_px, dtype=torch.float32)
                    py0, py1 = y0 * spatial_stride, y1 * spatial_stride
                    px0, px1 = x0 * spatial_stride, x1 * spatial_stride
                    accum[:, :, py0:py1, px0:px1].add_(patch * w2d)
                    weight_acc[:, :, py0:py1, px0:px1].add_(w2d)
                    del patch

            assert accum is not None and weight_acc is not None
            return (accum / weight_acc.clamp(min=1e-6)).to(torch.bfloat16)
        except torch.cuda.OutOfMemoryError:
            if device.type == "cuda":
                torch.cuda.empty_cache()
            next_tile = 512 if cur_tile <= 0 else cur_tile // 2
            if next_tile < 128:
                raise
            print(f"[MAGI2-W4A8] TurboVAED OOM at tile_size={cur_tile}; retrying with tile_size={next_tile} ...", flush=True)
            cur_tile = next_tile


def encode_guide_audio(audio: dict, audio_decoder_path: Path, code_dir: Path, audio_stats_override: str = "") -> dict:
    """ComfyUI AUDIO -> latents that stay clean while the video is made, and the sound itself for the finished clip."""
    ensure_magi2_imports(code_dir)
    from .native.ear_vae import AudioVAE

    wave_in = audio["waveform"]
    wave_in = (wave_in[0] if wave_in.ndim == 3 else wave_in).float().cpu()
    wave_in = wave_in[:1].repeat(2, 1) if wave_in.shape[0] == 1 else wave_in[:2]
    rate = int(audio["sample_rate"])
    if rate != 44100:
        import torchaudio

        wave_in = torchaudio.functional.resample(wave_in, rate, 44100)
    wave_in = wave_in[:, : 44100 * 31]
    whole = wave_in.shape[-1] // 1024 * 1024
    if whole == 0:
        raise ValueError("The guide audio is empty or shorter than 0.03 seconds.")
    wave_in = wave_in[:, :whole].contiguous()

    device = get_device()
    free_memory(device, unload_models=True)
    audio_dir = audio_decoder_path.parent.parent if audio_decoder_path.is_file() else audio_decoder_path
    vae = AudioVAE(str(audio_dir), str(find_audio_stats(audio_dir, code_dir, audio_stats_override)), device=device)
    try:
        latents = vae.encode(wave_in).detach().float().cpu()
    finally:
        del vae
        free_memory(device, unload_models=False)
    print(f"[MAGI2-W4A8] Guide audio: {whole / 44100:.1f} s, {latents.shape[0]} latents", flush=True)
    return {"latents": latents, "waveform": wave_in, "sample_rate": 44100}


def _with_guide_audio(waveform: torch.Tensor, guide: dict | None, sample_rate: int) -> torch.Tensor:
    """Puts the given sound itself in place of its decoded copy, with a short fade to what the model made after it."""
    if guide is None or int(guide["sample_rate"]) != int(sample_rate):
        return waveform
    given = guide["waveform"].to(waveform)
    n = min(given.shape[-1], waveform.shape[-1])
    out = waveform.clone()
    out[..., :n] = given[..., :n]
    fade = min(1024, n)
    if n < waveform.shape[-1] and fade:
        ramp = torch.linspace(1.0, 0.0, fade, dtype=out.dtype)
        out[..., n - fade : n] = given[..., n - fade : n] * ramp + waveform[..., n - fade : n] * (1 - ramp)
    return out


def decode_samples(
    samples: dict,
    video_decoder_path: Path,
    audio_decoder_path: Path,
    tile_size: int = 512,
    audio_stats_override: str = "",
    clip_index: int = 0,
) -> tuple[torch.Tensor, dict, float]:
    """Decode MAGI-2 latents into ComfyUI ``(IMAGE, AUDIO, FLOAT fps)`` with frame-accurate audio."""
    code_dir: Path = samples["code_dir"]
    ensure_magi2_imports(code_dir)
    from .native.config import load_config
    from .native.ear_vae import AudioVAE
    from .native.sampling import tail_frames

    device = get_device()
    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    cfg = load_config(str(NATIVE_CONFIG))
    ec = cfg.evaluation_config
    stats_path = find_audio_stats(samples["model_path"], code_dir, audio_stats_override)

    # Support either EAR_VAE folder or direct .pyt file
    audio_dir = audio_decoder_path.parent.parent if audio_decoder_path.is_file() else audio_decoder_path
    use_tile = int(samples.get("recommended_tile_size", 512)) if int(tile_size) < 0 else int(tile_size)
    fps_f = float(samples["fps"])

    vid_lats = samples.get("video_lats")
    aud_lats = samples.get("audio_lats")
    if vid_lats and aud_lats:
        cidx = max(0, min(int(clip_index), len(vid_lats) - 1))
        sel_vid = vid_lats[cidx]
        sel_aud = aud_lats[cidx]
    else:
        sel_vid = samples["video_lat"]
        sel_aud = samples["audio_lat"]

    print(f"[MAGI2-W4A8] Decoding video (tile_size={use_tile}) + stereo audio ...", flush=True)
    turbo = _video_decoder(video_decoder_path, device)
    vid = _decode_video_tiled(turbo, sel_vid[None], device, spatial_stride=ec.vae_stride[1], tile_size=use_tile)
    del turbo
    free_memory(device, unload_models=False)

    frames = vid.float().mul(0.5).add(0.5).clamp(0.0, 1.0).permute(1, 2, 3, 0).cpu()
    tail = tail_frames(fps_f)
    if tail > 0:
        frames = torch.cat([frames, frames[-1:].repeat(tail, 1, 1, 1)], dim=0)

    audio_vae = AudioVAE(str(audio_dir), str(stats_path), device=device)
    waveform = audio_vae.decode(sel_aud.to(device)).float().cpu()  # [2, S]
    sr = int(audio_vae.sample_rate)
    stats = mem_str(device)
    del audio_vae
    free_memory(device, unload_models=False)
    waveform = _with_guide_audio(waveform, samples.get("guide_audio"), sr)

    # Trim audio strictly to exact video frame duration for CreateVideo sync
    target_samples = round(frames.shape[0] * sr / fps_f)
    waveform = waveform[..., :target_samples].contiguous()
    print(f"[MAGI2-W4A8] Decode done | frames={tuple(frames.shape)} | audio={tuple(waveform.shape)}@{sr}Hz | {stats}", flush=True)
    return frames, {"waveform": waveform.unsqueeze(0), "sample_rate": sr}, fps_f


def decode_samples_batch(
    samples: dict,
    video_decoder_path: Path,
    audio_decoder_path: Path,
    tile_size: int = 512,
    audio_stats_override: str = "",
) -> tuple[list[torch.Tensor], list[dict], float]:
    """Decode ALL clips in a MAGI-2 batch loading TurboVAED and AudioVAE once each."""
    code_dir: Path = samples["code_dir"]
    ensure_magi2_imports(code_dir)
    from .native.config import load_config
    from .native.ear_vae import AudioVAE
    from .native.sampling import tail_frames

    device = get_device()
    free_memory(device, unload_models=True)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    cfg = load_config(str(NATIVE_CONFIG))
    ec = cfg.evaluation_config
    stats_path = find_audio_stats(samples["model_path"], code_dir, audio_stats_override)
    audio_dir = audio_decoder_path.parent.parent if audio_decoder_path.is_file() else audio_decoder_path
    use_tile = int(samples.get("recommended_tile_size", 512)) if int(tile_size) < 0 else int(tile_size)
    fps_f = float(samples["fps"])
    tail = tail_frames(fps_f)

    vid_lats = list(samples.get("video_lats") or [samples["video_lat"]])
    aud_lats = list(samples.get("audio_lats") or [samples["audio_lat"]])
    n_clips = len(vid_lats)

    print(f"[MAGI2-W4A8] Batch decoding {n_clips} clips (tile_size={use_tile}) ...", flush=True)
    images_list: list[torch.Tensor] = []
    turbo = _video_decoder(video_decoder_path, device)
    try:
        for i, vlat in enumerate(vid_lats):
            check_interrupted()
            vid = _decode_video_tiled(turbo, vlat[None], device, spatial_stride=ec.vae_stride[1], tile_size=use_tile)
            frames = vid.float().mul(0.5).add(0.5).clamp(0.0, 1.0).permute(1, 2, 3, 0).cpu()
            if tail > 0:
                frames = torch.cat([frames, frames[-1:].repeat(tail, 1, 1, 1)], dim=0)
            images_list.append(frames)
            del vid
    finally:
        del turbo
        free_memory(device, unload_models=False)

    audios_list: list[dict] = []
    audio_vae = AudioVAE(str(audio_dir), str(stats_path), device=device)
    try:
        sr = int(audio_vae.sample_rate)
        for i, alat in enumerate(aud_lats):
            check_interrupted()
            waveform = _with_guide_audio(audio_vae.decode(alat.to(device)).float().cpu(), samples.get("guide_audio"), sr)
            target_samples = round(images_list[i].shape[0] * sr / fps_f)
            waveform = waveform[..., :target_samples].contiguous()
            audios_list.append({"waveform": waveform.unsqueeze(0), "sample_rate": sr})
        stats = mem_str(device)
    finally:
        del audio_vae
        free_memory(device, unload_models=False)

    print(
        f"[MAGI2-W4A8] Batch decode done ({n_clips} clips) | "
        f"frames={tuple(images_list[0].shape)} | {stats}",
        flush=True,
    )
    return images_list, audios_list, fps_f
