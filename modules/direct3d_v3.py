"""Apply Studio's Direct3D-V3 controls to the preset graph."""

from typing import NamedTuple


class SamplingSettings(NamedTuple):
    coarse_steps: int
    refine_512_steps: int
    refine_1024_steps: int
    coarse_cfg: float
    refine_cfg: float
    target_kfaces: int

    @property
    def total_steps(self):
        return self.coarse_steps + self.refine_512_steps + self.refine_1024_steps


def sampling_settings(params):
    """Use preset defaults for missing or stale values from previously hidden controls."""
    def number(key, default, minimum, maximum):
        value = params.get(key)
        if isinstance(value, bool):
            return default
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return value if minimum <= value <= maximum else default

    return SamplingSettings(
        int(round(number("var_number2", 30, 5, 60))),
        int(round(number("var_number3", 15, 5, 60))),
        int(round(number("var_number4", 15, 5, 60))),
        round(number("var_number5", 5.0, 1.0, 10.0), 1),
        round(number("var_number6", 4.0, 1.0, 10.0), 1),
        int(round(number("var_number7", 1000, 10, 5000))),
    )


def prepare_sampling_settings(params):
    settings = sampling_settings(params)
    # Keep SceneInput values valid too, since the generic mapper fills them in.
    params.update({f"var_number{index}": value for index, value in enumerate(settings, 2)})
    return settings


def apply_sampling_settings(prompt, params):
    if not prompt:
        return prompt
    settings = sampling_settings(params)
    # Node IDs belong to scene_direct3d_v3_api.json; refine CFG is time-gated
    # on the model, while the sampler itself continues to use CFG 1.
    updates = {
        "12": {"steps": settings.coarse_steps, "end_at_step": settings.coarse_steps, "cfg": settings.coarse_cfg},
        "18": {"cfg": settings.refine_cfg},
        "19": {"steps": settings.refine_512_steps, "end_at_step": settings.refine_512_steps},
        "22": {"cfg": settings.refine_cfg},
        "23": {"steps": settings.refine_1024_steps, "end_at_step": settings.refine_1024_steps},
        "25": {"target_face_count": settings.target_kfaces * 1000},
    }
    return {
        key: {**node, "inputs": {**node["inputs"], **updates[key]}} if key in updates else node
        for key, node in prompt.items()
    }

# Studio maps the five numbered uploads to these SceneInput fields and ports.
VIEWS = (
    ("left", "ip_image", 2),
    ("right", "ip_image1", 3),
    ("back", "ip_image2", 27),
    ("top", "ip_image3", 28),
    ("bottom", "ip_image4", 33),
)


def apply_view_inputs(prompt, conditioning_type="Direct3DV3Conditioning"):
    if not prompt:
        return prompt

    def find_node(class_type):
        return next((
            key for key, node in prompt.items()
            if isinstance(node, dict) and node.get("class_type") == class_type
        ), None)

    scene_id = find_node("SceneInput")
    conditioning_id = find_node(conditioning_type)
    if scene_id is None or conditioning_id is None:
        return prompt

    scene = prompt[scene_id]["inputs"]
    conditioning = prompt[conditioning_id]
    inputs = dict(conditioning["inputs"])
    front_mask = inputs.get("front_mask")
    mask_source = prompt.get(front_mask[0], {}) if isinstance(front_mask, list) and front_mask else {}
    background = mask_source.get("inputs", {}).get("bg_removal_model")
    branches = {}
    for direction, field, port in VIEWS:
        filename = scene.get(field)
        image_key = f"{direction}_image"
        if not isinstance(filename, str) or filename.strip().casefold() in ("", "none") or image_key in inputs:
            continue
        image_id = f"direct3d_view_{direction}"
        branches[image_id] = {
            "class_type": "LoadInputImage",
            "inputs": {"image_name": [scene_id, port], "image": "None"},
        }
        inputs[image_key] = [image_id, 0]
        if background is not None:
            mask_id = f"{image_id}_mask"
            branches[mask_id] = {
                "class_type": "RemoveBackground",
                "inputs": {"bg_removal_model": background, "image": [image_id, 0]},
            }
            inputs[f"{direction}_mask"] = [mask_id, 0]
    if not branches:
        return prompt
    return {**prompt, **branches, conditioning_id: {**conditioning, "inputs": inputs}}
