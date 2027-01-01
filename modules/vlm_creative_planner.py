"""Shared creative intent, media, parameter profile, and preset routing rules.

Pure planning only: callers supply the visible catalog and owned references.
This module must not initialize a UI, identity, model, or Studio service.
"""
import math
import re

from modules import agent_lora_intent
from modules.preset_name_aliases import H3_LEGACY_NAMES, h3_search_names


IMAGE_GENERATION_TASKS = {
    "text_to_image",
    "image_edit",
    "multi_image_edit",
    "image_upscale",
    "image_restore",
    "image_detail_enhance",
    "image_background_removal",
    "image_object_removal",
    "image_outpaint",
    "image_relight",
    "image_style_transfer",
    "image_face_swap",
    "image_pose_transfer",
    "image_pose_extraction",
    "image_anime_to_real",
    "image_view_synthesis",
    "image_depth_estimation",
    "image_object_transfer",
    "image_expression_transfer",
}
VIDEO_GENERATION_TASKS = {
    "video_edit",
    "video_upscale",
    "video_object_removal",
    "video_outpaint",
    "text_to_video",
    "image_to_video",
    "multi_image_to_video",
    "audio_to_video",
    "image_audio_to_video",
    "video_audio_to_video",
    "video_extend",
}
AUDIO_GENERATION_TASKS = {
    "text_to_music",
    "audio_to_music",
    "text_to_audio",
}
GENERATION_TASKS = IMAGE_GENERATION_TASKS | VIDEO_GENERATION_TASKS | AUDIO_GENERATION_TASKS
TEXT_GENERATION_TASKS = {"text_to_image", "text_to_video", "text_to_music", "text_to_audio"}
IMAGE_INPUT_GENERATION_TASKS = (IMAGE_GENERATION_TASKS - {"text_to_image"}) | {
    "image_to_video",
    "multi_image_to_video",
    "image_audio_to_video",
}
AUDIO_INPUT_GENERATION_TASKS = {"audio_to_music", "audio_to_video", "image_audio_to_video", "video_audio_to_video", "video_edit"}
VIDEO_INPUT_GENERATION_TASKS = {
    "video_audio_to_video",
    "video_edit",
    "video_upscale",
    "video_extend",
    "video_object_removal",
    "video_outpaint",
}
MULTI_IMAGE_GENERATION_TASKS = {
    "multi_image_edit",
    "image_style_transfer",
    "image_face_swap",
    "image_pose_transfer",
    "image_object_transfer",
    "image_expression_transfer",
    "multi_image_to_video",
}
GENERATION_TASK_ALIASES = {
    "t2i": "text_to_image",
    "generate": "text_to_image",
    "edit": "image_edit",
    "image_to_image": "image_edit",
    "multi_edit": "multi_image_edit",
    "multi_image": "multi_image_edit",
    "upscale": "image_upscale",
    "super_resolution": "image_upscale",
    "restore": "image_restore",
    "detail_enhance": "image_detail_enhance",
    "enhance_details": "image_detail_enhance",
    "remove_background": "image_background_removal",
    "background_removal": "image_background_removal",
    "remove_object": "image_object_removal",
    "object_removal": "image_object_removal",
    "outpaint": "image_outpaint",
    "relight": "image_relight",
    "style_transfer": "image_style_transfer",
    "face_swap": "image_face_swap",
    "pose_transfer": "image_pose_transfer",
    "pose_extraction": "image_pose_extraction",
    "anime_to_real": "image_anime_to_real",
    "view_synthesis": "image_view_synthesis",
    "depth_estimation": "image_depth_estimation",
    "feature_transfer": "image_object_transfer",
    "object_transfer": "image_object_transfer",
    "image_feature_transfer": "image_object_transfer",
    "expression_transfer": "image_expression_transfer",
    "t2v": "text_to_video",
    "text2video": "text_to_video",
    "generate_video": "text_to_video",
    "i2v": "image_to_video",
    "image2video": "image_to_video",
    "reference_to_video": "multi_image_to_video",
    "ref_to_video": "multi_image_to_video",
    "r2v": "multi_image_to_video",
    "reference_to_image": "image_edit",
    "ref_to_image": "image_edit",
    "r2i": "image_edit",
    "multi_i2v": "multi_image_to_video",
    "a2v": "audio_to_video",
    "audio2video": "audio_to_video",
    "image_audio2video": "image_audio_to_video",
    "ia2v": "image_audio_to_video",
    "video_audio2video": "video_audio_to_video",
    "va2v": "video_audio_to_video",
    "video_remove": "video_object_removal",
    "video_remover": "video_object_removal",
    "video_outpaint": "video_outpaint",
    "video_canvas_outpaint": "video_outpaint",
    "t2m": "text_to_music",
    "music": "text_to_music",
    "text2music": "text_to_music",
    "generate_music": "text_to_music",
    "music_generation": "text_to_music",
    "a2m": "audio_to_music",
    "music_cover": "audio_to_music",
    "t2a": "text_to_audio",
    "text2audio": "text_to_audio",
}
MAGI2_FAMILY = ("magi2", "magi-2", "magi 2")
MAGI2_REFERENCE_INTENT = re.compile(r"(?<![a-z0-9])r2v(?![a-z0-9])|全能参考|多参考|多图|参考(?:图|视频|音频)|omni[-_ ]reference|reference[-_ ](?:image|video|audio|to[-_ ]video)", re.I)
PRESET_FAMILY_ALIASES = {
    **dict.fromkeys(MAGI2_FAMILY, ("MAGI-2(T2V)", "MAGI-2(I2V)", "MAGI-2(R2V)")),
    "moss": ("MOSS-Image", "MOSS-Turbo", "MOSS-Edit", "MOSS-Reference"),
    "krea": ("Krea2-Turbo", "Krea2-ImageEdit", "Krea2-A2R"),
    "zimage": ("Z-imageT",),
    "z-image": ("Z-imageT",),
    "qwen2.1": ("Qwen2.1-Edit",),
    "qwen image 2.1": ("Qwen2.1-Edit",),
    "qwen-image-2.1": ("Qwen2.1-Edit",),
    "h3": ("MiniMax-H3(T2V)", "MiniMax-H3(I2V)", "MiniMax-H3(R2V)", "MiniMax-H3(R2C)", "MiniMax-H3(R2I)", "MiniMax-H3(Remover)", "MiniMax-H3(Outpaint)", "MiniMax-H3(Upscale)"),
    "minimax-h3": ("MiniMax-H3(T2V)", "MiniMax-H3(I2V)", "MiniMax-H3(R2V)", "MiniMax-H3(R2C)", "MiniMax-H3(R2I)", "MiniMax-H3(Remover)", "MiniMax-H3(Outpaint)", "MiniMax-H3(Upscale)"),
    "minimax h3": ("MiniMax-H3(T2V)", "MiniMax-H3(I2V)", "MiniMax-H3(R2V)", "MiniMax-H3(R2C)", "MiniMax-H3(R2I)", "MiniMax-H3(Remover)", "MiniMax-H3(Outpaint)", "MiniMax-H3(Upscale)"),
}
CREATIVE_ASPECT_RATIOS = {"auto", "1:1", "16:9", "9:16", "4:3", "3:4", "2:3", "3:2", "7:4", "4:7"}
CREATIVE_REFERENCE_MEDIA_LIMITS = {"image": 9, "video": 3, "audio": 3}


VIDEO_GENERATION_INTENT_RE = re.compile(
    r"文生视频|图生视频|多参考视频|参考图.{0,10}(?:生成|制作).{0,8}视频|"
    r"生成.{0,8}(?:视频|影片|短片)|制作.{0,8}(?:视频|影片|短片)|"
    r"\b(?:generate|create|make|render)\b.{0,30}\b(?:video|movie|clip|animation)\b|"
    r"\b(?:text|image|reference)[-_ ]?to[-_ ]?video\b|\b(?:t2v|i2v|r2v)\b",
    re.I,
)
CREATIVE_MOTION_INTENT_RE = re.compile(
    r"转圈|转身|旋转|走动|行走|奔跑|跳舞|挥手|眨眼|动起来|动画|镜头移动|"
    r"\b(?:turn(?:s|ing)? around|spin(?:s|ning)?|rotat\w*|walk\w*|run(?:s|ning)?|"
    r"danc\w*|wav(?:e|es|ing)|blink\w*|animat\w*|camera movement)\b",
    re.I,
)
CREATIVE_STILL_IMAGE_INTENT_RE = re.compile(
    r"(?:画|绘制|生成|制作).{0,8}(?:一张|单张|海报|插画)|静态图|"
    r"\b(?:draw|paint|poster|illustration|still image)\b",
    re.I,
)
CREATIVE_REFERENCE_OPT_OUT_RE = re.compile(
    r"(?:不要|不用|别|不再|无需)(?:再)?(?:参考|沿用|使用)(?:上|前|刚|之|原|这|那|历史|任何).{0,10}(?:图|素材|结果|张|视频|短片|音频|音乐|歌曲)|"
    r"(?:不要|不用|别)参考(?:了|[，。！,\s]|$)|"
    r"\b(?:ignore|do not use|don't use|without using)\b.{0,30}\b(?:previous|last|prior)\b.{0,15}\b(?:image|result|photo|audio|video|clip|song)s?\b|"
    r"(?:不用|不使用|不要使用|忽略).{0,12}(?:上传|附件|参考|这张|这些).{0,6}(?:图|素材|视频|短片|音频|音乐|歌曲)|"
    r"\b(?:ignore|do not use|don't use|without using)\b.{0,30}"
    r"\b(?:attached|uploaded|reference)\b.{0,15}\b(?:images?|pictures?|photos?|media|videos?|audio|clips?|songs?)\b",
    re.I,
)
CREATIVE_OBJECT_REMOVAL_INTENT_RE = re.compile(
    r"(?<!不要)(?<!别)(?<!不)(?:擦除|擦掉|抹除|抹掉|消除|去掉|去除|移除|删掉)|"
    r"删除.{0,16}(?:物体|人物|路人|对象|东西|水印|字幕|图中|图里|画面中)|"
    r"\bobject removal\b|(?<!do not )(?<!don't )(?<!never )(?<!not )\b(?:remove|erase)\b\s+\S",
    re.I,
)
CREATIVE_EDIT_INTENT_RE = re.compile(
    r"("
    r"修图|改图|编辑.{0,20}(?:图|图片|图像|照片)|修改.{0,30}(?:图|图片|图像|照片)|"
    r"(?:把|将|给).{0,50}(?:改|换|变|加|删|移除|替换|放大|超分|修复|抠图|扩图|打光|迁移)|"
    r"(?:^|[，。！？\s])(?:换成|改成|增加|删除|移除|替换|复刻|重绘|放大|超分|修复|抠图|扩图).{0,40}|"
    r"(?:更换|改换|调整|改造|重新设计|重新布置|修复).{0,20}(?:场景|背景|风格|材质|软装|瑕疵)|"
    r"\b(?:restyle|redesign|refurnish|redecorate)\b.{0,40}\b(?:scene|background|room|interior|style)\b|"
    r"\b(?:edit|modify|change|replace|remove|add|upscale|restore|outpaint|relight)\b.{0,30}\b(?:image|picture|photo)\b"
    rf"|{CREATIVE_OBJECT_REMOVAL_INTENT_RE.pattern}"
    r")",
    re.I,
)


def _clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _normalized_media_counts(value=None):
    counts = {media_type: 0 for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS}
    if isinstance(value, dict):
        for media_type in counts:
            try:
                counts[media_type] = max(0, int(value.get(media_type) or value.get(f"{media_type}s") or 0))
            except Exception:
                counts[media_type] = 0
    else:
        try:
            counts["image"] = max(0, int(value or 0))
        except Exception:
            pass
    return counts


def _generation_task_media_requirements(task, capability=None):
    normalized_task = str(task or "").strip().lower().replace("-", "_")
    source = capability if isinstance(capability, dict) else {}
    requirements = {media_type: 0 for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS}
    declared_minimums = {}
    for media_type in requirements:
        try:
            declared_minimums[media_type] = max(0, int(source.get(f"min_{media_type}s") or 0))
        except Exception:
            declared_minimums[media_type] = 0
    if normalized_task in IMAGE_INPUT_GENERATION_TASKS:
        requirements["image"] = max(
            2 if normalized_task in MULTI_IMAGE_GENERATION_TASKS else 1,
            declared_minimums["image"],
        )
    if normalized_task in VIDEO_INPUT_GENERATION_TASKS:
        minimum_videos = 2 if normalized_task == "video_object_removal" else 1
        requirements["video"] = max(minimum_videos, declared_minimums["video"])
    if normalized_task in AUDIO_INPUT_GENERATION_TASKS:
        requirements["audio"] = max(
            1 if normalized_task in {"audio_to_music", "audio_to_video", "image_audio_to_video"} else 0,
            declared_minimums["audio"],
        )
    return requirements


