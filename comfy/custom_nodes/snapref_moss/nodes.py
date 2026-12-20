"""SnapRef Moss: reference a character in MOSS-Image with one to four pictures.

  SnapRef Moss              pick the pictures in the node itself (upload, paste, drop); Strength, Fidelity and a
                            weight per picture. Everything else as trained.
  SnapRef Moss (Advanced)   the same read with IMAGE / MASK inputs and the background choice.

Both return a MODEL for any sampler. The adapter was evaluated at 28 steps, CFG 4, euler / simple, with skip-layer
guidance on block 22 for the negative pass (SkipLayerGuidanceDiTSimple, single_layers "22").

One scale everywhere: strength and the weights are linear, 1 = as trained, 0 = off."""
from __future__ import annotations

import logging
import os
from collections import namedtuple

import numpy as np
import torch

import folder_paths

from .core import adapter as AD
from .core import compat
from .core import imaging as IM
from .core import matting
from .core import runtime as RT

FOLDER = "snapref_moss"
MAX_REFERENCES = 4
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".avif")
NONE = "none"
NO_ADAPTER = "put an adapter in models/snapref_moss"
BACKGROUNDS = ("auto", "remove", "keep")
log = logging.getLogger("snapref_moss")

Picture = namedtuple("Picture", "rgb alpha weight label")     # PIL RGB, alpha uint8 [H, W] or None, float, str

_ADAPTER_DIR = os.path.join(folder_paths.models_dir, FOLDER)
if FOLDER not in folder_paths.folder_names_and_paths:
    folder_paths.folder_names_and_paths[FOLDER] = ([_ADAPTER_DIR], {".safetensors"})
try:
    os.makedirs(_ADAPTER_DIR, exist_ok=True)     # so the place to put the adapter exists
except OSError:
    pass
matting.search_dirs = [_ADAPTER_DIR, os.path.join(folder_paths.models_dir, "onnx")]
RT.hook_memory_release()
_warned: set = set()


def _background_state(background: str) -> str:
    """Part of a node's IS_CHANGED: whether background removal is available. ComfyUI keeps a node's output while its
    inputs stay the same, so a MODEL made while onnxruntime was missing (every key read) would otherwise be reused
    after onnxruntime was installed."""
    return "|bg:keep" if background == "keep" else f"|bg:{int(bool(matting.status()['ready']))}"


def _warn_once(text: str) -> None:
    if text not in _warned:
        _warned.add(text)
        log.warning("[SnapRef Moss] %s", text)


# ---------------------------------------------------------------------------------------------------------------------
# Files

def adapter_files() -> list:
    """Adapters in models/snapref_moss, then SnapRef Moss files someone put into models/loras ("loras/<name>")."""
    names = sorted(folder_paths.get_filename_list(FOLDER), reverse=True)
    try:
        loras = folder_paths.get_filename_list("loras")
    except Exception:  # noqa: BLE001
        loras = []
    names += ["loras/" + n for n in sorted(loras, reverse=True)
              if "snapref" in os.path.basename(n).lower() and "moss" in os.path.basename(n).lower()]
    return names or [NO_ADAPTER]


def adapter_path(name: str) -> str:
    if not name or name == NO_ADAPTER:
        raise RuntimeError(f"SnapRef Moss: no adapter file. Put the SnapRef Moss .safetensors into {_ADAPTER_DIR} "
                           "and refresh the node (R) or restart ComfyUI.")
    path = folder_paths.get_full_path("loras", name[len("loras/"):]) if name.startswith("loras/") \
        else folder_paths.get_full_path(FOLDER, name)
    if not path or not os.path.isfile(path):
        raise RuntimeError(f"SnapRef Moss: adapter '{name}' was not found (looked in {_ADAPTER_DIR} and models/loras).")
    return path


def input_images() -> list:
    d = folder_paths.get_input_directory()
    try:
        return sorted(f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f)) and f.lower().endswith(IMAGE_EXTS))
    except OSError:
        return []


# ---------------------------------------------------------------------------------------------------------------------
# One picture -> one reference

