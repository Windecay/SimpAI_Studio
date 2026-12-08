"""Request-local thinking limits for the built-in VLM Chat."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit


LOCAL_BUDGETS = {"low": 256, "medium": 768, "high": 1536, "max": 3072}
API_EFFORTS = ("low", "medium", "high")
STRATA_CHAT_EFFORTS = API_EFFORTS
STRATA_RESPONSES_EFFORTS = (*API_EFFORTS, "xhigh")
DEEPSEEK_EFFORTS = ("low", "high", "max")
_QWEN_HANDLERS = frozenset({"Qwen3.5", "Qwen3.6", "Qwen3.8"})
_DEEPSEEK_MODELS = re.compile(r"deepseek-(?:(?:v4(?:\.1)?-)?(?:flash|pro)|v4-flash-vision-exp)", re.I)
_OPENAI_REASONING_MODELS = re.compile(r"^(?:o[1-9](?:-|$)|gpt-[5-9](?:[.-]|$))", re.I)
_request_effort = ContextVar("vlm_chat_reasoning_effort", default="")


def normalize_effort(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if value in LOCAL_BUDGETS or value in {"off", "on", "xhigh"} else ""


def local_efforts(handler):
    return tuple(LOCAL_BUDGETS) if str(handler or "").removesuffix("-Thinking") in _QWEN_HANDLERS else ()


def deepseek_efforts(base_url, model, provider="", api_format="openai_compatible"):
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return ()
    if (
        api_format in {"openai_compatible", "openai_responses"}
        and (host == "api.deepseek.com" or str(provider).lower() == "deepseek")
        and _DEEPSEEK_MODELS.fullmatch(str(model or "").strip())
    ):
        return DEEPSEEK_EFFORTS
    return ()


def api_reasoning_efforts(base_url, model, provider="", api_format="openai_compatible"):
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return ()
    provider = str(provider or "").strip().lower()
    model = str(model or "").strip()
    if api_format not in {"openai_compatible", "openai_responses"}:
        return ()
    if deepseek_efforts(base_url, model, provider, api_format):
        return DEEPSEEK_EFFORTS
    if host == "api.deepseek.com" or provider == "deepseek":
        return ()
    if provider == "strata":
        return STRATA_RESPONSES_EFFORTS if api_format == "openai_responses" else STRATA_CHAT_EFFORTS
    if host == "api.openai.com" or provider == "openai":
        return (*API_EFFORTS, "xhigh") if _OPENAI_REASONING_MODELS.match(model) else ()
    if api_format == "openai_responses":
        return API_EFFORTS
    if provider == "openrouter":
        return (*API_EFFORTS, "xhigh")
    if provider in {"ollama", "ollama_local", "ollama_cloud", "llamacpp",
                    "lmstudio", "lmstudio_local", "vllm", "sglang", "custom"}:
        return API_EFFORTS
    return ()


@contextmanager
def request_effort(value):
    token = _request_effort.set(normalize_effort(value))
    try:
        yield
    finally:
        _request_effort.reset(token)


def local_reasoning_kwargs(handler, max_tokens, *, thinking_enabled, template_opens_thinking):
    if not (thinking_enabled and template_opens_thinking and local_efforts(handler)):
        return {}
    budget = LOCAL_BUDGETS.get(_request_effort.get())
    if budget is None:
        return {}
    total = max(0, int(max_tokens or 0))
    # Thinking and answer tokens share max_tokens, including the closing marker.
    answer_reserve = max(48, min(1024, total // 3))
    return {
        "reasoning_budget": min(budget, max(0, total - answer_reserve - 8)),
        "reasoning_start_in_prompt": True,
    }
