import hmac
import io
import json
import logging
import os
import random
import secrets
import time
import uuid
from pathlib import Path

import numpy as np
import requests
from PIL import Image

from modules.cloud_image_transport import (
    PROTOCOLS, ONETHINGAI_POLL_TIMEOUT, _endpoint, _error_message, _extract_chat_images, _extract_gemini_images,
    _extract_images, _models_endpoint, _onethingai_http_error, _onethingai_request_error, _onethingai_text,
    _protocol, _request_exception_message, _request_timeout, _size, _transparent_parameter_error, list_models,
    post_image, poll_onethingai, studio_image_session,
)
import modules.config as config
from modules.access_mode import is_local_mode
import modules.regen_manifest as regen_manifest
import shared
from modules.util import generate_temp_filename
from modules.private_logger import log as private_log
from modules.meta_parser import get_metadata_parser
from modules.localization import localized_text
from modules.media_generation import record_generation_batch
from enhanced import version
from enhanced.simpleai import get_path_in_user_dir

logger = logging.getLogger(__name__)

CONFIG_FILENAME = ".cloud_image_configs.json"
_BINDING_SECRET = secrets.token_bytes(32)


def _resolve_config_user_did(user_did=None):
    value = str(user_did or "").strip()
    if value and value != "Unknown":
        return value
    try:
        token = getattr(shared, "token", None)
        if token is None:
            return None
        if is_local_mode():
            for method_name in ("get_default_workspace_did", "get_local_did", "get_guest_did"):
                if hasattr(token, method_name):
                    did = str(getattr(token, method_name)() or "").strip()
                    if did and did != "Unknown":
                        return did
        if hasattr(token, "get_guest_did"):
            did = str(token.get_guest_did() or "").strip()
            if did and did != "Unknown":
                return did
    except Exception:
        pass
    return None


def _config_path(user_did=None):
    return Path(get_path_in_user_dir(CONFIG_FILENAME, _resolve_config_user_did(user_did)))


def load_configs(user_did=None):
    path = _config_path(user_did)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"default_id": "", "items": []}


def save_configs(data, user_did=None):
    path = _config_path(user_did)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = {"default_id": str(data.get("default_id") or ""), "items": []}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        normalized["items"].append({
            "id": str(item.get("id") or uuid.uuid4().hex),
            "name": str(item.get("name") or "未命名接口").strip(),
            "protocol": str(item.get("protocol") or "auto") if str(item.get("protocol") or "auto") in PROTOCOLS else "auto",
            "base_url": str(item.get("base_url") or "").strip().rstrip("/"),
            "api_key": str(item.get("api_key") or "").strip(),
            "model": str(item.get("model") or "").strip(),
            "defaults": item.get("defaults") if isinstance(item.get("defaults"), dict) else {},
        })
    path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized


def upsert_config(name, protocol, base_url, api_key, model, user_did=None, config_id=None, transparent_background=None):
    data = load_configs(user_did)
    item_id = str(config_id or uuid.uuid4().hex)
    existing = next((item for item in data["items"] if str(item.get("id")) == item_id), {})
    defaults = dict(existing.get("defaults") or {}) if isinstance(existing.get("defaults"), dict) else {}
    if transparent_background is not None:
        defaults["transparent_background"] = bool(transparent_background)
    item = {
        "id": item_id,
        "name": name,
        "protocol": protocol if protocol in PROTOCOLS else "auto",
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "defaults": defaults,
    }
    items = [item if str(x.get("id")) == item_id else x for x in data["items"]]
    if not any(str(x.get("id")) == item_id for x in data["items"]):
        items.append(item)
    data["items"] = items
    data["default_id"] = item_id
    return save_configs(data, user_did)


def delete_config(config_id, user_did=None):
    item_id = str(config_id or "").strip()
    if not item_id:
        return save_configs(load_configs(user_did), user_did)
    data = load_configs(user_did)
    items = [item for item in data.get("items") or [] if str(item.get("id") or "") != item_id]
    data["items"] = items
    if str(data.get("default_id") or "") == item_id:
        data["default_id"] = str(items[0].get("id") or "") if items else ""
    elif data.get("default_id") and not any(str(item.get("id") or "") == str(data.get("default_id") or "") for item in items):
        data["default_id"] = str(items[0].get("id") or "") if items else ""
    return save_configs(data, user_did)


