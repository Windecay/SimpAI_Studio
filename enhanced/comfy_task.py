import modules.config as config
from modules import yue2_music
from modules.comfy_progress_profile import build_progress_profile
from modules.localization import localized_text
from modules.comfy_progress_filter import (
    install_advanced_sampler_known_total_progress_filter,
    install_aio_enhance_uov_progress_filter,
    install_progress_profile_reset_filter,
)
from shared import modelsinfo
from enhanced.simpleai import ComfyTaskParams, comfyclient_pipeline


AIO_UOV_PREVIEW_NODE_CLASS_TYPES = {
    "SimpAIAIOUOVFlux",
    "SimpAIAIOUOVSDXL",
    "SimpAIAIOUOVQwen",
    "SimpAIAIOUOVWan",
    "SimpAIAIOUOVZImage",
    "SimpAIAIOUOVFlux2",
    "SimpAIAIOUOVAnima",
    "SimpAIAIOUOVChenkin",
    "SimpAIAIOUOVKrea2",
    "SimpAIAIOUOVMoss",
}


def _register_runtime_preview_nodes():
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SamplerCustom")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SamplerCustom")
    node_name = "SimpAIWanAnimateLoop"
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add(node_name)
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add(node_name)
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIWanAnimate2Loop")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIWanAnimate2Loop")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAILatentDetailSampler")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAILatentDetailSampler")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.update({
        "SimpAIAIOEnhanceUOVConfig",
        "SimpAIAIORegionConfig",
        "SimpAIAIOInpaintFlux",
        "SimpAIAIOInpaintFlux2",
        "SimpAIAIOInpaintSDXL",
        "SimpAIAIOInpaintQwen",
        "SimpAIAIOInpaintWan",
        "SimpAIAIOInpaintZImage",
        "SimpAIAIOInpaintAnima",
        "SimpAIAIOInpaintKrea2",
        "SimpAIAIOInpaintMoss",
    })
    # Dynamic UltimateSDUpscale events use the outer AIO node as display_node.
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.update(AIO_UOV_PREVIEW_NODE_CLASS_TYPES)
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3UpscaleLoop")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3UpscaleLoop")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3VideoOutpaint")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3VideoOutpaint")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3VideoRemover")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3VideoRemover")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3DetailRefine")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIH3DetailRefine")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIWanVaceLatentLoop")
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.add("SimpAIWanVaceLatentLoop")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("VOSR2Upscale")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.add("SimpAIRelayVSRVideo")
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.update({"KandinskyImageSRUpscale", "KandinskyVideoSRUpscale"})
    magi_nodes = {"MAGI2Sampler", "MAGI2Refiner"}
    comfyclient_pipeline.PREVIEW_NODE_CLASS_TYPES.update(magi_nodes)
    comfyclient_pipeline.MULTI_PASS_PREVIEW_NODE_CLASS_TYPES.update(magi_nodes)
    install_aio_enhance_uov_progress_filter(comfyclient_pipeline)
    install_advanced_sampler_known_total_progress_filter(comfyclient_pipeline)
    install_progress_profile_reset_filter(comfyclient_pipeline)


_register_runtime_preview_nodes()
comfyclient_pipeline.SAVE_NODE_CLASS_TYPES.add("SimpAIRelayVSRSaveVideo")
comfyclient_pipeline.SAVE_NODE_CLASS_TYPES.update({"SimpAIKandinskySaveImage", "SimpAIKandinskySaveVideo"})


class ComfyTask:

    def __init__(self, name, params, images=None, steps=None, progress_profile=None):
        self.name = name
        self.params = params
        self.images = images
        self.steps = steps
        self.progress_profile = progress_profile


def _is_custom_model_choice(model_name):
    if model_name is None:
        return False
    model_name = str(model_name).strip()
    return model_name != "" and model_name.lower() not in ("auto", "none", "default (model)")


def _model_type_from_name(model_name):
    model_name = str(model_name or "").strip()
    return 2 if model_name.lower().endswith(".gguf") else 1


