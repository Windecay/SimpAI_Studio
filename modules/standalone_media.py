"""Resolve chat-scoped references; neither models nor browsers can supply storage IDs."""
import base64
import re

from modules import vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError
from modules.standalone_references import EXTENSIONS, MAX_ASSET_BYTES


TASKS = (
    "text_to_image", "text_to_video", "image_edit", "multi_image_edit", "image_object_transfer",
    "image_to_video", "multi_image_to_video", "audio_to_video", "image_audio_to_video",
    "video_audio_to_video", "video_edit", "video_extend", "video_upscale",
    "video_object_removal", "video_outpaint", "audio_to_music",
)
# The shared planner also recognizes operations without a standalone tool.
# Only visual edits expressible by the original brief and ordered images can
# use the generic editor. Do not substitute it for masks, maps or upscaling.
_GENERIC_EDITS = {
    "image_detail_enhance", "image_view_synthesis", "image_relight", "image_restore",
    "image_anime_to_real", "image_style_transfer", "image_pose_transfer", "image_expression_transfer",
}
PREVIOUS_AV = re.compile(r"(?:(?:上|前)一?(?:段|条|个|首|次)|刚才|刚刚|刚生成|[这那]一?(?:段|条|个|首)?)"
                         r"(?:生成|制作|输出)?的?(?:一[段条个首])?(视频|短片|音频|音乐|歌曲)|"
                         r"\b(?:last|previous|this|that) (video|clip|audio|music|song)\b", re.I)
PREVIOUS = re.compile(r"(?:上|前)一?[张幅]|(?:上次|刚才|刚生成|上一轮|这张|那张).{0,8}(?:图|照片|结果|画)|"
                      r"\b(?:last|previous|this|that) (?:image|photo|picture|result)\b", re.I)
_ORDINAL = re.compile(r"第\s*([0-9一二两三四五六七八九十]{1,4})\s*[张幅]|"
                      r"\b(first|second|third|fourth|\d{1,3}(?:st|nd|rd|th))\s+(?:image|picture|photo)\b", re.I)
_NEW_BATCH = re.compile(r"(?:画|出|生成|制作|绘制|做)\s*[0-9一二两三四五六七八九十]+\s*[张幅]|"
                        r"\b(?:generate|draw|make|create)\s+(?:\d+|two|three|four)\s+(?:images|pictures|photos)\b", re.I)


def catalog(jobs, chat):
    done = []
    for owner in _owners(jobs):
        if owner:
            with owner.lock:
                done.extend(job for job in owner.items.values() if job["chat"] == chat and job["state"] == "done"
                            and not job.get("sample"))
    candidates, rows = {}, []
    for job in sorted(done, key=lambda job: job["created"])[-12:]:
        for index, asset in enumerate(job.get("assets", [])):
            kind = asset["mime"].partition("/")[0]
            if kind in ("image", "video", "audio"):
                ref = f"chat-{kind}:{job['id']}:{index}"
                rows.append(dict(ref=ref, type=kind, name=f"Output {index + 1}",
                                 message=job["instruction"][:240], origin="generated"))
                candidates[ref] = dict(job=job["id"], index=index)
    return rows, candidates


def conversation_catalog(jobs, chat, history_media=None):
    """Build a private, metadata-only image catalog for historical selection.

    The selector receives refs, names and turn context. Bytes remain in the
    chat-scoped reference store or the verified generation job and are resolved
    only after a ref has been selected and validated.
    """
    rows, choices = catalog(jobs, chat)
    seen = {row["ref"] for row in rows}
    for turn_index, turn in enumerate(history_media or []):
        if not isinstance(turn, dict):
            continue
        turn_id = str(turn.get("turn_id") or turn_index)[:80]
        message = str(turn.get("message") or "")[:240]
        media = turn.get("media")
        if not isinstance(media, list):
            continue
        for index, item in enumerate(media[:4]):
            if not isinstance(item, dict):
                continue
            source = {key: item[key] for key in ("local", "job", "index", "url") if key in item}
            name = str(item.get("name") or f"Attachment {index + 1}")[:96]
            kind = str(item.get("type") or "image")[:16]
            try:
                if "local" in source:
                    mime = jobs.references.get(chat, source["local"])
                    kind = mime.partition("/")[0]
                elif "job" in source:
                    origin, asset = resolve(jobs, chat, source)
                    kind = asset["mime"].partition("/")[0]
                elif "url" in source:
                    kind = "image"
                else:
                    continue
            except ConnectionError:
                continue
            if kind not in ("image", "video", "audio"):
                continue
            ref = f"chat-image:turn:{turn_id}:{index}"
            if ref in seen:
                continue
            seen.add(ref)
            rows.append(dict(ref=ref, type=kind, name=name, message=message, origin="attachment"))
            choices[ref] = source
    return rows[-48:], {key: choices[key] for key in [row["ref"] for row in rows[-48:]] if key in choices}


