"""Lightweight target classification used by the UI and Agent API."""
import re


def image_prompting_excerpt(content, family):
    """Select whole sections of the shared multi-encoder guide for prompt writing."""
    heading = {
        "wan": "Wan / UMT5 Video Encoders",
        "flux": "FLUX.1 / T5XXL Encoders",
        "qwen": "Z-image / Qwen Text Encoders",
        "natural": "Z-image / Qwen Text Encoders",
        "natural_en": "Z-image / Qwen Text Encoders",
        "natural_zh": "Z-image / Qwen Text Encoders",
    }.get(family)
    sections = {}
    for block in re.split(r"(?m)(?=^## )", content):
        if block.startswith("## "):
            sections[block.splitlines()[0][3:].strip()] = block.strip()
    selection = sections.get("Target Selection")
    if not selection or (heading and heading not in sections):
        return content
    parts = [content.splitlines()[0], selection]
    if heading:
        parts.append(sections[heading])
    elif family == "general":
        # Later paragraphs describe chat actions, not the generator prompt.
        quality = sections.get("Universal Prompt Quality", "").split("For generation or edit action JSON", 1)[0]
        if not quality.strip():
            return content
        parts.append(quality.strip())
    return "\n\n".join(parts)


def prompt_target_key(backend_engine, task_method, target_text):
    haystack = f"{backend_engine} {task_method} {target_text}".lower()
    if re.search(r"(?<![a-z0-9])magi[ ._-]?2(?![a-z0-9])", haystack):
        return "magi2"
    if re.search(r"\bideogram[ ._-]?4[._-]?6", haystack):
        return "ideogram46"
    if re.search(r"p[ ._-]?h3[ ._-]?image", haystack):
        return "ph3_image"
    if re.search(r"minimax[ ._-]*music|music3_song", haystack):
        return "minimax_music3"
    if re.search(r"(?<![a-z0-9])yue2(?![a-z0-9])", haystack):
        return "yue2_music"
    if "minimax" in haystack and "h3" in haystack:
        return "minimax_h3"
    if re.search(r"moss[ ._-]?(?:(?:image[ ._-]?)?edit[ ._-]?charref|(?:character[ ._-]?)?reference)", haystack):
        return "moss_reference"
    if re.search(r"moss[ ._-]?(?:image[ ._-]?)?edit", haystack):
        return "moss_edit"
    if re.search(r"(?:^|[^a-z0-9])(?:moss[ ._-]?image|kromoss)(?:[^a-z0-9]|$)", haystack):
        return "moss_image"
    if re.search(r"(?:^|[^a-z0-9])anima(?:[^a-z0-9]|$)", haystack):
        return "anima_aio"
    if any(token in haystack for token in ("il_v_pre", "illustrious", "chenkin", "noob", "newbie", "pony", "animagine", "sd15_aio")):
        return "sdxl_danbooru"
    if re.search(r"flux[ ._-]?3", haystack):
        return "flux3_natural"
    if "flux2" in haystack or "flux.2" in haystack or "flux 2" in haystack:
        return "qwen_natural"
    if "flux" in haystack:
        return "flux_t5_en"
    if "wan" in haystack or "video" in haystack or any(token in haystack for token in ("t2v", "i2v", "v2v", "av2v", "ltx")):
        return "wan_video_cn"
    if "qwen" in haystack:
        return "qwen_natural"
    if "t5" in haystack:
        return "flux_t5_en"
    if "_cn" in haystack or "中文" in haystack or "chinese" in haystack:
        return "natural_zh"
    return "natural_en"


def prompt_skill_docs_for_target(key):
    if key == "magi2":
        return {"default": {"en": ["magi2_prompting_en.md"], "cn": ["magi2_prompting_cn.md"]}}
    if key == "ideogram46":
        return {"default": {"en": ["ideogram46_prompting_en.md"], "cn": ["ideogram46_prompting_cn.md"]}}
    if key == "moss_reference":
        return {"default": {"en": ["moss_reference_prompting_en.md"], "cn": ["moss_reference_prompting_cn.md"]}}
    if key == "moss_edit":
        return {"default": {"en": ["moss_edit_prompting_en.md"], "cn": ["moss_edit_prompting_cn.md"]}}
    if key == "moss_image":
        return {"default": {"en": ["moss_image_prompting_en.md"], "cn": ["moss_image_prompting_cn.md"]}}
    if key == "minimax_music3":
        return {"default": ["minimax-music3-caption-skill"]}
    if key == "yue2_music":
        return {"default": ["yue2-music-skill"]}
    return {}
