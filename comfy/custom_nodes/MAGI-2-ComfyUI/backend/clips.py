"""Several clips in one go: the windows of a long video, or a batch.

The clips are put one after another and pass through the layers as if they were one video. Only the attention keeps
them apart. Every expert is unpacked once and works on the tokens of all clips together, and the clips use the same
read-ahead and memory plan as a single video."""

from __future__ import annotations

from types import SimpleNamespace

import torch
from torch import Tensor

from . import long_video


def joined_context(ctxs, device) -> SimpleNamespace:
    """The ``ForwardContext`` of all clips together: rows sorted by modality, then by clip."""
    totals = [int(c.perm.shape[0]) for c in ctxs]
    first = [sum(totals[:i]) for i in range(len(totals))]
    kinds = len(ctxs[0].sizes)
    rows = []  # (clip, first row in the clip, rows)
    for m in range(kinds):
        for b, c in enumerate(ctxs):
            if c.sizes[m]:
                rows.append((b, sum(c.sizes[:m]), c.sizes[m]))
    perm = torch.cat([ctxs[b].perm[at : at + n].to(device) + first[b] for b, at, n in rows])
    return SimpleNamespace(
        perm=perm, inv_perm=torch.argsort(perm), sizes=[sum(c.sizes[m] for c in ctxs) for m in range(kinds)],
        valid=sum(totals), rows=rows, clips=[(f, f + n, int(c.valid)) for f, n, c in zip(first, totals, ctxs)])


class JoinedClips:
    """Runs the layers of ``model`` on several clips. ``card``: where the state of the clips stays, or None for RAM."""

    def __init__(self, model, device: torch.device, card: torch.device | None) -> None:
        self.model, self.device = model, device
        self.keep_state_on(card)

    def keep_state_on(self, card: torch.device | None) -> None:
        self.on_card = card is not None
        self.buffer = long_video.enable(self.model, card).buffer

    @torch.no_grad()
    def __call__(self, hiddens: list[Tensor], ropes: list[Tensor], ctxs: list) -> list[Tensor]:
        """The rows of each clip, sorted by modality. The result is written over ``hiddens`` after the last layer, so a
        step that runs out of memory can start again."""
        ctx = joined_context(ctxs, self.device)
        rope = torch.cat([r.to(self.device) for r in ropes])
        state = self.buffer(rope.shape[0], hiddens[0].shape[1])
        at = 0
        for b, lo, n in ctx.rows:
            state[at : at + n].copy_(hiddens[b][lo : lo + n])
            at += n
        for layer in self.model.block.layers:
            state = layer(state, rope, ctx)
        # The last layer can still be writing pinned RAM when the CPU starts splitting clips.
        if self.device.type == "cuda" and state.device.type == "cpu":
            torch.cuda.current_stream(self.device).synchronize()
        at = 0
        for b, lo, n in ctx.rows:
            hiddens[b][lo : lo + n].copy_(state[at : at + n], non_blocking=True)
            at += n
        if self.device.type == "cuda":
            torch.cuda.current_stream(self.device).synchronize()
        return hiddens
