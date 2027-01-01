from re import A
import re
import threading
import queue
from contextlib import contextmanager
import os
import sys
import getpass
import args_manager
from extras.inpaint_mask import generate_mask_from_image, SAMOptions
from modules.patch import PatchSettings, patch_settings, patch_all
from modules.comfy_progress_profile import format_profile_progress, format_sampling_progress, format_vosr2_progress, format_relayvsr_progress
from modules.comfy_progress_filter import use_progress_profile
from modules.comfy_prompt_compat import ComfyExecutionError, ComfyMediaUploadError
from modules.comfy_batch import ComfyBatchPipeline
from modules.comfy_file_outputs import save_comfy_file_outputs
from modules.gpu_task_lock import GpuTaskCancelled, exclusive_gpu_task, exclusive_task_lock
from modules.lora_stack import (
    REMOTE_LORA_WARNING_PROGRESS, build_fooocus_stack, prepare_stack_params,
    receive_remote_lora_warning, report_missing_prompt_loras,
)
from modules.media_generation import start_generation_task, track_generation_output, record_generation_batch, finish_generation_task
import modules.config

patch_all()

cloud_task_semaphore = threading.Semaphore(2)


def _standard_stream_is_closed(stream):
    if stream is None or getattr(stream, "closed", False):
        return True
    try:
        stream.write("")
        stream.flush()
    except (OSError, ValueError):
        return True
    return False


def _standard_stream_backup(name):
    stream = getattr(sys, f"__{name}__", None)
    if not _standard_stream_is_closed(stream):
        return stream
    return open(os.devnull, "w", encoding="utf-8", buffering=1)


def _restore_standard_streams_if_closed():
    if _standard_stream_is_closed(sys.stdout):
        sys.stdout = _standard_stream_backup("stdout")
    if _standard_stream_is_closed(sys.stderr):
        sys.stderr = _standard_stream_backup("stderr")


def _positive_int(value):
    try:
        result = int(value)
    except Exception:
        return None
    return result if result > 0 else None


def _normalize_prompt_text(text):
    if text is None:
        return ""
    return str(text).replace("\r\n", "\n").replace("\r", "\n")


def _is_minimax_h3_task(async_task):
    manifest = getattr(async_task, "simpleai_regen_manifest", None)
    manifest_preset = manifest.get("preset_name") if isinstance(manifest, dict) else None
    identifiers = (
        getattr(async_task, "task_method", None),
        getattr(async_task, "task_name", None),
        manifest_preset,
    )
    return any(
        "minimax_h3" in str(identifier or "").strip().lower().replace("-", "_")
        for identifier in identifiers
    )


def _is_minimax_music_task(async_task):
    if str(getattr(async_task, "content_type", "") or "").strip().lower() == "audio":
        return True
    manifest = getattr(async_task, "simpleai_regen_manifest", None)
    manifest_preset = manifest.get("preset_name") if isinstance(manifest, dict) else None
    identifiers = (
        getattr(async_task, "task_method", None),
        getattr(async_task, "task_name", None),
        manifest_preset,
    )
    return any(
        "music3" in str(identifier or "").strip().lower().replace("-", "_")
        for identifier in identifiers
    )


def _prepare_h3_pose_inputs(task):
    if str(getattr(task, "task_name", "")).strip().casefold() != "minimax-h3(pose)":
        return
    import numpy as np
    from modules.localization import localized_text
    from modules.util import normalize_gradio_image_value, normalize_gradio_sketch_value

    source = normalize_gradio_sketch_value(getattr(task, "scene_canvas_image", None), image_mode="RGB")
    pose = normalize_gradio_image_value(getattr(task, "scene_input_image1", None), image_mode="RGB")
    if source is None or source.get("image") is None or pose is None:
        state = getattr(task, "state", None)
        lang = (state.get("__lang") if isinstance(state, dict) else None) or getattr(task, "simpleai_lang", None) or "en"
        raise ValueError(localized_text(
            {"__lang": lang},
            "H3 Pose requires a character image (Picture 1) and a Pose Editor image (Picture 2).",
        ))

    # Hidden uploads and masks from a previous preset must not become H3 references.
    task.scene_canvas_image = dict(source, mask=np.zeros_like(source["image"], dtype=np.uint8))
    task.scene_input_image1 = pose
    for index in range(2, 9):
        setattr(task, f"scene_input_image{index}", None)
    for key in ("video", "reference_video", "reference_video2", "mask_video", "audio", "audio2", "audio3"):
        task.params_backend.pop(key, None)


def _resolve_inpaint_cfg_scale(task_class, task_method, cfg_scale):
    if task_class == 'Flux' and not str(task_method).startswith('flux2_'):
        return 30
    return cfg_scale


_NATIVE_METHOD_PRESET_NAMES = {
    'nvidia_vsr': {'nvidia-vsr'},
    'depth_anything_v2_video': {'depth-video', 'depth-anything-v2-video'},
    'topaz_starlight': {'topaz-starlight', 'topaz-starlight-video'},
    'seedvr2': {'seedvr2', 'seedvr2-video'},
}


def _resolve_native_method(task_method, native_process, task_name):
    normalized_method = str(task_method or '').strip().casefold().removeprefix('scene_')
    if normalized_method not in _NATIVE_METHOD_PRESET_NAMES:
        return None

    normalized_process = str(native_process or '').strip().casefold()
    normalized_name = (
        str(task_name or '')
        .strip()
        .casefold()
        .replace('_', '-')
        .replace(' ', '-')
    )
    if normalized_process == 'studio' or normalized_name in _NATIVE_METHOD_PRESET_NAMES[normalized_method]:
        return normalized_method
    return None


def _coerce_scene_var_number(task_method, value, index):
    """Keep fractional MOSS reference controls instead of truncating them."""
    method = str(task_method or '').strip().casefold().removeprefix('scene_')
    if index in (7, 8, 9, 10) and method.startswith('moss_reference'):
        return float(value)
    return int(value)


