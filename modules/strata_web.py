"""Browser-only management of Studio's pinned Windows Strata runtime."""
from contextlib import ExitStack
import errno
from functools import lru_cache
import importlib.metadata
import json
import logging
from pathlib import Path
import secrets
import subprocess
import sys
import threading

from fastapi import Request
from fastapi.responses import JSONResponse

import shared
from modules import strata_runtime
from tools import strata_devices, strata_install


logger = logging.getLogger(__name__)
ACTIVE = {"download", "retry", "verify", "cancelling", "installing"}
SUPPORTED = bool(strata_install.PLATFORM)


def _actor(request, browser_did):
    if request.headers.get("authorization"):
        return ""
    try:
        token = shared.token
        if token is None:
            return ""
        admin = token.get_admin_did()
        if not admin:
            return "local"
        did = browser_did(request)
        if did and did == admin and token.is_admin(did):
            return "admin:" + did
    except Exception:
        logger.debug("Cannot verify Strata installation permissions", exc_info=True)
    return ""


def _installed():
    try:
        return importlib.metadata.version("simpai-strata")
    except importlib.metadata.PackageNotFoundError:
        return ""


@lru_cache(maxsize=1)
def _hardware():
    try:
        result = subprocess.run([sys.executable, "-I", "-B", str(Path(strata_devices.__file__))],
                                capture_output=True, timeout=7, check=True)
        data = json.loads(result.stdout)
        variant, hint = strata_devices.recommend(data)
        return {"recommended": variant, "hint": hint, "devices": data.get("devices", [])}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        return {"recommended": "", "hint": "no_device", "devices": []}


class InstallManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.job = {"stage": "idle", "id": ""}
        self.cancelled = threading.Event()

    def snapshot(self):
        with self.lock:
            return self.job.copy()

    def start(self, version, expected, previous, authorized):
        item = next((row for row in strata_install.catalog()["online"].values()
                     if row["version"] == version), None)
        if not item:
            raise strata_install.InstallError("invalid_manifest")
        with self.lock:
            if self.job["stage"] in ACTIVE or self.job["id"] != previous:
                raise strata_install.InstallError("job_changed")
            if self.job["stage"] == "installed":
                raise strata_install.InstallError("restart_required")
            if _installed() != expected:
                raise strata_install.InstallError("version_changed")
            strata_runtime.check_installable()
            self.cancelled.clear()
            self.job = {"stage": "download", "version": version, "current": 0, "total": item["size"],
                        "id": secrets.token_hex(12)}
            worker = threading.Thread(target=self._run, args=(version, expected, authorized),
                                      name="strata-install", daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self.job.update(stage="failed", error="install_failed")
                raise strata_install.InstallError("install_failed") from None
            return self.job.copy()

    def cancel(self, job_id):
        with self.lock:
            if self.job["id"] != job_id or self.job["stage"] not in {"download", "retry", "verify", "cancelling"}:
                raise strata_install.InstallError("job_changed")
            self.cancelled.set()
            self.job.update(stage="cancelling")
            return self.job.copy()

    def _progress(self, **event):
        with self.lock:
            if self.cancelled.is_set():
                raise strata_install.InstallError("download_cancelled")
            self.job.update(event)

    def _run(self, version, expected, authorized):
        def approve():
            if not authorized():
                raise strata_install.InstallError("permission_changed")
            if _installed() != expected:
                raise strata_install.InstallError("version_changed")
            with self.lock:
                if self.cancelled.is_set():
                    return False
                self.job.update(stage="installing")
            stack.enter_context(strata_runtime.maintenance())
            return True

        try:
            with ExitStack() as stack:
                actual = strata_install.install(None, online_version=version, notify=self._progress,
                                                approve=approve, cancelled=self.cancelled.is_set)
                if actual != version:
                    raise strata_install.InstallError("install_failed")
            result = {"stage": "installed"}
        except strata_install.InstallError as exc:
            result = {"stage": "cancelled"} if str(exc) == "download_cancelled" else {"stage": "failed", "error": str(exc)}
        except Exception as exc:
            logger.warning("Strata installation failed (%s)", type(exc).__name__)
            result = {"stage": "failed", "error": "no_space" if getattr(exc, "errno", None) == errno.ENOSPC else "install_failed"}
        with self.lock:
            self.job.update(result)


def add_routes(app, browser_did):
    manager = InstallManager()

    def reply(code=200, **body):
        return JSONResponse({"ok": code == 200, **body}, status_code=code, headers={"Cache-Control": "no-store"})

    def same_origin(request):
        return (request.headers.get("origin") == f"{request.url.scheme}://{request.url.netloc}"
                and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
                and request.headers.get("content-type", "").split(";")[0].lower() == "application/json")

    @app.post("/vlm-strata/memory", include_in_schema=False)
    def memory(request: Request, payload: dict):
        if not same_origin(request):
            return reply(403, error="invalid_origin")
        if not _actor(request, browser_did):
            return reply(403, error="admin_required")
        version, action = payload.get("version"), payload.get("action")
        if (set(payload) != {"version", "action"} or not isinstance(version, str)
                or not version.startswith(strata_runtime.PREFIX) or len(version) > 2048
                or action not in ("status", "sleep", "wake")):
            return reply(400, error="invalid_request")
        try:
            state = strata_runtime.model_memory(version, None if action == "status" else action)
        except Exception:
            return reply(409, error="memory_failed")
        if action != "status" and state == "busy":
            return reply(409, error="runtime_busy", state=state)
        return reply(state=state)

    @app.get("/vlm-strata", include_in_schema=False)
    def status(request: Request, progress: bool = False):
        if not _actor(request, browser_did):
            return reply(403, error="admin_required")
        if not SUPPORTED:
            return reply(400, error="unsupported_platform")
        if progress:
            return reply(job=manager.snapshot())
        try:
            packages = strata_install.catalog()["online"]
        except strata_install.InstallError as exc:
            if str(exc) == "linux_pending":
                return reply(503, error="linux_pending", installed=_installed())
            return reply(503, error="invalid_manifest")
        choices = {key: {"version": row["version"], "size": row["size"]} for key, row in packages.items()}
        return reply(**_hardware(), installed=_installed(), packages=choices, job=manager.snapshot())

    @app.post("/vlm-strata", include_in_schema=False)
    def change(request: Request, payload: dict):
        if not same_origin(request):
            return reply(403, error="invalid_origin")
        actor = _actor(request, browser_did)
        if not actor:
            return reply(403, error="admin_required")
        if not SUPPORTED:
            return reply(400, error="unsupported_platform")
        try:
            if set(payload) == {"cancel"}:
                job = manager.cancel(payload["cancel"])
            elif set(payload) == {"version", "installed", "previous"}:
                job = manager.start(payload["version"], payload["installed"], payload["previous"],
                                    lambda: _actor(request, browser_did) == actor)
            else:
                return reply(400, error="invalid_request")
        except strata_install.InstallError as exc:
            return reply(409, error=str(exc))
        return reply(job=job)
