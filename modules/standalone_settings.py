"""Sparse edits shared by Studio task cards and short chat follow-ups."""
import math
import re

from modules import vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError
from modules.constants import MAX_SEED


NUMBERS = ("scene_video_duration", "scene_video_fps", "overwrite_step", "guidance_scale", "denoise", "sharpness")
CHOICES = ("sampler_name", "scheduler_name")


def controls(plan, spec):
    """Only expose supported, editable controls. The Studio preview is authoritative."""
    video = plan["task"] in planner.VIDEO_GENERATION_TASKS
    if (not video and plan["task"] not in planner.IMAGE_GENERATION_TASKS
            or plan.get("preset_id") == "GeneralAPIImage"
            or spec.get("task_method") in ("cloud_image_generate", "scene_cloud_image_generate")):
        return {}
    fields = spec.get("parameter_schema", {}).get("properties", {})
    result = {}
    for name in (*NUMBERS, *CHOICES):
        if name == "sharpness" and (video or plan.get("preset_id", "").casefold().startswith("minimax-h3(")):
            continue
        field = fields.get(name) or {}
        if field.get("readOnly") or (not video and name.startswith("scene_video_")):
            continue
        if name in CHOICES:
            values = [v for v in field.get("enum", []) if isinstance(v, str) and re.fullmatch(r"[\w .+-]{1,64}", v)]
            if len(values) > 1:
                result[name] = {"choices": values, "default": field.get("default")}
        elif field.get("type") in ("number", "integer"):
            bounds = {**field, **(field.get("anyOf") or [{}])[0]}
            result[name] = {k:bounds[k] for k in ("minimum", "maximum", "default")
                            if type(bounds.get(k)) in (int, float)}
            result[name]["step"] = bounds.get("x-step") or bounds.get("multipleOf") or (
                1 if field.get("type") == "integer" else "any")
    # Preset-specific advanced controls (for example H3 Outpaint's
    # scene_var_number7..10) are declared by the live preset schema. Keep them
    # editable instead of silently dropping every field outside the historical
    # common-control whitelist.
    common = set((*NUMBERS, *CHOICES, "seed", "count"))
    for item in spec.get("parameters", []):
        key = item.get("id")
        if not isinstance(key, str) or key in common or key not in fields:
            continue
        if video and key == "sharpness":
            continue
        field = fields.get(key) or {}
        if field.get("readOnly") or item.get("interactive") is False:
            continue
        if field.get("type") == "string":
            values = [v for v in field.get("enum", []) if isinstance(v, str) and re.fullmatch(r"[\w .+-]{1,64}", v)]
            if len(values) > 1:
                result[key] = {"choices": values, "default": field.get("default"),
                               "label": field.get("title", key)}
        elif field.get("type") in ("number", "integer"):
            bounds = {**field, **(field.get("anyOf") or [{}])[0]}
            result[key] = {k: bounds[k] for k in ("minimum", "maximum", "default")
                           if type(bounds.get(k)) in (int, float)}
            result[key]["step"] = bounds.get("x-step") or bounds.get("multipleOf") or (
                1 if field.get("type") == "integer" else "any")
            result[key]["label"] = field.get("title", key)
    for key, value in list(result.items()):
        if isinstance(value, dict):
            value.setdefault("label", fields.get(key, {}).get("title", key))
    result["seed"] = dict(minimum=-1, maximum=MAX_SEED, step=1, default=-1)
    if not video:
        result["count"] = dict(minimum=1, maximum=4, step=1, default=1)
    return result


def apply(plan, fields, changes):
    if not isinstance(changes, dict) or changes.keys() - fields.keys():
        raise ConnectionError("invalid_parameter")
    for key, value in changes.items():
        field = fields[key]
        if key in CHOICES:
            if not isinstance(value, str):
                raise ConnectionError("invalid_parameter")
            value = next((v for v in field["choices"] if v.casefold() == value.casefold()), None)
            if value is None:
                raise ConnectionError("invalid_parameter")
        elif (type(value) not in (int, float) or not math.isfinite(value)
              or (key in ("seed", "count") and type(value) is not int)
              or value != field.get("default") and not field.get("minimum", -math.inf) <= value <= field.get("maximum", math.inf)):
            raise ConnectionError("invalid_parameter")
        plan.setdefault("output" if key in ("seed", "count") else "parameters", {})[key] = value


_SET = r"(?:设置为?|设为?|改成|改到|改为?|换为|换成?|调整为?|调到|调成|调为|使用|用|为|[:：=]|to\b|is\b)?"
_PREFACE = r"(?:请|麻烦|帮我|再|把|将|这个|这张|视频|图片|的|调整|修改|设置|改成|换成|改为|调到|改到|please\b|set\b|change\b|the\b|\s)*"
_KEYS = {
    "sampler_name": r"采样器|采样方法|sampler(?:_name)?",
    "scheduler_name": r"调度器|调度算法|scheduler(?:_name)?",
    "scene_video_duration": r"时长|长度|duration",
    "scene_video_fps": r"帧率|fps",
    "overwrite_step": r"(?:采样)?步数|steps?",
    "guidance_scale": r"引导系数|引导强度|提示词相关性|cfg(?:[ _]scale)?",
    "sharpness": r"锐度|sharpness",
    "denoise": r"降噪(?:强度)?|denoise",
    "seed": r"种子(?:值)?|seed",
    "count": r"张数|数量|count",
}
_FIELD = re.compile("|".join(rf"(?P<{key}>{label})" for key, label in _KEYS.items()), re.I)
_ASSIGN = re.compile(rf"\s*{_SET}\s*", re.I)
_NUMBER = re.compile(r"-?(?:\d+(?:\.\d+)?|\.\d+)")
_NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_+.-]{0,63}")
_UNIT = r"(?:秒钟?|s(?:ec(?:onds?)?)?)"
_SIZE = re.compile(rf"(?:(?:画面比例|比例|分辨率|尺寸|目标像素|aspect ratio|resolution|size)\s*{_SET}\s*)?"
                   r"(?:(?P<ratio>\d{1,2}\s*[:：]\s*\d{1,2}|横屏|竖屏|竖版|横版|正方形)|"
                   r"(?P<mp>\d+(?:\.\d+)?|\.\d+)\s*(?:mp(?:/帧)?|百万像素)|"
                   r"(?P<w>\d{3,5})\s*[x×*]\s*(?P<h>\d{3,5}))", re.I)