def config_by_id(config_id, user_did=None):
    data = load_configs(user_did)
    for item in data["items"]:
        if str(item.get("id")) == str(config_id):
            return item
    if data.get("default_id"):
        for item in data["items"]:
            if str(item.get("id")) == str(data["default_id"]):
                return item
    return data["items"][0] if data["items"] else None


def config_transparent_background(item):
    defaults = item.get("defaults") if isinstance(item, dict) else None
    return isinstance(defaults, dict) and defaults.get("transparent_background") is True


def config_choices(user_did=None):
    data = load_configs(user_did)
    choices = []
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            continue
        item_name = str(item.get("name") or "My Image API").strip() or "My Image API"
        choices.append((item_name, item_id))
    return choices


def generation_binding(owner, saved=None):
    """Opaque only within this Studio process; never expose a digest usable to guess the key."""
    if not owner or owner in ("Unknown", "guest"):
        return ""
    if saved is None:
        saved = config_by_id(None, owner)
    if not saved or not all(saved.get(k) for k in ("base_url", "api_key", "model")):
        return ""
    data = json.dumps([owner, saved], sort_keys=True, separators=(",", ":")).encode()
    return hmac.digest(_BINDING_SECRET, data, "sha256").hex()


def _resolve_task_cloud_params(task):
    params = getattr(task, "params_backend", None)
    if not isinstance(params, dict):
        params = {}
        task.params_backend = params
    expected = getattr(task, "simpleai_cloud_binding", "")
    if expected:
        params = {}
    required = ("cloud_base_url", "cloud_api_key", "cloud_model")
    if all(str(params.get(key) or "").strip() for key in required):
        return params

    owner = str(getattr(task, "user_did", "") or "").strip()
    if owner in ("", "Unknown", "guest") and not is_local_mode():
        return params
    saved = config_by_id(params.get("cloud_config_id"), owner or None)
    if expected and (not saved or not hmac.compare_digest(expected, generation_binding(owner, saved))):
        raise ValueError("Image API configuration changed. Preview again.")
    if not isinstance(saved, dict):
        return params
    # Never complete a partial request to another endpoint with a user's saved key.
    explicit = str(params.get("cloud_base_url") or "").strip().rstrip("/")
    if explicit and explicit != str(saved.get("base_url") or "").strip().rstrip("/"):
        return params
    if params.get("cloud_config_id") and str(saved.get("id")) != str(params["cloud_config_id"]):
        return params
    # A resolved secret is for this HTTP request, not task metadata or replay.
    params = dict(params)
    mapping = {
        "cloud_config_name": "name",
        "cloud_protocol": "protocol",
        "cloud_base_url": "base_url",
        "cloud_api_key": "api_key",
        "cloud_model": "model",
    }
    for target, source in mapping.items():
        if not str(params.get(target) or "").strip():
            params[target] = str(saved.get(source) or "").strip()
    if "cloud_transparent_background" not in params and config_transparent_background(saved):
        params["cloud_transparent_background"] = True
    logger.info(
        "Loaded saved Cloud Image API configuration for task: name=%s model=%s user=%s",
        params.get("cloud_config_name") or "",
        params.get("cloud_model") or "",
        getattr(task, "user_did", None),
    )
    return params


