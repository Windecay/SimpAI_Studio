import atexit
from collections import deque
from datetime import datetime
import io
import os
import logging
import sys
import threading
import time

logs = None
stdout_interceptor = None
stderr_interceptor = None
log_file = None
_logs_lock = threading.RLock()
_log_sequence = 0


def _next_log_sequence():
    global _log_sequence
    _log_sequence += 1
    return _log_sequence

class MilliSecondsFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        ct = datetime.fromtimestamp(record.created)
        if datefmt:
            s = ct.strftime(datefmt)
        else:
            t = ct.strftime("%H:%M:%S")  # 分钟和秒
            s = f"{t}.{int(record.msecs):03d}"  # 添加毫秒
        return s

class _LogFileWriter:
    """One ordered, bounded disk queue shared by Studio's stdout and stderr."""

    def __init__(self, path, *, max_chars=2 * 1024 * 1024):
        self.path = os.path.abspath(path)
        self._max_chars = max_chars
        self._pending = []
        self._chars = 0
        self._dropped = 0
        self._closing = False
        self._ready = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="studio-log-writer", daemon=True)
        self._thread.start()

    def enqueue(self, text):
        if not text:
            return
        with self._ready:
            if self._closing:
                return
            if self._chars + len(text) > self._max_chars or len(self._pending) >= 4096:
                self._dropped += 1
            else:
                self._pending.append(text)
                self._chars += len(text)
            self._ready.notify()

    def _append(self, text):
        # ComfyD also appends to this file. Do not retain a stale file position.
        with open(self.path, "a", encoding="utf-8", errors="backslashreplace") as stream:
            stream.write(text)

    def _run(self):
        failed = 0
        elapsed = 0.0
        while True:
            with self._ready:
                self._ready.wait_for(lambda: self._pending or self._dropped or self._closing)
                if self._closing and not self._pending and not self._dropped:
                    return
                # Coalesce print fragments and bursts without holding a producer
                # lock while opening, writing, or closing a slow volume.
                self._ready.wait_for(lambda: self._closing or self._chars >= 65536, timeout=0.05)
                batch, dropped = self._pending, self._dropped
                self._pending, self._chars, self._dropped = [], 0, 0
            # Report on the next real batch, never queue diagnostics recursively
            # on a volume that is still stalling or unavailable.
            notices = ""
            if elapsed >= 1:
                notices += f"\n[Studio log] slow file append: {elapsed:.3f}s\n"
            if dropped or failed:
                notices += f"\n[Studio log] omitted writes: queue full={dropped}, disk error={failed}\n"
            try:
                started = time.monotonic()
                self._append(notices + "".join(batch))
                failed = 0
            except OSError:
                failed += len(batch) + dropped
            elapsed = time.monotonic() - started

    def close(self, timeout=1.0):
        with self._ready:
            self._closing = True
            self._ready.notify()
        self._thread.join(timeout=timeout)


class LogInterceptor(io.TextIOWrapper):
    def __init__(self, stream, file_writer, *args, **kwargs):
        buffer = stream.buffer
        super().__init__(buffer, *args, **kwargs, encoding="utf-8", errors="backslashreplace", line_buffering=stream.line_buffering)
        self._lock = threading.Lock()
        self._flush_callbacks = []
        self._logs_since_flush = []
        self._file_writer = file_writer
        self.log_file = file_writer.path

    def write(self, data):
        with self._lock:
            with _logs_lock:
                entry = {"i": _next_log_sequence(), "t": datetime.now().isoformat(), "m": data}
                if self._flush_callbacks:
                    self._logs_since_flush.append(entry)

                # Simple handling for cr to overwrite the last output if it isnt a full line
                # else logs just get full of progress messages
                if logs is not None:
                    if isinstance(data, str) and data.startswith("\r") and logs and not logs[-1]["m"].endswith("\n"):
                        logs.pop()
                    logs.append(entry)

                self._file_writer.enqueue(data)

        try:
            super().write(data)
            super().flush()
        except (OSError, UnicodeEncodeError, ValueError):
            try:
                if isinstance(data, str):
                    self.buffer.write(data.encode("utf-8", errors="backslashreplace"))
                else:
                    self.buffer.write(str(data).encode("utf-8", errors="backslashreplace"))
                self.buffer.flush()
            except Exception:
                pass

    def flush(self):
        # logging.StreamHandler flushes after every record. Disk draining must
        # stay independent of this call, even for explicit print(..., flush=True).
        super().flush()
        for cb in self._flush_callbacks:
            cb(self._logs_since_flush)
            self._logs_since_flush = []

    def on_flush(self, callback):
        self._flush_callbacks.append(callback)

def get_log_file():
    global log_file
    if log_file is None:
        now_string = datetime.now().strftime("%Y%m%d%H%M%S")
        log_file = os.path.join("logs", f'app_simpleai_{now_string}.log')
        dirs_log = os.path.dirname(log_file)
        if not os.path.exists(dirs_log):
            os.makedirs(dirs_log)
    return log_file

def get_logs():
    return logs


def get_log_snapshot():
    """Return a stable copy for read-only consumers such as the WebUI."""
    with _logs_lock:
        return [dict(entry) if isinstance(entry, dict) else {"t": "", "m": str(entry)} for entry in (logs or ())]

def on_flush(callback):
    if stdout_interceptor is not None:
        stdout_interceptor.on_flush(callback)
    if stderr_interceptor is not None:
        stderr_interceptor.on_flush(callback)

def setup_logger(log_level: str = 'INFO', capacity: int = 300):
    global logs
    if logs is not None:
        return

    # Override output streams and log to buffer
    logs = deque(maxlen=capacity)
    
    log_file = get_log_file()

    global stdout_interceptor
    global stderr_interceptor
    file_writer = _LogFileWriter(log_file)
    atexit.register(file_writer.close)
    stdout_interceptor = sys.stdout = LogInterceptor(sys.stdout, file_writer)
    stderr_interceptor = sys.stderr = LogInterceptor(sys.stderr, file_writer)

    # Setup default global logger
    logger = logging.getLogger()
    logger.setLevel(log_level)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(MilliSecondsFormatter("%(asctime)s [SimpAI-%(name)s] %(message)s"))
    logger.addHandler(stream_handler)

    #file_handler = logging.FileHandler(log_file, mode="a")
    #file_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s", datefmt="%d-%H:%M:%S"))
    #logger.addHandler(file_handler)

def format_name(name):
    return name.split('.')[-1:][0]

def now_string():
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]

