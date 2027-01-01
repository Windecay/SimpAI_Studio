"""How long a run will take, from the earlier runs on this PC."""

from __future__ import annotations

import json
import threading
from pathlib import Path

_LOCK = threading.Lock()
_KEEP = 60


def _file() -> Path:
    try:
        import folder_paths  # type: ignore

        return Path(folder_paths.get_user_directory()) / "magi2_times.json"
    except Exception:
        return Path.home() / ".cache" / "magi2_times.json"


def _load() -> list[dict]:
    try:
        rows = json.loads(_file().read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def tokens(width: int, height: int, seconds: float, fps: float) -> int:
    frames = 1 if seconds <= 0 else max(1, -(-(round(seconds * fps) - 1) // 4) + 1)
    return frames * (int(width) // 16) * (int(height) // 16)


def record(model: str, speed_mode: str, size: int, batch: int, steps: int, seconds: float, attention: str = "") -> None:
    """Keeps the time of one finished run. Never raises: a full disk must not lose a clip."""
    if seconds <= 0 or steps <= 0:
        return
    row = {"model": model, "speed_mode": speed_mode, "tokens": int(size), "batch": int(batch), "s_per_step": round(seconds / steps, 2),
           "steps": int(steps), "attention": attention}
    try:
        with _LOCK:
            rows = [*_load(), row][-_KEEP:]
            path = _file()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows), encoding="utf-8")
            tmp.replace(path)
    except OSError:
        pass


def estimate(model: str, speed_mode: str, size: int, batch: int, steps: int) -> float | None:
    """Seconds for the steps of a run, or None before the first comparable run."""
    rows = [r for r in _load() if r.get("model") == model and r.get("speed_mode") == speed_mode and r.get("tokens") and r.get("s_per_step")]
    if not rows or size <= 0:
        return None
    work = size * max(1, batch)
    # The nearest earlier run counts, and of equal ones the newest.
    near = min(reversed(rows), key=lambda r: abs(1 - r["tokens"] * r.get("batch", 1) / work))
    return near["s_per_step"] * (work / (near["tokens"] * near.get("batch", 1))) * steps


_DONE = False


def register_routes() -> None:
    """``GET /magi2/estimate`` for the panel in the sampler."""
    global _DONE
    if _DONE:
        return
    try:
        from aiohttp import web  # type: ignore
        from server import PromptServer  # type: ignore

        server = PromptServer.instance
        if server is None:
            return

        @server.routes.get("/magi2/estimate")
        async def _handler(request):
            q = request.rel_url.query
            try:
                size = tokens(int(q["width"]), int(q["height"]), float(q["seconds"]), float(q["fps"]))
                left = estimate(q.get("model", ""), q.get("speed_mode", "Exact"), size, int(q.get("batch", 1)), int(q["steps"]))
            except (KeyError, ValueError):
                left = None
            return web.json_response({"seconds": left})

        _DONE = True
    except Exception:
        return


def remaining(finished: list[float], elapsed_in_step: float, part: float, steps: int) -> float | None:
    """Seconds until the last step ends. ``finished`` has the seconds of every finished step, ``part`` (0 to 1) is how much of
    the running one is done. The first step also fills the memory and is the slowest, so it says little about the others."""
    left = steps - len(finished)
    if left <= 0:
        return 0.0
    now = elapsed_in_step / part if part >= 0.1 else None
    usual = max(finished[1:][-2:], default=None)
    if usual is None:
        usual = now if now is not None and finished else max(finished, default=now)
    if usual is None:
        return None
    current = max(0.0, (now if now is not None and part >= 0.25 else usual) - elapsed_in_step)
    return current + (left - 1) * (max(usual, now) if finished and part >= 0.25 and now is not None else usual)