def _save_temp_image(value, prefix):
    image = None
    if isinstance(value, dict):
        image = value.get("image")
        if image is None:
            image = value.get("path")
        if image is None:
            image = value.get("name")
    else:
        image = value
    if isinstance(image, str) and os.path.isfile(image):
        return image
    if image is None:
        return None
    if isinstance(image, Image.Image):
        pil_image = image.copy()
    else:
        try:
            array = np.asarray(image)
        except Exception:
            return None
        if array.size == 0:
            return None
        if array.ndim == 2:
            pil_image = Image.fromarray(array.astype(np.uint8), mode="L")
        else:
            pil_image = Image.fromarray(array.astype(np.uint8))
    if pil_image.mode not in ("RGB", "RGBA", "L", "LA"):
        pil_image = pil_image.convert("RGBA")
    has_transparency = False
    if pil_image.mode in ("RGBA", "LA"):
        alpha = np.asarray(pil_image.getchannel("A"))
        has_transparency = bool(alpha.size and np.any(alpha < 255))
    if has_transparency:
        extension = "png"
        save_image = pil_image.convert("RGBA")
        save_kwargs = {"format": "PNG"}
    else:
        extension = "jpg"
        save_image = pil_image.convert("RGB")
        save_kwargs = {"format": "JPEG", "quality": 92, "optimize": True}
    _, temp_file_path, _ = generate_temp_filename(folder=config.temp_path, extension=extension)
    temp_path = Path(temp_file_path)
    temp_path.parent.mkdir(parents=True, exist_ok=True)
    save_image.save(temp_path, **save_kwargs)
    return str(temp_path)


def _image_paths(task):
    paths = []
    for slot_name in (
        "scene_canvas_image",
        "scene_input_image1",
        "scene_input_image2",
        "scene_input_image3",
        "scene_input_image4",
        "scene_input_image5",
        "scene_input_image6",
        "scene_input_image7",
        "scene_input_image8",
    ):
        value = getattr(task, slot_name, None)
        path = _save_temp_image(value, f"cloud_edit_{slot_name}")
        if path and os.path.isfile(path):
            paths.append(path)
    return paths


def _onethingai_result(payload, endpoint, session, headers, task, progressbar):
    return poll_onethingai(payload, endpoint, session, headers, task, progressbar, ONETHINGAI_POLL_TIMEOUT)


def _save_bytes(raw, output_dir, index):
    image = Image.open(io.BytesIO(raw))
    image.verify()
    extension = "png" if image.format == "PNG" else "jpg"
    _, path, _ = generate_temp_filename(folder=output_dir, extension=extension)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(raw)
    return str(path)


def _download(url, output_dir, index, session):
    response = session.get(url, timeout=(15, 180))
    response.raise_for_status()
    return _save_bytes(response.content, output_dir, index)


def _download_bytes(url, session):
    response = session.get(url, timeout=(15, 180))
    response.raise_for_status()
    return response.content


def _raw_to_array(raw):
    with Image.open(io.BytesIO(raw)) as image:
        has_alpha = "A" in image.getbands() or "transparency" in image.info
        return np.array(image.convert("RGBA" if has_alpha else "RGB"))


def _build_metadata_entries(task, model, protocol, prompt, size, source_image_count):
    entries = [
        ("Prompt", "prompt", prompt),
        ("Negative Prompt", "negative_prompt", str(getattr(task, "rendered_negative_prompt", getattr(task, "negative_prompt", "")) or "")),
        ("Resolution", "resolution", size),
        ("Image Number", "image_number", str(getattr(task, "image_number", 1) or 1)),
        ("Cloud Model", "cloud_model", model),
        ("Cloud Protocol", "cloud_protocol", protocol),
        ("Source Images", "source_images", str(source_image_count)),
        ("Backend Engine", "backend_engine", f"Cloud API:{getattr(task, 'task_method', '') or 'cloud_image_generate'}"),
        ("Metadata Scheme", "metadata_scheme", getattr(task, "metadata_scheme", None).value if getattr(task, "save_metadata_to_images", False) else False),
    ]
    if not getattr(task, "user_did", None) is None:
        entries.append(("User", "created_by", str(task.user_did)))
    if getattr(task, "simpleai_regen_manifest", None):
        entries.append((regen_manifest.LABEL, regen_manifest.KEY, regen_manifest.dumps(task.simpleai_regen_manifest)))
    entries.append(("Version", "version", f"{version.branch}_{version.get_simpai_ver()}"))
    return entries


def _build_metadata_parser(task, prompt, negative_prompt=None):
    if not getattr(task, "save_metadata_to_images", False):
        return None
    negative_prompt = str(
        getattr(
            task,
            "rendered_negative_prompt",
            negative_prompt if negative_prompt is not None else getattr(task, "negative_prompt", ""),
        ) or ""
    )
    parser = get_metadata_parser(task.metadata_scheme)
    parser.set_data(
        prompt,
        [prompt] if prompt else [],
        negative_prompt,
        [negative_prompt] if negative_prompt else [],
        int(getattr(task, "steps", 1) or 1),
        "None",
        "None",
        [],
        str(getattr(task, "vae_name", "") or ""),
        {},
    )
    return parser


