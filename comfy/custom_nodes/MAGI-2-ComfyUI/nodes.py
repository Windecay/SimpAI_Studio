"""ComfyUI bindings for MAGI-2 W4A8. Importing never opens weights or initializes CUDA.

Modified by SimpAI Studio: route ordered image, video and audio references through native Comfy conditioning.
"""

from __future__ import annotations

import os

from .backend.paths import (
    choices_for,
    drop_old_code_dir,
    find_magi2_code_dir,
    is_valid_magi2_checkpoint,
    register_comfy_folders,
    resolve_asset,
    resolve_progressive_experts,
)

register_comfy_folders()

_VRAM_PRESETS = [
    "Auto (Detect GPU)",
    "8-12 GB (Ultra Low VRAM)",
    "16 GB (Low VRAM)",
    "24 GB (Balanced)",
    "32 GB (Fast)",
    "Manual",
]


def _check_dimensions(width: int | None, height: int | None) -> bool | str:
    for name, value in (("width", width), ("height", height)):
        if value is not None and (not isinstance(value, int) or value % 16 or not 64 <= value <= 2048):
            return f"MAGI-2 {name} must be a multiple of 16 from 64 to 2048 (got {value})."
    return True


def _dimension_inputs() -> dict:
    return {
        "width": ("INT", {
            "default": 640, "min": 64, "max": 2048, "step": 16,
            "tooltip": "Output width (multiple of 16). Recommended: 640 (fast 352p), 896 (540p), 1280 (720p).",
        }),
        "height": ("INT", {
            "default": 352, "min": 64, "max": 2048, "step": 16,
            "tooltip": "Output height (multiple of 16). Recommended: 352 (fast 352p), 512 (540p), 720 (720p).",
        }),
    }


class MAGI2W4A8BlockSwap:
    CATEGORY = "MAGI-2/legacy"
    RETURN_TYPES = ("MAGI2_SWAP",)
    RETURN_NAMES = ("swap",)
    FUNCTION = "settings"
    DESCRIPTION = "Configure GPU preset, NVMe streaming, RAM/VRAM caching, and Triton grouped MoE batching for low-cost PCs."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vram_preset": (_VRAM_PRESETS, {
                    "default": "Auto (Detect GPU)",
                    "tooltip": "Auto queries ComfyUI free VRAM and selects safe cache, expert batch, chunk, and tile sizes. Choose Manual to use explicit values below.",
                }),
                "experts_per_batch": ("INT", {
                    "default": 64, "min": 8, "max": 256, "step": 8,
                    "tooltip": "Active MoE experts unpacked per Triton batch (Manual mode). Lower to 16-32 on 8-12 GB cards.",
                }),
                "token_chunk": ("INT", {
                    "default": 1024, "min": 256, "max": 4096, "step": 256,
                    "tooltip": "Row chunk size for dense and shared/modality FFNs (Manual mode). Lower to 512 if OOM occurs.",
                }),
                "prefetch": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Read the next MoE head on a background thread into pinned host RAM while the GPU computes the current head.",
                }),
                "fast_grouped_mm": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Use Triton grouped GEMM + activation-side Hadamard (18.7x faster MoE). Automatically falls back to comfy_kitchen CUDA if Triton is unavailable.",
                }),
                "ram_cache_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 512.0, "step": 1.0,
                    "tooltip": "Pin up to this many GiB of packed layers in host RAM to avoid NVMe thrashing across steps. Auto-capped to leave >= 8 GiB free RAM (cgroup-aware).",
                }),
                "vram_cache_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 512.0, "step": 1.0,
                    "tooltip": "Keep packed MoE layers permanently on GPU (Manual mode). Leave 0 on 8-16 GB cards.",
                }),
                "direct_io": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "12-thread unbuffered pinned NVMe streaming (Linux O_DIRECT / Windows FILE_FLAG_NO_BUFFERING) bypasses OS page-cache thrashing for 2.2x-2.6x faster reads. Automatically falls back if unsupported.",
                }),
            }
        }

    def settings(
        self,
        vram_preset: str,
        experts_per_batch: int,
        token_chunk: int,
        prefetch: bool,
        fast_grouped_mm: bool,
        ram_cache_gb: float,
        vram_cache_gb: float,
        direct_io: bool = True,
    ):
        from .backend.pipeline import SwapConfig

        return (
            SwapConfig(
                vram_preset=vram_preset,
                experts_per_batch=int(experts_per_batch),
                token_chunk=int(token_chunk),
                prefetch=bool(prefetch),
                fast_grouped_mm=bool(fast_grouped_mm),
                ram_cache_gb=float(ram_cache_gb),
                vram_cache_gb=float(vram_cache_gb),
                direct_io=bool(direct_io),
            ),
        )


class MAGI2W4A8ModelLoader:
    CATEGORY = "MAGI-2/legacy"
    RETURN_TYPES = ("MAGI2_MODEL",)
    RETURN_NAMES = ("model",)
    FUNCTION = "load"
    DESCRIPTION = "Load a MAGI-2 checkpoint (QTIP 2-bit or W4A8, single .safetensors file or sharded folder) without loading the whole model into RAM."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": (choices_for("model"), {
                    "tooltip": "Select qtip_2bit_sharded/ (recommended), w4a8_sharded/ or a single .safetensors file inside models/diffusion_models/ (models/magi2/ also supported).",
                }),
            },
            "optional": {
                "swap": ("MAGI2_SWAP", {
                    "tooltip": "Optional memory settings node. When unconnected, Auto (Detect GPU) is used.",
                }),
                "model_path_override": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional direct path to a single .safetensors file, a sharded folder, or model.safetensors.index.json on an external NVMe SSD.",
                }),
                "progressive_experts_dir": (choices_for("progressive_experts"), {
                    "default": "Auto",
                    "tooltip": "Auto-detects lf_progressive/ when selecting a non_moe backbone (leave Auto or Off for QTIP 2-bit / W4A8). Select a discovered folder from models/magi2 or models/diffusion_models.",
                }),
                "progressive_bpw": ([
                    "Auto",
                    "Off",
                    "1.60 bpw (Ternary 94GB, Fast)",
                    "1.80 bpw (Ternary+2+4, Balanced)",
                    "2.0 bpw (2-bit Pure, 118GB)",
                    "2.25 bpw (2+4-bit Max Quality)",
                ], {
                    "default": "Auto",
                    "tooltip": "Target average bits/weight for LatentFlow progressive MoE experts. Auto picks the best preset matching the downloaded shards.",
                }),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(
        cls,
        model=None,
        model_path_override="",
        progressive_experts_dir="Auto",
        progressive_bpw="Auto",
    ):
        model_path_override = drop_old_code_dir(model_path_override)
        if model is None and not model_path_override:
            return "Choose a MAGI-2 model in the list. If the list is empty, run download_models.py."
        try:
            p = resolve_asset("model", model or "", model_path_override)
            if not is_valid_magi2_checkpoint(p):
                return f"Expected a .safetensors file or sharded directory with model.safetensors.index.json: {p}"
            sel = (progressive_experts_dir or "").strip()
            if sel not in ("", "Auto", "Off"):
                # Allow dropdown names as well as legacy/external absolute paths.
                resolve_progressive_experts(p, sel, progressive_bpw or "Auto")
        except Exception as exc:
            return str(exc)
        return True

    def load(
        self,
        model: str,
        swap=None,
        model_path_override: str = "",
        progressive_experts_dir: str = "Auto",
        progressive_bpw: str = "Auto",
    ):
        from .backend.pipeline import SwapConfig

        model_path = resolve_asset("model", model, drop_old_code_dir(model_path_override))
        if not is_valid_magi2_checkpoint(model_path):
            raise FileNotFoundError(f"Invalid MAGI-2 checkpoint: {model_path}")
        prog_dir, prog_bpw = resolve_progressive_experts(model_path, progressive_experts_dir, progressive_bpw)
        code_dir = find_magi2_code_dir()
        return ({
            "model_path": model_path,
            "code_dir": code_dir,
            "swap": swap if swap is not None else SwapConfig(),
            "progressive_experts_dir": prog_dir,
            "progressive_bpw": prog_bpw,
        },)


class MAGI2W4A8TextEncode:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_COND",)
    RETURN_NAMES = ("cond",)
    FUNCTION = "encode"
    DESCRIPTION = "Encode prompt using streamed W4A8 Qwen3.5-27B (0.90 GiB peak VRAM, cached by ComfyUI across seed changes)."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text_encoder": (choices_for("text_encoder"), {
                    "tooltip": "auto prefers qwen3.5_27b_w4a8_int.safetensors (0.90 GiB VRAM) over BF16 (49.3 GiB). Ignored when a native CLIP wire is connected.",
                }),
                "prompt": ("STRING", {
                    "multiline": True,
                    "default": "A red fox walks across fresh snow beside a quiet pine forest at sunrise. Soft wind moves through the pines with gentle crunching footsteps. No music or speech.",
                    "tooltip": "Natural prose, 3-part prompt, or official MAGI-2 enhancer JSON (auto-rendered to Markdown). When references is connected, @ImageN/@FigureN -> figure_N, @VideoN -> video_N, @AudioN -> audio_N, @RefN -> ref_N automatically.",
                }),
            },
            "optional": {
                "clip": ("CLIP", {
                    "tooltip": "Optional native ComfyUI Load CLIP wire (load qwen3.5_27b_w4a8_int.safetensors from models/text_encoders/). Applies MAGI-2's chat template, layer -3, and prompt slicing automatically. Leave unconnected to use the built-in 0.90 GiB VRAM streaming loader.",
                }),
                "references": ("MAGI2_REF_SPEC", {
                    "tooltip": "Native Qwen3.5-27B reads ordered images, videos and audio labels. Connect the same references to Encode References for Wan and EAR.",
                }),
                "tokenizer_dir": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional path to Qwen3.5-27B config/tokenizer JSON folder. Leave empty to auto-detect.",
                }),
            },
        }

    def encode(
        self,
        text_encoder: str,
        prompt: str,
        clip=None,
        references=None,
        tokenizer_dir: str = "",
    ):
        from .backend.pipeline import encode_text, encode_text_native_clip

        if clip is not None:
            return (encode_text_native_clip(clip, prompt, references=references),)
        te_path = resolve_asset("text_encoder", text_encoder)
        code_dir = find_magi2_code_dir()
        ref_groups = references["groups"] if references is not None else None
        return (encode_text(te_path, prompt, code_dir, tokenizer_override=tokenizer_dir, reference_groups=ref_groups),)


