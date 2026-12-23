import json


TEXT_TO_IMAGE = "ideogram46_t2i_cn"
EDIT = "ideogram46_edit_cn"
RESTORE = "ideogram46_restore_cn"
PROMPT_METHODS = {TEXT_TO_IMAGE, EDIT}
METHODS = {*PROMPT_METHODS, RESTORE}
MAGIC_PROMPT_LORA = "qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors"
RESTORE_LORA = "ID4.6_Up_lora.safetensors"
MAIN_IMAGE_REQUIRED = "Upload the image to edit."
RESTORE_IMAGE_REQUIRED = "Upload the image to restore."
RESTORE_PROMPT = (
    "RSTRX. Restore this image to high quality: make it sharp, remove blur, noise and "
    "compression artifacts, and bring back natural fine detail and texture. Keep the "
    "content and colors unchanged."
)


def method_key(task_method):
    return str(task_method or "").strip().lower().removeprefix("scene_")


def is_structured_caption(prompt, task_method):
    if not isinstance(prompt, str) or not prompt.lstrip().startswith("{"):
        return False
    try:
        caption = json.loads(prompt)
    except (ValueError, RecursionError):
        return False
    if not isinstance(caption, dict):
        return False
    if method_key(task_method) == EDIT:
        instruction = caption.get("instruction_caption")
        return isinstance(instruction, dict) and isinstance(instruction.get("high_level_instruction"), str)
    return isinstance(caption.get("high_level_description"), str)


def should_expand(prompt, task_method, enabled):
    return (
        str(enabled).strip().lower() in {"true", "1"}
        and isinstance(prompt, str)
        and bool(prompt.strip())
        and not is_structured_caption(prompt, task_method)
    )


def magic_prompt_enabled(params, task_method):
    if params.get("switch_option1") is not None:
        return params["switch_option1"]
    if method_key(task_method) == TEXT_TO_IMAGE:
        return params.get("pe_model", MAGIC_PROMPT_LORA) == MAGIC_PROMPT_LORA
    return method_key(task_method) == EDIT
