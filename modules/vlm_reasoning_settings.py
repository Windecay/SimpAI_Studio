"""Request-local thinking limits for VLM Chat and prompt expansion."""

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
_expansion_effort = ContextVar("vlm_expansion_effort", default="")
_EXPANSION_BUDGETS = {**LOCAL_BUDGETS, "xhigh": 3072}
_API_ALLOWANCES = {"low": 1024, "medium": 2048, "high": 4096, "xhigh": 8192, "max": 8192}
QWEN4_EFFORTS = ("low", "high", "xhigh")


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


def expansion_provider(api):
    try:
        host = (urlsplit(api.get("base_url") or "").hostname or "").lower()
    except ValueError:
        host = ""
    provider = str(api.get("provider") or "custom").strip().lower()
    if host.endswith(".aliyuncs.com") and (host.startswith("dashscope") or ".maas." in host):
        return "alibaba"
    if host in {"api.siliconflow.cn", "api.siliconflow.com"}:
        return "siliconflow"
    if host == "api.openai.com":
        return "openai"
    if host == "api.deepseek.com":
        return "deepseek"
    if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        return "openrouter"
    return provider


def expansion_efforts(backend, handler="", *, api=None):
    if api is not None:
        fmt = api.get("api_format") or "openai_compatible"
        if fmt not in {"openai_compatible", "openai_responses"}:
            return ()
        provider = expansion_provider(api)
        model = str(api.get("model") or "").lower()
        if provider == "alibaba":
            if model.startswith("qwen4"):
                return QWEN4_EFFORTS
            if model.startswith(("qwen3.8", "qwen3.6-flash")):
                return ("low", "medium", "xhigh")
            if model.startswith(("deepseek-v4", "glm-5.3", "kimi-k3")):
                return DEEPSEEK_EFFORTS
            if model.startswith("glm-5"):
                return ("high", "max")
        if provider == "siliconflow" and ("deepseek-v4" in model or "glm-5.2" in model):
            return ("high", "max")
        if provider == "deepseek":
            return DEEPSEEK_EFFORTS
        # OpenAI-compatible gateways often expose aliases rather than upstream model IDs.
        return api_reasoning_efforts(api.get("base_url") or "", model, provider, fmt) or API_EFFORTS
    if backend == "strata":
        return STRATA_CHAT_EFFORTS
    if backend == "llamacpp":
        if str(handler).removesuffix("-Thinking") == "Qwen4":
            return QWEN4_EFFORTS
        return local_efforts(handler)
    return ()


@contextmanager
def expansion_request(level):
    token = _expansion_effort.set(level)
    try:
        yield
    finally:
        _expansion_effort.reset(token)


def expansion_level():
    return _expansion_effort.get()


def expansion_budget():
    return _EXPANSION_BUDGETS.get(expansion_level(), 0)


def expansion_output_limit(answer_tokens, api=None):
    """Reserve the original answer allowance, including room for a forced closing marker."""
    if not expansion_budget():
        return answer_tokens
    if api is not None:
        provider = expansion_provider(api)
        model = str(api.get("model") or "").lower()
        if api.get("api_format") == "openai_compatible":
            if provider == "siliconflow":
                return answer_tokens
            if provider == "alibaba" and not model.startswith(("qwen4-max", "deepseek-v4", "glm-5.2", "glm-5.3")):
                return answer_tokens
        if provider != "strata":
            # Effort-only APIs cannot enforce a token cap for the reasoning phase.
            return answer_tokens + _API_ALLOWANCES[expansion_level()]
    return answer_tokens + expansion_budget() + 32


def apply_expansion_api_settings(payload, api):
    """Adapt the selected expansion level after Chat/Responses request conversion."""
    level = expansion_level()
    if not level:
        return
    provider = expansion_provider(api)
    model = str(api.get("model") or "").lower()
    responses = api.get("api_format") == "openai_responses"
    if provider == "strata":
        payload["reasoning_budget_tokens"] = expansion_budget()
    if provider == "openai" and _OPENAI_REASONING_MODELS.match(model):
        payload.pop("temperature", None)
        payload.pop("top_p", None)
        if not responses:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
    if responses:
        payload.pop("thinking", None)
        payload.pop("enable_thinking", None)
        payload["reasoning"] = {**payload.get("reasoning", {}), "effort": level}
        return
    if provider == "openrouter":
        return  # The shared adapter already wrote the nested reasoning object.
    payload.pop("chat_template_kwargs", None)
    if provider in {"alibaba", "siliconflow"}:
        payload["enable_thinking"] = True
        native_effort = (
            model.startswith(("qwen4", "qwen3.8", "qwen3.6-flash", "deepseek-v4", "glm-5", "kimi-k3"))
            if provider == "alibaba" else "deepseek-v4" in model or "glm-5.2" in model
        )
        if not native_effort:
            # DashScope rejects simultaneous thinking_budget and reasoning_effort.
            payload.pop("reasoning_effort", None)
            payload["thinking_budget"] = expansion_budget()
            return
    payload["reasoning_effort"] = level


@contextmanager
def request_effort(value):
    token = _request_effort.set(normalize_effort(value))
    try:
        yield
    finally:
        _request_effort.reset(token)


def local_reasoning_kwargs(handler, max_tokens, *, thinking_enabled, template_opens_thinking):
    if not (thinking_enabled and template_opens_thinking):
        return {}
    if expansion_budget() and expansion_level() in expansion_efforts("llamacpp", handler):
        return {"reasoning_budget": expansion_budget(), "reasoning_start_in_prompt": True}
    if not local_efforts(handler):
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