class MAGI2W4A8EncodeFrame:
    CATEGORY = "MAGI-2/legacy"
    RETURN_TYPES = ("MAGI2_FIRST_FRAME",)
    RETURN_NAMES = ("first_frame",)
    FUNCTION = "encode"
    DESCRIPTION = "Encode an opening image with Wan2.2 VAE for Image-to-Video. Match width/height with Sampler."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "vae": (choices_for("vae"), {
                    "tooltip": "Wan2.2_VAE.pth inside models/vae/ (models/magi2/ also supported).",
                }),
                "image": ("IMAGE",),
                **_dimension_inputs(),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(cls, width=None, height=None):
        return _check_dimensions(width, height)

    def encode(self, vae: str, image, width: int, height: int):
        from .backend.pipeline import encode_first_frame

        vae_path = resolve_asset("vae", vae)
        code_dir = find_magi2_code_dir()
        return (encode_first_frame(vae_path, image, int(width), int(height), code_dir),)


_CACHE_MODES = [
    "Off (Exact)",
    "Fast (1.5x)",
    "Turbo (1.9x)",
    "Expert Reuse (1.5x, Live Attn)",
]

_MAGI2_SAMPLERS = [
    "euler",
    "euler_ancestral",
    "heun",
    "heunpp2",
    "dpm_2",
    "dpmpp_2s_ancestral",
    "dpmpp_2m",
    "dpmpp_2m_sde",
    "dpmpp_3m_sde",
    "res_multistep",
    "res_multistep_ancestral",
    "uni_pc",
    "uni_pc_bh2",
    "deis",
    "ipndm",
    "er_sde",
    "sa_solver",
    "lcm",
]

_MAGI2_SCHEDULERS = [
    "magi2_shifted",
    "simple",
    "normal",
    "sgm_uniform",
    "beta",
    "karras",
    "exponential",
    "ddim_uniform",
    "linear_quadratic",
]


class MAGI2W4A8Sampler:
    CATEGORY = "MAGI-2/legacy"
    RETURN_TYPES = ("MAGI2_SAMPLES",)
    RETURN_NAMES = ("samples",)
    FUNCTION = "sample"
    DESCRIPTION = "Generate synchronized video + stereo audio latents with Triton grouped MoE, per-layer progress, and instant Cancel."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MAGI2_MODEL",),
                "cond": ("MAGI2_COND",),
                **_dimension_inputs(),
                "seconds": ("FLOAT", {
                    "default": 5.0, "min": 0.0, "max": 30.0, "step": 0.5,
                    "tooltip": "Clip length. 0 makes a single image (connect Decode images to Save Image). Clips above 15 s work but were tested less.",
                }),
                "fps": ([12.5, 25.0], {"default": 12.5}),
                "steps": ("INT", {"default": 16, "min": 1, "max": 32}),
                "top_k": ("INT", {"default": 8, "min": 1, "max": 8}),
                "seed": ("INT", {"default": 42, "min": 0, "max": 0xFFFFFFFF}),
                "cache_mode": (_CACHE_MODES, {
                    "default": "Off (Exact)",
                    "tooltip": "MoE step caching (0 GiB extra VRAM): Fast/Turbo skip MoE layers via First-Block Residual Cache; Expert Reuse (1.5x, Live Attn) reuses MoE routed outputs every 2nd step after warmup while keeping Attention + Shared/Modality MLP + Audio live (10 MoE SSD reads out of 16).",
                }),
                "batch_size": ("INT", {
                    "default": 1, "min": 1, "max": 16,
                    "tooltip": "Layer-shared multi-clip batching: generates N videos (seeds seed..seed+N-1) reading the 256 GiB model from SSD ONCE per step (~0 extra VRAM, huge per-video speedup!).",
                }),
            },
            "optional": {
                "first_frame": ("MAGI2_FIRST_FRAME",),
                "sampler_name": (_MAGI2_SAMPLERS, {
                    "default": "euler",
                    "tooltip": "Sampling algorithm via ComfyUI's native sampler registry (ignored when a SAMPLER wire is connected).",
                }),
                "scheduler": (_MAGI2_SCHEDULERS, {
                    "default": "magi2_shifted",
                    "tooltip": "Noise schedule (ignored when a SIGMAS wire is connected). magi2_shifted is Sand AI's official shifted schedule.",
                }),
                "video_shift": ("FLOAT", {
                    "default": 7.0, "min": 0.5, "max": 15.0, "step": 0.5,
                    "tooltip": "Video flow-matching time shift (official default: 7.0).",
                }),
                "audio_shift": ("FLOAT", {
                    "default": 3.0, "min": 0.5, "max": 15.0, "step": 0.5,
                    "tooltip": "Audio flow-matching time shift (official default: 3.0).",
                }),
                "sampler": ("SAMPLER", {
                    "tooltip": "Optional native ComfyUI SAMPLER wire (e.g. KSamplerSelect, ClownsharKSampler, Res4Lyf). Overrides sampler_name.",
                }),
                "sigmas": ("SIGMAS", {
                    "tooltip": "Optional native ComfyUI SIGMAS wire (e.g. BasicScheduler, BetaSamplingScheduler, SplitSigmas). Overrides steps & scheduler.",
                }),
                "attention_backend": (["Default", "Flash H8", "SageAttention", "Sol Sparse", "Spark", "Similar"], {
                    "default": "Default",
                    "tooltip": "Default keeps native attention. Flash H8 reduces temporary VRAM. SageAttention 2 and the experimental Comfy Kitchen modes Sol Sparse and Spark approximate attention and may alter motion or audio. Spark helps on long or large videos. Similar (experimental) sorts tokens that are alike together, for long or large videos; the first half of the steps stays exact.",
                }),
                "ref_latents": ("MAGI2_REF_LATENTS", {
                    "tooltip": "Optional encoded R2V references from MAGI-2 · Encode References (R2V).",
                }),
                "save_resume_checkpoint": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "Atomically save latents after every denoising step (~3-6 MB) and auto-resume matching runs after a crash or cancel. Deleted automatically on completion.",
                }),
                "preview_step": ("INT", {
                    "default": 0, "min": 0, "max": 64,
                    "tooltip": "Render a live ComfyUI preview starting at this step (e.g. 5 or 6) and every 2 steps after, so bad seeds can be cancelled early. 0 disables.",
                }),
                "spark_keep_percent": ("FLOAT", {
                    "default": 30.0, "min": 5.0, "max": 95.0, "step": 5.0,
                    "tooltip": "For Spark and Similar: percentage of the video blocks read exactly after warmup. Use 30% (default) for a balance of speed and accuracy, or 40% for higher fidelity to full attention at a slower speed.",
                }),
                "spark_warmup": (["Flash H8", "Kitchen Attention", "SageAttention"], {
                    "default": "Flash H8",
                    "tooltip": "Attention for the first 20% of steps when using Spark. Kitchen Attention uses Comfy Kitchen INT8.",
                }),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(cls, width=None, height=None, fps=None):
        if fps is not None and float(fps) not in (12.5, 25.0):
            return "Choose 12.5 or 25.0 fps."
        return _check_dimensions(width, height)

    def sample(
        self,
        model: dict,
        cond: dict,
        width: int,
        height: int,
        seconds: float,
        fps: float,
        steps: int,
        top_k: int,
        seed: int,
        cache_mode: str = "Off (Exact)",
        batch_size: int = 1,
        first_frame=None,
        sampler_name: str = "euler",
        scheduler: str = "magi2_shifted",
        video_shift: float = 7.0,
        audio_shift: float = 3.0,
        sampler=None,
        sigmas=None,
        ref_latents=None,
        attention_backend="Default",
        save_resume_checkpoint: bool = False,
        preview_step: int = 0,
        spark_keep_percent: float = 30.0,
        spark_warmup: str = "Flash H8",
    ):
        from .backend.pipeline import sample_latents

        if float(seconds) == 0:  # one frame at either fps
            seconds, fps = 0.04, 12.5
        pbar = None
        try:
            from comfy.utils import ProgressBar  # type: ignore

            pbar = ProgressBar(40 * int(steps))
        except ImportError:
            pass

        def _on_progress(cur: int, total: int, preview=None) -> None:
            if pbar is not None:
                if preview is not None:
                    pbar.update_absolute(cur, total, preview=preview)
                else:
                    pbar.update_absolute(cur, total)

        return (
            sample_latents(
                model, cond, int(width), int(height), float(seconds), float(fps),
                int(steps), int(top_k), int(seed),
                first_frame=first_frame, progress_cb=_on_progress, cache_mode=cache_mode, batch_size=int(batch_size),
                sampler_name=sampler_name, scheduler=scheduler,
                video_shift=float(video_shift), audio_shift=float(audio_shift),
                sampler=sampler, sigmas=sigmas, ref_latents=ref_latents,
                attention_backend=attention_backend,
                save_resume_checkpoint=bool(save_resume_checkpoint),
                preview_step=int(preview_step),
                spark_keep_percent=float(spark_keep_percent),
                spark_warmup=spark_warmup,
            ),
        )


