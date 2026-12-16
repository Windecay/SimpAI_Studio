import os

import torch

import comfy.utils
import folder_paths
from comfy.weight_adapter.lora import LoRAAdapter


def _adapter_tensor(state, block, name, suffix):
    # PEFT exports have appeared with and without the
    # ``base_model.model`` wrapper.  Keep both forms compatible.
    names = (name, name[:-2] if name.endswith(".0") else name)
    prefixes = tuple(
        f"{root + '.' if root else ''}transformer_blocks.{block}.attn.{candidate}.lora_{suffix}"
        for root in (
            "base_model.model",
            "base_model.model.diffusion_model",
            "diffusion_model",
            "",
        )
        for candidate in names
    )
    for prefix in prefixes:
        tensor = state.get(f"{prefix}.weight")
        if tensor is not None:
            return tensor
        tensor = state.get(f"{prefix}.default.weight")
        if tensor is not None:
            return tensor
    return None


def _adapter_value(state, block, name, default):
    names = (name, name[:-2] if name.endswith(".0") else name)
    keys = tuple(
        f"{root + '.' if root else ''}transformer_blocks.{block}.attn.{candidate}"
        for root in (
            "base_model.model",
            "base_model.model.diffusion_model",
            "diffusion_model",
            "",
        )
        for candidate in names
    )
    for key in keys:
        value = state.get(f"{key}.alpha")
        if value is not None:
            if isinstance(value, torch.Tensor):
                return float(value.detach().cpu().item())
            return float(value)
    return float(default)


def _make_qkv_adapter(state, block):
    parts = []
    for name in ("to_q", "to_k", "to_v"):
        up = _adapter_tensor(state, block, name, "B")
        down = _adapter_tensor(state, block, name, "A")
        if up is None or down is None:
            return None
        if up.ndim != 2 or down.ndim != 2 or up.shape[1] != down.shape[0]:
            raise ValueError(f"Invalid H3Remover LoRA shapes for block {block} {name}.")
        parts.append((up, down))

    ranks = {down.shape[0] for _, down in parts}
    if len(ranks) != 1:
        raise ValueError(f"H3Remover QKV ranks differ in block {block}.")
    rank = next(iter(ranks))
    up = torch.block_diag(*(item[0] for item in parts))
    down = torch.cat([item[1] for item in parts], dim=0)
    alpha = _adapter_value(state, block, "to_q", rank)
    return LoRAAdapter(
        set(),
        (up, down, alpha * 3.0, None, None, None),
    )


def _make_linear_adapter(state, block):
    up = _adapter_tensor(state, block, "to_out.0", "B")
    down = _adapter_tensor(state, block, "to_out.0", "A")
    if up is None or down is None:
        return None
    if up.ndim != 2 or down.ndim != 2 or up.shape[1] != down.shape[0]:
        raise ValueError(f"Invalid H3Remover LoRA shapes for block {block} to_out.")
    rank = down.shape[0]
    alpha = _adapter_value(state, block, "to_out.0", rank)
    return LoRAAdapter(set(), (up, down, alpha, None, None, None))


def _h3_remover_patches(state, model):
    patches = {}
    diffusion = model.get_model_object("diffusion_model")
    block_count = len(diffusion.blocks)
    for block in range(block_count):
        qkv = _make_qkv_adapter(state, block)
        out = _make_linear_adapter(state, block)
        if qkv is None or out is None:
            raise ValueError(
                f"H3Remover adapter is incomplete for H3 block {block}; "
                "the adapter must contain q/k/v/out LoRA weights for every block."
            )
        patches[f"diffusion_model.blocks.{block}.attn.qkv_proj.weight"] = qkv
        patches[f"diffusion_model.blocks.{block}.attn.out_proj.weight"] = out
    return patches


class SimpAIH3RemoverAdapter:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "adapter_name": (
                    "STRING",
                    {
                        "default": "h3remover.safetensors",
                        "multiline": False,
                    },
                ),
                "strength": (
                    "FLOAT",
                    {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.01},
                ),
            }
        }

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SimpAI/MiniMax H3"

    def apply(self, model, adapter_name, strength):
        if float(strength) == 0:
            return (model,)
        path = folder_paths.get_full_path_or_raise("loras", adapter_name)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"H3Remover adapter was not found: {adapter_name}")
        state = comfy.utils.load_torch_file(path, safe_load=True)
        patches = _h3_remover_patches(state, model)
        patched = model.clone()
        applied = patched.add_patches(patches, strength_patch=float(strength))
        if len(applied) != len(patches):
            missing = sorted(set(patches) - set(applied))
            raise ValueError(
                "H3Remover adapter did not match the loaded H3 model keys: "
                + ", ".join(missing[:6])
            )
        return (patched,)


NODE_CLASS_MAPPINGS = {
    "SimpAIH3RemoverAdapter": SimpAIH3RemoverAdapter,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "SimpAIH3RemoverAdapter": "SimpAI H3Remover Adapter",
}
