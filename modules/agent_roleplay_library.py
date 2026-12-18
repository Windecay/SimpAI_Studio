"""Identity-bound cards for an explicit user selection, outside the model tool catalog."""
import base64
from io import BytesIO
import hashlib
import json
import re
from typing import Annotated, Literal

from fastapi import Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from modules.agent_api_contract import API_VERSION, RunLookup
from modules.agent_api_response import AgentJSONResponse
from modules.agent_service import AgentAPIError, _require_context, require_scope


class LibraryPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offset: int = Field(default=0, ge=0, le=10000)
    limit: int = Field(default=50, ge=1, le=100)


class CardReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9_@.-]+$")
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class SampleRun(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["image", "audio"]
    run_id: str = Field(pattern=r"^agent-(?:tts-)?[a-f0-9]{40}$")
    asset_id: str = Field(pattern=r"^(?:asset|file):[a-f0-9]{24}$")


class NewVisualCard(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    appearance: str = Field(default="", max_length=12000)
    personality: str = Field(default="", max_length=4000)
    voice_description: str = Field(default="", max_length=4000)
    folder_id: str = Field(default="", pattern=r"^(?:cf_[a-f0-9]{32})?$")
    expected_binding: str = Field(min_length=1, max_length=128)
    samples: list[SampleRun] = Field(default_factory=list, max_length=2)
    sample_text: str = Field(default="", max_length=1000)


def _save_visual_card(payload, service, context):
    from modules import visual_character_library as av
    card = payload.model_dump(exclude={"expected_binding", "samples", "sample_text"})
    if not payload.samples:
        return av.save_character(card, context.user_id)
    from modules import canvas_workbench_assets as assets
    require_scope(context, "read")
    require_scope(context, "characters.read")
    resolved = {}
    for sample in payload.samples:
        sound = sample.kind == "audio"
        if sample.kind in resolved or sound != sample.run_id.startswith("agent-tts-"):
            raise ValueError("sample_kind")
        result = service.run(RunLookup(run_id=sample.run_id), context)
        output = result.get("assets", [])
        if (result.get("run_id") != sample.run_id or result.get("state") != "finished" or result.get("output_error")
                or len(output) != 1 or output[0]["asset_id"] != sample.asset_id
                or not output[0]["mime"].startswith(sample.kind + "/")):
            raise AgentAPIError("sample_changed", "Choose a completed character sample for this identity.", 409)
        asset = service.asset_content(sample.asset_id, context)
        if not asset["mime"].startswith(sample.kind + "/"):
            raise ValueError("sample_type")
        resolved[sample.kind] = asset
    card["media_ids"] = []
    for kind, asset in resolved.items():
        ref = assets.register_existing_file_asset(
            asset["path"], "character_library", context.state, node_id="cast", role="character_sheet" if kind == "image" else "reference",
            metadata={"owner":context.user_id, "mime":asset["mime"]}, copy_to_assets=True)
        if (not ref or ref.get("copy_error") or not ref.get("asset_relative_path")
                or ref["asset_id"].partition(":")[2] != asset["asset_id"].partition(":")[2]):
            raise ValueError("sample_copy")
        if kind == "audio":
            card["voice"] = {"instruction":card["voice_description"], "sample_text":payload.sample_text}
            ref.update(transcript=payload.sample_text, voice_instruction=card["voice_description"])
        else:
            ref["character_sheet"] = True
        # The same content hash may already be used by other characters.
        if not av._media_path(ref["asset_id"], context.user_id).exists():
            av.register_media(ref, context.user_id)
        card["media_ids"].append(ref["asset_id"])
    return av.save_character(card, context.user_id)


def _read(path, visual=False):
    from modules import character_storage, vlm_roleplay as rp
    from modules import visual_character_library as av
    if path.is_symlink() or not path.is_file() or path.stat().st_size > character_storage.MAX_BYTES:
        return None
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        return None
    if visual:
        return (value, hashlib.sha256(raw).hexdigest()) if av._valid_card(value, path.stem) else None
    if (value.get("schema") != rp.CHARACTER_SCHEMA
            or not value.get("name") or value.get("id") != path.stem):
        return None
    return value, hashlib.sha256(raw).hexdigest()


def _inline_avatar(asset_id, user_did):
    from PIL import Image, ImageOps
    from modules import canvas_workbench_assets as assets
    try:
        root, owner = assets._asset_root("describe_vlm_chat", {"user_did":user_did})
        if owner != user_did:
            return ""
        path = assets._resolve_asset_id_file_path(asset_id, root)
        if not path:
            return ""
        with open(path, "rb") as handle:
            raw = handle.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            return ""
        with Image.open(BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((256, 256), Image.Resampling.LANCZOS)
            image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            output = BytesIO()
            image.save(output, format="WEBP", quality=82, method=6)
            if output.getbuffer().nbytes > 300_000:
                return ""
        return "data:image/webp;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        return ""


def _material(value, user_did=""):
    from modules import vlm_roleplay as rp
    card = rp.default_character_card(value)
    # Only the selected card's owner-scoped thumbnail crosses the API boundary.
    for asset_id in dict.fromkeys([card["avatar_asset_id"], *card["reference_asset_ids"]]):
        if asset_id and (avatar := _inline_avatar(asset_id, user_did)):
            card["avatar_data_url"] = avatar
            break
    for key in ("avatar_asset_id", "reference_asset_ids", "state_image_history"):
        card.pop(key, None)
    metadata = card.pop("import_metadata")
    tavern = metadata["tavern"]
    card["import_metadata"] = {"source_format": metadata["source_format"], "tavern": {
        key: tavern[key] for key in ("system_prompt", "post_history_instructions", "alternate_greetings")
        if key in tavern
    }}
    card["example_dialogues"] = [item for item in card["example_dialogues"] if isinstance(item, str)]
    return card


def _visual(value, detail=False):
    result = {key: value.get(key, "") for key in ("id", "name", "revision", "folder_id")}
    result["media"] = []
    for ref in value.get("media", []):
        kind = str(ref.get("mime", "")).partition("/")[0]
        asset_id = str(ref.get("asset_id", ""))
        if kind not in ("image", "audio") or not re.fullmatch(r"(?:asset|file):[a-f0-9]{24}", asset_id):
            result["media"].append({"type":"unavailable"})
        else:
            result["media"].append({"type":kind, **({"asset_id":asset_id} if detail else {})})
    if detail:
        for key in ("appearance", "personality", "voice_description"):
            result[key] = str(value.get(key) or "")
    return result


def read_library(did, query, visual=False):
    from modules import character_storage
    try:
        root = character_storage.library_root(did, read_only=True)
        if root.is_symlink():
            raise ValueError("invalid_directory")
        if isinstance(query, CardReference):
            row = _read(root / (query.id + ".json"), visual)
            if not row:
                raise AgentAPIError("character_not_found", "This character is no longer available.", 404)
            if query.fingerprint != row[1]:
                raise AgentAPIError("character_changed", "Refresh the character list and select again.", 409)
            card = _visual(row[0], True) if visual else _material(row[0], did)
            return {"character": card, "fingerprint": row[1]}
        rows = []
        for path in sorted(root.glob("*.json"), key=lambda p: p.name):
            if not re.fullmatch(r"[a-zA-Z0-9_@.-]{1,160}", path.stem):
                continue
            try:
                result = _read(path, visual)
            except (OSError, ValueError, RecursionError):
                continue
            if result:
                value, digest = result
                summary = _visual(value) if visual else {"id": path.stem, "name": str(value["name"])[:200]}
                rows.append({**summary, "fingerprint": digest})
            if len(rows) > query.offset + query.limit:
                break
        end = query.offset + query.limit
        result = {"characters": rows[query.offset:end], "next_offset": end if len(rows) > end else None}
        if visual:
            from modules import visual_character_library as av
            result["folders"] = [{"id": f["id"], "name": f["name"]}
                                 for f in av._folder_catalog(did, read_only=True)["folders"]]
        return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise AgentAPIError("character_storage_error", "Cannot read the character library.", 503) from exc


def add_library_routes(router, authorization, service):
    def owner(request, scope):
        context = authorization.request_context(request)
        _require_context(context)
        if context.authorization is None and context.user_context.get("scope") != "local":
            raise AgentAPIError("pairing_required", "Pair the Agent to access private characters.", 403)
        if (context.authorization or {}).get("kind") == "inference_key":
            raise AgentAPIError("inference_key_scope", "An inference key cannot access characters.", 403)
        require_scope(context, scope)
        identity = authorization.identity.describe(context)
        if (identity["access_status"] != "allowed" or identity["access_mode"] != authorization.identity.mode()
                or scope not in identity["available_scopes"]):
            raise AgentAPIError("identity_context_changed", "Check the Studio account and authorization.", 403)
        return context, identity["binding_id"]

    async def read(request, query, visual=False):
        scope = "characters.read" if visual else "roleplay.read"
        context, binding = owner(request, scope)
        data = await run_in_threadpool(read_library, context.user_id, query, visual)
        current, current_binding = owner(request, scope)
        if (current.user_id, current_binding) != (context.user_id, binding):
            raise AgentAPIError("identity_context_changed", "The Studio identity changed.", 409)
        return AgentJSONResponse({"ok": True, "api_version": API_VERSION, "data": {**data, "binding_id": binding}},
                                 headers={"Cache-Control": "no-store"})

    @router.get("/roleplay/characters", operation_id="simpai_rp_characters")
    async def characters(request: Request, query: Annotated[LibraryPage, Query()]):
        return await read(request, query)

    @router.get("/roleplay/characters/detail", operation_id="simpai_rp_character")
    async def character(request: Request, query: Annotated[CardReference, Query()]):
        return await read(request, query)

    @router.get("/characters/visual", operation_id="simpai_visual_characters")
    async def visual_list(request: Request, query: Annotated[LibraryPage, Query()]):
        return await read(request, query, True)

    @router.get("/characters/visual/detail", operation_id="simpai_visual_character")
    async def visual_detail(request: Request, query: Annotated[CardReference, Query()]):
        return await read(request, query, True)

    @router.post("/characters/visual", operation_id="simpai_create_visual_character")
    async def create(request: Request, payload: NewVisualCard):
        context, binding = owner(request, "characters.create")
        if binding != payload.expected_binding:
            raise AgentAPIError("identity_context_changed", "Verify the Studio account before saving.", 409)
        try:
            card = await run_in_threadpool(_save_visual_card, payload, service, context)
        except (OSError, ValueError) as exc:
            raise AgentAPIError("character_storage_error", "Check the folder and character library.", 409) from exc
        current, current_binding = owner(request, "characters.create")
        if (current.user_id, current_binding) != (context.user_id, binding):
            raise AgentAPIError("identity_context_changed", "Check Studio before saving again.", 409)
        return AgentJSONResponse({"ok": True, "api_version": API_VERSION,
                                  "data": {"binding_id": binding, "id": card["id"]}},
                                 status_code=201, headers={"Cache-Control":"no-store"})