class MAGI2W4A8Decode:
    CATEGORY = "MAGI-2/legacy"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    RETURN_NAMES = ("images", "audio", "fps")
    FUNCTION = "decode"
    DESCRIPTION = "Decode video (tiled TurboVAED with OOM auto-retry) and frame-synced 44.1 kHz stereo audio. Connect to CreateVideo -> SaveVideo."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "samples": ("MAGI2_SAMPLES",),
                "video_decoder": (choices_for("video_decoder"), {
                    "tooltip": "turbo_vae folder inside models/vae/ (models/magi2/ also supported).",
                }),
                "audio_decoder": (choices_for("audio_decoder"), {
                    "tooltip": "ear_vae folder or ear_vae_44k.pyt inside models/vae/ (models/magi2/ also supported).",
                }),
                "tile_size": ("INT", {
                    "default": -1, "min": -1, "max": 2048, "step": 1,
                    "tooltip": "-1 uses GPU preset default, 0 decodes full frame, 256/512 enables smooth feathered tiling (auto-halves on OOM).",
                }),
            },
            "optional": {
                "audio_stats_override": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional path to audio_latent_stats.safetensors. Leave empty to auto-detect.",
                }),
                "clip_index": ("INT", {
                    "default": 0, "min": 0, "max": 15,
                    "tooltip": "Which clip to decode when Sampler batch_size > 1 (0..batch_size-1).",
                }),
            },
        }

    def decode(
        self,
        samples: dict,
        video_decoder: str,
        audio_decoder: str,
        tile_size: int = -1,
        audio_stats_override: str = "",
        clip_index: int = 0,
    ):
        from .backend.pipeline import decode_samples
        from .backend.saved_clip import rescue

        vid_path = resolve_asset("video_decoder", video_decoder)
        aud_path = resolve_asset("audio_decoder", audio_decoder)
        with rescue(samples):
            return decode_samples(samples, vid_path, aud_path, tile_size=int(tile_size), audio_stats_override=audio_stats_override, clip_index=int(clip_index))


_DEFAULT_BATCH_PROMPTS = """A red fox walks across fresh snow beside a quiet pine forest at sunrise. Soft wind and gentle crunching footsteps. No music or speech.
---
A cyberpunk street vendor flips steaming noodles under glowing neon signs in steady evening rain. Sizzling wok and distant traffic hum. No music.
---
An armored knight walks slowly through a misty ancient courtyard as wind whistles through stone arches and crows call overhead. No music."""


class MAGI2W4A8PromptBatch:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_COND",)
    RETURN_NAMES = ("cond",)
    FUNCTION = "encode_batch"
    DESCRIPTION = "Stack 1..16 distinct prompts into one MAGI2_COND so Sampler reads the 256 GiB model from SSD ONCE per step for all prompts together."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text_encoder": (choices_for("text_encoder"), {
                    "tooltip": "auto prefers qwen3.5_27b_w4a8_int.safetensors (0.90 GiB VRAM). Ignored when a native CLIP wire is connected.",
                }),
                "prompts": ("STRING", {
                    "multiline": True,
                    "default": _DEFAULT_BATCH_PROMPTS,
                    "tooltip": "Enter up to 16 prompts separated by the chosen separator (default: a line containing '---').",
                }),
                "separator": (["---", "blank_line", "newline"], {
                    "default": "---",
                    "tooltip": "How to split prompts: '---' (line with three dashes), 'blank_line' (empty line), or 'newline' (one prompt per line).",
                }),
            },
            "optional": {
                "clip": ("CLIP", {
                    "tooltip": "Optional native ComfyUI Load CLIP wire (qwen3.5_27b_w4a8_int.safetensors). Leave unconnected for built-in 0.90 GiB streaming loader.",
                }),
                "cond_append": ("MAGI2_COND", {
                    "tooltip": "Optional previous MAGI2_COND to append these prompts to (up to 16 total clips).",
                }),
                "tokenizer_dir": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional path to Qwen3.5-27B config/tokenizer JSON folder. Leave empty to auto-detect.",
                }),
            },
        }

    def encode_batch(
        self,
        text_encoder: str,
        prompts: str,
        separator: str = "---",
        clip=None,
        cond_append=None,
        tokenizer_dir: str = "",
    ):
        from .backend.pipeline import encode_text_batch, merge_conds, parse_prompt_batch

        prompt_list = parse_prompt_batch(prompts, separator=separator)
        if clip is not None:
            res = encode_text_batch(None, prompt_list, None, clip=clip)
        else:
            te_path = resolve_asset("text_encoder", text_encoder)
            code_dir = find_magi2_code_dir()
            res = encode_text_batch(te_path, prompt_list, code_dir, tokenizer_override=tokenizer_dir)
        if cond_append is not None:
            res = merge_conds(cond_append, res)
        return (res,)


class MAGI2W4A8DecodeBatch:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    RETURN_NAMES = ("images", "audio", "fps")
    OUTPUT_IS_LIST = (True, True, False)
    FUNCTION = "decode_all"
    DESCRIPTION = "Decode ALL clips from a multi-prompt or batch_size > 1 run in one pass (loads TurboVAED & EAR_VAE once). Connect directly to CreateVideo -> SaveVideo."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "samples": ("MAGI2_SAMPLES",),
                "video_decoder": (choices_for("video_decoder"), {
                    "tooltip": "turbo_vae folder inside models/vae/ (models/magi2/ also supported).",
                }),
                "audio_decoder": (choices_for("audio_decoder"), {
                    "tooltip": "ear_vae folder or ear_vae_44k.pyt inside models/vae/ (models/magi2/ also supported).",
                }),
                "tile_size": ("INT", {
                    "default": -1, "min": -1, "max": 2048, "step": 1,
                    "tooltip": "-1 uses GPU preset default, 0 decodes full frame, 256/512 enables smooth feathered tiling (auto-halves on OOM).",
                }),
            },
            "optional": {
                "audio_stats_override": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional path to audio_latent_stats.safetensors. Leave empty to auto-detect.",
                }),
            },
        }

    def decode_all(
        self,
        samples: dict,
        video_decoder: str,
        audio_decoder: str,
        tile_size: int = -1,
        audio_stats_override: str = "",
    ):
        from .backend.pipeline import decode_samples_batch
        from .backend.saved_clip import rescue

        vid_path = resolve_asset("video_decoder", video_decoder)
        aud_path = resolve_asset("audio_decoder", audio_decoder)
        with rescue(samples):
            return decode_samples_batch(
                samples, vid_path, aud_path, tile_size=int(tile_size), audio_stats_override=audio_stats_override
            )


class MAGI2W4A8ReferenceMedia:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_REF_SPEC",)
    RETURN_NAMES = ("references",)
    FUNCTION = "build"
    DESCRIPTION = "Add up to 4 reference images, a video (native Load Video or path, optionally with its audio), or standalone audio (native Load Audio or path). Chain nodes via prev_refs (official max: 50 images, 10 videos, 10 audios) in order: ref_1, ref_2, ... (or figure_1, video_1, audio_1)."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {},
            "optional": {
                "prev_refs": ("MAGI2_REF_SPEC", {
                    "tooltip": "Optional previous Reference Media node to chain additional slots (up to MAGI-2's official 50 images, 10 videos, 10 audios).",
                }),
                "image": ("IMAGE", {
                    "tooltip": "Optional reference image #1 tensor (takes precedence over image_path).",
                }),
                "image_2": ("IMAGE", {
                    "tooltip": "Optional reference image #2 tensor.",
                }),
                "image_3": ("IMAGE", {
                    "tooltip": "Optional reference image #3 tensor.",
                }),
                "image_4": ("IMAGE", {
                    "tooltip": "Optional reference image #4 tensor.",
                }),
                "video": ("VIDEO", {
                    "tooltip": "Optional native ComfyUI Load Video wire (2-30 s; takes precedence over video_path).",
                }),
                "audio": ("AUDIO", {
                    "tooltip": "Optional native ComfyUI Load Audio wire (takes precedence over audio_path). Paired with video when both are set, otherwise standalone.",
                }),
                "image_path": ("STRING", {
                    "default": "",
                    "tooltip": "Optional file path to a reference image (used when image socket is unconnected).",
                }),
                "video_path": ("STRING", {
                    "default": "",
                    "tooltip": "Optional file path to a reference video (2-30 s; used when video socket is unconnected).",
                }),
                "audio_path": ("STRING", {
                    "default": "",
                    "tooltip": "Optional file path to a reference audio file (2-30 s; used when audio socket is unconnected).",
                }),
                "include_video_audio": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "When video / video_path is provided without a separate audio input/path, also pass the video's own audio track (auto-skipped if silent).",
                }),
            },
        }

    def build(
        self,
        prev_refs=None,
        image=None,
        image_2=None,
        image_3=None,
        image_4=None,
        video=None,
        audio=None,
        image_path: str = "",
        video_path: str = "",
        audio_path: str = "",
        include_video_audio: bool = True,
    ):
        from .backend.pipeline import build_reference_spec

        return (
            build_reference_spec(
                prev_refs=prev_refs,
                image=image,
                image_2=image_2,
                image_3=image_3,
                image_4=image_4,
                video=video,
                audio=audio,
                image_path=image_path,
                video_path=video_path,
                audio_path=audio_path,
                include_video_audio=bool(include_video_audio),
            ),
        )


