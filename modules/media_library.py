"""Persistent index and management helpers for the standalone media library.

The existing Gradio gallery keeps its own UI state. This module is deliberately
independent: it indexes user output files, keeps user-editable metadata in
SQLite, and never exposes absolute filesystem paths to callers.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import datetime as _datetime
from functools import wraps
import hashlib
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import unquote, urlparse

import shared
from modules.media_generation import TIMING_FIELDS, generation_details
from modules.mesh_media import MESH_EXTENSIONS, MESH_MIME_TYPES, is_mesh_file


DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SCHEMA_VERSION = 8

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".webm", ".mov", ".mkv"})
AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac"})
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | MESH_EXTENSIONS | {".svg"}

_CURSOR_VERSION = 1
_SEARCH_MAX_CHARS = 4000
_MAX_PAGE_SIZE = 120
_LEGACY_READ_CHUNK = 64 * 1024
_SQLITE_TIMEOUT_SECONDS = 30
_INITIALIZE_FILE_LOCK_TIMEOUT_SECONDS = 60
_INDEX_BATCH_SIZE = 64
_SUMMARY_CACHE_LOCK = threading.RLock()
_SUMMARY_CACHE: dict[tuple[str, bool, bool], tuple[int, list[dict[str, Any]]]] = {}
_FILESYSTEM_CHECK_CACHE_LOCK = threading.RLock()
_FILESYSTEM_CHECK_CACHE: dict[str, tuple[float, bool]] = {}
_FILESYSTEM_CHECK_INTERVAL_SECONDS = 10.0
_INITIALIZE_LOCKS_LOCK = threading.RLock()
_INITIALIZE_LOCKS: dict[str, threading.RLock] = {}
_MEDIA_WRITE_LOCKS_LOCK = threading.RLock()
_MEDIA_WRITE_LOCKS: dict[str, threading.RLock] = {}
_LOGGER = logging.getLogger(__name__)
_INDEX_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="media-library-index")


def _initialize_lock_for(db_path: str) -> threading.RLock:
    with _INITIALIZE_LOCKS_LOCK:
        lock = _INITIALIZE_LOCKS.get(db_path)
        if lock is None:
            lock = threading.RLock()
            _INITIALIZE_LOCKS[db_path] = lock
        return lock


def _media_write_lock_for(db_path: str) -> threading.RLock:
    with _MEDIA_WRITE_LOCKS_LOCK:
        lock = _MEDIA_WRITE_LOCKS.get(db_path)
        if lock is None:
            lock = threading.RLock()
            _MEDIA_WRITE_LOCKS[db_path] = lock
        return lock


def _source_file_signature(size: Any, mtime_ns: Any) -> str:
    return f"{int(size or 0)}-{int(mtime_ns or 0)}"


def _thumbnail_version(source_signature: str) -> str:
    return f"webp1-{source_signature}"


def _serialize_media_write(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with _media_write_lock_for(self.db_path):
            return method(self, *args, **kwargs)

    return wrapped


def _clear_filesystem_change_cache(db_path: str) -> None:
    with _FILESYSTEM_CHECK_CACHE_LOCK:
        _FILESYSTEM_CHECK_CACHE.pop(db_path, None)


@contextmanager
def _database_process_lock(db_path: str) -> Iterator[None]:
    """Serialize first-time schema setup across separate Studio processes."""

    lock_path = f"{db_path}.init.lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        if os.path.getsize(lock_path) == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + _INITIALIZE_FILE_LOCK_TIMEOUT_SECONDS
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for media library lock: {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for media library lock: {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


class _ClosableConnection(sqlite3.Connection):
    """Make ``with connection`` close SQLite handles on Windows as well."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def _safe_text(value: Any, limit: int = _SEARCH_MAX_CHARS) -> str:
    text = "" if value is None else str(value)
    return text[:limit]


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_loads(value: Any, fallback: Any) -> Any:
    try:
        parsed = json.loads(value or "")
    except Exception:
        return fallback
    return parsed


def _normalise_did(user_did: Any = None) -> str:
    value = str(user_did or "").strip()
    if value:
        return value
    try:
        if shared.token is not None and hasattr(shared.token, "get_guest_did"):
            value = str(shared.token.get_guest_did() or "").strip()
    except Exception:
        pass
    return value or "guest"


def resolve_user_did(user_did: Any = None, state_params: dict[str, Any] | None = None) -> str:
    """Resolve a server-side user id without accepting an arbitrary path."""

    if user_did:
        return _normalise_did(user_did)
    if isinstance(state_params, dict):
        user = state_params.get("user")
        try:
            if user is not None and hasattr(user, "get_did"):
                value = user.get_did()
                if value:
                    return _normalise_did(value)
        except Exception:
            pass
        for key in ("user_did", "__user_did"):
            if state_params.get(key):
                return _normalise_did(state_params[key])
    return _normalise_did()


def _default_outputs_root(user_did: str) -> str:
    import modules.config as config

    return os.path.abspath(config.get_user_path_outputs(user_did))


def _default_gallery_root(user_did: str) -> str:
    try:
        if shared.token is not None and hasattr(shared.token, "get_path_in_user_dir"):
            return os.path.abspath(shared.token.get_path_in_user_dir(user_did, "gallery"))
    except Exception:
        pass
    import modules.config as config

    userhome = str(getattr(config, "path_userhome", "") or getattr(shared, "path_userhome", "") or "users")
    return os.path.abspath(os.path.join(userhome, user_did, "gallery"))


def _normalise_relative_path(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or text.startswith("//") or re.match(r"^[A-Za-z]:/", text):
        return ""
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _path_under(root: str, relative_path: str) -> str:
    relative_path = _normalise_relative_path(relative_path)
    if not relative_path:
        return ""
    root_abs = os.path.realpath(os.path.abspath(root))
    candidate = os.path.realpath(os.path.abspath(os.path.join(root_abs, relative_path.replace("/", os.sep))))
    try:
        if os.path.commonpath([root_abs, candidate]) != root_abs:
            return ""
    except Exception:
        return ""
    return candidate


def invalidate_legacy_gallery_cache(user_did: Any = None) -> None:
    """Invalidate the legacy Gradio gallery catalog after filesystem changes."""

    try:
        from enhanced import gallery as gallery_util

        invalidate = getattr(gallery_util, "invalidate_output_list_cache", None)
        if callable(invalidate):
            invalidate(_normalise_did(user_did), clear_directory_cache=True)
    except (Exception, SystemExit) as exc:
        _LOGGER.debug("Legacy gallery cache invalidation skipped: %s", exc)


def _media_type_for_path(path: str) -> str:
    extension = os.path.splitext(path)[1].lower()
    if extension == ".svg":
        return "svg"
    if extension in MESH_EXTENSIONS:
        return "mesh"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    return "image"


def _mime_for_path(path: str, media_type: str) -> str:
    if media_type == "svg":
        return "image/svg+xml"
    if media_type == "mesh":
        return MESH_MIME_TYPES[os.path.splitext(path)[1].lower()]
    mime = mimetypes.guess_type(path)[0]
    if mime:
        return mime
    return {"video": "video/mp4", "audio": "audio/mpeg"}.get(media_type, "image/png")


def _media_id(relative_path: str) -> str:
    digest = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:32]
    return f"media_{digest}"


