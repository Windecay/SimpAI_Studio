"""Brings the expert weights to the card a few heads ahead of the computation.

One thread fills pinned buffers (from RAM or from the SSD) and starts the copy to the card, while the card still
computes earlier heads. Every slot has its own pinned buffers and its own buffers on the card, so nothing is
allocated during a step.
"""

from __future__ import annotations

import queue
import threading
from typing import Callable

import torch
from torch import Tensor

from .pread_safetensors import AlignedPinnedBuffer

Source = list[tuple[str, tuple[int, ...], torch.dtype]]  # name, shape and type of each tensor of a head


class _Slot:
    def __init__(self, sizes: dict[str, int], device: torch.device) -> None:
        self.host = {name: AlignedPinnedBuffer() for name in sizes}
        self.card = {name: torch.empty(size, dtype=torch.uint8, device=device) for name, size in sizes.items()}
        self.copied = torch.cuda.Event()
        self.used = torch.cuda.Event()
        self.copying = False


class HeadStream:
    """``start(tasks)``, then ``get(task)`` in the same order, and ``done()`` after the last use of what it gave."""

    def __init__(
        self,
        device: torch.device,
        copy_stream: torch.cuda.Stream,
        describe: Callable[[tuple[int, int]], Source],
        fill: Callable[[tuple[int, int], dict[str, AlignedPinnedBuffer]], dict[str, Tensor]],
        slots: int = 4,
    ) -> None:
        self.device, self.copy_stream = device, copy_stream
        self.describe, self.fill = describe, fill
        self.count = max(2, int(slots))
        self._sizes: dict[str, int] = {}
        self._slots: list[_Slot] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._held: _Slot | None = None

    @property
    def active(self) -> bool:
        return self._thread is not None

    def start(self, tasks: list[tuple[int, int]]) -> None:
        self.stop()
        if not tasks:
            return
        sizes = dict(self._sizes)
        for task in tasks:
            for name, shape, dtype in self.describe(task):
                n = torch.Size(shape).numel() * torch.empty(0, dtype=dtype).element_size()
                sizes[name] = max(sizes.get(name, 0), n)
        if sizes != self._sizes or not self._slots:
            torch.cuda.synchronize(self.device)
            self._slots.clear()
            self._sizes = sizes
            self._slots = [_Slot(sizes, self.device) for _ in range(self.count)]
        self._stop.clear()
        self._free: queue.Queue = queue.Queue()
        self._ready: queue.Queue = queue.Queue()
        for slot in self._slots:
            self._free.put(slot)
        self._thread = threading.Thread(target=self._run, args=(list(tasks),), name="magi2-heads", daemon=True)
        self._thread.start()

    @torch.inference_mode()
    def _run(self, tasks: list[tuple[int, int]]) -> None:
        try:
            for task in tasks:
                slot = self._free.get()
                if slot is None or self._stop.is_set():
                    return
                if slot.copying:
                    slot.copied.synchronize()  # the pinned buffers are free again
                host = self.fill(task, slot.host)
                card = {}
                with torch.cuda.stream(self.copy_stream):
                    self.copy_stream.wait_event(slot.used)  # the card no longer reads the old weights of this slot
                    for name, src in host.items():
                        dst = slot.card[name][: src.numel() * src.element_size()].view(src.dtype).view(src.shape)
                        dst.copy_(src, non_blocking=True)
                        card[name] = dst
                slot.copied.record(self.copy_stream)
                slot.copying = True
                self._ready.put((task, slot, card))
        except BaseException as exc:  # handed to the thread that computes
            self._ready.put((None, None, exc))

    def get(self, task: tuple[int, int]) -> dict[str, Tensor]:
        self.done()
        got, slot, card = self._ready.get()
        if got != task:
            self.stop()
            if isinstance(card, BaseException):
                raise card
            raise RuntimeError(f"MAGI-2 weights arrived out of order: wanted {task}, got {got}")
        torch.cuda.current_stream(self.device).wait_event(slot.copied)
        self._held = slot
        return card

    def done(self) -> None:
        """The work that reads the last head is queued on the card: its slot may be filled after that work."""
        if self._held is not None:
            self._held.used.record(torch.cuda.current_stream(self.device))
            self._free.put(self._held)
            self._held = None

    def stop(self) -> None:
        if self._thread is not None:
            self.done()
            self._stop.set()
            self._free.put(None)
            self._thread.join()
            self._thread = None

    def close(self) -> None:
        self.stop()
        if self._slots:
            torch.cuda.synchronize(self.device)
        self._slots.clear()
        self._sizes = {}