def _parse_resolution_pair(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = text.split(",", 1)[0].strip()
    if "|" in text:
        left, right = text.split("|", 1)
        left = left.strip()
        right = right.strip()
        if left.isdigit() and ":" in right:
            try:
                ratio_w, ratio_h = right.split(":", 1)
                width = int(left)
                ratio_w = float(ratio_w)
                ratio_h = float(ratio_h)
                if width > 0 and ratio_w > 0 and ratio_h > 0:
                    return width, int(round(width * ratio_h / ratio_w))
            except Exception:
                pass
    match = re.search(r"(\d+)\D+(\d+)", text.replace("×", "x").replace("*", "x"))
    if not match:
        return None
    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        return None
    return width, height


def _image_resolution(value):
    image = value.get("image") if isinstance(value, dict) else value
    shape = getattr(image, "shape", None)
    if not shape or len(shape) < 2:
        return None
    height = _positive_int(shape[0])
    width = _positive_int(shape[1])
    if not width or not height:
        return None
    return width, height


def _task_uses_uov_image(async_task):
    if getattr(async_task, "uov_input_image", None) is None:
        return False
    method = str(getattr(async_task, "uov_method", "") or "").strip().casefold()
    if method in ("", "disabled", "none"):
        return False
    current_tab = str(getattr(async_task, "current_tab", "") or "").strip().casefold()
    return current_tab == "uov" or (
        current_tab == "ip" and bool(getattr(async_task, "mixing_image_prompt_and_vary_upscale", False))
    )


def _initial_resolution_from_task(async_task):
    if _task_uses_uov_image(async_task):
        uov_size = _image_resolution(getattr(async_task, "uov_input_image", None))
        if uov_size:
            return uov_size

    overwrite_width = _positive_int(getattr(async_task, "overwrite_width", None))
    overwrite_height = _positive_int(getattr(async_task, "overwrite_height", None))
    if overwrite_width and overwrite_height:
        return overwrite_width, overwrite_height

    parsed = _parse_resolution_pair(getattr(async_task, "aspect_ratios_selection", None))
    if parsed:
        return parsed

    raise ValueError(f"Invalid aspect ratio selection: {getattr(async_task, 'aspect_ratios_selection', None)!r}")


def _should_persist_output(async_task):
    """Video and audio outputs are final media and must not use the image-only save policy."""
    content_type = str(getattr(async_task, "content_type", "") or "").strip().lower()
    if content_type in ("video", "audio"):
        return True
    return not bool(getattr(async_task, "should_enhance", False)) or not bool(
        getattr(async_task, "save_final_enhanced_image_only", False)
    )


def _clip_skip_max():
    try:
        import modules.flags as flags

        return int(getattr(flags, "clip_skip_max", 12))
    except Exception:
        return 12


def _default_clip_skip_value():
    try:
        value = int(getattr(modules.config, "default_clip_skip", 2))
    except Exception:
        value = 2
    maximum = _clip_skip_max()
    if value < 1 or value > maximum:
        return 2
    return value


def _normalize_clip_skip(value):
    try:
        normalized = int(value)
    except Exception:
        return _default_clip_skip_value()
    if normalized < 1 or normalized > _clip_skip_max():
        return _default_clip_skip_value()
    return normalized


def _is_custom_model_choice(model_name):
    if model_name is None:
        return False
    model_name = str(model_name).strip()
    return model_name != "" and model_name.lower() not in ("auto", "none", "default (model)")


def _model_type_from_name(model_name):
    model_name = str(model_name or "").strip()
    return 2 if model_name.lower().endswith(".gguf") else 1


@contextmanager
def external_exclusive_task():
    global pending_tasks
    with processing_lock:
        pending_tasks += 1
    try:
        with exclusive_gpu_task():
            yield
    finally:
        with processing_lock:
            pending_tasks = max(0, int(pending_tasks) - 1)


class AsyncTask:
    def __init__(self, args, task_id=None):
        self.args = args
        self.yields = []
        self.results = []
        from modules.flags import Performance, MetadataScheme, ip_list, cn_color, disabled, task_class_mapping, default_vae, default_clip
        from modules.lora_params import sync_loras_to_params_backend
        from modules.util import get_enabled_loras, normalize_gradio_inpaint_value
        import uuid
        import args_manager
        import re
        import time
        import shared
        import enhanced.all_parameters as ads
        import simpleai_base.api_params as api_params
        import modules.regen_manifest as regen_manifest
        import logging
        from enhanced.logger import format_name

        logger = logging.getLogger(format_name(__name__))
        regen_manifest.ensure_api_params_backend_arg(api_params)
        backend_args = getattr(api_params, 'backend_args', None)
        if isinstance(backend_args, list):
            for backend_arg_name in ('upscale_model', 'moss_spectrum', 'keep_vlm_model_loaded', 'cloud_config_name', 'cloud_protocol', 'cloud_base_url', 'cloud_api_key', 'cloud_model', 'cloud_transparent_background'):
                if backend_arg_name not in backend_args:
                    backend_args.append(backend_arg_name)

        self.args = args.copy()
        self.yields = []
        self.results = []
        self.last_stop = False
        self.user_cancel_action = None
        self.processing = False
        self.task_id = str(uuid.uuid4()) if task_id is None else task_id
        self.remote_task = None
        self.img_paths = []
        self.mesh_media_ids = []
        self.svg_outputs = []
        self.lasttime = time.time()
        self.simpleai_comfy_prompt_accepted = False
        self.simpleai_comfy_prompt_id = None
        self.simpleai_comfy_prompt_accepted_at = None
        self.simpleai_comfy_batch = None
        self.final_prompts = []
        self.performance_loras = []

        if len(args) == 0:
            return

        args.reverse()
        self.generate_image_grid = args.pop()
        self.prompt = _normalize_prompt_text(args.pop())
        self.negative_prompt = _normalize_prompt_text(args.pop())
        self.style_selections = args.pop()

        self.performance_selection = Performance(args.pop())
        self.steps = self.performance_selection.steps()
        self.original_steps = self.steps

        self.aspect_ratios_selection = args.pop()
        self.image_number = args.pop()
        self.output_format = args.pop()
        self.seed = int(args.pop())
        self.read_wildcards_in_order = args.pop()
        self.sharpness = args.pop()
        self.cfg_scale = args.pop()
        self.base_model_name = args.pop()
        self.refiner_model_name = args.pop()
        self.refiner_switch = args.pop()
        self.loras = get_enabled_loras([(bool(lora[0]), str(lora[1]), float(lora[2])) for lora in args.pop()])

        if self.base_model_name is not None and self.base_model_name != 'None':
            self.base_model_name = str(self.base_model_name).replace("\\", os.sep).replace("/", os.sep)
            while self.base_model_name.startswith(os.sep):
                self.base_model_name = self.base_model_name[1:]
        if self.refiner_model_name is not None and self.refiner_model_name != 'None':
            self.refiner_model_name = str(self.refiner_model_name).replace("\\", os.sep).replace("/", os.sep)
            while self.refiner_model_name.startswith(os.sep):
                self.refiner_model_name = self.refiner_model_name[1:]
        
        self.input_image_checkbox = args.pop()
        self.current_tab = args.pop()
        self.uov_method = args.pop()
        self.uov_input_image = args.pop()
        self.outpaint_selections = args.pop()
        raw_inpaint_input_image = args.pop()
        self.inpaint_input_image = normalize_gradio_inpaint_value(raw_inpaint_input_image)
        if raw_inpaint_input_image is not self.inpaint_input_image:
            image_value = self.inpaint_input_image.get('image') if isinstance(self.inpaint_input_image, dict) else None
            mask_value = self.inpaint_input_image.get('mask') if isinstance(self.inpaint_input_image, dict) else None
            logger.info(
                '[UI-TRACE] inpaint_input.normalize | current_tab=%r, source_type=%s, normalized_type=%s, '
                'image_type=%s, image_shape=%r, mask_type=%s, mask_shape=%r',
                self.current_tab,
                type(raw_inpaint_input_image).__name__,
                type(self.inpaint_input_image).__name__,
                type(image_value).__name__ if image_value is not None else None,
                getattr(image_value, 'shape', None),
                type(mask_value).__name__ if mask_value is not None else None,
                getattr(mask_value, 'shape', None),
            )
        self.inpaint_additional_prompt = args.pop()
        self.inpaint_mask_image_upload = args.pop()

        args.pop()  # legacy api_params positional slot
        args.pop()  # legacy api_params positional slot
        args.pop()  # legacy api_params positional slot
        args.pop()  # legacy api_params positional slot

        self.disable_preview = args.pop()
        self.disable_intermediate_results = args.pop()
        self.disable_seed_increment = args.pop()
        self.black_out_nsfw = args.pop()
        self.adm_scaler_positive = args.pop()
        self.adm_scaler_negative = args.pop()
        self.adm_scaler_end = args.pop()
        self.adaptive_cfg = args.pop()
        self.clip_skip = _normalize_clip_skip(args.pop())
        self.sampler_name = args.pop()
        self.scheduler_name = args.pop()
        self.vae_name = args.pop()
        self.overwrite_step = args.pop()
        self.overwrite_switch = args.pop()
        self.overwrite_width = args.pop()
        self.overwrite_height = args.pop()
        self.overwrite_vary_strength = args.pop()
        self.overwrite_upscale_strength = args.pop()
        self.mixing_image_prompt_and_vary_upscale = args.pop()
        self.mixing_image_prompt_and_inpaint = args.pop()
        self.debugging_cn_preprocessor = args.pop()
        self.skipping_cn_preprocessor = args.pop()
        self.canny_low_threshold = args.pop()
        self.canny_high_threshold = args.pop()
        self.refiner_swap_method = args.pop()
        self.controlnet_softness = args.pop()
        self.freeu_enabled = args.pop()
        self.freeu_b1 = args.pop()
        self.freeu_b2 = args.pop()
        self.freeu_s1 = args.pop()
        self.freeu_s2 = args.pop()
        self.debugging_inpaint_preprocessor = args.pop()
        self.inpaint_disable_initial_latent = args.pop()
        self.inpaint_engine = args.pop()
        if self.inpaint_engine is None or self.inpaint_engine == '':
            self.inpaint_engine = 'None'
        self.inpaint_strength = args.pop()
        self.inpaint_respective_field = args.pop()
        self.inpaint_advanced_masking_checkbox = args.pop()
        self.invert_mask_checkbox = args.pop()
        self.inpaint_erode_or_dilate = args.pop()

        self.params_backend = args.pop().copy()
        self.params_backend = api_params.convert_dict(self.params_backend)
        self.simpleai_lang = self.params_backend.pop('__lang', None)
        self.simpleai_regen_manifest = self.params_backend.pop(regen_manifest.KEY, None)
        if self.simpleai_regen_manifest:
            logger.info(
                "Regen manifest received by AsyncTask: preset=%s theme=%s",
                self.simpleai_regen_manifest.get("preset_name"),
                (self.simpleai_regen_manifest.get("ui_values") or {}).get("scene_theme"),
            )
        self.keep_vlm_model_loaded = bool(self.params_backend.pop('keep_vlm_model_loaded', False))
        logger.info(
            '[VLM KeepLoaded] AsyncTask received task_id=%s task_method=%s task_class=%s keep_vlm_model_loaded=%s',
            self.task_id,
            getattr(self, 'task_method', None),
            getattr(self, 'task_class', None),
            self.keep_vlm_model_loaded,
        )
        self.translation_methods = ads.get_admin_default('translation_methods')
        self.nickname = self.params_backend.pop('nickname')
        self.user_did = self.params_backend.pop('user_did')

        self.save_final_enhanced_image_only = args.pop() 
        self.save_final_enhanced_image_only = False if self.save_final_enhanced_image_only is None else self.save_final_enhanced_image_only
        self.save_metadata_to_images = args.pop()
        self.save_metadata_to_images = False if self.save_metadata_to_images is None else self.save_metadata_to_images
        self.metadata_scheme = args.pop()
        self.metadata_scheme = MetadataScheme.FOOOCUS if self.metadata_scheme is None else MetadataScheme(self.metadata_scheme)

        self.cn_tasks = {x: [] for x in [*ip_list, cn_color]}
        self.cn_task_num = 0
        cn_items = args.pop()
        cn_slots = list(enumerate(cn_items, 1))
        self.moss_reference_slots = {}
        if self.params_backend.get('task_method') == 'krea2_aio_cn':
            # Other presets retain their hidden upload slots when switching to Krea2.
            cn_slots = cn_slots[:1]
        elif self.params_backend.get('task_method') == 'moss_image_sft_aio_cn':
            cn_slots = [(slot, item) for slot, item in cn_slots[:4] if item[3] in ('ImagePrompt', 'Depth', cn_color)
                        and item[1] > 0 and item[2] != 0]
            self.mixing_image_prompt_and_vary_upscale = False
            self.mixing_image_prompt_and_inpaint = False
        for slot, cn_item in cn_slots:
            (cn_img, cn_stop, cn_weight, cn_type) = cn_item
            if cn_img is not None:
                task = [cn_img, cn_stop, cn_weight]
                self.cn_tasks[cn_type].append(task)
                if self.params_backend.get('task_method') == 'moss_image_sft_aio_cn':
                    self.moss_reference_slots[id(task)] = slot
                self.cn_task_num += 1

        self.debugging_dino = args.pop()
        self.dino_erode_or_dilate = args.pop()
        self.debugging_enhance_masks_checkbox = args.pop()

        self.enhance_input_image = args.pop()
        self.enhance_checkbox = args.pop()
        self.enhance_uov_method = args.pop()
        self.enhance_uov_strength = args.pop()
        self.enhance_uov_processing_order = args.pop()
        self.enhance_uov_prompt_type = args.pop()
        self.enhance_ctrls = args.pop()
        self.enhance_ctrls = [ctrls[1:] for ctrls in self.enhance_ctrls if ctrls[0]]
        self.should_enhance = self.enhance_checkbox and (self.enhance_uov_method != disabled.casefold() or len(self.enhance_ctrls) > 0)
        self.images_to_enhance_count = 0
        self.enhance_stats = {}

        self.task_class = self.params_backend.pop('backend_engine', 'Z-image')
        if self.task_class == 'SDXL':
            self.task_class = 'Comfy'
        self.task_name = self.params_backend.pop('preset', 'default')
        default_task_method = 'text2image' if self.task_class == 'Fooocus' else 'z_image_turbo_aio_cn'
        self.task_method = self.params_backend.pop('task_method', default_task_method)
        native_process = str(self.params_backend.get('native_process', '') or '').strip().casefold()
        self.simpleai_native_method = _resolve_native_method(self.task_method, native_process, self.task_name)
        self.simpleai_native_process = self.simpleai_native_method is not None
        self.task_class_full = task_class_mapping[self.task_class]
        self.clip_model_name = self.params_backend.get('clip_model', default_clip)
        if self.clip_model_name in (None, '', default_clip, default_vae, 'auto'):
            self.params_backend.pop('clip_model', None)
            self.clip_model_name = default_clip
        else:
            self.clip_model_name = str(self.clip_model_name).replace("\\", os.sep).replace("/", os.sep).lstrip(os.sep)
            self.params_backend['clip_model'] = self.clip_model_name
        self.upscale_model_name = self.params_backend.get('upscale_model', 'default')
        if self.upscale_model_name in (None, '', 'auto', 'default'):
            self.params_backend.pop('upscale_model', None)
            self.upscale_model_name = 'default'
        else:
            self.upscale_model_name = str(self.upscale_model_name).replace("\\", os.sep).replace("/", os.sep).lstrip(os.sep)
            self.params_backend['upscale_model'] = self.upscale_model_name

        if len(self.loras) > 0:
            sync_loras_to_params_backend(
                self.params_backend,
                self.loras,
                modules.config.default_max_lora_number,
                lora_filenames=modules.config.lora_filenames,
            )
        regen_manifest.sync_lora_backend_params(
            self.simpleai_regen_manifest,
            self.params_backend,
            modules.config.default_max_lora_number,
        )

        if self.task_class != 'Fooocus':
            is_custom_vae = self.vae_name not in (None, '', default_vae, 'auto')
            if is_custom_vae:
                self.params_backend.update({"vae_model": self.vae_name})
            else:
                self.params_backend.pop("vae_model", None)
            self.params_backend.update({"is_custom_vae": is_custom_vae})

        if 'display_step' in self.params_backend and self.overwrite_step!=-1:
            self.params_backend.pop('display_step')
            
        self.content_type = 'image'
        if 'scene_frontend' in self.params_backend:
            self.aspect_ratios_selection = self.params_backend.pop('scene_aspect_ratio')
            self.image_number = self.params_backend.pop('scene_image_number')
            self.scene_canvas_image = self.params_backend.pop('scene_canvas_image', None)
            self.scene_input_image1 = self.params_backend.pop('scene_input_image1', None)
            self.scene_input_image2 = self.params_backend.pop('scene_input_image2', None)
            self.scene_input_image3 = self.params_backend.pop('scene_input_image3', None)
            self.scene_input_image4 = self.params_backend.pop('scene_input_image4', None)
            self.scene_input_image5 = self.params_backend.pop('scene_input_image5', None)
            self.scene_input_image6 = self.params_backend.pop('scene_input_image6', None)
            self.scene_input_image7 = self.params_backend.pop('scene_input_image7', None)
            self.scene_input_image8 = self.params_backend.pop('scene_input_image8', None)
            self.scene_theme = self.params_backend.pop('scene_theme')
            self.scene_additional_prompt = self.params_backend.pop('scene_additional_prompt', None)
            self.scene_var_number = self.params_backend.pop('scene_var_number', None)
            self.scene_var_number2 = self.params_backend.pop('scene_var_number2', None)
            self.scene_var_number3 = self.params_backend.pop('scene_var_number3', None)
            self.scene_var_number4 = self.params_backend.pop('scene_var_number4', None)
            self.scene_var_number5 = self.params_backend.pop('scene_var_number5', None)
            self.scene_var_number6 = self.params_backend.pop('scene_var_number6', None)
            self.scene_var_number7 = self.params_backend.pop('scene_var_number7', None)
            self.scene_var_number8 = self.params_backend.pop('scene_var_number8', None)
            self.scene_var_number9 = self.params_backend.pop('scene_var_number9', None)
            self.scene_var_number10 = self.params_backend.pop('scene_var_number10', None)
            self.scene_video_duration = self.params_backend.pop('scene_video_duration', None)
            self.scene_switch_option1 = self.params_backend.pop('scene_switch_option1', None)
            self.scene_switch_option2 = self.params_backend.pop('scene_switch_option2', None)
            self.scene_switch_option3 = self.params_backend.pop('scene_switch_option3', None)
            self.scene_switch_option4 = self.params_backend.pop('scene_switch_option4', None)
            self.scene_steps = self.params_backend.pop('scene_steps', None)
            self.scene_frontend = self.params_backend.pop('scene_frontend')
            if self.scene_frontend.startswith('v'):
                self.content_type = 'video'
            elif self.scene_frontend.startswith('a'):
                self.content_type = 'audio'
        self.engine_type = self.params_backend.pop('engine_type', None)
        if self.engine_type == 'video':
            self.content_type = 'video'
        elif self.engine_type == 'audio':
            self.content_type = 'audio'
        _prepare_h3_pose_inputs(self)

class EarlyReturnException(BaseException):
    pass


import extras.control_hint as control_hint


def _control_hint_features(image_np):
    return control_hint.extract_features(image_np)


def _control_hint_match_flags(image_np):
    return control_hint.match_flags(image_np)


def detect_control_hint_type(image_np):
    return control_hint.detect_control_hint_type(image_np)


def auto_cn_skip_and_type(*args):
    if len(args) < 3:
        return []
    n = (len(args) - 1) // 2
    images = args[:n]
    types_in = list(args[n:2 * n])
    skipping = bool(args[-1])

    detected_types = []
    all_nonempty_detected = True
    any_detected = False

    for img, cur_type in zip(images, types_in):
        if img is None:
            detected_types.append(cur_type)
            continue
        detected = detect_control_hint_type(img)
        if detected is None:
            all_nonempty_detected = False
            detected_types.append(cur_type)
        else:
            any_detected = True
            detected_types.append(detected)

    new_skipping = skipping or (any_detected and all_nonempty_detected)
    return [new_skipping] + detected_types


def auto_cn_skip_preprocessors(*args):
    if len(args) < 3:
        return []
    import modules.flags as flags
    n = (len(args) - 1) // 2
    images = args[:n]
    types_in = list(args[n:2 * n])

    all_nonempty_detected = True
    any_detected = False

    for img, selected_type in zip(images, types_in):
        if img is None:
            continue
        flags_match = _control_hint_match_flags(img)
        if flags_match is None:
            all_nonempty_detected = False
            continue
        lineart_like, depth_like, pose_like = flags_match
        if selected_type == flags.cn_canny:
            ok = bool(lineart_like)
        elif selected_type == flags.cn_cpds:
            ok = bool(depth_like)
        elif selected_type == flags.cn_pose:
            ok = bool(pose_like)
        else:
            ok = False

        if not ok:
            all_nonempty_detected = False
        else:
            any_detected = True

    new_skipping = any_detected and all_nonempty_detected
    return [new_skipping]


def worker():
    global async_tasks, worker_processing, pending_tasks, executing_task_id


    import os
    import traceback
    import math
    import numpy as np
    import torch
    import time
    import shared
    import random
    import copy
    import cv2
    import re
    import json
    import modules.default_pipeline as pipeline
    import modules.core as core
    import modules.flags as flags
    import modules.patch
    import modules.regen_manifest as regen_manifest
    import ldm_patched.modules.model_management
    import extras.preprocessors as preprocessors
    import modules.inpaint_worker as inpaint_worker
    import modules.constants as constants
    import extras.ip_adapter as ip_adapter
    import extras.face_crop
    import enhanced.wildcards as wildcards
    import enhanced.version as version
    import enhanced.translator as translator
    import enhanced.all_parameters as ads

    from extras.censor import default_censor
    from modules.sdxl_styles import apply_style, get_random_style, fooocus_expansion, apply_arrays, random_style_name
    from modules.private_logger import log, p2p_log
    from extras.expansion import safe_str
    from modules.util import (remove_empty_str, join_prompts, HWC3, resize_image, get_image_shape_ceil, set_image_shape_ceil,
                              get_shape_ceil, resample_image, erode_or_dilate,
                              apply_wildcards, normalize_inpaint_mask_upload, generate_temp_filename)
    from modules.lora_params import sync_loras_to_params_backend
    from modules.comfy_pe_metadata import capture_pe_result, pe_metadata_rows
    from modules.pe_models import pe_supported_task
    from modules.upscaler import perform_upscale
    from modules.flags import Performance
    from modules.meta_parser import get_metadata_parser, MetadataParser
    from modules.model_loader import is_models_file_absent

    from enhanced.simpleai import comfyd, comfyclient_pipeline as comfypipeline, get_echo_off, p2p_task
    from enhanced.comfy_task import get_comfy_task
    from enhanced.all_parameters import default as default_params
    from enhanced.vlm import VLM
    from enhanced.llamacpp_vlm import llamacpp_vlm
    from modules.llama_cpp_runtime import is_cpu_only_llama_model_loaded
    from modules.native_video_preview import create_native_video_progress_callback
    import logging
    from enhanced.logger import format_name
    logger = logging.getLogger(format_name(__name__))

    vlm = VLM()
    pid = os.getpid()
    logger.info(f'Started worker with PID {pid}')

    try:
        async_gradio_app = shared.gradio_root
        flag = 'App started successful.'
        if hasattr(async_gradio_app, 'local_url') and async_gradio_app.local_url:
            flag += f' Use the app with {str(async_gradio_app.local_url)}'
        if hasattr(async_gradio_app, 'server_name') and hasattr(async_gradio_app, 'server_port') and async_gradio_app.server_name and async_gradio_app.server_port:
            if 'Use the app with' in flag:
                flag += f' or {str(async_gradio_app.server_name)}:{str(async_gradio_app.server_port)}'
            else:
                flag += f'Use the app with {str(async_gradio_app.server_name)}:{str(async_gradio_app.server_port)}'
        if hasattr(async_gradio_app, 'share') and async_gradio_app.share_url:
            flag += f''' or {async_gradio_app.share_url}'''
        logger.info(flag)
    except Exception as e:
        logger.info(e)
    ldm_patched.modules.model_management.print_memory_info("worker init")

    def progressbar(async_task, number, text, img=None):
        if async_task.remote_task is not None:
            p2p_task.call_remote_progress(async_task, number, text, img)
            return

        if number == REMOTE_LORA_WARNING_PROGRESS:
            receive_remote_lora_warning(async_task, text)
            async_task.lasttime = time.time()
            return

        async_task.yields.append(['preview', (number, text, img)])
        async_task.lasttime = time.time()

    def native_video_progress(async_task, source_path):
        # AsyncTask copies this value from the request's state.__lang field.
        language = getattr(async_task, 'simpleai_lang', None)
        return create_native_video_progress_callback(
            source_path,
            language=language,
            enabled=not bool(getattr(async_task, 'disable_preview', False)),
            progress_sink=lambda number, text, img: progressbar(async_task, number, text, img),
        )

    def clamp_progress_total(current_step, reported_total_steps):
        try:
            current_i = int(current_step)
            total_i = int(reported_total_steps) if reported_total_steps is not None else 0
            return max(current_i, total_i, 1)
        except Exception:
            return reported_total_steps

    def yield_result(async_task, imgs, progressbar_index, black_out_nsfw, censor=True, do_not_show_finished_images=False):
        if async_task.remote_task is not None:
            p2p_task.call_remote_result(async_task, imgs, progressbar_index, black_out_nsfw, censor, do_not_show_finished_images)
            return
        if imgs is None:
            imgs = async_task.img_paths
            async_task.img_paths = []
        if not isinstance(imgs, list):
            imgs = [imgs]

        if censor and (modules.config.default_black_out_nsfw or black_out_nsfw):
            progressbar(async_task, progressbar_index, '检测NSFW ...')
            imgs = default_censor(imgs)

        async_task.results = async_task.results + imgs
        async_task.lasttime = time.time()

        if do_not_show_finished_images:
            logger.info(
                "[UI-TRACE] yield_result.hidden | total_results=%s, incoming=%s, disable_intermediate_results=%s",
                len(async_task.results),
                len(imgs),
                getattr(async_task, "disable_intermediate_results", None),
            )
            return

        logger.info(
            "[UI-TRACE] yield_result.emit | total_results=%s, incoming=%s, disable_intermediate_results=%s",
            len(async_task.results),
            len(imgs),
            getattr(async_task, "disable_intermediate_results", None),
        )
        async_task.yields.append(['results', async_task.results])
        return

    def image_log(async_task, img, metadata, metadata_parser: MetadataParser | None = None, output_format=None, task=None, persist_image=True, user_did=None, remote_task=None):
        paths, image, log_item = log(img, metadata, metadata_parser, output_format, task, persist_image, user_did, remote_task)
        if remote_task is None:
            track_generation_output(async_task, paths)
        async_task.img_paths.append(paths)
        async_task.lasttime = time.time()
        if remote_task is not None:
            p2p_task.call_remote_save_and_log(async_task, image, log_item)

    def p2p_save_and_log(async_task, result_img, result_log):
        paths = p2p_log(result_img, result_log, async_task.output_format, persist_image=True, user_did=async_task.user_did)
        track_generation_output(async_task, paths)
        async_task.img_paths.append(paths)
    
    def stop_processing(async_task, processing_start_time, status="Finished"):
        finish_generation_task(async_task, status)
        async_task.processing = False
        async_task.img_paths = []
        processing_time = (int(time.time() * 1000) - processing_start_time)/1000.0
        if status=="Finished":
            logger.info(f'Processing time (total): {processing_time:.2f} seconds')
        else:
            if processing_start_time==0:
                logger.info(f'Processing stop, status:{status}')
            else:
                logger.info(f'Processing time (total): {processing_time:.2f} seconds, status:{status}')
        if async_task.task_class in flags.comfy_classes and not getattr(async_task, 'simpleai_native_process', False):
            _restore_standard_streams_if_closed()
            if ads.get_admin_default('comfyd_active_checkbox'):
                comfyd.finished()
            else:
                comfyd.stop()
        if async_task.remote_task is not None:
            p2p_task.call_remote_stop(async_task, processing_start_time, status)
        return

    def finalize_task(async_task):
        finish_generation_task(async_task)
        if async_task.generate_image_grid:
            build_image_wall(async_task)
        async_task.yields.append(['finish', async_task.results])

    def interrupt_processing(prompt_id=None):
        _restore_standard_streams_if_closed()
        if getattr(prompt_id, "task_class", None) == 'Cloud':
            return
        if getattr(prompt_id, "simpleai_native_process", False):
            return
        batch = getattr(prompt_id, "simpleai_comfy_batch", None)
        if batch is not None:
            batch.cancel(prompt_id.last_stop)
            ldm_patched.modules.model_management.interrupt_current_processing()
            return
        target_prompt_id = None
        if isinstance(prompt_id, str):
            target_prompt_id = str(prompt_id).strip() or None
        elif prompt_id is not None:
            target_prompt_id = str(getattr(prompt_id, "simpleai_comfy_prompt_id", "") or "").strip() or None
        if target_prompt_id:
            logger.info("[Generate] interrupt_processing: prompt_id=%s", target_prompt_id)
            try:
                comfypipeline.interrupt(prompt_id=target_prompt_id)
            except TypeError:
                comfyd.interrupt()
        else:
            comfyd.interrupt()
        ldm_patched.modules.model_management.interrupt_current_processing()

    def mark_comfy_prompt_accepted(async_task, prompt_id, _result=None):
        async_task.simpleai_comfy_prompt_id = prompt_id
        async_task.simpleai_comfy_prompt_accepted = True
        async_task.simpleai_comfy_prompt_accepted_at = time.time()
        logger.info(
            "[Generate] comfy_prompt_accepted: task_id=%s, prompt_id=%s",
            async_task.task_id, prompt_id,
        )
        if async_task.last_stop in ['stop', 'skip']:
            logger.info(
                "[Generate] replay_cancel_after_prompt_accept: task_id=%s, prompt_id=%s, action=%s",
                async_task.task_id, prompt_id, async_task.last_stop,
            )
            interrupt_processing(async_task)

    def run_native_seedvr2(async_task, processing_start_time):
        from enhanced import seedvr2

        status = "Finished"
        try:
            source_path = seedvr2.nvidia_vsr.resolve_input_video(async_task.params_backend)
            output_root = modules.config.get_user_path_outputs(async_task.user_did)
            _, output_path, _ = generate_temp_filename(folder=output_root, extension="mp4")
            result = seedvr2.run_seedvr2(
                source_path,
                output_path,
                async_task,
                language=getattr(async_task, "simpleai_lang", None),
                progress_callback=lambda number, text, image: progressbar(async_task, number, text, image),
                cancel_callback=lambda: async_task.last_stop in ("stop", "skip"),
                preview_enabled=not bool(getattr(async_task, "disable_preview", False)),
            )
            async_task.results = []
            yield_result(
                async_task,
                [result["output_path"]],
                100,
                getattr(async_task, "black_out_nsfw", False),
                censor=False,
                do_not_show_finished_images=bool(getattr(async_task, "disable_intermediate_results", False)),
            )
            try:
                from modules.media_library import queue_media_file_index

                queue_media_file_index(result["output_path"], user_did=async_task.user_did)
            except Exception:
                logger.debug("Native SeedVR2 media indexing was not queued", exc_info=True)
            logger.info(
                "Native SeedVR2 finished: task_id=%s output=%s frames=%s fps=%s size=%sx%s "
                "dit=%s vae=%s encoder=%s audio_muxed=%s",
                async_task.task_id, result["output_path"], result["output_frames"], result["output_fps"],
                result["output_width"], result["output_height"], result["dit_model"], result["vae_model"],
                result["encoder"], result["audio_muxed"],
            )
        except seedvr2.SeedVR2Cancelled:
            action = async_task.last_stop if async_task.last_stop in ("stop", "skip") else "stop"
            async_task.user_cancel_action = action
            status = "Skipped" if action == "skip" else "Stopped"
            progressbar(async_task, 100, seedvr2.nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                "SeedVR2 was stopped by the user.", "SeedVR2 已由用户停止。",
            ))
        except Exception as exc:
            status = "Failed"
            async_task.simpleai_native_error = str(exc)
            logger.exception("Native SeedVR2 failed: task_id=%s", async_task.task_id)
            progressbar(async_task, 100, seedvr2.nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                f"SeedVR2 failed: {exc}", f"SeedVR2 处理失败：{exc}",
            ))
        finally:
            stop_processing(async_task, processing_start_time, status)

    def run_native_nvidia_vsr(async_task, processing_start_time):
        from enhanced import nvidia_vsr

        output_path = None
        preview_session = None
        status = "Finished"
        try:
            source_path = nvidia_vsr.resolve_input_video(async_task.params_backend)
            output_root = modules.config.get_user_path_outputs(async_task.user_did)
            _, output_path, _ = generate_temp_filename(folder=output_root, extension="mp4")
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            report_progress, preview_session = native_video_progress(async_task, source_path)

            result = nvidia_vsr.run_nvidia_vsr(
                source_path,
                output_path,
                async_task,
                language=getattr(async_task, "simpleai_lang", None),
                progress_callback=report_progress,
                cancel_callback=lambda: async_task.last_stop in ("stop", "skip"),
            )
            async_task.results = []
            yield_result(
                async_task,
                [result["output_path"]],
                100,
                getattr(async_task, "black_out_nsfw", False),
                censor=False,
                do_not_show_finished_images=bool(getattr(async_task, "disable_intermediate_results", False)),
            )
            try:
                from modules.media_library import queue_media_file_index

                queue_media_file_index(result["output_path"], user_did=async_task.user_did)
            except Exception:
                logger.debug("Native Nvidia VSR media indexing was not queued", exc_info=True)
            logger.info(
                "Native Nvidia VSR finished: task_id=%s input=%s output=%s source_frames=%s output_frames=%s "
                "source_fps=%s output_fps=%s size=%sx%s encoder=%s audio_muxed=%s",
                async_task.task_id,
                source_path,
                result["output_path"],
                result["source_frames"],
                result["output_frames"],
                result["source_fps"],
                result["output_fps"],
                result["output_width"],
                result["output_height"],
                result["encoder"],
                result["audio_muxed"],
            )
        except nvidia_vsr.NvidiaVSRCancelled:
            action = async_task.last_stop if async_task.last_stop in ("stop", "skip") else "stop"
            async_task.user_cancel_action = action
            status = "Skipped" if action == "skip" else "Stopped"
            title = nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                "NVIDIA VSR was stopped by the user.",
                "NVIDIA VSR 已由用户停止。",
            )
            progressbar(async_task, 100, title)
        except Exception as exc:
            status = "Failed"
            logger.exception("Native Nvidia VSR failed: task_id=%s", async_task.task_id)
            async_task.simpleai_native_error = str(exc)
            title = nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                f"NVIDIA VSR failed: {exc}",
                f"NVIDIA VSR 处理失败：{exc}",
            )
            progressbar(async_task, 100, title)
        finally:
            if preview_session is not None:
                preview_session.close()
            stop_processing(async_task, processing_start_time, status)

    def run_native_depth_anything_v2_video(async_task, processing_start_time):
        from enhanced import depth_anything_v2_video, nvidia_vsr

        output_path = None
        preview_session = None
        status = "Finished"
        try:
            source_path = nvidia_vsr.resolve_input_video(async_task.params_backend)
            output_root = modules.config.get_user_path_outputs(async_task.user_did)
            _, output_path, _ = generate_temp_filename(folder=output_root, extension="mp4")
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            report_progress, preview_session = native_video_progress(async_task, source_path)

            result = depth_anything_v2_video.run_depth_anything_v2_video(
                source_path,
                output_path,
                async_task,
                language=getattr(async_task, "simpleai_lang", None),
                progress_callback=report_progress,
                cancel_callback=lambda: async_task.last_stop in ("stop", "skip"),
            )
            async_task.results = []
            yield_result(
                async_task,
                [result["output_path"]],
                100,
                getattr(async_task, "black_out_nsfw", False),
                censor=False,
                do_not_show_finished_images=bool(getattr(async_task, "disable_intermediate_results", False)),
            )
            try:
                from modules.media_library import queue_media_file_index

                queue_media_file_index(result["output_path"], user_did=async_task.user_did)
            except Exception:
                logger.debug("Native Depth Anything V2 media indexing was not queued", exc_info=True)
            logger.info(
                "Native Depth Anything V2 video finished: task_id=%s input=%s output=%s frames=%s "
                "fps=%s size=%sx%s encoder=%s",
                async_task.task_id,
                source_path,
                result["output_path"],
                result["output_frames"],
                result["output_fps"],
                result["output_width"],
                result["output_height"],
                result["encoder"],
            )
        except depth_anything_v2_video.DepthAnythingV2VideoCancelled:
            action = async_task.last_stop if async_task.last_stop in ("stop", "skip") else "stop"
            async_task.user_cancel_action = action
            status = "Skipped" if action == "skip" else "Stopped"
            title = nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                "Depth Anything V2 video was stopped by the user.",
                "Depth Anything V2 深度视频已由用户停止。",
            )
            progressbar(async_task, 100, title)
        except Exception as exc:
            status = "Failed"
            logger.exception("Native Depth Anything V2 video failed: task_id=%s", async_task.task_id)
            async_task.simpleai_native_error = str(exc)
            title = nvidia_vsr.localized_text(
                getattr(async_task, "simpleai_lang", None),
                f"Depth Anything V2 video failed: {exc}",
                f"Depth Anything V2 深度视频处理失败：{exc}",
            )
            progressbar(async_task, 100, title)
        finally:
            if preview_session is not None:
                preview_session.close()
            stop_processing(async_task, processing_start_time, status)

    def run_native_topaz_starlight(async_task, processing_start_time):
        from enhanced import topaz_starlight

        output_path = None
        preview_session = None
        status = "Finished"
        try:
            source_path = topaz_starlight.resolve_input_video(async_task.params_backend)
            output_root = modules.config.get_user_path_outputs(async_task.user_did)
            _, output_path, _ = generate_temp_filename(folder=output_root, extension="mp4")
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            report_progress, preview_session = native_video_progress(async_task, source_path)

            result = topaz_starlight.run_topaz_starlight(
                source_path,
                output_path,
                async_task,
                language=getattr(async_task, "simpleai_lang", None),
                progress_callback=report_progress,
                cancel_callback=lambda: async_task.last_stop in ("stop", "skip"),
            )
            async_task.results = []
            yield_result(
                async_task,
                [result["output_path"]],
                100,
                getattr(async_task, "black_out_nsfw", False),
                censor=False,
                do_not_show_finished_images=bool(getattr(async_task, "disable_intermediate_results", False)),
            )
            try:
                from modules.media_library import queue_media_file_index

                queue_media_file_index(result["output_path"], user_did=async_task.user_did)
            except Exception:
                logger.debug("Native Topaz Starlight media indexing was not queued", exc_info=True)
            logger.info(
                "Native Topaz Starlight finished: task_id=%s input=%s output=%s model=%s "
                "source_frames=%s output_frames=%s source_fps=%s output_fps=%s size=%sx%s "
                "audio_muxed=%s watermark_required=%s frame_count_mismatch=%s segments=%s "
                "segment_budget=%s engine=%s",
                async_task.task_id,
                source_path,
                result["output_path"],
                result["model_id"],
                result["source_frames"],
                result["output_frames"],
                result["source_fps"],
                result["output_fps"],
                result["output_width"],
                result["output_height"],
                result["audio_muxed"],
                result["watermark_required"],
                result.get("frame_count_mismatch", False),
                result.get("segment_count", 1),
                result.get("segment_frame_budget"),
                result["engine_path"],
            )
        except topaz_starlight.TopazStarlightCancelled:
            action = async_task.last_stop if async_task.last_stop in ("stop", "skip") else "stop"
            async_task.user_cancel_action = action
            status = "Skipped" if action == "skip" else "Stopped"
            title = topaz_starlight.localized_text(
                getattr(async_task, "simpleai_lang", None),
                "Topaz Starlight was stopped by the user.",
                "Topaz 星光已由用户停止。",
            )
            progressbar(async_task, 100, title)
        except Exception as exc:
            status = "Failed"
            logger.exception("Native Topaz Starlight failed: task_id=%s", async_task.task_id)
            async_task.simpleai_native_error = str(exc)
            title = topaz_starlight.localized_text(
                getattr(async_task, "simpleai_lang", None),
                f"Topaz Starlight failed: {exc}",
                f"Topaz 星光处理失败：{exc}",
            )
            progressbar(async_task, 100, title)
        finally:
            if preview_session is not None:
                preview_session.close()
            stop_processing(async_task, processing_start_time, status)

    def run_cloud_task(async_task: AsyncTask):
        from modules import cloud_image
        preparation_start_time = int(time.time() * 1000)
        acquired_cloud_slot = False
        try:
            if async_task.last_stop == 'skip':
                logger.info('User skipped Cloud task before start')
                async_task.user_cancel_action = 'skip'
                async_task.last_stop = False
                stop_processing(async_task, preparation_start_time, 'Skipped')
                return
            if async_task.last_stop == 'stop':
                logger.info('User stopped Cloud task before start')
                async_task.user_cancel_action = 'stop'
                stop_processing(async_task, preparation_start_time, 'Stopped')
                return
            while not acquired_cloud_slot:
                if async_task.last_stop == 'skip':
                    logger.info('User skipped Cloud task while waiting for cloud slot')
                    async_task.user_cancel_action = 'skip'
                    async_task.last_stop = False
                    stop_processing(async_task, preparation_start_time, 'Skipped')
                    return
                if async_task.last_stop == 'stop':
                    logger.info('User stopped Cloud task while waiting for cloud slot')
                    async_task.user_cancel_action = 'stop'
                    stop_processing(async_task, preparation_start_time, 'Stopped')
                    return
                acquired_cloud_slot = cloud_task_semaphore.acquire(timeout=0.25)
            if async_task.last_stop == 'skip':
                logger.info('User skipped Cloud task')
                async_task.user_cancel_action = 'skip'
                async_task.last_stop = False
                stop_processing(async_task, preparation_start_time, 'Skipped')
                return
            if async_task.last_stop == 'stop':
                logger.info('User stopped Cloud task')
                async_task.user_cancel_action = 'stop'
                stop_processing(async_task, preparation_start_time, 'Stopped')
                return
            async_task.processing = True
            async_task.cloud_error = ""
            start_generation_task(async_task)
            cloud_image.generate(
                async_task,
                progressbar,
                yield_result,
                stop_processing,
                preparation_start_time,
            )
        except Exception as error:
            async_task.cloud_error = str(error)
            logger.exception('Cloud image generation failed')
            stop_processing(async_task, preparation_start_time, str(error))
        finally:
            if acquired_cloud_slot:
                cloud_task_semaphore.release()
            try:
                finalize_task(async_task)
            finally:
                with processing_lock:
                    cloud_tasks.pop(async_task.task_id, None)
                release_batch(getattr(async_task, "simpleai_batch_cancel_event", None))
                _notify_canvas_task_finished(async_task)

    def start_cloud_task(async_task: AsyncTask):
        async_task.processing = True
        with processing_lock:
            cancel_event = getattr(async_task, "simpleai_batch_cancel_event", None)
            if cancel_event is not None and cancel_event.is_set():
                async_task.last_stop = async_task.user_cancel_action = "stop"
            cloud_tasks[async_task.task_id] = async_task
        thread = threading.Thread(
            target=run_cloud_task,
            args=(async_task,),
            daemon=True,
            name=f"cloud-task-{async_task.task_id[:8]}",
        )
        try:
            thread.start()
        except Exception:
            with processing_lock:
                cloud_tasks.pop(async_task.task_id, None)
            raise
        return

    def build_image_wall(async_task):
        results = []

        if len(async_task.results) < 2:
            return

        for img in async_task.results:
            if isinstance(img, str) and os.path.exists(img):
                img = cv2.imread(img)
                img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            if not isinstance(img, np.ndarray):
                return
            if img.ndim != 3:
                return
            results.append(img)

        H, W, C = results[0].shape

        for img in results:
            Hn, Wn, Cn = img.shape
            if H != Hn:
                return
            if W != Wn:
                return
            if C != Cn:
                return

        cols = float(len(results)) ** 0.5
        cols = int(math.ceil(cols))
        rows = float(len(results)) / float(cols)
        rows = int(math.ceil(rows))

        wall = np.zeros(shape=(H * rows, W * cols, C), dtype=np.uint8)

        for y in range(rows):
            for x in range(cols):
                if y * cols + x < len(results):
                    img = results[y * cols + x]
                    wall[y * H:y * H + H, x * W:x * W + W, :] = img

        # must use deep copy otherwise gradio is super laggy. Do not use list.append() .
        async_task.results = async_task.results + [wall]
        return

    def prepare_comfy_task(async_task, task, denoising_strength, final_scheduler_name, steps, width, height, preparation=None):
        if preparation:
            params_backend = preparation['params_backend']
            input_images = preparation['input_images']
        else:
            params_backend = async_task.params_backend.copy()
            input_images = params_backend.pop('input_images', None)
            params_backend.pop('ui_options', None)
            reserved_vram = args_manager.args.reserve_vram
            if reserved_vram is None:
                reserved_vram = ads.get_admin_default('reserved_vram')
            cache_ram_enable = ads.get_admin_default('cache_ram_enable')
            cache_ram = ads.get_admin_default('cache_ram') if cache_ram_enable else 0
            modify_vars = {}
            if reserved_vram is not None:
                modify_vars["reserved_vram"] = reserved_vram
            if cache_ram is not None:
                modify_vars["cache_ram"] = cache_ram
            if modify_vars:
                comfyd.modify_variable(modify_vars)

            wavespeed_strength = ads.get_admin_default('wavespeed_strength')
            if wavespeed_strength > 0:
                params_backend.update({"wavespeed_strength": wavespeed_strength})
            if cache_ram is not None:
                params_backend.update({"cache_ram": cache_ram})
            logger.info(f'reserved_vram={reserved_vram}, wavespeed_strength={wavespeed_strength}, cache_ram={cache_ram}, cache_ram_enable={cache_ram_enable}')
            try:
                from enhanced import minimax_h3_reference_preprocess

                params_backend = minimax_h3_reference_preprocess.prepare_h3_reference_videos(
                    task_method=async_task.task_method,
                    params_backend=params_backend,
                    width=width,
                    height=height,
                    duration=(
                        getattr(async_task, "scene_video_duration", None)
                        or params_backend.get("video_duration")
                        or 5.0
                    ),
                    reference_images=[
                        getattr(async_task, "scene_canvas_image", None),
                        getattr(async_task, "scene_input_image1", None),
                        getattr(async_task, "scene_input_image2", None),
                        getattr(async_task, "scene_input_image3", None),
                        getattr(async_task, "scene_input_image4", None),
                        getattr(async_task, "scene_input_image5", None),
                        getattr(async_task, "scene_input_image6", None),
                        getattr(async_task, "scene_input_image7", None),
                        getattr(async_task, "scene_input_image8", None),
                    ],
                )
            except Exception as err:
                logger.warning("H3 reference frontend preprocess skipped: %s", err)
            if preparation is not None:
                preparation.update(params_backend=params_backend, input_images=input_images)
        from modules import comic_lettering

        if async_task.task_method in comic_lettering.METHODS and input_images is not None:
            slot = comic_lettering.SOURCE_PARAM
            if input_images.exists(slot) and not input_images.get_image_filename(slot):
                comfypipeline.wait_for_server_ready(process_alive_callback=comfyd.is_running)
                filename = comic_lettering.upload_source_webp(input_images.get(slot), comfypipeline.upload_file)
                input_images.set_image_filename(slot, filename)
        params = dict(
            prompt=join_prompts(*task.get("positive", [])),
            negative_prompt=join_prompts(*task.get("negative", [])),
            width=width,
            height=height,
            base_model=async_task.base_model_name,
            sampler=async_task.sampler_name,
            scheduler=final_scheduler_name,
            cfg_scale=async_task.cfg_scale,
            steps=steps,
            denoise=denoising_strength,
            seed=task['task_seed'],
        )
        params.update(params_backend)
        params["__lang"] = async_task.simpleai_lang
        if str(async_task.task_method).startswith("scene_magi2_"):
            params['magi2_disable_preview'] = bool(async_task.disable_preview)
        if str(async_task.task_method).startswith("scene_magi2_r2v"):
            from modules import magi2
            # The embedded client uploads video, reference_video and audio itself.
            for key in ("reference_video2", "audio2", "audio3"):
                path = magi2.media_path(params.get(key))
                if path and os.path.isfile(path):
                    comfypipeline.wait_for_server_ready(process_alive_callback=comfyd.is_running)
                    params[key] = comfypipeline.upload_file(path)
                    if not params[key]:
                        raise RuntimeError(f"MAGI-2: failed to upload {key}")
        comfy_task = get_comfy_task(
            async_task.user_did, async_task.task_class, async_task.task_name, async_task.task_method,
            params, input_images,
        )
        return comfy_task, params_backend

    def process_task(all_steps, async_task, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path, current_task_id,
                     denoising_strength, final_scheduler_name, goals, initial_latent, steps, switch, positive_cond,
                     negative_cond, task, loras, tiled, use_expansion, width, height, base_progress, preparation_steps,
                     total_count, show_intermediate_results, persist_image=True, comfy_prepared=None):
        generation_started = time.perf_counter()
        output_offset = len(getattr(async_task, 'media_generation_outputs', []))
        if async_task.last_stop is not False:
            interrupt_processing(async_task)

        if async_task.task_class in flags.comfy_classes:
            try:
                user_cert = shared.token.get_register_cert(async_task.user_did)
                comfy_task, params_backend = comfy_prepared or prepare_comfy_task(
                    async_task, task, denoising_strength, final_scheduler_name, steps, width, height,
                )
                if str(comfy_task.name).startswith('scene_magi2_'):
                    from modules import magi2
                    callback = magi2.progress_callback(
                        comfy_task.params.get_params(), async_task.simpleai_lang, current_task_id + 1,
                        total_count, preparation_steps, lambda n, text, img: progressbar(
                            async_task, n, text, None if async_task.disable_preview else img),
                        preview_cache_dir=(getattr(async_task, 'simpleai_magi_preview_cache', None)
                                           if async_task.remote_task is None and not async_task.disable_preview else None),
                    )
                elif async_task.disable_preview:
                    callback = None
                elif callback is not None and comfy_task.progress_profile is not None:
                    raw_callback = callback
                    profile_accumulator = comfy_task.progress_profile.accumulator()

                    def callback(step, total_steps, preview):
                        snapshot = profile_accumulator.update(step, total_steps)
                        async_task.simpleai_progress_snapshot = snapshot
                        return raw_callback(snapshot.current_step, snapshot.total_steps, preview)
                client_id = async_task.user_did
                if async_task.remote_task is not None:
                    client_id = async_task.remote_task

                if comfy_prepared is None:
                    async_task.simpleai_comfy_prompt_accepted = False
                    async_task.simpleai_comfy_prompt_id = None
                    async_task.simpleai_comfy_prompt_accepted_at = None

                def on_comfy_prompt_accepted(prompt_id, result=None):
                    if async_task.simpleai_comfy_prompt_id != prompt_id:
                        mark_comfy_prompt_accepted(async_task, prompt_id, result)

                extra_data = {
                    "extra_pnginfo": {
                        "workflow": {
                            "extra": {
                                "VHS_latentpreview": True,
                                "VHS_latentpreviewrate": 8
                            }
                        }
                    }
                }
                if getattr(async_task, "simpleai_return_gpu", False):
                    extra_data["simpai_return_gpu"] = True
                logger.info(f'Task Type == {async_task.content_type}')
                if async_task.content_type == 'video':
                    extra_data['is_vhs'] = True

                if ads.get_admin_default('advanced_logs'):
                    workflow_name = str(comfy_task.name or '')
                    workflow_files = [workflow_name]
                    if not workflow_name.lower().endswith('.json'):
                        workflow_files = [f'{workflow_name}_api.json', f'{workflow_name}.json']
                    workflow_bases = [
                        os.path.dirname(os.path.abspath(sys.argv[0])) if sys.argv else '',
                        os.getcwd(),
                        os.path.abspath(str(getattr(shared, 'root', os.getcwd()))),
                    ]
                    workflow_candidates = []
                    try:
                        user_workflow_path = shared.token.get_path_in_user_dir(
                            async_task.user_did,
                            os.path.join('workflows', workflow_files[0]),
                        )
                        if user_workflow_path:
                            workflow_candidates.append(('user', os.path.abspath(user_workflow_path)))
                    except Exception as exc:
                        logger.info('[Generate][ComfyDebug] user workflow path lookup failed: %s', exc)
                    for workflow_base in workflow_bases:
                        if not workflow_base:
                            continue
                        for workflow_file in workflow_files:
                            candidate = os.path.abspath(os.path.join(workflow_base, 'workflows', workflow_file))
                            if not any(path == candidate for _source, path in workflow_candidates):
                                workflow_candidates.append(('root', candidate))
                    workflow_probe = []
                    for source, path in workflow_candidates:
                        probe = {
                            'source': source,
                            'path': path,
                            'stat': 'missing',
                            'size': None,
                            'read': False,
                            'extended_read': None,
                            'parse': 'missing',
                            'error': None,
                        }
                        try:
                            probe['size'] = os.stat(path).st_size
                            probe['stat'] = 'ok'
                        except FileNotFoundError:
                            workflow_probe.append(probe)
                            continue
                        except Exception as exc:
                            probe['stat'] = f'{type(exc).__name__}: {exc}'
                            probe['parse'] = 'stat_error'
                            probe['error'] = f'{type(exc).__name__}: {exc}'
                            workflow_probe.append(probe)
                            continue
                        try:
                            with open(path, 'r', encoding='utf-8') as workflow_handle:
                                json.load(workflow_handle)
                            probe['read'] = True
                            probe['parse'] = 'ok'
                        except Exception as exc:
                            probe['parse'] = 'read_error'
                            probe['error'] = f'{type(exc).__name__}: {exc}'
                        if os.name == 'nt' and len(path) >= 2 and path[1] == ':':
                            extended_path = f'\\\\?\\{path}'
                            try:
                                with open(extended_path, 'rb') as workflow_handle:
                                    workflow_handle.read(1)
                                probe['extended_read'] = True
                            except Exception as exc:
                                probe['extended_read'] = f'{type(exc).__name__}: {exc}'
                        workflow_probe.append(probe)
                    logger.info(
                        '[Generate][ComfyDebug] workflow=%s workflow_probe=%s user=%s pid=%s user_did=%s argv0=%s cwd=%s shared_root=%s',
                        workflow_name,
                        workflow_probe,
                        getpass.getuser(),
                        os.getpid(),
                        async_task.user_did,
                        sys.argv[0] if sys.argv else '',
                        os.getcwd(),
                        getattr(shared, 'root', ''),
                    )
                    try:
                        native_sysinfo = json.loads(shared.token.get_sysinfo().to_json())
                        logger.info(
                            '[Generate][ComfyDebug] native_root_dir=%s native_exe_dir=%s native_exe_name=%s',
                            native_sysinfo.get('root_dir'),
                            native_sysinfo.get('exe_dir'),
                            native_sysinfo.get('exe_name'),
                        )
                    except Exception as exc:
                        logger.info('[Generate][ComfyDebug] native sysinfo unavailable: %s', exc)

                with use_progress_profile(comfy_task.progress_profile):
                    if comfy_prepared is not None:
                        imgs = async_task.simpleai_comfy_batch.receive(
                            current_task_id, callback, on_comfy_prompt_accepted,
                        )
                    else:
                        imgs = comfypipeline.process_flow(
                            client_id,
                            comfy_task.name,
                            comfy_task.params,
                            comfy_task.images,
                            callback=callback,
                            total_steps=comfy_task.steps,
                            extra_data=extra_data,
                            prompt_accepted_callback=on_comfy_prompt_accepted,
                            process_alive_callback=comfyd.is_running,
                        )
                if async_task.remote_task is None and async_task.simpleai_comfy_prompt_id:
                    try:
                        for media_type, media_id, path in save_comfy_file_outputs(
                            comfypipeline, async_task.simpleai_comfy_prompt_id, async_task.user_did,
                            {
                                "preset_id": async_task.task_name,
                                "generation_task_id": async_task.task_id,
                                "metadata": {
                                    "source": "studio",
                                    "prompt": task.get("task_prompt", ""),
                                    "negative_prompt": task.get("task_negative_prompt", ""),
                                    "parameters": {
                                        "Seed": task.get("task_seed"),
                                        "Model": async_task.base_model_name,
                                        "Steps": steps,
                                    },
                                },
                            },
                            cancelled=lambda: async_task.last_stop in ("stop", "skip"),
                        ):
                            if media_type == "svg":
                                async_task.svg_outputs.append({"media_id": media_id, "name": os.path.basename(path)})
                            else:
                                async_task.mesh_media_ids.append(media_id)
                                if async_task.task_method in ("scene_direct3d_v3", "scene_trellis2_texturing"):
                                    try:
                                        from modules.trellis_texturing import remember_views
                                        remember_views(async_task, path, media_id)
                                    except Exception:
                                        logger.exception("Unable to retain reference views for %s", media_id)
                            track_generation_output(async_task, path)
                    except Exception:
                        logger.exception("Unable to collect Comfy file outputs: %s", async_task.simpleai_comfy_prompt_id)
                if imgs:
                    from modules import ideogram46

                    pe_model = params_backend.get("pe_model") if pe_supported_task(async_task.task_method) else None
                    if ideogram46.method_key(async_task.task_method) in ideogram46.PROMPT_METHODS:
                        prompt_for_comfy = join_prompts(*task["positive"])
                        pe_model = (
                            ideogram46.MAGIC_PROMPT_LORA if ideogram46.should_expand(
                                prompt_for_comfy, async_task.task_method,
                                ideogram46.magic_prompt_enabled(params_backend, async_task.task_method),
                            ) else None
                        )
                    if pe_model:
                        capture_pe_result(comfypipeline, async_task.simpleai_comfy_prompt_id, pe_model, task)
                
                if inpaint_worker.current_task is not None:
                    imgs = [inpaint_worker.current_task.post_process(x) for x in imgs]
            except (ValueError, comfypipeline.ComfyServerUnavailableError) as e:
                if comfy_prepared is not None:
                    raise
                logger.info(f"comfy_task_error: {e}")
                current_progress = int(base_progress + (100 - preparation_steps) / float(all_steps) * steps)
                if async_task.simpleai_comfy_prompt_accepted:
                    logger.info(
                        "[Generate] comfy_task_error_after_prompt_accept: task_id=%s, prompt_id=%s",
                        async_task.task_id,
                        async_task.simpleai_comfy_prompt_id,
                    )
                else:
                    logger.info(
                        "[Generate] comfy_task_error_before_prompt_accept: task_id=%s",
                        async_task.task_id,
                    )
                imgs = []
                return imgs, [], current_progress
            logger.info(f'comfypipeline.process_flow finished.')
        else:
            if 'cn' in goals:
                for cn_flag, cn_path in [
                    (flags.cn_canny, controlnet_canny_path),
                    (flags.cn_cpds, controlnet_cpds_path),
                    (flags.cn_pose, controlnet_pose_path)
                ]:
                    for cn_img, cn_stop, cn_weight in async_task.cn_tasks[cn_flag]:
                        positive_cond, negative_cond = core.apply_controlnet(
                            positive_cond, negative_cond,
                            pipeline.loaded_ControlNets[cn_path], cn_img, cn_weight, 0, cn_stop)
            imgs = pipeline.process_diffusion(
                positive_cond=positive_cond,
                negative_cond=negative_cond,
                steps=steps,
                switch=switch,
                width=width,
                height=height,
                image_seed=task['task_seed'],
                callback=callback,
                sampler_name=async_task.sampler_name,
                scheduler_name=final_scheduler_name,
                latent=initial_latent,
                denoise=denoising_strength,
                tiled=tiled,
                cfg_scale=async_task.cfg_scale,
                refiner_swap_method=async_task.refiner_swap_method,
                disable_preview=async_task.disable_preview
            )
            del positive_cond, negative_cond  # Save memory
            if inpaint_worker.current_task is not None:
                imgs = [inpaint_worker.current_task.post_process(x) for x in imgs]
            logger.info(f'pipeline.process_diffusion finished.')

        current_progress = int(base_progress + (100 - preparation_steps) / float(all_steps) * int(all_steps/async_task.image_number))
        if (modules.config.default_black_out_nsfw or async_task.black_out_nsfw) and async_task.content_type == 'image':
            progressbar(async_task, current_progress, '检测NSFW ...')
            imgs = default_censor(imgs)
        media_save_label = '保存已生成音频' if async_task.content_type == 'audio' else ('保存已生成视频' if async_task.content_type == 'video' else '保存已生成图片')
        progressbar(async_task, current_progress, f'{media_save_label} {current_task_id + 1}/{total_count} ...')
        save_and_log(async_task, height, imgs, task, use_expansion, width, loras, goals, persist_image)
        record_generation_batch(
            async_task, getattr(async_task, 'media_generation_outputs', [])[output_offset:],
            round((time.perf_counter() - generation_started) * 1000), output_count=len(imgs),
        )
        yield_result(async_task, None, current_progress, async_task.black_out_nsfw, False,
                     do_not_show_finished_images=not show_intermediate_results or async_task.disable_intermediate_results)
        
        logger.info(f'The process_task end.')
        return imgs, async_task.img_paths, current_progress

    def apply_patch_settings(async_task):
        patch_settings[pid] = PatchSettings(
            async_task.sharpness,
            async_task.adm_scaler_end,
            async_task.adm_scaler_positive,
            async_task.adm_scaler_negative,
            async_task.controlnet_softness,
            async_task.adaptive_cfg
        )

    def save_and_log(async_task, height, imgs, task, use_expansion, width, loras, goals, persist_image=True):
        refiner_model_name = async_task.refiner_model_name
        refiner_switch = async_task.refiner_switch
        if async_task.task_class != 'Fooocus' and refiner_model_name == '':
            refiner_model_name, refiner_switch = getattr(async_task, 'simpleai_refiner_metadata', None) or (
                refiner_model_name, refiner_switch,
            )
        for index, x in enumerate(imgs):
            scene_task = None
            if hasattr(async_task, 'scene_frontend'):
                scene_task = async_task.task_method
            cn_tasks = [ f'{flags.cn_name_map[n]}-{len(v)}' for n, v in async_task.cn_tasks.items() if len(v)>0]
            cn_tasks = '|'.join(cn_tasks)
            if 'vary' in goals and 'hires.fix' in async_task.uov_method:
                goals = [v if v!='vary' else 'hires.fix' for v in goals]
            goals = [v if v!='cn' else f'cn({cn_tasks})' for v in goals]
            if isinstance(x, np.ndarray):
                height, width, C = x.shape
            if async_task.task_class not in ['Fooocus'] and async_task.should_enhance and (index+1)==len(imgs):
                persist_image = True
            d = [('Prompt', 'prompt', task['log_positive_prompt']),
                 ('Negative Prompt', 'negative_prompt', task['log_negative_prompt']),
                 ('Fooocus V2 Expansion', 'prompt_expansion', task['expansion']),
                 ('Styles', 'styles',
                  str(task['styles'] if not use_expansion else [fooocus_expansion] + task['styles'])),
                 ('Performance', 'performance', async_task.performance_selection.value),
                 ('Steps', 'steps', async_task.steps),
                 ('Resolution', 'resolution', str((width, height))),
                 ('Guidance Scale', 'guidance_scale', async_task.cfg_scale),
                 ('Sharpness', 'sharpness', async_task.sharpness),
                 ('ADM Guidance', 'adm_guidance', str((
                     modules.patch.patch_settings[pid].positive_adm_scale,
                     modules.patch.patch_settings[pid].negative_adm_scale,
                     modules.patch.patch_settings[pid].adm_scaler_end))),
                 ('Base Model', 'base_model', async_task.base_model_name),
                 ('Refiner Model', 'refiner_model', refiner_model_name),
                 ('Refiner Switch', 'refiner_switch', refiner_switch)]
            if goals:
                d.append(('Image2Image', 'image2image', ",".join(goals)))
            if scene_task:
                d.append(('Scene Task', 'scene_task', scene_task))
            if getattr(async_task, 'scene_additional_prompt', None):
                d.append(('Additional Prompt', 'additional_prompt', str(async_task.scene_additional_prompt)))

            if refiner_model_name != 'None':
                if async_task.overwrite_switch > 0:
                    d.append(('Overwrite Switch', 'overwrite_switch', async_task.overwrite_switch))
                if async_task.refiner_swap_method != flags.refiner_swap_method:
                    d.append(('Refiner Swap Method', 'refiner_swap_method', async_task.refiner_swap_method))
            if modules.patch.patch_settings[pid].adaptive_cfg != modules.config.default_cfg_tsnr:
                d.append(
                    ('CFG Mimicking from TSNR', 'adaptive_cfg', modules.patch.patch_settings[pid].adaptive_cfg))

            d.append(('Sampler', 'sampler', async_task.sampler_name))
            d.append(('Scheduler', 'scheduler', async_task.scheduler_name))
            d.append(('CLIP / Text Encoder', 'clip_model', async_task.clip_model_name))
            if task.get("pe_model") or (
                async_task.task_method != "ideogram46_t2i_cn" and pe_supported_task(async_task.task_method)
            ):
                d.extend(pe_metadata_rows(task, async_task.params_backend.get("pe_model")))
            d.append(('VAE', 'vae', async_task.vae_name))
            d.append(('Upscale Model', 'upscale_model', async_task.upscale_model_name))
            d.append(('Seed', 'seed', str(task['task_seed'])))

            if async_task.freeu_enabled:
                d.append(('FreeU', 'freeu',
                          str((async_task.freeu_b1, async_task.freeu_b2, async_task.freeu_s1, async_task.freeu_s2))))

            for li, (n, w) in enumerate(loras):
                if n != 'None':
                    d.append((f'LoRA {li + 1}', f'lora_combined_{li + 1}', f'{n} : {w}'))

            metadata_parser = None
            if async_task.save_metadata_to_images:
                styles_name = task['styles'] if not use_expansion else [fooocus_expansion] + task['styles']
                styles_definition = {k: modules.sdxl_styles.styles[k] for k in styles_name if k and k not in ['Fooocus V2', 'Fooocus Enhance', 'Fooocus Sharp', 'Fooocus Masterpiece', 'Fooocus Photograph', 'Fooocus Negative', 'Fooocus Cinematic']}
                metadata_parser = get_metadata_parser(async_task.metadata_scheme)
                metadata_parser.set_data(task['log_positive_prompt'], task['positive'],
                                         task['log_negative_prompt'], task['negative'],
                                         async_task.steps, async_task.base_model_name, refiner_model_name,
                                         loras, async_task.vae_name, '')
            
            if getattr(async_task, 'simpleai_regen_manifest', None):
                regen_manifest.sync_model_backend_params(
                    async_task.simpleai_regen_manifest,
                    base_model_name=async_task.base_model_name,
                    refiner_model_name=refiner_model_name,
                    refiner_switch=refiner_switch,
                )
                if async_task.save_metadata_to_images:
                    logger.info(
                        "Regen manifest attached to output metadata: preset=%s theme=%s",
                        async_task.simpleai_regen_manifest.get("preset_name"),
                        (async_task.simpleai_regen_manifest.get("ui_values") or {}).get("scene_theme"),
                    )
                else:
                    logger.info(
                        "Regen manifest prepared but embedded metadata saving is disabled: preset=%s theme=%s",
                        async_task.simpleai_regen_manifest.get("preset_name"),
                        (async_task.simpleai_regen_manifest.get("ui_values") or {}).get("scene_theme"),
                    )
                d.append((regen_manifest.LABEL, regen_manifest.KEY, regen_manifest.dumps(async_task.simpleai_regen_manifest)))
            d.append(('Backend Engine', 'backend_engine', f'{async_task.task_class_full}:{async_task.task_method}' if async_task.task_method else async_task.task_class_full))
            d.append(('Metadata Scheme', 'metadata_scheme',
                      async_task.metadata_scheme.value if async_task.save_metadata_to_images else async_task.save_metadata_to_images))
            if not shared.token.is_guest(async_task.user_did):
                d.append(('User', 'created_by', f'{async_task.user_did}'))
            if async_task.remote_task is not None:
                d.append(('Generator', 'generated_by', f'{async_task.remote_task}'))
            d.append(('Version', 'version', f'{version.branch}_{version.get_simpai_ver()}'))
            image_log(async_task, x, d, metadata_parser, async_task.output_format, task, persist_image, async_task.user_did, async_task.remote_task)
            
        return

    def apply_control_nets(async_task, height, ip_adapter_face_path, ip_adapter_path, width, current_progress):
        def auto_skip_for(cn_img, cn_flag):
            f = _control_hint_features(cn_img)
            if f is None:
                return False, False
            if cn_flag == flags.cn_canny:
                auto_skip = bool(f["lineart_like"] or f["lineart_light_bg_like"])
                invert_needed = bool(f["lineart_light_bg_like"])
                if async_task.debugging_cn_preprocessor or auto_skip:
                    logger.info(f'[Preprocessor AutoSkip] kind=canny auto_skip={auto_skip} invert={invert_needed} mean_y={f["mean_y"]:.3f} std_y={f["std_y"]:.3f} ratio_dark={f["ratio_dark"]:.3f} ratio_bright={f["ratio_bright"]:.3f} ratio_light={f["ratio_light"]:.3f} ratio_mid={f["ratio_mid"]:.3f} edge_density={f["edge_density"]:.4f} edge_ratio={f["edge_ratio"]:.4f}')
                return auto_skip, invert_needed
            if cn_flag == flags.cn_cpds:
                auto_skip = bool(f["depth_like"])
                if async_task.debugging_cn_preprocessor or auto_skip:
                    logger.info(f'[Preprocessor AutoSkip] kind=depth auto_skip={auto_skip} mean_y={f["mean_y"]:.3f} std_y={f["std_y"]:.3f} ratio_dark={f["ratio_dark"]:.3f} ratio_bright={f["ratio_bright"]:.3f} ratio_mid={f["ratio_mid"]:.3f} edge_density={f["edge_density"]:.4f}')
                return auto_skip, False
            if cn_flag == flags.cn_pose:
                auto_skip = bool(f["pose_like"])
                if async_task.debugging_cn_preprocessor or auto_skip:
                    logger.info(f'[Preprocessor AutoSkip] kind=pose auto_skip={auto_skip} mean_y={f["mean_y"]:.3f} std_y={f["std_y"]:.3f} ratio_dark={f["ratio_dark"]:.3f} ratio_bright={f["ratio_bright"]:.3f} ratio_mid={f["ratio_mid"]:.3f} sat_hi_ratio={f["sat_hi_ratio"]:.3f} sat_fg_mean={f["sat_fg_mean"]:.3f}')
                return auto_skip, False
            return False, False

        for task in async_task.cn_tasks[flags.cn_canny]:
            cn_img, cn_stop, cn_weight = task
            cn_img = HWC3(cn_img)
            auto_skip, invert_needed = auto_skip_for(cn_img, flags.cn_canny)
            skip_pre = async_task.skipping_cn_preprocessor or auto_skip
            if not skip_pre:
                cn_img = preprocessors.canny_pyramid(cn_img, async_task.canny_low_threshold,
                                                     async_task.canny_high_threshold)
            else:
                if invert_needed:
                    cn_img = (255 - cn_img) if cn_img.dtype == np.uint8 else (1.0 - cn_img)
                else:
                    cn_img = preprocessors.normalizedBG(cn_img)
            cn_img = resize_image(HWC3(cn_img), width=width, height=height)
            task[0] = core.numpy_to_pytorch(cn_img) if async_task.task_class in ['Fooocus'] else cn_img
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, cn_img, current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        for task in async_task.cn_tasks[flags.cn_pose]:
            cn_img, cn_stop, cn_weight = task
            cn_img = HWC3(cn_img)
            auto_skip, _ = auto_skip_for(cn_img, flags.cn_pose)
            skip_pre = async_task.skipping_cn_preprocessor or auto_skip
            if not skip_pre:
                cn_img = preprocessors.openpose(cn_img, stick_scaling=True)
            cn_img = resize_image(HWC3(cn_img), width=width, height=height)
            task[0] = core.numpy_to_pytorch(cn_img) if async_task.task_class in ['Fooocus'] else cn_img
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, cn_img, current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        for task in async_task.cn_tasks[flags.cn_cpds]:
            cn_img, cn_stop, cn_weight = task
            cn_img = HWC3(cn_img)
            auto_skip, _ = auto_skip_for(cn_img, flags.cn_cpds)
            skip_pre = async_task.skipping_cn_preprocessor or auto_skip
            if not skip_pre:
                cn_img = preprocessors.zoe_depth(cn_img)
            cn_img = HWC3(cn_img)
            if async_task.task_method != 'moss_image_sft_aio_cn':
                cn_img = resize_image(cn_img, width=width, height=height)
            task[0] = core.numpy_to_pytorch(cn_img) if async_task.task_class in ['Fooocus'] else cn_img
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, cn_img, current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        for task in async_task.cn_tasks[flags.cn_color]:
            task[0] = HWC3(task[0])
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, task[0], current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        for task in async_task.cn_tasks[flags.cn_ip]:
            cn_img, cn_stop, cn_weight = task
            cn_img = HWC3(cn_img)

            if async_task.task_class in ['Fooocus']:
                # https://github.com/tencent-ailab/IP-Adapter/blob/d580c50a291566bbf9fc7ac0f760506607297e6d/README.md?plain=1#L75
                cn_img = resize_image(cn_img, width=224, height=224, resize_mode=0)
                task[0] = ip_adapter.preprocess(cn_img, ip_adapter_path=ip_adapter_path)
            elif async_task.task_method == 'moss_image_sft_aio_cn':
                task[0] = cn_img
            else:
                task[0] = resize_image(cn_img, min_side=1024, resize_mode=3)
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, cn_img, current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        for task in async_task.cn_tasks[flags.cn_ip_face]:
            cn_img, cn_stop, cn_weight = task
            cn_img = HWC3(cn_img)

            if not async_task.skipping_cn_preprocessor and async_task.task_class in ['Fooocus']:
                cn_img = extras.face_crop.crop_image(cn_img)

            if async_task.task_class in ['Fooocus']:
                # https://github.com/tencent-ailab/IP-Adapter/blob/d580c50a291566bbf9fc7ac0f760506607297e6d/README.md?plain=1#L75
                cn_img = resize_image(cn_img, width=224, height=224, resize_mode=1)
                task[0] = ip_adapter.preprocess(cn_img, ip_adapter_path=ip_adapter_face_path)
            else:
                task[0] = resize_image(cn_img, width=1024, height=1024, resize_mode=2)
            if async_task.debugging_cn_preprocessor:
                yield_result(async_task, cn_img, current_progress, async_task.black_out_nsfw, do_not_show_finished_images=True)
        all_ip_tasks = async_task.cn_tasks[flags.cn_ip] + async_task.cn_tasks[flags.cn_ip_face]
        if len(all_ip_tasks) > 0 and async_task.task_class in ['Fooocus']:
            pipeline.final_unet = ip_adapter.patch_model(pipeline.final_unet, all_ip_tasks)

    def apply_vary(async_task, uov_method, denoising_strength, uov_input_image, switch, current_progress, advance_progress=False):
        if 'subtle' in uov_method:
            denoising_strength = 0.5
        if 'strong' in uov_method:
            denoising_strength = 0.85
        if 'hires.fix' in uov_method:
            denoising_strength = 1.0
        if async_task.overwrite_vary_strength >= 0:
            denoising_strength = async_task.overwrite_vary_strength
        shape_ceil = get_image_shape_ceil(uov_input_image)
        if shape_ceil < 1024:
            logger.info(f'[Vary] Image is resized because it is too small.')
            shape_ceil = 1024
        elif shape_ceil > 2048:
            logger.info(f'[Vary] Image is resized because it is too big.')
            shape_ceil = 2048
        
        if async_task.task_class in flags.comfy_classes:
            H, W, C = uov_input_image.shape
            width = W
            height = H
            initial_latent = None
            return uov_input_image, denoising_strength, initial_latent, width, height, current_progress
        
        uov_input_image = set_image_shape_ceil(uov_input_image, shape_ceil)
        initial_pixels = core.numpy_to_pytorch(uov_input_image)
        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, 'VAE 编码 ...')
        candidate_vae, _ = pipeline.get_candidate_vae(
            steps=async_task.steps,
            switch=switch,
            denoise=denoising_strength,
            refiner_swap_method=async_task.refiner_swap_method
        )
        initial_latent = core.encode_vae(vae=candidate_vae, pixels=initial_pixels)
        B, C, H, W = initial_latent['samples'].shape
        width = W * 8
        height = H * 8
        logger.info(f'Final resolution is {str((width, height))}.')
        return uov_input_image, denoising_strength, initial_latent, width, height, current_progress

    def apply_inpaint(async_task, initial_latent, inpaint_head_model_path, inpaint_image,
                      inpaint_mask, inpaint_parameterized, denoising_strength, inpaint_respective_field, switch,
                      inpaint_disable_initial_latent, current_progress, skip_apply_outpaint=False,
                      advance_progress=False):
        if not skip_apply_outpaint:
            inpaint_image, inpaint_mask = apply_outpaint(async_task, inpaint_image, inpaint_mask)
            if len(async_task.outpaint_selections) > 0:
                denoising_strength = 1.0

        inpaint_worker.current_task = inpaint_worker.InpaintWorker(
            image=inpaint_image,
            mask=inpaint_mask,
            use_fill=denoising_strength > 0.99,
            k=inpaint_respective_field
        )
        if async_task.debugging_inpaint_preprocessor:
            yield_result(async_task, inpaint_worker.current_task.visualize_mask_processing(), 100,
                         async_task.black_out_nsfw, do_not_show_finished_images=True)
            raise EarlyReturnException
        
        if async_task.task_class in flags.comfy_classes:
            height, width = inpaint_image.shape[:2] if len(async_task.outpaint_selections) > 0 else inpaint_worker.current_task.interested_image.shape[:2]
            inpaint_mask = inpaint_worker.current_task.interested_mask
            inpaint_image = inpaint_worker.current_task.interested_image
            return denoising_strength, initial_latent, width, height, current_progress

        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, 'VAE 重绘编码 ...')
        inpaint_pixel_fill = core.numpy_to_pytorch(inpaint_worker.current_task.interested_fill)
        inpaint_pixel_image = core.numpy_to_pytorch(inpaint_worker.current_task.interested_image)
        inpaint_pixel_mask = core.numpy_to_pytorch(inpaint_worker.current_task.interested_mask)
        candidate_vae, candidate_vae_swap = pipeline.get_candidate_vae(
            steps=async_task.steps,
            switch=switch,
            denoise=denoising_strength,
            refiner_swap_method=async_task.refiner_swap_method
        )
        latent_inpaint, latent_mask = core.encode_vae_inpaint(
            mask=inpaint_pixel_mask,
            vae=candidate_vae,
            pixels=inpaint_pixel_image)
        latent_swap = None
        if candidate_vae_swap is not None:
            if advance_progress:
                current_progress += 1
            progressbar(async_task, current_progress, 'VAE SD15 编码 ...')
            latent_swap = core.encode_vae(
                vae=candidate_vae_swap,
                pixels=inpaint_pixel_fill)['samples']
        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, 'VAE 编码 ...')
        latent_fill = core.encode_vae(
            vae=candidate_vae,
            pixels=inpaint_pixel_fill)['samples']
        inpaint_worker.current_task.load_latent(
            latent_fill=latent_fill, latent_mask=latent_mask, latent_swap=latent_swap)
        if inpaint_parameterized:
            pipeline.final_unet = inpaint_worker.current_task.patch(
                inpaint_head_model_path=inpaint_head_model_path,
                inpaint_latent=latent_inpaint,
                inpaint_latent_mask=latent_mask,
                model=pipeline.final_unet
            )
        if not inpaint_disable_initial_latent:
            initial_latent = {'samples': latent_fill}
        B, C, H, W = latent_fill.shape
        height, width = H * 8, W * 8
        final_height, final_width = inpaint_worker.current_task.image.shape[:2]
        logger.info(f'Final resolution is {str((final_width, final_height))}, latent is {str((width, height))}.')

        return denoising_strength, initial_latent, width, height, current_progress

    def apply_outpaint(async_task, inpaint_image, inpaint_mask):
        if len(async_task.outpaint_selections) > 0:
            H, W, C = inpaint_image.shape
            if 'top' in async_task.outpaint_selections:
                inpaint_image = np.pad(inpaint_image, [[int(H * 0.3), 0], [0, 0], [0, 0]], mode='edge')
                inpaint_mask = np.pad(inpaint_mask, [[int(H * 0.3), 0], [0, 0]], mode='constant',
                                      constant_values=255)
            if 'bottom' in async_task.outpaint_selections:
                inpaint_image = np.pad(inpaint_image, [[0, int(H * 0.3)], [0, 0], [0, 0]], mode='edge')
                inpaint_mask = np.pad(inpaint_mask, [[0, int(H * 0.3)], [0, 0]], mode='constant',
                                      constant_values=255)

            H, W, C = inpaint_image.shape
            if 'left' in async_task.outpaint_selections:
                inpaint_image = np.pad(inpaint_image, [[0, 0], [int(W * 0.3), 0], [0, 0]], mode='edge')
                inpaint_mask = np.pad(inpaint_mask, [[0, 0], [int(W * 0.3), 0]], mode='constant',
                                      constant_values=255)
            if 'right' in async_task.outpaint_selections:
                inpaint_image = np.pad(inpaint_image, [[0, 0], [0, int(W * 0.3)], [0, 0]], mode='edge')
                inpaint_mask = np.pad(inpaint_mask, [[0, 0], [0, int(W * 0.3)]], mode='constant',
                                      constant_values=255)

            inpaint_image = np.ascontiguousarray(inpaint_image.copy())
            inpaint_mask = np.ascontiguousarray(inpaint_mask.copy())
            async_task.inpaint_strength = 1.0
            async_task.inpaint_respective_field = 1.0
            logger.info(f'in apply_outpaint: (H, W)=({H}, {W}) -> ({inpaint_image.shape[0]}, {inpaint_image.shape[1]})')
        return inpaint_image, inpaint_mask

    def apply_upscale(async_task, uov_input_image, uov_method, switch, current_progress, advance_progress=False):
        H, W, C = uov_input_image.shape
        if async_task.task_class in flags.comfy_classes:
            width = W
            height = H
            initial_latent = None
            direct_return = False
            tiled = True
            denoising_strength = 0.2 #0.382
            if async_task.overwrite_upscale_strength >= 0:
                denoising_strength = async_task.overwrite_upscale_strength
            return direct_return, uov_input_image, denoising_strength, initial_latent, tiled, width, height, current_progress

        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, f'放大图片{str((W, H))} ...')
        uov_input_image = perform_upscale(uov_input_image)
        logger.info(f'Image upscaled.')
        if '1.5x' in uov_method:
            f = 1.5
        elif '2x' in uov_method:
            f = 2.0
        else:
            f = 1.0
        shape_ceil = get_shape_ceil(H * f, W * f)
        if shape_ceil < 1024:
            logger.info(f'[Upscale] Image is resized because it is too small.')
            uov_input_image = set_image_shape_ceil(uov_input_image, 1024)
            shape_ceil = 1024
        else:
            uov_input_image = resample_image(uov_input_image, width=W * f, height=H * f)
        image_is_super_large = shape_ceil > 2800
        if 'fast' in uov_method:
            direct_return = True
        elif image_is_super_large:
            logger.info('Image is too large. Directly returned the SR image. '
                  'Usually directly return SR image at 4K resolution '
                  'yields better results than SDXL diffusion.')
            direct_return = True
        else:
            direct_return = False
        if direct_return:
            return direct_return, uov_input_image, None, None, None, None, None, current_progress
        
        tiled = True
        denoising_strength = 0.2 #0.382
        if async_task.overwrite_upscale_strength >= 0:
            denoising_strength = async_task.overwrite_upscale_strength

        initial_pixels = core.numpy_to_pytorch(uov_input_image)
        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, 'VAE 编码 ...')
        candidate_vae, _ = pipeline.get_candidate_vae(
            steps=async_task.steps,
            switch=switch,
            denoise=denoising_strength,
            refiner_swap_method=async_task.refiner_swap_method
        )
        initial_latent = core.encode_vae(
            vae=candidate_vae,
            pixels=initial_pixels, tiled=True)
        B, C, H, W = initial_latent['samples'].shape
        width = W * 8
        height = H * 8
        logger.info(f'Final resolution is {str((width, height))}.')
        return direct_return, uov_input_image, denoising_strength, initial_latent, tiled, width, height, current_progress

    def apply_overrides(async_task, steps, height, width):
        if async_task.overwrite_step > 0:
            steps = async_task.overwrite_step
            async_task.original_steps = async_task.overwrite_step
        switch = int(round(steps * async_task.refiner_switch))
        if async_task.overwrite_switch > 0:
            switch = async_task.overwrite_switch
        if async_task.overwrite_width > 0:
            width = async_task.overwrite_width
        if async_task.overwrite_height > 0:
            height = async_task.overwrite_height
        return steps, switch, width, height

    def process_prompt(async_task, prompt, negative_prompt, base_model_additional_loras, image_number, disable_seed_increment, use_expansion, use_style,
                       use_synthetic_refiner, current_progress, advance_progress=False):
        from modules import ideogram46
        from modules.moss_image_prompt import validate_prompt as validate_moss_prompt
        ideogram_method = ideogram46.method_key(async_task.task_method)
        ideogram_literal = ideogram_method in {ideogram46.EDIT, ideogram46.RESTORE} or (
            ideogram_method == ideogram46.TEXT_TO_IMAGE and ideogram46.is_structured_caption(prompt, ideogram_method)
        )
        moss_layout = (
            "moss_image" in str(async_task.task_method or "").lower().replace("-", "_")
            and str(prompt).lstrip().startswith("{")
        )
        if moss_layout:
            try:
                validate_moss_prompt(prompt)
            except (ValueError, TypeError) as error:
                logger.warning("MOSS Layout validation warning; continuing with the original prompt: %s", error)
        literal_prompt = moss_layout or ideogram_literal
        if literal_prompt:
            use_expansion = False
            use_style = False
        original_prompt = prompt if literal_prompt else None
        lora_filenames = modules.util.remove_performance_lora(modules.config.lora_filenames,
                                                              async_task.performance_selection)
        missing_lora_tags = []
        prompt = prepare_stack_params(
            "" if literal_prompt else prompt, async_task.params_backend, lora_filenames,
            supports_stack=async_task.task_class in flags.comfy_classes or async_task.task_class == 'Fooocus',
            lang=async_task.simpleai_lang,
            missing_tags=missing_lora_tags,
        )
        lora_warning = report_missing_prompt_loras(async_task, missing_lora_tags)
        if lora_warning and getattr(async_task, "remote_task", None) is not None:
            progressbar(async_task, REMOTE_LORA_WARNING_PROGRESS, lora_warning)
        if literal_prompt:
            prompt = original_prompt
        preserve_prompt_newlines = async_task.task_class in flags.comfy_classes
        if ideogram_literal:
            prompts, negative_prompts = [prompt], [""]
        elif ideogram_method == ideogram46.TEXT_TO_IMAGE:
            prompts, negative_prompts = [prompt.strip()], [""]
        elif preserve_prompt_newlines:
            prompts = remove_empty_str([safe_str(prompt)], default='')
            negative_prompts = remove_empty_str([safe_str(negative_prompt)], default='')
        else:
            prompts = remove_empty_str([safe_str(p) for p in prompt.splitlines()], default='')
            negative_prompts = remove_empty_str([safe_str(p) for p in negative_prompt.splitlines()], default='')
        prompt = prompts[0]
        negative_prompt = negative_prompts[0]
        if prompt == '':
            # disable expansion when empty since it is not meaningful and influences image prompt
            use_expansion = False
        extra_positive_prompts = prompts[1:] if len(prompts) > 1 else []
        extra_negative_prompts = negative_prompts[1:] if len(negative_prompts) > 1 else []
        
        loras = list(async_task.loras)
        if async_task.task_class in flags.comfy_classes:
            sync_loras_to_params_backend(
                async_task.params_backend,
                loras,
                modules.config.default_max_lora_number,
                lora_filenames=lora_filenames,
            )
        regen_manifest.sync_lora_backend_params(
            async_task.simpleai_regen_manifest,
            async_task.params_backend,
            modules.config.default_max_lora_number,
        )
        loras += async_task.performance_loras
        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, '准备提示词 ...')
        tasks = []
        task_rng = random.Random(async_task.seed % (constants.MAX_SEED + 1))
        allow_plain_bracket_arrays = not (_is_minimax_h3_task(async_task) or _is_minimax_music_task(async_task))
        # H3 and P-H3 image editing support random alternatives without treating
        # ordinary bracket annotations as batch arrays.
        h3_image_task = str(async_task.task_method or "").strip().lower().replace(
            "-", "_"
        ).removeprefix("scene_").startswith(
            ("minimax_h3_r2i_image", "p_h3_image")
        )
        allow_inline_groups = (allow_plain_bracket_arrays or h3_image_task) and not literal_prompt
        if not allow_plain_bracket_arrays:
            logger.info(
                '[Wildcards] Preserving plain bracket groups for structured prompt: task_method=%s',
                async_task.task_method,
            )
        if literal_prompt:
            # JSON arrays and literal text must not become wildcard batches.
            wildcards_arrays, arrays_mult, seed_fixed = [], 0, True
        else:
            prompt, wildcards_arrays, arrays_mult, seed_fixed = wildcards.compile_arrays(
                prompt,
                task_rng,
                user_did=async_task.user_did,
                allow_plain_bracket_arrays=allow_plain_bracket_arrays,
            )
        needs_vlm_translation = (
            not async_task.task_method.lower().endswith('_cn')
            and async_task.task_class not in ['HyDiT', 'Wan', 'Qwen', 'Z-image']
        )
        for i in range(image_number if arrays_mult==0 else arrays_mult):
            if not seed_fixed or not disable_seed_increment:
                task_seed = (async_task.seed + i) % (constants.MAX_SEED + 1)  # randint is inclusive, % is not
            else:
                task_seed = async_task.seed % (constants.MAX_SEED + 1)

            task_rng = random.Random(task_seed)  # may bind to inpaint noise in the future
            task_prompt = prompt if literal_prompt else wildcards.apply_arrays(prompt, i, wildcards_arrays, arrays_mult)
            if not literal_prompt:
                task_prompt = wildcards.replace_wildcard(
                    task_prompt, task_rng, user_did=async_task.user_did,
                    allow_pipe_groups=allow_inline_groups)
            task_negative_prompt = wildcards.apply_wildcards(
                negative_prompt, task_rng, user_did=async_task.user_did,
                allow_pipe_groups=allow_inline_groups)
            task_extra_positive_prompts = [wildcards.apply_wildcards(pmt, task_rng, user_did=async_task.user_did,
                                    allow_pipe_groups=allow_inline_groups) for pmt in extra_positive_prompts]
            task_extra_negative_prompts = [wildcards.apply_wildcards(pmt, task_rng, user_did=async_task.user_did,
                                    allow_pipe_groups=allow_inline_groups) for pmt in extra_negative_prompts]
           
            if needs_vlm_translation:
                task_prompt = vlm.translate(task_prompt, async_task.translation_methods)
                task_negative_prompt = vlm.translate(task_negative_prompt, async_task.translation_methods)
                task_extra_positive_prompts = [vlm.translate(pmt, async_task.translation_methods) for pmt in extra_positive_prompts]
                task_extra_negative_prompts = [vlm.translate(pmt, async_task.translation_methods) for pmt in extra_negative_prompts]

            positive_basic_workloads = []
            negative_basic_workloads = []

            task_styles = [] if literal_prompt else async_task.style_selections.copy()
            if use_style:
                placeholder_replaced = False

                for j, s in enumerate(task_styles):
                    if s == random_style_name:
                        s = get_random_style(task_rng)
                        task_styles[j] = s
                    p, n, style_has_placeholder = apply_style(
                        s,
                        positive=task_prompt,
                        preserve_positive_newlines=preserve_prompt_newlines,
                    )
                    if style_has_placeholder:
                        placeholder_replaced = True
                    positive_basic_workloads = positive_basic_workloads + p
                    negative_basic_workloads = negative_basic_workloads + n
                    logger.info(f'use_style: {s}, positive:{p}, negative:{n}')

                if not placeholder_replaced:
                    positive_basic_workloads = [task_prompt] + positive_basic_workloads
            else:
                positive_basic_workloads.append(task_prompt)
            
            logger.info(f'prompt after use_style: {positive_basic_workloads}')
            negative_basic_workloads.append(task_negative_prompt)  # Always use independent workload for negative.

            positive_basic_workloads = positive_basic_workloads + task_extra_positive_prompts
            negative_basic_workloads = negative_basic_workloads + task_extra_negative_prompts

            positive_basic_workloads = remove_empty_str(positive_basic_workloads, default=task_prompt)
            negative_basic_workloads = remove_empty_str(negative_basic_workloads, default=task_negative_prompt)

            tasks.append(dict(
                task_seed=task_seed,
                task_prompt=task_prompt,
                task_negative_prompt=task_negative_prompt,
                positive=positive_basic_workloads,
                negative=negative_basic_workloads,
                expansion='',
                c=None,
                uc=None,
                positive_top_k=len(positive_basic_workloads),
                negative_top_k=len(negative_basic_workloads),
                log_positive_prompt='\n'.join([task_prompt] + task_extra_positive_prompts),
                log_negative_prompt='\n'.join([task_negative_prompt] + task_extra_negative_prompts),
                styles=task_styles
            ))
        
        keep_vlm_model_loaded = getattr(async_task, 'keep_vlm_model_loaded', False)
        selected_pe = async_task.params_backend.get("pe_model")
        from modules import strata_runtime
        strata_runtime.release_gpu()
        reuse_prompt_encoder = selected_pe not in (None, "", "None") and vlm.can_reuse_prompt_encoder(
            selected_pe, async_task.task_method,
        )
        if not keep_vlm_model_loaded and not reuse_prompt_encoder and not is_cpu_only_llama_model_loaded(llamacpp_vlm):
            logger.info(
                '[VLM KeepLoaded] auto free_model before diffusion task_id=%s task_method=%s task_class=%s keep_vlm_model_loaded=%s translated=%s source=async_worker.process_prompt',
                getattr(async_task, 'task_id', None),
                getattr(async_task, 'task_method', None),
                getattr(async_task, 'task_class', None),
                keep_vlm_model_loaded,
                needs_vlm_translation,
            )
            vlm.free_model()
        else:
            logger.info(
                '[VLM KeepLoaded] skip free_model before diffusion task_id=%s task_method=%s task_class=%s keep_vlm_model_loaded=%s translated=%s source=async_worker.process_prompt',
                getattr(async_task, 'task_id', None),
                getattr(async_task, 'task_method', None),
                getattr(async_task, 'task_class', None),
                keep_vlm_model_loaded,
                needs_vlm_translation,
            )
        if async_task.task_class in ['Fooocus']:
            if advance_progress:
                current_progress += 1
            progressbar(async_task, current_progress, '加载模型 ...')
            pipeline.refresh_everything(refiner_model_name=async_task.refiner_model_name,
                                    base_model_name=async_task.base_model_name,
                                    loras=loras, base_model_additional_loras=base_model_additional_loras,
                                    use_synthetic_refiner=use_synthetic_refiner, vae_name=async_task.vae_name,
                                    use_expansion=use_expansion,
                                    lora_stack=build_fooocus_stack(async_task.params_backend, loras, lora_filenames))
            pipeline.set_clip_skip(async_task.clip_skip)
        elif use_expansion:
            pipeline.reload_expansion()

        if use_expansion:
            if advance_progress:
                current_progress += 1
            for i, t in enumerate(tasks):
                progressbar(async_task, current_progress, f'准备提示文本扩展 #{i + 1} ...')
                expansion = pipeline.final_expansion(t['task_prompt'], t['task_seed'])
                logger.info(f'[Prompt Expansion] {expansion}')
                t['expansion'] = expansion
                t['positive'] = copy.deepcopy(t['positive']) + [expansion]  # Deep copy.
        if async_task.task_class in ['Fooocus']:
            if advance_progress:
                current_progress += 1
            for i, t in enumerate(tasks):
                progressbar(async_task, current_progress, f'正向提示词编码 #{i + 1} ...')
                t['c'] = pipeline.clip_encode(texts=t['positive'], pool_top_k=t['positive_top_k'])
            if advance_progress:
                current_progress += 1
            for i, t in enumerate(tasks):
                if abs(float(async_task.cfg_scale) - 1.0) < 1e-4:
                    t['uc'] = pipeline.clone_cond(t['c'])
                else:
                    progressbar(async_task, current_progress, f'负向提示词编码 #{i + 1} ...')
                    t['uc'] = pipeline.clip_encode(texts=t['negative'], pool_top_k=t['negative_top_k'])
        return tasks, use_expansion, loras, current_progress

    def apply_freeu(async_task):
        logger.info(f'FreeU is enabled!')
        pipeline.final_unet = core.apply_freeu(
            pipeline.final_unet,
            async_task.freeu_b1,
            async_task.freeu_b2,
            async_task.freeu_s1,
            async_task.freeu_s2
        )

    def patch_discrete(unet, scheduler_name):
        return core.opModelSamplingDiscrete.patch(unet, scheduler_name, False)[0]

    def patch_edm(unet, scheduler_name):
        return core.opModelSamplingContinuousEDM.patch(unet, scheduler_name, 120.0, 0.002)[0]

    def patch_samplers(async_task):
        final_scheduler_name = async_task.scheduler_name

        if async_task.scheduler_name in ['lcm', 'tcd']:
            final_scheduler_name = 'sgm_uniform'
            if pipeline.final_unet is not None:
                pipeline.final_unet = patch_discrete(pipeline.final_unet, async_task.scheduler_name)
            if pipeline.final_refiner_unet is not None:
                pipeline.final_refiner_unet = patch_discrete(pipeline.final_refiner_unet, async_task.scheduler_name)

        elif async_task.scheduler_name == 'edm_playground_v2.5':
            final_scheduler_name = 'karras'
            if pipeline.final_unet is not None:
                pipeline.final_unet = patch_edm(pipeline.final_unet, async_task.scheduler_name)
            if pipeline.final_refiner_unet is not None:
                pipeline.final_refiner_unet = patch_edm(pipeline.final_refiner_unet, async_task.scheduler_name)

        return final_scheduler_name

    def set_hyper_sd_defaults(async_task, current_progress, advance_progress=False):
        logger.info('Enter Hyper-SD 8 step mode.')
        if advance_progress:
            current_progress += 1
        progressbar(async_task, current_progress, '下载HyperSD超速模型 ...')
        async_task.performance_loras += [(modules.config.downloading_sdxl_hyper_sd_lora(), 1.0)]
        if async_task.refiner_model_name != 'None':
            logger.info(f'Refiner disabled in Hyper-SD mode.')
        async_task.refiner_model_name = 'None'
        async_task.sampler_name = 'euler'
        async_task.scheduler_name = 'sgm_uniform'
        async_task.sharpness = 0.0
        async_task.cfg_scale = 1.0
        async_task.adaptive_cfg = 1.0
        async_task.refiner_switch = 1.0
        async_task.adm_scaler_positive = 1.0
        async_task.adm_scaler_negative = 1.0
        async_task.adm_scaler_end = 0.0
        return current_progress

    def set_lightning_defaults(async_task, current_progress, advance_progress=False):
        logger.info('Enter Lightning mode.')
        if advance_progress:
            current_progress += 1
        progressbar(async_task, 1, '下载闪电模型 ...')
        async_task.performance_loras += [(modules.config.downloading_sdxl_lightning_lora(), 1.0)]
        if async_task.refiner_model_name != 'None':
            logger.info(f'Refiner disabled in Lightning mode.')
        async_task.refiner_model_name = 'None'
        async_task.sampler_name = 'euler'
        async_task.scheduler_name = 'sgm_uniform'
        async_task.sharpness = 0.0
        async_task.cfg_scale = 1.0
        async_task.adaptive_cfg = 1.0
        async_task.refiner_switch = 1.0
        async_task.adm_scaler_positive = 1.0
        async_task.adm_scaler_negative = 1.0
        async_task.adm_scaler_end = 0.0
        return current_progress

    def set_lcm_defaults(async_task, current_progress, advance_progress=False):
        logger.info('Enter LCM mode.')
        if advance_progress:
            current_progress += 1
        progressbar(async_task, 1, 'Downloading LCM components ...')
        async_task.performance_loras += [(modules.config.downloading_sdxl_lcm_lora(), 1.0)]
        if async_task.refiner_model_name != 'None':
            logger.info(f'Refiner disabled in LCM mode.')
        async_task.refiner_model_name = 'None'
        async_task.sampler_name = 'lcm'
        async_task.scheduler_name = 'lcm'
        async_task.sharpness = 0.0
        async_task.cfg_scale = 1.0
        async_task.adaptive_cfg = 1.0
        async_task.refiner_switch = 1.0
        async_task.adm_scaler_positive = 1.0
        async_task.adm_scaler_negative = 1.0
        async_task.adm_scaler_end = 0.0
        return current_progress

    def apply_image_input(async_task, base_model_additional_loras, clip_vision_path, controlnet_canny_path,
                          controlnet_cpds_path, controlnet_pose_path, goals, inpaint_head_model_path, inpaint_image, inpaint_mask,
                          inpaint_parameterized,  ip_adapter_face_path, ip_adapter_path, ip_negative_path,
                          skip_prompt_processing, use_synthetic_refiner):
        if (async_task.current_tab == 'uov' or (
                async_task.current_tab == 'ip' and async_task.mixing_image_prompt_and_vary_upscale)) \
                and async_task.uov_method != flags.disabled.casefold() and async_task.uov_input_image is not None:
            async_task.uov_input_image, skip_prompt_processing, async_task.steps = prepare_upscale(
                async_task, goals, async_task.uov_input_image, async_task.uov_method, async_task.performance_selection,
                async_task.steps, 1, skip_prompt_processing=skip_prompt_processing)
        if (async_task.current_tab == 'inpaint' or (
                async_task.current_tab == 'ip' and async_task.mixing_image_prompt_and_inpaint)) \
                and isinstance(async_task.inpaint_input_image, dict):
            inpaint_image = async_task.inpaint_input_image['image']
            inpaint_mask = async_task.inpaint_input_image['mask'][:, :, 0]

            if async_task.inpaint_advanced_masking_checkbox:
                async_task.inpaint_mask_image_upload = normalize_inpaint_mask_upload(
                    async_task.inpaint_mask_image_upload)
                if isinstance(async_task.inpaint_mask_image_upload,
                              np.ndarray) and async_task.inpaint_mask_image_upload.ndim == 3:
                    H, W, C = inpaint_image.shape
                    async_task.inpaint_mask_image_upload = resample_image(async_task.inpaint_mask_image_upload,
                                                                          width=W, height=H)
                    async_task.inpaint_mask_image_upload = np.mean(async_task.inpaint_mask_image_upload, axis=2)
                    async_task.inpaint_mask_image_upload = (async_task.inpaint_mask_image_upload > 127).astype(
                        np.uint8) * 255
                    inpaint_mask = np.maximum(inpaint_mask, async_task.inpaint_mask_image_upload)

            if int(async_task.inpaint_erode_or_dilate) != 0:
                inpaint_mask = erode_or_dilate(inpaint_mask, async_task.inpaint_erode_or_dilate)

            if async_task.invert_mask_checkbox:
                inpaint_mask = 255 - inpaint_mask

            inpaint_image = HWC3(inpaint_image)
            if isinstance(inpaint_image, np.ndarray) and isinstance(inpaint_mask, np.ndarray) \
                    and (np.any(inpaint_mask > 127) or len(async_task.outpaint_selections) > 0):
                if async_task.task_class in ['Fooocus']:
                    progressbar(async_task, 1, '下载放大模型 ...')
                    modules.config.downloading_upscale_model()
                if inpaint_parameterized:
                    if async_task.task_class in ['Fooocus']:
                        progressbar(async_task, 1, '下载重绘模型 ...')
                        inpaint_head_model_path, inpaint_patch_model_path = modules.config.downloading_inpaint_models(
                            async_task.inpaint_engine)
                        base_model_additional_loras += [(inpaint_patch_model_path, 1.0)]
                        logger.info(f'[Inpaint] Current inpaint model is {inpaint_patch_model_path}')
                    if async_task.refiner_model_name == 'None':
                        use_synthetic_refiner = True
                        async_task.refiner_switch = 0.8
                else:
                    inpaint_head_model_path, inpaint_patch_model_path = None, None
                    logger.info(f'[Inpaint] Parameterized inpaint is disabled.')
            if async_task.inpaint_additional_prompt != '':
                if async_task.prompt == '':
                    async_task.prompt = async_task.inpaint_additional_prompt
                else:
                    async_task.prompt = async_task.inpaint_additional_prompt + '\n' + async_task.prompt
            goals.append('inpaint')
        if async_task.current_tab == 'ip' or \
                async_task.mixing_image_prompt_and_vary_upscale or \
                async_task.mixing_image_prompt_and_inpaint:
            goals.append('cn')
            if async_task.task_class in ['Fooocus']:
                progressbar(async_task, 1, '下载控制模型 ...')
                if len(async_task.cn_tasks[flags.cn_canny]) > 0:
                    controlnet_canny_path = modules.config.downloading_controlnet_union() #modules.config.downloading_controlnet_canny()
                if len(async_task.cn_tasks[flags.cn_cpds]) > 0:
                    controlnet_cpds_path = modules.config.downloading_controlnet_union() #modules.config.downloading_controlnet_cpds()
                if len(async_task.cn_tasks[flags.cn_pose]) > 0:
                    controlnet_pose_path = modules.config.downloading_controlnet_union() #modules.config.downloading_controlnet_pose()
                if len(async_task.cn_tasks[flags.cn_ip]) > 0:
                    clip_vision_path, ip_negative_path, ip_adapter_path = modules.config.downloading_ip_adapters('ip')
                if len(async_task.cn_tasks[flags.cn_ip_face]) > 0:
                    clip_vision_path, ip_negative_path, ip_adapter_face_path = modules.config.downloading_ip_adapters(
                        'face')
        if async_task.current_tab == 'enhance' and async_task.enhance_input_image is not None and async_task.task_class in ['Fooocus']:
            goals.append('enhance')
            skip_prompt_processing = True
            async_task.enhance_input_image = HWC3(async_task.enhance_input_image)
        return base_model_additional_loras, clip_vision_path, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path, inpaint_head_model_path, inpaint_image, inpaint_mask, ip_adapter_face_path, ip_adapter_path, ip_negative_path, skip_prompt_processing, use_synthetic_refiner

    def prepare_upscale(async_task, goals, uov_input_image, uov_method, performance, steps, current_progress,
                        advance_progress=False, skip_prompt_processing=False):
        uov_input_image = HWC3(uov_input_image)
        if 'vary' in uov_method:
            goals.append('vary')
        elif 'upscale' in uov_method:
            goals.append('upscale')
            if 'fast' in uov_method and async_task.task_class in ['Fooocus']:
                skip_prompt_processing = True
                steps = 0
            else:
                if async_task.task_class in ['Fooocus']:
                    steps = performance.steps_uov()
            
            if advance_progress:
                current_progress += 1
            if async_task.task_class in ['Fooocus']:
                progressbar(async_task, current_progress, '下载放大模型 ...')
                modules.config.downloading_upscale_model()
        return uov_input_image, skip_prompt_processing, steps

    def prepare_enhance_prompt(prompt: str, fallback_prompt: str):
        if safe_str(prompt) == '' or len(remove_empty_str([safe_str(p) for p in prompt.splitlines()], default='')) == 0:
            prompt = fallback_prompt

        return prompt

    def process_enhance(all_steps, async_task, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path, 
                        current_progress, current_task_id, denoising_strength, inpaint_disable_initial_latent,
                        inpaint_engine, inpaint_respective_field, inpaint_strength,
                        prompt, negative_prompt, final_scheduler_name, goals, height, img, mask,
                        preparation_steps, steps, switch, tiled, total_count, use_expansion, use_style,
                        use_synthetic_refiner, width, show_intermediate_results=True, persist_image=True):
        enhancement_started = time.perf_counter()
        output_offset = len(getattr(async_task, 'media_generation_outputs', []))
        steps, switch, _, _ = apply_overrides(async_task, steps, height, width)
        async_task.steps = steps
        base_model_additional_loras = []
        inpaint_head_model_path = None
        inpaint_engine = 'None' if inpaint_engine is None or inpaint_engine == '' else str(inpaint_engine)
        inpaint_parameterized = inpaint_engine != 'None'  # inpaint_engine = None, improve detail
        initial_latent = None

        prompt = prepare_enhance_prompt(prompt, async_task.prompt)
        negative_prompt = prepare_enhance_prompt(negative_prompt, async_task.negative_prompt)

        if 'vary' in goals:
            img, denoising_strength, initial_latent, width, height, current_progress = apply_vary(
                async_task, async_task.enhance_uov_method, denoising_strength, img, switch, current_progress)
        if 'upscale' in goals:
            direct_return, img, denoising_strength, initial_latent, tiled, width, height, current_progress = apply_upscale(
                async_task, img, async_task.enhance_uov_method, switch, current_progress)
            if direct_return:
                d = [('Upscale (Fast)', 'upscale_fast', '2x')]
                if modules.config.default_black_out_nsfw or async_task.black_out_nsfw:
                    progressbar(async_task, current_progress, '检测NSFW ...')
                    img = default_censor(img)
                progressbar(async_task, current_progress, f'保存已生成图片 {current_task_id + 1}/{total_count} ...')
                image_log(async_task, img, d, output_format=async_task.output_format, persist_image=persist_image, user_did=async_task.user_did, remote_task=async_task.remote_task)
                record_generation_batch(
                    async_task, getattr(async_task, 'media_generation_outputs', [])[output_offset:],
                    round((time.perf_counter() - enhancement_started) * 1000), output_count=1,
                )
                yield_result(async_task, None, current_progress, async_task.black_out_nsfw, False,
                             do_not_show_finished_images=not show_intermediate_results or async_task.disable_intermediate_results)
                return current_progress, img, prompt, negative_prompt

        if 'inpaint' in goals and inpaint_parameterized:
            if async_task.task_class in ['Fooocus']:
                progressbar(async_task, current_progress, '下载重绘模型 ...')
                inpaint_head_model_path, inpaint_patch_model_path = modules.config.downloading_inpaint_models(
                    inpaint_engine)
                if inpaint_patch_model_path not in base_model_additional_loras:
                    base_model_additional_loras += [(inpaint_patch_model_path, 1.0)]
        progressbar(async_task, current_progress, '准备增强提示词 ...')
        # positive and negative conditioning aren't available here anymore, process prompt again
        tasks_enhance, use_expansion, loras, current_progress = process_prompt(
            async_task, prompt, negative_prompt, base_model_additional_loras, 1, True,
            use_expansion, use_style, use_synthetic_refiner, current_progress)
        task_enhance = tasks_enhance[0]
        # TODO could support vary, upscale and CN in the future
        # if 'cn' in goals:
        #     apply_control_nets(async_task, height, ip_adapter_face_path, ip_adapter_path, width)
        if async_task.freeu_enabled:
            apply_freeu(async_task)
        patch_samplers(async_task)
        if 'inpaint' in goals:
            denoising_strength, initial_latent, width, height, current_progress = apply_inpaint(
                async_task, None, inpaint_head_model_path, img, mask,
                inpaint_parameterized, inpaint_strength,
                inpaint_respective_field, switch, inpaint_disable_initial_latent,
                current_progress, True)
        imgs, img_paths, current_progress = process_task(all_steps, async_task, callback, controlnet_canny_path,
                                                         controlnet_cpds_path, controlnet_pose_path, current_task_id, denoising_strength,
                                                         final_scheduler_name, goals, initial_latent, steps, switch,
                                                         task_enhance['c'], task_enhance['uc'], task_enhance, loras,
                                                         tiled, use_expansion, width, height, current_progress,
                                                         preparation_steps, total_count, show_intermediate_results,
                                                         persist_image)

        del task_enhance['c'], task_enhance['uc']  # Save memory
        return current_progress, imgs[0], prompt, negative_prompt

    def enhance_upscale(all_steps, async_task, base_progress, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path,
                        current_task_id, denoising_strength, done_steps_inpainting, done_steps_upscaling, enhance_steps,
                        prompt, negative_prompt, final_scheduler_name, height, img, preparation_steps, switch, tiled,
                        total_count, use_expansion, use_style, use_synthetic_refiner, width, persist_image=True):
        # reset inpaint worker to prevent tensor size issues and not mix upscale and inpainting
        inpaint_worker.current_task = None

        current_progress = int(base_progress + (100 - preparation_steps) / float(all_steps) * (done_steps_upscaling + done_steps_inpainting))
        goals_enhance = []
        img, skip_prompt_processing, steps = prepare_upscale(
            async_task, goals_enhance, img, async_task.enhance_uov_method, async_task.performance_selection,
            enhance_steps, current_progress)
        steps, _, _, _ = apply_overrides(async_task, steps, height, width)
        exception_result = ''
        if len(goals_enhance) > 0:
            try:
                current_progress, img, prompt, negative_prompt = process_enhance(
                    all_steps, async_task, callback, controlnet_canny_path, controlnet_cpds_path,
                    controlnet_pose_path, current_progress, current_task_id, denoising_strength, False,
                    'None', 0.0, 0.0, prompt, negative_prompt, final_scheduler_name,
                    goals_enhance, height, img, None, preparation_steps, steps, switch, tiled, total_count,
                    use_expansion, use_style, use_synthetic_refiner, width, persist_image=persist_image)

            except ldm_patched.modules.model_management.InterruptProcessingException:
                if async_task.last_stop == 'skip':
                    logger.info('User skipped')
                    async_task.user_cancel_action = 'skip'
                    async_task.last_stop = False
                    # also skip all enhance steps for this image, but add the steps to the progress bar
                    if async_task.enhance_uov_processing_order == flags.enhancement_uov_before:
                        done_steps_inpainting += len(async_task.enhance_ctrls) * enhance_steps
                    exception_result = 'continue'
                else:
                    logger.info('User stopped')
                    async_task.user_cancel_action = 'stop'
                    exception_result = 'break'
            finally:
                done_steps_upscaling += steps
        return current_task_id, done_steps_inpainting, done_steps_upscaling, img, exception_result

    def uov_tiled_size(width, height, steps, uov_method, tiled_block=2048):
        tiled_size = lambda x, p: int(x*p+16) if int(x*p) < tiled_block else int(int(x*p)/math.ceil(int(x*p)/tiled_block))+16
        match_value = re.search(r'\((?:fast )?([\d.]+)x\)', uov_method)
        multiple = 1.0 if not match_value else float(match_value.group(1))
        multiple = multiple if multiple<4.0 else 4.0
        tiled_width = tiled_size(width, multiple)
        tiled_height = tiled_size(height, multiple)
        tiled_steps = int(steps * 0.6)
        return multiple, tiled_width, tiled_height, tiled_steps


    @torch.no_grad()
    @torch.inference_mode()
    def handler(async_task: AsyncTask):
        logger.info(f'Task_class:{async_task.task_class}, Task_name:{async_task.task_name}, Task_method:{async_task.task_method}')
        if async_task.task_class == 'Cloud':
            start_cloud_task(async_task)
            return
        p2p_remote_process = ads.get_admin_default("p2p_remote_process")
        remote_process = True if p2p_remote_process is not None and p2p_remote_process.lower() == 'out' else False
        preparation_start_time = time.perf_counter()
        async_task.processing = True
        if remote_process:
            async_task.method = 'generate_image'
            logger.info(f'Start to remote generate image request...')
            qsize = p2p_task.request_p2p_task(async_task)
            if qsize != "error":
                logger.info(f'Waiting the remote response: task_id={async_task.task_id}, qsize={qsize}')
            else:
                logger.info(f'Remote process request: task_id={async_task.task_id}, error')
                stop_processing(async_task, 0, "Remote process request error!")
            timeout = 40 if async_task.content_type == 'image' else 300 # 
            async_task.lasttime = time.time()
            while async_task.processing:
                if time.time() - async_task.lasttime > timeout:
                    logger.warning(f"远程任务处理超时 (ID: {async_task.task_id})，已经等待 {timeout} 秒没有响应")
                    async_task.processing = False
                    stop_processing(async_task, 0, "远程处理请求超时！")
                    break
                time.sleep(2)
            return
        # if is_models_file_absent(async_task.task_name):
        #     stop_processing(async_task, 0, "Model absent")
        #     return
        if getattr(async_task, 'simpleai_native_process', False):
            if getattr(async_task, 'simpleai_native_method', None) == 'depth_anything_v2_video':
                run_native_depth_anything_v2_video(async_task, int(time.time() * 1000))
            elif getattr(async_task, 'simpleai_native_method', None) == 'topaz_starlight':
                run_native_topaz_starlight(async_task, int(time.time() * 1000))
            elif getattr(async_task, 'simpleai_native_method', None) == 'seedvr2':
                run_native_seedvr2(async_task, int(time.time() * 1000))
            else:
                run_native_nvidia_vsr(async_task, int(time.time() * 1000))
            return
        ldm_patched.modules.model_management.print_memory_info("begin at handler")
        async_task.outpaint_selections = [o.lower() for o in async_task.outpaint_selections]
        base_model_additional_loras = []
        async_task.uov_method = async_task.uov_method.casefold()
        async_task.enhance_uov_method = async_task.enhance_uov_method.casefold()

        if fooocus_expansion in async_task.style_selections:
            use_expansion = True
            async_task.style_selections.remove(fooocus_expansion)
        else:
            use_expansion = False

        use_style = len(async_task.style_selections) > 0

        # if async_task.base_model_name == async_task.refiner_model_name:
        #     logger.info(f'Refiner disabled because base model and refiner are same.')
        #     async_task.refiner_model_name = 'None'

        current_progress = 0
        if async_task.performance_selection == Performance.EXTREME_SPEED:
            set_lcm_defaults(async_task, current_progress, advance_progress=True)
        elif async_task.performance_selection == Performance.LIGHTNING:
            set_lightning_defaults(async_task, current_progress, advance_progress=True)
        elif async_task.performance_selection == Performance.HYPER_SD:
            set_hyper_sd_defaults(async_task, current_progress, advance_progress=True)

        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] Adaptive CFG = {async_task.adaptive_cfg}')
            logger.info(f'[Parameters] Sharpness = {async_task.sharpness}')
            logger.info(f'[Parameters] ControlNet Softness = {async_task.controlnet_softness}')
            logger.info(f'[Parameters] ADM Scale = '
                  f'{async_task.adm_scaler_positive} : '
                  f'{async_task.adm_scaler_negative} : '
                  f'{async_task.adm_scaler_end}')
            logger.info(f'[Parameters] Seed = {async_task.seed}')

        apply_patch_settings(async_task)

        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] CFG = {async_task.cfg_scale}')

        initial_latent = None
        denoising_strength = 1.0
        tiled = False

        width, height = _initial_resolution_from_task(async_task)
        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] Aspect Ratios = {width}×{height}')

        skip_prompt_processing = False

        inpaint_worker.current_task = None
        inpaint_parameterized = async_task.inpaint_engine != 'None'
        inpaint_image = None
        inpaint_mask = None
        inpaint_head_model_path = None

        use_synthetic_refiner = False

        controlnet_canny_path = None
        controlnet_cpds_path = None
        controlnet_pose_path = None
        clip_vision_path, ip_negative_path, ip_adapter_path, ip_adapter_face_path = None, None, None, None

        goals = []
        tasks = []
        current_progress = 1

        if async_task.input_image_checkbox:
            base_model_additional_loras, clip_vision_path, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path, inpaint_head_model_path, inpaint_image, inpaint_mask, ip_adapter_face_path, ip_adapter_path, ip_negative_path, skip_prompt_processing, use_synthetic_refiner = apply_image_input(
                async_task, base_model_additional_loras, clip_vision_path, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path,
                goals, inpaint_head_model_path, inpaint_image, inpaint_mask, inpaint_parameterized, ip_adapter_face_path,
                ip_adapter_path, ip_negative_path, skip_prompt_processing, use_synthetic_refiner)

        if async_task.task_method == 'moss_image_sft_aio_cn':
            from modules.moss_control import validate_task_controls
            validate_task_controls(async_task, goals)

        if async_task.task_class in ['Fooocus']:
            # Load or unload CNs
            progressbar(async_task, current_progress, '加载控制模型 ...')
            pipeline.refresh_controlnets([controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path])
            ip_adapter.load_ip_adapter(clip_vision_path, ip_negative_path, ip_adapter_path)
            ip_adapter.load_ip_adapter(clip_vision_path, ip_negative_path, ip_adapter_face_path)

        async_task.steps, switch, width, height = apply_overrides(async_task, async_task.steps, height, width)

        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] Sampler = {async_task.sampler_name} - {async_task.scheduler_name}')
            logger.info(f'[Parameters] Steps = {async_task.steps} - {switch}')

        progressbar(async_task, current_progress, '生图初始化 ...')

        loras = async_task.loras
        if not skip_prompt_processing:
            tasks, use_expansion, loras, current_progress = process_prompt(async_task, async_task.prompt, async_task.negative_prompt,
                                                         base_model_additional_loras, async_task.image_number,
                                                         async_task.disable_seed_increment, use_expansion, use_style,
                                                         use_synthetic_refiner, current_progress, advance_progress=True)
        else:
            # Determine use_expansion based on style selections
            skip_use_expansion = fooocus_expansion in async_task.style_selections
            lora_filenames = modules.util.remove_performance_lora(modules.config.lora_filenames,
                                                                 async_task.performance_selection)
            missing_lora_tags = []
            prepare_stack_params(
                async_task.prompt, async_task.params_backend, lora_filenames,
                supports_stack=async_task.task_class in flags.comfy_classes or async_task.task_class == 'Fooocus',
                lang=async_task.simpleai_lang,
                missing_tags=missing_lora_tags,
            )
            lora_warning = report_missing_prompt_loras(async_task, missing_lora_tags)
            if lora_warning and getattr(async_task, "remote_task", None) is not None:
                progressbar(async_task, REMOTE_LORA_WARNING_PROGRESS, lora_warning)
            regen_manifest.sync_lora_backend_params(
                async_task.simpleai_regen_manifest, async_task.params_backend, modules.config.default_max_lora_number,
            )
            pipeline.refresh_everything(refiner_model_name=async_task.refiner_model_name,
                                    base_model_name=async_task.base_model_name,
                                    loras=async_task.loras,
                                    vae_name=async_task.vae_name,
                                    use_expansion=skip_use_expansion,
                                    lora_stack=build_fooocus_stack(async_task.params_backend, async_task.loras, lora_filenames))
            pipeline.set_clip_skip(async_task.clip_skip)

        if async_task.task_class in flags.comfy_classes:
            _restore_standard_streams_if_closed()
            logger.info(f'Enable Comfyd backend.')
            _restore_standard_streams_if_closed()
            comfyd.start()
        else:
            _restore_standard_streams_if_closed()
            logger.info(f'Enable Fooocus backend.')
            _restore_standard_streams_if_closed()
            comfyd.stop()
            pipeline.refresh_controlnets([controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path])

        if len(goals) > 0:
            current_progress += 1
            progressbar(async_task, current_progress, '图片处理中 ...')
            logger.info(f'Preprocess the image for {",".join(goals)}.')

        if 'vary' in goals:
            async_task.uov_input_image, denoising_strength, initial_latent, width, height, current_progress = apply_vary(
                async_task, async_task.uov_method, denoising_strength, async_task.uov_input_image, switch,
                current_progress)

        if 'upscale' in goals:
            direct_return, async_task.uov_input_image, denoising_strength, initial_latent, tiled, width, height, current_progress = apply_upscale(
                async_task, async_task.uov_input_image, async_task.uov_method, switch, current_progress,
                advance_progress=True)
            if direct_return:
                d = [('Upscale (Fast)', 'upscale_fast', '2x')]
                if modules.config.default_black_out_nsfw or async_task.black_out_nsfw:
                    progressbar(async_task, 100, '检测NSFW ...')
                    async_task.uov_input_image = default_censor(async_task.uov_input_image)
                progressbar(async_task, 100, '保存已生成图片 ...')
                image_log(async_task, async_task.uov_input_image, d, output_format=async_task.output_format, user_did=async_task.user_did, remote_task=async_task.remote_task)
                yield_result(async_task, None, 100, async_task.black_out_nsfw, False,
                             do_not_show_finished_images=True)
                return
        
        if 'inpaint' in goals:
            try:
                denoising_strength, initial_latent, width, height, current_progress = apply_inpaint(async_task,
                                                                                                    initial_latent,
                                                                                                    inpaint_head_model_path,
                                                                                                    inpaint_image,
                                                                                                    inpaint_mask,
                                                                                                    inpaint_parameterized,
                                                                                                    async_task.inpaint_strength,
                                                                                                    async_task.inpaint_respective_field,
                                                                                                    switch,
                                                                                                    async_task.inpaint_disable_initial_latent,
                                                                                                    current_progress,
                                                                                                    advance_progress=True)
            except EarlyReturnException:
                return
        
        
        if 'cn' in goals:
            apply_control_nets(async_task, height, ip_adapter_face_path, ip_adapter_path, width, current_progress)
            if async_task.debugging_cn_preprocessor:
                return

        if async_task.freeu_enabled:
            apply_freeu(async_task)

        # async_task.steps can have value of uov steps here when upscale has been applied
        steps, _, _, _ = apply_overrides(async_task, async_task.steps, height, width)

        images_to_enhance = []
        if 'enhance' in goals:
            async_task.image_number = 1
            images_to_enhance += [async_task.enhance_input_image]
            height, width, _ = async_task.enhance_input_image.shape
            # input image already provided, processing is skipped
            steps = 0
            yield_result(async_task, async_task.enhance_input_image, current_progress, async_task.black_out_nsfw, False,
                         async_task.disable_intermediate_results)

        all_steps = steps * async_task.image_number

        if async_task.enhance_checkbox and async_task.enhance_uov_method != flags.disabled.casefold():
            enhance_upscale_steps = async_task.performance_selection.steps()
            if 'upscale' in async_task.enhance_uov_method:
                if 'fast' in async_task.enhance_uov_method:
                    enhance_upscale_steps = 0
                else:
                    enhance_upscale_steps = async_task.performance_selection.steps_uov()
            enhance_upscale_steps, _, _, _ = apply_overrides(async_task, enhance_upscale_steps, height, width)
            enhance_upscale_steps_total = async_task.image_number * enhance_upscale_steps
            all_steps += enhance_upscale_steps_total

        if async_task.enhance_checkbox and len(async_task.enhance_ctrls) != 0:
            enhance_steps, _, _, _ = apply_overrides(async_task, async_task.original_steps, height, width)
            all_steps += async_task.image_number * len(async_task.enhance_ctrls) * enhance_steps

        all_steps = max(all_steps, 1)

        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] Denoising Strength = {denoising_strength}')

        if isinstance(initial_latent, dict) and 'samples' in initial_latent:
            log_shape = initial_latent['samples'].shape
        else:
            log_shape = f'Image Space {(height, width)}'

        if async_task.task_class in ['Fooocus']:
            logger.info(f'[Parameters] Initial Latent shape: {log_shape}')

        preparation_time = time.perf_counter() - preparation_start_time
        logger.info(f'Preparation time: {preparation_time:.2f} seconds')

        final_scheduler_name = patch_samplers(async_task)
        logger.info(f'Using {final_scheduler_name} scheduler.')

        if async_task.task_class in ['Fooocus']:
            progressbar(async_task, current_progress, '模型移动到GPU ...')
        else:
            progressbar(async_task, current_progress, f'{async_task.task_class} 生图 ...')

        processing_start_time = int(time.time() * 1000)

        preparation_steps = current_progress
        total_count = async_task.image_number
        for task in tasks:
            async_task.final_prompts.append(task['log_positive_prompt'])
        def callback(step, x0, x, total_steps, y):
            if step == 0:
                async_task.callback_steps = 0
            async_task.callback_steps += (100 - preparation_steps) / float(all_steps)
            percentage = int(current_progress + async_task.callback_steps)
            display_total_steps = clamp_progress_total(step + 1, total_steps)
            progressbar(async_task, percentage, f'采样步数 {step + 1}/{display_total_steps}, 图片 {current_task_id + 1}/{total_count} ...', y)

        def callback_comfytask(step, total_steps, y):
            if step == 1:
                async_task.callback_steps = 0
            if not hasattr(async_task, "_last_callback_step"):
                async_task._last_callback_step = None
                async_task._last_percentage = 0

            step_changed = (async_task._last_callback_step is None) or (step != async_task._last_callback_step)

            if step_changed:
                if total_steps > 0:
                     progress_per_step = (100 - preparation_steps) / float(total_steps)
                     async_task.callback_steps = progress_per_step * step
                else:
                     async_task.callback_steps += (100 - preparation_steps) / float(all_steps)

                async_task._last_callback_step = step

            if async_task.task_method == 'sd15_aio' and step % 4 != 1 and step <= 30:
                return
            if async_task.task_method in ('il_v_pre', 'il_v_pre_aio') and step % 2 != 1 and step <= 30:
                return

            percentage = int(current_progress + async_task.callback_steps)
            display_total_steps = clamp_progress_total(step, total_steps)
            progress_snapshot = getattr(async_task, "simpleai_progress_snapshot", None)
            if async_task.task_method in ("scene_vosr2", "scene_vosr2_video"):
                percentage = min(percentage, 99)
                progress_title = format_vosr2_progress(
                    step, display_total_steps, async_task.simpleai_lang, async_task.content_type,
                )
            elif async_task.task_method in ("scene_relayvsr_x2", "scene_relayvsr_x4"):
                percentage = min(percentage, 99)
                progress_title = format_relayvsr_progress(
                    step, display_total_steps, async_task.simpleai_lang,
                )
            elif progress_snapshot is not None and progress_snapshot.current_step == step:
                progress_title = format_profile_progress(
                    progress_snapshot,
                    current_task_id + 1,
                    total_count,
                    getattr(async_task, "simpleai_lang", None),
                    getattr(async_task, "content_type", "image"),
                )
            else:
                progress_title = format_sampling_progress(
                    step,
                    display_total_steps,
                    current_task_id + 1,
                    total_count,
                    getattr(async_task, "simpleai_lang", None),
                    getattr(async_task, "content_type", "image"),
                )
            progressbar(async_task, percentage, progress_title, y)
            async_task._last_percentage = percentage

        callback_function = callback
        i2i_uov_hires_fix_blurred = async_task.params_backend.pop('hires_fix_blurred', 0.0)
        i2i_uov_hires_fix_w = async_task.params_backend.pop('hires_fix_weight', 0.5)
        i2i_uov_hires_fix_s = async_task.params_backend.pop('hires_fix_stop', 0.8)

        if async_task.task_class not in ['Fooocus']:
            pipeline.free_everything()
            #ldm_patched.modules.model_management.unload_and_free_everything()
            callback_function = callback_comfytask

            async_task.simpleai_refiner_metadata = None
            if async_task.refiner_model_name is not None and async_task.refiner_model_name != 'None' and async_task.refiner_model_name != '':
                async_task.simpleai_refiner_metadata = (async_task.refiner_model_name, async_task.refiner_switch)
                async_task.params_backend['base_model2'] = async_task.refiner_model_name
                async_task.params_backend['refiner_step'] = async_task.refiner_switch
            async_task.refiner_model_name = ''
            async_task.refiner_switch = 1.0
            
            input_images = None
            if "scene_" in async_task.task_method:
                from modules import comic_lettering, ideogram46, magi2
                from modules.localization import localized_text

                if magi2.missing_image(async_task.task_method, async_task.scene_canvas_image):
                    raise ValueError(localized_text({"__lang": async_task.simpleai_lang}, magi2.IMAGE_REQUIRED))
                lettering_family = comic_lettering.METHODS.get(async_task.task_method)
                ideogram_method = ideogram46.method_key(async_task.task_method)
                if ideogram_method in {ideogram46.EDIT, ideogram46.RESTORE} and async_task.scene_canvas_image is None:
                    message = (
                        ideogram46.RESTORE_IMAGE_REQUIRED
                        if ideogram_method == ideogram46.RESTORE
                        else ideogram46.MAIN_IMAGE_REQUIRED
                    )
                    raise ValueError(localized_text({"__lang": async_task.simpleai_lang}, message))
                async_task.enhance_checkbox = False
                async_task.should_enhance = False
                input_images = comfypipeline.ComfyInputImage([])
                if lettering_family:
                    source = comic_lettering.canvas_source(async_task.scene_canvas_image)
                    comic_lettering.validate_committed(async_task.scene_additional_prompt, source, lettering_family)
                    input_images.set_image(comic_lettering.SOURCE_PARAM, source)
                else:
                    for scene_index in range(1, 9):
                        scene_img = getattr(async_task, f"scene_input_image{scene_index}", None)
                        if scene_img is None:
                            continue
                        if isinstance(scene_img, np.ndarray):
                            scene_img = HWC3(scene_img)
                        input_images.set_image(f"i2i_ip_image{scene_index}", scene_img)
                        if scene_index == 1 and "happy_cn" in async_task.task_method and preprocessors.openpose_have(scene_img, ['face']):
                            async_task.params_backend['i2i_ip_fn1'] = 4
                    if async_task.scene_canvas_image is not None:
                        canvas_image = async_task.scene_canvas_image['image']
                        canvas_mask = async_task.scene_canvas_image['mask']
                        if isinstance(canvas_image, np.ndarray):
                            canvas_image = HWC3(canvas_image)
                        input_images.set_image('i2i_inpaint_image', canvas_image)
                        input_images.set_image('i2i_inpaint_mask', HWC3(canvas_mask))
                if async_task.scene_steps is not None:
                    async_task.steps = async_task.scene_steps
                    #all_steps = async_task.steps * async_task.image_number
                    async_task.params_backend['display_steps'] = async_task.steps
                async_task.params_backend['steps'] = async_task.steps
                async_task.params_backend['cfg'] = async_task.cfg_scale
                async_task.params_backend['negative_prompt'] = async_task.negative_prompt or ''
                async_task.params_backend['sampler'] = async_task.sampler_name
                async_task.params_backend['scheduler'] = final_scheduler_name
                # if async_task.task_method.lower().endswith('_cn'):
                #     async_task.steps = async_task.steps * 3
                    #all_steps = async_task.steps * async_task.image_number
                if async_task.scene_additional_prompt:
                    async_task.params_backend['additional_prompt'] = async_task.scene_additional_prompt
                if async_task.scene_var_number is not None:
                    async_task.params_backend['var_number'] = async_task.scene_var_number
                if async_task.scene_var_number2 is not None:
                    async_task.params_backend['var_number2'] = async_task.scene_var_number2
                if async_task.scene_var_number3 is not None:
                    async_task.params_backend['var_number3'] = async_task.scene_var_number3
                if async_task.scene_var_number4 is not None:
                    async_task.params_backend['var_number4'] = async_task.scene_var_number4
                if async_task.scene_var_number5 is not None:
                    async_task.params_backend['var_number5'] = float(async_task.scene_var_number5)
                if async_task.scene_var_number6 is not None:
                    async_task.params_backend['var_number6'] = float(async_task.scene_var_number6)
                if async_task.scene_var_number7 is not None:
                    async_task.params_backend['var_number7'] = _coerce_scene_var_number(
                        async_task.task_method, async_task.scene_var_number7, 7)
                if async_task.scene_var_number8 is not None:
                    async_task.params_backend['var_number8'] = _coerce_scene_var_number(
                        async_task.task_method, async_task.scene_var_number8, 8)
                if async_task.scene_var_number9 is not None:
                    async_task.params_backend['var_number9'] = _coerce_scene_var_number(
                        async_task.task_method, async_task.scene_var_number9, 9)
                if async_task.scene_var_number10 is not None:
                    async_task.params_backend['var_number10'] = _coerce_scene_var_number(
                        async_task.task_method, async_task.scene_var_number10, 10)
                if getattr(async_task, 'scene_video_duration', None) is not None:
                    async_task.params_backend['video_duration'] = float(async_task.scene_video_duration)
                if async_task.scene_switch_option1 is not None:
                    async_task.params_backend['switch_option1'] = async_task.scene_switch_option1
                if async_task.scene_switch_option2 is not None:
                    async_task.params_backend['switch_option2'] = async_task.scene_switch_option2
                if async_task.scene_switch_option3 is not None:
                    async_task.params_backend['switch_option3'] = async_task.scene_switch_option3
                if async_task.scene_switch_option4 is not None:
                    async_task.params_backend['switch_option4'] = async_task.scene_switch_option4

                if async_task.content_type == 'video' and 'framepack' in async_task.task_method:
                     if async_task.scene_var_number is not None:
                         async_task.params_backend['display_steps'] = async_task.steps * max(round(async_task.scene_var_number * 5 / 6), 1)
            if "_aio" in async_task.task_method:
                input_images = comfypipeline.ComfyInputImage([])
                if async_task.task_method == 'moss_image_sft_aio_cn':
                    async_task.params_backend['i2i_function'] = 0
                    for index in range(1, 5):
                        async_task.params_backend[f'i2i_ip_fn{index}'] = 0
                is_safetensors_model = _model_type_from_name(async_task.base_model_name) == 1
                if is_safetensors_model:
                    async_task.params_backend.pop('base_model_gguf', None)
                else:
                    async_task.params_backend['base_model_gguf'] = async_task.base_model_name
                if async_task.enhance_checkbox:
                    if async_task.enhance_input_image is not None:
                        input_images.set_image(f'enhance_input_image', async_task.enhance_input_image)
                    if async_task.save_final_enhanced_image_only:
                        async_task.params_backend[f'save_final_enhanced_image_only'] = True

                    if async_task.enhance_uov_method.lower() != 'disabled':
                        async_task.params_backend[f'enhance_uov_method'] = async_task.enhance_uov_method
                        async_task.params_backend[f'enhance_uov_denoise'] = async_task.enhance_uov_strength
                        async_task.params_backend[f'enhance_uov_processing_order'] = async_task.enhance_uov_processing_order
                        if async_task.enhance_uov_processing_order == flags.enhancement_uov_after:
                            async_task.params_backend[f'enhance_uov_prompt_type'] = async_task.enhance_uov_prompt_type
                        tiled_block = 1024 if (async_task.task_class == 'Comfy' and async_task.task_method in ['sd15_aio']) else 2048
                        uov_method = async_task.enhance_uov_method
                        if async_task.enhance_input_image is not None:
                            H, W, C = async_task.enhance_input_image.shape
                            match_multiple, tiled_width, tiled_height, tiled_steps = uov_tiled_size(W, H, async_task.steps, uov_method, tiled_block)
                        else:
                            match_multiple, tiled_width, tiled_height, tiled_steps = uov_tiled_size(width, height, async_task.steps, uov_method, tiled_block)
                        if 'upscale' in uov_method and match_multiple>1.0:
                            async_task.params_backend['enhance_uov_multiple'] = match_multiple
                            if 'fast' not in async_task.enhance_uov_method.lower():
                                async_task.params_backend['enhance_uov_tiled_width'] = tiled_width
                                async_task.params_backend['enhance_uov_tiled_height'] = tiled_height
                                async_task.params_backend['enhance_uov_tiled_steps'] = tiled_steps
                    if len(async_task.enhance_ctrls) > 0:
                        k = 0
                        for i in range(len(async_task.enhance_ctrls)):
                            if async_task.enhance_ctrls[i][0] != '':
                                n = f'{k}' if k > 0 else ''
                                async_task.params_backend[f'enhance_mask_dino_prompt_text{n}'] = async_task.enhance_ctrls[i][0]
                                if async_task.enhance_ctrls[i][1] != '':
                                    async_task.params_backend[f'enhance_prompt{n}'] = async_task.enhance_ctrls[i][1]
                                if async_task.enhance_ctrls[i][2] != '':
                                    async_task.params_backend[f'enhance_negative_prompt{n}'] = async_task.enhance_ctrls[i][2]
                                if async_task.enhance_ctrls[i][3] != ads.default['enhance_mask_model']:
                                    async_task.params_backend[f'enhance_mask_model{n}'] = async_task.enhance_ctrls[i][3]
                                if async_task.enhance_ctrls[i][4] != ads.default['enhance_mask_cloth_category']:
                                    async_task.params_backend[f'enhance_mask_cloth_category{n}'] = async_task.enhance_ctrls[i][4]
                                if async_task.enhance_ctrls[i][5] != ads.default['enhance_mask_sam_model']:
                                    async_task.params_backend[f'enhance_mask_sam_model{n}'] = async_task.enhance_ctrls[i][5]
                                if async_task.enhance_ctrls[i][6] != ads.default['enhance_mask_text_threshold']:
                                    async_task.params_backend[f'enhance_mask_text_threshold{n}'] = async_task.enhance_ctrls[i][6]
                                if async_task.enhance_ctrls[i][7] != ads.default['enhance_mask_box_threshold']:
                                    async_task.params_backend[f'enhance_mask_box_threshold{n}'] = async_task.enhance_ctrls[i][7]
                                if async_task.enhance_ctrls[i][8] != ads.default['enhance_mask_sam_max_detections']:
                                    async_task.params_backend[f'enhance_mask_sam_max_detections{n}'] = async_task.enhance_ctrls[i][8]
                                if async_task.enhance_ctrls[i][9] != ads.default['enhance_inpaint_disable_initial_latent']:
                                    async_task.params_backend[f'enhance_inpaint_disable_initial_latent{n}'] = async_task.enhance_ctrls[i][9]
                                if async_task.enhance_ctrls[i][10] is not None and async_task.enhance_ctrls[i][10] != ads.default['enhance_inpaint_engine']: 
                                    async_task.params_backend[f'enhance_inpaint_engine{n}'] = async_task.enhance_ctrls[i][10]
                                if async_task.enhance_ctrls[i][11] != ads.default['enhance_inpaint_strength']:
                                    async_task.params_backend[f'enhance_inpaint_strength{n}'] = async_task.enhance_ctrls[i][11]
                                if async_task.enhance_ctrls[i][12] != ads.default['enhance_inpaint_respective_field']:
                                    async_task.params_backend[f'enhance_inpaint_respective_field{n}'] = async_task.enhance_ctrls[i][12]
                                if async_task.enhance_ctrls[i][13] != ads.default['enhance_inpaint_erode_or_dilate']:
                                    async_task.params_backend[f'enhance_inpaint_erode_or_dilate{n}'] = async_task.enhance_ctrls[i][13]
                                if async_task.enhance_ctrls[i][14] != ads.default['enhance_mask_invert']:
                                    async_task.params_backend[f'enhance_mask_invert{n}'] = async_task.enhance_ctrls[i][14]
                                k += 1

                if 'cn' in goals:
                    async_task.params_backend['i2i_function'] = 1 # image prompt
                    if async_task.skipping_cn_preprocessor:
                        async_task.params_backend['i2i_skip_preprocessors'] = True
                    def push_cn_task(i, task, cn_type):
                        if async_task.task_method == 'moss_image_sft_aio_cn':
                            i = async_task.moss_reference_slots[id(task)]
                        cn_img, cn_stop, cn_weight = task
                        input_images.set_image(f'i2i_ip_image{i}', cn_img)
                        async_task.params_backend[f'i2i_ip_fn{i}'] = cn_type
                        async_task.params_backend[f'i2i_ip_fn{i}_w'] = cn_weight
                        async_task.params_backend[f'i2i_ip_fn{i}_s'] = cn_stop
                        return 

                    i = 1
                    for task in async_task.cn_tasks[flags.cn_ip]:
                        if i > 4:
                            break
                        push_cn_task(i, task, 1)
                        i = i+1
                    for task in async_task.cn_tasks[flags.cn_canny]:
                        if i > 4:
                            break
                        push_cn_task(i, task, 2)
                        i = i+1
                    for task in async_task.cn_tasks[flags.cn_cpds]:
                        if i > 4:
                            break
                        push_cn_task(i, task, 3)
                        i = i+1
                    for task in async_task.cn_tasks[flags.cn_ip_face]:
                        if i > 4:
                            break
                        if 'inpaint' in goals and async_task.task_class == 'Flux':
                            cn_img, cn_stop, cn_weight = task
                            task = cn_img, cn_stop, cn_weight*2
                        push_cn_task(i, task, 4)
                        i = i+1
                    for task in async_task.cn_tasks[flags.cn_pose]:
                        if i > 4:
                            break
                        push_cn_task(i, task, 5)
                        i = i+1
                    for task in async_task.cn_tasks[flags.cn_color]:
                        if i > 4:
                            break
                        push_cn_task(i, task, 6)
                        i = i+1
                if 'vary' in goals or 'upscale' in goals:
                    async_task.params_backend['i2i_function'] = 2 # iamge upscale and vary
                    input_images.set_image(f'i2i_uov_image', async_task.uov_input_image)
                    tiled_block = 1024 if (async_task.task_class == 'Comfy' and async_task.task_method == 'sd15_aio') else 2048
                    match_multiple, tiled_width, tiled_height, tiled_steps = uov_tiled_size(width, height, async_task.steps, async_task.uov_method, tiled_block)
                    if 'vary' in async_task.uov_method and 'subtle' in async_task.uov_method:
                        async_task.params_backend['i2i_uov_fn'] = 2
                    elif 'vary' in async_task.uov_method and 'strong' in async_task.uov_method:
                        async_task.params_backend['i2i_uov_fn'] = 3
                    elif 'upscale' in async_task.uov_method and 'fast' in async_task.uov_method and match_multiple>1.0:
                        async_task.params_backend['i2i_uov_fn'] = 1
                        async_task.params_backend['i2i_uov_multiple'] = match_multiple
                        width = int(width * match_multiple)
                        height = int(height * match_multiple)
                        tasks = tasks[:1]
                    elif 'upscale' in async_task.uov_method and match_multiple>1.0:
                        async_task.params_backend['i2i_uov_fn'] = 4
                        async_task.params_backend['i2i_uov_multiple'] = match_multiple
                        async_task.params_backend['i2i_uov_tiled_width'] = tiled_width
                        async_task.params_backend['i2i_uov_tiled_height'] = tiled_height
                        width = int(width * match_multiple)
                        height = int(height * match_multiple)
                        async_task.params_backend['i2i_uov_tiled_steps'] = tiled_steps
                        async_task.steps = tiled_steps * math.ceil(width/(tiled_width)) * math.ceil(height/(tiled_height))
                        #all_steps = async_task.steps * async_task.image_number
                    elif 'hires.fix' in async_task.uov_method:
                        async_task.params_backend['i2i_uov_fn'] = 5
                        async_task.params_backend['i2i_uov_hires_fix_blurred'] = i2i_uov_hires_fix_blurred
                        async_task.params_backend['i2i_uov_hires_fix_w'] = i2i_uov_hires_fix_w
                        async_task.params_backend['i2i_uov_hires_fix_s'] = i2i_uov_hires_fix_s
                    else:
                        async_task.params_backend['i2i_uov_fn'] = 0
                    async_task.params_backend['i2i_uov_is_mix_ip'] = True if 'cn' in goals else False
                if 'inpaint' in goals:
                    async_task.params_backend['i2i_inpaint_version'] = async_task.inpaint_engine
                    async_task.params_backend['i2i_function'] = 3 # image inpaint
                    input_images.set_image(f'i2i_inpaint_image', inpaint_worker.current_task.interested_image)
                    input_images.set_image(f'i2i_inpaint_mask', HWC3(inpaint_worker.current_task.interested_mask))
                    if async_task.inpaint_disable_initial_latent:
                        async_task.params_backend['i2i_inpaint_disable_initial_latent'] = async_task.inpaint_disable_initial_latent
                    inpaint_engine_model_index = f'{async_task.task_method}_{async_task.inpaint_engine}'
                    if async_task.task_method == 'flux_aio':
                        async_task.params_backend.pop('inpaint_model', None)
                        if inpaint_engine_model_index in flags.inpaint_engine_model_names:
                            async_task.params_backend['inpaint_model'] = flags.inpaint_engine_model_names[inpaint_engine_model_index]
                    elif inpaint_engine_model_index in flags.inpaint_engine_model_names:
                        async_task.base_model_name = flags.inpaint_engine_model_names[inpaint_engine_model_index]
                        if async_task.task_class in ('Flux', 'Qwen'):
                            is_safetensors_model = _model_type_from_name(async_task.base_model_name) == 1
                            if is_safetensors_model:
                                async_task.params_backend.pop('base_model_gguf', None)
                            else:
                                async_task.params_backend['base_model_gguf'] = async_task.base_model_name
                    if async_task.invert_mask_checkbox and async_task.task_method not in ('krea2_aio_cn', 'moss_image_sft_aio_cn'):
                        async_task.params_backend['i2i_inpaint_is_invert_mask'] = True
                    if 'cn' in goals:
                        async_task.params_backend['i2i_inpaint_is_mix_ip'] = True
                    async_task.cfg_scale = _resolve_inpaint_cfg_scale(
                        async_task.task_class, async_task.task_method, async_task.cfg_scale
                    )
                    if len(async_task.outpaint_selections)>0:
                        async_task.params_backend['i2i_inpaint_fn'] = 1  # out
                    else:
                        async_task.params_backend['i2i_inpaint_fn'] = 2 # detail, object, general
                if async_task.task_class in ('Flux', 'Qwen', 'Wan', 'Z-image', 'Comfy'):
                    is_safetensors_model = _model_type_from_name(async_task.base_model_name) == 1
                    async_task.params_backend['i2i_model_type'] = 1 if is_safetensors_model else 2
                    if is_safetensors_model:
                        async_task.params_backend['base_model'] = async_task.base_model_name
                        async_task.params_backend.pop('base_model_gguf', None)
                    else:
                        async_task.params_backend.pop('base_model', None)
                        async_task.params_backend['base_model_gguf'] = async_task.base_model_name

                    refiner_model_name = async_task.params_backend.get('base_model2')
                    if refiner_model_name and refiner_model_name != 'None':
                        is_refiner_safetensors_model = _model_type_from_name(refiner_model_name) == 1
                        async_task.params_backend['i2i_model_type2'] = 1 if is_refiner_safetensors_model else 2
                        if is_refiner_safetensors_model:
                            async_task.params_backend['base_model2'] = refiner_model_name
                            async_task.params_backend.pop('base_model_gguf2', None)
                        else:
                            async_task.params_backend.pop('base_model2', None)
                            async_task.params_backend['base_model_gguf2'] = refiner_model_name
                    else:
                        async_task.params_backend.pop('base_model2', None)
                        async_task.params_backend.pop('base_model_gguf2', None)
                        async_task.params_backend.pop('i2i_model_type2', None)

                    clip_model_name = async_task.params_backend.get('clip_model')
                    if _is_custom_model_choice(clip_model_name):
                        async_task.params_backend['i2i_clip_type'] = _model_type_from_name(clip_model_name)
                    else:
                        async_task.params_backend.pop('i2i_clip_type', None)
                if async_task.task_class == 'Comfy':
                    if 'i2i_uov_tiled_steps' not in async_task.params_backend and async_task.task_method == "sd15_aio":
                        async_task.params_backend['display_steps'] = int((30 if async_task.steps==-1 else async_task.steps) * 1.6)
                    else:
                        async_task.params_backend['display_steps'] = async_task.steps
                elif async_task.task_class in ['Wan', 'Qwen', 'Z-image']:
                    async_task.params_backend['display_steps'] = async_task.steps # + 1
            if 'display_steps' not in async_task.params_backend:
                async_task.params_backend['display_steps'] = 30 if async_task.steps==-1 else async_task.steps
            if async_task.enhance_checkbox:
                display_steps = 0
                if async_task.enhance_input_image is None:
                    display_steps = async_task.params_backend['display_steps']
                if len(async_task.enhance_ctrls) > 0:
                    display_steps += async_task.original_steps * len(async_task.enhance_ctrls)
                if 'enhance_uov_method' in async_task.params_backend:
                    if 'enhance_uov_tiled_steps' in async_task.params_backend:
                        multiple = async_task.params_backend['enhance_uov_multiple']
                        tiled_steps = async_task.params_backend['enhance_uov_tiled_steps']
                        tiled_width = async_task.params_backend['enhance_uov_tiled_width']
                        tiled_height = async_task.params_backend['enhance_uov_tiled_height']
                        if async_task.enhance_input_image is not None:
                            source_height, source_width = async_task.enhance_input_image.shape[:2]
                        else:
                            source_width, source_height = width, height
                        display_steps += tiled_steps * math.ceil(int(source_width*multiple)/tiled_width) * math.ceil(int(source_height*multiple)/tiled_height)
                    else:
                        display_steps += async_task.original_steps
                if display_steps>0:
                    async_task.params_backend['display_steps'] = display_steps
            all_steps = async_task.params_backend['display_steps'] * async_task.image_number
            if 'refiner_step' in async_task.params_backend:
                async_task.params_backend['refiner_step'] = int(async_task.steps * (1 - async_task.params_backend['refiner_step']))
            async_task.params_backend['input_images'] = input_images

        ldm_patched.modules.model_management.print_memory_info("begin to process_task")

        show_intermediate_results = (
            len(tasks) > 1
            or async_task.should_enhance
            or async_task.content_type in ('video', 'audio')
        )
        persist_image = _should_persist_output(async_task)
        logger.info(
            "[Generate] output_policy: content_type=%s, should_enhance=%s, "
            "save_final_enhanced_image_only=%s, disable_image_log=%s, persist_image=%s",
            async_task.content_type,
            async_task.should_enhance,
            async_task.save_final_enhanced_image_only,
            bool(getattr(args_manager.args, "disable_image_log", False)),
            persist_image,
        )

        comfy_batch = None
        prepared_images = {}
        preparation_errors = {}
        common_preparation = {}

        def check_batch_cancelled():
            if async_task.last_stop in ('stop', 'skip'):
                raise ldm_patched.modules.model_management.InterruptProcessingException()

        def prepare_batch_image(index):
            if index in preparation_errors:
                raise preparation_errors.pop(index)
            if index not in prepared_images:
                prepared = prepare_comfy_task(
                    async_task, tasks[index], denoising_strength, final_scheduler_name,
                    async_task.steps, width, height, common_preparation,
                )
                prepared_images[index] = prepared
                comfy_batch.submit(index, prepared[0], {
                    "simpai_return_gpu": bool(getattr(async_task, "simpleai_return_gpu", False)),
                    "extra_pnginfo": {"workflow": {"extra": {
                        "VHS_latentpreview": True, "VHS_latentpreviewrate": 8,
                    }}},
                })

        if (len(tasks) > 1 and async_task.content_type == 'image'
                and async_task.task_class in flags.comfy_classes
                and async_task.remote_task is None
                and ComfyBatchPipeline.supported(comfypipeline)):
            comfy_batch = ComfyBatchPipeline(comfypipeline, comfyd, check_batch_cancelled)
            async_task.simpleai_comfy_batch = comfy_batch
            logger.info("[Generate] batch prequeue enabled: images=%s, lookahead=1", len(tasks))

        try:
            for current_task_id, task in enumerate(tasks):
                progressbar(async_task, current_progress, f'进入 {async_task.task_class} 生图 {current_task_id + 1}/{async_task.image_number} ...')
                execution_start_time = time.perf_counter()

                try:
                    if comfy_batch is not None:
                        with execution_control_lock:
                            check_batch_cancelled()
                            ldm_patched.modules.model_management.interrupt_current_processing(False)
                        comfy_batch.activate(current_task_id)
                        prepare_batch_image(current_task_id)
                        mark_comfy_prompt_accepted(async_task, comfy_batch.current_prompt_id)
                        if current_task_id + 1 < len(tasks):
                            try:
                                prepare_batch_image(current_task_id + 1)
                            except ldm_patched.modules.model_management.InterruptProcessingException:
                                raise
                            except Exception as error:
                                # Deliver the current image before reporting a following preparation failure.
                                preparation_errors[current_task_id + 1] = error
                    imgs, img_paths, current_progress = process_task(all_steps, async_task, callback_function, controlnet_canny_path,
                                                                     controlnet_cpds_path, controlnet_pose_path, current_task_id,
                                                                     denoising_strength, final_scheduler_name, goals,
                                                                     initial_latent, async_task.steps, switch, task['c'],
                                                                     task['uc'], task, loras, tiled, use_expansion, width,
                                                                     height, current_progress, preparation_steps,
                                                                     async_task.image_number, show_intermediate_results,
                                                                     persist_image, comfy_prepared=prepared_images.get(current_task_id))

                    current_progress = int(preparation_steps + (100 - preparation_steps) / float(all_steps) * int(all_steps/async_task.image_number) * (current_task_id + 1))
                    images_to_enhance += imgs

                except ldm_patched.modules.model_management.InterruptProcessingException:
                    if comfy_batch is not None:
                        comfy_batch.discard(current_task_id)
                    with processing_lock:
                        skip = async_task.last_stop == 'skip'
                        if skip:
                            async_task.user_cancel_action = 'skip'
                            async_task.last_stop = False
                    if skip:
                        if async_task.task_class in ['Fooocus']:
                            del task['c'], task['uc']  # Save memory
                        logger.info(f'User skipped')
                        continue
                    logger.info('User stopped')
                    async_task.user_cancel_action = 'stop'
                    break
                finally:
                    prepared_images.pop(current_task_id, None)

                if comfy_batch is not None:
                    with processing_lock:
                        if async_task.last_stop == 'skip':
                            async_task.last_stop = False
                if async_task.task_class in ['Fooocus']:
                    del task['c'], task['uc']  # Save memory
                execution_time = time.perf_counter() - execution_start_time
                logger.info(f'Generating and saving time: {execution_time:.2f} seconds')
                ldm_patched.modules.model_management.print_memory_info("process_task finished")
        finally:
            if comfy_batch is not None:
                try:
                    comfy_batch.close()
                finally:
                    async_task.simpleai_comfy_batch = None


        if not async_task.should_enhance:
            logger.info(f'[Enhance] Skipping, preconditions aren\'t met')
            stop_processing(async_task, processing_start_time)
            return

        if async_task.task_class not in ['Fooocus']:
            stop_processing(async_task, processing_start_time)
            return

        progressbar(async_task, current_progress, '图像增强处理中...')

        active_enhance_tabs = len(async_task.enhance_ctrls)
        should_process_enhance_uov = async_task.enhance_uov_method != flags.disabled.casefold()
        enhance_uov_before = False
        enhance_uov_after = False
        if should_process_enhance_uov:
            active_enhance_tabs += 1
            enhance_uov_before = async_task.enhance_uov_processing_order == flags.enhancement_uov_before
            enhance_uov_after = async_task.enhance_uov_processing_order == flags.enhancement_uov_after
        total_count = len(images_to_enhance) * active_enhance_tabs
        async_task.images_to_enhance_count = len(images_to_enhance)

        base_progress = current_progress
        current_task_id = -1
        done_steps_upscaling = 0
        done_steps_inpainting = 0
        enhance_steps, _, _, _ = apply_overrides(async_task, async_task.original_steps, height, width)
        exception_result = None
        for index, img in enumerate(images_to_enhance):
            async_task.enhance_stats[index] = 0
            enhancement_image_start_time = time.perf_counter()

            last_enhance_prompt = async_task.prompt
            last_enhance_negative_prompt = async_task.negative_prompt

            if enhance_uov_before:
                current_task_id += 1
                persist_image = not async_task.save_final_enhanced_image_only or active_enhance_tabs == 1
                current_task_id, done_steps_inpainting, done_steps_upscaling, img, exception_result = enhance_upscale(
                    all_steps, async_task, base_progress, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path,
                    current_task_id, denoising_strength, done_steps_inpainting, done_steps_upscaling, enhance_steps,
                    async_task.prompt, async_task.negative_prompt, final_scheduler_name, height, img, preparation_steps,
                    switch, tiled, total_count, use_expansion, use_style, use_synthetic_refiner, width, persist_image)
                async_task.enhance_stats[index] += 1

                if exception_result == 'continue':
                    continue
                elif exception_result == 'break':
                    break

            # inpaint for all other tabs
            for enhance_mask_dino_prompt_text, enhance_prompt, enhance_negative_prompt, enhance_mask_model, enhance_mask_cloth_category, enhance_mask_sam_model, enhance_mask_text_threshold, enhance_mask_box_threshold, enhance_mask_sam_max_detections, enhance_inpaint_disable_initial_latent, enhance_inpaint_engine, enhance_inpaint_strength, enhance_inpaint_respective_field, enhance_inpaint_erode_or_dilate, enhance_mask_invert in async_task.enhance_ctrls:
                enhance_inpaint_engine = 'None' if enhance_inpaint_engine is None or enhance_inpaint_engine == '' else str(enhance_inpaint_engine)
                current_task_id += 1
                current_progress = int(base_progress + (100 - preparation_steps) / float(all_steps) * (done_steps_upscaling + done_steps_inpainting))
                progressbar(async_task, current_progress, f'准备增强生图 {current_task_id + 1}/{total_count} ...')
                enhancement_task_start_time = time.perf_counter()
                is_last_enhance_for_image = (current_task_id + 1) % active_enhance_tabs == 0 and not enhance_uov_after
                persist_image = not async_task.save_final_enhanced_image_only or is_last_enhance_for_image

                if async_task.task_class not in ['HyDiT', 'Wan', 'Qwen', 'Z-image']:
                    enhance_mask_dino_prompt_text = vlm.translate(enhance_mask_dino_prompt_text, async_task.translation_methods)
                    enhance_prompt = vlm.translate(enhance_prompt, async_task.translation_methods)
                    enhance_negative_prompt = vlm.translate(enhance_negative_prompt, async_task.translation_methods)
                    from modules import strata_runtime
                    strata_runtime.release_gpu()
                    keep_vlm_model_loaded = getattr(async_task, 'keep_vlm_model_loaded', False)
                    if not keep_vlm_model_loaded and not is_cpu_only_llama_model_loaded(llamacpp_vlm):
                        logger.info(
                            '[VLM KeepLoaded] auto free_model after enhance translation task_id=%s task_method=%s task_class=%s keep_vlm_model_loaded=%s source=async_worker.enhance_translate',
                            getattr(async_task, 'task_id', None),
                            getattr(async_task, 'task_method', None),
                            getattr(async_task, 'task_class', None),
                            keep_vlm_model_loaded,
                        )
                        vlm.free_model()
                    else:
                        logger.info(
                            '[VLM KeepLoaded] skip free_model after enhance translation task_id=%s task_method=%s task_class=%s keep_vlm_model_loaded=%s source=async_worker.enhance_translate',
                            getattr(async_task, 'task_id', None),
                            getattr(async_task, 'task_method', None),
                            getattr(async_task, 'task_class', None),
                            keep_vlm_model_loaded,
                        )

                extras = {}
                if enhance_mask_model == 'sam':
                    logger.info(f'[Enhance] Searching for "{enhance_mask_dino_prompt_text}"')
                elif enhance_mask_model == 'u2net_cloth_seg':
                    extras['cloth_category'] = enhance_mask_cloth_category

                mask, dino_detection_count, sam_detection_count, sam_detection_on_mask_count = generate_mask_from_image(
                    img, mask_model=enhance_mask_model, extras=extras, sam_options=SAMOptions(
                        dino_prompt=enhance_mask_dino_prompt_text,
                        dino_box_threshold=enhance_mask_box_threshold,
                        dino_text_threshold=enhance_mask_text_threshold,
                        dino_erode_or_dilate=async_task.dino_erode_or_dilate,
                        dino_debug=async_task.debugging_dino,
                        max_detections=enhance_mask_sam_max_detections,
                        model_type=enhance_mask_sam_model,
                    ))
                if len(mask.shape) == 3:
                    mask = mask[:, :, 0]

                if int(enhance_inpaint_erode_or_dilate) != 0:
                    mask = erode_or_dilate(mask, enhance_inpaint_erode_or_dilate)

                if enhance_mask_invert:
                    mask = 255 - mask

                if async_task.debugging_enhance_masks_checkbox:
                    progressbar(async_task, current_progress, 'Loading ...', mask) 
                    yield_result(async_task, mask, current_progress, async_task.black_out_nsfw, False,
                                 async_task.disable_intermediate_results)
                    async_task.enhance_stats[index] += 1

                logger.info(f'[Enhance] {dino_detection_count} boxes detected')
                logger.info(f'[Enhance] {sam_detection_count} segments detected in boxes')
                logger.info(f'[Enhance] {sam_detection_on_mask_count} segments applied to mask')

                if enhance_mask_model == 'sam' and (dino_detection_count == 0 or not async_task.debugging_dino and sam_detection_on_mask_count == 0):
                    logger.info(f'[Enhance] No "{enhance_mask_dino_prompt_text}" detected, skipping')
                    continue

                goals_enhance = ['inpaint']

                try:
                    current_progress, img, enhance_prompt_processed, enhance_negative_prompt_processed = process_enhance(
                        all_steps, async_task, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path,
                        current_progress, current_task_id, denoising_strength, enhance_inpaint_disable_initial_latent,
                        enhance_inpaint_engine, enhance_inpaint_respective_field, enhance_inpaint_strength,
                        enhance_prompt, enhance_negative_prompt, final_scheduler_name, goals_enhance, height, img, mask,
                        preparation_steps, enhance_steps, switch, tiled, total_count, use_expansion, use_style,
                        use_synthetic_refiner, width, persist_image=persist_image)
                    async_task.enhance_stats[index] += 1

                    if (should_process_enhance_uov and async_task.enhance_uov_processing_order == flags.enhancement_uov_after
                            and async_task.enhance_uov_prompt_type == flags.enhancement_uov_prompt_type_last_filled):
                        if enhance_prompt_processed != '':
                            last_enhance_prompt = enhance_prompt_processed
                        if enhance_negative_prompt_processed != '':
                            last_enhance_negative_prompt = enhance_negative_prompt_processed

                except ldm_patched.modules.model_management.InterruptProcessingException:
                    if async_task.last_stop == 'skip':
                        logger.info('User skipped')
                        async_task.user_cancel_action = 'skip'
                        async_task.last_stop = False
                        continue
                    else:
                        logger.info('User stopped')
                        async_task.user_cancel_action = 'stop'
                        exception_result = 'break'
                        break
                finally:
                    done_steps_inpainting += enhance_steps

                enhancement_task_time = time.perf_counter() - enhancement_task_start_time
                logger.info(f'Enhancement time: {enhancement_task_time:.2f} seconds')

            if exception_result == 'break':
                break

            if enhance_uov_after:
                current_task_id += 1
                # last step in enhance, always save
                persist_image = True
                current_task_id, done_steps_inpainting, done_steps_upscaling, img, exception_result = enhance_upscale(
                    all_steps, async_task, base_progress, callback, controlnet_canny_path, controlnet_cpds_path, controlnet_pose_path,
                    current_task_id, denoising_strength, done_steps_inpainting, done_steps_upscaling, enhance_steps,
                    last_enhance_prompt, last_enhance_negative_prompt, final_scheduler_name, height, img,
                    preparation_steps, switch, tiled, total_count, use_expansion, use_style, use_synthetic_refiner,
                    width, persist_image)
                async_task.enhance_stats[index] += 1
                
                if exception_result == 'continue':
                    continue
                elif exception_result == 'break':
                    break

            enhancement_image_time = time.perf_counter() - enhancement_image_start_time
            logger.info(f'Enhancement image time: {enhancement_image_time:.2f} seconds')

        stop_processing(async_task, processing_start_time)
        return

    def get_service_info():
        from enhanced.topbar import get_preset_samples
        sysinfo = json.loads(shared.token.get_sysinfo().to_json())
        preset_lsit = get_preset_samples()
        service_info = dict(
            p2p_addr = shared.token.get_p2p_address(),
            gpu_name = sysinfo["gpu_name"],
            gpu_vram = sysinfo["gpu_memory"],
            ram_total = sysinfo["ram_total"],
            presets = preset_lsit
            )
        return service_info

    worker.yield_result = yield_result
    worker.progressbar = progressbar
    worker.p2p_save_and_log = p2p_save_and_log
    worker.stop_processing = stop_processing
    worker.interrupt_processing = interrupt_processing
    worker.get_service_info = get_service_info
    worker.start_cloud_task = start_cloud_task
    globals()["start_cloud_task"] = start_cloud_task

    last_active = time.time()
    while True:
        try:
            try:
                task = async_tasks.get(block=True, timeout=0.5)
            except queue.Empty:
                time.sleep(0.01)
                continue
            with processing_lock:
                worker_processing = task.task_id
                tracked_tasks[task.task_id] = task

            logger.info(f'Got async_tasks: {task.task_id}')
            try:
                with exclusive_gpu_task(cancel_check=lambda: task.last_stop in ('stop', 'skip')):
                    task.simpleai_return_gpu = False
                    if str(task.task_class).casefold() != "cloud":
                        from modules import strata_runtime
                        task.simpleai_return_gpu = bool(strata_runtime.release_gpu(getattr(task, "simpleai_agent_request_id", None)))
                    with execution_control_lock, processing_lock:
                        executing_task_id = task.task_id
                    try:
                        if task.last_stop in ('stop', 'skip'):
                            task.user_cancel_action = task.last_stop
                            task.processing = False
                            task.yields.append(['finish', task.results])
                        elif task.task_class == "ImportedWorkflow":
                            from modules.agent_workflow_execution import execute
                            start_generation_task(task)
                            workflow_started = time.perf_counter()
                            try:
                                execute(task)
                                if not getattr(task, 'simpleai_workflow_error', None) and not getattr(task, 'user_cancel_action', None):
                                    record_generation_batch(task, task.results, round((time.perf_counter() - workflow_started) * 1000))
                            finally:
                                finish_generation_task(task)
                        else:
                            if task.task_class != 'Cloud':
                                start_generation_task(task)
                            if getattr(task, "simpleai_agent_submission", False):
                                from modules.model_loader import local_models_only
                                with local_models_only():
                                    handler(task)
                            else:
                                handler(task)
                            if task.task_class != 'Cloud':
                                finalize_task(task)
                    except GpuTaskCancelled:
                        raise
                    except ComfyExecutionError as error:
                        _restore_standard_streams_if_closed()
                        task.backend_error = str(error)
                        logger.exception("Comfy execution failed: task_id=%s prompt_id=%s", task.task_id, error.prompt_id)
                        try:
                            # Backend cleanup still belongs to this task's GPU slot.
                            stop_processing(task, 0, "Failed")
                        finally:
                            task.yields.append(['finish', task.results])
                    except Exception as error:
                        _restore_standard_streams_if_closed()
                        if isinstance(error, ComfyMediaUploadError):
                            task.backend_error = error.user_message(getattr(task, "simpleai_lang", None))
                        else:
                            task.backend_error = str(error) or type(error).__name__
                        logger.exception("Generation failed: task_id=%s", task.task_id)
                        if task.task_class != 'Cloud':
                            try:
                                if task.processing:
                                    stop_processing(task, 0, "Failed")
                            finally:
                                task.yields.append(['finish', task.results])
                    else:
                        # Preparing the next task cannot change an already published result.
                        if (task.task_class == 'Fooocus' and not task.simpleai_return_gpu and task.last_stop not in ('stop', 'skip')
                                and not args_manager.args.disable_backend):
                            try:
                                pipeline.prepare_text_encoder(async_call=True)
                            except Exception:
                                logger.exception("Text encoder preparation failed after task completion: task_id=%s", task.task_id)
                    finally:
                        # Finish any in-flight interrupt before another GPU owner can start.
                        with execution_control_lock, processing_lock:
                            executing_task_id = None
                        if task.simpleai_return_gpu and task.task_class == "Fooocus":
                            try:
                                ldm_patched.modules.model_management.unload_and_free_everything()
                            except Exception:
                                logger.exception("Could not return Fooocus GPU memory: task_id=%s", task.task_id)
            except GpuTaskCancelled:
                task.user_cancel_action = task.last_stop
                task.processing = False
                task.yields.append(['finish', task.results])
            finally:
                async_tasks.task_done()
                try:
                    try:
                        p2p_task.gc_p2p_task()
                    finally:
                        with processing_lock:
                            pending_tasks -= 1
                            tracked_tasks.pop(task.task_id, None)
                            worker_processing = None
                        if pid in modules.patch.patch_settings:
                            del modules.patch.patch_settings[pid]
                        release_batch(getattr(task, "simpleai_batch_cancel_event", None))
                finally:
                    _notify_canvas_task_finished(task)
        except Exception as e:
            logger.error(f"Worker loop error: {str(e)}", exc_info=True)
            time.sleep(1)
        if not get_echo_off() and time.time() - last_active > 10:
            logger.info("Worker is alive and waiting...")
            last_active = time.time()
    logger.info("Unexpected exit in worker thread")