def previous_kind(text):
    match = PREVIOUS_AV.search(text)
    if match:
        return "video" if next(x for x in match.groups() if x).lower() in ("视频", "短片", "video", "clip") else "audio"
    return "image" if PREVIOUS.search(text) else ""


def select(jobs, chat, text, sources, refs=None):
    if planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(text):
        return []
    if sources:
        return sources
    rows, choices = catalog(jobs, chat)
    ordinals = list(_ORDINAL.finditer(text))
    if ordinals and not re.search(r"分镜|故事板|连环画|漫画分格|storyboard", text, re.I):
        prefix = text[:ordinals[0].start()]
        if _NEW_BATCH.search(prefix) and not re.search(r"参考|刚才|上次|上一批|用|根据|using|previous", prefix, re.I):
            return []
        matching = [choices[row["ref"]] for row in rows if row["type"] == "image"]
        if not matching or len(ordinals) > 4:
            raise ConnectionError("choose_image")
        batch = [item for item in matching if item["job"] == matching[-1]["job"]]
        picked = []
        for match in ordinals:
            number = (match[1] or match[2]).lower()
            n = {"first": 1, "second": 2, "third": 3, "fourth": 4}.get(number)
            n = n or planner._creative_semantic_number(re.sub(r"(st|nd|rd|th)$", "", number))
            if not n or not 1 <= n <= len(batch):
                raise ConnectionError("choose_image")
            item = batch[int(n) - 1]
            if item not in picked:
                picked.append(item)
        return picked
    if refs:
        if (not isinstance(refs, list) or len(refs) > 4 or any(not isinstance(ref, str) or ref not in choices for ref in refs)
                or len(set(refs)) != len(refs)):
            raise ConnectionError("asset_unavailable")
        return [choices[ref] for ref in refs]
    kind = previous_kind(text) or ("image" if planner.CREATIVE_EDIT_INTENT_RE.search(text) else "")
    matching = [choices[row["ref"]] for row in rows if row["type"] == kind]
    if matching:
        latest = matching[-1]
        if sum(choice["job"] == latest["job"] for choice in matching) != 1:
            raise ConnectionError("choose_image" if kind == "image" else "choose_media")
        return [latest]
    if kind in ("video", "audio"):
        raise ConnectionError("choose_media")
    return []


def _owners(jobs):
    return (jobs, *(getattr(jobs, "media_peers", ()) or (jobs.peer,)))


def previous_for_vision(jobs, chat, text):
    if not previous_kind(text) or planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(text):
        return []
    return select(jobs, chat, text, [])


def validate(sources):
    from modules.standalone_agent import checked_messages
    if not isinstance(sources, list) or len(sources) > 4:
        raise ValueError("sources")
    for item in sources:
        if not isinstance(item, dict):
            raise ValueError("source")
        if set(item) == {"url"}:
            checked_messages([{"role": "user", "content": [{"type": "image_url", "image_url": item}]}], True)
        elif set(item) == {"local"} and isinstance(item["local"], str) and re.fullmatch("[a-f0-9]{32}", item["local"]):
            continue
        elif (set(item) - {"mask_local"} == {"job", "index"} and type(item["index"]) is int
              and item["index"] >= 0 and isinstance(item["job"], str)
              and re.fullmatch("[a-f0-9]{32}", item["job"])
              or set(item) - {"mask_local"} == {"local"}
              and isinstance(item["local"], str) and re.fullmatch("[a-f0-9]{32}", item["local"])):
            if "mask_local" in item and (not isinstance(item["mask_local"], str)
                                         or not re.fullmatch("[a-f0-9]{32}", item["mask_local"])):
                raise ValueError("source")
            continue
        elif (set(item) != {"job", "index"} or type(item["index"]) is not int or item["index"] < 0
              or not isinstance(item["job"], str) or not re.fullmatch("[a-f0-9]{32}", item["job"])):
            raise ValueError("source")
    return sources


