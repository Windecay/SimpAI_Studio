# Copyright (c) 2026 SandAI. All Rights Reserved.
#
# Use of this source code is governed by the license in the LICENSE file at the root of this repository.
#
# Modified for MAGI-2-ComfyUI: bundled in backend/native with package-relative imports.
# SimpAI Studio: share bounded frame decoding with the native Comfy Qwen encoder.

"""Joint prompt / reference encoder: Qwen3.5-27B reads the reference images and videos and the prompt in one chat
message, and the DiT is conditioned on the hidden states (two layers below the top) of the prompt part.

The message is

    <rules> "ref_1 / figure_1: " <image> "\n" "ref_2 / video_1: " <video> "\n" "ref_3 / audio_1: [音频素材]\n" ...
    "User Prompt:\n" <prompt>

and the features are those of the tokens from the prompt on (the "suffix"). Audio has no Qwen input: its slot is a
text placeholder, the waveform reaches the DiT through the audio VAE.
"""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

import torch
from PIL import Image

from .references import FFMPEG, MAX_REFERENCE_SECONDS, load_image, media_seconds, video_size

# The conditioning text format, verbatim: changing (or translating) it changes the features.
RULES = (
    "以下是本次请求的参考素材。ref_N 是全局槽位编号；figure_N、video_N、\n"
    "audio_N 是各模态内的槽位编号。同一行两个编号指同一个参考槽位。\n"
    "请结合参考素材理解后面的 User Prompt。\n\n"
)
USER_PROMPT_LABEL = "User Prompt:"
USER_PROMPT_MARKER = "User Prompt:\n"
AUDIO_PLACEHOLDER = "[音频素材]"
# Qwen samples reference videos at 2 fps, at most 768 frames.
QWEN_VIDEO_FPS = 2.0
QWEN_MAX_VIDEO_FRAMES = 768
MIN_TRANSFORMERS = (5, 17)
MAX_PROMPT_TOKENS = 16384
FEATURE_LAYER = 61  # hidden_states[-3] of the 64 decoder layers
FEATURE_DIM = 5120


def check_transformers(version: str) -> None:
    """Qwen3.5 needs at least this release. Newer releases are accepted, so nobody has to downgrade ComfyUI."""
    found = tuple(int(n) for n in re.findall(r"\d+", version)[:2])
    if found < MIN_TRANSFORMERS:
        raise RuntimeError(
            f"the MAGI-2 text encoder needs transformers {'.'.join(map(str, MIN_TRANSFORMERS))} or newer, "
            f"found {version}. Update with: pip install -U transformers"
        )


def _size_value(size, name: str) -> int:
    value = getattr(size, name, None)
    return int(value if value is not None else size[name])


def _qwen_video_frames(path: str, processor) -> tuple[list[Image.Image], float]:
    """The first 30 s of ``path`` sampled at up to 2 fps, at the size Qwen's own resize gives it."""
    from transformers.models.qwen3_vl.video_processing_qwen3_vl import smart_resize

    width, height = video_size(path)
    seconds = media_seconds(path)
    if not seconds or not math.isfinite(seconds):
        raise ValueError(f"cannot find the duration of {path}")
    seconds = min(seconds, MAX_REFERENCE_SECONDS)
    visual = processor.video_processor
    max_frames = min(QWEN_MAX_VIDEO_FRAMES, visual.max_frames)
    fps = min(QWEN_VIDEO_FPS, (max_frames - 1) / seconds)
    height, width = smart_resize(
        num_frames=max(2, min(max_frames, math.ceil(seconds * fps))),
        height=height,
        width=width,
        temporal_factor=visual.temporal_patch_size,
        factor=visual.patch_size * visual.merge_size,
        min_pixels=_size_value(visual.size, "shortest_edge"),
        max_pixels=_size_value(visual.size, "longest_edge"),
    )
    return decode_qwen_frames(path, width, height, fps, max_frames), fps


def decode_qwen_frames(path, width, height, fps, max_frames):
    command = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-threads", "1", "-filter_threads", "1",
        "-t", f"{MAX_REFERENCE_SECONDS:g}", "-i", str(path), "-map", "0:V:0", "-an", "-sn",
        "-vf", f"fps={fps:.10f},scale={width}:{height}:flags=lanczos", "-frames:v", str(max_frames),
        "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ]  # fmt: skip
    stdout = subprocess.run(command, capture_output=True, check=True, timeout=120).stdout
    frame_bytes = width * height * 3
    if not stdout or len(stdout) % frame_bytes:
        raise ValueError(f"could not decode the Qwen frames of {path}")
    frames = [Image.frombytes("RGB", (width, height), stdout[i : i + frame_bytes]) for i in range(0, len(stdout), frame_bytes)]
    if len(frames) == 1:
        frames.append(frames[0].copy())
    return frames