def _save_with_metadata(task, image, metadata, metadata_parser):
    path, _image_bytes, _log_item = private_log(
        image,
        metadata,
        metadata_parser=metadata_parser,
        output_format=getattr(task, "output_format", None),
        task=None,
        persist_image=True,
        user_did=task.user_did,
        remote_task=getattr(task, "remote_task", None),
    )
    return path


def _build_prompt_requests(task, count):
    import modules.constants as constants

    base_prompt = str(getattr(task, "prompt", "") or "").strip()
    additional_prompt = str(getattr(task, "scene_additional_prompt", "") or "").strip()
    negative_prompt = str(getattr(task, "negative_prompt", "") or "").strip()
    seed = int(getattr(task, "seed", 0) or 0)
    disable_seed_increment = bool(getattr(task, "disable_seed_increment", False))
    user_did = getattr(task, "user_did", None)
    try:
        import enhanced.wildcards as wildcards
    except ModuleNotFoundError:
        prompt = f"{base_prompt}, {additional_prompt}" if base_prompt and additional_prompt else (base_prompt or additional_prompt)
        return [
            {
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "seed": (seed + index) % (constants.MAX_SEED + 1),
            }
            for index in range(count)
        ]

    initial_rng = random.Random(seed % (constants.MAX_SEED + 1))
    compiled_prompt, wildcards_arrays, arrays_mult, seed_fixed = wildcards.compile_arrays(
        base_prompt,
        initial_rng,
        user_did=user_did,
    )
    total_requests = count if arrays_mult == 0 else arrays_mult
    requests = []

    for index in range(total_requests):
        if arrays_mult == 0 or not seed_fixed or not disable_seed_increment:
            request_seed = (seed + index) % (constants.MAX_SEED + 1)
        else:
            request_seed = seed % (constants.MAX_SEED + 1)

        request_rng = random.Random(request_seed)
        rendered_prompt = wildcards.apply_arrays(compiled_prompt, index, wildcards_arrays, arrays_mult)
        rendered_prompt = wildcards.replace_wildcard(rendered_prompt, request_rng, user_did=user_did).strip()
        rendered_negative_prompt = wildcards.apply_wildcards(negative_prompt, request_rng, user_did=user_did).strip()
        rendered_additional_prompt = wildcards.apply_wildcards(additional_prompt, request_rng, user_did=user_did).strip()
        if rendered_additional_prompt:
            rendered_prompt = f"{rendered_prompt}, {rendered_additional_prompt}" if rendered_prompt else rendered_additional_prompt

        requests.append({
            "prompt": rendered_prompt,
            "negative_prompt": rendered_negative_prompt,
            "seed": request_seed,
        })

    return requests