def resolve(jobs, chat, source):
    for owner in _owners(jobs):
        if owner is None or source["job"] not in owner.items:
            continue
        studio = owner.studio
        if not studio:
            break
        binding = owner.connect(studio)
        with owner.lock:
            job = owner.items.get(source["job"])
            if (not job or job.get("sample") or owner.studio is not studio or job["chat"] != chat or job["state"] != "done"
                    or job["binding"] != binding or source["index"] >= len(job.get("assets", []))):
                break
            asset = job["assets"][source["index"]]
            if asset["mime"].startswith("image/") or asset["mime"] in EXTENSIONS:
                return studio, asset
    raise ConnectionError("asset_unavailable")


def image_url(studio, asset):
    from modules.standalone_jobs import samples, webp
    return webp(next(samples(studio, asset)), 1600)


def kinds(jobs, chat, sources):
    result = []
    for source in sources:
        if "url" in source:
            result.append("image")
        else:
            mime = (jobs.references.get(chat, source["local"]) if "local" in source
                    else resolve(jobs, chat, source)[1]["mime"])
            result.append(mime.partition("/")[0])
    return result


def vision_parts(jobs, chat, sources, types, cancel_check=None, progress=None):
    import io
    from modules.standalone_jobs import samples, video_review_images, webp
    from modules.standalone_video_sampling import VideoSamplingCancelled
    from modules.vlm_harness import HarnessStopped
    from PIL import Image

    def check():
        if callable(cancel_check) and cancel_check():
            raise HarnessStopped("cancelled")

    check()
    # Reserve at least one slot for every visual attachment, up to four in total.
    extra_slots = 4 - sum(kind != "audio" for kind in types)
    for i, (source, kind) in enumerate(zip(sources, types), 1):
        check()
        if kind == "audio":
            continue
        if kind == "image":
            if source.get("url"):
                urls = [source["url"]]
            elif source.get("local"):
                raw, mime = jobs.references.get(chat, source["local"], content=True)
                with Image.open(io.BytesIO(raw)) as image:
                    urls = [webp(image.convert("RGB"), 1600)]
            else:
                urls = [image_url(*resolve(jobs, chat, source))]
        else:
            raw = (jobs.references.get(chat, source["local"], content=True)[0]
                   if "local" in source else
                   resolve(jobs, chat, source)[0].asset(
                       resolve(jobs, chat, source)[1]["asset_id"])[0])
            try:
                sheets = [sheet for sheet, _ in video_review_images(
                    raw, 1 + extra_slots, cancel_check=cancel_check, progress=progress)]
            except VideoSamplingCancelled:
                raise HarnessStopped("cancelled") from None
            check()
            try:
                urls = [webp(sheet, 1600) for sheet in sheets]
            except (ValueError, OSError, ImportError):
                urls = []
            extra_slots -= max(0, len(urls) - 1)
            check()
            yield {"type": "text", "text": (
                f"Reference {i}: adaptive chronological video samples across {len(urls)} "
                "time-ordered contact sheets. No audio."
            )}
        for url in urls:
            check()
            yield {"type": "image_url", "image_url": {"url": url}}


def _upload_reference(studio, raw, mime):
    if len(raw) > MAX_ASSET_BYTES:
        raise ConnectionError("asset_too_large")
    # The browser has already compressed staged images. Keep that WebP intact.
    if mime.startswith("image/") and mime != "image/webp":
        import io
        from PIL import Image
        from modules.standalone_jobs import webp
        try:
            with Image.open(io.BytesIO(raw)) as image:
                url = webp(image, 1600)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ConnectionError("invalid_media") from exc
        return studio.upload(url)
    return studio.upload(f"data:{mime};base64," + base64.b64encode(raw).decode("ascii"))


