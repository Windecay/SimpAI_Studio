import copy
import json
import os
import re
import struct
import threading
import time
from pathlib import Path

from modules.llama_cpp_runtime import LLAMA_CPP_N_CTX_MAX, normalize_llama_cpp_n_ctx
from modules.pe_models import prompt_expander_template, prompt_expander_vlm_task
from modules.vlm_reasoning_settings import STRATA_CHAT_EFFORTS, local_efforts


CATALOG_SCHEMA = "simpai.vlm-model-catalog.v1"
GGUF_RUNTIME_CONTEXT_DEFAULT = 8192
STRATA_RUNTIME_CONTEXT_DEFAULT = 65536
GGUF_RUNTIME_CONTEXT_MAX = LLAMA_CPP_N_CTX_MAX
CHAT_CATALOG_TEXT_ENCODER_ARCHITECTURES = frozenset({"qwen3vl_4b", "qwen3vl_8b", "qwen35_9b"})
GGUF_SUPPORTED_VERSIONS = frozenset({2, 3})
GGUF_METADATA_KEYS = frozenset({
    "general.architecture",
    "general.name",
    "general.basename",
    "split.no",
    "split.count",
})
GGUF_VISION_HANDLERS = frozenset({
    "Qwen3.5",
    "Qwen3.6",
    "Qwen3.8",
    "Qwen4",
    "Qwen3-VL",
    "Gemma3",
    "Gemma4",
    "Muse-Glimmer",
    "MiniCPM-v4.5",
    "MiniCPM-v4.6",
    "GLM-4.6V",
    "GLM-4.1V-Thinking",
    "LFM2.5-VL",
    "LFM2-VL",
})
QWEN35_IMAGE_MIN_TOKENS = 1024
QWEN35_IMAGE_TOKEN_HANDLERS = frozenset({"Qwen3.5", "Qwen3.6", "Qwen3.8"})
VISION_STATUS_READY = "ready"
VISION_STATUS_MISSING = "missing"
VISION_STATUS_TEXT_ONLY = "text_only"
GGUF_SCALAR_FORMATS = {
    0: ("B", 1),   # UINT8
    1: ("b", 1),   # INT8
    2: ("H", 2),   # UINT16
    3: ("h", 2),   # INT16
    4: ("I", 4),   # UINT32
    5: ("i", 4),   # INT32
    6: ("f", 4),   # FLOAT32
    7: ("?", 1),   # BOOL
    10: ("Q", 8),  # UINT64
    11: ("q", 8),  # INT64
    12: ("d", 8),  # FLOAT64
}
GGUF_STRING_TYPE = 8
GGUF_ARRAY_TYPE = 9
GGUF_MAX_KEY_BYTES = 1024 * 1024
GGUF_MAX_CAPTURED_STRING_BYTES = 8 * 1024 * 1024
GGUF_MAX_METADATA_ENTRIES = 1_000_000
_GGUF_SPLIT_RE = re.compile(r"^(.*)-(\d{5})-of-(\d{5})(\.gguf)$", re.IGNORECASE)
_MTP_SUFFIX_RE = re.compile(
    r"^(.+)[-_.]mtp[-_.](?:q\d+(?:_[a-z0-9]+)*|(?:b?f|fp)(?:8|16|32))$",
    re.IGNORECASE,
)
_DFLASH_COMPONENT_RE = re.compile(
    r"(?:^|[-_.])(?:dflash2?|draft[-_.]dflash2?)(?:[-_.]|$)",
    re.IGNORECASE,
)
_DFLASH_FAMILY_NOISE = frozenset({
    "abliterated",
    "dflash",
    "dflash2",
    "draft",
    "heretic",
    "uncensored",
})
_CACHE_LOCK = threading.RLock()
_BUILD_LOCK = threading.Lock()
_CACHE = {"key": None, "expires_at": 0.0, "payload": None}
_FILE_CACHE = {"gguf": {}, "safetensors": {}}


def default_image_min_tokens_for_handler(handler):
    """Return the llama.cpp image-token floor required by a known handler family."""
    if str(handler or "").strip() in QWEN35_IMAGE_TOKEN_HANDLERS:
        return QWEN35_IMAGE_MIN_TOKENS
    return 0


def default_image_max_tokens_for_handler(handler):
    """Return the publisher-recommended visual token ceiling for known handlers."""
    if str(handler or "").strip() == "Muse-Glimmer":
        return 4096
    return 0


def _paths(value):
    if not value:
        return []
    values = value if isinstance(value, (list, tuple, set)) else [value]
    result = []
    seen = set()
    for item in values:
        path = os.path.abspath(os.path.expanduser(str(item)))
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _find_file(roots, relative_path):
    relative_path = str(relative_path or "").replace("/", os.sep).replace("\\", os.sep)
    for root in _paths(roots):
        candidate = os.path.abspath(os.path.join(root, relative_path))
        try:
            if os.path.commonpath((root, candidate)) != root:
                continue
        except Exception:
            continue
        if os.path.isfile(candidate):
            return candidate
    return None


def _iter_model_files(roots, extensions):
    extensions = {str(extension).lower() for extension in extensions}
    seen = set()
    for root in _paths(roots):
        if not os.path.isdir(root):
            continue
        try:
            walker = os.walk(root)
            for current, directory_names, file_names in walker:
                directory_names[:] = sorted(
                    name for name in directory_names if not name.startswith(".")
                )
                for file_name in sorted(file_names, key=str.lower):
                    if os.path.splitext(file_name)[1].lower() not in extensions:
                        continue
                    absolute_path = os.path.abspath(os.path.join(current, file_name))
                    key = os.path.normcase(absolute_path)
                    if key in seen:
                        continue
                    seen.add(key)
                    relative_path = os.path.relpath(absolute_path, root).replace("\\", "/")
                    yield root, relative_path, absolute_path
        except (OSError, PermissionError):
            continue


def _gguf_value(field):
    try:
        part_index = field.data[-1]
        value = field.parts[part_index]
    except Exception:
        value = None
    try:
        if hasattr(value, "tolist"):
            value = value.tolist()
        if isinstance(value, (list, tuple)):
            if len(value) == 1:
                value = value[0]
            elif value and all(isinstance(item, int) and 0 <= item <= 255 for item in value):
                try:
                    value = bytes(value).decode("utf-8")
                except UnicodeDecodeError:
                    pass
        if hasattr(value, "item"):
            value = value.item()
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        return value
    except Exception:
        return value


def gguf_int_values(field):
    values = []
    for part_index in getattr(field, "data", []) or []:
        try:
            value = field.parts[part_index]
            if hasattr(value, "tolist"):
                value = value.tolist()
            if isinstance(value, list):
                if len(value) != 1:
                    continue
                value = value[0]
            if hasattr(value, "item"):
                value = value.item()
            values.append(int(value))
        except Exception:
            continue
    return values


def _gguf_read_exact(handle, size):
    size = int(size)
    if size < 0:
        raise ValueError("negative GGUF read size")
    data = handle.read(size)
    if len(data) != size:
        raise EOFError("truncated GGUF header")
    return data


def _gguf_read_uint(handle, endian, fmt):
    size = struct.calcsize(fmt)
    return struct.unpack(f"{endian}{fmt}", _gguf_read_exact(handle, size))[0]


def _gguf_skip_bytes(handle, size, file_size):
    size = int(size)
    if size < 0 or handle.tell() + size > file_size:
        raise ValueError("invalid GGUF metadata length")
    handle.seek(size, os.SEEK_CUR)


