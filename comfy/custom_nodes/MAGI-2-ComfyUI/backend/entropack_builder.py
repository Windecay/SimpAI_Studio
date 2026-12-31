"""Mixed-BPP EntroPack model builder (``MAGI2EntroPackBuilder``). Zero torch import.

All 5 ``magi2_entropack_v1`` tiers on ``Alissonerdx/MAGI-2-ComfyUI`` (``main``)
share **100% identical** shard filenames (``model-00001-of-00041`` through
``model-00041-of-00041``), tensor keys (``5,392``), ``chunk_experts=64``, and
non-MoE ``6.0b`` weights.

Because MoE layers ``L2..L37`` each live in their own independent shard
(``model-00004`` .. ``model-00039``), this module can assemble a custom
**Mixed-BPP** checkpoint tailored to any RAM or disk budget with **zero
re-quantization** — downloading only the 41 selected shards and writing a
single ``model.safetensors.index.json`` compatible with ``Load Model`` and
``MAGI2Sampler``.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

DEFAULT_HF_REPO = "Alissonerdx/MAGI-2-ComfyUI"
DEFAULT_REVISION = "main"

# Dense / adapter shards (identical non-MoE 6.0b weights across all 5 tiers)
FIXED_SHARDS = (
    "model-00001-of-00041.safetensors",  # pre_adapter + post_adapter
    "model-00002-of-00041.safetensors",  # L0 (dense)
    "model-00003-of-00041.safetensors",  # L1 (dense)
    "model-00040-of-00041.safetensors",  # L38 (dense)
    "model-00041-of-00041.safetensors",  # L39 (dense)
)
MOE_LAYERS: tuple[int, ...] = tuple(range(2, 38))  # L2..L37 (36 MoE layers)

# Empirical sizes from the 5 uploaded tiers on Alissonerdx/MAGI-2-ComfyUI (main):
# total_gb ~= 14.86 + 58.27 * avg_moe_bpp  (max error <= 0.30 GB)
_FIXED_OVERHEAD_BYTES = 14_860_000_000
_BYTES_PER_MOE_LAYER_PER_BPP = 58_270_000_000 / 36.0

TIER_SPECS: list[dict[str, Any]] = [
    {"tag": "1.7b", "bpp": 1.7, "folder": "entropack_1.7b_sharded", "total_gb": 113.92},
    {"tag": "2b", "bpp": 2.0, "folder": "entropack_2b_sharded", "total_gb": 131.29},
    {"tag": "2.3b", "bpp": 2.3, "folder": "entropack_2.3b_sharded", "total_gb": 149.18},
    {"tag": "3b", "bpp": 3.0, "folder": "entropack_3b_sharded", "total_gb": 189.78},
    {"tag": "3.4b", "bpp": 3.4, "folder": "entropack_3.4b_sharded", "total_gb": 212.97},
]
TIERS_BY_BPP: dict[float, dict[str, Any]] = {float(t["bpp"]): t for t in TIER_SPECS}
TIER_BPPS: list[float] = [float(t["bpp"]) for t in TIER_SPECS]
TIER_TAGS_BY_STR: dict[str, float] = {}
for _t in TIER_SPECS:
    TIER_TAGS_BY_STR[_t["tag"]] = float(_t["bpp"])
    TIER_TAGS_BY_STR[_t["tag"].rstrip("b")] = float(_t["bpp"])
    TIER_TAGS_BY_STR[f"{float(_t['bpp']):.1f}"] = float(_t["bpp"])
    TIER_TAGS_BY_STR[f"{float(_t['bpp']):.1f}b"] = float(_t["bpp"])

STRATEGIES = [
    "Edge-Protected (Best Quality/GB)",
    "Balanced Uniform",
    "Auto (Fit My RAM)",
    "Custom Layer Recipe",
]


def layer_to_shard(layer_idx: int) -> str:
    """Map transformer layer ``0..39`` to its safetensors shard filename."""
    if not (0 <= layer_idx <= 39):
        raise ValueError(f"Layer index out of range (0..39): {layer_idx}")
    return f"model-{layer_idx + 2:05d}-of-00041.safetensors"


def _layer_sensitivity_order() -> list[int]:
    """Return MoE layer indices ``2..37`` ordered from edge layers inward (heuristic prior).

    Early input-conditioning layers and late detail/output layers typically tolerate
    less quantization error than middle layers in DiT/MoE video transformers.
    """
    ordered: list[int] = []
    lo, hi = MOE_LAYERS[0], MOE_LAYERS[-1]
    while lo <= hi:
        ordered.append(lo)
        if hi != lo:
            ordered.append(hi)
        lo += 1
        hi -= 1
    return ordered


def estimate_bytes_for_layers(layer_bpp: dict[int, float]) -> int:
    """Estimate total checkpoint size (bytes, decimal) for a 36-layer MoE BPP map."""
    total = _FIXED_OVERHEAD_BYTES
    for li in MOE_LAYERS:
        total += int(round(_BYTES_PER_MOE_LAYER_PER_BPP * float(layer_bpp[li])))
    return total


def _parse_tier_token(tok: str) -> float:
    clean = tok.strip().lower()
    if clean in TIER_TAGS_BY_STR:
        return TIER_TAGS_BY_STR[clean]
    val = float(clean.rstrip("b"))
    if val in TIERS_BY_BPP:
        return val
    # Snap to closest available tier
    raise ValueError(
        f"Unknown EntroPack tier '{tok}'. Available tiers: "
        + ", ".join(t["tag"] for t in TIER_SPECS)
    )


def parse_custom_recipe(recipe: str, default_bpp: float = 2.3) -> dict[int, float]:
    """Parse strings like ``'2-6:3.4, 7-32:2.3, 33-37:3.4'`` into ``{layer: bpp}``."""
    out = {li: float(default_bpp) for li in MOE_LAYERS}
    text = (recipe or "").strip()
    if not text:
        return out
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"Invalid recipe segment '{part}' (expected e.g. '2-6:3.4').")
        lhs, rhs = part.split(":", 1)
        bpp = _parse_tier_token(rhs)
        lhs = lhs.strip().lower().removeprefix("l")
        if "-" in lhs:
            a_s, b_s = lhs.split("-", 1)
            a, b = int(a_s.strip().removeprefix("l")), int(b_s.strip().removeprefix("l"))
            if a > b:
                a, b = b, a
            for li in range(a, b + 1):
                if li not in out:
                    raise ValueError(f"MoE layer {li} out of range (valid MoE layers: 2..37).")
                out[li] = bpp
        else:
            li = int(lhs)
            if li not in out:
                raise ValueError(f"MoE layer {li} out of range (valid MoE layers: 2..37).")
            out[li] = bpp
    return out


def _detect_ram_budget_gb(reserve_gb: float = 12.0) -> tuple[float, float]:
    """Return ``(usable_budget_gb_decimal, total_ram_gib)`` without importing torch."""
    from .advisor import _detect_ram

    total_gib, avail_gib = _detect_ram()
    # Reserve OS/ComfyUI headroom in GiB, convert to decimal GB to match HF shard sizes
    usable_gib = max(0.0, avail_gib - reserve_gb)
    if usable_gib < 100.0:
        # Even if RAM is smaller than the lightest tier (113.9 GB), recommend the lightest tier
        return TIER_SPECS[0]["total_gb"], total_gib
    usable_gb = usable_gib * (1024**3) / 1e9
    return round(usable_gb, 1), total_gib


@dataclass
class MixPlan:
    strategy: str
    budget_gb: float
    layer_bpp: dict[int, float]
    per_shard_tier: dict[str, str]
    per_shard_bpp: dict[str, float]
    estimated_bytes: int
    effective_bpp: float
    tier_counts: dict[str, int]
    fixed_tier: str = "2.3b"
    notes: list[str] = field(default_factory=list)

    @property
    def estimated_gb(self) -> float:
        return self.estimated_bytes / 1e9

    @property
    def estimated_gib(self) -> float:
        return self.estimated_bytes / (1024**3)

    def format_summary(self, output_dir: str | Path | None = None, built: bool = False) -> str:
        counts_str = ", ".join(f"{tag}:{n}L" for tag, n in self.tier_counts.items() if n > 0)
        lines = [
            f"MAGI2EntroPackBuilder {'(BUILT)' if built else '(PREVIEW)'}",
            f"Strategy: {self.strategy}",
            f"Budget: {self.budget_gb:.1f} GB | Estimated size: {self.estimated_gb:.2f} GB ({self.estimated_gib:.2f} GiB)",
            f"Average MoE precision: {self.effective_bpp:.3f} bpp | Non-MoE: 6.0b | Layers: {counts_str}",
        ]
        # Compact contiguous range summary
        ranges: list[str] = []
        start = prev = MOE_LAYERS[0]
        cur_bpp = self.layer_bpp[start]
        for li in MOE_LAYERS[1:]:
            if self.layer_bpp[li] == cur_bpp:
                prev = li
            else:
                tag = TIERS_BY_BPP[cur_bpp]["tag"]
                ranges.append(f"L{start}-{prev}:{tag}" if start != prev else f"L{start}:{tag}")
                start = prev = li
                cur_bpp = self.layer_bpp[li]
        tag = TIERS_BY_BPP[cur_bpp]["tag"]
        ranges.append(f"L{start}-{prev}:{tag}" if start != prev else f"L{start}:{tag}")
        lines.append("Recipe: " + ", ".join(ranges))
        if output_dir is not None:
            lines.append(f"Folder: {output_dir}")
        for note in self.notes:
            lines.append(f"Note: {note}")
        return "\n".join(lines)

    def suggested_folder_name(self) -> str:
        unique_bpps = sorted(set(self.layer_bpp.values()))
        if len(unique_bpps) == 1:
            return f"entropack_{TIERS_BY_BPP[unique_bpps[0]]['tag']}_sharded"
        return f"entropack_mix_{self.effective_bpp:.2f}b_sharded"


def plan_entropack_mix(
    strategy: str = "Edge-Protected (Best Quality/GB)",
    budget_gb: float = 160.0,
    custom_recipe: str = "2-6:3.4, 7-32:2.3, 33-37:3.4",
    ram_reserve_gb: float = 12.0,
) -> MixPlan:
    """Compute a per-layer shard recipe (36 MoE layers + 5 fixed dense/adapter shards)."""
    notes: list[str] = []
    if strategy == "Auto (Fit My RAM)":
        budget_gb, total_gib = _detect_ram_budget_gb(reserve_gb=ram_reserve_gb)
        notes.append(f"Detected {total_gib:.1f} GiB RAM; targeting {budget_gb:.1f} GB after {ram_reserve_gb:.0f} GiB headroom.")
        if budget_gb <= TIER_SPECS[0]["total_gb"] + 0.5:
            notes.append("RAM is smaller than 1.7b (113.9 GB) — lightest tier selected; SSD streaming will be used.")
        eff_strategy = "Edge-Protected (Best Quality/GB)"
    else:
        eff_strategy = strategy

    budget_bytes = int(max(TIER_SPECS[0]["total_gb"], float(budget_gb)) * 1e9)
    min_bpp = TIER_BPPS[0]
    max_bpp = TIER_BPPS[-1]

    if eff_strategy == "Custom Layer Recipe":
        layer_bpp = parse_custom_recipe(custom_recipe, default_bpp=2.3)
        notes.append("Custom layer recipe applied (budget ignored).")
    elif eff_strategy == "Balanced Uniform":
        chosen = min_bpp
        for bpp in TIER_BPPS:
            cand = {li: bpp for li in MOE_LAYERS}
            if estimate_bytes_for_layers(cand) <= budget_bytes:
                chosen = bpp
        layer_bpp = {li: chosen for li in MOE_LAYERS}
        if chosen == min_bpp and estimate_bytes_for_layers(layer_bpp) > budget_bytes:
            notes.append(f"Budget below {min_bpp}b ({TIER_SPECS[0]['total_gb']:.1f} GB); using smallest tier.")
    else:
        # Edge-Protected: start at highest uniform tier that fits, then greedily upgrade
        # edge layers (L2, L37, L3, L36, ...) one step at a time while staying inside budget.
        base_bpp = min_bpp
        for bpp in TIER_BPPS:
            if estimate_bytes_for_layers({li: bpp for li in MOE_LAYERS}) <= budget_bytes:
                base_bpp = bpp
        layer_bpp = {li: base_bpp for li in MOE_LAYERS}
        order = _layer_sensitivity_order()
        base_idx = TIER_BPPS.index(base_bpp)
        if base_idx < len(TIER_BPPS) - 1:
            for step_idx in range(base_idx + 1, len(TIER_BPPS)):
                next_bpp = TIER_BPPS[step_idx]
                upgraded_any = False
                for li in order:
                    old = layer_bpp[li]
                    layer_bpp[li] = next_bpp
                    if estimate_bytes_for_layers(layer_bpp) <= budget_bytes:
                        upgraded_any = True
                    else:
                        layer_bpp[li] = old
                if not upgraded_any:
                    break
        if len(set(layer_bpp.values())) > 1:
            notes.append("Edge-first priority is a heuristic prior (early/late layers upgraded before middle layers).")
        if base_bpp == max_bpp:
            notes.append("Budget fits full 3.4b (~W4A8 quality)!")

    per_shard_tier: dict[str, str] = {}
    per_shard_bpp: dict[str, float] = {}
    tier_counts = {t["tag"]: 0 for t in TIER_SPECS}

    # Pick the dominant tier for the 5 fixed dense/adapter shards (identical weights across tiers;
    # picking the most-used tier maximizes local cache reuse if a user already downloaded one tier).
    for li in MOE_LAYERS:
        tag = TIERS_BY_BPP[layer_bpp[li]]["tag"]
        tier_counts[tag] += 1
    fixed_tier = max(tier_counts.items(), key=lambda kv: (kv[1], TIER_TAGS_BY_STR[kv[0]]))[0]
    fixed_bpp = TIER_TAGS_BY_STR[fixed_tier]
    for sname in FIXED_SHARDS:
        per_shard_tier[sname] = fixed_tier
        per_shard_bpp[sname] = fixed_bpp
    for li in MOE_LAYERS:
        sname = layer_to_shard(li)
        bpp = layer_bpp[li]
        per_shard_tier[sname] = TIERS_BY_BPP[bpp]["tag"]
        per_shard_bpp[sname] = bpp

    est_bytes = estimate_bytes_for_layers(layer_bpp)
    eff_bpp = sum(layer_bpp[li] for li in MOE_LAYERS) / len(MOE_LAYERS)

    return MixPlan(
        strategy=strategy,
        budget_gb=float(budget_gb),
        layer_bpp=layer_bpp,
        per_shard_tier=per_shard_tier,
        per_shard_bpp=per_shard_bpp,
        estimated_bytes=est_bytes,
        effective_bpp=eff_bpp,
        tier_counts=tier_counts,
        fixed_tier=fixed_tier,
        notes=notes,
    )


def _place_shard(src: Path, dst: Path) -> None:
    """Link (or copy if cross-device) ``src`` to ``dst`` without duplicating disk bytes."""
    if dst.exists() or dst.is_symlink():
        if dst.resolve() == src.resolve():
            return
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        try:
            dst.symlink_to(src)
        except OSError:
            shutil.copy2(src, dst)


def build_entropack_mix(
    plan: MixPlan,
    output_dir: str | Path,
    repo_id: str = DEFAULT_HF_REPO,
    revision: str = DEFAULT_REVISION,
    local_source_root: str | Path | None = None,
    download_fn: Callable[[str, str, str], str] | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> Path:
    """Assemble ``output_dir`` from local caches or HF Hub using ``plan``.

    Downloads **only** the 41 selected shards and writes one unified
    ``model.safetensors.index.json`` compatible with ``Load Model`` & ``MAGI2Sampler``.
    """
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    search_roots: list[Path] = []
    if local_source_root is not None:
        search_roots.append(Path(local_source_root).expanduser().resolve())
    if out.parent not in search_roots:
        search_roots.append(out.parent)

    def _default_download(repo: str, filename: str, rev: str) -> str:
        from huggingface_hub import hf_hub_download

        return hf_hub_download(repo_id=repo, filename=filename, revision=rev)

    dl = download_fn or _default_download

    # Load base index template from the dominant tier (identical weight_map across all 5 tiers)
    base_folder = f"entropack_{plan.fixed_tier}_sharded"
    idx_src: Path | None = None
    for root in search_roots:
        cand = root / base_folder / "model.safetensors.index.json"
        if cand.is_file():
            idx_src = cand
            break
    if idx_src is None:
        idx_src = Path(dl(repo_id, f"{base_folder}/model.safetensors.index.json", revision))
    base_index = json.loads(idx_src.read_text(encoding="utf-8"))

    shards = sorted(plan.per_shard_tier.keys())
    total_actual_bytes = 0
    for i, sname in enumerate(shards, 1):
        tier_tag = plan.per_shard_tier[sname]
        tier_folder = f"entropack_{tier_tag}_sharded"
        dst = out / sname
        src: Path | None = None
        for root in search_roots:
            cand = root / tier_folder / sname
            if cand.is_file():
                src = cand
                break
        if src is None and not dst.is_file():
            src = Path(dl(repo_id, f"{tier_folder}/{sname}", revision))
        if src is not None:
            _place_shard(src.resolve(), dst)
        sz = dst.stat().st_size
        total_actual_bytes += sz
        if progress_cb is not None:
            progress_cb(i, len(shards), f"{sname} ({tier_tag})")
        else:
            print(f"[EntroPack-Builder] {i:2d}/{len(shards)} {sname} <- {tier_tag} ({sz/1e9:.2f} GB)", flush=True)

    meta = dict(base_index.get("metadata", {}))
    meta.update(
        {
            "format": "magi2_entropack_v1",
            "target_bpp": round(plan.effective_bpp, 4),
            "non_moe_bpp": 6.0,
            "chunk_experts": int(meta.get("chunk_experts", 64)),
            "total_comp_bytes": total_actual_bytes,
            "mixed_bpp": len(set(plan.layer_bpp.values())) > 1,
            "per_shard_bpp": {k: float(v) for k, v in sorted(plan.per_shard_bpp.items())},
            "per_shard_tier": dict(sorted(plan.per_shard_tier.items())),
            "builder_strategy": plan.strategy,
            "builder_budget_gb": round(plan.budget_gb, 2),
        }
    )
    out_index = {
        "metadata": meta,
        "weight_map": base_index["weight_map"],
    }
    idx_out = out / "model.safetensors.index.json"
    idx_tmp = out / "model.safetensors.index.json.tmp"
    idx_tmp.write_text(json.dumps(out_index, indent=2), encoding="utf-8")
    idx_tmp.replace(idx_out)
    print(f"[EntroPack-Builder] Ready: {out} ({total_actual_bytes/1e9:.2f} GB, avg {plan.effective_bpp:.3f} bpp)", flush=True)
    return out
