"""Keep one model's expert weights across successful runs without retaining file mappings."""

from __future__ import annotations

from torch import Tensor

KEEP = False
Pack = dict[str, "Tensor | None"]
_packs: dict[tuple[str, int], Pack] = {}
# EntroPack exact-pinned slab caches kept across videos: (model_dir_str -> (ram_cache, non_moe_cpu, meta_cache))
_ep_state: dict[str, tuple[dict, dict, dict]] = {}


class OwnedPack(dict):
    """All tensors own their CPU buffers and remain valid after the model file closes."""


def _size(pack: Pack) -> int:
    return sum(t.numel() * t.element_size() for t in pack.values() if t is not None)


def held() -> int:
    """Bytes that would be free again after ``drop()``."""
    ep_bytes = 0
    for ram_c, nm_c, _ in _ep_state.values():
        ep_bytes += sum(t.numel() * t.element_size() for t in ram_c.values() if t is not None)
        ep_bytes += sum(t.numel() * t.element_size() for t in nm_c.values() if t is not None)
    return sum(map(_size, _packs.values())) + ep_bytes


def put(model: str, packs: dict[int, Pack]) -> None:
    """Call it before the file of the model is closed."""
    if not KEEP:
        return
    for layer, pack in packs.items():
        if isinstance(pack, OwnedPack):
            _packs[(model, layer)] = pack
            continue
        main = pack.get("gu_q")
        if main is not None and main.is_pinned():
            # the small tensors are windows on the file, which closes after the video: reading them then would crash
            _packs[(model, layer)] = {k: t if t is None or t.is_pinned() else t.clone() for k, t in pack.items()}


def take(model: str, layer: int) -> Pack | None:
    return _packs.pop((model, layer), None)


def put_ep(model: str, ram_cache: dict, non_moe_cpu: dict, meta_cache: dict) -> None:
    """Retain EntroPack pinned RAM slabs, raw non-MoE tensors, and parsed CPU headers across videos."""
    if not KEEP or (not ram_cache and not non_moe_cpu):
        return
    drop(all_but=f"ep:{model}")
    _ep_state[f"ep:{model}"] = (dict(ram_cache), dict(non_moe_cpu), dict(meta_cache))


def ep_slab_bytes(model: str) -> int:
    """Only these slabs can be reused without allocating more host memory."""
    state = _ep_state.get(f"ep:{model}")
    return _size(state[0]) if state else 0


def take_ep(model: str, limit: int) -> tuple[dict, dict, dict] | None:
    """Pop retained EntroPack caches for ``model`` so the next run skips cold SSD reads & pinning. Slabs beyond
    ``limit`` bytes and every other model are dropped: two of them do not fit in RAM."""
    state = _ep_state.pop(f"ep:{model}", None)
    drop()
    if state is None:
        return None
    slabs, used = {}, 0
    for key, t in state[0].items():
        size = t.numel() * t.element_size()
        if used + size <= limit:
            slabs[key], used = t, used + size
    return slabs, state[1], state[2]


def drop(all_but: str | None = None) -> None:
    for key in [k for k in _packs if k[0] != all_but]:
        del _packs[key]
    for key in [k for k in _ep_state if k != all_but]:
        del _ep_state[key]
