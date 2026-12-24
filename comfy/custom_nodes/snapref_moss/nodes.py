"""SnapRef Moss for MOSS-Image. Up to eight panel cards or four wired pictures.

  SnapRef Moss              pick the pictures in the node itself (upload, paste, drop); Strength, Fidelity and a
                            weight per picture. Everything else as trained.
  SnapRef Moss (Advanced)   the same read with IMAGE / MASK inputs and the background choice.

Both return a MODEL for any sampler. The adapter was evaluated at 28 steps, CFG 4, euler / simple, with skip-layer
guidance on block 22 for the negative pass (SkipLayerGuidanceDiTSimple, single_layers "22").

One scale everywhere: strength and the weights are linear, 1 = as trained, 0 = off."""
from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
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
MAX_CARDS = 8
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".avif")
NONE = "none"
NO_ADAPTER = "put an adapter in models/snapref_moss"
BACKGROUNDS = ("auto", "remove", "keep")
MODES = ("Auto", "Character", "Style", "Character & Style", "Mix")


def _mode_inputs():
    return {
        "mode": (list(MODES), {"default": "Auto", "tooltip":
            "Auto follows the adapter. SnapRef Moss v4 supports all four modes. "
            "Character & Style uses the same pictures. Mix lets each picture carry its own role."}),
        "style_share": ("FLOAT", {"default": -1.0, "min": -1.0, "max": 1.0, "step": 0.05,
            "tooltip": "Legacy balance. Leave negative for independent strengths. Values from 0 to 1 override both controls for older workflows."}),
    }


def _branch_inputs():
    # Always append these widgets. ComfyUI saves the existing widgets by position.
    return {role + "_strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05,
            "tooltip": f"LINEAR {role} multiplier for Character & Style and Mix. 0 disables this role, 1 keeps full strength."})
            for role in ("character", "style")}


def _branch_strengths(mode, chars, styles, style_share, character_strength, style_strength):
    if mode not in ("Character & Style", "Mix"):
        return float(bool(chars)), float(bool(styles))
    # API graphs without the newly appended inputs predate the independent controls.
    if style_share is None:
        style_share = 0.5 if character_strength is None and style_strength is None else -1.0
    share = float(style_share)
    if not -1 <= share <= 1:
        raise ValueError("SnapRef Moss: style_share must be between -1 and 1.")
    if share >= 0:
        return (1 - share, share) if chars and styles else (float(bool(chars)), float(bool(styles)))
    c = 1.0 if character_strength is None else float(character_strength)
    s = 1.0 if style_strength is None else float(style_strength)
    if not (0 <= c <= 2 and 0 <= s <= 2):
        raise ValueError("SnapRef Moss: character and style strengths must be between 0 and 2.")
    return c if chars else 0.0, s if styles else 0.0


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


@lru_cache(maxsize=16)
def _sha256(path, mtime_ns, size):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _character_adapter(style):
    if style.character is not None:
        return style.character
    expected = style.meta["branch"]["base_sha256"]
    # Only search registered adapters, never a path embedded in downloaded metadata.
    for name in sorted(adapter_files(), key=lambda n: "base" not in n.lower()):
        path = adapter_path(name)
        if path == style.path:
            continue
        st = os.stat(path)
        if _sha256(path, st.st_mtime_ns, st.st_size) == expected:
            return AD.load(path)
    raise RuntimeError("SnapRef Moss: install the exact base adapter for this style file in "
                       f"models/snapref_moss (SHA-256 {expected[:12]}…).")


def _roles(text):
    if not text or text == "image":
        return ["char", "style"] + ["char"] * (MAX_CARDS - 2)
    parts = [s.strip() for s in text.split(",")]
    return [parts[i] if i < len(parts) and parts[i] in ("cs", "char", "style")
            else ("style" if i else "char") for i in range(MAX_CARDS)]


def _style_file(meta):
    return meta.get("arm") == "v4_style" and bool((meta.get("branch") or {}).get("base_sha256"))


def _apply(model, vae, adapter: str, pictures: list, strength: float, fidelity: float, background: str,
           mode="Auto", style_share=None, mix_roles=None, multi_character=False,
           character_strength=None, style_strength=None):
    slots = {i: p for i, p in pictures if p.weight > 0.0}
    pictures = list(slots.values())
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
    if mode == "image":  # old workflows may have stored the upload button in this slot
        mode = "Auto"
    if mode not in MODES:
        raise ValueError(f"SnapRef Moss: unknown mode {mode!r}")
    style = _style_file(ad.meta)
    if mode == "Auto":
        mode = "Style" if style else "Character"
    roles = _roles(mix_roles) if mode == "Mix" else [
        {"Character & Style": "cs", "Style": "style", "Character": "char"}[mode]] * MAX_CARDS
    chars = [p for i,p in slots.items() if roles[i-1] != "style"]
    styles = [p for i,p in slots.items() if roles[i-1] != "char"]
    char_gain, style_gain = _branch_strengths(mode, chars, styles, style_share, character_strength, style_strength)
    if not char_gain and not style_gain:
        return model
    if style_gain and not style:
        raise ValueError("This mode needs a style adapter. Select SnapRef Moss v4.")
    opts = dict(uncond_scale=1.0 - min(1.0, max(0.0, float(fidelity))), base_model=model.model)
    reader = None
    if style_gain:
        refs = [_prepare(model, vae, dm, p, "keep") for p in styles]
        scale = max(p.weight for p in styles) if mix_roles and mix_roles != "image" else 1.
        reader = RT.Reader(ad, refs, strength=float(strength) * style_gain * scale, **opts)
    if char_gain:
        char = _character_adapter(ad) if style else ad
        if multi_character is True and len(chars) > 1 and ad.multi is not None:
            char = ad.multi
        compat.check_adapter_fits(char, dm)
        refs = [_prepare(model, vae, dm, p, background) for p in chars]
        scale = max(p.weight for p in chars) if mix_roles and mix_roles != "image" else 1.
        reader = RT.Reader(char, refs, strength=float(strength) * char_gain * scale, style_reader=reader, **opts)
    log.info("[SnapRef Moss] %s (%s): %d picture(s) [%s], strength %g, fidelity %g", ad.name, "/".join(sorted(ad.stored)),
             len(refs), "; ".join(r.note for r in refs), float(strength), float(fidelity))
    return reader.patch(model)


