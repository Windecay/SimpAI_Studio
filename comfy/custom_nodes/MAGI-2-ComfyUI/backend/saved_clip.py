"""If decoding fails, the finished clip goes into a file, so that the long part of the work is not lost."""

from __future__ import annotations

import time
from pathlib import Path

import torch

FOLDER = "magi2_saved"
SUFFIX = ".magi2.pt"


def folder() -> Path:
    try:
        import folder_paths

        return Path(folder_paths.get_output_directory()) / FOLDER
    except ImportError:
        return Path("output") / FOLDER


def names() -> list[str]:
    """The saved clips, the newest first."""
    return sorted((p.name for p in folder().glob(f"*{SUFFIX}")), reverse=True)


def _plain(value):
    if torch.is_tensor(value):
        return value.detach().cpu().clone()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return {"path": str(value)} if isinstance(value, Path) else value


def save(samples: dict) -> Path:
    path = folder() / f"clip_{time.strftime('%Y-%m-%d_%H-%M-%S')}{SUFFIX}"
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(_plain(samples), path)
    return path


def load(name: str) -> dict:
    if name not in names():
        raise FileNotFoundError(f"{name} is not in {folder()}.")
    data = torch.load(folder() / name, map_location="cpu", weights_only=True)  # only tensors and plain values, no code
    return {k: Path(v["path"]) if isinstance(v, dict) and set(v) == {"path"} else v for k, v in data.items()}


class rescue:
    """``with rescue(samples):`` around decoding. An error saves the clip and the message says how to go on."""

    def __init__(self, samples: dict) -> None:
        self.samples = samples

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind, error, _trace) -> bool:
        if not isinstance(error, Exception) or type(error).__name__ == "InterruptProcessingException":
            return False
        try:
            path = save(self.samples)
        except Exception as problem:  # the first error matters more
            print(f"[MAGI2-W4A8] The clip could not be saved: {problem}", flush=True)
            return False
        raise RuntimeError(
            f"Decoding failed: {str(error).splitlines()[0] if str(error) else kind.__name__}\nThe video is not lost. It is in {path}. "
            "To decode it, connect 'MAGI-2 · Load Saved Clip' to 'MAGI-2 · Decode'."
        ) from error
