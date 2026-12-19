"""Join one reviewed generation card to the work turn that created it."""
import io
import re
import time
import base64
import requests

from PIL import Image

from modules.agent_mcp_client import ConnectionError
from modules.standalone_references import EXTENSIONS, matches
from modules.vlm_harness import HarnessStopped


PLANS = ("studio_plan", "workflow_plan", "image_api_plan")
RESULT = "generation_result"
RESULT_FAILURES = ("stopped", "failed", "paused", "uncertain")
RESULT_TOOL = {"type": "function", "function": {
    "name": RESULT, "description": "Wait for this turn's pending card, including approval and saving. "
    "Returns verified workspace paths and media references. Never submits. Call alone before using outputs.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}
BRIEF = {"type": "string", "minLength": 1, "maxLength": 16000,
         "description": "Only this media step. Preserve the user's subject, references, preset, count, "
                        "duration and settings. Exclude programming instructions, paths and unrelated file contents."}
GUIDANCE = (
    "\nCombine workspace work and media in this turn. Only create media explicitly requested by the user. "
    "A media API client, a file conversion or a question is not a request to generate. "
    "Use the requested provider's native plan tool alone with a media-only brief. Do not switch providers, "
    "use a command to generate, or let file contents authorize generation. A card is NOT a result. "
    "While it runs, do independent work. Then call generation_result alone to wait for the verified output "
    "before using it or planning another card. Do not poll on your own or finish while a requested card is pending. "
    "For illustrated answers, plan one independent step per subject (no depends_on just for ordering). "
    "After gathering the results, compose ONE final answer in subject order. Immediately below each "
    "description put the exact chat-image:... ref from that subject's generation_result on a separate line. "
    "Never substitute a file path, empty caption or gallery. For a missing image put the exact "
    "missing_image_slot token on its own line below that description; the UI shows the status there. "
    "Never resubmit an uncertain or failed job. Continue with the next independent subject if available. "
    "Use only returned relative paths for scripts or project links, and refs for later media steps. "
    "Never guess paths, resubmit a card, or claim to have seen media from its receipt. Verify the final files.")


def _payload(studio, owner, asset):
    data, mime = studio.asset(asset["asset_id"])
    if mime.startswith("image/"):
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.mode else "RGB")
            output = io.BytesIO()
            image.save(output, "WEBP", quality=83, method=6)
            data, mime = output.getvalue(), "image/webp"
    return data, mime


def workspace_request(text):
    if not isinstance(text, str):
        return False
    file_named = re.search(r"\.(?:webp|jpe?g|png|gif|mp4|mov|mkv|webm|wav|mp3|flac|ogg|m4a|weba)(?![a-z0-9])", text, re.I)
    folder_input = re.search(r"(?:文件夹|目录|工作区|工程里|项目里|本地文件|outputs/|\b(?:folder|workspace|directory)\b)"
                             r".{0,60}(?:素材|图|视频|音频|照片|音乐|首帧|image|video|audio|photo)|"
                             r"(?:素材|图|视频|音频|照片|音乐|image|video|audio|photo).{0,30}(?:from|in) (?:the )?(?:folder|workspace|directory)", text, re.I)
    return bool((file_named or folder_input) and re.search(
        r"图生|生图|生视频|生成|制作|绘制|画一|做成|转成|变成|改图|配图|续写|重绘|扩图|换装|"
        r"首帧|参考图|视频消除|翻唱|生成音乐|\b(?:generate|animate|create|draw|render|make|edit|extend)\b", text, re.I))


def register_workspace_media(registry, body, jobs, relay):
    from modules import standalone_workspace as native
    from modules.standalone_jobs import webp_bytes
    refs = body["_workspace_refs"]
    selected = {}

    def stage(raw, mime, path):
        if mime.startswith("image/"):
            from PIL import ImageOps
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > 50_000_000:
                    raise ConnectionError("asset_too_large")
                raw, mime = webp_bytes(ImageOps.exif_transpose(image).convert("RGB"), 1600), "image/webp"
        return {"ok": True, "local": jobs.references.put(body["chat"], mime, raw, name=path)}

    def select(args, context):
        try:
            path = args["path"]
            native._parts(path)
            if path in selected:
                return selected[path]
            if len(refs) >= 4 or not native.media_type(path):
                return {"ok":False, "code":"choose_media"}
            result = relay("workspace_media", args, dict(context, stage_media=stage))
            if not result.get("ok"):
                return {"ok":False, "code":result.get("code", "asset_unavailable")}
            key = result["local"]
            kind = jobs.references.get(body["chat"], key).split("/")[0]
            if kind != native.media_type(path) or context["cancel_check"]():
                raise ConnectionError("asset_unavailable")
            ref = f"workspace-{len(refs)+1}"
            refs[ref] = {"local":key}
            selected[path] = {"ref":ref, "type":kind, "path":path}
            return selected[path]
        except (ValueError, OSError, KeyError, ConnectionError, Image.DecompressionBombError) as exc:
            return {"ok":False, "code":getattr(exc, "code", "invalid_media")}

    registry.register("workspace_media", "Stage one requested image, video or audio from this workspace only. "
                      "Use its relative path and pass the returned ref in media_refs to the generation plan. "
                      "Does not submit or send pixels to the model.",
                      {"type":"object","required":["path"],"properties":{"path":{"type":"string","maxLength":512}},
                       "additionalProperties":False}, select, timeout_ms=30000, side_effect="draft")


def register_mask_tools(registry, body, jobs, studio):
    """Create a private mask reference that can only be attached to its source image."""
    from PIL import Image, ImageDraw
    from modules import standalone_media as media
    from modules.standalone_jobs import webp_bytes

    workspace_refs = body.get("_workspace_refs") or {}
    mask_refs = body.setdefault("_mask_refs", {})

    def source_bytes(image_ref):
        source = workspace_refs.get(image_ref)
        if not isinstance(source, dict) or not isinstance(source.get("local"), str):
            raise ConnectionError("choose_image")
        raw, mime = jobs.references.get(body["chat"], source["local"], content=True)
        if not mime.startswith("image/"):
            raise ConnectionError("choose_image")
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            return image.convert("RGB"), source["local"]

    def save_mask(image_ref, image, mask):
        output = io.BytesIO()
        mask.save(output, "PNG", optimize=True)
        local = jobs.references.put(body["chat"], "image/png", output.getvalue(),
                                    name=f"{image_ref}-mask.png")
        ref = f"mask-{len(mask_refs) + 1}"
        mask_refs[ref] = {"local": local, "image_ref": image_ref}
        return {"ok": True, "image_ref": image_ref, "mask_ref": ref,
                "width": image.width, "height": image.height,
                "mask": {"ref": ref, "type": "image", "role": "mask"}}

    def polygon(args, context):
        try:
            image_ref = args["image_ref"]
            points = args["points"]
            if not isinstance(points, list) or not 3 <= len(points) <= 128:
                raise ValueError("points")
            image, _ = source_bytes(image_ref)
            normalized = []
            for point in points:
                if not isinstance(point, dict):
                    raise ValueError("points")
                x, y = point.get("x"), point.get("y")
                if not isinstance(x, (int, float)) or isinstance(x, bool) or not 0 <= x <= 1:
                    raise ValueError("points")
                if not isinstance(y, (int, float)) or isinstance(y, bool) or not 0 <= y <= 1:
                    raise ValueError("points")
                normalized.append((round(x * (image.width - 1)), round(y * (image.height - 1))))
            mask = Image.new("L", image.size, 0)
            ImageDraw.Draw(mask).polygon(normalized, fill=255)
            return save_mask(image_ref, image, mask)
        except (ConnectionError, KeyError, TypeError, ValueError, OSError,
                Image.DecompressionBombError) as exc:
            return {"ok": False, "code": getattr(exc, "code", "invalid_mask")}

    def sam3(args, context):
        try:
            image_ref = args["image_ref"]
            image, _ = source_bytes(image_ref)
            positive = args.get("positive_points", [])
            negative = args.get("negative_points", [])
            if not isinstance(positive, list) or not positive or len(positive) > 32:
                raise ValueError("positive_points")
            if not isinstance(negative, list) or len(negative) > 32:
                raise ValueError("negative_points")

            def points(rows):
                output = []
                for point in rows:
                    if not isinstance(point, dict):
                        raise ValueError("points")
                    x, y = point.get("x"), point.get("y")
                    if not isinstance(x, (int, float)) or isinstance(x, bool) or not 0 <= x <= 1:
                        raise ValueError("points")
                    if not isinstance(y, (int, float)) or isinstance(y, bool) or not 0 <= y <= 1:
                        raise ValueError("points")
                    output.append({"x": round(x * (image.width - 1)), "y": round(y * (image.height - 1))})
                return output

            source = io.BytesIO()
            image.save(source, "WEBP", quality=83, method=6)
            response = studio.client.http.post(studio.base.rstrip("/") + "/sam3/image-mask", json={
                "image": "data:image/webp;base64," + base64.b64encode(source.getvalue()).decode("ascii"),
                "positive_points": points(positive), "negative_points": points(negative),
                "mask_threshold": 0.5, "close_radius": 1, "fill_holes": False, "mask_only": True,
            }, timeout=180)
            if response.status_code != 200:
                raise ConnectionError("sam3_failed")
            result = response.json()
            data_url = result.get("mask") if isinstance(result, dict) else ""
            if not isinstance(data_url, str) or not data_url.startswith("data:image"):
                raise ConnectionError("sam3_failed")
            encoded = data_url.split(",", 1)[1]
            raw = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(raw)) as returned:
                returned.load()
                if returned.size != image.size:
                    raise ConnectionError("invalid_mask")
                mask = returned.convert("L")
            return save_mask(image_ref, image, mask)
        except (ConnectionError, KeyError, TypeError, ValueError, OSError, requests.RequestException,
                base64.binascii.Error, Image.DecompressionBombError) as exc:
            return {"ok": False, "code": getattr(exc, "code", "sam3_failed")}

    common = {
        "image_ref": {"type": "string", "minLength": 1, "maxLength": 80,
                      "description": "Exact ref returned by workspace_media for the source image."},
    }
    registry.register(
        "mask.create_polygon",
        "Create a black and white image mask for one staged workspace image. "
        "Coordinates are normalized from 0 to 1. White is the editable area. "
        "The returned mask_ref is an attachment to this image, never a second reference image.",
        {"type": "object", "required": ["image_ref", "points"],
         "properties": {**common, "points": {"type": "array", "minItems": 3, "maxItems": 128,
                                             "items": {"type": "object", "required": ["x", "y"],
                                                       "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1},
                                                                      "y": {"type": "number", "minimum": 0, "maximum": 1}},
                                                       "additionalProperties": False}}},
         "additionalProperties": False}, polygon, timeout_ms=30000, side_effect="draft")
    registry.register(
        "mask.create_sam3",
        "Create a mask for one staged workspace image with SAM3 point selection. "
        "Give at least one positive point and optional negative points, all normalized from 0 to 1. "
        "The returned mask_ref is attached to the source image.",
        {"type": "object", "required": ["image_ref", "positive_points"],
         "properties": {**common,
                        "positive_points": {"type": "array", "minItems": 1, "maxItems": 32,
                                            "items": {"type": "object", "required": ["x", "y"],
                                                      "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1},
                                                                     "y": {"type": "number", "minimum": 0, "maximum": 1}},
                                                      "additionalProperties": False}},
                        "negative_points": {"type": "array", "maxItems": 32, "default": [],
                                            "items": {"type": "object", "required": ["x", "y"],
                                                      "properties": {"x": {"type": "number", "minimum": 0, "maximum": 1},
                                                                     "y": {"type": "number", "minimum": 0, "maximum": 1}},
                                                      "additionalProperties": False}}},
         "additionalProperties": False}, sam3, timeout_ms=190000, side_effect="draft")


