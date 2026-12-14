"""Short-lived decoder for the standalone Agent. No service or model imports."""
from pathlib import Path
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


if __name__ == "__main__":
    extract(Path(sys.argv[1]))