def generate(task, progressbar, yield_result, stop_processing, started_at):
    task.simpleai_generation_had_output = False
    task.cloud_error = ""
    task.cloud_warning = ""
    params = _resolve_task_cloud_params(task)
    base_url = str(params.get("cloud_base_url") or "").strip().rstrip("/")
    api_key = str(params.get("cloud_api_key") or "").strip()
    model = str(params.get("cloud_model") or "").strip()
    if not base_url or not api_key or not model:
        raise ValueError("请先配置 API 地址、API Key 和模型")
    protocol = _protocol(params.get("cloud_protocol"), base_url, model)
    transparent_background = params.get("cloud_transparent_background") is True
    lang = getattr(task, "simpleai_lang", None)
    if transparent_background and protocol != "openai_images":
        raise ValueError(localized_text(
            {"__lang": lang},
            "Transparent background is available only with the OpenAI Images protocol. Change the protocol or turn it off.",
        ))
    count = max(1, min(int(getattr(task, "image_number", 1) or 1), 8))
    prompt_requests = _build_prompt_requests(task, count)
    image_paths = _image_paths(task)
    size = _size(task)
    headers = (
        {"x-goog-api-key": api_key}
        if protocol == "gemini_native"
        else {"Authorization": f"Bearer {api_key}"}
    )
    input_image_bytes = sum(Path(path).stat().st_size for path in image_paths if os.path.isfile(path))
    request_timeout = _request_timeout(protocol, image_paths)
    logger.info(
        "Cloud image request prepared: task_id=%s protocol=%s model=%s size=%s overwrite_width=%s overwrite_height=%s aspect_ratios_selection=%s image_count=%s request_count=%s input_images=%s input_image_bytes=%s request_timeout=%s scene_canvas=%s scene_input1=%s scene_input2=%s scene_input3=%s scene_input4=%s scene_input5=%s scene_input6=%s scene_input7=%s scene_input8=%s transparent_background=%s",
        getattr(task, "task_id", None),
        protocol,
        model,
        size,
        getattr(task, "overwrite_width", None),
        getattr(task, "overwrite_height", None),
        getattr(task, "aspect_ratios_selection", None),
        count,
        len(prompt_requests),
        len(image_paths),
        input_image_bytes,
        request_timeout,
        getattr(task, "scene_canvas_image", None) is not None,
        getattr(task, "scene_input_image1", None) is not None,
        getattr(task, "scene_input_image2", None) is not None,
        getattr(task, "scene_input_image3", None) is not None,
        getattr(task, "scene_input_image4", None) is not None,
        getattr(task, "scene_input_image5", None) is not None,
        getattr(task, "scene_input_image6", None) is not None,
        getattr(task, "scene_input_image7", None) is not None,
        getattr(task, "scene_input_image8", None) is not None,
        transparent_background,
    )
    results = []
    result_prompts = []
    result_negative_prompts = []
    result_batches = []
    generation_batches = []
    request_errors = []
    session = studio_image_session()
    try:
        progressbar(task, 10, "提交云端生图任务 ...")
        for request_index, prompt_request in enumerate(prompt_requests, 1):
            if task.user_cancel_action in ("stop", "skip"):
                break
            progressbar(task, 10 + int(request_index * 25 / len(prompt_requests)), f"提交第 {request_index} 个云端请求 ...")
            if task.user_cancel_action in ("stop", "skip"):
                break
            prompt = prompt_request["prompt"]
            rendered_negative_prompt = prompt_request["negative_prompt"]
            request_started = time.perf_counter()
            logger.info(
                "Cloud image final prompt: task_id=%s request_index=%s request_total=%s protocol=%s model=%s prompt=%r negative_prompt=%r",
                getattr(task, "task_id", None),
                request_index,
                len(prompt_requests),
                protocol,
                model,
                prompt,
                rendered_negative_prompt,
            )
            try:
                endpoint = _endpoint(base_url, protocol, bool(image_paths), model=model)
                response = post_image(session, endpoint, headers, protocol, task, prompt, model, size,
                                      image_paths, transparent_background, request_timeout)
            except requests.RequestException as error:
                message = _onethingai_request_error(error, lang) if protocol == "onethingai_v2" else f"请求 {request_index}: {_request_exception_message(error, lang)}"
                request_errors.append(message)
                continue
            if not response.ok:
                if transparent_background:
                    message = _transparent_parameter_error(response, lang)
                    if message:
                        request_errors.append(message.replace(api_key, "[redacted]"))
                        break
                message = _onethingai_http_error(response, getattr(task, "simpleai_lang", None)) if protocol == "onethingai_v2" else _error_message(response)
                request_errors.append(message)
                continue
            try:
                response_data = response.json()
            except ValueError:
                message = _onethingai_text(getattr(task, "simpleai_lang", None), "OneThingAI returned a non-JSON response.") if protocol == "onethingai_v2" else f"请求 {request_index}: API 返回了非 JSON 内容"
                request_errors.append(message)
                continue
            if protocol == "onethingai_v2":
                try:
                    response_data = _onethingai_result(response_data, endpoint, session, headers, task, progressbar)
                except requests.RequestException as error:
                    request_errors.append(_onethingai_request_error(error, getattr(task, "simpleai_lang", None)))
                    continue
                except ValueError as error:
                    request_errors.append(str(error))
                    continue
            if task.user_cancel_action in ("stop", "skip"):
                break
            if protocol == "gemini_native":
                extracted = _extract_gemini_images(response_data)
            else:
                extracted = _extract_chat_images(response_data) if protocol == "openai_chat" else _extract_images(response_data)
            if extracted:
                batch = {"duration_ms": (time.perf_counter() - request_started) * 1000,
                         "count": len(extracted), "paths": []}
                generation_batches.append(batch)
                result_batches.extend([batch] * len(extracted))
                results.extend(extracted)
                result_prompts.extend([prompt] * len(extracted))
                result_negative_prompts.extend([rendered_negative_prompt] * len(extracted))
            else:
                message = _onethingai_text(getattr(task, "simpleai_lang", None), "OneThingAI returned no images.") if protocol == "onethingai_v2" else f"请求 {request_index}: API 返回中没有可识别的图片"
                request_errors.append(message)
        if not results:
            if task.user_cancel_action in ("stop", "skip"):
                return
            raise RuntimeError("；".join(request_errors) if request_errors else "API 返回中没有可识别的图片")
        output_dir = config.get_user_path_outputs(task.user_did)
        paths = []
        download_errors = []
        missing_transparency = False
        for index, (kind, value) in enumerate(results, 1):
            progressbar(task, 35 + int(index * 60 / len(results)), f"保存第 {index} 张图片 ...")
            batch = result_batches[index - 1]
            saving_started = time.perf_counter()
            try:
                raw = value if kind == "bytes" else _download_bytes(value, session)
                rendered_prompt = result_prompts[index - 1] if index - 1 < len(result_prompts) else ""
                rendered_negative_prompt = result_negative_prompts[index - 1] if index - 1 < len(result_negative_prompts) else ""
                task.rendered_negative_prompt = rendered_negative_prompt
                metadata = _build_metadata_entries(task, model, protocol, rendered_prompt, size, len(image_paths))
                metadata_parser = _build_metadata_parser(task, rendered_prompt, rendered_negative_prompt)
                image = _raw_to_array(raw)
                saved_path = _save_with_metadata(task, image, metadata, metadata_parser)
                paths.append(saved_path)
                batch["paths"].append(saved_path)
                if transparent_background:
                    has_transparent_pixels = image.shape[-1] == 4 and bool(np.any(image[:, :, 3] < 255))
                    logger.info(
                        "Cloud image transparency result: task_id=%s index=%s channels=%s has_transparent_pixels=%s",
                        getattr(task, "task_id", None), index, image.shape[-1], has_transparent_pixels,
                    )
                    missing_transparency = missing_transparency or not has_transparent_pixels
            except requests.HTTPError as error:
                download_errors.append(f"第 {index} 张: HTTP {error.response.status_code}" if error.response is not None
                                       else f"第 {index} 张: {error}")
            except requests.RequestException as error:
                download_errors.append(f"第 {index} 张: {_request_exception_message(error, lang)}")
            except (OSError, ValueError) as error:
                download_errors.append(f"第 {index} 张: {error}")
            finally:
                batch["duration_ms"] += (time.perf_counter() - saving_started) * 1000
        for batch in generation_batches:
            record_generation_batch(task, batch["paths"], round(batch["duration_ms"]), output_count=batch["count"])
        task.simpleai_generation_had_output = bool(paths)
        if missing_transparency:
            task.cloud_warning = localized_text(
                {"__lang": lang}, "One or more returned images have no transparent pixels.",
            )
            logger.warning("Cloud image response has no transparent pixels: task_id=%s", getattr(task, "task_id", None))
        if paths:
            yield_result(task, paths, 100, False, censor=False)
        if not paths:
            raise RuntimeError("；".join(download_errors) if download_errors else "生成结果未能保存到本地")
        if request_errors or download_errors:
            task.cloud_error = "；".join(request_errors + download_errors)
            logger.warning("Cloud image task completed partially: %s", task.cloud_error)
    finally:
        session.close()
        if hasattr(task, "rendered_negative_prompt"):
            delattr(task, "rendered_negative_prompt")
        status = "Finished" if task.simpleai_generation_had_output else "Stopped"
        if task.user_cancel_action == "skip":
            status = "Skipped"
        stop_processing(task, started_at, status)