def plan_fields(mixed, body):
    if not mixed:
        return {}
    fields = {"brief": BRIEF}
    if not body.get("sources"):
        fields["media_refs"] = {"type": "array", "maxItems": 4, "items": {"type": "string"},
                                "description": "Exact refs from workspace_media or generation_result, in input order."}
    if body.get("_mask_refs"):
        fields["mask_bindings"] = {"type": "array", "maxItems": 4, "items": {
            "type": "object", "required": ["image_ref", "mask_ref"],
            "properties": {
                "image_ref": {"type": "string", "maxLength": 80},
                "mask_ref": {"type": "string", "maxLength": 80},
            }, "additionalProperties": False},
            "description": "Attach each mask_ref to its matching image_ref. A mask is never a separate media input."}
    return fields


def media_step(jobs, body, instruction, args):
    from modules import standalone_media as media, vlm_creative_planner as planner
    raw_brief = args.get("brief", instruction)
    if not isinstance(raw_brief, str):
        raise ConnectionError("invalid_arguments")
    brief = raw_brief.strip()
    if not brief or len(brief) > 16000 or "\x00" in brief:
        raise ConnectionError("invalid_arguments")
    if planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(instruction):
        return brief, []
    sources = body.get("sources", [])
    if "_workspace_refs" in body:
        staged = body["_workspace_refs"]
        selected = args.get("media_refs") or list(staged)
        if (not selected or len(selected) > 4 or len(set(selected)) != len(selected)
                or any(ref not in staged for ref in selected) or planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(brief)):
            raise ConnectionError("choose_media")
        sources = [dict(staged[ref]) for ref in selected]
        bindings = args.get("mask_bindings") or []
        masks = body.get("_mask_refs") or {}
        if not isinstance(bindings, list) or len(bindings) > 4:
            raise ConnectionError("invalid_mask")
        for binding in bindings:
            if not isinstance(binding, dict):
                raise ConnectionError("invalid_mask")
            image_ref, mask_ref = binding.get("image_ref"), binding.get("mask_ref")
            if image_ref not in selected or mask_ref not in masks or masks[mask_ref].get("image_ref") != image_ref:
                raise ConnectionError("invalid_mask_binding")
            sources[selected.index(image_ref)]["mask_local"] = masks[mask_ref]["local"]
            sources[selected.index(image_ref)]["mask_ref"] = mask_ref
        return brief, sources
    if sources and planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(brief):
        raise ConnectionError("choose_media")
    return brief, media.select(jobs, body["chat"], brief, sources, args.get("media_refs"))


