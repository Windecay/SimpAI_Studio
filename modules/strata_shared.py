"""Private, launcher-scoped Strata transport. Only JSON crosses the named pipe."""
from contextvars import ContextVar
import hashlib
import json
from multiprocessing.connection import Client
import os
from pathlib import Path
import re
import time


ENV = "SIMPAI_STRATA_CHANNEL"
_channel = os.environ.pop(ENV, "")
_lease = ContextVar("strata_gpu_lease", default=None)


def configure(channel):
    global _channel
    _channel = channel


def enabled():
    return bool(_channel)


def group_id():
    """Public comparison tag; never expose the launcher pipe key."""
    return hashlib.sha256(("group:" + _channel.partition(":")[0]).encode()).hexdigest() if enabled() else ""


def reserve_backend():
    """Run on a worker thread. The caller keeps the connection through the whole Comfy batch."""
    lease = acquire(lambda: None)
    token = _lease.set(lease)
    try:
        return lease, release_gpu()
    except BaseException:
        lease.close()
        raise
    finally:
        _lease.reset(token)


def address(channel):
    return r"\\.\pipe\simpai-strata-" + hashlib.sha256(channel.encode()).hexdigest()


def send(conn, value):
    conn.send_bytes(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def receive(conn, timeout=330):
    if not conn.poll(timeout):
        raise TimeoutError("Strata host did not respond.")
    return json.loads(conn.recv_bytes(64 * 1024 * 1024))


def connect():
    key = _channel.partition(":")[0]
    deadline = time.monotonic() + 5
    while True:
        try:
            return Client(address(key), family="AF_PIPE", authkey=bytes.fromhex(key))
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise RuntimeError("The shared Strata host is unavailable.") from None
            time.sleep(0.05)


def acquire(check_cancelled, on_wait=None):
    if not enabled():
        return None
    conn = connect()
    try:
        send(conn, {"op": "acquire", "owner": _channel.partition(":")[2]})
        while True:
            check_cancelled()
            if conn.poll(0.1):
                message = receive(conn)
                if message.get("acquired"):
                    return conn
                if not message.get("waiting"):
                    raise RuntimeError("Invalid GPU reservation.")
                if on_wait:
                    on_wait()
                    on_wait = None
    except BaseException:
        conn.close()
        raise


def _connection():
    conn = _lease.get()
    if conn is None or conn.closed:
        raise RuntimeError("A GPU reservation is required for shared Strata inference.")
    return conn


class SharedBackendError(RuntimeError):
    """Preserve a bounded cause across the pipe, including older type-only host replies."""
    def __init__(self, reply):
        from modules.standalone_chat_diagnostics import clean
        self.cause = clean(reply.get("cause") or {"kind": reply.get("error")})
        if self.cause.get("kind") in ("ReadTimeout", "TimeoutError", "TimeoutExpired", "ConnectTimeout"):
            self.cause.setdefault("code", "timeout")
        super().__init__("Shared Strata operation failed: " + self.cause.get("kind", "unknown"))


def _call(op, **kwargs):
    conn = _connection()
    send(conn, dict(op=op, **kwargs))
    reply = receive(conn, 4000 if op == "load" else 330)
    if "error" in reply:
        raise SharedBackendError(reply)
    return reply["result"]


def expect_review(request_id, *, high_vram=False):
    """Register a confirmed Studio job without taking the GPU away from another chat."""
    if not enabled():
        return
    with connect() as conn:
        send(conn, {"op": "expect_review", "request_id": request_id, "high_vram": high_vram})
        if receive(conn, 5).get("registered") is not True:
            raise RuntimeError("Could not register Studio follow-up.")


def release_gpu(request_id=None):
    if _lease.get() is not None:
        return _call("release_gpu", request_id=request_id) is True
    return False


def state(spec):
    with connect() as conn:
        send(conn, {"op": "state", "spec": spec})
        return receive(conn, 5)["state"]


def memory_state(status):
    sleep = status.get("gpu_sleep") or {}
    if sleep.get("state") == "asleep":
        return "asleep"
    if sleep.get("state") in ("sleeping", "waking"):
        return "busy"
    if not status.get("loaded"):
        return "idle"
    return "unsupported" if sleep.get("supported") is False else "loaded"


def change_memory(client, action):
    """Manual actions never load an absent model or fall back to unloading it."""
    before, after = {"sleep": ("loaded", "asleep"), "wake": ("asleep", "loaded")}[action]
    state_now = memory_state(client.status())
    if state_now == after:
        return after
    if state_now != before:
        raise ValueError(state_now)
    result = client.sleep() if action == "sleep" else client.wake()
    if memory_state(result) != after:
        raise RuntimeError("Strata memory state was not confirmed.")
    return after


def reject_wait():
    from modules.gpu_task_lock import GpuTaskCancelled
    raise GpuTaskCancelled("GPU is busy.")


def agent_home():
    # The launcher overrides this for a custom user directory. The portable
    # layout must work with the original launcher and after a drive change.
    configured = os.environ.get("SIMPLEAI_USERHOME") or os.environ.get("simpleai_userhome")
    users = Path(configured).absolute() if configured else Path(__file__).resolve().parents[3] / "users"
    return users / "Agent"


def snapshot_path(job_id):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise ValueError("Invalid task ID.")
    return agent_home() / "snapshots" / (job_id + ".bin")


class SharedClient:
    def __init__(self, spec):
        self.spec = spec

    def load(self):
        return _call("load", spec=self.spec)

    def status(self):
        return _call("status", spec=self.spec)

    def sleep(self):
        return _call("sleep", spec=self.spec)

    def wake(self):
        return _call("wake", spec=self.spec)

    def snapshot(self, job_id, restore=False):
        return _call("snapshot", spec=self.spec, job_id=job_id, restore=restore)

    def close(self):
        # Other users can still hold a reservation; never interrupt one on process exit.
        if _lease.get() is not None:
            _call("unload", spec=self.spec)

    def chat(self, messages, *, stream=False, **options):
        payload = dict(messages=messages, stream=stream, **options)
        if not stream:
            return _call("chat", spec=self.spec, payload=payload)
        return self._stream(payload)

    def _stream(self, payload):
        conn = _connection()
        send(conn, {"op": "chat", "spec": self.spec, "payload": payload})
        finished = False
        try:
            while True:
                item = receive(conn)
                if "event" in item:
                    yield item["event"]
                    continue
                finished = True
                if "error" in item:
                    raise SharedBackendError(item)
                if not item.get("done"):
                    raise RuntimeError("Incomplete shared Strata response.")
                return
        finally:
            if not finished and not conn.closed:
                # Consume the end marker before another operation can reuse this pipe.
                send(conn, {"op": "cancel"})
                while "event" in receive(conn):
                    pass
