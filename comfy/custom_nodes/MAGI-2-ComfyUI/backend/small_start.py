"""The first steps at a smaller size.

The first steps decide what is in the picture and where. In a large, long video there are so many tokens that few
steps leave several half-transparent versions of the scene on top of each other. At half the size the model settles on
one, in a quarter of the time. The estimate of the clean video is then enlarged, gets the noise of the next step in
its new size, and the other steps add the details."""

from __future__ import annotations

import gc

import torch
from torch import Tensor


def small_grid(grid: tuple[int, int, int], scale: float) -> tuple[int, int, int]:
    return grid[0], max(1, round(grid[1] * scale)), max(1, round(grid[2] * scale))


DTYPE = torch.bfloat16  # of the VAE that enlarges between two stages
GROW = ["Off", "2 sizes", "3 sizes"]


def grow(choice: str, steps: int) -> list[tuple[int, float]]:
    """The stages of the sampler's ``grow`` option. 3 sizes with 8 steps: 1 at half size, up to step 6 at 75 %, 2 full."""
    if choice == "2 sizes":
        return [(max(1, round(steps / 3)), 0.5)]
    if choice == "3 sizes":
        return [(max(1, round(steps / 8)), 0.5), (steps - max(2, round(steps / 4)), 0.75)]
    return []


def grids(grid: tuple[int, int, int], stages: list[tuple[int, float]], steps: int) -> list[tuple[int, int, int]]:
    """The latent size of every step. A stage (3, 0.5) means: up to step 3 at half the size. Where several stages hold,
    the smallest counts. The last step always has the full size."""
    sizes = []
    for i in range(steps):
        scales = [scale for count, scale in stages if i < count and scale < 1 and i < steps - 1]
        sizes.append(small_grid(grid, min(scales)) if scales else tuple(grid))
    return sizes


def resize(latent: Tensor, height: int, width: int) -> Tensor:
    """[C, T, H, W] to another height and width, every frame on its own."""
    if latent.shape[-2:] == (height, width):
        return latent
    frames = latent.float().transpose(0, 1)
    smaller = height < latent.shape[-2]
    out = torch.nn.functional.interpolate(frames, (height, width), mode="bicubic", align_corners=False, antialias=smaller)
    return out.transpose(0, 1).to(latent.dtype)


def retime(video: Tensor, frames: int) -> Tensor:
    """[C, T, H, W] to another number of frames over the same time, in parts that fit on the card."""
    if video.shape[1] == frames:
        return video
    at = torch.linspace(0, video.shape[1] - 1, frames, device=video.device)
    low = at.floor().long().clamp(max=video.shape[1] - 2)
    part = (at - low).to(torch.float32)[None, :, None, None]
    return torch.lerp(video[:, low].float(), video[:, low + 1].float(), part).to(video.dtype)


@torch.no_grad()
def enlarge_picture(clean: Tensor, height: int, width: int, vae_path, stride: int = 16, frames: int | None = None) -> Tensor:
    """The same through the pictures: decode, enlarge, encode. Values between two latent pixels mean nothing to the
    model, and enlarging the latent itself leaves small blocks and bright edges."""
    from .native.vae2_2 import get_vae2_2

    vae = get_vae2_2(str(vae_path), clean.device, weight_dtype=DTYPE)
    try:
        small = vae.decode(clean[None].to(DTYPE))[0].float().cpu()
        if frames is not None and frames != clean.shape[1]:
            small = retime(small, 1 + (frames - 1) * 4)
        large = torch.empty(small.shape[0], small.shape[1], height * stride, width * stride)
        for lo in range(0, small.shape[1], 16):
            large[:, lo:lo + 16] = resize(small[:, lo:lo + 16].to(clean.device), height * stride, width * stride).cpu()
        del small
        return vae.encode(large.clamp_(-1, 1)[None].to(clean.device, DTYPE))[0].to(clean.dtype)
    finally:
        del vae
        gc.collect()
        if clean.is_cuda:
            torch.cuda.empty_cache()


def add_noise(clean: Tensor, noise: Tensor, t: float) -> Tensor:
    """The noisy video at time ``t``."""
    return clean * (1.0 - t) + noise * t
