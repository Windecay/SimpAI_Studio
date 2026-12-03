"""Anima Role Ref KV, as a MODEL patch instead of a sampler.

The reference image is still read by the same adapter and injected into every block's
self attention, but the Euler loop is gone: this node returns a patched MODEL, so
KSampler / SamplerCustomAdvanced / any sampler decides the sampler, scheduler, steps,
cfg, denoise, batch and hires pass.
"""
import numpy as np
import torch
from PIL import Image

import comfy.patcher_extension
import folder_paths

from .native import NativeEngine, empty_context, load_adapter, validate_model, inference_dtype
from .state import RefState, make_wrapper

WRAPPER_KEY = "anima_role_ref_kv"


def _text(conditioning, what):
    """Raw first prompt of a CONDITIONING, left unprocessed for the sampling device."""
    emb, meta = conditioning[0]
    if emb.shape[0] != 1:
        raise ValueError(f"Anima Role Ref KV supports a single {what} prompt, got batch {emb.shape[0]}")
    if any(k in meta for k in ("area", "mask", "control")):
        raise ValueError(f"Regional, masked or ControlNet {what} conditioning is not supported")
    ids, weights = meta.get("t5xxl_ids"), meta.get("t5xxl_weights")
    return (emb.detach(),
            None if ids is None else ids.detach(),
            None if weights is None else weights.detach())


class AnimaRoleRefKVApply:
    """MODEL + reference IMAGE -> MODEL for any sampler."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "model": ("MODEL",),
            "vae": ("VAE",),
            "adapter": (folder_paths.get_filename_list("loras"),),
            "inject": (["cond only", "both"], {"default": "cond only",
                                               "tooltip": "the original sampler put the reference in the "
                                                          "conditional branch only; 'both' also puts it in the "
                                                          "unconditional one (stronger, different from the reference)"}),
            "ref_megapixels": ("FLOAT", {"default": 0.5625, "min": 0.1, "max": 2.0, "step": 0.01,
                                         "tooltip": "reference is resized to at most this area "
                                                    "(0.5625 = the original 768x768 cap)"}),
            "sigma": (["auto", "timestep", "model_sampling"], {"default": "auto",
                                                              "tooltip": "timesteps -> flow sigma. "
                                                                         "auto = timesteps / model_sampling.multiplier "
                                                                         "(what the sampler itself used); "
                                                                         "timestep = timesteps / 1000; "
                                                                         "model_sampling = model_sampling.sigma(timesteps), "
                                                                         "which applies the shift twice and stalls the "
                                                                         "sampler — kept only to reproduce that bug"}),
        }, "optional": {
            "image": ("IMAGE", {"tooltip": "Character identity/style reference. Optional when "
                                           "pose_image is connected with the v3.0 or v3.1 adapter."}),
            "strength": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05}),
            "positive": ("CONDITIONING", {"tooltip": "only a fallback: the text context is taken from "
                                                      "the sampler's own model call, so wiring this is "
                                                      "normally unnecessary"}),
            "negative": ("CONDITIONING",),
            "pose_image": ("IMAGE", {"tooltip": "Optional pose reference framed to the target aspect ratio. "
                                                "Requires the v3.0 or v3.1 adapter."}),
        }}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "Anima/Role Ref KV"
    DESCRIPTION = ("Role reference for Anima 2B and 2.9B. Original 2B adapters are "
                   "automatically remapped for 2.9B; use any standard sampler. "
                   "2.9B transfer is experimental, not a separately trained adapter.")

    def apply(self, model, vae, image=None, adapter=None, inject="cond only",
              ref_megapixels=0.5625, sigma="auto", strength=1.0, positive=None, negative=None, pose_image=None):
        if not adapter:
            raise ValueError("Select an adapter file (loras/anima-role-ref-kv-v3.1.safetensors).")
        net = model.get_model_object("diffusion_model")
        validate_model(net)
        inference_dtype(net)
        if image is None and pose_image is None:
            raise ValueError("Connect a character image, a pose_image, or both. "
                             "Pose-only reference requires the v3.0 or v3.1 adapter.")

        state = load_adapter(folder_paths.get_full_path_or_raise("loras", adapter), pose=pose_image is not None)
        empty = empty_context(state)               # v3.1: references read the empty prompt
        state = NativeEngine.validate(net, state)  # validate/remap before encoding or sampling

        ref = self._reference_latent(model, vae, image, ref_megapixels) if image is not None else None
        pose = self._reference_latent(model, vae, pose_image, ref_megapixels, pose=True) if pose_image is not None else None
        texts = {}
        if positive is not None:               # optional fallback only
            texts["cond"] = _text(positive, "positive")
        if negative is not None:
            texts["uncond"] = _text(negative, "negative")
        runtime = RefState(model, net, state, ref, texts, inject, strength, sigma_mode=sigma, pose_latent=pose,
                           empty_context=empty)

        m = model.clone()
        m.add_wrapper_with_key(comfy.patcher_extension.WrappersMP.DIFFUSION_MODEL,
                               WRAPPER_KEY, make_wrapper(runtime))
        m.add_wrapper_with_key(comfy.patcher_extension.WrappersMP.OUTER_SAMPLE,
                               WRAPPER_KEY, runtime.sample_wrapper())
        return (m,)

    @staticmethod
    def _reference_latent(model, vae, image, megapixels, *, pose=False):
        """Same resize rule as the original sampler: 16-aligned, area capped."""
        if pose and image.shape[0] != 1:
            raise ValueError("The pose reference input accepts exactly one image.")
        src = Image.fromarray((image[0, :, :, :3].clamp(0, 1).cpu().numpy() * 255)
                              .round().astype(np.uint8))
        s = min(1., (megapixels * 1024 * 1024 / (src.width * src.height)) ** .5)
        size = tuple(max(16, int(n * s) // 16 * 16) for n in src.size)
        src = src.resize(size, Image.Resampling.LANCZOS)
        pixels = torch.from_numpy(np.asarray(src).copy()).float()[None] / 255
        latent = vae.encode(pixels)
        if latent.ndim == 4:
            latent = latent.unsqueeze(2)
        return model.get_model_object("process_latent_in")(latent)


NODE_CLASS_MAPPINGS = {"AnimaRoleRefKVApply": AnimaRoleRefKVApply}
NODE_DISPLAY_NAME_MAPPINGS = {"AnimaRoleRefKVApply": "Anima Role Ref KV Apply"}
