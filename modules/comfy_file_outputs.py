"""Collect SVG and 3D files from a completed Comfy prompt."""

import datetime
import logging
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from xml.etree import ElementTree

import httpx

from modules import media_library
from modules.mesh_media import MESH_EXTENSIONS, is_mesh_file


logger = logging.getLogger(__name__)
_FILE_LIMITS = {"mesh": 256 * 1024 * 1024, "svg": 32 * 1024 * 1024}
_SVG_TAG = "{http://www.w3.org/2000/svg}svg"


def _output_files(history):
    seen = set()
    outputs = history.get("outputs")
    if not isinstance(outputs, dict):
        return
    for fields in outputs.values():
        if not isinstance(fields, dict):
            continue
        for key in ("3d", "images", "svg", "svgs"):
            files = fields.get(key)
            if not isinstance(files, list):
                continue
            for item in files:
                if not isinstance(item, dict) or item.get("type") != "output":
                    continue
                filename = item.get("filename")
                subfolder = item.get("subfolder", "")
                if not isinstance(filename, str) or not isinstance(subfolder, str):
                    continue
                if (not filename or filename in (".", "..") or any(c in filename for c in "/\\:")
                        or any(ord(c) < 32 for c in filename + subfolder)):
                    continue
                subfolder = subfolder.replace("\\", "/")
                if ":" in subfolder or subfolder.startswith("/") or ".." in subfolder.split("/"):
                    continue
                extension = Path(filename).suffix.lower()
                if key == "3d" and extension in MESH_EXTENSIONS:
                    media_type = "mesh"
                elif key != "3d" and extension == ".svg":
                    media_type = "svg"
                else:
                    continue
                if (subfolder, filename) not in seen:
                    seen.add((subfolder, filename))
                    yield media_type, subfolder, filename


def _completed_history(client, prompt_id, cancelled):
    deadline = time.monotonic() + 2.0
    url = f"/history/{quote(prompt_id, safe='')}"
    while not cancelled():
        response = client.get(url)
        response.raise_for_status()
        item = response.json().get(prompt_id)
        if item is not None:
            status = item.get("status") or {}
            return item if status.get("completed") is True and status.get("status_str") == "success" else {}
        if time.monotonic() >= deadline:
            return {}
        time.sleep(0.05)
    return {}


def _copy_file(client, directory, media_type, subfolder, filename, cancelled):
    extension = Path(filename).suffix.lower()
    if media_type == "svg":
        directory = directory / uuid4().hex[:16]
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (filename if media_type == "svg" else f"{uuid4().hex[:16]}_{Path(filename).stem[:80]}{extension}")
    temporary = None
    try:
        with client.stream("GET", "/view", params={"type": "output", "subfolder": subfolder, "filename": filename}) as response:
            response.raise_for_status()
            size = 0
            deadline = time.monotonic() + 60.0
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".output-", suffix=".part", delete=False) as file:
                temporary = Path(file.name)
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    if cancelled():
                        return None
                    size += len(chunk)
                    if size > _FILE_LIMITS[media_type] or time.monotonic() >= deadline:
                        raise ValueError(f"Comfy {media_type} file exceeded the transfer limit")
                    file.write(chunk)
        if cancelled() or not size:
            return None
        if media_type == "mesh" and not is_mesh_file(temporary, extension=extension):
            return None
        if media_type == "svg" and ElementTree.parse(temporary).getroot().tag != _SVG_TAG:
            return None
        os.replace(temporary, destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if media_type == "svg" and not destination.exists():
            directory.rmdir()


def save_comfy_file_outputs(pipeline, prompt_id, user_did, generation, *, cancelled, transport=None):
    if not prompt_id or cancelled():
        return []
    saved = []
    with httpx.Client(
        base_url=f"http://{pipeline.server_address()}", timeout=httpx.Timeout(10.0, connect=2.0),
        transport=transport, trust_env=False,
    ) as client:
        history = _completed_history(client, str(prompt_id), cancelled)
        files = list(_output_files(history))
        if not files or cancelled():
            return saved
        library = media_library.get_user_media_library(user_did)
        date = datetime.date.today().isoformat()
        for media_type, subfolder, filename in files:
            if cancelled():
                break
            folder = "3d" if media_type == "mesh" else "svg"
            directory = media_library._path_under(library.outputs_root, f"{date}/{folder}")
            if not directory:
                raise ValueError("Comfy output directory is outside the user's output root")
            try:
                path = _copy_file(client, Path(directory), media_type, subfolder, filename, cancelled)
                if path is None:
                    continue
                indexed = library.index_file(path, generation=generation)
                if not indexed.get("indexed"):
                    raise ValueError(f"Unable to index {media_type}: {indexed.get('reason', 'unknown')}")
            except (httpx.HTTPError, OSError, ValueError, ElementTree.ParseError):
                logger.exception("Unable to import Comfy %s output: prompt_id=%s, file=%s", media_type, prompt_id, filename)
                continue
            saved.append((media_type, indexed["media_id"], str(path)))
    return saved
