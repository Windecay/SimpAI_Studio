"""Direct image generation for local Agent chats. Studio credentials never enter this process."""
import base64
from contextlib import closing
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageOps

from modules import cloud_image_transport as transport
from modules.agent_mcp_client import ConnectionError, CredentialStore, _protect
from modules.standalone_stories import PRIVATE_PREFIX
from modules.standalone_studio import fingerprint


SIZES = ("1024x1024", "1024x1536", "1536x1024", "2048x1024", "1024x2048", "2048x2048")
MAX_BYTES = 32 * 1024 * 1024


def register_draft(jobs, registry, body, *, studio_connected, mixed=False):
    """Only an explicit direct-image request can select a local key from conversation."""
    from modules import standalone_media as media, standalone_work_media as work_media
    from modules.standalone_conversations import result_options, system_prompt
    history = body["messages"]
    instruction = history[-1]["content"]
    if isinstance(instruction, list):
        instruction = "\n".join(p["text"] for p in instruction if p["type"] == "text")
    direct = re.search(r"本机直连|直连生图|direct image api", instruction, re.I)
    if not direct and (studio_connected or re.search(r"Studio|Gradio", instruction, re.I)
                       or not re.search(r"API\s*(?:生图|画图|改图|绘图)", instruction, re.I)):
        return False
    chat = body["chat"]
    try:
        profile = jobs.studio.settings(dict(action="status", chat=chat))
    except (ConnectionError, OSError):
        return True
    if not profile:
        return True

    def propose(args, context):
        if context.get("cancel_check", lambda: False)():
            return {"ok": False, "code": "interrupted"}
        try:
            brief, sources = work_media.media_step(jobs, body, instruction, args)
            task = "text_to_image" if not sources else "image_edit" if len(sources) == 1 else "multi_image_edit"
            previous = [dict(role=m["role"], content=m["content"]) for m in history[:-1]
                        if m["role"] in ("user", "assistant") and isinstance(m.get("content"), str)]
            return jobs.action(dict(action="plan", chat=chat, source_turn=body["request_id"],
                                    control_vector=body.get("control_vector", ""),
                                    system_prompt=system_prompt(body, jobs.agent.instruction),
                                    instruction=brief, history=previous[-24:], preset="", **result_options(body),
                                    task=task, sources=sources, size=args.get("size", SIZES[0]),
                                    profile_revision=profile["revision"], continue_work=mixed),
                               expected_studio=jobs.studio, expected_binding=jobs.binding)
        except ConnectionError as exc:
            return {"ok": False, "code": exc.code}

    registry.register("image_api_plan", "Draft an image generation or edit for the direct image API. "
                      "Only on explicit request. The user must confirm before any image request.",
                      {"type": "object", "properties": {
                          **({"brief": work_media.BRIEF, "media_refs": {"type": "array", "maxItems": 4,
                              "items": {"type": "string"}}} if mixed else {}),
                          "size": {"type": "string", "enum": list(SIZES)}},
                       "additionalProperties": False}, propose, timeout_ms=30000, side_effect="draft")
    return True


def _address(value):
    try:
        parsed = urlsplit(value)
        if (parsed.hostname and parsed.username is None and parsed.port != 0 and not parsed.netloc.endswith(":")
                and not parsed.fragment and not parsed.query and "\\" not in value
                and not any(c.isspace() or ord(c) < 32 for c in value)
                and (parsed.scheme == "https" or (parsed.scheme == "http" and
                     parsed.hostname in ("127.0.0.1", "::1", "localhost")))):
            return parsed
    except ValueError:
        pass
    raise ConnectionError("image_api_address")


def _download(url, base):
    """Fetch signed image URLs without the provider's keys, cookies or redirects."""
    target = urlsplit(url)
    if not target.hostname or target.username is not None or "\\" in url:
        raise ConnectionError("image_api_output")
    if (target.scheme, target.netloc) != (base.scheme, base.netloc):
        if target.scheme != "https" or not all(
                ipaddress.ip_address(row[4][0]).is_global
                for row in socket.getaddrinfo(target.hostname, target.port or 443, type=socket.SOCK_STREAM)):
            raise ConnectionError("image_api_output")
    with requests.Session() as session:
        session.trust_env = False
        with session.get(url, stream=True, allow_redirects=False, timeout=(10, 60)) as response:
            if response.status_code != 200:
                raise ConnectionError("image_api_output")
            data = bytearray()
            for block in response.iter_content(65536):
                data.extend(block)
                if len(data) > MAX_BYTES:
                    raise ConnectionError("image_api_output")
            return bytes(data)