class MAGI2StudioReferences:
    """Keep empty Studio slots out of the conditioning, including the optional main image."""
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_REF_SPEC",)
    FUNCTION = "build"
    SLOTS = tuple((kind, f"{kind}_{i}") for kind, limit in (("image", 9), ("video", 3), ("audio", 3))
                  for i in range(1, limit + 1))

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"include_video_audio": ("BOOLEAN", {"default": True})},
            "optional": {key: ("STRING", {"default": ""}) for _, key in cls.SLOTS},
        }

    @staticmethod
    def _path(value):
        import folder_paths
        name = str(value or "").strip()
        if not name or name.lower() in {"none", "null"}:
            return ""
        path = name if os.path.isabs(name) else folder_paths.get_annotated_filepath(name)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"MAGI-2 reference not found: {name}")
        return path

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        # Audio/video files can be replaced in place while their names stay the same.
        return tuple((key, os.stat(path).st_mtime_ns, os.path.getsize(path))
                     for _, key in cls.SLOTS if (path := cls._path(kwargs.get(key))))

    def build(self, include_video_audio, **kwargs):
        from .backend.native.references import parse_groups
        groups = []
        for kind, key in self.SLOTS:
            path = self._path(kwargs.get(key))
            if not path:
                continue
            group = {f"{kind}_path": path}
            if kind == "video" and include_video_audio:
                group["audio_path"] = path
            groups.append(group)
        if not groups:
            raise ValueError("MAGI-2 R2V requires at least one image, video or audio reference.")
        return ({"groups": parse_groups(groups)},)


class MAGI2W4A8EncodeReferences:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_REF_LATENTS",)
    RETURN_NAMES = ("ref_latents",)
    FUNCTION = "encode"
    DESCRIPTION = "Encode chained R2V references (images/videos via Wan2.2 VAE, audio via EAR_VAE 44.1 kHz) for MAGI-2 · Sampler."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "references": ("MAGI2_REF_SPEC",),
                "vae": (choices_for("vae"), {
                    "tooltip": "Wan2.2_VAE.pth inside models/vae/ (models/magi2/ also supported) for image/video references.",
                }),
                "audio_decoder": (choices_for("audio_decoder"), {
                    "tooltip": "ear_vae folder or ear_vae_44k.pyt inside models/vae/ (models/magi2/ also supported) for audio references.",
                }),
            },
            "optional": {
                "audio_stats_override": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional path to audio_latent_stats.safetensors. Leave empty to auto-detect.",
                }),
            },
        }

    def encode(
        self,
        references: dict,
        vae: str,
        audio_decoder: str,
        audio_stats_override: str = "",
    ):
        from .backend.pipeline import encode_references

        vae_path = resolve_asset("vae", vae)
        aud_path = resolve_asset("audio_decoder", audio_decoder)
        code_dir = find_magi2_code_dir()
        return (
            encode_references(
                references,
                vae_path=vae_path,
                audio_decoder_path=aud_path,
                code_dir=code_dir,
                audio_stats_override=audio_stats_override,
            ),
        )


class MAGI2W4A8PromptFormat:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("prompt",)
    FUNCTION = "format"
    DESCRIPTION = "Convert MAGI-2 Prompt Guide @tags (@ImageN/@VideoN/@AudioN -> figure_N/video_N/audio_N), render official enhancer JSON to Markdown, or assemble structured 3-part prompts."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "Paste a Prompt Guide prompt (with @Image1/@Video1/@Audio1 tags) or an official MAGI-2 enhancer JSON caption.",
                }),
                "convert_at_tags": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Convert @ImageN/@FigureN -> figure_N, @VideoN -> video_N, @AudioN -> audio_N, @RefN -> ref_N (email-safe).",
                }),
                "render_json_to_markdown": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Detect official MAGI-2 enhancer JSON (global_layer/dynamic_layer or global_caption/shot_timeline) and render it to exact MAGI-2 Markdown.",
                }),
            },
            "optional": {
                "visual_and_subject": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "Style, setting, lighting, and subject description (or R2V identity anchors).",
                }),
                "action_and_camera": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "Chronological motion beats and camera movement matching the target clip duration.",
                }),
                "audio_and_dialogue": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "Spoken dialogue in quotes, SFX, ambience, or 'No music or speech.'",
                }),
                "constraints": ("STRING", {
                    "multiline": True,
                    "default": "",
                    "tooltip": "Optional continuity or negative/style constraints.",
                }),
            },
        }

    def format(
        self,
        prompt: str = "",
        convert_at_tags: bool = True,
        render_json_to_markdown: bool = True,
        visual_and_subject: str = "",
        action_and_camera: str = "",
        audio_and_dialogue: str = "",
        constraints: str = "",
    ):
        from .backend.prompt_format import format_magi2_prompt

        return (
            format_magi2_prompt(
                prompt=prompt,
                visual_and_subject=visual_and_subject,
                action_and_camera=action_and_camera,
                audio_and_dialogue=audio_and_dialogue,
                constraints=constraints,
                convert_at_tags=bool(convert_at_tags),
                render_json_to_markdown=bool(render_json_to_markdown),
            ),
        )


class MAGI2W4A8LoadLoRA:
    CATEGORY = "MAGI-2/loading"
    RETURN_TYPES = ("MAGI2_MODEL",)
    RETURN_NAMES = ("model",)
    FUNCTION = "load_lora"
    DESCRIPTION = "Attach a MAGI-2 LoRA in activation space. Chain multiple nodes to stack LoRAs."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MAGI2_MODEL",),
                "lora": (choices_for("lora"), {
                    "tooltip": "LoRA .safetensors in ComfyUI/models/loras or ComfyUI/models/magi2/loras. Subfolders are fine.",
                }),
                "strength": ("FLOAT", {"default": 1.0, "min": -2.0, "max": 2.0, "step": 0.05}),
            },
            "optional": {
                "lora_path_override": ("STRING", {
                    "default": "",
                    "advanced": True,
                    "tooltip": "Optional direct path to a LoRA .safetensors file outside ComfyUI's models/loras folder.",
                }),
                "skip_layers": ("STRING", {
                    "default": "auto",
                    "advanced": True,
                    "tooltip": "Layers that the LoRA leaves alone. auto = what works best for this file "
                               "(0,1,38,39 for DMD2 v3 and v4, else none). Or none, or numbers such as 0,1,38-39.",
                }),
                "first_step": ("INT", {
                    "default": 1, "min": 1, "max": 64, "advanced": True,
                    "tooltip": "The LoRA starts at this step. Before it the model works alone, in short steps as in a video of 16 steps, and decides "
                               "the scene and its motion. For a DMD2 LoRA try 5 with 8 steps. Needs euler and magi2_shifted for the short steps.",
                }),
                "last_step": ("INT", {
                    "default": 0, "min": 0, "max": 64, "advanced": True,
                    "tooltip": "The last step with the LoRA. 0 = up to the end.",
                }),
            },
        }

    def load_lora(self, model: dict, lora: str, strength: float = 1.0, lora_path_override: str = "", skip_layers: str = "auto",
                  first_step: int = 1, last_step: int = 0):
        from .backend.lora import parse_layers

        if str(skip_layers).strip().lower() not in ("", "auto", "none"):
            parse_layers(skip_layers)  # a typing mistake stops here, not after the text encoder
        lora_path = resolve_asset("lora", lora, lora_path_override)
        out = dict(model)
        out["loras"] = [*model.get("loras", []), {
            "path": lora_path, "strength": float(strength), "skip_layers": str(skip_layers),
            "first_step": int(first_step), "last_step": int(last_step),
        }]
        return (out,)


_SPEED_TO_CACHE_MODE = {
    "Exact": "Off (Exact)",
    "Balanced (1.5x)": "Expert Reuse (1.5x, Live Attn)",
    "Fast (1.5x)": "Fast (1.5x)",
    "Turbo (1.9x)": "Turbo (1.9x)",
}
_SPEED_MODES = list(_SPEED_TO_CACHE_MODE.keys())


