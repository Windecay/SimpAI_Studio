import hashlib
import json
import logging
import secrets
import threading
import time
import uuid
from collections import deque


logger = logging.getLogger(__name__)


class StreamRequestError(ValueError):
    def __init__(self, code, status_code):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class ChatStreamSession:
    def __init__(self, key, token, fingerprint, clock, event_limit, byte_limit):
        self.key = key
        self.token = token
        self.fingerprint = fingerprint
        self.stream_id = f"vlm-chat-stream-{uuid.uuid4().hex[:10]}"
        self.started_at = clock()
        self.completed_at = None
        self.clock = clock
        self.event_limit = event_limit
        self.byte_limit = byte_limit
        self.condition = threading.Condition()
        self.sequence = 0
        self.events = deque()
        self.event_bytes = 0
        self.text_parts = []
        self.reasoning_parts = []
        self.assistant_messages = {}
        self.status = None
        self.result_event = None
        self.file_owner_binding = ""
        self.file_pending = None
        self.file_receipts = set()
        self.local_execution = None

    def emit(self, event):
        try:
            serialized = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            logger.exception(
                "Describe Image VLM chat stream serialization failed: stream_id=%s", self.stream_id,
            )
            event = {
                "type": "result",
                "result": {
                    "ok": False,
                    "error": "Describe Image VLM streaming serialization error",
                    "details": str(exc),
                    "failure_stage": "response_serialization",
                },
            }
            serialized = json.dumps(event, separators=(",", ":"))
        size = len(serialized.encode("utf-8"))
        with self.condition:
            if self.result_event is not None:
                return
            self.sequence += 1
            entry = (self.sequence, event, serialized, size)
            event_type = event.get("type")
            if event_type == "delta":
                self.text_parts.append(str(event.get("text") or ""))
            elif event_type == "reasoning_delta":
                self.reasoning_parts.append(str(event.get("text") or ""))
            elif event_type == "reset":
                self.text_parts.clear()
                self.reasoning_parts.clear()
            elif event_type == "assistant_message":
                message = event.get("message") or {}
                if message.get("id"):
                    self.assistant_messages[message["id"]] = message
            elif event_type in {"status", "progress"}:
                if event.get("phase") in ("command_started", "command_closed"):
                    # The decision is final. Preserve the stream cursor without keeping
                    # an expired approval form, executable path or arguments in replay.
                    for index, (seq, prior, _, old_size) in enumerate(self.events):
                        if prior.get("phase") == "command_review":
                            replacement = {"type": "status", "phase": "command_closed"}
                            payload = json.dumps(replacement, separators=(",", ":"))
                            self.events[index] = (seq, replacement, payload, len(payload))
                            self.event_bytes += len(payload) - old_size
                self.status = event
            elif event_type == "result":
                self.result_event = entry
                self.completed_at = self.clock()
                self.file_pending = None
            self.events.append(entry)
            self.event_bytes += size
            while len(self.events) > self.event_limit or (
                self.event_bytes > self.byte_limit and len(self.events) > 1
            ):
                self.event_bytes -= self.events.popleft()[3]
            self.condition.notify_all()

    def emit_delta(self, delta):
        if isinstance(delta, dict):
            event_type = str(delta.get("type") or "").strip().lower()
            if event_type == "reset":
                self.emit({"type": "reset"})
            elif event_type in {"status", "progress", "assistant_message", "reasoning_delta"}:
                self.emit({**delta, "type": event_type})
        elif delta:
            self.emit({"type": "delta", "text": str(delta)})

    def read(self, after, timeout):
        with self.condition:
            self.condition.wait_for(
                lambda: self.sequence > after or self.result_event is not None,
                timeout=timeout,
            )
            if self.sequence <= after:
                return []
            if self.events and after >= self.events[0][0] - 1:
                return [(entry[0], entry[2]) for entry in self.events if entry[0] > after]
            snapshot_sequence = self.sequence - (1 if self.result_event is not None else 0)
            replay = []
            if snapshot_sequence > after:
                snapshot = {
                    "type": "snapshot",
                    "text": "".join(self.text_parts),
                    "status": self.status,
                }
                if self.assistant_messages:
                    snapshot["messages"] = list(self.assistant_messages.values())
                if self.reasoning_parts:
                    snapshot["reasoning_text"] = "".join(self.reasoning_parts)
                if self.file_pending is not None and self.file_pending["result"] is None:
                    snapshot["file_workspace_request"] = self.file_pending["event"]
                replay.append((
                    snapshot_sequence,
                    json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
                ))
            if self.result_event is not None and self.result_event[0] > after:
                replay.append((self.result_event[0], self.result_event[2]))
            return replay

    def relay_file_tool(self, name, arguments, context):
        from modules.vlm_file_workspace import TOOL_WAIT_SECONDS

        wait_seconds = min(TOOL_WAIT_SECONDS, context.get("tool_timeout_seconds", TOOL_WAIT_SECONDS))
        deadline = self.clock() + wait_seconds
        event = {"type": "file_workspace_request", "call_id": uuid.uuid4().hex, "name": name,
                 "arguments": arguments, "timeout_ms": max(1, int(wait_seconds * 1000))}
        principal = context.get("agent_api_context")
        if (not self.file_owner_binding
                or getattr(principal, "state", {}).get("_agent_identity_binding") != self.file_owner_binding):
            return {"ok": False, "code": "file_workspace_unavailable", "error": "The selected folder is unavailable."}
        with self.condition:
            if self.result_event is not None or self.file_pending is not None:
                return {"ok": False, "code": "file_workspace_unavailable", "error": "The browser file request is unavailable."}
            pending = {"event": event, "sequence": self.sequence + 1, "result": None}
            self.file_pending = pending
            self.emit(event)
            try:
                while pending["result"] is None:
                    cancelled = context.get("cancel_check")
                    remaining = deadline - self.clock()
                    if remaining <= 0 or (callable(cancelled) and cancelled()):
                        return {"ok": False, "code": "file_workspace_timeout", "error": "The browser did not complete the file request in time."}
                    self.condition.wait(timeout=min(0.25, remaining))
                return pending["result"]
            finally:
                if self.file_pending is pending:
                    self.file_pending = None

    def submit_file_result(self, reply):
        with self.condition:
            if reply.call_id in self.file_receipts:
                return
            pending = self.file_pending
            if pending is None or pending["event"]["call_id"] != reply.call_id:
                raise StreamRequestError("file_request_unavailable", 410)
            pending["result"] = reply.result
            self.file_receipts.add(reply.call_id)
            self.condition.notify_all()

    def replay_pending_file_request(self, after):
        with self.condition:
            pending = self.file_pending
            if pending is not None and pending["result"] is None and after >= pending["sequence"]:
                return pending["event"]
        return None

    def run(self, payload, runner):
        try:
            result = runner(payload, stream_callback=self.emit_delta)
            if not isinstance(result, dict):
                result = {"ok": False, "error": "Invalid VLM response.", "failure_stage": "vlm_runtime"}
        except Exception as exc:
            logger.exception("Describe Image VLM chat streaming exception: stream_id=%s", self.stream_id)
            result = {
                "ok": False,
                "error": "Describe Image VLM streaming error",
                "details": str(exc),
                "failure_stage": "endpoint_exception",
            }
        self.emit({"type": "result", "result": result})
        cached_result = self.result_event[1]["result"]
        logger.info(
            "Describe Image VLM chat stream result ready: stream_id=%s elapsed=%.3fs ok=%s",
            self.stream_id, self.clock() - self.started_at, cached_result.get("ok"),
        )