def _generation_task_allowed_media_types(task):
    normalized_task = str(task or "").strip().lower().replace("-", "_")
    if normalized_task in TEXT_GENERATION_TASKS:
        return set()
    if normalized_task in IMAGE_GENERATION_TASKS or normalized_task in {"image_to_video", "multi_image_to_video"}:
        return {"image"}
    if normalized_task in {"audio_to_music", "audio_to_video"}:
        return {"audio"}
    if normalized_task == "image_audio_to_video":
        return {"image", "audio"}
    if normalized_task == "video_extend":
        # H3 R2C accepts identity references alongside the preceding video.
        return {"video", "image"}
    if normalized_task in {
        "video_upscale",
        "video_object_removal",
        "video_outpaint",
    }:
        return {"video"}
    if normalized_task in {"video_audio_to_video", "video_edit"}:
        return {"image", "video", "audio"}
    return set(CREATIVE_REFERENCE_MEDIA_LIMITS)


def _capability_media_counts_can_complete(capability, task, media_counts):
    source = capability if isinstance(capability, dict) else {}
    counts = _normalized_media_counts(media_counts)
    allowed_types = _generation_task_allowed_media_types(task)
    requirements = _generation_task_media_requirements(task, source)
    for media_type, hard_limit in CREATIVE_REFERENCE_MEDIA_LIMITS.items():
        try:
            maximum = max(0, min(hard_limit, int(source.get(f"max_{media_type}s") or 0)))
        except Exception:
            maximum = 0
        if media_type not in allowed_types and counts[media_type] > 0:
            return False
        if counts[media_type] > maximum or requirements[media_type] > maximum:
            return False
    return True


def _capability_accepts_media_counts(capability, task, media_counts):
    if not _capability_media_counts_can_complete(capability, task, media_counts):
        return False
    counts = _normalized_media_counts(media_counts)
    requirements = _generation_task_media_requirements(task, capability)
    return all(counts[media_type] >= requirements[media_type] for media_type in requirements)


def _normalize_preset_capabilities(value, limit=100):
    normalized = []
    seen = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        if str(item.get("output_type") or "").strip().lower() == "mesh":
            continue
        name = re.sub(r"[\x00-\x1f\x7f]+", "", str(item.get("name") or "")).strip()[:120]
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        maxima = {}
        minima = {}
        for media_type, hard_limit in CREATIVE_REFERENCE_MEDIA_LIMITS.items():
            try:
                maxima[media_type] = max(0, min(hard_limit, int(item.get(f"max_{media_type}s") or 0)))
            except Exception:
                maxima[media_type] = 0
            try:
                minima[media_type] = max(0, min(maxima[media_type], int(item.get(f"min_{media_type}s") or 0)))
            except Exception:
                minima[media_type] = 0
        max_images = maxima["image"]
        min_images = minima["image"]
        max_videos = maxima["video"]
        min_videos = minima["video"]
        max_audios = maxima["audio"]
        min_audios = minima["audio"]
        output_type = "video" if str(item.get("output_type") or "").strip().lower() == "video" else "image"
        supported_tasks = []
        for raw_task in item.get("supported_tasks") if isinstance(item.get("supported_tasks"), list) else []:
            task_key = str(raw_task or "").strip().lower().replace("-", "_").replace(" ", "_")
            task = GENERATION_TASK_ALIASES.get(task_key, task_key)
            if task in GENERATION_TASKS and task not in supported_tasks:
                supported_tasks.append(task)
        supported_tasks = [
            task for task in supported_tasks
            if (task in VIDEO_GENERATION_TASKS) == (output_type == "video")
        ]
        if not supported_tasks and output_type == "video":
            supported_tasks = ["text_to_video"] if max_images == 0 else ["image_to_video"]
            if max_images > 1:
                supported_tasks.append("multi_image_to_video")
        elif not supported_tasks:
            descriptor = " ".join(
                _clean_text(item.get(key)).lower()
                for key in ("name", "task_method", "purpose")
            )
            edit_markers = (
                "image edit", "image-edit", "image_edit", "editing", "qwenedit", "qwen_edit",
                "kleinedit", "klein_edit", "flux2_9b_edit", "kontext", "inpaint", "outpaint",
                "retouch", "imagerepair", "image repair", "pose editor", "a2r",
            )
            if max_images > 0 and any(marker in descriptor for marker in edit_markers):
                supported_tasks = ["image_edit"]
                if max_images > 1:
                    supported_tasks.append("multi_image_edit")
            else:
                supported_tasks = ["text_to_image"]
        media_capacity = {
            "max_images": max_images,
            "min_images": min_images,
            "max_videos": max_videos,
            "min_videos": min_videos,
            "max_audios": max_audios,
            "min_audios": min_audios,
        }
        supported_tasks = [
            task for task in supported_tasks
            if _capability_media_counts_can_complete(media_capacity, task, {})
        ]
        interaction_requirements = []
        for raw_requirement in item.get("interaction_requirements") if isinstance(item.get("interaction_requirements"), list) else []:
            requirement = str(raw_requirement or "").strip().lower().replace("-", "_").replace(" ", "_")
            if re.fullmatch(r"[a-z][a-z0-9_]{1,63}", requirement or "") and requirement not in interaction_requirements:
                interaction_requirements.append(requirement)
        model_status = str(item.get("model_status") or "").strip().lower()
        if model_status not in {"ready", "missing", "unknown"}:
            if item.get("missing") is True:
                model_status = "missing"
            elif item.get("has_model_probe") is True:
                model_status = "ready"
            else:
                model_status = "unknown"
        raw_slots = item.get("image_slots") if isinstance(item.get("image_slots"), list) else []
        allowed_slots = (
            "enhance_image",
            "scene_canvas_image",
            "scene_input_image1",
            "scene_input_image2",
            "scene_input_image3",
            "scene_input_image4",
            "scene_input_image5",
            "scene_input_image6",
            "scene_input_image7",
            "scene_input_image8",
        )
        image_slots = []
        for raw_slot in raw_slots:
            slot = str(raw_slot or "").strip()
            if slot in allowed_slots and slot not in image_slots:
                image_slots.append(slot)
        image_slots = image_slots[:max_images]
        typed_slots = {}
        for media_type, allowed_slots_for_type, raw_slots_for_type, maximum in (
            (
                "video",
                (
                    "scene_video",
                    "scene_reference_video",
                    "scene_reference_video2",
                    "sam3_input_video",
                    "sam3_mask_video",
                ),
                item.get("video_slots"),
                max_videos,
            ),
            (
                "audio",
                ("scene_audio", "scene_audio2", "scene_audio3"),
                item.get("audio_slots"),
                max_audios,
            ),
        ):
            slots = []
            for raw_slot in raw_slots_for_type if isinstance(raw_slots_for_type, list) else []:
                slot = str(raw_slot or "").strip()
                if slot in allowed_slots_for_type and slot not in slots:
                    slots.append(slot)
            typed_slots[media_type] = slots[:maximum]
        raw_task_modes = item.get("task_modes") if isinstance(item.get("task_modes"), dict) else {}
        task_modes = {}
        for raw_task, raw_mode in raw_task_modes.items():
            task_key = str(raw_task or "").strip().lower().replace("-", "_").replace(" ", "_")
            task = GENERATION_TASK_ALIASES.get(task_key, task_key)
            mode = str(raw_mode or "").strip().lower()
            if task in IMAGE_GENERATION_TASKS and mode in {"enhance"}:
                task_modes[task] = mode
        raw_themes = item.get("themes") if isinstance(item.get("themes"), list) else []
        themes = []
        for raw_theme in raw_themes:
            theme = re.sub(r"[\x00-\x1f\x7f]+", "", str(raw_theme or "")).strip()[:120]
            if theme and theme not in themes:
                themes.append(theme)
        themes = themes[:40]
        default_theme = re.sub(r"[\x00-\x1f\x7f]+", "", str(item.get("default_theme") or "")).strip()[:120]
        if default_theme not in themes:
            default_theme = themes[0] if themes else ""
        raw_per_theme = item.get("per_theme") if isinstance(item.get("per_theme"), dict) else {}
        per_theme = {}
        for theme in themes:
            theme_info = raw_per_theme.get(theme) if isinstance(raw_per_theme.get(theme), dict) else {}
            theme_method = _clean_text(theme_info.get("task_method"))[:120]
            theme_tasks = []
            for raw_task in theme_info.get("supported_tasks") if isinstance(theme_info.get("supported_tasks"), list) else []:
                task_key = str(raw_task or "").strip().lower().replace("-", "_").replace(" ", "_")
                task = GENERATION_TASK_ALIASES.get(task_key, task_key)
                if task in GENERATION_TASKS and task not in theme_tasks:
                    theme_tasks.append(task)
            per_theme[theme] = {"task_method": theme_method, "supported_tasks": theme_tasks}
        normalized_item = {
            "name": name,
            "min_images": min_images,
            "max_images": max_images,
            "min_videos": min_videos,
            "max_videos": max_videos,
            "min_audios": min_audios,
            "max_audios": max_audios,
            "output_type": output_type,
            "supported_tasks": supported_tasks,
            "interaction_requirements": interaction_requirements,
            "model_status": model_status,
            "backend_engine": _clean_text(item.get("backend_engine"))[:80],
                "task_method": _clean_text(item.get("task_method"))[:120],
                **({"fingerprint": item["fingerprint"]} if re.fullmatch(r"[0-9a-f]{64}", str(item.get("fingerprint") or "")) else {}),
            "text_encoder": _clean_text(item.get("text_encoder"))[:120],
            "prompt_format": _clean_text(item.get("prompt_format"))[:120],
            "purpose": _clean_text(item.get("purpose"))[:240],
            "image_slots": image_slots,
            "video_slots": typed_slots["video"],
            "audio_slots": typed_slots["audio"],
            "task_modes": task_modes,
            "themes": themes,
            "default_theme": default_theme,
            "per_theme": per_theme,
        }
        for duration_key in ("video_duration_min", "video_duration_max", "video_duration_default"):
            try:
                duration_value = float(item.get(duration_key))
            except Exception:
                continue
            if duration_value >= 0:
                normalized_item[duration_key] = duration_value
        if isinstance(item.get("automatic_routing"), bool):
            normalized_item["automatic_routing"] = item["automatic_routing"]
        normalized.append(normalized_item)
        if len(normalized) >= max(1, min(200, int(limit or 100))):
            break
    return normalized