def _fmt_elapsed(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    if s < 60:
        return f"{s}s"
    m, rem = divmod(s, 60)
    return f"{m}m {rem}s" if rem else f"{m}m"

_PROGRESSIVE_BPW_PRESETS = [
    "Auto",
    "Off",
    "1.60 bpw (Ternary 94GB, Fast)",
    "1.80 bpw (Ternary+2+4, Balanced)",
    "2.0 bpw (2-bit Pure, 118GB)",
    "2.25 bpw (2+4-bit Max Quality)",
]


class MAGI2LoadModel:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_MODEL",)
    RETURN_NAMES = ("model",)
    FUNCTION = "load"
    DESCRIPTION = "Load a MAGI-2 checkpoint cleanly. Only model and ram_gb are shown; low-level streaming knobs live under advanced inputs."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": (choices_for("model"), {
                    "tooltip": "Select qtip_2bit_sharded/ (recommended), qtip_15_mix_sharded/, w4a8_sharded/ or a single .safetensors file.",
                }),
                "ram_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 512.0, "step": 1.0,
                    "tooltip": "RAM that keeps parts of the model, so that less is read from the SSD. 0 = automatic: most of the RAM that is free now.",
                }),
            },
            "optional": {
                "vram_preset": (_VRAM_PRESETS, {
                    "default": "Auto (Detect GPU)", "advanced": True,
                    "tooltip": "Auto selects safe VRAM cache, expert batch, chunk, and VAE tile sizes.",
                }),
                "vram_cache_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 512.0, "step": 1.0, "advanced": True,
                    "tooltip": "GB of the model that stay on the card. Used only when vram_preset is Manual. Otherwise it is automatic, and the sampler shows the value.",
                }),
                "experts_per_batch": ("INT", {
                    "default": 64, "min": 8, "max": 256, "step": 8, "advanced": True,
                    "tooltip": "Experts unpacked at a time. Used only when vram_preset is Manual. Otherwise it is automatic, and the sampler shows the value.",
                }),
                "token_chunk": ("INT", {
                    "default": 1024, "min": 256, "max": 4096, "step": 256, "advanced": True,
                    "tooltip": "Rows computed at a time. Used only when vram_preset is Manual. Otherwise it is automatic.",
                }),
                "prefetch": ("BOOLEAN", {
                    "default": True, "advanced": True,
                    "tooltip": "Overlap SSD reads with GPU compute on a background thread.",
                }),
                "fast_grouped_mm": ("BOOLEAN", {
                    "default": True, "advanced": True,
                    "tooltip": "Use Triton grouped GEMM for MoE (falls back automatically if unavailable).",
                }),
                "direct_io": ("BOOLEAN", {
                    "default": True, "advanced": True,
                    "tooltip": "Use unbuffered pinned NVMe reads to avoid OS page-cache thrashing.",
                }),
                "model_path_override": ("STRING", {
                    "default": "", "advanced": True,
                    "tooltip": "Optional direct path to a .safetensors file or sharded directory on an external SSD.",
                }),
                "progressive_experts_dir": (choices_for("progressive_experts"), {
                    "default": "Auto", "advanced": True,
                    "tooltip": "Only for progressive non_moe backbones; leave Auto for QTIP/W4A8.",
                }),
                "progressive_bpw": (_PROGRESSIVE_BPW_PRESETS, {
                    "default": "Auto", "advanced": True,
                    "tooltip": "Target average bpw for progressive experts.",
                }),
                "keep_in_ram": ("BOOLEAN", {
                    "default": False, "advanced": True,
                    "tooltip": "Only for the QTIP versions, when you make several videos in a row. The experts in RAM stay there, locked, after a video: "
                               "the next one starts sooner. That RAM is not free for other programs until you make a video with this off or restart ComfyUI.",
                }),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(
        cls,
        model=None,
        model_path_override="",
        progressive_experts_dir="Auto",
        progressive_bpw="Auto",
    ):
        model_path_override = drop_old_code_dir(model_path_override)
        if model is None and not model_path_override:
            return "Choose a MAGI-2 model in the list. If the list is empty, run download_models.py."
        try:
            p = resolve_asset("model", model or "", model_path_override)
            if not is_valid_magi2_checkpoint(p):
                return f"Expected a .safetensors file or sharded directory with model.safetensors.index.json: {p}"
            sel = (progressive_experts_dir or "").strip()
            if sel not in ("", "Auto", "Off"):
                resolve_progressive_experts(p, sel, progressive_bpw or "Auto")
        except Exception as exc:
            return str(exc)
        return True

    def load(
        self,
        model: str,
        ram_gb: float = 0.0,
        vram_preset: str = "Auto (Detect GPU)",
        vram_cache_gb: float = 0.0,
        experts_per_batch: int = 64,
        token_chunk: int = 1024,
        prefetch: bool = True,
        fast_grouped_mm: bool = True,
        direct_io: bool = True,
        model_path_override: str = "",
        progressive_experts_dir: str = "Auto",
        progressive_bpw: str = "Auto",
        keep_in_ram: bool = False,
    ):
        from .backend.advisor import automatic_ram_gb
        from .backend.pipeline import SwapConfig

        model_path = resolve_asset("model", model, drop_old_code_dir(model_path_override))
        if not is_valid_magi2_checkpoint(model_path):
            raise FileNotFoundError(f"Invalid MAGI-2 checkpoint: {model_path}")
        prog_dir, prog_bpw = resolve_progressive_experts(model_path, progressive_experts_dir, progressive_bpw)
        code_dir = find_magi2_code_dir()
        # ComfyUI may reuse this bundle across prompts. EntroPack resolves
        # automatic RAM in the sampler, after the text encoder is unloaded.
        from .backend.entropack_ops import is_entropack_dir

        if float(ram_gb) <= 0 and not is_entropack_dir(model_path):
            ram_gb = automatic_ram_gb()
            print(f"[MAGI2-W4A8] ram_gb is on automatic: up to {ram_gb:g} GB of the free RAM", flush=True)
        swap = SwapConfig(
            vram_preset=vram_preset,
            experts_per_batch=int(experts_per_batch),
            token_chunk=int(token_chunk),
            prefetch=bool(prefetch),
            fast_grouped_mm=bool(fast_grouped_mm),
            ram_cache_gb=float(ram_gb),
            vram_cache_gb=float(vram_cache_gb),
            direct_io=bool(direct_io),
            keep_in_ram=bool(keep_in_ram),
        )
        return ({
            "model_path": model_path,
            "code_dir": code_dir,
            "swap": swap,
            "progressive_experts_dir": prog_dir,
            "progressive_bpw": prog_bpw,
        },)


class MAGI2EmptyLatent:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_LATENT",)
    RETURN_NAMES = ("latent",)
    FUNCTION = "create"
    DESCRIPTION = "Configure video size, duration, fps, and batch size (with optional I2V first_frame + VAE)."

    @classmethod
    def INPUT_TYPES(cls):
        vae_opts = ["auto", *choices_for("vae")]
        return {
            "required": {
                **_dimension_inputs(),
                "seconds": ("FLOAT", {
                    "default": 5.0, "min": 0.0, "max": 30.0, "step": 0.5,
                    "tooltip": "Clip length in seconds (0 generates a single frame).",
                }),
                "fps": ([12.5, 25.0], {"default": 12.5}),
                "batch_size": ("INT", {
                    "default": 1, "min": 1, "max": 16,
                    "tooltip": "Number of clips generated together (reads MoE weights from SSD once per step).",
                }),
            },
            "optional": {
                "first_frame": ("IMAGE", {
                    "tooltip": "Optional opening image for Image-to-Video (I2V).",
                }),
                "vae": ("VAE", {
                    "tooltip": "Optional native Load VAE wire. Leave unconnected to auto-detect Wan2.2_VAE.pth.",
                }),
                "vae_name": (vae_opts, {
                    "default": "auto", "advanced": True,
                    "tooltip": "Wan2.2_VAE.pth selector when encoding first_frame without a native VAE wire.",
                }),
                "guide_audio": ("AUDIO", {
                    "tooltip": "Optional voice, music or noise. It stays as it is, and the video is made for it. "
                               "Say in the prompt what one hears. If it is shorter than the clip, the model makes the rest.",
                }),
            },
        }

    @classmethod
    def VALIDATE_INPUTS(cls, width=None, height=None, fps=None):
        if fps is not None and float(fps) not in (12.5, 25.0):
            return "Choose 12.5 or 25.0 fps."
        return _check_dimensions(width, height)

    def create(
        self,
        width: int = 640,
        height: int = 352,
        seconds: float = 5.0,
        fps: float = 12.5,
        batch_size: int = 1,
        first_frame=None,
        vae=None,
        vae_name: str = "auto",
        guide_audio=None,
    ):
        encoded_sound = None
        if guide_audio is not None:
            if float(seconds) <= 0:
                raise ValueError("guide_audio needs a video: set seconds above 0.")
            from .backend.pipeline import encode_guide_audio

            decoders = choices_for("audio_decoder")
            ear = resolve_asset("audio_decoder", decoders[0] if decoders else "ear_vae")
            encoded_sound = encode_guide_audio(guide_audio, ear, find_magi2_code_dir())
        encoded_ff = None
        if first_frame is not None:
            from .backend.pipeline import encode_first_frame

            sel_vae = vae_name
            if not sel_vae or sel_vae == "auto":
                avail = choices_for("vae")
                sel_vae = avail[0] if avail else "Wan2.2_VAE.pth"
            vae_path = resolve_asset("vae", sel_vae)
            encoded_ff = encode_first_frame(vae_path, first_frame, int(width), int(height), find_magi2_code_dir())
        return ({
            "width": int(width),
            "height": int(height),
            "seconds": float(seconds),
            "fps": float(fps),
            "batch_size": int(batch_size),
            "first_frame": encoded_ff,
            "guide_audio": encoded_sound,
        },)


