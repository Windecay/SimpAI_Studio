"""Zero-copy safetensors reader supporting single-file (> RAM), sharded checkpoints, and 12-thread direct I/O.

Standard safetensors.safe_open() uses a copy-on-write mmap that fails with ENOMEM on Linux when
a single .safetensors file (e.g. 256 GiB) is larger than RAM + swap. PreadSafetensors opens each
file with read-only mmap(PROT_READ / ACCESS_READ on Windows) for metadata and small tensors, AND
uses 12-thread unbuffered reading into 4096-byte-aligned pinned PyTorch tensors (Linux ``O_DIRECT``
/ Windows ``FILE_FLAG_NO_BUFFERING`` via per-thread Win32 handles) for large streaming reads —
bypassing OS page-cache thrashing and saturating NVMe bandwidth.

It also transparently reads sharded directories containing ``model.safetensors.index.json`` (or a
direct path to ``model.safetensors.index.json``), routing every key to its backing shard.
"""

from __future__ import annotations

import ctypes
import io
import json
import math
import mmap
import os
import struct
import sys
import threading
import warnings
import weakref
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np
import torch

DirectRead = Callable[[Path, int, memoryview], int | None]

_WIN_GENERIC_READ = 0x80000000
_WIN_FILE_SHARE_READ = 0x00000001
_WIN_FILE_SHARE_WRITE = 0x00000002
_WIN_OPEN_EXISTING = 3
_WIN_FILE_FLAG_NO_BUFFERING = 0x20000000
_WIN_FILE_FLAG_RANDOM_ACCESS = 0x10000000
_WIN_MEM_COMMIT = 0x1000
_WIN_MEM_RESERVE = 0x2000
_WIN_MEM_RELEASE = 0x8000
_WIN_PAGE_READWRITE = 0x04
_WIN_INVALID_HANDLE = ctypes.c_void_p(-1).value
_WIN_K32 = None
_WIN_K32_LOCK = threading.Lock()
_WIN_PIN_LIBS: tuple | None | bool = None
_WIN_PIN_LOCK = threading.Lock()


def _load_win_kernel32():
    """Lazily configure Win32 kernel32 bindings with 64-bit safe HANDLE/offset signatures."""
    global _WIN_K32
    if _WIN_K32 is not None:
        return _WIN_K32
    if os.name != "nt":
        return None
    with _WIN_K32_LOCK:
        if _WIN_K32 is not None:
            return _WIN_K32
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateFileW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
            ]
            k32.CreateFileW.restype = ctypes.c_void_p
            k32.SetFilePointerEx.argtypes = [
                ctypes.c_void_p, ctypes.c_int64, ctypes.POINTER(ctypes.c_int64), ctypes.c_uint32,
            ]
            k32.SetFilePointerEx.restype = ctypes.c_int
            k32.ReadFile.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
            ]
            k32.ReadFile.restype = ctypes.c_int
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.c_int
            k32.VirtualAlloc.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32,
            ]
            k32.VirtualAlloc.restype = ctypes.c_void_p
            k32.VirtualFree.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
            ]
            k32.VirtualFree.restype = ctypes.c_int
            _WIN_K32 = k32
        except Exception:
            _WIN_K32 = None
        return _WIN_K32


def _load_win_pin_libs():
    """Lazily resolve (kernel32, cudart) on Windows for exact-size VirtualAlloc + cudaHostRegister."""
    global _WIN_PIN_LIBS
    if _WIN_PIN_LIBS is not None:
        return None if _WIN_PIN_LIBS is False else _WIN_PIN_LIBS
    if os.name != "nt":
        _WIN_PIN_LIBS = False
        return None
    with _WIN_PIN_LOCK:
        if _WIN_PIN_LIBS is not None:
            return None if _WIN_PIN_LIBS is False else _WIN_PIN_LIBS
        try:
            k32 = _load_win_kernel32()
            if k32 is None:
                _WIN_PIN_LIBS = False
                return None
            cudart = None
            candidates: list = []
            torch_root = Path(torch.__file__).resolve().parent
            for dll_dir in (torch_root / "lib", torch_root.parent / "nvidia" / "cuda_runtime" / "bin"):
                if dll_dir.is_dir():
                    candidates.extend(sorted(dll_dir.glob("cudart64_*.dll")))
            candidates.extend(["cudart64_13", "cudart64_12"])
            for cand in candidates:
                try:
                    lib = ctypes.WinDLL(str(cand))
                    if hasattr(lib, "cudaHostRegister") and hasattr(lib, "cudaHostUnregister"):
                        lib.cudaHostRegister.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
                        lib.cudaHostRegister.restype = ctypes.c_int
                        lib.cudaHostUnregister.argtypes = [ctypes.c_void_p]
                        lib.cudaHostUnregister.restype = ctypes.c_int
                        cudart = lib
                        break
                except OSError:
                    continue
            if cudart is None:
                _WIN_PIN_LIBS = False
                return None
            _WIN_PIN_LIBS = (k32, cudart)
            return _WIN_PIN_LIBS
        except Exception:
            _WIN_PIN_LIBS = False
            return None

_DTYPE_MAP: dict[str, tuple[torch.dtype, int]] = {
    "F32": (torch.float32, 4),
    "F16": (torch.float16, 2),
    "BF16": (torch.bfloat16, 2),
    "I8": (torch.int8, 1),
    "U8": (torch.uint8, 1),
    "F8_E4M3": (torch.float8_e4m3fn, 1),
    "I16": (torch.int16, 2),
    "I32": (torch.int32, 4),
    "I64": (torch.int64, 8),
}