def _gguf_read_string(handle, endian, file_size, capture=False, max_bytes=GGUF_MAX_CAPTURED_STRING_BYTES):
    length = int(_gguf_read_uint(handle, endian, "Q"))
    if length > file_size - handle.tell():
        raise ValueError("invalid GGUF string length")
    if not capture or length > int(max_bytes):
        _gguf_skip_bytes(handle, length, file_size)
        return ""
    return _gguf_read_exact(handle, length).decode("utf-8", errors="replace")


def _gguf_skip_value(handle, endian, file_size, value_type, depth=0):
    if depth > 8:
        raise ValueError("GGUF metadata nesting is too deep")
    scalar = GGUF_SCALAR_FORMATS.get(int(value_type))
    if scalar:
        _gguf_skip_bytes(handle, scalar[1], file_size)
        return
    if int(value_type) == GGUF_STRING_TYPE:
        _gguf_read_string(handle, endian, file_size, capture=False)
        return
    if int(value_type) != GGUF_ARRAY_TYPE:
        raise ValueError(f"unknown GGUF metadata type: {value_type}")

    element_type = int(_gguf_read_uint(handle, endian, "I"))
    count = int(_gguf_read_uint(handle, endian, "Q"))
    element_scalar = GGUF_SCALAR_FORMATS.get(element_type)
    if element_scalar:
        _gguf_skip_bytes(handle, element_scalar[1] * count, file_size)
        return
    for _ in range(count):
        _gguf_skip_value(handle, endian, file_size, element_type, depth + 1)


def _gguf_read_value(handle, endian, file_size, value_type):
    scalar = GGUF_SCALAR_FORMATS.get(int(value_type))
    if scalar:
        return _gguf_read_uint(handle, endian, scalar[0]) if scalar[0] != "f" and scalar[0] != "d" else struct.unpack(
            f"{endian}{scalar[0]}", _gguf_read_exact(handle, scalar[1])
        )[0]
    if int(value_type) == GGUF_STRING_TYPE:
        return _gguf_read_string(handle, endian, file_size, capture=True)
    _gguf_skip_value(handle, endian, file_size, value_type)
    return None


def _gguf_metadata_key_needed(key):
    lowered = str(key or "").lower()
    return lowered in GGUF_METADATA_KEYS or lowered.endswith((".context_length", ".block_count"))


def _gguf_detection_metadata_ready(metadata):
    keys = {str(key).lower() for key in (metadata or {})}
    has_architecture = "general.architecture" in keys
    has_identity = bool(keys & {"general.name", "general.basename"})
    has_context = any(key.endswith(".context_length") for key in keys)
    return has_architecture and has_identity and has_context


def read_gguf_metadata(path):
    """Read only GGUF header metadata; do not build tensor indexes or map weights."""
    result = {}
    try:
        with open(path, "rb") as handle:
            file_size = os.fstat(handle.fileno()).st_size
            if _gguf_read_exact(handle, 4) != b"GGUF":
                return {}
            version_bytes = _gguf_read_exact(handle, 4)
            version = struct.unpack("<I", version_bytes)[0]
            endian = "<"
            if version not in GGUF_SUPPORTED_VERSIONS:
                version = struct.unpack(">I", version_bytes)[0]
                endian = ">"
            if version not in GGUF_SUPPORTED_VERSIONS:
                return {}

            _gguf_read_uint(handle, endian, "Q")  # tensor_count; tensor info is intentionally not read
            kv_count = int(_gguf_read_uint(handle, endian, "Q"))
            if kv_count < 0 or kv_count > GGUF_MAX_METADATA_ENTRIES:
                return {}
            for _ in range(kv_count):
                key = _gguf_read_string(
                    handle,
                    endian,
                    file_size,
                    capture=True,
                    max_bytes=GGUF_MAX_KEY_BYTES,
                )
                value_type = int(_gguf_read_uint(handle, endian, "I"))
                needed = _gguf_metadata_key_needed(key)
                value = _gguf_read_value(handle, endian, file_size, value_type) if needed else None
                if value is None and not needed:
                    if _gguf_detection_metadata_ready(result) and str(key).lower().startswith("tokenizer."):
                        break
                    _gguf_skip_value(handle, endian, file_size, value_type)
                elif value is not None:
                    result[key] = value
                if _gguf_detection_metadata_ready(result):
                    break
    except (OSError, EOFError, ValueError, struct.error, UnicodeError):
        return {}
    return result


def _file_signature(path):
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


def _cached_gguf_metadata(path):
    cache_key = os.path.normcase(os.path.abspath(path))
    try:
        signature = _file_signature(path)
    except OSError:
        return {}
    with _CACHE_LOCK:
        cached = _FILE_CACHE["gguf"].get(cache_key)
        if cached and cached[0] == signature:
            return copy.deepcopy(cached[1])
    metadata = read_gguf_metadata(path)
    with _CACHE_LOCK:
        _FILE_CACHE["gguf"][cache_key] = (signature, copy.deepcopy(metadata))
    return metadata


def _metadata_text(metadata, filename):
    values = [filename]
    for key, value in (metadata or {}).items():
        if str(key).lower() in {"general.architecture", "general.name", "general.basename"}:
            values.append(str(value or ""))
    return " ".join(values).lower().replace("_", "-")


def infer_gguf_handler(metadata, filename):
    text = _metadata_text(metadata, filename)
    identity = _metadata_text(
        {key: value for key, value in (metadata or {}).items() if key != "general.architecture"},
        filename,
    )
    if re.search(r"(?<![a-z0-9])qwen-?4(?![a-z0-9])", identity):
        return {"handler": "Qwen4", "family": "Qwen 4"}
    if re.search(r"(?<![a-z0-9])muse[-_.]?glimmer(?![a-z0-9])", text):
        return {"handler": "Muse-Glimmer", "family": "Muse Glimmer"}
    mappings = (
        (("qwen3.8", "qwen38", "qwen-3.8"), "Qwen3.8", "Qwen 3.8"),
        (("qwen3.6", "qwen36", "qwen-3.6"), "Qwen3.6", "Qwen 3.6"),
        (("qwen3.5", "qwen35", "qwen-3.5"), "Qwen3.5", "Qwen 3.5"),
        (("qwen3-vl", "qwen3vl", "qwen-3-vl"), "Qwen3-VL", "Qwen 3 VL"),
        (("gemma-4", "gemma4"), "Gemma4", "Gemma 4"),
        (("gemma-3", "gemma3"), "Gemma3", "Gemma 3"),
        (("minicpm-v-4.6", "minicpmv4.6", "minicpm-v4.6"), "MiniCPM-v4.6", "MiniCPM V 4.6"),
        (("minicpm-v-4.5", "minicpmv4.5", "minicpm-v4.5"), "MiniCPM-v4.5", "MiniCPM V 4.5"),
        (("glm-4.6v", "glm46v"), "GLM-4.6V", "GLM 4.6V"),
        (("glm-4.1v", "glm41v"), "GLM-4.1V-Thinking", "GLM 4.1V"),
        (("lfm2.5-vl", "lfm2.5vl"), "LFM2.5-VL", "LFM 2.5 VL"),
        (("lfm2-vl", "lfm2vl"), "LFM2-VL", "LFM 2 VL"),
    )
    for needles, handler, family in mappings:
        if any(needle in text for needle in needles):
            return {"handler": handler, "family": family}
    return None


