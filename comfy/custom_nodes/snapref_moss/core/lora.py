"""Low-rank increments of the adapter: delta(x) = s * B(A(x)), s = alpha / rank.

They are computed next to the base layer and added to its output, never merged into its weights, so the same code
serves bf16 and int8 (ConvRot) MOSS-Image files, and the base model stays exactly the base model wherever the adapter
does not act."""
from __future__ import annotations

from typing import Dict, Optional

import torch

F = torch.nn.functional

READ_TARGETS = ("q", "k", "v", "o", "ffn_up_gate", "ffn_down")   # reading side: on while a reference is encoded
DRAW_TARGETS = ("q", "o")                                       # drawing side (TA): the reading rows' image tokens


class Delta:
    """One increment on one device: A (rank, in), B (out, rank), in the dtype the model computes in."""

    __slots__ = ("A", "B", "scale")

    def __init__(self, A: torch.Tensor, B: torch.Tensor, scale: float):
        self.A, self.B, self.scale = A, B, float(scale)

    def __call__(self, x: torch.Tensor) -> torch.Tensor:
        h = F.linear(F.linear(x, self.A.to(x.dtype)), self.B.to(x.dtype))
        return h if self.scale == 1.0 else h * self.scale


def fused_slice(target: str, dim: int) -> slice:
    """Output features of q, k or v inside a fused qkv projection [q | k | v]."""
    i = ("q", "k", "v").index(target)
    return slice(i * dim, (i + 1) * dim)


def add_delta(out: torch.Tensor, x: torch.Tensor, lora: Optional[Delta], rows=None, tokens: Optional[slice] = None,
              feat: Optional[slice] = None, x_selected: bool = False) -> torch.Tensor:
    """out[rows, tokens, feat] += lora(x[rows, tokens]), in place on out.

    out (B, N, F_out), x (B, N, F_in). rows: None (all), a slice or a list of row indices. tokens: a slice of the
    sequence (the image tokens). feat: a slice of out's features (fused qkv). x_selected: x is already
    x[rows, tokens]. No increment returns out untouched and computes nothing."""
    if lora is None:
        return out
    tok = tokens if tokens is not None else slice(None)
    fs = feat if feat is not None else slice(None)
    if rows is None or isinstance(rows, slice):
        rs = rows if rows is not None else slice(None)
        delta = lora(x if x_selected else x[rs, tok])
        if delta.numel() == 0:
            return out
        out[rs, tok, fs] += delta.to(out.dtype)
        return out
    ridx = torch.as_tensor(rows, dtype=torch.long, device=out.device)
    if ridx.numel() == 0:
        return out
    delta = lora(x if x_selected else x.index_select(0, ridx)[:, tok])
    sub = out.index_select(0, ridx)
    sub[:, tok, fs] += delta.to(out.dtype)
    out.index_copy_(0, ridx, sub)
    return out


class Bank:
    """The increments of one side (reading or drawing) for every layer, on one device."""

    def __init__(self, state: Dict[str, torch.Tensor], layers: int, targets, scale: float, device, dtype):
        self.targets = tuple(targets)
        self.layers = []
        for i in range(layers):
            d = {}
            for t in self.targets:
                A, B = state[f"layers.{i}.{t}.A"], state[f"layers.{i}.{t}.B"]
                d[t] = Delta(A.to(device=device, dtype=dtype), B.to(device=device, dtype=dtype), scale)
            self.layers.append(d)

    def layer(self, i: int) -> Dict[str, Delta]:
        return self.layers[i] if i < len(self.layers) else {}

    @property
    def nbytes(self) -> int:
        return sum(d.A.numel() * d.A.element_size() + d.B.numel() * d.B.element_size() for lay in self.layers for d in lay.values())
