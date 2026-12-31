"""EntroPack (E8 lattice + tile-rANS, Apache-2.0) streaming backend for MAGI-2.

Reads ``magi2_entropack_v1`` sharded safetensors produced by
``convert_multi_entropack.py`` where each MoE layer stores contiguous ``uint8``
slabs (``chunk_experts`` experts per slab, default 64) under
``block.layers.{L}.mlp.moe_mlp.W_{gate_up,down}.ep_slab_{c:03d}``.

Key performance properties (measured on RTX A6000, 64 experts x 64 tok/E):
- 1 contiguous H2D copy + 1 CUDA decode launch per slab (5.07 ms @ 2.3 bpw).
- Optional pinned-RAM slab cache for zero SSD reads after step 1.
- Automatically skips slabs with zero routed tokens.
- Zero forced dependency: ``entropack`` is imported lazily on first use.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import os
from pathlib import Path
import struct
import threading
import time
from typing import Any

import torch
from torch import Tensor


def _read_safetensors_meta_only(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        hdr_len = struct.unpack("<Q", f.read(8))[0]
        hdr = json.loads(f.read(hdr_len).decode("utf-8"))
    return hdr.get("__metadata__", {}) or {}


def is_entropack_dir(path: str | Path) -> bool:
    """Return True if ``path`` is a ``magi2_entropack_v1`` sharded dir or single ``.safetensors`` file."""
    p = Path(path)
    if p.is_file() and p.suffix == ".safetensors":
        try:
            meta = _read_safetensors_meta_only(p)
            return meta.get("entropack_format") in ("magi2_entropack_v1", "magi2_entropack_v2")
        except Exception:
            return False
    idx = p / "model.safetensors.index.json"
    if not idx.is_file():
        return False
    try:
        meta = json.loads(idx.read_text()).get("metadata", {})
        return meta.get("format") in ("magi2_entropack_v1", "magi2_entropack_v2")
    except Exception:
        return False


def _patch_entropack_device_caps() -> None:
    """Compat shim for PyTorch < 2.10 where _CudaDeviceProperties lacks max_threads_per_block."""
    try:
        from entropack.backends.cuda import device as ep_dev  # type: ignore
    except Exception:
        return
    if getattr(ep_dev.caps, "_magi2_patched", False):
        return
    _orig_caps = ep_dev.caps

    def _safe_caps(device=None):
        index = ep_dev.device_index(device)
        cached = ep_dev._caps_cache.get(index)
        if cached is not None:
            return cached
        props = torch.cuda.get_device_properties(index)
        if hasattr(props, "max_threads_per_block"):
            return _orig_caps(device)
        max_tpb = 1024
        try:
            import cupy  # type: ignore

            max_tpb = int(cupy.cuda.Device(index).attributes.get("MaxThreadsPerBlock", 1024))
        except Exception:
            pass
        queried = ep_dev.DeviceCaps(
            index=index,
            name=props.name,
            compute_capability=(props.major, props.minor),
            sm_count=props.multi_processor_count,
            warp_size=getattr(props, "warp_size", 0) or ep_dev._FALLBACK_WARP_SIZE,
            max_threads_per_block=max_tpb,
            threads_per_sm=props.max_threads_per_multi_processor,
            regs_per_sm=props.regs_per_multiprocessor,
            shared_per_block=props.shared_memory_per_block,
            shared_optin=ep_dev._shared_optin(index, props),
            shared_per_sm=props.shared_memory_per_multiprocessor,
            l2_bytes=getattr(props, "L2_cache_size", 0),
        )
        ep_dev._caps_cache[index] = queried
        return queried

    _safe_caps._magi2_patched = True  # type: ignore[attr-defined]
    ep_dev.caps = _safe_caps


def _import_entropack():
    try:
        import entropack as ep  # type: ignore

        _patch_entropack_device_caps()
        return ep
    except ImportError as exc:
        cuda_ver = getattr(torch.version, "cuda", None) or ""
        if str(cuda_ver).startswith("13"):
            cupy_hint = '"cupy-cuda13x>=14"'
        else:
            cupy_hint = '"cupy-cuda12x<14"'
        raise ImportError(
            "This model uses the EntroPack E8+tile-rANS format. "
            "Run `python install_entropack.py` inside the MAGI-2-ComfyUI folder "
            f"(auto-detects CUDA and never modifies torch), or install manually with: "
            f'pip install "numpy>=1.23" "dahuffman>=0.4" {cupy_hint} && '
            "pip install --no-deps entropack"
        ) from exc


_SAFETENSORS_DTYPES: dict[str, torch.dtype] = {
    "BOOL": torch.bool,
    "U8": torch.uint8,
    "I8": torch.int8,
    "I16": torch.int16,
    "U16": torch.uint16,
    "I32": torch.int32,
    "I64": torch.int64,
    "F16": torch.float16,
    "BF16": torch.bfloat16,
    "F32": torch.float32,
    "F64": torch.float64,
}


from dataclasses import dataclass


@dataclass
class EntroPackHardwareProfile:
    """Detected hardware capabilities used to adapt EntroPack streaming."""

    device_name: str
    compute_capability: tuple[int, int]
    vram_total_bytes: int
    vram_free_bytes: int
    ram_available_bytes: int
    cpu_threads: int
    recommended_io_threads: int
    supports_int8_tc: bool
    supports_fp8_tc: bool


def _available_ram_bytes() -> int:
    # Use the same host and Linux cgroup checks as QTIP.
    from .w4a8_ops import _really_free_bytes

    return _really_free_bytes() or 0


def detect_hardware_profile(device: torch.device | str = "cuda") -> EntroPackHardwareProfile:
    """Probe GPU, VRAM, RAM, and CPU to choose adaptive streaming parameters."""
    dev = torch.device(device)
    cpu_n = os.cpu_count() or 4
    io_thr = max(4, min(12, cpu_n // 2))
    ram_avail = _available_ram_bytes()
    if dev.type == "cuda" and torch.cuda.is_available():
        props = torch.cuda.get_device_properties(dev)
        cc = (int(props.major), int(props.minor))
        free_v, total_v = torch.cuda.mem_get_info(dev)
        return EntroPackHardwareProfile(
            device_name=props.name,
            compute_capability=cc,
            vram_total_bytes=int(total_v),
            vram_free_bytes=int(free_v),
            ram_available_bytes=ram_avail,
            cpu_threads=cpu_n,
            recommended_io_threads=io_thr,
            supports_int8_tc=(cc >= (8, 0)),
            supports_fp8_tc=(cc >= (8, 9)),
        )
    return EntroPackHardwareProfile(
        device_name="CPU",
        compute_capability=(0, 0),
        vram_total_bytes=0,
        vram_free_bytes=0,
        ram_available_bytes=ram_avail,
        cpu_threads=cpu_n,
        recommended_io_threads=io_thr,
        supports_int8_tc=False,
        supports_fp8_tc=False,
    )


def _read_safetensors_header(path: Path) -> tuple[int, dict[str, Any], dict[str, Any]]:
    """Read only the JSON header & byte offset base of a safetensors shard."""
    with path.open("rb") as f:
        hdr_len = struct.unpack("<Q", f.read(8))[0]
        hdr = json.loads(f.read(hdr_len).decode("utf-8"))
    meta_raw = hdr.pop("__metadata__", {}) or {}
    ep_meta = json.loads(meta_raw.get("entropack_meta", "{}"))
    return 8 + hdr_len, hdr, ep_meta


class EntroPackSlabReader:
    """Low-overhead streaming reader & GPU decoder for ``magi2_entropack_v1``.

    Uses direct positional ``os.pread`` against parsed safetensors byte offsets
    plus a bounded background ``ThreadPoolExecutor`` so cold SSD reads run in
    parallel (measured ``3.47 GB/s`` vs ``1.05-1.75 GB/s`` sequential on WSL2
    VHDX) and overlap with GPU H2D / rANS decode / GEMM.
    """

    def __init__(
        self,
        model_dir: str | Path,
        device: torch.device | str = "cuda",
        ram_cache_bytes: int = 0,
        vram_cache_bytes: int = 0,
        pin_memory: bool = True,
        io_threads: int = 8,
        prefetch_ahead: int = 16,
        enable_ping_pong: bool = True,
        cache_affinity_bias: float = 0.0,
        direct_io: bool = True,
    ) -> None:
        self.model_dir = Path(model_dir)
        self._direct_io = bool(direct_io)
        self._direct_files: dict[str, Any] = {}
        self._order: list[str] | None = None  # slabs in reading order, made on first use
        self._place: dict[str, int] = {}
        self._first_of: dict[int, str] = {}  # layer -> its first slab
        self._size: dict[str, int] = {}
        self._plan = None
        self._plan_for: tuple[int, int] | None = None
        self._lap = self._last = self._cursor = 0
        self.prefetch_next_step = True
        self._queued: dict[str, int] = {}
        self._staging: list[Tensor] = []  # locked buffers for slabs that only pass through
        self._staging_made = 0
        self._leaving: list[tuple[Any, Tensor]] = []
        self.device = torch.device(device)
        self.ram_cache_bytes = max(0, int(ram_cache_bytes))
        self.vram_cache_bytes = max(0, int(vram_cache_bytes))
        self.pin_memory = bool(pin_memory) and self.device.type == "cuda"
        self._alloc_exact_pinned = None
        if self.pin_memory:
            try:
                from .pread_safetensors import alloc_exact_pinned

                self._alloc_exact_pinned = alloc_exact_pinned
            except Exception:
                pass
        self.io_threads = max(1, int(io_threads))
        self.prefetch_ahead = max(0, int(prefetch_ahead))
        self.enable_ping_pong = bool(enable_ping_pong) and self.device.type == "cuda"
        # Optional Hardware-Aware MoE Routing: gently biases router near-ties toward
        # VRAM/RAM-resident slabs to cut cold SSD misses. Default 0.0 = 100% exact.
        self.cache_affinity_bias: float = max(0.0, float(cache_affinity_bias))
        self.is_single_file = self.model_dir.is_file() and self.model_dir.suffix == ".safetensors"

        if self.is_single_file:
            _, hdr, _ = _read_safetensors_header(self.model_dir)
            raw_meta = _read_safetensors_meta_only(self.model_dir)
            self.meta = {
                "format": raw_meta.get("entropack_format", "magi2_entropack_v1"),
                "target_bpp": float(raw_meta.get("target_bpp", 2.3)),
                "non_moe_bpp": float(raw_meta.get("non_moe_bpp", 6.0)),
                "chunk_experts": int(raw_meta.get("chunk_experts", 64)),
                "total_comp_bytes": self.model_dir.stat().st_size,
            }
            self.weight_map = {k: self.model_dir.name for k in hdr}
            self._base_dir = self.model_dir.parent
        else:
            idx_path = self.model_dir / "model.safetensors.index.json"
            idx_obj = json.loads(idx_path.read_text())
            self.meta = idx_obj.get("metadata", {})
            if self.meta.get("format") not in ("magi2_entropack_v1", "magi2_entropack_v2"):
                raise ValueError(f"Not a magi2_entropack index: {idx_path}")
            self.weight_map = idx_obj["weight_map"]
            self._base_dir = self.model_dir
        self.chunk_experts: int = int(self.meta.get("chunk_experts", 64))
        self.target_bpp: float = float(self.meta.get("target_bpp", 2.3))
        self.non_moe_bpp: float = float(self.meta.get("non_moe_bpp", 6.0))
        raw_psb = self.meta.get("per_shard_bpp") or {}
        self.per_shard_bpp: dict[str, float] = {str(k): float(v) for k, v in raw_psb.items()}
        self.is_mixed_bpp: bool = bool(self.meta.get("mixed_bpp", len(set(self.per_shard_bpp.values())) > 1))

        self._ep = _import_entropack()
        self._moe_cfg = self._ep.EntroPackLossyConfig(target_bpp=self.target_bpp)
        self._non_moe_cfg = self._ep.EntroPackLossyConfig(target_bpp=self.non_moe_bpp)
        self._bpp_cfgs: dict[float, Any] = {
            self.target_bpp: self._moe_cfg,
            self.non_moe_bpp: self._non_moe_cfg,
        }

        self._lock = threading.RLock()  # a finished read may give its buffer back while the queue is changed
        self._fds: dict[str, int] = {}
        self._fd_locks: dict[str, threading.Lock] = {}
        self._fd_order: list[str] = []
        self._max_open_handles: int = 16
        self._shard_hdr: dict[str, tuple[int, dict[str, Any]]] = {}
        self._shard_meta: dict[str, dict[str, Any]] = {}
        self._ram_cache: dict[str, Tensor] = {}
        self._ram_used: int = 0
        # Non-MoE raw/compressed CPU cache so non-MoE params are never re-read from SSD every step
        self._non_moe_cpu: dict[str, Tensor] = {}
        # Static first-K-layers compressed uint8 slab VRAM cache (avoids cyclic LRU thrashing when cache < model)
        self._vram_cache: dict[str, Tensor] = {}
        self._vram_used: int = 0
        self.vram_hits: int = 0
        self.ram_hits: int = 0
        self.ssd_reads: int = 0
        self._telemetry_cb = None

        # Background parallel pread pool & bounded in-flight prefetch futures
        self._io_pool: ThreadPoolExecutor | None = (
            ThreadPoolExecutor(max_workers=self.io_threads, thread_name_prefix="ep-pread")
            if self.io_threads > 1
            else None
        )
        self._inflight: OrderedDict[str, Future[Tensor]] = OrderedDict()

        # Reusable GPU high-water-mark slab buffers (2 slots for ping-pong overlap!)
        self._gpu_slab: dict[Any, Tensor] = {}
        # Parsed CompressedTensor header cache keyed by UNIQUE slab key (never (role, nbytes, ptr)!)
        self._ep_meta_cache: dict[str, tuple[dict[str, Any], int, tuple[int, ...], torch.dtype]] = {}
        self._ct_parse_fn = None
        self._ct_views_fn = None
        self._ct_parse_dtype_fn = None
        try:
            from entropack.compression import compressed_tensor as _ep_ct

            self._ct_parse_fn = _ep_ct._parse_quant_state
            self._ct_views_fn = _ep_ct._views
            self._ct_parse_dtype_fn = _ep_ct._parse_dtype
        except Exception:
            pass
        self._copy_stream: torch.cuda.Stream | None = (
            torch.cuda.Stream(device=self.device) if self.enable_ping_pong else None
        )
        self._copy_done: list[torch.cuda.Event] = (
            [torch.cuda.Event(), torch.cuda.Event()] if self.enable_ping_pong else []
        )
        self._compute_done: list[torch.cuda.Event] = (
            [torch.cuda.Event(), torch.cuda.Event()] if self.enable_ping_pong else []
        )
        self._slot_primed: list[bool] = [False, False]
        # Restore retained pinned RAM slabs & headers when keep_in_ram=True (skips 216s cold read!)
        try:
            from . import kept_ram

            restored = kept_ram.take_ep(str(self.model_dir), self.ram_cache_bytes)
            if restored is not None:
                old_ram, old_nm, old_meta = restored
                self._ram_cache.update(old_ram)
                self._ram_used = sum(t.numel() * t.element_size() for t in self._ram_cache.values())
                self._non_moe_cpu.update(old_nm)
                self._ep_meta_cache.update(old_meta)
                print(
                    f"[MAGI2-EntroPack] keep_in_ram restored {len(self._ram_cache)} slabs "
                    f"({self._ram_used / (1024**3):.1f} GiB) + {len(self._non_moe_cpu)} non-MoE tensors "
                    "(0 SSD reads!)",
                    flush=True,
                )
        except Exception as exc:
            print(
                f"[MAGI2-EntroPack] Warning: keep_in_ram restore failed ({exc}); reading from SSD",
                flush=True,
            )
        # Reuse MAGI-2-ComfyUI's verified SM120 Triton grouped GEMM when available (4-27x faster than Python loop!)
        self._grouped_mm = None
        self._build_tile_table = None
        if self.device.type == "cuda":
            try:
                from .w4a8_ops import _build_tile_table, _grouped_mm_triton

                self._grouped_mm = _grouped_mm_triton
                self._build_tile_table = _build_tile_table
            except Exception:
                pass

    def stats(self) -> dict[str, int]:
        return {
            "vram_hits": self.vram_hits,
            "ram_hits": self.ram_hits,
            "ssd_reads": self.ssd_reads,
            "vram_used_bytes": self._vram_used,
            "ram_used_bytes": self._ram_used,
        }

    def clear_vram_cache(self) -> None:
        self._vram_cache.clear()
        self._vram_used = 0

    def close(self) -> None:
        with self._lock:
            inflight = list(self._inflight.values())
            self._inflight.clear()
        for fut in inflight:
            fut.cancel()
        if self._io_pool is not None:
            self._io_pool.shutdown(wait=True, cancel_futures=True)
            self._io_pool = None
        with self._lock:
            try:
                from . import kept_ram

                if kept_ram.KEEP and (self._ram_cache or self._non_moe_cpu):
                    kept_ram.put_ep(str(self.model_dir), self._ram_cache, self._non_moe_cpu, self._ep_meta_cache)
            except Exception as exc:
                print(
                    f"[MAGI2-EntroPack] Warning: keep_in_ram save failed ({exc})",
                    flush=True,
                )
            for fd in self._fds.values():
                try:
                    os.close(fd)
                except OSError:
                    pass
            for file in self._direct_files.values():
                file.close()
            self._direct_files.clear()
            self._fds.clear()
            self._fd_locks.clear()
            self._fd_order.clear()
            self._shard_hdr.clear()
            self._ram_cache.clear()
            self._ram_used = 0
            self._non_moe_cpu.clear()
        for event, _ in self._leaving:
            event.synchronize()
        self._leaving.clear()
        self._staging.clear()
        self._queued.clear()
        self._vram_cache.clear()
        self._vram_used = 0
        self._gpu_slab.clear()
        self._ep_meta_cache.clear()
        self._slot_primed = [False, False]

    def _open_shard(self, shard_name: str) -> tuple[int, int, dict[str, Any], dict[str, Any]]:
        with self._lock:
            fd = self._fds.get(shard_name)
            if fd is None:
                while len(self._fd_order) >= self._max_open_handles:
                    old = self._fd_order.pop(0)
                    old_fd = self._fds.pop(old, None)
                    if old_fd is not None:
                        try:
                            os.close(old_fd)
                        except OSError:
                            pass
                path = self._base_dir / shard_name
                if shard_name not in self._shard_hdr:
                    data_start, hdr, ep_meta = _read_safetensors_header(path)
                    self._shard_hdr[shard_name] = (data_start, hdr)
                    self._shard_meta[shard_name] = ep_meta
                fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
                self._fds[shard_name] = fd
                self._fd_locks[shard_name] = threading.Lock()
                self._fd_order.append(shard_name)
            elif shard_name in self._fd_order:
                self._fd_order.remove(shard_name)
                self._fd_order.append(shard_name)
            data_start, hdr = self._shard_hdr[shard_name]
            ep_meta = self._shard_meta[shard_name]
        return fd, data_start, hdr, ep_meta

    def _read_at(self, shard_name: str, fd: int, length: int, offset: int) -> bytes:
        """Cross-platform positional read: lock-free ``os.pread`` on POSIX, locked ``lseek+read`` on Windows."""
        if hasattr(os, "pread"):
            return os.pread(fd, length, offset)
        flk = self._fd_locks.setdefault(shard_name, threading.Lock())
        with flk:
            os.lseek(fd, offset, os.SEEK_SET)
            return os.read(fd, length)

    def _pread_tensor_raw(self, key: str, parallel: bool = True) -> Tensor:
        """Thread-safe direct positional read (POSIX ``os.pread`` / Windows binary ``lseek+read``)."""
        shard_name = self.weight_map[key]
        fd, data_start, hdr, _ = self._open_shard(shard_name)
        info = hdr[key]
        start, end = info["data_offsets"]
        nbytes = end - start
        dtype = _SAFETENSORS_DTYPES[info["dtype"]]
        shape = info["shape"]
        if nbytes == 0:
            return torch.empty(shape, dtype=dtype)
        # Parallel chunked pread only when called from outside _io_pool (prevents pool deadlock!)
        buf = bytearray(nbytes)
        mv = memoryview(buf)
        abs_off = data_start + start
        if parallel and hasattr(os, "pread") and nbytes >= 32 * 1024 * 1024 and self._io_pool is not None:
            chunk = max(8 * 1024 * 1024, (nbytes + self.io_threads - 1) // self.io_threads)
            ranges = [(o, min(chunk, nbytes - o)) for o in range(0, nbytes, chunk)]

            def _read_part(part: tuple[int, int]) -> None:
                po, plen = part
                done = 0
                while done < plen:
                    data = self._read_at(shard_name, fd, plen - done, abs_off + po + done)
                    if not data:
                        raise EOFError(f"Short read on {shard_name}:{key}")
                    mv[po + done : po + done + len(data)] = data
                    done += len(data)

            futs = [self._io_pool.submit(_read_part, r) for r in ranges]
            for f in futs:
                f.result()
        else:
            done = 0
            while done < nbytes:
                data = self._read_at(shard_name, fd, nbytes - done, abs_off + done)
                if not data:
                    raise EOFError(f"Short read on {shard_name}:{key}")
                mv[done : done + len(data)] = data
                done += len(data)
        t = torch.frombuffer(buf, dtype=dtype).view(*shape)
        return t

    def prefetch_slabs(self, keys: list[str]) -> None:
        """Queue upcoming slabs, the next one first. When the queue is full the rest waits for the next call."""
        if self._io_pool is None or self.prefetch_ahead <= 0:
            return
        with self._lock:
            for key in keys:
                if key not in self.weight_map or key in self._ram_cache or key in self._vram_cache or key in self._inflight:
                    continue
                if len(self._inflight) >= self.prefetch_ahead:
                    break
                self._inflight[key] = self._io_pool.submit(self._load_slab, key)

    def _slab_plan(self):
        """Where the slabs live (see ``slab_plan``), made again when a budget changed."""
        from . import slab_plan

        budgets = (self.ram_cache_bytes, self.vram_cache_bytes)
        if self._plan_for != budgets:
            if self._order is None:
                order = slab_plan.reading_order(self.weight_map)
                for key in order:
                    start, end = self._open_shard(self.weight_map[key])[2][key]["data_offsets"]
                    self._size[key] = end - start
                self._place = {key: i for i, key in enumerate(order)}
                for key in order:
                    self._first_of.setdefault(int(key.split(".")[2]), key)
                self._order = order
            self._plan = slab_plan.make(self._order, self._size, *budgets) if self._order else None
            self._plan_for = budgets
            if self._plan is not None:
                gb = lambda keys: sum(self._size[k] for k in keys) / 1024**3  # noqa: E731
                print(
                    f"[MAGI2-EntroPack] The model is larger than its share of RAM: {gb(self._plan.card):.0f} GB stay on the card, "
                    f"{gb(self._order) - gb(self._plan.card) - gb(self._plan.disk):.0f} GB in RAM, "
                    f"{gb(self._plan.disk):.0f} GB are read from the disk in every step",
                    flush=True,
                )
        return self._plan

    def _queue_ahead(self, key: str) -> bool:
        """Have the workers read the next slabs that are in neither memory. False for a model without a known order."""
        self._slab_plan()
        at = self._place.get(key)
        if at is None or self._io_pool is None:
            return False
        with self._lock:
            if at < self._last:
                self._lap += 1  # the next step began
            self._last = at
            now = self._lap * len(self._order) + at
            for old in [k for k, when in self._queued.items() if when < now]:
                del self._queued[old]
                fut = self._inflight.pop(old, None)  # no token used it
                if fut is not None and not fut.cancel():
                    fut.add_done_callback(lambda f: None if f.cancelled() or f.exception() else self._recycle(f.result()))
            self._cursor = max(self._cursor, now + 1)
            # On the last pass, wrapping around would read slabs nobody will use.
            stop = now + len(self._order) if self.prefetch_next_step else (self._lap + 1) * len(self._order)
            while len(self._inflight) < self.prefetch_ahead and self._cursor < stop:
                nxt = self._order[self._cursor % len(self._order)]
                if nxt not in self._ram_cache and nxt not in self._vram_cache and nxt not in self._inflight:
                    self._inflight[nxt] = self._io_pool.submit(self._load_slab, nxt)
                    self._queued[nxt] = self._cursor
                self._cursor += 1
        return True

    def begin_layer(self, li: int) -> bool:
        """Plan the memory and start reading for layer ``li``. False for a model without a known order."""
        self._slab_plan()
        first = self._first_of.get(li)
        return first is not None and self._queue_ahead(first)

    def _staging_buffer(self, size: int) -> Tensor | None:
        """A locked buffer to pass a slab through, or ``None`` when all are in use."""
        with self._lock:
            waiting = []
            for event, raw in self._leaving:
                if event.query():
                    self._staging.append(raw)
                else:
                    waiting.append((event, raw))
            self._leaving = waiting
            for i, raw in enumerate(self._staging):
                if raw.numel() >= size:
                    return self._staging.pop(i)
            if self._staging_made >= self.prefetch_ahead + 6:
                return None
            self._staging_made += 1
        return self._alloc_exact_pinned((max(size, max(self._size.values(), default=0) + 3 * 4096),), torch.uint8, pin_memory=True)

    def _recycle(self, blob: Tensor, event=None) -> None:
        """Give the buffer of a slab back, once the copy to the card marked by ``event`` is over."""
        raw = getattr(blob, "_staging", None)
        if raw is not None:
            blob._staging = None
            with self._lock:
                if event is None:
                    self._staging.append(raw)
                else:
                    self._leaving.append((event, raw))

    def _direct_file(self, shard_name: str) -> Any:
        """The shard opened without the page cache, or ``None`` where the file system does not allow it."""
        with self._lock:
            file = self._direct_files.get(shard_name)
            if file is None and self._direct_io:
                from .pread_safetensors import DirectFile

                try:
                    file = self._direct_files[shard_name] = DirectFile(self._base_dir / shard_name)
                except OSError as exc:
                    self._direct_io = False
                    print(f"[MAGI2-EntroPack] Slower reads through the system cache: {exc}", flush=True)
            return file

    def _read_direct(self, key: str, keep: bool) -> Tensor | None:
        """Read a slab from the disk straight into the memory where it stays, or into a buffer to pass it to the card.
        ``None`` if that is not possible."""
        shard_name = self.weight_map[key]
        _, data_start, hdr, _ = self._open_shard(shard_name)
        info = hdr[key]
        start, end = info["data_offsets"]
        nbytes = end - start
        if info["dtype"] != "U8" or len(info["shape"]) != 1 or nbytes < 1 << 20:
            return None
        file = self._direct_file(shard_name)
        if file is None:
            return None
        page = 4096
        skip = (data_start + start) % page  # the file is read from the page before
        size = skip + nbytes + 2 * page
        staging = None
        if self.pin_memory and self._alloc_exact_pinned is not None:
            if keep:
                raw = self._alloc_exact_pinned((size,), torch.uint8, pin_memory=True)
            else:
                raw = staging = self._staging_buffer(size)
                if raw is None:
                    raw = torch.empty(size, dtype=torch.uint8)
        else:
            raw = torch.empty(size, dtype=torch.uint8, pin_memory=self.pin_memory and keep)
        at = -raw.data_ptr() % page
        span = -(-(skip + nbytes) // page) * page
        view = memoryview(raw.numpy())[at : at + span]
        done = 0
        while done < skip + nbytes:
            try:
                got = file.read_into(view[done : done + (8 << 20)], data_start + start - skip + done)
            except OSError:
                self._direct_io = False
                return None
            done += got
            if got <= 0 or (got % page and done < skip + nbytes):
                return None
        blob = raw[at + skip : at + skip + nbytes]
        blob._staging = staging
        return blob

    def _load_slab(self, key: str) -> Tensor:
        """Read a slab in a worker, and keep it in (locked) RAM while there is room."""
        info = self._open_shard(self.weight_map[key])[2][key]
        nbytes = info["data_offsets"][1] - info["data_offsets"][0]
        plan = self._plan
        passes = plan is not None and (key in plan.disk or key in plan.card)
        # What is in RAM stays: every step reads all slabs in the same order, so replacing old ones would never hit.
        with self._lock:
            keep = not passes and self._ram_used + nbytes <= self.ram_cache_bytes and key not in self._ram_cache
            if keep:
                self._ram_used += nbytes
        try:
            blob = self._read_direct(key, keep)
            if blob is None:
                blob = self._pread_tensor_raw(key, False)
                if keep and self.pin_memory:
                    try:
                        if self._alloc_exact_pinned is not None:
                            # exact size: PyTorch rounds locked memory up to a power of two
                            pinned = self._alloc_exact_pinned(tuple(blob.shape), blob.dtype, pin_memory=True)
                            pinned.copy_(blob)
                            blob = pinned
                        else:
                            blob = blob.pin_memory()
                    except RuntimeError:
                        pass
        except BaseException:
            if keep:
                with self._lock:
                    self._ram_used -= nbytes
            raise
        if keep:
            with self._lock:
                self._ram_cache[key] = blob
        return blob

    def bias_router_logits(
        self,
        logits: Tensor,
        li: int,
        head_start: int,
        num_experts: int,
    ) -> Tensor:
        """Apply optional cache-affinity bias to MoE router logits (0.0 = exact no-op).

        Adds ``+bias`` to experts whose slab is resident in compressed VRAM cache and
        ``+0.5 * bias`` to experts resident in pinned RAM cache, turning near-ties
        into cache hits without overriding confident routing decisions.
        """
        b = self.cache_affinity_bias
        if b <= 0.0 or (not self._vram_cache and not self._ram_cache):
            return logits
        cs = self.chunk_experts
        slabs_per_head = num_experts // cs
        gu_prefix = f"block.layers.{li}.mlp.moe_mlp.W_gate_up.ep_slab_"
        lH = logits.shape[1]
        bonus = torch.zeros((lH, num_experts), dtype=logits.dtype, device=logits.device)
        with self._lock:
            ram_keys = set(self._ram_cache.keys())
        vram_keys = set(self._vram_cache.keys())
        any_hit = False
        for h in range(lH):
            global_h = head_start + h
            for local_s in range(slabs_per_head):
                gk = f"{gu_prefix}{global_h * slabs_per_head + local_s:03d}"
                if gk in vram_keys:
                    bonus[h, local_s * cs : (local_s + 1) * cs] = b
                    any_hit = True
                elif gk in ram_keys:
                    bonus[h, local_s * cs : (local_s + 1) * cs] = 0.5 * b
                    any_hit = True
        return logits + bonus.unsqueeze(0) if any_hit else logits

    def _read_slab_cpu(self, key: str) -> Tensor:
        with self._lock:
            fut = self._inflight.pop(key, None)
            cached = self._ram_cache.get(key) if fut is None else None
            if cached is not None:
                self.ram_hits += 1
                return cached
        self.ssd_reads += 1
        began = time.perf_counter()
        blob = fut.result() if fut is not None else self._load_slab(key)
        if self._telemetry_cb is not None:
            self._telemetry_cb((time.perf_counter() - began) * 1000.0, blob.numel() * blob.element_size())
        return blob

    def _get_gpu_slot(self, role: Any, nbytes: int) -> Tensor:
        cap = self._gpu_slab.get(role)
        if cap is None or cap.numel() < nbytes:
            alloc_n = max(nbytes, int(nbytes * 1.05))
            cap = torch.empty(alloc_n, dtype=torch.uint8, device=self.device)
            self._gpu_slab[role] = cap
        return cap[:nbytes]

    def _cache_ep_meta_from_cpu(self, key: str, blob_cpu: Tensor) -> None:
        """Parse EntroPack JSON header ONCE on CPU bytes (0 GPU syncs, 0 D2H stalls)."""
        if key in self._ep_meta_cache or self._ct_parse_fn is None or self._ct_parse_dtype_fn is None:
            return
        try:
            # only the header, in memory of its own: the parser needs an aligned start, which a slab read directly lacks
            size = 8 + int.from_bytes(bytes(blob_cpu[:8].tolist()), "little")
            meta, offset = self._ct_parse_fn(blob_cpu[:size].clone())
            shape = tuple(meta["shape"])
            dt = self._ct_parse_dtype_fn(meta["dtype"])
            self._ep_meta_cache[key] = (meta, offset, shape, dt)
        except Exception:
            pass

    def _maybe_cache_vram_slab(self, key: str, blob_gpu: Tensor) -> Tensor:
        """Pin slabs permanently in VRAM until the budget fills (optimal for cyclic 36L sweeps).

        Pure LRU thrashing occurs whenever ``vram_cache_bytes < total_moe_bytes`` (0% hit rate +
        constant ``clone()`` churn). Freezing the first K layers guarantees permanent hits.
        """
        nbytes = int(blob_gpu.numel())
        if self.vram_cache_bytes <= 0 or nbytes > self.vram_cache_bytes:
            return blob_gpu
        if self._plan is not None and key not in self._plan.card:
            return blob_gpu
        existing = self._vram_cache.get(key)
        if existing is not None:
            return existing
        if self._vram_used + nbytes > self.vram_cache_bytes:
            return blob_gpu
        try:
            kept = blob_gpu.clone()
            self._vram_cache[key] = kept
            self._vram_used += nbytes
            return kept
        except RuntimeError:
            # Never crash on VRAM pressure — just skip caching this slab
            return blob_gpu

    def _cfg_for_key(self, key: str, is_non_moe: bool = False) -> Any:
        if is_non_moe:
            return self._non_moe_cfg
        shard = self.weight_map.get(key)
        bpp = self.per_shard_bpp.get(shard) if shard is not None else None
        if bpp is None:
            return self._moe_cfg
        cfg = self._bpp_cfgs.get(bpp)
        if cfg is None:
            cfg = self._ep.EntroPackLossyConfig(target_bpp=bpp)
            self._bpp_cfgs[bpp] = cfg
        return cfg

    def _decompress_gpu_blob(self, key: str, blob_gpu: Tensor, is_non_moe: bool = False) -> Tensor:
        parsed = self._ep_meta_cache.get(key)
        if parsed is not None and self._ct_views_fn is not None:
            meta, offset, shape, dt = parsed
            ct_cls = self._ep.CompressedTensor
            ct = torch.Tensor._make_wrapper_subclass(
                ct_cls, shape, dtype=dt, device=blob_gpu.device, requires_grad=False
            )
            ct.entropack_quant_state = blob_gpu
            ct.header = meta["header"]
            ct.encoded_dtype = dt
            ct.buffers = self._ct_views_fn(blob_gpu, meta, offset)
            ct.validate()
        else:
            ct = self._ep.CompressedTensor.from_state_dict({"entropack_quant_state": blob_gpu})
        cfg = self._cfg_for_key(key, is_non_moe=is_non_moe)
        return self._ep.decompress(ct, cfg)

    def _stage_slab_h2d(self, key: str, role: Any, stream: torch.cuda.Stream | None = None) -> tuple[bool, Tensor]:
        """Return ``(from_vram_cache, gpu_uint8_blob)`` for ``key``."""
        cached_v = self._vram_cache.get(key)
        if cached_v is not None:
            self.vram_hits += 1
            return True, cached_v
        blob_cpu = self._read_slab_cpu(key)
        self._cache_ep_meta_from_cpu(key, blob_cpu)
        nbytes = int(blob_cpu.numel())
        if stream is not None:
            with torch.cuda.stream(stream):
                cur = self._get_gpu_slot(role, nbytes)
                cur.copy_(blob_cpu, non_blocking=True)
            if getattr(blob_cpu, "_staging", None) is not None:
                self._recycle(blob_cpu, stream.record_event())
        else:
            cur = self._get_gpu_slot(role, nbytes)
            cur.copy_(blob_cpu, non_blocking=True)
            if getattr(blob_cpu, "_staging", None) is not None:
                self._recycle(blob_cpu, torch.cuda.current_stream(self.device).record_event())
        return False, cur

    def decode_slab_gpu(self, key: str, role: str, is_non_moe: bool = False) -> Tensor:
        """Transfer one contiguous uint8 slab via VRAM cache / H2D and decode on GPU."""
        from_v, blob_gpu = self._stage_slab_h2d(key, role)
        if not from_v and self.vram_cache_bytes > 0:
            blob_gpu = self._maybe_cache_vram_slab(key, blob_gpu)
        return self._decompress_gpu_blob(key, blob_gpu, is_non_moe=is_non_moe)

    def load_param(self, logical_key: str, device: torch.device | None = None) -> Tensor:
        """Load a raw or ``linear_entropack`` non-MoE parameter into ``device`` (cached in RAM/VRAM)."""
        dev = device or self.device
        if logical_key in self.weight_map:
            cached_cpu = self._non_moe_cpu.get(logical_key)
            if cached_cpu is None:
                cached_cpu = self._pread_tensor_raw(logical_key)
                self._non_moe_cpu[logical_key] = cached_cpu
            return cached_cpu.to(dev, non_blocking=True)
        slab_key = f"{logical_key}.ep_slab_000"
        if slab_key in self.weight_map:
            w = self.decode_slab_gpu(slab_key, role="non_moe", is_non_moe=True)
            return w.to(dev)
        raise KeyError(f"Parameter not found in EntroPack index: {logical_key}")

    def prefetch_layer_slabs(self, li: int, max_slabs: int = 4) -> None:
        """Warm upcoming MoE slabs of layer ``li`` asynchronously."""
        gu_prefix = f"block.layers.{li}.mlp.moe_mlp.W_gate_up.ep_slab_"
        dn_prefix = f"block.layers.{li}.mlp.moe_mlp.W_down.ep_slab_"
        keys: list[str] = []
        for s in range(max_slabs):
            gk = f"{gu_prefix}{s:03d}"
            dk = f"{dn_prefix}{s:03d}"
            if gk in self.weight_map:
                keys.append(gk)
            if dk in self.weight_map:
                keys.append(dk)
        if keys:
            self.prefetch_slabs(keys)

    def run_layer_experts(
        self,
        li: int,
        x_heads: list[Tensor],
        probs: Tensor,
        ids: Tensor,
        active_heads: list[int],
        head_start: int,
        num_experts: int,
        top_k: int,
        swiglu_fn,
        d_expert: int = 2048,
    ) -> Tensor:
        """Execute all active routed MoE experts for layer ``li`` using contiguous slab streaming.

        Skips any slab that receives zero routed tokens in the current forward pass.
        """
        S = x_heads[0].shape[0]
        lH = probs.shape[0]
        D = x_heads[0].shape[1]
        out = torch.zeros(S, lH, D, dtype=torch.float32, device=self.device)
        gu_prefix = f"block.layers.{li}.mlp.moe_mlp.W_gate_up"
        dn_prefix = f"block.layers.{li}.mlp.moe_mlp.W_down"
        cs = self.chunk_experts
        slabs_per_head = num_experts // cs

        # Pre-build ordered list of active (gu_key, dn_key, h, slab_toks, slab_wts, slab_counts)
        active_jobs: list[tuple[str, str, int, Tensor, Tensor, list[int]]] = []
        # Sort all heads together and transfer one small count table. CUDA
        # bincount + tolist per head otherwise serializes GPU and CPU work.
        flat_ids = ids.flatten(1)
        sorted_ids, order = flat_ids.sort(dim=1, stable=True)
        edges = torch.arange(num_experts + 1, device=ids.device, dtype=ids.dtype)
        boundaries = torch.searchsorted(sorted_ids, edges.repeat(lH, 1))
        counts_by_head = boundaries.diff(dim=1).tolist()
        tokens = order // top_k
        weights = probs.flatten(1).gather(1, order).float()
        del sorted_ids, order
        for pos, h in enumerate(active_heads):
            global_h = head_start + h
            sorted_toks, sorted_wts = tokens[h], weights[h]
            counts = counts_by_head[h]

            cur_tok = 0
            for local_s in range(slabs_per_head):
                e0 = local_s * cs
                slab_counts = counts[e0 : e0 + cs]
                slab_tok_total = sum(slab_counts)
                if slab_tok_total == 0:
                    continue
                global_slab_idx = global_h * slabs_per_head + local_s
                gu_key = f"{gu_prefix}.ep_slab_{global_slab_idx:03d}"
                dn_key = f"{dn_prefix}.ep_slab_{global_slab_idx:03d}"
                active_jobs.append(
                    (
                        gu_key,
                        dn_key,
                        pos,
                        sorted_toks[cur_tok : cur_tok + slab_tok_total],
                        sorted_wts[cur_tok : cur_tok + slab_tok_total],
                        slab_counts,
                    )
                )
                cur_tok += slab_tok_total

        use_pp = self._copy_stream is not None and len(active_jobs) >= 2
        staged: dict[int, tuple[tuple[bool, Tensor], tuple[bool, Tensor]]] = {}
        compute_stream = torch.cuda.current_stream(self.device) if use_pp else None

        def _kick_h2d(job_idx: int) -> None:
            slot = job_idx & 1
            gk, dk = active_jobs[job_idx][0], active_jobs[job_idx][1]
            assert self._copy_stream is not None
            if self._slot_primed[slot]:
                self._copy_stream.wait_event(self._compute_done[slot])
            g_st = self._stage_slab_h2d(gk, ("gu", slot), stream=self._copy_stream)
            d_st = self._stage_slab_h2d(dk, ("dn", slot), stream=self._copy_stream)
            self._copy_done[slot].record(self._copy_stream)
            self._slot_primed[slot] = True
            staged[job_idx] = (g_st, d_st)

        if use_pp:
            _kick_h2d(0)

        for ji, (gu_key, dn_key, pos, slab_toks, slab_wts, slab_counts) in enumerate(active_jobs):
            try:
                # Overlap cold SSD pread of upcoming active slabs with current GPU decode+GEMM!
                ahead_keys: list[str] = []
                for j2 in range(ji + 1, min(len(active_jobs), ji + 1 + max(1, self.prefetch_ahead // 2))):
                    ahead_keys.append(active_jobs[j2][0])
                    ahead_keys.append(active_jobs[j2][1])
                if not self._queue_ahead(dn_key):
                    self.prefetch_slabs(ahead_keys)

                xh = x_heads[pos]
                h = active_heads[pos]
                if use_pp:
                    slot = ji & 1
                    assert compute_stream is not None
                    compute_stream.wait_event(self._copy_done[slot])
                    (g_v, g_blob), (d_v, d_blob) = staged.pop(ji)
                    if ji + 1 < len(active_jobs):
                        _kick_h2d(ji + 1)
                    if not g_v and self.vram_cache_bytes > 0:
                        g_blob = self._maybe_cache_vram_slab(gu_key, g_blob)
                    if not d_v and self.vram_cache_bytes > 0:
                        d_blob = self._maybe_cache_vram_slab(dn_key, d_blob)
                    w_gu = self._decompress_gpu_blob(gu_key, g_blob).reshape(cs, 2 * d_expert, D)
                    w_dn = self._decompress_gpu_blob(dn_key, d_blob).reshape(cs, D, d_expert)
                    self._compute_done[slot].record(compute_stream)
                else:
                    w_gu = self.decode_slab_gpu(gu_key, role="gu").reshape(cs, 2 * d_expert, D)
                    w_dn = self.decode_slab_gpu(dn_key, role="dn").reshape(cs, D, d_expert)

                slab_tok_total = int(slab_toks.numel())
                # Bound per-slab activation peak on long videos (115k-343k tokens) so gu/hid never blow up VRAM.
                _max_slab_toks = 131072  # 1 GB; smaller parts cost 10 % at 30,000 tokens
                if self._grouped_mm is not None and self._build_tile_table is not None:
                    if slab_tok_total <= _max_slab_toks:
                        slab_in = xh.index_select(0, slab_toks)
                        tab, bm = self._build_tile_table(slab_counts, self.device)
                        gu = self._grouped_mm(slab_in, w_gu, tab, bm)
                        hid = swiglu_fn(gu).to(xh.dtype)
                        slab_out = self._grouped_mm(hid, w_dn, tab, bm)
                        out[:, h].index_add_(0, slab_toks, slab_out.float() * slab_wts[:, None])
                        del slab_in, gu, hid, slab_out
                    else:
                        # Slice by expert range so tile tables stay aligned with zero extra sorting.
                        e_off = 0
                        tok_off = 0
                        while e_off < cs:
                            e_end = e_off
                            c_tot = 0
                            while e_end < cs and (e_end == e_off or c_tot + slab_counts[e_end] <= _max_slab_toks):
                                c_tot += slab_counts[e_end]
                                e_end += 1
                            if c_tot > 0:
                                c_toks = slab_toks[tok_off : tok_off + c_tot]
                                c_wts = slab_wts[tok_off : tok_off + c_tot]
                                c_in = xh.index_select(0, c_toks)
                                tab, bm = self._build_tile_table(slab_counts[e_off:e_end], self.device)
                                gu = self._grouped_mm(c_in, w_gu[e_off:e_end], tab, bm)
                                hid = swiglu_fn(gu).to(xh.dtype)
                                c_out = self._grouped_mm(hid, w_dn[e_off:e_end], tab, bm)
                                out[:, h].index_add_(0, c_toks, c_out.float() * c_wts[:, None])
                                del c_in, gu, hid, c_out
                                tok_off += c_tot
                            e_off = e_end
                else:
                    slab_in = xh.index_select(0, slab_toks)
                    slab_out = torch.empty(slab_tok_total, D, dtype=xh.dtype, device=self.device)
                    off = 0
                    for le, n in enumerate(slab_counts):
                        if n:
                            rows = slab_in[off : off + n]
                            gu = rows @ w_gu[le].t()
                            hid = swiglu_fn(gu).to(xh.dtype)
                            slab_out[off : off + n] = hid @ w_dn[le].t()
                            off += n
                    out[:, h].index_add_(0, slab_toks, slab_out.float() * slab_wts[:, None])
                    del slab_in, slab_out
                del w_gu, w_dn
            except BaseException:
                if use_pp and self._copy_stream is not None:
                    try:
                        self._copy_stream.synchronize()
                    except Exception:
                        pass
                raise

        return out


class EntroPackMagi2Wrapper:
    """Drop-in ``StreamingMagi2Wrapper`` replacement for ``magi2_entropack_v1`` folders.

    Leaves ``w4a8_ops.py`` completely untouched so QTIP/W4A8/Ternary paths stay unchanged.
    """

    def __init__(
        self,
        model: torch.nn.Module,
        model_dir: str | Path,
        device: torch.device,
        ram_cache_gb: float = 0.0,
        vram_cache_gb: float = 0.0,
        top_k_override: int | None = None,
        experts_per_batch: int = 64,
        token_chunk: int = 1024,
        interrupt_cb=None,
        layer_progress_cb=None,
        total_steps: int = 16,
        loras: list[dict] | None = None,
        show_simulations: bool = False,
        simulation_svg_path: str | Path | None = None,
        sim_cb=None,
        direct_io: bool = True,
        **_ignored,
    ) -> None:
        self.model = model
        self.device = torch.device(device)
        self.ram_cache_bytes = int(max(0.0, ram_cache_gb) * (1024**3))
        self.vram_cache_bytes = int(max(0.0, vram_cache_gb) * (1024**3))
        self.top_k_override = top_k_override
        self.experts_per_batch = max(8, int(experts_per_batch))
        self.token_chunk = max(256, int(token_chunk))
        self.interrupt_cb = interrupt_cb
        self.layer_progress_cb = layer_progress_cb
        self.total_steps = max(1, int(total_steps))
        self._step_idx = 0
        self.show_simulations = bool(show_simulations)
        self.simulation_svg_path = simulation_svg_path

        from . import advisor, kept_ram

        # Release unrelated caches before measuring. MemAvailable already
        # excludes retained slabs, so count those once, but not raw tensors.
        model_key = str(Path(model_dir))
        kept_ram.drop(all_but=f"ep:{model_key}")
        self.hw = detect_hardware_profile(self.device)
        available = self.hw.ram_available_bytes
        reused = kept_ram.ep_slab_bytes(model_key)
        gib = 1 << 30
        requested = self.ram_cache_bytes
        reserve_gib = 12.0 if requested else max(20.0, 0.22 * advisor._detect_ram()[0])
        self._ram_reserve_bytes = int(reserve_gib * gib)
        safe_cap = max(0, available + reused - self._ram_reserve_bytes)
        self.ram_cache_bytes = min(requested, safe_cap) if requested else safe_cap
        mode = f"{requested / gib:.1f} GiB requested" if requested else "auto"
        print(
            f"[MAGI2-EntroPack] RAM check ({mode}): {available / gib:.1f} GiB available, "
            f"{reused / gib:.1f} GiB reusable, {reserve_gib:.1f} GiB reserved, "
            f"cache limit {self.ram_cache_bytes / gib:.1f} GiB",
            flush=True,
        )
        self.reader = EntroPackSlabReader(
            model_dir=model_dir,
            device=self.device,
            ram_cache_bytes=self.ram_cache_bytes,
            vram_cache_bytes=self.vram_cache_bytes,
            pin_memory=(self.device.type == "cuda"),
            io_threads=self.hw.recommended_io_threads,
            enable_ping_pong=(self.device.type == "cuda"),
            direct_io=direct_io,
        )
        print(
            f"[MAGI2-EntroPack] Auto-plan ({self.hw.device_name}, sm_{self.hw.compute_capability[0]}{self.hw.compute_capability[1]}): "
            f"bpp={self.reader.target_bpp}{' (MIXED)' if self.reader.is_mixed_bpp else ''} (non_moe={self.reader.non_moe_bpp}, chunk={self.reader.chunk_experts}) | "
            f"VRAM_cache={self.vram_cache_bytes / (1024**3):.1f} GiB (compressed) | "
            f"RAM_cache={self.ram_cache_bytes / (1024**3):.1f} GiB | "
            f"SSD_io={self.hw.recommended_io_threads} thr | ping_pong={self.reader.enable_ping_pong} | "
            f"INT8_TC={self.hw.supports_int8_tc} FP8_TC={self.hw.supports_fp8_tc}",
            flush=True,
        )
        from .entropack_telemetry import EntroPackTelemetry

        est_moe_bytes = int(self.reader.meta.get("total_comp_bytes", 0))
        self.telemetry = EntroPackTelemetry(
            enabled=self.show_simulations,
            target_bpp=self.reader.target_bpp,
            total_steps=self.total_steps,
            total_layers=len(self.model.block.layers),
            moe_total_bytes=est_moe_bytes,
            ram_available_bytes=self.hw.ram_available_bytes,
            vram_free_bytes=self.hw.vram_free_bytes,
            supports_int8_tc=self.hw.supports_int8_tc,
            supports_fp8_tc=self.hw.supports_fp8_tc,
            ping_pong_enabled=self.reader.enable_ping_pong,
            device_name=self.hw.device_name,
            sim_cb=sim_cb,
        )
        self._step_t0: float = 0.0
        self._layer_ssd_ms: float = 0.0
        self._layer_ssd_bytes: int = 0
        self.reader._telemetry_cb = (
            (lambda dt_ms, nb: self._add_layer_ssd(dt_ms, nb)) if self.show_simulations else None
        )

        # Group logical keys per layer (strip `.ep_slab_XXX` suffixes)
        self._layer_logical: dict[int, list[str]] = {}
        seen_logical: set[str] = set()
        self._adapters: list[str] = []
        for raw_key in self.reader.weight_map:
            logical = raw_key.split(".ep_slab_", 1)[0]
            if logical in seen_logical:
                continue
            seen_logical.add(logical)
            if logical.startswith("block.layers."):
                li = int(logical.split(".")[2])
                self._layer_logical.setdefault(li, []).append(logical)
            elif logical.startswith(("pre_adapter.", "post_adapter.")):
                self._adapters.append(logical)

        self._lora_map: dict[str, list[tuple[Tensor, Tensor, float, int, int]]] = {}
        if loras:
            from .lora import load_lora_entries

            self._lora_map = load_lora_entries(loras)

        for key in self._adapters:
            self._set_param(self.model, key, self.reader.load_param(key, self.device))
        self.model.pre_adapter.rope.to_empty(device=self.device)
        self.model.reset_buffers()

        self._orig_linear_forwards: dict[tuple[int, str], Any] = {}
        self._install_wrappers()

    def _add_layer_ssd(self, dt_ms: float, nbytes: int) -> None:
        self._layer_ssd_ms += dt_ms
        self._layer_ssd_bytes += nbytes

    @staticmethod
    def _set_param(root: torch.nn.Module, dotted: str, tensor: Tensor) -> None:
        parts = dotted.split(".")
        mod = root
        for p in parts[:-1]:
            mod = getattr(mod, p)
        attr = parts[-1]
        if attr in mod._buffers:
            mod._buffers[attr] = tensor
        else:
            mod._parameters[attr] = torch.nn.Parameter(tensor, requires_grad=False)

    @staticmethod
    def _meta_param(root: torch.nn.Module, dotted: str) -> None:
        parts = dotted.split(".")
        mod = root
        for p in parts[:-1]:
            mod = getattr(mod, p)
        attr = parts[-1]
        cur = mod._buffers.get(attr) if attr in mod._buffers else mod._parameters.get(attr)
        if cur is None or cur.device.type == "meta":
            return
        empty = torch.empty(cur.shape, dtype=cur.dtype, device="meta")
        if attr in mod._buffers:
            mod._buffers[attr] = empty
        else:
            mod._parameters[attr] = torch.nn.Parameter(empty, requires_grad=False)

    def _load_layer(self, li: int) -> None:
        layer = self.model.block.layers[li]
        from .attention import last_layer
        from .lora import active, apply_lora_delta
        from .w4a8_ops import _swiglu7_fast

        last_layer.set(li == len(self.model.block.layers) - 1)

        if not self.reader.begin_layer(li) and li + 1 in self._layer_logical:
            self.reader.prefetch_layer_slabs(li + 1, max_slabs=2)

        for logical in self._layer_logical.get(li, ()):
            if logical.endswith((".moe_mlp.W_gate_up", ".moe_mlp.W_down")):
                continue
            local_key = logical.split(f"block.layers.{li}.", 1)[1]
            t = self.reader.load_param(logical, self.device)
            self._set_param(layer, local_key, t)

            if self._lora_map and logical.endswith(".weight"):
                prefix = logical.removesuffix(".weight")
                if prefix in self._lora_map:
                    lprefix = local_key.removesuffix(".weight")
                    mod = layer.get_submodule(lprefix)
                    fk = (li, lprefix)
                    if fk not in self._orig_linear_forwards:
                        self._orig_linear_forwards[fk] = mod.forward
                    base_fn = self._orig_linear_forwards[fk]
                    adps = [(a.to(self.device), b.to(self.device), sc) for a, b, sc in active(self._lora_map[prefix], self._step_idx)]
                    if not adps:  # no LoRA in this step
                        continue

                    def _make_lora(m, fn, ad):
                        def _fwd(x: Tensor, sizes: list[int] | None = None) -> Tensor:
                            out = fn(x, sizes) if m.num_modality > 1 else fn(x)
                            return apply_lora_delta(out, x, sizes, m.num_modality, ad)

                        return _fwd

                    mod.forward = _make_lora(mod, base_fn, adps)

        if hasattr(layer.mlp, "moe_mlp"):
            moe = layer.mlp.moe_mlp
            if self.top_k_override is not None:
                moe.top_k = max(1, min(int(self.top_k_override), moe.num_experts))
            reader = self.reader

            def _ep_experts(x: Tensor, probs: Tensor, ids: Tensor) -> Tensor:
                lH = x.shape[1]
                active_heads = [h for h in range(lH) if moe.head_start + h < moe.num_heads]
                if not active_heads:
                    return torch.zeros_like(x)
                x_heads = [x[:, h].contiguous() for h in active_heads]
                return reader.run_layer_experts(
                    li=li,
                    x_heads=x_heads,
                    probs=probs,
                    ids=ids,
                    active_heads=active_heads,
                    head_start=moe.head_start,
                    num_experts=moe.num_experts,
                    top_k=moe.top_k,
                    swiglu_fn=_swiglu7_fast,
                    d_expert=moe.d_expert,
                ).to(x.dtype)

            moe._experts = _ep_experts

    def _unload_layer(self, li: int) -> None:
        layer = self.model.block.layers[li]
        for logical in self._layer_logical.get(li, ()):
            if logical.endswith((".moe_mlp.W_gate_up", ".moe_mlp.W_down")):
                continue
            local_key = logical.split(f"block.layers.{li}.", 1)[1]
            self._meta_param(layer, local_key)
        for (idx, lprefix), fn in list(self._orig_linear_forwards.items()):
            if idx == li:
                layer.get_submodule(lprefix).forward = fn
                del self._orig_linear_forwards[(idx, lprefix)]

    def _install_wrappers(self) -> None:
        import time

        from types import MethodType

        from .long_video import dense_mlp_forward, moe_mlp_forward

        total = len(self.model.block.layers)
        for i, layer in enumerate(self.model.block.layers):
            # in parts: at once, the last layers of a 5 s video at 896x512 need 13 GB
            layer.mlp.forward = MethodType(moe_mlp_forward if hasattr(layer.mlp, "moe_mlp") else dense_mlp_forward, layer.mlp)
            orig_fwd = layer.forward

            def _make(idx: int, fn):
                def _wrapped(*args, **kwargs):
                    if self.interrupt_cb is not None:
                        self.interrupt_cb()
                    if idx == 0:
                        self.reader.prefetch_next_step = self._step_idx + 1 < self.total_steps
                    if self.telemetry.enabled and idx == 0:
                        self._step_t0 = time.perf_counter()
                        self.telemetry.begin_step(self._step_idx + 1)
                    _tl0 = time.perf_counter() if self.telemetry.enabled else 0.0
                    if self.telemetry.enabled:
                        self._layer_ssd_ms = 0.0
                        self._layer_ssd_bytes = 0
                    self._load_layer(idx)
                    try:
                        res = fn(*args, **kwargs)
                    finally:
                        self._unload_layer(idx)
                    if self.telemetry.enabled:
                        _lt_ms = (time.perf_counter() - _tl0) * 1000.0
                        st = self.reader.stats()
                        self.telemetry.add(ssd_ms=self._layer_ssd_ms, ssd_bytes=self._layer_ssd_bytes)
                        self.telemetry.record_layer(
                            step_idx=self._step_idx + 1,
                            layer_idx=idx,
                            total_ms=_lt_ms,
                            ssd_ms=self._layer_ssd_ms,
                            ssd_bytes=self._layer_ssd_bytes,
                            vram_hits=st["vram_hits"],
                            ram_hits=st["ram_hits"],
                            ssd_reads=st["ssd_reads"],
                        )
                    if self.telemetry.enabled and idx == total - 1 and self._step_t0 > 0.0:
                        st = self.reader.stats()
                        self.telemetry.add(
                            vram_hits=st["vram_hits"],
                            ram_hits=st["ram_hits"],
                            ssd_reads=st["ssd_reads"],
                        )
                        self.telemetry.end_step((time.perf_counter() - self._step_t0) * 1000.0)
                        self._step_idx += 1
                        if self._step_idx in (1, 2) or self._step_idx == self.total_steps:
                            print(self.telemetry.format_report(self.simulation_svg_path), flush=True)
                    elif idx == total - 1:
                        # Streaming and LoRA schedules also need progress without metrics.
                        self._step_idx += 1
                    if self.layer_progress_cb is not None:
                        self.layer_progress_cb(idx + 1, total)
                    return res

                return _wrapped

            layer.forward = _make(i, orig_fwd)

    def set_vram_cache_gb(self, gb: float) -> None:
        self.vram_cache_bytes = int(max(0.0, gb) * (1024**3))
        self.reader.vram_cache_bytes = self.vram_cache_bytes
        if self.vram_cache_bytes == 0:
            self.reader.clear_vram_cache()

    def free_card(self) -> None:
        self.vram_cache_bytes = 0
        self.reader.vram_cache_bytes = 0
        self.reader.clear_vram_cache()
        if self.device.type == "cuda":
            torch.cuda.empty_cache()

    def keep_ram_free(self, extra_bytes: int) -> None:
        self._ram_reserve_bytes += int(extra_bytes)
        self.ram_cache_bytes = max(0, self.ram_cache_bytes - int(extra_bytes))
        # Long-video planning runs after restore but before prefetch starts.
        # Lowering the limit alone would leave the old pinned slabs resident.
        self.reader.ram_cache_bytes = self.ram_cache_bytes
        while self.reader._ram_used > self.ram_cache_bytes and self.reader._ram_cache:
            _, slab = self.reader._ram_cache.popitem()
            self.reader._ram_used -= slab.numel() * slab.element_size()

    def set_part_sizes(self, experts: int, tokens: int) -> None:
        self.experts_per_batch = max(8, int(experts))
        self.token_chunk = max(256, int(tokens))

    def close(self) -> None:
        self._lora_map.clear()
        self.reader.close()