def _prepare(model, vae, dm, pic: Picture, background: str) -> RT.Reference:
    ref, geom = IM.fit_ref(pic.rgb)                              # at most 0.5 MP, sides multiples of 16
    grid = IM.grid(*ref.size)
    keep, src = None, "every key"
    if background != "keep":
        fg_px = None
        if pic.alpha is not None:                                # transparency (or the MASK input) is the foreground
            fg_px, src = IM.fit_mask(pic.alpha, (geom[0], geom[1]), tuple(geom[2:])), "alpha"
        else:
            try:
                fg_px, src = matting.isnetis_mask(ref), "isnetis"
            except matting.Unavailable as e:
                if background == "remove":
                    raise RuntimeError(f"SnapRef Moss: background 'remove' needs a foreground mask. {e}") from e
                _warn_once(f"background not removed, every key of the picture is read: {e}")
                src = "every key, no background removal"
        if fg_px is not None:
            keep = np.flatnonzero(IM.token_mask_from_pixels(fg_px, IM.MASK_THRESHOLD))
            if not len(keep):                                    # training: no foreground token -> every key
                keep, src = None, src + " found nothing, every key"
    img = torch.from_numpy(IM.pixels(ref))[None]
    raw = vae.encode(img[:, :, :, :3])
    try:
        latent = model.get_model_object("process_latent_in")(raw)
    except Exception:  # noqa: BLE001 - an older ModelPatcher
        latent = model.model.process_latent_in(raw)
    channels = getattr(dm, "latent_channels", None)
    if latent.ndim != 4 or tuple(latent.shape[-2:]) != tuple(grid) or (channels is not None and latent.shape[1] != channels):
        raise RuntimeError(f"SnapRef Moss: the VAE gave a latent of shape {tuple(latent.shape)} for a {ref.size[0]}x{ref.size[1]} "
                           f"picture; MOSS-Image needs {channels or '?'} channels on a {grid[1]}x{grid[0]} grid. "
                           "Connect the VAE that belongs to MOSS-Image.")
    total = grid[0] * grid[1]
    note = f"{pic.label} {ref.size[0]}x{ref.size[1]}, keys {total if keep is None else len(keep)}/{total} ({src}), weight {pic.weight:g}"
    return RT.Reference(latent, None if keep is None else torch.from_numpy(keep), pic.weight, note)


def _apply(model, vae, adapter: str, pictures: list, strength: float, fidelity: float, background: str):
    pictures = [p for p in pictures if p.weight > 0.0]
    if not pictures or float(strength) == 0.0:
        log.info("[SnapRef Moss] %s: the model is passed through unchanged",
                 "strength 0" if pictures else "no picture")
        return model
    if background not in BACKGROUNDS:
        raise RuntimeError(f"SnapRef Moss: background must be one of {', '.join(BACKGROUNDS)}")
    try:
        ad = AD.load(adapter_path(adapter))
    except AD.AdapterError as e:
        raise RuntimeError(f"SnapRef Moss: {e}") from e
    dm = model.model.diffusion_model
    compat.check_model(dm, RT.model_token(dm))
    compat.check_adapter_fits(ad, dm)
    refs = [_prepare(model, vae, dm, p, background) for p in pictures]
    reader = RT.Reader(ad, refs, strength=float(strength), uncond_scale=1.0 - min(1.0, max(0.0, float(fidelity))),
                       base_model=model.model)
    log.info("[SnapRef Moss] %s (%s): %d picture(s) [%s], strength %g, fidelity %g", ad.name, "/".join(sorted(ad.stored)),
             len(refs), "; ".join(r.note for r in refs), float(strength), float(fidelity))
    return reader.patch(model)


# ---------------------------------------------------------------------------------------------------------------------
# Nodes

_STRENGTH_TIP = ("How strongly the picture(s) are read, LINEAR: 1 = as trained, 0 = off (the model alone), up to 2. "
                 "The same scale on both SnapRef Moss nodes.")
_FIDELITY_TIP = ("1 = as trained: keep every detail of the picture. Lower = the prompt gets more room (the negative "
                 "pass reads the picture too, so CFG pushes less toward it). 0.5 to 0.75 frees the outfit while the "
                 "character holds; near 0 the character itself drifts.")
_WEIGHT_TIP = ("How much this picture counts AGAINST the other pictures, LINEAR (0.25 = a quarter of the others' pull, "
               "0 = ignored). The total stays what Strength says, so with one picture it changes nothing.")


