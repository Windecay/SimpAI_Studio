# Copyright (c) 2026 SandAI. All Rights Reserved.
#
# Use of this source code is governed by the license in the LICENSE file at the root of this repository.
#
# Modified for MAGI-2-ComfyUI: only the sampling helpers used by the nodes, without the command-line pipeline.

"""Noise, clip lengths, image preparation and the Euler loop used by the ComfyUI nodes."""

from __future__ import annotations

import hashlib
import math
from typing import Optional

import numpy as np
import torch
from PIL import Image

from .sequence import Sequence
from .transformer import Magi2Transformer


def _snap(frames: float) -> float:
    """A frame count within 1e-6 of an integer counts as that integer."""
    return round(frames) if math.isclose(frames, round(frames), rel_tol=0.0, abs_tol=1e-6) else frames


def tail_frames(fps: float) -> int:
    """Preserve the source duration when doubling the 4k+1 decoded frame grid."""
    # Studio: a 25 fps source has one tail frame. At 50 fps the decoder
    # returns 8k+1 frames, so 2*(4k+2) requires three tail frames.
    return {25.0: 1, 50.0: 3}.get(fps, 0)


def latent_lengths(seconds: float, fps: float, stride: int) -> tuple[int, int]:
    """(video, audio) latent frames of a ``seconds`` request at ``fps``. The video VAE decodes 1 + stride * k frames,
    and the ``tail_frames`` after them make the clip at least ``seconds`` long (10 s at 25 fps: 63 latents, 249
    decoded frames, 250 saved; at 12.5 fps: 32 latents, 125 frames); the audio (44.1 kHz / 1024) covers the clip."""
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("the duration must be positive and finite")
    tail = tail_frames(fps)
    video = max(1, math.ceil((_snap(seconds * fps) - 1 - tail) / stride) + 1)
    clip = (1 + stride * (video - 1) + tail) / fps
    return video, max(1, math.ceil(clip * 44100 / 1024))


def resizecrop(image: Image.Image, th: int, tw: int) -> Image.Image:
    """Center-crop ``image`` to the th:tw aspect ratio."""
    w, h = image.size
    if w == tw and h == th:
        return image
    if h / w > th / tw:
        new_w, new_h = int(w), int(int(w) * th / tw)
    else:
        new_w, new_h = int(int(h) * tw / th), int(h)
    left, top = (w - new_w) / 2, (h - new_h) / 2
    return image.crop((left, top, (w + new_w) / 2, (h + new_h) / 2))


def _vae_input(frames: np.ndarray, device) -> torch.Tensor:
    """[T, H, W, 3] uint8 -> [1, 3, T, H, W] fp32 in [-1, 1]."""
    value = torch.as_tensor(frames).to(device).permute(3, 0, 1, 2).unsqueeze(0)
    return value.to(torch.float32).div_(127.5).sub_(1)


def sample_noise(shape, *, seed: int, stream: str, device) -> torch.Tensor:
    """fp32 standard normal noise of one stream ("base_video", "base_audio") of a request seed, drawn on the host from
    the stream's own generator: the same on every GPU."""
    digest = hashlib.sha256(f"{seed}:{stream}".encode()).digest()
    generator = torch.Generator("cpu").manual_seed(int.from_bytes(digest[:8], "little") & ((1 << 63) - 1))
    return torch.randn(shape, generator=generator).to(device)


def _shift(t: torch.Tensor, shift: float) -> torch.Tensor:
    return shift * t / (1 + (shift - 1) * t)


@torch.no_grad()
def denoise(
    model: Magi2Transformer,
    seq: Sequence,
    *,
    video: torch.Tensor,
    audio: torch.Tensor,
    first_frame: Optional[torch.Tensor],
    steps: int,
    video_shift: float,
    audio_shift: float,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Euler from noise video [C, T, H, W] / audio [A, 64] on the shifted schedules, every step
    x <- x - v(x, t) (t - t_next). ``first_frame`` [C, 1, H, W] (image-to-video) is held clean at time 0."""
    schedule = torch.linspace(1.0, 0.0, steps + 1, dtype=torch.float32)
    video_ts, audio_ts = _shift(schedule, video_shift), _shift(schedule, audio_shift)
    T = video.shape[1]

    def hold(x: torch.Tensor) -> torch.Tensor:
        return x if first_frame is None else torch.cat([first_frame.to(x), x[:, 1:]], dim=1)

    for i in range(steps):
        video = hold(video)
        video_t = video_ts[i].repeat(T)
        if first_frame is not None:
            video_t[0] = 0
        v_video, v_audio = seq.forward(model, video, video_t, audio, audio_t=float(audio_ts[i]))
        video = hold(video - v_video * (video_ts[i] - video_ts[i + 1]).to(video.device))
        audio = audio - v_audio * (audio_ts[i] - audio_ts[i + 1]).to(audio.device)
        print(f"[magi2] step {i + 1}/{steps}", flush=True)
    return video, audio
