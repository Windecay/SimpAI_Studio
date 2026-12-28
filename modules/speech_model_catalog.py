"""Selectable Qwen ASR model catalog and resumable downloads."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time
from urllib.parse import quote
from typing import Any


MODEL_CATALOG = (
    {
        "id": "Qwen3-ASR-0.6B",
        "label": "Qwen3-ASR 0.6B",
        "repo": "Qwen/Qwen3-ASR-0.6B",
        "modelscope_repo": "Qwen/Qwen3-ASR-0.6B",
        "recommended": True,
        "description": "轻量中文语音输入，适合常驻 Agent 和 VLM Chat。",
        "files": (
            "chat_template.json", "config.json", "generation_config.json",
            "configuration.json", "merges.txt", "model.safetensors", "preprocessor_config.json",
            "tokenizer_config.json", "vocab.json",
        ),
    },
    {
        "id": "Qwen3-ASR-1.7B",
        "label": "Qwen3-ASR 1.7B",
        "repo": "Qwen/Qwen3-ASR-1.7B",
        "modelscope_repo": "Qwen/Qwen3-ASR-1.7B",
        "recommended": False,
        "description": "识别质量更高，占用显存和磁盘更多。",
        "files": (
            "chat_template.json", "config.json", "generation_config.json",
            "configuration.json",
            "merges.txt", "model-00001-of-00002.safetensors",
            "model-00002-of-00002.safetensors", "model.safetensors.index.json",
            "preprocessor_config.json", "tokenizer_config.json", "vocab.json",
        ),
    },
)
_REMOTE_CACHE: dict[str, tuple[float, list[str]]] = {}
_CACHE_LOCK = threading.Lock()
_EXCLUDED = {".gitattributes", "README.md"}
_DOWNLOADS: dict[str, dict[str, Any]] = {}
_DOWNLOAD_THREADS: dict[str, threading.Thread] = {}


def _loaded_model_loader():
    """Return an already loaded Studio downloader without importing it.

    Standalone Agent must not import ``modules.model_loader`` merely to render
    the speech settings dialog. That module imports Torch and the whole model
    catalog, which can stall or destabilize an otherwise healthy Agent.
    """
    module = sys.modules.get("modules.model_loader")
    if module is not None and callable(getattr(module, "load_file_from_url", None)):
        return module
    return None


def _root() -> Path:
    configured = os.environ.get("SIMPAI_ASR_ROOT", "").strip()
    if configured:
        return Path(os.path.expandvars(os.path.expanduser(configured)))
    # Keep catalog and download discovery independent from the transcription
    # runtime. Importing that module brings numpy and optional ASR providers
    # into the HTTP process and can stall the setup dialog.
    studio_root = Path(__file__).resolve().parents[1]
    candidates = (
        studio_root / "models" / "ASR",
        studio_root.parent.parent / "SimpleModels" / "ASR",
        studio_root.parent / "SimpleModels" / "ASR",
        Path("SimpleModels") / "ASR",
        Path("models") / "ASR",
    )
    return next(
        (candidate for candidate in candidates
         if candidate.parent.name.casefold() == "simplemodels"),
        candidates[0],
    )


def _selection_path() -> Path:
    return _root() / "selection.json"


def selected_model_id() -> str:
    configured = os.environ.get("SIMPAI_ASR_MODEL_ID", "").strip()
    if configured:
        return configured
    try:
        payload = json.loads(_selection_path().read_text(encoding="utf-8"))
        value = str(payload.get("model_id") or "").strip()
        if value:
            return value
    except (OSError, ValueError):
        pass
    return "Qwen3-ASR-0.6B"


def select_model(model_id: str) -> dict[str, Any]:
    item = next((row for row in MODEL_CATALOG if row["id"] == str(model_id)), None)
    if item is None:
        raise ValueError("unknown_asr_model")
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    _selection_path().write_text(
        json.dumps({"model_id": item["id"]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return item


def _files(item: dict[str, Any]) -> list[str]:
    # Keep the setup dialog responsive. The Qwen3-ASR repository manifests are
    # pinned in the catalog, and the download queue still verifies every file
    # by its published size and package checksum. Remote directory probing is
    # unnecessary here and can leave the UI waiting on a slow hub.
    pinned = list(item.get("files") or ())
    if pinned:
        return pinned
    repo = item["repo"]
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _REMOTE_CACHE.get(repo)
        if cached and cached[0] > now:
            return list(cached[1])
    names = []
    try:
        import requests

        response = requests.get(
            f"https://modelscope.cn/api/v1/models/{item.get('modelscope_repo', repo)}/repo/files"
            "?Revision=master&Recursive=true",
            timeout=(5, 20),
        )
        response.raise_for_status()
        for row in (response.json().get("Data") or {}).get("Files", []):
            name = str(row.get("Path") or row.get("Name") or "").strip()
            if name and name not in _EXCLUDED and not name.endswith(".md"):
                names.append(name)
    except Exception:
        try:
            import requests

            host = os.environ.get("HF_MIRROR", "").strip().rstrip("/")
            api_host = (host if host.startswith("http") else f"https://{host}"
                        if host else "https://huggingface.co")
            response = requests.get(f"{api_host}/api/models/{repo}", timeout=(5, 20))
            response.raise_for_status()
            for row in response.json().get("siblings", []):
                name = str(row.get("rfilename") or "").strip()
                if name and name not in _EXCLUDED and not name.endswith(".md"):
                    names.append(name)
        except Exception:
            names = list(item.get("files") or ())
    if not names:
        names = list(item.get("files") or ())
    if not names:
        raise RuntimeError("asr_model_manifest_empty")
    with _CACHE_LOCK:
        _REMOTE_CACHE[repo] = (now + 300.0, list(names))
    return names


def _local_status(item: dict[str, Any], names: list[str]) -> dict[str, Any]:
    directory = _root() / item["id"]
    files = [{"name": name, "ready": (directory / name).is_file()} for name in names]
    return {
        "directory": str(directory),
        "files": files,
        "ready": bool(files) and all(row["ready"] for row in files),
        "missing_files": [row["name"] for row in files if not row["ready"]],
    }


def catalog(*, include_studio_queue: bool = False) -> dict[str, Any]:
    items = []
    model_loader = _loaded_model_loader() if include_studio_queue else None
    if model_loader is not None:
        try:
            downloads = [
                row for row in model_loader.get_download_queue_snapshot()
                if str(row.get("task_id") or "").startswith("asr/")
            ]
        except Exception:
            downloads = []
    else:
        with _CACHE_LOCK:
            downloads = [dict(row) for row in _DOWNLOADS.values()]
    with _CACHE_LOCK:
        own_downloads = {str(row.get("task_id") or ""): dict(row) for row in _DOWNLOADS.values()}
    for row in downloads:
        own_downloads.setdefault(str(row.get("task_id") or ""), row)
    for item in MODEL_CATALOG:
        try:
            names = _files(item)
            local = _local_status(item, names)
            error = ""
        except Exception as exc:
            names = []
            local = {"directory": str(_root() / item["id"]), "files": [], "ready": False,
                     "missing_files": []}
            error = str(exc)[:300]
        items.append({**item, **local, "files_available": bool(names), "error": error})
    return {"selected_model_id": selected_model_id(), "items": items,
            "downloads": list(own_downloads.values()), "model_root": str(_root()),
            "automatic_download": False}


def local_status() -> dict[str, Any]:
    """Read local ASR files and the lightweight Agent queue only.

    This deliberately avoids runtime activation, Studio's model loader and
    remote repository discovery so polling cannot stall the Agent HTTP server.
    """
    items = []
    with _CACHE_LOCK:
        downloads = [dict(row) for row in _DOWNLOADS.values()]
    for item in MODEL_CATALOG:
        names = list(item.get("files") or ())
        local = _local_status(item, names)
        items.append({**item, **local, "files_available": bool(names), "error": ""})
    return {
        "selected_model_id": selected_model_id(),
        "items": items,
        "downloads": downloads,
        "model_root": str(_root()),
        "automatic_download": False,
    }


def _set_download(task_id: str, **values: Any) -> None:
    with _CACHE_LOCK:
        row = dict(_DOWNLOADS.get(task_id) or {"task_id": task_id})
        row.update(values)
        _DOWNLOADS[task_id] = row


def _download_file(task_id: str, urls: list[str], target: Path) -> None:
    """Download one model file with resume support, outside the inference stack."""
    try:
        import requests

        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        for source in urls:
            try:
                offset = partial.stat().st_size if partial.is_file() else 0
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with requests.get(source, headers=headers, stream=True,
                                  timeout=(15, 60), allow_redirects=True) as response:
                    if response.status_code == 416 and offset:
                        partial.unlink(missing_ok=True)
                        offset = 0
                        headers = {}
                        response = requests.get(source, headers=headers, stream=True,
                                                timeout=(15, 60), allow_redirects=True)
                    response.raise_for_status()
                    if offset and response.status_code == 200:
                        partial.unlink(missing_ok=True)
                        offset = 0
                    total = int(response.headers.get("Content-Length", 0) or 0) + offset
                    current = offset
                    _set_download(task_id, status="downloading", current=current,
                                  total=total, percent=(current / total * 100 if total else 0.0),
                                  file_name=target.name, queued=False)
                    mode = "ab" if offset else "wb"
                    with partial.open(mode) as stream:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if not chunk:
                                continue
                            stream.write(chunk)
                            current += len(chunk)
                            _set_download(
                                task_id,
                                current=current,
                                total=total,
                                percent=(current / total * 100 if total else 0.0),
                            )
                os.replace(partial, target)
                _set_download(task_id, status="done", current=target.stat().st_size,
                              total=target.stat().st_size, percent=100.0,
                              queued=False, error="")
                return
            except Exception as exc:
                _set_download(task_id, last_error=str(exc)[:300])
        _set_download(task_id, status="error", queued=False,
                      error=str((_DOWNLOADS.get(task_id) or {}).get("last_error")
                                or "download_failed")[:300])
    except Exception as exc:
        _set_download(task_id, status="error", queued=False, error=str(exc)[:300])


def _download_model_files(item: dict[str, Any], names: list[str], root: Path) -> None:
    try:
        for name in names:
            target = root / Path(name).name
            task_id = f"asr/{item['id']}/{name}"
            if target.is_file():
                _set_download(task_id, status="done", queued=False,
                             current=target.stat().st_size, total=target.stat().st_size,
                             percent=100.0, file_name=target.name)
                continue
            modelscope_url = (
                f"https://modelscope.cn/models/{item.get('modelscope_repo', item['repo'])}"
                f"/resolve/master/{quote(name, safe='/')}"
            )
            host = os.environ.get("HF_MIRROR", "").strip().rstrip("/")
            hf_base = (host if host.startswith("http") else f"https://{host}"
                       if host else "https://huggingface.co")
            hf_url = f"{hf_base}/{item['repo']}/resolve/main/{quote(name, safe='/')}"
            _download_file(task_id, [modelscope_url, hf_url], target)
            with _CACHE_LOCK:
                failed = str((_DOWNLOADS.get(task_id) or {}).get("status") or "") == "error"
            if failed:
                return
    finally:
        with _CACHE_LOCK:
            _DOWNLOAD_THREADS.pop(item["id"], None)


def download_model(
    model_id: str,
    *,
    async_task: bool = True,
    use_studio_downloader: bool = False,
) -> dict[str, Any]:
    item = next((row for row in MODEL_CATALOG if row["id"] == str(model_id)), None)
    if item is None:
        raise ValueError("unknown_asr_model")
    names = _files(item)
    root = _root() / item["id"]
    root.mkdir(parents=True, exist_ok=True)
    queued = []
    model_loader = _loaded_model_loader() if use_studio_downloader else None
    # Studio explicitly opts into its established downloader. The standalone
    # Agent always uses the lightweight worker, even if a test or embedding
    # process has imported model_loader for another reason.
    if model_loader is not None:
        for name in names:
            modelscope_url = (
                f"https://modelscope.cn/models/{item.get('modelscope_repo', item['repo'])}"
                f"/resolve/master/{quote(name, safe='/')}"
            )
            host = os.environ.get("HF_MIRROR", "").strip().rstrip("/")
            hf_base = (host if host.startswith("http") else f"https://{host}"
                       if host else "https://huggingface.co")
            hf_url = f"{hf_base}/{item['repo']}/resolve/main/{quote(name, safe='/')}"
            task_id = f"asr/{item['id']}/{name}"
            model_loader.load_file_from_url(
                [modelscope_url, hf_url], model_dir=str(root), file_name=Path(name).name,
                async_task=async_task, task_id=task_id,
            )
            queued.append({"name": name, "task_id": task_id, "sources": [modelscope_url, hf_url]})
    else:
        with _CACHE_LOCK:
            active = _DOWNLOAD_THREADS.get(item["id"])
            if active is None or not active.is_alive():
                for name in names:
                    task_id = f"asr/{item['id']}/{name}"
                    _DOWNLOADS.setdefault(task_id, {
                        "task_id": task_id, "file_name": Path(name).name,
                        "status": "queued", "queued": True, "current": 0,
                        "total": 0, "percent": 0.0,
                    })
                    queued.append({"name": name, "task_id": task_id})
                worker = threading.Thread(
                    target=_download_model_files, args=(item, names, root),
                    name=f"speech-download-{item['id']}", daemon=True,
                )
                _DOWNLOAD_THREADS[item["id"]] = worker
                worker.start()
            else:
                queued = [
                    {"name": name, "task_id": f"asr/{item['id']}/{name}"}
                    for name in names
                ]
    return {"model_id": item["id"], "directory": str(root), "queued": queued,
            "selected": select_model(item["id"])}
