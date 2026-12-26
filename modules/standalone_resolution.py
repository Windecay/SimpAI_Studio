"""Resolution choices for reviewed Studio cards. MP is decimal, per frame for video."""
import math
import re

from modules import vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError


RATIOS = ("1:1", "3:2", "2:3", "4:3", "3:4", "5:4", "4:5", "16:9", "9:16", "7:4", "4:7", "21:9", "9:21")
_MP = re.compile(r"(?<![\d.])(-?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:mp(?:ix(?:els?)?)?(?![a-z0-9])|百万像素)", re.I)
_RATIO = re.compile(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{1,2})(?!\d)")


def policy(plan, spec):
    """Quick picks are UI budgets, not a promise that the host has enough memory."""
    task = plan["task"]
    if (task not in planner.IMAGE_GENERATION_TASKS | planner.VIDEO_GENERATION_TASKS
            or plan.get("preset_id") == "GeneralAPIImage"
            or spec.get("task_method") in ("cloud_image_generate", "scene_cloud_image_generate")):
        return
    defaults = spec.get("resolution_defaults") or {}
    control = defaults.get("resolution_control") or defaults.get("profile") or {}
    if not isinstance(control, dict):
        control = {}
    theme = spec.get("theme") or plan.get("theme", "")
    if isinstance(control.get(theme), dict):
        control = control[theme]
    if control.get("interactive") is False or control.get("mode") in ("disabled", "fixed"):
        return
    video = task in planner.VIDEO_GENERATION_TASKS
    target = (spec.get("prompt_guidance") or {}).get("target") or {}
    h3 = target.get("key") in ("minimax_h3", "ph3_image") or bool(re.search(
        r"(?:minimax[_ .-]*|p[_ .-]*)?h3(?:[_ .(-]|$)", plan["preset_id"], re.I))
    step = control.get("quantize") or defaults.get("quantize") or defaults.get("default_resolution_quantize_step")
    if type(step) is not int or step not in (1, 8, 16, 32, 64):
        step = 32 if h3 else 16
    base = [control.get("base_" + key) or defaults.get(key) for key in ("width", "height")]
    default_size = re.fullmatch(r"(\d{2,5})\s*[*x×]\s*(\d{2,5})", str(defaults.get("default_aspect_ratio", "")))
    if not all(base) and default_size:
        base = list(map(int, default_size.groups()))
    preset_area = bool(all(base) or h3)
    if not all(type(v) is int and 32 <= v <= 16384 for v in base):
        base = [864, 480] if video else [2048, 2048] if h3 else [1024, 1024]
    if video:
        choices = [.25, .41, .6, .92, 1.31, 2.07]
    elif h3:
        choices = [1, 2, 4, 6, 8, 12, 16, 20, 24, 32]
    else:
        choices = [.5, .75, 1, 1.5, 2, 3, 4, 6, 8]
    area = base[0]*base[1]/1_000_000
    maximum = choices[-1] if video else max(choices[-1], area)
    limit = None
    for field, factor in (("max_mp", 1_000_000), ("max_pixels", 1)):
        cap = control.get(field, defaults.get(field))
        if type(cap) in (int, float) and 0 < cap < 2**53:
            limit = min(limit or math.inf, int(cap*factor))
            maximum = min(maximum, limit/1_000_000)
    choices = [v for v in choices if v <= maximum]
    if not choices and maximum >= .01:
        choices = [maximum]
    return dict(video=video, step=step, base=base, ratios=list(RATIOS), choices=choices, maximum=maximum,
                limit=limit, preset_area=preset_area)


def dimensions(profile, ratio, mp):
    if (not isinstance(ratio, str) or ratio not in profile["ratios"] or type(mp) not in (int, float)
            or not .01 <= mp <= profile["maximum"]):
        raise ConnectionError("invalid_resolution")
    a, b = map(int, ratio.split(":"))
    step = profile["step"]
    scale = math.sqrt(mp*1_000_000/(a*b))
    width, height = [max(32, step, math.floor(n*scale/step + .5)*step) for n in (a, b)]
    if profile.get("limit") and width*height > profile["limit"]:
        width, height = [max(32, step, math.floor(n*scale/step)*step) for n in (a, b)]
        if width*height > profile["limit"]:
            raise ConnectionError("invalid_resolution")
    if max(width, height) > 16384:
        raise ConnectionError("invalid_resolution")
    return {"width":width, "height":height}


def apply(plan, profile, choice):
    if not profile or not isinstance(choice, dict) or set(choice) != {"ratio", "mp"}:
        raise ConnectionError("invalid_resolution")
    size = dimensions(profile, **choice)
    output = plan.setdefault("output", {})
    output.pop("aspect_ratio", None)
    output.update(size)


def from_instruction(plan, profile):
    output = plan.get("output", {})
    if not profile or output.get("width") or output.get("height"):
        return
    text = plan.get("instruction", "")
    budgets = {float(m[1]) for m in _MP.finditer(text)}
    if len(budgets) > 1:
        raise ConnectionError("invalid_resolution")
    ratio = output.get("aspect_ratio")
    for match_ratio in _RATIO.finditer(text):
        candidate = f"{match_ratio.group(1)}:{match_ratio.group(2)}"
        before = text[max(0, match_ratio.start() - 4):match_ratio.start()]
        after = text[match_ratio.end():match_ratio.end() + 3]
        if candidate in RATIOS and not re.search(r"(?:时间|时)\s*$", before) and not re.match(r"^\s*分", after):
            ratio = candidate
            break
    if not budgets and (not ratio or (not profile["video"] and ratio == output.get("aspect_ratio")
                                    and ratio not in ("7:4","4:7")
                                    and not profile["preset_area"])):
        return
    w, h = profile["base"]
    if not ratio or ratio == "auto":
        ratio = min(RATIOS, key=lambda item: abs(math.log((int(item.split(":")[0])/int(item.split(":")[1]))/(w/h))))
    choice = dict(ratio=ratio, mp=budgets.pop() if budgets else min(profile["maximum"], w*h/1_000_000))
    apply(plan, profile, choice)
    return choice


def card_fields(preview, *, task=""):
    """Only normalized display fields, never paths, credentials or the entire parameter map."""
    values = preview.get("parameter_values") or {}
    fields = {k: values[k] for k, value in values.items()
              if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", str(k))
              and not (task in planner.VIDEO_GENERATION_TASKS
                       and k == "sharpness")
              and (type(value) in (int, float) or (isinstance(value, str)
                  and re.fullmatch(r"[\w .+-]{1,64}", value)))}
    canvas = {k:v for k,v in (preview.get("resolution") or {}).items()
              if k in ("width", "height", "quantize", "multiplier") and type(v) in (int, float)}
    if canvas.get("width") and canvas.get("height"):
        step = canvas.get("quantize")
        if step in (1, 8, 16, 32, 64):
            factor = max(1, min(2, canvas.get("multiplier", 1)))
            for k in ("width", "height"):
                canvas[k] = max(step, round(canvas[k]*factor/step)*step)
    saved = {k:v for k,v in (preview.get("profile_output") or {}).items()
             if k in ("seed","count") and type(v) is int}
    return dict(parameters=fields, models=preview.get("selected_models", []),
                **({"base_model": preview["base_model"]} if preview.get("base_model") else {}),
                resolution=canvas, profile_output=saved)
