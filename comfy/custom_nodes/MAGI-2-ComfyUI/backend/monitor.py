"""Lightweight WebSocket events for the embedded MAGI-2 live monitor (zero torch import)."""

from __future__ import annotations

import sys


def gpu_vram_gb() -> tuple[float, float] | tuple[None, None]:
    """Read current/peak CUDA VRAM in GiB only if ``torch`` is already imported."""
    torch = sys.modules.get("torch")
    if torch is None:
        return None, None
    try:
        if not torch.cuda.is_available():
            return None, None
        gib = float(1024**3)
        return (
            round(torch.cuda.memory_allocated() / gib, 2),
            round(torch.cuda.max_memory_allocated() / gib, 2),
        )
    except Exception:
        return None, None


def notify(node_id, **data) -> None:
    """Send one monitor event to the ComfyUI browser that started the run."""
    try:
        from server import PromptServer  # type: ignore

        server = PromptServer.instance
        if server is not None and server.client_id:
            server.send_sync("magi2-live-monitor", dict(data, node=str(node_id)), server.client_id)
    except Exception:
        return  # disconnected browser or headless test must never interrupt sampling
