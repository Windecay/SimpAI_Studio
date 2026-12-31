"""Activation-space LoRA loader & applicator for MAGI-2 GroupedLinear layers.

Works identically on top of W4A8, W4A16 audio/text outlier protection, BF16 fallback,
and future low-bit checkpoints because deltas are added directly in activation space.

Checkpoint format (``.safetensors``):
- ``<module_prefix>.lora_A``: ``[rank, in_features]`` (num_modality=1) or ``[num_modality, rank, in_features]``
- ``<module_prefix>.lora_B``: ``[out_features, rank]`` (num_modality=1) or ``[num_modality, out_features, rank]``
- Optional ``<module_prefix>.alpha`` scalar tensor, or file metadata ``"lora_alpha"`` (defaults to ``rank``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import torch
import torch.nn.functional as F
from torch import Tensor


# Without these layers the DMD2 LoRAs leave no coloured stains or mosaic (v3) and lose much less light and colour (v4).
_EDGE_LAYERS = (0, 1, 38, 39)


def parse_layers(text: str) -> set[int]:
    """``"0,1,38-39"`` -> ``{0, 1, 38, 39}``."""
    out: set[int] = set()
    for part in str(text).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            lo, _, hi = part.partition("-")
            first, last = int(lo), int(hi or lo)
        except ValueError:
            raise ValueError(f"skip_layers: cannot read {part!r}. Write auto, none, or numbers such as 0,1,38,39.") from None
        if not 0 <= first <= last <= 39:
            raise ValueError(f"skip_layers: {part!r} is outside of the 40 layers (0 to 39).")
        out.update(range(first, last + 1))
    return out


def layers_to_skip(spec: dict, width: int, height: int) -> set[int]:
    """What ``skip_layers`` means for this LoRA at this picture size."""
    text = str(spec.get("skip_layers", "") or "none").strip().lower()
    if text in ("", "none"):
        return set()
    if text != "auto":
        return parse_layers(text)
    name = Path(spec["path"]).name.lower()
    return set(_EDGE_LAYERS) if "dmd2_v3" in name or "dmd2_v4" in name else set()


def for_size(lora_specs: Sequence[dict] | None, width: int, height: int) -> list[dict]:
    """The LoRAs with ``skip_layers`` resolved to a sorted list of layer numbers."""
    return [{**s, "skip_layers": sorted(layers_to_skip(s, width, height))} for s in (lora_specs or [])]


def _layer_of(prefix: str) -> int | None:
    head, found, tail = prefix.partition("layers.")
    return int(tail.split(".", 1)[0]) if found and tail.split(".", 1)[0].isdigit() else None


def active(entries: Sequence[tuple], step: int) -> list[tuple[Tensor, Tensor, float]]:
    """What ``apply_lora_delta`` needs in this step (counted from 0): only LoRAs whose first and last step hold it."""
    return [(a, b, scale) for a, b, scale, first, last in entries if first <= step + 1 <= last]


def schedule(lora_specs: Sequence[dict] | None, steps: int) -> Tensor:
    """The times of ``steps`` steps from 1 to 0, before the shift. Steps before the first one with a LoRA are as short
    as in a video of 16 steps, because the model alone cannot take the long ones; the others share what is left."""
    firsts = [max(1, int(s.get("first_step") or 1)) for s in (lora_specs or []) if float(s.get("strength", 1.0)) != 0.0]
    alone = min(firsts) - 1 if firsts else 0
    if not 0 < alone < steps or steps >= 16:
        return torch.linspace(1.0, 0.0, steps + 1, dtype=torch.float32)
    turn = 1.0 - alone / 16
    return torch.cat([torch.linspace(1.0, turn, alone + 1), torch.linspace(turn, 0.0, steps - alone + 1)[1:]]).float()


def load_lora_entries(lora_specs: Sequence[dict]) -> dict[str, list[tuple[Tensor, Tensor, float, int, int]]]:
    """Load one or more ``{"path": Path|str, "strength": float}`` LoRAs onto CPU BF16. ``first_step`` and ``last_step``,
    counted from 1, limit a LoRA to some steps; a ``last_step`` of 0 is the end."""
    from safetensors import safe_open
    from safetensors.torch import load_file

    mapping: dict[str, list[tuple[Tensor, Tensor, float, int, int]]] = {}
    for spec in lora_specs:
        strength = float(spec.get("strength", 1.0))
        if strength == 0.0:
            continue
        path = Path(spec["path"]).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"MAGI-2 LoRA file not found: {path}")

        with safe_open(str(path), framework="pt", device="cpu") as f:
            meta = f.metadata() or {}
        tensors = load_file(str(path), device="cpu")

        global_alpha: float | None = None
        if "lora_alpha" in meta:
            try:
                global_alpha = float(meta["lora_alpha"])
            except ValueError:
                global_alpha = None

        prefixes = sorted({k.removesuffix(".lora_A") for k in tensors if k.endswith(".lora_A")})
        skip = spec.get("skip_layers") or ()
        skip = parse_layers(skip) if isinstance(skip, str) and skip not in ("auto", "none") else set(skip if not isinstance(skip, str) else ())
        first, last = max(1, int(spec.get("first_step") or 1)), int(spec.get("last_step") or 0) or 10**6
        loaded = skipped = 0
        for pfx in prefixes:
            if skip and _layer_of(pfx) in skip:
                skipped += 1
                continue
            b_key = f"{pfx}.lora_B"
            if b_key not in tensors:
                continue
            a = tensors[f"{pfx}.lora_A"].to(dtype=torch.bfloat16).contiguous()
            b = tensors[b_key].to(dtype=torch.bfloat16).contiguous()
            if a.ndim == 2:
                rank = int(a.shape[0])
            elif a.ndim == 3:
                rank = int(a.shape[1])
            else:
                raise ValueError(f"Unsupported lora_A shape {tuple(a.shape)} at {pfx} in {path}")
            if rank <= 0:
                continue

            alpha_key = f"{pfx}.alpha"
            if alpha_key in tensors:
                alpha = float(tensors[alpha_key].float().item())
            elif global_alpha is not None:
                alpha = global_alpha
            else:
                alpha = float(rank)

            scale = strength * (alpha / float(rank))
            mapping.setdefault(pfx, []).append((a, b, scale, first, last))
            loaded += 1

        if loaded == 0 and skipped:
            print(f"[MAGI2-W4A8] LoRA {path.name}: skip_layers leaves nothing of it.", flush=True)
            continue
        if loaded == 0:
            raise ValueError(f"No valid *.lora_A/*.lora_B pairs found in LoRA file: {path}")
        print(f"[MAGI2-W4A8] Loaded LoRA {path.name}: {loaded} modules (strength={strength:g})"
              + (f", left out layers {', '.join(map(str, sorted(skip)))}" if skipped else "")
              + (f", from step {first}" if first > 1 else "") + (f", up to step {last}" if last < 10**6 else ""), flush=True)

    return mapping


def apply_lora_delta(
    out: Tensor,
    x: Tensor,
    sizes: Sequence[int] | None,
    num_modality: int,
    adapters: Sequence[tuple[Tensor, Tensor, float]],
) -> Tensor:
    """Add activation-space LoRA delta(s) onto ``out`` matching ``GroupedLinear`` layout."""
    if not adapters or x.shape[0] == 0:
        return out

    if num_modality == 1:
        res = out
        for a, b, scale in adapters:
            if a.ndim != 2 or b.ndim != 2:
                raise ValueError(f"Expected 2D LoRA tensors for num_modality=1, got {tuple(a.shape)} / {tuple(b.shape)}")
            h = F.linear(x.to(a.dtype), a)
            delta = (F.linear(h, b) * scale).to(res.dtype)
            res = res + delta
        return res

    if sizes is None:
        raise ValueError(f"sizes is required for num_modality={num_modality} LoRA application")

    res = out.clone()
    out_feat = res.shape[-1]
    x_splits = x.split(list(sizes))
    o_splits = res.split(list(sizes))
    for a, b, scale in adapters:
        for i, (rows, out_rows) in enumerate(zip(x_splits, o_splits)):
            if rows.shape[0] == 0:
                continue
            if a.ndim == 3 and b.ndim == 3:
                ai, bi = a[i], b[i]
            elif a.ndim == 2 and b.ndim == 2:
                # Shared A [r, in] with stacked B [num_modality * out, r]
                ai = a
                bi = b.view(num_modality, out_feat, a.shape[0])[i]
            else:
                raise ValueError(f"Unsupported LoRA shapes {tuple(a.shape)} / {tuple(b.shape)} for num_modality={num_modality}")
            h = F.linear(rows.to(ai.dtype), ai)
            out_rows.add_((F.linear(h, bi) * scale).to(out_rows.dtype))
    return res
