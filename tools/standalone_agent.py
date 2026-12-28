"""Launcher child. The private control channel is stdin/stdout; the web listener is loopback only."""
import errno
from contextlib import contextmanager, nullcontext, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
AGENT_VERSION = "1.0.3"
sys.path.insert(0, str(ROOT))
WEB = ROOT / "javascript" / "standalone_agent"
STATIC = {
    "/": (WEB / "index.html", "text/html"),
    "/chat.css": (WEB / "chat.css", "text/css"),
    "/monitor.css": (WEB / "monitor.css", "text/css"),
    "/monitor.js": (WEB / "monitor.js", "text/javascript"),
    "/transcript.css": (WEB / "transcript.css", "text/css"),
    "/markdown-it.js": (WEB.parent / "vendor/markdown-it/markdown-it-15.0.2.min.js", "text/javascript"),
    "/chat_rich_text.js": (WEB.parent / "chat_rich_text.js", "text/javascript"),
    "/speech_input.js": (WEB.parent / "speech_input.js", "text/javascript"),
    "/transcript.js": (WEB / "transcript.js", "text/javascript"),
    "/message_actions.js": (WEB / "message_actions.js", "text/javascript"),
    "/theme.js": (WEB / "theme.js", "text/javascript"),
    "/commands.js": (WEB / "commands.js", "text/javascript"),
    "/controls.js": (WEB / "controls.js", "text/javascript"),
    "/controls.css": (WEB / "controls.css", "text/css"),
    "/resources.js": (WEB / "resources.js", "text/javascript"),
    "/explorer.js": (WEB / "explorer.js", "text/javascript"),
    "/explorer.css": (WEB / "explorer.css", "text/css"),
    "/projects.js": (WEB / "projects.js", "text/javascript"),
    "/projects.css": (WEB / "projects.css", "text/css"),
    "/workspace.js": (WEB / "workspace.js", "text/javascript"),
    "/line_changes.js": (WEB / "line_changes.js", "text/javascript"),
    "/chat.js": (WEB / "chat.js", "text/javascript"),
    "/skills.js": (WEB / "skills.js", "text/javascript"),
    "/skills.css": (WEB / "skills.css", "text/css"),
    "/conversations.js": (WEB / "conversations.js", "text/javascript"),
    "/roleplay.js": (WEB / "roleplay.js", "text/javascript"),
    "/story.js": (WEB / "story.js", "text/javascript"),
    "/story_input.js": (WEB / "story_input.js", "text/javascript"),
    "/story.css": (WEB / "story.css", "text/css"),
    "/story_archive.js": (WEB / "story_archive.js", "text/javascript"),
    "/story_codec.js": (WEB.parent / "describe_vlm_chat.js", "text/javascript"),
    "/studio_stories.js": (WEB / "studio_stories.js", "text/javascript"),
    "/cast.js": (WEB / "cast.js", "text/javascript"),
    "/cast_samples.js": (WEB / "cast_samples.js", "text/javascript"),
    "/jobs.js": (WEB / "jobs.js", "text/javascript"),
    "/missions.js": (WEB / "missions.js", "text/javascript"),
    "/prompt_editor.js": (WEB / "prompt_editor.js", "text/javascript"),
    "/project_outputs.js": (WEB / "project_outputs.js", "text/javascript"),
    "/image_api.js": (WEB / "image_api.js", "text/javascript"),
    "/vlm_file_workspace.js": (WEB.parent / "vlm_file_workspace.js", "text/javascript"),
    "/vlm_workspace_preview.js?v=2": (WEB.parent / "vlm_workspace_preview.js", "text/javascript"),
    "/vendor/es-module-lexer-1.7.0.js": (WEB.parent / "vendor" / "es-module-lexer-1.7.0.js", "text/javascript"),
    "/preview.html": (WEB / "preview.html", "text/html"),
}
OUTPUT_LOCK = threading.Lock()


def notify(**event):
    with OUTPUT_LOCK:
        print(json.dumps(event, ensure_ascii=True), flush=True)


def install_component(option, value):
    from tools.strata_install import InstallError, install

    def ready():
        # Download can be stopped until the launcher commits to the pip phase.
        notify(stage="verified")
        return sys.stdin.readline().strip() == "install"

    try:
        version = (install(None, online_version=value, notify=notify, approve=ready)
                   if option == "--install-online" else install(Path(value)))
    except InstallError as exc:
        error = "install_busy" if str(exc) == "runtime_busy" else str(exc)
        notify(error=error if option == "--install-online" or error == "install_busy" else "install_failed")
        return 1
    except OSError as exc:
        notify(error="no_space" if exc.errno == errno.ENOSPC else "install_failed")
        return 1
    notify(installed=True, version=version)
    return 0


