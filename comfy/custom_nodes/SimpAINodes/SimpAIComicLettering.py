"""Shared mask preparation and pixel compositing for the Scene lettering workflows."""

import json
import math

import cv2
import numpy as np
import torch
import torch.nn.functional as F


MIN_MASK_GROWTH_PX = 12
MAX_MASK_GROWTH_PX = 48
MASK_GROWTH_RATIO = 0.12


def _point(values, count):
    if not isinstance(values, list) or len(values) != count or any(
        type(value) is not int or value < 0 or value > 1000 for value in values
    ):
        raise ValueError("Invalid lettering region coordinates.")
    return values


def _allowed_mask(regions, w, h):
    allowed = np.zeros((h, w), dtype=np.uint8)
    for region in regions:
        if not isinstance(region, dict):
            raise ValueError("Invalid lettering region.")
        replacement = region.get("replacement", "")
        if not isinstance(replacement, str) or len(replacement) > 280:
            raise ValueError("Invalid replacement text.")
        if not replacement.strip():
            continue
        l, t, r, b = _point(region.get("bbox"), 4)
        if l >= r or t >= b:
            raise ValueError("A lettering region is empty.")
        x0, y0 = math.floor(l * w / 1000), math.floor(t * h / 1000)
        x1, y1 = math.ceil(r * w / 1000), math.ceil(b * h / 1000)
        region_mask = np.zeros((h, w), dtype=np.uint8)
        outline = region.get("polygon")
        if outline is None:
            region_mask[y0:y1, x0:x1] = 1
        else:
            if not isinstance(outline, list) or not 3 <= len(outline) <= 8:
                raise ValueError("Invalid lettering outline.")
            points = []
            for point in outline:
                x, y = _point(point, 2)
                if not l <= x <= r or not t <= y <= b:
                    raise ValueError("A lettering outline exceeded its box.")
                points.append([min(x1 - 1, round(x * w / 1000)), min(y1 - 1, round(y * h / 1000))])
            cv2.fillPoly(region_mask, [np.asarray(points, dtype=np.int32)], 1)
        region_size = max(1, min(x1 - x0, y1 - y0))
        image_scale = min(w, h) / 1024
        minimum_growth = max(2, round(MIN_MASK_GROWTH_PX * image_scale))
        maximum_growth = max(minimum_growth, round(MAX_MASK_GROWTH_PX * image_scale))
        growth = max(minimum_growth, round(region_size * MASK_GROWTH_RATIO))
        growth = min(maximum_growth, growth)
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (growth * 2 + 1, growth * 2 + 1),
        )
        allowed |= cv2.dilate(region_mask, kernel)
    if not allowed.any():
        raise ValueError("Apply at least one replacement in the lettering editor.")
    return allowed


class SimpAIComicLetteringPrepare:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image": ("IMAGE",),
            "plan": ("STRING", {"multiline": True}),
            "family": (["moss", "ideogram"],),
        }}

    RETURN_TYPES = ("IMAGE", "MASK", "STRING", "INT", "INT", "MASK")
    RETURN_NAMES = ("sampling_image", "noise_mask", "model_prompt", "width", "height", "composite_mask")
    CATEGORY = "SimpAI/Image/Lettering"
    FUNCTION = "prepare"

    def prepare(self, image, plan, family):
        if image.shape[0] != 1 or not isinstance(plan, str) or not 0 < len(plan) <= 64000:
            raise ValueError("Lettering requires one source image and an applied plan.")
        manifest = json.loads(plan)
        h, w = image.shape[1:3]
        if (not isinstance(manifest, dict) or manifest.get("version") != 1 or
                manifest.get("image_size") != [w, h] or manifest.get("family") != family):
            raise ValueError("The lettering plan does not match this source size or model.")
        regions, prompt = manifest.get("regions"), manifest.get("model_prompt")
        if not isinstance(regions, list) or not 1 <= len(regions) <= 48 or not isinstance(prompt, str) or not prompt:
            raise ValueError("Apply a valid lettering plan before sending the workflow.")
        allowed = _allowed_mask(regions, w, h)
        pw, ph = (w + 31) // 32 * 32, (h + 31) // 32 * 32
        # The original geometry never moves. Padding is removed after decoding.
        source = F.pad(image[..., :3].movedim(-1, 1), (0, pw - w, 0, ph - h), mode="replicate").movedim(1, -1)
        mask = torch.from_numpy(allowed.astype(np.float32)).to(image.device)[None]
        sampling = F.pad(mask, (0, pw - w, 0, ph - h))
        distance = cv2.distanceTransform(np.pad(allowed, 1), cv2.DIST_L2, 5)[1:-1, 1:-1]
        # Feather inward only; any pixel outside the expanded lettering region is copied from the source.
        blend = np.minimum(distance / 3, 1) * allowed
        composite = torch.from_numpy(blend).to(image.device)[None]
        return source, sampling, prompt, pw, ph, composite


class SimpAIComicLetteringComposite:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"original": ("IMAGE",), "generated": ("IMAGE",), "mask": ("MASK",)}}

    RETURN_TYPES = ("IMAGE",)
    CATEGORY = "SimpAI/Image/Lettering"
    FUNCTION = "composite"

    def composite(self, original, generated, mask):
        h, w = original.shape[1:3]
        if generated.shape[1:3] != ((h + 31) // 32 * 32, (w + 31) // 32 * 32) or mask.shape[-2:] != (h, w):
            raise ValueError("The decoded lettering image does not match the original canvas.")
        rgb = original[..., :3].to(generated.device)
        render = generated[:, :h, :w, :3]
        blend = mask.to(device=generated.device, dtype=generated.dtype)[..., None]
        return (torch.where(blend > 0, rgb * (1 - blend) + render * blend, rgb),)


NODE_CLASS_MAPPINGS = {
    "SimpAIComicLetteringPrepare": SimpAIComicLetteringPrepare,
    "SimpAIComicLetteringComposite": SimpAIComicLetteringComposite,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "SimpAIComicLetteringPrepare": "Comic Lettering Prepare",
    "SimpAIComicLetteringComposite": "Comic Lettering Composite",
}
