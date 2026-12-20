"""Preparing a reference picture exactly as the adapter's training did (PIL + numpy only, no torch).

A reference is at most 0.5 megapixels (2,048 tokens): the aspect ratio is kept, both sides are floored to multiples
of 16 (one latent token), a centre crop removes at most 15 pixels. A smaller picture is not enlarged.
Transparency is put on white and the alpha is the foreground mask.

Token masks: a token is foreground when the mean of its 16 x 16 pixel block is at least the threshold. The image
then reads only the keys of the foreground tokens; the reference itself is still encoded whole."""
from __future__ import annotations

import math

import numpy as np

TOKEN = 16
REF_MAX_PIXELS = 524_288          # 0.5 MP = 2,048 tokens
MASK_THRESHOLD = 0.5
OPAQUE_FROM = 250                 # an alpha channel whose minimum is at least this counts as "no transparency"


def _resample():
    from PIL import Image
    return getattr(Image, "Resampling", Image).LANCZOS


def to_rgb(img):
    """RGB on white for pictures with transparency -> (rgb, alpha uint8 [H, W] or None)"""
    from PIL import Image
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        alpha = np.asarray(rgba.getchannel("A"))
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        rgb = Image.alpha_composite(bg, rgba).convert("RGB")
        return rgb, (alpha if alpha.min() < OPAQUE_FROM else None)
    return img.convert("RGB"), None


def open_picture(path):
    """A picture file -> (rgb, alpha or None), upright (EXIF orientation applied; training pictures carried none)."""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im) or im
        return to_rgb(im)


def ref_size(width: int, height: int, max_pixels: int = REF_MAX_PIXELS) -> tuple:
    s0 = min(1.0, math.sqrt(max_pixels / (width * height)))
    return max(TOKEN, int(width * s0) // TOKEN * TOKEN), max(TOKEN, int(height * s0) // TOKEN * TOKEN)


def fit_ref(img, max_pixels: int = REF_MAX_PIXELS) -> tuple:
    """(PIL picture of at most max_pixels with sides multiples of 16, geometry (scaled w, scaled h, x0, y0, x1, y1):
    the crop inside the scaled picture)"""
    w, h = img.size
    rw, rh = ref_size(w, h, max_pixels)
    s = max(rw / w, rh / h)
    nw, nh = max(rw, int(math.ceil(w * s))), max(rh, int(math.ceil(h * s)))
    im = img.resize((nw, nh), _resample())
    x0, y0 = (nw - rw) // 2, (nh - rh) // 2
    box = (x0, y0, x0 + rw, y0 + rh)
    return im.crop(box), (nw, nh) + box


def fit_mask(alpha: np.ndarray, size: tuple, box: tuple) -> np.ndarray:
    """an alpha array of the source picture through the same resize + crop as the picture -> [0, 1] float32"""
    from PIL import Image
    im = Image.fromarray(np.asarray(alpha, dtype=np.uint8))
    return np.asarray(im.resize(size, _resample()).crop(box), dtype=np.float32) / 255.0


def grid(width: int, height: int) -> tuple:
    """(token rows, token columns) of a picture of this size"""
    return height // TOKEN, width // TOKEN


def token_mask_from_pixels(mask: np.ndarray, thr: float = MASK_THRESHOLD) -> np.ndarray:
    """[H, W] in [0, 1] -> flat bool [H/16 * W/16], row-major (the latent's flatten order)"""
    H, W = mask.shape
    th, tw = H // TOKEN, W // TOKEN
    m = np.asarray(mask, dtype=np.float64)[:th * TOKEN, :tw * TOKEN].reshape(th, TOKEN, tw, TOKEN).mean((1, 3))
    return (m >= thr).reshape(-1)


def pixels(img) -> np.ndarray:
    """PIL RGB -> float32 [H, W, 3] in [0, 1] (ComfyUI's IMAGE layout without the batch axis)"""
    return np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0


# ---------------------------------------------------------------------------------------------------------------------
# ComfyUI IMAGE / MASK arrays (numpy views of them; the node converts the tensors)

def image_to_pil(image: np.ndarray):
    """IMAGE [H, W, C] in [0, 1] -> PIL RGB (8-bit values are recovered exactly from x / 255)"""
    from PIL import Image
    return Image.fromarray(np.clip(np.round(np.asarray(image, dtype=np.float32)[:, :, :3] * 255.0), 0, 255).astype(np.uint8), "RGB")


def alpha_from_mask(mask, size: tuple):
    """ComfyUI MASK [H, W] (1 = transparent / painted out, Load Image's convention) -> (alpha uint8 or None, note).
    None: no mask, a mask of another size (Load Image gives 64 x 64 zeros for an opaque picture) or nothing masked."""
    if mask is None:
        return None, ""
    m = np.asarray(mask, dtype=np.float32)
    if m.ndim == 3:
        m = m[0]
    if tuple(m.shape) != (size[1], size[0]):
        blank = m.size <= 64 * 64 and float(np.abs(m).max()) == 0.0
        return None, "" if blank else f"mask {m.shape[1]}x{m.shape[0]} does not match the picture {size[0]}x{size[1]}: ignored"
    alpha = np.clip(np.round((1.0 - m) * 255.0), 0, 255).astype(np.uint8)
    return (alpha, "") if alpha.min() < OPAQUE_FROM else (None, "")


def whiten_transparent(rgb, alpha: np.ndarray):
    """Paint the fully transparent pixels white. Load Image keeps whatever colour a PNG stores under its transparent
    area (often black), while training put transparency on white. Only alpha 0 is touched, so a picture that is
    already on white (or partly transparent edges) is left exactly as it is."""
    from PIL import Image
    a = np.asarray(rgb, dtype=np.uint8)
    hole = np.asarray(alpha) == 0
    if not hole.any():
        return rgb
    a = a.copy()
    a[hole] = 255
    return Image.fromarray(a, "RGB")
