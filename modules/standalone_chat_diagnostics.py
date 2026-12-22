"""Content-free evidence for one Agent request. Never serialize exception text or payloads."""
import hashlib
import json
import re
import sys
import threading
import time


STAGES = {"preparing", "queued", "gpu_wait", "loading", "first_output", "streaming", "tool", "saving",
          "connection", "interrupted", "completed"}
LENGTH_STOPS = {"length", "max_tokens", "max_output_tokens"}
STORY_PHASES = {"proxy", "continuity", "actor", "speaker", "director", "numeric", "memory", "outline", "visual"}
KINDS = {
    "RuntimeError", "StrataError", "ValueError", "TypeError", "KeyError", "AttributeError", "ImportError",
    "ModuleNotFoundError", "FileNotFoundError", "PermissionError", "OSError", "MemoryError", "OutOfMemoryError",
    "TimeoutError", "TimeoutExpired", "ConnectTimeout", "ReadTimeout", "ReadTimeoutError", "WriteTimeout",
    "PoolTimeout", "ConnectionError", "ConnectError", "ConnectionResetError", "BrokenPipeError", "EOFError",
    "RemoteProtocolError", "ReadError", "ChunkedEncodingError", "JSONDecodeError", "CustomLLMRequestError",
    "HarnessStopped", "GpuTaskCancelled", "OperationalError", "RevisionConflict",
}
REASONS = {
    "timeout", "engine_start_failed", "engine_process_exited", "out_of_memory", "gpu_memory",
    "missing_file", "access_denied", "dependency_missing", "host_unavailable", "context_limit",
    "stream_disconnected", "provider_connection", "invalid_response", "disk_full",
}
ERRORS = REASONS | {
    "model_load_failed", "model_load_timeout", "inference_timeout", "provider_timeout", "queue_timeout",
    "gpu_task_cancelled", "task_timeout", "inference_failed", "provider_auth", "provider_error", "provider_limit",
    "empty_response", "reasoning_only", "missing_finish", "incomplete", "output_limit", "content_filter",
    "unfinished_sentence", "unclosed_dialogue", "invalid_story_update",
    "invalid_tool_calls", "invalid_arguments", "tool_limit",
    "invalid_request", "invalid_size", "cancelled", "busy", "chat_changed", "storage_failed", "unauthorized",
    "task_unavailable", "connection_lost", "interrupted", "harness_context_limit", "roleplay_context_budget",
    "file_workspace_timeout", "file_workspace_unavailable", "file_read_stalled", "question_expired",
    "goal_requires_tools", "identity_context_changed", "workspace_expired", "project_disconnected",
    "command_busy", "task_not_ready", "invalid_cast", "no_speaker", "player_choice", "skill_draft_invalid",
    "skill_count_limit_exceeded", "skill_context_budget_exceeded", "skill_not_found_in_selection",
    "skill_content_truncated", "skill_forbidden", "skill_not_found", "skill_invalid_name", "skill_empty",
    "skill_scope_unsupported", "choose_image", "choose_media", "reference_expired", "asset_unavailable",
    "image_api_unconfigured", "image_api_changed", "image_api_images_only", "pairing_required",
    "invalid_media", "insufficient_scope", "unsupported_task", "task_media_mismatch", "invalid_parameter", "models_missing",
    "vector_incompatible", "vector_unavailable", "creation_read_only", "studio_connection_failed",
    "request_rejected", "browser_disconnected",
}
_OPERATIONS = {"_prepare": "prepare", "_start": "start", "status": "status", "load": "load",
               "wake": "wake", "chat": "chat", "_stream": "stream"}
_ENUMS = {
    "code": ERRORS, "stage": STAGES, "kind": KINDS, "engine": {"strata", "llamacpp", "api"},
    "mode": {"shared", "independent"}, "finish": LENGTH_STOPS | {"stop", "tool_calls", "content_filter", "end_turn", "other"},
    "roleplay_phase": STORY_PHASES,
    "output": {"text", "reasoning", "tools"},
    "operation": set(_OPERATIONS.values()),
}
_NUMBERS = ("started_ms", "elapsed_ms", "stage_ms", "context", "call", "first_ms", "last_ms", "http", "errno",
            "max_tokens", "output_chars", "attempt")
_LOG_LOCK = threading.Lock()


def finish_reason(value):
    if not value:
        return ""
    return value if isinstance(value, str) and value in _ENUMS["finish"] else "other"


def output_error(finish, text, reasoning):
    if finish in LENGTH_STOPS:
        return "output_limit"
    if finish == "content_filter":
        return "content_filter"
    if not text.strip():
        return "reasoning_only" if reasoning else "empty_response"
    if not finish:
        return "missing_finish"
    return "" if finish in ("stop", "end_turn") else "incomplete"


