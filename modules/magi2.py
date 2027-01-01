"""Studio's single-clip MAGI-2 workflows, using native Comfy text encoding."""

import re

IMAGE_REQUIRED = "MAGI-2 I2V requires a first frame."
REFERENCE_REQUIRED = "MAGI-2 Omni Reference requires at least one image, video or audio clip."
INVALID_REFERENCE = "MAGI-2 Omni Reference accepts @Image1-9, @Video1-3 and @Audio1-3."
EMPTY_REFERENCE = "MAGI-2: the prompt refers to an empty reference slot."
REFERENCE_FORMAT = "@ImageN, @VideoN, @AudioN"
IMAGE_KEYS = ("i2i_inpaint_image", *(f"i2i_ip_image{i}" for i in range(1, 9)))
VIDEO_KEYS = ("video", "reference_video", "reference_video2")
AUDIO_KEYS = ("audio", "audio2", "audio3")
SLOTS = {
    "figure": ("scene_canvas_image", *(f"scene_input_image{i}" for i in range(1, 9))),
    "video": tuple("scene_" + k for k in VIDEO_KEYS),
    "audio": tuple("scene_" + k for k in AUDIO_KEYS),
}

# Keep email addresses intact. Also accept the labels emitted by Prompt Format.
REFERENCE_PATTERN = r"(?<![a-z0-9_.@])(?:@(?:image|figure|ref|video|audio)|(?:figure|ref|video|audio)_)\d+(?![a-z0-9_])"
_REFERENCE = re.compile(REFERENCE_PATTERN, re.I)


def has_canvas_image(canvas):
    return isinstance(canvas, dict) and canvas.get("image") is not None


def missing_image(method, canvas):
    return str(method or "").removeprefix("scene_").startswith("magi2_i2v") and not has_canvas_image(canvas)


def is_r2v(method):
    return str(method or "").removeprefix("scene_").startswith("magi2_r2v")


def _reference_map(slots):
    # Studio numbers fixed sockets. MAGI numbers only occupied sockets per modality.
    mapping = {}
    for kind, keys in SLOTS.items():
        count = 0
        for index, key in enumerate(keys, 1):
            if slots is None or key in slots:
                count += 1
                mapping[kind, str(index)] = f"{kind}_{count}"
    total = len(mapping)
    mapping.update({("ref", str(i)): f"ref_{i}" for i in range(1, total + 1)})
    return mapping


def _reference_key(match):
    tag, number = re.fullmatch(r"@?([a-z]+)_?(\d+)", match[0].lower()).groups()
    return ("figure" if tag == "image" else tag, number)


def prompt_error(method, prompt, slots=None):
    if not is_r2v(method):
        return "Only MAGI-2 Omni Reference accepts reference tags." if _REFERENCE.search(prompt or "") else None
    supported = _reference_map(None)
    available = _reference_map(slots)
    if not available:
        return REFERENCE_REQUIRED
    for match in _REFERENCE.finditer(prompt or ""):
        key = _reference_key(match)
        if key not in supported:
            return INVALID_REFERENCE
        if key not in available:
            return EMPTY_REFERENCE
    return None


def media_path(value):
    if isinstance(value, dict):
        value = value.get("path") or value.get("name")
    path = str(value or "").strip()
    return "" if path.lower() in {"none", "null"} else path


def configure_task(params, method, input_images=None):
    from modules.localization import localized_text

    slots = None
    if is_r2v(method) and input_images is not None:
        slots = {slot for key, slot in zip(IMAGE_KEYS, SLOTS["figure"]) if input_images.exists(key)}
        for key in VIDEO_KEYS + AUDIO_KEYS:
            path = media_path(params.get(key))
            if path:
                params[key] = path
                slots.add("scene_" + key)
            else:
                params.pop(key, None)
    error = prompt_error(method, params.get("prompt"), slots)
    if error:
        raise ValueError(localized_text(params, error))
    if is_r2v(method) and params.get("prompt"):
        # The node's word boundary misses tags adjacent to Chinese characters.
        mapping = _reference_map(slots)
        params["prompt"] = _REFERENCE.sub(lambda m: mapping[_reference_key(m)], params["prompt"])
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


def bind_inputs(task, method):
    task.update_mapping_rule("base_model", "MAGI2LoadModel:base_model:model")
    task.update_mapping_rule("magi2_fps", "MAGI2EmptyLatent:MAGI2EmptyLatent:fps")
    if is_r2v(method):
        for kind, keys in (("video", VIDEO_KEYS), ("audio", AUDIO_KEYS)):
            for i, key in enumerate(keys, 1):
                task.update_mapping_rule(key, f"MAGI2StudioReferences:MAGI2StudioReferences:{kind}_{i}")
