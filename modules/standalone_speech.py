"""Keep one isolated ASR process warm for the standalone Agent."""

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from contextlib import suppress

from modules import strata_shared
from modules.gpu_task_lock import GpuTaskCancelled, exclusive_gpu_task


ROOT = Path(__file__).resolve().parents[1]
REPLY_PREFIX = b"SIMPAI-ASR "
IDLE_SECONDS = 90
REQUEST_SECONDS = 175  # Respond before the browser's 180-second deadline.


class SpeechWorkerError(RuntimeError):
    pass


class SpeechProcess:
    def __init__(self, script):
        env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        # The Agent owns the GPU lease; the child must not acquire the same slot.
        env.pop(strata_shared.ENV, None)
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-u", str(script), "--serve"],
            cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.requests = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._closed = False
        self._next_id = 0
        threading.Thread(target=self._exchange, name="agent-asr-io", daemon=True).start()

    def _exchange(self):
        with suppress(OSError), self.process.stdin as writer, self.process.stdout as reader:
            while (item := self.requests.get()) is not None:
                request, result = item
                try:
                    writer.write((json.dumps(request, ensure_ascii=True) + "\n").encode("ascii"))
                    writer.flush()
                    for line in reader:
                        if not line.startswith(REPLY_PREFIX):
                            continue
                        payload = json.loads(line[len(REPLY_PREFIX):])
                        if (not isinstance(payload, dict) or payload.get("id") != request["id"]
                                or type(payload.get("ok")) is not bool
                                or (payload["ok"] and not isinstance(payload.get("result"), dict))):
                            raise ValueError("Invalid speech worker reply.")
                        result.put(payload)
                        break
                    else:
                        raise EOFError("Speech worker exited without replying.")
                except (OSError, ValueError, EOFError) as exc:
                    result.put(SpeechWorkerError(str(exc)))
                    return

    def transcribe(self, path, language, prompt, timeout):
        result = queue.SimpleQueue()
        with self._lock:
            if self._closed:
                raise SpeechWorkerError("Speech worker is shutting down.")
            self._next_id += 1
            self.requests.put(({"id": self._next_id, "path": str(path), "language": language, "prompt": prompt}, result))
        try:
            reply = result.get(timeout=max(0, timeout))
        except queue.Empty:
            raise TimeoutError("Speech recognition timed out.") from None
        if isinstance(reply, SpeechWorkerError):
            raise reply
        return reply

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self.requests.put(None)
        # Killing the child also wakes any blocked pipe I/O, including a hung
        # native recognition call. The request lock is not needed to close it.
        with suppress(ProcessLookupError):
            self.process.kill()
        self.process.wait(timeout=3)


class StandaloneSpeech:
    def __init__(self, *, script=ROOT / "tools" / "speech_transcription_worker.py",
                 idle_seconds=IDLE_SECONDS, request_seconds=REQUEST_SECONDS):
        self._script = script
        self._idle_seconds = idle_seconds
        self._request_seconds = request_seconds
        self._serial = threading.Lock()
        self._state = threading.Lock()
        self._closed = threading.Event()
        self._worker = None
        self._idle = None
        self._active = False
        self._evict = False

    def _cancel_idle(self):
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None

    def _discard_worker(self):
        self._cancel_idle()
        if self._worker is not None:
            self._worker.close()
            self._worker = None

    def _arm_idle(self):
        def expire():
            with self._state:
                if self._idle is timer and not self._active:
                    self._discard_worker()

        timer = threading.Timer(self._idle_seconds, expire)
        timer.daemon = True
        self._idle = timer
        timer.start()

    def transcribe(self, path, language="", prompt=""):
        deadline = time.monotonic() + self._request_seconds

        def remaining():
            if self._closed.is_set():
                raise SpeechWorkerError("Speech worker is shutting down.")
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("Speech recognition timed out.")
            return left

        def cancelled():
            return self._closed.is_set() or time.monotonic() >= deadline

        # Let shutdown interrupt requests waiting behind another recording.
        while not self._serial.acquire(timeout=min(0.1, remaining())):
            pass
        try:
            try:
                with exclusive_gpu_task(cancel_check=cancelled):
                    return self._transcribe(path, language, prompt, remaining)
            except GpuTaskCancelled:
                remaining()
                raise SpeechWorkerError("Speech recognition was stopped.") from None
        finally:
            self._serial.release()

    def _transcribe(self, path, language, prompt, remaining):
        with self._state:
            remaining()
            self._cancel_idle()
            if self._worker is not None and self._worker.process.poll() is not None:
                self._discard_worker()
            if self._worker is None:
                self._worker = SpeechProcess(self._script)
            worker = self._worker
            self._active = True
            self._evict = False
        healthy = False
        try:
            reply = worker.transcribe(path, language, prompt, remaining())
            healthy = reply.get("code") != "speech_transcription_failed"
            return reply
        finally:
            with self._state:
                self._active = False
                if self._worker is worker:
                    if not healthy or self._evict or self._closed.is_set():
                        self._discard_worker()
                    else:
                        self._arm_idle()

    def release_for_generation(self):
        with self._state:
            if self._active:
                # Do not interrupt somebody's dictation. Release the model
                # before giving up the currently held GPU lease.
                self._evict = True
            else:
                self._discard_worker()

    def close(self):
        self._closed.set()
        with self._state:
            self._discard_worker()
