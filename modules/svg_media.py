"""Read SVG canvas dimensions and rasterize media library thumbnails."""

import os
import re
import subprocess
import sys
import threading

from lxml import etree


SVG_TAG = "{http://www.w3.org/2000/svg}svg"
_MAX_SVG_BYTES = 32 * 1024 * 1024
_RENDER_SLOTS = threading.BoundedSemaphore(2)


def _pixels(value):
    try:
        length = float((value or "").removesuffix("px"))
        return length if 0 < length <= 2**31 - 1 else None
    except ValueError:
        return None


def dimensions(path):
    """Read the opening element only, including SVGs sized by their viewBox."""
    try:
        with open(path, "rb") as source:
            parser = etree.XMLPullParser(events=("start",), resolve_entities=False, no_network=True)
            parser.feed(source.read(65536))
            _, root = next(parser.read_events())
        if root.tag != SVG_TAG:
            return None, None
        width, height = _pixels(root.get("width")), _pixels(root.get("height"))
        if not (width and height):
            _, _, box_w, box_h = re.split(r"[\s,]+", root.get("viewBox", "").strip())
            box_w, box_h = _pixels(box_w), _pixels(box_h)
            if not (box_w and box_h):
                return None, None
            if width:
                height = width * box_h / box_w
            elif height:
                width = height * box_w / box_h
            else:
                width, height = box_w, box_h
        if max(width, height) <= 2**31 - 1:
            return max(1, round(width)), max(1, round(height))
    except (OSError, ValueError, StopIteration, etree.XMLSyntaxError):
        pass
    return None, None


def write_thumbnail(source, target, max_size):
    """Limit concurrent native renders. A bad document cannot hang or crash Studio."""
    with _RENDER_SLOTS:
        subprocess.run(
            [sys.executable, "-I", os.path.abspath(__file__), source, target, str(max_size)],
            check=True, timeout=12, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


if __name__ == "__main__":
    from pillow_lunasvg import SvgImageFile

    source, target, size = sys.argv[1:]
    if os.path.getsize(source) > _MAX_SVG_BYTES:
        raise ValueError("SVG exceeds the thumbnail size limit")
    with SvgImageFile(source) as image:
        image.load(scale=int(size) / max(image.size))
        image.save(target, format="WEBP", quality=84, alpha_quality=100, method=3)
