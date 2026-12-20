"""Foreground mask of a reference picture that has no transparency: isnetis (skytnt/anime-seg, Apache-2.0), the
model the adapter's training used for the same step, run with onnxruntime on the CPU.

This is the only part of the node with an optional dependency. Without onnxruntime, or without the model file, the
node still works: it reads every key of the picture (background included) and says so once.

Model file, first hit wins: SNAPREF_MOSS_ISNETIS (a path), <ComfyUI>/models/snapref_moss/isnetis.onnx,
<ComfyUI>/models/onnx/isnetis.onnx, then the Hugging Face cache (downloaded once, about 170 MB, unless
SNAPREF_MOSS_NO_DOWNLOAD=1 or HF_HUB_OFFLINE=1)."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections import OrderedDict

import numpy as np

REPO, FILENAME, SCALE = "skytnt/anime-seg", "isnetis.onnx", 1024
log = logging.getLogger("snapref_moss")
_lock = threading.Lock()
_session = None
_cache: "OrderedDict[str, np.ndarray]" = OrderedDict()
CACHE_SIZE = 16
search_dirs: list = []        # set by the node: ComfyUI model folders to look in


class Unavailable(RuntimeError):
    """no foreground mask can be computed here; str() says what is missing and how to get it"""


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "on", "yes")


def find_model(download: bool = True) -> str:
    env = os.environ.get("SNAPREF_MOSS_ISNETIS", "").strip()
    if env:
        if os.path.isfile(env):
            return env
        raise Unavailable(f"SNAPREF_MOSS_ISNETIS points to {env}, which is not a file")
    for d in search_dirs:
        p = os.path.join(d, FILENAME)
        if os.path.isfile(p):
            return p
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as e:
        raise Unavailable(f"{FILENAME} was not found in {', '.join(search_dirs) or 'the model folders'} "
                          "and huggingface_hub is not installed to fetch it") from e
    try:
        return hf_hub_download(REPO, FILENAME, local_files_only=True)
    except Exception:  # noqa: BLE001 - not in the cache
        pass
    if not download or _truthy("SNAPREF_MOSS_NO_DOWNLOAD") or _truthy("HF_HUB_OFFLINE"):
        raise Unavailable(f"{FILENAME} is not on this machine. Put it in {search_dirs[0] if search_dirs else 'models/snapref_moss'} "
                          f"(from https://huggingface.co/{REPO}) or allow the download.")
    log.info("[SnapRef Moss] downloading %s from %s (once, about 170 MB) for background removal", FILENAME, REPO)
    try:
        return hf_hub_download(REPO, FILENAME)
    except Exception as e:  # noqa: BLE001
        raise Unavailable(f"could not download {FILENAME} from {REPO}: {type(e).__name__}: {e}") from e


def status() -> dict:
    """{"onnxruntime": bool, "model": bool, "ready": bool, "reason": str} without loading or downloading anything"""
    out = {"onnxruntime": True, "model": True, "ready": True, "reason": ""}
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        out.update(onnxruntime=False, ready=False,
                   reason="onnxruntime is not installed (pip install onnxruntime): the background of a picture is not removed")
    if _session is None:
        try:
            find_model(download=False)
        except Unavailable as e:
            out["model"] = False
            if out["ready"]:   # a missing file alone is fine: it is fetched at the first use
                out["reason"] = "" if not (_truthy("SNAPREF_MOSS_NO_DOWNLOAD") or _truthy("HF_HUB_OFFLINE")) else str(e)
                out["ready"] = not out["reason"]
    return out


def _get_session():
    global _session
    if _session is None:
        try:
            import onnxruntime as ort
        except ImportError as e:
            raise Unavailable("onnxruntime is not installed. Install it into ComfyUI's Python (pip install onnxruntime), "
                              "give the picture a mask, or use a picture with a transparent background.") from e
        path = find_model()
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        try:
            _session = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
        except Exception as e:  # noqa: BLE001
            raise Unavailable(f"onnxruntime could not open {path}: {type(e).__name__}: {e}") from e
    return _session


def _resize(a: np.ndarray, w: int, h: int) -> np.ndarray:
    """bilinear resize of a float32 [H, W, C] array, as cv2.resize(a, (w, h)) (half-pixel centres, no antialiasing):
    OpenCV itself when it is installed, the same sampling in torch otherwise"""
    try:
        import cv2
        out = cv2.resize(a, (w, h))
        return out if out.ndim == 3 else out[:, :, None]
    except ImportError:
        import torch
        t = torch.from_numpy(np.ascontiguousarray(a)).permute(2, 0, 1)[None]
        t = torch.nn.functional.interpolate(t, size=(h, w), mode="bilinear", align_corners=False, antialias=False)
        return t[0].permute(1, 2, 0).contiguous().numpy()


def isnetis_mask(img) -> np.ndarray:
    """PIL RGB -> foreground in [0, 1], float32 [H, W] (dghs-imgutils 0.19 get_isnetis_mask, scale 1024)"""
    a = np.asarray(img.convert("RGB"))
    key = hashlib.sha1(a.tobytes() + str(a.shape).encode()).hexdigest()
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
        session = _get_session()
        image = (a / 255).astype(np.float32)
        h0, w0 = image.shape[:2]
        h, w = (SCALE, int(SCALE * w0 / h0)) if h0 > w0 else (int(SCALE * h0 / w0), SCALE)
        h, w = max(1, h), max(1, w)
        ph, pw = SCALE - h, SCALE - w
        inp = np.zeros([SCALE, SCALE, 3], dtype=np.float32)
        inp[ph // 2:ph // 2 + h, pw // 2:pw // 2 + w] = _resize(image, w, h)
        out = session.run(None, {session.get_inputs()[0].name: np.transpose(inp, (2, 0, 1))[None]})[0][0]
        out = np.transpose(out, (1, 2, 0))[ph // 2:ph // 2 + h, pw // 2:pw // 2 + w]
        mask = np.ascontiguousarray(_resize(np.ascontiguousarray(out, dtype=np.float32), w0, h0)[:, :, 0], dtype=np.float32)
        _cache[key] = mask
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
        return mask