def add_task(task):
    global pending_tasks, async_tasks
    with processing_lock:
        cancel_event = getattr(task, "simpleai_batch_cancel_event", None)
        if cancel_event is not None and cancel_event.is_set():
            task.last_stop = task.user_cancel_action = "stop"
        tracked_tasks[task.task_id] = task
        pending_tasks += 1
        async_tasks.put(task)


def get_queue_snapshot():
    with processing_lock:
        with async_tasks.mutex:
            waiting = list(async_tasks.queue)
        positions = {task.task_id: index + 1 for index, task in enumerate(waiting)}
        tasks = {task.task_id: task for task in waiting}
        tasks.update(tracked_tasks)
        tasks.update(cloud_tasks)
        items = []
        for task_id, task in tasks.items():
            running = task_id == worker_processing or task_id in cloud_tasks
            items.append({
                "task_id": task_id, "owner_user_did": str(getattr(task, "user_did", "") or ""),
                "preset_id": str(getattr(task, "task_name", "") or ""),
                "task_class": str(getattr(task, "task_class", "") or ""),
                "state": "running" if running else "queued" if task_id in positions else "dispatching",
                "queue_position": positions.get(task_id),
                "cancel_requested": (getattr(task, "user_cancel_action", None) or
                                     getattr(task, "last_stop", None)) in ("stop", "skip"),
            })
        items.sort(key=lambda item: (item["state"] != "running", item["queue_position"] or 0))
        running_count = sum(item["state"] == "running" for item in items)
        return {
            "items": items,
            "counts": {"queued": len(items) - running_count, "running": running_count,
                       "preparing": 0, "total": len(items)},
            "worker": {"alive": thread.is_alive(),
                       "ready": thread.is_alive() and callable(getattr(worker, "get_service_info", None))},
            "gpu_task_busy": exclusive_task_lock.locked(),
        }