def materialize(jobs, studio, job):
    inputs = []
    for i, source in enumerate(job["sources"], 1):
        kind = "image"
        mask_asset_id = ""
        if "url" in source:
            asset_id = studio.upload(source["url"])
        elif "local" in source:
            raw, mime = jobs.references.get(job["chat"], source["local"], content=True)
            kind = mime.partition("/")[0]
            asset_id = _upload_reference(studio, raw, mime)
        else:
            origin, asset = resolve(jobs, job["chat"], source)
            kind = asset["mime"].partition("/")[0]
            if origin is studio and not jobs.direct:
                asset_id = asset["asset_id"]
            elif kind == "image":
                asset_id = studio.upload(image_url(origin, asset))
            else:
                raw, mime = origin.asset(asset["asset_id"])
                if mime != asset["mime"] and {mime, asset["mime"]} != {"audio/wav", "audio/x-wav"}:
                    raise ConnectionError("asset_unavailable")
                asset_id = _upload_reference(studio, raw, mime)
        if source.get("mask_local"):
            mask_raw, mask_mime = jobs.references.get(job["chat"], source["mask_local"], content=True)
            if not mask_mime.startswith("image/"):
                raise ConnectionError("invalid_mask")
            mask_asset_id = _upload_reference(studio, mask_raw, mask_mime)
        inputs.append(dict(ref=f"input_{i}", type=kind, asset_id=asset_id,
                           **({"mask_asset_id": mask_asset_id} if mask_asset_id else {})))
        if jobs.direct and kind != "image":
            inputs[-1]["mime"] = mime
    return inputs


def task_for(text, task, types, *, explicit=False):
    media = [dict(ref=f"input_{i+1}", type=kind) for i, kind in enumerate(types)]
    if task and task not in TASKS:
        raise ConnectionError("unsupported_task")
    if not explicit and (not task or task in planner.VIDEO_GENERATION_TASKS):
        if re.search(
            r"视频(?:消除|移除|去除|擦除|物体移除)|"
            r"(?:消除|移除|去除|擦除).{0,12}视频|"
            r"\b(?:video|temporal)\s+(?:object\s+)?(?:removal|remover|erase|inpaint)\b",
            text,
            re.I,
        ):
            task = "video_object_removal"
        elif re.search(
            r"视频(?:扩图|扩展画布|空间扩展)|"
            r"(?:扩图|扩展画布|空间扩展).{0,12}视频|"
            r"\b(?:video\s+)?outpaint(?:ing)?\b|"
            r"\bextend\b.{0,24}\b(?:video\s+)?canvas\b",
            text,
            re.I,
        ):
            task = "video_outpaint"
        elif re.search(r"续写|续拍|延长.{0,10}视频|视频延长|\b(?:extend|continue) (?:the |this |that |my )?video\b", text, re.I):
            task = "video_extend"
        elif re.search(r"放大.{0,10}视频|视频放大|\bupscale\b.{0,16}\bvideo\b", text, re.I):
            task = "video_upscale"
        elif re.search(r"编辑视频|修改视频|视频编辑|(?:编辑|修改).{0,6}视频|\bedit\b.{0,16}\bvideo\b", text, re.I):
            task = "video_edit"
        elif not task and ("video" in types or "audio" in types):
            task = "text_to_video"
    request = planner.normalize_creative_task_request({"task": task, "instruction": text}, media,
                                                      user_message=text, infer_task=not explicit)
    task = request["task"]
    if not explicit and task in _GENERIC_EDITS and not set(types) - {"image"}:
        if len(types) < planner._generation_task_media_requirements(task)["image"]:
            raise ConnectionError("choose_image")
        task = "multi_image_edit" if len(types) > 1 else "image_edit"
    if task not in TASKS:
        raise ConnectionError("unsupported_task")
    needs = planner._generation_task_media_requirements(task)
    if any(types.count(kind) < n for kind, n in needs.items()) or len(request["media_refs"]) != len(types):
        raise ConnectionError("choose_media" if needs["video"] or needs["audio"] or set(types) - {"image"} else "choose_image")
    return task
