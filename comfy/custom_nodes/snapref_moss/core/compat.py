"""Checks that fail at the node, with a message that says what to do, instead of deep inside the sampler.

The read lives inside ComfyUI's MOSS-Image blocks and calls their helpers, so it depends on that code's shape. It was
written against ComfyUI 0.43.0; comfy/ldm/moss_image/model.py is byte-identical in 0.47.0 (checked 2026-12-01)."""
from __future__ import annotations

import inspect

TESTED_COMFYUI = "0.43.0 to 0.47.0"
# MOSS-Image came to ComfyUI in 0.42.0, but MOSSImage.preprocess_refs, Block.forward(ref, ref_kv, kv_out) and the
# modulate/residual helpers this node calls came with the edit-LoRA support of 0.43.0 (ComfyUI #17296)
MIN_COMFYUI = "0.43.0"
_checked: set = set()


def comfyui_version() -> str:
    try:
        from comfyui_version import __version__ as found
        return str(found)
    except Exception:  # noqa: BLE001
        return "unknown"


def _accepts(fn, names) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True     # cannot tell: let it run
    if any(p.kind is p.VAR_KEYWORD for p in params.values()):
        return True
    return all(n in params for n in names)


def _is_comfy_moss(dm) -> bool:
    """ComfyUI's own MOSS-Image class, whatever its version. Its name and module have not changed since it came in
    0.42.0; the attributes alone cannot tell (ERNIE-Image also has layers and time_embedding)."""
    t = type(dm)
    return t.__name__ == "MOSSImage" or str(getattr(t, "__module__", "")).startswith("comfy.ldm.moss_image")


def check_model(dm, token: str | None = None) -> None:
    """dm: the diffusion model of the MODEL input. Raises RuntimeError unless it is a MOSS-Image model of the shape
    this node patches."""
    if token is not None and token in _checked:
        return
    kind = type(dm).__name__
    if getattr(dm, "layers", None) is None or not hasattr(dm, "preprocess_refs") or not hasattr(dm, "time_embedding"):
        if _is_comfy_moss(dm):
            raise RuntimeError(f"SnapRef Moss needs ComfyUI {MIN_COMFYUI} or newer; this ComfyUI ({comfyui_version()}) "
                               "has an older MOSS-Image without reference support (no MOSSImage.preprocess_refs). "
                               "Update ComfyUI and restart it.")
        raise RuntimeError(f"SnapRef Moss works with MOSS-Image models only; the connected model is {kind}. "
                           "(For Anima use the SnapRef node.)")
    missing = []
    block = dm.layers[0]
    for name in ("norm1", "norm2", "q_norm", "k_norm", "proj", "num_heads", "fused_qkv", "comfy_attention"):
        if not hasattr(block, name):
            missing.append(f"Block.{name}")
    proj = getattr(block, "proj", {})
    for name in (("qkv",) if getattr(block, "fused_qkv", False) else ("q", "k", "v")) + ("o", "ffn_up_gate", "ffn_down"):
        if name not in proj:
            missing.append(f"Block.proj[{name!r}]")
    if not _accepts(type(block).forward, ("x", "mod", "pe", "transformer_options", "ref", "ref_kv", "kv_out", "mask")):
        missing.append("Block.forward(x, mod, pe, transformer_options, ref, ref_kv, kv_out, mask)")
    if not _accepts(dm.preprocess_refs, ("refs", "transformer_options")):
        missing.append("MOSSImage.preprocess_refs(refs, transformer_options)")
    try:
        import comfy.ldm.moss_image.model as MM
        import comfy.ops as cops
        for name in ("modulate", "residual", "attention", "rope_split_half", "situ"):
            if not hasattr(MM, name):
                missing.append(f"comfy.ldm.moss_image.model.{name}")
        for name in ("cast_bias_weight", "uncast_bias_weight", "linear_input_act"):
            if not hasattr(cops, name):
                missing.append(f"comfy.ops.{name}")
    except ImportError as e:
        missing.append(f"comfy.ldm.moss_image.model ({e})")
    if missing:
        raise RuntimeError(f"SnapRef Moss does not fit this ComfyUI's MOSS-Image code (ComfyUI {comfyui_version()}; "
                           f"tested with {TESTED_COMFYUI}). Missing: {', '.join(missing)}. "
                           "Update ComfyUI, or update this node if your ComfyUI is newer.")
    if token is not None:
        _checked.add(token)


def check_adapter_fits(adapter, dm) -> None:
    """the adapter's size against the model's: layers, heads, width"""
    layers, heads = len(dm.layers), getattr(dm.layers[0], "num_heads", None)
    width = getattr(getattr(dm, "video_embedder", None), "out_features", None)
    problems = []
    if layers != adapter.layers:
        problems.append(f"{adapter.layers} layers (the model has {layers})")
    if heads is not None and heads != adapter.heads:
        problems.append(f"{adapter.heads} heads (the model has {heads})")
    if width is not None and width != adapter.dim:
        problems.append(f"width {adapter.dim} (the model has {width})")
    if problems:
        raise RuntimeError(f"SnapRef Moss: {adapter.name} was trained for a model with {', '.join(problems)}. "
                           "Use it with the MOSS-Image model it was made for.")
