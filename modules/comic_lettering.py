"""The Scene lettering workbench's editable plan, recognition and prompt compiler."""

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image



METHODS = {
    "scene_moss_lettering_cn": "moss",
    "scene_ideogram46_lettering_cn": "ideogram",
}
SOURCE_PARAM = "i2i_inpaint_image"
LANGUAGES = {
    "zh-CN": "Simplified Chinese", "zh-TW": "Traditional Chinese", "en": "English",
    "ja": "Japanese", "ko": "Korean", "es": "Spanish", "fr": "French",
    "de": "German", "pt": "Portuguese", "ru": "Russian", "ar": "Arabic",
}
DIRECTIONS = {
    "auto": "follow the original lettering angle and reading direction",
    "horizontal": "horizontal lines, reading left to right",
    "vertical-rl": "vertical writing, top to bottom, columns from right to left",
    "vertical-lr": "vertical writing, top to bottom, columns from left to right",
    "horizontal-rtl": "horizontal lines, reading right to left",
}
MAX_REGIONS = 48
MAX_TEXT = 280
MAX_PLAN_LENGTH = 64000
SKILL = Path(__file__).resolve().parents[1] / "docs" / "vlm_skills" / "comic_lettering_recognition_en.md"
_REGION_ID = re.compile(r"[a-zA-Z0-9_-]{1,32}\Z")
def decode_object(value):
    if not isinstance(value, str) or len(value) > MAX_PLAN_LENGTH:
        raise ValueError("Invalid lettering JSON.")
    value = value.strip()
    if value.startswith("```") and value.endswith("```") and "\n" in value:
        value = value.split("\n", 1)[1][:-3].strip()
    result = json.loads(value)
    if not isinstance(result, dict):
        raise ValueError("Lettering JSON must be an object.")
    return result


def source_details(image):
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] not in (3, 4):
        raise ValueError("Upload a source image first.")
    h, w = image.shape[:2]
    if min(h, w) < 16 or max(h, w) > 8192 or h * w > 24_000_000:
        raise ValueError("The source image dimensions are outside the lettering editor's supported range.")
    rgb = np.ascontiguousarray(image[:, :, :3])
    fingerprint = hashlib.sha256(rgb)
    if image.shape[2] == 4 and np.any(image[:, :, 3] != 255):
        fingerprint.update(np.ascontiguousarray(image[:, :, 3]))
    return [w, h], fingerprint.hexdigest()


def canvas_source(value):
    """Read only the sketch background, in the same RGB space used by generation."""
    image = value.get("image") if isinstance(value, dict) else value
    if (
        not isinstance(image, np.ndarray) or image.dtype != np.uint8
        or image.ndim != 3 or image.shape[2] not in (3, 4)
    ):
        raise ValueError("Upload a comic to the Scene canvas first.")
    if image.shape[2] == 3 or np.all(image[:, :, 3] == 255):
        return image[:, :, :3]
    alpha = image[:, :, 3:4].astype(np.float32) / 255.0
    return (image[:, :, :3].astype(np.float32) * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)


def image_from_path(path):
    """Read an owned source using the RGB conversion used by the Scene runner."""
    with Image.open(path) as image:
        source = np.ascontiguousarray(np.asarray(image.convert("RGB"), dtype=np.uint8))
    source_details(source)
    return source