def request_ref(request):
    # Third party clients can supply arbitrary request IDs, including private text.
    if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", request):
        return request
    return hashlib.sha256(request.encode("utf-8", "replace")).hexdigest()[:16]


def clean(data):
    """Apply the same allowlist to the wire, saved messages and local logs."""
    if not isinstance(data, dict):
        return {}
    result = {k: data[k] for k, choices in _ENUMS.items()
              if isinstance(data.get(k), str) and data[k] in choices}
    for k in _NUMBERS:
        if type(data.get(k)) is int and 0 <= data[k] < 2**53:
            result[k] = data[k]
    if isinstance(data.get("request"), str) and re.fullmatch(r"[0-9a-f-]{16,36}", data["request"]):
        result["request"] = data["request"]
    if isinstance(data.get("runtime"), str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}(?:\+cu\d{2,3})?", data["runtime"]):
        result["runtime"] = data["runtime"]
    return result


def failure_cause(exc):
    """Reduce backend failures before they cross the shared host pipe."""
    kind = type(exc).__name__
    if kind == "SharedBackendError" and hasattr(exc, "cause"):
        return clean(exc.cause)
    result = {}
    # The wheel uses the same timeout for startup, /load and streaming. Keep only the
    # innermost known operation, never filenames, locals, source lines or error bodies.
    frame = exc.__traceback__
    while frame:
        if frame.tb_frame.f_globals.get("__name__") == "simpai_strata.runtime":
            op = _OPERATIONS.get(frame.tb_frame.f_code.co_name)
            if op:
                result["operation"] = op
        frame = frame.tb_next
    if "operation" in result:
        result["runtime"] = getattr(sys.modules.get("simpai_strata"), "__version__", None)
    status = getattr(exc, "status", None)
    if type(status) is int and 400 <= status <= 599:
        result["http"] = status
    if isinstance(exc, OSError):
        result["errno"] = getattr(exc, "winerror", None) or exc.errno
    # Remote HTTP errors may contain echoed user input. Only inspect known local engine messages.
    if kind in ("CustomLLMRequestError", "ConnectionError") and exc.__cause__ is not None:
        kind = type(exc.__cause__).__name__
    result["kind"] = kind
    if (isinstance(exc, TimeoutError) or kind in ("TimeoutError", "TimeoutExpired", "ConnectTimeout", "ReadTimeout",
                                                 "ReadTimeoutError", "WriteTimeout", "PoolTimeout")
            or status in (408, 504)):
        result["code"] = "timeout"
    elif kind in ("MemoryError", "OutOfMemoryError"):
        result["code"] = "out_of_memory"
    elif isinstance(exc, FileNotFoundError):
        result["code"] = "missing_file"
    elif isinstance(exc, PermissionError):
        result["code"] = "access_denied"
    elif isinstance(exc, ImportError):
        result["code"] = "dependency_missing"
    elif isinstance(exc, OSError) and exc.errno == 28:
        result["code"] = "disk_full"
    elif kind in ("RemoteProtocolError", "ReadError", "ChunkedEncodingError", "ConnectionResetError",
                  "BrokenPipeError", "EOFError"):
        result["code"] = "stream_disconnected"
    elif kind in ("ConnectError", "ConnectionError"):
        result["code"] = "provider_connection"
    elif kind == "JSONDecodeError":
        result["code"] = "invalid_response"
    elif kind in ("StrataError", "RuntimeError", "ValueError"):
        message = str(exc)[:4096].lower()
        if match := re.match(r"strata http ([45]\d\d):", message):
            result["http"] = int(match[1])
        from modules.agent_workflow_diagnostics import memory_issue
        memory = memory_issue({"exception_message": message})
        if memory == "gpu_memory" or "cudamalloc failed" in message:
            result["code"] = "gpu_memory"
        elif memory or "bad_alloc" in message or "cannot allocate memory" in message:
            result["code"] = "out_of_memory"
        elif "context window" in message or "context length exceeded" in message:
            result["code"] = "context_limit"
        elif message.startswith("strata startup failed:"):
            result["code"] = "engine_start_failed"
        elif message.startswith("strata is not running"):
            result["code"] = "engine_process_exited"
        elif message.startswith(("strata stopped before the final stream event", "incomplete shared strata response")):
            result["code"] = "stream_disconnected"
        elif message.startswith("the shared strata host is unavailable"):
            result["code"] = "host_unavailable"
    return clean(result)


