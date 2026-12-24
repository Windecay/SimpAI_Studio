"""A SnapRef Moss adapter file and its copies in memory.

File: one safetensors with read.layers.<i>.<target>.A / .B (reading side), draw.layers.<i>.<target>.A / .B (drawing
side), lam (layers, heads), role (dim,) and the description as JSON in the header (metadata key "snapref").
Matrices may be float32 (the training export), bfloat16 (half the size; the model computes in bf16, so both give
the same numbers there) or FP8: float8_e4m3fn with one float32 scale per row in <key>_scale [rows, 1] (a quarter of
the size; the values are rounded, so the pictures differ slightly). An FP8 matrix is turned back into bf16 when the
file is read, so nothing downstream knows about it and nothing gets faster or slower.

One Adapter object per file is shared by every node that names it, and it keeps ONE copy of its matrices on the
compute device. A node run therefore allocates nothing on the GPU for the adapter: changing the picture, the
strength or the prompt reuses what is there, and changing the adapter file replaces it."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import threading
from copy import copy
from collections import OrderedDict

import torch

from . import lora as L

FORMATS = ("snapref-moss-train/1", "snapref-moss/1")
SCALE_SUFFIX = "_scale"
MAX_HEADER = 100 * 1024 * 1024
KEEP_ON_CPU = 2            # adapter files kept in RAM (the most recently used)
_lock = threading.Lock()
_loaded: "OrderedDict[tuple, Adapter]" = OrderedDict()


class AdapterError(ValueError):
    """the file is not an adapter this node can read; the message says why"""


def read_meta(path: str) -> dict:
    """The adapter's description from the safetensors header alone (8-byte length + JSON); no tensor is read."""
    with open(path, "rb") as handle:
        head = handle.read(8)
        if len(head) != 8:
            raise AdapterError("not a safetensors file (no header)")
        (size,) = struct.unpack("<Q", head)
        if size > MAX_HEADER:
            raise AdapterError(f"header too large ({size} bytes)")
        raw = handle.read(size)
    if len(raw) != size:
        raise AdapterError("header cut short (the file is incomplete, perhaps still downloading)")
    header = json.loads(raw)
    meta = (header.get("__metadata__") or {}) if isinstance(header, dict) else {}
    text = meta.get("snapref")
    if not text:
        raise AdapterError("no SnapRef description in the file: this is not a SnapRef Moss adapter")
    out = json.loads(text)
    if not isinstance(out, dict):
        raise AdapterError("the adapter description is not an object")
    return out


def check_meta(meta: dict, name: str = "the file") -> None:
    fmt = meta.get("format")
    if fmt == "anima_ref_kv/1":
        raise AdapterError(f"{name} is a SnapRef adapter for Anima. SnapRef Moss needs a SnapRef Moss adapter.")
    if fmt not in FORMATS:
        raise AdapterError(f"{name} is not a SnapRef Moss adapter (format {fmt!r}; this node reads {', '.join(FORMATS)}). "
                           "A newer adapter may need a newer version of this node.")
    if meta.get("wiring") != "TA":
        raise AdapterError(f"{name} uses the wiring {meta.get('wiring')!r}; this node reads TA adapters only.")
    for key in ("layers", "rank", "alpha", "dim", "heads"):
        if key not in meta:
            raise AdapterError(f"{name}: the description has no '{key}'")


