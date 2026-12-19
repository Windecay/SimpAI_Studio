"""Direct image generation for local Agent chats. Studio credentials never enter this process."""
import base64
from contextlib import closing
import io
import ipaddress
import json
import math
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


RATIOS = ("2:1", "16:9", "3:2", "1:1", "2:3", "9:16", "1:2")
MP = (1, 1.5, 2, 3, 4, 6, 8)
TIERS = ("1K", "2K", "4K")
LEGACY_SIZES = {
    "1024x1024": ("1:1", "1 MP"), "1024x1536": ("2:3", "1.5 MP"),
    "1536x1024": ("3:2", "1.5 MP"), "2048x1024": ("2:1", "2 MP"),
    "1024x2048": ("1:2", "2 MP"), "2048x2048": ("1:1", "4 MP"),
}
MAX_BYTES = 32 * 1024 * 1024
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def valid_size(value):
    if isinstance(value, str):
        return value == "auto" or value in LEGACY_SIZES
    return (isinstance(value, dict) and set(value) == {"ratio", "resolution"}
            and value["ratio"] in ("auto", *RATIOS, "7:4", "4:7")
            and value["resolution"] in ("auto", "default", *TIERS, "0.07 MP", "0.26 MP", *(f"{n} MP" for n in MP)))


def _canvas_options(protocol, model):
    choices = {ratio:{} for ratio in RATIOS}
    name = model.lower().rsplit("/", 1)[-1]
    mode = "pixels"
    if protocol in ("gemini_native", "nano_banana"):
        mode = "tier"
        tiers = (("default",) if name.startswith("gemini-2.5-flash-image") or "lite" in name
                 or name in ("nano-banana", "nano_banana") else TIERS)
        for ratio in choices:
            if ratio not in ("2:1", "1:2"):
                choices[ratio] = dict.fromkeys(tiers)
    elif protocol in ("openai_images", "openrouter_images") and name.startswith("dall-e-2"):
        choices["1:1"] = {"0.07 MP":"256x256", "0.26 MP":"512x512", "1 MP":"1024x1024"}
    elif protocol in ("openai_images", "openrouter_images") and name.startswith("dall-e-3"):
        choices["1:1"] = {"1 MP":"1024x1024"}
        choices["7:4"] = {"2 MP":"1792x1024"}
        choices["4:7"] = {"2 MP":"1024x1792"}
    elif protocol in ("openai_images", "openrouter_images") and re.match(r"^gpt-image-1(?:[.-]|$)", name):
        for size, (ratio, resolution) in LEGACY_SIZES.items():
            if size in ("1024x1024", "1024x1536", "1536x1024"):
                choices[ratio][resolution] = size
    else:
        modern = protocol in ("openai_images", "openrouter_images") and re.match(r"^gpt-image-2(?:[.-]|$)", name)
        if not modern:
            mode = "compatible"
        limited = modern and name.startswith("gpt-image-2.5")
        budgets = MP[:4] if limited else MP if modern else MP[:5]
        edge, area = (2560, 2560 * 1440) if limited else (3840, 8_294_400)
        preferred = {choice:size for size, choice in LEGACY_SIZES.items()}
        # 两边同步缩放，既满足 16 像素对齐，也保持精确比例。
        for ratio, options in choices.items():
            w, h = map(int, ratio.split(":"))
            cap = min(edge // (16 * max(w, h)), math.isqrt(area // (256 * w * h)))
            for mp in budgets:
                resolution = f"{mp} MP"
                step = min(cap, round(math.sqrt(mp * 1_000_000 / (256 * w * h)))) * 16
                options[resolution] = preferred.get((ratio, resolution), f"{w * step}x{h * step}")
    legacy = {}
    for size, (ratio, resolution) in LEGACY_SIZES.items():
        if mode == "tier":
            resolution = ("default" if "default" in tiers else "2K"
                          if max(map(int, size.split("x"))) >= 1536 else "1K")
        legacy[size] = dict(ratio=ratio, resolution=resolution)
    return dict(mode=mode, choices=choices, legacy=legacy)


def register_draft(jobs, registry, body, *, studio_connected, mixed=False, comfy_connected=False, mission_owner=None):
    """只给请求生成图片的当前会话提供草稿工具，不把本机配置交给模型。"""
    from modules import standalone_creation as creation, standalone_work_media as work_media
    from modules.standalone_conversations import result_options, system_prompt
    history = body["messages"]
    instruction = history[-1]["content"]
    if isinstance(instruction, list):
        instruction = "\n".join(p["text"] for p in instruction if p["type"] == "text")
    chat = body["chat"]
    if "_workspace_refs" in body and creation._VIDEO.search(instruction):
        return False
    connected = studio_connected or comfy_connected
    direct = bool(re.search(r"本机直连|直连生图|direct image api", instruction, re.I))
    api = bool(not connected and body.get("direct_image") is not False
               and re.search(r"API\s*(?:生图|画图|改图|绘图)", instruction, re.I))
    if (not creation.saved_image_route(body, instruction, other_connected=connected, explicit=direct)
            or not creation.image_tool_request(instruction, mixed=mixed or direct or api)):
        return False
    try:
        profile = jobs.studio.settings(dict(action="status", chat=chat))
    except (ConnectionError, OSError):
        profile = None
    if not profile:
        return direct or api or body.get("direct_image") is True
    studio, binding = jobs.studio, jobs.binding
    policy = studio.canvas_options(profile)

    def propose(args, context):
        if context.get("cancel_check", lambda: False)():
            return {"ok": False, "code": "interrupted"}
        try:
            if mixed and not args.get("brief"):
                raise ConnectionError("creation_brief_required")
            brief, sources = work_media.media_step(jobs, body, instruction, args)
            if (creation.image_count(brief) or 1) > 1:
                raise ConnectionError("image_api_one_output")
            task = "text_to_image" if not sources else "image_edit" if len(sources) == 1 else "multi_image_edit"
            # 长期任务卡仍由会话主路由管理，直连配置只授权这一步生图。
            ledger = mission_owner or jobs
            mission_binding = ledger.binding or binding
            mission = ledger.mission_assignment(chat, binding=mission_binding)
            previous = [dict(role=m["role"], content=m["content"]) for m in history[:-1]
                        if m["role"] in ("user", "assistant") and isinstance(m.get("content"), str)]
            return jobs.action(dict(action="plan", chat=chat, source_turn=body["request_id"],
                                    control_vector=body.get("control_vector", ""),
                                    system_prompt=system_prompt(body, jobs.agent.instruction),
                                    instruction=brief, history=previous[-24:], preset="", **result_options(body),
                                    task=task, sources=sources, size=body.get("image_size", args.get("size", "auto")),
                                    profile_revision=profile["revision"],
                                    **({"mission_id":mission["id"], "mission_step_id":mission["step_id"]} if mission else {})),
                               expected_studio=studio, expected_binding=binding, continue_work=mixed,
                               mission_binding=mission_binding)
        except ConnectionError as exc:
            return {"ok": False, "code": exc.code}

    properties = work_media.plan_fields(mixed, body)
    if "image_size" not in body:
        choices = policy["choices"]
        properties["size"] = {"type": "object", "description": "Omit to plan the canvas with the prompt.",
                              "properties": {
                                  "ratio": {"type": "string", "enum": ["auto", *(r for r in choices if choices[r])]},
                                  "resolution": {"type": "string", "enum": ["auto", *dict.fromkeys(
                                      entry for sizes in choices.values() for entry in sizes)]}},
                              "required": ["ratio", "resolution"], "additionalProperties": False}
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if mixed:
        schema["required"] = ["brief"]
    registry.register("image_api_plan", "Draft one requested image or edit with this chat's configured image API. "
                      "For illustrations in a multi-step task, give one subject per brief. "
                      "Drafting does not submit; confirmation or existing scoped approval is handled by the task card.",
                      schema, propose, timeout_ms=30000, side_effect="draft")
    return True


def _address(value):
    try:
        parsed = urlsplit(value)
        if (parsed.hostname and parsed.username is None and parsed.port != 0 and not parsed.netloc.endswith(":")
                and not parsed.fragment and not parsed.query and "\\" not in value
                and not any(c.isspace() or ord(c) < 32 for c in value)
                and (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS))):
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
    def __init__(self, max_bytes=MAX_BYTES, *, use_proxy=False):
        super().__init__()
        self.trust_env = False
        self.max_bytes = max_bytes
        self.use_proxy = use_proxy

    def request(self, method, url, **kwargs):
        kwargs.update(allow_redirects=False, stream=True)
        if self.use_proxy:
            address = urlsplit(url)
            if address.scheme == "https" and address.hostname not in LOOPBACK_HOSTS:
                proxy = (requests.utils.select_proxy(url, requests.utils.get_environ_proxies(url))
                         or transport.windows_system_proxy(url))
                if proxy:
                    kwargs["proxies"] = {"https": proxy}
        with super().request(method, url, **kwargs) as response:
            if not 200 <= response.status_code < 300:
                code = "image_api_auth" if response.status_code in (401, 403) else "image_api_rejected"
                raise ConnectionError(code)
            data = bytearray()
            for block in response.iter_content(65536):
                data.extend(block)
                if len(data) > self.max_bytes:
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
        fields = ("base_url", "protocol", "model", "revision", "remember", "use_proxy")
        return {k: profile[k] for k in fields if k in profile}

    def settings(self, body):
        if set(body) - {"action", "chat", "revision", "base_url", "protocol", "model", "key", "remember", "use_proxy"}:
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
                           revision=secrets.token_hex(16), remember=body.get("remember") is True,
                           use_proxy=body.get("use_proxy") is True)
            if profile["remember"]:
                store.save(profile)
                self.temporary.pop(chat, None)
            else:
                store.path.unlink(missing_ok=True)
                self.temporary[chat] = profile
            return self._public(profile)

    def models(self, body):
        if set(body) - {"action", "chat", "revision", "base_url", "protocol", "model", "key", "use_proxy"}:
            raise ValueError("settings")
        base, protocol, model, key = (body.get(k, "") for k in ("base_url", "protocol", "model", "key"))
        if not all(isinstance(v, str) for v in (base, protocol, model, key)):
            raise ValueError("settings")
        base, model, key = base.strip().rstrip("/"), model.strip(), key.strip()
        if not 1 <= len(base) <= 1024 or protocol not in transport.PROTOCOLS or len(model) > 120:
            raise ConnectionError("image_api_invalid")
        _address(base)
        old = self.profile(body["chat"], body.get("revision", ""), allow_empty=True)
        if not key and base == old.get("base_url"):
            key = old["key"]
        if not re.fullmatch(r"[!-~]{1,4096}", key):
            raise ConnectionError("image_api_key")
        resolved = transport._protocol(protocol, base, model)
        endpoint = transport._models_endpoint(base, resolved)
        headers = {"Authorization": f"Bearer {key}"}
        try:
            with _ProviderSession(max_bytes=2 * 1024 * 1024, use_proxy=body.get("use_proxy") is True) as session:
                payload = session.get(endpoint, headers=headers, timeout=(5, 12)).json()
        except ConnectionError as exc:
            if exc.code == "image_api_auth":
                raise
            code = "image_api_models_rejected" if exc.code == "image_api_rejected" else "image_api_models_invalid"
            raise ConnectionError(code) from None
        except requests.exceptions.ProxyError:
            raise ConnectionError("image_api_models_proxy") from None
        except requests.exceptions.SSLError:
            raise ConnectionError("image_api_models_tls") from None
        except requests.Timeout:
            raise ConnectionError("image_api_models_timeout") from None
        except requests.RequestException:
            raise ConnectionError("image_api_models_network") from None
        except (ValueError, RecursionError):
            raise ConnectionError("image_api_models_invalid") from None
        rows = payload.get("data", payload.get("models")) if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ConnectionError("image_api_models_invalid")
        models = transport._extract_model_ids(rows)
        if resolved == "gemini_native":
            models = [model.removeprefix("models/") for model in models]
        models = [model for model in models if 1 <= len(model) <= 120 and model.isprintable() and model != key]
        self.profile(body["chat"], body.get("revision", ""), allow_empty=True)
        return {"models": transport._filter_image_models(models, resolved)[:200]}

    def profile(self, chat, revision, *, allow_empty=False):
        store = self._store(chat)
        with self.lock, store.locked():
            profile = self._read(chat, store)
            if (not profile and not allow_empty) or profile.get("revision", "") != revision:
                raise ConnectionError("image_api_changed")
            return profile

    @staticmethod
    def canvas_options(profile):
        protocol = transport._protocol(profile["protocol"], profile["base_url"], profile["model"])
        return _canvas_options(protocol, profile["model"])

    def route(self, chat, revision, size, count):
        profile = self.profile(chat, revision)
        if not valid_size(size):
            raise ConnectionError("invalid_resolution")
        protocol = transport._protocol(profile["protocol"], profile["base_url"], profile["model"])
        if count > 1 and protocol == "siliconflow":
            raise ConnectionError("image_api_single")
        route = dict(revision=revision, protocol=protocol, host=_address(profile["base_url"]).netloc,
                     model=profile["model"], size=size)
        self._candidates(route)
        return route

    @staticmethod
    def _candidates(route, instruction=""):
        policy = _canvas_options(route["protocol"], route["model"])
        size = route["size"]
        choice = (dict(ratio="auto", resolution="auto") if size == "auto"
                  else policy["legacy"][size] if isinstance(size, str) else size)
        requested = choice["ratio"]
        if requested == "auto":
            matches = set()
            for match in re.finditer(r"(?<![\d:：])(\d{1,2})\s*[:：比]\s*(\d{1,2})(?![\d:：])", instruction):
                ratio = ":".join(match.groups())
                before, after = instruction[max(0, match.start()-5):match.start()], instruction[match.end():]
                if (ratio in (*RATIOS, "7:4", "4:7") and not re.search(r"(?:时间|时|\bat)\s*$", before, re.I)
                        and not re.match(r"\s*(?:分|[ap]\.?m\.?\b)", after, re.I)):
                    matches.add(ratio)
            if len(matches) == 1:
                requested, = matches
        choices = {ratio:{label: canvas for label, canvas in options.items()
                          if choice["resolution"] in ("auto", label)}
                   for ratio, options in policy["choices"].items() if requested in ("auto", ratio)}
        choices = {ratio:options for ratio, options in choices.items() if options}
        if not choices:
            raise ConnectionError("invalid_resolution")
        return choices

    def resolve_plan(self, job):
        route = job["cloud"]
        plan = dict(preset_id=route["model"], task=job["task"], chat=job["chat"], cloud=route, lang=job.get("lang", "en"),
                    inputs=job.get("inputs", []))
        choices = self._candidates(route, job["instruction"])
        if sum(map(len, choices.values())) == 1:
            ratio, options = next(iter(choices.items()))
            self._select_canvas(plan, ratio, next(iter(options)), choices)
        return plan, None

    @staticmethod
    def _select_canvas(plan, ratio, resolution, choices):
        if not isinstance(ratio, str) or not isinstance(resolution, str) or resolution not in choices.get(ratio, {}):
            raise ConnectionError("image_api_canvas_invalid")
        size = choices[ratio][resolution]
        output = dict(aspect_ratio=ratio, count=1)
        if size is not None:
            width, height = map(int, size.split("x"))
            output.update(width=width, height=height)
        else:
            output["resolution_tier"] = resolution
        plan.update(image_canvas=dict(ratio=ratio, resolution=resolution, size=size), output=output)

    def canvas_guidance(self, plan, instruction):
        return {ratio:list(options) for ratio, options in self._candidates(plan["cloud"], instruction).items()}

    def finish_canvas(self, plan, answer, instruction):
        from modules.standalone_iteration import parse
        try:
            data = parse(answer)
        except ConnectionError:
            raise ConnectionError("image_api_canvas_invalid") from None
        if set(data) != {"prompt", "ratio", "resolution"} or not isinstance(data["prompt"], str):
            raise ConnectionError("image_api_canvas_invalid")
        self._select_canvas(plan, data["ratio"], data["resolution"], self._candidates(plan["cloud"], instruction))
        return data["prompt"].strip()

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
        choices = self._candidates(route)
        if "image_canvas" in plan:
            chosen = plan["image_canvas"]
            checked = {}
            self._select_canvas(checked, chosen["ratio"], chosen["resolution"], choices)
            if checked["image_canvas"] != chosen or checked["output"] != plan["output"]:
                raise ConnectionError("preview_changed")
        elif not isinstance(route["size"], str) or route["size"] not in LEGACY_SIZES:
            raise ConnectionError("preview_changed")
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
        protocol, model = route["protocol"], route["model"]
        canvas = plan.get("image_canvas")
        size = canvas["size"] if canvas else route["size"]
        task = SimpleNamespace(params_backend={}, aspect_ratios_selection=canvas["ratio"] if canvas else size.replace("x", "*"),
                               user_cancel_action="")
        if canvas and size is None:
            task.image_size_tier = canvas["resolution"] if canvas["resolution"] != "default" else None
        with tempfile.TemporaryDirectory(prefix="agent-image-") as tmp:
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
            if stopped():
                raise ConnectionError("interrupted")
            with _ProviderSession(use_proxy=profile.get("use_proxy") is True) as session:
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
