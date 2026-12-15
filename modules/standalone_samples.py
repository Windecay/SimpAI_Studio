"""Character sheet and voice jobs belong to a specific cast draft and Studio identity."""
import re

from modules.agent_mcp_client import ConnectionError
from modules.standalone_studio import fingerprint


def _matches(job, jobs, binding, chat):
    return (job.get("sample") and job["model"] == jobs.model and job["binding"] == binding
            and job["chat"] == chat)


def _public(job):
    fields = ("id", "revision", "state", "error", "percent", "sample", "preset", "prompt", "created")
    return {k: job[k] for k in fields if k in job}


def handle(bridge, studio, identity, body):
    from modules.standalone_cast import clean
    jobs, op, chat = bridge.jobs, body["action"], body["chat"]
    if not isinstance(chat, str) or not re.fullmatch(r"[a-zA-Z0-9_:-]{1,80}", chat) or chat.startswith("studio-rp:"):
        raise ValueError("chat")
    binding = fingerprint(studio.client.binding(identity))
    if op == "visual_samples" and jobs.binding != binding and jobs.connect(studio) != binding:
        raise ConnectionError("identity_context_changed")
    if op == "visual_sample_plan":
        kind, group = body["kind"], body["group"]
        if kind not in ("image", "audio") or not isinstance(group, str) or not re.fullmatch(r"[\da-f-]{32,36}", group):
            raise ValueError("sample")
        card = clean(body["card"])
        sample = dict(group=group, kind=kind, card=card)
        if kind == "audio":
            line = body.get("line")
            if not isinstance(line, str) or not 1 <= len(line.strip()) <= 1000 or not card["voice_description"]:
                raise ConnectionError("voice_design_fields_required")
            sample["line"] = instruction = line.strip()
        else:
            from modules.visual_character_image import sheet_prompt
            if not card["appearance"]:
                raise ConnectionError("character_image_prompt_required")
            instruction = sheet_prompt(card)
        request = dict(action="plan", chat=chat, task="text_to_audio" if kind == "audio" else "text_to_image",
                       instruction=instruction, preset=body.get("preset", "") if kind == "image" else "",
                       sources=[], followup="", system_prompt="", control_vector=body.get("control_vector", ""))
        return jobs.action(request, expected_studio=studio, expected_binding=binding, sample=sample)
    with jobs.lock:
        bridge._current(studio)
        if op == "visual_samples":
            return {"items":[_public(j) for j in jobs.items.values() if _matches(j, jobs, binding, chat)]}
        job = jobs.items.get(body["id"])
        if not job or not _matches(job, jobs, binding, chat) or body.get("revision") != job["revision"]:
            raise ConnectionError("job_changed")
        action = body["command"]
        if action not in ("confirm", "stop", "retry", "forget"):
            raise ValueError("command")
        request = dict(action=action, id=job["id"], revision=job["revision"], prompt=job.get("prompt"))
    return jobs.action(request, expected_studio=studio, expected_binding=binding, sample=job["sample"])


def selected(bridge, studio, identity, chat, row):
    """Resolve only completed outputs. The browser cannot supply an asset or a run ID."""
    from modules.standalone_cast import clean
    ids = row.get("samples", [])
    if not isinstance(ids, list) or len(ids) > 2:
        raise ValueError("samples")
    card = clean(row)
    binding = fingerprint(studio.client.binding(identity))
    result = {}
    with bridge.jobs.lock:
        bridge._current(studio)
        for key in ids:
            job = bridge.jobs.items.get(key)
            if (not job or not _matches(job, bridge.jobs, binding, chat) or job["state"] != "done"
                    or len(job["assets"]) != 1 or job["sample"]["group"] != row.get("group")
                    or job["sample"]["card"] != card or job["sample"]["kind"] in result):
                raise ConnectionError("sample_changed")
            result[job["sample"]["kind"]] = job
    return result


def prepare_voice(studio, job):
    sample = job["sample"]
    caps = studio.tool("simpai.tts.capabilities")
    mode = caps.get("modes", {}).get("voice_design")
    if caps.get("engine") != "qwen_tts" or not mode or not mode.get("model_sizes"):
        raise ConnectionError("voice_design_unavailable")
    # Free-form voice design uses the description, never an invented speaker ID.
    # A short, single audition line doesn't need the additional Base cloning model.
    line = sample["line"]
    plan = {"mode":"voice_design", "text":line, "instruct":sample["card"]["voice_description"],
            "parameters":{"model_choice":mode["model_sizes"][0],
                          "lock_timbre_with_first_segment":len(line) > 200 or "\n" in line}}
    checked = preview_voice(studio, plan)
    return dict(plan=plan, preset="Qwen TTS", prompt=sample["line"], preview=fingerprint(checked))


def preview_voice(studio, plan):
    result = studio.tool("simpai.tts.preview", **plan)
    if result.get("status") == "models_missing":
        raise ConnectionError("voice_models_missing")
    if not result.get("ready_to_submit"):
        raise ConnectionError("tts_not_ready")
    if any(result.get(key) != plan[key] for key in ("text", "instruct", "mode")):
        raise ConnectionError("preview_changed")
    return {k: result[k] for k in ("mode", "text", "instruct", "models", "identity_binding")}