class Adapter:
    def __init__(self, path: str):
        from safetensors import safe_open
        self.path, self.name = path, os.path.basename(path)
        self.meta = read_meta(path)
        check_meta(self.meta, self.name)
        self.read, self.draw, self.lam, self.role = {}, {}, None, None
        self.stored = set()                # dtypes the matrices were stored in (for the log)
        multi_weights = {}
        character_lam = None
        with safe_open(path, framework="pt") as f:
            keys = set(f.keys())
            for k in sorted(keys):
                if k.endswith(SCALE_SUFFIX) and k[:-len(SCALE_SUFFIX)] in keys:
                    continue               # the per-row scale of an FP8 matrix: read together with its matrix
                t = f.get_tensor(k)
                if k.startswith(("read.", "draw.", "multi.read.", "multi.draw.")):
                    self.stored.add(str(t.dtype).replace("torch.", ""))
                    scale_key = k + SCALE_SUFFIX
                    if scale_key in keys:
                        scale = f.get_tensor(scale_key)
                        if t.ndim != 2 or scale.shape != (t.shape[0], 1):
                            raise AdapterError(f"{self.name}: invalid row scale for {k}")
                        t = (t.float() * scale.float()).to(torch.bfloat16)
                    elif t.dtype == torch.float8_e4m3fn:
                        raise AdapterError(f"{self.name}: missing FP8 row scale for {k}")
                if k.startswith("read."):
                    self.read[k[5:]] = t
                elif k.startswith("draw."):
                    self.draw[k[5:]] = t
                elif k == "lam":
                    self.lam = t.float()
                elif k == "role":
                    self.role = t.float()
                elif k.startswith("multi."):
                    multi_weights[k[6:]] = t
                elif k == "character.lam":
                    character_lam = t.float()
        m = self.meta
        self.layers, self.heads, self.dim = int(m["layers"]), int(m["heads"]), int(m["dim"])
        self.scale = float(m["alpha"]) / float(m["rank"])
        self._check_tensors()
        # identity of this file content in cache keys: the same after the file is dropped from RAM and read again,
        # another one when the file changes (id() would be reused after unload)
        stat = os.stat(path)
        self.token = hashlib.sha1(f"{os.path.realpath(path)}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()
        self._device = None                # (device str, dtype, read Bank, draw Bank, role on the device)
        self.character = None
        self.character_only = False
        self.multi = None
        self.multi_only = False
        if character_lam is not None:
            # The v4 exporter concatenates character and style factors, and folds
            # each scale into B. Only the character gate needs separate storage.
            rank = int(m.get("character_rank", 0))
            if not 0 < rank < int(m["rank"]) or self.scale != 1.0 or character_lam.shape != self.lam.shape:
                raise AdapterError("Invalid embedded character weights")
            char = copy(self)
            char.token = self.token + ":character"
            char.meta = dict(m, rank=rank, alpha=rank, arm="v4_base", branch=None)
            char.character_only = True
            char.lam = character_lam
            for attr in ("read", "draw"):
                setattr(char, attr, {k: v[:rank, :] if k.endswith(".A") else v[:, :rank]
                                     for k, v in getattr(self, attr).items()})
            char._check_tensors()
            self.character = char
        if multi_weights:
            multi = copy(self)
            multi.meta = m["multi"]
            check_meta(multi.meta, self.name)
            multi.token = self.token + ":multi"
            multi.character = None
            multi.multi_only = True
            multi.scale = float(multi.meta["alpha"]) / int(multi.meta["rank"])
            multi.lam = multi_weights["lam"].float()
            multi.role = multi_weights["role"].float()
            multi.read = {k[5:]:v for k,v in multi_weights.items() if k.startswith("read.")}
            multi.draw = {k[5:]:v for k,v in multi_weights.items() if k.startswith("draw.")}
            multi._check_tensors()
            self.multi = multi

    def _check_tensors(self) -> None:
        if self.lam is None or tuple(self.lam.shape) != (self.layers, self.heads):
            raise AdapterError(f"{self.name}: lam is {None if self.lam is None else tuple(self.lam.shape)}, "
                               f"expected ({self.layers}, {self.heads})")
        for side, state, targets in (("read", self.read, L.READ_TARGETS), ("draw", self.draw, L.DRAW_TARGETS)):
            missing = [f"{side}.layers.{i}.{t}.{ab}" for i in range(self.layers) for t in targets for ab in "AB"
                       if f"layers.{i}.{t}.{ab}" not in state]
            if missing:
                raise AdapterError(f"{self.name}: {len(missing)} tensors missing (first: {missing[0]}); "
                                   "the file is damaged or incomplete")
        A = self.read["layers.0.q.A"]
        if A.shape[1] != self.dim:
            raise AdapterError(f"{self.name}: matrices are {tuple(A.shape)}, the description says dim {self.dim}")
        if self.role is not None and self.role.numel() != self.dim:
            raise AdapterError(f"{self.name}: role has {self.role.numel()} entries, expected {self.dim}")

    def on(self, device, dtype):
        """(read Bank, draw Bank, role or None) on the device, in the dtype the model computes in. One copy is kept."""
        key = (str(device), dtype)
        d = self._device
        if d is None or d[0] != key:
            self._device = None        # drop the old copy before the new one is allocated
            d = (key,
                 L.Bank(self.read, self.layers, L.READ_TARGETS, self.scale, device, dtype),
                 L.Bank(self.draw, self.layers, L.DRAW_TARGETS, self.scale, device, dtype),
                 None if self.role is None else self.role.to(device))
            self._device = d
        return d[1], d[2], d[3]

    def release(self) -> None:
        """drop the copy on the compute device (the file's tensors stay in RAM)"""
        self._device = None
        if self.character is not None:
            self.character.release()
        if self.multi is not None:
            self.multi.release()

    @property
    def device_bytes(self) -> int:
        d = self._device
        return 0 if d is None else d[1].nbytes + d[2].nbytes


def load(path: str) -> Adapter:
    """The shared Adapter of a file; read again when the file changed (size or modification time)."""
    stat = os.stat(path)
    key = (os.path.realpath(path), stat.st_mtime_ns, stat.st_size)
    with _lock:
        ad = _loaded.get(key)
        if ad is not None:
            _loaded.move_to_end(key)
            return ad
        for old in [k for k in _loaded if k[0] == key[0]]:      # the same file, rewritten
            _loaded.pop(old).release()
        ad = Adapter(path)
        _loaded[key] = ad
        while len(_loaded) > KEEP_ON_CPU:
            _loaded.popitem(last=False)[1].release()
        return ad


def release_all(except_token: str | None = None) -> None:
    """drop every adapter's copy on the compute device (ComfyUI is freeing memory, or another adapter takes over)"""
    with _lock:
        for ad in _loaded.values():
            if ad.token != except_token:
                ad.release()