# ---------------------------------------------------------------------------------------------------------------------
# Nodes

_STRENGTH_TIP = ("How strongly the picture(s) are read, LINEAR: 1 = as trained, 0 = off (the model alone), up to 2. "
                 "The same scale on both SnapRef Moss nodes.")
_FIDELITY_TIP = ("Start at 1. Lower values give the prompt more freedom to change the outfit. "
                 "Very low values can weaken identity.")
_WEIGHT_TIP = "Picture weight on a LINEAR scale. Start at 1. Set to 0 to ignore this picture."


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
            opt[f"reference_{i}"] = (images, {"default": NONE, "tooltip": "another character reference "
                                                                          "(e.g. the full body when the first is a face)"})
            opt[f"weight_{i}"] = ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _WEIGHT_TIP})
        opt.update(_mode_inputs())
        opt["mix_roles"] = ("STRING", {"default": "char,style,style,style,style,style,style,style"})
        for i in range(MAX_REFERENCES + 1, MAX_CARDS + 1):
            opt[f"reference_{i}"] = (images, {"default": NONE})
            opt[f"weight_{i}"] = ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": _WEIGHT_TIP})
        opt["multi_character"] = ("BOOLEAN", {"default": False, "label_on": "Separate characters",
            "label_off": "Same character", "tooltip": "Use the embedded multi-person branch for two or more character references. Base and PRE1 always use one identity."})
        opt.update(_branch_inputs())
        return {"required": req, "optional": opt}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SnapRef Moss"
    DESCRIPTION = ("Choose Character & Style, Character, Style or Mix. Mix gives each of up to eight pictures "
                   "a role. Character & Style and Mix combine two reads at inference time.")

    @staticmethod
    def _names(kw) -> list:
        return [(kw.get(f"reference_{i}") or NONE, kw.get(f"weight_{i}", 1.0)) for i in range(1, MAX_CARDS + 1)]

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
        for i, (name, weight) in enumerate(self._names(kw), 1):
            if name == NONE or float(weight) <= 0.0:
                continue
            rgb, alpha = IM.open_picture(folder_paths.get_annotated_filepath(name))
            pictures.append((i, Picture(rgb, alpha, float(weight), os.path.basename(name))))
        return (_apply(model, vae, adapter, pictures, strength, fidelity, "auto",
                       kw.get("mode", "Auto"), kw.get("style_share"), kw.get("mix_roles"), kw.get("multi_character", False),
                       kw.get("character_strength"), kw.get("style_strength")),)


class SnapRefMossAdvanced:
    @classmethod
    def INPUT_TYPES(cls):
        opt = {}
        for i in range(2, MAX_REFERENCES + 1):
            opt[f"image_{i}"] = ("IMAGE", {"tooltip": "another character reference (the first of a batch)"})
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
                               "Character references only. Style reads the full picture. auto uses the character (the mask or transparency "
                               "when there is one, else isnetis; without onnxruntime the whole picture, with a notice). "
                               "remove: the same, but an error when no mask can be made. keep: the whole picture"}),
            },
            "optional": {**opt, **_mode_inputs(), "mix_roles": ("STRING", {"default": "char,style,char,char"}),
                         "multi_character": ("BOOLEAN", {"default": False}), **_branch_inputs()},
        }

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SnapRef Moss"
    DESCRIPTION = "SnapRef Moss with IMAGE / MASK inputs: one to four reference pictures, read as trained."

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
            pictures.append((i, Picture(rgb, alpha, weight, f"image_{i}")))
        return (_apply(model, vae, adapter, pictures, strength, fidelity, background,
                       kw.get("mode", "Auto"), kw.get("style_share"), kw.get("mix_roles"), kw.get("multi_character", False),
                       kw.get("character_strength"), kw.get("style_strength")),)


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
        return web.json_response({"matting": matting.status(), "max_references": MAX_CARDS,
                                  "adapters": [n for n in adapter_files() if n != NO_ADAPTER],
                                  "adapter_folder": _ADAPTER_DIR})

    @instance.routes.get("/snapref_moss/adapters")
    async def snapref_moss_adapters(request):
        result = {}
        for name in adapter_files():
            if name == NO_ADAPTER:
                continue
            try:
                meta = AD.read_meta(adapter_path(name))
                result[name] = {"style": _style_file(meta), "multi": bool(meta.get("multi"))}
            except (ValueError, OSError, RuntimeError):
                result[name] = {"error": True}
        return web.json_response({"adapters": result})


NODE_CLASS_MAPPINGS = {"SnapRefMoss": SnapRefMoss, "SnapRefMossAdvanced": SnapRefMossAdvanced}
NODE_DISPLAY_NAME_MAPPINGS = {"SnapRefMoss": "SnapRef Moss", "SnapRefMossAdvanced": "SnapRef Moss (Advanced)"}
