from __future__ import annotations

import hashlib
import inspect
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict, defaultdict
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import gradio as gr
from ui.components import sketch_cache


logger = logging.getLogger(__name__)
_MEDIA_RETENTION_SECONDS = 7 * 24 * 60 * 60
_LOCAL_MEDIA_OWNER = "local-workspace"


def _file_version(path):
    try:
        stat = os.stat(path)
        return f"{stat.st_size}:{stat.st_mtime_ns}" if stat.st_size else None
    except (OSError, TypeError, ValueError):
        return None


def _video_preview_path(original):
    return os.path.splitext(original)[0] + "_preview.mp4"


class WorkspaceVideoCache:
    """Keep only small metadata and paths. The decoded frames stay on disk."""

    def __init__(self, limit=32):
        self._entries = OrderedDict()
        self._limit = limit
        self._lock = threading.Lock()

    def read(self, owner, source, slot, read_meta, extract_frame=None):
        version = _file_version(source)
        if not version:
            return "{}", ""
        key = (owner, slot, os.path.normcase(os.path.abspath(source)), version)
        with self._lock:
            meta, frame, frame_version = self._entries.get(key, (None, "", None))
        if not meta or meta == "{}":
            meta = read_meta(source)
        if extract_frame and (not frame_version or _file_version(frame) != frame_version):
            frame = extract_frame(source)
            frame_version = _file_version(frame)
        with self._lock:
            self._entries[key] = (meta, frame, frame_version)
            self._entries.move_to_end(key)
            while len(self._entries) > self._limit:
                self._entries.popitem(last=False)
        return meta, frame


