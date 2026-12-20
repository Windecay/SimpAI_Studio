"""Mix: which pictures the target reads, where and how strongly. Pure Python (no torch, no ComfyUI).

In Mix every picture is encoded in its own mode (cs / char / style) and the target reads all of them:

    bias(picture, row) = log(strength) [+ log(1 - fidelity) on negative rows]      or "not read"

"Not read" (a style picture before its first block, a negative row at fidelity 1, strength 0) means the picture's
keys are left out of that attention call, which equals a bias of minus infinity and costs nothing.
"""
from __future__ import annotations

import math

MODES = ("cs", "char", "style")
MAX_PICTURES = 8

# Where a style picture starts to be read, as a fraction of the model's depth: block 10 of 28. Measured 2026-12-02
# on snapref_v2s_pre1 with one character and one style picture (6 cells, one seed): the style arrives through the
# blocks from 10 on (read only in blocks 0-9 the style gain is +0.017 CSD, from 10 on +0.123, everywhere +0.136),
# the character stays as close (CCIP 0.059 vs 0.066) and 36% of the style keys are never attended. A fraction, so
# Anima 2.9B (40 blocks) starts at block 14.
STYLE_FROM = 10 / 28


def first_block(mode: str, n_blocks: int) -> int:
    """The first block that reads a picture of this mode."""
    if mode != "style":
        return 0
    return min(max(math.floor(STYLE_FROM * n_blocks + 0.5), 0), n_blocks - 1)


def parse_roles(text, count: int) -> list[str]:
    """The simple node's mix_roles ("char,style,cs", one entry per picture slot) -> a mode per slot. A missing or
    unknown entry takes the slot's default: the first picture is the character, the others the style. The front
    end (web/snapref.js parseRoles) reads the same text the same way."""
    parts = [part.strip() for part in str(text or "").split(",")]
    return [parts[i] if i < len(parts) and parts[i] in MODES else ("char" if i == 0 else "style") for i in range(count)]


def pictures(items, limit: int = MAX_PICTURES) -> list:
    """[(picture, mode, strength)] checked: strength 0 leaves a picture out; an unknown mode or too many is an error."""
    out = []
    for picture, mode, strength in items:
        if mode not in MODES:
            raise ValueError(f"SnapRef Mix: a picture's mode must be one of {', '.join(MODES)} (got {mode!r})")
        if strength > 0:
            out.append((picture, mode, float(strength)))
    if len(out) > limit:
        raise ValueError(f"SnapRef Mix: at most {limit} pictures ({len(out)} given; an IMAGE batch counts every "
                         "picture in it)")
    return out


def row_classes(weights, flags, rows_per_flag: int, negative: float = 0.0, off: bool = False) -> list:
    """Batch rows grouped by what they read: [(rows, [(picture index, bias), ...]), ...], positive rows first.

    flags: ComfyUI's cond_or_uncond of the call (0 = positive, 1 = negative), one entry per chunk of rows_per_flag
    rows. negative = 1 - fidelity: how much the negative rows read every picture (0 = not at all). off: a call that
    must not read at all. Rows that read the same pictures with the same biases share a class, so there is one
    class (everything reads the same, or nothing reads) or two (positive rows read, negative rows read less)."""
    positive = [c * rows_per_flag + r for c, f in enumerate(flags) if f == 0 for r in range(rows_per_flag)]
    others = [c * rows_per_flag + r for c, f in enumerate(flags) if f != 0 for r in range(rows_per_flag)]
    read = [] if off else [(i, math.log(w)) for i, w in enumerate(weights)]
    weaker = [(i, bias + math.log(negative)) for i, bias in read] if negative > 0 else []
    classes = [(rows, groups) for rows, groups in ((positive, read), (others, weaker)) if rows]
    if len(classes) == 2 and classes[0][1] == classes[1][1]:
        return [(sorted(positive + others), read)]
    return classes
