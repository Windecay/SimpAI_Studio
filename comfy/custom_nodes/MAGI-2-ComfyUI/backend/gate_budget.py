"""Sparse attention that asks the model's own gates which heads matter.

MAGI-2 multiplies the result of every attention head by a gate, one number per token and head, and the gates are known
before the attention runs. In many layers a quarter of the 64 heads makes up most of the output, while others are almost
closed. So the heads share one budget: a head that can change the output reads more key blocks exactly, a nearly closed one
reads very few. The average stays what the user asked for, and so does the cost.

Heads of a similar budget go into one call, because Comfy Kitchen's kernel takes one budget per call."""

from __future__ import annotations

import torch
from torch import Tensor

POWER = 0.6  # budget = need ** (POWER / 2); need is an energy. Higher helps unequal layers and hurts the others
MOST = 0.95  # no head reads more than this
GROUP = 8
PROBES = 16  # tokens that show how large a head's part of the output can be


def head_need(gate: Tensor, v: Tensor, project, sizes) -> Tensor:
    """[H] gate energy x the energy that values of this size have after the output projection.
    ``gate`` [rows, H]; ``v`` [rows, G, D]; ``project``: the layer's output projection; ``sizes``: rows per modality."""
    H, (_, G, D), video = gate.shape[1], v.shape, int(sizes[0])
    rows = max(1, video)
    at = torch.linspace(0, rows - 1, PROBES, device=v.device).long()
    probes = v.new_zeros(H, PROBES, H, D)
    heads = torch.arange(H, device=v.device)
    probes[heads, :, heads] = v[at].transpose(0, 1).repeat_interleave(H // G, 0)
    alone = project(probes.view(H * PROBES, H * D), [H * PROBES] + [0] * (len(sizes) - 1)).float()
    return gate[: rows : max(1, rows // 4096)].float().square().mean(0) * alone.square().sum(1).view(H, PROBES).mean(1)


def share_out(need: Tensor, keep: float) -> list[tuple[list[int], float]]:
    """(heads, part of the key blocks they read), ``keep`` on average."""
    want = need.float().clamp_min(0).pow(POWER / 2).cpu()
    if not bool(torch.isfinite(want).all()) or float(want.max()) <= 0:
        want = torch.ones_like(want)
    want = want / want.max()
    low, high = 0.0, 1e6
    for _ in range(60):
        middle = (low + high) / 2
        if float((want * middle).clamp(max=MOST).mean()) < keep:
            low = middle
        else:
            high = middle
    part = (want * high).clamp(max=MOST)
    order = part.argsort().tolist()
    groups = [sorted(order[i : i + GROUP]) for i in range(0, len(order), GROUP)]
    return [(g, max(1e-3, float(part[g].mean()))) for g in groups]
