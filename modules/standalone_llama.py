"""Lazy llama.cpp client for the standalone Agent. No Studio startup or identity initialization."""
from contextlib import closing
import json
from pathlib import Path
import re
import time
import uuid

from modules.agent_vlm import merge_hybrid_images, native_tool_chunks, native_tool_history
from modules.agent_vlm_reasoning import ReasoningText
from modules.llama_cpp_cancellation import llama_cpp_request_cancellation
from modules.llama_cpp_multimodal import create_text_only_chat_completion, is_qwen_hybrid_vision_handler
from modules.llama_cpp_runtime import FixedTemplateArgsChatFormatter, llama_cpp_kv_cache_type_config
from modules.llama_cpp_usage import completion_token_usage
from modules.vlm_harness import HarnessStopped
from modules.vlm_reasoning_settings import local_reasoning_kwargs, request_effort


def _calls(text, tools):
    """Only parse a complete, standalone Qwen tool response. Never execute an example embedded in prose."""
    declared = {t["function"]["name"]: t["function"] for t in tools}
    calls = []
    while text.strip():
        match = re.match(r"\s*<tool_call>\s*<function=([\w.-]+)>\s*(.*?)</function>\s*</tool_call>", text, re.S)
        if not match or match[1] not in declared or len(calls) >= 16:
            raise HarnessStopped("invalid_tool_calls")
        name, body = match.groups()
        properties = declared[name].get("parameters", {}).get("properties", {})
        args = {}
        while body.strip():
            field = re.match(r"\s*<parameter=([\w.-]+)>\r?\n?(.*?)</parameter>", body, re.S)
            if not field or field[1] in args:
                raise HarnessStopped("invalid_tool_calls")
            key, value = field.groups()
            value = value.removesuffix("\n").removesuffix("\r")
            schema = properties.get(key, {})
            kind = schema.get("type")
            if kind in ("array", "object", "number", "integer", "boolean") or (
                    not kind and value.lstrip().startswith(("{", "["))):
                try:
                    value = json.loads(value)
                except ValueError:
                    raise HarnessStopped("invalid_tool_calls") from None
            args[key] = value
            body = body[field.end():]
        calls.append({"id": "call_" + uuid.uuid4().hex, "index": len(calls), "type": "function",
                      "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        text = text[match.end():]
    return calls


def _normalize(chunks, tools, thinking, qwen):
    parser = ReasoningText()
    if thinking and qwen:
        parser.mode = "reasoning_content"
    else:
        parser.content_mode()
    candidate = "" if tools and qwen else None
    for event in chunks:
        if not event.get("choices"):
            yield event
            continue
        choice = event["choices"][0]
        delta = dict(choice.get("delta") or {})
        finish = choice.get("finish_reason")
        fields = parser.push(delta.pop("content", "") or "", final=bool(finish))
        if thinking:
            if fields.get("reasoning_content"):
                delta["reasoning_content"] = fields["reasoning_content"]
        else:
            delta.pop("reasoning_content", None)
        text = fields.get("content", "")
        if delta.get("tool_calls"):
            candidate = None
        if candidate is not None:
            candidate += text
            text = ""
            start = candidate.lstrip()
            if start.startswith("<tool_call>"):
                if finish:
                    if finish != "stop":
                        raise HarnessStopped("invalid_tool_calls")
                    delta["tool_calls"] = _calls(start, tools)
                    finish = "tool_calls"
            elif finish or not "<tool_call>".startswith(start):
                text, candidate = candidate, None
        if text:
            delta["content"] = text
        if delta or finish or event.get("usage"):
            yield {**event, "choices": [{**choice, "delta": delta, "finish_reason": finish}]}


def _inject_hidden_reasoning_boundary(chunks, usage):
    """Restore a special-token </think> boundary hidden by normal detokenization."""
    sent = False
    try:
        for event in chunks:
            if not sent and usage.answer_ids is not None:
                choices = event.get("choices") or []
                for index, choice in enumerate(choices):
                    delta = dict(choice.get("delta") or {})
                    text = delta.get("content") or ""
                    if text:
                        delta["content"] = "</think>" + text
                        updated = list(choices)
                        updated[index] = {**choice, "delta": delta}
                        event = {**event, "choices": updated}
                        sent = True
                        break
                    if delta.get("tool_calls") or choice.get("finish_reason"):
                        boundary = {
                            **event,
                            "choices": [{
                                "index": choice.get("index", index),
                                "delta": {"content": "</think>"},
                                "finish_reason": None,
                            }],
                        }
                        yield boundary
                        sent = True
                        break
            yield event
    finally:
        close = getattr(chunks, "close", None)
        if callable(close):
            close()


class LlamaClient:
    def __init__(self, spec, settings):
        self.spec, self.settings = spec, settings
        self.model = Path(spec["model_path"]).stem
        self.qwen = is_qwen_hybrid_vision_handler(spec["handler"])
        self.qwen4 = str(spec.get("handler") or "").strip() in {"Qwen4", "Qwen4-Thinking"}
        self.qwen_template = str(spec.get("handler") or "").strip() in {
            "Qwen4", "Qwen4-Thinking",
            "Qwen3.5", "Qwen3.5-Thinking",
            "Qwen3.6", "Qwen3.6-Thinking",
            "Qwen3.8", "Qwen3.8-Thinking",
        }
        self.llm = self.vision = None
        self.cancel_check = None

    def validate(self):
        from llama_cpp import Llama
        return {"model": self.model, "vision": bool(self.spec["projector"])}

    def status(self):
        return {"model": self.model, "loaded": self.llm is not None}

    def load(self):
        if self.llm is not None:
            return self.status()
        from llama_cpp import Llama, llama_multimodal as mm
        settings, spec = self.settings, self.spec
        _, kv = llama_cpp_kv_cache_type_config(settings.get("kv"))
        layers = settings.get("gpu_layers", "auto")
        batch = settings.get("batch", 2048)
        threads = settings.get("threads") or None
        flash = {"auto": -1, "on": 1, "off": 0}[settings.get("flash", "auto")]
        if flash == -1 and settings.get("kv") == "q8_0":
            flash = 1
        try:
            if spec["projector"]:
                handler = mm.Qwen35ChatHandler if self.qwen else {
                    "Qwen3-VL": mm.Qwen3VLChatHandler, "Gemma4": mm.Gemma4ChatHandler,
                    "Gemma3": mm.Gemma3ChatHandler,
                }.get(spec["handler"], mm.GenericMTMDChatHandler)
                template = {"chat_format": None} if handler is mm.GenericMTMDChatHandler else {}
                self.vision = handler(mmproj_path=spec["projector"], verbose=False,
                                      use_gpu=layers != 0 and settings.get("vision_gpu", False), **template)
            self.llm = Llama(model_path=spec["model_path"], n_ctx=spec["context_size"], n_gpu_layers=layers,
                             n_threads=threads, n_threads_batch=threads, n_batch=batch, n_ubatch=min(512, batch),
                             type_k=kv["type_k"], type_v=kv["type_v"], flash_attn_type=flash,
                             offload_kqv=layers != 0, op_offload=False if layers == 0 else None,
                             chat_handler=self.vision, verbose=False)
            return self.status()
        except BaseException:
            self.close()
            raise

    def close(self):
        vision, self.vision = self.vision, None
        llm, self.llm = self.llm, None
        try:
            if vision:
                vision.close()
        finally:
            if llm:
                llm.close()

    def sleep(self):
        self.close()
        return {"gpu_sleep": {"state": "idle"}}

    def _stream(self, messages, options):
        from llama_cpp.llama_chat_format import (
            Jinja2ChatFormatter, Qwen35ChatHandler, chat_formatter_to_chat_completion_handler,
        )
        measure = options.pop("_measure", False)
        effort = options.pop("reasoning_effort", "none")
        thinking = effort not in ("none", "off")
        include_usage = (options.pop("stream_options", None) or {}).get("include_usage", False)
        tools = options.get("tools") or []
        if options.get("tool_choice") == "none":
            options.pop("tools", None)
            tools = []
        messages = native_tool_history(merge_hybrid_images(messages, self.spec["handler"]), self.spec["handler"])
        handler = None
        if self.qwen_template:
            with request_effort(effort):
                options.update(local_reasoning_kwargs(self.spec["handler"], options.get("max_tokens"),
                    thinking_enabled=thinking, template_opens_thinking=True))
            if self.spec["handler"].removesuffix("-Thinking") == "Qwen4":
                template = str((getattr(self.llm, "metadata", {}) or {}).get("tokenizer.chat_template") or "")
            else:
                template = str(getattr(Qwen35ChatHandler, "CHAT_FORMAT", "") or "")
            if not template:
                raise RuntimeError("Qwen chat template is missing from the GGUF metadata.")
            formatter = Jinja2ChatFormatter(template=template, eos_token="<|im_end|>", bos_token="")
            handler = chat_formatter_to_chat_completion_handler(FixedTemplateArgsChatFormatter(
                formatter, dict(enable_thinking=thinking, preserve_thinking=False, add_vision_id=False)))
        if self.vision and hasattr(self.vision, "extra_template_arguments"):
            self.vision.extra_template_arguments["enable_thinking"] = thinking
            if hasattr(self.vision, "enable_thinking"):
                self.vision.enable_thinking = thinking
        reasoning_end = ()
        if thinking and self.qwen4 and callable(getattr(self.llm, "tokenize", None)):
            try:
                reasoning_end = tuple(self.llm.tokenize(
                    b"</think>", add_bos=False, special=True,
                ))
            except Exception:
                reasoning_end = ()
        usage_context = (completion_token_usage(self.llm, reasoning_end=reasoning_end)
                         if reasoning_end else completion_token_usage(self.llm))
        with usage_context as usage, llama_cpp_request_cancellation(
                self.llm, self.cancel_check) as check:
            check()
            # This context belongs to the current worker under the inference lock.
            # Reset each interval even for verbose=False and a warm prefix cache.
            ctx = getattr(self.llm, "_ctx", None)
            if measure and hasattr(ctx, "perf_context") and hasattr(ctx, "reset_timings"):
                ctx.reset_timings()
            else:
                ctx = None
            raw = create_text_only_chat_completion(self.llm, messages=messages, text_handler=handler, stream=True, **options)
            supplied = False
            next_progress = time.monotonic() + .75
            chunks = native_tool_chunks(raw, tools)
            if reasoning_end:
                chunks = _inject_hidden_reasoning_boundary(chunks, usage)
            with closing(chunks):
                for event in _normalize(chunks, tools, thinking, self.qwen_template):
                    check()
                    supplied |= bool(event.get("usage"))
                    yield event
                    if measure and not supplied and time.monotonic() >= next_progress:
                        next_progress = time.monotonic() + .75
                        if (counts := usage.result()) and counts["completion_tokens"]:
                            yield {"choices": [], "_progress": counts}
            if include_usage and not supplied and (stats := usage.result()):
                yield {"choices": [], "usage": stats}
            if ctx is not None:
                perf = ctx.perf_context()
                timings = {}
                for name, count, ms in (("prompt", perf.n_p_eval, perf.t_p_eval_ms),
                                        ("predicted", perf.n_eval, perf.t_eval_ms)):
                    if count > 0 and ms > 0:
                        timings[name + "_per_second"] = 1000 * count / ms
                if timings:
                    yield {"choices": [], "timings": timings}

    def chat(self, messages, *, stream=False, **options):
        if stream:
            return self._stream(messages, options)
        options["stream_options"] = {"include_usage": True}
        message, calls, usage, finish = {"role": "assistant", "content": ""}, {}, None, None
        with closing(self._stream(messages, options)) as events:
            for event in events:
                usage = event.get("usage") or usage
                for choice in event["choices"]:
                    finish = choice.get("finish_reason") or finish
                    delta = choice["delta"]
                    for key in ("content", "reasoning_content"):
                        if delta.get(key):
                            message[key] = message.get(key, "") + delta[key]
                    for call in delta.get("tool_calls") or []:
                        item = calls.setdefault(call.get("index", 0), {"type": "function", "function": {}})
                        if call.get("id"):
                            item["id"] = call["id"]
                        for key, value in (call.get("function") or {}).items():
                            if value:
                                item["function"][key] = item["function"].get(key, "") + value
        if calls:
            message["tool_calls"] = list(calls.values())
        return {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion", "created": int(time.time()),
                "model": self.model, "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                **({"usage": usage} if usage else {})}
