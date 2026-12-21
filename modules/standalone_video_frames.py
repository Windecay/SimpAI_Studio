"""Short-lived decoder for the standalone Agent. No service or model imports."""
from pathlib import Path
import json
import sys


def extract(path):
    import cv2
    from PIL import Image

    video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        count = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
        for index, pos in enumerate(sorted({0, max(0, count // 2), max(0, count - 1)})):
            if pos and not video.set(cv2.CAP_PROP_POS_FRAMES, pos):
                continue
            ok, frame = video.read()
            if ok:
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                image.save(path.with_name(f"{index}.webp"), lossless=True)
    finally:
        video.release()


def extract_adaptive(path):
    """Run the shared Studio sampler in a disposable decoder process."""
    from PIL import Image
    from modules.video_prompt_sampling import sample_video

    frames, metadata = sample_video(path)
    if not frames or len(frames) != len(metadata.get("timestamps", [])):
        raise ValueError(metadata.get("error") or "No video frames could be decoded")
    for index, frame in enumerate(frames):
        Image.fromarray(frame).save(path.with_name(f"sample-{index}.webp"),
                                    format="WEBP", quality=83)
    path.with_name("sampling.json").write_text(json.dumps(metadata), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[2] == "adaptive":
        # Isolated Python does not put the Studio repository on sys.path.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        extract_adaptive(Path(sys.argv[1]))
    else:
        extract(Path(sys.argv[1]))