class Handler(BaseHTTPRequestHandler):
    timeout = 30
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def headers_for(self, status, mime):
        # Every Agent request has a bounded lifetime. Explicitly close the
        # response so browser polling cannot accumulate CLOSE_WAIT sockets
        # after a tab or stream disappears.
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.path == "/preview.html":
            # Separate opaque sandbox: the page's own srcdoc policy can permit inline scripts here only.
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'self'; "
                             "sandbox allow-scripts allow-pointer-lock; script-src 'unsafe-inline' data:; "
                             "style-src 'unsafe-inline' data:; font-src data:; img-src data: blob:; media-src data: blob:; "
                             "connect-src data: blob:; frame-src 'none'; form-action 'none'")
        else:
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                             "frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()

    def reply(self, data, status=200):
        # A tab can close while a save commits. Do not try to send a second
        # error response on the same disconnected socket.
        with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.headers_for(status, "application/json; charset=utf-8")
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode())

    def error(self, code, status=400, details=None):
        error = {"message": code, "code": code}
        if details:
            error["details"] = str(details)[:300]
        if self.path == "/chat" and getattr(self, "_chat_started", None) is not None:
            from modules.standalone_chat_diagnostics import ERRORS, TurnTrace
            trace = TurnTrace(self.server.agent, self._chat_request, self._chat_started)
            info = dict(trace.snapshot(), code=code if code in ERRORS else "request_rejected", http=status)
            trace.record(info)
            error["diagnostic"] = info
        self.reply({"error": error}, status)

    def authorized(self):
        if self.headers.get("Host") != self.server.address or self.headers.get("Origin") not in (
                None, "http://" + self.server.address):
            self.error("invalid_origin", 403)
            return False
        if self.path in STATIC or self.path == "/language.js":
            return True
        key = self.server.api_key if self.path.startswith("/v1/") else self.server.ui_key
        if not key or not secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                                 ("Bearer " + key).encode()):
            self.error("unauthorized", 401)
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        agent = self.server.agent
        if self.path == "/v1/models":
            self.reply({"object": "list", "data": [{"id": agent.model, "object": "model",
                        "context_window": agent.ctx, "max_output_tokens": agent.ctx - 1,
                        "vision": agent.vision, "owned_by": "simpai"}]})
        elif self.path == "/speech-status":
            from modules.speech_model_catalog import local_status
            self.reply({
                "engine": "local_asr",
                "model_id": local_status()["selected_model_id"],
                "model_ready": False,
                "model_configured": bool(local_status()["items"]),
                "provider": "",
                "runtime_deferred": True,
                "automatic_download": False,
            })
        elif self.path == "/speech-models":
            from modules.speech_model_catalog import local_status
            try:
                self.reply({"models": local_status(), "runtime": {
                    "runtime_ready": None,
                    "runtime_deferred": True,
                    "automatic_install": False,
                }})
            except Exception as exc:
                self.error("speech_model_status_failed", 503, details=str(exc)[:300])
        elif self.path == "/speech-model-status":
            from modules.speech_model_catalog import local_status
            try:
                self.reply({"models": local_status(), "runtime": {
                    "runtime_ready": None,
                    "runtime_deferred": True,
                    "automatic_install": False,
                }})
            except Exception as exc:
                self.error("speech_model_status_failed", 503, details=str(exc)[:300])
        elif self.path == "/monitor":
            self.reply(agent.monitor.snapshot(agent))
        elif self.path == "/status":
            background = getattr(self.server, "background", None)
            self.reply({"agent_version": AGENT_VERSION, "model": agent.model, "state": agent.state, "vision": agent.vision, "context": agent.ctx,
                        "engine": agent.engine, "background": background.active() if background else {},
                        "folder_owner": self.server.conversations.folder_owner,
                        "reasoning_efforts": agent.reasoning_efforts,
                        "control_vector": agent.control_vector, "vector_default": agent.vector_default,
                        "remote": agent.remote, "independent": agent.independent, "tools": not agent.remote or agent.client.tools,
                        "studio": bool(getattr(self.server, "jobs", None) and self.server.jobs.studio)})
        elif self.path == "/jobs":
            items = self.server.jobs.public() + self.server.comfy.public() + self.server.cloud.public()
            self.reply({"jobs": sorted(items, key=lambda j: j["created"], reverse=True),
                        "connections": {"studio": self.server.jobs.connection_state,
                                        "comfy": self.server.comfy.connection_state},
                        "approvals": [grant for owner in (self.server.jobs, self.server.comfy, self.server.cloud)
                                      for grant in owner.approval_status()],
                        "studio": bool(self.server.jobs.studio), "comfy": bool(self.server.comfy.studio), "cloud": True})
        elif self.path == "/missions":
            self.reply({"missions": self.server.missions.list(self.headers.get("X-Chat-Id", ""))})
        elif self.path.startswith("/sampling-preview/"):
            parts = self.path.split("/")
            if len(parts) != 4:
                return self.error("preview_unavailable", 404)
            for owner in (self.server.jobs, self.server.comfy):
                data = owner.sampling_preview(parts[2], parts[3])
                if data:
                    with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        self.headers_for(200, "image/webp")
                        self.wfile.write(data)
                    return
            self.error("preview_unavailable", 404)
        elif self.path.startswith(("/reference-preview/", "/reference-thumb/")):
            from urllib.parse import unquote
            try:
                _, route, ident, index = self.path.split("/")
                owner = next(j for j in (self.server.jobs, self.server.comfy, self.server.cloud) if ident in j.items)
                job = owner.items[ident]
                if (not index.isdecimal() or not owner.studio or job["model"] != owner.model
                        or job.get("cast") or job.get("sample") or job["binding"] != owner.binding
                        or job["chat"] != unquote(self.headers.get("X-Chat-Id", ""))):
                    raise ValueError()
                if route == "reference-thumb" and job["source_types"][int(index)] != "image":
                    raise ValueError()
                data, mime = owner.reference_blob(job, int(index), size=160 if route == "reference-thumb" else 1600)
                if owner.items.get(ident) is not job or job["binding"] != owner.binding:
                    raise ValueError()
            except (KeyError, IndexError, ValueError, RuntimeError, OSError, StopIteration):
                return self.error("asset_unavailable", 404)
            with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.headers_for(200, mime)
                self.wfile.write(data)
        elif self.path.startswith(("/result/", "/original/")):
            from modules.standalone_references import EXTENSIONS
            try:
                _, route, job_id, index = self.path.split("/")
                original = route == "original"
                jobs = next(owner for owner in (self.server.jobs, self.server.comfy, self.server.cloud)
                            if job_id in owner.items)
                studio = jobs.studio
                if not studio or not index.isdecimal():
                    raise ValueError()
                jobs.connect(studio)
                job = jobs.items[job_id]
                if job["model"] != jobs.model or (job["state"] not in ("done", "review", "paused", "assessing", "stopped")
                        and not (job.get("batch_total") and job.get("assets"))):
                    raise ValueError()
                if original and (job.get("sample") or job["binding"] != jobs.binding or
                                 self.headers.get("X-Chat-Id") != job["chat"]):
                    raise ValueError()
                if (job.get("sample") or job.get("cast")) and studio.scopes is not None and "characters.read" not in studio.scopes:
                    raise ValueError()
                asset = job["assets"][int(index)]
                image = asset["mime"] in ("image/png", "image/jpeg", "image/webp")
                if image and not original:
                    from modules.standalone_jobs import samples, webp_bytes
                    data, mime = webp_bytes(next(samples(studio, asset)), 2048), "image/webp"
                elif image or asset["mime"] in EXTENSIONS:
                    if original and jobs is self.server.jobs:
                        data, mime = studio.asset(asset["asset_id"], original=True)
                    else:
                        data, mime = studio.asset(asset["asset_id"])
                    if mime != asset["mime"] and {mime, asset["mime"]} != {"audio/wav", "audio/x-wav"}:
                        raise ValueError()
                else:
                    raise ValueError()
                if (jobs.studio is not studio or jobs.items.get(job_id) is not job
                        or job["binding"] != jobs.binding or job["assets"][int(index)] != asset):
                    raise ValueError()
            except (KeyError, IndexError, ValueError, RuntimeError, OSError, StopIteration) as exc:
                if getattr(exc, "code", "") == "asset_too_large":
                    return self.error("asset_too_large", 413)
                return self.error("asset_unavailable", 404)
            with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.headers_for(200, mime)
                self.wfile.write(data)
        elif self.path == "/language.js":
            self.headers_for(200, "text/javascript; charset=utf-8")
            translations = json.loads((WEB / "cn.json").read_text(encoding="utf-8")) if self.server.lang == "cn" else {}
            if translations:
                workspace = (WEB.parent / "vlm_file_workspace.js").read_text(encoding="utf-8")
                shared = json.loads((ROOT / "language" / "cn.json").read_text(encoding="utf-8-sig"))
                translations.update({key: value for key, value in shared.items() if f"'{key}'" in workspace})
            stage = {"__lang": self.server.lang, "translations": translations}
            self.wfile.write(("window.stage = " + json.dumps(stage) + ";").encode())
        elif self.path in STATIC:
            path, mime = STATIC[self.path]
            self.headers_for(200, mime + "; charset=utf-8")
            self.wfile.write(path.read_bytes())
        else:
            self.error("not_found", 404)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path == "/transcribe":
            # Never import speech_transcription in the Agent process. It loads
            # NumPy/OpenBLAS and can hold the interpreter during native DLL
            # initialization. The isolated worker owns the ASR runtime.
            max_audio_bytes = 80 * 1024 * 1024
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= max_audio_bytes:
                    return self.error("invalid_size", 413)
                notify = getattr(self.server.agent, "notify", None)
                raw = self.rfile.read(size)
                if len(raw) != size:
                    return self.error("invalid_size", 400)
                filename = self.headers.get("X-File-Name", "recording.webm")
                suffix = Path(filename).suffix or ".webm"
                with tempfile.NamedTemporaryFile(
                        prefix="simpai_agent_asr_", suffix=suffix, delete=False) as audio_file:
                    audio_file.write(raw)
                    audio_path = Path(audio_file.name)
                try:
                    worker = ROOT / "tools" / "speech_transcription_worker.py"
                    completed = subprocess.run(
                        [
                            sys.executable, "-I", "-B", "-u", str(worker), str(audio_path),
                            self.headers.get("X-Speech-Language", ""),
                            self.headers.get("X-Speech-Prompt", ""),
                        ],
                        cwd=str(ROOT),
                        env={
                            **os.environ,
                            "PYTHONNOUSERSITE": "1",
                            # Keep diagnostics and any library output on the
                            # worker pipe UTF-8 even when the launcher inherits
                            # a legacy Windows console code page.
                            "PYTHONUTF8": "1",
                            "PYTHONIOENCODING": "utf-8",
                        },
                        # The Agent's stdin is the launcher's private control
                        # pipe. Never let an ASR worker inherit that handle.
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=180,
                        check=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                finally:
                    audio_path.unlink(missing_ok=True)
                lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
                payload = json.loads(lines[-1]) if lines else {}
                if completed.returncode != 0 and payload.get("ok") is not True:
                    code = str(payload.get("code") or "speech_transcription_failed")
                    message = str(payload.get("message") or "")[:400]
                    status = 409 if code in {"speech_model_missing", "speech_runtime_missing"} else 422
                    return self.error(code, status, details=message)
                if payload.get("ok") is not True:
                    return self.error("speech_transcription_failed", 503,
                                      details="The ASR worker returned no result.")
                result = payload.get("result") or {}
                return self.reply(result)
            except subprocess.TimeoutExpired:
                return self.error("speech_transcription_timeout", 504)
            except (json.JSONDecodeError, OSError, ValueError) as exc:
                return self.error("speech_transcription_failed", 503, details=str(exc)[:300])
        if self.path == "/speech-model-download":
            from modules.speech_model_catalog import MODEL_CATALOG, download_model
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 64 * 1024:
                    return self.error("invalid_size", 413)
                payload = json.loads(self.rfile.read(size).decode("utf-8"))
                model_id = str((payload if isinstance(payload, dict) else {}).get("model_id") or "")
                if not model_id:
                    return self.error("model_id_required", 422)
                if model_id not in {row["id"] for row in MODEL_CATALOG}:
                    return self.error("unknown_asr_model", 422)

                def start_download():
                    try:
                        download_model(model_id, async_task=True, use_studio_downloader=False)
                    except Exception as exc:
                        try:
                            from modules.speech_model_catalog import _set_download
                            _set_download(
                                f"asr/{model_id}/__request__",
                                status="error", queued=False, error=str(exc)[:300],
                            )
                        except Exception:
                            pass

                threading.Thread(
                    target=start_download,
                    name=f"speech-download-request-{model_id}",
                    daemon=True,
                ).start()
                return self.reply({
                    "model_id": model_id,
                    "accepted": True,
                    "status": "starting",
                }, 202)
            except ValueError as exc:
                self.log_message("speech model download rejected: %s", exc)
                return self.error(str(exc) or "speech_model_download_failed", 422)
            except Exception as exc:
                self.log_message("speech model download failed: %s", exc)
                return self.error("speech_model_download_failed", 503,
                                  details=str(exc)[:300])
        if self.path == "/chat":
            self._chat_started = time.monotonic()
            self._chat_request = secrets.token_hex(16)
        from modules.standalone_agent import checked_messages, completion_request, CompletionParameterError
        from modules.standalone_workspace import ProjectError
        from modules.standalone_conversations import RevisionConflict, chat_effort, system_prompt
        from modules.standalone_stories import PRIVATE_PREFIX
        from modules import standalone_skills
        from modules.vlm_harness import HarnessStopped
        from modules.agent_mcp_client import ConnectionError
        agent = self.server.agent
        api = self.path == "/v1/chat/completions"
        if self.path == "/references":
            from modules.standalone_references import EXTENSIONS, MAX_ASSET_BYTES
            from urllib.parse import unquote
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= MAX_ASSET_BYTES:
                    return self.error("invalid_size", 413)
                mime = self.headers.get_content_type()
                if mime not in EXTENSIONS:
                    return self.error("invalid_media", 415)
                chat = unquote(self.headers.get("X-Chat-Id", ""))
                raw = self.rfile.read(size)
                if len(raw) != size:
                    return self.error("invalid_size", 400)
                handle = self.server.jobs.references.put(chat, mime, raw, name=unquote(self.headers.get("X-File-Name", "")))
                return self.reply({"local": handle, "type": mime.partition("/")[0]})
            except ValueError:
                return self.error("invalid_request")
            except ConnectionError as exc:
                return self.error(exc.code, 409)
            except (sqlite3.Error, OSError):
                return self.error("storage_failed", 503)
        if self.path not in ("/chat", "/task-resume", "/task-reply", "/task-events", "/workspace", "/resources", "/cancel", "/jobs", "/missions", "/image-api", "/position", "/file-result", "/command-decision", "/conversations", "/roleplay", "/skills", "/model-memory", "/transcribe", "/speech-model-download") and not api:
            return self.error("not_found", 404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= (64 if self.path == "/conversations" else 44 if self.path == "/skills" else 12) * 1024 * 1024:
                return self.error("invalid_size", 413)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError()
            if self.path == "/model-memory":
                if set(body) != {"action"} or body["action"] not in ("sleep", "wake"):
                    return self.error("invalid_request")
                if agent.remote or agent.engine != "strata":
                    return self.error("unsupported_model", 409)
                try:
                    if not agent.control(body["action"]):
                        return self.error("busy", 409)
                except Exception:
                    return self.error("memory_failed", 409)
                return self.reply({"state": agent.state})
            if self.path == "/skills":
                return self.reply(standalone_skills.action(body))
            if self.path == "/resources":
                from modules import standalone_resources
                try:
                    result = standalone_resources.action(body, self.server.conversations)
                    if body.get("action") == "preview":
                        data, mime = result
                        self.headers_for(200, mime)
                        with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                            self.wfile.write(data)
                        return
                    return self.reply(result)
                except ProjectError as exc:
                    return self.error(str(exc), 409)
                except (OSError, sqlite3.Error, RevisionConflict, ConnectionError):
                    return self.error("resource_unavailable", 409)
            if self.path == "/workspace":
                try:
                    return self.reply(agent.grants.action(body, agent.commands.programs))
                except ProjectError as exc:
                    return self.error(str(exc), 409)
            if self.path == "/command-decision":
                issue = agent.commands.decide(body)
                return self.error(issue, 409) if issue else self.reply({"ok": True})
            if self.path in ("/conversations", "/roleplay"):
                try:
                    if self.path == "/roleplay":
                        result = self.server.stories.action(body)
                    elif str(body.get("id", "")).startswith(PRIVATE_PREFIX) or "ticket" in body:
                        result = self.server.stories.conversation(body)
                    else:
                        if body.get("action") == "delete":
                            self.server.conversations.validate_delete(body)
                            owners = tuple(owner for owner in (
                                getattr(self.server, "jobs", None),
                                getattr(self.server, "comfy", None),
                                getattr(self.server, "cloud", None),
                            ) if owner is not None)
                            if not all(owner.can_delete_chat(body["id"]) for owner in owners):
                                raise ConnectionError("chat_has_active_jobs")
                        background = getattr(self.server, "background", None)
                        result = (background.conversation(body, agent.instruction) if background else
                                  self.server.conversations.action(body, agent.instruction, self.server.lang))
                        if body.get("action") == "delete" and owners:
                            for owner in owners:
                                owner.delete_chat(body["id"])
                        missions = getattr(self.server, "missions", None)
                        if body.get("action") == "delete" and missions:
                            binding = getattr(getattr(self.server, "jobs", None), "binding", "") or ""
                            missions.delete_chat(body["id"], binding=binding)
                        if body.get("action") == "delete" and hasattr(self.server, "cloud"):
                            self.server.jobs.references.delete_chat(body["id"])
                            self.server.cloud.studio.delete_chat(body["id"])
                except RevisionConflict:
                    return self.error("chat_changed", 409)
                except ConnectionError as exc:
                    return self.error(exc.code, 409)
                except (sqlite3.Error, OSError):
                    return self.error("storage_failed", 503)
                return self.reply(result)
            if self.path in ("/jobs", "/image-api"):
                try:
                    if self.path == "/image-api":
                        cloud = self.server.cloud
                        if body.get("action") == "models":
                            return self.reply(cloud.studio.models(body))
                        with cloud.lock:
                            result = cloud.studio.settings(body)
                            if body["action"] in ("save", "forget"):
                                cloud.clear_approvals(body["chat"])
                        if result:
                            result = dict(result, canvas=cloud.studio.canvas_options(result))
                        return self.reply(result)
                    jobs = {"studio": self.server.jobs, "comfy": self.server.comfy,
                            "cloud": self.server.cloud}[body.get("backend", "studio")]
                    return self.reply(jobs.action(body))
                except ConnectionError as exc:
                    return self.error(exc.code, 409)
                except (sqlite3.Error, OSError):
                    return self.error("storage_failed", 503)
            if self.path == "/missions":
                try:
                    return self.reply(self.server.missions.action(body, binding=self.server.jobs.binding or ""))
                except ConnectionError as exc:
                    return self.error(exc.code, 409)
                except (ValueError, KeyError):
                    return self.error("invalid_request", 400)
                except (sqlite3.Error, OSError):
                    return self.error("storage_failed", 503)
            rid = body.get("request_id")
            if not api and (not isinstance(rid, str) or not 1 <= len(rid) <= 100):
                raise ValueError()
            if not api and rid.startswith("job:"):
                raise ValueError()
            if self.path == "/chat":
                self._chat_request = rid
            if self.path == "/file-result":
                if not agent.file_result(body):
                    return self.error("file_workspace_unavailable", 409)
                return self.reply({"ok": True})
            chat = body.get("chat", "")
            if not api and ("chat" in body and (not isinstance(chat, str) or not 1 <= len(chat) <= 80)):
                raise ValueError()
            if self.path == "/position":
                return self.reply(agent.progress(rid, chat))
            if self.path == "/task-reply":
                turn = self.server.background.get(chat, rid)
                if not turn or not turn.reply(body):
                    return self.error("question_expired", 409)
                return self.reply({"ok": True})
            if self.path == "/task-resume":
                turn = self.server.background.get(chat, rid)
                if not turn:
                    return self.error("task_unavailable", 410)
                return self.follow(turn, None, body.get("folder_id", ""))
            if self.path == "/task-events":
                after = body.get("after", 0)
                limit = body.get("limit", 128)
                try:
                    return self.reply({
                        "chat": chat,
                        "request_id": rid,
                        "events": self.server.background.events(chat, rid, after, limit),
                    })
                except ValueError:
                    return self.error("invalid_request")
                except (sqlite3.Error, OSError):
                    return self.error("storage_failed", 503)
            if self.path == "/cancel":
                if not agent.cancel_turn(rid, chat):
                    return self.error("not_active", 409)
                return self.reply({"ok": True})
            if api and body.get("model") != agent.model:
                return self.error("model_not_found", 404)
            working = not api and bool(chat) and body.get("coordination") is True and "roleplay" not in body and not body.get("cast_script")
            if api:
                body = completion_request(body, agent)
            else:
                checked_messages(body["messages"], agent.vision, working=working)
            if working:
                from modules import standalone_context
                if body["messages"][-1]["role"] != "user":
                    raise ValueError("history")
                if "memory" in body:
                    standalone_context.memory(body["memory"])
            if "permission" in body or "goal" in body:
                if not working or body.get("permission", "ask") not in ("read", "ask", "auto", "full"):
                    raise ValueError("permission")
                if "goal" in body:
                    from modules.standalone_goal import objective
                    objective(body["goal"])
                    if agent.remote and not agent.client.tools:
                        return self.error("goal_requires_tools")
                if "native_grant" in body and body.get("permission") == "read":
                    raise ValueError("permission")
            if not api:
                from modules.vlm_document_runtime import normalize_documents
                body["system_prompt"] = system_prompt(body, agent.instruction)
                from modules.strata_vectors import selection
                if "control_vector" in body:
                    try:
                        selection(body["control_vector"], agent.control_vector)
                    except ValueError as exc:
                        return self.error(str(exc))
                if not isinstance(body.get("thinking", False), bool):
                    raise ValueError()
                chat_effort(body, remote=agent.remote)
                body["language"] = self.server.lang
                private = chat.startswith(PRIVATE_PREFIX)
                if private != ("ticket" in body) or (private and "roleplay" not in body):
                    raise ValueError("story")
                if body.get("skill_draft") is True:
                    if (working or len(body["messages"]) != 1 or body["messages"][0]["role"] != "user"
                            or not isinstance(body["messages"][0]["content"], str)
                            or not 1 <= len(body["messages"][0]["content"].strip()) <= 12000
                            or any(k in body for k in ("roleplay", "cast_script", "sources", "documents", "local_file_workspace"))):
                        raise ValueError("skill_draft")
                if body.get("cast_script") is True:
                    message = body["messages"][-1]
                    if ("roleplay" in body or message["role"] != "user" or not isinstance(message["content"], str)
                            or not 1 <= len(message["content"].strip()) <= 16000 or body.get("documents")
                            or body.get("sources") or body.get("local_file_workspace")):
                        raise ValueError("script")
                if "roleplay" in body:
                    from modules.standalone_roleplay import snapshot
                    if (body.get("story_action", "") not in ("", "draft", "proxy", "outline", "polish", "player_draft")
                            or type(body.get("autoplay_turn", 0)) is not int
                            or not 0 <= body.get("autoplay_turn", 0) <= 100):
                        raise ValueError("story_action")
                    if (not chat or body.get("documents") or body.get("local_file_workspace")
                            or body["messages"][-1]["role"] != "user" or any(
                                row["role"] not in ("user", "assistant") or set(row) != {"role", "content"}
                                or not isinstance(row["content"], str) for row in body["messages"])):
                        raise ValueError("story")
                    if body.get("story_action") in ("polish", "player_draft"):
                        from modules import vlm_input_polish, vlm_player_draft
                        previous = body.get("previous_draft", "")
                        if (not 1 <= len(body["messages"][-1]["content"].strip()) <= vlm_input_polish.MAX_INPUT_CHARS
                                or len(body["messages"][-1]["content"]) > vlm_input_polish.MAX_INPUT_CHARS
                                or not isinstance(previous, str) or len(previous) > vlm_player_draft.MAX_DRAFT_CHARS
                                or body.get("sources") or body.get("image_history")):
                            raise ValueError("story_action")
                    body["roleplay"] = snapshot(body["roleplay"], chat)
                normalize_documents(body.get("documents"))
        except CompletionParameterError as exc:
            return self.reply({"error": {"type": "invalid_request_error", "code": "invalid_request",
                                         "param": exc.param, "message": f"{exc.param}: {exc}"}}, 400)
        except HarnessStopped as exc:
            return self.error(exc.code)
        except (ValueError, TypeError, OSError, KeyError, RecursionError, OverflowError):
            return self.error("invalid_request")
        if not api:
            if working and body.get("background") is True:
                try:
                    turn = self.server.background.start(body, getattr(self.server, "jobs", None))
                except ProjectError as exc:
                    return self.error(str(exc), 409)
                except RevisionConflict:
                    return self.error("chat_changed", 409)
                except (sqlite3.Error, OSError):
                    return self.error("storage_failed", 503)
                if not turn:
                    return self.error("busy", 409)
                return self.follow(turn, 0, body.get("folder_id", ""))
            task = agent.begin_chat(rid, chat)
            if task is None:
                return self.error("busy", 409)
            try:
                if private:
                    def check_access():
                        try:
                            self.server.stories.action({"action": "check", "ticket": body["ticket"]})
                        except ConnectionError:
                            task.cancel.set()
                            raise HarnessStopped("identity_context_changed") from None
                    task.check_access = check_access
                    try:
                        check_access()
                    except HarnessStopped:
                        return self.error("identity_context_changed", 409)
                return self.infer(agent, body, api, task)
            finally:
                agent.end_chat(task)
        admission = agent.wait_turn(None)
        if admission != "acquired":
            return self.error(admission, 409)
        from modules.gpu_task_lock import GpuTaskCancelled
        try:
            with agent.gpu_task(), agent.monitor.track("api", agent.cancel) as meter:
                meter.admitted()
                return self.infer(agent, body, api, meter=meter)
        except GpuTaskCancelled:
            agent.update("idle")
            return self.error("cancelled", 409)
        except (RuntimeError, OSError, EOFError):
            agent.update("offline")
            return self.error("host_unavailable", 503)
        finally:
            agent.release()

    def follow(self, turn, cursor, folder):
        # Only this subscription ends on socket close; cancellation is an explicit action.
        with turn.condition:
            turn.subscribers += 1
        try:
            self.headers_for(200, "application/x-ndjson")
            while True:
                cursor, frames, done = turn.read(cursor, folder)
                for frame in frames or [{"heartbeat": True}]:
                    self.wfile.write(json.dumps(frame, ensure_ascii=False).encode() + b"\n")
                if done:
                    return
        except OSError:
            pass
        finally:
            with turn.condition:
                turn.subscribers -= 1
                turn.discard_transient()

    def infer(self, agent, body, api, task=None, meter=None):
        streaming = False
        started = time.monotonic()
        cancelled = task.cancel if task else agent.cancel
        try:
            if api and not agent.remote:
                agent.update("loading")
                agent.client.load()
            if cancelled.is_set():
                return self.error("cancelled", 409)
            if api:
                agent.update("generating")
                meter.generating(not agent.remote)
                if agent.control_vector:
                    body["experimental_speed_projection"] = False
            if api and not body.get("stream"):
                result = agent.client.chat(**body)
                meter.observe(result)
                meter.finish()
                return self.reply(result)
            self.headers_for(200, "text/event-stream" if api else "application/x-ndjson")
            streaming = True
            def emit(event):
                try:
                    self.wfile.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
                except OSError:
                    from modules.vlm_harness import HarnessStopped
                    raise HarnessStopped("browser_disconnected") from None
            events = agent.client.chat(**body) if api else agent.turn(
                body, jobs=getattr(self.server, "jobs", None), emit=emit, task=task)
            try:
                checked_at = time.monotonic()
                for event in events:
                    if task and task.check_access and (event.get("done") or time.monotonic() - checked_at >= 5):
                        task.check_access()
                        checked_at = time.monotonic()
                    if api:
                        meter.observe(event)
                        self.wfile.write(b"data: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n")
                    else:
                        emit(event)
                if api:
                    self.wfile.write(b"data: [DONE]\n\n")
                    meter.finish()
            finally:
                events.close()
        except Exception as exc:
            if task:
                diagnostic = task.trace.failure(task, exc)
                task.trace.record(diagnostic)
                if diagnostic["code"] == "browser_disconnected":
                    cancelled.set()
                    return
                with suppress(OSError):
                    self.wfile.write(json.dumps({"error": diagnostic["code"], "diagnostic": diagnostic}).encode() + b"\n")
                return
            if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
                cancelled.set()
                return
            code = "cancelled" if cancelled.is_set() else getattr(exc, "code", None) or "inference_failed"
            if code != "cancelled":
                notify(error=code, kind=type(exc).__name__)
            if not streaming:
                self.error(code, 503)
            else:
                data = json.dumps({"error": {"message": code, "code": code}}).encode()
                self.wfile.write(b"data: " + data + b"\n\n")
            if api and not cancelled.is_set() and code == "inference_failed":
                agent.client.close()
        else:
            if task:
                task.trace.record()
        finally:
            if api:
                agent.report_idle(started)


def monitor_resources(agent, stopped, cpu):
    """Sample the whole device off the inference path, only while its state changes or it is busy."""
    from modules.standalone_budget import available
    previous, next_sample = None, 0
    while not stopped.is_set():
        state = agent.state
        active = state in ("loading", "generating", "waiting")
        if state != previous or (active and time.monotonic() >= next_sample):
            previous = state
            resources = available(cpu=cpu)
            if not stopped.is_set() and resources:
                notify(resources=resources)
            next_sample = time.monotonic()+3
        stopped.wait(.5)


class ChatServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets two live processes take the same listener.
    allow_reuse_address = sys.platform != "win32"
    allow_reuse_port = False
    # A browser can leave timed-out requests in CLOSE_WAIT while a speech
    # catalog or download is being retried. Keep those handler threads from
    # blocking shutdown or exhausting the small Windows listen backlog.
    daemon_threads = True
    request_queue_size = 64


class ArchiveStartupError(Exception):
    """A local archive failed to open, independently of the inference engine."""


@contextmanager
def opening_archive():
    try:
        yield
    except sqlite3.Error as exc:
        # Extended result codes keep the primary SQLite error in the low byte.
        code = getattr(exc, "sqlite_errorcode", 0) & 0xff
        reason = {
            sqlite3.SQLITE_CANTOPEN: "open",
            sqlite3.SQLITE_PERM: "access",
            sqlite3.SQLITE_READONLY: "access",
            sqlite3.SQLITE_LOCKED: "busy",
            sqlite3.SQLITE_BUSY: "busy",
            sqlite3.SQLITE_FULL: "full",
            sqlite3.SQLITE_CORRUPT: "invalid",
            sqlite3.SQLITE_NOTADB: "invalid",
        }.get(code, "io")
        raise ArchiveStartupError(reason) from exc
    except OSError as exc:
        reason = "access" if isinstance(exc, PermissionError) else "full" if exc.errno == errno.ENOSPC else "open"
        raise ArchiveStartupError(reason) from exc


def chat_server(port, archive=None):
    # Some Windows hosts allocate low ephemeral ports (e.g. 4045, 6668)
    # on which the browser refuses to open an otherwise healthy chat.
    if port:
        return ChatServer(("127.0.0.1", port), Handler)
    # IndexedDB (including authorized directory handles) belongs to one browser
    # origin. A temporary conflict must not replace the normal port on disk.
    preferred = archive.browser_port if archive else None
    if type(preferred) is int and 49152 <= preferred <= 65535:
        try:
            return ChatServer(("127.0.0.1", preferred), Handler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
                raise
    for attempt in range(12):
        try:
            server = ChatServer(("127.0.0.1", 49152 + secrets.randbelow(16384)), Handler)
        except OSError as exc:
            if attempt == 11 or exc.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
                raise
            continue
        if archive and not preferred:
            try:
                with opening_archive():
                    archive.remember_browser_port(server.server_port)
            except Exception:
                server.server_close()
                raise
        return server


def serve(options):
    from modules import strata_shared
    from modules.standalone_agent import load_agent
    from modules.standalone_inference import model_key
    from modules.standalone_conversations import Conversations
    from modules.standalone_tasks import Background
    from modules.standalone_jobs import Jobs
    from modules.standalone_stories import StudioStories
    from modules.standalone_missions import MissionStore
    shared = options.get("source") != "api" and options.get("scheduling") != "independent"
    strata_shared.configure(options.pop("channel", "") if shared else "")
    agent = load_agent(options, notify)
    agent.monitor.capture_tasks = True
    stopped = threading.Event()
    directory = strata_shared.agent_home() / "data"
    agent.diagnostic_dir = directory.parent / "logs"
    with opening_archive():
        archive = Conversations(directory)
    with chat_server(int(options.get("port", 0)), archive) as server:
        server.agent = agent
        server.conversations = archive
        server.lang = "en" if options.get("language") == "en" else "cn"
        server.background = Background(agent, server.conversations, server.lang)
        with opening_archive():
            server.missions = MissionStore(directory)
            server.jobs = Jobs(agent, options, server.lang, directory)
            server.stories = StudioStories(server.jobs, directory, server.lang)
            server.comfy = Jobs(agent, options, server.lang, directory, backend="comfy")
            server.cloud = Jobs(agent, options, server.lang, directory, backend="cloud")
        server.jobs.peer, server.comfy.peer = server.comfy, server.jobs
        for jobs in (server.jobs, server.comfy, server.cloud):
            jobs.missions = server.missions
        server.jobs.cloud = server.cloud
        backends = (server.jobs, server.comfy, server.cloud)
        for jobs in backends:
            jobs.media_peers = tuple(other for other in backends if other is not jobs)
            threading.Thread(target=jobs.run, name="agent-" + jobs.backend, daemon=True).start()
        server.ui_key, server.api_key = options["ui_key"], "" if agent.remote else options.get("api_key")
        server.address = f"127.0.0.1:{server.server_port}"
        def serve_http():
            # Keep the loopback listener alive if a transient server-side
            # exception or an accidental shutdown returns from serve_forever.
            # The launcher can still stop it through the normal stopped event.
            while not stopped.is_set():
                server._BaseServer__shutdown_request = False
                try:
                    server.serve_forever(poll_interval=0.25)
                except Exception as exc:
                    notify(error="agent_http_failed", kind=type(exc).__name__)
                if not stopped.is_set():
                    time.sleep(0.25)

        threading.Thread(target=serve_http, name="agent-http", daemon=True).start()
        notify(ready=True, port=server.server_port, model=agent.model, vision=agent.vision, shared=strata_shared.enabled(),
               independent=agent.independent, engine=agent.engine, context=agent.ctx, memory_controls=True,
               model_key="" if agent.remote else model_key(options))
        if strata_shared.enabled():
            threading.Thread(target=agent.watch_shared_state, args=(stopped,), daemon=True).start()
        if not agent.remote and options.get("monitor_resources") is True:
            cpu = options.get("tuning", {}).get("gpu_layers") == 0
            threading.Thread(target=monitor_resources, args=(agent, stopped, cpu), daemon=True).start()

        def control(command, *, preload=False):
            if stopped.is_set():
                return
            try:
                if not agent.control(command) and not preload:
                    notify(error="busy")
            except Exception:
                if not stopped.is_set():
                    notify(error="model_load_failed" if preload else
                           "memory_failed" if command in ("sleep", "wake") else "control_failed")

        preloader = None
        try:
            if not agent.remote:
                preloader = threading.Thread(target=control, args=("load",), kwargs={"preload": True},
                                             name="agent-preload", daemon=True)
                preloader.start()
            for line in sys.stdin:
                command = line.strip()
                if command == "stop":
                    break
                if command.startswith("{"):
                    endpoints = json.loads(command)
                    if "cancel_task" in endpoints:
                        target = endpoints["cancel_task"]
                        if isinstance(target, dict):
                            chat, rid = target.get("chat"), target.get("request")
                            if isinstance(chat, str) and isinstance(rid, str):
                                turn = server.background.get(chat, rid)
                                if turn and not turn.ended:
                                    agent.cancel_turn(rid, chat)
                        continue
                    for jobs in (server.jobs, server.comfy):
                        if jobs.backend in endpoints:
                            jobs.set_studio(endpoints[jobs.backend])
                    continue
                # Keep stop responsive even while a manual load is queued behind Studio.
                threading.Thread(target=control, args=(command,), daemon=True).start()
        finally:
            stopped.set()
            server.jobs.stopped.set()
            server.comfy.stopped.set()
            server.cloud.stopped.set()
            agent.stop_tasks()
            server.shutdown()
            if preloader is not None:
                preloader.join()
            agent.client.close()


def probe_api(options):
    """Exercise the same streaming path as chat; only a status goes back to Qt."""
    from modules.standalone_remote import Remote
    from modules.custom_llm_api import extract_stream_text_delta
    try:
        client = Remote(options)
    except (KeyError, ValueError, TypeError):
        return "invalid"
    client.cancel_check = lambda: False
    try:
        events = client.chat([{"role": "user", "content": "Reply with OK."}], stream=True, max_tokens=128)
        try:
            for event in events:
                if (extract_stream_text_delta(event) or "").strip():
                    return "ok"
        finally:
            events.close()
    except Exception as exc:
        return "provider_auth" if str(exc) == "provider_auth" else "failed"
    return "failed"


if __name__ == "__main__":
    installing = len(sys.argv) == 3 and sys.argv[1] in ("--install", "--install-online")
    try:
        if installing:
            sys.exit(install_component(*sys.argv[1:]))
        elif sys.argv[1:] == ["--list-models"]:
            from modules import qwen4_unbound
            from modules.standalone_inference import models
            notify(models=models(json.loads(sys.stdin.readline())["roots"]), qwen4_package=qwen4_unbound.PACKAGE_ID)
        elif sys.argv[1:] == ["--estimate"]:
            from modules.standalone_budget import estimate
            from modules.standalone_inference import model_key
            options = json.loads(sys.stdin.readline())
            key = model_key(options)
            try:
                budget = estimate(options, benchmark=True)
            except ValueError as exc:
                from modules.strata_components import COMPONENT_ERRORS
                if str(exc) not in COMPONENT_ERRORS | {"model_context", "kv_flash", "kv_resident", "invalid_tuning"}:
                    raise
                notify(model_key=key, error=str(exc))
            else:
                notify(model_key=key, budget=budget)
        elif sys.argv[1:] == ["--test-api"]:
            notify(probe=probe_api(json.loads(sys.stdin.readline())))
        else:
            options = json.loads(sys.stdin.readline())
            guard = nullcontext()
            if options.get("source") != "api" and options.get("engine", "strata") == "strata":
                from tools.strata_install import runtime_access
                guard = runtime_access()
            with guard:
                serve(options)
    except ArchiveStartupError as exc:
        # Existing launchers know storage_failed; newer ones can offer a specific remedy.
        notify(error="storage_failed", reason=str(exc), kind=type(exc.__cause__).__name__)
        sys.exit(1)
    except Exception as exc:
        from modules.strata_components import COMPONENT_ERRORS
        known = {"model_component", "missing_shard", "missing_projector", "model_context",
                 "invalid_tuning", "unsupported_tuning", "kv_flash", "kv_resident", "missing_mtp", "context"} | COMPONENT_ERRORS
        notify(error=str(exc) if isinstance(exc, ValueError) and str(exc) in known else
               "missing_runtime" if isinstance(exc, ImportError) else
               "port_busy" if getattr(exc, "errno", None) in (98, 10048) else
               "install_failed" if installing else "startup_failed", kind=type(exc).__name__)
        sys.exit(1)