class MAGI2Sampler:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_SAMPLES", "STRING")
    RETURN_NAMES = ("samples", "report")
    FUNCTION = "sample"
    DESCRIPTION = "Clean MAGI-2 sampler with speed modes. Advanced knobs (shifts, attention backend, custom sampler/sigmas, R2V) stay collapsed."

    @staticmethod
    def _vae_path():
        """The Wan 2.2 VAE that enlarges a growing video, or None."""
        names = [n for n in choices_for("vae") if n.endswith(".pth") and "2.2" in n]
        try:
            return resolve_asset("vae", names[0]) if names else None
        except (FileNotFoundError, ValueError):
            return None

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MAGI2_MODEL",),
                "positive": ("MAGI2_COND",),
                "latent_image": ("MAGI2_LATENT",),
                "seed": ("INT", {"default": 42, "min": 0, "max": 0xFFFFFFFF}),
                "steps": ("INT", {"default": 16, "min": 1, "max": 32}),
                "sampler_name": (_MAGI2_SAMPLERS, {"default": "euler"}),
                "scheduler": (_MAGI2_SCHEDULERS, {"default": "magi2_shifted"}),
                "speed_mode": (_SPEED_MODES, {
                    "default": "Exact",
                    "tooltip": "Exact = full MoE; Balanced (1.5x) = Expert Reuse keeping Attention & Audio live; Fast/Turbo = residual step cache.",
                }),
            },
            "optional": {
                "live_metrics": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "Show the live TARA-style MAGI-2 stream & schedule monitor inside this node.",
                }),
                "top_k": ("INT", {"default": 8, "min": 1, "max": 8, "advanced": True}),
                "video_shift": ("FLOAT", {"default": 7.0, "min": 0.5, "max": 15.0, "step": 0.5, "advanced": True}),
                "audio_shift": ("FLOAT", {"default": 3.0, "min": 0.5, "max": 15.0, "step": 0.5, "advanced": True}),
                "attention_backend": (["Default", "Flash H8", "SageAttention", "Sol Sparse", "Spark", "Similar"], {
                    "default": "Default", "advanced": True,
                }),
                "spark_keep_percent": ("FLOAT", {
                    "default": 30.0, "min": 5.0, "max": 95.0, "step": 5.0, "advanced": True,
                    "tooltip": "Percentage of video blocks Spark reads exactly after warmup. Use 30% (default) for a balance of speed and accuracy, or 40% for higher fidelity to full attention at a slower speed.",
                }),
                "preview_step": ("INT", {"default": 0, "min": 0, "max": 64, "advanced": True}),
                "save_resume_checkpoint": ("BOOLEAN", {"default": False, "advanced": True}),
                "spark_warmup": (["Flash H8", "Kitchen Attention", "SageAttention"], {
                    "default": "Flash H8", "advanced": True,
                    "tooltip": "Attention for the first 20% of steps when using Spark. Kitchen Attention uses Comfy Kitchen INT8.",
                }),
                "sampler": ("SAMPLER", {"advanced": True}),
                "sigmas": ("SIGMAS", {"advanced": True}),
                "ref_latents": ("MAGI2_REF_LATENTS", {"advanced": True}),
                "grow": (["Off", "2 sizes", "3 sizes"], {
                    "default": "Off",
                    "tooltip": "Experimental, for large or long videos. The video starts small, where the scene is decided, and grows to its full size: "
                               "much faster. 2 sizes = the first third of the steps at half size. 3 sizes = half, then 75 %, then full (best with 8 steps). "
                               "Needs euler, magi2_shifted and Wan2.2_VAE.pth. For your own sizes use the Grow node.",
                }),
                "show_simulations": ("BOOLEAN", {
                    "default": False, "advanced": True,
                    "tooltip": "Draw live EntroPack bottleneck & what-if speedup curves inside this sampler monitor (zero cost when off).",
                }),
            },
            "hidden": {
                "unique_id": "UNIQUE_ID",
            },
        }

    def sample(
        self,
        model: dict,
        positive: dict,
        latent_image: dict,
        seed: int = 42,
        steps: int = 16,
        sampler_name: str = "euler",
        scheduler: str = "magi2_shifted",
        speed_mode: str = "Exact",
        live_metrics: bool = True,
        show_simulations: bool = False,
        top_k: int = 8,
        video_shift: float = 7.0,
        audio_shift: float = 3.0,
        attention_backend: str = "Default",
        spark_keep_percent: float = 30.0,
        preview_step: int = 0,
        save_resume_checkpoint: bool = False,
        sampler=None,
        sigmas=None,
        ref_latents=None,
        grow: str = "Off",
        unique_id=None,
        spark_warmup: str = "Flash H8",
    ):
        import time

        from .backend import times
        from .backend.monitor import gpu_vram_gb, notify
        from .backend.pipeline import sample_latents

        width = int(latent_image.get("width", 640))
        height = int(latent_image.get("height", 352))
        seconds = float(latent_image.get("seconds", 5.0))
        fps = float(latent_image.get("fps", 12.5))
        batch_size = int(latent_image.get("batch_size", 1))
        from .backend import small_start

        small_steps = latent_image.get("small_steps") or small_start.grow(str(grow), int(steps))
        first_frame = latent_image.get("first_frame")
        if seconds == 0.0:
            seconds, fps = 0.04, 12.5

        cache_mode = _SPEED_TO_CACHE_MODE.get(str(speed_mode), "Off (Exact)")
        emit = bool(live_metrics) and unique_id is not None
        total_layers = 40 * int(steps)
        t0 = time.time()

        if emit:
            notify(
                unique_id,
                phase="start",
                fit=None,
                cur=0,
                total=total_layers,
                step=0,
                steps=int(steps),
                layer=0,
                width=width,
                height=height,
                seconds=seconds,
                fps=fps,
                batch_size=batch_size,
                speed_mode=speed_mode,
                video_shift=float(video_shift),
                audio_shift=float(audio_shift),
            )

        pbar = None
        try:
            from comfy.utils import ProgressBar  # type: ignore

            pbar = ProgressBar(total_layers)
        except ImportError:
            pass

        def _on_progress(cur: int, total: int, preview=None) -> None:
            if pbar is not None:
                if preview is not None:
                    pbar.update_absolute(cur, total, preview=preview)
                else:
                    pbar.update_absolute(cur, total)
            if emit and total > 0:
                elapsed = time.time() - t0
                rate = cur / elapsed if elapsed > 0.1 else 0.0
                eta = (total - cur) / rate if rate > 0 else None
                step_num = min(int(steps), max(1, (cur - 1) // 40 + 1))
                layer_num = ((max(1, cur) - 1) % 40) + 1
                v_cur, v_peak = gpu_vram_gb()
                notify(
                    unique_id,
                    phase="running",
                    cur=int(cur),
                    total=int(total),
                    step=step_num,
                    steps=int(steps),
                    layer=layer_num,
                    elapsed_s=round(elapsed, 1),
                    eta_s=round(eta, 1) if eta is not None else None,
                    vram_cur_gb=v_cur,
                    vram_peak_gb=v_peak,
                )

        def _on_film(step: int, x0) -> None:
            from .backend.film import film

            picture, sharp = film(x0, fps)
            notify(unique_id, film=picture, film_sharp=sharp, film_step=int(step))

        import torch

        try:
            out = sample_latents(
                model, positive, width, height, seconds, fps,
                int(steps), int(top_k), int(seed),
                guide_audio=latent_image.get("guide_audio"), film_cb=_on_film if emit else None,
                plan_cb=(lambda plan: notify(unique_id, fit=plan)) if emit else None,
                first_frame=first_frame, progress_cb=_on_progress, cache_mode=cache_mode, batch_size=batch_size,
                sampler_name=sampler_name, scheduler=scheduler,
                video_shift=float(video_shift), audio_shift=float(audio_shift),
                sampler=sampler, sigmas=sigmas, ref_latents=ref_latents,
                attention_backend=attention_backend,
                save_resume_checkpoint=bool(save_resume_checkpoint),
                preview_step=int(preview_step),
                spark_keep_percent=float(spark_keep_percent),
                spark_warmup=spark_warmup,
                show_simulations=bool(show_simulations),
                sim_cb=(lambda d: notify(unique_id, entropack_sim=d)) if (emit and show_simulations) else None,
                local_seconds=latent_image.get("local_seconds"),
                small_steps=small_steps,
                vae_path=self._vae_path() if small_steps else None,
            )
        except torch.cuda.OutOfMemoryError as exc:
            from .backend.pipeline import longest_seconds

            card = torch.cuda.get_device_properties(0).total_memory / 2**30 - 1.0
            fits = longest_seconds(card, width, height, fps, int(batch_size))
            advice = (
                f"About {fits:g} seconds fit on your card at {width}x{height} and {fps:g} fps."
                if fits < seconds
                else "Close other programs that use the card, or choose a shorter or smaller video."
            )
            raise torch.cuda.OutOfMemoryError(
                f"The graphics card has too little memory for this video. {advice} Leave vram_preset at Auto. "
                f"({str(exc).splitlines()[0]})"
            ) from exc
        elapsed = time.time() - t0
        clips = int(out.get("batch_size", batch_size))
        if sampler is None and sigmas is None and ref_latents is None and not save_resume_checkpoint and not latent_image.get("local_seconds") and not small_steps:
            times.record(
                os.path.basename(str(model["model_path"])), str(speed_mode),
                times.tokens(width, height, seconds, fps), clips, int(steps), elapsed, str(attention_backend),
            )
        report = (
            f"Sampled {batch_size} clip(s) {width}x{height} @ {fps:g}fps ({steps} steps, speed_mode={speed_mode}, "
            f"seed={seed}) in {_fmt_elapsed(elapsed)} ({_fmt_elapsed(elapsed / max(1, batch_size))}/clip)."
        )
        if emit:
            v_cur, v_peak = gpu_vram_gb()
            notify(
                unique_id,
                phase="done",
                cur=total_layers,
                total=total_layers,
                step=int(steps),
                steps=int(steps),
                layer=40,
                elapsed_s=round(elapsed, 1),
                eta_s=0.0,
                vram_cur_gb=v_cur,
                vram_peak_gb=v_peak,
                report=report,
            )
        return (out, report)


class MAGI2Decode:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    RETURN_NAMES = ("images", "audio", "fps")
    FUNCTION = "decode"
    DESCRIPTION = "Decode MAGI-2 video + stereo audio cleanly. Auto-detects TurboVAED and EAR_VAE unless overridden under advanced inputs."

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "samples": ("MAGI2_SAMPLES",),
            },
            "optional": {
                "vae": ("VAE", {
                    "tooltip": "Optional native VAE wire (leave unconnected to auto-detect TurboVAED + EAR_VAE).",
                }),
                "video_decoder": (["auto", *choices_for("video_decoder")], {
                    "default": "auto", "advanced": True,
                    "tooltip": "auto takes the small, fast decoder. Wan2.2_VAE.pth is the full one: slower, with cleaner small faces.",
                }),
                "audio_decoder": (["auto", *choices_for("audio_decoder")], {
                    "default": "auto", "advanced": True,
                }),
                "tile_size": ("INT", {
                    "default": -1, "min": -1, "max": 2048, "step": 1, "advanced": True,
                }),
                "audio_stats_override": ("STRING", {"default": "", "advanced": True}),
                "clip_index": ("INT", {"default": 0, "min": 0, "max": 15, "advanced": True}),
            },
        }

    def decode(
        self,
        samples: dict,
        vae=None,
        video_decoder: str = "auto",
        audio_decoder: str = "auto",
        tile_size: int = -1,
        audio_stats_override: str = "",
        clip_index: int = 0,
    ):
        from .backend.pipeline import decode_samples
        from .backend.saved_clip import rescue

        sel_vid = video_decoder
        if not sel_vid or sel_vid == "auto":
            avail_v = choices_for("video_decoder")
            sel_vid = avail_v[0] if avail_v else "turbo_vae"
        sel_aud = audio_decoder
        if not sel_aud or sel_aud == "auto":
            avail_a = choices_for("audio_decoder")
            sel_aud = avail_a[0] if avail_a else "ear_vae"

        vid_path = resolve_asset("video_decoder", sel_vid)
        aud_path = resolve_asset("audio_decoder", sel_aud)
        with rescue(samples):
            return decode_samples(
                samples, vid_path, aud_path,
                tile_size=int(tile_size), audio_stats_override=audio_stats_override, clip_index=int(clip_index),
            )