_PREFIX = re.compile(_PREFACE, re.I)
_JOIN = re.compile(r"[\s，,、;；]*(?:(?:然后|同时|以及|并且|并|和|and\b)\s*)?", re.I)


def named_choices(text):
    pattern = rf"(?<![a-z])(?P<label>采样器|调度器|sampler|scheduler)\s*{_SET}\s*({_NAME.pattern})"
    result = {}
    for label, value in re.findall(pattern, text, re.I):
        key = "sampler_name" if label.lower() in ("采样器", "sampler") else "scheduler_name"
        if key in result and result[key] != value:
            raise ConnectionError("invalid_parameter")
        result[key] = value
    return result


def parse(text):
    """Require a settings-only turn, so questions and new creative briefs stay in chat."""
    text = text.strip().rstrip("。！! ").removesuffix("吧")
    if not text or len(text) > 240:
        return
    patch, size = {}, {}
    pos = 0
    while pos < len(text):
        pos = _PREFIX.match(text, pos).end()
        field = _FIELD.match(text, pos)
        if field:
            key = field.lastgroup
            start = _ASSIGN.match(text, field.end()).end()
            value = (_NAME if key in CHOICES else _NUMBER).match(text, start)
            if not value:
                return
            pos = value.end()
            if key == "scene_video_duration":
                pos += len(re.match(rf"\s*{_UNIT}?", text[pos:], re.I)[0])
            elif key == "scene_video_fps":
                pos += len(re.match(r"\s*(?:fps|帧)?", text[pos:], re.I)[0])
            patch[key] = value[0] if key in CHOICES else float(value[0]) if "." in value[0] else int(value[0])
        elif match := _SIZE.match(text, pos):
            pos = match.end()
            if match["ratio"]:
                ratio = re.sub(r"\s", "", match["ratio"]).replace("：", ":")
                size["ratio"] = {"横屏":"16:9", "横版":"16:9", "竖屏":"9:16", "竖版":"9:16", "正方形":"1:1"}.get(ratio, ratio)
            elif match["mp"]:
                size["mp"] = float(match["mp"])
            else:
                size.update(width=int(match["w"]), height=int(match["h"]))
        elif match := re.match(rf"(\d+(?:\.\d+)?)\s*({_UNIT}|fps|步|张)", text[pos:], re.I):
            unit = match[2].lower()
            patch[{"步":"overwrite_step", "张":"count", "fps":"scene_video_fps"}.get(unit, "scene_video_duration")] = (
                float(match[1]) if "." in match[1] else int(match[1]))
            pos += match.end()
        else:
            return
        pos = _JOIN.match(text, pos).end()
    return patch, size


def size_choice(job, size):
    profile = job.get("resolution_policy")
    if not profile:
        raise ConnectionError("invalid_resolution")
    if "width" in size:
        if set(size) != {"width", "height"}:
            raise ConnectionError("invalid_resolution")
        return size
    previous = job.get("size_choice") or {}
    canvas = job.get("card_fields", {}).get("resolution") or job["plan"].get("output", {})
    w, h = (canvas.get("width"), canvas.get("height")) if canvas.get("width") else profile["base"]
    ratio = previous.get("ratio") or canvas.get("aspect_ratio")
    if ratio not in profile["ratios"]:
        ratio = min(profile["ratios"], key=lambda r: abs(math.log((int(r.split(":")[0])/int(r.split(":")[1]))/(w/h))))
    return {"ratio": ratio, "mp": previous.get("mp", min(profile["maximum"], w*h/1_000_000)), **size}


_SHOT = re.compile(r"(\[Shot\s+\d+\]\s*[(（]\s*)(\d+(?:\.\d+)?)(\s*[s秒]?\s*[-–—~至]\s*)"
                   r"(\d+(?:\.\d+)?)(\s*[s秒]?\s*[)）])", re.I)


def retime(prompt, duration):
    """Scale only a contiguous, zero-based set of explicit shot headings, never dialogue."""
    if not duration or duration <= 0:
        return prompt
    shots = list(_SHOT.finditer(prompt))
    if not shots or len(shots) != len(re.findall(r"\[Shot\s+\d+\]", prompt, re.I)):
        return prompt
    end = 0
    for shot in shots:
        if float(shot[2]) != end or float(shot[4]) <= end:
            return prompt
        end = float(shot[4])
    if end == duration:
        return prompt
    def scale(s):
        return f"{float(s)*duration/end:.3f}".rstrip("0").rstrip(".")
    return _SHOT.sub(lambda m: m[1] + scale(m[2]) + m[3] + scale(m[4]) + m[5], prompt)
