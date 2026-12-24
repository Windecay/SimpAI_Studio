"""Provider protocols shared by Studio and the loopback Agent. No account or workspace imports."""
import base64
import json
import mimetypes
import os
from pathlib import Path
import re
import time
from urllib import request as urllib_request
from urllib.parse import quote, urlsplit

import requests

from modules.localization import localized_text


PROTOCOLS = (
    "auto", "openai_images", "openai_chat", "openrouter_images", "siliconflow",
    "gemini_native", "nano_banana", "onethingai_v2",
)
ONETHINGAI_POLL_TIMEOUT = 300.0
ONETHINGAI_POLL_INTERVAL = 2.0


def windows_system_proxy(url):
    get_registry_proxies = getattr(urllib_request, "getproxies_registry", None)
    # Windows 有 NO_PROXY 环境变量时，即使未配置环境代理也会跳过系统代理。
    if get_registry_proxies is None or urllib_request.getproxies_environment().keys() - {"no"}:
        return None
    hostname = (urlsplit(url).hostname or "").rstrip(".")
    if (not hostname or hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "::")
            or requests.utils.should_bypass_proxies(url, no_proxy=None)
            or urllib_request.proxy_bypass_registry(hostname)):
        return None
    return requests.utils.select_proxy(url, get_registry_proxies())