class MAGI2Refiner:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_SAMPLES",)
    RETURN_NAMES = ("samples",)
    FUNCTION = "refine"
    DESCRIPTION = (
        "Optional, between the Sampler and Decode. Makes a finished 12.5 fps clip about twice as large and 25 fps, "
        "in one step. Uses the refiner of MAGI-2 Preview (7 GB in INT8, 13.5 GB in BF16) and its one-step LoRA. The sound stays the same."
    )

    @classmethod
    def INPUT_TYPES(cls):
        from .backend import refiner

        return {
            "required": {
                "samples": ("MAGI2_SAMPLES",),
                "positive": ("MAGI2_COND", {"tooltip": "The same prompt as the Sampler."}),
                "refiner": (refiner.choices(False),),
                "one_step_lora": (refiner.choices(True),),
                "size": (["Trained size (about 2.1x)", "Exactly 2x"], {
                    "tooltip": "Best from 896x512, which becomes 1920x1088. Faces change more when the clip is smaller."}),
                "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF}),
            },
            "optional": {
                "noise": ("INT", {"default": 220, "min": 1, "max": 600, "advanced": True,
                                  "tooltip": "How much is redrawn. 220 is what it was trained with; less stays closer to the clip."}),
                "text": (["Plain prompt", "Same as the Sampler"], {
                    "advanced": True, "tooltip": "The refiner was trained with the plain prompt. The other one saves a text encoding."}),
            },
        }

    def refine(self, samples, positive, refiner, one_step_lora, size, seed, noise=220, text="Plain prompt"):
        import time

        import comfy.model_management as mm
        import comfy.utils
        import torch

        from .backend import refiner as stage

        if float(samples["fps"]) != 12.5:
            raise ValueError("The refiner doubles the frames, so the clip must be made at 12.5 fps (Empty Latent node).")
        device = mm.get_torch_device()
        width, height = samples["width"], samples["height"]
        width, height = (width * 2, height * 2) if size == "Exactly 2x" else stage.trained_size(width, height)
        texts = positive.get("texts") or [positive["text"]]
        if text == "Plain prompt":
            from .backend.pipeline import encode_plain

            prompts = positive.get("prompts") or [positive["prompt"]]
            texts = encode_plain(resolve_asset("text_encoder", "auto"), prompts, find_magi2_code_dir())
        mm.unload_all_models()
        mm.soft_empty_cache()
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats(device)
        start = time.perf_counter()
        weights = stage.load(stage.where(refiner), stage.where(one_step_lora), device)
        ready = time.perf_counter()
        bar = comfy.utils.ProgressBar(stage.LAYERS)

        def tick(_):
            mm.throw_exception_if_processing_interrupted()
            bar.update(1)

        try:
            out = stage.refine(samples, texts, weights, width, height, seed, device, tick, noise)
        finally:
            del weights
            mm.soft_empty_cache()
        shape = out["video_lat"].shape
        peak = torch.cuda.max_memory_allocated(device) / 2**30 if device.type == "cuda" else 0
        print(f"[MAGI2-W4A8] Refiner: {width}x{height} at 25 fps, {shape[-3] * shape[-2] * shape[-1]:,} tokens in "
              f"{time.perf_counter() - ready:.1f}s, after {ready - start:.1f}s of loading | peak VRAM {peak:.1f} GiB", flush=True)
        return (out,)


class MAGI2LoadSavedClip:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_SAMPLES",)
    RETURN_NAMES = ("samples",)
    FUNCTION = "load"
    DESCRIPTION = "Opens a video that was saved because decoding failed. Connect it to MAGI-2 · Decode."

    @classmethod
    def INPUT_TYPES(cls):
        from .backend.saved_clip import FOLDER, names

        return {"required": {"file": (names(), {"tooltip": f"From the folder output/{FOLDER}. The newest comes first."})}}

    def load(self, file: str):
        from .backend.saved_clip import load

        return (load(file),)


class MAGI2LongVideo:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_LATENT",)
    RETURN_NAMES = ("latent",)
    FUNCTION = "apply"
    DESCRIPTION = (
        "Experimental. Faster long videos: every part looks only at the seconds around it, at the start of the video and "
        "at the prompt, not at the whole video. Put it between Empty Latent and Sampler."
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent": ("MAGI2_LATENT",),
                "seconds": ("FLOAT", {"default": 20.0, "min": 5.0, "max": 120.0, "step": 0.5, "tooltip": "Length of the whole video. Replaces the seconds of Empty Latent. The model was made for up to 30."}),
                "window_seconds": ("FLOAT", {"default": 10.0, "min": 1.0, "max": 30.0, "step": 0.5, "tooltip": "How many seconds every part looks at. Less is faster, more keeps people and places more alike."}),
                "start_seconds": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 5.0, "step": 0.1, "tooltip": "Every part also looks at this much from the start of the video, so that people and places stay the same. 0 = off."}),
                "whole_steps": ("INT", {"default": 1, "min": 0, "max": 50, "tooltip": "The first steps in full size look at the whole video, because they decide what is in the picture. More steps are safer and slower."}),
            },
        }

    def apply(self, latent, seconds, window_seconds, start_seconds, whole_steps):
        return ({**latent, "seconds": float(seconds), "local_seconds": (float(window_seconds), float(start_seconds), int(whole_steps))},)


class MAGI2SmallStart:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_LATENT",)
    RETURN_NAMES = ("latent",)
    FUNCTION = "apply"
    DESCRIPTION = (
        "Experimental. For large videos: the first steps run at a smaller size, where the scene is decided, and the others "
        "in full size. Faster, and fewer half-transparent doubles in long videos. Put it between Empty Latent and Sampler. "
        "Connect two of them for two smaller sizes. Uses Wan2.2_VAE.pth to enlarge the video."
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "latent": ("MAGI2_LATENT",),
                "small_steps": ("INT", {"default": 2, "min": 0, "max": 50, "tooltip": "How many of the first steps run at the smaller size. 0 = off."}),
                "scale": ("FLOAT", {"default": 0.5, "min": 0.25, "max": 1.0, "step": 0.05, "tooltip": "Size of the first steps. 0.5 = half the width and height."}),
            },
        }

    def apply(self, latent, small_steps, scale):
        stages = [*latent.get("small_steps", []), (int(small_steps), float(scale))]
        return ({**latent, "small_steps": [s for s in stages if s[0] > 0 and s[1] < 1]},)