class ChatStreamRegistry:
    def __init__(self, ttl_seconds=3600, max_sessions=64, event_limit=256, byte_limit=512 * 1024, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self.event_limit = event_limit
        self.byte_limit = byte_limit
        self.clock = clock
        self.lock = threading.Lock()
        self.sessions = {}

    def open(self, payload, owner, runner, *, file_owner_binding="", local_commands=False):
        resume = payload.get("_stream_resume") is True
        conversation_id = str(payload.get("conversation_id") or "").strip()
        request_id = str(payload.get("request_id") or "").strip()
        token = str(payload.get("_stream_token") or "").strip()
        stage_value = payload.get("_stream_stage") if resume else (
            payload.get("request_kind") or payload.get("roleplay_request_kind") or payload.get("chat_mode")
        )
        stage = str(stage_value or "").strip()
        if not resume and file_owner_binding and (
            stage != "chat" or payload.get("local_file_workspace") is not True or not token
        ):
            raise StreamRequestError("file_workspace_mode_required", 422)
        try:
            after = int(payload.get("_stream_after") or 0)
        except (TypeError, ValueError, OverflowError):
            raise StreamRequestError("stream_invalid_cursor", 400) from None
        if after < 0 or any(len(value) > 256 for value in (conversation_id, request_id, token, stage)):
            raise StreamRequestError("stream_invalid_request", 400)
        if resume and (not request_id or not token):
            raise StreamRequestError("stream_invalid_request", 400)
        if token and (len(token) < 16 or not token.isascii()):
            raise StreamRequestError("stream_invalid_token", 400)
        if not request_id:
            request_id = uuid.uuid4().hex
        key = (str(owner or ""), conversation_id, request_id, stage)
        fingerprint = None
        if not resume:
            original = {
                name: value for name, value in payload.items()
                if name not in {"_skill_access", "_agent_api_context", "_agent_context_resolver",
                                "_file_workspace_relay", "_stream_token", "_stream_after", "_stream_resume", "_stream_stage"}
            }
            fingerprint = hashlib.sha256(
                json.dumps(original, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
        with self.lock:
            now = self.clock()
            expired = [
                session_key for session_key, session in self.sessions.items()
                if session.completed_at is not None and now - session.completed_at >= self.ttl_seconds
            ]
            for session_key in expired:
                self.sessions.pop(session_key, None)
            session = self.sessions.get(key)
            if session is not None:
                if not token or not secrets.compare_digest(session.token, token):
                    raise StreamRequestError("stream_access_denied", 403)
                if session.file_owner_binding and session.file_owner_binding != file_owner_binding:
                    raise StreamRequestError("stream_access_denied", 403)
                if session.local_execution and not local_commands:
                    raise StreamRequestError("stream_access_denied", 403)
                if not resume and fingerprint != session.fingerprint:
                    raise StreamRequestError("stream_request_conflict", 409)
                if after > session.sequence:
                    raise StreamRequestError("stream_invalid_cursor", 400)
                return session, after
            if resume:
                raise StreamRequestError("stream_session_unavailable", 410)
            if after:
                raise StreamRequestError("stream_invalid_cursor", 400)
            if len(self.sessions) >= self.max_sessions:
                completed = [
                    entry for entry in self.sessions.values() if entry.completed_at is not None
                ]
                if not completed:
                    raise StreamRequestError("stream_capacity_exceeded", 503)
                oldest = min(completed, key=lambda entry: entry.completed_at)
                self.sessions.pop(oldest.key, None)
            token = token or secrets.token_urlsafe(32)
            session = ChatStreamSession(
                key, token, fingerprint, self.clock, self.event_limit, self.byte_limit,
            )
            session.file_owner_binding = file_owner_binding
            self.sessions[key] = session
            worker_payload = dict(payload)
            worker_payload.pop("_local_execution", None)
            if file_owner_binding:
                worker_payload["_file_workspace_relay"] = session.relay_file_tool
                if local_commands and payload.get("workspace_read_only") is not True:
                    from modules.vlm_local_execution import LocalExecution
                    session.local_execution = LocalExecution(session)
                    worker_payload["_local_execution"] = session.local_execution
            threading.Thread(
                target=session.run, args=(worker_payload, runner),
                name="describe-vlm-chat-stream", daemon=True,
            ).start()
            return session, after

    def command_decision(self, owner, binding, reply):
        from modules.vlm_local_execution import runner
        key = (str(owner or ""), reply.conversation_id, reply.request_id, "chat")
        with self.lock:
            session = self.sessions.get(key)
        if (not session or not session.local_execution or not binding or session.file_owner_binding != binding
                or not secrets.compare_digest(session.token, reply.stream_token)):
            raise StreamRequestError("stream_access_denied", 403)
        issue = runner().decide(dict(chat=reply.conversation_id, request_id=reply.request_id, id=reply.id,
                                     allow=reply.allow, directory=reply.directory), owner=session.local_execution)
        if issue:
            raise StreamRequestError(issue, 409)

    def submit_file_result(self, owner, binding, reply):
        key = (str(owner or ""), reply.conversation_id, reply.request_id, "chat")
        with self.lock:
            session = self.sessions.get(key)
        if (
            session is None or not session.file_owner_binding or session.file_owner_binding != binding
            or not secrets.compare_digest(session.token, reply.stream_token)
        ):
            raise StreamRequestError("stream_access_denied", 403)
        session.submit_file_result(reply)


STREAMS = ChatStreamRegistry()
