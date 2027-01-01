"""A small moving picture of the clip after every step.

Sharp with a small decoder for Wan 2.2, whose latents MAGI-2 shares: lighttaew2_2 by LightX2V
(https://huggingface.co/lightx2v/Autoencoders) or taew2_2 by madebyollin (https://github.com/madebyollin/taehv).
Without such a file: rough colours, computed directly from the latents."""

from __future__ import annotations

import base64
import io

import torch
from PIL import Image

from .paths import find_tiny_decoder

_WIDTH = 448
# Mean and spread of the Wan 2.2 latents, as in native/vae2_2.py
_MEAN = (
    -0.2289, -0.0052, -0.1323, -0.2339, -0.2799, 0.0174, 0.1838, 0.1557,
    -0.1382, 0.0542, 0.2813, 0.0891, 0.1570, -0.0098, 0.0375, -0.1825,
    -0.2246, -0.1207, -0.0698, 0.5109, 0.2665, -0.2108, -0.2158, 0.2502,
    -0.2055, -0.0322, 0.1109, 0.1567, -0.0729, 0.0899, -0.2799, -0.1230,
    -0.0313, -0.1649, 0.0117, 0.0723, -0.2839, -0.2083, -0.0520, 0.3748,
    0.0152, 0.1957, 0.1433, -0.2944, 0.3573, -0.0548, -0.1681, -0.0667,
)
_STD = (
    0.4765, 1.0364, 0.4514, 1.1677, 0.5313, 0.4990, 0.4818, 0.5013,
    0.8158, 1.0344, 0.5894, 1.0901, 0.6885, 0.6165, 0.8454, 0.4978,
    0.5759, 0.3523, 0.7135, 0.6804, 0.5833, 1.4146, 0.8986, 0.5659,
    0.7069, 0.5338, 0.4889, 0.4917, 0.4069, 0.4999, 0.6866, 0.4093,
    0.5709, 0.6065, 0.6415, 0.4944, 0.5726, 1.2042, 0.5458, 1.6887,
    0.3971, 1.0600, 0.3943, 0.5537, 0.5444, 0.4089, 0.7468, 0.7744,
)
_MAX_FRAMES = 96
_CHUNK = 8
_WARM_UP = 3
_TINY = None


# Measured on real clips: 48 latent channels -> red, green, blue (0..1). The last row is the offset.
_RGB = (
    (-0.0022, -0.0083, -0.0099),
    (-0.0509, -0.0353, -0.0294),
    (-0.0043, 0.0004, 0.0008),
    (-0.0073, -0.0246, -0.0082),
    (-0.0037, -0.0008, 0.0001),
    (-0.0019, -0.0005, 0.0083),
    (-0.0001, -0.0003, 0.0026),
    (-0.0019, -0.0028, 0.0061),
    (0.0011, 0.0022, 0.0106),
    (-0.0349, -0.0214, -0.0224),
    (-0.0036, -0.0028, -0.0006),
    (-0.0242, 0.0263, 0.0282),
    (0.0119, 0.0015, 0.0067),
    (0.0012, 0.0098, 0.0075),
    (-0.0020, 0.0050, 0.0045),
    (-0.0082, -0.0019, 0.0030),
    (0.0201, 0.0119, 0.0049),
    (-0.0018, -0.0011, 0.0004),
    (-0.0015, -0.0191, -0.0230),
    (0.0148, -0.0013, -0.0023),
    (0.0076, 0.0004, 0.0026),
    (0.0290, 0.0275, 0.0839),
    (0.0139, 0.0082, -0.0091),
    (0.0010, 0.0008, 0.0001),
    (-0.0029, -0.0122, -0.0035),
    (-0.0224, -0.0101, 0.0017),
    (0.0118, 0.0089, -0.0008),
    (-0.0186, -0.0234, -0.0143),
    (0.0017, 0.0047, 0.0021),
    (-0.0071, -0.0002, -0.0015),
    (-0.0013, 0.0089, 0.0134),
    (0.0097, 0.0027, -0.0026),
    (0.0054, -0.0064, 0.0092),
    (-0.0062, -0.0095, 0.0000),
    (-0.0225, -0.0084, -0.0048),
    (0.0056, 0.0072, -0.0016),
    (-0.0207, -0.0118, -0.0055),
    (0.0468, 0.0581, 0.0661),
    (-0.0169, -0.0040, -0.0005),
    (-0.0626, -0.0537, -0.0059),
    (-0.0052, -0.0008, 0.0022),
    (0.0248, 0.0426, 0.0633),
    (0.0043, 0.0046, 0.0051),
    (-0.0106, -0.0034, -0.0195),
    (0.0127, 0.0127, 0.0080),
    (0.0022, 0.0008, 0.0028),
    (0.0064, -0.0153, -0.0098),
    (-0.0188, -0.0009, -0.0062),
    (0.4932, 0.4431, 0.4236),
)


def _colours(x0: torch.Tensor) -> torch.Tensor:
    """Latents [C, T, H, W] -> rough colours [T, H, W, 3] in 0..1."""
    x = x0.detach().float().cpu()
    table = torch.tensor(_RGB, dtype=torch.float32)
    return (torch.einsum("cthw,cr->thwr", x, table[:-1]) + table[-1]).clamp(0, 1)


