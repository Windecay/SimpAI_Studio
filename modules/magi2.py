"""Studio's single-clip MAGI-2 workflows, using native Comfy text encoding."""

import re

IMAGE_REQUIRED = "MAGI-2 requires a main image. Use I2V for a first frame or R2V for one reference."

# Keep email addresses intact. Also accept the labels emitted by Prompt Format.
_REFERENCE = re.compile(r"(?<![a-z0-9_.@])(@(?:image|figure|ref|video|audio)|(?:figure|ref|video|audio)_)(\d+)(?![a-z0-9_])", re.I)


def missing_image(method, canvas):
    required = str(method or "").removeprefix("scene_").startswith(("magi2_i2v", "magi2_r2v"))
    return required and (not isinstance(canvas, dict) or canvas.get("image") is None)


def prompt_error(method, prompt):
    reference_mode = method.removeprefix("scene_").startswith("magi2_r2v")
    for tag, index in _REFERENCE.findall(prompt or ""):
        if not reference_mode or tag.lower() not in {"@image", "@figure", "figure_"} or index != "1":
            return "Only MAGI-2 R2V accepts a reference tag. Use @Image1 for the single main image."
    return None


def configure_task(params, method):
    from modules.localization import localized_text

    error = prompt_error(method, params.get("prompt"))
    if error:
        raise ValueError(localized_text(params, error))
    if method.removeprefix("scene_").startswith("magi2_r2v") and params.get("prompt"):
        # The node's word boundary misses tags adjacent to Chinese characters.
        params["prompt"] = _REFERENCE.sub("figure_1", params["prompt"])
    params["magi2_fps"] = 25.0 if str(params.get("switch_option1")).lower() in {"true", "1"} else 12.5
    try:
        steps = int(params.get("steps") or 0)
    except (TypeError, ValueError):
        steps = 0
    params["steps"] = steps if 1 <= steps <= 32 else (6 if method.endswith("_dmd") else 16)
    for key in ("width", "height"):
        side = int(params[key])
        if not 64 <= side <= 2048 or side % 16:
            raise ValueError(localized_text(params, "MAGI-2: width and height must be multiples of 16 from 64 to 2048."))
    if not 0.5 <= float(params.get("video_duration", 5)) <= 30:
        raise ValueError(localized_text(params, "MAGI-2: video duration must be between 0.5 and 30 seconds."))


def bind_inputs(task):
    task.update_mapping_rule("base_model", "MAGI2LoadModel:base_model:model")
    task.update_mapping_rule("magi2_fps", "MAGI2EmptyLatent:MAGI2EmptyLatent:fps")
