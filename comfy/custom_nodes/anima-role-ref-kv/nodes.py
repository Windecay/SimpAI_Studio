import numpy as np
import torch
from PIL import Image
import folder_paths
import comfy.model_management as mm
from .apply import AnimaRoleRefKVApply
from .native import NativeEngine, empty_context, load_adapter, validate_model, inference_dtype


class AnimaRoleRefKV:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "model": ("MODEL",), "vae": ("VAE",), "positive": ("CONDITIONING",),
            "negative": ("CONDITIONING",), "reference": ("IMAGE",),
            "adapter": (folder_paths.get_filename_list("loras"),),
            "seed": ("INT", {"default": 0, "min": 0, "max": 0xffffffffffffffff}),
            "width": ("INT", {"default": 832, "min": 64, "max": 2048, "step": 16}),
            "height": ("INT", {"default": 1216, "min": 64, "max": 2048, "step": 16}),
            "steps": ("INT", {"default": 28, "min": 1, "max": 100}),
            "cfg": ("FLOAT", {"default": 4., "min": 0., "max": 20.}),
        }, "optional": {
            "pose_image": ("IMAGE", {"tooltip": "Optional pose reference framed to the target aspect ratio. "
                                                "Requires the v3.0 or v3.1 adapter."}),
        }}

    RETURN_TYPES = ("LATENT",)
    FUNCTION = "generate"
    CATEGORY = "Anima/Role Ref KV"
    DESCRIPTION = ("Built-in Euler sampler for Anima 2B/2.9B role reference. "
                   "2B adapters are automatically remapped for 2.9B (experimental).")

    @torch.no_grad()
    def generate(self, model, vae, positive, negative, reference, adapter, seed, width, height, steps, cfg, pose_image=None):
        if reference.shape[0] != 1 or len(positive) != 1 or len(negative) != 1:
            raise ValueError("Anima Role Ref KV supports one reference and one positive/negative conditioning pair")
        if model.patches or model.model_options.get("transformer_options", {}).get("patches"):
            raise ValueError("Use an unpatched Anima 2B/2.9B MODEL; this node loads the Anima Role Ref KV adapter itself")
        net = model.model.diffusion_model
        validate_model(net)
        state = load_adapter(folder_paths.get_full_path_or_raise("loras", adapter), pose=pose_image is not None)
        empty = empty_context(state)  # v3.1: references read the empty prompt
        state = NativeEngine.validate(net, state)
        image = Image.fromarray((reference[0, :, :, :3].cpu().numpy() * 255).round().clip(0, 255).astype(np.uint8))
        s = min(1., (768 * 768 / (image.width * image.height)) ** .5)
        size = tuple(max(16, int(n * s) // 16 * 16) for n in image.size)
        image = image.resize(size, Image.Resampling.LANCZOS)
        pixels = torch.from_numpy(np.asarray(image).copy()).float()[None] / 255
        latent = vae.encode(pixels)
        if latent.ndim == 4:
            latent = latent.unsqueeze(2)
        latent = model.model.process_latent_in(latent)
        pose = (AnimaRoleRefKVApply._reference_latent(model, vae, pose_image, 0.5625, pose=True)
                if pose_image is not None else None)
        mm.load_models_gpu([model], force_full_load=True)
        dtype = inference_dtype(net)
        device = mm.get_torch_device()

        def context(conditioning):
            emb, meta = conditioning[0]
            if emb.shape[0] != 1 or any(k in meta for k in ("area", "mask", "control")):
                raise ValueError("Regional, batched, or ControlNet conditioning is not supported")
            ids = meta.get("t5xxl_ids")
            weights = meta.get("t5xxl_weights")
            return net.preprocess_text_embeds(emb.to(device, dtype),
                None if ids is None else ids.unsqueeze(0).to(device),
                None if weights is None else weights.unsqueeze(0).unsqueeze(-1).to(device, dtype))

        engine = NativeEngine(net, state, device=device)
        x = engine.sample(context(positive), context(negative), latent.to(device, dtype),
                          seed=seed, width=width, height=height, steps=steps, cfg=cfg,
                          pose=pose.to(device, dtype) if pose is not None else None, empty=empty)
        # The sampler uses normalized flow latents; Comfy VAEDecode expects raw VAE latents.
        x = model.model.process_latent_out(x).cpu()
        return ({"samples": x},)


NODE_CLASS_MAPPINGS = {"AnimaRoleRefKV": AnimaRoleRefKV}
NODE_DISPLAY_NAME_MAPPINGS = {"AnimaRoleRefKV": "Anima Role Ref KV"}