TEXT_ONLY_QWEN_CHAT_HANDLERS = frozenset({"Qwen3.5", "Qwen3.6", "Qwen3.8", "Qwen4"})


def runtime_chat_handler_name(handler, has_mmproj):
    handler = str(handler or "")
    if has_mmproj or handler in TEXT_ONLY_QWEN_CHAT_HANDLERS:
        return handler
    return ""


def gguf_vision_expected(handler):
    return str(handler or "").strip() in GGUF_VISION_HANDLERS


def gguf_vision_status(handler, has_mmproj, vision_expected=None):
    expected = gguf_vision_expected(handler) if vision_expected is None else bool(vision_expected)
    if has_mmproj:
        return VISION_STATUS_READY
    return VISION_STATUS_MISSING if expected else VISION_STATUS_TEXT_ONLY


def _gguf_context_window(metadata, default=8192):
    for key, value in (metadata or {}).items():
        if not str(key).lower().endswith(".context_length"):
            continue
        try:
            parsed = int(value)
            if parsed > 0:
                return min(parsed, GGUF_RUNTIME_CONTEXT_MAX)
        except Exception:
            continue
    return int(default)


def gguf_context_window(path, default=8192):
    """Read the model's capacity from cached header metadata, without loading it."""
    return _gguf_context_window(_cached_gguf_metadata(path), default=default)


def _stem_tokens(path):
    stem = os.path.basename(path)
    stem = re.sub(r"\.(?:gguf|safetensors|bin|pt|pth|ckpt)$", "", stem, flags=re.IGNORECASE).lower()
    stem = re.sub(r"mmproj|projector|vision", " ", stem)
    stem = re.sub(r"\b(?:q\d+(?:_[a-z0-9]+)*|f16|f32|bf16|fp16|fp8|int\d+)\b", " ", stem)
    return {
        token
        for token in re.split(r"[^a-z0-9.]+", stem)
        if len(token) > 2 and token not in {"gguf", "model", "instruct"}
    }


def is_visual_component_filename(filename):
    name = os.path.basename(str(filename or "")).lower()
    if "mmproj" in name or "projector" in name:
        return True
    return bool(re.search(r"(?<![a-z0-9])vision(?![a-z0-9])", name))


def is_mtp_component_filename(filename):
    name = os.path.basename(str(filename or "")).lower()
    return name.startswith(("mtp-", "mtp_")) or bool(
        _MTP_SUFFIX_RE.fullmatch(os.path.splitext(name)[0])
    )


def is_dflash_component_filename(filename):
    name = os.path.basename(str(filename or ""))
    stem = os.path.splitext(name)[0]
    return bool(_DFLASH_COMPONENT_RE.search(stem))


def is_ple_component_filename(filename):
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].lower()
    return bool(re.search(r"(?:^|[-_.])(?:ple|ngram)(?:$|[-_.])", stem))


def gguf_split_paths(path):
    path = os.fspath(path)
    match = _GGUF_SPLIT_RE.fullmatch(os.path.basename(path))
    if not match:
        return [path]
    index, count = int(match.group(2)), int(match.group(3))
    if count < 2 or not 1 <= index <= count:
        return [path]
    stem, extension = match.group(1), match.group(4)
    return [
        os.path.join(os.path.dirname(path), f"{stem}-{part:05d}-of-{count:05d}{extension}")
        for part in range(1, count + 1)
    ]


def _gguf_model_stem(filename):
    stem = os.path.basename(str(filename or "")).lower()
    if stem.endswith(".gguf"):
        stem = stem[:-5]
    stem = re.sub(r"-\d{5}-of-\d{5}$", "", stem)
    return re.sub(r"[-_.](?:q\d+(?:_[a-z0-9]+)*|(?:b?f|fp)(?:8|16|32))$", "", stem)


def _mtp_component_base(filename):
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0]
    if stem.lower().startswith(("mtp-", "mtp_")):
        return _gguf_model_stem(stem[4:])
    match = _MTP_SUFFIX_RE.fullmatch(stem)
    return _gguf_model_stem(match.group(1)) if match else ""


def _dflash_family_tokens(filename):
    return _stem_tokens(filename) - _DFLASH_FAMILY_NOISE


def _dflash_precision_rank(path):
    name = os.path.basename(str(path or "")).lower()
    # The publisher's Muse Glimmer example uses Q4_0. Prefer it when several
    # compatible draft quantizations are present in the same model directory.
    ranks = (
        (r"(?:^|[-_.])q4_0(?:$|[-_.])", 5),
        (r"(?:^|[-_.])q4_k_m(?:$|[-_.])", 4),
        (r"(?:^|[-_.])q5_k_m(?:$|[-_.])", 3),
        (r"(?:^|[-_.])q6_k(?:$|[-_.])", 2),
        (r"(?:^|[-_.])q8_0(?:$|[-_.])", 1),
    )
    for pattern, rank in ranks:
        if re.search(pattern, name):
            return rank
    return 0


def _best_dflash_candidate(paths):
    ordered = sorted(paths, key=lambda path: (-_dflash_precision_rank(path), path.lower()))
    if len(ordered) == 1:
        return ordered[0]
    if _dflash_precision_rank(ordered[0]) > _dflash_precision_rank(ordered[1]):
        return ordered[0]
    return None


def select_dflash_for_model(model_path, candidates):
    """Pair a DFlash/DFlash2 draft GGUF with its target model in the same directory."""
    model_path = os.path.abspath(os.fspath(model_path))
    directory = os.path.dirname(model_path)
    paths = sorted({
        os.path.abspath(os.fspath(path))
        for path in candidates
        if os.path.dirname(os.path.abspath(os.fspath(path))) == directory
        and str(path).lower().endswith(".gguf")
    }, key=str.lower)
    main_paths = [
        path for path in paths
        if not is_visual_component_filename(path)
        and not is_mtp_component_filename(path)
        and not is_dflash_component_filename(path)
        and not is_ple_component_filename(path)
        and os.path.normcase(gguf_split_paths(path)[0]) == os.path.normcase(path)
    ]
    if os.path.normcase(model_path) not in {os.path.normcase(path) for path in main_paths}:
        return None
    sidecars = [path for path in paths if is_dflash_component_filename(path)]
    if not sidecars:
        return None
    model_tokens = _dflash_family_tokens(model_path)
    exact = [
        path for path in sidecars
        if model_tokens and _dflash_family_tokens(path) == model_tokens
    ]
    if exact:
        return _best_dflash_candidate(exact)
    if len(main_paths) == 1 and len(sidecars) == 1:
        sidecar_tokens = _dflash_family_tokens(sidecars[0])
        if model_tokens & sidecar_tokens:
            return sidecars[0]
    return None


