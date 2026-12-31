"""Zero-overhead optional realtime telemetry & what-if simulator for EntroPack.

When ``show_simulations=False`` (default), no timers, events, or reports run.
When enabled:
- Tracks lightweight CPU-side layer/step splits (zero CUDA syncs!).
- Emits throttled realtime JSON events over ComfyUI's ``PromptServer`` channel
  ``magi2.entropack.telemetry`` so ``web/magi2_entropack_hud.js`` can render a
  live dual-chart HUD (layer sparkline + interactive what-if speedup curves).
- Also exports an ASCII console report and dependency-free SVG line chart.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
import time
from typing import Any


def _emit_comfy_event(event: str, payload: dict[str, Any]) -> None:
    try:
        from server import PromptServer  # type: ignore

        inst = getattr(PromptServer, "instance", None)
        if inst is not None:
            inst.send_sync(event, payload)
    except Exception:
        pass


@dataclass
class LayerSample:
    step_idx: int
    layer_idx: int
    total_ms: float
    ssd_ms: float = 0.0
    ssd_bytes: int = 0
    vram_hits: int = 0
    ram_hits: int = 0
    ssd_reads: int = 0


@dataclass
class StepSnapshot:
    step_idx: int
    total_ms: float
    ssd_ms: float = 0.0
    h2d_ms: float = 0.0
    decode_ms: float = 0.0
    gemm_ms: float = 0.0
    other_ms: float = 0.0
    vram_hits: int = 0
    ram_hits: int = 0
    ssd_reads: int = 0
    ssd_bytes: int = 0
    h2d_bytes: int = 0


@dataclass
class SimulationPoint:
    name: str
    step_s: float
    total_steps_min: float
    speedup_vs_current: float
    note: str = ""


@dataclass
class EntroPackTelemetry:
    """Collects per-layer/per-step timing splits & pushes live UI events."""

    enabled: bool = False
    target_bpp: float = 2.3
    total_steps: int = 8
    total_layers: int = 40
    moe_total_bytes: int = 0
    ram_available_bytes: int = 0
    vram_free_bytes: int = 0
    supports_int8_tc: bool = False
    supports_fp8_tc: bool = False
    ping_pong_enabled: bool = True
    device_name: str = "GPU"
    backend_label: str = "ENTROPACK"
    has_breakdown: bool = True
    min_emit_interval_s: float = 0.1
    sim_cb: Any = None
    steps: list[StepSnapshot] = field(default_factory=list)
    layers: list[LayerSample] = field(default_factory=list)
    _cur: StepSnapshot | None = None
    _last_emit_t: float = 0.0

    def begin_step(self, step_idx: int) -> None:
        if not self.enabled:
            return
        self._cur = StepSnapshot(step_idx=step_idx, total_ms=0.0)

    def add(
        self,
        *,
        ssd_ms: float = 0.0,
        h2d_ms: float = 0.0,
        decode_ms: float = 0.0,
        gemm_ms: float = 0.0,
        ssd_bytes: int = 0,
        h2d_bytes: int = 0,
        vram_hits: int = 0,
        ram_hits: int = 0,
        ssd_reads: int = 0,
    ) -> None:
        if not self.enabled or self._cur is None:
            return
        c = self._cur
        c.ssd_ms += ssd_ms
        c.h2d_ms += h2d_ms
        c.decode_ms += decode_ms
        c.gemm_ms += gemm_ms
        c.ssd_bytes += ssd_bytes
        c.h2d_bytes += h2d_bytes
        c.vram_hits += vram_hits
        c.ram_hits += ram_hits
        c.ssd_reads += ssd_reads

    def record_layer(
        self,
        *,
        step_idx: int,
        layer_idx: int,
        total_ms: float,
        ssd_ms: float = 0.0,
        ssd_bytes: int = 0,
        vram_hits: int = 0,
        ram_hits: int = 0,
        ssd_reads: int = 0,
    ) -> None:
        if not self.enabled:
            return
        sample = LayerSample(
            step_idx=step_idx,
            layer_idx=layer_idx,
            total_ms=round(total_ms, 2),
            ssd_ms=round(ssd_ms, 2),
            ssd_bytes=int(ssd_bytes),
            vram_hits=int(vram_hits),
            ram_hits=int(ram_hits),
            ssd_reads=int(ssd_reads),
        )
        self.layers.append(sample)
        if len(self.layers) > 80:
            self.layers = self.layers[-80:]
        now = time.monotonic()
        if (now - self._last_emit_t) >= self.min_emit_interval_s or layer_idx == self.total_layers - 1:
            self._last_emit_t = now
            self.emit_live(phase="layer", layer_idx=layer_idx, step_idx=step_idx)

    def end_step(self, total_ms: float) -> StepSnapshot | None:
        if not self.enabled or self._cur is None:
            return None
        c = self._cur
        c.total_ms = max(0.01, float(total_ms))
        known = c.ssd_ms + c.h2d_ms + c.decode_ms + c.gemm_ms
        c.other_ms = max(0.0, c.total_ms - known)
        self.steps.append(c)
        self._cur = None
        self.emit_live(phase="step", layer_idx=self.total_layers - 1, step_idx=c.step_idx)
        return c

    def latest(self) -> StepSnapshot | None:
        if self.steps:
            return self.steps[-1]
        # Build live mid-step projection from observed layers so HUD updates from Layer 1!
        if self._cur is not None and self.layers:
            recent = [x for x in self.layers if x.step_idx == self._cur.step_idx]
            if recent:
                n = len(recent)
                scale = max(1.0, self.total_layers / n)
                tot_ms = sum(x.total_ms for x in recent) * scale
                ssd_ms = sum(x.ssd_ms for x in recent) * scale
                ssd_b = int(sum(x.ssd_bytes for x in recent) * scale)
                return StepSnapshot(
                    step_idx=self._cur.step_idx,
                    total_ms=max(0.1, tot_ms),
                    ssd_ms=ssd_ms,
                    h2d_ms=self._cur.h2d_ms * scale,
                    decode_ms=self._cur.decode_ms * scale,
                    gemm_ms=self._cur.gemm_ms * scale,
                    other_ms=max(0.0, tot_ms - ssd_ms),
                    vram_hits=recent[-1].vram_hits,
                    ram_hits=recent[-1].ram_hits,
                    ssd_reads=recent[-1].ssd_reads,
                    ssd_bytes=ssd_b,
                )
        return None

    def simulate(self) -> list[SimulationPoint]:
        snap = self.latest()
        if snap is None:
            return []
        return simulate_speedups(
            snap,
            target_bpp=self.target_bpp,
            total_steps=self.total_steps,
            moe_total_bytes=self.moe_total_bytes,
            ram_available_bytes=self.ram_available_bytes,
            vram_free_bytes=self.vram_free_bytes,
            supports_int8_tc=self.supports_int8_tc,
            ping_pong_enabled=self.ping_pong_enabled,
            has_breakdown=self.has_breakdown,
            backend_label=self.backend_label,
        )

    def build_live_payload(self, *, phase: str, layer_idx: int, step_idx: int) -> dict[str, Any]:
        snap = self.latest()
        sims = self.simulate()
        ssd_mb_s = 0.0
        if snap is not None and snap.ssd_ms > 1.0 and snap.ssd_bytes > 0:
            ssd_mb_s = (snap.ssd_bytes / 1e6) / (snap.ssd_ms / 1000.0)
        best = max(sims[1:], key=lambda p: p.speedup_vs_current, default=None) if len(sims) > 1 else None
        tip = ""
        if snap is not None and snap.total_ms > 0:
            if not self.has_breakdown:
                cur_s = snap.total_ms / 1000.0
                tip = f"Live step pace: {cur_s:.1f}s/step ({cur_s * self.total_steps / 60:.1f} min for {self.total_steps} steps)."
                if self.backend_label != "ENTROPACK":
                    tip += " Try DMD2 LoRA (6-8 steps) or Flash H8/Spark for the biggest speedup."
            else:
                ssd_pct = snap.ssd_ms / snap.total_ms * 100.0
                if ssd_pct >= 45.0:
                    tip = (
                        f"Bottleneck: Disk ({ssd_pct:.0f}% of step) — more RAM or a smaller model makes it up to {best.speedup_vs_current:.1f}x faster."
                        if best
                        else f"Bottleneck: Disk ({ssd_pct:.0f}% of step)"
                    )
                elif self.supports_int8_tc:
                    tip = "Bottleneck: GPU compute — INT8+ConvRot v2 (Tensor Cores) is the biggest next speedup."
                else:
                    tip = "Balanced run — keep VRAM cache enabled so experts stay on the GPU."
        return {
            "phase": phase,
            "backend_label": self.backend_label,
            "has_breakdown": self.has_breakdown,
            "step_idx": step_idx,
            "total_steps": self.total_steps,
            "layer_idx": layer_idx,
            "total_layers": self.total_layers,
            "device_name": self.device_name,
            "target_bpp": self.target_bpp,
            "ping_pong": self.ping_pong_enabled,
            "supports_int8_tc": self.supports_int8_tc,
            "supports_fp8_tc": self.supports_fp8_tc,
            "ssd_mb_s": round(ssd_mb_s, 1),
            "moe_total_gb": round(self.moe_total_bytes / (1024**3), 1),
            "ram_avail_gb": round(self.ram_available_bytes / (1024**3), 1),
            "vram_free_gb": round(self.vram_free_bytes / (1024**3), 1),
            "tip": tip,
            "latest": asdict(snap) if snap is not None else None,
            "layers": [asdict(x) for x in self.layers[-40:]],
            "steps": [asdict(s) for s in self.steps[-16:]],
            "sims": [asdict(p) for p in sims],
        }

    def emit_live(self, *, phase: str, layer_idx: int, step_idx: int) -> None:
        if not self.enabled:
            return
        payload = self.build_live_payload(phase=phase, layer_idx=layer_idx, step_idx=step_idx)
        if self.sim_cb is not None:
            try:
                self.sim_cb(payload)
                return
            except Exception:
                pass
        _emit_comfy_event("magi2.entropack.telemetry", payload)

    def format_report(self, save_svg_path: str | Path | None = None) -> str:
        pts = self.simulate()
        if not pts:
            return "[MAGI2-EntroPack Sim] No steps recorded yet."
        txt = render_ascii_report(self.steps, pts, total_steps=self.total_steps)
        if save_svg_path is not None:
            p = Path(save_svg_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(render_svg_chart(self.steps, pts), encoding="utf-8")
            txt += f"\n[MAGI2-EntroPack Sim] SVG chart saved -> {p}"
        return txt


def simulate_speedups(
    snap: StepSnapshot,
    *,
    target_bpp: float = 2.3,
    total_steps: int = 8,
    moe_total_bytes: int = 0,
    ram_available_bytes: int = 0,
    vram_free_bytes: int = 0,
    supports_int8_tc: bool = False,
    ping_pong_enabled: bool = True,
    has_breakdown: bool = True,
    backend_label: str = "ENTROPACK",
) -> list[SimulationPoint]:
    """Project step time under realistic hardware/kernel upgrades using real timers."""
    cur_s = max(0.001, snap.total_ms / 1000.0)
    ssd_s = snap.ssd_ms / 1000.0
    h2d_s = snap.h2d_ms / 1000.0
    dec_s = snap.decode_ms / 1000.0
    gemm_s = snap.gemm_ms / 1000.0
    other_s = snap.other_ms / 1000.0

    def _pt(name: str, s: float, note: str = "") -> SimulationPoint:
        s = max(0.001, s)
        return SimulationPoint(
            name=name,
            step_s=round(s, 2),
            total_steps_min=round(s * total_steps / 60.0, 2),
            speedup_vs_current=round(cur_s / s, 2),
            note=note,
        )

    if not has_breakdown:
        pts_nb = [_pt("Current (live)", cur_s, f"Measured live pace across layers ({backend_label})")]
        if total_steps > 8:
            pts_nb.append(_pt("DMD2 8 steps", cur_s * (8.0 / total_steps), "Use DMD2 v3 LoRA at 8 steps instead of " + str(total_steps)))
        if total_steps > 6:
            pts_nb.append(_pt("DMD2 6 steps", cur_s * (6.0 / total_steps), "Use DMD2 v3 LoRA at 6 steps (fastest quality preset)"))
        pts_nb.append(_pt("Spark / Sparse", cur_s * 0.65, "Estimate: sparse attention reduces large-video cost"))
        pts_nb.append(_pt("Balanced Reuse", cur_s * 0.55, "Estimate: Expert Reuse skips redundant MoE work"))
        head, rest = pts_nb[:1], sorted(pts_nb[1:], key=lambda p: -p.step_s)
        return head + rest

    pts: list[SimulationPoint] = [_pt("Current (live)", cur_s, f"Disk={ssd_s:.1f}s · RAM→GPU={h2d_s:.1f}s · Unpack={dec_s:.1f}s")]

    if not ping_pong_enabled and (h2d_s > 0.0 and dec_s > 0.0):
        pp_io = max(h2d_s, dec_s)
        pts.append(_pt("+ Overlap copy & unpack", ssd_s + pp_io + gemm_s + other_s, "Copy weights to GPU while unpacking the previous batch"))
        base_io = pp_io
    else:
        base_io = max(h2d_s, dec_s) if ping_pong_enabled else (h2d_s + dec_s)

    if ssd_s > 0.2 and snap.ssd_bytes > 0:
        cur_mb_s = (snap.ssd_bytes / 1e6) / max(1e-6, ssd_s)
        if cur_mb_s < 3500.0:
            ssd_fast = ssd_s * (cur_mb_s / 4600.0)
            pts.append(_pt("+ Parallel SSD (~4.6GB/s)", ssd_fast + base_io + gemm_s + other_s, f"Move model to native NVMe SSD (currently {cur_mb_s:.0f} MB/s)"))

    if moe_total_bytes > 0 and vram_free_bytes > 8 * 1024**3:
        usable_v = max(0, vram_free_bytes - 6 * 1024**3)
        frac_v = min(0.95, usable_v / float(moe_total_bytes))
        pts.append(
            _pt(
                f"+ VRAM cache ({usable_v/1024**3:.0f}G)",
                ssd_s * (1.0 - frac_v) + base_io * (1.0 - frac_v * 0.85) + gemm_s + other_s,
                f"Raise vram_cache_gb to keep ~{frac_v*100:.0f}% of experts compressed on GPU",
            )
        )

    if ssd_s > 0.2:
        need_gb = moe_total_bytes / (1024**3) if moe_total_bytes > 0 else 0.0
        note = f"Keep all experts pinned in RAM to stop Disk waits (needs ~{need_gb:.0f} GB RAM)" if need_gb > 0 else "Keep all experts in RAM (0 ms Disk waits)"
        pts.append(_pt("+ 100% RAM cache", base_io + gemm_s + other_s, note))

    if supports_int8_tc and (dec_s + gemm_s + other_s) > 0.1:
        est_dg = dec_s + gemm_s if (dec_s + gemm_s) > 0.05 else other_s * 0.6
        i8_gain = est_dg - est_dg / 2.2
        pts.append(_pt("+ INT8+ConvRot v2", max(0.05, cur_s - i8_gain), "Switch to EntroPack INT8 v2 to use Tensor Cores & halve GPU buffer"))
        if ssd_s > 0.2:
            pts.append(_pt("+ RAM + INT8 v2", max(0.05, base_io + gemm_s + other_s - i8_gain), "Best non-pruned combo: full RAM cache + INT8 Tensor Cores"))

    if target_bpp > 2.4:
        ratio = 2.3 / target_bpp
        pts.append(_pt("Tier -> 2.3b", (ssd_s + base_io) * ratio + gemm_s + other_s, f"Switch to entropack_2.3b (~{(1-ratio)*100:.0f}% less Disk & transfer)"))
    elif target_bpp > 2.05:
        ratio = 2.0 / target_bpp
        pts.append(_pt("Tier -> 2.0b", (ssd_s + base_io) * ratio + gemm_s + other_s, f"Switch to entropack_2b (~{(1-ratio)*100:.0f}% less Disk & transfer)"))

    reap_s = (ssd_s + base_io + gemm_s) * 0.5 + other_s
    pts.append(_pt("+ REAP 50% prune", reap_s, "Prune ~50% rarely used experts so the model fits in much less RAM"))

    # Keep Current first, then sort descending by step time so charts form a clean waterfall curve
    head, rest = pts[:1], sorted(pts[1:], key=lambda p: -p.step_s)
    return head + rest


def render_ascii_report(
    steps: list[StepSnapshot],
    sims: list[SimulationPoint],
    *,
    total_steps: int = 8,
    bar_width: int = 28,
) -> str:
    lines = ["=== MAGI-2 EntroPack Live Speedup Simulations ==="]
    if len(steps) >= 1:
        seq = " -> ".join(f"S{s.step_idx}:{s.total_ms/1000:.1f}s" for s in steps[-8:])
        lines.append(f"Observed steps: {seq}")
    max_s = max(p.step_s for p in sims)
    for p in sims:
        n = max(1, int(round((p.step_s / max_s) * bar_width)))
        bar = "#" * n + "." * (bar_width - n)
        lines.append(
            f"  {p.name:<26s} |{bar}| {p.step_s:6.2f}s/step ({p.total_steps_min:5.2f}m/{total_steps}st) "
            f"{p.speedup_vs_current:4.2f}x  {p.note}"
        )
    return "\n".join(lines)


def render_svg_chart(steps: list[StepSnapshot], sims: list[SimulationPoint]) -> str:
    """Pure stdlib SVG line + projection chart (zero external deps)."""
    w, h = 860, 360
    pad_l, pad_r, pad_t, pad_b = 70, 30, 42, 84
    pw = w - pad_l - pad_r
    ph = h - pad_t - pad_b
    max_y = max([p.step_s for p in sims] + [s.total_ms / 1000.0 for s in steps] + [1.0]) * 1.12

    def _x(i: int, n: int) -> float:
        return pad_l + (pw * i / max(1, n - 1))

    def _y(val: float) -> float:
        return pad_t + ph * (1.0 - max(0.0, val) / max_y)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        'style="background:#0f172a;font-family:monospace">',
        '<text x="70" y="26" fill="#e2e8f0" font-size="15" font-weight="bold">'
        'MAGI-2 EntroPack — Measured vs Simulated Step Time (s/step, lower is faster)</text>',
    ]
    for g in range(5):
        gy = pad_t + ph * g / 4
        gv = max_y * (1 - g / 4)
        parts.append(f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w-pad_r}" y2="{gy:.1f}" stroke="#334155" stroke-dasharray="4,4"/>')
        parts.append(f'<text x="{pad_l-8}" y="{gy+4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{gv:.1f}s</text>')

    if sims:
        coords = " ".join(f"{_x(i, len(sims)):.1f},{_y(p.step_s):.1f}" for i, p in enumerate(sims))
        parts.append(f'<polyline fill="none" stroke="#38bdf8" stroke-width="3" points="{coords}"/>')
        for i, p in enumerate(sims):
            cx, cy = _x(i, len(sims)), _y(p.step_s)
            color = "#f97316" if i == 0 else "#22c55e"
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="{color}"/>')
            parts.append(f'<text x="{cx:.1f}" y="{cy-10:.1f}" fill="#f8fafc" font-size="11" text-anchor="middle">{p.step_s:.1f}s ({p.speedup_vs_current:.1f}x)</text>')
            short = p.name[:18]
            parts.append(
                f'<text x="{cx:.1f}" y="{h-pad_b+18}" fill="#cbd5e1" font-size="10" '
                f'text-anchor="end" transform="rotate(-24 {cx:.1f},{h-pad_b+18})">{short}</text>'
            )

    parts.append("</svg>")
    return "\n".join(parts)