def _find(ids: list[int], needle: list[int], after: int = 0) -> int:
    for index in range(after, len(ids) - len(needle) + 1):
        if ids[index : index + len(needle)] == needle:
            return index
    raise ValueError(f"missing Qwen marker {needle}")


def ensure_processor_chat_template(processor: Any, model_path: str | Path) -> None:
    """Populate ``processor.chat_template`` when ``chat_template.jinja`` is missing (transformers 5.x)."""
    if getattr(processor, "chat_template", None):
        return
    tok_ct = getattr(getattr(processor, "tokenizer", None), "chat_template", None)
    if tok_ct:
        processor.chat_template = tok_ct
        return
    jinja_path = Path(model_path) / "chat_template.jinja"
    if jinja_path.is_file():
        processor.chat_template = jinja_path.read_text(encoding="utf-8")
        return
    raise ValueError(
        f"Qwen3.5-27B processor at '{model_path}' has no chat_template. "
        "Download 'chat_template.jinja' and 'tokenizer_config.json' from Qwen/Qwen3.5-27B (or run download_models.py)."
    )


class JointTextEncoder:
    """Qwen3.5 features of the prompt, read with the reference media in context. With ``offload`` the weights stay
    on the host and move to ``device`` only while :meth:`encode` runs."""

    def __init__(self, model_path: str, device: torch.device | str, offload: bool = True) -> None:
        import transformers
        from transformers import AutoProcessor, Qwen3_5Model

        check_transformers(transformers.__version__)
        self.device, self.offload = device, offload
        self.processor = AutoProcessor.from_pretrained(model_path, local_files_only=True)
        ensure_processor_chat_template(self.processor, model_path)
        self.model = Qwen3_5Model.from_pretrained(
            model_path, dtype=torch.bfloat16, attn_implementation="sdpa", local_files_only=True
        )
        text = self.model.config.text_config
        if text.num_hidden_layers != 64 or text.hidden_size != FEATURE_DIM:
            raise ValueError("the text encoder must be Qwen3.5-27B: 64 decoder layers of width 5120")
        self.model = self.model.eval().requires_grad_(False)
        # Moving to the device keeps these host tensors, so offloading only has to point the module back at them.
        self._host = {name: t.data for name, t in self._tensors()}
        if not offload:
            self.model.to(device)

    def _tensors(self):
        return [*self.model.named_parameters(), *self.model.named_buffers()]

    def _to_host(self) -> None:
        for name, t in self._tensors():
            t.data = self._host[name]
        torch.cuda.empty_cache()

    def _inputs(self, prompt: str, groups: list[dict]) -> tuple[dict, int]:
        """Processor tensors of the joint message and the index of the first prompt token."""
        from transformers.video_utils import VideoMetadata

        content: list[dict[str, Any]] = [{"type": "text", "text": RULES}]
        counts = {"image": 0, "video": 0, "audio": 0}
        metadata = []
        for ordinal, group in enumerate(groups, 1):
            kind = next(k for k in ("image", "video", "audio") if k + "_path" in group)
            counts[kind] += 1
            name = {"image": "figure", "video": "video", "audio": "audio"}[kind]
            content.append({"type": "text", "text": f"ref_{ordinal} / {name}_{counts[kind]}: "})
            path = group[kind + "_path"]
            if kind == "image":
                content.append({"type": "image", "image": load_image(path)})
            elif kind == "video":
                frames, fps = _qwen_video_frames(path, self.processor)
                content.append({"type": "video", "video": frames})
                w, h = frames[0].size
                metadata.append(
                    VideoMetadata(
                        total_num_frames=len(frames),
                        fps=fps,
                        width=w,
                        height=h,
                        duration=len(frames) / fps,
                        frames_indices=list(range(len(frames))),
                    )
                )
            else:
                content.append({"type": "text", "text": AUDIO_PLACEHOLDER})
            content.append({"type": "text", "text": "\n"})
        content.append({"type": "text", "text": USER_PROMPT_MARKER + prompt})
        options: dict[str, Any] = {"cap_pixels_per_frame": False}
        if metadata:
            options.update(video_metadata=metadata, fps=QWEN_VIDEO_FPS)
        inputs = self.processor.apply_chat_template(
            [{"role": "user", "content": content}],
            tokenize=True,
            add_generation_prompt=False,
            return_dict=True,
            return_tensors="pt",
            processor_kwargs=options,
        )

        # The chat template tokenizes "\n" + prompt together (BPE may merge them) and trims trailing whitespace; the
        # transformer expects the two tokenized apart, so the tail after the label is rebuilt.
        tokenizer = self.processor.tokenizer
        ids = inputs["input_ids"][0].tolist()
        label = tokenizer.encode(USER_PROMPT_LABEL, add_special_tokens=False)
        separator = _find(ids, label) + len(label)
        end_marker = tokenizer.convert_tokens_to_ids("<|im_end|>")
        prompt_end = max((i for i in range(separator, len(ids)) if ids[i] == end_marker), default=len(ids))
        delimiter = tokenizer.encode("\n", add_special_tokens=False)
        prompt_ids = tokenizer.encode(prompt, add_special_tokens=False)
        if len(prompt_ids) > MAX_PROMPT_TOKENS:
            raise ValueError(f"at most {MAX_PROMPT_TOKENS} prompt tokens are supported, got {len(prompt_ids)}")
        tail = delimiter + prompt_ids
        for key in ("input_ids", "attention_mask", "mm_token_type_ids"):
            if key in inputs:
                old = inputs[key][0].tolist()
                fill = tail if key == "input_ids" else [int(key == "attention_mask")] * len(tail)
                inputs[key] = torch.tensor([old[:separator] + fill + old[prompt_end:]], dtype=inputs[key].dtype)
        return inputs, separator + len(delimiter)

    def _embed(self, inputs: dict) -> tuple[torch.Tensor, torch.Tensor]:
        """Input embeddings and 3D positions, the vision tower run one image / video at a time (HF batches them all
        and keeps their features through every layer)."""
        model, ids = self.model, inputs["input_ids"]
        embeds = model.get_input_embeddings()(ids)
        for kind, key in (("image", "pixel_values"), ("video", "pixel_values_videos")):
            if key not in inputs:
                continue
            grid_thw = inputs[f"{kind}_grid_thw"]
            slots = (
                (ids[0] == getattr(model.config, f"{kind}_token_id"))
                .nonzero()
                .squeeze(1)
                .split((grid_thw.prod(-1) // model.visual.spatial_merge_size**2).tolist())
            )
            for pixels, grid, at in zip(inputs[key].split(grid_thw.prod(-1).tolist()), grid_thw.split(1), slots):
                features = getattr(model, f"get_{kind}_features")(pixels.to(self.device), grid, return_dict=True)
                embeds[0, at] = features.pooler_output[0].to(embeds.dtype)
        positions = model.compute_3d_position_ids(
            input_ids=ids,
            inputs_embeds=embeds,
            image_grid_thw=inputs.get("image_grid_thw"),
            video_grid_thw=inputs.get("video_grid_thw"),
            attention_mask=inputs["attention_mask"],
            mm_token_type_ids=inputs["mm_token_type_ids"],
        )
        return embeds, positions

    @torch.inference_mode()
    def encode(self, prompt: str, groups: list[dict]) -> torch.Tensor:
        """[L, 5120] bf16 features of the prompt tokens (on the host)."""
        inputs, prompt_start = self._inputs(prompt, groups)
        inputs = {
            k: v if k.startswith("pixel_values") else v.to(self.device)
            for k, v in inputs.items()
            if isinstance(v, torch.Tensor)
        }
        if self.offload:
            self.model.to(self.device)
        try:
            embeds, positions = self._embed(inputs)
            result = self.model(
                inputs_embeds=embeds,
                position_ids=positions,
                attention_mask=inputs["attention_mask"],
                use_cache=False,
                output_hidden_states=True,
            )
            feature = result.hidden_states[-3][0, prompt_start:].to(device="cpu", dtype=torch.bfloat16)
        finally:
            if self.offload:
                self._to_host()
        if not torch.isfinite(feature).all():
            raise ValueError("the text encoder returned nonfinite features")
        return feature
