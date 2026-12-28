"""Bounded access to Studio's adaptive sampler from the standalone Agent."""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time


class VideoSamplingCancelled(RuntimeError):
    """The caller stopped a video sampling operation before it completed."""


def _terminate(process):
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass


def sample(raw, cancel_check=None, progress=None):
    """Return ordered PIL frames and honest sampler metadata, or fail closed."""
    from PIL import Image

    if not raw:
        raise ValueError("Empty video")
    decoder = Path(__file__).with_name("standalone_video_frames.py")
    with tempfile.TemporaryDirectory(prefix="simpai-video-") as directory:
        path = Path(directory) / "input.mp4"
        path.write_bytes(raw)
        command = [sys.executable, "-I", "-B", str(decoder), str(path), "adaptive"]
        if cancel_check is None and progress is None:
            try:
                subprocess.run(command, timeout=25, check=True, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError("Video frame extraction failed") from error
        else:
            if callable(cancel_check) and cancel_check():
                raise VideoSamplingCancelled()
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as error:
                raise ValueError("Video frame extraction failed") from error
            started = time.monotonic()
            next_progress = started
            try:
                while True:
                    if callable(cancel_check) and cancel_check():
                        raise VideoSamplingCancelled()
                    now = time.monotonic()
                    if callable(progress) and now >= next_progress:
                        progress()
                        next_progress = now + 0.5
                    returncode = process.poll()
                    if returncode is not None:
                        if returncode:
                            raise ValueError("Video frame extraction failed")
                        break
                    if now - started >= 25:
                        raise subprocess.TimeoutExpired(command, 25)
                    time.sleep(0.05)
            except VideoSamplingCancelled:
                raise
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError("Video frame extraction failed") from error
            finally:
                _terminate(process)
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
