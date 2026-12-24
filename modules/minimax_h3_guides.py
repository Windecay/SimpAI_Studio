"""Studio adapters for the H3 reference workflow's optional image guides."""

import json
import math
import re

from comfy.simpai_h3_guides import GUIDE_SLOTS, IMAGE_SLOTS, normalize_guides, resolve_guides
from modules.minimax_h3_reference_plan import align_frame_count


def parameter_schema(cn):
    title = "时间轴引导图（实验）" if cn else "Timeline image guides (experimental)"
    description = (
        "图片输入的 ref 可填对应的引导图槽位名。引导图不编号；其他参考图按顺序使用 <Picture N>。"
        "引导强度越低约束越弱，0 跳过，1 为原生引导。非线性，整次采样保持不变。"
        if cn else
        "Set an image input's ref to its Guide slot for sparse bindings. Only ordinary references receive "
        "consecutive <Picture N> labels. Lower strength relaxes the constraint; 0 skips, 1 is native. "
        "Strength is non-linear and fixed throughout sampling."
    )
    item = {"type": "object", "additionalProperties": False, "required": ["slot", "position_mode", "position_value"],
            "properties": {"slot": {"type": "string", "enum": list(GUIDE_SLOTS)},
                           "position_mode": {"type": "string", "enum": ["frame", "percent"]},
                           "position_value": {"type": "number", "minimum": 0},
                           "strength": {"type": "number", "minimum": 0, "maximum": 1, "default": 1, "x-step": 0.05}}}
    return {"type": "object", "title": title, "description": description, "required": ["guides"],
            "additionalProperties": False, "properties": {"schema_version": {"type": "integer", "const": 1},
            "guides": {"type": "array", "maxItems": 4, "items": item}}}


def bind_picture_references(plan, params, method):
    spec = document(params.get("h3_guide_spec"))
    if not spec:
        return
    if not supported(method):
        raise ValueError("H3 Guide: this mode does not accept timeline images")
    bindings = [b for b in plan["media_bindings"] if b["slot"] in IMAGE_SLOTS]
    # Explicit slot names let the API bind a tail image without five dummy uploads.
    excluded = guide_slots(spec)
    named = {b["ref"] for b in bindings} & excluded
    ordinary = iter(slot for slot in IMAGE_SLOTS if slot not in named)
    for binding in bindings:
        binding["slot"] = binding["ref"] if binding["ref"] in named else next(ordinary)
    by_slot = {b["slot"]: b for b in bindings}
    refs = [by_slot[slot] for slot in IMAGE_SLOTS if slot in by_slot and slot not in excluded]
    plan["picture_references"] = [dict(item, label=f"<Picture {i}>") for i, item in enumerate(refs, 1)]
    params["h3_guide_spec"] = spec


def preview_timeline(plan, node, sources):
    params = node["params"]
    durations = {slot: source["asset"].get("duration") for slot, source in sources.items()}
    count = _timeline_length(params, node["runtime"]["task_method"], durations)
    resolved = resolve_guides(params["h3_guide_spec"], count, {b["slot"] for b in plan["media_bindings"]})
    plan["h3_guides"] = [dict(slot=g["slot"], frame_index=g["frame_index"], strength=g["strength"],
                              enabled=g["strength"] > 0) for g in resolved]
    plan["h3_frame_count"] = count


def validate_picture_labels(plan, prompt, validation):
    if "picture_references" not in plan:
        return
    count = len(plan["picture_references"])
    if any(not 1 <= int(n) <= count for n in re.findall(r"<Picture\s+(\d+)>", prompt, re.I)):
        validation["state"] = "block"
        validation["checks"].append({"level": "block", "code": "h3_picture_reference",
                                     "message": f"Only {count} numbered pictures remain. Guides have no Picture label.",
                                     "suggestion": "Use the labels in plan.picture_references."})


def supported(method):
    return str(method or "").removeprefix("scene_") in {
        "minimax_h3_r2v_cn", "minimax_h3_r2v_2_pass_cn",
        "minimax_h3_r2c_cn", "minimax_h3_r2c_2_pass_cn",
        "minimax_h3_transition_r2v_cn", "minimax_h3_loop_r2v_cn",
    }


def source_slots(method):
    if "h3_loop_" in method:
        return ("scene_video",)
    if "h3_transition_" in method:
        return ("scene_video", "scene_reference_video")
    return ()


def frame_count(duration, method="", overlap=0.75, source_durations=None):
    frames = max(1, round(float(duration) * 24))
    if "h3_r2c_" in method:
        # ContinuationOutput removes the leading context and trims grid padding.
        return frames
    slots = source_slots(method)
    if slots:
        overlap_frames = max(2, round(float(overlap) * 24))
        for slot in slots:
            seconds = (source_durations or {}).get(slot)
            available = round(seconds * 24) if isinstance(seconds, (int, float)) and math.isfinite(seconds) and seconds > 0 else None
            if len(slots) == 1:
                # LoopSource leaves the two original neighbours at the cut.
                limit = max(1, (available - 2) // 2) if available is not None else overlap_frames
                frames += 2 * min(overlap_frames, limit)
            else:
                frames += min(overlap_frames, max(1, available)) if available is not None else overlap_frames
    return align_frame_count(frames)


def _timeline_length(params, method, source_durations):
    return frame_count(params.get("scene_video_duration") or 5, method,
                       params.get("scene_var_number5") or .75, source_durations)


def guide_slots(spec):
    return {item["slot"] for item in normalize_guides(spec)}


def document(spec):
    guides = normalize_guides(spec)
    return {"schema_version": 1, "guides": guides} if guides else None


def bind(backend, spec, available_slots, source_durations=None):
    backend.pop("h3_guide_spec", None)
    spec = document(spec)
    if not spec:
        return
    method = backend["task_method"]
    if not supported(method):
        raise ValueError(f"H3 Guide: unsupported workflow {method}")
    count = _timeline_length(backend, method, source_durations)
    resolve_guides(spec, count, available_slots)
    backend["h3_guide_spec"] = spec


def configure_workflow(prompt, spec, method):
    spec = document(spec)
    if not spec:
        return
    if not supported(method):
        raise ValueError(f"H3 Guide: unsupported workflow {method}")
    encoded = json.dumps(spec, separators=(",", ":"))
    applied = 0
    for node in prompt.values():
        kind = node.get("class_type")
        if kind not in ("SimpAIMiniMaxH3AdaptiveReference", "MiniMaxH3ReferenceToVideo", "SimpAIH3TransitionConditioning"):
            continue
        inputs = node["inputs"]
        if any(f"ref_images.ref_image_{i}" not in inputs for i in range(5, 9)):
            raise ValueError("H3 Guide: workflow is missing the tail image slots")
        if kind == "MiniMaxH3ReferenceToVideo":
            # The high resolution pass uses native match sizing via the same wrapper.
            node["class_type"] = "SimpAIMiniMaxH3AdaptiveReference"
            inputs.setdefault("reference_token_budget", 0)
            inputs.setdefault("max_image_long_edge", 2048)
        if "h3_r2c_" in method:
            inputs["continuation_frames"] = frame_count(prompt["1"]["inputs"]["video_duration"], method)
        inputs["h3_guide_spec"] = encoded
        applied += 1
    if applied != (2 if "_2_pass_" in method else 1):
        raise ValueError("H3 Guide: unexpected number of reference conditioning nodes")
