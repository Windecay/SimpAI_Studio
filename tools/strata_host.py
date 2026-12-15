"""One GPU reservation and at most one Strata engine per launcher."""
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener
import json
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules import strata_shared as ipc


def identity(spec):
    from modules.strata_components import weight_files
    from modules.strata_vectors import PROFILES
    stamps = []
    for filename in weight_files(spec):
        path = Path(filename).resolve(strict=True)
        stat = path.stat()
        stamps.append((os.path.normcase(str(path)), stat.st_size, stat.st_mtime_ns))
    vector = PROFILES[spec["vector"]].sha256 if spec.get("vector") else ""
    return (stamps, vector, spec["context_size"], spec["drafting"], spec.get("engine", "strata"),
            spec.get("handler"), json.dumps(spec.get("tuning", {}), sort_keys=True))


class Host:
    def __init__(self, before_first_load=None):
        self.before_first_load = before_first_load
        self.slot = threading.Lock()
        self.order = threading.Condition()
        self.waiters = []
        # Submission may precede the first load or outlive an engine unload.
        self.reviews = {}
        self.client = self.signature = self.spec = None
        self.users = set()
        self.policy = "auto"
        self.live_job = None
        self.state = "idle"
        self.stopping = threading.Event()

    def close(self):
        if self.client is not None:
            self.client.close()
        self.client = self.signature = self.spec = None
        self.users.clear()
        self.live_job = None
        self.state = "idle"

    def detach(self, owner):
        with self.slot:
            if owner in self.users:
                self.users.remove(owner)
                if not self.users:
                    self.close()

    def load(self, spec, owner):
        # Opening Studio alone must not block Web updates. Once imported the host
        # keeps Python modules in memory even after the model has been unloaded.
        if self.before_first_load and spec.get("engine", "strata") == "strata":
            self.before_first_load()
            self.before_first_load = None
        from modules.standalone_inference import create_client
        signature = identity(spec)
        if self.signature != signature:
            self.close()
            self.client = create_client(spec, snapshots=True)
            self.signature = signature
        self.spec = spec
        self.state = "loading"
        try:
            status = self.client.load()
            if not status.get("loaded"):
                raise RuntimeError("Strata failed to load.")
            self.users.add(owner)
            self.state = "loaded"
            return status
        except BaseException:
            self.close()
            raise

    def sleep(self):
        if self.client is None:
            return
        if self.spec.get("engine") == "llamacpp":
            return self.close()
        if self.policy == "unload":
            return self.close()
        if self.state == "asleep":
            return
        try:
            if self.policy == "auto":
                import psutil
                used = ((self.client.status().get("machine") or {}).get("gpu") or {}).get("used_mib")
                if isinstance(used, (float, int)) and used > 0 and psutil.virtual_memory().available < (used + 8192) * 2**20:
                    return self.close()
            if self.client.sleep()["gpu_sleep"]["state"] == "asleep":
                self.state = "asleep"
                return
        except Exception:
            pass
        self.close()

    def handle(self, conn, message, owner):
        op, spec = message["op"], message.get("spec")
        if op == "release_gpu":
            with self.order:
                expires, high_vram = self.reviews.pop(message.get("request_id"), (0, False))
            review = expires > time.monotonic()
            displaced = self.client is not None
            # A sleeping engine can still retain several GiB. Only act on a
            # matching request after Studio has actually acquired the GPU.
            if review and high_vram and self.policy == "auto":
                self.close()
            else:
                self.sleep()
            return displaced or review
        if op == "load":
            return self.load(spec, owner)
        if self.spec != spec:
            if op == "status":
                return {"loaded": False}
            if op == "unload":
                return
            raise RuntimeError("Different model selected.")
        if op == "status":
            return self.client.status()
        if op in ("sleep", "wake"):
            if self.spec.get("engine", "strata") != "strata":
                raise ValueError("Not a Strata model.")
            self.state = ipc.change_memory(self.client, op)
            return {"loaded": True, "gpu_sleep": {"state": "asleep" if self.state == "asleep" else "awake"}}
        if op == "snapshot":
            job_id = message["job_id"]
            path = ipc.snapshot_path(job_id)
            if message["restore"]:
                if self.live_job == job_id:
                    return {"live": True}
                if not path.is_file() or path.is_symlink():
                    return {}
                result = self.client.restore_session(path.name)
            else:
                result = self.client.save_session(path.name)
            self.live_job = job_id
            return result
        if op == "unload":
            return self.close()
        if op != "chat" or self.client is None:
            raise ValueError("Invalid operation.")
        payload = message["payload"]
        self.live_job = None
        self.state = "generating"
        try:
            result = self.client.chat(**payload)
            if not payload["stream"]:
                return result
            try:
                for event in result:
                    if self.stopping.is_set() or conn.poll():
                        if not self.stopping.is_set():
                            ipc.receive(conn)
                        break
                    ipc.send(conn, {"event": event})
            finally:
                result.close()
        finally:
            self.state = "loaded"

    def reserve(self, conn):
        ticket = object()
        with self.order:
            if not self.waiters and self.slot.acquire(False):
                return True
            ipc.send(conn, {"waiting": True})
            self.waiters.append(ticket)
            try:
                while not self.stopping.is_set() and not conn.poll():
                    if self.waiters[0] is ticket and self.slot.acquire(False):
                        return True
                    self.order.wait(0.1)
                return False
            finally:
                self.waiters.remove(ticket)
                self.order.notify_all()

    def serve(self, conn):
        with conn:
            try:
                first = ipc.receive(conn, 10)
                if first["op"] == "state":
                    ipc.send(conn, {"state": self.state if self.spec == first["spec"] else "idle"})
                    return
                if first["op"] == "expect_review":
                    # No slot needed: a different session may be generating.
                    # Bound abandoned requests (cancelled or never received by Studio).
                    request_id = first["request_id"]
                    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 120:
                        return
                    with self.order:
                        if len(self.reviews) >= 1024:
                            self.reviews.pop(next(iter(self.reviews)))
                        self.reviews[request_id] = (time.monotonic() + 86400, first.get("high_vram") is True)
                    ipc.send(conn, {"registered": True})
                    return
                if first["op"] != "acquire":
                    return
                if not self.reserve(conn):
                    return
                try:
                    ipc.send(conn, {"acquired": True})
                    while not self.stopping.is_set():
                        # No idle timeout: Studio may be waiting for the backend to finish.
                        if not conn.poll(1):
                            continue
                        message = ipc.receive(conn)
                        if message["op"] == "cancel":
                            continue  # the final event was already on its way
                        try:
                            result = self.handle(conn, message, first["owner"])
                        except Exception as exc:
                            from modules.standalone_chat_diagnostics import failure_cause
                            cause = failure_cause(exc)
                            ipc.send(conn, {"error": cause.get("kind", "RuntimeError"), "cause": cause})
                        else:
                            ipc.send(conn, {"done": True, "result": result})
                finally:
                    self.slot.release()
                    with self.order:
                        self.order.notify_all()
            except (EOFError, OSError, ValueError, KeyError):
                return

    def listen(self, listener):
        while not self.stopping.is_set():
            try:
                conn = listener.accept()
            except AuthenticationError:
                continue
            except OSError:
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()


def main():
    from contextlib import ExitStack
    from tools.strata_install import runtime_access

    channel = sys.stdin.readline().strip()
    if len(channel) != 64:
        raise ValueError("Missing launcher channel.")
    if os.name == "nt":
        # On Windows numpy's first native import on a worker can block while
        # the main thread is reading a redirected CRT stdin. No model or CUDA
        # library is loaded here. Strata-only environments need no numpy.
        try:
            import numpy  # noqa: F401
        except ImportError:
            pass
    with ExitStack() as stack, Listener(ipc.address(channel), family="AF_PIPE", authkey=bytes.fromhex(channel)) as listener:
        host = Host(before_first_load=lambda: stack.enter_context(runtime_access()))
        threading.Thread(target=host.listen, args=(listener,), daemon=True).start()
        print("ready", flush=True)
        for command in sys.stdin:
            if command.startswith("detach "):
                threading.Thread(target=host.detach, args=(command.strip().split()[-1],), daemon=True).start()
            elif command.strip() in ("auto", "sleep", "unload"):
                host.policy = command.strip()
            else:
                break
        host.stopping.set()
        if host.slot.acquire(timeout=2):
            host.close()


if __name__ == "__main__":
    main()
