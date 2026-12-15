"""A single, bounded sampling frame. No result registration or file/URL reads."""
import base64
import io
import time

from PIL import Image


MAX_SIDE = 640
MAX_BYTES = 384 * 1024


def _encode(image, serial):
    if image.width * image.height > 4096 ** 2:
        return None
    frame = image.convert("RGB")
    frame.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    frame.save(buf, "WEBP", quality=76, method=2)
    if buf.tell() > MAX_BYTES:
        return None
    return {"serial": serial, "webp": base64.b64encode(buf.getvalue()).decode("ascii")}


def latest(result, after):
    """Canvas can return many frames per sampling step; send just the newest one."""
    if after is None or result.get("state") not in ("running", "processing"):
        return None
    stream = result.get("preview_stream") or {}
    frames = stream.get("frames_delta") if isinstance(stream, dict) else None
    frame = frames[-1] if isinstance(frames, list) and frames else result.get("preview")
    if not isinstance(frame, dict):
        return None
    serial = frame.get("serial") or (stream.get("latest_serial") if isinstance(stream, dict) else None)
    if type(serial) is not int or not after < serial <= 2**53 - 1:
        return None
    url = frame.get("data_url") or frame.get("thumb")
    if not isinstance(url, str) or len(url) > 4 * 1024 * 1024:
        return None
    header, _, encoded = url.partition(",")
    if header not in ("data:image/jpeg;base64", "data:image/webp;base64", "data:image/png;base64"):
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)), formats=("JPEG", "WEBP", "PNG")) as image:
            return _encode(image, serial)
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        return None


def unpack(frame, after):
    """Only accept compressed WebP frames, never arbitrary data URLs from the service."""
    if not isinstance(frame, dict):
        return None
    serial, data = frame.get("serial"), frame.get("webp")
    if (type(serial) is not int or not after < serial <= 2**53 - 1
            or not isinstance(data, str) or len(data) > MAX_BYTES * 4 // 3):
        return None
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(io.BytesIO(raw), formats=("WEBP",)) as image:
            if image.is_animated or max(image.size) > MAX_SIDE:
                return None
        return serial, raw
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        return None


class ComfyPreviews:
    """Only opted-in standalone prompts hold a frame, and only until execution ends."""
    def __init__(self):
        self.active = {}

    def start(self, prompt_id):
        self.active[prompt_id] = (0, None)

    def finish(self, prompt_id):
        self.active.pop(prompt_id, None)

    def update(self, prompt_id, preview):
        slot = self.active.get(prompt_id)
        if not slot or not isinstance(preview, tuple) or len(preview) < 2 or not isinstance(preview[1], Image.Image):
            return
        now = time.monotonic()
        if now - slot[0] < 0.4:
            return
        try:
            frame = _encode(preview[1], slot[1]["serial"] + 1 if slot[1] else 1)
        except (ValueError, OSError, Image.DecompressionBombError):
            return
        if frame and self.active.get(prompt_id) is slot:
            self.active[prompt_id] = (now, frame)

    def latest(self, prompt_id, after):
        slot = self.active.get(prompt_id)
        if slot and slot[1] and slot[1]["serial"] > after:
            return slot[1]
