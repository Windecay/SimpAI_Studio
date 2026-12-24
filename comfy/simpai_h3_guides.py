"""Image Guide document shared by Studio and the standalone H3 nodes."""

import json
import math


IMAGE_SLOTS = ("scene_canvas_image", *(f"scene_input_image{i}" for i in range(1, 9)))
GUIDE_SLOTS = IMAGE_SLOTS[5:]


def _number(value, field):
    if type(value) not in (int, float) or not -1e308 <= value <= 1e308 or not math.isfinite(value):
        raise ValueError(f"H3 Guide: {field} must be a finite number")
    return value


def normalize_guides(spec):
    if spec is None or spec == "":
        return []
    if isinstance(spec, str):
        spec = json.loads(spec)
    if not isinstance(spec, dict) or type(spec.get("schema_version", 1)) is not int or spec.get("schema_version", 1) != 1:
        raise ValueError("H3 Guide: expected schema_version 1")
    if set(spec) - {"schema_version", "guides"} or not isinstance(spec.get("guides"), list) or len(spec["guides"]) > len(GUIDE_SLOTS):
        raise ValueError("H3 Guide: expected a list of up to four guides")
    guides = {}
    for raw in spec["guides"]:
        slot = raw.get("slot") if isinstance(raw, dict) else None
        if slot not in GUIDE_SLOTS or slot in guides:
            raise ValueError(f"H3 Guide: invalid or duplicate image slot {slot}")
        if set(raw) - {"slot", "position_mode", "position_value", "strength"}:
            raise ValueError(f"H3 Guide: unknown field for {slot}")
        mode = raw.get("position_mode")
        value = _number(raw.get("position_value"), f"{slot} position")
        if mode == "frame":
            if value < 0 or int(value) != value:
                raise ValueError(f"H3 Guide: {slot} needs a non-negative integer frame")
            value = int(value)
        elif mode != "percent" or not 0 <= value <= 100:
            raise ValueError(f"H3 Guide: {slot} expected frame or percent (0–100)")
        strength = _number(raw.get("strength", 1.0), f"{slot} strength")
        if not 0 <= strength <= 1:
            raise ValueError(f"H3 Guide: {slot} strength must be in [0, 1]")
        guides[slot] = dict(slot=slot, position_mode=mode, position_value=value, strength=float(strength))
    return [guides[slot] for slot in GUIDE_SLOTS if slot in guides]


def resolve_guides(spec, frame_count, available_slots=None):
    guides = normalize_guides(spec)
    occupied = {}
    for guide in guides:
        slot = guide["slot"]
        value = guide["position_value"]
        frame = round(value / 100 * (frame_count - 1)) if guide["position_mode"] == "percent" else value
        if not 0 <= frame < frame_count:
            raise ValueError(f"H3 Guide: {slot} frame {frame} outside 0–{frame_count - 1}")
        if guide["strength"] > 0:
            if available_slots is not None and slot not in available_slots:
                raise ValueError(f"H3 Guide: missing image for {slot}")
            if frame in occupied:
                raise ValueError(f"H3 Guide: {occupied[frame]} and {slot} both target frame {frame}")
            occupied[frame] = slot
        # The low bits identify the source slot, independent of list order and sampler seed.
        guide.update(frame_index=frame, noise_seed=(frame << 4) | IMAGE_SLOTS.index(slot))
    return guides