def _tiny_decoder(device: torch.device):
    """ComfyUI's small decoder for Wan 2.2, or None when there is no file for it."""
    global _TINY
    path = find_tiny_decoder()
    if path is None:
        return None
    if _TINY is None or _TINY[0] != path:
        from comfy.taesd.taehv import TAEHV  # type: ignore
        from safetensors.torch import load_file

        model = TAEHV(48)
        model.load_state_dict(load_file(str(path)))
        _TINY = (path, model.eval().requires_grad_(False))
    return _TINY[1].to(device, torch.float16 if device.type == "cuda" else torch.float32)


def _size(h: int, w: int, edge: int = _WIDTH) -> tuple[int, int]:
    """Height and width of the picture on screen."""
    return (max(1, round(edge * h / w)), edge) if w >= h else (edge, max(1, round(edge * w / h)))


@torch.inference_mode()
def _sharp(x0: torch.Tensor, edge: int = _WIDTH) -> torch.Tensor | None:
    """Latents -> small frames [T, H, W, 3] through the small decoder, a few latents at a time to save memory."""
    model = _tiny_decoder(x0.device)
    if model is None:
        return None
    try:
        x = x0.detach().float()
        if _TINY is not None and _TINY[0].name.startswith("light"):  # these read latents before normalisation
            mean, std = (torch.tensor(t).view(-1, 1, 1, 1).to(x) for t in (_MEAN, _STD))
            x = x * std + mean
        x = x.to(next(model.parameters()).dtype)
        total, size, parts = x.shape[1], _size(*x.shape[2:], edge), []
        for start in range(0, total, _CHUNK):
            first = max(0, start - _WARM_UP)  # the decoder looks back in time
            out = model.decode(x[None, :, first : start + _CHUNK])[0].movedim(1, 0).float()
            out = out[0 if start == 0 else 4 * (start - first) - 3 :]
            parts.append(torch.nn.functional.interpolate(out, size=size, mode="area").clamp(0, 1).cpu())
        return torch.cat(parts).movedim(1, -1)
    finally:
        model.cpu()


@torch.inference_mode()
def studio_preview_strip(x0: torch.Tensor, fps: float, edge: int) -> tuple[Image.Image, int, str]:
    """Pack one step into one RGB image. Studio splits the long axis into equal frames."""
    x = x0.detach()
    count = min(40, max(2, round((4 * (x.shape[1] - 1) + 1) * 8 / fps)))
    # Bound decoder work independently of output length and resolution.
    if x.shape[1] > 25:
        indices = torch.linspace(0, x.shape[1] - 1, 25, device=x.device).round().long()
        x = x.index_select(1, indices)
    frames = None
    if x.is_cuda and torch.cuda.mem_get_info(x.device)[0] >= 1024**3:
        try:
            h, w = x.shape[-2:]
            if max(h, w) > 40:
                size = tuple(max(1, round(n * 40 / max(h, w))) for n in (h, w))
                x = torch.nn.functional.interpolate(x.movedim(1, 0), size=size, mode='bilinear').movedim(0, 1)
            frames = _sharp(x, edge)
        except Exception as exc:
            print(f"[MAGI-2] Tiny decoder unavailable, using latent colours: {exc}", flush=True)
    decoder = 'tiny' if frames is not None else 'latent-rgb'
    if frames is None:
        rough = _colours(x).movedim(-1, 1)
        frames = torch.nn.functional.interpolate(rough, size=_size(*rough.shape[2:], edge), mode='bilinear').movedim(1, -1)
    indices = torch.linspace(0, len(frames) - 1, min(count, len(frames))).round().long()
    pixels = frames.index_select(0, indices).clamp_(0, 1).mul_(255).round_().byte().numpy()
    # 40 x 384 stays within WebP's 16383-pixel limit. Keep the original frame order.
    n, h, w, _ = pixels.shape
    strip = pixels.reshape(n * h, w, 3) if h > w else pixels.transpose(1, 0, 2, 3).reshape(h, n * w, 3)
    return Image.fromarray(strip), n, decoder


def film(x0: torch.Tensor, fps: float) -> tuple[str, bool]:
    """The clip as an animated WebP (a data URL), and whether it is sharp."""
    try:
        frames = _sharp(x0)
    except Exception as exc:  # a preview must never stop the video
        print(f"[MAGI-2] Sharp preview not available, showing rough colours: {exc}")
        frames = None
    sharp = frames is not None
    if frames is None:
        rough = _colours(x0).movedim(-1, 1)
        frames = torch.nn.functional.interpolate(rough, size=_size(*rough.shape[2:]), mode="bicubic").clamp(0, 1).movedim(1, -1)
        fps = float(fps) / 4
    skip = -(-len(frames) // _MAX_FRAMES)
    frames = (frames[::skip] * 255).round().to(torch.uint8).numpy()
    pictures = [Image.fromarray(f) for f in frames]
    out = io.BytesIO()
    pictures[0].save(out, "WEBP", save_all=len(pictures) > 1, append_images=pictures[1:],
                     duration=max(20, round(1000 * skip / float(fps))), loop=0, quality=60, method=0)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode(), sharp
