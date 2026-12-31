"""Long videos with attention only to the seconds nearby.

In normal attention every token of a video looks at every other one, so twice the length costs four times the work.
Here a part of the video looks at a window of a few seconds around it, at the first moments of the video, which keep
people and places the same, and at the text and the references. The video stays in one piece: unlike with overlapping
clips there are no joins, and nothing is calculated twice."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import Tensor

Ranges = tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Part:
    queries: Ranges  # rows of the sequence that are calculated together
    keys: Ranges  # rows they look at


def _joined(ranges) -> Ranges:
    """Sorted, without empty ranges, and each row only once."""
    out: list[list[int]] = []
    for lo, hi in sorted(r for r in ranges if r[1] > r[0]):
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return tuple((lo, hi) for lo, hi in out)


def plan(frames: int, frame_rows: int, audio_rows: int, valid: int, window: int, start: int) -> list[Part] | None:
    """The parts of a sequence of ``frames`` latent frames of ``frame_rows`` tokens, the audio, and the text and the
    references up to ``valid``. ``window`` and ``start`` are latent frames. None if the window holds the whole video."""
    if window < 1:
        raise ValueError("The attention window must have at least one frame.")
    if window + start >= frames:
        return None
    video = frames * frame_rows
    rest = (video + audio_rows, valid)

    def rows(lo: int, hi: int) -> Ranges:
        """The picture and the sound of these frames."""
        return ((lo * frame_rows, hi * frame_rows),
                (video + round(lo * audio_rows / frames), video + round(hi * audio_rows / frames)))

    parts, step = [], max(1, window // 5)
    for lo in range(0, frames, step):
        hi = min(lo + step, frames)
        first = min(max(0, (lo + hi - window) // 2), frames - window)
        parts.append(Part(_joined(rows(lo, hi)), _joined((*rows(0, start), *rows(first, first + window), rest))))
    if rest[1] > rest[0]:
        parts.append(Part((rest,), ((0, valid),)))  # the text and the references see everything
    return parts


def _take(t: Tensor, ranges: Ranges) -> Tensor:
    return t[ranges[0][0]:ranges[0][1]] if len(ranges) == 1 else torch.cat([t[lo:hi] for lo, hi in ranges])


def attention(q: Tensor, k: Tensor, v: Tensor, sinks: Tensor, valid: int, parts: list[Part], mode: str) -> Tensor:
    """``attention_with_sinks`` for a plan. The result is written over ``q``."""
    from .attention import exact_mode, grouped, over_queries

    if mode == "Similar":
        mode = exact_mode()
    elif mode != "SageAttention":
        mode = "Flash H8"  # exact; the sparse ones choose their own keys and would gain little here
    token = over_queries.set(True)
    try:
        for part in parts:
            mine = _take(q, part.queries)
            grouped(mine, _take(k, part.keys), _take(v, part.keys), sinks, sum(hi - lo for lo, hi in part.keys), mode,
                    rows=len(mine))
            if len(part.queries) > 1:  # else ``mine`` is a view of ``q``
                at = 0
                for lo, hi in part.queries:
                    q[lo:hi] = mine[at:at + hi - lo]
                    at += hi - lo
    finally:
        over_queries.reset(token)
    q[valid:].zero_()
    return q