def request_task_cancel(task, action):
    if action not in ("stop", "skip"):
        raise ValueError("Unsupported task cancellation action")
    with processing_lock:
        task.last_stop = action
        task.user_cancel_action = action
        if (executing_task_id != task.task_id or worker_processing != task.task_id
                or not getattr(task, "processing", False)):
            return
        if getattr(task, "task_class", None) == "ImportedWorkflow":
            # Its executor sends a targeted stop and checks backend state
            # before releasing the shared task lock.
            return
    # Serialize interrupts with execution handoff, leaving queue operations available.
    # When both locks are needed, execution_control_lock must be acquired first.
    with execution_control_lock:
        with processing_lock:
            if (executing_task_id != task.task_id or worker_processing != task.task_id
                    or not getattr(task, "processing", False)):
                return
        worker.interrupt_processing(task)


def request_batch_cancel(cancel_event):
    if cancel_event is None:
        return
    with processing_lock:
        tasks = {**tracked_tasks, **cloud_tasks}
        matching = [task for task in tasks.values()
                    if getattr(task, "simpleai_batch_cancel_event", None) is cancel_event]
    for task in matching:
        request_task_cancel(task, "stop")


def release_batch(cancel_event):
    if cancel_event is None or not getattr(cancel_event, "simpleai_batch_closed", False):
        return
    with processing_lock:
        for tasks in (tracked_tasks, cloud_tasks):
            if any(getattr(task, "simpleai_batch_cancel_event", None) is cancel_event
                   for task in tasks.values()):
                return
        from modules import batch_utils
        batch_id = cancel_event.simpleai_batch_id
        if batch_utils.BATCH_EVENTS.get(batch_id) is cancel_event:
            batch_utils.clear_batch(batch_id)