def _preset_capability_map(capabilities):
    return {
        str(item.get("name") or "").strip().lower(): item
        for item in (capabilities if isinstance(capabilities, list) else [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    }


def _normalize_parameter_profiles(value, limit=100):
    normalized = []
    seen = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        name = re.sub(r"[\x00-\x1f\x7f]+", "", str(item.get("name") or "")).strip()[:200]
        preset = re.sub(r"[\x00-\x1f\x7f]+", "", str(item.get("preset") or item.get("preset_name") or "")).strip()[:120]
        if not name or not preset:
            continue
        key = (preset.casefold(), name)
        if key in seen:
            continue
        seen.add(key)
        normalized.append({
            "name": name,
            "preset": preset,
            "scene_theme": _clean_text(item.get("scene_theme"))[:120],
            "task_method": _clean_text(item.get("task_method"))[:120],
            **({"fingerprint": item["fingerprint"]} if re.fullmatch(r"[0-9a-f]{64}", str(item.get("fingerprint") or "")) else {}),
        })
        if len(normalized) >= max(1, min(200, int(limit or 100))):
            break
    return normalized


_CREATIVE_NUMBER_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CREATIVE_NUMBER_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _creative_semantic_number(value):
    text = str(value or "").strip().lower()
    if not text:
        return None
    try:
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            return float(text)
    except Exception:
        pass
    if "点" in text:
        integer_text, decimal_text = text.split("点", 1)
        integer = _creative_semantic_number(integer_text)
        decimal_digits = [str(_CREATIVE_NUMBER_DIGITS.get(char)) for char in decimal_text if char in _CREATIVE_NUMBER_DIGITS]
        if integer is not None and decimal_digits and len(decimal_digits) == len(decimal_text):
            return float(integer) + float("0." + "".join(decimal_digits))
    if not all(char in _CREATIVE_NUMBER_DIGITS or char in _CREATIVE_NUMBER_UNITS for char in text):
        return None
    total = 0
    section = 0
    number = 0
    for char in text:
        if char in _CREATIVE_NUMBER_DIGITS:
            number = _CREATIVE_NUMBER_DIGITS[char]
            continue
        unit = _CREATIVE_NUMBER_UNITS[char]
        if unit == 10000:
            section += number
            total += max(section, 1) * unit
            section = 0
            number = 0
            continue
        section += (number or 1) * unit
        number = 0
    return float(total + section + number)


def _creative_ratio_from_text(value):
    text = str(value or "").strip().lower().replace("：", ":")
    ratio_match = re.search(r"(?<!\d)(\d{1,2})\s*[:：x*]\s*(\d{1,2})(?!\d)", text, re.I)
    if ratio_match:
        candidate = f"{ratio_match.group(1)}:{ratio_match.group(2)}"
        if candidate in CREATIVE_ASPECT_RATIOS:
            return candidate
    size_match = re.search(r"(?<!\d)(\d{3,5})\s*[x*]\s*(\d{3,5})(?!\d)", text, re.I)
    if size_match:
        width, height = int(size_match.group(1)), int(size_match.group(2))
        divisor = math.gcd(width, height)
        candidate = f"{width // divisor}:{height // divisor}"
        if candidate in CREATIVE_ASPECT_RATIOS:
            return candidate
    if re.search(r"(?:竖屏|直屏|纵向|portrait|vertical)", text, re.I):
        return "9:16"
    if re.search(r"(?:横屏|宽屏|横向|landscape|horizontal|宽画面)", text, re.I):
        return "16:9"
    if re.search(r"(?:方形|正方形|square)", text, re.I):
        return "1:1"
    return ""


def _normalize_creative_aspect_ratio(value, intent_text=""):
    text = str(value or "auto").strip().lower().replace("：", ":").replace("x", ":").replace("*", ":")
    aliases = {
        "square": "1:1",
        "landscape": "16:9",
        "horizontal": "16:9",
        "portrait": "9:16",
        "vertical": "9:16",
    }
    text = aliases.get(text, text)
    detected = _creative_ratio_from_text(intent_text)
    return detected or (text if text in CREATIVE_ASPECT_RATIOS else "auto")


def _creative_count_from_text(value):
    text = str(value or "").strip().lower()
    pattern = re.compile(
        r"(?<![\d.])([\d]+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)\s*"
        r"(?:张|幅|个版本|条视频|段视频|个视频|条|段|个|份|张图|images?|videos?|copies?|variations?)",
        re.I,
    )
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 12):match.start()]
        suffix = text[match.end():match.end() + 6]
        if not re.search(r"(?:生成|输出|制作|做|来|给我|produce|generate|create|render)\s*$", prefix, re.I):
            continue
        if re.match(r"(?:参考|输入|附带|上传)", suffix):
            continue
        number = _creative_semantic_number(match.group(1))
        if number is not None:
            return int(number)
    return None


def _normalize_creative_image_number(value, intent_text=""):
    detected = _creative_count_from_text(intent_text)
    if detected is not None:
        return max(1, min(4, detected))
    try:
        number = int(float(value))
    except Exception:
        number = 1
    return max(1, min(4, number))


def _creative_duration_from_value(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value or "").strip().lower()
        match = re.search(
            r"(?<![\d.])([\d]+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)\s*半?\s*"
            r"(?:秒钟?|s(?:ec(?:onds?)?)?)\s*(半)?",
            text,
            re.I,
        )
        if match:
            number = _creative_semantic_number(match.group(1))
            if number is None:
                return None
            if match.group(2):
                number += 0.5
        else:
            number = _creative_semantic_number(text)
            if number is None:
                return None
    return max(0.1, min(120.0, round(float(number), 2)))


def _normalize_creative_video_duration(value, intent_text=""):
    text = str(intent_text or "")
    match = re.search(
        r"(?<![\d.])([\d]+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+)\s*半?\s*"
        r"(?:秒钟?|s(?:ec(?:onds?)?)?)\s*(半)?",
        text,
        re.I,
    )
    if match:
        number = _creative_semantic_number(match.group(1))
        if number is not None:
            if match.group(2):
                number += 0.5
            return max(0.1, min(120.0, round(float(number), 2)))
    return _creative_duration_from_value(value)


def _creative_video_duration_for_capability(value, capability):
    try:
        duration = float(value)
    except Exception:
        return None
    source = capability if isinstance(capability, dict) else {}
    try:
        lower = max(0.1, float(source.get("video_duration_min")))
    except Exception:
        lower = 0.1
    try:
        raw_upper = float(source.get("video_duration_max"))
        upper = min(120.0, raw_upper) if raw_upper > 0 else 120.0
    except Exception:
        upper = 120.0
    if upper < lower:
        upper = lower
    return max(lower, min(upper, round(duration, 2)))


def _normalize_generation_media_refs(value, available_media_refs=None):
    available = []
    available_types = {}
    for item in available_media_refs if isinstance(available_media_refs, list) else []:
        ref = _clean_text(item.get("ref") if isinstance(item, dict) else item)[:160]
        media_type = str(item.get("type") or "image").strip().lower() if isinstance(item, dict) else "image"
        if media_type not in CREATIVE_REFERENCE_MEDIA_LIMITS:
            media_type = "image"
        if ref and ref not in available:
            available.append(ref)
            available_types[ref] = media_type
    allowed = set(available)
    normalized = []
    raw_refs = value if isinstance(value, list) else []
    for item in raw_refs:
        ref = _clean_text(item.get("ref") if isinstance(item, dict) else item)[:160]
        if ref and ref in allowed and ref not in normalized:
            normalized.append(ref)
    return normalized, available


def _generation_media_type_map(available_media_refs=None):
    type_map = {}
    for item in available_media_refs if isinstance(available_media_refs, list) else []:
        ref = _clean_text(item.get("ref") if isinstance(item, dict) else item)[:160]
        media_type = str(item.get("type") or "image").strip().lower() if isinstance(item, dict) else "image"
        if ref and media_type in CREATIVE_REFERENCE_MEDIA_LIMITS and ref not in type_map:
            type_map[ref] = media_type
    return type_map


def _generation_media_counts(media_refs, available_media_refs=None):
    type_map = _generation_media_type_map(available_media_refs)
    counts = {media_type: 0 for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS}
    for ref in media_refs if isinstance(media_refs, list) else []:
        media_type = type_map.get(str(ref or "").strip(), "image")
        counts[media_type] += 1
    return counts


def _generation_media_refs_for_task(media_refs, task, available_media_refs=None):
    allowed_types = _generation_task_allowed_media_types(task)
    type_map = _generation_media_type_map(available_media_refs)
    return [
        ref for ref in (media_refs if isinstance(media_refs, list) else [])
        if type_map.get(str(ref or "").strip(), "image") in allowed_types
    ]


def _is_outfit_transfer_request(value):
    # Keep the same conservative clothing intent rules as canvas_workbench/utils.js.
    clothes = r"(?:衣服|服装|外套|夹克|衬衫|裙子|连衣裙|西装|裤子|上衣|套装)"
    pattern = re.compile(
        r"换装|换衣(?!服?(?:的)?(?:颜色|图案|材质))|服装迁移|衣服迁移|"
        rf"(?:穿上|换上|改穿|穿到|换到|换成|更换|替换).{{0,28}}{clothes}|{clothes}.{{0,28}}(?:穿上|换上|穿到|换到|换成|穿在)|"
        r"\b(?:outfit|clothing|clothes|garment)[-_ ]+(?:swap|transfer)\b|"
        r"\b(?:wear|put\s+on|swap|replace|transfer|change\s+into)\b.{0,40}\b(?:outfit|clothes|clothing|garment|coat|jacket|shirt|dress|suit|trousers|pants)\b|"
        r"\bput\b.{0,40}\b(?:outfit|clothes|clothing|garment|coat|jacket|shirt|dress|suit|trousers|pants)\b.{0,24}\bon(?:to)?\b|"
        r"\bdress\b.{0,40}\b(?:person|woman|man|character|model)\b", re.I,
    )
    attribute_edit = re.compile(
        rf"{clothes}(?:的|上(?:的)?)?(?:颜色|色彩|配色|材质|纹理|图案)|"
        r"(?:颜色|色彩|配色|材质|纹理|图案).{0,12}迁移|"
        r"\b(?:color|colour|texture|material|pattern)\s+transfer\b|"
        r"\b(?:change|replace|swap|transfer|apply|copy)\b.{0,45}\b(?:color|colour|texture|material|pattern)\b", re.I,
    )
    for part in re.split(r"[，,。.!?;；！？\n]|但是|但|并且|\b(?:and|but)\b", str(value or ""), flags=re.I):
        text = part.strip()
        match = pattern.search(text)
        if not match or attribute_edit.search(text):
            continue
        if not re.search(r"(?:不要|别|不用|不需要|无需|保持|保留|\b(?:keep|preserve|retain|not|never)\b|don't\b)", text[:match.start()], re.I):
            return True
    return False


SPECIALIZED_IMAGE_TASK_PATTERNS = (
    ("image_detail_enhance", re.compile(r"(?:修手|修脸|修眼|精修.{0,4}(?:手|脸|眼|细节)|修(?!改|图)(?:一下)?.{0,12}(?:手部|手指|手|面部|脸部|脸|五官|眼睛|眼部|眼)|(?:修复|改善|优化).{0,6}(?:手部|手指|面部|脸部|五官|眼睛|眼部)|(?:手部|手指|面部|脸部|五官|眼睛|眼部|眼).{0,8}(?:修(?:得|一下)?|精修|修复|改善|优化)|(?:fix|repair|enhance).{0,10}(?:hand|finger|face|eye)|detail enhancement)", re.I)),
    ("image_background_removal", re.compile(
        r"(?:去(?:掉|除)?|移除|删除|清除)(?:\s*(?:这(?:张图|个)?|图(?:片|像)?|照片|画面|原图|原来|原有|原始|"
        r"全部|所有|整个|多余|纯色|复杂|杂乱|周围|后面|[深浅淡亮暗]?[灰白黑蓝绿红黄紫粉棕橙]色?|的|中|里|上))*"
        r"\s*(?:背景(?![中里上的内外])|底色)|抠图|"
        r"\bremov(?:e|ing)\s+(?:(?:the|an?|original|existing|entire|solid|white|black|gray|grey|"
        r"unwanted|current|image|photo|picture)\s+)*background\b", re.I,
    )),
    ("image_outpaint", re.compile(r"\u6269\u56fe|\u6269\u5c55.{0,6}(?:\u753b\u5e03|\u753b\u9762|\u8fb9\u7f18)|outpaint", re.I)),
    ("image_upscale", re.compile(r"\u8d85\u5206|\u9ad8\u6e05\u5316|(?:\u653e\u5927|\u63d0\u9ad8|\u63d0\u5347).{0,8}(?:\u5206\u8fa8\u7387|\u6e05\u6670\u5ea6|\u50cf\u7d20)|upscal|super[-_ ]?resolution", re.I)),
    ("image_restore", re.compile(r"\u8001\u7167\u7247|(?:\u4fee\u590d|\u590d\u539f).{0,8}(?:\u7167\u7247|\u56fe\u7247|\u56fe\u50cf)|\u53bb\u5212\u75d5|photo restoration|restore.{0,8}(?:photo|image)", re.I)),
    ("image_relight", re.compile(r"\u91cd(?:\u65b0)?\u6253\u5149|\u6362.{0,4}\u5149|\u6539.{0,4}\u5149\u7167|relight|change.{0,8}light", re.I)),
    ("image_style_transfer", re.compile(r"\u98ce\u683c\u8fc1\u79fb|\u8fc1\u79fb.{0,6}\u98ce\u683c|style transfer", re.I)),
    ("image_face_swap", re.compile(r"\u6362\u8138|(?:\u6362\u6210|\u66ff\u6362).{0,12}(?:\u8138|\u4eba\u8138)|face[-_ ]?swap", re.I)),
    ("image_pose_extraction", re.compile(r"\u63d0\u53d6.{0,6}(?:\u59ff\u52bf|\u9aa8\u9abc)|(?:\u59ff\u52bf|\u9aa8\u9abc).{0,6}\u63d0\u53d6|pose extraction|skeleton", re.I)),
    ("image_pose_transfer", re.compile(r"\u59ff\u52bf\u8fc1\u79fb|\u52a8\u4f5c\u8fc1\u79fb|\u53c2\u8003.{0,6}\u59ff\u52bf|pose transfer|copy.{0,8}pose", re.I)),
    ("image_anime_to_real", re.compile(r"(?:\u52a8\u6f2b|\u4e8c\u6b21\u5143).{0,8}(?:\u771f\u4eba|\u5199\u5b9e)|anime[-_ ]?to[-_ ]?real", re.I)),
    ("image_view_synthesis", re.compile(r"\u591a\u89d2\u5ea6|\u591a\u89c6\u89d2|\u4e09\u89c6\u56fe|\u6362.{0,4}\u89d2\u5ea6|multi[-_ ]?angle|multi[-_ ]?view", re.I)),
    ("image_depth_estimation", re.compile(r"\u6df1\u5ea6\u56fe|\u4f30\u8ba1.{0,6}\u6df1\u5ea6|depth map|depth estimation", re.I)),
    ("image_expression_transfer", re.compile(r"\u8868\u60c5\u8fc1\u79fb|\u53c2\u8003.{0,6}\u8868\u60c5|expression transfer", re.I)),
    ("image_object_transfer", re.compile(
        r"物(?:体|品)迁移|物品替换|特征迁移|材质迁移|object transfer|feature transfer|material transfer|"
        r"\A(?=[\s\S]*(?:图\s*[一1]|第一张(?:图)?|(?:image|photo)\s*(?:1|one)|first\s+(?:image|photo)))"
        r"(?=[\s\S]*(?:图\s*[二2]|第二张(?:图)?|(?:image|photo)\s*(?:2|two)|second\s+(?:image|photo)))"
        r"(?=[\s\S]*(?:迁移|移到|放到|放入|替换|\b(?:transfer|move|replace|copy)\b))", re.I,
    )),
    ("image_object_removal", CREATIVE_OBJECT_REMOVAL_INTENT_RE),
)