class _StudioImageHTTPAdapter(requests.adapters.HTTPAdapter):
    """Try configured proxies and direct access until one route carries the request."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._preferred_routes = {}

    def _ordered_routes(self, url):
        routes = []
        if not _is_loopback(url) and not requests.utils.should_bypass_proxies(url, no_proxy=None):
            seen = set()
            sources = (("environment", getattr(urllib_request, "getproxies_environment", None)),
                       ("system", getattr(urllib_request, "getproxies_registry", None)))
            for source, getter in sources:
                if getter is None:
                    continue
                try:
                    proxy = requests.utils.select_proxy(url, getter() or {})
                except (OSError, TypeError, ValueError):
                    proxy = None
                proxy = str(proxy or "").strip().rstrip("/")
                hostname = (urlsplit(url).hostname or "").rstrip(".")
                bypass_registry = getattr(urllib_request, "proxy_bypass_registry", None)
                if source == "system" and bypass_registry and bypass_registry(hostname):
                    proxy = None
                if proxy and proxy not in seen:
                    seen.add(proxy)
                    routes.append((source, proxy))
        routes.append(("direct", None))
        parsed = urlsplit(url)
        key = (parsed.scheme.lower(), parsed.netloc.lower())
        preferred = self._preferred_routes.get(key)
        if preferred in routes:
            routes.remove(preferred)
            routes.insert(0, preferred)
        return key, routes

    def send(self, request, **kwargs):
        key, routes = self._ordered_routes(request.url)
        method = request.method.upper()
        failed_routes = []
        for index, route in enumerate(routes):
            _, proxy = route
            attempt_kwargs = dict(kwargs)
            attempt_kwargs["proxies"] = (
                {urlsplit(request.url).scheme: proxy} if proxy else {}
            )
            try:
                response = super().send(request, **attempt_kwargs)
            except requests.RequestException as error:
                failed_routes.append(route[0])
                remaining = index + 1 < len(routes)
                if remaining and _can_try_next_route(error, method):
                    continue
                if not remaining and len(failed_routes) > 1 and _can_try_next_route(error, method):
                    raise _StudioImageRoutesExhausted(failed_routes) from error
                raise

            remaining = index + 1 < len(routes)
            if _response_failed_before_provider(response, method) and remaining:
                failed_routes.append(route[0])
                response.close()
                continue
            self._preferred_routes[key] = route
            return response

        raise _StudioImageRoutesExhausted(failed_routes)


class _StudioImageRoutesExhausted(requests.ConnectionError):
    """Every route failed while the request was still safe to retry."""

    def __init__(self, failed_routes):
        self.failed_routes = tuple(failed_routes)
        super().__init__("Direct connection and all available proxy routes failed.")


def _is_loopback(url):
    hostname = (urlsplit(url).hostname or "").rstrip(".")
    return hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "::")


def _can_try_next_route(error, method):
    if method in ("GET", "HEAD", "OPTIONS"):
        return isinstance(error, (requests.ConnectionError, requests.Timeout))
    return (
        isinstance(error, (
            requests.exceptions.ConnectTimeout,
            requests.exceptions.ProxyError,
            requests.exceptions.SSLError,
        ))
        or _failed_before_request(error)
    )


def _failed_before_request(error):
    """Recognize connection setup failures, never a reset after an upload starts."""

    setup_errors = {
        "NameResolutionError",
        "NewConnectionError",
        "ConnectTimeoutError",
    }
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if type(current).__name__ in setup_errors:
            return True
        if isinstance(current, BaseException):
            pending.extend(current.args)
        for attribute in ("reason", "original_error", "__cause__", "__context__"):
            nested = getattr(current, attribute, None)
            if nested is not None:
                pending.append(nested)
    return False


def _response_failed_before_provider(response, method):
    if response.status_code == 407:
        return True
    return method in ("GET", "HEAD", "OPTIONS") and response.status_code in (502, 503, 504)


def studio_image_session():
    session = requests.Session()
    adapter = _StudioImageHTTPAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _size(task):
    width = getattr(task, "overwrite_width", None)
    height = getattr(task, "overwrite_height", None)
    if width and height and int(width) > 0 and int(height) > 0:
        return f"{int(width)}x{int(height)}"
    value = task.params_backend.get("cloud_size") or task.aspect_ratios_selection
    if "|" in str(value):
        value = str(value).split("|", 1)[0]
    text = str(value or "1024*1024").replace("×", "*").replace("x", "*")
    parts = text.split("*")
    try:
        return f"{int(float(parts[0]))}x{int(float(parts[1]))}"
    except (ValueError, IndexError):
        return "1024x1024"


def _extract_images(data):
    result = []

    def collect(value, key=""):
        if isinstance(value, list):
            for item in value:
                collect(item, key)
            return
        if not isinstance(value, dict):
            return
        for field in ("b64_json", "base64"):
            encoded = value.get(field)
            if isinstance(encoded, str) and encoded:
                raw = _decode_data_url(encoded)
                try:
                    result.append(("bytes", raw or base64.b64decode(encoded)))
                except (ValueError, TypeError):
                    pass
                break
        else:
            for field in ("url", "image_url"):
                candidate = value.get(field)
                if isinstance(candidate, dict):
                    candidate = candidate.get("url")
                raw = _decode_data_url(candidate)
                if raw:
                    result.append(("bytes", raw))
                    break
                if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                    result.append(("url", candidate))
                    break
        for child_key in ("data", "images", "results", "output"):
            if child_key in value:
                collect(value[child_key], child_key)

    collect(data)
    return list(dict.fromkeys(result))


def _extract_gemini_images(data):
    result = []
    candidates = data.get("candidates") if isinstance(data, dict) else None
    for candidate in candidates or []:
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        for part in parts or []:
            if not isinstance(part, dict):
                continue
            inline_data = part.get("inlineData") or part.get("inline_data")
            encoded = inline_data.get("data") if isinstance(inline_data, dict) else None
            if not isinstance(encoded, str) or not encoded:
                continue
            try:
                result.append(("bytes", base64.b64decode(encoded)))
            except (ValueError, TypeError):
                continue
    return list(dict.fromkeys(result))


def _decode_data_url(value):
    if not isinstance(value, str) or not value.startswith("data:image/") or "," not in value:
        return None
    return base64.b64decode(value.split(",", 1)[1])


def _extract_chat_images(data):
    result = []
    choices = data.get("choices") if isinstance(data, dict) else None
    for choice in choices or []:
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            continue
        candidates = []
        content = message.get("content")
        if isinstance(content, str):
            candidates.extend(re.findall(r"data:image/[^;]+;base64,[A-Za-z0-9+/=]+|https?://[^\s)\]>'\"]+", content))
        elif isinstance(content, list):
            candidates.extend(content)
        candidates.extend(message.get("images") or [])
        for candidate in candidates:
            if isinstance(candidate, dict):
                image_url = candidate.get("image_url") or candidate.get("url") or candidate.get("data")
                candidate = image_url.get("url") if isinstance(image_url, dict) else image_url
            raw = _decode_data_url(candidate)
            if raw:
                result.append(("bytes", raw))
            elif isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                result.append(("url", candidate))
    return list(dict.fromkeys(result))


def _protocol(protocol, base_url, model):
    value = str(protocol or "auto")
    if value != "auto":
        return value
    lowered_url = base_url.lower()
    lowered_model = model.lower()
    parsed_url = urlsplit(base_url)
    path = parsed_url.path.rstrip("/")
    if parsed_url.hostname == "api-direct.kimera.cc" and (
        "nano-banana" in lowered_model or "nano_banana" in lowered_model
        or ("gemini" in lowered_model and "image" in lowered_model)
    ):
        return "gemini_native"
    if path.endswith("/v1beta") and (
        "nano-banana" in lowered_model or "nano_banana" in lowered_model
        or ("gemini" in lowered_model and "image" in lowered_model)
    ):
        return "gemini_native"
    if parsed_url.hostname == "api-model.onethingai.com" and (
        not path or path.endswith(("/v2", "/v2/generation"))
    ):
        return "onethingai_v2"
    if "openrouter.ai/api/v1" in lowered_url:
        return "openrouter_images"
    if "api.siliconflow.cn" in lowered_url:
        return "siliconflow"
    if lowered_url.rstrip("/").endswith("/chat/completions"):
        return "openai_chat"
    if "nano-banana" in lowered_model or "nano_banana" in lowered_model or lowered_url.rstrip("/").endswith("/api/generate"):
        return "nano_banana"
    return "openai_images"


def _endpoint(base_url, protocol, editing=False, model=""):
    value = base_url.rstrip("/")
    path = urlsplit(value).path.rstrip("/")
    if protocol == "gemini_native":
        parsed_url = urlsplit(base_url.strip())
        path = parsed_url.path.rstrip("/")
        if not path.endswith("/v1beta"):
            path = f"{path}/v1beta"
        model_name = str(model or "").strip().removeprefix("models/")
        return parsed_url._replace(
            path=f"{path}/models/{quote(model_name, safe='-._')}:generateContent",
        ).geturl()
    if protocol == "onethingai_v2":
        parsed_url = urlsplit(base_url.strip())
        path = parsed_url.path.rstrip("/")
        if path.endswith("/v2/generation"):
            generation_path = path
        else:
            generation_path = f"{path}/generation" if path.endswith("/v2") else f"{path}/v2/generation"
        return parsed_url._replace(path=generation_path).geturl()
    if protocol == "openai_chat":
        return value if path.endswith("/chat/completions") else f"{value}/chat/completions"
    if protocol == "openrouter_images":
        return value if path.endswith("/images") else f"{value}/images"
    if protocol == "nano_banana":
        return value if path.endswith("/api/generate") else f"{value}/api/generate"
    suffix = "/images/edits" if editing and protocol == "openai_images" else "/images/generations"
    if path.endswith(("/images/generations", "/images/edits")):
        root = value.rsplit("/images/", 1)[0]
        return f"{root}{suffix}"
    return f"{value}{suffix}"


def _models_endpoint(base_url, protocol=None):
    value = str(base_url or "").strip().rstrip("/")
    if protocol == "gemini_native":
        parsed_url = urlsplit(value)
        path = parsed_url.path.rstrip("/")
        if path.endswith("/v1beta"):
            path = path[:-len("/v1beta")]
        if not path.endswith("/v1"):
            path = f"{path}/v1"
        return parsed_url._replace(path=f"{path}/models").geturl()
    if protocol == "onethingai_v2":
        parsed_url = urlsplit(_endpoint(value, protocol))
        return parsed_url._replace(
            path=f"{parsed_url.path.removesuffix('/generation')}/openai/models",
        ).geturl()
    path = urlsplit(value).path.rstrip("/")
    for suffix in ("/chat/completions", "/images/generations", "/images/edits", "/images", "/api/generate"):
        if path.endswith(suffix):
            return f"{value[:-len(suffix)]}/models"
    return f"{value}/models"


def _extract_model_ids(payload):
    rows = payload.get("data") if isinstance(payload, dict) else payload if isinstance(payload, list) else []
    models = []
    for item in rows or []:
        candidate = ""
        if isinstance(item, dict):
            candidate = item.get("id") or item.get("name") or item.get("model") or ""
        elif isinstance(item, str):
            candidate = item
        text = str(candidate or "").strip()
        if text:
            models.append(text)
    return list(dict.fromkeys(models))


def _filter_image_models(models, protocol=None):
    image_hints = (
        "gpt-image",
        "dall-e",
        "imagen",
        "image",
        "flux",
        "stable-diffusion",
        "sdxl",
        "sd3",
        "kolors",
        "seedream",
        "recraft",
        "ideogram",
        "qwen-image",
        "nano-banana",
        "nanobanana",
    )
    excluded_hints = (
        "embedding",
        "rerank",
        "moderation",
        "whisper",
        "transcribe",
        "tts",
        "audio",
        "realtime",
    )
    visible = []
    fallback = []
    for model in models or []:
        text = str(model or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if any(hint in lowered for hint in excluded_hints):
            continue
        fallback.append(text)
        if any(hint in lowered for hint in image_hints):
            visible.append(text)
    if visible:
        return list(dict.fromkeys(visible))
    if protocol in ("siliconflow", "nano_banana"):
        return list(dict.fromkeys(fallback))
    return list(dict.fromkeys(fallback[:50]))


def list_models(protocol, base_url, api_key, current_model="", lang=None):
    base_value = str(base_url or "").strip().rstrip("/")
    api_key_value = str(api_key or "").strip()
    current_model_value = str(current_model or "").strip()
    if not base_value:
        return {"ok": False, "error": "API Base URL is required."}
    resolved_protocol = _protocol(protocol, base_value, current_model_value)
    is_onethingai = resolved_protocol == "onethingai_v2"
    headers = {"Authorization": f"Bearer {api_key_value}"} if api_key_value else {}
    models_url = _models_endpoint(base_value, resolved_protocol)
    with studio_image_session() as session:
        try:
            response = session.get(models_url, headers=headers, timeout=30)
        except requests.RequestException as error:
            if is_onethingai:
                if isinstance(error, requests.Timeout) and not isinstance(error, requests.ConnectTimeout):
                    message = _onethingai_text(lang, "OneThingAI model-list request timed out.")
                else:
                    message = _onethingai_request_error(error, lang)
            else:
                message = _request_exception_message(error, lang)
            return {"ok": False, "error": message}
    if not response.ok:
        message = _onethingai_http_error(response, lang) if is_onethingai else _error_message(response)
        return {"ok": False, "error": message}
    try:
        payload = response.json()
    except ValueError:
        message = _onethingai_text(lang, "OneThingAI returned a non-JSON response.") if is_onethingai else "API 返回了非 JSON 内容"
        return {"ok": False, "error": message}
    models = _extract_model_ids(payload)
    visible_models = _filter_image_models(models, resolved_protocol)
    return {
        "ok": True,
        "models": visible_models,
        "raw_count": len(models),
        "visible_count": len(visible_models),
        "protocol": resolved_protocol,
        "endpoint": models_url,
    }


def _mime_type(path):
    detected = mimetypes.guess_type(path)[0]
    return detected if detected and detected.startswith("image/") else "application/octet-stream"


def _openrouter_input_references(image_paths):
    references = []
    for path in image_paths:
        raw = Path(path).read_bytes()
        encoded = base64.b64encode(raw).decode("ascii")
        references.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{_mime_type(path)};base64,{encoded}",
            },
        })
    return references


def _onethingai_payload(model, prompt, size, image_paths):
    width, height = (int(part) for part in size.split("x"))
    parameters = {
        "output_config": {"width": width, "height": height, "response_format": "url"},
    }
    if image_paths:
        parameters["input_images"] = [
            {"b64_json": f"data:{_mime_type(path)};base64,{base64.b64encode(Path(path).read_bytes()).decode('ascii')}"}
            for path in image_paths
        ]
    return {
        "model": model,
        "prompt": prompt,
        "job_type": "edit" if image_paths else "generation",
        "sync_mode": "sync",
        "n": 1,
        "parameters": parameters,
    }


_GEMINI_SUPPORTED_ASPECT_RATIOS = (
    ("1:8", 1 / 8),
    ("1:4", 1 / 4),
    ("9:16", 9 / 16),
    ("2:3", 2 / 3),
    ("3:4", 3 / 4),
    ("4:5", 4 / 5),
    ("1:1", 1 / 1),
    ("5:4", 5 / 4),
    ("4:3", 4 / 3),
    ("3:2", 3 / 2),
    ("16:9", 16 / 9),
    ("21:9", 21 / 9),
    ("4:1", 4 / 1),
    ("8:1", 8 / 1),
)


def _gemini_native_aspect_ratio(task, size):
    selection = str(getattr(task, "aspect_ratios_selection", None) or "").strip()
    selection = selection.split(",", 1)[0]
    ratio_value = None
    for part in selection.split("|"):
        value = part.strip()
        ratio_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", value)
        if ratio_match:
            ratio_width, ratio_height = (float(item) for item in ratio_match.groups())
            if ratio_width > 0 and ratio_height > 0:
                ratio_value = ratio_width / ratio_height
                exact = next(
                    (ratio for ratio, numeric in _GEMINI_SUPPORTED_ASPECT_RATIOS if ratio == value),
                    None,
                )
                if exact:
                    return exact
                continue
        dimensions_match = re.search(r"(\d+)\s*[x×*]\s*(\d+)", value, re.IGNORECASE)
        if dimensions_match:
            width, height = (int(item) for item in dimensions_match.groups())
            if width > 0 and height > 0:
                ratio_value = width / height
    if ratio_value is None:
        width, height = (int(part) for part in size.split("x"))
        ratio_value = width / height
    return min(
        _GEMINI_SUPPORTED_ASPECT_RATIOS,
        key=lambda item: abs(ratio_value - item[1]),
    )[0]


def _gemini_native_image_config(task, model, size):
    config = {"aspectRatio": _gemini_native_aspect_ratio(task, size)}
    if hasattr(task, "image_size_tier"):
        if task.image_size_tier:
            config["imageSize"] = task.image_size_tier
    else:
        max_side = max(int(part) for part in size.split("x"))
        config["imageSize"] = "4K" if max_side >= 3072 else "2K" if max_side >= 1536 else "1K"
    return config


def _gemini_native_payload(prompt, image_paths, task, model=""):
    parts = []
    for path in image_paths:
        parts.append({
            "inlineData": {
                "mimeType": _mime_type(path),
                "data": base64.b64encode(Path(path).read_bytes()).decode("ascii"),
            },
        })
    parts.append({"text": prompt})
    generation_config = {"responseModalities": ["IMAGE"]}
    size = _size(task)
    generation_config["imageConfig"] = _gemini_native_image_config(task, model, size)
    return {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": generation_config,
    }


def _onethingai_text(lang, text):
    return localized_text({"__lang": lang}, text)


def _onethingai_data(payload, lang):
    if not isinstance(payload, dict):
        raise ValueError(_onethingai_text(lang, "OneThingAI returned an invalid task response."))
    data = payload.get("data")
    code = payload.get("code")
    status = str(data.get("status") or "") if isinstance(data, dict) else ""
    error = data.get("error") if isinstance(data, dict) else None
    if code not in (0, "0") or status == "failed" or error:
        if isinstance(error, dict):
            detail = error.get("message") or error.get("detail") or json.dumps(error, ensure_ascii=False)
        else:
            detail = error or payload.get("message") or status or "unknown error"
        raise ValueError(_onethingai_text(
            lang, "OneThingAI task failed (code={code}): {detail}",
        ).format(code=code, detail=str(detail)[:500]))
    if not isinstance(data, dict):
        raise ValueError(_onethingai_text(lang, "OneThingAI returned an invalid task response."))
    if status not in ("success", "processing"):
        raise ValueError(_onethingai_text(lang, "OneThingAI returned an invalid task status."))
    return data


def _onethingai_http_error(response, lang):
    detail = ""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            detail = error.get("message") if isinstance(error, dict) else error
            detail = detail or payload.get("message") or payload.get("detail") or ""
    except ValueError:
        pass
    return _onethingai_text(
        lang, "OneThingAI HTTP request failed ({status}): {detail}",
    ).format(status=response.status_code, detail=str(detail or response.reason)[:500])


def _onethingai_request_error(error, lang):
    if isinstance(error, (_StudioImageRoutesExhausted, requests.exceptions.ProxyError,
                          requests.exceptions.SSLError, requests.ConnectTimeout)):
        return _request_exception_message(error, lang)
    if isinstance(error, requests.Timeout):
        return _onethingai_text(lang, "OneThingAI request timed out. The submitted task was not resubmitted.")
    return _onethingai_text(lang, "OneThingAI request failed: {detail}").format(detail=str(error)[:500])


def poll_onethingai(payload, endpoint, session, headers, task, progressbar, timeout=ONETHINGAI_POLL_TIMEOUT):
    lang = getattr(task, "simpleai_lang", None)
    data = _onethingai_data(payload, lang)
    if data["status"] == "success":
        return data.get("result")
    job_id = str(data.get("job_id") or "").strip()
    if not job_id:
        raise ValueError(_onethingai_text(lang, "OneThingAI did not return a job ID."))
    parsed_endpoint = urlsplit(endpoint)
    status_url = parsed_endpoint._replace(
        path=f"{parsed_endpoint.path.rstrip('/')}/job/{quote(job_id, safe='')}",
    ).geturl()
    deadline = time.monotonic() + timeout
    while True:
        if task.user_cancel_action in ("stop", "skip"):
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(_onethingai_text(
                lang,
                "Timed out waiting for OneThingAI. The submitted task was not resubmitted.",
            ))
        progressbar(task, 30, _onethingai_text(lang, "Waiting for OneThingAI..."))
        if task.user_cancel_action in ("stop", "skip"):
            return None
        response = session.get(status_url, headers=headers, timeout=(min(15, remaining / 2), min(30, remaining / 2)))
        if task.user_cancel_action in ("stop", "skip"):
            return None
        if not response.ok:
            raise ValueError(_onethingai_http_error(response, lang))
        try:
            response_data = response.json()
        except ValueError:
            raise ValueError(_onethingai_text(lang, "OneThingAI returned a non-JSON response.")) from None
        data = _onethingai_data(response_data, lang)
        returned_job_id = str(data.get("job_id") or "").strip()
        if returned_job_id and returned_job_id != job_id:
            raise ValueError(_onethingai_text(lang, "OneThingAI returned a different job ID."))
        if data["status"] == "success":
            return data.get("result")
        time.sleep(min(ONETHINGAI_POLL_INTERVAL, max(0, deadline - time.monotonic())))


def _error_message(response):
    trace_id = response.headers.get("x-siliconcloud-trace-id")
    trace_suffix = f"，Trace ID: {trace_id}" if trace_id else ""
    text = str(response.text or "").strip()
    detail = ""
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            detail = str(error.get("message") or "")
        if not detail and isinstance(payload, dict):
            detail = str(payload.get("message") or payload.get("detail") or "")
    except (ValueError, TypeError):
        detail = re.sub(r"<[^>]+>", " ", text).strip()
    if "cannot unmarshal string into Go struct field Alias.n of type uint" in (detail or text):
        return "API 服务商的模型别名配置错误：字段 n 被配置成了字符串，服务端要求整数。请联系服务商修复模型配置，或更换模型/接口。"
    normalized = f"{detail}\n{text}".lower()
    if response.status_code == 429 and "no available image quota" in normalized:
        return f"当前接口没有可用图片额度。请检查图片模型权限、套餐或余额是否已开通{trace_suffix}。"
    if response.status_code in (522, 524, 504) or "timeout occurred" in normalized or "timed out" in normalized:
        return f"服务端处理超时，可能是模型排队、网关过慢或该接口不适合同步长耗时生图。请稍后重试或更换服务商{trace_suffix}。"
    if response.status_code == 401 or "invalid api key" in normalized or "unauthorized" in normalized:
        return f"API Key 无效，或当前账号没有该接口/模型的访问权限{trace_suffix}。"
    if response.status_code == 404 or "model not found" in normalized or "not found" in normalized:
        return f"接口地址或模型不存在。请检查 API Base URL、Protocol 和 Model 是否填写正确{trace_suffix}。"
    if text and "<html" in text.lower():
        return f"服务商网关返回了错误页面而不是标准 API JSON。请检查接口地址、协议类型，或稍后重试{trace_suffix}。"
    detail = (detail or text or "服务端未返回错误详情")[:500]
    return f"API 请求失败 ({response.status_code}){trace_suffix}: {detail}"


def _transparent_parameter_error(response, lang):
    if response.status_code not in (400, 422):
        return None
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    detail = error.get("message") if isinstance(error, dict) else error
    if not detail and isinstance(payload, dict):
        detail = payload.get("message") or payload.get("detail")
    detail = str(detail or response.text or response.reason or "")
    if not any(key in detail.lower() for key in ("background", "output_format", "webp", "transparent")):
        return None
    return localized_text(
        {"__lang": lang},
        "The API rejected the transparent background or WebP setting. Check provider support. Details: {detail}",
    ).format(detail=detail[:500])


def _request_exception_message(error, lang=None):
    if isinstance(error, _StudioImageRoutesExhausted):
        message = (
            "Could not connect to the image provider through direct connection or any available proxy. "
            "Check the API Base URL and network settings on the Studio host."
        )
    elif isinstance(error, requests.exceptions.ProxyError):
        message = "The Studio host could not connect through its system proxy. Check the proxy settings."
    elif isinstance(error, requests.exceptions.SSLError):
        message = "Could not verify the image provider's HTTPS connection. Check the service address and proxy certificate."
    elif isinstance(error, requests.ConnectTimeout):
        message = "Connecting to the image provider timed out. Check the network and system proxy on the Studio host."
    elif isinstance(error, requests.Timeout):
        message = "The image provider did not respond in time. Check the provider before retrying."
    elif isinstance(error, requests.ConnectionError):
        message = "Could not connect to the image provider. Check the API Base URL, network and system proxy on the Studio host."
    else:
        message = "Could not complete the request to the image provider."
    return localized_text({"__lang": lang or "cn"}, message)


def _request_timeout(protocol, image_paths):
    has_input_references = bool(image_paths)
    if protocol == "onethingai_v2":
        return (15, 600)
    if protocol == "gemini_native":
        return (15, 600)
    if protocol == "openrouter_images" and has_input_references:
        return (15, 600)
    return (15, 180)


def post_image(session, endpoint, headers, protocol, task, prompt, model, size, image_paths,
               transparent_background, request_timeout):
    if protocol == "gemini_native":
        payload = _gemini_native_payload(prompt, image_paths, task, model=model)
        response = session.post(
            endpoint,
            headers={**headers, "Content-Type": "application/json"},
            json=payload,
            timeout=request_timeout,
        )
    elif protocol == "onethingai_v2":
        payload = _onethingai_payload(model, prompt, size, image_paths)
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    elif protocol == "openai_chat":
        content = [{"type": "text", "text": prompt}]
        for path in image_paths:
            encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:{_mime_type(path)};base64,{encoded}"}})
        payload = {"model": model, "messages": [{"role": "user", "content": content}], "n": 1, "size": size, "response_format": "url"}
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    elif protocol == "openrouter_images":
        payload = {
            "model": model,
            "prompt": prompt,
            "n": 1,
            "size": size,
        }
        if image_paths:
            payload["input_references"] = _openrouter_input_references(image_paths)
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    elif protocol == "siliconflow":
        payload = {"model": model, "prompt": prompt, "image_size": size}
        if model == "Kwai-Kolors/Kolors":
            payload["batch_size"] = 1
        if image_paths:
            path = image_paths[0]
            encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
            payload["image"] = f"data:{_mime_type(path)};base64,{encoded}"
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    elif protocol == "nano_banana":
        ratio = str(getattr(task, "aspect_ratios_selection", None) or "auto").split("|", 1)[0].strip()
        payload = {"model": model, "prompt": prompt, "replyType": "json", "aspectRatio": ratio}
        if hasattr(task, "image_size_tier"):
            if task.image_size_tier:
                payload["imageSize"] = task.image_size_tier
        elif "lite" not in model.lower():
            max_side = max(int(part) for part in size.split("x"))
            payload["imageSize"] = "4K" if max_side >= 3072 else "2K" if max_side >= 1536 else "1K"
        if image_paths:
            payload["images"] = [base64.b64encode(Path(path).read_bytes()).decode("ascii") for path in image_paths]
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    elif image_paths:
        handles = [open(path, "rb") for path in image_paths]
        try:
            field = "image" if len(handles) == 1 else "image[]"
            files = [(field, (os.path.basename(path), handle, _mime_type(path))) for path, handle in zip(image_paths, handles)]
            data = {"model": model, "prompt": prompt, "n": 1, "size": size}
            if "gpt-image" not in model.lower():
                data["response_format"] = "b64_json"
            if transparent_background:
                data.update({"background": "transparent", "output_format": "webp"})
            response = session.post(endpoint, headers=headers, data=data, files=files, timeout=request_timeout)
        finally:
            for handle in handles:
                handle.close()
    else:
        payload = {"model": model, "prompt": prompt, "n": 1, "size": size}
        if "gpt-image" not in model.lower():
            payload["response_format"] = "b64_json"
        if transparent_background:
            payload.update({"background": "transparent", "output_format": "webp"})
        response = session.post(endpoint, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=request_timeout)
    return response