def select_mtp_for_model(model_path, candidates):
    model_path = os.path.abspath(os.fspath(model_path))
    directory = os.path.dirname(model_path)
    paths = sorted({
        os.path.abspath(os.fspath(path))
        for path in candidates
        if os.path.dirname(os.path.abspath(os.fspath(path))) == directory
        and str(path).lower().endswith(".gguf")
    }, key=str.lower)
    main_paths = [
        path for path in paths
        if not is_visual_component_filename(path)
        and not is_mtp_component_filename(path)
        and not is_ple_component_filename(path)
        and os.path.normcase(gguf_split_paths(path)[0]) == os.path.normcase(path)
    ]
    if os.path.normcase(model_path) not in {os.path.normcase(path) for path in main_paths}:
        return None
    sidecars = [path for path in paths if is_mtp_component_filename(path)]
    exact = [path for path in sidecars if _mtp_component_base(path) == _gguf_model_stem(model_path)]
    if len(exact) == 1:
        return exact[0]
    if exact or len(main_paths) != 1:
        return None
    directory_matches = [
        path for path in sidecars
        if _mtp_component_base(path) == _gguf_model_stem(os.path.basename(directory))
    ]
    if len(directory_matches) == 1:
        return directory_matches[0]
    detected = infer_gguf_handler({}, os.path.basename(model_path))
    if detected and detected["handler"] == "Qwen4" and len(sidecars) == 1:
        stem = os.path.splitext(os.path.basename(sidecars[0]))[0]
        if re.fullmatch(r"mtp[-_.](?:q\d+(?:_[a-z0-9]+)*|(?:b?f|fp)(?:8|16|32))", stem, re.I):
            return sidecars[0]
    return None


def select_qwen4_ple_for_model(model_path, candidates):
    model_path = os.path.abspath(os.fspath(model_path))
    directory = os.path.dirname(model_path)
    paths = sorted({
        os.path.abspath(os.fspath(path)) for path in candidates
        if os.path.dirname(os.path.abspath(os.fspath(path))) == directory
        and str(path).lower().endswith(".gguf")
    }, key=str.lower)
    mains = [
        path for path in paths
        if not is_visual_component_filename(path)
        and not is_mtp_component_filename(path)
        and not is_ple_component_filename(path)
        and os.path.normcase(gguf_split_paths(path)[0]) == os.path.normcase(path)
    ]
    if os.path.normcase(model_path) not in {os.path.normcase(path) for path in mains}:
        return None
    sidecars = [path for path in paths if is_ple_component_filename(path)]
    exact = []
    for path in sidecars:
        stem = _gguf_model_stem(path)
        stem = re.sub(r"^ple[-_.]|[-_.]ple$", "", stem, flags=re.I)
        if stem == _gguf_model_stem(model_path):
            exact.append(path)
    if len(exact) == 1:
        return exact[0]
    if exact or len(mains) != 1 or len(sidecars) != 1:
        return None
    return sidecars[0]


def _mmproj_precision_rank(path):
    name = os.path.basename(str(path or "")).lower()
    if re.search(r"(?<![a-z0-9])q8(?:[_-]?[a-z0-9]+)?(?=[._-]|$)", name):
        return 2
    if re.search(r"(?<![a-z0-9])(?:f16|fp16|bf16)(?=[._-]|$)", name):
        return 1
    return 0


def select_mmproj_for_model(model_path, candidates):
    candidates = sorted({os.path.abspath(path) for path in candidates}, key=str.lower)
    if len(candidates) == 1:
        return candidates[0]
    model_tokens = _stem_tokens(model_path) | _stem_tokens(os.path.dirname(model_path))
    scored = []
    for candidate in candidates:
        candidate_tokens = _stem_tokens(candidate) | _stem_tokens(os.path.dirname(candidate))
        score = len(model_tokens & candidate_tokens)
        scored.append((score, candidate))
    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    if not scored or scored[0][0] <= 0:
        return None
    best_score = scored[0][0]
    best_candidates = [path for score, path in scored if score == best_score]
    if len(best_candidates) == 1:
        return best_candidates[0]
    ranked = sorted(
        best_candidates,
        key=lambda path: (-_mmproj_precision_rank(path), path.lower()),
    )
    best_rank = _mmproj_precision_rank(ranked[0])
    if best_rank > _mmproj_precision_rank(ranked[1]):
        return ranked[0]
    return None