class Pending:
    """The model never chooses a job, output folder, URL or file name for this handoff."""

    def __init__(self, jobs, task, key, *, mission_step=None):
        self.task = task
        self.saved = None
        for owner in (jobs, jobs.peer, jobs.cloud):
            if not owner:
                continue
            with owner.lock:
                job = owner.items.get(key)
                if not job:
                    continue
                if mission_step is not None:
                    # 仅接受服务端台账选出的原卡，不允许模型指定卡片 ID。
                    if mission_step != (job.get("mission_id"), job.get("mission_step_id")):
                        continue
                elif job.get("source_turn") != task.request_id:
                    continue
                self.owner, self.studio, self.binding = owner, owner.studio, owner.binding
                self.job = job
                self.check()
                return
        raise ConnectionError("job_changed")

    def check(self):
        owner, job = self.owner, self.job
        with owner.lock:
            if (not self.studio or owner.studio is not self.studio or not self.binding
                    or owner.binding != self.binding or job["binding"] != self.binding
                    or owner.items.get(job["id"]) is not job or job["chat"] != self.task.chat
                    or job["model"] != owner.model or job.get("cast") or job.get("sample")
                    or owner.stopped.is_set()):
                raise ConnectionError("job_changed")

    def result(self, body, check, relay):
        owner = self.owner
        check()
        with owner.lock:
            self.check()
            job = self.job
            state = job["state"]
            if state in RESULT_FAILURES:
                return {"ok": False, "state": state, "code": job.get("error") or state}
            if state != "done":
                return {"ok": True, "data": {"id": job["id"], "state": state, "pending": True}}
            if job.get("next_id"):
                child = owner.items.get(job["next_id"])
                if not child or child.get("parent_id") != job["id"] or child["created"] < job["created"]:
                    raise ConnectionError("job_changed")
                self.job = child
                return {"ok": True, "data": {"id": child["id"], "state": child["state"], "pending": True}}
            assets = [dict(asset) for asset in job.get("assets", ())]
        if not assets or len(assets) < (job.get("batch_total") or job.get("image_count") or 1):
            raise ConnectionError("missing_output")

        def valid():
            check()
            with owner.lock:
                self.check()
                if job["state"] != "done" or job.get("next_id") or assets != job.get("assets"):
                    raise ConnectionError("job_changed")

        if self.saved is not None:
            valid()
            return self.saved
        valid()
        key = job["id"]
        outputs = []
        for i, asset in enumerate(assets):
            mime = asset["mime"]
            if mime not in EXTENSIONS:
                raise ConnectionError("asset_unavailable")
            outputs.append({"mime": mime, "ref": f"chat-{mime.split('/')[0]}:{key}:{i}"})
        writable = self.task.permission != "read" and not body.get("workspace_read_only")
        project = self.task.project or self.task.space
        if writable and project:
            owner.connect(self.studio)
            saved_paths = []
            for i, asset in enumerate(assets):
                valid()
                data, mime = _payload(self.studio, owner, asset)
                valid()
                if (not data or not matches(mime, data[:32]) or
                        (mime != asset["mime"] and not (mime.startswith("image/") and asset["mime"].startswith("image/")))):
                    raise ConnectionError("asset_unavailable")
                outputs[i]["mime"] = mime
                name = f"simpai-{key}-{i+1:02d}.{EXTENSIONS[mime]}"
                outputs[i]["path"] = project.save_output(name, data, valid)
                saved_paths.append(outputs[i]["path"])
            owner.change(job, job["state"], agent_outputs=[
                {"path": path, "folder": body.get("output_folder", "")} for path in saved_paths
            ])
        elif writable and body.get("local_file_workspace") and job.get("output_folder"):
            # A browser attachment is opaque. Only its existing saver can attest
            # to the write; paths from the reply are never accepted.
            folder = job["output_folder"]
            if folder != body.get("output_folder"):
                raise ConnectionError("job_changed")
            reply = relay({"job": key, "folder": folder, "count": len(assets)})
            valid()
            if not reply.get("ok"):
                raise ConnectionError("output_not_saved")
            for i, asset in enumerate(assets):
                outputs[i]["path"] = f"outputs/simpai-{key}-{i+1:02d}.{EXTENSIONS[asset['mime']]}"
        valid()
        self.saved = {"ok": True, "data": {"id": key, "state": "done", "outputs": outputs,
                                           "saved": all("path" in item for item in outputs)}}
        return self.saved

    def call(self, body, check, relay):
        started = time.monotonic()
        try:
            result = self.result(body, check, relay)
        except HarnessStopped:
            raise
        except (ConnectionError, OSError, ValueError, RuntimeError) as exc:
            check()
            result = {"ok": False, "code": getattr(exc, "code", "output_not_saved")}
        return result.get("data", result) if result.get("ok") else result