GENERAL_IMAGE_EDIT_FALLBACK_TASKS = frozenset({
    "image_object_removal", "image_relight", "image_style_transfer",
})


def _creative_positive_intent(pattern, source):
    for match in re.finditer(pattern, source, re.I):
        prefix = source[max(0, match.start() - 18):match.start()]
        if not re.search(
            r"(?:不要|不需要|不用|无需|别|不|\b(?:not|never|don't|do not)\b)[^，。；,;.!?！？\n]{0,10}$",
            prefix, re.I,
        ):
            return True
    return False


def _is_general_background_edit_request(text):
    source = str(text or "")

    if _creative_positive_intent(
        r"透明(?:背景|底色|通道)|(?:背景|底色)[^，。；,;\n]{0,6}透明|"
        r"\btransparent\s+(?:background|png)\b|\balpha\s+(?:channel|matte)\b", source,
    ):
        return False
    return _creative_positive_intent(
        r"(?:更换|替换|换掉|改换|换成|改成|改为)[^，。；,;.!?！？\n]{0,12}(?:背景|墙面)|"
        r"(?:背景|墙面)[^，。；,;.!?！？\n]{0,12}(?:换成|改成|改为|变成|替换为|替换成|设置为)|"
        r"(?:移除|去除|擦除|删除)(?:处|后)[^，。；,;.!?！？\n]{0,12}(?:补全|填补|重建|修复)[^，。；,;.!?！？\n]{0,8}背景|"
        r"\b(?:replace|change|swap|repaint)\b[^,;.!?\n]{0,30}\b(?:background|wall)\b|"
        r"\b(?:fill|reconstruct|rebuild)\b[^,;.!?\n]{0,24}\bbackground\b", source,
    )


def _infer_specialized_generation_task(text):
    source = str(text or "").strip()
    if not source:
        return ""
    for task, pattern in SPECIALIZED_IMAGE_TASK_PATTERNS:
        if task == "image_object_transfer" and _is_outfit_transfer_request(source):
            return task
        if task == "image_background_removal":
            if _creative_positive_intent(pattern.pattern, source):
                return task
            continue
        if pattern.search(source):
            return task
    return ""


def _infer_video_generation_task(text, media_refs=None, available_media_refs=None):
    source = str(text or "").strip()
    refs = media_refs if isinstance(media_refs, list) else []
    if re.search(
        r"视频(?:消除|移除|去除|擦除|抹掉|删掉|物体移除)|"
        r"(?:消除|移除|去除|擦除|抹掉|删掉).{0,12}视频|"
        r"\b(?:video|temporal)\s+(?:object\s+)?(?:removal|remover|erase|inpaint)\b|"
        r"\bremove\b.{0,30}\b(?:object|person|subject)\b.{0,18}\bvideo\b",
        source,
        re.I,
    ):
        return "video_object_removal"
    if re.search(
        r"视频(?:扩图|扩展画布|空间扩展|画布扩展)|"
        r"(?:扩图|扩展画布|空间扩展).{0,12}视频|"
        r"\b(?:video\s+)?outpaint(?:ing)?\b|"
        r"\bextend\b.{0,24}\b(?:video\s+)?canvas\b",
        source,
        re.I,
    ):
        return "video_outpaint"
    timed_motion = (
        _creative_duration_from_value(source) is not None
        and CREATIVE_MOTION_INTENT_RE.search(source)
        and not CREATIVE_STILL_IMAGE_INTENT_RE.search(source)
    )
    if not source or not (VIDEO_GENERATION_INTENT_RE.search(source) or timed_motion):
        return ""
    counts = _generation_media_counts(refs, available_media_refs)
    if counts["video"]:
        return "video_audio_to_video"
    if counts["audio"] and counts["image"]:
        return "image_audio_to_video"
    if counts["audio"]:
        return "audio_to_video"
    if (counts["image"] <= 1 and re.search(r"(?<![a-z0-9])magi[ -]?2(?![a-z0-9])", source, re.I)
            and MAGI2_REFERENCE_INTENT.search(source) and not re.search(r"多参考|多图", source)):
        return "image_to_video"
    if counts["image"] > 1 or re.search(r"多参考|多图|reference[-_ ]?to[-_ ]?video|\br2v\b", source, re.I):
        return "multi_image_to_video"
    if counts["image"] or re.search(r"图生视频|image[-_ ]?to[-_ ]?video|\bi2v\b|参考图", source, re.I):
        return "image_to_video"
    return "text_to_video"


def _infer_music_generation_task(text, media_refs=None, available_media_refs=None):
    source = str(text or "").strip()
    if not source:
        return ""
    counts = _generation_media_counts(media_refs if isinstance(media_refs, list) else [], available_media_refs)
    if re.search(r"视频|短片|动画|画面|插画|海报|照片|朗读|配音|播报|\b(?:video|mv|image|photo|picture|illustration|tts|speech|voiceover)\b", source, re.I):
        return ""
    if not (counts["image"] or counts["video"]) and re.search(
        r"翻唱|\b(?:cover (?:this|the|that) (?:song|track)|(?:make|generate|record) (?:a )?cover (?:of|from))\b", source, re.I
    ):
        return "audio_to_music"
    if any(counts.values()):
        return ""
    if re.search(
        r"(?:写|作|编|谱|生成|创作|制作|来)(?:一首|一段|条|曲)?.{0,10}(?:歌|歌曲|音乐|纯音乐|配乐|旋律|曲子)|"
        r"\b(?:compose|generate|create|make|write)\s+(?:a\s+|an\s+)?(?:song|music|soundtrack|instrumental\s+track|melody)\b|"
        r"\btext[-_ ]?to[-_ ]?music\b|\bminimax[-_ ]?music",
        source,
        re.I,
    ):
        return "text_to_music"
    return ""


def _normalize_generation_task(value, media_refs, intent_text="", available_media_refs=None, *, infer_task=True):
    task_key = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    task = GENERATION_TASK_ALIASES.get(task_key, task_key)
    if task in {
        "video_upscale",
        "video_extend",
        "video_object_removal",
        "video_outpaint",
    } or (not infer_task and task in GENERATION_TASKS):
        return task
    counts = _generation_media_counts(media_refs, available_media_refs)
    inferred_task = _infer_specialized_generation_task(intent_text)
    if _is_general_background_edit_request(intent_text):
        if task not in GENERATION_TASKS or task in {
            "text_to_image", "image_edit", "multi_image_edit", "image_background_removal", "image_object_removal",
        }:
            task = "image_edit"
            inferred_task = "image_edit"
    if inferred_task == "image_object_transfer" and _is_outfit_transfer_request(intent_text) and counts["image"] < 2:
        donor_reference = re.search(
            r"服装迁移|衣服迁移|参考图|(?:另一|第二|第\s*2)\s*张|图\s*[二2]|"
            r"\b(?:image|photo|picture)\s*(?:2|two)\b|\bsecond\s+(?:image|photo|picture)\b|"
            r"\b(?:outfit|clothing|clothes|garment)[-_ ]+transfer\b|"
            r"\b(?:reference|donor)\s+(?:image|photo|picture|outfit|clothing|garment)\b",
            str(intent_text or ""), re.I,
        )
        # A text-described outfit needs a base image, not an invented clothing reference.
        if not donor_reference:
            inferred_task = "image_edit"
    inferred_video_task = _infer_video_generation_task(intent_text, media_refs, available_media_refs)
    inferred_music_task = _infer_music_generation_task(intent_text, media_refs, available_media_refs)
    if task not in GENERATION_TASKS:
        image_count = counts["image"]
        task = inferred_video_task or inferred_music_task or inferred_task or ("multi_image_edit" if image_count > 1 else "image_edit" if image_count else "text_to_image")
    elif inferred_video_task and task in {"text_to_image", "image_edit", "multi_image_edit"}:
        task = inferred_video_task
    elif inferred_music_task and task == "text_to_image":
        task = inferred_music_task
    elif inferred_task and task in {"text_to_image", "image_edit", "multi_image_edit"}:
        task = inferred_task
    if not media_refs:
        return task
    if (
        task in VIDEO_GENERATION_TASKS
        and task not in {"video_edit", "video_object_removal", "video_outpaint"}
        and counts["video"]
    ):
        return "video_audio_to_video"
    if task in {"text_to_video", "image_to_video", "multi_image_to_video"} and counts["audio"]:
        return "image_audio_to_video" if counts["image"] else "audio_to_video"
    if task == "text_to_video":
        return "multi_image_to_video" if counts["image"] > 1 else "image_to_video" if counts["image"] else task
    if task == "image_to_video" and counts["image"] > 1:
        return "multi_image_to_video"
    if task == "multi_image_to_video" and counts["image"] == 1:
        return "image_to_video"
    if task == "text_to_image":
        return "multi_image_edit" if counts["image"] > 1 else "image_edit" if counts["image"] else task
    if task == "image_edit" and counts["image"] > 1:
        return "multi_image_edit"
    if task == "multi_image_edit" and counts["image"] == 1:
        return "image_edit"
    return task


def _generation_task_output_type(task):
    normalized = str(task or "").strip().lower()
    if normalized in VIDEO_GENERATION_TASKS:
        return "video"
    if normalized in AUDIO_GENERATION_TASKS:
        return "audio"
    return "image"


def _generation_media_limits(preset, preset_capabilities, default=None):
    capability = _preset_capability_map(preset_capabilities).get(str(preset or "").strip().lower())
    defaults = default if isinstance(default, dict) else CREATIVE_REFERENCE_MEDIA_LIMITS
    limits = {}
    for media_type, hard_limit in CREATIVE_REFERENCE_MEDIA_LIMITS.items():
        raw_value = capability.get(f"max_{media_type}s") if capability else defaults.get(media_type)
        try:
            limits[media_type] = max(0, min(hard_limit, int(raw_value or 0)))
        except Exception:
            limits[media_type] = 0
    return limits


def _generation_media_limit(preset, preset_capabilities, default=9):
    return _generation_media_limits(
        preset,
        preset_capabilities,
        {"image": default, "video": 0, "audio": 0},
    )["image"]


def _limit_generation_media_refs(media_refs, available_media_refs, limits):
    type_map = _generation_media_type_map(available_media_refs)
    normalized_limits = {
        media_type: max(0, min(CREATIVE_REFERENCE_MEDIA_LIMITS[media_type], int((limits or {}).get(media_type) or 0)))
        for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS
    }
    counts = {media_type: 0 for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS}
    limited = []
    for ref in media_refs if isinstance(media_refs, list) else []:
        media_type = type_map.get(str(ref or "").strip(), "image")
        if counts[media_type] >= normalized_limits[media_type]:
            continue
        counts[media_type] += 1
        limited.append(ref)
    return limited


def _preset_supports_generation_task(preset, task, media_counts, preset_capabilities):
    capability = _preset_capability_map(preset_capabilities).get(str(preset or "").strip().lower())
    if not capability or capability.get("output_type") != _generation_task_output_type(task):
        return False
    normalized_task = str(task or "").strip().lower().replace("-", "_")
    supported_tasks = capability.get("supported_tasks") if isinstance(capability.get("supported_tasks"), list) else []
    if normalized_task not in supported_tasks:
        return False
    return _capability_accepts_media_counts(capability, normalized_task, media_counts)