class SnapRefMoss:
    @classmethod
    def INPUT_TYPES(cls):
        images = [NONE] + input_images()
        req = {
            "model": ("MODEL",),
            "vae": ("VAE",),
            "adapter": (adapter_files(), {"tooltip": "SnapRef Moss adapter (models/snapref_moss)"}),
            "reference_1": (images, {"default": NONE, "image_upload": True,
                                     "tooltip": "a picture of the character; write the scene in the prompt"}),
            "strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _STRENGTH_TIP}),
            "fidelity": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05, "tooltip": _FIDELITY_TIP}),
        }
        opt = {"weight_1": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _WEIGHT_TIP})}
        for i in range(2, MAX_REFERENCES + 1):
            opt[f"reference_{i}"] = (images, {"default": NONE, "tooltip": "another picture of the SAME character "
                                                                          "(e.g. the full body when the first is a face)"})
            opt[f"weight_{i}"] = ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _WEIGHT_TIP})
        return {"required": req, "optional": opt}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SnapRef Moss"
    DESCRIPTION = ("Reference a character with one to four pictures of it: write the scene in the prompt. Transparent "
                   "backgrounds are used as they are; other backgrounds are removed when onnxruntime is installed.")

    @staticmethod
    def _names(kw) -> list:
        return [(kw.get(f"reference_{i}") or NONE, kw.get(f"weight_{i}", 1.0)) for i in range(1, MAX_REFERENCES + 1)]

    @classmethod
    def IS_CHANGED(cls, **kw):
        out = []
        for name, _w in cls._names(kw):
            if name != NONE:
                p = folder_paths.get_annotated_filepath(name)
                out.append(f"{name}:{os.path.getmtime(p) if os.path.exists(p) else 0}")
        return "|".join(out) + _background_state("auto")

    @classmethod
    def VALIDATE_INPUTS(cls, **kw):
        for name, _w in cls._names(kw):
            if name != NONE and not folder_paths.exists_annotated_filepath(name):
                return f"Invalid image file: {name}"
        return True

    def apply(self, model, vae, adapter, strength, fidelity, **kw):
        pictures = []
        for name, weight in self._names(kw):
            if name == NONE or float(weight) <= 0.0:
                continue
            rgb, alpha = IM.open_picture(folder_paths.get_annotated_filepath(name))
            pictures.append(Picture(rgb, alpha, float(weight), os.path.basename(name)))
        return (_apply(model, vae, adapter, pictures, strength, fidelity, "auto"),)


class SnapRefMossAdvanced:
    @classmethod
    def INPUT_TYPES(cls):
        opt = {}
        for i in range(2, MAX_REFERENCES + 1):
            opt[f"image_{i}"] = ("IMAGE", {"tooltip": "another picture of the SAME character (the first of a batch)"})
        for i in range(1, MAX_REFERENCES + 1):
            opt[f"mask_{i}"] = ("MASK", {"tooltip": f"mask of image_{i} as Load Image gives it: 1 = transparent or painted "
                                                    "out. That part is not read (and, where fully masked, painted white)"})
        for i in range(1, MAX_REFERENCES + 1):
            opt[f"weight_{i}"] = ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _WEIGHT_TIP})
        return {
            "required": {
                "model": ("MODEL",),
                "vae": ("VAE",),
                "adapter": (adapter_files(), {"tooltip": "SnapRef Moss adapter (models/snapref_moss)"}),
                "image_1": ("IMAGE", {"tooltip": "a picture of the character (the first of a batch); shrunk to at most "
                                                 "0.5 megapixels as in training, never enlarged"}),
                "strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _STRENGTH_TIP}),
                "fidelity": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05, "tooltip": _FIDELITY_TIP}),
                "background": (list(BACKGROUNDS), {"default": "auto", "tooltip":
                               "Which part of a picture is read. auto: the character only (the mask or transparency "
                               "when there is one, else isnetis; without onnxruntime the whole picture, with a notice). "
                               "remove: the same, but an error when no mask can be made. keep: the whole picture"}),
            },
            "optional": opt,
        }

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SnapRef Moss"
    DESCRIPTION = "SnapRef Moss with IMAGE / MASK inputs: one to four pictures of one character, read as trained."

    @classmethod
    def IS_CHANGED(cls, background="auto", **kw):
        return _background_state(background)

    def apply(self, model, vae, adapter, image_1, strength, fidelity, background, **kw):
        pictures = []
        for i in range(1, MAX_REFERENCES + 1):
            image = image_1 if i == 1 else kw.get(f"image_{i}")
            weight = float(kw.get(f"weight_{i}", 1.0))
            if image is None or weight <= 0.0:
                continue
            rgb = IM.image_to_pil(image[0].detach().float().cpu().numpy())
            mask = kw.get(f"mask_{i}")
            alpha, note = IM.alpha_from_mask(None if mask is None else mask.detach().float().cpu().numpy(), rgb.size)
            if note:
                _warn_once(f"image_{i}: {note}")
            if alpha is not None:
                rgb = IM.whiten_transparent(rgb, alpha)
            pictures.append(Picture(rgb, alpha, weight, f"image_{i}"))
        return (_apply(model, vae, adapter, pictures, strength, fidelity, background),)


def register_routes() -> None:
    """GET /snapref_moss/status: what the node's panel needs to know before a run (read-only)."""
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return

    @instance.routes.get("/snapref_moss/status")
    async def snapref_moss_status(request):
        return web.json_response({"matting": matting.status(), "max_references": MAX_REFERENCES,
                                  "adapters": [n for n in adapter_files() if n != NO_ADAPTER],
                                  "adapter_folder": _ADAPTER_DIR})


NODE_CLASS_MAPPINGS = {"SnapRefMoss": SnapRefMoss, "SnapRefMossAdvanced": SnapRefMossAdvanced}
NODE_DISPLAY_NAME_MAPPINGS = {"SnapRefMoss": "SnapRef Moss", "SnapRefMossAdvanced": "SnapRef Moss (Advanced)"}
