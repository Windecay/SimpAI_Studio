"""Resolve chat-scoped references; neither models nor browsers can supply storage IDs."""
import re

from modules import vlm_creative_planner as planner, vlm_tool_runtime as tools
from modules.agent_mcp_client import ConnectionError


TASKS = ("text_to_image", "text_to_video", "image_edit", "multi_image_edit", "image_object_transfer",
         "image_to_video", "multi_image_to_video")
PREVIOUS = re.compile(r"(?:上|前)一?[张幅]|(?:上次|刚才|刚生成|上一轮|这张|那张).{0,8}(?:图|照片|结果|画)|"
                      r"\b(?:last|previous|this|that) (?:image|photo|picture|result)\b", re.I)


def catalog(jobs, chat):
    with jobs.lock:
        done = sorted((job for job in jobs.items.values() if job["chat"] == chat and job["state"] == "done"
                       and not job.get("sample")),
                      key=lambda job: job["created"])
        candidates = {}
        rows = []
        for job in done[-12:]:
            for index, asset in enumerate(job.get("assets", [])):
                if asset["mime"].startswith("image/"):
                    ref = f"chat-image:{job['id']}:{index}"
                    rows.append(dict(ref=ref, name=f"Output {index + 1}", message=job["instruction"], origin="generated"))
                    candidates[ref] = dict(job=job["id"], index=index)
    return tools.normalize_image_context_catalog(rows), candidates


def select(jobs, chat, text, sources, refs=None):
    if planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(text):
        return []
    if sources:
        return sources
    rows, choices = catalog(jobs, chat)
    if not rows:
        if refs:
            raise ConnectionError("asset_unavailable")
        return []
    if refs:
        selected = tools.select_image_context(dict(allowed_refs=[row["ref"] for row in rows], selected_refs=refs), {})
        if selected["rejected_count"] or len(selected["image_refs"]) != len(refs):
            raise ConnectionError("asset_unavailable")
        return [choices[ref] for ref in selected["image_refs"]]
    if PREVIOUS.search(text) or planner.CREATIVE_EDIT_INTENT_RE.search(text):
        latest = choices[rows[-1]["ref"]]
        if sum(choice["job"] == latest["job"] for choice in choices.values()) != 1:
            raise ConnectionError("choose_image")
        return [latest]
    return []


def _owners(jobs):
    return (jobs, *(getattr(jobs, "media_peers", ()) or (jobs.peer,)))


def previous_for_vision(jobs, chat, text):
    if not PREVIOUS.search(text) or planner.CREATIVE_REFERENCE_OPT_OUT_RE.search(text):
        return []
    latest = None
    for owner in _owners(jobs):
        if owner:
            with owner.lock:
                for job in owner.items.values():
                    if (job["chat"] == chat and job["state"] == "done" and not job.get("sample")
                            and (not latest or job["created"] > latest["created"])):
                        latest = job
    if not latest:
        return []
    choices = [dict(job=latest["id"], index=i) for i, item in enumerate(latest.get("assets", []))
               if item["mime"].startswith("image/")]
    if len(choices) > 1:
        raise ConnectionError("choose_image")
    return choices


def validate(sources):
    from modules.standalone_agent import checked_messages
    if not isinstance(sources, list) or len(sources) > 4:
        raise ValueError("sources")
    for item in sources:
        if not isinstance(item, dict):
            raise ValueError("source")
        if set(item) == {"url"}:
            checked_messages([{"role": "user", "content": [{"type": "image_url", "image_url": item}]}], True)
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
            if asset["mime"].startswith("image/"):
                return studio, asset
    raise ConnectionError("asset_unavailable")


def image_url(studio, asset):
    from modules.standalone_jobs import samples, webp
    return webp(next(samples(studio, asset)), 1600)


def materialize(jobs, studio, job):
    inputs = []
    for i, source in enumerate(job["sources"], 1):
        if "url" in source:
            asset_id = studio.upload(source["url"])
        else:
            origin, asset = resolve(jobs, job["chat"], source)
            asset_id = (asset["asset_id"] if origin is studio and not jobs.direct
                        else studio.upload(image_url(origin, asset)))
        inputs.append(dict(ref=f"input_{i}", type="image", asset_id=asset_id))
    return inputs


def task_for(text, task, count, *, explicit=False):
    media = [dict(ref=f"input_{i+1}", type="image") for i in range(count)]
    if task and task not in TASKS:
        raise ValueError("task")
    request = planner.normalize_creative_task_request({"task": task, "instruction": text}, media,
                                                      user_message=text, infer_task=not explicit)
    task = request["task"]
    if task not in TASKS:
        raise ConnectionError("unsupported_task")
    if count < planner._generation_task_media_requirements(task)["image"] or len(request["media_refs"]) != count:
        raise ConnectionError("choose_image")
    return task