def _preset_model_status(capability):
    status = str(capability.get("model_status") or "").strip().lower() if isinstance(capability, dict) else ""
    return status if status in {"ready", "missing", "unknown"} else "unknown"


def _preset_requires_manual_interaction(capability):
    requirements = capability.get("interaction_requirements") if isinstance(capability, dict) else []
    return bool(requirements) if isinstance(requirements, list) else False


GENERATION_PRESET_PRIORITIES = {
    "text_to_image": ("MOSS-Image", "MOSS-Turbo", "Z-imageT", "Krea2-Turbo", "MiniMax-H3(R2I)", "QwenNSFW", "Anima"),
    "text_to_video": ("MiniMax-H3(T2V)", "Wan(T2V)", "LTX(T2V)", "Wan-TTP"),
    "image_to_video": ("MiniMax-H3(I2V)", "MiniMax-H3(R2V)", "Wan(I2V)", "Dasiwa(I2V)", "LTX(I2V)"),
    "multi_image_to_video": ("MiniMax-H3(R2V)", "MiniMax-H3(I2V)", "Wan(I2V)", "Dasiwa(I2V)"),
    "audio_to_video": ("MiniMax-H3(R2V)", "LTX(TA2V)", "LTX(IA2V)"),
    "image_audio_to_video": ("MiniMax-H3(R2V)", "LTX(IA2V)"),
    "video_audio_to_video": ("MiniMax-H3(R2V)",),
    "video_extend": ("MiniMax-H3(R2C)",),
    "video_object_removal": ("MiniMax-H3(Remover)",),
    "video_outpaint": ("MiniMax-H3(Outpaint)",),
    "image_upscale": ("Z-TTP", "Ideogram4.6 Restore", "Wan-TTP"),
    "image_restore": ("Imagerepair+", "Ideogram4.6 Restore", "Qwen2.1-Edit", "OneKeyKontext"),
    "image_edit": ("Qwen2.1-Edit", "MiniMax-H3(R2I)", "QwenEdit+", "Flux2-KleinEdit", "Krea2-ImageEdit", "QwenNSFW", "Bernini-ImageEdit", "OneKeyKontext"),
    "multi_image_edit": ("Qwen2.1-Edit", "MiniMax-H3(R2I)", "QwenEdit+", "Flux2-KleinEdit", "Krea2-ImageEdit", "QwenNSFW", "Bernini-ImageEdit", "OneKeyKontext"),
    "image_detail_enhance": ("Z-imageT", "Anima", "Flux2-Klein", "Qwen2512", "Wan(T2I)", "Flux1-dev", "Illustrious(OB)", "Illustrious(MiaoKa)", "ChenkinXL", "SD1.5"),
    "image_background_removal": ("Removebg", "OneKeyKontext"),
    "image_object_removal": ("QwenEraser", "Qwen2.1-Edit", "Flux2-KleinEdit", "Krea2-ImageEdit", "OneKeyKontext", "Eraser"),
    "image_object_transfer": ("Qwen2.1-Edit", "QwenEdit+", "Flux2-KleinEdit", "Krea2-ImageEdit", "Bernini-ImageEdit", "MiniMax-H3(R2I)", "OneKeyKontext", "Swap+"),
    "image_outpaint": ("QwenOutpaint", "OneKey-Outpaint"),
    "image_relight": ("Relight", "Flux2-AngleLight", "Qwen2.1-Edit", "OneKeyKontext"),
    "image_style_transfer": ("StyleTransfer+", "Qwen2.1-Edit"),
    "image_face_swap": ("QwenFaceSwap", "Qwen2.1-Edit", "Swapface"),
    "image_pose_transfer": ("QwenPose", "MiniMax-H3(Pose)", "Anima-Pose", "Qwen2.1-Edit"),
    "image_pose_extraction": ("OneKeyPose",),
    "image_anime_to_real": ("Flux2-A2R", "Krea2-A2R", "QwenA2R", "Qwen2.1-Edit"),
    "image_view_synthesis": ("QwenMultiAngle", "Qwen2.1-Edit", "OneKeyKontext"),
    "image_depth_estimation": ("Depthstatue", "OneKeyKontext"),
    "image_expression_transfer": ("LivePortrait Exp", "Qwen2.1-Edit"),
    "text_to_music": ("MiniMax-Music3",),
    "audio_to_music": ("YuE2(Cover)",),
}


def _generation_preset_priorities(task, instruction=""):
    priorities = GENERATION_PRESET_PRIORITIES.get(task) or (
        ("Qwen2.1-Edit", "MiniMax-H3(R2I)", "QwenEdit+", "Flux2-KleinEdit", "Krea2-ImageEdit", "QwenNSFW", "Bernini-ImageEdit", "OneKeyKontext")
        if task in {"image_edit", "multi_image_edit"}
        else ("Z-imageT", "Anima")
    )
    if task == "image_object_transfer" and _is_outfit_transfer_request(instruction):
        return ("QwenOutfitSwap", *priorities)
    return priorities


def _capability_route_rows(capability, task):
    if not isinstance(capability, dict) or capability.get("output_type") != _generation_task_output_type(task):
        return []
    preset_tasks = capability.get("supported_tasks") if isinstance(capability.get("supported_tasks"), list) else []
    themes = capability.get("themes") if isinstance(capability.get("themes"), list) else []
    per_theme = capability.get("per_theme") if isinstance(capability.get("per_theme"), dict) else {}
    default_theme = str(capability.get("default_theme") or (themes[0] if themes else "")).strip()
    rows = []
    for theme in themes:
        info = per_theme.get(theme) if isinstance(per_theme.get(theme), dict) else {}
        theme_tasks = info.get("supported_tasks") if isinstance(info.get("supported_tasks"), list) else []
        if theme_tasks and task in theme_tasks:
            rows.append({"theme": theme, "task_method": str(info.get("task_method") or "").strip(), "classic_mode": "", "specialized": True})
    if rows:
        return rows
    if task not in preset_tasks:
        return []
    info = per_theme.get(default_theme) if isinstance(per_theme.get(default_theme), dict) else {}
    task_modes = capability.get("task_modes") if isinstance(capability.get("task_modes"), dict) else {}
    return [{
        "theme": default_theme,
        "task_method": str(info.get("task_method") or capability.get("task_method") or "").strip(),
        "classic_mode": str(task_modes.get(task) or "").strip(),
        "specialized": False,
    }]


def _capability_accepts_image_count(capability, task, image_count):
    return _capability_accepts_media_counts(capability, task, image_count)


_PRESET_DIRECTIVE = re.compile(
    r"(?:使用|采用|选用|选择|指定|改用|换用|换成|改成|切换到|调用|通过|用|选|"
    r"\b(?:use|using|choose|select|switch\s+to)\s+(?:the\s+)?)"
    r"""[ \t]*["'“‘「【]?[ \t]*(?P<name>moss[ ]+(?:image|turbo|edit|reference)(?![a-z0-9_-])|"""
    r"[a-z0-9][a-z0-9._+()-]{0,119})(?![a-z0-9_-])",
    re.I)


def preset_directives(message):
    """Extract directed names, not just any preset mentioned in the scene."""
    text = str(message or "")
    for match in _PRESET_DIRECTIVE.finditer(text):
        if re.search(r"(?:不(?:要|再|想|需要)?|无需|别(?:再)?|避免|\b(?:not|never|don't))\s*$",
                     text[max(0, match.start()-30):match.start()], re.I):
            continue
        if re.match(r"\s*(?:还是|或者|或是|对比|比较|\bor\b)", text[match.end():], re.I):
            continue
        name = match["name"].rstrip(".")
        if name.casefold() not in ("studio", "simpaistudio", "comfyd", "api", "a", "an", "the"):
            yield name


def preset_choices(names, catalog=()):
    """The last recognized choice wins; later camera or style directions are not presets."""
    moss = PRESET_FAMILY_ALIASES["moss"]
    for name in reversed(tuple(names)):
        key = name.casefold()
        if key == "moss":
            return moss
        normalized = re.sub(r"[-_ ]", "", key)
        for preset in moss:
            if normalized == preset.replace("-", "").casefold():
                return (preset,)
        if key in catalog and key not in {"onekeykontext", "generalapiimage"}:
            return (name,)
    return ()


def _explicit_preset_family(message):
    source = str(message or "")
    for alias in PRESET_FAMILY_ALIASES:
        if alias == "moss":  # Handled by preset_choices, including the specific variant.
            continue
        escaped = re.escape(alias)
        patterns = (
            rf"(?:用|使用|选用|选择|改用|换用|通过)\s*{escaped}(?:\s*2)?(?:\b|(?=[\u3400-\u9fff]))",
            rf"(?<![a-z0-9]){escaped}(?:\s*2)?\s*(?:生成|生图|视频|影片|短片|画|制作|创建|修改|编辑|修图|处理)",
            rf"\b(?:use|using|with|via|choose|select|switch\s+to)\s+(?:the\s+)?{escaped}(?:\s*2)?\b",
        )
        if any(re.search(pattern, source, re.I) for pattern in patterns):
            return alias
    return ""


def _preset_family_names(preset):
    wanted = str(preset or "").strip().lower()
    for names in PRESET_FAMILY_ALIASES.values():
        if wanted in {name.lower() for name in names}:
            return names
    return ()


def _explicit_h3_preset_selection(user_message, preset_capabilities=None):
    source = str(user_message or "")
    mentioned = set()
    selected = set()
    custom_names = [
        str(item.get("name") or "").strip()
        for item in (preset_capabilities or []) if isinstance(item, dict)
        and str(item.get("name") or "").strip().endswith(".")
        and h3_search_names(str(item.get("name") or "").strip()[:-1])
    ]
    for preset_id in H3_LEGACY_NAMES:
        for name in h3_search_names(preset_id):
            for match in re.finditer(re.escape(name), source, re.I):
                end = source[match.end():]
                mentioned.add(preset_id)
                if end and not re.match(r"(?:[\s，。！？,.!?；;、：:）)\]】\"']|预置|预设|生成|制作|做|画|来|处理|编辑|续写|进行|的|和|与|以及|还是|或者|或是)", end):
                    continue
                if any(source[match.start():].casefold().startswith(custom.casefold()) for custom in custom_names):
                    continue
                prefix = source[max(0, match.start() - 35):match.start()]
                if re.search(r"(?:不(?:想|希望|打算|要|需要|再)?|无需|别(?:再)?|避免)\s*(?:使用|采用|选用|选择|指定|用|选)?\s*[\"'“‘]*\s*$|(?:without|(?:don't|do not|never|not)\s+(?:use|choose|select))\s*[\"'“‘]*\s*$", prefix, re.I):
                    continue
                before = re.search(r"(?:使用|采用|选用|选择|指定|改用|换用|切换到|切换为|试用|用|选|use|using|choose|select|with)\s*[\"'“‘]*\s*$", prefix, re.I)
                after = re.match(r"\s*(?:预置|预设)?\s*(?:来|去)?\s*(?:生成|制作|创建|生图|处理|编辑|续写|generate|create|edit)", end, re.I)
                if before or after or source.strip() == name:
                    selected.add(preset_id)
    if len(mentioned) > 1 and re.search(r"还是|或者|或是|比较|对比|区别|哪个好|\bor\b", source, re.I):
        clauses = [part.strip() for part in re.split(r"[，,。.!！？；;\n]", source) if part.strip()]
        if len(clauses) > 1:
            last_selection, _ = _explicit_h3_preset_selection(clauses[-1], preset_capabilities)
            if last_selection:
                return last_selection, mentioned
        return "", mentioned
    if len(selected) != 1:
        return "", mentioned
    return next(iter(selected)), mentioned


def _explicit_preset_hint(value, user_message, preset_capabilities, task="", media_counts=None):
    hint = re.sub(r"[\x00-\x1f\x7f]+", "", str(value or "")).strip()[:120]
    message = str(user_message or "").lower()
    capability_map = _preset_capability_map(preset_capabilities)
    capability = capability_map.get(hint.lower())
    h3_selection, h3_mentions = _explicit_h3_preset_selection(user_message, preset_capabilities)
    if h3_selection:
        selected = capability_map.get(h3_selection.lower())
        return str(selected.get("name") or "").strip() if selected else ""
    explicit = _directed_presets(user_message, capability_map)
    if not explicit and capability and hint.lower() in message and str(capability.get("name") or "") not in H3_LEGACY_NAMES:
        return str(capability.get("name") or hint).strip()

    family = _explicit_preset_family(user_message) if not explicit else ""
    if family in MAGI2_FAMILY and MAGI2_REFERENCE_INTENT.search(message):
        explicit = ["MAGI-2(R2V)"]
    if h3_mentions and family in {"h3", "minimax-h3", "minimax h3"}:
        return ""
    if not family and not explicit:
        return ""
    candidates = [
        capability_map.get(name.lower())
        for name in (explicit or PRESET_FAMILY_ALIASES.get(family, ()))
    ]
    candidates = [item for item in candidates if isinstance(item, dict)]
    if task:
        matching = [
            item for item in candidates
            if _preset_supports_generation_task(
                item.get("name"), task, media_counts, preset_capabilities
            )
        ]
        if matching:
            candidates = matching
    return str(candidates[0].get("name") or "").strip() if candidates else ""