def get_comfy_task(user_did, task_class, task_name, task_method, default_params, input_images, options=None):
    from modules import ideogram46
    from modules import yue2_music

    #print(f'task_class:{task_class}, task_name:{task_name}, task_method:{task_method}')
    total_steps = default_params.pop("display_steps", default_params['steps'])
    sampling_sigmas = default_params.get("sampling_sigmas")
    if sampling_sigmas is not None:
        default_params["use_sampling_sigmas"] = bool(sampling_sigmas)
        if sampling_sigmas:
            total_steps = default_params["steps"] = len(sampling_sigmas.split(",")) - 1
    progress_profile = build_progress_profile(task_method, default_params, total_steps)
    if progress_profile is not None:
        total_steps = progress_profile.total_steps
    task_method_l = (task_method or "").lower()
    ideogram_method = ideogram46.method_key(task_method)
    if ideogram_method in ideogram46.PROMPT_METHODS:
        default_params["switch_option1"] = ideogram46.should_expand(
            default_params.get("prompt"), ideogram_method, ideogram46.magic_prompt_enabled(default_params, task_method),
        )
    if ideogram_method == ideogram46.TEXT_TO_IMAGE:
        task_method = task_method_l = ideogram46.TEXT_TO_IMAGE
        if default_params.get("var_number7") is None and default_params.get("scene_var_number7") is not None:
            default_params["var_number7"] = default_params["scene_var_number7"]
    yue2_method = yue2_music.method_key(task_method_l)
    h3_video_edit_method = task_method_l in {
        "minimax_h3_remover_cn",
        "minimax_h3_outpaint_cn",
    }
    if yue2_method == yue2_music.REARRANGE:
        score = default_params.get("scene_additional_prompt_2")
        score_error = yue2_music.abc_input_error(score)
        if score_error:
            raise ValueError(localized_text(default_params, score_error))
        default_params["yue2_abc_score"] = score
    if yue2_method == yue2_music.COVER:
        audio = default_params.get("audio")
        if isinstance(audio, dict):
            audio = audio.get("path") or audio.get("name")
        audio = audio.strip() if isinstance(audio, str) else ""
        if not audio or audio.lower() == "none":
            raise ValueError(localized_text(default_params, yue2_music.AUDIO_REQUIRED))
        default_params["audio"] = audio
    if yue2_method in (yue2_music.ORIGINAL, yue2_music.REARRANGE):
        melody_only = str(default_params.get("switch_option2", False)).strip().lower() in ("true", "1")
        default_params["yue2_score_mode"] = "melody" if melody_only else "full"
    if task_method_l == "scene_idol" and default_params.get("var_number7") in (None, 0):
        # Older inputs may carry the hidden control's zero. Use the workflow default.
        default_params.pop("var_number7", None)
    if task_method_l == "scene_trellis2_texturing":
        total_steps = int(default_params.get("var_number2") or 12)
    if task_method_l == "scene_direct3d_v3":
        from modules.direct3d_v3 import prepare_sampling_settings
        total_steps = prepare_sampling_settings(default_params).total_steps
    if task_method_l == "scene_unlimited_svg":
        if default_params.get("var_number") is not None:
            default_params["var_number"] = int(default_params["var_number"])
        total_steps = default_params.get("var_number") or 30000
    if task_method_l in ("scene_vosr2", "scene_vosr2_video", "scene_relayvsr_x2", "scene_relayvsr_x4",
                         "scene_kandinsky_image_x2", "scene_kandinsky_image_x4", "scene_kandinsky_video_x2"):
        # Upscale progress is reported by the node, independently of sampler steps.
        total_steps = None
    if "infinitetalk" in task_method_l:
        audio = default_params.get("audio")
        if isinstance(audio, str):
            audio = audio.strip()
            if not audio or audio.lower() == "none":
                audio = None
        elif isinstance(audio, dict):
            if not any(audio.get(k) for k in ("path", "name", "data", "url")):
                audio = None
        if not audio:
            raise ValueError("该任务必须传入音频(audio)")
    if (
        "scene_" in task_method_l
        or "flux3" in task_method_l
        or task_method_l == "moss_image_sft_aio_cn"
        or h3_video_edit_method
        or task_class in ("Qwen", "Wan", "Z-image")
    ):
        base_model = default_params.get("base_model")
        if base_model and base_model != "auto":
            is_safetensors_model = _model_type_from_name(base_model) == 1
            default_params["i2i_model_type"] = 1 if is_safetensors_model else 2
            if is_safetensors_model:
                default_params.pop("base_model_gguf", None)
            else:
                default_params["base_model_gguf"] = base_model
                default_params.pop("base_model", None)

        refiner_model = default_params.get("base_model2")
        if refiner_model and refiner_model != "auto" and refiner_model != "None":
            is_refiner_safetensors_model = _model_type_from_name(refiner_model) == 1
            default_params["i2i_model_type2"] = 1 if is_refiner_safetensors_model else 2
            if is_refiner_safetensors_model:
                default_params.pop("base_model_gguf2", None)
            else:
                default_params["base_model_gguf2"] = refiner_model
                default_params.pop("base_model2", None)

        clip_model = default_params.get("clip_model")
        if _is_custom_model_choice(clip_model):
            default_params["i2i_clip_type"] = _model_type_from_name(clip_model)
        else:
            default_params.pop("i2i_clip_type", None)
    if task_method_l.startswith("scene_magi2_"):
        from modules import magi2
        magi2.configure_task(default_params, task_method_l, input_images)
        # The WebSocket reports layers, including a variable number of Refiner tiles.
        total_steps = None
    comfy_params = ComfyTaskParams(default_params, user_did)
    if task_method_l.startswith("scene_magi2_"):
        magi2.bind_inputs(comfy_params, task_method_l)
    if ideogram_method in ideogram46.METHODS:
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
    if ideogram_method == ideogram46.TEXT_TO_IMAGE:
        comfy_params.update_mapping_rule("sampler", "GeneralInput:GeneralInput:sampler")
        comfy_params.update_mapping_rule("switch_option1", "ComfySwitchNode:Ideogram Prompt Selection:switch")
        comfy_params.update_mapping_rule("var_number7", "SimpAIIdeogram46MagicPrompt:Magic Prompt:seed")
    if ideogram_method == ideogram46.EDIT:
        for name in ("prompt", "width", "height", "steps", "var_number7", "switch_option1", "switch_option2"):
            comfy_params.update_mapping_rule(name, f"SceneInput:SceneInput:{name}")
        for title in ("Ideogram Original Width", "Ideogram Original Height", "Ideogram Original Output"):
            comfy_params.update_mapping_rule("ideogram46_original_size", f"ComfySwitchNode:{title}:switch")
    if ideogram_method == ideogram46.RESTORE:
        comfy_params.update_mapping_rule("steps", "Ideogram4Scheduler:restore_scheduler:steps")
        comfy_params.update_mapping_rule(
            "scene_var_number", "SceneInput:SceneInput:var_number",
        )
    if yue2_method in yue2_music.METHODS:
        comfy_params.update_mapping_rule("base_model", "CheckpointLoaderSimple:YuE2 Checkpoint:ckpt_name")
        if yue2_method == yue2_music.COVER:
            comfy_params.update_mapping_rule("audio", "LoadAudio:YuE2 Reference Audio:audio")
        else:
            comfy_params.update_mapping_rule("yue2_score_mode", "YuE2GenerateMusic:Render YuE2 Music:mode")
            comfy_params.update_mapping_rule("yue2_score_mode", "SaveAudioWebsocket:Save YuE2 Audio:abc_mode")
            if yue2_method == yue2_music.ORIGINAL:
                comfy_params.update_mapping_rule("yue2_score_mode", "YuE2GenerateABC:Plan YuE2 ABC:mode")
            else:
                comfy_params.update_mapping_rule("yue2_abc_score", "PrimitiveStringMultiline:YuE2 ABC Input:value")
    if task_method_l in ("scene_relayvsr_x2", "scene_relayvsr_x4"):
        comfy_params.update_mapping_rule("video", "LoadVideo:RelayVSR Source:file")
    if task_method_l in ("scene_kandinsky_image_x2", "scene_kandinsky_image_x4"):
        comfy_params.update_mapping_rule("i2i_inpaint_image", "LoadImage:Kandinsky Image Source:image")
    elif task_method_l == "scene_kandinsky_video_x2":
        comfy_params.update_mapping_rule("video", "LoadVideo:Kandinsky Video Source:file")
    if task_method_l == "scene_unlimited_svg":
        comfy_params.update_mapping_rule("i2i_inpaint_image", "LoadImage:Unlimited SVG Source:image")
        comfy_params.update_mapping_rule("var_number", "UnlimitedSVGImageToSVG:Image to SVG:max_length")
        comfy_params.update_mapping_rule("var_number2", "UnlimitedSVGImageToSVG:Image to SVG:temperature")
        comfy_params.update_mapping_rule("seed", "UnlimitedSVGImageToSVG:Image to SVG:seed")
    if sampling_sigmas is not None:
        comfy_params.update_mapping_rule("sampling_sigmas", "ManualSigmas:SimpAI Sampling Sigmas:sigmas")
        comfy_params.update_mapping_rule("use_sampling_sigmas", "ComfySwitchNode:SimpAI Sampling Branch:switch")
    if "qwen_image21" in task_method_l:
        comfy_params.update_mapping_rule("pe_model", "SimpAIQwenImage21TextGenerate:Qwen Image 2.1 PE:pe_model")
        comfy_params.update_mapping_rule("pe_model", "SimpAIPromptExpand:Qwen Image 2.1 PE:pe_model")
        comfy_params.update_mapping_rule("pe_applied_prompt", "SimpAIPromptExpand:Qwen Image 2.1 PE:applied_prompt")
    if "flux3" in task_method_l:
        comfy_params.update_mapping_rule("pe_model", "SimpAIPromptExpand:Flux3 Prompt Upsampler:pe_model")
        comfy_params.update_mapping_rule("pe_applied_prompt", "SimpAIPromptExpand:Flux3 Prompt Upsampler:applied_prompt")
    if task_method_l == "scene_p_h3_image_cn":
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
        comfy_params.update_mapping_rule("pe_model", "SimpAIPromptExpand:P-H3 Image PE:pe_model")
        comfy_params.update_mapping_rule("pe_applied_prompt", "SimpAIPromptExpand:P-H3 Image PE:applied_prompt")
        for index in range(1, 11):
            comfy_params.update_mapping_rule(
                f"lora_{index}", f"LoraLoaderBypassModelOnly:lora_{index}:lora_name",
            )
            comfy_params.update_mapping_rule(
                f"lora_{index}_strength", f"LoraLoaderBypassModelOnly:lora_{index}:strength_model",
            )
    if task_method_l == "scene_minimax_h3_r2i_image_cn":
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
        comfy_params.update_mapping_rule("pe_model", "SimpAIPromptExpand:MiniMax H3 Image PE:pe_model")
        comfy_params.update_mapping_rule("pe_applied_prompt", "SimpAIPromptExpand:MiniMax H3 Image PE:applied_prompt")
    if task_method_l == "moss_image_sft_aio_cn":
        comfy_params.update_mapping_rule("moss_spectrum", "SimpAIMossSpectrum:MOSS Spectrum:enabled")
        comfy_params.update_mapping_rule("pe_model", "SimpAIPromptExpand:MOSS Image PE:pe_model")
        comfy_params.update_mapping_rule("pe_applied_prompt", "SimpAIPromptExpand:MOSS Image PE:applied_prompt")
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
        comfy_params.update_mapping_rule("sampler", "GeneralInput:GeneralInput:sampler")
        comfy_params.update_mapping_rule("scheduler", "GeneralInput:GeneralInput:scheduler")
    if task_method_l == "scene_moss_edit_cn":
        for name in ("prompt", "negative_prompt", "width", "height", "cfg", "steps", "var_number"):
            comfy_params.update_mapping_rule(name, f"SceneInput:SceneInput:{name}")
        comfy_params.update_mapping_rule("var_number2", "SimpAIMossEditScheduler:MOSS Edit Schedule:shift")
        for name, field in (("i2i_inpaint_image", "inpaint_image"), ("i2i_ip_image1", "ip_image"),
                            ("i2i_ip_image2", "ip_image1"), ("i2i_ip_image3", "ip_image2")):
            comfy_params.update_mapping_rule(name, f"SceneInput:SceneInput:{field}")
        comfy_params.update_mapping_rule("base_model", "UNETLoader:base_model:unet_name")
        comfy_params.update_mapping_rule("clip_model", "CLIPLoader:clip_model:clip_name")
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
    if task_method_l in {"scene_moss_lettering_cn", "scene_ideogram46_lettering_cn"}:
        from modules.comic_lettering import SOURCE_PARAM

        for name in ("steps", "cfg", "additional_prompt"):
            comfy_params.update_mapping_rule(name, f"SceneInput:SceneInput:{name}")
        comfy_params.update_mapping_rule(SOURCE_PARAM, "SceneInput:SceneInput:inpaint_image")
        comfy_params.update_mapping_rule("base_model", "UNETLoader:base_model:unet_name")
        comfy_params.update_mapping_rule("clip_model", "CLIPLoader:clip_model:clip_name")
        comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
    if task_method_l.removeprefix("scene_").startswith("moss_reference"):
        # All reference modes route images, strengths and weights through
        # SceneInput. Native mapping covers those fields; keep CFG wired too.
        comfy_params.update_mapping_rule("cfg", "SceneInput:SceneInput:cfg")
        for index, title in (
            (7, "MOSS Reference 4 Weight"),
            (8, "MOSS Fidelity"),
            (9, "MOSS Character Strength"),
            (10, "MOSS Style Strength"),
        ):
            comfy_params.update_mapping_rule(
                f"var_number{index}", f"PrimitiveFloat:{title}:value",
            )
    if task_method_l == "scene_anima_dual_character_mix_reference":
        comfy_params.update_mapping_rule(
            "i2i_inpaint_image", "SnapRefSimple:Anima SnapRef Dual Character Mix:reference",
        )
        comfy_params.update_mapping_rule(
            "i2i_ip_image1", "SnapRefSimple:Anima SnapRef Dual Character Mix:reference_2",
        )
        comfy_params.update_mapping_rule(
            "i2i_ip_image2", "SnapRefSimple:Anima SnapRef Dual Character Mix:reference_3",
        )
        comfy_params.update_mapping_rule(
            "var_number3", "SnapRefSimple:Anima SnapRef Dual Character Mix:strength",
        )
        comfy_params.update_mapping_rule(
            "var_number4", "SnapRefSimple:Anima SnapRef Dual Character Mix:strength_2",
        )
        comfy_params.update_mapping_rule(
            "var_number5", "SnapRefSimple:Anima SnapRef Dual Character Mix:strength_3",
        )
        comfy_params.update_mapping_rule(
            "var_number6", "SnapRefSimple:Anima SnapRef Dual Character Mix:fidelity",
        )
    if (
        "scene_" in task_method_l
        or "flux3" in task_method_l
        or h3_video_edit_method
        or task_class in ("Qwen", "Wan", "Z-image")
    ):
        comfy_params.update_mapping_rule("sampler", "GeneralInput:GeneralInput:sampler")
        comfy_params.update_mapping_rule("scheduler", "GeneralInput:GeneralInput:scheduler")
        comfy_params.update_mapping_rule("negative_prompt", "SceneInput:SceneInput:negative_prompt")
        comfy_params.update_mapping_rule("sampler", "SceneInput:SceneInput:sampler")
        comfy_params.update_mapping_rule("scheduler", "SceneInput:SceneInput:scheduler")
        comfy_params.update_mapping_rule("video_duration", "SceneInput:SceneInput:video_duration")
        comfy_params.update_mapping_rule("i2i_ip_image5", "SceneInput:SceneInput:ip_image4")
        comfy_params.update_mapping_rule("i2i_ip_image6", "SceneInput:SceneInput:ip_image5")
        comfy_params.update_mapping_rule("i2i_ip_image7", "SceneInput:SceneInput:ip_image6")
        comfy_params.update_mapping_rule("i2i_ip_image8", "SceneInput:SceneInput:ip_image7")
        comfy_params.update_mapping_rule("video", "SimpAIOptionalVideoPath:SimpAIOptionalVideoPath:video")
        comfy_params.update_mapping_rule("mask_video", "SimpAIOptionalVideoPath:SimpAIOptionalMaskVideoPath:video")
        comfy_params.update_mapping_rule("video", "SimpAIH3UpscaleLoop:H3 Upscale Loop:source_video")
        comfy_params.update_mapping_rule("video", "SimpAIH3VideoOutpaint:H3 Video Outpaint:video")
        comfy_params.update_mapping_rule("video", "SimpAIH3VideoRemover:H3 Video Remover:video")
        comfy_params.update_mapping_rule("mask_video", "SimpAIH3VideoRemover:H3 Video Remover:mask_video")
        comfy_params.update_mapping_rule("reference_video", "SimpAIOptionalReferenceVideoPath:SimpAIOptionalReferenceVideoPath:reference_video")
        comfy_params.update_mapping_rule("reference_video2", "SimpAIOptionalReferenceVideoPath:SimpAIOptionalReferenceVideoPath2:reference_video")
        comfy_params.update_mapping_rule("video", "SimpAIH3TransitionSource:H3 Transition Sources:video")
        comfy_params.update_mapping_rule("video", "SimpAIH3LoopSource:H3 Loop Source:video")
        comfy_params.update_mapping_rule("video", "SimpAIH3RegionSource:H3 Region Source:video")
        comfy_params.update_mapping_rule("reference_video", "SimpAIH3TransitionSource:H3 Transition Sources:next_video")
        comfy_params.update_mapping_rule("audio", "SimpAIOptionalAudioPath:SimpAIOptionalAudioPath:audio")
        comfy_params.update_mapping_rule("audio2", "SimpAIOptionalAudioPath:SimpAIOptionalAudioPath2:audio")
        comfy_params.update_mapping_rule("audio3", "SimpAIOptionalAudioPath:SimpAIOptionalAudioPath3:audio")
        comfy_params.update_mapping_rule("clip_model", "CLIPLoader_Any:clip_model:clip_name")
        comfy_params.update_mapping_rule("clip_model", "CLIPLoaderGGUF_Any:clip_model:clip_name")
        comfy_params.update_mapping_rule("clip_model2", "CLIPLoader_Any:clip_model2:clip_name")
        comfy_params.update_mapping_rule("clip_model2", "CLIPLoaderGGUF_Any:clip_model2:clip_name")
        if task_class == "LTX":
            comfy_params.update_mapping_rule("vae_model", "VAELoader:vae_model:vae_name")
        if "bernini_video_upscale" in task_method_l:
            comfy_params.update_mapping_rule(
                "base_model",
                "DiffusionModelLoaderKJ:base_model:model_name",
            )
    if task_method == "flux_aio":
        comfy_params.update_mapping_rule("inpaint_model", "UNETLoader:inpaint_model:unet_name")
    if 'base_model_gguf' in default_params:
        comfy_params.delete_params(['base_model'])
    if 'base_model_gguf2' in default_params:
        comfy_params.delete_params(['base_model2'])
    if task_class in ['Flux', 'HyDiT', 'SD3x', 'Wan', 'Qwen','Z-image'] and task_name not in ['Flux', 'HyDiT', 'SD3x', 'Wan', 'Qwen', 'Z-image']:
        task_name = task_class
    if task_name == 'default':
        return ComfyTask(task_method, comfy_params, input_images, total_steps, progress_profile)
    
    elif task_name == 'SD3x':
        return ComfyTask(task_method, comfy_params, steps=total_steps, progress_profile=progress_profile)

    elif task_name in ['HyDiT']:
        if not modelsinfo.exists_model(catalog="checkpoints", model_path=default_params["base_model"]):
            config.downloading_hydit_model()
        return ComfyTask(task_method, comfy_params, steps=total_steps, progress_profile=progress_profile)
    
    elif task_name == 'Flux':
        return ComfyTask(task_method, comfy_params, input_images, total_steps, progress_profile)
    elif task_name == 'SD1.5' and '_aio' in task_method:
        return ComfyTask(task_method, comfy_params, input_images, total_steps, progress_profile)
    else:  # SeamlessTiled
        return ComfyTask(task_method, comfy_params, input_images, total_steps, progress_profile)

def check_task_model():
    #check_model_files_from_download_of_preset_file
    pass