_ALIGN = 4096
_DIRECT_CHUNK = 4 << 20  # 4 MiB per parallel O_DIRECT request
_DIRECT_MIN_BYTES = 1 << 20  # Use O_DIRECT for single-tensor reads >= 1 MiB
_DIRECT_BATCH_MIN_BYTES = 64 << 10  # Use O_DIRECT for batched reads >= 64 KiB
_DIRECT_THREADS = 12  # Sweet spot on NVMe (16+ threads can contend and regress)

_EXACT_PIN_MIN_BYTES = 16 << 20  # Use exact mmap+MADV_HUGEPAGE+cudaHostRegister >= 16 MiB
_MMAP_PROT_READ = 0x1
_MMAP_PROT_WRITE = 0x2
_MMAP_MAP_PRIVATE = 0x02
_MMAP_MAP_ANONYMOUS = 0x20
_MMAP_MADV_HUGEPAGE = 14
_MMAP_MAP_FAILED = ctypes.c_void_p(-1).value
_LINUX_PIN_LIBS: tuple | None | bool = None
_LINUX_PIN_LOCK = threading.Lock()
_EXACT_PIN_WARNED = False


def _load_linux_pin_libs():
    """Lazily resolve (libc, cudart) on Linux using the already-loaded CUDA runtime."""
    global _LINUX_PIN_LIBS
    if _LINUX_PIN_LIBS is not None:
        return None if _LINUX_PIN_LIBS is False else _LINUX_PIN_LIBS
    if sys.platform != "linux":
        _LINUX_PIN_LIBS = False
        return None
    with _LINUX_PIN_LOCK:
        if _LINUX_PIN_LIBS is not None:
            return None if _LINUX_PIN_LIBS is False else _LINUX_PIN_LIBS
        try:
            libc = ctypes.CDLL("libc.so.6", use_last_error=True)
            libc.mmap.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long,
            ]
            libc.mmap.restype = ctypes.c_void_p
            libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            libc.munmap.restype = ctypes.c_int
            libc.madvise.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
            libc.madvise.restype = ctypes.c_int

            cudart = None
            candidates: list = [ctypes.CDLL(None)]
            torch_root = Path(torch.__file__).resolve().parent
            for lib_dir in (torch_root / "lib", torch_root.parent / "nvidia" / "cuda_runtime" / "lib"):
                if lib_dir.is_dir():
                    for so_path in sorted(lib_dir.glob("libcudart*.so*")):
                        candidates.append(so_path)
            for cand in candidates:
                try:
                    lib = cand if not isinstance(cand, Path) else ctypes.CDLL(str(cand))
                    if hasattr(lib, "cudaHostRegister") and hasattr(lib, "cudaHostUnregister"):
                        lib.cudaHostRegister.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
                        lib.cudaHostRegister.restype = ctypes.c_int
                        lib.cudaHostUnregister.argtypes = [ctypes.c_void_p]
                        lib.cudaHostUnregister.restype = ctypes.c_int
                        cudart = lib
                        break
                except OSError:
                    continue
            if cudart is None:
                _LINUX_PIN_LIBS = False
                return None
            _LINUX_PIN_LIBS = (libc, cudart)
            return _LINUX_PIN_LIBS
        except Exception:
            _LINUX_PIN_LIBS = False
            return None


def _release_exact_mmap(libc, cudart, ptr: int, alloc_bytes: int, registered: bool) -> None:
    if registered:
        try:
            cudart.cudaHostUnregister(ctypes.c_void_p(ptr))
        except Exception:
            pass
    try:
        libc.munmap(ctypes.c_void_p(ptr), ctypes.c_size_t(alloc_bytes))
    except Exception:
        pass


class _MmapPinnedOwner:
    """Slice-safe owner for an exact-size mmap + MADV_HUGEPAGE + cudaHostRegister region."""

    def __init__(self, libc, cudart, ptr: int, alloc_bytes: int, registered: bool) -> None:
        self.__array_interface__ = {
            "version": 3,
            "shape": (alloc_bytes,),
            "typestr": "|u1",
            "data": (ptr, False),
        }
        self._finalizer = weakref.finalize(
            self, _release_exact_mmap, libc, cudart, ptr, alloc_bytes, registered
        )


def _release_exact_win_alloc(k32, cudart, ptr: int, registered: bool) -> None:
    if registered:
        try:
            cudart.cudaHostUnregister(ctypes.c_void_p(ptr))
        except Exception:
            pass
    try:
        k32.VirtualFree(ctypes.c_void_p(ptr), ctypes.c_size_t(0), _WIN_MEM_RELEASE)
    except Exception:
        pass


class _WinPinnedOwner:
    """Slice-safe owner for an exact-size VirtualAlloc + cudaHostRegister region on Windows."""

    def __init__(self, k32, cudart, ptr: int, alloc_bytes: int, registered: bool) -> None:
        self.__array_interface__ = {
            "version": 3,
            "shape": (alloc_bytes,),
            "typestr": "|u1",
            "data": (ptr, False),
        }
        self._finalizer = weakref.finalize(
            self, _release_exact_win_alloc, k32, cudart, ptr, registered
        )


FILL_FIRST = False
_POPULATE_WRITE = 23  # madvise, Linux 5.14 and newer
_TOUCH_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="magi2-touch")