class TurnTrace:
    def __init__(self, agent, request, started):
        self.started = self.since = started
        self.notify = agent.notify
        self.performance = None
        self.pending_story = None
        self.directory = agent.diagnostic_dir
        self.data = dict(request=request_ref(request), started_ms=int((time.time() - (time.monotonic() - started))*1000),
                         engine=agent.engine, context=agent.ctx, stage="preparing", call=0)
        if not agent.remote:
            self.data["mode"] = "independent" if agent.independent else "shared"

    def snapshot(self):
        now = time.monotonic()
        return clean(dict(self.data, elapsed_ms=round((now-self.started)*1000), stage_ms=round((now-self.since)*1000)))

    def story_phase(self, phase):
        # Transport stages change on every model call; retain the story operation independently.
        self.data["roleplay_phase"] = phase
        for key in ("finish", "output", "output_chars", "attempt", "max_tokens", "first_ms", "last_ms"):
            self.data.pop(key, None)

    def stage(self, name):
        if name == "queued":
            self.performance = None
            self.data["call"] += 1
            for key in ("first_ms", "last_ms", "finish", "output"):
                self.data.pop(key, None)
        if self.data["stage"] == name:
            return
        self.since = time.monotonic()
        self.data["stage"] = name
        if name in ("loading", "first_output", "streaming"):
            snapshot = self.snapshot()
            if self.directory:
                write_log(self.directory, snapshot)
            if name != "streaming":
                try:
                    self.notify(turn_stage=snapshot)
                except OSError:
                    pass

    def record(self, diagnostic=None):
        diagnostic = diagnostic or self.pending_story
        if self.directory:
            write_log(self.directory, diagnostic or dict(self.snapshot(), stage="completed", stage_ms=0))
        if diagnostic:
            try:
                self.notify(turn_error=diagnostic["code"], diagnostic=diagnostic)
            except OSError:
                pass

    def observe(self, event):
        choices = event.get("choices")
        if not choices or not isinstance(choices, list) or not isinstance(choices[0], dict):
            return
        choice = choices[0]
        finish = choice.get("finish_reason")
        if finish:
            self.data["finish"] = finish_reason(finish)
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            return
        output = ("text" if delta.get("content") else "tools" if delta.get("tool_calls") else
                  "reasoning" if delta.get("reasoning_content") or delta.get("reasoning") else "")
        if output:
            now = round((time.monotonic()-self.started)*1000)
            self.data.setdefault("first_ms", now)
            self.data.update(output=output, last_ms=now)
            self.stage("streaming")

    def failure(self, task, exc):
        from modules.agent_mcp_client import ConnectionError as StudioError
        from modules.vlm_harness import HarnessStopped
        data = self.snapshot()
        stage = data["stage"]
        code = exc.code if isinstance(exc, (HarnessStopped, StudioError)) else None
        cause = {} if isinstance(exc, StudioError) else failure_cause(exc)
        reason = cause.pop("code", None)
        if code in ("provider_error", "provider_auth") and getattr(exc, "diagnostic_cause", None):
            cause = clean(exc.diagnostic_cause)
            reason = cause.pop("code", None)
        if task.cancel.is_set() and code != "identity_context_changed":
            code = "cancelled"
        elif stage in ("gpu_wait", "loading") and reason == "stream_disconnected":
            code = "host_unavailable"
        elif reason == "timeout":
            code = ("model_load_timeout" if stage == "loading" else "provider_timeout" if data["engine"] == "api"
                    else "queue_timeout" if stage in ("queued", "gpu_wait") else "inference_timeout")
        elif cause.get("http") == 429 and data["engine"] == "api":
            code = "provider_limit"
        elif reason == "provider_connection" and data["engine"] != "api":
            code = "host_unavailable"
        elif reason:
            code = reason
        elif not code:
            code = "model_load_failed" if stage == "loading" else "inference_failed"
        if not isinstance(code, str) or code not in ERRORS:
            code = "task_not_ready" if stage == "tool" else "inference_failed"
        if self.performance is not None and stage in ("loading", "first_output", "streaming"):
            # Associate the terminal receipt with this call, never a preceding tool round or another chat.
            self.performance["diagnostic"] = clean(dict(stage=stage, code=code, http=cause.get("http")))
        return dict(data, **cause, code=code)


def write_log(directory, data):
    """One bounded fallback log for users running older launchers, independent of chat saves."""
    path = directory / "chat.jsonl"
    with _LOG_LOCK:
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size >= 512 * 1024:
                path.replace(directory / "chat.jsonl.1")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(clean(data), separators=(",", ":")) + "\n")
        except OSError:
            pass  # The browser and launcher still receive the same diagnostic.