def read_safetensors_header(path, max_header_bytes=64 * 1024 * 1024):
    with open(path, "rb") as handle:
        raw_length = handle.read(8)
        if len(raw_length) != 8:
            return {}
        header_length = struct.unpack("<Q", raw_length)[0]
        if header_length <= 0 or header_length > int(max_header_bytes):
            return {}
        raw_header = handle.read(header_length)
    try:
        data = json.loads(raw_header.decode("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _tensor_shape(header, key):
    value = header.get(key) if isinstance(header, dict) else None
    shape = value.get("shape") if isinstance(value, dict) else None
    return tuple(int(item) for item in shape) if isinstance(shape, list) else ()


def infer_text_encoder_recipe(header, filename=""):
    keys = set(header.keys()) if isinstance(header, dict) else set()
    lower_name = str(filename or "").lower()
    if "model.visual.deepstack_merger_list.0.norm.weight" in keys:
        output_shape = _tensor_shape(header, "model.visual.merger.linear_fc2.weight")
        is_4b = bool(output_shape and output_shape[0] == 2560)
        if "krea" in lower_name:
            clip_type = "krea2"
        elif "joy" in lower_name:
            clip_type = "joyimage"
        elif "ideogram" in lower_name:
            clip_type = "ideogram4"
        elif "boogu" in lower_name:
            clip_type = "boogu"
        else:
            clip_type = "stable_diffusion"
        return {
            "architecture": "qwen3vl_4b" if is_4b else "qwen3vl_8b",
            "family": "Qwen 3 VL 4B" if is_4b else "Qwen 3 VL 8B",
            "clip_type": clip_type,
            "capabilities": ["text", "image"],
            "context_window": 32768,
        }
    if "model.language_model.layers.0.linear_attn.A_log" in keys:
        shape = _tensor_shape(header, "model.language_model.layers.0.input_layernorm.weight")
        size = {1024: "0.8B", 2560: "4B", 4096: "9B", 5120: "27B"}.get(shape[0] if shape else 0, "2B")
        if size == "9B":
            head_shape = _tensor_shape(header, "lm_head.weight") or _tensor_shape(header, "model.lm_head.weight")
            if len(head_shape) != 2 or head_shape[0] <= 0 or head_shape[1] != shape[0]:
                return None
        has_vision = any(key.startswith("model.visual.") for key in keys)
        return {
            "architecture": f"qwen35_{size.lower()}",
            "family": f"Qwen 3.5 {size}",
            "clip_type": "stable_diffusion",
            "capabilities": ["text", "image"] if has_vision else ["text"],
            "context_window": 32768,
        }
    if "model.layers.0.post_feedforward_layernorm.weight" in keys:
        if "model.layers.59.self_attn.q_norm.weight" in keys:
            family, architecture = "Gemma 4 31B", "gemma4_31b"
        elif "model.layers.47.self_attn.q_norm.weight" in keys and "model.layers.5.self_attn.v_proj.weight" not in keys:
            family, architecture = "Gemma 4 12B", "gemma4_12b"
        elif "model.layers.41.self_attn.q_norm.weight" in keys and "model.layers.47.self_attn.q_norm.weight" not in keys:
            family, architecture = "Gemma 4 E4B", "gemma4_e4b"
        elif "model.layers.34.self_attn.q_norm.weight" in keys and "model.layers.41.self_attn.q_norm.weight" not in keys:
            family, architecture = "Gemma 4 E2B", "gemma4_e2b"
        elif "model.layers.47.self_attn.q_norm.weight" in keys:
            has_vision = any("vision" in key.lower() or "multi_modal_projector" in key.lower() for key in keys)
            return {
                "architecture": "gemma3_12b",
                "family": "Gemma 3 12B",
                "clip_type": "ltxv",
                "capabilities": ["text", "image"] if has_vision else ["text"],
                "context_window": 32768,
            }
        elif "model.layers.0.self_attn.q_norm.weight" in keys:
            has_vision = "vision_model.embeddings.patch_embedding.weight" in keys
            return {
                "architecture": "gemma3_4b_vision" if has_vision else "gemma3_4b",
                "family": "Gemma 3 4B Vision" if has_vision else "Gemma 3 4B",
                "clip_type": "lumina2",
                "capabilities": ["text", "image"] if has_vision else ["text"],
                "context_window": 32768,
            }
        else:
            return None
        has_vision = any("vision" in key.lower() or "multimodal" in key.lower() for key in keys)
        return {
            "architecture": architecture,
            "family": family,
            "clip_type": "stable_diffusion",
            "capabilities": ["text", "image"] if has_vision else ["text"],
            "context_window": 32768,
        }
    if "model.layers.0.post_attention_layernorm.weight" in keys and "model.layers.0.self_attn.q_norm.weight" in keys:
        shape = _tensor_shape(header, "model.layers.0.post_attention_layernorm.weight")
        sizes = {1024: "0.6B", 2048: "2B", 2560: "4B", 4096: "8B"}
        size = sizes.get(shape[0] if shape else 0)
        if size:
            if size == "8B" and "model.lm_head.weight" not in keys:
                return None
            return {
                "architecture": f"qwen3_{size.lower()}",
                "family": f"Qwen 3 {size}",
                "clip_type": "stable_diffusion",
                "capabilities": ["text"],
                "context_window": 32768,
            }
    return None


def _cached_text_encoder_recipe(path):
    cache_key = os.path.normcase(os.path.abspath(path))
    try:
        signature = _file_signature(path)
    except OSError:
        return None
    with _CACHE_LOCK:
        cached = _FILE_CACHE["safetensors"].get(cache_key)
        if cached and cached[0] == signature:
            return copy.deepcopy(cached[1])
    try:
        header = read_safetensors_header(path)
    except (OSError, PermissionError):
        recipe = None
    else:
        recipe = infer_text_encoder_recipe(header, os.path.basename(path))
    with _CACHE_LOCK:
        _FILE_CACHE["safetensors"][cache_key] = (signature, copy.deepcopy(recipe))
    return recipe


def _display_label(group, label):
    return f"[{group}] {label}"


def curated_gguf_files(config, roots):
    """Resolve a numbered GGUF next to its first shard, including during partial downloads."""
    from modules import qwen4_unbound
    folder = config["model"]
    sizes = config["model_sizes"]
    roots = qwen4_unbound.package_dirs(_paths(roots), config["model_file"])
    for name, size in sizes.items():
        rel = f"{folder}/{name}"
        path = _find_file(roots, rel)
        try:
            complete = bool(path and os.path.isfile(path) and os.path.getsize(path) == size)
        except OSError:
            complete = False
        yield name, rel, path if complete else None


def _strata_second_choices(path, root):
    from modules.strata_components import second_shards
    matches = second_shards(path)
    if matches is None:
        return None
    base = Path(root).resolve()
    return [Path(p).relative_to(base).as_posix() for p in matches if Path(p).is_relative_to(base)]


def _strata_ple_choices(path, root):
    from modules.strata_components import ple_tables
    matches = ple_tables(path)
    base = Path(root).resolve()
    return [Path(p).relative_to(base).as_posix() for p in matches if Path(p).is_relative_to(base)]


def _curated_item(version, config, llm_roots, text_encoder_roots):
    backend = str(config.get("backend") or ("llamacpp" if config.get("is_llamacpp") else "transformers"))
    source_catalog = str(config.get("source_catalog") or ("LLM" if backend == "llamacpp" else "llms"))
    capabilities = list(config.get("capabilities") or (["text", "image"] if backend == "llamacpp" else ["text"]))
    default_context = int(config.get("n_ctx") or GGUF_RUNTIME_CONTEXT_DEFAULT)
    configured_context_window = config.get("context_window")
    context_window = int(configured_context_window or default_context)
    resolved_files = []
    expected_files = []
    vision_available = False
    dflash_relative = ""
    dflash_available = False
    if backend == "llamacpp":
        model_name = str(config.get("model") or "")
        names = list((config.get("model_urls") or {}).keys())
        if not names and config.get("gguf_file"):
            names.append(config["gguf_file"])
        if config.get("mmproj_file") and config["mmproj_file"] not in names:
            names.append(config["mmproj_file"])
        gguf_name = str(config.get("gguf_file") or "").replace("\\", "/")
        mmproj_name = str(config.get("mmproj_file") or "").replace("\\", "/")
        dflash_name = str(config.get("dflash_file") or "").replace("\\", "/")
        checked = {name: path for name, _, path in curated_gguf_files(config, llm_roots)} if config.get("model_sizes") else None
        for name in names:
            relative_path = os.path.join(model_name, str(name)).replace("\\", "/")
            expected_files.append(relative_path)
            found = checked.get(name) if checked is not None else _find_file(llm_roots, relative_path)
            if found:
                resolved_files.append(found)
                normalized_name = str(name).replace("\\", "/")
                if not configured_context_window and normalized_name == gguf_name:
                    context_window = gguf_context_window(found, default=default_context)
                if mmproj_name and (normalized_name == mmproj_name or normalized_name.endswith(f"/{mmproj_name}")):
                    vision_available = True
        if dflash_name:
            if "/" in dflash_name:
                dflash_relative = dflash_name
            elif model_name:
                dflash_relative = f"{model_name}/{dflash_name}"
            else:
                dflash_relative = dflash_name
            dflash_found = _find_file(llm_roots, dflash_relative)
            if dflash_found:
                dflash_expected_size = int(config.get("dflash_size") or 0)
                try:
                    dflash_available = bool(
                        not dflash_expected_size
                        or os.path.getsize(dflash_found) == dflash_expected_size
                    )
                except OSError:
                    dflash_available = False
            if not dflash_available and dflash_relative:
                target_relative = str(config.get("model_file") or "").replace("\\", "/")
                if not target_relative and config.get("gguf_file"):
                    target_relative = f"{model_name}/{config['gguf_file']}".strip("/")
                for root in _paths(llm_roots):
                    if not target_relative:
                        continue
                    model_candidate = os.path.join(root, target_relative)
                    model_directory = os.path.dirname(model_candidate)
                    if not os.path.isdir(model_directory):
                        continue
                    selected = select_dflash_for_model(
                        model_candidate,
                        [
                            os.path.join(model_directory, filename)
                            for filename in os.listdir(model_directory)
                            if filename.lower().endswith(".gguf")
                        ],
                    )
                    if selected and os.path.basename(selected) != os.path.basename(dflash_name):
                        dflash_relative = os.path.relpath(selected, root).replace("\\", "/")
                        dflash_available = True
                        break
    elif backend == "comfy_textgen":
        clip_name = str(config.get("clip_name") or config.get("model_file") or config.get("model") or "")
        expected_files.append(clip_name.replace("\\", "/"))
        found = _find_file(text_encoder_roots, clip_name)
        if found:
            resolved_files.append(found)
    else:
        model_name = str(config.get("model") or "")
        model_file = str(config.get("model_file") or model_name)
        expected_files.append(os.path.join(model_name, model_file).replace("\\", "/"))
    installed = bool(expected_files) and len(resolved_files) == len(expected_files)
    group = "推荐" if config.get("recommended", True) else ("LLM/GGUF" if backend == "llamacpp" else "Text Encoder")
    label = str(config.get("label") or version)
    urls = config.get("model_urls") or ({config.get("clip_name") or config.get("model_file"): config.get("model_url")} if config.get("model_url") else {})
    if backend == "llamacpp":
        handler = str(config.get("chat_handler") or config.get("architecture") or "")
        vision_expected = bool(config["vision_expected"]) if "vision_expected" in config else bool(
            config.get("mmproj_file") or "image" in capabilities or gguf_vision_expected(handler)
        )
        vision_status = gguf_vision_status(
            handler,
            vision_available,
            vision_expected=vision_expected,
        )
    else:
        vision_expected = "image" in capabilities
        vision_available = vision_expected
        vision_status = VISION_STATUS_READY if vision_available else VISION_STATUS_TEXT_ONLY
    runtime_config = copy.deepcopy(config)
    runtime_config.update({
        "vision_expected": vision_expected,
        "vision_available": vision_available,
        "vision_status": vision_status,
    })
    if backend == "llamacpp" and dflash_relative:
        runtime_config["dflash_file"] = dflash_relative
        runtime_config["dflash_available"] = dflash_available
        if dflash_name and os.path.basename(dflash_relative) != os.path.basename(dflash_name):
            # The configured draft was unavailable and a compatible sibling
            # quantization was selected; its byte size is not the configured one.
            runtime_config["dflash_size"] = 0
    if backend == "llamacpp":
        context_window = normalize_llama_cpp_n_ctx(context_window)
        runtime_config["context_window"] = context_window
        runtime_config["n_ctx"] = normalize_llama_cpp_n_ctx(default_context, maximum=context_window)
        if "image_max_tokens" not in runtime_config:
            runtime_config["image_max_tokens"] = (
                default_image_max_tokens_for_handler(handler)
                if vision_available else 0
            )
        if checked and not installed and config.get("architecture") == "Qwen4" and checked.get(gguf_name):
            parts = gguf_split_paths(checked[gguf_name])
            if len(parts) == 2 and [n for n, path in checked.items() if not path] == [Path(parts[1]).name]:
                base = Path(parts[0]).parents[len(Path(config["model_file"]).parts) - 1]
                choices = _strata_second_choices(parts[0], base)
                ple_choices = _strata_ple_choices(parts[0], base)
                if choices:
                    runtime_config["strata_second_choices"] = choices
                if ple_choices:
                    runtime_config["strata_ple_choices"] = ple_choices
    return {
        "id": version,
        "label": label,
        "display_label": _display_label(group, label),
        "group": group,
        "backend": backend,
        "source_catalog": source_catalog,
        "architecture": str(config.get("architecture") or config.get("chat_handler") or ""),
        "capabilities": capabilities,
        "context_window": context_window,
        "installed": installed,
        "downloadable": bool(urls),
        "recommended": bool(config.get("recommended", True)),
        "vision_expected": vision_expected,
        "vision_available": vision_available,
        "vision_status": vision_status,
        "dflash_available": dflash_available if backend == "llamacpp" else False,
        "dflash_file": dflash_relative if backend == "llamacpp" else "",
        "expected_files": expected_files,
        "runtime_config": runtime_config,
        "aliases": list(config.get("aliases") or []),
        "resolved_files": [os.path.normcase(path) for path in resolved_files],
    }


def _scan_gguf_items(llm_roots, claimed_paths):
    rows = []
    grouped = {}
    projectors_by_root = {}
    for root, relative_path, absolute_path in _iter_model_files(llm_roots, {".gguf"}):
        if _cached_gguf_metadata(absolute_path).get("general.architecture") == "controlvector":
            continue
        grouped.setdefault(os.path.dirname(absolute_path), []).append((root, relative_path, absolute_path))
        if is_visual_component_filename(absolute_path):
            root_key = os.path.normcase(os.path.abspath(root))
            projectors_by_root.setdefault(root_key, []).append(absolute_path)
    for directory, entries in grouped.items():
        entry_paths = [absolute for _, _, absolute in entries]
        qwen4_models = []
        for path in entry_paths:
            if (
                is_visual_component_filename(path)
                or is_mtp_component_filename(path)
                or is_dflash_component_filename(path)
                or is_ple_component_filename(path)
                or os.path.normcase(gguf_split_paths(path)[0]) != os.path.normcase(path)
            ):
                continue
            detected = infer_gguf_handler({}, os.path.basename(path))
            if not detected:
                detected = infer_gguf_handler(_cached_gguf_metadata(path), os.path.basename(path))
            if detected and detected["handler"] == "Qwen4":
                qwen4_models.append(path)
        ple_by_model = {
            os.path.normcase(path): select_qwen4_ple_for_model(path, entry_paths)
            for path in qwen4_models
        }
        mtp_by_model = {
            os.path.normcase(path): select_mtp_for_model(path, entry_paths)
            for path in entry_paths
            if not is_visual_component_filename(path)
            and not is_mtp_component_filename(path)
            and not is_dflash_component_filename(path)
            and not (qwen4_models and is_ple_component_filename(path))
            and os.path.normcase(gguf_split_paths(path)[0]) == os.path.normcase(path)
        }
        dflash_by_model = {
            os.path.normcase(path): select_dflash_for_model(path, entry_paths)
            for path in entry_paths
            if not is_visual_component_filename(path)
            and not is_mtp_component_filename(path)
            and not is_dflash_component_filename(path)
            and not (qwen4_models and is_ple_component_filename(path))
            and os.path.normcase(gguf_split_paths(path)[0]) == os.path.normcase(path)
        }
        paired_mtp_paths = {
            os.path.normcase(path) for path in mtp_by_model.values() if path
        }
        paired_dflash_paths = {
            os.path.normcase(path) for path in dflash_by_model.values() if path
        }
        for root, relative_path, absolute_path in entries:
            shard_paths = gguf_split_paths(absolute_path)
            if (
                is_visual_component_filename(absolute_path)
                or is_dflash_component_filename(absolute_path)
                or (qwen4_models and is_ple_component_filename(absolute_path))
                or os.path.normcase(absolute_path) in paired_mtp_paths
                or os.path.normcase(absolute_path) in paired_dflash_paths
                or os.path.normcase(absolute_path) in claimed_paths
                or os.path.normcase(shard_paths[0]) != os.path.normcase(absolute_path)
            ):
                continue
            filename = os.path.basename(absolute_path)
            metadata = {}
            detected = infer_gguf_handler(metadata, filename)
            if not detected:
                metadata = _cached_gguf_metadata(absolute_path)
                detected = infer_gguf_handler(metadata, filename)
            if not detected:
                continue
            if not metadata:
                metadata = _cached_gguf_metadata(absolute_path)
            if metadata.get("split.no", 0) != 0:
                continue  # A renamed second shard is not a standalone model.
            projectors = [
                absolute
                for _, _, absolute in entries
                if is_visual_component_filename(absolute)
            ]
            if not projectors:
                model_tokens = _stem_tokens(absolute_path) | _stem_tokens(directory)
                projectors = [
                    candidate
                    for candidate in projectors_by_root.get(
                        os.path.normcase(os.path.abspath(root)), []
                    )
                    if model_tokens & _stem_tokens(os.path.dirname(candidate))
                ]
            mmproj_path = select_mmproj_for_model(absolute_path, projectors)
            mmproj_relative = os.path.relpath(mmproj_path, root).replace("\\", "/") if mmproj_path else ""
            mtp_path = mtp_by_model.get(os.path.normcase(absolute_path))
            mtp_relative = os.path.relpath(mtp_path, root).replace("\\", "/") if mtp_path else ""
            dflash_path = dflash_by_model.get(os.path.normcase(absolute_path))
            dflash_relative = os.path.relpath(dflash_path, root).replace("\\", "/") if dflash_path else ""
            ple_path = ple_by_model.get(os.path.normcase(absolute_path))
            ple_relative = os.path.relpath(ple_path, root).replace("\\", "/") if ple_path else ""
            context_window = _gguf_context_window(metadata)
            model_dir = os.path.dirname(relative_path).replace("\\", "/")
            if model_dir == ".":
                model_dir = ""
            version_id = f"llamacpp:LLM:{relative_path}"
            shard_relative_paths = [
                os.path.relpath(path, root).replace("\\", "/") for path in shard_paths
            ]
            capabilities = ["text", "image"] if mmproj_path else ["text"]
            group = "VLM/GGUF" if mmproj_path else "LLM/GGUF"
            vision_expected = gguf_vision_expected(detected["handler"])
            vision_available = bool(mmproj_path)
            vision_status = gguf_vision_status(
                detected["handler"],
                vision_available,
                vision_expected=vision_expected,
            )
            config = {
                "model": model_dir,
                "backend": "llamacpp",
                "is_llamacpp": True,
                "chat_handler": runtime_chat_handler_name(detected["handler"], bool(mmproj_path)),
                "gguf_file": os.path.basename(relative_path),
                "model_file": relative_path,
                "mmproj_file": mmproj_relative,
                "mtp_file": mtp_relative,
                "n_ctx": min(context_window, GGUF_RUNTIME_CONTEXT_DEFAULT),
                "context_window": context_window,
                "image_min_tokens": (
                    default_image_min_tokens_for_handler(detected["handler"])
                    if mmproj_path else 0
                ),
                "image_max_tokens": (
                    default_image_max_tokens_for_handler(detected["handler"])
                    if mmproj_path else 0
                ),
                "source_catalog": "LLM",
                "capabilities": capabilities,
                "vision_expected": vision_expected,
                "vision_available": vision_available,
                "vision_status": vision_status,
                "dflash_available": bool(dflash_path),
                "dflash_file": dflash_relative,
                "recommended": False,
            }
            if ple_relative:
                config["ple_file"] = ple_relative
            installed = all(os.path.isfile(path) for path in shard_paths)
            if (detected["handler"] == "Qwen4" and metadata.get("general.architecture") == "qwen4exp"
                    and (len(shard_paths) == 1 or not installed)):
                matches = _strata_second_choices(absolute_path, root)
                ple_matches = _strata_ple_choices(absolute_path, root)
                if matches is not None or ple_matches:
                    # Only Strata can supply another name to the native loader.
                    installed = False
                    if matches is not None:
                        config["strata_second_choices"] = matches
                    if ple_matches:
                        config["strata_ple_choices"] = ple_matches
            label = f"{detected['family']} · {os.path.basename(relative_path)}"
            rows.append({
                "id": version_id,
                "label": label,
                "display_label": _display_label(group, label),
                "group": group,
                "backend": "llamacpp",
                "source_catalog": "LLM",
                "architecture": detected["handler"],
                "capabilities": capabilities,
                "context_window": context_window,
                "installed": installed,
                "downloadable": False,
                "recommended": False,
                "vision_expected": vision_expected,
                "vision_available": vision_available,
                "vision_status": vision_status,
                "dflash_available": bool(dflash_path),
                "dflash_file": dflash_relative,
                "expected_files": shard_relative_paths + ([mmproj_relative] if mmproj_relative else [])
                + ([ple_relative] if ple_relative else []),
                "runtime_config": config,
                "aliases": [f"llamacpp:LLM:{path}" for path in shard_relative_paths[1:]],
                "resolved_files": [
                    os.path.normcase(path) for path in shard_paths if os.path.isfile(path)
                ] + ([os.path.normcase(mmproj_path)] if mmproj_path else [])
                + ([os.path.normcase(ple_path)] if ple_path else []),
            })
    return rows


def _scan_text_encoder_items(text_encoder_roots, claimed_paths):
    rows = []
    for _, relative_path, absolute_path in _iter_model_files(text_encoder_roots, {".safetensors"}):
        if os.path.normcase(absolute_path) in claimed_paths:
            continue
        recipe = _cached_text_encoder_recipe(absolute_path)
        if not recipe:
            continue
        if recipe.get("architecture") not in CHAT_CATALOG_TEXT_ENCODER_ARCHITECTURES:
            continue
        version_id = f"comfy:text_encoders:{relative_path}"
        pe_task = prompt_expander_vlm_task(version_id)
        pe_metadata = {
            "prompt_enhancer_task": pe_task,
            "recommended_chat_mode": "raw",
            "default_system_prompt_template_id": prompt_expander_template(pe_task),
        } if pe_task else {}
        capabilities = list(recipe["capabilities"])
        config = {
            **pe_metadata,
            "model": relative_path,
            "model_file": relative_path,
            "clip_name": relative_path,
            "clip_type": recipe["clip_type"],
            "backend": "comfy_textgen",
            "is_llamacpp": False,
            "source_catalog": "text_encoders",
            "architecture": recipe["architecture"],
            "capabilities": capabilities,
            "vision_expected": "image" in capabilities,
            "vision_available": "image" in capabilities,
            "vision_status": VISION_STATUS_READY if "image" in capabilities else VISION_STATUS_TEXT_ONLY,
            "n_ctx": int(recipe["context_window"]),
            "recommended": False,
        }
        label = f"{recipe['family']} · {os.path.basename(relative_path)}"
        rows.append({
            "id": version_id,
            **pe_metadata,
            "label": label,
            "display_label": _display_label("Text Encoder", label),
            "group": "Text Encoder",
            "backend": "comfy_textgen",
            "source_catalog": "text_encoders",
            "architecture": recipe["architecture"],
            "capabilities": capabilities,
            "context_window": int(recipe["context_window"]),
            "installed": True,
            "downloadable": False,
            "recommended": False,
            "vision_expected": "image" in capabilities,
            "vision_available": "image" in capabilities,
            "vision_status": VISION_STATUS_READY if "image" in capabilities else VISION_STATUS_TEXT_ONLY,
            "expected_files": [relative_path],
            "runtime_config": config,
            "aliases": [],
            "resolved_files": [os.path.normcase(absolute_path)],
        })
    return rows


def build_model_catalog(
    curated_configs,
    default_version,
    custom_version,
    llm_roots,
    text_encoder_roots,
    refresh=False,
    include_dynamic=True,
):
    llm_roots = _paths(llm_roots)
    text_encoder_roots = _paths(text_encoder_roots)
    curated_configs = curated_configs if isinstance(curated_configs, dict) else {}
    strata_installed = None
    glimmer_installed = False
    if include_dynamic:
        from modules import strata_runtime
        strata_installed = strata_runtime.available()
        glimmer_installed = strata_installed and strata_runtime.glimmer_available()
    cache_key = (
        tuple(curated_configs.keys()),
        tuple(os.path.normcase(path) for path in llm_roots),
        tuple(os.path.normcase(path) for path in text_encoder_roots),
        str(default_version),
        str(custom_version),
        bool(include_dynamic),
        strata_installed,
        glimmer_installed,
    )
    now = time.monotonic()
    with _CACHE_LOCK:
        if not refresh and _CACHE["key"] == cache_key and now < _CACHE["expires_at"] and _CACHE["payload"]:
            return copy.deepcopy(_CACHE["payload"])

    with _BUILD_LOCK:
        with _CACHE_LOCK:
            now = time.monotonic()
            if not refresh and _CACHE["key"] == cache_key and now < _CACHE["expires_at"] and _CACHE["payload"]:
                return copy.deepcopy(_CACHE["payload"])

        items = [
            _curated_item(version, config, llm_roots, text_encoder_roots)
            for version, config in curated_configs.items()
        ]
        if include_dynamic:
            claimed_paths = {
                path
                for item in items
                for path in item.get("resolved_files") or []
            }
            curated_ggufs = [row for row in items if row["backend"] == "llamacpp"
                             and row["architecture"] in ("Qwen3.8", "Qwen4", "Muse-Glimmer", "Muse Glimmer")
                             and row["runtime_config"].get("model_file")]
            for row in curated_ggufs:
                # Also claim incomplete files so a truncated shard is not offered as a second, installed model.
                claimed_paths.update(os.path.normcase(os.path.join(root, row["runtime_config"]["model_file"]))
                                     for root in llm_roots)
            gguf_items = _scan_gguf_items(llm_roots, claimed_paths)
            items.extend(gguf_items)
            if strata_installed:
                for row in [*curated_ggufs, *gguf_items]:
                    choices = row["runtime_config"].get("strata_second_choices", [])
                    ple_choices = row["runtime_config"].get("strata_ple_choices", [])
                    if not row["resolved_files"]:
                        continue
                    if row["architecture"] in ("Muse-Glimmer", "Muse Glimmer"):
                        if not glimmer_installed or not row["installed"]:
                            continue
                        if _cached_gguf_metadata(row["resolved_files"][0]).get("general.architecture") != "muse-glimmer":
                            continue
                        variant = copy.deepcopy(row)
                        cfg = variant["runtime_config"]
                        # Curated projectors use a bare filename; Strata resolves paths from the LLM root.
                        if cfg.get("mmproj_file"):
                            cfg["mmproj_file"] = next(
                                (name for name in row["expected_files"] if is_visual_component_filename(name)),
                                cfg["mmproj_file"],
                            )
                        if not row.get("dflash_available"):
                            cfg.pop("dflash_file", None)
                            variant["dflash_file"] = ""
                        cfg.update(
                            backend="strata",
                            is_llamacpp=False,
                            strata_family="Muse-Glimmer",
                            n_ctx=min(STRATA_RUNTIME_CONTEXT_DEFAULT, row["context_window"]),
                            strata_shards=[],
                        )
                        variant.update(
                            id=strata_runtime.PREFIX + cfg["model_file"],
                            aliases=[],
                            group="Strata",
                            backend="strata",
                            display_label=_display_label("Strata", row["label"]),
                            downloadable=False,
                        )
                        items.append(variant)
                        continue
                    selected = ple_choices[0] if len(ple_choices) == 1 else (
                        choices[0] if len(choices) == 1 else None
                    )
                    if (not row["installed"] and selected is None) or row["architecture"] not in ("Qwen3.8", "Qwen4"):
                        continue
                    meta = _cached_gguf_metadata(row["resolved_files"][0])
                    if meta.get("general.architecture") != "qwen4exp":
                        continue
                    variant = copy.deepcopy(row)
                    cfg = variant["runtime_config"]
                    if cfg.get("model_sizes"):
                        cfg["mmproj_file"] = f"{cfg['model']}/{cfg['mmproj_file']}"
                        cfg.pop("model_urls", None)
                        variant.update(downloadable=False, recommended=False)
                    if len(ple_choices) == 1:
                        cfg["ple_file"] = ple_choices[0]
                    elif len(choices) == 1:
                        cfg["strata_shard2_file"] = choices[0]
                        cfg.pop("model_sizes", None)
                    if selected:
                        cfg.pop("model_sizes", None)
                        variant["expected_files"] = [cfg["model_file"], selected]
                        if cfg.get("mmproj_file"):
                            variant["expected_files"].append(cfg["mmproj_file"])
                        root = Path(row["resolved_files"][0]).parents[len(Path(cfg["model_file"]).parts) - 1]
                        variant.update(installed=True, resolved_files=[os.path.normcase(os.path.join(root, p))
                                                                     for p in variant["expected_files"]])
                    cfg.update(backend="strata", is_llamacpp=False, strata_family=row["architecture"],
                               n_ctx=min(STRATA_RUNTIME_CONTEXT_DEFAULT, row["context_window"]),
                               strata_shards=[p for p in variant["expected_files"]
                                              if p not in (cfg["model_file"], cfg.get("mmproj_file"),
                                                           cfg.get("ple_file"), cfg.get("strata_shard2_file"))])
                    variant.update(id=strata_runtime.PREFIX + cfg["model_file"], aliases=[], group="Strata",
                                   backend="strata", display_label=_display_label("Strata", row["label"]))
                    items.append(variant)
            claimed_paths.update(
                path
                for item in items
                for path in item.get("resolved_files") or []
            )
            items.extend(_scan_text_encoder_items(text_encoder_roots, claimed_paths))
        deduplicated = []
        seen_ids = set()
        for item in items:
            item_id = str(item.get("id") or "")
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            deduplicated.append(item)
        items = deduplicated
        items.append({
            "id": custom_version,
            "label": custom_version,
            "display_label": _display_label("API", custom_version),
            "group": "API",
            "backend": "custom_api",
            "source_catalog": "custom",
            "architecture": "",
            "capabilities": ["text", "image"],
            "vision_expected": True,
            "vision_available": True,
            "vision_status": VISION_STATUS_READY,
            "context_window": 32768,
            "installed": True,
            "downloadable": False,
            "recommended": False,
            "expected_files": [],
            "runtime_config": {},
            "aliases": [],
            "resolved_files": [],
        })
        static_count = len(curated_configs)
        head = items[:static_count]
        dynamic = sorted(items[static_count:-1], key=lambda item: (item["group"], item["label"].lower(), item["id"]))
        items = head + dynamic + [items[-1]]
        public_items = []
        for item in items:
            public_item = copy.deepcopy(item)
            public_item.pop("resolved_files", None)
            if item["backend"] == "strata":
                public_item["reasoning_efforts"] = list(STRATA_CHAT_EFFORTS)
                from modules.strata_vectors import available
                public_item["control_vector"] = available(item["resolved_files"][0])
            elif item["backend"] == "llamacpp" and item.get("vision_available"):
                public_item["reasoning_efforts"] = list(local_efforts(item["runtime_config"].get("chat_handler")))
            public_items.append(public_item)
        payload = {
            "ok": True,
            "schema": CATALOG_SCHEMA,
            "default": default_version,
            "custom": custom_version,
            "items": public_items,
            "choices": [item["id"] for item in public_items],
            "labels": {item["id"]: item["display_label"] for item in public_items},
            "context_windows": {item["id"]: int(item["context_window"]) for item in public_items},
            "include_dynamic": bool(include_dynamic),
            "strata_installed": strata_installed if include_dynamic else None,
            "generated_at": time.time(),
        }
        with _CACHE_LOCK:
            _CACHE.update({"key": cache_key, "expires_at": now + 5.0, "payload": copy.deepcopy(payload)})
        return payload


def catalog_item(payload, version):
    target = str(version or "").strip()
    for item in (payload or {}).get("items") or []:
        if item.get("id") == target or target in (item.get("aliases") or []):
            return item
    return None