def _touch_pages(libc, ptr: int, size: int) -> None:
    """Has the system create the pages of new memory, in several threads. Locking them afterwards is quick, while locking
    memory without pages creates them in one thread (8 GB: 1.1 s against 4.7 s). An older system refuses: nothing is lost."""
    part = max(64 << 20, -(-size // 8 // _ALIGN) * _ALIGN)
    jobs = [
        _TOUCH_POOL.submit(libc.madvise, ctypes.c_void_p(ptr + at), ctypes.c_size_t(min(part, size - at)), ctypes.c_int(_POPULATE_WRITE))
        for at in range(0, size, part)
    ]
    for job in jobs:
        job.result()


def _alloc_exact_pinned_u8(nbytes: int, pin_memory: bool = True, *, populate: bool = False) -> torch.Tensor:
    """Allocate exact-size page-aligned pinned uint8 buffer without PyTorch 2.x power-of-2 bloat."""
    global _EXACT_PIN_WARNED
    need = int(nbytes)
    if pin_memory and need >= _EXACT_PIN_MIN_BYTES and torch.cuda.is_available():
        if sys.platform == "linux":
            libs = _load_linux_pin_libs()
            if libs is not None:
                libc, cudart = libs
                alloc_bytes = (need + _ALIGN - 1) & ~(_ALIGN - 1)
                ptr = libc.mmap(
                    None,
                    ctypes.c_size_t(alloc_bytes),
                    _MMAP_PROT_READ | _MMAP_PROT_WRITE,
                    _MMAP_MAP_PRIVATE | _MMAP_MAP_ANONYMOUS,
                    -1,
                    0,
                )
                if ptr and ptr != _MMAP_MAP_FAILED:
                    ptr_int = int(ptr)
                    if populate or FILL_FIRST:
                        _touch_pages(libc, ptr_int, alloc_bytes)
                    torch.cuda.current_device()
                    err = int(cudart.cudaHostRegister(ctypes.c_void_p(ptr_int), ctypes.c_size_t(alloc_bytes), 0))
                    if err == 0:
                        owner = _MmapPinnedOwner(libc, cudart, ptr_int, alloc_bytes, registered=True)
                        arr = np.asarray(owner)
                        return torch.from_numpy(arr)[:need]
                    libc.munmap(ctypes.c_void_p(ptr_int), ctypes.c_size_t(alloc_bytes))
                    if not _EXACT_PIN_WARNED:
                        _EXACT_PIN_WARNED = True
                        warnings.warn(
                            f"cudaHostRegister failed (err={err}) for {alloc_bytes} bytes; falling back to torch pin_memory.",
                            RuntimeWarning,
                        )
        elif os.name == "nt":
            libs = _load_win_pin_libs()
            if libs is not None:
                k32, cudart = libs
                alloc_bytes = (need + _ALIGN - 1) & ~(_ALIGN - 1)
                ptr = k32.VirtualAlloc(
                    None,
                    ctypes.c_size_t(alloc_bytes),
                    _WIN_MEM_COMMIT | _WIN_MEM_RESERVE,
                    _WIN_PAGE_READWRITE,
                )
                if ptr:
                    ptr_int = int(ptr)
                    torch.cuda.current_device()
                    err = int(cudart.cudaHostRegister(ctypes.c_void_p(ptr_int), ctypes.c_size_t(alloc_bytes), 0))
                    if err == 0:
                        owner = _WinPinnedOwner(k32, cudart, ptr_int, alloc_bytes, registered=True)
                        arr = np.asarray(owner)
                        return torch.from_numpy(arr)[:need]
                    k32.VirtualFree(ctypes.c_void_p(ptr_int), ctypes.c_size_t(0), _WIN_MEM_RELEASE)
                    if not _EXACT_PIN_WARNED:
                        _EXACT_PIN_WARNED = True
                        warnings.warn(
                            f"Windows cudaHostRegister failed (err={err}) for {alloc_bytes} bytes; falling back to torch pin_memory.",
                            RuntimeWarning,
                        )
    return _empty_pinned(need, torch.uint8, pin_memory)


def _empty_pinned(shape, dtype: torch.dtype, pin_memory: bool) -> torch.Tensor:
    """``torch.empty`` that falls back to normal RAM when the system refuses more pinned memory (WSL allows about half)."""
    if pin_memory:
        try:
            return torch.empty(shape, dtype=dtype, device="cpu", pin_memory=True)
        except RuntimeError as exc:
            if "memory" not in str(exc).lower():
                raise
    return torch.empty(shape, dtype=dtype, device="cpu")


def alloc_exact_pinned(shape, dtype: torch.dtype, pin_memory: bool = True, *, populate: bool = False) -> torch.Tensor:
    """Allocate a pinned CPU tensor avoiding PyTorch's power-of-2 pinned-RAM over-allocation (>= 16 MiB)."""
    numel = math.prod(shape) if shape else 1
    if numel <= 0:
        return torch.empty(shape, dtype=dtype, device="cpu", pin_memory=False)
    nbytes = numel * torch.empty((), dtype=dtype).element_size()
    if (
        pin_memory
        and nbytes >= _EXACT_PIN_MIN_BYTES
        and (sys.platform == "linux" or os.name == "nt")
        and torch.cuda.is_available()
    ):
        u8 = _alloc_exact_pinned_u8(nbytes, pin_memory=True, populate=populate)
        return u8.view(dtype).reshape(shape)
    return _empty_pinned(shape, dtype, pin_memory)

_DIRECT_POOL: ThreadPoolExecutor | None = None
_DIRECT_POOL_LOCK = threading.Lock()


def _get_direct_pool() -> ThreadPoolExecutor:
    global _DIRECT_POOL
    if _DIRECT_POOL is None:
        with _DIRECT_POOL_LOCK:
            if _DIRECT_POOL is None:
                _DIRECT_POOL = ThreadPoolExecutor(max_workers=_DIRECT_THREADS, thread_name_prefix="magi2_odirect")
    return _DIRECT_POOL


def _run_direct_jobs(jobs) -> None:
    if len(jobs) == 1:
        jobs[0]()
    elif jobs:
        pool = _get_direct_pool()
        futures = []
        try:
            for job in jobs:
                futures.append(pool.submit(job))
            for future in futures:
                future.result()
        except BaseException:
            # Keep the destination alive until every writer has exited.
            wait(futures)
            raise


class AlignedPinnedBuffer:
    """Reusable 4096-byte-aligned pinned CPU buffer for zero-copy ``O_DIRECT`` -> CUDA DMA."""

    def __init__(self, initial_bytes: int = 0, pin_memory: bool | None = None) -> None:
        self._pin = torch.cuda.is_available() if pin_memory is None else bool(pin_memory)
        self._raw: torch.Tensor | None = None
        self.aligned: torch.Tensor | None = None
        self.capacity = 0
        if initial_bytes > 0:
            self.ensure(initial_bytes)

    def ensure(self, nbytes: int) -> torch.Tensor:
        need = (int(nbytes) + _ALIGN - 1) & ~(_ALIGN - 1)
        if self.aligned is not None and self.capacity >= need:
            return self.aligned
        if self._pin and (sys.platform == "linux" or os.name == "nt") and need >= _EXACT_PIN_MIN_BYTES:
            raw = _alloc_exact_pinned_u8(need, pin_memory=True)
            if raw.data_ptr() % _ALIGN == 0:
                self._raw = raw
                self.aligned = raw[:need]
                self.capacity = need
                return self.aligned
        raw = _empty_pinned(need + _ALIGN, torch.uint8, self._pin)
        pad = (_ALIGN - (raw.data_ptr() % _ALIGN)) % _ALIGN
        self._raw = raw
        self.aligned = raw[pad : pad + need]
        self.capacity = need
        return self.aligned

    def release(self) -> None:
        self.aligned = None
        self._raw = None
        self.capacity = 0


class DirectFile:
    """A file read without the page cache of the system, by several threads at once. Offsets, sizes and the memory must
    be aligned to 4096 bytes. ``OSError`` where the system or the disk cannot do it."""

    def __init__(self, path: Path) -> None:
        self.path = str(path)
        self._fd = -1
        self._k32 = None
        if hasattr(os, "O_DIRECT") and hasattr(os, "preadv"):
            self._fd = os.open(self.path, os.O_RDONLY | os.O_DIRECT)
            return
        self._k32 = _load_win_kernel32()
        if self._k32 is None:
            raise OSError("no direct reads on this system")
        # Windows runs the reads on one handle one after the other, so every thread has its own.
        self._own = threading.local()
        self._handles: list[int] = []
        self._lock = threading.Lock()
        self._handle()

    def _handle(self) -> int:
        h = getattr(self._own, "handle", None)
        if h is None:
            h = self._k32.CreateFileW(self.path, _WIN_GENERIC_READ, _WIN_FILE_SHARE_READ | _WIN_FILE_SHARE_WRITE, None,
                                      _WIN_OPEN_EXISTING, _WIN_FILE_FLAG_NO_BUFFERING | _WIN_FILE_FLAG_RANDOM_ACCESS, None)
            if not h or h == _WIN_INVALID_HANDLE:
                raise OSError(f"CreateFileW(FILE_FLAG_NO_BUFFERING) failed for {self.path}")
            self._own.handle = h
            with self._lock:
                self._handles.append(h)
        return h

    def read_into(self, view: memoryview, offset: int) -> int:
        """Fill ``view`` from ``offset``. Returns the bytes read, fewer only at the end of the file."""
        if self._k32 is None:
            return os.preadv(self._fd, [view], offset)
        h, got = ctypes.c_void_p(self._handle()), ctypes.c_uint32(0)
        into = ctypes.addressof(ctypes.c_char.from_buffer(view))
        if not self._k32.SetFilePointerEx(h, ctypes.c_int64(offset), None, 0) or not self._k32.ReadFile(
                h, ctypes.c_void_p(into), ctypes.c_uint32(len(view)), ctypes.byref(got), None):
            raise OSError(f"ReadFile failed in {self.path} at {offset}: error {ctypes.get_last_error()}")
        return got.value

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
        if self._k32 is not None:
            with self._lock:
                for h in self._handles:
                    self._k32.CloseHandle(ctypes.c_void_p(h))
                self._handles.clear()


class _SingleSafetensors:
    def __init__(self, path: Path, direct_io: bool = True, *, direct_read: DirectRead | None = None) -> None:
        self.path = path
        self._direct_read = direct_read
        self._fd = os.open(str(self.path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
        self._direct_fd = -1
        self._win_direct = False
        self._win_k32 = None
        self._win_tls = threading.local()
        self._win_handles: list[int] = []
        self._win_lock = threading.Lock()
        self._file_size = os.fstat(self._fd).st_size
        self._io_lock = threading.Lock()
        self._mm: mmap.mmap | None = None
        try:
            length_bytes = self._pread_bytes(0, 8)
            if len(length_bytes) != 8:
                raise RuntimeError(f"Invalid safetensors header in {self.path}")
            header_len = struct.unpack("<Q", length_bytes)[0]
            header_bytes = self._pread_bytes(8, header_len)
            raw_header = json.loads(header_bytes)
            try:
                if hasattr(mmap, "MAP_PRIVATE") and hasattr(mmap, "PROT_READ"):
                    self._mm = mmap.mmap(self._fd, 0, flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ)
                else:
                    self._mm = mmap.mmap(self._fd, 0, access=mmap.ACCESS_READ)
            except OSError:
                self._mm = None
            if direct_io and hasattr(os, "O_DIRECT") and hasattr(os, "preadv"):
                try:
                    self._direct_fd = os.open(str(self.path), os.O_RDONLY | os.O_DIRECT)
                except OSError:
                    self._direct_fd = -1
            elif direct_io and self._file_size > 0:
                k32 = _load_win_kernel32()
                if k32 is not None:
                    h_probe = self._open_win_handle(k32)
                    if h_probe is not None:
                        self._win_k32 = k32
                        self._win_direct = True
                        self._win_tls.handle = h_probe
                        with self._win_lock:
                            self._win_handles.append(h_probe)
        except Exception:
            self._close_win_handles()
            if self._direct_fd >= 0:
                os.close(self._direct_fd)
                self._direct_fd = -1
            if self._mm is not None:
                self._mm.close()
                self._mm = None
            os.close(self._fd)
            raise
        self.data_start = 8 + header_len
        self.metadata: dict[str, str] = raw_header.pop("__metadata__", {}) or {}
        self.header: dict[str, dict] = raw_header

    def _open_win_handle(self, k32) -> int | None:
        h = k32.CreateFileW(
            str(self.path),
            _WIN_GENERIC_READ,
            _WIN_FILE_SHARE_READ | _WIN_FILE_SHARE_WRITE,
            None,
            _WIN_OPEN_EXISTING,
            _WIN_FILE_FLAG_NO_BUFFERING | _WIN_FILE_FLAG_RANDOM_ACCESS,
            None,
        )
        if not h or h == _WIN_INVALID_HANDLE:
            return None
        return int(h)

    def _get_win_direct_handle(self) -> int:
        h = getattr(self._win_tls, "handle", None)
        if h is not None:
            return h
        h_new = self._open_win_handle(self._win_k32)
        if h_new is None:
            raise OSError(f"CreateFileW(FILE_FLAG_NO_BUFFERING) failed for {self.path}")
        self._win_tls.handle = h_new
        with self._win_lock:
            self._win_handles.append(h_new)
        return h_new

    def _close_win_handles(self) -> None:
        k32 = self._win_k32
        with self._win_lock:
            handles = list(self._win_handles)
            self._win_handles.clear()
        if k32 is not None:
            for h in handles:
                try:
                    k32.CloseHandle(ctypes.c_void_p(h))
                except Exception:
                    pass
        self._win_direct = False
        self._win_tls = threading.local()

    @property
    def has_direct_io(self) -> bool:
        return self._direct_fd >= 0 or self._win_direct

    def close(self) -> None:
        self._close_win_handles()
        if self._direct_fd >= 0:
            os.close(self._direct_fd)
            self._direct_fd = -1
        if self._mm is not None:
            self._mm.close()
            self._mm = None
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def _pread_bytes(self, offset: int, nbytes: int) -> bytes:
        if nbytes == 0:
            return b""
        chunks: list[bytes] = []
        remaining = nbytes
        pos = offset
        has_pread = hasattr(os, "pread")
        while remaining > 0:
            size = min(remaining, 64 << 20)
            if has_pread:
                chunk = os.pread(self._fd, size, pos)
            else:
                with self._io_lock:
                    os.lseek(self._fd, pos, os.SEEK_SET)
                    chunk = os.read(self._fd, size)
            if not chunk:
                raise RuntimeError(f"Unexpected EOF reading {self.path} at {pos}")
            chunks.append(chunk)
            pos += len(chunk)
            remaining -= len(chunk)
        return chunks[0] if len(chunks) == 1 else b"".join(chunks)

    def _read_into_cpu(self, offset: int, nbytes: int, dst_u8: torch.Tensor) -> None:
        mv = memoryview(dst_u8.numpy())
        done = 0
        has_preadv = hasattr(os, "preadv")
        has_pread = hasattr(os, "pread")
        while done < nbytes:
            end = min(done + (64 << 20), nbytes)
            if has_preadv:
                n = os.preadv(self._fd, [mv[done:end]], offset + done)
            elif has_pread:
                chunk = os.pread(self._fd, end - done, offset + done)
                n = len(chunk)
                if n > 0:
                    mv[done : done + n] = chunk
            else:
                # Windows has no preadv. Fill the tensor without a temporary
                # bytes object. The reader owns the shared file descriptor.
                with self._io_lock, io.FileIO(self._fd, "rb", closefd=False) as raw:
                    raw.seek(offset + done)
                    n = raw.readinto(mv[done:end])
            if n <= 0:
                raise RuntimeError(f"Unexpected EOF reading {self.path} at {offset + done}")
            done += n

    def _read_direct_aligned(
        self,
        offset: int,
        nbytes: int,
        dtype: torch.dtype,
        elem_size: int,
        shape: list[int],
        aligned_buf: AlignedPinnedBuffer,
    ) -> torch.Tensor:
        out, jobs = self._prepare_direct_job(offset, nbytes, dtype, elem_size, shape, aligned_buf)
        _run_direct_jobs(jobs)
        return out()

    def _prepare_direct_job(
        self,
        offset: int,
        nbytes: int,
        dtype: torch.dtype,
        elem_size: int,
        shape: list[int],
        aligned_buf: AlignedPinnedBuffer,
    ):
        aligned_start = offset & ~(_ALIGN - 1)
        head_trim = offset - aligned_start
        raw_end = offset + nbytes
        aligned_len = (raw_end - aligned_start + _ALIGN - 1) & ~(_ALIGN - 1)
        buf_u8 = aligned_buf.ensure(aligned_len)
        mv = memoryview(buf_u8.numpy())[:aligned_len]
        buf_ptr = buf_u8.data_ptr()
        dfd = self._direct_fd
        use_win = self._win_direct
        k32 = self._win_k32
        fsize = self._file_size

        jobs = []
        pos = 0
        while pos < aligned_len:
            end = min(pos + _DIRECT_CHUNK, aligned_len)
            s, e = pos, end

            if use_win:
                def _worker(s=s, e=e, aligned_start=aligned_start, fsize=fsize, buf_ptr=buf_ptr, k32=k32) -> None:
                    file_off = aligned_start + s
                    want = e - s
                    if file_off >= fsize:
                        return
                    max_valid = min(want, fsize - file_off)
                    h = self._get_win_direct_handle()
                    if not k32.SetFilePointerEx(ctypes.c_void_p(h), ctypes.c_int64(file_off), None, 0):
                        raise OSError(f"SetFilePointerEx failed in {self.path} at {file_off}")
                    nread = ctypes.c_uint32(0)
                    ok = k32.ReadFile(
                        ctypes.c_void_p(h),
                        ctypes.c_void_p(buf_ptr + s),
                        ctypes.c_uint32(want),
                        ctypes.byref(nread),
                        None,
                    )
                    if not ok or nread.value < max_valid:
                        raise RuntimeError(
                            f"Short FILE_FLAG_NO_BUFFERING read in {self.path} at {file_off}: "
                            f"ok={ok}, got={nread.value}, expected>={max_valid}"
                        )
            else:
                def _worker(s=s, e=e, aligned_start=aligned_start, dfd=dfd, fsize=fsize, mv=mv) -> None:
                    file_off = aligned_start + s
                    want = e - s
                    if file_off >= fsize:
                        return
                    max_valid = min(want, fsize - file_off)
                    n = os.preadv(dfd, [mv[s:e]], file_off)
                    if n < max_valid:
                        raise RuntimeError(f"Short O_DIRECT read in {self.path} at {file_off}: got {n}, expected >= {max_valid}")

            # Let the native worker handle the padded tail crossing EOF.
            if self._direct_read is not None and aligned_start + e <= fsize:
                def _routed(offset=aligned_start + s, dst=mv[s:e], fallback=_worker) -> None:
                    n = self._direct_read(self.path, offset, dst)
                    if n is None:
                        fallback()
                    elif type(n) is not int or n != len(dst):
                        raise RuntimeError(
                            f"Invalid direct read in {self.path} at {offset}: got {n!r}, expected {len(dst)}"
                        )

                jobs.append(_routed)
            else:
                jobs.append(_worker)
            pos = end

        def _finalize() -> torch.Tensor:
            view_u8 = buf_u8[head_trim : head_trim + nbytes]
            if view_u8.data_ptr() % elem_size == 0:
                return view_u8.view(dtype).reshape(shape)
            out = torch.empty(shape, dtype=dtype, pin_memory=aligned_buf._pin)
            out.view(-1).view(torch.uint8)[:nbytes].copy_(view_u8)
            return out

        return _finalize, jobs

    def _read_region(
        self,
        offset: int,
        nbytes: int,
        dtype: torch.dtype,
        elem_size: int,
        shape: list[int],
        device: torch.device | str,
        out: torch.Tensor | None = None,
    ) -> torch.Tensor:
        if nbytes == 0:
            return out if out is not None else torch.empty(shape, dtype=dtype, device=device)

        is_cpu = str(device) == "cpu"
        if out is not None:
            if self._mm is not None:
                count = nbytes // elem_size
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    src = torch.frombuffer(self._mm, dtype=dtype, count=count, offset=offset).reshape(shape)
                out.copy_(src)
                return out
            out_u8 = out.view(-1).view(torch.uint8)[:nbytes]
            self._read_into_cpu(offset, nbytes, out_u8)
            return out

        if self._mm is not None:
            count = nbytes // elem_size
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                t = torch.frombuffer(self._mm, dtype=dtype, count=count, offset=offset).reshape(shape)
            return t if is_cpu else t.to(device)

        raw = torch.empty(nbytes, dtype=torch.uint8)
        self._read_into_cpu(offset, nbytes, raw)
        t = raw.view(dtype).reshape(shape)
        return t if is_cpu else t.to(device)

    def read_tensor(self, name: str, device: torch.device | str = "cpu") -> torch.Tensor:
        info = self.header[name]
        dtype, elem_size = _DTYPE_MAP[info["dtype"]]
        begin, end = info["data_offsets"]
        return self._read_region(
            self.data_start + begin, end - begin, dtype, elem_size, list(info["shape"]), device
        )

    def read_tensor_direct(self, name: str, aligned_buf: AlignedPinnedBuffer | None = None) -> torch.Tensor:
        info = self.header[name]
        dtype, elem_size = _DTYPE_MAP[info["dtype"]]
        begin, end = info["data_offsets"]
        nbytes = end - begin
        shape = list(info["shape"])
        if self.has_direct_io and nbytes >= _DIRECT_MIN_BYTES:
            buf = aligned_buf if aligned_buf is not None else AlignedPinnedBuffer(pin_memory=False)
            return self._read_direct_aligned(self.data_start + begin, nbytes, dtype, elem_size, shape, buf)
        return self._read_region(self.data_start + begin, nbytes, dtype, elem_size, shape, "cpu")

    def read_slice0_range(
        self,
        name: str,
        start: int,
        end: int,
        device: torch.device | str = "cpu",
        out: torch.Tensor | None = None,
    ) -> torch.Tensor:
        info = self.header[name]
        dtype, elem_size = _DTYPE_MAP[info["dtype"]]
        shape = list(info["shape"])
        if start < 0 or end < start or end > shape[0]:
            raise IndexError(f"Range [{start}:{end}] out of bounds for {name} shape {shape}")
        row_elems = math.prod(shape[1:]) if len(shape) > 1 else 1
        row_bytes = row_elems * elem_size
        offset = self.data_start + info["data_offsets"][0] + start * row_bytes
        nbytes = (end - start) * row_bytes
        out_shape = [end - start, *shape[1:]]
        return self._read_region(offset, nbytes, dtype, elem_size, out_shape, device, out=out)

    def read_slice0_range_direct(
        self,
        name: str,
        start: int,
        end: int,
        aligned_buf: AlignedPinnedBuffer,
    ) -> torch.Tensor:
        return self.read_slice0_batch_direct([(name, start, end, aligned_buf)])[0]

    def read_slice0_batch_direct(
        self,
        requests: list[tuple[str, int, int, AlignedPinnedBuffer]],
    ) -> list[torch.Tensor]:
        """Submit all aligned O_DIRECT chunks across multiple slices in ONE thread-pool batch."""
        jobs = []
        finalizers: list = [None] * len(requests)
        for idx, (name, start, end, aligned_buf) in enumerate(requests):
            info = self.header[name]
            dtype, elem_size = _DTYPE_MAP[info["dtype"]]
            shape = list(info["shape"])
            if start < 0 or end < start or end > shape[0]:
                raise IndexError(f"Range [{start}:{end}] out of bounds for {name} shape {shape}")
            row_elems = math.prod(shape[1:]) if len(shape) > 1 else 1
            row_bytes = row_elems * elem_size
            offset = self.data_start + info["data_offsets"][0] + start * row_bytes
            nbytes = (end - start) * row_bytes
            out_shape = [end - start, *shape[1:]]
            if self.has_direct_io and nbytes >= _DIRECT_BATCH_MIN_BYTES:
                fin, req_jobs = self._prepare_direct_job(offset, nbytes, dtype, elem_size, out_shape, aligned_buf)
                finalizers[idx] = fin
                jobs.extend(req_jobs)
            else:
                def _small(offset=offset, nbytes=nbytes, dtype=dtype, elem_size=elem_size, out_shape=out_shape, aligned_buf=aligned_buf):
                    dst_u8 = aligned_buf.ensure(nbytes)[:nbytes]
                    if dst_u8.data_ptr() % elem_size == 0:
                        dst = dst_u8.view(dtype).reshape(out_shape)
                        return self._read_region(offset, nbytes, dtype, elem_size, out_shape, "cpu", out=dst)
                    return self._read_region(offset, nbytes, dtype, elem_size, out_shape, "cpu")
                finalizers[idx] = _small

        _run_direct_jobs(jobs)

        return [fin() for fin in finalizers]

    def read_slice0(self, name: str, idx: int, device: torch.device | str = "cpu") -> torch.Tensor:
        t = self.read_slice0_range(name, idx, idx + 1, device=device)
        return t[0]


class PreadSafetensors:
    """Unified zero-copy reader for either a single ``.safetensors`` file or a sharded directory.

    Optional direct_read(path, offset, dst) can serve aligned chunks from
    another drive. Offsets are absolute bytes in the individual shard.
    Return None for the normal read, or fill dst synchronously with exactly
    the original bytes and return len(dst). Never retain dst. The callback
    runs concurrently on the existing I/O pool and must be thread-safe.
    Buffered reads and alignment padding beyond EOF use the original path.
    """

    def __init__(self, path: str | Path, direct_io: bool = True, *, direct_read: DirectRead | None = None) -> None:
        self.path = Path(path)
        self.direct_io = bool(direct_io)
        self._direct_read = direct_read
        self._shards: dict[str, _SingleSafetensors] = {}
        self._weight_map: dict[str, str] = {}
        self._keys: list[str] = []
        self._header_cache: dict[str, dict] = {}
        self._single: _SingleSafetensors | None = None
        self._is_sharded = False
        self.metadata: dict[str, str] = {}
        self._open_lock = threading.Lock()

        index_path: Path | None = None
        if self.path.is_dir():
            cand = self.path / "model.safetensors.index.json"
            if not cand.is_file():
                raise FileNotFoundError(f"No model.safetensors.index.json in directory: {self.path}")
            index_path = cand
        elif self.path.name.endswith(".index.json"):
            index_path = self.path

        if index_path is not None:
            self._is_sharded = True
            self._shard_dir = index_path.parent
            index_data = json.loads(index_path.read_text(encoding="utf-8"))
            self.metadata = index_data.get("metadata", {}) or {}
            wmap = index_data.get("weight_map")
            if not isinstance(wmap, dict) or not wmap:
                raise RuntimeError(f"Invalid weight_map in {index_path}")
            self._weight_map = wmap
            self._keys = list(wmap.keys())
        else:
            self._single = _SingleSafetensors(self.path, direct_io=self.direct_io, direct_read=direct_read)
            self.metadata = self._single.metadata
            self._header_cache = self._single.header
            self._keys = list(self._single.header.keys())
            self.data_start = self._single.data_start
            self.header = self._single.header

    @property
    def has_direct_io(self) -> bool:
        if not self._is_sharded:
            return self._single is not None and self._single.has_direct_io
        if not self.direct_io:
            return False
        return (hasattr(os, "O_DIRECT") and hasattr(os, "preadv")) or (_load_win_kernel32() is not None)

    def _get_shard(self, name: str) -> _SingleSafetensors:
        if not self._is_sharded:
            assert self._single is not None
            return self._single
        fname = self._weight_map[name]
        shard = self._shards.get(fname)
        if shard is None:
            with self._open_lock:
                shard = self._shards.get(fname)
                if shard is None:
                    shard = _SingleSafetensors(
                        self._shard_dir / fname, direct_io=self.direct_io, direct_read=self._direct_read
                    )
                    self._shards[fname] = shard
        return shard

    def close(self) -> None:
        if self._single is not None:
            self._single.close()
            self._single = None
        with self._open_lock:
            for shard in self._shards.values():
                shard.close()
            self._shards.clear()

    def __enter__(self) -> "PreadSafetensors":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def keys(self) -> list[str]:
        return list(self._keys)

    def __contains__(self, key: str) -> bool:
        if self._is_sharded:
            return key in self._weight_map
        return key in self._header_cache

    def tensor_info(self, name: str) -> dict:
        if not self._is_sharded:
            return self._header_cache[name]
        return self._get_shard(name).header[name]

    def read_tensor(self, name: str, device: torch.device | str = "cpu") -> torch.Tensor:
        return self._get_shard(name).read_tensor(name, device)

    def read_tensor_direct(self, name: str, aligned_buf: AlignedPinnedBuffer | None = None) -> torch.Tensor:
        """Read full tensor via 8-thread O_DIRECT (bypasses OS page cache) when available."""
        return self._get_shard(name).read_tensor_direct(name, aligned_buf=aligned_buf)

    def read_tensor_owned(self, name: str) -> torch.Tensor:
        """Pageable CPU storage that survives close(), including for small or mmap-only shards."""
        shard = self._get_shard(name)
        begin, end = shard.header[name]["data_offsets"]
        if shard.has_direct_io and end - begin >= _DIRECT_MIN_BYTES:
            # No caller-supplied scratch buffer: the direct read allocates its own storage.
            return shard.read_tensor_direct(name)
        return shard.read_tensor(name, "cpu").clone()

    def read_slice0_range(
        self,
        name: str,
        start: int,
        end: int,
        device: torch.device | str = "cpu",
        out: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Read contiguous dim-0 slice ``tensor[start:end]`` directly into optional ``out`` buffer."""
        return self._get_shard(name).read_slice0_range(name, start, end, device=device, out=out)

    def read_slice0_range_direct(
        self,
        name: str,
        start: int,
        end: int,
        aligned_buf: AlignedPinnedBuffer,
    ) -> torch.Tensor:
        """Zero-copy 12-thread O_DIRECT read of ``tensor[start:end]`` into a reusable aligned pinned buffer."""
        return self._get_shard(name).read_slice0_range_direct(name, start, end, aligned_buf)

    def read_slice0_batch_direct(
        self,
        requests: list[tuple[str, int, int, AlignedPinnedBuffer]],
    ) -> list[torch.Tensor]:
        """Batch-read multiple ``tensor[start:end]`` slices in ONE O_DIRECT thread-pool submission."""
        if not self._is_sharded:
            assert self._single is not None
            return self._single.read_slice0_batch_direct(requests)
        # Group by shard so each shard issues a single O_DIRECT pool batch (preserving original order)
        by_shard: dict[_SingleSafetensors, list[tuple[int, tuple[str, int, int, AlignedPinnedBuffer]]]] = {}
        for i, req in enumerate(requests):
            shard = self._get_shard(req[0])
            by_shard.setdefault(shard, []).append((i, req))
        results: list[torch.Tensor | None] = [None] * len(requests)
        for shard, items in by_shard.items():
            sub_res = shard.read_slice0_batch_direct([r for _, r in items])
            for (orig_i, _), t in zip(items, sub_res):
                results[orig_i] = t
        return [r for r in results if r is not None]

    def read_slice0(self, name: str, idx: int, device: torch.device | str = "cpu") -> torch.Tensor:
        """Read ``tensor[idx]`` directly without loading the full dim-0 bank."""
        return self._get_shard(name).read_slice0(name, idx, device)

    def read_quant_marker(self, prefix: str) -> dict | None:
        key = f"{prefix}.comfy_quant"
        if key not in self:
            return None
        return json.loads(bytes(self.read_tensor(key, "cpu").tolist()))