def _coordinate(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 1000:
        raise ValueError("Coordinates must be on the 0–1000 image grid.")
    return round(value)


def _text(value):
    if not isinstance(value, str) or len(value) > MAX_TEXT or "\0" in value:
        raise ValueError(f"Text must be at most {MAX_TEXT} characters per region.")
    return value.strip()


def _region(item, region_id):
    if not isinstance(item, dict):
        raise ValueError("Invalid text region.")
    box = item.get("bbox")
    if not isinstance(box, list) or len(box) != 4:
        raise ValueError("A text region needs four box coordinates.")
    l, t, r, b = map(_coordinate, box)
    if r - l < 2 or b - t < 2:
        raise ValueError("The text box has no usable area.")
    direction = item.get("direction", "auto")
    if not isinstance(direction, str) or direction not in DIRECTIONS:
        raise ValueError("Unknown lettering direction.")
    result = {
        "id": region_id,
        "bbox": [l, t, r, b],
        "source": _text(item.get("source", "")),
        "replacement": _text(item.get("replacement", "")),
        "direction": direction,
    }
    if item.get("polygon") is not None:
        polygon = item["polygon"]
        if not isinstance(polygon, list) or not 3 <= len(polygon) <= 8:
            raise ValueError("A region outline needs three to eight points.")
        points = []
        for point in polygon:
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError("Invalid region outline.")
            x, y = map(_coordinate, point)
            if not l <= x <= r or not t <= y <= b:
                raise ValueError("The outline must be inside its text box.")
            points.append([x, y])
        if len({tuple(point) for point in points}) != len(points):
            raise ValueError("A region outline contains duplicate points.")
        area = sum(x * points[(i + 1) % len(points)][1] - y * points[(i + 1) % len(points)][0]
                   for i, (x, y) in enumerate(points))
        if abs(area) < 8:
            raise ValueError("A region outline has no usable area.")
        result["polygon"] = points
    return result


def normalize_plan(data, size, *, detected=False):
    if not isinstance(data, dict) or data.get("version", 1) != 1:
        raise ValueError("This lettering plan version is unsupported.")
    if data.get("image_size", size) != size:
        raise ValueError("The source image has changed. Open a new lettering plan.")
    language = data.get("target_language", "zh-CN")
    if not isinstance(language, str) or language not in LANGUAGES:
        raise ValueError("Select a supported target language.")
    regions = data.get("regions", [])
    if not isinstance(regions, list) or len(regions) > MAX_REGIONS:
        raise ValueError(f"A lettering page can contain at most {MAX_REGIONS} boxes.")
    result, used = [], set()
    for index, item in enumerate(regions):
        region_id = f"region-{index + 1}" if detected else item.get("id") if isinstance(item, dict) else None
        if not isinstance(region_id, str) or not _REGION_ID.fullmatch(region_id) or region_id in used:
            raise ValueError("Each text box must have a unique ID.")
        used.add(region_id)
        result.append(_region(item, region_id))
    return {"version": 1, "image_size": size, "target_language": language, "regions": result}


def compile_prompt(plan, family):
    w, h = plan["image_size"]
    pw, ph = (w + 31) // 32 * 32, (h + 31) // 32 * 32
    entries = []
    for region in plan["regions"]:
        text = region["replacement"]
        if not text:
            continue
        l, t, r, b = region["bbox"]
        x0, x1 = round(l * w / 1000), round(r * w / 1000)
        y0, y1 = round(t * h / 1000), round(b * h / 1000)
        if x1 <= x0 or y1 <= y0:
            raise ValueError("A replacement box is smaller than one source pixel.")
        appearance = f"Match the original lettering style and surrounding surface; {DIRECTIONS[region['direction']]}."
        if family == "moss":
            entries.append({
                "label": "text", "text": text, "caption": appearance,
                "bbox": [y0 - ph // 2, x0 - pw // 2, y1 - ph // 2, x1 - pw // 2],
            })
        elif family == "ideogram":
            entries.append({
                "type": "obj",
                "bbox": [round(y0 * 1000 / ph), round(x0 * 1000 / pw),
                         round(y1 * 1000 / ph), round(x1 * 1000 / pw)],
                "desc": f"Replace all old lettering in this box with exactly {json.dumps(text, ensure_ascii=False)}. {appearance}",
            })
        else:
            raise ValueError("Unsupported lettering model.")
    if not entries:
        raise ValueError("Enter a replacement in at least one text box.")
    keep = "Preserve the original image, lettering surfaces, outlines and framing; edit only the specified text."
    if family == "moss":
        caption = {"summary": {"caption": keep}, "items": entries,
                   "bbox_coord_space": "abs_centralized", "bbox_format": "yxyx"}
    else:
        caption = {"instruction_caption": {
            "high_level_instruction": keep,
            "content_change_instructions": entries,
            "content_that_stay_the_same": [
                {"type": "obj", "desc": "The original outlines, bubble and sign backgrounds, original colors, and all unrelated pixels."}
            ],
            "style_change_instructions": [],
            "style_that_stay_the_same": [{"type": "style", "desc": "The source lettering style, scale, and placement."}],
        }}
    return json.dumps(caption, ensure_ascii=False, separators=(",", ":"))


def commit_plan(data, image, family):
    size, fingerprint = source_details(image)
    plan = normalize_plan(data, size)
    return json.dumps({**plan, "source_digest": fingerprint, "family": family,
                       "model_prompt": compile_prompt(plan, family)}, ensure_ascii=False, separators=(",", ":"))


def validate_committed(value, image, family):
    manifest = decode_object(value)
    size, fingerprint = source_details(image)
    plan = normalize_plan(manifest, size)
    if manifest.get("source_digest") != fingerprint or manifest.get("family") != family:
        raise ValueError("The source image or lettering preset has changed. Apply the plan again.")
    if manifest.get("model_prompt") != compile_prompt(plan, family):
        raise ValueError("Apply the reviewed lettering plan before generating.")
    return plan


def upload_source_webp(image, upload_file):
    """Use Studio's regular Comfy file upload while preserving source RGB values."""
    with TemporaryDirectory(prefix="simpai-lettering-") as directory:
        path = Path(directory) / "source.webp"
        Image.fromarray(image).save(path, format="WEBP", lossless=True, method=4)
        filename = upload_file(str(path))
    if not filename:
        raise ValueError("Could not send the lettering source image to the generation backend.")
    return filename


def recognize(plan, image, infer, *, translate=False):
    """Call the selected VLM without letting its output overwrite hand-edited geometry."""
    existing = plan["regions"]
    if translate and not any(item["source"] for item in existing):
        raise ValueError("Recognize or enter source text before translating.")
    if translate:
        selected = [{"id": item["id"], "source": item["source"]} for item in existing if item["source"]]
    else:
        selected = [{key: item[key] for key in ("id", "bbox", "source", "direction")}
                    for item in existing if not item["source"] or not item["replacement"]]
        if existing and not selected:
            raise ValueError("All boxes already have source and replacement text. Use Translate to revise them.")
    payload = {"operation": "translate" if translate else "read_boxes" if existing else "detect_and_read",
               "target": LANGUAGES[plan["target_language"]], "regions": selected,
               "coordinates": "0–1000 [left, top, right, bottom] relative to the whole source image"}
    reply = decode_object(infer(None if translate else image, SKILL.read_text(encoding="utf-8"),
                               json.dumps(payload, ensure_ascii=False)))
    rows = reply.get("regions")
    if not isinstance(rows, list) or len(rows) > MAX_REGIONS:
        raise ValueError("The model did not return valid lettering regions.")
    if not existing:
        return normalize_plan({**plan, "regions": rows}, plan["image_size"], detected=True)
    requested = {item["id"] for item in selected}
    answers = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("The model returned an invalid region ID.")
        key = row["id"]
        if key not in requested or key in answers:
            raise ValueError("The model returned an unexpected or duplicate region ID.")
        answers[key] = row
    if not answers:
        raise ValueError("The model did not read or translate any selected boxes.")
    updated = []
    for item in existing:
        row = answers.get(item["id"])
        current = dict(item)
        if row:
            if not translate and not current["source"]:
                current["source"] = _text(row.get("source", ""))
            if translate or not current["replacement"]:
                current["replacement"] = _text(row.get("replacement", ""))
        updated.append(current)
    return {**plan, "regions": updated}
