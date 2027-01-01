"""Where every slab of an EntroPack model lives when the model is larger than the RAM it may use.

Some experts stay on the card and take no RAM. Of the rest, the share that does not fit is read from the disk in every step.
Both are spread evenly over the model: the disk then works during the whole step, while the card calculates. With the ones on
the card together at the beginning, the disk had nothing to do in the first fifth of a step, and the card waited later."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_NAME = re.compile(r"block\.layers\.(\d+)\.(.*)\.ep_slab_(\d+)$")


def is_expert(key: str) -> bool:
    return ".moe_mlp.W_" in key


def reading_order(keys) -> list[str]:
    """The slabs in the order in which a step needs them: layer by layer, the experts last, both parts of one together."""
    found = []
    for key in keys:
        m = _NAME.match(key)
        if m:
            found.append(((int(m[1]), is_expert(key), int(m[3]) if is_expert(key) else 0, "W_down" in key, key), key))
    return [key for _, key in sorted(found)]


@dataclass
class Plan:
    card: set[str] = field(default_factory=set)
    disk: set[str] = field(default_factory=set)


def make(order: list[str], size: dict[str, int], ram: int, card: int) -> Plan | None:
    """``None`` if everything fits in RAM."""
    if sum(size[k] for k in order) <= ram:
        return None
    plan = Plan()
    experts = [k for k in order if is_expert(k)]
    total = sum(size[k] for k in experts)
    room, share, owed = card, min(1.0, card / total), 0.0
    for k in experts:
        owed += share * size[k]
        if owed >= size[k] * 0.999 and size[k] <= room:
            plan.card.add(k)
            owed -= size[k]
            room -= size[k]
    rest = [k for k in experts if k not in plan.card]
    need = sum(size[k] for k in rest)
    if not need:
        return plan
    room = ram - sum(size[k] for k in order if not is_expert(k)) - max(size[k] for k in rest)
    left = min(need, max(0, need - room))
    share, owed = left / total, 0.0
    for k in experts:
        owed += share * size[k]  # also for the ones on the card, so that the reads are even over the whole model
        if k not in plan.card and owed >= size[k] * 0.999:
            plan.disk.add(k)
            owed -= size[k]
            left -= size[k]
    for k in reversed(rest):  # rounding must not leave more in RAM than fits
        if left <= 0:
            break
        if k not in plan.disk:
            plan.disk.add(k)
            left -= size[k]
    return plan
