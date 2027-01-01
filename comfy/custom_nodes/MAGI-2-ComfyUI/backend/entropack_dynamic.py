"""Dynamic per-step multi-tier EntroPack slab reader (Mamad-style runtime selection).

Combines 2 or more slab-interchangeable EntroPack folders (same ``chunk_experts`` and
same ``per_expert_permuted`` layout, e.g. ``entropack_perexpert_1b_sharded``,
``entropack_perexpert_2.2b_sharded``, ``entropack_perexpert_3.4b_sharded``, and
``entropack_8b_sharded``) via a tiny ``entropack_dynamic.json`` manifest:

    {
      "format": "magi2_entropack_dynamic_v1",
      "target_avg_bpp": 2.6,
      "tiers": [
        "../entropack_perexpert_1b_sharded",
        "../entropack_perexpert_2.2b_sharded",
        "../entropack_perexpert_3.4b_sharded",
        "../entropack_8b_sharded"
      ]
    }

On EVERY diffusion step and EVERY MoE layer, right after routing, this reader computes
the exact routed squared-weight mass of each active 32-expert slab for the current
prompt and dynamically selects the optimal tier per slab under ``target_avg_bpp``:
- Hot slabs for this prompt -> promoted to high-bit tiers (``3.4b`` / ``8b``)
- Medium slabs -> middle tiers (``2.2b`` / ``3b``)
- Cold slabs -> lowest tier (``1b``)
- Zero-token slabs -> skipped completely (0 bytes read)
"""

from __future__ import annotations

import heapq
import json
import math
from pathlib import Path
from typing import Any

import torch
from torch import Tensor

DYNAMIC_MANIFEST_NAME = "entropack_dynamic.json"
DYNAMIC_FORMAT = "magi2_entropack_dynamic_v1"


def is_dynamic_entropack_dir(path: str | Path) -> bool:
    """Return True if ``path`` is a directory containing a valid ``entropack_dynamic.json``."""
    p = Path(path)
    manifest = p / DYNAMIC_MANIFEST_NAME if p.is_dir() else p
    if not manifest.is_file() or manifest.name != DYNAMIC_MANIFEST_NAME:
        return False
    try:
        obj = json.loads(manifest.read_text(encoding="utf-8"))
        return obj.get("format") == DYNAMIC_FORMAT and isinstance(obj.get("tiers"), list) and len(obj["tiers"]) >= 2
    except Exception:
        return False


def _est_rse(bpp: float) -> float:
    """Empirical EntroPack E8+tile-rANS weight relative squared error curve (fits 0.6b..8.0b)."""
    return math.pow(2.0, -1.85 * max(0.2, float(bpp)))


def select_slab_tiers(
    masses: list[float],
    tier_bpps: list[float],
    target_avg_bpp: float,
    cached_min_tier: list[int] | None = None,
) -> list[int]:
    """Choose a tier index ``0..K-1`` for each active slab via greedy RD slope maximization.

    ``tier_bpps`` must be sorted ascending. If ``cached_min_tier[i]`` is provided (e.g. a
    higher tier already resident in VRAM/RAM), slab ``i`` starts at that tier at 0 extra cost.
    """
    n = len(masses)
    k = len(tier_bpps)
    if n == 0:
        return []
    if k <= 1:
        return [0] * n

    rse = [_est_rse(b) for b in tier_bpps]
    chosen = [0] * n
    used = 0.0
    for i in range(n):
        c0 = 0
        if cached_min_tier is not None and cached_min_tier[i] > 0:
            c0 = min(k - 1, int(cached_min_tier[i]))
        chosen[i] = c0
        # Cached slabs already in RAM/VRAM count as tier_bpps[0] marginal disk cost
        used += tier_bpps[0] if c0 > 0 else tier_bpps[c0]

    budget = max(used, float(target_avg_bpp) * n)
    heap: list[tuple[float, int, int]] = []

    def push_next(i: int, cur: int) -> None:
        if cur + 1 >= k:
            return
        dr = tier_bpps[cur + 1] - tier_bpps[cur]
        dd = max(0.0, float(masses[i])) * (rse[cur] - rse[cur + 1])
        if dr > 1e-9 and dd > 0.0:
            heapq.heappush(heap, (-(dd / dr), i, cur + 1))

    for i in range(n):
        push_next(i, chosen[i])

    while heap:
        _, i, nxt = heapq.heappop(heap)
        if chosen[i] != nxt - 1:
            continue
        dr = tier_bpps[nxt] - tier_bpps[nxt - 1]
        if used + dr <= budget + 1e-9:
            chosen[i] = nxt
            used += dr
            push_next(i, nxt)

    return chosen