class WorkspaceMediaRegistry:
    """Remember media delivered to an identity without trusting browser paths."""

    def __init__(self, path):
        self.path = Path(path)
        self._initialized = False
        self._schema_lock = threading.Lock()

    def _connect(self):
        if not self._initialized:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        if not self._initialized:
            with self._schema_lock:
                try:
                    if not self._initialized:
                        self._initialize(connection)
                        self._initialized = True
                except Exception:
                    connection.close()
                    raise
        return connection

    @staticmethod
    def _initialize(connection):
        connection.execute(
            "CREATE TABLE IF NOT EXISTS media "
            "(owner TEXT, path TEXT, size INTEGER, mtime INTEGER, used REAL, PRIMARY KEY(owner,path))"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS video_sources "
            "(owner TEXT, slot TEXT, preview TEXT, original TEXT, used REAL, preview_version TEXT, "
            "original_version TEXT, PRIMARY KEY(owner,slot,preview))"
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(video_sources)")}
        for name in ("preview_version", "original_version"):
            if name not in columns:
                connection.execute(f"ALTER TABLE video_sources ADD COLUMN {name} TEXT")
        connection.execute("CREATE INDEX IF NOT EXISTS video_preview ON video_sources(preview)")

    def remember(self, owner, paths, video_sources=()):
        if not owner and not video_sources:
            return
        rows = []
        now = time.time()
        for value in set(paths) if owner else ():
            try:
                path = Path(value).resolve()
                stat = path.stat()
                if path.is_file():
                    rows.append((owner, str(path), stat.st_size, stat.st_mtime_ns, now))
            except (OSError, ValueError, TypeError):
                continue
        videos = []
        for slot, preview, original in video_sources:
            preview, original = str(Path(preview).resolve()), str(Path(original).resolve())
            preview_version, original_version = _file_version(preview), _file_version(original)
            if preview_version and original_version:
                videos.append((owner or _LOCAL_MEDIA_OWNER, slot, preview, original, now,
                               preview_version, original_version))
        if not rows and not videos:
            return
        with closing(self._connect()) as connection, connection:
            if rows:
                connection.executemany("INSERT OR REPLACE INTO media VALUES (?,?,?,?,?)", rows)
                connection.execute("DELETE FROM media WHERE used < ?", (now - _MEDIA_RETENTION_SECONDS,))
            if videos:
                connection.executemany(
                    "INSERT OR REPLACE INTO video_sources "
                    "(owner,slot,preview,original,used,preview_version,original_version) VALUES (?,?,?,?,?,?,?)",
                    videos,
                )
                connection.execute("DELETE FROM video_sources WHERE used < ?", (now - _MEDIA_RETENTION_SECONDS,))

    def remember_video_sources(self, owner, sources):
        self.remember(owner, (), sources)

    def video_source(self, owner, slot, preview):
        return self.video_pairs(owner, {slot: (preview, False)}).get(slot, (None, None))[1]

    def video_pairs(self, owner, candidates):
        """Resolve all slots in one transaction, even if the displayed file is gone."""
        if not candidates:
            return {}
        owner = owner or _LOCAL_MEDIA_OWNER
        now = time.time()
        result = {}
        try:
            with closing(self._connect()) as connection, connection:
                for slot, (path, require_mapping) in candidates.items():
                    try:
                        preview = str(Path(path).resolve())
                    except (OSError, RuntimeError, TypeError, ValueError):
                        continue
                    row = connection.execute(
                        "SELECT original,used,preview_version,original_version FROM video_sources "
                        "WHERE owner=? AND slot=? AND preview=?", (owner, slot, preview),
                    ).fetchone()
                    if not require_mapping and (not row or row[0] == preview):
                        # A draft saved during compression can still point at the upload itself.
                        proxy = _video_preview_path(preview)
                        compressed = connection.execute(
                            "SELECT original,used,preview_version,original_version FROM video_sources "
                            "WHERE owner=? AND slot=? AND preview=? AND original=? AND used>=?",
                            (owner, slot, proxy, preview, now - _MEDIA_RETENTION_SECONDS),
                        ).fetchone()
                        if compressed:
                            preview, row = proxy, compressed
                    if not row:
                        # A generated preview can have an ordinary filename after Gradio copies it.
                        if require_mapping or Path(preview).stem.casefold().endswith("_preview"):
                            continue
                        if connection.execute(
                            "SELECT 1 FROM video_sources WHERE preview=? AND original<>preview LIMIT 1",
                            (preview,),
                        ).fetchone():
                            continue
                        result[slot] = (preview, preview)
                        continue
                    original, used, preview_version, original_version = row
                    if used < now - _MEDIA_RETENTION_SECONDS:
                        continue
                    if original_version and _file_version(original) != original_version:
                        continue
                    display = preview if not preview_version or _file_version(preview) == preview_version else None
                    result[slot] = (display, original)
                    if used < now - 60:
                        connection.execute(
                            "UPDATE video_sources SET used=? WHERE owner=? AND slot=? AND preview=?",
                            (now, owner, slot, preview),
                        )
        except (OSError, sqlite3.Error):
            logger.warning("Could not read workspace video source", exc_info=True)
        return result

    def allows(self, owner, path):
        if not owner or not self.path.is_file():
            return False
        try:
            path = Path(path).resolve()
            stat = path.stat()
            with closing(self._connect()) as connection, connection:
                found = connection.execute(
                    "SELECT size,mtime,used FROM media WHERE owner=? AND path=?", (owner, str(path)),
                ).fetchone()
                valid = bool(found and found[:2] == (stat.st_size, stat.st_mtime_ns)
                             and found[2] >= time.time() - _MEDIA_RETENTION_SECONDS)
                if valid and found[2] < time.time() - 60:
                    connection.execute("UPDATE media SET used=? WHERE owner=? AND path=?",
                                       (time.time(), owner, str(path)))
                return valid
        except (OSError, sqlite3.Error):
            return False


class WorkspaceUploadOwnerMiddleware:
    def __init__(self, app, registry, owner_for_request):
        self.app = app
        self.registry = registry
        self.owner_for_request = owner_for_request

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] != "POST"
                or not scope["path"].rstrip("/").endswith("/gradio_api/upload")):
            await self.app(scope, receive, send)
            return
        from starlette.concurrency import run_in_threadpool
        from starlette.requests import Request

        owner = self.owner_for_request(Request(scope))
        if not owner:
            await self.app(scope, receive, send)
            return
        status = 0
        body = bytearray()

        async def record_upload(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body" and status == 200:
                body.extend(message.get("body", b""))
                if not message.get("more_body", False):
                    try:
                        paths = json.loads(body)
                        if isinstance(paths, list):
                            await run_in_threadpool(self.registry.remember, owner, paths)
                    except (ValueError, sqlite3.Error, OSError):
                        logger.warning("Could not register workspace upload ownership", exc_info=True)
            await send(message)

        await self.app(scope, receive, record_upload)


def install_workspace_media_tracking(blocks, registry, owner_for_request, media_components, source_states):
    request_scope = ContextVar("workspace_media_request", default=None)
    process_api = blocks.process_api
    postprocess_data = blocks.postprocess_data
    signature = inspect.signature(process_api)
    source_ids = {component._id for component in source_states}
    media_ids = {component._id for component in media_components}

    def file_paths(value):
        if isinstance(value, dict):
            meta = value.get("meta")
            if isinstance(meta, dict) and meta.get("_type") == "gradio.FileData" and value.get("path"):
                yield value["path"]
            for item in value.values():
                yield from file_paths(item)
        elif isinstance(value, list):
            for item in value:
                yield from file_paths(item)

    @wraps(process_api)
    async def process_with_owner(*args, **kwargs):
        request = signature.bind_partial(*args, **kwargs).arguments.get("request")
        token = request_scope.set(request)
        try:
            return await process_api(*args, **kwargs)
        finally:
            request_scope.reset(token)

    @wraps(postprocess_data)
    async def track_outputs(block_fn, predictions, state):
        data = await postprocess_data(block_fn, predictions, state)
        request = request_scope.get()
        if request is None or isinstance(request, list):
            return data
        output_ids = {component._id for component in block_fn.outputs}
        if not output_ids.intersection(media_ids):
            return data
        paths = []
        output_media = {}
        for component, value in zip(block_fn.outputs, data):
            if component._id in media_ids:
                media = list(file_paths(value))
                if media:
                    paths.extend(media)
                    output_media[component._id] = media[0]
            if component._id in source_ids and state is not None:
                path = state[component._id]
                if isinstance(path, str) and path:
                    paths.append(path)
        if paths:
            from starlette.concurrency import run_in_threadpool

            owner = owner_for_request(request)
            video_sources = []
            if owner != "" and state is not None:
                for source, preview in source_states.items():
                    if source._id not in output_ids or preview._id not in output_media:
                        continue
                    path = state[source._id]
                    if isinstance(path, str) and path:
                        video_sources.append((preview.elem_id, output_media[preview._id], path))
            try:
                if owner or video_sources:
                    await run_in_threadpool(registry.remember, owner, paths, video_sources)
            except (OSError, sqlite3.Error):
                logger.warning("Could not register workspace media output", exc_info=True)
        return data

    blocks.process_api = process_with_owner
    blocks.postprocess_data = track_outputs

WORKSPACE_SCHEMA_VERSION = 1
WORKSPACE_STORAGE_KEY = "simpai.studio.workspace.v1"
WORKSPACE_STORAGE_SECRET = "simpai-studio-workspace-recovery-v1"

_SENSITIVE_MARKERS = (
    "api_key",
    "apikey",
    "password",
    "passwd",
    "secret",
    "token",
    "credential",
    "authorization",
    "cookie",
)

_HIDDEN_INTERNAL_MARKERS = (
    "_bridge",
    "_payload",
    "_request",
    "_response",
    "_placeholder",
    "_data",
    "hidden_",
    "_hidden",
)

# The visible resolution widget writes these generation inputs. Other hidden
# controls, including source metadata, should never be captured as settings.
_RECOVERABLE_HIDDEN_COMPONENT_IDS = {
    "aspect_ratios_selection",
    "scene_aspect_ratio",
    "overwrite_width",
    "overwrite_height",
    "use_resolution_override_checkbox",
    "random_aspect_ratio_checkbox",
    "resolution_original_input_checkbox",
    "resolution_multiplier",
    "resolution_quantize_step",
    "resolution_edit_mode",
    "scene_video_trim_payload",
    "scene_reference_video_trim_payload",
    "scene_reference_video2_trim_payload",
    "sam3_trim_payload",
}

_RUNTIME_RANGE_COMPONENT_IDS = {
    "scene_video_duration",
    "scene_var_number",
    "scene_var_number2",
    "scene_var_number3",
    "scene_var_number4",
    "scene_var_number5",
    "scene_var_number6",
    "scene_var_number7",
    "scene_var_number8",
    "scene_var_number9",
    "scene_var_number10",
    "scene_steps",
}

_BOOTSTRAP_CONTEXT_COMPONENT_IDS = {
    "scene_theme",
}

_WORKSPACE_TRIM_FIELDS = {
    "scene_video_trim_payload",
    "scene_reference_video_trim_payload",
    "scene_reference_video2_trim_payload",
    "sam3_trim_payload",
}


_WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_WINDOWS_FILE_URL_PATH = re.compile(r"^/[A-Za-z]:[\\/]")


def share_theme_prompts(state):
    """Sampling modes share the text describing their media unless a theme supplies a prompt."""
    scene = state.get("scene_frontend") or {}
    if not scene.get("share_theme_media"):
        return False
    prompts = scene.get("prompt") or {}
    return isinstance(prompts, dict) and not any(prompts.values())


def _workspace_owner_key(did: str) -> str:
    raw = did.encode("utf-16-le")
    hash_a, hash_b = 2166136261, 2246822519
    for index in range(0, len(raw), 2):
        code = raw[index] | (raw[index + 1] << 8)
        hash_a = ((hash_a ^ code) * 16777619) & 0xFFFFFFFF
        hash_b = ((hash_b ^ (code + index // 2)) * 3266489917) & 0xFFFFFFFF
    return f"u_{hash_a:08x}{hash_b:08x}"


@dataclass(frozen=True)
class WorkspaceComponentSpec:
    component: Any
    key: str
    signature: str
    kind: str
    preset_scoped: bool = False


@dataclass(frozen=True)
class WorkspaceRecoveryHandles:
    browser_state: Any
    owner_field: Any
    components: tuple[WorkspaceComponentSpec, ...]


def _component_kind(component: Any) -> str | None:
    if _is_custom_sketch_component(component):
        return "sketch"
    component_types = (
        (gr.Textbox, "textbox"),
        (gr.Number, "number"),
        (gr.Slider, "slider"),
        (gr.Checkbox, "checkbox"),
        (gr.Radio, "radio"),
        (gr.Dropdown, "dropdown"),
        (gr.CheckboxGroup, "checkboxgroup"),
        (gr.Image, "image"),
        (gr.Video, "video"),
        (gr.Audio, "audio"),
        (gr.File, "file"),
    )
    for component_type, kind in component_types:
        if isinstance(component, component_type):
            return kind
    return None


def _component_text(value: Any) -> str:
    if value is None:
        return ""
    key = getattr(value, "key", None)
    return str(key if key is not None else value).strip()


def _is_custom_sketch_component(component: Any) -> bool:
    raw_classes = getattr(component, "elem_classes", None)
    if isinstance(raw_classes, str):
        classes = {raw_classes}
    else:
        classes = {str(value) for value in (raw_classes or [])}
    return "simpai-custom-sketch-source" in classes


def _event_input_ids(blocks: Any) -> set[int]:
    result: set[int] = set()
    for block_fn in getattr(blocks, "fns", {}).values():
        for component in getattr(block_fn, "inputs", ()) or ():
            component_id = getattr(component, "_id", None)
            if isinstance(component_id, int):
                result.add(component_id)
    return result


def _is_sensitive_component(component: Any, kind: str) -> bool:
    if kind == "textbox" and str(getattr(component, "type", "") or "").lower() == "password":
        return True
    text = " ".join(
        (
            _component_text(getattr(component, "elem_id", None)),
            _component_text(getattr(component, "label", None)),
            _component_text(getattr(component, "info", None)),
        )
    ).lower().replace("-", "_").replace(" ", "_")
    return any(marker in text for marker in _SENSITIVE_MARKERS)


def _is_hidden_internal_component(component: Any) -> bool:
    if getattr(component, "visible", None) is not False:
        return False
    elem_id = _component_text(getattr(component, "elem_id", None)).lower().replace("-", "_")
    return any(marker in elem_id for marker in _HIDDEN_INTERNAL_MARKERS)


def _is_workspace_component(component: Any, input_ids: set[int]) -> bool:
    kind = _component_kind(component)
    component_id = getattr(component, "_id", None)
    elem_id = _component_text(getattr(component, "elem_id", None))
    if kind is None or component_id not in input_ids:
        return False
    if getattr(component, "interactive", None) is False:
        return False
    if getattr(component, "visible", None) == "hidden" and elem_id not in _RECOVERABLE_HIDDEN_COMPONENT_IDS:
        return False
    if kind in {"image", "video", "audio", "file"} and getattr(component, "visible", None) is False:
        return False
    if _is_hidden_internal_component(component) and elem_id not in _WORKSPACE_TRIM_FIELDS:
        return False
    if not elem_id and not _component_text(getattr(component, "label", None)):
        return False
    return not _is_sensitive_component(component, kind)


def _append_workspace_classes(component: Any, spec: WorkspaceComponentSpec) -> None:
    raw_classes = getattr(component, "elem_classes", None)
    if isinstance(raw_classes, str):
        classes = [raw_classes]
    else:
        classes = list(raw_classes or [])
    for class_name in (
        "simpai-workspace-field",
        f"simpai-workspace-kind-{spec.kind}",
        f"simpai-workspace-key-{spec.key}",
        f"simpai-workspace-signature-{spec.signature}",
    ):
        if class_name not in classes:
            classes.append(class_name)
    if spec.preset_scoped and "simpai-preset-workspace-field" not in classes:
        classes.append("simpai-preset-workspace-field")
    component.elem_classes = classes


def collect_workspace_components(blocks: Any, preset_components=()) -> tuple[WorkspaceComponentSpec, ...]:
    input_ids = _event_input_ids(blocks)
    preset_ids = {component._id for component in preset_components}
    input_ids.update(preset_ids)
    raw_blocks = getattr(blocks, "blocks", {})
    components = list(raw_blocks.values() if isinstance(raw_blocks, dict) else raw_blocks or [])
    components.sort(key=lambda component: int(getattr(component, "_id", 0) or 0))

    occurrences: dict[str, int] = defaultdict(int)
    result: list[WorkspaceComponentSpec] = []
    for component in components:
        scoped = getattr(component, "_id", None) in preset_ids
        if not _is_workspace_component(component, input_ids):
            continue
        kind = _component_kind(component)
        if kind is None:
            continue
        identity = json.dumps(
            [
                kind,
                _component_text(getattr(component, "elem_id", None)),
                _component_text(getattr(component, "label", None)),
            ],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        occurrence = occurrences[identity]
        occurrences[identity] += 1
        signature = hashlib.sha256(f"{identity}:{occurrence}".encode("utf-8")).hexdigest()
        spec = WorkspaceComponentSpec(
            component=component,
            key=signature[:20],
            signature=signature,
            kind=kind,
            preset_scoped=scoped,
        )
        _append_workspace_classes(component, spec)
        result.append(spec)
    return tuple(result)


def _workspace_save_js(spec: WorkspaceComponentSpec) -> str:
    key_json = json.dumps(spec.key)
    signature_json = json.dumps(spec.signature)
    kind_json = json.dumps(spec.kind)
    if spec.kind == "sketch":
        elem_id_json = json.dumps(_component_text(getattr(spec.component, "elem_id", None)))
        return f"""
(state, value) => {{
    window.SimpAISketch?.get?.({elem_id_json})?.syncExternalInput?.();
    const api = window.SimpAIWorkspaceRecovery;
    return api && typeof api.saveSketchValue === "function"
        ? api.saveSketchValue({key_json}, {signature_json}, {elem_id_json}, value, state)
        : state;
}}
""".strip()
    return f"""
(state, value) => {{
    const api = window.SimpAIWorkspaceRecovery;
    return api && typeof api.saveValue === "function"
        ? api.saveValue({key_json}, {signature_json}, value, state, {kind_json})
        : state;
}}
""".strip()


def _choice_values(component: Any) -> list[Any]:
    result: list[Any] = []
    for choice in getattr(component, "choices", None) or []:
        if isinstance(choice, (tuple, list)) and len(choice) >= 2:
            result.append(choice[1])
        else:
            result.append(choice)
    return result


def _matching_choice(value: Any, choices: list[Any]) -> tuple[bool, Any]:
    for choice in choices:
        if value == choice or str(value) == str(choice):
            return True, choice
    return False, value


def _component_uses_runtime_range(component: Any) -> bool:
    elem_id = _component_text(getattr(component, "elem_id", None))
    return elem_id in _RUNTIME_RANGE_COMPONENT_IDS


def _bounded_number(component: Any, value: Any, *, respect_bounds: bool = True) -> int | float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if respect_bounds:
        minimum = getattr(component, "minimum", None)
        maximum = getattr(component, "maximum", None)
        if isinstance(minimum, (int, float)):
            number = max(float(minimum), number)
        if isinstance(maximum, (int, float)):
            number = min(float(maximum), number)
    precision = getattr(component, "precision", None)
    if precision == 0 or isinstance(value, int):
        return int(round(number))
    return number


def _allowed_media_roots() -> tuple[Path, ...]:
    candidates = (
        Path(tempfile.gettempdir()),
        Path.cwd(),
        Path.cwd().parent,
    )
    result: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved not in result:
            result.append(resolved)
    return tuple(result)


def _path_from_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if _WINDOWS_DRIVE_PATH.match(text):
        return unquote(text).strip()
    parsed = urlparse(text)
    if parsed.scheme == "file" and parsed.netloc:
        path = f"//{parsed.netloc}{parsed.path}"
    else:
        path = parsed.path if parsed.scheme or parsed.netloc else text
    if "file=" in path:
        path = path.split("file=", 1)[1]
    path = unquote(path).strip()
    if os.name == "nt" and _WINDOWS_FILE_URL_PATH.match(path):
        path = path[1:]
    return path


def _media_path(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("path") or value.get("name") or value.get("url")
    if not isinstance(value, (str, os.PathLike)):
        return ""
    return _path_from_url(os.fspath(value))


def _safe_existing_media_path(value: Any, roots=None) -> str | None:
    raw_path = _media_path(value)
    if not raw_path:
        return None
    candidate = Path(raw_path)
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        if not resolved.is_file():
            return None
    except OSError:
        return None
    for root in (_allowed_media_roots() if roots is None else roots):
        if callable(root):
            if root(resolved):
                return str(resolved)
            continue
        try:
            resolved.relative_to(root)
            return str(resolved)
        except ValueError:
            continue
    return None


def restore_workspace_videos(registry, owner, roots, video_specs, trims, updates, entry):
    """Keep Gradio's display file separate from the source used for generation."""
    candidates = {}
    trimmed = set()
    originals = dict.fromkeys(video_specs)
    for component, spec in video_specs.items():
        update = updates.get(component)
        if not isinstance(update, dict) or "value" not in update:
            continue
        saved = entry["values"].get(spec.key)
        if not isinstance(saved, dict) or saved.get("signature") != spec.signature:
            continue
        raw = saved.get("value")
        if isinstance(raw, dict) and "video" in raw:
            raw = raw["video"]
        if isinstance(raw, list):
            raw = raw[0] if raw else None
        path = _media_path(raw)
        if not path:
            continue
        trim_update = updates.get(trims.get(component))
        trim = trim_update.get("value") if isinstance(trim_update, dict) else None
        if trim:
            try:
                data = json.loads(trim)
            except (ValueError, TypeError):
                data = None
            if isinstance(data, dict) and data.get("source") == "gradio_video_trim":
                # Gradio uploads cuts of the player as video.mp4, irrespective of the source name.
                if data.get("component") == component.elem_id:
                    path = _media_path(data.get("workspace_preview")) or path
                trimmed.add(component)
        candidates[component.elem_id] = (path, component in trimmed)

    pairs = registry.video_pairs(owner, candidates)
    for component in video_specs:
        update = updates.get(component)
        if not isinstance(update, dict) or "value" not in update:
            continue
        display = update["value"]
        displayed_path = display[0] if isinstance(display, tuple) else display
        current = displayed_path
        preview, source = pairs.get(component.elem_id, (None, None))
        original = current if source == current else _safe_existing_media_path(source, roots)
        if component.elem_id == "sam3_output_mask_video":
            # The displayed mask is frame-matched; its raw upload may even be a still image.
            originals[component] = (original or current) if current else None
            continue
        if not original:
            update["value"] = None
            trim_update = updates.get(trims.get(component))
            if isinstance(trim_update, dict) and "value" in trim_update:
                trim_update["value"] = ""
            continue
        if component not in trimmed:
            if preview != current:
                current = _safe_existing_media_path(preview, roots)
            # SAM3 treats non-sibling files as user edits, so do not feed it a renamed proxy.
            if component.elem_id == "sam3_input_video" and current != _video_preview_path(original):
                current = original
        if not current or current != displayed_path:
            update["value"] = current or original
        originals[component] = original
    return originals


def _restore_media_value(spec: WorkspaceComponentSpec, value: Any, *, roots=None) -> Any:
    def resolve(candidate):
        return _safe_existing_media_path(candidate, roots) if roots is not None else _safe_existing_media_path(candidate)

    if spec.kind == "video" and isinstance(value, dict) and "video" in value:
        video_path = resolve(value.get("video"))
        if not video_path:
            return None
        subtitle_path = resolve(value.get("subtitles"))
        return (video_path, subtitle_path) if subtitle_path and spec.component.data_model.__name__ != "FileData" else video_path

    multiple_files = (
        spec.kind == "file"
        and getattr(spec.component, "file_count", "single") != "single"
    )
    if isinstance(value, list):
        paths = [path for item in value[:100] if (path := resolve(item))]
        if not paths:
            return None
        if multiple_files:
            return paths
        return paths[0]

    path = resolve(value)
    if multiple_files:
        return [path] if path else None
    return path


def _restore_component_value(spec: WorkspaceComponentSpec, entry: Any, *, media_roots=None, skip_missing_media=True, sketch_owner=None) -> Any:
    if not isinstance(entry, dict) or entry.get("signature") != spec.signature or "value" not in entry:
        return gr.skip()

    elem_id = _component_text(getattr(spec.component, "elem_id", None))
    if elem_id in _BOOTSTRAP_CONTEXT_COMPONENT_IDS:
        # prepareInitialSystemParams applies these before preset callbacks run.
        # Updating them again here would reset the dependent parameter panel.
        return gr.skip()

    value = entry.get("value")

    if spec.kind == "sketch":
        if isinstance(value, dict) and value.get("__simpai_workspace_sketch"):
            return gr.skip()
        if isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
        if value is None:
            value = ""
        if sketch_owner and value:
            try:
                payload = json.loads(value)
            except (ValueError, TypeError):
                return gr.skip()
            if not isinstance(payload, dict):
                return gr.skip()
            available = sketch_cache.check_payload(payload, owner=sketch_owner)
            for role in ("image", "mask"):
                if payload.get(f"{role}_ref") and not available.get(f"{role}_ref"):
                    payload.pop(f"{role}_ref", None)
                    payload.pop(f"{role}_sha256", None)
            if not any(payload.get(key) for key in ("image", "mask", "image_ref", "mask_ref")):
                return ""
            value = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        return value if isinstance(value, str) else gr.skip()
    if spec.kind == "textbox":
        return gr.update(value=value) if isinstance(value, str) or value is None else gr.skip()
    if spec.kind in {"number", "slider"}:
        number = _bounded_number(
            spec.component,
            value,
            respect_bounds=not _component_uses_runtime_range(spec.component),
        )
        return gr.skip() if number is None and value not in (None, "") else gr.update(value=number)
    if spec.kind == "checkbox":
        if isinstance(value, str):
            value = value.strip().lower() in {"1", "true", "yes", "on"}
        return gr.update(value=bool(value))
    if spec.kind in {"dropdown", "radio"}:
        if value is None or value == "":
            return gr.update(value=None)
        choices = _choice_values(spec.component)
        matched, normalized = _matching_choice(value, choices)
        if matched or getattr(spec.component, "allow_custom_value", False):
            return gr.update(value=normalized)
        return gr.skip()
    if spec.kind == "checkboxgroup":
        if not isinstance(value, list):
            return gr.skip()
        choices = _choice_values(spec.component)
        restored = []
        for item in value:
            matched, normalized = _matching_choice(item, choices)
            if matched:
                restored.append(normalized)
        return gr.update(value=restored)
    if spec.kind in {"image", "video", "audio", "file"}:
        media_value = _restore_media_value(spec, value, roots=media_roots)
        return gr.update(value=media_value) if media_value is not None or not skip_missing_media else gr.skip()
    return gr.skip()


def restore_workspace_snapshot(
    snapshot: Any,
    owner: str,
    specs: tuple[WorkspaceComponentSpec, ...],
) -> tuple[Any, ...]:
    if not isinstance(snapshot, dict) or snapshot.get("schema") != WORKSPACE_SCHEMA_VERSION:
        return tuple(gr.skip() for _ in specs)
    workspaces = snapshot.get("workspaces")
    workspace = workspaces.get(owner) if isinstance(workspaces, dict) else None
    values = workspace.get("values") if isinstance(workspace, dict) else None
    if not isinstance(values, dict):
        return tuple(gr.skip() for _ in specs)
    return tuple(_restore_component_value(spec, values.get(spec.key)) for spec in specs)


def install_workspace_recovery(
    blocks: Any, after_event: Any | None = None, *, specs=None, state=None,
    preset_restore_inputs=(), preset_restore_outputs=(), apply_preset_values=None, media_roots_for_request=None,
    preset_hidden_fields=None,
) -> WorkspaceRecoveryHandles:
    specs = collect_workspace_components(blocks) if specs is None else specs
    browser_state = gr.BrowserState(
        default_value={"schema": WORKSPACE_SCHEMA_VERSION, "workspaces": {}},
        storage_key=WORKSPACE_STORAGE_KEY,
        secret=WORKSPACE_STORAGE_SECRET,
    )
    owner_field = gr.Textbox(value="local", visible="hidden", elem_id="workspace_recovery_owner")
    for spec in specs:
        # Media written by an editor or another component fires change without input.
        save_event = spec.component.change if spec.kind in {"file", "image", "video", "audio", "sketch"} else spec.component.input
        save_event(
            fn=None,
            inputs=[browser_state, spec.component],
            outputs=browser_state,
            js=_workspace_save_js(spec),
            preprocess=False,
            queue=False,
            show_progress="hidden",
            api_visibility="private",
            key=f"workspace-save-{spec.key}",
        )

    def restore(snapshot: Any, owner: str) -> tuple[Any, ...]:
        resolved_owner = str(owner or "local")
        updates = restore_workspace_snapshot(snapshot, resolved_owner, specs)
        workspaces = snapshot.get("workspaces") if isinstance(snapshot, dict) else None
        workspace = workspaces.get(resolved_owner) if isinstance(workspaces, dict) else None
        values = workspace.get("values") if isinstance(workspace, dict) else None
        if isinstance(values, dict) and values:
            logger.info(
                "[UI-TRACE] workspace_recovery.restore_values | owner=%s, stored=%d, components=%d",
                resolved_owner,
                len(values),
                len(specs),
            )
        return updates

    def workspace_for_request(snapshot, owner, state_params, request):
        if not isinstance(snapshot, dict) or snapshot.get("schema") != WORKSPACE_SCHEMA_VERSION:
            return None, (), None
        workspaces = snapshot.get("workspaces")
        entry = workspaces.get(owner) if isinstance(workspaces, dict) else None
        if not isinstance(entry, dict) or not isinstance(entry.get("values"), dict) or not isinstance(state_params, dict):
            return None, (), None
        scope = entry.get("context") or {}
        if not isinstance(scope, dict) or (scope.get("preset"), scope.get("scene_theme", "")) != (
            state_params.get("__preset"), (state_params.get("scene_theme") or "") if state_params.get("scene_frontend") else "",
        ):
            logger.debug("Workspace restore skipped because the preset or theme changed")
            return None, (), None
        fingerprint = entry.get("fingerprint")
        if fingerprint and fingerprint != state_params.get("__workspace_preset_fingerprint"):
            logger.debug("Workspace restore skipped because the preset configuration changed")
            return None, (), None
        did, roots = media_roots_for_request(state_params, request)
        if not did or owner != _workspace_owner_key(did):
            logger.debug("Workspace restore skipped because the workspace owner could not be verified")
            return None, (), None
        return entry, roots, did

    def component_updates(entry, roots, did, state_params, request, selected_specs, *, keep_media=False):
        values = entry["values"] if entry is not None else {}
        hidden = preset_hidden_fields(state_params) if preset_hidden_fields is not None else ()
        keep_prompts = keep_media and share_theme_prompts(state_params)
        session = blocks.state_holder[request.session_hash] if request.session_hash else None
        updates = []
        for spec in selected_specs:
            component = session[spec.component._id] if session is not None else spec.component
            elem_id = _component_text(spec.component.elem_id)
            slot = "scene_canvas_image" if elem_id == "scene_canvas" else elem_id
            if keep_prompts and elem_id in {"positive_prompt", "negative_prompt"}:
                updates.append(gr.skip())
                continue
            if keep_media and (spec.kind in {"image", "video", "audio", "file", "sketch"} or elem_id in _WORKSPACE_TRIM_FIELDS):
                updates.append(gr.skip())
                continue
            if spec.preset_scoped and (slot in hidden or (
                elem_id.startswith("scene_") and not state_params.get("scene_frontend")
            )):
                updates.append(gr.skip())
                continue
            if not roots and spec.kind == "sketch":
                updates.append(gr.skip())
                continue
            updates.append(_restore_component_value(
                replace(spec, component=component), values.get(spec.key), media_roots=roots,
                skip_missing_media=False, sketch_owner=did,
            ))
        return updates

    def restore_for_request(snapshot, owner, state_params, request: gr.Request, *args):
        entry, roots, did = workspace_for_request(snapshot, owner, state_params, request)
        updates = component_updates(entry, roots, did, state_params, request, specs)
        extra = []
        if apply_preset_values is not None:
            extra = apply_preset_values(
                dict(zip((spec.component for spec in specs), updates)), entry or {}, roots, state_params, *args,
            ) if entry is not None else [gr.skip()] * len(preset_restore_outputs)
        return (*updates, *extra)

    restore_kwargs = dict(
        fn=restore_for_request if media_roots_for_request is not None else restore,
        inputs=[browser_state, owner_field] + (
            [state, *preset_restore_inputs] if media_roots_for_request is not None else []
        ),
        outputs=[spec.component for spec in specs] + (
            list(preset_restore_outputs) if media_roots_for_request is not None else []
        ),
        js="""
async (snapshot, owner, ...inputs) => {
    const recovery = window.SimpAIWorkspaceRecovery;
    const values = recovery ? await recovery.prepareRestoreRequest(snapshot, owner) : [{}, ""];
    return [...values, ...inputs];
}
""".strip(),
        queue=False,
        show_progress="hidden",
        api_visibility="private",
        key="workspace-restore-values",
    )
    restore_event = after_event.then(**restore_kwargs) if after_event is not None else blocks.load(**restore_kwargs)
    restore_event.then(
        fn=None,
        js="() => window.SimpAIWorkspaceRecovery?.finishRestoreAsync?.() || window.SimpAIWorkspaceRecovery?.finishRestore?.()",
        queue=False,
        show_progress="hidden",
        api_visibility="private",
        key="workspace-restore-finished",
    )

    if apply_preset_values is not None:
        preset_specs = tuple(spec for spec in specs if spec.preset_scoped)
        restore_button = gr.Button(visible="hidden", elem_id="workspace_preset_restore_button",
                                   elem_classes=["sai-gradio-hidden-bridge"])
        result = gr.Textbox(visible="hidden", elem_id="workspace_preset_restore_result")

        def restore_preset(snapshot, owner, restore_id, state_params, request: gr.Request, *args):
            entry, roots, did = workspace_for_request(snapshot, owner, state_params, request)
            if entry is None or not restore_id:
                return (*(gr.skip() for _ in range(len(preset_specs) + len(preset_restore_outputs))),
                        json.dumps({"id": restore_id, "ok": False}))
            try:
                keep_media = bool(entry.get("keep_theme_media") and (state_params.get("scene_frontend") or {}).get("share_theme_media"))
                updates = component_updates(entry, roots, did, state_params, request, preset_specs, keep_media=keep_media)
                extra = apply_preset_values(dict(zip((spec.component for spec in preset_specs), updates)),
                                            entry, roots, state_params, *args, keep_media=keep_media)
                return (*updates, *extra, json.dumps({"id": restore_id, "ok": True}))
            except Exception:
                logger.exception("Preset workspace restore failed")
                return (*(gr.skip() for _ in range(len(preset_specs) + len(preset_restore_outputs))),
                        json.dumps({"id": restore_id, "ok": False}))

        preset_event = restore_button.click(
            fn=restore_preset,
            inputs=[browser_state, owner_field, result, state, *preset_restore_inputs],
            outputs=[*(spec.component for spec in preset_specs), *preset_restore_outputs, result],
            js="""
async (_snapshot, _owner, _result, ...inputs) => {
    const args = await window.SimpAIWorkspaceRecovery?.preparePresetSwitchRestore?.() || [{}, "", ""];
    return [...args, ...inputs];
}
""".strip(),
            queue=False,
            show_progress="hidden",
            api_visibility="private",
            key="workspace-preset-restore-values",
        )
        preset_event.success(
            fn=None, inputs=result,
            js="(text) => {const result=JSON.parse(text); window.SimpAIWorkspaceRecovery?.finishPresetSwitchRestore?.(result.id, result.ok);}",
            queue=False, show_progress="hidden",
        )
        preset_event.failure(
            fn=None,
            js="() => window.SimpAIWorkspaceRecovery?.cancelPresetTransition?.()",
            queue=False, show_progress="hidden",
        )

    logger.info("Workspace recovery registered for %d components", len(specs))
    return WorkspaceRecoveryHandles(
        browser_state=browser_state,
        owner_field=owner_field,
        components=specs,
    )