def _directed_presets(message, capability_map):
    def eligible(name):
        capability = capability_map.get(name.casefold(), {})
        return capability.get("name") not in H3_LEGACY_NAMES and capability.get("automatic_routing") is not False

    return preset_choices(filter(eligible, preset_directives(message)), capability_map)


def _parameter_profile_by_name(value, parameter_profiles, preset=""):
    name = re.sub(r"[\x00-\x1f\x7f]+", "", str(value or "")).strip()[:200]
    wanted_preset = str(preset or "").strip().casefold()
    if not name:
        return None
    matches = [
        item for item in (parameter_profiles if isinstance(parameter_profiles, list) else [])
        if isinstance(item, dict)
        and str(item.get("name") or "").strip().casefold() == name.casefold()
        and (not wanted_preset or str(item.get("preset") or "").strip().casefold() == wanted_preset)
    ]
    exact = [item for item in matches if str(item.get("name") or "").strip() == name]
    if exact:
        matches = exact
    return dict(matches[0]) if len(matches) == 1 else None


def _task_method_key(value):
    text = str(value or "").strip().lower()
    return text[len("scene_"):] if text.startswith("scene_") else text


def _message_explicitly_uses_parameter_profile(name, user_message, *, exact_case=False):
    profile_name = str(name or "").strip()
    message = str(user_message or "")
    if not profile_name or (profile_name not in message if exact_case else profile_name.casefold() not in message.casefold()):
        return False
    escaped = re.escape(profile_name)
    if exact_case:
        escaped = rf"(?-i:{escaped})"
    if re.match(r"[A-Za-z0-9]", profile_name):
        escaped = r"(?<![A-Za-z0-9])" + escaped
    if re.search(r"[A-Za-z0-9]$", profile_name):
        escaped += r"(?![A-Za-z0-9])"
    patterns = (
        rf"(?:用|使用|采用|调用|选用|选择|改用|换用|按照|按|设为|固定为|继续用).{{0,8}}{escaped}",
        rf"{escaped}.{{0,8}}(?:参数|配置|预设|方案|生成|生图|修图|编辑)",
        rf"\b(?:use|using|with|apply|choose|select|switch\s+to).{{0,12}}{escaped}\b",
        rf"\b{escaped}\s+(?:profile|preset|settings?)\b",
    )
    return any(re.search(pattern, message, re.I) for pattern in patterns)


def _explicit_parameter_profile_hint(value, user_message, parameter_profiles, preset=""):
    profiles = [item for item in (parameter_profiles or []) if isinstance(item, dict)]
    hinted_name = re.sub(r"[\x00-\x1f\x7f]+", "", str(value or "")).strip()[:200]
    if hinted_name and _message_explicitly_uses_parameter_profile(hinted_name, user_message):
        variants = {
            str(item.get("name") or "").strip() for item in profiles
            if str(item.get("name") or "").strip().casefold() == hinted_name.casefold()
            and (not preset or str(item.get("preset") or "").strip().casefold() == str(preset).strip().casefold())
        }
        if len(variants) <= 1 or _message_explicitly_uses_parameter_profile(hinted_name, user_message, exact_case=True):
            match = _parameter_profile_by_name(hinted_name, profiles, preset)
            if not match and variants:
                return None, hinted_name, "parameter_profile_ambiguous"
            return match, hinted_name, "" if match else "parameter_profile_missing"
    named = [
        item for item in profiles
        if _message_explicitly_uses_parameter_profile(item.get("name"), user_message)
        and (not preset or str(item.get("preset") or "").strip().casefold() == str(preset).strip().casefold())
    ]
    named.sort(key=lambda item: len(str(item.get("name") or "")), reverse=True)
    if not named:
        return None, "", ""
    longest = len(str(named[0].get("name") or ""))
    longest_matches = [item for item in named if len(str(item.get("name") or "")) == longest]
    if len({str(item.get("name") or "") for item in longest_matches}) > 1:
        exact = [item for item in longest_matches
                 if _message_explicitly_uses_parameter_profile(item.get("name"), user_message, exact_case=True)]
        if len(exact) == 1:
            longest_matches = exact
    if len(longest_matches) != 1:
        return None, str(longest_matches[0].get("name") or ""), "parameter_profile_ambiguous"
    return dict(longest_matches[0]), str(longest_matches[0].get("name") or ""), ""


def resolve_profile_hint(name, instruction, profiles, preset=""):
    """Resolve against visible versions only. Do not select a profile from stylistic similarity."""
    rows = [dict(row, preset=row.get("preset_id") or row.get("preset")) for row in profiles if isinstance(row, dict)]
    return _explicit_parameter_profile_hint(name, instruction, rows, preset)


def text_generation_request(instruction, task="", preset="", lang="cn", *, inputs=None):
    """Convert the chat intent to a sparse API request without overriding saved defaults."""
    request = normalize_creative_task_request({"instruction": instruction, "task": task},
                                              available_media_refs=inputs, user_message=instruction, infer_task=not task)
    plan = dict(instruction=instruction, task=request["task"], lang=lang)
    if inputs and request.get("reference_policy") != "none":
        plan["inputs"] = list(inputs)
    if preset:
        plan["preset_id"] = preset
    output = {}
    if _creative_count_from_text(instruction) is not None:
        output["count"] = request["image_number"]
    size = re.search(r"(?<!\d)(\d{3,5})\s*[xX×*]\s*(\d{3,5})(?!\d)", instruction)
    if size:
        output.update(width=int(size[1]), height=int(size[2]))
    elif request["aspect_ratio"] != "auto":
        output["aspect_ratio"] = request["aspect_ratio"]
    if output:
        plan["output"] = output
    return plan, bool(request.get("parameter_profile_selection_required"))


def _explicit_creative_style(value, user_message, has_explicit_preset=False):
    style = str(value or "").strip().lower()
    if style not in {"anime", "realistic", "auto", "custom"}:
        return ""
    if has_explicit_preset:
        return style or "custom"
    message = str(user_message or "")
    patterns = {
        "anime": r"(?:anime|动漫|二次元|动画风)",
        "realistic": r"(?:realistic|photoreal|写实|真人|摄影风)",
        "auto": r"(?:agent.{0,8}(?:decide|选择|决定)|自动选择|你来决定|交给\s*agent)",
    }
    return style if style in patterns and re.search(patterns[style], message, re.I) else ""


OUTPAINT_DEFAULT_PERCENT = 15
OUTPAINT_DIRECTIONS = ("up", "down", "left", "right")
OUTPAINT_DIRECTION_PATTERNS = {
    "up": r"(?:向?上(?:方|边|侧)?|顶部|top|up(?:ward)?)",
    "down": r"(?:向?下(?:方|边|侧)?|底部|bottom|down(?:ward)?)",
    "left": r"(?:向?左(?:方|边|侧)?|left)",
    "right": r"(?:向?右(?:方|边|侧)?|right)",
}


def _outpaint_percent(value, maximum=100):
    try:
        return max(0, min(int(maximum), int(round(float(value)))))
    except Exception:
        return 0


def _normalize_outpaint_intent(value, intent_text="", maximum=100):
    source = value if isinstance(value, dict) else {}
    normalized = {
        direction: _outpaint_percent(source.get(direction), maximum)
        for direction in OUTPAINT_DIRECTIONS
    }
    text = str(intent_text or "")
    selected = set()
    if re.search(r"(?:左右|横向|两侧|both sides|horizontal)", text, re.I):
        selected.update(("left", "right"))
    if re.search(r"(?:上下|纵向|顶部和底部|top and bottom|vertical)", text, re.I):
        selected.update(("up", "down"))
    for direction, pattern in OUTPAINT_DIRECTION_PATTERNS.items():
        if re.search(pattern, text, re.I):
            selected.add(direction)
    if re.search(r"(?:四周|四边|周围|所有方向|all directions|all sides)", text, re.I):
        selected.update(OUTPAINT_DIRECTIONS)
    if any(normalized.values()) and not selected:
        return normalized
    if not selected:
        selected.update(OUTPAINT_DIRECTIONS)

    generic_match = re.search(r"(?:扩图|外扩|扩展|outpaint|extend).{0,12}?(\d{1,3}(?:\.\d+)?)\s*%", text, re.I)
    generic_percent = (
        _outpaint_percent(generic_match.group(1), maximum)
        if generic_match else OUTPAINT_DEFAULT_PERCENT
    )
    for direction in selected:
        pattern = OUTPAINT_DIRECTION_PATTERNS[direction]
        directional_match = re.search(
            rf"(?:{pattern}).{{0,12}}?(\d{{1,3}}(?:\.\d+)?)\s*%|(\d{{1,3}}(?:\.\d+)?)\s*%.{{0,12}}?(?:{pattern})",
            text,
            re.I,
        )
        explicit = next((group for group in directional_match.groups() if group is not None), None) if directional_match else None
        normalized[direction] = (
            _outpaint_percent(explicit, maximum)
            if explicit is not None else normalized[direction] or generic_percent
        )
    for direction in set(OUTPAINT_DIRECTIONS) - selected:
        normalized[direction] = 0
    if not any(normalized.values()):
        normalized = {direction: OUTPAINT_DEFAULT_PERCENT for direction in OUTPAINT_DIRECTIONS}
    return normalized


ENHANCE_TARGET_PATTERNS = {
    "face": re.compile(r"(?:脸|面部|脸部|五官|face)", re.I),
    "hand": re.compile(r"(?:手|手部|手指|hand|finger)", re.I),
    "eye": re.compile(r"(?:眼|眼睛|眼部|eye)", re.I),
}


def _normalize_enhance_targets(value, intent_text=""):
    source = value if isinstance(value, (list, tuple)) else [value] if isinstance(value, str) else []
    aliases = {
        "face": "face", "facial": "face", "脸": "face", "面部": "face", "脸部": "face", "五官": "face",
        "hand": "hand", "hands": "hand", "finger": "hand", "fingers": "hand", "手": "hand", "手部": "hand", "手指": "hand",
        "eye": "eye", "eyes": "eye", "眼": "eye", "眼睛": "eye", "眼部": "eye",
    }
    targets = []
    for raw in source:
        target = aliases.get(str(raw or "").strip().lower())
        if target and target not in targets:
            targets.append(target)
    text = str(intent_text or "")
    for target, pattern in ENHANCE_TARGET_PATTERNS.items():
        if pattern.search(text) and target not in targets:
            targets.append(target)
    return targets or ["face", "hand", "eye"]