def get_task_size():
    global pending_tasks
    with processing_lock:
        return pending_tasks

def get_processing_id():
    global worker_processing
    with processing_lock:
        return worker_processing


def _notify_canvas_task_finished(task):
    if not getattr(task, "simpleai_canvas_run_id", None):
        return
    try:
        if not any(event[0] == "finish" for event in task.yields):
            return
        from modules.canvas_workbench_runner import _complete_task_run
        _complete_task_run(task)
    except Exception:
        logger.exception("Canvas completion registration failed: task_id=%s", task.task_id)


def start_worker():
    global thread

    if not restart_lock.acquire(blocking=False):
        return False
    try:
        if thread.is_alive():
            return False
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        return True
    finally:
        restart_lock.release()

def _worker_not_ready_stop_processing(async_task, *_args, **_kwargs):
    if async_task is not None:
        async_task.processing = False

def _worker_not_ready_interrupt_processing(*_args, **_kwargs):
    return None

def _worker_not_ready_start_cloud_task(async_task):
    add_task(async_task)

async_tasks = queue.Queue()
worker_processing = None
processing_lock = threading.Lock()
execution_control_lock = threading.Lock()
pending_tasks = 0
tracked_tasks = {}
cloud_tasks = {}
executing_task_id = None
restart_lock = threading.Lock()

thread = threading.Thread(target=worker, daemon=True)
worker.stop_processing = _worker_not_ready_stop_processing
worker.interrupt_processing = _worker_not_ready_interrupt_processing
start_cloud_task = _worker_not_ready_start_cloud_task

