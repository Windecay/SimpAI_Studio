"""Studio's single-clip MAGI-2 workflows, using native Comfy text encoding."""

import json
import logging
import re
from pathlib import Path

REFINER = 'magi2_refiner_int8_convrot.safetensors'
REFINER_LORA = 'magi2_refiner_distill_1step_lora.safetensors'
ORIGINAL_SIZE = 'Original output size'
TRAINED_SIZE = 'Trained size (about 2.1x)'
REFINER_SIZES = (None, ORIGINAL_SIZE, 'Exactly 2x', TRAINED_SIZE)
PROFILES = ('', 'anime_v2', 'realism_v2', 'cartoon_3d', 'anime', 'realism')
_PREVIEW_EDGE = 384  # Negotiated with MAGI2Sampler; one WebP strip contains up to 40 frames.
_log = logging.getLogger(__name__)
INVALID_PROFILE = 'MAGI-2: select an available expert style.'
INVALID_STEPS = 'MAGI-2: style end step must be zero or at least the start step.'
_NO_ENGLISH_TRANSLATION_TASK_CLASSES = frozenset({'HyDiT', 'Wan', 'Qwen', 'Z-image'})


def needs_vlm_translation(task_class, task_method):
    """MAGI-2 uses Qwen3.5 as its text encoder and consumes the user's original language."""
    task_class = str(task_class or '').strip()
    method = str(task_method or '').strip().casefold().removeprefix('scene_')
    return not (
        method.endswith('_cn')
        or method.startswith('magi2_')
        or task_class in _NO_ENGLISH_TRANSLATION_TASK_CLASSES
    )


def _valid_profile_name(name):
    return bool(re.fullmatch(r'[\w-][\w .-]{0,119}', name)) and not name.endswith('.')


def local_profiles(style_roots):
    """Match the node's profile directories and metadata, without importing Comfy or loading tensors."""
    roots = [Path(root) / 'magi2-profiles' for root in style_roots]
    models = Path(__file__).resolve().parents[1] / 'comfy' / 'models'
    roots.extend((models / 'style_models' / 'magi2-profiles', models / 'magi2-profiles'))
    names = set()
    for root in dict.fromkeys(roots):
        try:
            files = list(root.glob('*.safetensors'))
        except OSError:
            continue
        for path in files:
            if path.stem in PROFILES or not _valid_profile_name(path.stem):
                continue
            try:
                with path.open('rb') as stream:
                    length = int.from_bytes(stream.read(8), 'little')
                    if not 2 <= length <= 1_000_000:
                        continue
                    header = json.loads(stream.read(length))
                meta = header.get('__metadata__') if isinstance(header, dict) else None
                if isinstance(meta, dict) and meta.get('format') == 'magi2_experts_profile_v1':
                    names.add(path.stem)
            except (OSError, ValueError, RecursionError):
                continue
    return sorted(names, key=str.casefold)


def _option(params, key, default):
    value = params.get('scene_' + key, params.get(key))
    return default if value is None or value == '' else value


def post_options(params):
    """Resolve shared UI, Canvas and workflow settings without touching model files."""
    size = int(_option(params, 'var_number', 0))
    index = int(_option(params, 'var_number2', 0))
    if not 0 <= size < len(REFINER_SIZES) or not 0 <= index <= len(PROFILES):
        raise ValueError('Invalid MAGI-2 output or style selection.')
    strength = float(_option(params, 'var_number5', 1))
    profile = ''
    if index and strength:
        if index == len(PROFILES):
            profile = str(_option(params, 'additional_prompt', '')).strip().removesuffix('.safetensors')
            if not _valid_profile_name(profile):
                raise ValueError(INVALID_PROFILE)
        else:
            profile = PROFILES[index]
        first = int(_option(params, 'var_number7', 1))
        last = int(_option(params, 'var_number8', 0))
        if last and last < first:
            raise ValueError(INVALID_STEPS)
    return REFINER_SIZES[size], profile


def sampler_name(method, steps):
    if method.endswith('_dmd'):
        return 'euler'
    return 'unipc2_bh2_logsnr' if int(steps) >= 8 else 'unipc2_bh2_shifted'


def _preview_frames(preview):
    """ComfyClient decodes an image packet to HWC. Split only the Studio strip format."""
    import numpy as np

    if not isinstance(preview, np.ndarray) or preview.ndim != 3 or preview.shape[2] != 3:
        return [preview]
    h, w = preview.shape[:2]
    count, remainder = divmod(max(h, w), _PREVIEW_EDGE)
    if min(h, w) > _PREVIEW_EDGE or remainder or not 2 <= count <= 40:
        return [preview]
    return np.split(preview, count, axis=0 if h > w else 1)


def _animated_preview(frames, cache_dir):
    """Pass a file to gr.Image so a second single-image encode cannot flatten the animation."""
    from io import BytesIO
    from PIL import Image
    from gradio.processing_utils import save_bytes_to_cache

    pictures = [Image.fromarray(frame) for frame in frames]
    with BytesIO() as data:
        pictures[0].save(data, 'WEBP', save_all=True, append_images=pictures[1:],
                         duration=125, loop=0, quality=75, method=0)
        data.seek(0)
        with Image.open(data) as animation:
            _log.info('MAGI-2 main preview: received=%d, encoded=%d, size=%s',
                      len(frames), animation.n_frames, animation.size)
        return save_bytes_to_cache(data.getvalue(), 'magi2-preview.webp', cache_dir)