class DynamicEntroPackSlabReader:
    """Drop-in ``EntroPackSlabReader`` replacement that picks each slab's tier dynamically per step."""

    def __init__(
        self,
        model_dir: str | Path,
        device: torch.device | str = "cuda",
        ram_cache_bytes: int = 0,
        vram_cache_bytes: int = 0,
        pin_memory: bool = True,
        io_threads: int = 8,
        prefetch_ahead: int = 16,
        enable_ping_pong: bool = True,
        direct_io: bool = True,
        entropack_compute: str = "BF16 (Exact)",
    ) -> None:
        from .entropack_ops import EntroPackSlabReader

        p = Path(model_dir)
        manifest_path = p / DYNAMIC_MANIFEST_NAME if p.is_dir() else p
        base_dir = manifest_path.parent
        cfg = json.loads(manifest_path.read_text(encoding="utf-8"))
        if cfg.get("format") != DYNAMIC_FORMAT:
            raise ValueError(f"Invalid dynamic EntroPack manifest: {manifest_path}")

        raw_tiers = cfg.get("tiers") or []
        if len(raw_tiers) < 2:
            raise ValueError(f"Dynamic EntroPack manifest requires at least 2 tiers: {manifest_path}")

        resolved_paths: list[Path] = []
        for entry in raw_tiers:
            tp = Path(entry)
            if not tp.is_absolute():
                tp = (base_dir / tp).resolve()
            if not tp.exists():
                raise FileNotFoundError(f"Dynamic EntroPack tier not found: {tp}")
            resolved_paths.append(tp)

        # Open child readers; split cache budget across tiers (favor highest + lowest tiers)
        # First probe metadata to sort ascending by target_bpp.
        n_tiers = len(resolved_paths)
        per_tier_ram = max(0, int(ram_cache_bytes)) // n_tiers
        per_tier_vram = max(0, int(vram_cache_bytes)) // n_tiers
        readers = [
            EntroPackSlabReader(
                model_dir=tp,
                device=device,
                ram_cache_bytes=per_tier_ram,
                vram_cache_bytes=per_tier_vram,
                pin_memory=pin_memory,
                io_threads=max(2, io_threads // n_tiers),
                prefetch_ahead=prefetch_ahead,
                enable_ping_pong=enable_ping_pong,
                direct_io=direct_io,
                entropack_compute=entropack_compute,
            )
            for tp in resolved_paths
        ]
        for reader in readers:
            reader._decode_budget //= n_tiers
        readers.sort(key=lambda r: float(r.target_bpp))

        # Validate slab interchangeability: identical chunk_experts & permutation flag
        ref = readers[0]
        ref_perm = bool(ref.meta.get("per_expert_permuted", False))
        for r in readers[1:]:
            if r.chunk_experts != ref.chunk_experts:
                raise ValueError(
                    f"Dynamic EntroPack tier mismatch: chunk_experts={r.chunk_experts} ({r.model_dir}) "
                    f"!= {ref.chunk_experts} ({ref.model_dir})"
                )
            if bool(r.meta.get("per_expert_permuted", False)) != ref_perm:
                raise ValueError(
                    f"Dynamic EntroPack tier mismatch: per_expert_permuted={bool(r.meta.get('per_expert_permuted', False))} "
                    f"({r.model_dir}) != {ref_perm} ({ref.model_dir})"
                )

        self.model_dir = base_dir
        self.device = torch.device(device)
        self.readers = readers
        self.tier_bpps: list[float] = [float(r.target_bpp) for r in readers]
        self.chunk_experts: int = ref.chunk_experts
        self.non_moe_bpp: float = ref.non_moe_bpp
        self.target_bpp: float = float(cfg.get("target_avg_bpp", sum(self.tier_bpps) / len(self.tier_bpps)))
        self.is_mixed_bpp: bool = True
        self.enable_ping_pong: bool = ref.enable_ping_pong
        self.weight_map: dict[str, str] = ref.weight_map
        self.meta: dict[str, Any] = {
            "format": DYNAMIC_FORMAT,
            "target_bpp": self.target_bpp,
            "non_moe_bpp": self.non_moe_bpp,
            "chunk_experts": self.chunk_experts,
            "tiers": [str(r.model_dir) for r in readers],
            "tier_bpps": self.tier_bpps,
            "total_comp_bytes": int(sum(int(r.meta.get("total_comp_bytes", 0)) for r in readers) / len(readers)),
        }
        self.ram_cache_bytes = int(ram_cache_bytes)
        self.vram_cache_bytes = int(vram_cache_bytes)
        self.prefetch_next_step: bool = True
        self._telemetry_cb = None
        self.tier_picks: list[int] = [0] * len(readers)
        self._grouped_mm = ref._grouped_mm
        self._build_tile_table = ref._build_tile_table
        self._use_int8 = getattr(ref, "_use_int8", False)
        self._h16 = getattr(ref, "_h16", None)
        self._compact_kernel = ref._compact_kernel

    @property
    def _ram_used(self) -> int:
        return sum(r._ram_used for r in self.readers)

    @property
    def _ram_cache(self) -> dict[str, Tensor]:
        return self.readers[0]._ram_cache

    def stats(self) -> dict[str, Any]:
        return {
            "compact_hits": sum(r.compact_hits for r in self.readers),
            "compact_fallbacks": sum(r.compact_fallbacks for r in self.readers),
            "decode_hits": sum(r.decode_hits for r in self.readers),
            "decode_misses": sum(r.decode_misses for r in self.readers),
            "decode_plans": sum(len(r._decode_cache) for r in self.readers),
            "decode_plan_bytes": sum(r._decode_bytes for r in self.readers),
            "vram_hits": sum(r.vram_hits for r in self.readers),
            "ram_hits": sum(r.ram_hits for r in self.readers),
            "ssd_reads": sum(r.ssd_reads for r in self.readers),
            "vram_used_bytes": sum(r._vram_used for r in self.readers),
            "ram_used_bytes": sum(r._ram_used for r in self.readers),
            "tier_picks": {f"{b:g}b": c for b, c in zip(self.tier_bpps, self.tier_picks)},
        }

    def clear_vram_cache(self) -> None:
        for r in self.readers:
            r.clear_vram_cache()

    def close(self) -> None:
        for r in self.readers:
            r.close()

    def begin_layer(self, li: int) -> bool:
        return False

    def prefetch_layer_slabs(self, li: int, max_slabs: int = 4) -> None:
        # Warm non-MoE/lowest-tier first slabs gently if desired
        self.readers[0].prefetch_layer_slabs(li, max_slabs=min(2, max_slabs))

    def load_param(self, logical_key: str, device: torch.device | None = None) -> Tensor:
        return self.readers[0].load_param(logical_key, device=device)

    def _highest_cached_tier(self, gu_key: str, dn_key: str) -> int:
        for ti in range(len(self.readers) - 1, 0, -1):
            r = self.readers[ti]
            if (gu_key in r._vram_cache or gu_key in r._ram_cache) and (
                dn_key in r._vram_cache or dn_key in r._ram_cache
            ):
                return ti
        return 0

    def run_layer_experts(
        self,
        li: int,
        x_heads: list[Tensor],
        probs: Tensor,
        ids: Tensor,
        active_heads: list[int],
        head_start: int,
        num_experts: int,
        top_k: int,
        swiglu_fn,
        d_expert: int = 2048,
        out_buf: Tensor | None = None,
    ) -> Tensor:
        """Route tokens, dynamically pick the optimal tier per active slab, and execute."""
        S = x_heads[0].shape[0]
        lH = probs.shape[0]
        D = x_heads[0].shape[1]
        out = torch.zeros(S, lH, D, dtype=torch.float32, device=self.device)
        gu_prefix = f"block.layers.{li}.mlp.moe_mlp.W_gate_up"
        dn_prefix = f"block.layers.{li}.mlp.moe_mlp.W_down"
        cs = self.chunk_experts
        slabs_per_head = num_experts // cs

        flat_ids = ids.flatten(1)
        sorted_ids, order = flat_ids.sort(dim=1, stable=True)
        edges = torch.arange(num_experts + 1, device=ids.device, dtype=ids.dtype)
        boundaries = torch.searchsorted(sorted_ids, edges.repeat(lH, 1))
        counts_by_head = boundaries.diff(dim=1).tolist()
        tokens = order // top_k
        weights = probs.flatten(1).gather(1, order).float()
        weights_sq_cumsum = weights.pow(2).cumsum(dim=1)
        del sorted_ids, order

        active_jobs: list[tuple[str, str, int, Tensor, Tensor, list[int]]] = []
        masses: list[float] = []
        global_slabs: list[int] = []
        cached_tiers: list[int] = []
        for pos, h in enumerate(active_heads):
            global_h = head_start + h
            sorted_toks, sorted_wts = tokens[h], weights[h]
            csum = weights_sq_cumsum[h]
            counts = counts_by_head[h]
            cur_tok = 0
            for local_s in range(slabs_per_head):
                e0 = local_s * cs
                slab_counts = counts[e0 : e0 + cs]
                slab_tok_total = sum(slab_counts)
                if slab_tok_total == 0:
                    continue
                end_tok = cur_tok + slab_tok_total
                m_val = float(csum[end_tok - 1].item() - (csum[cur_tok - 1].item() if cur_tok > 0 else 0.0))
                global_slab_idx = global_h * slabs_per_head + local_s
                gu_key = f"{gu_prefix}.ep_slab_{global_slab_idx:03d}"
                dn_key = f"{dn_prefix}.ep_slab_{global_slab_idx:03d}"
                active_jobs.append(
                    (
                        gu_key,
                        dn_key,
                        pos,
                        sorted_toks[cur_tok:end_tok],
                        sorted_wts[cur_tok:end_tok],
                        slab_counts,
                    )
                )
                masses.append(m_val)
                global_slabs.append(global_slab_idx)
                cached_tiers.append(self._highest_cached_tier(gu_key, dn_key))
                cur_tok = end_tok

        if not active_jobs:
            return out if out_buf is None else out_buf.copy_(out)

        chosen_tiers = select_slab_tiers(masses, self.tier_bpps, self.target_bpp, cached_min_tier=cached_tiers)
        for ti in chosen_tiers:
            self.tier_picks[ti] += 1

        # Prefetch chosen slabs into each tier's I/O pool right away!
        by_tier_keys: dict[int, list[str]] = {}
        for (gu_key, dn_key, *_), ti in zip(active_jobs, chosen_tiers):
            by_tier_keys.setdefault(ti, []).extend((gu_key, dn_key))
        for ti, keys in by_tier_keys.items():
            self.readers[ti].prefetch_slabs(keys)

        _max_slab_toks = 131072
        use_int8_layer = (
            bool(getattr(self, "_use_int8", False))
            and getattr(self, "_h16", None) is not None
            and getattr(self, "_build_tile_table", None) is not None
            and (D % 256 == 0)
            and (d_expert % 256 == 0)
            and (D % 128 == 0)
        )
        rounded_heads: dict[int, tuple[Tensor, Tensor]] = {}
        if use_int8_layer:
            from . import int8_experts as _i8e
        else:
            _i8e = None

        for (gu_key, dn_key, pos, slab_toks, slab_wts, slab_counts), ti in zip(active_jobs, chosen_tiers):
            reader = self.readers[ti]
            xh = x_heads[pos]
            h = active_heads[pos]
            compact = use_int8_layer and reader._compact_kernel is not None
            if compact:
                w_gu_i8, gu_sc = reader.compact_weights(gu_key, "gu", (cs, 2 * d_expert, D))
                w_dn_i8, dn_sc = reader.compact_weights(dn_key, "dn", (cs, D, d_expert))
            else:
                w_gu = reader.decode_slab_gpu(gu_key, role="gu").reshape(cs, 2 * d_expert, D)
                w_dn = reader.decode_slab_gpu(dn_key, role="dn").reshape(cs, D, d_expert)

            slab_tok_total = int(slab_toks.numel())
            if use_int8_layer and _i8e is not None and self._h16 is not None and self._build_tile_table is not None:
                x_pair = rounded_heads.get(pos)
                if x_pair is None:
                    x_pair = _i8e.round_rows(xh, self._h16)
                    rounded_heads[pos] = x_pair
                x_i8, x_sc = x_pair
                if not compact:
                    w_gu_i8, gu_sc = _i8e.rotate_quant_weights(w_gu, self._h16)
                    w_dn_i8, dn_sc = _i8e.rotate_quant_weights(w_dn, self._h16)
                    del w_gu, w_dn
                if slab_tok_total <= _max_slab_toks:
                    tab, bm = self._build_tile_table(slab_counts, self.device)
                    hid = _i8e.hidden(x_i8, x_sc, slab_toks.int(), w_gu_i8, gu_sc, tab, bm)
                    hid_i8, hid_sc = _i8e.round_rows(hid, self._h16)
                    del hid
                    slab_out = _i8e.output(hid_i8, hid_sc, w_dn_i8, dn_sc, tab, bm)
                    out[:, h].index_add_(0, slab_toks, slab_out.float() * slab_wts[:, None])
                    del hid_i8, hid_sc, slab_out
                else:
                    e_off = 0
                    tok_off = 0
                    while e_off < cs:
                        e_end = e_off
                        c_tot = 0
                        while e_end < cs and (e_end == e_off or c_tot + slab_counts[e_end] <= _max_slab_toks):
                            c_tot += slab_counts[e_end]
                            e_end += 1
                        if c_tot > 0:
                            c_toks = slab_toks[tok_off : tok_off + c_tot]
                            c_wts = slab_wts[tok_off : tok_off + c_tot]
                            tab, bm = self._build_tile_table(slab_counts[e_off:e_end], self.device)
                            hid = _i8e.hidden(
                                x_i8, x_sc, c_toks.int(), w_gu_i8[e_off:e_end], gu_sc[e_off:e_end], tab, bm
                            )
                            hid_i8, hid_sc = _i8e.round_rows(hid, self._h16)
                            del hid
                            c_out = _i8e.output(
                                hid_i8, hid_sc, w_dn_i8[e_off:e_end], dn_sc[e_off:e_end], tab, bm
                            )
                            out[:, h].index_add_(0, c_toks, c_out.float() * c_wts[:, None])
                            del hid_i8, hid_sc, c_out
                            tok_off += c_tot
                        e_off = e_end
                del w_gu_i8, gu_sc, w_dn_i8, dn_sc
            elif self._grouped_mm is not None and self._build_tile_table is not None:
                if slab_tok_total <= _max_slab_toks:
                    slab_in = xh.index_select(0, slab_toks)
                    tab, bm = self._build_tile_table(slab_counts, self.device)
                    gu = self._grouped_mm(slab_in, w_gu, tab, bm)
                    hid = swiglu_fn(gu).to(xh.dtype)
                    slab_out = self._grouped_mm(hid, w_dn, tab, bm)
                    out[:, h].index_add_(0, slab_toks, slab_out.float() * slab_wts[:, None])
                    del slab_in, gu, hid, slab_out
                else:
                    e_off = 0
                    tok_off = 0
                    while e_off < cs:
                        e_end = e_off
                        c_tot = 0
                        while e_end < cs and (e_end == e_off or c_tot + slab_counts[e_end] <= _max_slab_toks):
                            c_tot += slab_counts[e_end]
                            e_end += 1
                        if c_tot > 0:
                            c_toks = slab_toks[tok_off : tok_off + c_tot]
                            c_wts = slab_wts[tok_off : tok_off + c_tot]
                            c_in = xh.index_select(0, c_toks)
                            tab, bm = self._build_tile_table(slab_counts[e_off:e_end], self.device)
                            gu = self._grouped_mm(c_in, w_gu[e_off:e_end], tab, bm)
                            hid = swiglu_fn(gu).to(xh.dtype)
                            c_out = self._grouped_mm(hid, w_dn[e_off:e_end], tab, bm)
                            out[:, h].index_add_(0, c_toks, c_out.float() * c_wts[:, None])
                            del c_in, gu, hid, c_out
                            tok_off += c_tot
                        e_off = e_end
            else:
                slab_in = xh.index_select(0, slab_toks)
                slab_out = torch.empty(slab_tok_total, D, dtype=xh.dtype, device=self.device)
                off = 0
                for le, n in enumerate(slab_counts):
                    if n:
                        rows = slab_in[off : off + n]
                        gu = rows @ w_gu[le].t()
                        hid = swiglu_fn(gu).to(xh.dtype)
                        slab_out[off : off + n] = hid @ w_dn[le].t()
                        off += n
                out[:, h].index_add_(0, slab_toks, slab_out.float() * slab_wts[:, None])
                del slab_in, slab_out
            if not use_int8_layer:
                del w_gu, w_dn

        return out if out_buf is None else out_buf.copy_(out)
