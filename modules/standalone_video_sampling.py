"""Bounded access to Studio's adaptive sampler from the standalone Agent."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def sample(raw):
    """Return ordered PIL frames and honest sampler metadata, or fail closed."""
    from PIL import Image

    if not raw:
        raise ValueError("Empty video")
    decoder = Path(__file__).with_name("standalone_video_frames.py")
    with tempfile.TemporaryDirectory(prefix="simpai-video-") as directory:
        path = Path(directory) / "input.mp4"
        path.write_bytes(raw)
        try:
            subprocess.run([sys.executable, "-I", "-B", str(decoder), str(path), "adaptive"],
                           timeout=25, check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("Video frame extraction failed") from error
        try:
            metadata = json.loads((Path(directory) / "sampling.json").read_text(encoding="utf-8"))
            timestamps = metadata["timestamps"]
            count = metadata["sampled_frames"]
            if (type(count) is not int or not 1 <= count <= 96 or not isinstance(timestamps, list)
                    or len(timestamps) != count or any(type(t) not in (int, float) or not math.isfinite(t)
                                                       for t in timestamps)
                    or timestamps != sorted(timestamps)):
                raise ValueError("Invalid sampling metadata")
            frames = []
            for index in range(count):
                with Image.open(Path(directory) / f"sample-{index}.webp", formats=["WEBP"]) as image:
                    frames.append(image.convert("RGB"))
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("Invalid video sampling result") from error
        return frames, metadata