def progress_callback(params, lang, output_index, output_count, preparation, sink, *, preview_cache_dir=None):
    """Translate cumulative Comfy layer ticks into per-video sampling and refinement progress."""
    steps = int(params['steps'])
    sampling_layers = 40 * steps
    refine = bool(post_options(params)[0])
    en = str(lang).lower().startswith('en')
    sample_end = 0.80 if refine else 0.98
    last = 0
    saw_sampler = False
    last_tick = None

    def report(value, total, preview):
        nonlocal last, saw_sampler, last_tick
        value, total = int(value), int(total)
        # The preview packet can repeat the last layer's progress event.
        if preview is None and last_tick == (value, total):
            return
        last_tick = (value, total)
        if refine and total != sampling_layers:
            # A cached sampler emits no ticks, so the Refiner may start at one.
            offset = sampling_layers if saw_sampler else 0
            done, count = max(0, value - offset), max(1, total - offset)
            fraction = sample_end + (0.98 - sample_end) * min(1, done / count)
            title = f'Refiner {done}/{count} layers' if en else f'Refiner 精修 {done}/{count} 层'
        else:
            saw_sampler = True
            step, layer = divmod(max(0, value - 1), 40)
            fraction = sample_end * min(1, value / sampling_layers)
            title = (f'Sampling {step + 1}/{steps}, layer {layer + 1}/40' if en else
                     f'采样 {step + 1}/{steps}，第 {layer + 1}/40 层')
        if fraction >= 0.98:
            title = 'Decoding video' if en else '视频解码中'
        percent = preparation + (100 - preparation) * (output_index - 1 + fraction) / output_count
        last = max(last, min(99, int(percent)))
        suffix = f', video {output_index}/{output_count}' if en else f'，视频 {output_index}/{output_count}'
        message = 'MAGI-2 ' + title + suffix
        if preview is None:
            sink(last, message, None)
            return
        frames = _preview_frames(preview)
        if preview_cache_dir and len(frames) > 1:
            try:
                animation = _animated_preview(frames, preview_cache_dir)
            except Exception:
                _log.exception('MAGI-2: animated preview unavailable; using the frame stream')
            else:
                sink(last, message, animation)
                return
        # Canvas and remote consumers already have their own frame players.
        for frame in frames:
            sink(last, message, frame)

    return report


def configure_workflow(graph, params, method):
    """Attach optional branches after template caching, so disabled models are never validated or loaded."""
    size, profile = post_options(params)
    sampler = graph['12']['inputs']
    if str(params.get('magi2_disable_preview')).lower() in ('true', '1'):
        sampler['preview_step'] = 0
    if sampler.get('preview_step'):
        sampler['studio_preview_edge'] = _PREVIEW_EDGE
    sampler['sampler_name'] = sampler_name(method, params.get('steps') or graph['1']['inputs']['steps'])
    if str(params.get('switch_option3')).lower() in ('true', '1'):
        sampler['attention_backend'] = 'Default'
    if profile:
        graph['magi_style'] = {'class_type': 'MAGI2UseExpertsProfile', 'inputs': {
            'model': sampler['model'], 'profile': profile + '.safetensors',
            'strength': float(_option(params, 'var_number5', 1)),
            'first_step': int(_option(params, 'var_number7', 1)), 'last_step': int(_option(params, 'var_number8', 0)),
        }}
        sampler['model'] = ['magi_style', 0]
    if size:
        decoder = graph['13']['inputs']
        if size == ORIGINAL_SIZE:
            # Match the trained spatial grid before restoring the requested dimensions.
            # The two axes have different ratios (896x512 -> 1920x1088).
            size = TRAINED_SIZE
            output = graph['14']['inputs']
            latent = graph['9']['inputs']
            graph['magi_restore_size'] = {'class_type': 'ImageScale', 'inputs': {
                'image': output['images'], 'upscale_method': 'lanczos', 'crop': 'disabled',
                'width': latent['width'], 'height': latent['height'],
            }}
            output['images'] = ['magi_restore_size', 0]
        graph['magi_refine'] = {'class_type': 'MAGI2Refiner', 'inputs': {
            'samples': decoder['samples'], 'seed': sampler['seed'], 'positive': sampler['positive'],
            'refiner': REFINER, 'one_step_lora': REFINER_LORA, 'size': size,
            'text': 'Same as the Sampler', 'noise': int(_option(params, 'var_number9', 220)),
        }}
        decoder['samples'] = ['magi_refine', 0]
    return graph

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
    task.update_mapping_rule("switch_option4", "SceneInput:SceneInput:switch_option4")
    task.update_mapping_rule("magi2_fps", "MAGI2EmptyLatent:MAGI2EmptyLatent:fps")
    if is_r2v(method):
        for kind, keys in (("video", VIDEO_KEYS), ("audio", AUDIO_KEYS)):
            for i, key in enumerate(keys, 1):
                task.update_mapping_rule(key, f"MAGI2StudioReferences:MAGI2StudioReferences:{kind}_{i}")