class MAGI2HardwareAdvisor:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("MAGI2_SWAP", "STRING", "INT", "FLOAT", "FLOAT")
    RETURN_NAMES = ("swap", "summary", "tile_size", "ram_gb", "vram_cache_gb")
    FUNCTION = "advise"
    DESCRIPTION = (
        "Auto-detect GPU VRAM, system RAM, free disk, and installed MAGI-2 assets, then recommend "
        "(and 1-click apply) optimal quant, RAM cache, VRAM preset, attention backend, and decode tile_size."
    )

    @classmethod
    def INPUT_TYPES(cls):
        from .backend.advisor import GOALS, MODEL_CHOICES

        return {
            "required": {
                "goal": (list(GOALS), {"default": GOALS[0]}),
                "model_choice": (list(MODEL_CHOICES), {"default": MODEL_CHOICES[0]}),
            },
            "optional": {
                "override_vram_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 512.0, "step": 1.0, "advanced": True,
                    "tooltip": "Leave 0 to auto-detect your GPU VRAM, or enter another GPU size to preview recommendations.",
                }),
                "override_ram_gb": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 2048.0, "step": 4.0, "advanced": True,
                    "tooltip": "Leave 0 to auto-detect your system RAM, or enter another RAM size to preview recommendations.",
                }),
                "width": ("INT", {
                    "default": 0, "min": 0, "max": 4096, "step": 16,
                    "tooltip": "Width of the video you want. The panel shows how long it takes on this PC. 0 = the size recommended for the goal.",
                }),
                "height": ("INT", {
                    "default": 0, "min": 0, "max": 4096, "step": 16,
                    "tooltip": "Height of the video you want. 0 = the size recommended for the goal.",
                }),
                "seconds": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 30.0, "step": 0.5,
                    "tooltip": "Length of the video you want. 0 = the value in Empty Latent.",
                }),
                "fps": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 25.0, "step": 0.5,
                    "tooltip": "Frames per second of the video you want. 0 = the value in Empty Latent.",
                }),
            },
        }

    def advise(
        self,
        goal: str = "Balanced (Recommended)",
        model_choice: str = "Auto (Recommend Best)",
        override_vram_gb: float = 0.0,
        override_ram_gb: float = 0.0,
        width: int = 0,
        height: int = 0,
        seconds: float = 0.0,
        fps: float = 0.0,
    ):
        from .backend.advisor import detect_hardware, recommend_config, with_estimate
        from .backend.pipeline import SwapConfig

        hw = detect_hardware()
        if float(override_vram_gb) > 0:
            hw["vram_gb"] = float(override_vram_gb)
            hw["gpu_name"] = f"Override ({hw['vram_gb']:.0f} GiB VRAM)"
        if float(override_ram_gb) > 0:
            hw["ram_total_gb"] = float(override_ram_gb)
            hw["ram_avail_gb"] = float(override_ram_gb)

        rec = with_estimate(hw, recommend_config(hw, goal=goal, model_choice=model_choice), width, height, seconds, fps)
        swap = SwapConfig(
            vram_preset=rec["vram_preset"],
            experts_per_batch=int(rec["experts_per_batch"]),
            token_chunk=int(rec["token_chunk"]),
            prefetch=bool(rec["prefetch"]),
            fast_grouped_mm=bool(rec["fast_grouped_mm"]),
            ram_cache_gb=float(rec["ram_gb"]),
            vram_cache_gb=float(rec["vram_cache_gb"]),
            direct_io=bool(rec["direct_io"]),
        )
        return (
            swap,
            rec["summary_text"],
            int(rec["tile_size"]),
            float(rec["ram_gb"]),
            float(rec["vram_cache_gb"]),
        )


class MAGI2EntroPackBuilder:
    CATEGORY = "MAGI-2"
    RETURN_TYPES = ("STRING", "STRING", "FLOAT", "FLOAT")
    RETURN_NAMES = ("model_path", "summary", "estimated_gb", "effective_bpp")
    FUNCTION = "build"
    DESCRIPTION = (
        "Build a custom Mixed-BPP EntroPack model folder tailored to your RAM or disk budget "
        "by combining per-layer shards from the 5 published tiers (1.7b, 2b, 2.3b, 3b, 3.4b) "
        "with zero re-quantization. Preview mode is instant and downloads nothing."
    )

    @classmethod
    def INPUT_TYPES(cls):
        from .backend.entropack_builder import STRATEGIES

        return {
            "required": {
                "strategy": (
                    STRATEGIES,
                    {
                        "default": STRATEGIES[0],
                        "tooltip": (
                            "How to pick the quality of each MoE layer (L2-L37). "
                            "Edge-Protected upgrades early and late layers first within your size budget. "
                            "Auto (Fit My RAM) reads your free system RAM automatically."
                        ),
                    },
                ),
                "budget_gb": (
                    "FLOAT",
                    {
                        "default": 160.0,
                        "min": 114.0,
                        "max": 220.0,
                        "step": 1.0,
                        "tooltip": "Target maximum model size in GB (ignored by Auto and Custom modes).",
                    },
                ),
                "download_now": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": (
                            "Off = preview recipe only (instant, 0 bytes downloaded). "
                            "On = download only the 41 selected shards and write model.safetensors.index.json."
                        ),
                    },
                ),
            },
            "optional": {
                "output_dir": (
                    "STRING",
                    {
                        "default": "",
                        "advanced": True,
                        "tooltip": "Where to place the assembled entropack_* folder. Blank uses your first MAGI-2 models folder.",
                    },
                ),
                "custom_recipe": (
                    "STRING",
                    {
                        "default": "2-6:3.4, 7-32:2.3, 33-37:3.4",
                        "advanced": True,
                        "tooltip": "Used only when strategy is Custom Layer Recipe (e.g. '2-6:3.4, 7-32:2.3, 33-37:3.4').",
                    },
                ),
                "local_source_root": (
                    "STRING",
                    {
                        "default": "",
                        "advanced": True,
                        "tooltip": "Optional parent folder containing already-downloaded entropack_*_sharded folders to hardlink instead of re-downloading.",
                    },
                ),
                "ram_reserve_gb": (
                    "FLOAT",
                    {
                        "default": 12.0,
                        "min": 4.0,
                        "max": 64.0,
                        "step": 1.0,
                        "advanced": True,
                        "tooltip": "RAM kept free for Windows/Linux and ComfyUI in Auto (Fit My RAM) mode.",
                    },
                ),
            },
        }

    def build(
        self,
        strategy: str,
        budget_gb: float,
        download_now: bool,
        output_dir: str = "",
        custom_recipe: str = "2-6:3.4, 7-32:2.3, 33-37:3.4",
        local_source_root: str = "",
        ram_reserve_gb: float = 12.0,
    ):
        from pathlib import Path

        from .backend.entropack_builder import build_entropack_mix, plan_entropack_mix
        from .backend.paths import _folder_roots

        plan = plan_entropack_mix(
            strategy=strategy,
            budget_gb=float(budget_gb),
            custom_recipe=custom_recipe,
            ram_reserve_gb=float(ram_reserve_gb),
        )
        out_str = (output_dir or "").strip()
        if out_str:
            target = Path(out_str).expanduser().resolve()
        else:
            roots = _folder_roots(("magi2",))
            base = roots[0] if roots else Path.cwd() / "models" / "magi2"
            target = Path(base) / plan.suggested_folder_name()

        if download_now:
            src_root = (local_source_root or "").strip() or None
            built_path = build_entropack_mix(plan, target, local_source_root=src_root)
            summary = plan.format_summary(built_path, built=True)
            print(summary, flush=True)
            return (str(built_path), summary, round(plan.estimated_gb, 2), round(plan.effective_bpp, 3))

        summary = plan.format_summary(target, built=False)
        print(summary, flush=True)
        return (str(target), summary, round(plan.estimated_gb, 2), round(plan.effective_bpp, 3))


_REGISTRY = [
    # Clean V2 workflow nodes
    (MAGI2HardwareAdvisor, "MAGI-2 · Hardware Advisor"),
    (MAGI2EntroPackBuilder, "MAGI-2 · EntroPack Builder"),
    (MAGI2Refiner, "MAGI-2 · Refiner"),
    (MAGI2LoadModel, "MAGI-2 · Load Model"),
    (MAGI2EmptyLatent, "MAGI-2 · Empty Latent"),
    (MAGI2Sampler, "MAGI-2 · Sampler"),
    (MAGI2Decode, "MAGI-2 · Decode"),
    # Shared helpers (Text Encode, LoRA, Prompt & R2V, Batch)
    (MAGI2W4A8LoadLoRA, "MAGI-2 · Load LoRA"),
    (MAGI2W4A8TextEncode, "MAGI-2 · Text Encode"),
    (MAGI2W4A8PromptFormat, "MAGI-2 · Prompt Formatter"),
    (MAGI2W4A8PromptBatch, "MAGI-2 · Prompt Batch"),
    (MAGI2W4A8ReferenceMedia, "MAGI-2 · Reference Media (R2V)"),
    (MAGI2StudioReferences, "MAGI-2 · Studio Omni Reference"),
    (MAGI2W4A8EncodeReferences, "MAGI-2 · Encode References (R2V)"),
    (MAGI2W4A8DecodeBatch, "MAGI-2 · Decode Batch (All Clips)"),
    (MAGI2LoadSavedClip, "MAGI-2 · Load Saved Clip"),
    (MAGI2LongVideo, "MAGI-2 · Long Video (Experimental)"),
    (MAGI2SmallStart, "MAGI-2 · Grow: Own Sizes (Experimental)"),
    # Legacy V1 nodes kept for 100% backward compatibility with saved workflows
    (MAGI2W4A8BlockSwap, "MAGI-2 · Memory & Swap (Legacy)"),
    (MAGI2W4A8ModelLoader, "MAGI-2 · Load Model (Legacy)"),
    (MAGI2W4A8EncodeFrame, "MAGI-2 · Encode First Frame (Legacy)"),
    (MAGI2W4A8Sampler, "MAGI-2 · Sampler (Legacy)"),
    (MAGI2W4A8Decode, "MAGI-2 · Decode Video & Audio (Legacy)"),
]

NODE_CLASS_MAPPINGS = {cls.__name__: cls for cls, _ in _REGISTRY}
NODE_DISPLAY_NAME_MAPPINGS = {cls.__name__: title for cls, title in _REGISTRY}