def normalize_creative_task_request(item, available_media_refs=None, user_message="", *, infer_task=True):
    source = item if isinstance(item, dict) else {}
    instruction = str(
        source.get("instruction")
        or source.get("prompt")
        or source.get("text")
        or source.get("positive_prompt")
        or ""
    ).strip()
    refs, available = _normalize_generation_media_refs(
        source.get("media_refs") or source.get("input_refs"),
        available_media_refs,
    )
    ignore_references = (
        source.get("reference_policy") == "none"
        or bool(CREATIVE_REFERENCE_OPT_OUT_RE.search(str(user_message or "")))
    )
    if ignore_references:
        refs = []
        available = []
    elif not refs and available:
        # Attachments belong to the request even when the model omits their IDs.
        refs = _limit_generation_media_refs(
            list(available), available_media_refs, CREATIVE_REFERENCE_MEDIA_LIMITS,
        )
    intent_text = "\n".join(part for part in (user_message, instruction) if part)
    task = _normalize_generation_task(
        source.get("task") or source.get("task_type"),
        refs,
        intent_text,
        available_media_refs,
        infer_task=infer_task,
    )
    if infer_task and task == "text_to_image" and CREATIVE_EDIT_INTENT_RE.search(intent_text):
        image_count = _generation_media_counts(available, available_media_refs)["image"]
        task = "multi_image_edit" if image_count > 1 else "image_edit"
    if not refs and available and (task not in TEXT_GENERATION_TASKS or task == "text_to_video"):
        refs = (
            list(available)
            if task in VIDEO_GENERATION_TASKS
            else _generation_media_refs_for_task(available, task, available_media_refs)
        )
        refs = _limit_generation_media_refs(refs, available_media_refs, CREATIVE_REFERENCE_MEDIA_LIMITS)
        task = _normalize_generation_task(task, refs, user_message or instruction, available_media_refs, infer_task=infer_task)
    refs = _generation_media_refs_for_task(refs, task, available_media_refs)
    outpaint = _normalize_outpaint_intent(
        source.get("outpaint") or source.get("outpaint_percentages"),
        intent_text,
    ) if task == "image_outpaint" else (
        _normalize_outpaint_intent(
            source.get("outpaint") or source.get("outpaint_percentages"),
            intent_text,
            maximum=200,
        ) if task == "video_outpaint" else {}
    )
    request = {
        "task": task,
        "media_refs": refs,
        "instruction": instruction,
        "preset_hint": str(source.get("preset_hint") or source.get("preset") or source.get("preset_name") or "").strip()[:120],
        "aspect_ratio": _normalize_creative_aspect_ratio(
            source.get("aspect_ratio") or source.get("aspect") or source.get("ratio"),
            intent_text,
        ),
        "image_number": _normalize_creative_image_number(
            source.get("image_number") or source.get("count") or source.get("images"),
            intent_text,
        ),
    }
    if ignore_references:
        request["reference_policy"] = "none"
    if task in VIDEO_GENERATION_TASKS and task != "video_upscale":
        duration = _normalize_creative_video_duration(
            source.get("video_duration")
            or source.get("duration_seconds")
            or source.get("duration")
            or source.get("seconds"),
            intent_text,
        )
        if duration is not None:
            request["video_duration"] = duration
    parameter_profile_hint = str(
        source.get("parameter_profile_hint") or source.get("parameter_profile") or source.get("profile") or ""
    ).strip()[:200]
    if parameter_profile_hint:
        request["parameter_profile_hint"] = parameter_profile_hint
    choosing_profile = bool(
        re.search(r"参数(?:预设|方案)|parameter\s+profiles?", str(user_message or ""), re.I)
        and re.search(r"(?:让我|供我|我来|我先|由我).{0,16}(?:选|挑)|(?:选好|选完|选定|选择)后|(?:let me|for me to|after I|once I).{0,24}(?:choose|select|pick)", str(user_message or ""), re.I)
    )
    if source.get("parameter_profile_selection_required") is True or choosing_profile:
        request["parameter_profile_selection_required"] = True
    if outpaint:
        request["outpaint"] = outpaint
    if task == "image_detail_enhance":
        request["enhance_targets"] = _normalize_enhance_targets(
            source.get("enhance_targets") or source.get("targets"),
            intent_text,
        )
    return request


def compile_creative_execution_plan(
    task_request,
    preset_capabilities=None,
    available_media_refs=None,
    preferred_preset="",
    user_message="",
    parameter_profiles=None,
    preferred_parameter_profile="",
    infer_task=True,
    honor_user_preset_selection=True,
    honor_lora_intent=True,
):
    request = normalize_creative_task_request(task_request, available_media_refs, user_message, infer_task=infer_task)
    capabilities = [item for item in (preset_capabilities or []) if isinstance(item, dict)]
    refs = request["media_refs"]
    task = request["task"]
    media_counts = _generation_media_counts(refs, available_media_refs)
    intent_text = "\n".join(part for part in (user_message, request.get("instruction")) if part)
    route_rows = []
    for order, capability in enumerate(capabilities):
        for route in _capability_route_rows(capability, task):
            route_rows.append({"capability": capability, "order": order, **route})

    preferred = str(preferred_preset or "").strip()
    hint = _explicit_preset_hint(
        request.get("preset_hint"), user_message, capabilities, task, media_counts
    ) if honor_user_preset_selection else ""
    explicit_h3 = _explicit_h3_preset_selection(user_message, capabilities)[0] if honor_user_preset_selection else ""
    required_names = ()
    if honor_user_preset_selection:
        required_names = (explicit_h3,) if explicit_h3 else _directed_presets(user_message, _preset_capability_map(capabilities))
    required_ids = {name.casefold() for name in required_names}
    explicit_profile, requested_profile_name, profile_error = resolve_profile_hint(
        request.get("parameter_profile_hint"),
        user_message,
        parameter_profiles or [],
        hint,
    )
    if (honor_lora_intent and agent_lora_intent.requests_saved_profiles(user_message)
            and not explicit_profile and not requested_profile_name):
        request["parameter_profile_selection_required"] = True
    session_profile = None
    if (not explicit_profile and not requested_profile_name and preferred_parameter_profile
            and (not required_ids or preferred.casefold() in required_ids)):
        session_profile = _parameter_profile_by_name(
            preferred_parameter_profile,
            parameter_profiles,
            preferred,
        )
        if not session_profile:
            requested_profile_name = str(preferred_parameter_profile or "").strip()[:200]
            profile_error = "parameter_profile_missing"
    selected_profile = explicit_profile or session_profile
    if request.get("parameter_profile_selection_required"):
        explicit_profile, session_profile, selected_profile = None, None, None
        requested_profile_name, profile_error = "", ""
    parameter_profile_source = "request_hint" if explicit_profile else "session_preference" if session_profile else ""
    requested_preset = str((selected_profile or {}).get("preset") or hint or preferred).strip()
    if required_ids and not selected_profile:
        route_rows = [
            route for route in route_rows
            if str(route["capability"].get("name") or "").casefold() in required_ids
        ]
    route_rows = [
        route for route in route_rows
        if (route["capability"].get("automatic_routing") is not False
            and str(route["capability"].get("name") or "").casefold() != "onekeykontext")
        or str(route["capability"].get("name") or "").casefold() == requested_preset.casefold()
    ]

    if task == "image_object_transfer" and not _is_outfit_transfer_request(intent_text):
        route_rows = [
            route for route in route_rows
            if str(route["capability"].get("name") or "").lower() != "qwenoutfitswap"
            or requested_preset.lower() == "qwenoutfitswap"
        ]
    candidates = [
        route for route in route_rows
        if _capability_accepts_media_counts(route["capability"], task, media_counts)
    ]
    status = "ready"
    if not candidates:
        candidates = [
            route for route in route_rows
            if _capability_media_counts_can_complete(route["capability"], task, media_counts)
        ]
        if candidates:
            status = "needs_media"
    if not refs and any(_generation_task_media_requirements(task).values()) and candidates:
        status = "needs_media"

    if profile_error:
        return {
            "schema": "simpai.execution_plan.v1",
            "status": "parameter_profile_missing",
            "task": task,
            "preset": requested_preset,
            "theme": "",
            "task_method": "",
            "media_bindings": [],
            "interaction_requirements": [],
            "model_status": "unknown",
            "preset_source": "request_hint" if request.get("parameter_profile_hint") else "session_preference",
            "parameter_profile": requested_profile_name,
            "parameter_profile_source": "request_hint" if request.get("parameter_profile_hint") else "session_preference",
            "parameter_overrides": {},
        }
    if not candidates and infer_task and not selected_profile and task in GENERAL_IMAGE_EDIT_FALLBACK_TASKS:
        requirements = _generation_task_media_requirements(task)
        if all(media_counts[kind] >= count for kind, count in requirements.items()) and media_counts["image"]:
            fallback_task = "multi_image_edit" if media_counts["image"] > 1 else "image_edit"
            fallback_plan = compile_creative_execution_plan(
                {**request, "task": fallback_task},
                capabilities, available_media_refs, preferred_preset, user_message,
                parameter_profiles, preferred_parameter_profile, infer_task=False,
                honor_user_preset_selection=honor_user_preset_selection,
                honor_lora_intent=honor_lora_intent,
            )
            if fallback_plan.get("status") not in {
                "no_compatible_route", "parameter_profile_missing", "parameter_profile_incompatible", "needs_media",
            }:
                fallback_plan["task_fallback_from"] = task
                return fallback_plan
    if not candidates:
        unavailable_plan = {
            "schema": "simpai.execution_plan.v1",
            "status": "parameter_profile_incompatible" if selected_profile else "no_compatible_route",
            "task": task,
            "preset": requested_preset if selected_profile else "",
            "theme": "",
            "task_method": "",
            "media_bindings": [],
            "interaction_requirements": [],
            "model_status": "unknown",
            "preset_source": "request_hint" if explicit_profile else "session_preference" if session_profile else "automatic",
            "parameter_overrides": {},
        }
        if selected_profile:
            unavailable_plan["parameter_profile"] = str(selected_profile.get("name") or "")
            unavailable_plan["parameter_profile_source"] = parameter_profile_source
        return unavailable_plan

    explicit_candidates = [
        route for route in candidates
        if str(route["capability"].get("name") or "").strip().lower() == requested_preset.lower()
    ] if requested_preset else []
    if not explicit_candidates and requested_preset:
        family_names = {name.lower() for name in _preset_family_names(requested_preset)}
        explicit_candidates = [
            route for route in candidates
            if str(route["capability"].get("name") or "").strip().lower() in family_names
        ]
    if selected_profile and explicit_candidates:
        saved_theme = str(selected_profile.get("scene_theme") or "").strip()
        saved_method = _task_method_key(selected_profile.get("task_method"))
        explicit_candidates = [
            route for route in explicit_candidates
            if (not saved_theme or not route.get("theme") or str(route.get("theme") or "").strip() == saved_theme)
            and (
                not saved_method
                or not route.get("task_method")
                or _task_method_key(route.get("task_method")) == saved_method
            )
        ]
    if selected_profile and not explicit_candidates:
        return {
            "schema": "simpai.execution_plan.v1",
            "status": "parameter_profile_incompatible",
            "task": task,
            "preset": requested_preset,
            "theme": str(selected_profile.get("scene_theme") or ""),
            "task_method": str(selected_profile.get("task_method") or ""),
            "media_bindings": [],
            "interaction_requirements": [],
            "model_status": "unknown",
            "preset_source": "request_hint" if explicit_profile else "session_preference",
            "parameter_profile": str(selected_profile.get("name") or ""),
            "parameter_profile_source": parameter_profile_source,
            "parameter_overrides": {},
        }
    if explicit_candidates:
        candidates = explicit_candidates
        preset_source = "request_hint" if hint or explicit_profile else "session_preference"
    else:
        preset_source = "automatic"

    priorities = {name.lower(): index for index, name in enumerate(_generation_preset_priorities(task, intent_text))}
    readiness_rank = {"ready": 0, "unknown": 1, "missing": 2}
    candidates.sort(key=lambda route: (
        1 if _preset_requires_manual_interaction(route["capability"]) else 0,
        readiness_rank[_preset_model_status(route["capability"])],
        priorities.get(str(route["capability"].get("name") or "").strip().lower(), len(priorities)),
        0 if route.get("specialized") else 1,
        route["order"],
    ))
    selected = candidates[0]
    capability = selected["capability"]
    requirements = capability.get("interaction_requirements") if isinstance(capability.get("interaction_requirements"), list) else []
    model_status = _preset_model_status(capability)
    if status == "ready" and requirements:
        status = "needs_mask" if "mask" in requirements else "needs_interaction"
    if status == "ready" and model_status == "missing":
        status = "models_missing"
    slot_map = {
        media_type: capability.get(f"{media_type}_slots")
        if isinstance(capability.get(f"{media_type}_slots"), list)
        else []
        for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS
    }
    if (
        task == "image_pose_transfer"
        and str(capability.get("name") or "").lower() == "qwenpose"
        and slot_map["image"][:2] == ["scene_canvas_image", "scene_input_image1"]
    ):
        # Chat pose inputs stay character-first; QwenPose's encoder is pose-first.
        slot_map["image"] = ["scene_input_image1", "scene_canvas_image"]
    type_map = _generation_media_type_map(available_media_refs)
    slot_positions = {media_type: 0 for media_type in CREATIVE_REFERENCE_MEDIA_LIMITS}
    bindings = []
    for ref in refs:
        media_type = type_map.get(str(ref or "").strip(), "image")
        position = slot_positions[media_type]
        slots = slot_map[media_type]
        if position < len(slots):
            bindings.append({"ref": ref, "slot": slots[position]})
        slot_positions[media_type] += 1
    parameter_overrides = {}
    if task in {"image_outpaint", "video_outpaint"}:
        outpaint = request.get("outpaint") if isinstance(request.get("outpaint"), dict) else {}
        maximum = 200 if task == "video_outpaint" else 100
        parameter_overrides = {
            "scene_var_number7": _outpaint_percent(outpaint.get("up"), maximum),
            "scene_var_number8": _outpaint_percent(outpaint.get("down"), maximum),
            "scene_var_number9": _outpaint_percent(outpaint.get("left"), maximum),
            "scene_var_number10": _outpaint_percent(outpaint.get("right"), maximum),
        }
    if task in VIDEO_GENERATION_TASKS and request.get("video_duration") is not None:
        parameter_overrides["scene_video_duration"] = _creative_video_duration_for_capability(
            request["video_duration"],
            capability,
        )
    plan = {
        "schema": "simpai.execution_plan.v1",
        "status": status,
        "task": task,
        "preset": str(capability.get("name") or "").strip(),
        "theme": selected.get("theme") or "",
        "task_method": selected.get("task_method") or "",
        "media_bindings": bindings,
        "interaction_requirements": list(requirements),
        "model_status": model_status,
        "preset_source": preset_source,
        "parameter_overrides": parameter_overrides,
    }
    if selected_profile:
        plan["parameter_profile"] = str(selected_profile.get("name") or "")
        plan["parameter_profile_source"] = parameter_profile_source
        if selected_profile.get("fingerprint"):
            plan["parameter_profile_fingerprint"] = selected_profile["fingerprint"]
    if request.get("parameter_profile_selection_required"):
        plan["parameter_profile_selection_required"] = True
        plan["status"] = "needs_parameter_profile"
    classic_mode = str(selected.get("classic_mode") or "").strip()
    if classic_mode:
        plan["classic_mode"] = classic_mode
    if task == "image_detail_enhance":
        plan["enhance_targets"] = list(request.get("enhance_targets") or ["face", "hand", "eye"])
    return plan


