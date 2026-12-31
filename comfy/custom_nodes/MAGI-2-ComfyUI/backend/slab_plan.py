"""Where every slab of an EntroPack model lives when the model is larger than the RAM it may use.

The first experts stay on the card and take no RAM. Of the rest, the share that does not fit is read from the disk in every
step. Those slabs are spread evenly over the model: the disk then works during the whole step, while the card calculates.
Left together at the end of the model, the card would have to wait for them."""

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
    room = card
    for k in experts:
        if size[k] > room:
            break
        plan.card.add(k)
        room -= size[k]
    rest = [k for k in experts if k not in plan.card]
    need = sum(size[k] for k in rest)
    if not need:
        return plan
    room = ram - sum(size[k] for k in order if not is_expert(k)) - max(size[k] for k in rest)
    share, owed = min(1.0, max(0.0, 1 - room / need)), 0.0
    for k in rest:
        owed += share * size[k]
        if owed >= size[k] * 0.999:
            plan.disk.add(k)
            owed -= size[k]
    return plan
