"""Shared source media and native Comfy sampling for full-length H3 edits."""

import math

import av
import numpy as np
import torch
import torch.nn.functional as F

import comfy.samplers

from .SimpAIH3UpscaleLoop import (
    _decode_video, _sample_advanced, _sampler, _scheduler, _throw_if_interrupted,
    _trim_audio_to_frames,
)
from .SimpAIOptionalVideoPath import _file_hash, _load_audio_value, _resolve_video_path


def edit_inputs():
    return {
        "model": ("MODEL",), "clip": ("CLIP",), "vae": ("VAE",),
        "video": ("STRING", {"default": ""}),
        "seed": ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF}),
        "steps": ("INT", {"default": 20, "min": 1, "max": 100}),
        "sampler_name": (comfy.samplers.SAMPLER_NAMES,),
        "scheduler": (comfy.samplers.SCHEDULER_NAMES,),
    }


def video_fingerprint(video, mask_video=None, **kwargs):
    return _file_hash(_resolve_video_path(video)), _file_hash(_resolve_video_path(mask_video))


def read_video(video, *, mask=False):
    path = _resolve_video_path(video)
    if not path:
        raise ValueError("A mask video is required." if mask else "A source video is required.")
    with av.open(path) as container:
        if not container.streams.video:
            raise ValueError("The input has no video stream.")
        stream = container.streams.video[0]
        fps = float(stream.guessed_rate or stream.average_rate or 0)
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("Invalid source video frame rate.")
        frames = []
        first_pts = None
        for index, frame in enumerate(container.decode(stream)):
            if index % 16 == 0:
                _throw_if_interrupted()
            if frame.pts is not None:
                if first_pts is None:
                    first_pts = frame.pts - round(index / fps / float(stream.time_base))
                if abs((frame.pts - first_pts) * float(stream.time_base) - index / fps) > max(
                        1.5 * float(stream.time_base), 1e-5):
                    raise ValueError("H3 video edits require constant frame rate footage.")
            rgb = frame.to_ndarray(format="rgb24")
            if mask:
                if np.ptp(rgb, axis=-1).max() > 12:
                    raise ValueError("The SAM3 mask must be a grayscale video, not a color overlay.")
                rgb = rgb[..., :1] >= 128
            frames.append(torch.from_numpy(rgb))
        if not frames:
            raise ValueError("The selected video has no frames.")
        # Keep only byte-sized inputs outside the current sampling window.
        pixels = torch.stack(frames)
        del frames
    if mask:
        if not pixels.any():
            raise ValueError("The SAM3 mask is empty.")
        return pixels, fps, None
    if pixels.shape[1] % 2 or pixels.shape[2] % 2:
        raise ValueError("H.264 output requires even source dimensions.")
    audio = _load_audio_value(path, "Source audio", allow_missing_stream=True)
    return pixels, fps, _trim_audio_to_frames(audio, len(pixels), fps)


def resize(frames, width, height, mode="bilinear"):
    if frames.shape[1:3] == (height, width):
        return frames
    result = F.interpolate(frames.movedim(-1, 1), size=(height, width), mode=mode)
    return result.movedim(1, -1)


def sample_window(model, vae, positive, latent, seed, steps, sampler_name, scheduler, length):
    _throw_if_interrupted()
    sampled, _ = _sample_advanced(
        model, positive, _sampler(sampler_name), _scheduler(model, scheduler, steps, 1.0), latent, seed,
    )
    decoded = _decode_video(vae, sampled)
    if len(decoded) != length or not torch.isfinite(decoded).all():
        raise ValueError("H3 returned an incomplete or invalid video window.")
    return decoded, sampled
