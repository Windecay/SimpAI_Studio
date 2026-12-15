"""Chat Completions adapter for the standalone Agent; no local inference imports."""
from urllib.parse import urlsplit

from modules import custom_llm_api as api
from modules.vlm_reasoning_settings import api_reasoning_efforts
from modules.vlm_harness import HarnessStopped
from modules.standalone_studio import CREATIVE_READS
from modules.vlm_file_workspace import NATIVE_NAMES


_WIRE_NAMES = {"vlm.read_document": "vlm_read_document", "vlm.list_documents": "vlm_list_documents"}
_WIRE_NAMES.update({name: name.replace(".", "_") for name in CREATIVE_READS})
_WIRE_NAMES.update({name: alias for alias, name in NATIVE_NAMES.items()})
_LOCAL_NAMES = {value: key for key, value in _WIRE_NAMES.items()}


def _wire_messages(messages):
    for source in messages:
        row = dict(source)
        if row.get("role") == "tool":
            row.pop("name", None)
        if row.get("tool_calls"):
            calls = []
            for call in row["tool_calls"]:
                function = dict(call["function"])
                function["name"] = _WIRE_NAMES.get(function["name"], function["name"])
                calls.append(dict(call, function=function))
            row["tool_calls"] = calls
        yield row


class Remote:
    def __init__(self, options):
        base = options["remote_url"].strip().rstrip("/")
        parsed = urlsplit(base)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.port == 0 or parsed.netloc.endswith(":")
                or parsed.password is not None or parsed.query or parsed.fragment or not options["remote_model"].strip()):
            raise ValueError("Invalid API settings")
        self.url = base if base.endswith("/chat/completions") else api.completion_url(base, None)
        self.model = options["remote_model"].strip()
        self.provider = ("openrouter" if parsed.hostname == "openrouter.ai" or parsed.hostname.endswith(".openrouter.ai")
                         else "custom")
        self.reasoning_efforts = self._effort_choices()
        self._key = options.pop("remote_key", "").strip()
        self.tools = options.get("remote_tools", True)
        self.usage = options.get("remote_usage") is True
        self.cancel_check = None

    def _thinking(self, payload, effort):
        return api.apply_thinking_settings(payload, effort != "none", base_url=self.url, provider=self.provider,
                                           reasoning_effort=effort)

    def _effort_choices(self):
        # Use the VLM Chat adapter offline. Some compatible hosts map every level
        # to a switch; older reasoning models map "off" to their lowest level.
        base = {"model": self.model}
        off, on = self._thinking(base, "none"), self._thinking(base, "on")
        levels = {}
        for level in api_reasoning_efforts(self.url, self.model, self.provider):
            payload = self._thinking(base, level)
            if payload != base and payload not in levels.values():
                levels[level] = payload
        if len(levels) <= 1 and on != base:
            levels = {"on": on}
        choices = [] if off == base or off in levels.values() else ["none"]
        return [*choices, *levels]

    def load(self):
        return self.status()

    def status(self):
        return {"loaded": False, "model": self.model}

    def close(self):
        pass

    @staticmethod
    def local_tool_name(name):
        return _LOCAL_NAMES.get(name, name)

    def chat(self, messages, *, stream=False, **options):
        if not self.tools:
            options.pop("tools", None)
        elif options.get("tools"):
            options["tools"] = [
                dict(tool, function=dict(tool["function"], name=_WIRE_NAMES.get(
                    tool["function"]["name"], tool["function"]["name"]))) for tool in options["tools"]]
        effort = options.pop("reasoning_effort", "auto")
        if self.usage and stream:
            options["stream_options"] = {"include_usage": True}
        else:
            options.pop("stream_options", None)
        payload = dict(options, model=self.model, stream=stream, messages=list(_wire_messages(messages)))
        if effort != "auto":
            payload = self._thinking(payload, effort)
        if stream:
            return self._stream(payload)
        return api.request_json_cancelable(self.url, payload, self._key, timeout=180, cancel_check=self.cancel_check)

    def _stream(self, payload):
        try:
            for event in api.request_stream(self.url, payload, self._key, timeout=180, cancel_check=self.cancel_check):
                if event.get("_done"):
                    break
                if event.get("error"):
                    raise HarnessStopped("provider_error")
                for choice in event.get("choices") or []:
                    if "message" in choice and "delta" not in choice:
                        choice["delta"] = choice.pop("message")
                    for index, call in enumerate((choice.get("delta") or {}).get("tool_calls") or []):
                        call.setdefault("index", index)
                yield event
        except api.CustomLLMRequestError as exc:
            from modules.standalone_chat_diagnostics import failure_cause
            failure = HarnessStopped("provider_auth" if exc.status in (401, 403) else "provider_error")
            failure.diagnostic_cause = failure_cause(exc)
            raise failure from None
