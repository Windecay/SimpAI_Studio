"""Private, in-memory telemetry for the standalone Agent web page."""
from collections import deque
from contextlib import closing, contextmanager, suppress
import csv
import math
import os
import subprocess
import threading
import time
import weakref

from modules.standalone_metrics import TurnMetrics, clean
from modules.standalone_resource_diagnostics import Window, report


def _read(fn, *args):
    # A driver may expose a GPU but not its individual sensors (notably on WSL).
    try:
        return fn(*args)
    except Exception:
        return None


def _number(value):
    with suppress(TypeError, ValueError, OverflowError):
        value = float(value)
        if math.isfinite(value) and 0 <= value < 2**32 - 1:
            return round(value, 2)


def _smi():
    fields = ("index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,"
              "power.draw,power.limit,fan.speed,clocks.current.graphics")
    result = subprocess.run(["nvidia-smi", "--query-gpu=" + fields, "--format=csv,noheader,nounits"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=2, check=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    cards = []
    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
        if len(row) != 10 or not row[0].isdigit():
            continue
        cards.append(dict(index=int(row[0]), name=row[1][:120], **dict(zip(
            ("used", "total", "load", "temp", "power", "limit", "fan", "clock"), map(_number, row[2:])))))
    return cards


def _devices(nv):
    cards = []
    for i in range(nv.nvmlDeviceGetCount()):
        handle = nv.nvmlDeviceGetHandleByIndex(i)

        def get(name, *args):
            return _read(getattr(nv, "nvmlDeviceGet" + name, None), handle, *args)

        def value(name, *args, divisor=1):
            reading = _number(get(name, *args))
            return round(reading / divisor, 2) if reading is not None else None

        name = get("Name")
        if isinstance(name, bytes):
            name = name.decode("utf-8", "replace")
        memory = get("MemoryInfo")
        cards.append(dict(index=i, name=str(name or "GPU")[:120],
                          used=_number(memory.used / 2**20) if memory else None,
                          total=_number(memory.total / 2**20) if memory else None,
                          load=_number(getattr(get("UtilizationRates"), "gpu", None)),
                          temp=value("Temperature", nv.NVML_TEMPERATURE_GPU),
                          power=value("PowerUsage", divisor=1000),
                          limit=value("EnforcedPowerLimit", divisor=1000), fan=value("FanSpeed"),
                          clock=value("ClockInfo", nv.NVML_CLOCK_GRAPHICS),
                          rx=value("PcieThroughput", nv.NVML_PCIE_UTIL_RX_BYTES, divisor=1024),
                          tx=value("PcieThroughput", nv.NVML_PCIE_UTIL_TX_BYTES, divisor=1024)))
    return cards


class Sampler:
    """One instance per active sampling interval; no CUDA context or model calls."""
    def __init__(self):
        self.previous = {}
        self.nv = self.ps = None
        self.primed = False
        with suppress(Exception):
            import psutil
            self.ps = psutil
        with suppress(Exception):
            import pynvml
            pynvml.nvmlInit()
            self.nv = pynvml

    def close(self):
        if self.nv:
            _read(self.nv.nvmlShutdown)

    def rates(self, key, now, counters, a, b):
        old = self.previous.pop(key, None)
        if counters is None:
            return None, None
        values = getattr(counters, a), getattr(counters, b)
        self.previous[key] = now, values
        if not old or not 0 < now - old[0] < 10:
            return None, None
        return tuple(round((v - p) / (now - old[0]) / 2**20, 3) if v >= p else None
                     for v, p in zip(values, old[1]))

    def sample(self):
        now = time.monotonic()
        data = {"at": round(time.time() * 1000), "threads": os.cpu_count()}
        ps = self.ps
        if ps:
            cpu = _read(ps.cpu_percent)
            data["cpu"] = cpu if self.primed else None
            self.primed = cpu is not None
            mem = _read(ps.virtual_memory)
            if mem:
                data.update(ram=round((mem.total - mem.available) / 2**20), capacity=round(mem.total / 2**20))
            data["read"], data["write"] = self.rates("disk", now, _read(ps.disk_io_counters),
                                                     "read_bytes", "write_bytes")
            data["down"], data["up"] = self.rates("net", now, _read(ps.net_io_counters),
                                                  "bytes_recv", "bytes_sent")
        cards = _read(_devices, self.nv) if self.nv else None
        data["gpus"] = cards if cards is not None else _read(_smi) or []
        return data


class Monitor:
    def __init__(self, context):
        self.context = context
        self.lock = threading.Lock()
        self.active = {}
        self.recent = deque(maxlen=32)
        self.chat_calls = deque(maxlen=64)
        self.windows = weakref.WeakSet()
        self.capture_tasks = False
        self.stopped = threading.Event()
        self.worker = self.hardware = None
        self.until = 0

    def _start(self):
        if not self.worker and not self.stopped.is_set():
            worker = threading.Thread(target=self._sample, name="agent-web-monitor", daemon=True)
            try:
                worker.start()
            except RuntimeError:
                return
            self.worker = worker

    def window(self, phase, prior=None):
        if not self.capture_tasks:
            return None
        window = Window(phase, prior)
        with self.lock:
            self.windows.add(window)
            if phase != "queue":
                self._start()
        return window

    def transition(self, window, phase):
        with self.lock:
            window.switch(phase)
            if phase != "queue":
                self._start()

    def measurements(self, window, *, close=False):
        with self.lock:
            if close:
                self.windows.discard(window)
            return window.snapshot()

    def decoding(self, meter):
        with self.lock:
            window = self.active[meter][2]
            if window:
                window.switch("decode")

    def inference_log(self, chat, index=1):
        with self.lock:
            matches = [data for key, data in reversed(self.chat_calls) if key == chat]
            if not chat or not 1 <= index <= len(matches):
                return None
            return matches[index-1]

    @contextmanager
    def track(self, source, cancel, meter=None, *, task=None, remote=False):
        """Borrow the chat's existing meter. Auxiliary calls never enter launcher benchmarks."""
        if meter is None:
            meter = TurnMetrics(self.context, lambda **kw: None)
            meter.begin()
        started = time.monotonic()
        chat = task.monitor_chat if task else None
        window = self.window("load") if chat and not remote else None
        with self.lock:
            self.active[meter] = source, started, window
        try:
            yield meter
        finally:
            valid_finish = meter.finish_reason in ("stop", "end_turn", "tool_calls", "length", "function_call")
            state = "done" if meter.completed and valid_finish else "failed"
            if cancel.is_set():
                state = "cancelled"
            row = dict(clean(meter.latest), source=source, state=state, at=round(time.time() * 1000),
                       duration_ms=round((time.monotonic() - started) * 1000))
            phases = report(self.measurements(window, close=True)) if window else {}
            with self.lock:
                del self.active[meter]
                self.recent.appendleft(row)
                if chat:
                    evidence = dict(inference=row, remote=remote, host_phases=phases)
                    self.chat_calls.append((chat, evidence))
                    if task.trace:
                        task.trace.performance = evidence

    def remote_analysis(self, cancel, client, messages, options):
        with self.track("aux", cancel) as meter:
            meter.admitted()
            meter.generating(False)
            with closing(client.chat(messages, **options)) as events:
                for event in events:
                    meter.observe(event)
                    yield event
            meter.finish()

    def _observe(self, hardware, started):
        with self.lock:
            self.hardware = hardware
            for window in self.windows:
                window.add(hardware, started)

    def _sample(self):
        sampler = Sampler()
        try:
            while not self.stopped.is_set():
                started = time.monotonic()
                with self.lock:
                    if started >= self.until and not any(w.phase != "queue" for w in self.windows):
                        self.worker = self.hardware = None
                        return
                hardware = _read(sampler.sample)
                self._observe(hardware, started)
                self.stopped.wait(max(.2, 1 - (time.monotonic() - started)))
        finally:
            sampler.close()

    def snapshot(self, agent):
        with agent._queue:
            state, queued = agent.state, len(agent._waiting)
        with self.lock:
            self.until = time.monotonic() + 5
            self._start()
            live = []
            for meter, (source, started, _) in self.active.items():
                row = clean(meter.latest)
                # Use actual reported token counts only. Chunk counts are not token counts.
                if row.get("output", 0) > 1 and row.get("elapsed_ms", 0) > 0 and "first_ms" in row:
                    row["average_tps"] = round(1000 * row["output"] / row["elapsed_ms"], 2)
                live.append(dict(row, source=source, duration_ms=round((time.monotonic() - started) * 1000)))
            return dict(state=state, engine=agent.engine, remote=agent.remote, context=self.context,
                        queued=queued, active=len(live), current=live[-1] if live else None,
                        recent=list(self.recent), hardware=self.hardware)
