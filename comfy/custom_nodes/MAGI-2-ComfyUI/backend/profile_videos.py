"""An experts profile learned from videos or pictures: finds the files of a folder with their descriptions and turns them into latents."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import torch

VIDEOS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
FPS = 12.5


def _by_number(path: Path) -> list:
    """Sorts 2.png before 10.png."""
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", path.name.lower()) if part]


def find_videos(folder: str, descriptions: str = "", default: list[str] | None = None) -> list[tuple[Path, str]]:
    """Every video and picture of a folder, by name, with what it shows: a .txt with the same name, or the next one of
    ``descriptions`` (separated by a line with ---). ``default``: the texts of the files at the same places in another folder."""
    from .experts_profile import read_scenes

    root = Path(folder.strip().strip('"')).expanduser()
    if not folder.strip() or not root.is_dir():
        raise FileNotFoundError(f"The folder with videos or pictures was not found: {folder!r}")
    videos = sorted((p for p in root.iterdir() if p.suffix.lower() in VIDEOS | PICTURES and p.is_file()), key=_by_number)
    if len(videos) < 2:
        raise ValueError(f"{root} needs 2 videos or pictures or more, it has {len(videos)}. Supported: {', '.join(sorted(VIDEOS | PICTURES))}")
    given = read_scenes(descriptions)
    texts = dict(zip(videos, default or []))
    for video in videos:
        beside = video.with_suffix(".txt")
        if beside.is_file() and (text := " ".join(beside.read_text(encoding="utf-8-sig").split())):
            texts[video] = text
    left = [video for video in videos if video not in texts]
    if given and len(given) != len(left):
        raise ValueError(f"There are {len(given)} descriptions for {len(left)} files without a .txt file: {', '.join(p.name for p in left)}")
    if left and not given:
        raise ValueError("Say what every video or picture shows, in a .txt file with the same name (1.png and 1.txt) or in descriptions. Missing: "
                         + ", ".join(p.name for p in left))
    texts.update(zip(left, given))
    return [(video, texts[video]) for video in videos]


def length(paths: list[Path]) -> tuple[float, int]:
    """(seconds, frames) for all files. With a picture among them every file counts as one frame, and a video gives its middle one:
    a picture held for a second would teach the profile to stand still."""
    return (0.0, 1) if any(p.suffix.lower() in PICTURES for p in paths) else (1.0, 13)


def read_picture(path: Path, width: int, height: int) -> np.ndarray:
    """[1, height, width, 3] uint8, upright, which fills the picture and is cut at its edges."""
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as file:
            picture = ImageOps.exif_transpose(file).convert("RGBA")
    except OSError as exc:
        raise ValueError(f"Could not read {path.name}: {exc}") from exc
    white = Image.new("RGBA", picture.size, "white")
    flat = Image.alpha_composite(white, picture).convert("RGB")
    return np.array(ImageOps.fit(flat, (width, height), Image.Resampling.LANCZOS))[None]


def read_clip(path: Path, width: int, height: int, frames: int) -> np.ndarray:
    """[frames, height, width, 3] uint8 from the middle of a video, which fills the picture and is cut at its edges."""
    if path.suffix.lower() in PICTURES:
        return np.repeat(read_picture(path, width, height), frames, axis=0)
    import subprocess

    from .native.references import FFMPEG, media_seconds

    start = max(0.0, ((media_seconds(path) or 0.0) - frames / FPS) / 2)
    done = subprocess.run([
        FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(path), "-map", "0:V:0", "-an", "-sn",
        "-vf", f"fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}",
        "-frames:v", str(frames), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ], capture_output=True)  # fmt: skip
    size = width * height * 3
    if done.returncode or len(done.stdout) < size:
        raise ValueError(f"Could not read {path.name}: {done.stderr.decode(errors='replace').strip()[-300:]}")
    clip = np.frombuffer(done.stdout[: len(done.stdout) // size * size], dtype=np.uint8).reshape(-1, height, width, 3)
    return np.concatenate((clip, np.repeat(clip[-1:], frames - len(clip), axis=0)))


def encode_clips(vae_path: Path, videos: list[Path], width: int, height: int, frames: int, code_dir: Path) -> list[torch.Tensor]:
    """The latent of every clip, on the CPU."""
    from .native.sampling import _vae_input
    from .native.vae2_2 import get_vae2_2
    from .pipeline import check_interrupted, ensure_magi2_imports, free_memory, get_device

    ensure_magi2_imports(code_dir)
    device = get_device()
    free_memory(device, unload_models=True)
    vae = get_vae2_2(str(vae_path), device, weight_dtype=torch.float32)
    try:
        out = []
        for path in videos:
            check_interrupted()
            out.append(vae.encode(_vae_input(read_clip(path, width, height, frames), device))[0].detach().cpu())
            print(f"[MAGI2-Profile] Read: {path.name}", flush=True)
        return out
    finally:
        del vae
        free_memory(device, unload_models=False)