def _compatible_generation_preset(preset, task, media_counts, preset_capabilities, instruction=""):
    current = str(preset or "").strip()
    capabilities = [item for item in (preset_capabilities or []) if isinstance(item, dict)]
    compatible = [
        item for item in capabilities
        if _preset_supports_generation_task(item.get("name"), task, media_counts, capabilities)
        and str(item.get("name") or "").casefold() != "onekeykontext"
        and item.get("automatic_routing") is not False
        and (task != "image_object_transfer" or str(item.get("name") or "").lower() != "qwenoutfitswap"
             or _is_outfit_transfer_request(instruction) or current.lower() == "qwenoutfitswap")
    ]
    priorities = _generation_preset_priorities(task, instruction)
    priority_map = {name.lower(): index for index, name in enumerate(priorities)}
    readiness_rank = {"ready": 0, "unknown": 1, "missing": 2}
    compatible.sort(
        key=lambda item: (
            1 if _preset_requires_manual_interaction(item) else 0,
            readiness_rank[_preset_model_status(item)],
            priority_map.get(str(item.get("name") or "").strip().lower(), len(priority_map)),
        )
    )
    current_capability = _preset_capability_map(capabilities).get(current.lower())
    current_is_compatible = _preset_supports_generation_task(current, task, media_counts, capabilities)
    if current_is_compatible:
        automatic_choice = next((item for item in compatible if not _preset_requires_manual_interaction(item)), None)
        if _preset_requires_manual_interaction(current_capability) and automatic_choice:
            return str(automatic_choice.get("name") or "").strip()
        ready_choice = next(
            (item for item in compatible if not _preset_requires_manual_interaction(item) and _preset_model_status(item) == "ready"),
            None,
        )
        if _preset_model_status(current_capability) != "ready" and ready_choice:
            return str(ready_choice.get("name") or "").strip()
        return current
    return str(compatible[0].get("name") or "").strip() if compatible else current


def _apply_generation_media_limits(actions, available_media_refs=None, preset_capabilities=None):
    normalized = []
    _, available = _normalize_generation_media_refs([], available_media_refs)
    for action in actions or []:
        if not isinstance(action, dict) or action.get("type") != "generate_image":
            normalized.append(action)
            continue
        item = dict(action)
        refs, _ = _normalize_generation_media_refs(item.get("media_refs"), available_media_refs)
        task = _normalize_generation_task(item.get("task"), refs, item.get("prompt"), available_media_refs)
        if not refs and available and (task not in TEXT_GENERATION_TASKS or task == "text_to_video"):
            refs = (
                list(available)
                if task in VIDEO_GENERATION_TASKS
                else _generation_media_refs_for_task(available, task, available_media_refs)
            )
            task = _normalize_generation_task(task, refs, item.get("prompt"), available_media_refs)
        refs = _generation_media_refs_for_task(refs, task, available_media_refs)
        media_counts = _generation_media_counts(refs, available_media_refs)
        item["preset"] = _compatible_generation_preset(
            item.get("preset"), task, media_counts, preset_capabilities, item.get("prompt")
        )
        limits = _generation_media_limits(item.get("preset"), preset_capabilities)
        refs = _limit_generation_media_refs(refs, available_media_refs, limits)
        item["media_refs"] = refs
        item["task"] = _normalize_generation_task(task, refs, item.get("prompt"), available_media_refs)
        normalized.append(item)
    return normalized


_QWEN21_EDIT_METHODS = {
    "qwen_image21_edit_cn", "qwen21_erase", "qwen21_replace",
    "qwen_image21_outpaint", "qwenedit_pose_cn", "qwenedit_gaussian_cn",
}
_QWEN21_EDIT_PRESETS = {
    "qwen2.1-edit", "qweneraser", "qwenoutfitswap", "qwenoutpaint", "qwenpose", "qwengaussian",
}
_CREATIVE_IMAGE_REFERENCE_RE = re.compile(
    r'(?P<literal>"(?:\\.|[^"\\])*"|(?<!\w)\'(?:\\.|[^\'\\])*\'|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』)'
    r"|<\s*(?P<label>picture|image)\s*(?P<number>[1-9])\s*>",
    re.I,
)


def _normalize_creative_qwen21_image_references(prompt, plan, available_media_refs=None):
    method = _task_method_key(plan.get("task_method"))
    if method not in _QWEN21_EDIT_METHODS and (
        method or str(plan.get("preset") or "").lower() not in _QWEN21_EDIT_PRESETS
    ):
        return prompt

    # Legacy Picture numbers refer to the attachment manifest. Qwen numbers refer
    # to connected encoder inputs, which can be reordered (notably QwenPose).
    bound_images = []
    for binding in plan.get("media_bindings") or []:
        slot = str(binding.get("slot") or "")
        match = re.fullmatch(r"scene_input_image([1-8])", slot)
        if slot == "scene_canvas_image" or match:
            bound_images.append((int(match.group(1)) if match else 0, binding.get("ref")))
    qwen_indices = {ref: index for index, (_, ref) in enumerate(sorted(bound_images), 1)}
    picture_indices = {}
    image_index = 0
    for source in available_media_refs or []:
        item = source if isinstance(source, dict) else {"ref": source}
        if (item.get("type") or "image") != "image":
            continue
        image_index += 1
        try:
            picture_index = int(item.get("type_index") or image_index)
        except (TypeError, ValueError):
            picture_index = image_index
        if item.get("ref") in qwen_indices:
            picture_indices[picture_index] = qwen_indices[item["ref"]]

    def replace(match):
        if match.group("literal") is not None:
            return match.group(0)
        index = int(match.group("number"))
        if match.group("label").lower() == "picture":
            if available_media_refs and bound_images and index not in picture_indices:
                # Do not silently retarget an image that the action did not bind.
                return match.group(0)
            index = picture_indices.get(index, index)
        # Existing Qwen labels already describe workflow order; keep this idempotent.
        return f"<image{index}>"

    return _CREATIVE_IMAGE_REFERENCE_RE.sub(replace, prompt)


def compile_creative_action_plans(
    actions,
    available_media_refs=None,
    preset_capabilities=None,
    preferred_preset="",
    user_message="",
    parameter_profiles=None,
    preferred_parameter_profile="",
):
    effective_preference = str(preferred_preset or "").strip()
    effective_parameter_profile = str(preferred_parameter_profile or "").strip()
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict) or action.get("type") != "set_creative_preference":
            continue
        candidate = _explicit_preset_hint(action.get("preset"), user_message, preset_capabilities)
        if candidate:
            effective_preference = candidate
        profile = _parameter_profile_by_name(
            action.get("parameter_profile"),
            parameter_profiles,
            action.get("preset") or candidate,
        )
        if profile:
            effective_parameter_profile = str(profile.get("name") or "").strip()
            effective_preference = str(profile.get("preset") or effective_preference).strip()
    compiled = []
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict) or action.get("type") != "generate_image":
            compiled.append(action)
            continue
        item = dict(action)
        request_source = item.get("task_request") if isinstance(item.get("task_request"), dict) else item
        request = normalize_creative_task_request(request_source, available_media_refs, user_message)
        plan = compile_creative_execution_plan(
            request,
            preset_capabilities,
            available_media_refs,
            effective_preference,
            user_message,
            parameter_profiles,
            effective_parameter_profile,
        )
        request["task"] = plan.get("task") or request["task"]
        request["instruction"] = _normalize_creative_qwen21_image_references(
            request["instruction"], plan, available_media_refs,
        )
        item.update({
            "task": request["task"],
            "media_refs": request["media_refs"],
            "task_request": request,
            "execution_plan": plan,
            "prompt": request["instruction"],
            "preset": plan.get("preset") or ("" if preset_capabilities else item.get("preset") or "Z-imageT"),
            "aspect_ratio": request["aspect_ratio"],
            "image_number": request["image_number"],
        })
        compiled.append(item)
    return compiled


CREATIVE_GENERATION_INTENT_RE = re.compile(
    r"("
    r"生图|出图|生成(?!提示词|prompt).{0,8}(?:图|图片|图像|照片|插画|画面)|"
    r"画(?:一|个|张|幅|出|成)|绘制|创作(?!提示词|prompt).{0,8}(?:图|图片|图像|照片|插画|画面)|"
    r"(?:继续|再来|再生成|再画|换)(?:一|下)?(?:张|幅|个)|下一张|下一幅|"
    r"\b(?:draw|render)\b|\b(?:generate|create|make)\b.{0,30}\b(?:image|picture|photo|illustration|artwork)\b|"
    r"\b(?:another|next)\s+(?:one|image|picture|photo|illustration|artwork)\b"
    r"|文生视频|图生视频|多参考视频|生成.{0,8}(?:视频|影片|短片)|制作.{0,8}(?:视频|影片|短片)|"
    r"\b(?:generate|create|make|render)\b.{0,30}\b(?:video|movie|clip|animation)\b|"
    r"\b(?:text|image|reference)[-_ ]?to[-_ ]?video\b|"
    r"^\s*生成[\s，。！？,.!?]*$"
    r")",
    re.I,
)


def _creative_recovery_is_text_only(message):
    if re.search(
        r"(?:只|仅)(?:是|想|需要|要)?(?:讨论|聊聊|分析|评估|解释|了解)|"
        r"\b(?:only|just)\s+(?:discuss|talk|analy[sz]e|explain)\b", message, re.I,
    ):
        return True
    if re.search(
        r"(?:不要|别|不用|无需|不需要|不必|暂不|先不)(?:直接|实际|现在|马上|自动|立即)?"
        r"(?:生成(?!提示词|prompt)|生图|出图|执行|修图|改图|编辑(?:图片|图像|照片)|修改(?:图片|图像|照片))|"
        r"\b(?:do not|don't|never)\s+(?:actually\s+)?(?:generate|render|execute|run)\b",
        message, re.I,
    ):
        return True
    if re.search(r"提示词|\bprompts?\b", message, re.I):
        if re.search(r"(?:只|仅)[^，。；,;\n]{0,30}(?:提示词|\bprompts?\b)|\b(?:only|just)\b[^,.;\n]{0,40}\b(?:write|draft|prompt)\b", message, re.I):
            return True
        draft_request = re.search(
            r"(?:写|撰写|编写|整理|优化|改写|提供|给我)[^，。；,;\n]{0,80}提示词|"
            r"\b(?:write|draft|rewrite|provide|improve)\b[^,.;\n]{0,80}\bprompts?\b",
            message, re.I,
        )
        if draft_request and not CREATIVE_GENERATION_INTENT_RE.search(message):
            return True
    return bool(re.search(
        r"^\s*(?:请|帮我|请帮我)?(?:解释|介绍|讲解|说明|什么是|怎样|如何|怎么)|"
        r"(?:是什么|是什么意思)[？?。.!！\s]*$|"
        r"^\s*(?:please\s+)?(?:explain\b|describe\s+(?:what|how)\b|what\s+is\b|how\s+(?:does|do|can|to)\b)",
        message, re.I,
    ))