class _ProviderSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False

    def request(self, method, url, **kwargs):
        kwargs.update(allow_redirects=False, stream=True)
        with super().request(method, url, **kwargs) as response:
            if not 200 <= response.status_code < 300:
                code = "image_api_auth" if response.status_code in (401, 403) else "image_api_rejected"
                raise ConnectionError(code)
            data = bytearray()
            for block in response.iter_content(65536):
                data.extend(block)
                if len(data) > MAX_BYTES:
                    raise ConnectionError("image_api_output")
            return SimpleNamespace(ok=True, json=lambda: json.loads(data))


class CloudImages:
    """An explicit local route, separate from the Studio pairing and the chat provider."""
    scopes = None

    def __init__(self, database):
        self.database = database
        self.private = (Path(os.environ.get("LOCALAPPDATA", Path.home())) if os.name == "nt" else Path.home() / ".config")
        self.private = self.private / "SimpAI" / "Agent" / "image-api"
        self.binding = fingerprint(["local-image-api", str(database.resolve()), str(self.private.resolve())])
        self.lock = threading.RLock()
        self.temporary = {}

    def connect(self):
        return self.binding

    @staticmethod
    def local(chat):
        if not isinstance(chat, str) or not chat.strip() or len(chat) > 80 or chat.startswith(PRIVATE_PREFIX):
            raise ConnectionError("identity_context_changed")
        return chat

    def _store(self, chat):
        return CredentialStore(fingerprint([self.binding, self.local(chat)]), self.private)

    def _read(self, chat, store):
        return self.temporary.get(chat) or store.load() or {}

    def delete_chat(self, chat):
        store = self._store(chat)
        with self.lock, store.locked():
            store.path.unlink(missing_ok=True)
            self.temporary.pop(chat, None)

    @staticmethod
    def _public(profile):
        return {k: profile[k] for k in ("base_url", "protocol", "model", "revision", "remember") if k in profile}

    def settings(self, body):
        if set(body) - {"action", "chat", "revision", "base_url", "protocol", "model", "key", "remember"}:
            raise ValueError("settings")
        chat, action = self.local(body["chat"]), body["action"]
        store = self._store(chat)
        with self.lock, store.locked():
            old = self._read(chat, store)
            if action == "status":
                return self._public(old)
            if body.get("revision", "") != old.get("revision", ""):
                raise ConnectionError("image_api_changed")
            if action == "forget":
                store.path.unlink(missing_ok=True)
                self.temporary.pop(chat, None)
                return {}
            if action != "save":
                raise ValueError("action")
            base, protocol, model, key = (body.get(k, "") for k in ("base_url", "protocol", "model", "key"))
            if not all(isinstance(v, str) for v in (base, protocol, model, key)):
                raise ValueError("settings")
            base, model, key = base.strip().rstrip("/"), model.strip(), key.strip()
            _address(base)
            if (not 1 <= len(base) <= 1024 or protocol not in transport.PROTOCOLS or not 1 <= len(model) <= 120
                    or not model.isprintable()):
                raise ConnectionError("image_api_invalid")
            if not key and base == old.get("base_url"):
                key = old["key"]
            if not re.fullmatch(r"[!-~]{1,4096}", key):
                raise ConnectionError("image_api_key")
            profile = dict(base_url=base, protocol=protocol, model=model, key=key,
                           revision=secrets.token_hex(16), remember=body.get("remember") is True)
            if profile["remember"]:
                store.save(profile)
                self.temporary.pop(chat, None)
            else:
                store.path.unlink(missing_ok=True)
                self.temporary[chat] = profile
            return self._public(profile)

    def profile(self, chat, revision):
        store = self._store(chat)
        with self.lock, store.locked():
            profile = self._read(chat, store)
            if not profile or profile["revision"] != revision:
                raise ConnectionError("image_api_changed")
            return profile

    def route(self, chat, revision, size, count):
        profile = self.profile(chat, revision)
        if size not in SIZES:
            raise ValueError("size")
        protocol = transport._protocol(profile["protocol"], profile["base_url"], profile["model"])
        if count > 1 and protocol == "siliconflow":
            raise ConnectionError("image_api_single")
        return dict(revision=revision, protocol=protocol, host=_address(profile["base_url"]).netloc,
                    model=profile["model"], size=size)

    def resolve_plan(self, job):
        route = job["cloud"]
        width, height = map(int, route["size"].split("x"))
        return dict(preset_id=route["model"], task=job["task"], chat=job["chat"], cloud=route, lang=job.get("lang", "en"),
                    inputs=job.get("inputs", []), output=dict(width=width, height=height, count=1)), None

    @staticmethod
    def guidance(plan, budget, controls=None):
        from modules.standalone_skills import model_guidance
        guide = model_guidance([plan["preset_id"]], plan.get("lang"), budget, editing=bool(plan.get("inputs")))
        return dict(prompt_language="Follow the model guide when supplied, otherwise match the user's language.",
                    format="Prompt only, no API parameters.", **guide)

    def preview(self, plan):
        route = plan["cloud"]
        if self.route(plan["chat"], route["revision"], route["size"], len(plan["inputs"])) != route:
            raise ConnectionError("image_api_changed")
        if not 1 <= len(plan["prompt"].strip()) <= 16000:
            raise ConnectionError("needs_prompt")
        return {"prompt": plan["prompt"], "fingerprint": fingerprint(plan)}

    @staticmethod
    def persist(db, job):
        # The job, its images and any new revision's references commit together.
        # Never load full gallery pixels when restoring the task list.
        for row in (*job.get("inputs", ()), *job.get("assets", ())):
            value = row["asset_id"]
            if isinstance(value, bytes):
                db.execute("CREATE TABLE IF NOT EXISTS image_blobs (id TEXT PRIMARY KEY, data BLOB NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS image_refs (job TEXT, image TEXT, PRIMARY KEY(job,image))")
                ident = secrets.token_hex(24)
                db.execute("INSERT INTO image_blobs VALUES (?,?)", (ident, _protect(value)))
                row["asset_id"] = ident
            db.execute("INSERT OR IGNORE INTO image_refs VALUES (?,?)", (job["id"], row["asset_id"]))

    @staticmethod
    def release(db, job_id):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_refs'").fetchone():
            return
        ids = db.execute("SELECT image FROM image_refs WHERE job=?", (job_id,)).fetchall()
        db.execute("DELETE FROM image_refs WHERE job=?", (job_id,))
        db.executemany("DELETE FROM image_blobs WHERE id=? AND NOT EXISTS "
                       "(SELECT 1 FROM image_refs WHERE image=image_blobs.id)", ids)

    def asset(self, descriptor):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute("SELECT data FROM image_blobs WHERE id=?", (descriptor,)).fetchone()
        if not row:
            raise ConnectionError("asset_unavailable")
        data = _protect(row[0], decrypt=True)
        # Existing journals contain normalized WebP. New provider outputs keep
        # their original encoding so saving to the project is lossless.
        mime = ("image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else
                "image/jpeg" if data.startswith(b"\xff\xd8\xff") else "image/webp")
        return data, mime

    @staticmethod
    def upload(url):
        # Reference bytes remain in the private job journal until explicit confirmation.
        return base64.b64decode(url.split(",", 1)[1], validate=True)

    def generate(self, plan, stopped):
        route = plan["cloud"]
        protocol, model, size = route["protocol"], route["model"], route["size"]
        with tempfile.TemporaryDirectory(prefix="agent-image-") as tmp, _ProviderSession() as session:
            paths = []
            for i, ref in enumerate(plan["inputs"]):
                path = Path(tmp) / f"input-{i}.webp"
                raw, mime = self.asset(ref["asset_id"])
                if mime == "image/webp":
                    path.write_bytes(raw)
                else:
                    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG"]) as image:
                        ImageOps.exif_transpose(image).save(path, "WEBP", quality=94)
                paths.append(str(path))
            profile = self.profile(plan["chat"], route["revision"])
            key = profile["key"]
            headers = {"x-goog-api-key": key} if protocol == "gemini_native" else {"Authorization": f"Bearer {key}"}
            endpoint = transport._endpoint(profile["base_url"], protocol, bool(paths), model)
            task = SimpleNamespace(params_backend={}, aspect_ratios_selection=size.replace("x", "*"), user_cancel_action="")
            if stopped():
                raise ConnectionError("interrupted")
            response = transport.post_image(session, endpoint, headers, protocol, task, plan["prompt"], model,
                                            size, paths, False, transport._request_timeout(protocol, paths))
            payload = response.json()
            if protocol == "onethingai_v2":
                def progress(*_):
                    if stopped():
                        raise ConnectionError("interrupted")
                payload = transport.poll_onethingai(payload, endpoint, session, headers, task, progress)
            extract = {"openai_chat": transport._extract_chat_images, "gemini_native": transport._extract_gemini_images}
            results = extract.get(protocol, transport._extract_images)(payload)
        if len(results) != 1 or stopped():
            raise ConnectionError("image_api_output")
        kind, value = results[0]
        raw = value if kind == "bytes" else _download(value, _address(profile["base_url"]))
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 32_000_000 or getattr(image, "is_animated", False):
                raise ConnectionError("image_api_output")
            image.load()
            mime = Image.MIME[image.format]
        return [dict(asset_id=raw, mime=mime)]