def _date_for_path(relative_path: str, mtime: float) -> str:
    first = relative_path.split("/", 1)[0]
    if DATE_DIR_RE.match(first):
        return first
    return _datetime.datetime.fromtimestamp(mtime).date().isoformat()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _encode_cursor(created_at: float, media_id: str, sort: str) -> str:
    payload = {"v": _CURSOR_VERSION, "created_at": created_at, "id": media_id, "sort": sort}
    raw = _json_dumps(payload).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(value: Any) -> dict[str, Any] | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        padded = text + "=" * ((4 - len(text) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("v") != _CURSOR_VERSION:
        return None
    try:
        return {
            "created_at": float(payload["created_at"]),
            "id": str(payload["id"]),
            "sort": str(payload.get("sort") or "newest"),
        }
    except Exception:
        return None


def _image_dimensions(path: str) -> tuple[int | None, int | None]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
        return int(width), int(height)
    except Exception:
        return None, None


def _video_dimensions(path: str, mime: str) -> tuple[int | None, int | None]:
    try:
        from modules import canvas_workbench_assets

        metadata = canvas_workbench_assets._probe_media_metadata(path, mime or "video/mp4")
        width = int(metadata.get("width") or 0)
        height = int(metadata.get("height") or 0)
        if width > 0 and height > 0:
            return width, height
    except Exception:
        pass
    return None, None


def _media_dimensions(path: str, media_type: str, mime: str) -> tuple[int | None, int | None]:
    if media_type == "image":
        return _image_dimensions(path)
    if media_type == "svg":
        from modules.svg_media import dimensions

        return dimensions(path)
    if media_type == "video":
        return _video_dimensions(path, mime)
    return None, None


def _extract_embedded_metadata(path: str, mime: str) -> dict[str, Any]:
    try:
        from modules.canvas_media_metadata import extract_media_metadata

        metadata = extract_media_metadata(path, mime=mime)
        return metadata if isinstance(metadata, dict) else {}
    except Exception:
        return {}


def _metadata_search_text(metadata: dict[str, Any]) -> str:
    if not isinstance(metadata, dict):
        return ""
    values: list[str] = []
    for key in ("prompt", "negative_prompt", "source", "scheme", "raw_text"):
        value = metadata.get(key)
        if value not in (None, ""):
            values.append(_safe_text(value))
    parameters = metadata.get("parameters")
    if isinstance(parameters, dict):
        values.extend(_safe_text(f"{key} {value}") for key, value in parameters.items())
    return " ".join(values)[:_SEARCH_MAX_CHARS]


def _metadata_needs_refresh(metadata: Any) -> bool:
    if not isinstance(metadata, dict) or not metadata.get("raw_keys"):
        return False
    return not any(
        metadata.get(key) not in (None, "", {}, [])
        for key in ("source", "scheme", "prompt", "negative_prompt", "parameters", "raw_text", "workflow")
    )


class _LegacyLogParser(HTMLParser):
    """Extract filename and metadata cells from old private logger HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.current: dict[str, Any] | None = None
        self.container_depth = 0
        self.field: str | None = None
        self.field_parts: list[str] = []
        self.display_parts: list[str] = []
        self.items: dict[str, dict[str, str]] = {}

    @staticmethod
    def _class_set(attrs: list[tuple[str, str | None]]) -> set[str]:
        classes = next((value for key, value in attrs if key == "class"), "") or ""
        return {part for part in classes.split() if part}

    @staticmethod
    def _filename_from_url(value: str | None) -> str:
        if not value:
            return ""
        raw = unquote(str(value).replace("\\", "/"))
        parsed = urlparse(raw)
        path = parsed.path or raw
        return os.path.basename(path)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = self._class_set(attrs)
        if tag == "div" and "image-container" in classes:
            self.current = {"filename": "", "metadata": {}}
            self.container_depth = 1
            self.field = None
            self.field_parts = []
            self.display_parts = []
            return
        if self.current is None:
            return
        if tag == "div":
            self.container_depth += 1
        if tag in {"img", "video", "audio"}:
            filename = self._filename_from_url(attr_map.get("src"))
            if filename:
                self.current["filename"] = filename
        elif tag == "a":
            filename = self._filename_from_url(attr_map.get("href"))
            if filename and not self.current.get("filename"):
                self.current["filename"] = filename
        if tag == "td":
            if "label" in classes:
                self.field = "label"
                self.field_parts = []
            elif "value" in classes:
                self.field = "value"
                self.field_parts = []

    def handle_endtag(self, tag: str) -> None:
        if self.current is None:
            return
        if tag == "td" and self.field:
            text = " ".join("".join(self.field_parts).split())
            if self.field == "label":
                self.current["pending_label"] = text
            elif self.field == "value":
                label = str(self.current.pop("pending_label", "") or "").strip()
                if label and text:
                    self.current["metadata"][label] = text
            self.field = None
            self.field_parts = []
        if tag == "div":
            self.container_depth -= 1
            if self.container_depth <= 0:
                filename = str(self.current.get("filename") or "").strip()
                if filename:
                    self.items[filename] = dict(self.current.get("metadata") or {})
                self.current = None
                self.container_depth = 0

    def handle_data(self, data: str) -> None:
        if self.current is None:
            return
        if self.field:
            self.field_parts.append(data)
        else:
            self.display_parts.append(data)


def _legacy_metadata_for_folder(folder_path: str) -> dict[str, dict[str, str]]:
    html_paths: list[str] = []
    try:
        for entry in os.scandir(folder_path):
            if not entry.is_file():
                continue
            name = entry.name.lower()
            if name == "log.html" or (name.startswith("log_") and name.endswith(".html")):
                html_paths.append(entry.path)
    except OSError:
        return {}
    merged: dict[str, dict[str, str]] = {}
    for html_path in sorted(html_paths):
        try:
            parser = _LegacyLogParser()
            with open(html_path, "r", encoding="utf-8", errors="replace") as handle:
                while True:
                    chunk = handle.read(_LEGACY_READ_CHUNK)
                    if not chunk:
                        break
                    parser.feed(chunk)
                parser.close()
            for filename, metadata in parser.items.items():
                current = merged.setdefault(filename, {})
                for key, value in metadata.items():
                    if value and not current.get(key):
                        current[key] = value
        except (OSError, ValueError):
            continue
    return merged


class MediaLibrary:
    """SQLite-backed index for one user's persisted media."""

    def __init__(self, outputs_root: str, gallery_root: str, user_did: str = "guest") -> None:
        self.outputs_root = os.path.realpath(os.path.abspath(outputs_root))
        self.gallery_root = os.path.realpath(os.path.abspath(gallery_root))
        self.user_did = _normalise_did(user_did)
        self.db_path = os.path.join(self.gallery_root, "media_library.sqlite3")
        self.trash_root = os.path.join(self.gallery_root, "trash")
        os.makedirs(self.outputs_root, exist_ok=True)
        os.makedirs(self.gallery_root, exist_ok=True)
        os.makedirs(self.trash_root, exist_ok=True)
        self._initialized = False
        self._initialize_lock = _initialize_lock_for(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=_SQLITE_TIMEOUT_SECONDS,
            factory=_ClosableConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute(f"PRAGMA busy_timeout = {_SQLITE_TIMEOUT_SECONDS * 1000}")
        return connection

    @staticmethod
    def _schema_ready(connection: sqlite3.Connection) -> bool:
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
                "('library_meta', 'media', 'collections', 'collection_items', 'saved_views')"
            ).fetchall()
        }
        if tables != {"library_meta", "media", "collections", "collection_items", "saved_views"}:
            return False
        rows = connection.execute(
            "SELECT key, value FROM library_meta WHERE key IN ('schema_version', 'index_revision')"
        ).fetchall()
        values = {str(row[0]): str(row[1]) for row in rows}
        try:
            return int(values.get("schema_version", "0")) >= SCHEMA_VERSION and "index_revision" in values
        except (TypeError, ValueError):
            return False

    def initialize(self) -> None:
        if self._initialized and os.path.exists(self.db_path):
            return
        with self._initialize_lock:
            if self._initialized and os.path.exists(self.db_path):
                return
            with _database_process_lock(self.db_path):
                with self._connect() as connection:
                    journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
                    if str(journal_mode[0] if journal_mode else "").lower() != "wal":
                        connection.execute("PRAGMA journal_mode = WAL")
                    if not self._schema_ready(connection):
                        connection.executescript(
                            """
                            CREATE TABLE IF NOT EXISTS library_meta (
                                key TEXT PRIMARY KEY,
                                value TEXT NOT NULL
                            );
                            CREATE TABLE IF NOT EXISTS media (
                                media_id TEXT PRIMARY KEY,
                                user_did TEXT NOT NULL,
                                relative_path TEXT NOT NULL UNIQUE,
                                date_key TEXT NOT NULL,
                                name TEXT NOT NULL,
                                media_type TEXT NOT NULL,
                                mime TEXT NOT NULL,
                                size INTEGER NOT NULL DEFAULT 0,
                                mtime_ns INTEGER NOT NULL DEFAULT 0,
                                created_at REAL NOT NULL DEFAULT 0,
                                width INTEGER,
                                height INTEGER,
                                duration_ms INTEGER,
                                preset_id TEXT NOT NULL DEFAULT '',
                                generation_task_id TEXT NOT NULL DEFAULT '',
                                generation_duration_ms INTEGER,
                                generation_batch_duration_ms INTEGER,
                                generation_task_duration_ms INTEGER,
                                generation_batch_size INTEGER,
                                generation_info_version INTEGER NOT NULL DEFAULT 0,
                                generation_metadata_json TEXT NOT NULL DEFAULT '{}',
                                generation_text TEXT NOT NULL DEFAULT '',
                                title TEXT NOT NULL DEFAULT '',
                                tags_json TEXT NOT NULL DEFAULT '[]',
                                rating INTEGER NOT NULL DEFAULT 0,
                                favorite INTEGER NOT NULL DEFAULT 0,
                                blur_hidden INTEGER NOT NULL DEFAULT 0,
                                notes TEXT NOT NULL DEFAULT '',
                                missing_at REAL,
                                trashed_at REAL,
                                trash_path TEXT,
                                original_relative_path TEXT,
                                indexed_at REAL NOT NULL DEFAULT 0
                            );
                            CREATE INDEX IF NOT EXISTS idx_media_active_date
                                ON media(trashed_at, missing_at, date_key, created_at DESC, media_id DESC);
                            CREATE INDEX IF NOT EXISTS idx_media_active_type
                                ON media(trashed_at, missing_at, media_type, created_at DESC, media_id DESC);
                            CREATE INDEX IF NOT EXISTS idx_media_active_created
                                ON media(trashed_at, missing_at, created_at DESC, media_id DESC);
                            CREATE INDEX IF NOT EXISTS idx_media_generation_text
                                ON media(generation_text);
                            CREATE TABLE IF NOT EXISTS collections (
                                collection_id TEXT PRIMARY KEY,
                                title TEXT NOT NULL,
                                created_at REAL NOT NULL
                            );
                            CREATE TABLE IF NOT EXISTS collection_items (
                                collection_id TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
                                media_id TEXT NOT NULL REFERENCES media(media_id) ON DELETE CASCADE,
                                PRIMARY KEY (collection_id, media_id)
                            );
                            CREATE INDEX IF NOT EXISTS idx_collection_items_media
                                ON collection_items(media_id);
                            CREATE TABLE IF NOT EXISTS saved_views (
                                view_id TEXT PRIMARY KEY,
                                title TEXT NOT NULL,
                                filters_json TEXT NOT NULL,
                                created_at REAL NOT NULL
                            );
                            """
                        )
                        columns = {row[1] for row in connection.execute("PRAGMA table_info(media)")}
                        additions = {
                            "preset_id": "TEXT NOT NULL DEFAULT ''",
                            "generation_task_id": "TEXT NOT NULL DEFAULT ''",
                            "generation_duration_ms": "INTEGER",
                            "generation_batch_duration_ms": "INTEGER",
                            "generation_task_duration_ms": "INTEGER",
                            "generation_batch_size": "INTEGER",
                            "generation_info_version": "INTEGER NOT NULL DEFAULT 0",
                            "blur_hidden": "INTEGER NOT NULL DEFAULT 0",
                        }
                        for column, definition in additions.items():
                            if column not in columns:
                                connection.execute(f"ALTER TABLE media ADD COLUMN {column} {definition}")
                        if "preset_id" not in columns:
                            rows = connection.execute("SELECT media_id, generation_metadata_json FROM media")
                            while batch := rows.fetchmany(_INDEX_BATCH_SIZE):
                                for row in batch:
                                    details = generation_details(_json_loads(row["generation_metadata_json"], {}))
                                    connection.execute(
                                        "UPDATE media SET preset_id=?, generation_task_id=?, generation_duration_ms=? WHERE media_id=?",
                                        (details["preset_id"], details["generation_task_id"], details["generation_duration_ms"], row["media_id"]),
                                    )
                        if "generation_task_duration_ms" not in columns:
                            connection.execute(
                                "UPDATE media SET generation_task_duration_ms=generation_duration_ms, generation_duration_ms=NULL"
                            )
                        connection.execute(
                            "CREATE INDEX IF NOT EXISTS idx_media_preset "
                            "ON media(preset_id, trashed_at, missing_at, created_at DESC, media_id DESC)"
                        )
                        # Versions before 7 need a scan for additional media formats. V8 only adds a user flag.
                        connection.execute(
                            "UPDATE library_meta SET value='0' WHERE key='last_scan_at' AND "
                            "COALESCE((SELECT CAST(value AS INTEGER) FROM library_meta WHERE key='schema_version'), 0) < 7"
                        )
                        connection.execute(
                            "INSERT OR IGNORE INTO library_meta(key, value) VALUES('schema_version', ?)",
                            (str(SCHEMA_VERSION),),
                        )
                        connection.execute(
                            "UPDATE library_meta SET value = ? WHERE key = 'schema_version' AND CAST(value AS INTEGER) < ?",
                            (str(SCHEMA_VERSION), SCHEMA_VERSION),
                        )
                        connection.execute(
                            "INSERT OR IGNORE INTO library_meta(key, value) VALUES('index_revision', '0')"
                        )
                self._initialized = True

    @staticmethod
    def _revision(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT value FROM library_meta WHERE key = 'index_revision'"
        ).fetchone()
        try:
            return int(row[0]) if row else 0
        except (TypeError, ValueError):
            return 0

    @classmethod
    def _bump_revision(cls, connection: sqlite3.Connection) -> None:
        connection.execute(
            "UPDATE library_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'index_revision'"
        )

    def _clear_summary_cache(self) -> None:
        with _SUMMARY_CACHE_LOCK:
            for key in tuple(_SUMMARY_CACHE):
                if key[0] == self.db_path:
                    _SUMMARY_CACHE.pop(key, None)

    def _row_to_item(self, row: sqlite3.Row, *, include_generation_metadata: bool = True) -> dict[str, Any]:
        item = dict(row)
        if item["media_type"] == "mesh":
            item["model_format"] = os.path.splitext(item["name"])[1].lower().lstrip(".")
        generation_metadata_json = item.pop("generation_metadata_json", "{}")
        if include_generation_metadata:
            item["generation_metadata"] = _json_loads(generation_metadata_json, {})
        item["tags"] = _json_loads(item.pop("tags_json", "[]"), [])
        item["favorite"] = bool(item.get("favorite"))
        item["blur_hidden"] = bool(item["blur_hidden"])
        item["is_trashed"] = bool(item.get("trashed_at"))
        item["is_missing"] = bool(item.get("missing_at"))
        item["updated_at_iso"] = _datetime.datetime.fromtimestamp(float(item.get("created_at") or 0)).isoformat(timespec="seconds") if item.get("created_at") else ""
        item.pop("user_did", None)
        item.pop("generation_text", None)
        item.pop("generation_info_version", None)
        return item

    def _refresh_stale_embedded_metadata(self, row: sqlite3.Row, item: dict[str, Any]) -> dict[str, Any]:
        if not _metadata_needs_refresh(item.get("generation_metadata")) and row["generation_info_version"] >= 1:
            return item
        relative_path = str(row["relative_path"] or "")
        absolute_path = _path_under(self.outputs_root, relative_path)
        if not os.path.isfile(absolute_path):
            return item
        metadata = _extract_embedded_metadata(absolute_path, str(row["mime"] or ""))
        if not metadata or _metadata_needs_refresh(metadata):
            return item
        generation_text = _metadata_search_text(metadata)
        details = generation_details(metadata)
        details["preset_id"] = details["preset_id"] or item.get("preset_id", "")
        details["generation_task_id"] = item.get("generation_task_id") or details["generation_task_id"]
        for field in TIMING_FIELDS:
            if item.get(field) is not None:
                details[field] = item[field]
        # Reading details must not wait for a background scan to finish writing.
        write_lock = _media_write_lock_for(self.db_path)
        if write_lock.acquire(blocking=False):
            try:
                with self._connect() as connection:
                    connection.execute("PRAGMA busy_timeout = 100")
                    result = connection.execute(
                        "UPDATE media SET generation_metadata_json=?, generation_text=?, indexed_at=?, "
                        "preset_id=?, generation_task_id=?, generation_duration_ms=?, generation_batch_duration_ms=?, "
                        "generation_task_duration_ms=?, generation_batch_size=?, generation_info_version=1 "
                        "WHERE media_id=? AND size=? AND mtime_ns=? AND indexed_at=? "
                        "AND preset_id=? AND generation_task_id=? AND "
                        + " AND ".join(f"{field} IS ?" for field in TIMING_FIELDS),
                        (_json_dumps(metadata), generation_text, time.time(), details["preset_id"],
                         details["generation_task_id"], *(details[field] for field in TIMING_FIELDS),
                         str(row["media_id"]), row["size"], row["mtime_ns"], row["indexed_at"],
                         row["preset_id"], row["generation_task_id"], *(row[field] for field in TIMING_FIELDS)),
                    )
                    if result.rowcount:
                        self._bump_revision(connection)
                        self._clear_summary_cache()
            except sqlite3.OperationalError as exc:
                if not any(word in str(exc).lower() for word in ("locked", "busy")):
                    raise
            finally:
                write_lock.release()
        item["generation_metadata"] = metadata
        item.update(details)
        return item

    def _legacy_for_date(self, date_key: str, cache: dict[str, dict[str, dict[str, str]]]) -> dict[str, dict[str, str]]:
        if date_key not in cache:
            cache[date_key] = _legacy_metadata_for_folder(os.path.join(self.outputs_root, date_key))
        return cache[date_key]

    def _index_file(
        self,
        connection: sqlite3.Connection,
        absolute_path: str,
        legacy_cache: dict[str, dict[str, dict[str, str]]] | None = None,
    ) -> dict[str, Any]:
        try:
            absolute_path = os.path.realpath(os.path.abspath(absolute_path))
            stat = os.stat(absolute_path)
        except OSError:
            return {"ok": False, "indexed": False, "reason": "missing"}
        relative_path = os.path.relpath(absolute_path, self.outputs_root).replace(os.sep, "/")
        if not _path_under(self.outputs_root, relative_path):
            return {"ok": False, "indexed": False, "reason": "outside_outputs"}
        if os.path.splitext(relative_path)[1].lower() not in SUPPORTED_EXTENSIONS:
            return {"ok": False, "indexed": False, "reason": "unsupported"}

        folder_name = relative_path.split("/", 1)[0]
        media_type = _media_type_for_path(absolute_path)
        if media_type == "mesh" and not is_mesh_file(absolute_path):
            return {"ok": False, "indexed": False, "reason": "not_a_mesh"}
        mime = _mime_for_path(absolute_path, media_type)
        media_id = _media_id(relative_path)
        row = connection.execute(
            "SELECT media_id, size, mtime_ns, missing_at, trashed_at, media_type, width, height, "
            "preset_id, generation_task_id, generation_duration_ms, generation_batch_duration_ms, "
            "generation_task_duration_ms, generation_batch_size, generation_info_version FROM media WHERE relative_path = ?",
            (relative_path,),
        ).fetchone()
        signature_same = bool(
            row
            and _source_file_signature(row["size"], row["mtime_ns"])
            == _source_file_signature(stat.st_size, stat.st_mtime_ns)
            and str(row["media_type"] or "") == media_type
        )
        if signature_same and row["generation_info_version"] >= 1:
            dimensions = (row["width"], row["height"])
            if media_type in {"image", "video", "svg"} and (
                int(row["width"] or 0) <= 0 or int(row["height"] or 0) <= 0
            ):
                dimensions = _media_dimensions(absolute_path, media_type, mime)
            needs_update = bool(
                row["missing_at"] is not None
                or row["trashed_at"] is not None
                or dimensions != (row["width"], row["height"])
            )
            if needs_update:
                connection.execute(
                    """
                    UPDATE media
                    SET missing_at = NULL, trashed_at = NULL, trash_path = NULL,
                        original_relative_path = COALESCE(original_relative_path, relative_path),
                        width = ?, height = ?, indexed_at = ?
                    WHERE relative_path = ?
                    """,
                    (dimensions[0], dimensions[1], time.time(), relative_path),
                )
            return {
                "ok": True,
                "indexed": True,
                "added": False,
                "changed": needs_update,
                "summary_changed": bool(row["missing_at"] is not None or row["trashed_at"] is not None),
                "media_id": media_id,
            }

        metadata = _extract_embedded_metadata(absolute_path, mime)
        if not metadata and legacy_cache is not None:
            legacy = self._legacy_for_date(folder_name, legacy_cache)
            legacy_metadata = legacy.get(os.path.basename(absolute_path)) or {}
            if legacy_metadata:
                metadata = {"source": "legacy_log", "raw": legacy_metadata}
                for key, value in legacy_metadata.items():
                    lower = key.lower()
                    if lower in {"prompt", "positive", "positive prompt", "raw prompt"}:
                        metadata["prompt"] = value
                    elif lower in {"negative", "negative prompt", "raw negative prompt"}:
                        metadata["negative_prompt"] = value
                    elif lower in {"model", "base model"}:
                        metadata.setdefault("parameters", {})["model"] = value
        width, height = _media_dimensions(absolute_path, media_type, mime)
        generation_text = _metadata_search_text(metadata)
        details = generation_details(metadata)
        if signature_same:
            details["preset_id"] = details["preset_id"] or row["preset_id"]
            details["generation_task_id"] = row["generation_task_id"] or details["generation_task_id"]
            for field in TIMING_FIELDS:
                if row[field] is not None:
                    details[field] = row[field]
        now = time.time()
        if row:
            connection.execute(
                """
                UPDATE media
                SET user_did=?, date_key=?, name=?, media_type=?, mime=?, size=?, mtime_ns=?,
                    created_at=?, width=?, height=?, generation_metadata_json=?, generation_text=?,
                    preset_id=?, generation_task_id=?, generation_duration_ms=?, generation_batch_duration_ms=?,
                    generation_task_duration_ms=?, generation_batch_size=?, generation_info_version=1,
                    missing_at=NULL, trashed_at=NULL, trash_path=NULL,
                    original_relative_path=COALESCE(original_relative_path, relative_path), indexed_at=?
                WHERE relative_path=?
                """,
                (
                    self.user_did,
                    _date_for_path(relative_path, stat.st_mtime),
                    os.path.basename(absolute_path),
                    media_type,
                    mime,
                    stat.st_size,
                    stat.st_mtime_ns,
                    stat.st_mtime,
                    width,
                    height,
                    _json_dumps(metadata),
                    generation_text,
                    details["preset_id"],
                    details["generation_task_id"],
                    *(details[field] for field in TIMING_FIELDS),
                    now,
                    relative_path,
                ),
            )
            return {"ok": True, "indexed": True, "added": False, "changed": True, "summary_changed": True, "media_id": media_id}

        connection.execute(
            """
            INSERT INTO media(
                media_id, user_did, relative_path, date_key, name, media_type, mime,
                size, mtime_ns, created_at, width, height,
                generation_metadata_json, generation_text, original_relative_path, indexed_at,
                preset_id, generation_task_id, generation_duration_ms, generation_batch_duration_ms,
                generation_task_duration_ms, generation_batch_size, generation_info_version
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)
            """,
            (
                media_id,
                self.user_did,
                relative_path,
                _date_for_path(relative_path, stat.st_mtime),
                os.path.basename(absolute_path),
                media_type,
                mime,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_mtime,
                width,
                height,
                _json_dumps(metadata),
                generation_text,
                relative_path,
                now,
                details["preset_id"],
                details["generation_task_id"],
                *(details[field] for field in TIMING_FIELDS),
            ),
        )
        return {"ok": True, "indexed": True, "added": True, "changed": True, "summary_changed": True, "media_id": media_id}

    def index_file(self, absolute_path: str, *, generation: dict[str, Any] | None = None) -> dict[str, Any]:
        """Index one completed output without walking the whole outputs tree."""

        self.initialize()
        legacy_cache: dict[str, dict[str, dict[str, str]]] = {}
        with _media_write_lock_for(self.db_path):
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                result = self._index_file(connection, absolute_path, legacy_cache)
                if result.get("indexed") and generation is not None:
                    details = generation_details(generation)
                    connection.execute(
                        "UPDATE media SET preset_id=CASE WHEN ? <> '' THEN ? ELSE preset_id END, "
                        "generation_task_id=?, generation_duration_ms=COALESCE(?, generation_duration_ms), "
                        "generation_batch_duration_ms=COALESCE(?, generation_batch_duration_ms), "
                        "generation_task_duration_ms=COALESCE(?, generation_task_duration_ms), "
                        "generation_batch_size=COALESCE(?, generation_batch_size) WHERE media_id=?",
                        (details["preset_id"], details["preset_id"], details["generation_task_id"],
                         *(details[field] for field in TIMING_FIELDS), result["media_id"]),
                    )
                    metadata = generation.get("metadata")
                    if isinstance(metadata, dict) and metadata:
                        connection.execute(
                            "UPDATE media SET generation_metadata_json=?, generation_text=? WHERE media_id=?",
                            (_json_dumps(metadata), _metadata_search_text(metadata), result["media_id"]),
                        )
                    result["changed"] = result["summary_changed"] = True
                if result.get("summary_changed"):
                    self._bump_revision(connection)
                if result.get("indexed"):
                    connection.execute(
                        "INSERT INTO library_meta(key, value) VALUES('last_scan_at', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE library_meta.value <> '0'",
                        (str(time.time()),),
                    )
                connection.commit()
        if result.get("summary_changed"):
            self._clear_summary_cache()
        _clear_filesystem_change_cache(self.db_path)
        return result

    def has_filesystem_changes(self) -> bool:
        """Return whether a dated output folder changed after the last index pass."""

        self.initialize()
        latest_folder_mtime = 0.0
        try:
            for entry in os.scandir(self.outputs_root):
                if not entry.is_dir() or not DATE_DIR_RE.match(entry.name):
                    continue
                try:
                    latest_folder_mtime = max(latest_folder_mtime, entry.stat().st_mtime)
                except OSError:
                    continue
        except OSError:
            return False
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM media WHERE generation_info_version < 1 AND trashed_at IS NULL AND missing_at IS NULL LIMIT 1"
            ).fetchone():
                return True
            row = connection.execute(
                "SELECT value FROM library_meta WHERE key = 'last_scan_at'"
            ).fetchone()
        try:
            last_scan_at = float(row[0]) if row else 0.0
        except (TypeError, ValueError):
            last_scan_at = 0.0

        if latest_folder_mtime > last_scan_at + 1e-6:
            with _FILESYSTEM_CHECK_CACHE_LOCK:
                _FILESYSTEM_CHECK_CACHE[self.db_path] = (time.monotonic(), True)
            return True

        checked_at = time.monotonic()
        with _FILESYSTEM_CHECK_CACHE_LOCK:
            cached = _FILESYSTEM_CHECK_CACHE.get(self.db_path)
            if cached and checked_at - cached[0] < _FILESYSTEM_CHECK_INTERVAL_SECONDS:
                return cached[1]

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT relative_path FROM media WHERE trashed_at IS NULL AND missing_at IS NULL"
            ).fetchall()
        missing = any(
            not os.path.isfile(_path_under(self.outputs_root, str(row["relative_path"])))
            for row in rows
        )
        with _FILESYSTEM_CHECK_CACHE_LOCK:
            _FILESYSTEM_CHECK_CACHE[self.db_path] = (checked_at, missing)
        return missing

    @_serialize_media_write
    def reconcile_missing(self, max_seconds: float | None = 30.0) -> dict[str, Any]:
        """Mark indexed files that disappeared without waiting for a full scan."""

        self.initialize()
        started = time.perf_counter()
        deadline = started + float(max_seconds) if max_seconds else None
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT media_id, relative_path FROM media WHERE trashed_at IS NULL AND missing_at IS NULL"
            ).fetchall()

        checked = 0
        missing = 0
        truncated = False
        now = time.time()
        transaction_open = False
        batch_count = 0
        summary_changed = False
        with self._connect() as connection:
            def begin_batch() -> None:
                nonlocal transaction_open
                if not transaction_open:
                    connection.execute("BEGIN IMMEDIATE")
                    transaction_open = True

            def commit_batch() -> None:
                nonlocal transaction_open, batch_count, summary_changed
                if not transaction_open:
                    return
                self._bump_revision(connection)
                connection.commit()
                transaction_open = False
                batch_count = 0
                summary_changed = True

            for row in rows:
                if deadline and time.perf_counter() >= deadline:
                    truncated = True
                    break
                checked += 1
                if os.path.isfile(_path_under(self.outputs_root, str(row["relative_path"]))):
                    continue
                begin_batch()
                connection.execute(
                    "UPDATE media SET missing_at = ? WHERE media_id = ? AND missing_at IS NULL",
                    (now, str(row["media_id"])),
                )
                missing += 1
                batch_count += 1
                if batch_count >= _INDEX_BATCH_SIZE:
                    commit_batch()
            commit_batch()

        if summary_changed:
            self._clear_summary_cache()
        _clear_filesystem_change_cache(self.db_path)
        return {
            "ok": True,
            "checked": checked,
            "missing": missing,
            "truncated": truncated,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    def scan(self, max_seconds: float | None = 20.0) -> dict[str, Any]:
        """Index persisted media and mark externally missing files."""

        self.initialize()
        started = time.perf_counter()
        missing_result = self.reconcile_missing(max_seconds=30.0)
        deadline = started + float(max_seconds) if max_seconds else None
        visited: set[str] = set()
        legacy_cache: dict[str, dict[str, dict[str, str]]] = {}
        scanned = 0
        added = 0
        changed = 0
        truncated = False
        summary_changed = False

        try:
            folder_names = [
                entry.name
                for entry in os.scandir(self.outputs_root)
                if entry.is_dir() and DATE_DIR_RE.match(entry.name)
            ]
        except OSError:
            folder_names = []

        with _media_write_lock_for(self.db_path):
            with self._connect() as connection:
                batch_count = 0
                batch_changed = False
                transaction_open = False

                def begin_batch() -> None:
                    nonlocal transaction_open
                    if not transaction_open:
                        connection.execute("BEGIN IMMEDIATE")
                        transaction_open = True

                def commit_batch() -> None:
                    nonlocal batch_count, batch_changed, summary_changed, transaction_open
                    if not transaction_open:
                        return
                    if batch_changed:
                        self._bump_revision(connection)
                        summary_changed = True
                    connection.commit()
                    batch_count = 0
                    batch_changed = False
                    transaction_open = False

                for folder_name in sorted(folder_names, reverse=True):
                    folder_path = os.path.join(self.outputs_root, folder_name)
                    legacy: dict[str, dict[str, str]] | None = None
                    for root, directories, filenames in os.walk(folder_path):
                        directories.sort(reverse=True)
                        for filename in sorted(filenames, reverse=True):
                            if deadline and time.perf_counter() >= deadline:
                                truncated = True
                                break
                            extension = os.path.splitext(filename)[1].lower()
                            if extension not in SUPPORTED_EXTENSIONS:
                                continue
                            absolute_path = os.path.abspath(os.path.join(root, filename))
                            try:
                                os.stat(absolute_path)
                            except OSError:
                                continue
                            relative_path = os.path.relpath(absolute_path, self.outputs_root).replace(os.sep, "/")
                            if not _path_under(self.outputs_root, relative_path):
                                continue
                            visited.add(relative_path)
                            scanned += 1
                            begin_batch()
                            result = self._index_file(connection, absolute_path, legacy_cache)
                            if not result.get("indexed"):
                                continue
                            added += int(bool(result.get("added")))
                            changed += int(bool(result.get("changed")))
                            batch_count += 1
                            batch_changed = batch_changed or bool(result.get("summary_changed"))
                            if batch_count >= _INDEX_BATCH_SIZE:
                                commit_batch()
                        if truncated:
                            break
                    if truncated:
                        break

                if not truncated:
                    now = time.time()
                    rows = connection.execute(
                        "SELECT relative_path FROM media WHERE trashed_at IS NULL AND missing_at IS NULL"
                    ).fetchall()
                    for row in rows:
                        relative_path = str(row["relative_path"])
                        if relative_path not in visited and not os.path.isfile(_path_under(self.outputs_root, relative_path)):
                            begin_batch()
                            connection.execute(
                                "UPDATE media SET missing_at = ? WHERE relative_path = ?",
                                (now, relative_path),
                            )
                            batch_count += 1
                            batch_changed = True
                            if batch_count >= _INDEX_BATCH_SIZE:
                                commit_batch()

                commit_batch()
                if not truncated:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        "INSERT OR REPLACE INTO library_meta(key, value) VALUES('last_scan_at', ?)",
                        (str(time.time()),),
                    )
                    connection.commit()

        if summary_changed:
            self._clear_summary_cache()
        _clear_filesystem_change_cache(self.db_path)
        return {
            "ok": True,
            "scanned": scanned,
            "added": added,
            "changed": changed,
            "missing_reconciled": int(missing_result.get("missing") or 0),
            "missing_reconcile_truncated": bool(missing_result.get("truncated")),
            "truncated": truncated,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    def date_summary(self, include_empty: bool = False, include_trashed: bool = False) -> list[dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            revision = self._revision(connection)
            cache_key = (self.db_path, bool(include_empty), bool(include_trashed))
            with _SUMMARY_CACHE_LOCK:
                cached = _SUMMARY_CACHE.get(cache_key)
                if cached and cached[0] == revision:
                    return [dict(row) for row in cached[1]]
            rows = connection.execute(
                """
                SELECT date_key,
                       COUNT(*) AS total,
                       SUM(CASE WHEN media_type='image' THEN 1 ELSE 0 END) AS images,
                       SUM(CASE WHEN media_type='video' THEN 1 ELSE 0 END) AS videos,
                       SUM(CASE WHEN media_type='audio' THEN 1 ELSE 0 END) AS audios,
                       SUM(CASE WHEN media_type='mesh' THEN 1 ELSE 0 END) AS meshes,
                       SUM(CASE WHEN media_type='svg' THEN 1 ELSE 0 END) AS svgs
                FROM media
                WHERE trashed_at IS NOT NULL
                  AND missing_at IS NULL
                GROUP BY date_key
                ORDER BY date_key DESC
                """ if include_trashed else """
                SELECT date_key,
                       COUNT(*) AS total,
                       SUM(CASE WHEN media_type='image' THEN 1 ELSE 0 END) AS images,
                       SUM(CASE WHEN media_type='video' THEN 1 ELSE 0 END) AS videos,
                       SUM(CASE WHEN media_type='audio' THEN 1 ELSE 0 END) AS audios,
                       SUM(CASE WHEN media_type='mesh' THEN 1 ELSE 0 END) AS meshes,
                       SUM(CASE WHEN media_type='svg' THEN 1 ELSE 0 END) AS svgs
                FROM media
                WHERE trashed_at IS NULL AND missing_at IS NULL
                GROUP BY date_key
                ORDER BY date_key DESC
                """
            ).fetchall()
        result = [dict(row) for row in rows]
        if include_empty:
            filtered = result
        else:
            filtered = [row for row in result if int(row.get("total") or 0) > 0]
        with _SUMMARY_CACHE_LOCK:
            _SUMMARY_CACHE[cache_key] = (revision, [dict(row) for row in filtered])
        return filtered

    def has_video_items(self) -> bool:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM media WHERE media_type = 'video' AND missing_at IS NULL LIMIT 1"
            ).fetchone()
        return row is not None

    def list_items(
        self,
        *,
        date_key: str | None = None,
        media_type: str | None = None,
        query: str | None = None,
        favorite: bool | None = None,
        tag: str | None = None,
        rating_min: int | None = None,
        model_query: str | None = None,
        preset_id: str | None = None,
        orientation: str | None = None,
        collection_id: str | None = None,
        cursor: str | None = None,
        limit: int = 48,
        sort: str = "newest",
        include_date_summary: bool = True,
        include_trashed: bool = False,
    ) -> dict[str, Any]:
        self.initialize()
        limit = max(1, min(int(limit or 48), _MAX_PAGE_SIZE))
        sort = "oldest" if str(sort or "").lower() == "oldest" else "newest"
        clauses = ["trashed_at IS NOT NULL"] if include_trashed else ["trashed_at IS NULL", "missing_at IS NULL"]
        params: list[Any] = []
        if date_key:
            date_key = str(date_key).strip()
            if not DATE_DIR_RE.match(date_key):
                date_key = ""
            if date_key:
                clauses.append("date_key = ?")
                params.append(date_key)
        if media_type in {"image", "video", "audio", "mesh", "svg"}:
            clauses.append("media_type = ?")
            params.append(media_type)
        if favorite is not None:
            clauses.append("favorite = ?")
            params.append(1 if favorite else 0)
        if tag:
            clauses.append("EXISTS (SELECT 1 FROM json_each(media.tags_json) AS tag WHERE lower(tag.value) = lower(?))")
            params.append(_safe_text(tag, 80).strip())
        if rating_min is not None:
            clauses.append("rating >= ?")
            params.append(max(0, min(int(rating_min), 5)))
        if model_query:
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(media.generation_metadata_json, '$.parameters') AS param "
                "WHERE lower(param.key) IN ('model', 'base_model', 'model name', 'checkpoint', 'checkpoint name') "
                "AND CAST(param.value AS TEXT) LIKE ? ESCAPE '\\')"
            )
            params.append(f"%{_escape_like(_safe_text(model_query, 120).strip())}%")
        if orientation == "landscape":
            clauses.append("width > height")
        elif orientation == "portrait":
            clauses.append("height > width")
        elif orientation == "square":
            clauses.append("width = height AND width IS NOT NULL")
        if preset_id:
            clauses.append("preset_id = ?")
            params.append(_safe_text(preset_id, 200).strip())
        if collection_id:
            clauses.append(
                "EXISTS (SELECT 1 FROM collection_items AS membership "
                "WHERE membership.media_id = media.media_id AND membership.collection_id = ?)"
            )
            params.append(str(collection_id)[:80])
        if query:
            pattern = f"%{_escape_like(str(query).strip())[:200]}%"
            clauses.append("(name LIKE ? ESCAPE '\\' OR relative_path LIKE ? ESCAPE '\\' OR generation_text LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\' OR tags_json LIKE ? ESCAPE '\\')")
            params.extend([pattern] * 6)

        decoded = _decode_cursor(cursor)
        if decoded and decoded.get("sort") == sort:
            if sort == "newest":
                clauses.append("(created_at < ? OR (created_at = ? AND media_id < ?))")
            else:
                clauses.append("(created_at > ? OR (created_at = ? AND media_id > ?))")
            params.extend([decoded["created_at"], decoded["created_at"], decoded["id"]])

        order = "created_at DESC, media_id DESC" if sort == "newest" else "created_at ASC, media_id ASC"
        sql = f"SELECT media_id, relative_path, date_key, name, media_type, mime, size, mtime_ns, created_at, width, height, duration_ms, preset_id, generation_task_id, generation_duration_ms, generation_batch_duration_ms, generation_task_duration_ms, generation_batch_size, title, tags_json, rating, favorite, blur_hidden, notes, missing_at, trashed_at, trash_path, original_relative_path, indexed_at FROM media WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?"
        params.append(limit + 1)
        with self._connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._row_to_item(row, include_generation_metadata=False) for row in rows]
        next_cursor = _encode_cursor(float(rows[-1]["created_at"]), str(rows[-1]["media_id"]), sort) if has_more and rows else None
        return {
            "ok": True,
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "date_summary": self.date_summary(include_trashed=include_trashed) if include_date_summary else [],
            "date_key": date_key or "",
            "media_type": media_type or "all",
            "sort": sort,
            "trash": bool(include_trashed),
        }

    def list_presets(self, *, include_trashed: bool = False) -> list[dict[str, Any]]:
        self.initialize()
        visibility = "trashed_at IS NOT NULL" if include_trashed else "trashed_at IS NULL AND missing_at IS NULL"
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT preset_id, COUNT(*) AS item_count FROM media WHERE {visibility} "
                "AND preset_id <> '' GROUP BY preset_id ORDER BY preset_id COLLATE NOCASE"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_collections(self) -> list[dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT c.collection_id, c.title, c.created_at, "
                "COUNT(CASE WHEN m.trashed_at IS NULL AND m.missing_at IS NULL THEN 1 END) AS item_count "
                "FROM collections c LEFT JOIN collection_items ci ON ci.collection_id = c.collection_id "
                "LEFT JOIN media m ON m.media_id = ci.media_id "
                "GROUP BY c.collection_id ORDER BY c.created_at, c.collection_id"
            ).fetchall()
        return [dict(row) for row in rows]

    @_serialize_media_write
    def create_collection(self, title: str) -> dict[str, Any]:
        self.initialize()
        clean_title = _safe_text(title, 100).strip()
        if not clean_title:
            raise ValueError("Collection name is required.")
        collection = {
            "collection_id": f"collection_{secrets.token_hex(12)}",
            "title": clean_title,
            "created_at": time.time(),
            "item_count": 0,
        }
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO collections(collection_id, title, created_at) VALUES(?, ?, ?)",
                (collection["collection_id"], clean_title, collection["created_at"]),
            )
        return collection

    @_serialize_media_write
    def delete_collection(self, collection_id: str) -> bool:
        self.initialize()
        with self._connect() as connection:
            result = connection.execute(
                "DELETE FROM collections WHERE collection_id = ?", (str(collection_id),)
            )
        return result.rowcount > 0

    @_serialize_media_write
    def update_collection_items(self, collection_id: str, media_ids: Iterable[Any], *, remove: bool = False) -> dict[str, Any]:
        self.initialize()
        ids = list(dict.fromkeys(str(value or "") for value in media_ids if value))[:120]
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute(
                "SELECT 1 FROM collections WHERE collection_id = ?", (str(collection_id),)
            ).fetchone():
                raise ValueError("Collection not found.")
            changed = 0
            for media_id in ids:
                if remove:
                    result = connection.execute(
                        "DELETE FROM collection_items WHERE collection_id = ? AND media_id = ?",
                        (collection_id, media_id),
                    )
                else:
                    result = connection.execute(
                        "INSERT OR IGNORE INTO collection_items(collection_id, media_id) "
                        "SELECT ?, media_id FROM media WHERE media_id = ? AND trashed_at IS NULL AND missing_at IS NULL",
                        (collection_id, media_id),
                    )
                changed += result.rowcount
        return {"ok": True, "changed": changed}

    def list_saved_views(self) -> list[dict[str, Any]]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT view_id, title, filters_json, created_at FROM saved_views ORDER BY created_at, view_id"
            ).fetchall()
        return [
            {"view_id": row["view_id"], "title": row["title"],
             "filters": _json_loads(row["filters_json"], {}), "created_at": row["created_at"]}
            for row in rows
        ]

    @_serialize_media_write
    def create_saved_view(self, title: str, filters: dict[str, Any]) -> dict[str, Any]:
        self.initialize()
        clean_title = _safe_text(title, 100).strip()
        if not clean_title:
            raise ValueError("View name is required.")
        if not isinstance(filters, dict):
            raise ValueError("Filters must be an object.")
        allowed = {"date", "type", "q", "favorite", "sort", "tag", "rating_min", "model", "preset", "orientation", "collection"}
        clean_filters = {key: value for key, value in filters.items()
                         if key in allowed and isinstance(value, (str, int, bool)) and len(str(value)) <= 200}
        view = {
            "view_id": f"view_{secrets.token_hex(12)}",
            "title": clean_title,
            "filters": clean_filters,
            "created_at": time.time(),
        }
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO saved_views(view_id, title, filters_json, created_at) VALUES(?, ?, ?, ?)",
                (view["view_id"], clean_title, _json_dumps(clean_filters), view["created_at"]),
            )
        return view

    @_serialize_media_write
    def delete_saved_view(self, view_id: str) -> bool:
        self.initialize()
        with self._connect() as connection:
            result = connection.execute("DELETE FROM saved_views WHERE view_id = ?", (str(view_id),))
        return result.rowcount > 0

    @_serialize_media_write
    def batch_update_user_metadata(
        self, media_ids: Iterable[Any], *, add_tags: Iterable[Any] | None = None,
        rating: int | None = None, favorite: bool | None = None, blur_hidden: bool | None = None,
    ) -> dict[str, Any]:
        self.initialize()
        ids = list(dict.fromkeys(str(value) for value in media_ids if value))
        if blur_hidden is not None and len(ids) > 120:
            raise ValueError("At most 120 media items can be marked per request.")
        ids = ids[:120]
        tags = [_safe_text(value, 80).strip() for value in (add_tags or [])]
        tags = [value for value in tags if value][:80]
        if not tags and rating is None and favorite is None and blur_hidden is None:
            raise ValueError("No metadata changes supplied.")
        # Thumbnail marks follow a record through the trash. Other batch metadata edits target the active library.
        mark_only = blur_hidden is not None and not tags and rating is None and favorite is None
        available = "missing_at IS NULL" if mark_only else "trashed_at IS NULL AND missing_at IS NULL"
        updated: list[str] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for media_id in ids:
                row = connection.execute(
                    f"SELECT tags_json FROM media WHERE media_id = ? AND {available}",
                    (media_id,),
                ).fetchone()
                if not row:
                    continue
                fields: list[str] = []
                values: list[Any] = []
                if tags:
                    existing = _json_loads(row["tags_json"], [])
                    by_name = {str(value).casefold() for value in existing}
                    for tag in tags:
                        if tag.casefold() not in by_name:
                            existing.append(tag)
                            by_name.add(tag.casefold())
                    fields.append("tags_json = ?")
                    values.append(_json_dumps(existing[:80]))
                if rating is not None:
                    fields.append("rating = ?")
                    values.append(max(0, min(int(rating), 5)))
                if favorite is not None:
                    fields.append("favorite = ?")
                    values.append(1 if favorite else 0)
                if blur_hidden is not None:
                    fields.append("blur_hidden = ?")
                    values.append(int(blur_hidden))
                connection.execute(
                    f"UPDATE media SET {', '.join(fields)} WHERE media_id = ?", (*values, media_id)
                )
                updated.append(media_id)
        return {"ok": True, "updated": updated}

    def get_item(
        self,
        media_id: str,
        include_trashed: bool = False,
        *,
        include_generation_metadata: bool = True,
        refresh_generation_metadata: bool = True,
    ) -> dict[str, Any] | None:
        self.initialize()
        clauses = ["media_id = ?"]
        params: list[Any] = [str(media_id or "")]
        if not include_trashed:
            clauses.extend(["trashed_at IS NULL", "missing_at IS NULL"])
        with self._connect() as connection:
            row = connection.execute(f"SELECT * FROM media WHERE {' AND '.join(clauses)}", params).fetchone()
        if not row:
            return None
        item = self._row_to_item(row, include_generation_metadata=include_generation_metadata)
        if include_generation_metadata and refresh_generation_metadata:
            item = self._refresh_stale_embedded_metadata(row, item)
        elif include_generation_metadata:
            item["generation_metadata_needs_refresh"] = (
                _metadata_needs_refresh(item.get("generation_metadata")) or row["generation_info_version"] < 1
            )
        return item

    def file_facts(self, absolute_path: str) -> dict[str, Any]:
        """Read dimensions and timing for a current output, without scanning or metadata decoding."""
        try:
            path = os.path.realpath(os.path.abspath(absolute_path))
            relative = os.path.relpath(path, self.outputs_root).replace(os.sep, "/")
            if not _path_under(self.outputs_root, relative):
                return {}
            stat = os.stat(path)
        except (OSError, ValueError, TypeError):
            return {}
        facts = {"width": None, "height": None, **dict.fromkeys(TIMING_FIELDS)}
        if os.path.isfile(self.db_path):
            self.initialize()
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT size, mtime_ns, width, height, generation_duration_ms, generation_batch_duration_ms, "
                    "generation_task_duration_ms, generation_batch_size FROM media WHERE relative_path=? "
                    "AND trashed_at IS NULL AND missing_at IS NULL", (relative,),
                ).fetchone()
            if row and _source_file_signature(row["size"], row["mtime_ns"]) == _source_file_signature(stat.st_size, stat.st_mtime_ns):
                facts.update({key: row[key] for key in facts})
        if not (facts["width"] and facts["height"]) and os.path.splitext(path)[1].lower() in IMAGE_EXTENSIONS:
            facts["width"], facts["height"] = _image_dimensions(path)
        return facts

    def related_items(self, media_id: str, limit: int = 12) -> list[dict[str, Any]]:
        self.initialize()
        source = self.get_item(media_id)
        metadata = source.get("generation_metadata") if source else None
        prompt = str(metadata.get("prompt") or "").strip() if isinstance(metadata, dict) else ""
        if not prompt:
            return []
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM media WHERE media_id != ? AND trashed_at IS NULL AND missing_at IS NULL "
                "AND json_extract(generation_metadata_json, '$.prompt') = ? "
                "ORDER BY created_at DESC, media_id DESC LIMIT ?",
                (str(media_id), prompt, max(1, min(int(limit), 24))),
            ).fetchall()
        return [self._row_to_item(row, include_generation_metadata=False) for row in rows]

    @_serialize_media_write
    def update_user_metadata(
        self,
        media_id: str,
        *,
        title: str | None = None,
        tags: Iterable[Any] | None = None,
        rating: int | None = None,
        favorite: bool | None = None,
        blur_hidden: bool | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        self.initialize()
        updates: list[str] = []
        params: list[Any] = []
        if title is not None:
            updates.append("title = ?")
            params.append(_safe_text(title, 240).strip())
        if tags is not None:
            clean_tags = []
            seen = set()
            for value in tags:
                tag = _safe_text(value, 80).strip()
                if tag and tag.casefold() not in seen:
                    clean_tags.append(tag)
                    seen.add(tag.casefold())
            updates.append("tags_json = ?")
            params.append(_json_dumps(clean_tags[:80]))
        if rating is not None:
            updates.append("rating = ?")
            params.append(max(0, min(int(rating), 5)))
        if favorite is not None:
            updates.append("favorite = ?")
            params.append(1 if favorite else 0)
        if blur_hidden is not None:
            updates.append("blur_hidden = ?")
            params.append(int(blur_hidden))
        if notes is not None:
            updates.append("notes = ?")
            params.append(_safe_text(notes, 4000))
        if not updates:
            return self.get_item(media_id, include_trashed=True)
        params.append(str(media_id or ""))
        where = "media_id = ?"
        if blur_hidden is not None:
            where += " AND missing_at IS NULL"
        with self._connect() as connection:
            if not connection.execute(f"UPDATE media SET {', '.join(updates)} WHERE {where}", params).rowcount:
                return None
        return self.get_item(media_id, include_trashed=True, refresh_generation_metadata=blur_hidden is None)

    @contextmanager
    def _file_move_transaction(self):
        moves: list[tuple[str, str]] = []
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection, moves
        except Exception as exc:
            # SQLite has rolled back before files return to their original locations.
            for source, target in reversed(moves):
                try:
                    if os.path.lexists(source):
                        raise FileExistsError(f"Recovery target already exists: {source}")
                    shutil.move(target, source)
                except OSError:
                    exc.add_note(f"Media recovery failed; file retained at {target}; original path: {source}")
                    _LOGGER.exception("Media recovery failed from %s to %s", target, source)
            raise

    def _pending_trash_file(self, media_id: str, source: str) -> str:
        suffix = f"_{media_id}_{os.path.basename(source)}"
        candidates = []
        for entry in os.scandir(self.trash_root):
            if entry.name.endswith(suffix) and entry.name[:-len(suffix)].isdigit() and entry.is_file():
                candidates.append(entry.path)
        if len(candidates) > 1:
            raise OSError("Multiple recoverable trash files exist; media record retained.")
        return candidates[0] if candidates else ""

    @_serialize_media_write
    def trash_items(self, media_ids: Iterable[Any]) -> dict[str, Any]:
        self.initialize()
        deleted: list[str] = []
        removed_missing: list[str] = []
        errors: list[dict[str, str]] = []
        now = time.time()
        ids = list(dict.fromkeys(str(value or "") for value in media_ids))[:120]
        with self._file_move_transaction() as (connection, moves):
            summary_changed = False
            for media_id in ids:
                row = connection.execute("SELECT * FROM media WHERE media_id = ? AND trashed_at IS NULL", (media_id,)).fetchone()
                if not row:
                    errors.append({"id": media_id, "error": "Media item not found."})
                    continue
                source = _path_under(self.outputs_root, row["relative_path"])
                if not source:
                    errors.append({"id": media_id, "error": "Media path is invalid."})
                    continue
                try:
                    os.stat(source)
                except FileNotFoundError:
                    if os.path.lexists(source):
                        errors.append({"id": media_id, "error": "Media path is not a regular file."})
                        continue
                    try:
                        pending_trash = self._pending_trash_file(media_id, source)
                    except OSError as exc:
                        errors.append({"id": media_id, "error": str(exc)})
                        continue
                    if pending_trash:
                        trash_relative = os.path.relpath(pending_trash, self.gallery_root).replace(os.sep, "/")
                        connection.execute(
                            "UPDATE media SET trashed_at = ?, trash_path = ?, original_relative_path = COALESCE(original_relative_path, relative_path), missing_at = NULL WHERE media_id = ?",
                            (now, trash_relative, media_id),
                        )
                        deleted.append(media_id)
                        summary_changed = True
                        continue
                    connection.execute("DELETE FROM media WHERE media_id = ?", (media_id,))
                    removed_missing.append(media_id)
                    summary_changed = True
                    self._remove_cached_thumbnails(media_id)
                    continue
                except OSError as exc:
                    errors.append({"id": media_id, "error": str(exc)})
                    continue
                if not os.path.isfile(source):
                    errors.append({"id": media_id, "error": "Media path is not a regular file."})
                    continue
                trash_name = f"{int(now * 1000)}_{media_id}_{os.path.basename(source)}"
                trash_path = os.path.join(self.trash_root, trash_name)
                try:
                    shutil.move(source, trash_path)
                except OSError as exc:
                    errors.append({"id": media_id, "error": str(exc)})
                    continue
                moves.append((source, trash_path))
                trash_relative = os.path.relpath(trash_path, self.gallery_root).replace(os.sep, "/")
                connection.execute(
                    "UPDATE media SET trashed_at = ?, trash_path = ?, original_relative_path = COALESCE(original_relative_path, relative_path), missing_at = NULL WHERE media_id = ?",
                    (now, trash_relative, media_id),
                )
                deleted.append(media_id)
                summary_changed = True
            if summary_changed:
                self._bump_revision(connection)
        if summary_changed:
            self._clear_summary_cache()
            invalidate_legacy_gallery_cache(self.user_did)
        return {"ok": bool(deleted or removed_missing) and not errors, "trashed": deleted, "removed_missing": removed_missing, "errors": errors}

    @_serialize_media_write
    def restore_items(self, media_ids: Iterable[Any]) -> dict[str, Any]:
        self.initialize()
        restored: list[str] = []
        errors: list[dict[str, str]] = []
        ids = list(dict.fromkeys(str(value or "") for value in media_ids))[:120]
        with self._file_move_transaction() as (connection, moves):
            summary_changed = False
            for media_id in ids:
                row = connection.execute("SELECT * FROM media WHERE media_id = ? AND trashed_at IS NOT NULL", (media_id,)).fetchone()
                if not row:
                    errors.append({"id": media_id, "error": "Trashed media item not found."})
                    continue
                trash_path = _path_under(self.gallery_root, row["trash_path"] or "")
                target = _path_under(self.outputs_root, row["original_relative_path"] or row["relative_path"])
                if not trash_path or not os.path.isfile(trash_path):
                    errors.append({"id": media_id, "error": "Trash file is missing."})
                    continue
                if not target:
                    errors.append({"id": media_id, "error": "Original output path is invalid."})
                    continue
                if os.path.exists(target):
                    errors.append({"id": media_id, "error": "Original output path already exists."})
                    continue
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.move(trash_path, target)
                except OSError as exc:
                    errors.append({"id": media_id, "error": str(exc)})
                    continue
                moves.append((trash_path, target))
                connection.execute(
                    "UPDATE media SET trashed_at = NULL, trash_path = NULL, missing_at = NULL WHERE media_id = ?",
                    (media_id,),
                )
                restored.append(media_id)
                summary_changed = True
            if summary_changed:
                self._bump_revision(connection)
        if summary_changed:
            self._clear_summary_cache()
            invalidate_legacy_gallery_cache(self.user_did)
        return {"ok": bool(restored) and not errors, "restored": restored, "errors": errors}

    @_serialize_media_write
    def purge_trash(self, media_ids: Iterable[Any] | None = None) -> dict[str, Any]:
        self.initialize()
        ids = list(dict.fromkeys(str(value or "") for value in (media_ids or [])))[:120]
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if ids:
                placeholders = ",".join("?" for _ in ids)
                rows = connection.execute(f"SELECT * FROM media WHERE trashed_at IS NOT NULL AND media_id IN ({placeholders})", ids).fetchall()
            else:
                rows = connection.execute("SELECT * FROM media WHERE trashed_at IS NOT NULL").fetchall()
            purged: list[str] = []
            errors: list[dict[str, str]] = []
            for row in rows:
                trash_path = _path_under(self.gallery_root, row["trash_path"] or "")
                try:
                    if trash_path and os.path.exists(trash_path):
                        os.remove(trash_path)
                    media_id = str(row["media_id"])
                    if row["media_type"] == "mesh":
                        from modules.trellis_texturing import reference_path
                        reference_path(self, media_id).unlink(missing_ok=True)
                    self._remove_cached_thumbnails(media_id)
                    connection.execute("DELETE FROM media WHERE media_id = ?", (row["media_id"],))
                    purged.append(str(row["media_id"]))
                except OSError as exc:
                    errors.append({"id": str(row["media_id"]), "error": str(exc)})
            if purged:
                self._bump_revision(connection)
        if purged:
            self._clear_summary_cache()
            invalidate_legacy_gallery_cache(self.user_did)
        return {"ok": not errors, "purged": purged, "errors": errors}

    def _remove_cached_thumbnails(self, media_id: str) -> None:
        thumbnail_root = os.path.join(self.gallery_root, "thumbnails")
        try:
            with os.scandir(thumbnail_root) as entries:
                for entry in entries:
                    if not entry.name.startswith(f"{media_id}_") or not entry.name.lower().endswith((".jpg", ".webp")):
                        continue
                    if entry.is_file():
                        try:
                            os.remove(entry.path)
                        except OSError:
                            pass
        except OSError:
            pass

    def media_path(self, media_id: str, include_trashed: bool = False) -> str:
        item = self.get_item(media_id, include_trashed=include_trashed, include_generation_metadata=False)
        if not item:
            return ""
        relative_path = item.get("trash_path") if item.get("is_trashed") else item.get("relative_path")
        root = self.gallery_root if item.get("is_trashed") else self.outputs_root
        path = _path_under(root, relative_path or "")
        return path if path and os.path.isfile(path) else ""

    def thumbnail_path(
        self, media_id: str, max_size: int = 640, include_trashed: bool = False,
        source_version: str = "",
    ) -> str:
        """Return a cached image thumbnail; video cards use the Gradio poster route."""

        item = self.get_item(media_id, include_trashed=include_trashed, include_generation_metadata=False)
        if not item or item.get("media_type") not in {"image", "svg"}:
            return ""
        if item.get("is_trashed") and not include_trashed:
            return ""
        source_root = self.gallery_root if item.get("is_trashed") else self.outputs_root
        source_relative = item.get("trash_path") if item.get("is_trashed") else item.get("relative_path")
        source = _path_under(source_root, source_relative or "")
        if not source or not os.path.isfile(source):
            return ""
        try:
            source_stat = os.stat(source)
        except OSError:
            return ""
        signature = _source_file_signature(source_stat.st_size, source_stat.st_mtime_ns)
        version = _thumbnail_version(signature)
        if source_version and source_version not in {version, signature, str(source_stat.st_mtime_ns)}:
            return ""
        thumbnail_root = os.path.join(self.gallery_root, "thumbnails")
        os.makedirs(thumbnail_root, exist_ok=True)
        target = os.path.join(thumbnail_root, f"{media_id}_{int(max_size)}_{version}.webp")
        try:
            if os.path.isfile(target):
                return target
        except OSError:
            pass
        try:
            temporary = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
            if item["media_type"] == "svg":
                from modules.svg_media import write_thumbnail

                write_thumbnail(source, temporary, max_size)
            else:
                from PIL import Image

                with Image.open(source) as image:
                    has_alpha = "A" in image.getbands() or "transparency" in image.info
                    image = image.convert("RGBA" if has_alpha else "RGB")
                    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                    image.save(temporary, format="WEBP", quality=84, alpha_quality=100, method=3)
            current_stat = os.stat(source)
            if signature != _source_file_signature(current_stat.st_size, current_stat.st_mtime_ns):
                os.remove(temporary)
                return ""
            try:
                os.replace(temporary, target)
            except OSError:
                # Another request may have published this exact version on Windows.
                if not os.path.isfile(target):
                    raise
                os.remove(temporary)
            return target
        except Exception:
            try:
                if "temporary" in locals() and os.path.exists(temporary):
                    os.remove(temporary)
            except OSError:
                pass
            return ""


def get_user_media_library(user_did: Any = None, state_params: dict[str, Any] | None = None) -> MediaLibrary:
    did = resolve_user_did(user_did, state_params)
    return MediaLibrary(_default_outputs_root(did), _default_gallery_root(did), did)


def queue_media_file_index(absolute_path: str, user_did: Any = None, *, generation: dict[str, Any] | None = None) -> bool:
    """Queue a completed output for indexing without blocking generation."""

    path = os.path.abspath(os.fspath(absolute_path)) if absolute_path else ""
    if not path or os.path.splitext(path)[1].lower() not in SUPPORTED_EXTENSIONS:
        return False
    did = resolve_user_did(user_did)
    output_root = _default_outputs_root(did)
    try:
        if os.path.commonpath([output_root, path]) != output_root:
            return False
    except ValueError:
        return False

    def worker() -> None:
        try:
            library = get_user_media_library(did)
            result = library.index_file(path, generation=generation) if generation is not None else library.index_file(path)
            if result.get("indexed"):
                _LOGGER.debug(
                    "Queued media index completed: user_did=%s path=%s added=%s changed=%s",
                    did,
                    path,
                    result.get("added"),
                    result.get("changed"),
                )
        except Exception:
            _LOGGER.exception("Queued media index failed: user_did=%s path=%s", did, path)

    try:
        _INDEX_EXECUTOR.submit(worker)
    except RuntimeError:
        return False
    return True


def scan_user_media(user_did: Any = None, state_params: dict[str, Any] | None = None, max_seconds: float | None = 20.0) -> dict[str, Any]:
    return get_user_media_library(user_did, state_params).scan(max_seconds=max_seconds)
