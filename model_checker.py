import os
import re
import sys
import time
import requests
import queue
import platform
import hashlib
import csv
import io
import shutil
import stat
import tempfile
import traceback
import zipfile
from contextlib import redirect_stdout
from tqdm import tqdm
from colorama import init, Fore, Style
import threading
import atexit
import json
import argparse
import importlib.util
from collections import defaultdict
from multiprocessing import current_process


def _load_model_metadata(name):
    # Launcher embedded Python may exclude Studio from sys.path.
    module_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules", name + ".py")
    spec = importlib.util.spec_from_file_location("simpai_" + name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load model file metadata: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vosr2_model_files = _load_model_metadata("vosr2_model_files")
qwen4_unbound = _load_model_metadata("qwen4_unbound")
DEFAULT_DOWNLOAD_PREFIX = "https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/"
HF_DOWNLOAD_PREFIX = "https://huggingface.co/metercai/SimpleSDXL2/resolve/main/"
DOWNLOAD_SOURCE = os.getenv("SIMPLEAI_DOWNLOAD_SOURCE", "modelscope").strip().lower()
if DOWNLOAD_SOURCE not in ("modelscope", "huggingface"):
    DOWNLOAD_SOURCE = "modelscope"
current_source = "ModelScope魔搭国内源" if DOWNLOAD_SOURCE == "modelscope" else "HuggingFace拥抱脸国外源"
CURRENT_DOWNLOAD_SOURCE = DOWNLOAD_SOURCE
CURRENT_DOWNLOAD_PREFIX = DEFAULT_DOWNLOAD_PREFIX if CURRENT_DOWNLOAD_SOURCE == "modelscope" else HF_DOWNLOAD_PREFIX

script_dir = os.path.dirname(os.path.abspath(__file__))
if current_process().name != "MainProcess":
    root_dir = os.path.dirname(os.path.dirname(script_dir))
elif platform.system() == 'Windows':
    root_dir = os.path.dirname(os.path.dirname(script_dir))
else:
    root_dir = script_dir

def ensure_directory_exists(directory):
    """确保目录存在，如果不存在则创建"""
    if not os.path.exists(directory):
        try:
            os.makedirs(directory)
            print_colored(f"√创建目录: {directory}", Fore.GREEN)
        except Exception as e:
            print_colored(f"×创建目录失败: {directory}, 错误: {e}", Fore.RED)
            return False
    return True

def _path_drive_available(path):
    if not path:
        return False
    try:
        normalized = os.path.abspath(path)
    except Exception:
        normalized = str(path)
    drive, _ = os.path.splitdrive(normalized)
    if not drive:
        return True
    return os.path.exists(drive + os.sep)

def ensure_model_root_exists(directory):
    """仅确保模型根目录存在；盘符不存在时静默跳过。"""
    if not directory:
        return False
    if os.path.exists(directory):
        return True
    if not _path_drive_available(directory):
        return False
    try:
        os.makedirs(directory, exist_ok=True)
        return True
    except Exception:
        return False

def _dedupe_keep_order(items):
    seen = set()
    out = []
    for x in items or []:
        if not x:
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out

def _config_paths(config, key, default_value=None):
    value = config.get(key, default_value)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw_paths = value
    else:
        raw_paths = [value]

    paths = []
    for p in raw_paths:
        pp = str(p or "").strip()
        if not pp:
            continue
        paths.append(os.path.abspath(os.path.join(script_dir, pp)) if not os.path.isabs(pp) else pp)
    return paths

download_path_mapping = {}

RESOURCE_BUNDLE_TYPE = "archive"
RESOURCE_CACHE_DIR_NAME = ".simpleai-resource-cache"
RESOURCE_DOWNLOADLIST_FILE = "resource_downloadlist.json"
RESOURCE_PROGRESS_EVENT_PREFIX = "__SIMPLEAI_RESOURCE_PROGRESS__"
RESOURCE_RENAME_RETRIES = 8
RESOURCE_RENAME_RETRY_DELAY = 0.75
RESOURCE_CLEANUP_RETRIES = 4
simplemodels_root = ""

MODEL_SCAN_CATEGORIES = [
    'checkpoints', 'loras', 'controlnet', 'embeddings', 'diffusion_models',
    'configs', 'vae_approx', 'vae', 'upscale_models', 'inpaint', 'grounding-dino', 'ipadapter',
    'clip', 'clip_vision', 'llms', 'LLM', 'unet', 'diffusers', 'model_patches',
    'text_encoders', 'audio_encoders', 'background_removal', 'frame_interpolation',
    'geometry_estimation', 'optical_flow', 'safety_checker',
    'layer_model', 'pulid', 'insightface', 'prompt_expansion', 'fooocus_expansion',
    'gemma3', 'jina_clip', 'rembg', 'birefnet', 'sam3', 'sam3dbody', 'sharp', 'sams', 'qwen-tts',
    'latent_upscale_models', 'hunyuan_foley', 'liveportrait', 'gligen', 'ASR',
    'hypernetworks', 'photomaker', 'vosr2',
]

MODEL_ROOT_CATEGORY_FOLDERS = {
    "checkpoints": ("diffusion_models", "checkpoints"),
    "diffusion_models": ("unet", "diffusion_models", "checkpoints"),
    "unet": ("unet", "diffusion_models", "checkpoints"),
    "clip": ("text_encoders", "clip"),
    "text_encoders": ("text_encoders", "clip"),
    "clip_vision": ("clip_vision", "ipadapter"),
    "ipadapter": ("ipadapter", "controlnet"),
    "background_removal": ("background_removal",),
    "grounding-dino": ("grounding-dino",),
    "detection": ("detection",),
    "geometry_estimation": ("geometry_estimation",),
    "lsnet": ("lsnet",),
    "optical_flow": ("optical_flow",),
    "ultralytics": ("ultralytics",),
    "liveportrait": ("liveportrait",),
    "bbox": ("ultralytics/bbox",),
    "segm": ("ultralytics/segm",),
    "kaloscope": ("lsnet/kaloscope", "kaloscope"),
    "LLM": ("LLM", "llm"),
    "llms": ("llms", "LLM", "llm"),
    "SEEDVR2": ("SEEDVR2",),
    "seedvr2": ("SEEDVR2",),
    "qwen-tts": ("qwen-tts",),
    "ASR": ("ASR",),
}

LEGACY_CATEGORY_SEARCH_PATHS = {
    "sams": ("inpaint",),
    "grounding-dino": ("inpaint",),
    "ipadapter": ("controlnet",),
}

def _model_root_category_dirs(path_type):
    folders = MODEL_ROOT_CATEGORY_FOLDERS.get(path_type, (path_type,))
    return [os.path.join(simplemodels_root, folder) for folder in folders]

def _root_from_category_path(path, folder):
    if not path or not folder:
        return None
    path_norm = os.path.normpath(os.path.abspath(str(path)))
    folder_norm = os.path.normpath(str(folder))
    path_parts = [p for p in path_norm.split(os.sep) if p]
    folder_parts = [p for p in folder_norm.split(os.sep) if p]
    if len(path_parts) < len(folder_parts):
        return None
    path_tail = [os.path.normcase(p) for p in path_parts[-len(folder_parts):]]
    folder_tail = [os.path.normcase(p) for p in folder_parts]
    if path_tail != folder_tail:
        return None
    root = path_norm
    for _ in folder_parts:
        root = os.path.dirname(root)
    return root or None

def _infer_extra_model_roots_from_path_mapping(path_mapping):
    root_categories = {}
    for category, paths in (path_mapping or {}).items():
        folders = MODEL_ROOT_CATEGORY_FOLDERS.get(category, (category,))
        for raw_path in paths or []:
            for folder in folders:
                root = _root_from_category_path(raw_path, folder)
                if not root:
                    continue
                key = os.path.normcase(os.path.normpath(root))
                root_categories.setdefault(key, {"root": root, "categories": set()})["categories"].add(category)
    return [
        item["root"]
        for item in root_categories.values()
        if len(item["categories"]) >= 2
    ]

def _extra_model_root_category_dirs(path_type, path_mapping):
    folders = MODEL_ROOT_CATEGORY_FOLDERS.get(path_type, (path_type,))
    paths = []
    for root in _infer_extra_model_roots_from_path_mapping(path_mapping):
        paths.extend(os.path.join(root, folder) for folder in folders)
    return paths

def _config_path_candidates():
    candidates = []
    for env_name in ("simpleai_userhome", "SIMPLEAI_USERHOME"):
        env_userhome = os.getenv(env_name)
        if env_userhome:
            base = os.path.abspath(os.path.join(script_dir, env_userhome)) if not os.path.isabs(env_userhome) else env_userhome
            candidates.append(os.path.join(base, "config.txt"))

    candidates.extend([
        os.path.normpath(os.path.join(root_dir, "users", "config.txt")),
        os.path.normpath(os.path.join(script_dir, "users", "config.txt")),
        os.path.abspath(os.path.join(script_dir, "..", "..", "users", "config.txt")),
        os.path.abspath(os.path.join(os.getcwd(), "..", "..", "users", "config.txt")),
        os.path.abspath(os.path.join(os.getcwd(), "users", "config.txt")),
    ])

    out = []
    seen = set()
    for path in candidates:
        key = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out

def _find_config_path():
    for candidate in _config_path_candidates():
        if os.path.isfile(candidate):
            return candidate
    return None

def load_model_paths():
    global simplemodels_root, download_path_mapping

    config_path = _find_config_path()
    path_mapping = {}

    try:
        if config_path is None:
            raise FileNotFoundError("SimpAI config.txt not found")
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        models_root = config.get("path_models_root", None)
        if models_root:
            simplemodels_root = os.path.abspath(os.path.join(script_dir, models_root)) if not os.path.isabs(models_root) else models_root
        else:
            simplemodels_root = os.path.normpath(os.path.join(root_dir, "SimpleModels"))
        path_mapping = {
            "checkpoints": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in config.get("path_checkpoints", [])],
            "loras": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                    for p in config.get("path_loras", [])],
            "controlnet": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in config.get("path_controlnet", [])],
            "embeddings": [os.path.abspath(os.path.join(script_dir, p))
                        for p in ([config.get("path_embeddings")] if isinstance(config.get("path_embeddings"), str)
                                else config.get("path_embeddings", []))],
            "vae_approx": [os.path.abspath(os.path.join(script_dir, p))
                        for p in ([config.get("path_vae_approx")] if isinstance(config.get("path_vae_approx"), str)
                                else config.get("path_vae_approx", []))],
            "vae": [os.path.abspath(os.path.join(script_dir, p))
                    for p in ([config.get("path_vae")] if isinstance(config.get("path_vae"), str)
                            else config.get("path_vae", []))],
            "upscale_models": [os.path.abspath(os.path.join(script_dir, p))
                        for p in ([config.get("path_upscale_models")] if isinstance(config.get("path_upscale_models"), str)
                            else config.get("path_upscale_models", []))],
            "inpaint": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in config.get("path_inpaint", [])],
            "clip": [os.path.abspath(os.path.join(script_dir, p))
                        for p in ([config.get("path_clip")] if isinstance(config.get("path_clip"), str)
                            else config.get("path_clip", []))],
            "clip_vision": [os.path.abspath(os.path.join(script_dir, p))
                        for p in ([config.get("path_clip_vision")] if isinstance(config.get("path_clip_vision"), str)
                            else config.get("path_clip_vision", []))],
            "fooocus_expansion": [os.path.abspath(os.path.join(script_dir, config.get("path_fooocus_expansion", "")))],
            "llms": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_llms", [os.path.join(simplemodels_root, "llms")])
                                if isinstance(config.get("path_llms"), list)
                                else [config.get("path_llms") or os.path.join(simplemodels_root, "llms")])],
            "LLM": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in _dedupe_keep_order(
                            (config.get("path_LLM", [])
                                if isinstance(config.get("path_LLM"), list)
                                else [config.get("path_LLM")] if config.get("path_LLM") else [])
                            + (config.get("path_llm", [])
                                if isinstance(config.get("path_llm"), list)
                                else [config.get("path_llm")] if config.get("path_llm") else [])
                            + [os.path.join(simplemodels_root, "LLM")]
                        )],
            "safety_checker": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_safety_checker", [])
                            if isinstance(config.get("path_safety_checker"), list)
                            else [config.get("path_safety_checker", "")])],
            "unet": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_unet", [])
                            if isinstance(config.get("path_unet"), list)
                            else [config.get("path_unet", "")])],
            "rembg": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_rembg", [])
                            if isinstance(config.get("path_rembg"), list)
                            else [config.get("path_rembg", "")])],
            "birefnet": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_birefnet", [os.path.join(simplemodels_root, "birefnet")])
                            if isinstance(config.get("path_birefnet"), list)
                            else [config.get("path_birefnet") or os.path.join(simplemodels_root, "birefnet")])],
            "layer_model": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_layer_model", [])
                                if isinstance(config.get("path_layer_model"), list)
                                else [config.get("path_layer_model", "")])],
            "diffusers": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in config.get("path_diffusers", [])],
            "ipadapter": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_ipadapter", [])
                            if isinstance(config.get("path_ipadapter"), list)
                            else [config.get("path_ipadapter", "")])],
            "pulid": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_pulid", [])
                        if isinstance(config.get("path_pulid"), list)
                        else [config.get("path_pulid", "")])],
            "insightface": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_insightface", [])
                                if isinstance(config.get("path_insightface"), list)
                                else [config.get("path_insightface", "")])],
            "style_models": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_style_models", [])
                                if isinstance(config.get("path_style_models"), list)
                                else [config.get("path_style_models", "")])],
            "configs": _config_paths(config, "path_configs", os.path.join(simplemodels_root, "configs")),
            "gligen": _config_paths(config, "path_gligen", os.path.join(simplemodels_root, "gligen")),
            "hypernetworks": _config_paths(config, "path_hypernetworks", os.path.join(simplemodels_root, "hypernetworks")),
            "photomaker": _config_paths(config, "path_photomaker", os.path.join(simplemodels_root, "photomaker")),
            "prompt_expansion": [os.path.abspath(os.path.join(simplemodels_root, "prompt_expansion"))],
            "model_patches": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_model_patches", [os.path.join(simplemodels_root, "model_patches")])
                                if isinstance(config.get("path_model_patches"), list)
                                else [config.get("path_model_patches") or os.path.join(simplemodels_root, "model_patches")])],
            "audio_encoders": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_audio_encoders", [os.path.join(simplemodels_root, "audio_encoders")])
                                    if isinstance(config.get("path_audio_encoders"), list)
                                    else [config.get("path_audio_encoders") or os.path.join(simplemodels_root, "audio_encoders")])],
            "background_removal": _config_paths(config, "path_background_removal", os.path.join(simplemodels_root, "background_removal")),
            "frame_interpolation": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_frame_interpolation", [os.path.join(simplemodels_root, "frame_interpolation")])
                                    if isinstance(config.get("path_frame_interpolation"), list)
                                    else [config.get("path_frame_interpolation") or os.path.join(simplemodels_root, "frame_interpolation")])],
            "geometry_estimation": _config_paths(config, "path_geometry_estimation", os.path.join(simplemodels_root, "geometry_estimation")),
            "optical_flow": _config_paths(config, "path_optical_flow", os.path.join(simplemodels_root, "optical_flow")),
            "grounding-dino": _config_paths(config, "path_grounding_dino", os.path.join(simplemodels_root, "grounding-dino")),
            "text_encoders": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_text_encoders", [os.path.join(simplemodels_root, "text_encoders")])
                                if isinstance(config.get("path_text_encoders"), list)
                                else [config.get("path_text_encoders") or os.path.join(simplemodels_root, "text_encoders")])],
            "lsnet": _config_paths(config, "path_lsnet", os.path.join(simplemodels_root, "lsnet")),
            "kaloscope": _config_paths(config, "path_kaloscope", os.path.join(simplemodels_root, "lsnet", "kaloscope")),
            "detection": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_detection", [os.path.join(simplemodels_root, "detection")])
                                if isinstance(config.get("path_detection"), list)
                                else [config.get("path_detection") or os.path.join(simplemodels_root, "detection")])],
            "diffusion_models": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_diffusion_models", [os.path.join(simplemodels_root, "diffusion_models")])
                                if isinstance(config.get("path_diffusion_models"), list)
                                else [config.get("path_diffusion_models") or os.path.join(simplemodels_root, "diffusion_models")])],
            "ultralytics": _config_paths(config, "path_ultralytics", os.path.join(simplemodels_root, "ultralytics")),
            "liveportrait": _config_paths(config, "path_liveportrait", os.path.join(simplemodels_root, "liveportrait")),
            "bbox": _config_paths(config, "path_bbox", os.path.join(simplemodels_root, "ultralytics", "bbox")),
            "segm": _config_paths(config, "path_segm", os.path.join(simplemodels_root, "ultralytics", "segm")),
            "SDPose_OOD": [os.path.join(simplemodels_root, "SDPose_OOD")],
            "yolo": [os.path.join(simplemodels_root, "yolo")],
            "jina_clip": [os.path.join(simplemodels_root, "jina_clip")],
            "gemma3": [os.path.join(simplemodels_root, "gemma3")],
            "nlf": [os.path.join(simplemodels_root, "nlf")],
            "SEEDVR2": _config_paths(config, "path_SEEDVR2", os.path.join(simplemodels_root, "SEEDVR2")),
            "vosr2": _config_paths(config, "path_vosr2", os.path.join(simplemodels_root, "vosr2")),
            "sam3": _config_paths(config, "path_sam3", os.path.join(simplemodels_root, "sam3")),
            "sam3dbody": _config_paths(config, "path_sam3dbody", os.path.join(simplemodels_root, "sam3dbody")),
            "sharp": [os.path.abspath(os.path.join(script_dir, p)) if not os.path.isabs(p) else p
                        for p in (config.get("path_sharp", [os.path.join(simplemodels_root, "sharp")])
                            if isinstance(config.get("path_sharp"), list)
                            else [config.get("path_sharp") or os.path.join(simplemodels_root, "sharp")])],
            "sams": _config_paths(config, "path_sams", os.path.join(simplemodels_root, "sams")),
            "qwen-tts": _config_paths(config, "path_qwen_tts", os.path.join(simplemodels_root, "qwen-tts")),
            "ASR": _config_paths(config, "path_asr", os.path.join(simplemodels_root, "ASR")),
            "latent_upscale_models": _config_paths(config, "path_latent_upscale_models", os.path.join(simplemodels_root, "latent_upscale_models")),
            "hunyuan_foley": _config_paths(config, "path_hunyuan_foley", os.path.join(simplemodels_root, "hunyuan_foley")),
        }

    except Exception as e:
        print(f"{Fore.YELLOW}△配置文件加载失败: {e}，使用默认路径{Style.RESET_ALL}", file=sys.stderr)
        # 设置默认的simplemodels_root
        simplemodels_root = os.path.normpath(os.path.join(root_dir, "SimpleModels"))
        path_mapping = {
            "checkpoints": [os.path.join(simplemodels_root, "checkpoints")],
            "loras": [os.path.join(simplemodels_root, "loras")],
            "controlnet": [os.path.join(simplemodels_root, "controlnet")],
            "embeddings": [os.path.join(simplemodels_root, "embeddings")],
            "vae_approx": [os.path.join(simplemodels_root, "vae_approx")],
            "vae": [os.path.join(simplemodels_root, "vae")],
            "upscale_models": [os.path.join(simplemodels_root, "upscale_models")],
            "inpaint": [os.path.join(simplemodels_root, "inpaint")],
            "clip": [os.path.join(simplemodels_root, "clip")],
            "clip_vision": [os.path.join(simplemodels_root, "clip_vision")],
            "fooocus_expansion": [os.path.join(simplemodels_root, "prompt_expansion", "fooocus_expansion")],
            "llms": [os.path.join(simplemodels_root, "llms")],
            "LLM": [os.path.join(simplemodels_root, "LLM")],
            "safety_checker": [os.path.join(simplemodels_root, "safety_checker")],
            "unet": [os.path.join(simplemodels_root, "unet")],
            "rembg": [os.path.join(simplemodels_root, "rembg")],
            "birefnet": [os.path.join(simplemodels_root, "birefnet")],
            "layer_model": [os.path.join(simplemodels_root, "layer_model")],
            "diffusers": [os.path.join(simplemodels_root, "diffusers")],
            "ipadapter": [os.path.join(simplemodels_root, "ipadapter")],
            "pulid": [os.path.join(simplemodels_root, "pulid")],
            "insightface": [os.path.join(simplemodels_root, "insightface")],
            "style_models": [os.path.join(simplemodels_root, "style_models")],
            "configs": [os.path.normpath(os.path.join(simplemodels_root, "configs"))],
            "gligen": [os.path.join(simplemodels_root, "gligen")],
            "hypernetworks": [os.path.join(simplemodels_root, "hypernetworks")],
            "photomaker": [os.path.join(simplemodels_root, "photomaker")],
            "prompt_expansion": [os.path.normpath(os.path.join(simplemodels_root, "prompt_expansion"))],
            "model_patches": [os.path.join(simplemodels_root, "model_patches")],
            "audio_encoders": [os.path.join(simplemodels_root, "audio_encoders")],
            "background_removal": [os.path.join(simplemodels_root, "background_removal")],
            "frame_interpolation": [os.path.join(simplemodels_root, "frame_interpolation")],
            "geometry_estimation": [os.path.join(simplemodels_root, "geometry_estimation")],
            "optical_flow": [os.path.join(simplemodels_root, "optical_flow")],
            "grounding-dino": [os.path.join(simplemodels_root, "grounding-dino")],
            "text_encoders": [os.path.join(simplemodels_root, "text_encoders")],
            "lsnet": [os.path.join(simplemodels_root, "lsnet")],
            "kaloscope": [os.path.join(simplemodels_root, "lsnet", "kaloscope")],
            "detection": [os.path.join(simplemodels_root, "detection")],
            "diffusion_models": [os.path.join(simplemodels_root, "diffusion_models")],
            "ultralytics": [os.path.join(simplemodels_root, "ultralytics")],
            "liveportrait": [os.path.join(simplemodels_root, "liveportrait")],
            "bbox": [os.path.join(simplemodels_root, "ultralytics", "bbox")],
            "segm": [os.path.join(simplemodels_root, "ultralytics", "segm")],
            "SDPose_OOD": [os.path.join(simplemodels_root, "SDPose_OOD")],
            "yolo": [os.path.join(simplemodels_root, "yolo")],
            "jina_clip": [os.path.join(simplemodels_root, "jina_clip")],
            "gemma3": [os.path.join(simplemodels_root, "gemma3")],
            "nlf": [os.path.join(simplemodels_root, "nlf")],
            "SEEDVR2": [os.path.join(simplemodels_root, "SEEDVR2")],
            "vosr2": [os.path.join(simplemodels_root, "vosr2")],
            "sam3": [os.path.join(simplemodels_root, "sam3")],
            "sam3dbody": [os.path.join(simplemodels_root, "sam3dbody")],
            "sharp": [os.path.join(simplemodels_root, "sharp")],
            "sams": [os.path.join(simplemodels_root, "sams")],
            "qwen-tts": [os.path.join(simplemodels_root, "qwen-tts")],
            "ASR": [os.path.join(simplemodels_root, "ASR")],
            "latent_upscale_models": [os.path.join(simplemodels_root, "latent_upscale_models")],
            "hunyuan_foley": [os.path.join(simplemodels_root, "hunyuan_foley")],
        }

    download_path_mapping = {
        key: list(value or [])
        for key, value in path_mapping.items()
    }

    for key in list(path_mapping):
        path_mapping[key] = _dedupe_keep_order(
            _model_root_category_dirs(key)
            + _extra_model_root_category_dirs(key, path_mapping)
            + path_mapping.get(key, [])
        )

    for key in path_mapping:
        normalized_paths = []
        seen = set()
        for p in path_mapping[key]:
            pp = str(p or "").strip()
            if not pp:
                continue
            pp = os.path.abspath(pp) if not os.path.isabs(pp) else pp
            norm_key = os.path.normcase(os.path.normpath(pp))
            if norm_key in seen:
                continue
            seen.add(norm_key)
            normalized_paths.append(pp)
        path_mapping[key] = normalized_paths

    for key in download_path_mapping:
        normalized_paths = []
        seen = set()
        for p in download_path_mapping[key]:
            pp = str(p or "").strip()
            if not pp:
                continue
            pp = os.path.abspath(pp) if not os.path.isabs(pp) else pp
            norm_key = os.path.normcase(os.path.normpath(pp))
            if norm_key in seen:
                continue
            seen.add(norm_key)
            normalized_paths.append(pp)
        download_path_mapping[key] = normalized_paths

    ensure_model_root_exists(simplemodels_root)

    return path_mapping

def _get_download_base_dirs(path_type, path_mapping):
    # Download targets must follow the declared package category exactly.
    base_dirs = download_path_mapping.get(path_type, []) or []
    if base_dirs:
        return base_dirs
    return path_mapping.get(path_type, []) or [os.path.join(simplemodels_root, path_type)]

def _get_search_dirs(path_mapping, path_type):
    if not path_mapping or not path_type:
        return []

    base = path_mapping.get(path_type, []) or []
    legacy_dirs = []
    for legacy_type in LEGACY_CATEGORY_SEARCH_PATHS.get(path_type, ()):
        legacy_dirs.extend(path_mapping.get(legacy_type, []) or [])
    if legacy_dirs:
        base = _dedupe_keep_order(base + legacy_dirs)

    if path_type == "checkpoints":
        diffusion_models_dirs = path_mapping.get("diffusion_models", []) or []
        return _dedupe_keep_order(diffusion_models_dirs + base)
    if path_type in ("unet", "diffusion_models"):
        checkpoints_dirs = path_mapping.get("checkpoints", []) or []
        diffusion_models_dirs = path_mapping.get("diffusion_models", []) or []
        unet_dirs = path_mapping.get("unet", []) or []
        return _dedupe_keep_order(unet_dirs + diffusion_models_dirs + checkpoints_dirs)
    if path_type in ("clip", "text_encoders"):
        text_encoders_dirs = path_mapping.get("text_encoders", []) or []
        clip_dirs = path_mapping.get("clip", []) or []
        return _dedupe_keep_order(text_encoders_dirs + clip_dirs)
    if path_type == "clip_vision":
        clip_vision_dirs = path_mapping.get("clip_vision", []) or []
        ipadapter_dirs = path_mapping.get("ipadapter", []) or []
        return _dedupe_keep_order(clip_vision_dirs + ipadapter_dirs)
    if path_type == "ipadapter":
        ipadapter_dirs = path_mapping.get("ipadapter", []) or []
        controlnet_dirs = path_mapping.get("controlnet", []) or []
        return _dedupe_keep_order(ipadapter_dirs + controlnet_dirs)
    return base

def cleanup():
    if os.path.exists("downloadlist.txt"):
        os.remove("downloadlist.txt")
        print("已删除 'downloadlist.txt' 文件。", file=sys.stderr)
    if os.path.exists("缺失模型下载链接.txt"):
        os.remove("缺失模型下载链接.txt")
        print("已删除 '缺失模型下载链接.txt' 文件。", file=sys.stderr)
atexit.register(cleanup)

init(autoreset=True, strip=False, convert=False)

LAUNCHER_MODE = os.getenv("SIMPLEAI_LAUNCHER", "0") == "1"


def _version_tuple(value):
    text = str(value or "").strip()
    if text[:1].lower() == "v":
        text = text[1:].strip()
    if not re.fullmatch(r"\d+(?:\.\d+)*", text):
        return None
    return tuple(int(part) for part in text.split("."))


def _required_launcher_version(item):
    if not isinstance(item, dict):
        return ""
    return str(item.get("min_launcher_version") or "").strip()


def _launcher_supports_requirement(required_version):
    if not LAUNCHER_MODE:
        return True
    required = _version_tuple(required_version)
    if required is None:
        return True
    current = _version_tuple(os.getenv("SIMPLEAI_LAUNCHER_VERSION"))
    return current is not None and current >= required


def _package_supported_by_launcher(package_info):
    return _launcher_supports_requirement(_required_launcher_version(package_info))


def _resource_bundle_supported_by_launcher(bundle):
    return _launcher_supports_requirement(_required_launcher_version(bundle))


def _print_launcher_upgrade_required(item):
    required_version = _required_launcher_version(item) or "4.0.8"
    current_version = str(os.getenv("SIMPLEAI_LAUNCHER_VERSION") or "未提供").strip()
    name = str(
        (item or {}).get("name")
        or (item or {}).get("file_name")
        or (item or {}).get("id")
        or "该资源"
    )
    print(
        f"{Fore.YELLOW}△ 当前启动器版本为 {current_version}，{name} 需要启动器 {required_version} 或更高版本。请先升级启动器后再操作。{Style.RESET_ALL}"
    )


def filter_packages_by_launcher_version(packages, report_unsupported=False):
    filtered = {}
    for package_key, package_info in (packages or {}).items():
        if _package_supported_by_launcher(package_info):
            filtered[package_key] = package_info
        elif report_unsupported:
            _print_launcher_upgrade_required(package_info)
    return filtered


def _filter_requested_package_ids(package_ids, packages):
    supported_ids = []
    for package_id in package_ids or []:
        package_info = next(
            (info for info in (packages or {}).values() if info.get("id") == package_id),
            None,
        )
        if package_info is None or _package_supported_by_launcher(package_info):
            supported_ids.append(package_id)
        else:
            _print_launcher_upgrade_required(package_info)
    return supported_ids

class DownloadStatus:
    def __init__(self, filename, total_size):
        self.filename = filename
        self.total_size = total_size
        self.progress_bar = tqdm(
            total=total_size,
            unit='iB',
            unit_scale=True,
            desc=filename,
            position=0,
            leave=False,         # 完成后保留进度条（显示100%）
            dynamic_ncols=True,  # 动态列宽
            file=sys.stdout,     # 输出到 stdout
            miniters=1,          # 每次迭代都更新
            mininterval=0.05,    # 缩短更新间隔到 0.05 秒
            disable=False,       # 明确不禁用
            ncols=100            # 固定列宽
        )

def print_colored(text, color=Fore.WHITE):
    print(f"{color}{text}{Style.RESET_ALL}")

def check_python_embedded():
    python_exe = sys.executable
    print(f"Python解析器路径: {python_exe}")

    if platform.system() =='Windows' and "python_embeded" not in python_exe.lower():
        print_colored("×当前 Python 解释器不在 python_embeded 目录中，请检查运行环境", Fore.RED)
        print("按任意键继续。", flush=True)
        input()
        sys.exit(1)

def check_script_file():
    script_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "SimpAI_Studio", "entry_with_update.py")

    if os.path.exists(script_file):
        print_colored("√找到主程序目录", Fore.GREEN)
    else:
        print_colored("×未找到主程序目录，请检查脚本位置", Fore.RED)
        print("按任意键继续。", flush=True)
        input()
        sys.exit(1)

    base_dir = os.path.dirname(os.path.dirname(script_file))
    directory_level = len(base_dir.split(os.sep))

    if directory_level <= 2:
        print_colored("×主程序目录层级不足，可能会导致脚本结果有误。请按照安装视频指引先建立SimpleAI主文件夹", Fore.RED)
    else: 
        print_colored("√主程序目录层级验证通过", Fore.GREEN)

    paths_to_check = [
        ("当前脚本路径", os.path.abspath(__file__)),
        ("主程序目录", base_dir),
        ("入口文件路径", script_file)
    ]

    has_space = False
    for desc, path in paths_to_check:
        if ' ' in path:
            print_colored(f"!警告：{desc}包含空格 -> {path}", Fore.YELLOW)
            has_space = True

    if has_space:
        print_colored("!路径包含空格可能导致程序异常，建议将SimpleAI安装到无空格路径（如D:\\SimpleAI）", Fore.YELLOW)
        time.sleep(10)

def get_total_virtual_memory():
    try:
        import psutil
        virtual_mem = psutil.virtual_memory().total
        swap_mem = psutil.swap_memory().total
        total_virtual_memory = virtual_mem + swap_mem
        return total_virtual_memory
    except ImportError:
        print_colored("无法导入 psutil 模块，跳过内存检查", Fore.YELLOW)
        return None
    except Exception as e:
        print_colored(f"无法获取系统虚拟内存，可能是性能计数器未开启或其他问题。\n错误详情: {e}", Fore.YELLOW)
        print_colored("请参考https://learn.microsoft.com/zh-cn/troubleshoot/windows-server/performance/rebuild-performance-counter-library-values重新启用系统性能计数器，或忽略此警告继续。", Fore.YELLOW)
        return None

def check_virtual_memory(total_virtual):
    if total_virtual is None:
        print_colored("跳过虚拟内存检查。", Fore.YELLOW)
        return
    total_gb = total_virtual / (1024 ** 3)
    if total_gb < 40:
        print_colored("警告：系统虚拟内存小于40GB，会禁用部分预置包，请参考安装视频教程设置系统虚拟内存。", Fore.YELLOW)
    else:
        print_colored("√系统虚拟内存充足", Fore.GREEN)
    print(f"系统总虚拟内存: {total_gb:.2f} GB")

def find_simplemodels_dir(start_path):
    current_dir = start_path
    while current_dir != os.path.dirname(current_dir):
        simplemodels_path = os.path.join(current_dir, "SimpleModels")
        if os.path.isdir(simplemodels_path):
            return simplemodels_path
        current_dir = os.path.dirname(current_dir)
    return None

def find_users_dir(start_path):
    current_dir = start_path
    candidate = None
    while current_dir != os.path.dirname(current_dir):
        users_path = os.path.join(current_dir, "users")
        if os.path.isdir(users_path):
            config_path = os.path.join(users_path, "config.txt")
            if os.path.isfile(config_path):
                return users_path
            if candidate is None:
                candidate = users_path
        current_dir = os.path.dirname(current_dir)
    return candidate

def normalize_path(path):
    path_mapping = load_model_paths()

    path_parts = path.split('/')
    if len(path_parts) < 2:
        return os.path.abspath(path)

    path_type = path_parts[0]
    filename = '/'.join(path_parts[1:])

    sorted_dirs = sorted(
        path_mapping.get(path_type, []),
        key=lambda x: (
            0 if "SimpleModels" in x else
            1 if any(part == "models" for part in x.split(os.sep)) else
            2,
            x
        )
    )

    for base_dir in sorted_dirs:
        full_path = os.path.join(base_dir, filename)
        return os.path.abspath(full_path)

def typewriter_effect(text, delay=0.01):
    for char in text:
        print(char, end='', flush=True)
        time.sleep(delay)

    print()
def print_instructions():
    print()
    print(f"{Fore.GREEN}★★★★★{Style.RESET_ALL}安装视频教程{Fore.YELLOW}https://www.bilibili.com/video/BV1ddkdYcEWg/{Style.RESET_ALL}{Fore.GREEN}★★★★★{Style.RESET_ALL}{Fore.GREEN}★{Style.RESET_ALL}")
    time.sleep(0.1)
    print()
    print(f"{Fore.GREEN}★{Style.RESET_ALL}攻略地址飞书文档:{Fore.YELLOW}https://acnmokx5gwds.feishu.cn/wiki/QK3LwOp2oiRRaTkFRhYcO4LonGe{Style.RESET_ALL}文章无权限即为未编辑完毕。{Fore.GREEN}★{Style.RESET_ALL}")
    time.sleep(0.1)
    print(f"{Fore.GREEN}★{Style.RESET_ALL}稳速生图指南:Nvidia显卡驱动选择最新版驱动,驱动类型最好为Studio。{Fore.GREEN}★{Style.RESET_ALL}")
    time.sleep(0.1)
    print(f"{Fore.GREEN}★{Style.RESET_ALL}在遇到生图速度断崖式下降或者爆显存OutOfMemory时,提高{Fore.GREEN}预留显存功能{Style.RESET_ALL}的数值至（1~2）{Fore.GREEN}★{Style.RESET_ALL}")
    time.sleep(0.1)
    print(f"{Fore.GREEN}★{Style.RESET_ALL}打开默认浏览器设置，关闭GPU加速、或图形加速的选项。{Fore.GREEN}★{Style.RESET_ALL}大内存(64+)与固态硬盘存放模型有助于减少模型加载时间。{Fore.GREEN}★{Style.RESET_ALL}")
    time.sleep(0.1)
    print(f"{Fore.GREEN}★{Style.RESET_ALL}疑难杂症进QQ群求助：1005085136{Fore.GREEN}★{Style.RESET_ALL}脚本：✿   冰華 |版本:26.09.13{Fore.GREEN}★{Style.RESET_ALL}")
    print()
    time.sleep(0.1)

def get_unique_filename(file_path, extension=".corrupted"):
    base = file_path + extension
    counter = 1
    while os.path.exists(base):
        base = f"{file_path}{extension}_{counter}"
        counter += 1
    return base

def _normalize_relpath_for_match(path):
    return str(path).replace("\\", "/").lstrip("/").lower()

def _split_obsolete_specs(obsolete_models):
    basenames = set()
    relpaths = set()
    for spec in obsolete_models:
        s = _normalize_relpath_for_match(spec).strip()
        if not s:
            continue
        if "/" in s:
            relpaths.add(s)
        else:
            basenames.add(s)
    return basenames, relpaths

def _is_under_dir(path, parent_dir):
    try:
        parent = os.path.normcase(os.path.normpath(parent_dir))
        p = os.path.normcase(os.path.normpath(path))
        return os.path.commonpath([parent, p]) == parent
    except Exception:
        return False

def _matches_obsolete(full_path, filename, obsolete_basenames, obsolete_relpaths, simplemodels_root):
    if filename.lower() in obsolete_basenames:
        return True
    if not obsolete_relpaths or not simplemodels_root:
        return False
    if not _is_under_dir(full_path, simplemodels_root):
        return False
    try:
        rel = os.path.relpath(full_path, simplemodels_root)
    except Exception:
        return False
    rel = _normalize_relpath_for_match(rel)
    if rel in obsolete_relpaths:
        return True
    return any(rel.startswith(spec.rstrip("/") + "/") for spec in obsolete_relpaths)

HF_URL_OVERRIDES = {}

def split_path_and_url(path_with_url):
    if not isinstance(path_with_url, str):
        return str(path_with_url), None
    https_pos = path_with_url.find("https://")
    http_pos = path_with_url.find("http://")
    if https_pos == -1 and http_pos == -1:
        return path_with_url, None
    if https_pos == -1:
        url_pos = http_pos
    elif http_pos == -1:
        url_pos = https_pos
    else:
        url_pos = min(https_pos, http_pos)
    return path_with_url[:url_pos].rstrip('/'), path_with_url[url_pos:]

def parse_package_file_entry(file_entry):
    if isinstance(file_entry, tuple) and len(file_entry) >= 2:
        raw_path = file_entry[0]
        size = int(file_entry[1])
        local_part, url = split_path_and_url(raw_path)

        if url:
            local_part = local_part.strip('/')
            parts = local_part.split('/') if local_part else []
            path_type = parts[0] if parts else "default"
            rel_dir = '/'.join(parts[1:]).strip('/')
            file_name = os.path.basename(url)
            relative_path = f"{rel_dir}/{file_name}".strip('/') if rel_dir else file_name
            modelscope_url = url
        else:
            local_part = str(raw_path).strip('/')
            parts = local_part.split('/') if local_part else []
            path_type = parts[0] if parts else "default"
            relative_path = '/'.join(parts[1:]).strip('/')
            if not relative_path:
                relative_path = os.path.basename(local_part)
            modelscope_url = f"{DEFAULT_DOWNLOAD_PREFIX}SimpleModels/{local_part}" if DEFAULT_DOWNLOAD_PREFIX else None

        expected_path = f"{path_type}/{relative_path}".strip('/')
        hf_url = HF_URL_OVERRIDES.get(expected_path) or (HF_URL_OVERRIDES.get(modelscope_url) if modelscope_url else None)
        return {
            "path_type": path_type,
            "relative_path": relative_path,
            "expected_path": expected_path,
            "size": size,
            "sha256": None,
            "modelscope_url": modelscope_url,
            "hf_url": hf_url,
        }

    if isinstance(file_entry, str):
        fields = next(csv.reader([file_entry], skipinitialspace=True))
        if len(fields) < 5:
            raise ValueError(f"invalid file entry: {file_entry!r}")

        path_type = fields[0].strip()
        relative_path = fields[1].strip().lstrip('/').rstrip('/')
        size = int(fields[2].strip())
        sha256 = fields[3].strip() if len(fields) >= 4 else ""
        if sha256 in ("", "0", "none", "null", "None"):
            sha256 = None
        modelscope_url = fields[4].strip() if len(fields) >= 5 else ""
        hf_url = fields[5].strip() if len(fields) >= 6 else ""
        expected_path = f"{path_type}/{relative_path}".strip('/')

        if not hf_url:
            hf_url = HF_URL_OVERRIDES.get(expected_path) or (HF_URL_OVERRIDES.get(modelscope_url) if modelscope_url else None)

        if not modelscope_url:
            modelscope_url = f"{DEFAULT_DOWNLOAD_PREFIX}SimpleModels/{expected_path}" if DEFAULT_DOWNLOAD_PREFIX else None

        return {
            "path_type": path_type,
            "relative_path": relative_path,
            "expected_path": expected_path,
            "size": size,
            "sha256": sha256,
            "modelscope_url": modelscope_url,
            "hf_url": hf_url if hf_url else None,
        }

    raise ValueError(f"unsupported file entry type: {type(file_entry)}")

def select_download_url(entry):
    if CURRENT_DOWNLOAD_SOURCE == "huggingface":
        return entry.get("hf_url")
    return entry.get("modelscope_url")

def select_download_size(entry):
    return vosr2_model_files.download_size(select_download_url(entry), entry["size"])

def _package_file_matches(entry, file_path, actual_size):
    config_match = vosr2_model_files.vae_config_matches(file_path, entry["size"])
    if config_match is not None:
        return config_match
    return actual_size == select_download_size(entry)

def iter_package_file_entries(files_list):
    for file_entry in files_list:
        yield parse_package_file_entry(file_entry)


def _clean_resource_relative_path(value, allow_empty=False):
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("resource path is empty")
    if raw.startswith("/") or raw.startswith("\\") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError(f"absolute resource path is not allowed: {value}")
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"resource path traversal is not allowed: {value}")
        parts.append(part)
    if not parts and not allow_empty:
        raise ValueError("resource path is empty")
    return "/".join(parts)


def _clean_resource_id(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    return cleaned.strip("._-")


def _resource_url_values(value):
    if isinstance(value, (list, tuple)):
        return [str(item or "").strip() for item in value if str(item or "").strip()]
    text = str(value or "").strip()
    return [text] if text else []


def parse_resource_bundle_entry(raw_entry):
    if not isinstance(raw_entry, dict):
        return None
    bundle_type = str(raw_entry.get("type") or RESOURCE_BUNDLE_TYPE).strip().lower()
    if bundle_type != RESOURCE_BUNDLE_TYPE:
        return None

    resource_id = _clean_resource_id(raw_entry.get("id") or raw_entry.get("name"))
    file_name = os.path.basename(str(raw_entry.get("file_name") or "").strip().replace("\\", "/"))
    if not resource_id or not file_name or file_name in {".", ".."}:
        return None

    required_raw = raw_entry.get("required_paths", [])
    if isinstance(required_raw, str):
        required_raw = [required_raw]
    required_paths = []
    try:
        for required_path in required_raw or []:
            required_text = str(required_path or "").strip()
            if not required_text:
                continue
            requires_directory = required_text.replace("\\", "/").endswith("/")
            normalized = _clean_resource_relative_path(required_text)
            required_paths.append(f"{normalized}/" if requires_directory else normalized)
    except ValueError:
        return None
    if not required_paths:
        return None

    try:
        size = int(raw_entry.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    try:
        archive_root = _clean_resource_relative_path(raw_entry.get("archive_root", ""), allow_empty=True)
        install_subdir = _clean_resource_relative_path(raw_entry.get("install_subdir"))
    except ValueError:
        return None

    install_base = str(raw_entry.get("install_base") or "models_root").strip().lower()
    if install_base not in {"models_root", "app_root"}:
        return None

    urls = _resource_url_values(
        raw_entry.get("url") or raw_entry.get("modelscope_url") or raw_entry.get("download_url")
    )
    hf_urls = _resource_url_values(raw_entry.get("hf_url"))
    return {
        "id": resource_id,
        "type": RESOURCE_BUNDLE_TYPE,
        "version": str(raw_entry.get("version") or "").strip(),
        "min_launcher_version": str(raw_entry.get("min_launcher_version") or "").strip(),
        "display_name": dict(raw_entry.get("display_name") or {}) if isinstance(raw_entry.get("display_name"), dict) else {},
        "file_name": file_name,
        "url": urls if len(urls) != 1 else urls[0],
        "hf_url": hf_urls if len(hf_urls) != 1 else (hf_urls[0] if hf_urls else ""),
        "size": size,
        "sha256": str(raw_entry.get("sha256") or "").strip().lower(),
        "install_base": install_base,
        "install_subdir": install_subdir,
        "archive_root": archive_root,
        "required_paths": required_paths,
    }


def iter_resource_bundle_entries(raw_bundles):
    if isinstance(raw_bundles, dict):
        raw_bundles = [raw_bundles]
    for raw_entry in raw_bundles or []:
        entry = parse_resource_bundle_entry(raw_entry)
        if entry:
            yield entry


def select_resource_download_urls(bundle):
    values = []
    if CURRENT_DOWNLOAD_SOURCE == "huggingface":
        values.extend(_resource_url_values(bundle.get("hf_url")))
    values.extend(_resource_url_values(bundle.get("url")))
    if CURRENT_DOWNLOAD_SOURCE != "huggingface":
        values.extend(_resource_url_values(bundle.get("hf_url")))
    return _dedupe_keep_order(values)


def _resource_install_root(bundle):
    install_base = str(bundle.get("install_base") or "models_root").strip().lower()
    if install_base == "models_root":
        base_dir = os.path.abspath(simplemodels_root)
    elif install_base == "app_root":
        base_dir = os.path.abspath(root_dir)
    else:
        raise ValueError(f"unsupported resource install base: {install_base}")
    relative = _clean_resource_relative_path(bundle.get("install_subdir"))
    target = os.path.abspath(os.path.join(base_dir, *relative.split("/")))
    if os.path.commonpath([base_dir, target]) != base_dir:
        raise ValueError("resource install path escapes its base directory")
    return target


def _resource_archive_path(bundle):
    target_root = _resource_install_root(bundle)
    resource_id = _clean_resource_id(bundle.get("id")) or "resource"
    file_name = str(bundle.get("file_name") or "resource.zip")
    return os.path.join(os.path.dirname(target_root), RESOURCE_CACHE_DIR_NAME, resource_id, file_name)


def _resource_error_path(bundle):
    return os.path.join(os.path.dirname(_resource_archive_path(bundle)), "last-install-error.json")


def _resource_archive_signature(archive_path):
    try:
        info = os.stat(archive_path)
        return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}
    except OSError:
        return None


def _read_resource_install_error(bundle, archive_path):
    if not archive_path:
        return {}
    try:
        with open(_resource_error_path(bundle), "r", encoding="utf-8") as error_file:
            record = json.load(error_file)
        if not isinstance(record, dict):
            return {}
        if (
            os.path.normcase(record.get("archive_path", "")) != os.path.normcase(os.path.abspath(archive_path))
            or record.get("archive_signature") != _resource_archive_signature(archive_path)
            or record.get("expected_sha256") != bundle.get("sha256", "")
            or record.get("install_path") != _resource_install_root(bundle)
        ):
            return {}
        return record
    except (OSError, ValueError, TypeError):
        return {}


def _clear_resource_install_error(bundle):
    try:
        os.remove(_resource_error_path(bundle))
    except FileNotFoundError:
        pass
    except OSError as error:
        print(f"△资源包错误记录清理失败: {_resource_error_path(bundle)} ({error!r})")


def _report_resource_install_error(error, archive_path, bundle, staging_root, phase):
    record = {
        "archive_path": os.path.abspath(archive_path),
        "install_path": _resource_install_root(bundle),
        "staging_path": staging_root,
        "archive_signature": _resource_archive_signature(archive_path),
        "expected_sha256": bundle.get("sha256", ""),
        "phase": phase,
        "error_type": type(error).__name__,
        "message": str(error) or repr(error),
        "errno": getattr(error, "errno", None),
        "winerror": getattr(error, "winerror", None),
        "member": getattr(error, "resource_member", ""),
        "destination": getattr(error, "resource_destination", ""),
        "processed_bytes": getattr(error, "resource_processed_bytes", None),
        "total_bytes": getattr(error, "resource_total_bytes", None),
        "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__)),
        "failed_at": time.time(),
    }
    print(f"×资源包解压安装失败: {record['error_type']}: {record['message']}")
    for label, key in (
        ("失败阶段", "phase"), ("压缩包完整路径", "archive_path"),
        ("安装目录", "install_path"), ("临时解压目录", "staging_path"),
        ("压缩包内部文件", "member"), ("写入路径", "destination"),
    ):
        if record[key]:
            print(f"  {label}: {record[key]}")
    if record["processed_bytes"] is not None:
        print(f"  已解压字节: {record['processed_bytes']} / {record['total_bytes']}")
    print(record["traceback"].rstrip())
    temporary_path = ""
    try:
        error_path = _resource_error_path(bundle)
        record["diagnostics_path"] = error_path
        os.makedirs(os.path.dirname(error_path), exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(error_path),
                                         prefix=".install-error-", suffix=".tmp", delete=False) as error_file:
            temporary_path = error_file.name
            json.dump(record, error_file, ensure_ascii=False, indent=2)
        os.replace(temporary_path, error_path)
        temporary_path = ""
        print(f"  诊断记录: {error_path}")
    except OSError as record_error:
        print(f"△无法保存诊断记录，请保留以上控制台信息: {record_error!r}")
    finally:
        if temporary_path:
            try:
                os.remove(temporary_path)
            except OSError:
                pass


def _resource_archive_candidates(bundle):
    file_name = os.path.basename(str(bundle.get("file_name") or "").strip().replace("\\", "/"))
    if not file_name or file_name in {".", ".."}:
        return []

    candidates = []
    try:
        candidates.append(_resource_archive_path(bundle))
    except (OSError, ValueError, TypeError):
        pass

    try:
        target_root = _resource_install_root(bundle)
    except (OSError, ValueError, TypeError):
        target_root = ""

    install_base = str(bundle.get("install_base") or "models_root").strip().lower()
    if install_base == "models_root":
        install_base_dir = os.path.abspath(simplemodels_root)
    elif install_base == "app_root":
        install_base_dir = os.path.abspath(root_dir)
    else:
        install_base_dir = ""

    search_dirs = [
        target_root,
        os.path.dirname(target_root) if target_root else "",
        install_base_dir,
        os.path.dirname(install_base_dir) if install_base_dir else "",
        os.path.abspath(root_dir),
        os.path.abspath(script_dir),
    ]
    for directory in search_dirs:
        if directory:
            candidates.append(os.path.join(directory, file_name))

    result = []
    seen = set()
    for candidate in candidates:
        normalized = os.path.normpath(os.path.abspath(candidate))
        key = os.path.normcase(normalized)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def _resource_required_path(root_dir, required_path):
    raw = str(required_path or "")
    requires_directory = raw.replace("\\", "/").endswith("/")
    normalized = _clean_resource_relative_path(raw)
    candidate = os.path.abspath(os.path.join(root_dir, *normalized.split("/")))
    if os.path.commonpath([os.path.abspath(root_dir), candidate]) != os.path.abspath(root_dir):
        raise ValueError("required resource path escapes package root")
    return candidate, requires_directory


def is_resource_bundle_installed(bundle):
    try:
        target_root = _resource_install_root(bundle)
        if not os.path.isdir(target_root):
            return False
        for required_path in bundle.get("required_paths", []) or []:
            candidate, requires_directory = _resource_required_path(target_root, required_path)
            if requires_directory:
                if not os.path.isdir(candidate):
                    return False
            elif not os.path.isfile(candidate):
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False


def _normalize_expected_size(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _verify_resource_archive(archive_path, bundle):
    expected_size = _normalize_expected_size(bundle.get("size"))
    actual_size = os.path.getsize(archive_path)
    if expected_size > 0 and actual_size != expected_size:
        raise ValueError(f"resource archive size mismatch: expected {expected_size}, got {actual_size}")
    expected_hash = str(bundle.get("sha256") or "").strip().lower()
    if expected_hash:
        actual_hash = calculate_sha256(archive_path).lower()
        if actual_hash != expected_hash:
            raise ValueError(f"resource archive SHA-256 mismatch: expected {expected_hash}, got {actual_hash}")
    with zipfile.ZipFile(archive_path, "r"):
        pass
    return True


def _resource_archive_is_ready(archive_path, bundle):
    if not os.path.isfile(archive_path):
        return False
    try:
        return _verify_resource_archive(archive_path, bundle)
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def _find_existing_resource_archive(bundle, verify=True):
    for archive_path in _resource_archive_candidates(bundle):
        if not os.path.isfile(archive_path):
            continue
        if verify:
            if _resource_archive_is_ready(archive_path, bundle):
                return archive_path
            continue
        expected_size = _normalize_expected_size(bundle.get("size"))
        try:
            if expected_size <= 0 or os.path.getsize(archive_path) == expected_size:
                return archive_path
        except OSError:
            continue
    return None


def _cleanup_resource_archive_file(archive_path, bundle=None):
    if not archive_path or not os.path.isfile(archive_path):
        return None
    try:
        os.remove(archive_path)
    except OSError as error:
        return error

    if bundle is None:
        return None
    _cleanup_empty_resource_cache_dirs(bundle)
    return None


def _cleanup_empty_resource_cache_dirs(bundle):
    try:
        canonical_path = _resource_archive_path(bundle)
    except (OSError, ValueError, TypeError):
        return
    cache_root = os.path.dirname(os.path.dirname(canonical_path))
    if not os.path.isdir(cache_root) or os.path.islink(cache_root):
        return

    # A previous interrupted install can leave empty resource-id directories
    # beside the current one. Remove only empty directories so other caches
    # remain untouched, and retry transient Windows handle/AV locks.
    for _ in range(RESOURCE_CLEANUP_RETRIES):
        retry_needed = False
        try:
            for current_root, directory_names, file_names in os.walk(cache_root, topdown=False):
                for directory_name in directory_names:
                    directory = os.path.join(current_root, directory_name)
                    if os.path.islink(directory):
                        continue
                    try:
                        with os.scandir(directory) as entries:
                            if next(entries, None) is not None:
                                continue
                        os.rmdir(directory)
                    except FileNotFoundError:
                        pass
                    except OSError:
                        retry_needed = True
                if not file_names and not os.path.islink(current_root):
                    try:
                        with os.scandir(current_root) as entries:
                            if next(entries, None) is None:
                                os.rmdir(current_root)
                    except FileNotFoundError:
                        pass
                    except OSError:
                        retry_needed = True
        except OSError:
            retry_needed = True

        if not os.path.lexists(cache_root):
            return
        if not retry_needed:
            return
        if _ < RESOURCE_CLEANUP_RETRIES - 1:
            time.sleep(RESOURCE_RENAME_RETRY_DELAY)


def _cleanup_installed_resource_archives(bundle):
    expected_size = _normalize_expected_size(bundle.get("size"))
    if expected_size > 0:
        for archive_path in _resource_archive_candidates(bundle):
            if not os.path.isfile(archive_path):
                continue
            try:
                if os.path.getsize(archive_path) != expected_size:
                    continue
                _cleanup_resource_archive_file(archive_path, bundle)
            except OSError:
                continue
    _cleanup_empty_resource_cache_dirs(bundle)


def _resource_bundle_status(bundle):
    _cleanup_resource_staging_directories(bundle)
    if is_resource_bundle_installed(bundle):
        _clear_resource_install_error(bundle)
        _cleanup_installed_resource_archives(bundle)
        return "ok"
    archive_path = _find_existing_resource_archive(bundle, verify=False)
    if archive_path:
        if _read_resource_install_error(bundle, archive_path):
            return "install_failed"
        return "ready_to_install"
    return "missing"


def _safe_archive_member_path(member_name):
    raw = str(member_name or "").replace("\\", "/")
    if not raw:
        return ""
    if raw.startswith("/") or raw.startswith("\\") or (len(raw) >= 2 and raw[1] == ":"):
        raise ValueError(f"archive contains an absolute path: {member_name}")
    parts = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"archive contains path traversal entry: {member_name}")
        parts.append(part)
    return "/".join(parts)


def _zip_entry_is_symlink(entry):
    mode = (int(entry.external_attr) >> 16) & 0o170000
    return mode == stat.S_IFLNK


def _extract_resource_archive(archive_path, staging_root, bundle, progress_callback=None):
    archive_root = str(bundle.get("archive_root") or "").strip().replace("\\", "/").strip("/")
    prefix = f"{archive_root}/" if archive_root else ""
    found_entries = False
    with zipfile.ZipFile(archive_path, "r") as archive:
        installable_entries = []
        total_bytes = 0
        for entry in archive.infolist():
            member_path = _safe_archive_member_path(entry.filename)
            if not member_path:
                continue
            if archive_root:
                if member_path == archive_root:
                    continue
                if not member_path.startswith(prefix):
                    raise ValueError(f"archive entry is outside archive_root: {entry.filename}")
                member_path = member_path[len(prefix):]
            if not member_path:
                continue
            if _zip_entry_is_symlink(entry):
                raise ValueError(f"archive symlinks are not supported: {entry.filename}")
            destination = os.path.abspath(os.path.join(staging_root, *member_path.split("/")))
            if os.path.commonpath([os.path.abspath(staging_root), destination]) != os.path.abspath(staging_root):
                raise ValueError(f"archive entry escapes staging directory: {entry.filename}")
            found_entries = True
            is_directory = entry.is_dir() or str(entry.filename).replace("\\", "/").endswith("/")
            installable_entries.append((entry, member_path, destination, is_directory))
            if not is_directory:
                total_bytes += max(0, int(entry.file_size or 0))

        if not found_entries:
            raise ValueError("resource archive contains no installable entries")
        if progress_callback:
            progress_callback(0, total_bytes)

        processed_bytes = 0
        last_reported_bytes = 0
        last_reported_at = time.monotonic()
        report_step = max(16 * 1024 * 1024, total_bytes // 100) if total_bytes > 0 else 1
        for entry, member_path, destination, is_directory in installable_entries:
            try:
                if is_directory:
                    os.makedirs(destination, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                with archive.open(entry, "r") as source, open(destination, "wb") as target:
                    while True:
                        data = source.read(8 * 1024 * 1024)
                        if not data:
                            break
                        target.write(data)
                        processed_bytes += len(data)
                        if progress_callback:
                            now = time.monotonic()
                            if (
                                processed_bytes >= total_bytes
                                or processed_bytes - last_reported_bytes >= report_step
                                or now - last_reported_at >= 0.5
                            ):
                                progress_callback(processed_bytes, total_bytes)
                                last_reported_bytes = processed_bytes
                                last_reported_at = now
            except Exception as error:
                error.resource_member = entry.filename
                error.resource_destination = destination
                error.resource_processed_bytes = processed_bytes
                error.resource_total_bytes = total_bytes
                raise
        if progress_callback:
            progress_callback(processed_bytes, total_bytes)


def _validate_resource_bundle_directory(root_dir, bundle):
    for required_path in bundle.get("required_paths", []) or []:
        candidate, requires_directory = _resource_required_path(root_dir, required_path)
        valid = os.path.isdir(candidate) if requires_directory else os.path.isfile(candidate)
        if not valid:
            raise ValueError(f"required resource path is missing: {required_path}")
    return True


def _remove_resource_path(path):
    if not path or not os.path.lexists(path):
        return
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onerror=_resource_rmtree_onerror)
    else:
        os.remove(path)


def _resource_rmtree_onerror(function, path, exc_info):
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass
    function(path)


def _try_remove_resource_path(path, retries=RESOURCE_CLEANUP_RETRIES, delay=RESOURCE_RENAME_RETRY_DELAY):
    if not path:
        return None
    try:
        attempts = max(1, int(retries))
    except (TypeError, ValueError):
        attempts = 1
    last_error = None
    for attempt in range(attempts):
        if not os.path.lexists(path):
            return None
        try:
            _remove_resource_path(path)
            return None
        except FileNotFoundError:
            return None
        except OSError as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(delay)
    return last_error


def _rename_resource_path_with_retry(source, destination):
    last_error = None
    for attempt in range(RESOURCE_RENAME_RETRIES):
        if not os.path.lexists(source):
            if os.path.lexists(destination):
                return
            raise FileNotFoundError(source)
        try:
            os.rename(source, destination)
            return
        except FileNotFoundError:
            if not os.path.lexists(source) and os.path.lexists(destination):
                return
            raise
        except PermissionError as error:
            last_error = error
            if attempt == 0:
                print(
                    f"{Fore.YELLOW}△资源包文件仍被 Windows 占用，正在等待后重试{Style.RESET_ALL}"
                )
            if attempt + 1 < RESOURCE_RENAME_RETRIES:
                time.sleep(RESOURCE_RENAME_RETRY_DELAY)
    if last_error is not None:
        raise last_error
    raise OSError(f"failed to rename resource path: {source} -> {destination}")


def _resource_staging_candidates(bundle):
    try:
        target_root = _resource_install_root(bundle)
    except (OSError, ValueError, TypeError):
        return []
    parent_dir = os.path.dirname(target_root)
    prefix = f".{os.path.basename(target_root)}.staging-"
    try:
        names = os.listdir(parent_dir)
    except OSError:
        return []
    candidates = []
    for name in names:
        if not name.startswith(prefix):
            continue
        candidate = os.path.join(parent_dir, name)
        if os.path.isdir(candidate) and not os.path.islink(candidate):
            candidates.append(candidate)
    return sorted(candidates, key=lambda path: os.path.normcase(path))


def _cleanup_resource_staging_directories(bundle, keep=None):
    keep_key = _resource_path_key(keep) if keep else ""
    for staging_root in _resource_staging_candidates(bundle):
        if keep_key and _resource_path_key(staging_root) == keep_key:
            continue
        error = _try_remove_resource_path(staging_root)
        if error is not None:
            print(
                f"{Fore.YELLOW}△临时资源目录清理失败: {staging_root} ({error}){Style.RESET_ALL}"
            )


def _path_size_bytes(path):
    if not path or not os.path.lexists(path):
        return 0
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        total = 0
        for walk_root, _, files in os.walk(path):
            for filename in files:
                try:
                    total += os.path.getsize(os.path.join(walk_root, filename))
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def _resource_path_key(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _resource_delete_paths(bundle):
    paths = []
    try:
        target_root = _resource_install_root(bundle)
    except (OSError, ValueError, TypeError):
        target_root = ""
    if target_root and os.path.lexists(target_root):
        paths.append(target_root)
    for archive_path in _resource_archive_candidates(bundle):
        if os.path.lexists(archive_path):
            paths.append(archive_path)

    result = []
    seen = set()
    for path in paths:
        normalized = os.path.abspath(path)
        key = _resource_path_key(normalized)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def _emit_resource_progress(bundle, phase, current=0, total=0):
    if not LAUNCHER_MODE:
        return
    resource_id = _clean_resource_id(bundle.get("id")) or "resource"
    try:
        current_value = max(0, int(current or 0))
    except (TypeError, ValueError):
        current_value = 0
    try:
        total_value = max(0, int(total or 0))
    except (TypeError, ValueError):
        total_value = 0
    phase_value = str(phase or "").strip().lower() or "unknown"
    print(
        f"{RESOURCE_PROGRESS_EVENT_PREFIX} resource/{resource_id} {phase_value} {current_value} {total_value}",
        flush=True,
    )


def _collapse_nested_resource_paths(paths):
    ordered = sorted(
        {os.path.abspath(path) for path in paths if path},
        key=lambda path: (path.count(os.sep), _resource_path_key(path)),
    )
    result = []
    for path in ordered:
        if any(_is_under_dir(path, parent) for parent in result):
            continue
        result.append(path)
    return result


def _resource_delete_candidates(package_name, package, packages, force=False):
    references = defaultdict(set)
    for pkg_name, pkg_info in packages.items():
        for bundle in iter_resource_bundle_entries((pkg_info or {}).get("resource_bundles", [])):
            for path in _resource_delete_paths(bundle):
                references[_resource_path_key(path)].add(pkg_name)

    delete_candidates = []
    shared_paths = set()
    for bundle in iter_resource_bundle_entries((package or {}).get("resource_bundles", [])):
        for path in _resource_delete_paths(bundle):
            key = _resource_path_key(path)
            if force or references.get(key) == {package_name}:
                delete_candidates.append(path)
            else:
                shared_paths.add(path)

    return _collapse_nested_resource_paths(delete_candidates), shared_paths


def install_resource_bundle(archive_path, bundle):
    archive_path = os.path.abspath(archive_path)
    target_root = _resource_install_root(bundle)
    parent_dir = os.path.dirname(target_root)
    staging_root = ""
    backup_root = f"{target_root}.backup-{time.time_ns()}"
    moved_existing = False
    install_committed = False
    phase = "准备安装目录"
    print(f"▶ 资源包完整路径: {archive_path}")
    print(f"  安装目录: {target_root}")
    try:
        os.makedirs(parent_dir, exist_ok=True)
        _cleanup_resource_staging_directories(bundle)
        staging_root = tempfile.mkdtemp(prefix=f".{os.path.basename(target_root)}.staging-", dir=parent_dir)
        phase = "解压文件"
        print(f"{Fore.CYAN}▶ 正在解压资源包: {archive_path}{Style.RESET_ALL}")
        print(f"  临时解压目录: {staging_root}")
        _emit_resource_progress(bundle, "extracting", 0, 0)
        _extract_resource_archive(
            archive_path,
            staging_root,
            bundle,
            progress_callback=lambda current, total: _emit_resource_progress(
                bundle, "extracting", current, total
            ),
        )
        phase = "检查解压内容"
        _validate_resource_bundle_directory(staging_root, bundle)
        phase = "写入安装记录"
        with open(os.path.join(staging_root, ".simpleai-resource.json"), "w", encoding="utf-8") as marker_file:
            json.dump(
                {
                    "id": bundle.get("id", ""),
                    "version": bundle.get("version", ""),
                    "sha256": bundle.get("sha256", ""),
                    "installed_at": time.time(),
                },
                marker_file,
                ensure_ascii=False,
                indent=2,
            )
        phase = "替换安装目录"
        print(f"{Fore.CYAN}▶ 正在安装资源包: {target_root}{Style.RESET_ALL}")
        _emit_resource_progress(bundle, "installing", 0, 0)
        if os.path.lexists(target_root):
            _rename_resource_path_with_retry(target_root, backup_root)
            moved_existing = True
        _rename_resource_path_with_retry(staging_root, target_root)
        staging_root = ""
        install_committed = True
        _clear_resource_install_error(bundle)
        if moved_existing:
            backup_error = _try_remove_resource_path(backup_root)
            if backup_error is not None:
                print(
                    f"{Fore.YELLOW}△旧资源目录清理失败: {backup_root} ({backup_error}){Style.RESET_ALL}"
                )
        _cleanup_resource_staging_directories(bundle)
        _emit_resource_progress(bundle, "complete", 1, 1)
        return target_root
    except Exception as error:
        _report_resource_install_error(error, archive_path, bundle, staging_root, phase)
        _emit_resource_progress(bundle, "failed", 0, 0)
        if os.path.lexists(target_root) and moved_existing:
            target_error = _try_remove_resource_path(target_root)
            if target_error is not None:
                print(
                    f"{Fore.RED}△资源包安装回滚失败，正式目录仍被占用: {target_root} ({target_error}){Style.RESET_ALL}"
                )
        if moved_existing and os.path.lexists(backup_root) and not os.path.lexists(target_root):
            try:
                _rename_resource_path_with_retry(backup_root, target_root)
            except Exception as restore_error:
                print(
                    f"{Fore.RED}△旧资源目录恢复失败，请保留该目录: {backup_root} ({restore_error}){Style.RESET_ALL}"
                )
        raise
    finally:
        if staging_root:
            staging_error = _try_remove_resource_path(staging_root)
            if staging_error is not None:
                print(
                    f"{Fore.YELLOW}△临时资源目录清理失败: {staging_root} ({staging_error}){Style.RESET_ALL}"
                )
        if install_committed and os.path.lexists(backup_root):
            backup_error = _try_remove_resource_path(backup_root)
            if backup_error is not None:
                print(
                    f"{Fore.YELLOW}△旧资源目录仍未清理: {backup_root} ({backup_error}){Style.RESET_ALL}"
                )


def _install_local_resource_bundle(bundle, archive_path=None):
    if not _resource_bundle_supported_by_launcher(bundle):
        _print_launcher_upgrade_required(bundle)
        return False
    if is_resource_bundle_installed(bundle):
        _cleanup_installed_resource_archives(bundle)
        _cleanup_resource_staging_directories(bundle)
        return True

    archive_path = archive_path or _find_existing_resource_archive(bundle, verify=True)
    if not archive_path:
        return False

    try:
        install_resource_bundle(archive_path, bundle)
        archive_error = _cleanup_resource_archive_file(archive_path, bundle)
        if archive_error is not None:
            print(
                f"{Fore.YELLOW}△资源包已安装，但缓存压缩包清理失败: {archive_path} ({archive_error}){Style.RESET_ALL}"
            )
        print(f"√已安装本地资源包: {_resource_install_root(bundle)}")
        return True
    except Exception as error:
        print(f"×本地资源包安装失败: {type(error).__name__}: {str(error) or repr(error)}")
        return False


def _write_resource_download_list(bundles):
    unique = {}
    for bundle in iter_resource_bundle_entries(bundles):
        unique[bundle["id"]] = bundle
    if not unique:
        if os.path.exists(RESOURCE_DOWNLOADLIST_FILE):
            os.remove(RESOURCE_DOWNLOADLIST_FILE)
        return
    with open(RESOURCE_DOWNLOADLIST_FILE, "w", encoding="utf-8") as resource_file:
        json.dump(list(unique.values()), resource_file, ensure_ascii=False, indent=2)


def _load_resource_download_list():
    if not os.path.isfile(RESOURCE_DOWNLOADLIST_FILE):
        return []
    try:
        with open(RESOURCE_DOWNLOADLIST_FILE, "r", encoding="utf-8") as resource_file:
            raw_bundles = json.load(resource_file)
    except Exception:
        return []
    return list(iter_resource_bundle_entries(raw_bundles))


def _download_resource_bundle(bundle, position=0):
    if not _resource_bundle_supported_by_launcher(bundle):
        _print_launcher_upgrade_required(bundle)
        return False
    if is_resource_bundle_installed(bundle):
        return _install_local_resource_bundle(bundle)
    local_archive = _find_existing_resource_archive(bundle, verify=True)
    if local_archive:
        # A valid local archive failing to install must not trigger a second
        # download/extraction attempt in the same operation.
        return _install_local_resource_bundle(bundle, archive_path=local_archive)

    urls = select_resource_download_urls(bundle)
    if not urls:
        print(f"{Fore.RED}×资源包没有可用下载地址 / Resource bundle has no download URL: {bundle.get('id')}{Style.RESET_ALL}")
        return False

    archive_path = _resource_archive_path(bundle)
    print(f"▶ 资源包下载保存路径: {os.path.abspath(archive_path)}")
    os.makedirs(os.path.dirname(archive_path), exist_ok=True)
    if os.path.isfile(archive_path) and not _resource_archive_is_ready(archive_path, bundle):
        try:
            os.remove(archive_path)
        except OSError:
            pass

    downloaded = _resource_archive_is_ready(archive_path, bundle)
    for url in urls:
        if downloaded:
            break
        result_queue = queue.Queue()
        print(f"{Fore.CYAN}▶ 下载资源包 / Downloading resource bundle: {bundle.get('file_name')} ({url}){Style.RESET_ALL}")
        download_file_with_resume(
            url,
            archive_path,
            position,
            result_queue,
            expected_path=f"resource/{bundle.get('id')}",
            expected_total_size=_normalize_expected_size(bundle.get("size")),
        )
        downloaded = bool(not result_queue.empty() and result_queue.get())
        if downloaded:
            try:
                _verify_resource_archive(archive_path, bundle)
            except (OSError, ValueError, zipfile.BadZipFile) as error:
                print(f"{Fore.RED}×资源包校验失败 / Resource archive verification failed: {error}{Style.RESET_ALL}")
                downloaded = False
                try:
                    os.remove(archive_path)
                except OSError:
                    pass
    if not downloaded:
        print(f"{Fore.RED}×资源包下载失败 / Resource bundle download failed: {bundle.get('id')}{Style.RESET_ALL}")
        return False

    try:
        install_resource_bundle(archive_path, bundle)
        archive_error = _cleanup_resource_archive_file(archive_path, bundle)
        if archive_error is not None:
            print(
                f"{Fore.YELLOW}△资源包已安装，但缓存压缩包清理失败: {archive_path} ({archive_error}){Style.RESET_ALL}"
            )
        print(f"{Fore.GREEN}√资源包已安装 / Resource bundle installed: {_resource_install_root(bundle)}{Style.RESET_ALL}")
        return True
    except Exception as error:
        print(f"{Fore.RED}×资源包解压安装失败: {type(error).__name__}: {str(error) or repr(error)}{Style.RESET_ALL}")
        return False


def _download_pending_resource_bundles():
    pending = _load_resource_download_list()
    if not pending:
        return 0, 0, 0
    remaining = []
    success_count = 0
    failed_count = 0
    deferred_count = 0
    for index, bundle in enumerate(pending):
        if not _resource_bundle_supported_by_launcher(bundle):
            _print_launcher_upgrade_required(bundle)
            remaining.append(bundle)
            deferred_count += 1
            continue
        if _resource_bundle_status(bundle) == "ok":
            continue
        if _download_resource_bundle(bundle, position=index):
            success_count += 1
        else:
            remaining.append(bundle)
            failed_count += 1
    _write_resource_download_list(remaining)
    return success_count, failed_count, deferred_count

def build_url_index(packages):
    url_index = {}
    for pkg in packages.values():
        for entry in iter_package_file_entries(pkg.get("files", [])):
            ms_url = entry.get("modelscope_url")
            hf_url = entry.get("hf_url")
            if ms_url:
                url_index[ms_url] = (entry["path_type"], entry["relative_path"])
            if hf_url:
                url_index[hf_url] = (entry["path_type"], entry["relative_path"])
    return url_index

def get_package_info_links(package_info):
    links = package_info.get("info_links", None)
    if not links:
        return []
    if isinstance(links, str):
        return [links]
    return [x for x in links if isinstance(x, str) and x.strip()]

def get_actual_file_path(file_path):
    local_path, url = split_path_and_url(file_path)
    if url:
        url_file_name = os.path.basename(url)
        actual_file_path = os.path.join(local_path, url_file_name) if local_path else url_file_name
        return os.path.normpath(actual_file_path)
    return os.path.normpath(file_path)
def validate_files(packages):
    cleanup()
    path_mapping = load_model_paths()
    print_colored(f">>>>>>默认模型根目录为：{simplemodels_root}<<<<<<", Fore.YELLOW)
    print()
    # 根据GPU架构过滤packages
    filtered_packages = filter_packages_by_gpu_arch(packages)
    entry_by_expected_path = {}
    for pkg in filtered_packages.values():
        for entry in iter_package_file_entries(pkg.get("files", [])):
            entry_by_expected_path.setdefault(entry["expected_path"], entry)

    # 获取GPU架构信息并显示
    gpu_arch = get_gpu_arch_str()
    print_colored(f"当前GPU架构: {gpu_arch}, 已根据架构过滤预置包", Fore.CYAN)

    download_files = {}
    resource_downloads = []
    missing_package_names = []
    package_percentages = {}
    package_sizes = {}
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    for package_key, package_info in filtered_packages.items():
        package_name = package_info["name"]
        package_note = package_info.get("note", "")
        files_and_sizes = package_info["files"]
        download_links = get_package_info_links(package_info)

        parsed_entries = list(iter_package_file_entries(files_and_sizes))
        resource_entries = list(iter_resource_bundle_entries(package_info.get("resource_bundles", [])))
        total_size = sum(select_download_size(e) for e in parsed_entries) + sum(
            _normalize_expected_size(item.get("size")) for item in resource_entries
        )
        total_size_gb = total_size / (1024 ** 3)
        non_missing_size = 0

        print("－－－－－－－", end='')
        time.sleep(0.1)
        print(f"校验{package_name}文件－－－－{package_note}")

        missing_files = []
        size_mismatch_files = []
        case_mismatch_files = []

        for entry in parsed_entries:
            expected_path = entry["expected_path"]
            expected_size = select_download_size(entry)
            expected_filename = os.path.basename(expected_path) 
            path_parts = expected_path.split('/')
            path_type = path_parts[0] if len(path_parts) > 0 else ''
            sub_path = '/'.join(path_parts[1:]) if len(path_parts) > 1 else ''

            search_dirs = sorted(
                _get_search_dirs(path_mapping, path_type),
                key=lambda x: (
                    0 if "SimpleModels" in x else
                    1 if any(part == "models" for part in x.split(os.sep)) else
                    2,
                    x
                )
            )
            if not search_dirs:
                simplemodels_default = os.path.join(root, "SimpleModels")
                search_dirs = [os.path.join(simplemodels_default, path_type)]

            found = False
            actual_dir = None
            for base_dir in search_dirs:
                full_path = os.path.join(base_dir, sub_path) if sub_path else os.path.join(base_dir, os.path.basename(expected_path))
                if os.path.exists(full_path):
                    actual_dir = os.path.dirname(full_path)
                    found = True
                    break

            if not found:
                missing_files.append((expected_path, expected_size))
                continue

            try:
                directory_listing = os.listdir(actual_dir)
            except Exception as e:
                print(f"{Fore.RED}目录访问错误: {actual_dir} - {str(e)}{Style.RESET_ALL}")
                missing_files.append((expected_path, expected_size))
                continue

            expected_filename = os.path.basename(expected_path)
            actual_filename = next((f for f in directory_listing if f.lower() == expected_filename.lower()), None)
            directory_listing = os.listdir(actual_dir)
            actual_filename = next((f for f in directory_listing if f.lower() == expected_filename.lower()), None)

            if actual_filename is None:
                missing_files.append((expected_path, expected_size))
            elif actual_filename != expected_filename:
                case_mismatch_files.append((os.path.join(actual_dir, actual_filename), expected_filename))
            else:
                actual_size = os.path.getsize(os.path.join(actual_dir, actual_filename))
                if not _package_file_matches(entry, os.path.join(actual_dir, actual_filename), actual_size):
                    size_mismatch_files.append((entry["expected_path"], os.path.join(actual_dir, actual_filename), actual_size, expected_size))
                else:
                    non_missing_size += expected_size

        missing_resource_bundles = []
        for resource in resource_entries:
            resource_status = _resource_bundle_status(resource)
            if resource_status != "ok" and _install_local_resource_bundle(resource):
                resource_status = "ok"
            if resource_status == "ok":
                non_missing_size += _normalize_expected_size(resource.get("size"))
                continue
            missing_resource_bundles.append(resource)
            resource_downloads.append(resource)

        if missing_resource_bundles:
            print(f"{Fore.RED}×{package_name}缺少资源包 / Resource bundle missing:{Style.RESET_ALL}")
            for resource in missing_resource_bundles:
                status = _resource_bundle_status(resource)
                status_text = "等待安装 / ready to install" if status == "ready_to_install" else "缺失 / missing"
                target_root = _resource_install_root(resource)
                print(f"{normalize_path(target_root)} ({resource.get('file_name')}, {status_text})")
            if package_name not in missing_package_names:
                missing_package_names.append(package_name)

        obsolete_files = []
        obsolete_basenames, obsolete_relpaths = _split_obsolete_specs(OBSOLETE_MODELS)
        MODEL_PATHS_TO_SCAN = [
        os.path.join(simplemodels_root, "checkpoints"),
        os.path.join(simplemodels_root, "loras"),
        os.path.join(simplemodels_root, "controlnet"),
        os.path.join(simplemodels_root, "ipadapter"),
        os.path.join(simplemodels_root, "diffusers"),
        os.path.join(simplemodels_root, "model_patches"),
        os.path.join(simplemodels_root, "background_removal"),
        os.path.join(simplemodels_root, "geometry_estimation"),
        os.path.join(simplemodels_root, "optical_flow"),
        os.path.join(simplemodels_root, "inpaint"),
        os.path.join(simplemodels_root, "clip"),
        os.path.join(simplemodels_root, "clip_vision"),
        os.path.join(simplemodels_root, "fooocus_expansion"),
        os.path.join(simplemodels_root, "llms"),
        os.path.join(simplemodels_root, "LLM"),
        os.path.join(simplemodels_root, "safety_checker"),
        os.path.join(simplemodels_root, "unet"),
        os.path.join(simplemodels_root, "layer_model"),
        os.path.join(simplemodels_root, "pulid"),
        os.path.join(simplemodels_root, "text_encoders"),
        os.path.join(simplemodels_root, "lsnet"),
        os.path.join(simplemodels_root, "kaloscope"),
        os.path.join(simplemodels_root, "diffusion_models"),
        os.path.join(simplemodels_root, "SDPose_OOD"),
        os.path.join(simplemodels_root, "jina_clip"),
        os.path.join(simplemodels_root, "gemma3"),
        os.path.join(simplemodels_root, "nlf"),
        os.path.join(simplemodels_root, "SEEDVR2"),
        os.path.join(simplemodels_root, "LLM", "Huihui-Qwen3.5-9B-abliterated"),
        os.path.join(simplemodels_root, "rembg"),
        os.path.join(simplemodels_root, "birefnet"),
        os.path.join(simplemodels_root, "sam3"),
        os.path.join(simplemodels_root, "sam3dbody"),
        os.path.join(simplemodels_root, "sams"),
        os.path.join(simplemodels_root, "qwen-tts"),
        os.path.join(simplemodels_root, "latent_upscale_models"),
        os.path.join(simplemodels_root, "hunyuan_foley"),
        ]
        for model_root in MODEL_PATHS_TO_SCAN:
            if not os.path.exists(model_root):
                continue
            for scan_root, _, files in os.walk(model_root):
                for file in files:
                    full_path = os.path.join(scan_root, file)
                    if _matches_obsolete(full_path, file, obsolete_basenames, obsolete_relpaths, simplemodels_root):
                        obsolete_files.append(full_path)


        if total_size > 0:
            non_missing_percentage = (non_missing_size / total_size) * 100
            package_percentages[package_name] = non_missing_percentage
            package_sizes[package_name] = total_size_gb

        if case_mismatch_files:
            print(f"{Fore.RED}×{package_name}中有文件名大小写不匹配，请检查以下文件:{Style.RESET_ALL}")
            for file, expected_filename in case_mismatch_files:
                print(f"文件: {normalize_path(file)}")
                time.sleep(0.1)
                print(f"正确文件名: {expected_filename}")

                corrected_file_path = os.path.join(os.path.dirname(file), expected_filename)
                os.rename(file, corrected_file_path)
                print(f"{Fore.GREEN}文件名已更正为: {expected_filename}{Style.RESET_ALL}")

        if size_mismatch_files:
            print(f"{Fore.RED}×{package_name}中有文件大小或配置内容不匹配 / File size or configuration mismatch。{Style.RESET_ALL}")
            for expected_path, local_file, actual_size, expected_size in size_mismatch_files:
                normalized_path = normalize_path(expected_path)
                print(f"{normalized_path} 当前大小={actual_size}, 预期大小={expected_size}")
                time.sleep(0.1)

                corrupted_file_path = get_unique_filename(local_file)
                os.rename(local_file, corrupted_file_path)
                print(f"{Fore.YELLOW}文件已重命名为: {normalize_path(corrupted_file_path)}（大小不匹配）{Style.RESET_ALL}")

                download_files[expected_path] = expected_size
                if package_name not in missing_package_names:
                    missing_package_names.append(package_name)

        if missing_files:
            print(f"{Fore.RED}×{package_name}有文件缺失，请检查以下文件:{Style.RESET_ALL}")
            for file, expected_size in missing_files:
                print(normalize_path(file))
                download_files[file] = expected_size
            if package_name not in missing_package_names:
                missing_package_names.append(package_name)
        if not missing_files and not size_mismatch_files and not case_mismatch_files and not missing_resource_bundles:
            print(f"{Fore.GREEN}√{package_name}文件全部验证通过{Style.RESET_ALL}")

        if download_links:
            for link in download_links:
                print(f"{Fore.YELLOW}模型介绍链接-->  {link}{Style.RESET_ALL}")


    if missing_package_names:
        print(f"{Fore.RED}△以下模型包缺失文件，请选择你想要的模块下载：{Style.RESET_ALL}")
        for package_name in missing_package_names:
            percentage = package_percentages.get(package_name, 0)
            total_size_gb = package_sizes.get(package_name, 0)

            missing_size_gb = total_size_gb * (1 - (percentage / 100))
            print(f"- {package_name} - 总大小：{total_size_gb:.2f}GB，完整度：{percentage:.2f}%，尚需下载：{missing_size_gb:.2f}GB")
    if obsolete_files:
        # 新增空间计算
        total_obsolete_size = 0
        for file in obsolete_files:
            try:
                total_obsolete_size += os.path.getsize(file)
            except:
                pass
        print(f"\n{Fore.YELLOW}△发现以下可删除的废弃模型：{Style.RESET_ALL}")
        for file in obsolete_files:
            print(f"  {file}")
        # 新增空间显示
        print(f"{Fore.CYAN}※这些模型已被新版替代，可节省空间: {total_obsolete_size/1024/1024/1024:.2f}GB (按0+回车清理时选择删除){Style.RESET_ALL}")

    _write_resource_download_list(resource_downloads)
    if resource_downloads:
        print(f"{Fore.YELLOW}>>>资源包下载列表已保存 / Resource bundle list: '{RESOURCE_DOWNLOADLIST_FILE}'。<<<{Style.RESET_ALL}")

    sorted_download_files = sorted(download_files.items(), key=lambda x: x[1])

    if sorted_download_files:
        with open("downloadlist.txt", "w") as f1, open("缺失模型下载链接.txt", "w") as f2:
            for file, size in sorted_download_files:
                entry = entry_by_expected_path.get(file)
                if entry:
                    link = select_download_url(entry)
                else:
                    link = f"{CURRENT_DOWNLOAD_PREFIX}SimpleModels/{file}"

                if not link:
                    print(f"{Fore.RED}×无法生成下载链接(缺少当前下载源URL): {file}{Style.RESET_ALL}")
                    continue

                f1.write(f"{link},{size}\n")
                f2.write(f"{link}\n")
        print(f"{Fore.YELLOW}>>>问题文件的文件下载链接已保存到 '缺失模型下载链接.txt'。<<<<<<<<<<<<<<<<<<<<<{Style.RESET_ALL}")

def get_package_status(packages, package_ids=None):
    path_mapping = load_model_paths()
    if package_ids is not None:
        requested_ids = set(package_ids)
        for package_info in (packages or {}).values():
            if package_info.get("id") in requested_ids and not _package_supported_by_launcher(package_info):
                _print_launcher_upgrade_required(package_info)
    filtered_packages = filter_packages_by_gpu_arch(packages)
    if package_ids is not None:
        id_set = set(package_ids)
        filtered_packages = {
            k: v for k, v in filtered_packages.items()
            if v.get("id") in id_set
        }
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    result = []
    for package_key, package_info in filtered_packages.items():
        package_name = package_info.get("name")
        package_note = package_info.get("note", "")
        files_and_sizes = package_info.get("files", [])
        parsed_entries = list(iter_package_file_entries(files_and_sizes))
        resource_entries = list(iter_resource_bundle_entries(package_info.get("resource_bundles", [])))
        total_size = sum(select_download_size(e) for e in parsed_entries) + sum(
            _normalize_expected_size(item.get("size")) for item in resource_entries
        )
        non_missing_size = 0
        file_statuses = []
        resource_statuses = []
        for entry in parsed_entries:
            expected_path = entry["expected_path"]
            expected_size = select_download_size(entry)
            path_parts = expected_path.split('/')
            path_type = path_parts[0] if len(path_parts) > 0 else ''
            sub_path = '/'.join(path_parts[1:]) if len(path_parts) > 1 else ''
            search_dirs = sorted(
                _get_search_dirs(path_mapping, path_type),
                key=lambda x: (
                    0 if "SimpleModels" in x else
                    1 if any(part == "models" for part in x.split(os.sep)) else
                    2,
                    x
                )
            )
            if not search_dirs:
                simplemodels_default = os.path.join(root, "SimpleModels")
                search_dirs = [os.path.join(simplemodels_default, path_type)]
            if path_type == "LLM":
                search_dirs = qwen4_unbound.package_dirs(search_dirs, sub_path)
            found = False
            actual_dir = None
            for base_dir in search_dirs:
                full_path = os.path.join(base_dir, sub_path) if sub_path else os.path.join(base_dir, os.path.basename(expected_path))
                if os.path.exists(full_path):
                    actual_dir = os.path.dirname(full_path)
                    found = True
                    break
            status_name = "missing"
            actual_path = None
            actual_size = None
            if found and actual_dir:
                try:
                    directory_listing = os.listdir(actual_dir)
                except Exception:
                    status_name = "missing"
                else:
                    expected_filename = os.path.basename(expected_path)
                    actual_filename = next((f for f in directory_listing if f.lower() == expected_filename.lower()), None)
                    if actual_filename is None:
                        status_name = "missing"
                    elif actual_filename != expected_filename:
                        status_name = "case_mismatch"
                        actual_path = os.path.join(actual_dir, actual_filename)
                        try:
                            actual_size = os.path.getsize(actual_path)
                        except Exception:
                            actual_size = None
                    else:
                        actual_path = os.path.join(actual_dir, actual_filename)
                        try:
                            actual_size = os.path.getsize(actual_path)
                        except Exception:
                            actual_size = None
                        if actual_size is not None and not _package_file_matches(entry, actual_path, actual_size):
                            status_name = (
                                "hash_mismatch"
                                if vosr2_model_files.is_vae_config_path(actual_path)
                                and actual_size in vosr2_model_files.VAE_CONFIG_SIZES
                                else "size_mismatch"
                            )
                        else:
                            status_name = "ok"
                            non_missing_size += expected_size
            file_statuses.append(
                {
                    "path_type": entry.get("path_type"),
                    "relative_path": entry.get("relative_path"),
                    "expected_path": expected_path,
                    "size": expected_size,
                    "status": status_name,
                    "actual_path": actual_path,
                    "actual_size": actual_size,
                }
            )
        for resource in resource_entries:
            target_root = ""
            archive_path = ""
            actual_archive_path = ""
            error_info = {}
            try:
                target_root = _resource_install_root(resource)
                archive_path = _resource_archive_path(resource)
                # Listing packages must never start a lengthy installation.
                status_name = _resource_bundle_status(resource)
                actual_archive_path = _find_existing_resource_archive(resource, verify=False)
                if status_name == "install_failed":
                    error_info = _read_resource_install_error(resource, actual_archive_path)
            except Exception as error:
                status_name = "access_error"
                error_info = {"error_type": type(error).__name__, "message": str(error) or repr(error)}
                print(f"×资源包状态检查失败: {resource.get('file_name')}: {error_info['error_type']}: {error_info['message']}")
            resource_size = _normalize_expected_size(resource.get("size"))
            if status_name == "ok":
                non_missing_size += resource_size
            resource_statuses.append(
                {
                    "id": resource.get("id"),
                    "type": resource.get("type"),
                    "file_name": resource.get("file_name"),
                    "size": resource_size,
                    "sha256": resource.get("sha256"),
                    "install_path": target_root,
                    "status": status_name,
                    "archive_path": archive_path,
                    "actual_archive_path": actual_archive_path or "",
                    "error": error_info,
                    "required_paths": list(resource.get("required_paths", []) or []),
                }
            )
        completeness = 0.0
        if total_size > 0:
            completeness = (non_missing_size / total_size) * 100
        result.append(
            {
                "key": package_key,
                "id": package_info.get("id"),
                "name": package_name,
                "note": package_note,
                "min_launcher_version": package_info.get("min_launcher_version", ""),
                "info_links": get_package_info_links(package_info),
                "total_size": total_size,
                "present_size": non_missing_size,
                "completeness": completeness,
                "files": file_statuses,
                "resource_bundles": resource_statuses,
            }
        )
    return result


def _build_entry_index(packages):
    entry_index = {}
    for pkg in packages.values():
        for entry in iter_package_file_entries(pkg.get("files", [])):
            expected_path = entry.get("expected_path")
            if expected_path:
                entry_index[expected_path] = entry
    return entry_index


def _write_and_start_download(entries, resource_bundles=None):
    if resource_bundles is not None:
        _write_resource_download_list(resource_bundles)
    unique = {}
    for url, size in entries:
        if not url:
            continue
        if url not in unique or size < unique[url]:
            unique[url] = size
    if not unique:
        if resource_bundles:
            print("没有缺失单文件，开始处理资源包 / No missing files; processing resource bundles。")
            auto_download_missing_files_with_retry(max_threads=5)
        else:
            print("没有缺失文件需要下载！")
        return
    with open("downloadlist.txt", "w", encoding="utf-8") as f:
        for url, size in sorted(unique.items(), key=lambda x: x[1]):
            f.write(f"{url},{size}\n")
    print(f"{Fore.YELLOW}>>>下载列表已生成，开始下载（关闭窗口可中断）。<<<{Style.RESET_ALL}")
    auto_download_missing_files_with_retry(max_threads=5)


def download_missing_for_packages(package_ids):
    if package_ids is not None:
        package_ids = _filter_requested_package_ids(package_ids, packages)
        if not package_ids:
            return
    status_list = get_package_status(packages, package_ids)
    entry_index = _build_entry_index(packages)
    download_entries = []
    resource_downloads = []
    for pkg_status in status_list:
        for file_info in pkg_status.get("files", []):
            status_name = file_info.get("status")
            if status_name in ("ok", None):
                continue
            expected_path = file_info.get("expected_path")
            entry = entry_index.get(expected_path)
            if not entry:
                continue
            url = select_download_url(entry)
            size = select_download_size(entry)
            download_entries.append((url, size))
        for resource_info in pkg_status.get("resource_bundles", []):
            if resource_info.get("status") == "ok":
                continue
            for package_info in packages.values():
                if package_info.get("id") != pkg_status.get("id"):
                    continue
                for resource in iter_resource_bundle_entries(package_info.get("resource_bundles", [])):
                    if resource.get("id") == resource_info.get("id"):
                        resource_downloads.append(resource)
                        break
                break
    _write_and_start_download(download_entries, resource_downloads)


def download_files_by_expected_paths(expected_paths):
    cleaned = []
    for p in expected_paths:
        p = str(p).strip().strip(";")
        if p and p not in cleaned:
            cleaned.append(p)
    if not cleaned:
        print(f"{Fore.RED}△未指定要下载的文件{Style.RESET_ALL}")
        return
    entry_index = _build_entry_index(packages)
    status_list = get_package_status(packages, None)
    status_by_expected = {}
    for pkg_status in status_list:
        for file_info in pkg_status.get("files", []):
            expected_path = file_info.get("expected_path")
            if expected_path:
                status_by_expected[expected_path] = file_info.get("status")
    download_entries = []
    for expected_path in cleaned:
        entry = entry_index.get(expected_path)
        if not entry:
            print(f"{Fore.RED}△无法识别文件: {expected_path}{Style.RESET_ALL}")
            continue
        status_name = status_by_expected.get(expected_path)
        if status_name == "ok":
            print(f"{Fore.GREEN}√文件已存在: {expected_path}{Style.RESET_ALL}")
            continue
        url = select_download_url(entry)
        size = select_download_size(entry)
        if not url:
            print(f"{Fore.RED}△没有可用下载链接: {expected_path}{Style.RESET_ALL}")
            continue
        download_entries.append((url, size))
    _write_and_start_download(download_entries)

def delete_partial_files():
    global OBSOLETE_MODELS
    try:
        path_mapping = load_model_paths()
    except Exception as e:
        print(f"{Fore.RED}△路径配置加载失败: {str(e)}{Style.RESET_ALL}")
        return

    scan_dirs = []
    for category in MODEL_SCAN_CATEGORIES:
        scan_dirs.extend(path_mapping.get(category, []))

    total_size = 0
    files_found = False
    files_to_delete = []
    seen_files_to_delete = set()
    obsolete_files_found = []  # 新增废弃文件存储
    obsolete_basenames, obsolete_relpaths = _split_obsolete_specs(OBSOLETE_MODELS)

    for model_dir in scan_dirs:
        if not os.path.exists(model_dir):
            print(f"{Fore.YELLOW}△跳过不存在目录: {model_dir}{Style.RESET_ALL}")
            continue

        print(f"{Fore.CYAN}△扫描目录: {model_dir}{Style.RESET_ALL}")

        for root, _, files in os.walk(model_dir):
            for file in files:
                if ".partial" in file or ".corrupted" in file:
                    file_path = os.path.join(root, file)
                    key = os.path.normcase(os.path.normpath(file_path))
                    if key not in seen_files_to_delete:
                        seen_files_to_delete.add(key)
                        files_found = True
                        files_to_delete.append(file_path)
                        try:
                            total_size += os.path.getsize(file_path)
                        except:
                            pass
                file_path = os.path.join(root, file)
                if _matches_obsolete(file_path, file, obsolete_basenames, obsolete_relpaths, simplemodels_root):
                    obsolete_files_found.append(file_path)
                    files_found = True

    for package_info in packages.values():
        for resource in iter_resource_bundle_entries((package_info or {}).get("resource_bundles", [])):
            if not _resource_bundle_supported_by_launcher(resource):
                continue
            for archive_path in _resource_archive_candidates(resource):
                for suffix in (".partial", ".corrupted"):
                    cache_path = f"{archive_path}{suffix}"
                    if not os.path.isfile(cache_path):
                        continue
                    key = os.path.normcase(os.path.normpath(cache_path))
                    if key in seen_files_to_delete:
                        continue
                    seen_files_to_delete.add(key)
                    files_found = True
                    files_to_delete.append(cache_path)
                    try:
                        total_size += os.path.getsize(cache_path)
                    except OSError:
                        pass

    if files_found:
        if files_to_delete:
            print(f"{Fore.YELLOW}△以下未下载完或损坏的文件/资源包缓存将被删除：{Style.RESET_ALL}")
            for file_path in files_to_delete:
                print(f"- {file_path}")

        obsolete_total = sum(os.path.getsize(f) for f in obsolete_files_found if os.path.exists(f))

        if obsolete_files_found:
            print(f"\n{Fore.YELLOW}△以下废弃模型文件将被删除：{Style.RESET_ALL}")
            for file in obsolete_files_found:
                print(f"  {file}")
        all_files_to_delete = files_to_delete + obsolete_files_found

        print(f"{Fore.CYAN}△可清理的磁盘空间: {(total_size + obsolete_total) / (1024 * 1024):.2f} MB{Style.RESET_ALL}")
        print(f"{Fore.GREEN}△是否确认删除这些文件？(y/n): {Style.RESET_ALL}", flush=True)
        confirm = input()
        if confirm.lower() == 'y':
            success_count = 0
            for file_path in all_files_to_delete:
                try:
                    os.remove(file_path)
                    print(f"{Fore.GREEN}√已删除: {file_path}{Style.RESET_ALL}")
                    success_count += 1
                except Exception as e:
                    print(f"{Fore.RED}×删除失败[{file_path}]: {str(e)}{Style.RESET_ALL}")
            print(f"操作完成！成功删除 {success_count}/{len(all_files_to_delete)} 个文件")
        else:
            print(f"{Fore.RED}△删除操作已取消{Style.RESET_ALL}")
    else:
        print(">>>未找到需要删除的临时/损坏文件<<<")


def _find_obsolete_model_files():
    path_mapping = load_model_paths()

    scan_dirs = []
    for category in MODEL_SCAN_CATEGORIES:
        scan_dirs.extend(path_mapping.get(category, []))

    found = []
    obsolete_basenames, obsolete_relpaths = _split_obsolete_specs(OBSOLETE_MODELS)
    for model_dir in scan_dirs:
        if not os.path.exists(model_dir):
            continue
        for root, _, files in os.walk(model_dir):
            for file in files:
                file_path = os.path.join(root, file)
                if _matches_obsolete(file_path, file, obsolete_basenames, obsolete_relpaths, simplemodels_root):
                    found.append(file_path)
    return found


def _print_obsolete_models_report():
    try:
        obsolete_files = _find_obsolete_model_files()
    except Exception:
        return

    if not obsolete_files:
        return

    total_size = 0
    for file_path in obsolete_files:
        try:
            total_size += os.path.getsize(file_path)
        except Exception:
            pass

    print(f"\n{Fore.YELLOW}△发现以下可删除的废弃模型：{Style.RESET_ALL}")
    for file_path in obsolete_files:
        print(f"  {file_path}")
    print(f"{Fore.CYAN}※这些模型已被新版替代，可节省空间: {total_size/1024/1024/1024:.2f}GB{Style.RESET_ALL}")

def _load_comfyd_inputs_excludes(users_dir: str) -> set[str]:
    excludes: list[str] = ["welcome.png", "0.png", "1.png", "2.png", "3.png", "4.png", "5.png", "6.png", "7.png", "8.png", "9.png", "10.png",
    "11.png", "12.png", "13.png", "14.png", "audio_example.mp3", "example.jpg", "example.mp4", "example.png", "ghibi.png", "mask.mp4", "motion_signal.mp4",
    "papercut.png","ttm_example.jpeg", "白瓷雕像风格参考.webp", "人脸修复-风格参考-肖像摄影3.jpg"]
    config_path = os.path.join(str(users_dir), "config.txt")
    raw = ""
    try:
        raw = open(config_path, "r", encoding="utf-8").read()
    except Exception:
        try:
            raw = open(config_path, "r", encoding="gbk").read()
        except Exception:
            raw = ""
    if raw:
        try:
            config = json.loads(raw)
        except Exception:
            config = {}
        value = config.get("cleanup_comfyd_inputs_excludes")
        if isinstance(value, list):
            excludes.extend([str(x) for x in value if str(x).strip()])
    return {str(x).strip().lower() for x in excludes if str(x).strip()}

def delete_specific_image_files():
    """
    从相对路径查找并删除常见媒体文件（图片/动图/视频），支持排除列表。
    """
    users_dir = os.path.join(root_dir, "users")
    if not os.path.isdir(users_dir):
        users_dir = find_users_dir(os.path.dirname(os.path.abspath(__file__)))
    if not users_dir:
        print(f"{Fore.RED}△未找到 users 目录{Style.RESET_ALL}")
        return
    candidates = []
    for workspace_name in ("Local",):
        comfyd_inputs_dir = os.path.join(users_dir, workspace_name, "comfyd_inputs")
        if os.path.isdir(comfyd_inputs_dir):
            candidates.append(comfyd_inputs_dir)
    comfy_input_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "comfy", "input")
    if os.path.exists(comfy_input_dir):
        candidates.append(comfy_input_dir)
    if not candidates:
        print(f"{Fore.RED}△未找到可清理的输入目录{Style.RESET_ALL}")
        return

    print(f"{Fore.CYAN}△正在清理输入目录中的临时图片/视频缓存...{Style.RESET_ALL}")

    total_size = 0
    files_found = False
    files_to_delete = []
    allowed_exts = {
        ".png",
        ".webp",
        ".jpg",
        ".jpeg",
        ".gif",
        ".mp3",
        ".mp4",
        ".webm",
        ".mkv",
        ".mov",
        ".avi",
        ".m4v",
        ".wmv",
    }
    excludes = _load_comfyd_inputs_excludes(users_dir)

    for target_dir in candidates:
        for root, _, files in os.walk(target_dir):
            for file in files:
                if not file:
                    continue
                lower = file.lower()
                if lower in excludes:
                    continue
                _, ext = os.path.splitext(lower)
                if ext in allowed_exts:
                    files_found = True
                    file_path = os.path.join(root, file)
                    files_to_delete.append(file_path)
                    total_size += os.path.getsize(file_path)
    if files_found:
        print(f"{Fore.YELLOW}△以下临时图片/视频缓存文件将被删除：{Style.RESET_ALL}")
        for file_path in files_to_delete:
            print(f"- {file_path}")
        print(f"{Fore.CYAN}△可清理的磁盘空间: {total_size / (1024 * 1024):.2f} MB{Style.RESET_ALL}")
        print(f"{Fore.GREEN}△是否确认删除这些文件？(y/n): {Style.RESET_ALL}", flush=True)
        confirm = input()
        if confirm.lower() == 'y':
            for file_path in files_to_delete:
                try:
                    os.remove(file_path)
                    print(f"{Fore.GREEN}√已删除文件: {file_path}{Style.RESET_ALL}")
                except Exception as e:
                    print(f"{Fore.RED}△删除文件时出错: {file_path}, 错误原因: {e}{Style.RESET_ALL}")
        else:
            print(f"{Fore.RED}△删除操作已取消。{Style.RESET_ALL}")
    else:
        print(">>>未找到需要删除的临时图片/视频缓存<<<")
        print()

def delete_log_files():
    """
    删除与脚本所在位置一致的 logs 目录下的所有 .logs 文件
    """
    script_logs_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    root_logs_dir = os.path.join(root_dir, "logs")

    candidates = []
    if os.path.isdir(root_logs_dir):
        candidates.append(root_logs_dir)
    if os.path.isdir(script_logs_dir) and os.path.normcase(script_logs_dir) != os.path.normcase(root_logs_dir):
        candidates.append(script_logs_dir)

    if not candidates:
        print(f"{Fore.RED}△未找到指定日志目录: {root_logs_dir}{Style.RESET_ALL}")
        return

    print(f"{Fore.CYAN}△正在清理日志文件...{Style.RESET_ALL}")

    total_size = 0
    files_to_delete = []
    seen = set()

    for logs_dir in candidates:
        try:
            for root, _, files in os.walk(logs_dir):
                for file in files:
                    if not file.endswith(".log"):
                        continue
                    file_path = os.path.join(root, file)
                    key = os.path.normcase(os.path.normpath(file_path))
                    if key in seen:
                        continue
                    seen.add(key)
                    files_to_delete.append(file_path)
                    total_size += os.path.getsize(file_path)
        except Exception:
            continue

    if files_to_delete:
        print(f"{Fore.YELLOW}△以下日志文件将被删除：{Style.RESET_ALL}")
        for file_path in files_to_delete:
            print(f"- {file_path}")

        print(f"{Fore.CYAN}△可清理的磁盘空间: {total_size / (1024 * 1024):.2f} MB{Style.RESET_ALL}")
        print(f"{Fore.GREEN}△是否确认删除这些日志文件？(y/n): {Style.RESET_ALL}", flush=True)
        confirm = input()
        if confirm.lower() == 'y':
            for file_path in files_to_delete:
                try:
                    os.remove(file_path)
                    print(f"{Fore.GREEN}√已删除日志文件: {file_path}{Style.RESET_ALL}")
                except Exception as e:
                    print(f"{Fore.RED}△删除文件时出错: {file_path}, 错误原因: {e}{Style.RESET_ALL}")
        else:
            print(f"{Fore.RED}△删除操作已取消。{Style.RESET_ALL}")
    else:
        print(">>>未找到需要删除的日志文件<<<")
        print()

def download_file_with_resume(link, file_path, position, result_queue, max_retries=5, lock=None, expected_path=None, expected_total_size=None):
    partial_file_path = file_path + ".partial"
    expected_total_size = vosr2_model_files.download_size(link, expected_total_size)
    retries = 0
    while retries < max_retries:
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            if os.path.exists(partial_file_path) and not vosr2_model_files.is_vae_config_path(file_path):
                resume_size = os.path.getsize(partial_file_path)
                headers = {'Range': f"bytes={resume_size}-"}
            else:
                resume_size = 0
                headers = {}

            response = requests.get(link, stream=True, headers=headers, timeout=(30, 60))

            mode = 'ab' if resume_size > 0 else 'wb'
            try:
                total_size = int(expected_total_size) if expected_total_size is not None else 0
            except Exception:
                total_size = 0
            if total_size < 0:
                total_size = 0
            if response.status_code == 200:
                resume_size = 0
                mode = 'wb'
                header_size = int(response.headers.get('content-length', 0) or 0)
                if total_size <= 0 and header_size > 0:
                    total_size = header_size
            elif response.status_code == 206:
                content_range = response.headers.get('content-range', '')
                match = re.search(r'/(\d+)$', content_range)
                if total_size <= 0 and match:
                    total_size = int(match.group(1))
                else:
                    header_size = int(response.headers.get('content-length', 0) or 0)
                    if total_size <= 0 and header_size > 0:
                        total_size = header_size + resume_size
            else:
                header_size = int(response.headers.get('content-length', 0) or 0)
                if total_size <= 0 and header_size > 0:
                    total_size = header_size + resume_size

            block_size = 8192
            current_size = resume_size
            last_report_size = resume_size
            last_report_time = time.time()

            os.makedirs(os.path.dirname(file_path), exist_ok=True)

            start_time = time.time()
            last_update_time = start_time

            with open(partial_file_path, mode) as file, tqdm(
                    desc=os.path.basename(file_path),
                    total=total_size,
                    unit='iB',
                    unit_scale=True,
                    position=position,
                    initial=resume_size,
                    dynamic_ncols=True,
                    leave=False,
                    file=sys.stdout,
                    miniters=1,
                    mininterval=0.1,
                    disable=LAUNCHER_MODE
            ) as progress_bar:
                for data in response.iter_content(block_size):
                    chunk_len = len(data)
                    if not chunk_len:
                        continue
                    file.write(data)
                    progress_bar.update(chunk_len)
                    current_size += chunk_len

                    if expected_path and total_size > 0:
                        now = time.time()
                        size_delta = current_size - last_report_size
                        need_report = False
                        if current_size >= total_size:
                            need_report = True
                        elif size_delta >= max(total_size * 0.01, 1024 * 1024):
                            need_report = True
                        elif now - last_report_time >= 0.5:
                            need_report = True
                        if need_report and LAUNCHER_MODE:
                            print(f"__SIMPLEAI_PROGRESS__ {expected_path} {current_size} {total_size}", flush=True)
                            last_report_size = current_size
                            last_report_time = now

                    current_time = time.time()
                    if current_time - last_update_time > 60:
                        raise requests.exceptions.Timeout("下载超时，超过60秒没有数据")
                    last_update_time = current_time

                file.flush()
                os.fsync(file.fileno())

                downloaded_size = os.path.getsize(partial_file_path)
                if downloaded_size <= 0:
                    raise requests.exceptions.RequestException("文件大小校验失败：下载结果为空")
                if total_size > 0 and downloaded_size != total_size:
                    raise requests.exceptions.RequestException(f"文件大小校验失败：预期 {total_size} 字节，实际 {downloaded_size} 字节")
                if vosr2_model_files.vae_config_matches(partial_file_path, total_size, file_path) is False:
                    raise requests.exceptions.RequestException("VOSR2 VAE 配置校验失败 / VAE configuration checksum mismatch")

            final_file_path = os.path.normpath(file_path)
            partial_file_path = os.path.normpath(partial_file_path)
            pinned_sha = qwen4_unbound.checksum(link)
            if pinned_sha and calculate_sha256(partial_file_path).lower() != pinned_sha:
                os.remove(partial_file_path)
                raise requests.exceptions.RequestException("GGUF SHA256 校验失败")
            os.rename(partial_file_path, final_file_path)

            try:
                official_sha256 = None if pinned_sha else get_modelscope_file_sha256(link, verbose=False)
                if official_sha256:
                    local_sha256 = calculate_sha256(final_file_path)
                    if local_sha256.lower() != official_sha256.lower():
                        os.remove(final_file_path)
                        raise requests.exceptions.RequestException(f"SHA256校验失败 (预期: {official_sha256}, 实际: {local_sha256})")
            except Exception as e:
                if "SHA256校验失败" in str(e):
                    raise e

            tqdm.write(f"{Fore.GREEN}√下载完成：{final_file_path}{Style.RESET_ALL}")

            if lock:
                with lock:
                    remove_link_from_downloadlist(link)

            result_queue.put(True)
            return

        except (requests.exceptions.RequestException, requests.exceptions.Timeout) as e:
            tqdm.write(f"{Fore.RED}△下载失败，正在重试... 错误：{e}{Style.RESET_ALL}")
            retries += 1
            time.sleep(5)
        except Exception as e:
            tqdm.write(f"{Fore.RED}发生错误：{e}{Style.RESET_ALL}")
            result_queue.put(False)
            return

    tqdm.write(f"△下载链接失败：{link}")
    result_queue.put(False)

def remove_link_from_downloadlist(link):
    """
    删除下载列表中已成功下载的条目
    :param link: 下载链接
    :return: None
    """
    with open("downloadlist.txt", "r") as f:
        lines = f.readlines()

    with open("downloadlist.txt", "w") as f:
        for line in lines:
            if link.strip() not in line.strip():
                f.write(line)
def trigger_manual_download():
    """手动触发指定文件下载"""
    path_mapping = load_model_paths()

    for link in MANUAL_DOWNLOAD_LIST:
        if "SimpleModels/" in link:
            path_part = link.split("SimpleModels/", 1)[1]
            path_parts = path_part.split('/')
            path_type = path_parts[0]
            rel_path = '/'.join(path_parts[1:])
        else:
            continue

        sorted_base_dir = sorted(
            _get_download_base_dirs(path_type, path_mapping),
            key=lambda x: (
                0 if "SimpleModels" in x else
                1 if any(part == "models" for part in x.split(os.sep)) else 2,
                x
            )
        )

        target_base_dir = None
        for base_dir in sorted_base_dir:
            if os.path.exists(base_dir):
                target_base_dir = base_dir
                break
        if not target_base_dir:
            for base_dir in sorted_base_dir:
                if not _path_drive_available(base_dir):
                    continue
                try:
                    os.makedirs(base_dir, exist_ok=True)
                    target_base_dir = base_dir
                    break
                except Exception:
                    continue
        if not target_base_dir:
            continue

        file_name = os.path.basename(link)
        save_path = os.path.join(target_base_dir, rel_path)

        if os.path.exists(save_path):
            print(f"{Fore.GREEN}△文件已存在，跳过下载: {save_path}{Style.RESET_ALL}")
            continue

        print(f"{Fore.CYAN}△开始下载: {file_name}{Style.RESET_ALL}")
        result_queue = queue.Queue()
        expected_path = None
        if link in url_index:
            path_type, rel_path = url_index[link]
            expected_path = f"{path_type}/{rel_path}"
        download_file_with_resume(link, save_path, 0, result_queue, expected_path=expected_path)

def auto_download_missing_files_with_retry(max_threads=5):
    resource_success_count, resource_fail_count, resource_deferred_count = _download_pending_resource_bundles()
    if not os.path.exists("downloadlist.txt"):
        if resource_success_count:
            print("√资源包处理完成 / Resource bundle processing completed")
        if resource_fail_count:
            print(f"△资源包处理失败：{resource_fail_count}个 / Resource bundle processing failed: {resource_fail_count}")
        if resource_deferred_count:
            print(f"△有{resource_deferred_count}个资源包等待启动器升级后处理")
        if not resource_success_count and not resource_fail_count and not resource_deferred_count:
            print("未找到 'downloadlist.txt' 文件。")
        elif resource_success_count and not resource_fail_count and not resource_deferred_count and not LAUNCHER_MODE:
            validate_files(packages)
        return

    with open("downloadlist.txt", "r") as f:
        links = f.readlines()

    if not links:
        if resource_success_count:
            print("√资源包处理完成 / Resource bundle processing completed")
        if resource_fail_count:
            print(f"△资源包处理失败：{resource_fail_count}个 / Resource bundle processing failed: {resource_fail_count}")
        if resource_deferred_count:
            print(f"△有{resource_deferred_count}个资源包等待启动器升级后处理")
        if not resource_success_count and not resource_fail_count and not resource_deferred_count:
            print("没有缺失文件需要下载！")
        elif resource_success_count and not resource_fail_count and not resource_deferred_count and not LAUNCHER_MODE:
            validate_files(packages)
        return

    path_mapping = load_model_paths()
    url_index = build_url_index(packages)
    result_queue = queue.Queue()
    lock = threading.Lock()

    task_queue = queue.Queue()
    # position 不再直接使用索引，而是通过 Slot 机制动态分配
    for index, line in enumerate(links):
        task_queue.put(line.strip())

    # 创建可用 Slot 队列，限制同时显示的进度条数量等于线程数
    position_slots = queue.Queue()
    for i in range(max_threads):
        position_slots.put(i)

    def worker():
        while not task_queue.empty():
            try:
                line = task_queue.get_nowait()

                # 获取一个可用的 Slot 用于显示进度条
                try:
                    position = position_slots.get(timeout=30)
                except queue.Empty:
                    # 理论上不应发生，但作为防守
                    position = 0 

                link, size_str = line.rsplit(',', 1)
                expected_total_size = int(size_str)
                size_mb = expected_total_size / (1024 * 1024)

                # 使用 tqdm.write 避免破坏进度条
                tqdm.write(f"{Fore.CYAN}▶ 正在下载: {link} ({size_mb:.1f}MB){Style.RESET_ALL}")

                path_type = "default"
                rel_path = os.path.basename(link)
                if link in url_index:
                    path_type, rel_path = url_index[link]
                elif link.startswith(CURRENT_DOWNLOAD_PREFIX) and "SimpleModels/" in link:
                    path_part = link.split("SimpleModels/", 1)[1].strip("/")
                    path_parts = path_part.split("/", 1)
                    path_type = path_parts[0] if path_parts else "default"
                    rel_path = path_parts[1] if len(path_parts) > 1 else os.path.basename(path_part)
                else:
                    url_parts = link.split('/')
                    possible_types = ["checkpoints", "loras", "controlnet", "embeddings", "vae", "inpaint", "ipadapter", "diffusion_models", "text_encoders", "clip", "clip_vision", "upscale_models", "sam3dbody", "birefnet", "sharp"]
                    for part in url_parts:
                        if part.lower() in possible_types:
                            path_type = part.lower()
                            break
                    rel_path = os.path.basename(link)

                sorted_base_dir = sorted(
                    _get_download_base_dirs(path_type, path_mapping),
                    key=lambda x: (
                        0 if "SimpleModels" in x else
                        1 if any(part == "models" for part in x.split(os.sep)) else
                        2,
                        x
                    )
                )
                if not sorted_base_dir:
                    sorted_base_dir = [os.path.join(simplemodels_root, path_type)]
                if path_type == "LLM":
                    sorted_base_dir = qwen4_unbound.package_dirs(sorted_base_dir, rel_path)

                target_base_dir = None
                for base_dir in sorted_base_dir:
                    if os.path.exists(base_dir):
                        target_base_dir = base_dir
                        break

                if not target_base_dir:
                    default_base_dir = os.path.join(simplemodels_root, path_type)
                    if ensure_model_root_exists(simplemodels_root) and not sorted_base_dir:
                        try:
                            os.makedirs(default_base_dir, exist_ok=True)
                            target_base_dir = default_base_dir
                            tqdm.write(f"{Fore.YELLOW}△自动创建缺失目录: {target_base_dir}{Style.RESET_ALL}")
                        except Exception:
                            target_base_dir = None

                if not target_base_dir:
                    for base_dir in sorted_base_dir:
                        if not _path_drive_available(base_dir):
                            continue
                        try:
                            os.makedirs(base_dir, exist_ok=True)
                            target_base_dir = base_dir
                            tqdm.write(f"{Fore.YELLOW}△自动创建缺失目录: {target_base_dir}{Style.RESET_ALL}")
                            break
                        except Exception:
                            continue

                if not target_base_dir:
                    tqdm.write(f"{Fore.RED}×未找到可用的下载目录（已跳过不可用盘符）: {path_type}{Style.RESET_ALL}")
                    position_slots.put(position)
                    task_queue.task_done()
                    continue

                rel_path_local = rel_path.replace("/", os.sep)
                file_name = os.path.basename(rel_path_local)
                file_sub_dir = os.path.dirname(rel_path_local)
                save_dir = os.path.join(target_base_dir, file_sub_dir)
                file_path = os.path.join(save_dir, file_name)
                expected_path = None
                if link in url_index:
                    path_type, rel_path = url_index[link]
                    expected_path = f"{path_type}/{rel_path}"
                download_file_with_resume(link, file_path, position, result_queue, 5, lock, expected_path=expected_path, expected_total_size=expected_total_size)

                # 下载完成（无论成功失败），归还 Slot
                position_slots.put(position)
                task_queue.task_done()
            except queue.Empty:
                break

    threads = []
    for _ in range(max_threads):
        t = threading.Thread(target=worker)
        t.start()
        threads.append(t)

    task_queue.join()

    success_count = 0
    fail_count = 0

    while not result_queue.empty():
        success = result_queue.get()
        if success:
            success_count += 1
        else:
            fail_count += 1

    print(f"√下载成功：{success_count}个")
    print(f"×下载失败：{fail_count}个")

    remaining_resources = _load_resource_download_list()
    if fail_count == 0:
        if os.path.exists("downloadlist.txt"):
            os.remove("downloadlist.txt")
        if resource_fail_count:
            print(f"△资源包处理失败：{resource_fail_count}个 / Resource bundle processing failed: {resource_fail_count}")
        if resource_deferred_count:
            print(f"△有{resource_deferred_count}个资源包等待启动器升级后处理")
        if remaining_resources:
            if success_count > 0:
                print("√单文件下载完成，但仍有资源包等待后续处理")
        elif success_count > 0 or resource_success_count > 0:
            print("√下载与资源包安装完成 / Downloads and resource installation completed")
            if not LAUNCHER_MODE:
                print("√下载完成，执行重新检测")
                validate_files(packages)
    else:
        print(
            f"△有{fail_count}个文件、{resource_fail_count}个资源包处理失败，"
            "请检查网络连接或手动处理 / Please check the network or retry manually。"
        )
        if resource_deferred_count:
            print(f"△有{resource_deferred_count}个资源包等待启动器升级后处理")

def get_download_links_for_package(packages, download_list_path):
    """
    根据 packages 中的 files 列表生成路径，并与 downloadlist.txt 中的需求进行比对，
    更新 downloadlist.txt 中需要下载的文件，只保留 files 中有的文件链接。
    """
    packages = filter_packages_by_launcher_version(packages, report_unsupported=True)
    if not packages:
        return []

    resource_downloads = []
    for package_info in packages.values():
        for resource in iter_resource_bundle_entries(package_info.get("resource_bundles", [])):
            if not is_resource_bundle_installed(resource):
                _install_local_resource_bundle(resource)
            if _resource_bundle_status(resource) != "ok":
                resource_downloads.append(resource)
    _write_resource_download_list(resource_downloads)

    if not os.path.exists(download_list_path):
        if resource_downloads:
            print(f"{Fore.YELLOW}>>>没有单文件下载清单，已准备资源包下载 / Resource bundle list prepared。<<<{Style.RESET_ALL}")
        else:
            print(f"{Fore.RED}>>>downloadlist.txt不存在，输入【R】重新检测<<<{Style.RESET_ALL}")
        return []

    with open(download_list_path, "r") as f:
        existing_links = [line.strip().split(",")[0] for line in f.readlines()]

    allowed_links = {}
    for package_info in packages.values():
        for entry in iter_package_file_entries(package_info.get("files", [])):
            link = select_download_url(entry)
            if link:
                allowed_links[link] = select_download_size(entry)

    valid_files = []
    added_links = set()
    with open(download_list_path, "r") as f:
        existing_lines = [line.strip() for line in f.readlines()]

    for line in existing_lines:
        existing_link = line.split(",")[0]
        if existing_link in allowed_links and existing_link in existing_links and existing_link not in added_links:
            valid_files.append((existing_link, allowed_links[existing_link]))
            added_links.add(existing_link)

    valid_files = sorted(valid_files, key=lambda x: x[1])

    with open(download_list_path, "w") as f:
        for link, size in valid_files:
            f.write(f"{link},{size}\n")

    print(f"{Fore.YELLOW}>>>下载列表已更新，开始下载（关闭窗口可中断）。<<<{Style.RESET_ALL}")

    return valid_files

def delete_package(package_name, packages):
    """删除指定模型包文件（基于config路径配置）"""
    try:
        path_mapping = load_model_paths()
    except Exception as e:
        print(f"{Fore.RED}× 路径配置加载失败: {str(e)}{Style.RESET_ALL}")
        return

    if package_name not in packages:
        print(f"{Fore.RED}× 无效的模型包名称！{Style.RESET_ALL}")
        return

    package = packages[package_name]
    if not _package_supported_by_launcher(package):
        _print_launcher_upgrade_required(package)
        return
    print(f"\n{Fore.CYAN}△ 开始处理模型包：{package['name']}{Style.RESET_ALL}")
    resource_delete_candidates, shared_resources = _resource_delete_candidates(
        package_name,
        package,
        packages,
    )

    file_refs = defaultdict(set)
    for pkg_name, pkg_info in packages.items():
        for entry in iter_package_file_entries(pkg_info.get("files", [])):
            file_type = entry["path_type"]
            rel_path = entry["relative_path"].replace("/", os.sep)
            candidate_paths = set()
            for base_dir in path_mapping.get(file_type, []):
                candidate_paths.add(os.path.join(base_dir, rel_path))
            candidate_paths.add(os.path.join(simplemodels_root, file_type, rel_path))
            for full_path in candidate_paths:
                if os.path.exists(full_path):
                    file_refs[full_path].add(pkg_name)

    delete_candidates: set[str] = set()
    shared_files: set[str] = set()

    for entry in iter_package_file_entries(package.get("files", [])):
        file_type = entry["path_type"]
        rel_path = entry["relative_path"].replace("/", os.sep)
        candidate_paths = set()
        for base_dir in path_mapping.get(file_type, []):
            candidate_paths.add(os.path.join(base_dir, rel_path))
        candidate_paths.add(os.path.join(simplemodels_root, file_type, rel_path))
        for full_path in candidate_paths:
            if not os.path.exists(full_path):
                continue
            if len(file_refs[full_path]) == 1 and package_name in file_refs[full_path]:
                delete_candidates.add(full_path)
            else:
                shared_files.add(full_path)

    delete_candidates.update(resource_delete_candidates)

    if shared_files:
        print(f"\n{Fore.YELLOW}△ 以下文件被其他模型包共享：{Style.RESET_ALL}")
        for path in sorted(shared_files):
            print(f"  {path}")

    if shared_resources:
        print(f"\n{Fore.YELLOW}△ 以下资源包目录或缓存被其他模型包共享：{Style.RESET_ALL}")
        for path in sorted(shared_resources):
            print(f"  {path}")

    if delete_candidates:
        print(f"\n{Fore.YELLOW}△ 以下孤立文件或资源包目录将被删除：{Style.RESET_ALL}")
        total_size = 0
        for path in sorted(delete_candidates):
            size = _path_size_bytes(path)
            if size > 0:
                print(f"  {path} ({size/1024/1024:.1f}MB)")
                total_size += size
            else:
                print(f"  {path} (大小未知)")

        print(f"{Fore.CYAN}△ 总计释放空间: {total_size/1024/1024/1024:.2f}GB{Style.RESET_ALL}")

        print(f"\n{Fore.GREEN}是否确认删除？(y/n): {Style.RESET_ALL}", flush=True)
        confirm = input()
        if confirm.lower() == 'y':
            success = 0
            for path in sorted(delete_candidates):
                try:
                    _remove_resource_path(path)
                    print(f"{Fore.GREEN}✓ 已删除: {path}{Style.RESET_ALL}")
                    success += 1
                except Exception as e:
                    print(f"{Fore.RED}× 删除失败: {path} ({str(e)}){Style.RESET_ALL}")

            print(f"\n{Fore.GREEN}✓ 模型包{package['name']}的孤立文件和资源包目录已清除{Style.RESET_ALL}")
            if not LAUNCHER_MODE:
                validate_files(packages)
        else:
            print(f"{Fore.BLUE}× 操作已取消{Style.RESET_ALL}")
    else:
        print(f"{Fore.BLUE}△ 未找到可安全删除的文件或资源包目录{Style.RESET_ALL}")

def delete_package_force(package_name, packages):
    """强制删除指定模型包文件（不检查关联性）"""
    try:
        path_mapping = load_model_paths()
    except Exception as e:
        print(f"{Fore.RED}× 路径配置加载失败: {str(e)}{Style.RESET_ALL}")
        return

    if package_name not in packages:
        print(f"{Fore.RED}× 无效的模型包名称！{Style.RESET_ALL}")
        return

    package = packages[package_name]
    if not _package_supported_by_launcher(package):
        _print_launcher_upgrade_required(package)
        return
    print(f"\n{Fore.RED}!!! 正在执行强制删除操作 !!!{Style.RESET_ALL}")
    print(f"{Fore.CYAN}△ 开始处理模型包：{package['name']}{Style.RESET_ALL}")
    resource_delete_candidates, _ = _resource_delete_candidates(
        package_name,
        package,
        packages,
        force=True,
    )

    delete_candidates: set[str] = set()

    for entry in iter_package_file_entries(package.get("files", [])):
        file_type = entry["path_type"]
        rel_path = entry["relative_path"].replace("/", os.sep)
        candidate_paths = set()
        for base_dir in path_mapping.get(file_type, []):
            candidate_paths.add(os.path.join(base_dir, rel_path))
        candidate_paths.add(os.path.join(simplemodels_root, file_type, rel_path))
        for full_path in candidate_paths:
            if os.path.exists(full_path):
                delete_candidates.add(full_path)

    delete_candidates.update(resource_delete_candidates)

    if delete_candidates:
        print(f"\n{Fore.RED}△ 以下文件或资源包目录将被【强制删除】（不检查其他模型包依赖）：{Style.RESET_ALL}")
        total_size = 0
        for path in sorted(delete_candidates):
            size = _path_size_bytes(path)
            if size > 0:
                print(f"  {path} ({size/1024/1024:.1f}MB)")
                total_size += size
            else:
                print(f"  {path} (大小未知)")

        print(f"{Fore.CYAN}△ 总计释放空间: {total_size/1024/1024/1024:.2f}GB{Style.RESET_ALL}")

        print(f"\n{Fore.RED}此操作不可逆且可能破坏其他模型包完整性，是否确认强制删除？(输入 'force' 确认): {Style.RESET_ALL}", flush=True)
        confirm = input().lower()
        if confirm == 'force':
            success = 0
            for path in sorted(delete_candidates):
                try:
                    _remove_resource_path(path)
                    print(f"{Fore.GREEN}✓ 已删除: {path}{Style.RESET_ALL}")
                    success += 1
                except Exception as e:
                    print(f"{Fore.RED}× 删除失败: {path} ({str(e)}){Style.RESET_ALL}")

            print(f"\n{Fore.GREEN}✓ 模型包{package['name']}的文件和资源包目录已强制清除{Style.RESET_ALL}")
            if not LAUNCHER_MODE:
                validate_files(packages)
        else:
            print(f"{Fore.BLUE}× 操作已取消{Style.RESET_ALL}")
    else:
        print(f"{Fore.BLUE}△ 未找到该模型包的任何文件{Style.RESET_ALL}")

def get_gpu_arch_str():
    """获取GPU架构字符串，如sm120等"""
    try:
        import torch
        if torch.cuda.is_available():
            major, minor = torch.cuda.get_device_capability(0)
            arch_str = f"sm{major}{minor}"
            return arch_str
        else:
            return "cpu"
    except Exception as e:
        print(f"获取GPU架构失败: {e}", file=sys.stderr)
        return "cpu"

def filter_packages_by_gpu_arch(packages):
    """
    根据GPU架构过滤package
    - 当sm120时，只显示带fp4的package和其他无标识package
    - 当不等于sm120且高于10系显卡时，只显示带int4的package和其他无标识package
    - 对于10系及以下显卡，只显示无标识package
    """
    # 获取GPU架构
    gpu_arch = get_gpu_arch_str()
    filtered_packages = {}

    is_legacy_gpu = False
    if gpu_arch.startswith('sm'):
        try:
            arch_number = int(gpu_arch[2:])
            # 计算能力<=61的视为10系及以下显卡
            is_legacy_gpu = arch_number <= 61
        except ValueError:
            pass

    for package_key, package_info in packages.items():
        package_name = package_info["name"]

        has_int4 = 'int4' in package_name.lower()
        has_fp4 = 'fp4' in package_name.lower()

        # 10系及以下显卡特殊处理：只保留无标识package
        if is_legacy_gpu:
            if not has_int4 and not has_fp4:
                filtered_packages[package_key] = package_info
        else:
            if has_int4 and has_fp4:
                continue

            if gpu_arch == 'sm120':
                if has_fp4 or (not has_int4 and not has_fp4):
                    filtered_packages[package_key] = package_info
            else:
                if has_int4 or (not has_int4 and not has_fp4):
                    filtered_packages[package_key] = package_info

    return filter_packages_by_launcher_version(filtered_packages)

packages = {'base_package': {'id': 1,
                  'name': '[1]基础组件模型包[建议补全]',
                  'note': '包含运行所需中小型组件、预处理器、放大模型、翻译器',
                  'files': ['upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                            'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors',
                            'controlnet,parsing_bisenet.pth,53289463,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_bisenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_bisenet.pth',
                            'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                            'clip_vision,clip_vision_h.safetensors,1264219396,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/clip_vision/clip_vision_h.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/clip_vision/clip_vision_h.safetensors',
                            'clip_vision,wd-eva02-tagger-2026-canary-onnx-v2.onnx,1309248037,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/clip_vision/wd-eva02-tagger-2026-canary-onnx-v2.onnx,https://huggingface.co/Misaka41Z/wd-eva02-tagger-2026-canary-onnx-v2/resolve/main/model.onnx',
                            'clip_vision,wd-eva02-tagger-2026-canary-onnx-v2.csv,467782,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/clip_vision/wd-eva02-tagger-2026-canary-onnx-v2.csv,https://huggingface.co/Misaka41Z/wd-eva02-tagger-2026-canary-onnx-v2/resolve/main/selected_tags.csv',
                            'clip_vision,clip-vit-large-patch14/merges.txt,524619,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/clip-vit-large-patch14/merges.txt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/clip-vit-large-patch14/merges.txt',
                            'clip_vision,clip-vit-large-patch14/special_tokens_map.json,389,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/clip-vit-large-patch14/special_tokens_map.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/clip-vit-large-patch14/special_tokens_map.json',
                            'clip_vision,clip-vit-large-patch14/tokenizer_config.json,905,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/clip-vit-large-patch14/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/clip-vit-large-patch14/tokenizer_config.json',
                            'clip_vision,clip-vit-large-patch14/vocab.json,961143,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/clip-vit-large-patch14/vocab.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/clip-vit-large-patch14/vocab.json',
                            'configs,anything_v3.yaml,1933,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/anything_v3.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/anything_v3.yaml',
                            'configs,v1-inference.yaml,1873,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v1-inference.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v1-inference.yaml',
                            'configs,v1-inference_clip_skip_2.yaml,1933,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v1-inference_clip_skip_2.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v1-inference_clip_skip_2.yaml',
                            'configs,v1-inference_clip_skip_2_fp16.yaml,1956,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v1-inference_clip_skip_2_fp16.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v1-inference_clip_skip_2_fp16.yaml',
                            'configs,v1-inference_fp16.yaml,1896,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v1-inference_fp16.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v1-inference_fp16.yaml',
                            'configs,v1-inpainting-inference.yaml,1992,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v1-inpainting-inference.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v1-inpainting-inference.yaml',
                            'configs,v2-inference-v.yaml,1815,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v2-inference-v.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v2-inference-v.yaml',
                            'configs,v2-inference-v_fp32.yaml,1816,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v2-inference-v_fp32.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v2-inference-v_fp32.yaml',
                            'configs,v2-inference.yaml,1789,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v2-inference.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v2-inference.yaml',
                            'configs,v2-inference_fp32.yaml,1790,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v2-inference_fp32.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v2-inference_fp32.yaml',
                            'configs,v2-inpainting-inference.yaml,4450,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/configs/v2-inpainting-inference.yaml,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/configs/v2-inpainting-inference.yaml',
                            'controlnet,detection_Resnet50_Final.pth,109497761,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/detection_Resnet50_Final.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/detection_Resnet50_Final.pth',
                            'controlnet,fooocus_ip_negative.safetensors,65616,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/fooocus_ip_negative.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/fooocus_ip_negative.safetensors',
                            'controlnet,parsing_parsenet.pth,85331193,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_parsenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_parsenet.pth',
                            'controlnet,lllyasviel/Annotators/body_pose_model.pth,209267595,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/body_pose_model.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/body_pose_model.pth',
                            'controlnet,lllyasviel/Annotators/facenet.pth,153718792,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/facenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/facenet.pth',
                            'controlnet,lllyasviel/Annotators/hand_pose_model.pth,147341049,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/hand_pose_model.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/hand_pose_model.pth',
                            'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl',
                            'controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                            'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx',
                            'inpaint,fooocus_inpaint_head.pth,52602,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/fooocus_inpaint_head.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/fooocus_inpaint_head.pth',
                            'grounding-dino,groundingdino_swint_ogc.pth,693997677,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/groundingdino_swint_ogc.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/groundingdino_swint_ogc.pth',
                            'grounding-dino,GroundingDINO_SwinT_OGC.cfg.py,1006,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/inpaint/GroundingDINO_SwinT_OGC.cfg.py,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/GroundingDINO_SwinT_OGC.cfg.py',
                            'inpaint,isnet-anime.onnx,176069933,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/isnet-anime.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/isnet-anime.onnx',
                            'inpaint,isnet-general-use.onnx,178648008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/isnet-general-use.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/isnet-general-use.onnx',
                            'sams,sam_vit_b_01ec64.pth,375042383,0,https://www.modelscope.cn/models/muse/sam_vit_b_01ec64/resolve/master/sam_vit_b_01ec64.pth,https://huggingface.co/mashb1t/misc/resolve/main/sam_vit_b_01ec64.pth',
                            'sams,sam_vit_l_0b3195.pth,1249524607,0,https://www.modelscope.cn/models/muse/sam_vit_l_0b3195/resolve/master/sam_vit_l_0b3195.pth,https://huggingface.co/mashb1t/misc/resolve/main/sam_vit_l_0b3195.pth',
                            'inpaint,silueta.onnx,44173029,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/silueta.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/silueta.onnx',
                            'inpaint,u2net.onnx,175997641,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/u2net.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/u2net.onnx',
                            'inpaint,u2netp.onnx,4574861,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/u2netp.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/u2netp.onnx',
                            'inpaint,u2net_cloth_seg.onnx,176194565,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/u2net_cloth_seg.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/u2net_cloth_seg.onnx',
                            'inpaint,u2net_human_seg.onnx,175997641,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/u2net_human_seg.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/u2net_human_seg.onnx',
                            'llms,bert-base-uncased/config.json,570,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/bert-base-uncased/config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/bert-base-uncased/config.json',
                            'llms,bert-base-uncased/model.safetensors,440449768,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/bert-base-uncased/model.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/bert-base-uncased/model.safetensors',
                            'llms,bert-base-uncased/tokenizer.json,466062,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/bert-base-uncased/tokenizer.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/bert-base-uncased/tokenizer.json',
                            'llms,bert-base-uncased/tokenizer_config.json,28,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/bert-base-uncased/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/bert-base-uncased/tokenizer_config.json',
                            'llms,bert-base-uncased/vocab.txt,231508,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/bert-base-uncased/vocab.txt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/bert-base-uncased/vocab.txt',
                            'llms,Helsinki-NLP/opus-mt-zh-en/config.json,1394,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/config.json',
                            'llms,Helsinki-NLP/opus-mt-zh-en/generation_config.json,293,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/generation_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/generation_config.json',
                            'llms,Helsinki-NLP/opus-mt-zh-en/metadata.json,1477,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/metadata.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/metadata.json',
                            'llms,Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin,312087009,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin',
                            'llms,Helsinki-NLP/opus-mt-zh-en/source.spm,804677,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/source.spm,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/source.spm',
                            'llms,Helsinki-NLP/opus-mt-zh-en/target.spm,806530,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/target.spm,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/target.spm',
                            'llms,Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json,44,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json',
                            'llms,Helsinki-NLP/opus-mt-zh-en/vocab.json,1617902,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/vocab.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/vocab.json',
                            'llms,superprompt-v1/config.json,1512,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/config.json',
                            'llms,superprompt-v1/generation_config.json,142,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/generation_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/generation_config.json',
                            'llms,superprompt-v1/model.safetensors,307867048,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/model.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/model.safetensors',
                            'llms,superprompt-v1/README.md,3661,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/README.md,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/README.md',
                            'llms,superprompt-v1/spiece.model,791656,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/spiece.model,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/spiece.model',
                            'llms,superprompt-v1/tokenizer.json,2424064,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/tokenizer.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/tokenizer.json',
                            'llms,superprompt-v1/tokenizer_config.json,2539,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/superprompt-v1/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/superprompt-v1/tokenizer_config.json',
                            'rembg,RMBG-1.4.pth,176718373,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/rembg/RMBG-1.4.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/rembg/RMBG-1.4.pth',
                            'vae_approx,vaeapp_sd15.pth,213777,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae_approx/vaeapp_sd15.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae_approx/vaeapp_sd15.pth',
                            'vae_approx,xl-to-v1_interposer-v4.0.safetensors,5667280,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae_approx/xl-to-v1_interposer-v4.0.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae_approx/xl-to-v1_interposer-v4.0.safetensors',
                            'vae_approx,xlvaeapp.pth,213777,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae_approx/xlvaeapp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae_approx/xlvaeapp.pth',
                            'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                            'ultralytics,bbox/face_yolov8m.pt,52026019,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/ultralytics/bbox/face_yolov8m.pt,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/ultralytics/bbox/face_yolov8m.pt',
                            'ultralytics,bbox/hand_yolov8s.pt,22507643,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/ultralytics/bbox/hand_yolov8s.pt,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/ultralytics/bbox/hand_yolov8s.pt'],
                  'info_links': [],
                  'preset_sample': []},
 'Qwen3_package': {'id': 2,
                   'name': '[2]Qwen3.5-9B反推扩展包',
                   'note': 'Qwen3.5本地多模态模型[反推、翻译、扩写]-默认模型[Q4_K_M]|显存需求：★★★ 速度：★★',
                   'files': ['LLM,Huihui-Qwen3.5-9B-abliterated/Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf,5627045248,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/LLM/Huihui-Qwen3.5-9B-abliterated/Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf,https://huggingface.co/mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF/resolve/main/Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf',
                             'LLM,Huihui-Qwen3.5-9B-abliterated/Huihui-Qwen3.5-9B-abliterated.mmproj-Q8_0.gguf,624229760,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/LLM/Huihui-Qwen3.5-9B-abliterated/Huihui-Qwen3.5-9B-abliterated.mmproj-Q8_0.gguf,https://huggingface.co/mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF/resolve/main/Huihui-Qwen3.5-9B-abliterated.mmproj-Q8_0.gguf'],
                   'info_links': ['https://modelscope.cn/models/Qwen/Qwen3.5-9B'],
                   'preset_sample': []},
 'z-image_package': {'id': 3,
                  'name': '[3]造相Z-Image-Turbo预置包',
                 'note': 'Z-image-Turbo-默认模型[Z-image-Turbo-int8]|显存需求：★★☆ 速度：★★★',
                 'files': ['diffusion_models,z_image_turbo_int8_convrot.safetensors,6201001296,0,https://modelscope.cn/models/Comfy-Org/z_image_turbo/resolve/master/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors',
                            'text_encoders,qwen_3_4b.safetensors,8044982048,0,https://www.modelscope.cn/models/VerStella/z_image_turbo_comfyui/resolve/master/split_files/text_encoders/qwen_3_4b.safetensors,https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors',
                            'model_patches,Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2601-8steps.safetensors,2016627488,0,https://www.modelscope.cn/models/PAI/Z-Image-Turbo-Fun-Controlnet-Union-2.1/resolve/master/Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2601-8steps.safetensors,https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1/resolve/main/Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2601-8steps.safetensors',
                            'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                            'upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                            'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors',
                            'controlnet,parsing_bisenet.pth,53289463,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_bisenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_bisenet.pth',
                            'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                            'controlnet,parsing_parsenet.pth,85331193,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_parsenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_parsenet.pth',
                            'controlnet,lllyasviel/Annotators/body_pose_model.pth,209267595,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/body_pose_model.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/body_pose_model.pth',
                            'controlnet,lllyasviel/Annotators/facenet.pth,153718792,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/facenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/facenet.pth',
                            'controlnet,lllyasviel/Annotators/hand_pose_model.pth,147341049,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/hand_pose_model.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/hand_pose_model.pth',
                            'controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                            'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx'],
                  'info_links': ['https://modelscope.cn/models/Tongyi-MAI/Z-Image-Turbo'],
                  'preset_sample': []},
 'zit_ttp_package': {'id': 4,
                     'name': '[4]Z-Image-Turbo TTP超清放大扩展包',
                     'note': 'Z-Image-Turbo TTP超清放大|显存需求：★★★ 速度：★★',
                    'files': ['diffusion_models,z_image_turbo_int8_convrot.safetensors,6201001296,0,https://modelscope.cn/models/Comfy-Org/z_image_turbo/resolve/master/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors',
                               'text_encoders,qwen_3_4b.safetensors,8044982048,0,https://www.modelscope.cn/models/VerStella/z_image_turbo_comfyui/resolve/master/split_files/text_encoders/qwen_3_4b.safetensors,https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors',
                               'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                               'vae,UltraFlux-vae_v1.safetensors,335306212,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/vae/UltraFlux-vae_v1.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/vae/UltraFlux-vae_v1.safetensors',
                               'SEEDVR2,ema_vae_fp16.safetensors,501324814,0,https://www.modelscope.cn/models/numz/SeedVR2_comfyUI/resolve/master/ema_vae_fp16.safetensors,https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/ema_vae_fp16.safetensors',
                               'SEEDVR2,seedvr2_ema_3b_fp16.safetensors,6783018808,0,https://www.modelscope.cn/models/numz/SeedVR2_comfyUI/resolve/master/seedvr2_ema_3b_fp16.safetensors,https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_3b_fp16.safetensors'],
                     'info_links': ['https://modelscope.cn/models/Tongyi-MAI/Z-Image-Turbo',
                                    'https://modelscope.cn/models/numz/SeedVR2_comfyUI'],
                     'preset_sample': []},
 'qwen_aio_package': {'id': 5,
                      'name': '[5]Qwen-Image 2512全功能预置包',
                      'note': 'Qwen-Image 2512全功能预置包|显存需求：★★★★★ 速度：★★',
                      'files': ['diffusion_models,qwen_image_2512_fp8_e4m3fn.safetensors,20430679144,0,https://www.modelscope.cn/models/Comfy-Org/Qwen-Image_ComfyUI/resolve/master/split_files/diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors',
                                'controlnet,Qwen-Image-InstantX-ControlNet-Union.safetensors,3536027816,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/Qwen-Image-InstantX-ControlNet-Union.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/Qwen-Image-InstantX-ControlNet-Union.safetensors',
                                'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                                'controlnet,parsing_bisenet.pth,53289463,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_bisenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_bisenet.pth',
                                'upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                                'text_encoders,qwen_2.5_vl_7b_fp8_scaled.safetensors,9384670680,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/qwen_2.5_vl_7b_fp8_scaled.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/qwen_2.5_vl_7b_fp8_scaled.safetensors',
                                'vae,qwen_image_vae.safetensors,253806246,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/qwen_image_vae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/qwen_image_vae.safetensors',
                                'loras,Qwen-Image-2512-Lightning-4steps-V1.0-bf16.safetensors,849608296,0,https://www.modelscope.cn/models/lightx2v/Qwen-Image-2512-Lightning/resolve/master/Qwen-Image-2512-Lightning-4steps-V1.0-bf16.safetensors,https://huggingface.co/lightx2v/Qwen-Image-2512-Lightning/resolve/main/Qwen-Image-2512-Lightning-4steps-V1.0-bf16.safetensors',
                                'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors',
                                'controlnet,Qwen-Image-InstantX-ControlNet-Inpainting.safetensors,4234599432,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/Qwen-Image-InstantX-ControlNet-Inpainting.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/Qwen-Image-InstantX-ControlNet-Inpainting.safetensors'],
                      'info_links': ['https://www.modelscope.cn/models/Qwen/Qwen-Image-2512'],
                      'preset_sample': []},
 'qwen_image_edit_plus_package': {'id': 6,
                                  'name': '[6]QwenEdit+2511图像编辑预置包',
                                  'note': 'Qwen-Image-Edit+ 2511指令编辑图像&自由视角&A2R动漫转真人|显存需求：★★★★★ 速度：★☆',
                                  'files': ['diffusion_models,qwen_image_edit_2511_fp8mixed.safetensors,20533762817,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI/resolve/main/split_files/diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors',
                                            'loras,Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors,849608296,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors,https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors',
                                            'loras,Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors,849608296,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors,https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors',
                                            'loras,bfs_head_v5_2511_merged_version_rank_16_fp16.safetensors,307464216,0,https://www.modelscope.cn/models/Alissonerdx/BFS-Best-Face-Swap/resolve/20260309043408/bfs_head_v5_2511_merged_version_rank_16_fp16.safetensors,https://huggingface.co/Alissonerdx/BFS-Best-Face-Swap/resolve/main/bfs_head_v5_2511_merged_version_rank_16_fp16.safetensors',
                                            'detection,mediapipe_face_fp32.safetensors,5423900,0,https://www.modelscope.cn/models/Comfy-Org/mediapipe/resolve/master/detection/mediapipe_face_fp32.safetensors,https://huggingface.co/Comfy-Org/mediapipe/resolve/main/detection/mediapipe_face_fp32.safetensors',
                                            'loras,qwen-image-edit-2511-multiple-angles-lora.safetensors,295140688,0,https://www.modelscope.cn/models/fal/Qwen-Image-Edit-2511-Multiple-Angles-LoRA/resolve/master/qwen-image-edit-2511-multiple-angles-lora.safetensors,https://huggingface.co/fal/Qwen-Image-Edit-2511-Multiple-Angles-LoRA/resolve/main/qwen-image-edit-2511-multiple-angles-lora.safetensors',
                                            'loras,anything2real_2601_A_final_patched.safetensors,613580128,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/anything2real_2601_A_final_patched.safetensors,https://huggingface.co/lrzjason/Anything2Real_2601/resolve/main/anything2real_2601_A_final_patched.safetensors',
                                            'loras,qe2511_consis_alpha_patched.safetensors,613578928,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/qe2511_consis_alpha_patched.safetensors,https://huggingface.co/lrzjason/QwenEdit_Consistance_Edit/resolve/main/qe2511_consis_alpha_patched.safetensors',
                                            'text_encoders,qwen_2.5_vl_7b_fp8_scaled.safetensors,9384670680,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/qwen_2.5_vl_7b_fp8_scaled.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/qwen_2.5_vl_7b_fp8_scaled.safetensors',
                                            'vae,qwen_image_vae.safetensors,253806246,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/qwen_image_vae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/qwen_image_vae.safetensors',
                                            'controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                                            'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx'],
                                  'info_links': ['https://www.modelscope.cn/models/Qwen/Qwen-Image-Edit-2511'],
                                  'preset_sample': []},
 'qwen-rapid-aio-nsfw': {'id': 7,
                         'name': '[7]Qwen-Rapid-AIO-NSFW',
                         'note': 'QwenNSFW图像编辑，解锁限制的版本最终版V23|显存需求：★★★★★ 速度：★★',
                         'files': ['checkpoints,Qwen-Rapid-AIO-NSFW-v23.safetensors,28431840023,0,https://modelscope.cn/models/Phr00t/Qwen-Rapid-AIO/resolve/master/v23/Qwen-Rapid-AIO-NSFW-v23.safetensors,https://huggingface.co/Phr00t/Qwen-Image-Edit-Rapid-AIO/resolve/main/v23/Qwen-Rapid-AIO-NSFW-v23.safetensors',
                                   'controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                                   'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx'],
                         'info_links': ['https://modelscope.cn/models/Phr00t/Qwen-Rapid-AIO'],
                         'preset_sample': []},
 'anima_package': {'id': 8,
                             'name': '[8]Anima动漫、参考与透明生图预置包',
                            'note': 'Anima文生图、角色与画风参考、双角色混合参考、双图姿势迁移和RGBA透明生图，包含SnapRef v3、Role Ref KV v3.1、RGBA LoRA和四通道VAE|显存需求：★★★ 速度：★★',
                            'files': ['diffusion_models,anima-base-v1.0.safetensors,4182218328,0,https://www.modelscope.cn/models/circlestone-labs/Anima/resolve/master/split_files/diffusion_models/anima-base-v1.0.safetensors,https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/diffusion_models/anima-base-v1.0.safetensors',
                                        'text_encoders,qwen_3_06b_base.safetensors,1192135096,0,https://www.modelscope.cn/models/circlestone-labs/Anima/resolve/master/split_files/text_encoders/qwen_3_06b_base.safetensors,https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/text_encoders/qwen_3_06b_base.safetensors',
                                        'vae,qwen_image_vae.safetensors,253806246,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/qwen_image_vae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/qwen_image_vae.safetensors',
                                        'upscale_models,4x-AnimeSharp.pth,67010245,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/upscale_models/4x-AnimeSharp.pth,https://huggingface.co/Kim2091/AnimeSharp/resolve/main/4x-AnimeSharp.pth',
                                        'model_patches,anima-lllite-any-test-like-v2.safetensors,16403008,0,https://www.modelscope.cn/models/Comfy-Org/Anima-LLLite/resolve/master/model_patches/anima-lllite-any-test-like-v2.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/anima-lllite-any-test-like-v2.safetensors',
                                        'model_patches,anima-lllite-pose-1.safetensors,23310040,0,https://www.modelscope.cn/models/Comfy-Org/Anima-LLLite/resolve/master/model_patches/anima-lllite-pose-1.safetensors,https://huggingface.co/kohya-ss/Anima-LLLite/resolve/main/anima-lllite-pose-1.safetensors',
                                        'model_patches,anima-lllite-inpainting-v2.safetensors,65772872,0,https://www.modelscope.cn/models/Comfy-Org/Anima-LLLite/resolve/master/model_patches/anima-lllite-inpainting-v2.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/anima-lllite-inpainting-v2.safetensors',
                                        'model_patches,animaTileRepair_v20.safetensors,94037744,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/controlnet/animaTileRepair_v20.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/animaTileRepair_v20.safetensors',
                                        'loras,snapref_v3.safetensors,763737160,bb386052eb97e8339c26711c05d297fbd5e7e555dedf29ab2f01542b62bbc655,https://modelscope.cn/models/0ppxnhximxr/SnapRef-v3/resolve/master/snapref_v3.safetensors,https://huggingface.co/0ppxnhximxr/snapref-v3/resolve/main/snapref_v3.safetensors',
                                        'loras,anima-role-ref-kv-v3.1.safetensors,265353824,b440776340ad0bf9e16f38212decc0cb8c2e4430fbde21b52dec1f98df6f78ba,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/anima-role-ref-kv-v3.1.safetensors,https://huggingface.co/AnticPan/Anima-Role-Ref-KV/resolve/main/comfy/anima-role-ref-kv-v3.1.safetensors',
                                        'vae,anima_rgba_vae.safetensors,507612064,d113c0f48b8fe2b64c11fe7cbaa2f005e16db48d2b8e59f9171dd6da05650c4e,https://modelscope.cn/models/hf/localai0301-Anima-RGBA/resolve/master/anima_rgba_vae.safetensors,https://huggingface.co/localai0301/Anima-RGBA/resolve/main/anima_rgba_vae.safetensors',
                                        'loras,anima_rgba_lora.safetensors,183604992,47dabf912dd0ea7913ee7b0cca3257469399c94ae1432f959ed3ab6047bdca0c,https://modelscope.cn/models/hf/localai0301-Anima-RGBA/resolve/master/anima_rgba_lora.safetensors,https://huggingface.co/localai0301/Anima-RGBA/resolve/main/anima_rgba_lora.safetensors'
],
                             'info_links': ['https://www.modelscope.cn/models/circlestone-labs/Anima/summary', 'https://github.com/ArcAnima/SnapRef', 'https://modelscope.cn/models/0ppxnhximxr/SnapRef-v3', 'https://huggingface.co/0ppxnhximxr/snapref-v3', 'https://huggingface.co/AnticPan/Anima-Role-Ref-KV', 'https://modelscope.cn/models/hf/localai0301-Anima-RGBA'],
                             'preset_sample': []},
 'Flux_aio_plus_package': {'id': 9,
                           'name': '[9]Flux1-dev扩展包',
                           'note': 'Flux全功能-默认模型[Fluxdev_fp8]|显存需求：★★★★ 速度：★★☆',
                           'files': ['diffusion_models,flux1-dev-fp8.safetensors,11901525888,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-dev-fp8.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-dev-fp8.safetensors',
                                     'diffusion_models,flux1-fill-dev-OneReward_fp8.safetensors,11902532704,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors',
                                     'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                                     'clip,EVA02_CLIP_L_336_psz14_s6B.pt,856461210,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/EVA02_CLIP_L_336_psz14_s6B.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/EVA02_CLIP_L_336_psz14_s6B.pt',
                                     'text_encoders,t5xxl_fp8_e4m3fn.safetensors,4893934904,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors',
                                     'clip_vision,sigclip_vision_patch14_384.safetensors,856505640,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors',
                                     'controlnet,flux.1-dev_controlnet_union_pro_2.0.safetensors,4281779224,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/flux.1-dev_controlnet_union_pro_2.0.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/flux.1-dev_controlnet_union_pro_2.0.safetensors',
                                     'controlnet,parsing_bisenet.pth,53289463,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_bisenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_bisenet.pth',
                                     'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                                     'insightface,models/antelopev2/1k3d68.onnx,143607619,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/1k3d68.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/1k3d68.onnx',
                                     'insightface,models/antelopev2/2d106det.onnx,5030888,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/2d106det.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/2d106det.onnx',
                                     'insightface,models/antelopev2/genderage.onnx,1322532,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/genderage.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/genderage.onnx',
                                     'insightface,models/antelopev2/glintr100.onnx,260665334,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/glintr100.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/glintr100.onnx',
                                     'insightface,models/antelopev2/scrfd_10g_bnkps.onnx,16923827,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/scrfd_10g_bnkps.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/scrfd_10g_bnkps.onnx',
                                     'pulid,pulid_flux_v0.9.1.safetensors,1142099520,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/pulid/pulid_flux_v0.9.1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/pulid/pulid_flux_v0.9.1.safetensors',
                                     'upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                                     'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors',
                                     'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                                     'style_models,flux1-redux-dev.safetensors,129063232,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/style_models/flux1-redux-dev.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/style_models/flux1-redux-dev.safetensors'],
                           'info_links': ['https://modelscope.cn/models/AI-ModelScope/FLUX.1-dev'],
                           'preset_sample': []},
 'flux2-klein-9b-fp8': {'id': 10,
                        'name': '[10]Flux2-Klein-9B-FP8图像编辑&多打光&修复&漫转真',
                        'note': 'Flux2-Klein-9B图像编辑&多角度打光，高效快速|显存需求：★★★ 速度：★★★',
                        'files': ['diffusion_models,Flux2-Klein-9B-True-V3-int8mixedrow.safetensors,9439884768,0,https://modelscope.cn/models/wikeeyang/Flux2-Klein-9B-True-V3/resolve/master/Flux2-Klein-9B-True-V3-int8mixedrow.safetensors',
                                  'text_encoders,qwen3_8b_abliterated_v2-fp8mixed.safetensors,8191194604,0,https://www.modelscope.cn/models/silveroxides/FLUX.2-dev-fp8_scaled/resolve/master/qwen3_8b_abliterated_v2-fp8mixed.safetensors,https://huggingface.co/silveroxides/FLUX.2-dev-fp8_scaled/resolve/main/qwen3_8b_abliterated_v2-fp8mixed.safetensors',
                                  'vae,flux2-vae.safetensors,336211292,0,https://www.modelscope.cn/models/Comfy-Org/flux2-klein-4B/resolve/master/split_files/vae/flux2-vae.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/vae/flux2-vae.safetensors',
                                  'loras,Flux2 Klein动漫转写实真人 AnythingtoRealCharacters.safetensors,165704392,0,https://www.modelscope.cn/models/zhouwenbin1994/Klein9BAnythingtoRealC/resolve/20260128232821/Flux2%20Klein%E5%8A%A8%E6%BC%AB%E8%BD%AC%E5%86%99%E5%AE%9E%E7%9C%9F%E4%BA%BA%20AnythingtoRealCharacters.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/loras/Flux2%20Klein%E5%8A%A8%E6%BC%AB%E8%BD%AC%E5%86%99%E5%AE%9E%E7%9C%9F%E4%BA%BA%20AnythingtoRealCharacters.safetensors',
                                  'controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                                  'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx'],
                        'info_links': ['https://modelscope.cn/models/black-forest-labs/FLUX.2-klein-9B'],
                        'preset_sample': []},
 'onekey_kontext_package': {'id': 11,
                            'name': '[11]OneKeyKontext一键精修预置包',
                            'note': '基于Flux Kontext的一键精修|显存需求：★★★★ 速度：★★☆',
                            'files': ['diffusion_models,flux1-dev-kontext_fp8_scaled.safetensors,11904640136,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-dev-kontext_fp8_scaled.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-dev-kontext_fp8_scaled.safetensors',
                                      'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                                      'text_encoders,t5xxl_fp8_e4m3fn.safetensors,4893934904,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors',
                                      'loras,flux1-turbo.safetensors,694082424,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/flux1-turbo.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/flux1-turbo.safetensors',
                                      'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                                      'upscale_models,4x_NMKD-Siax_200k.safetensors,66864028,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x_NMKD-Siax_200k.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x_NMKD-Siax_200k.safetensors',
                                      'loras,Kontext_general_V1.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_general_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_general_V1.safetensors',
                                      'loras,Kontext_all.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_all.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_all.safetensors',
                                      'loras,Kontext_appliances_V1.safetensors,343806368,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_appliances_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_appliances_V1.safetensors',
                                      'loras,Kontext_makeup_V1.safetensors,171970336,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_makeup_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_makeup_V1.safetensors',
                                      'loras,Kontext_metal_V1.safetensors,343806368,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_metal_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_metal_V1.safetensors',
                                      'loras,Kontext_clothing_V1.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_clothing_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_clothing_V1.safetensors',
                                      'loras,Kontext_jewelry_V1.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_jewelry_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_jewelry_V1.safetensors',
                                      'loras,Kontext_digital3C.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_digital3C.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_digital3C.safetensors',
                                      'loras,Kontext_composite.safetensors,343806400,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_composite.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_composite.safetensors',
                                      'loras,Kontext_pattern.safetensors,343806384,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_pattern.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_pattern.safetensors',
                                      'loras,Kontext_scene_alpha.safetensors,343806392,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_scene_alpha.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_scene_alpha.safetensors',
                                      'loras,Kontext_face_V1.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_face_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_face_V1.safetensors',
                                      'loras,Kontext_angle_beta.safetensors,343806392,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_angle_beta.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_angle_beta.safetensors',
                                      'loras,Kontext_3view.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_3view.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_3view.safetensors',
                                      'loras,Kontext_remove_V1.safetensors,306593008,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_remove_V1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_remove_V1.safetensors',
                                      'loras,Kontext_body_restore.safetensors,343806408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_body_restore.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_body_restore.safetensors',
                                      'loras,Kontext_takeclothes_V2.safetensors,343806408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_takeclothes_V2.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_takeclothes_V2.safetensors',
                                      'loras,Kontext_put_it_here_V4.2.safetensors,358706112,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_put_it_here_V4.2.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_put_it_here_V4.2.safetensors',
                                      'loras,Kontext_deblur.safetensors,306793968,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_deblur.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_deblur.safetensors',
                                      'loras,Kontext_depth_referencel.safetensors,343806456,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Kontext_depth_referencel.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Kontext_depth_referencel.safetensors'],
                            'info_links': ['https://modelscope.cn/models/black-forest-labs/FLUX.1-Kontext-dev'],
                            'preset_sample': []},
 'Removebg_package': {'id': 12,
                           'name': '[12]一键抠图',
                           'note': '抠图去背景神器|显存需求：★ 速度：★★★★★',
                           'files': ['rembg,ckpt_base.pth,367520613,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/rembg/ckpt_base.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/rembg/ckpt_base.pth',
                                     'rembg,RMBG-1.4.pth,176718373,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/rembg/RMBG-1.4.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/rembg/RMBG-1.4.pth',
                                     'rembg,General.safetensors,884878856,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/rembg/General.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/rembg/General.safetensors',
                                     'rembg,Portrait.safetensors,884878856,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/rembg/Portrait.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/rembg/Portrait.safetensors'],
                           'info_links': ['https://modelscope.cn/models/modelscope/BiRefNet'],
                           'preset_sample': []},
 'Eraser_package': {'id': 13,
                      'name': '[13]一键消除',
                      'note': '一键消除-默认模型[Flux1-fill-dev-OneReward]|显存需求：★★ 速度：★★☆',
                      'files': ['diffusion_models,flux1-fill-dev-OneReward_fp8.safetensors,11902532704,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors',
                                'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                                'text_encoders,t5xxl_fp8_e4m3fn.safetensors,4893934904,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors',
                                'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                                'loras,removal_timestep_alpha-2-1740.safetensors,89746016,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/removal_timestep_alpha-2-1740.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/removal_timestep_alpha-2-1740.safetensors',
                                'llms,Helsinki-NLP/opus-mt-zh-en/config.json,1394,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/config.json',
                                'llms,Helsinki-NLP/opus-mt-zh-en/generation_config.json,293,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/generation_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/generation_config.json',
                                'llms,Helsinki-NLP/opus-mt-zh-en/metadata.json,1477,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/metadata.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/metadata.json',
                                'llms,Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin,312087009,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/pytorch_model.bin',
                                'llms,Helsinki-NLP/opus-mt-zh-en/source.spm,804677,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/source.spm,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/source.spm',
                                'llms,Helsinki-NLP/opus-mt-zh-en/target.spm,806530,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/target.spm,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/target.spm',
                                'llms,Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json,44,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/tokenizer_config.json',
                                'llms,Helsinki-NLP/opus-mt-zh-en/vocab.json,1617902,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/vocab.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/Helsinki-NLP/opus-mt-zh-en/vocab.json'],
                      'info_links': ['https://hf-mirror.com/lrzjason/ObjectRemovalFluxFill'],
                      'preset_sample': []},
 'Swapface_package': {'id': 14,
                         'name': '[14]一键换脸',
                         'note': '高精度换脸-默认模型[OneReward_fp8]|显存需求：★★★ 速度：★★',
                         'files': ['diffusion_models,flux1-fill-dev-OneReward_fp8.safetensors,11902532704,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors',
                                   'pulid,pulid_flux_v0.9.1.safetensors,1142099520,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/pulid/pulid_flux_v0.9.1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/pulid/pulid_flux_v0.9.1.safetensors',
                                   'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                                   'text_encoders,t5xxl_fp8_e4m3fn.safetensors,4893934904,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors',
                                   'clip_vision,sigclip_vision_patch14_384.safetensors,856505640,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors',
                                   'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                                   'loras,flux1-turbo.safetensors,694082424,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/flux1-turbo.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/flux1-turbo.safetensors',
                                   'grounding-dino,groundingdino_swint_ogc.pth,693997677,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/groundingdino_swint_ogc.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/groundingdino_swint_ogc.pth',
                                   'grounding-dino,GroundingDINO_SwinT_OGC.cfg.py,1006,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/inpaint/GroundingDINO_SwinT_OGC.cfg.py,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/GroundingDINO_SwinT_OGC.cfg.py',
                                   'sams,sam_vit_h_4b8939.pth,2564550879,0,https://www.modelscope.cn/models/muse/sam_vit_h_4b8939/resolve/master/sam_vit_h_4b8939.pth,https://huggingface.co/mashb1t/misc/resolve/main/sam_vit_h_4b8939.pth',
                                   'style_models,flux1-redux-dev.safetensors,129063232,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/style_models/flux1-redux-dev.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/style_models/flux1-redux-dev.safetensors',
                                   'insightface,models/antelopev2/1k3d68.onnx,143607619,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/1k3d68.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/1k3d68.onnx',
                                   'insightface,models/antelopev2/2d106det.onnx,5030888,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/2d106det.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/2d106det.onnx',
                                   'insightface,models/antelopev2/genderage.onnx,1322532,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/genderage.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/genderage.onnx',
                                   'insightface,models/antelopev2/glintr100.onnx,260665334,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/glintr100.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/glintr100.onnx',
                                   'insightface,models/antelopev2/scrfd_10g_bnkps.onnx,16923827,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/antelopev2/scrfd_10g_bnkps.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/antelopev2/scrfd_10g_bnkps.onnx',
                                   'clip,EVA02_CLIP_L_336_psz14_s6B.pt,856461210,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/EVA02_CLIP_L_336_psz14_s6B.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/EVA02_CLIP_L_336_psz14_s6B.pt',
                                   'loras,comfyui_portrait_lora64.safetensors,612742344,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/comfyui_portrait_lora64.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/comfyui_portrait_lora64.safetensors',
                                   'controlnet,detection_Resnet50_Final.pth,109497761,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/detection_Resnet50_Final.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/detection_Resnet50_Final.pth',
                                   'controlnet,parsing_bisenet.pth,53289463,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/parsing_bisenet.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/parsing_bisenet.pth'],
                         'info_links': ['https://hf-mirror.com/bytedance-research/OneReward'],
                         'preset_sample': []},
 'swap_plus_package': {'id': 15,
                           'name': '[15]Flux迁移、换装预置包',
                           'note': '万物迁移-默认模型[flux-fill-OneReward]|显存需求：★★★☆ 速度：★★★',
                           'files': ['diffusion_models,flux1-fill-dev-OneReward_fp8.safetensors,11902532704,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/flux1-fill-dev-OneReward_fp8.safetensors',
                                     'clip,clip_l.safetensors,246144152,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/clip_l.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/clip_l.safetensors',
                                     'text_encoders,t5xxl_fp8_e4m3fn.safetensors,4893934904,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/t5xxl_fp8_e4m3fn.safetensors',
                                     'clip_vision,sigclip_vision_patch14_384.safetensors,856505640,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip_vision/sigclip_vision_patch14_384.safetensors',
                                     'vae,ae.safetensors,335304388,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/vae/ae.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/vae/ae.safetensors',
                                     'sams,sam_vit_h_4b8939.pth,2564550879,0,https://www.modelscope.cn/models/muse/sam_vit_h_4b8939/resolve/master/sam_vit_h_4b8939.pth,https://huggingface.co/mashb1t/misc/resolve/main/sam_vit_h_4b8939.pth',
                                     'style_models,flux1-redux-dev.safetensors,129063232,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/style_models/flux1-redux-dev.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/style_models/flux1-redux-dev.safetensors'],
                           'info_links': ['https://hf-mirror.com/bytedance-research/OneReward'],
                           'preset_sample': []},
 'extension_package': {'id': 16,
                       'name': '[16]IC-Light重打光',
                       'note': 'IC-Light图像重打光预置包|显存需求：★★ 速度：★★★☆',
                       'files': ['checkpoints,realisticVisionV60B1_v51VAE.safetensors,2132625894,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/realisticVisionV60B1_v51VAE.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/realisticVisionV60B1_v51VAE.safetensors',
                                 'unet,iclight_sd15_fbc_unet_ldm.safetensors,1719167896,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/unet/iclight_sd15_fbc_unet_ldm.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/unet/iclight_sd15_fbc_unet_ldm.safetensors',
                                 'unet,iclight_sd15_fc_unet_ldm.safetensors,1719144856,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/unet/iclight_sd15_fc_unet_ldm.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/unet/iclight_sd15_fc_unet_ldm.safetensors'],
                       'info_links': ['https://modelscope.cn/models/AI-ModelScope/ic-light'],
                       'preset_sample': []},
 'Illustrious_package': {'id': 17,
                         'name': '[17]光辉模型包(喵咔V2.0)',
                         'note': '支持NoobAI/光辉文生图-Fooocus-SDXL后端，默认模型[miaomiaoV2.0]|显存需求：★★ 速度：★★★☆',
                         'files': ['checkpoints,miaomiaoHarem_v20.safetensors,6938040400,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/checkpoints/miaomiaoHarem_v20.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/miaomiaoHarem_v20.safetensors'],
                         'info_links': ['https://civitai.red/models/934764/miaomiao-harem?modelVersionId=2851583'],
                         'preset_sample': []},
 'Illustrious(OB)_aio_package': {'id': 18,
                              'name': '[18]光辉(OBv20)扩展包',
                              'note': 'NoobAI/光辉全功能-Comfy后端-默认模型OneObsession_20Bold|显存需求：★★★ 速度：★★★',
                              'files': ['checkpoints,OneObsession_20Bold.safetensors,6938040682,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/checkpoints/OneObsession_20Bold.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/OneObsession_20Bold.safetensors?',
                                        'ipadapter,noob_ip_adapter.bin,1396798350,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/ipadapter/noob_ip_adapter.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/ipadapter/noob_ip_adapter.bin',
                                        'upscale_models,remacri_original.safetensors,66864028,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/upscale_models/remacri_original.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/remacri_original.safetensors',
                                        'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                                        'controlnet,noob_sdxl_controlnet_inpainting.safetensors,5004167832,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/noob_sdxl_controlnet_inpainting.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/noob_sdxl_controlnet_inpainting.safetensors',
                                        'controlnet,xinsir_cn_union_sdxl_1.0_promax.safetensors,2513342408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors'],
                              'info_links': ['https://civitai.com/models/1318945/one-obsession'],
                              'preset_sample': []},
 'chenking_aio_package': {'id': 19,
                              'name': '[19]ChenkingNoob-XL-V0.5扩展包',
                              'note': 'ChenkingNoob-XL-V0.5二次元动漫模型扩展包|显存需求：★★ 速度：★★★☆',
                              'files': ['checkpoints,ChenkinNoob-XL-V0.5.safetensors,6938042930,0,https://www.modelscope.cn/models/ChenkinNoob/ChenkinNoob-XL-V0.5/resolve/20260410110159/ChenkinNoob-XL-V0.5.safetensors,https://huggingface.co/ChenkinNoob/ChenkinNoob-XL-V0.5/resolve/main/ChenkinNoob-XL-V0.5.safetensors',
                                        'ipadapter,noob_ip_adapter.bin,1396798350,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/ipadapter/noob_ip_adapter.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/ipadapter/noob_ip_adapter.bin',
                                        'upscale_models,remacri_original.safetensors,66864028,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/upscale_models/remacri_original.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/remacri_original.safetensors',
                                        'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                                        'controlnet,Chenkin-UniControl-XL.safetensors,2516656328,0,https://www.modelscope.cn/models/ChenkinNoob/Chenkin-UniControl-XL/resolve/master/Chenkin-UniControl-XL.safetensors,https://huggingface.co/ChenkinNoob/Chenkin-UniControl-XL/resolve/main/Chenkin-UniControl-XL.safetensors'],
                              'info_links': ['https://www.modelscope.cn/models/ChenkinNoob/ChenkinNoob-XL-V0.5'],
                              'preset_sample': []},
 'sdxl_package': {'id': 20,
                  'name': '[20]怀旧fooocus-SDXL支持包',
                  'note': 'fooocus后端SDXL模块支持包|显存需求：★★ 速度：★★★☆',
                  'files': ['ipadapter,ip-adapter-plus-face_sdxl_vit-h.bin,1013454761,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/ip-adapter-plus-face_sdxl_vit-h.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/ip-adapter-plus-face_sdxl_vit-h.bin',
                            'ipadapter,ip-adapter-plus_sdxl_vit-h.bin,1013454427,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/ip-adapter-plus_sdxl_vit-h.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/ip-adapter-plus_sdxl_vit-h.bin',
                            'controlnet,xinsir_cn_union_sdxl_1.0_promax.safetensors,2513342408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors',
                            'loras,sd_xl_offset_example-lora_1.0.safetensors,49553604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/sd_xl_offset_example-lora_1.0.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/sd_xl_offset_example-lora_1.0.safetensors',
                            'loras,ip-adapter-faceid-plusv2_sdxl_lora.safetensors,371842896,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/ip-adapter-faceid-plusv2_sdxl_lora.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/ip-adapter-faceid-plusv2_sdxl_lora.safetensors',
                            'loras,sdxl_lightning_4step_lora.safetensors,393854592,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/sdxl_lightning_4step_lora.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/sdxl_lightning_4step_lora.safetensors',
                            'upscale_models,fooocus_upscaler_s409985e5.bin,33636613,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/fooocus_upscaler_s409985e5.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/fooocus_upscaler_s409985e5.bin',
                            'loras,Hyper-SDXL-8steps-lora.safetensors,787359648,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Hyper-SDXL-8steps-lora.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Hyper-SDXL-8steps-lora.safetensors',
                            'embeddings,unaestheticXLhk1.safetensors,33296,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/embeddings/unaestheticXLhk1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/embeddings/unaestheticXLhk1.safetensors',
                            'embeddings,unaestheticXLv31.safetensors,33296,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/embeddings/unaestheticXLv31.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/embeddings/unaestheticXLv31.safetensors',
                            'inpaint,inpaint_v26.fooocus.patch,1323362033,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/inpaint_v26.fooocus.patch,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/inpaint_v26.fooocus.patch',
                            'inpaint,inpaint_v25.fooocus.patch,2580722369,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/inpaint_v25.fooocus.patch,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/inpaint_v25.fooocus.patch',
                            'llms,nllb-200-distilled-600M/pytorch_model.bin,2460457927,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/nllb-200-distilled-600M/pytorch_model.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/nllb-200-distilled-600M/pytorch_model.bin',
                            'llms,nllb-200-distilled-600M/sentencepiece.bpe.model,4852054,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/nllb-200-distilled-600M/sentencepiece.bpe.model,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/nllb-200-distilled-600M/sentencepiece.bpe.model',
                            'llms,nllb-200-distilled-600M/tokenizer.json,17331176,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/llms/nllb-200-distilled-600M/tokenizer.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/llms/nllb-200-distilled-600M/tokenizer.json',
                            'prompt_expansion,fooocus_expansion/config.json,937,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/config.json',
                            'prompt_expansion,fooocus_expansion/merges.txt,456356,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/merges.txt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/merges.txt',
                            'prompt_expansion,fooocus_expansion/positive.txt,5655,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/positive.txt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/positive.txt',
                            'prompt_expansion,fooocus_expansion/pytorch_model.bin,351283802,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/pytorch_model.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/pytorch_model.bin',
                            'prompt_expansion,fooocus_expansion/special_tokens_map.json,99,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/special_tokens_map.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/special_tokens_map.json',
                            'prompt_expansion,fooocus_expansion/tokenizer.json,2107625,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/tokenizer.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/tokenizer.json',
                            'prompt_expansion,fooocus_expansion/tokenizer_config.json,255,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/tokenizer_config.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/tokenizer_config.json',
                            'prompt_expansion,fooocus_expansion/vocab.json,798156,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/prompt_expansion/fooocus_expansion/vocab.json,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/prompt_expansion/fooocus_expansion/vocab.json',
                            'safety_checker,stable-diffusion-safety-checker.bin,1216067303,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/safety_checker/stable-diffusion-safety-checker.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/safety_checker/stable-diffusion-safety-checker.bin'],
                  'info_links': ['https://modelscope.cn/models/yuguangyan/fooocus'],
                  'preset_sample': []},
 'SD15_aio_package': {'id': 21,
                      'name': '[21]SD1.5 AIO扩展包',
                      'note': 'SD1.5全功能-默认模型[realisticVision]|显存需求：★ 速度：★★★★',
                      'files': ['checkpoints,realisticVisionV60B1_v51VAE.safetensors,2132625894,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/realisticVisionV60B1_v51VAE.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/realisticVisionV60B1_v51VAE.safetensors',
                                'clip,sd15_clip_model.fp16.safetensors,246144864,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/clip/sd15_clip_model.fp16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/clip/sd15_clip_model.fp16.safetensors',
                                'controlnet,control_v11f1e_sd15_tile_fp16.safetensors,722601104,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/control_v11f1e_sd15_tile_fp16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/control_v11f1e_sd15_tile_fp16.safetensors',
                                'controlnet,control_v11f1p_sd15_depth_fp16.safetensors,722601100,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/control_v11f1p_sd15_depth_fp16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/control_v11f1p_sd15_depth_fp16.safetensors',
                                'controlnet,control_v11p_sd15_canny_fp16.safetensors,722601100,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/control_v11p_sd15_canny_fp16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/control_v11p_sd15_canny_fp16.safetensors',
                                'controlnet,control_v11p_sd15_openpose_fp16.safetensors,722601100,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/control_v11p_sd15_openpose_fp16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/control_v11p_sd15_openpose_fp16.safetensors',
                                'controlnet,lllyasviel/Annotators/ZoeD_M12_N.pt,1443406099,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/ZoeD_M12_N.pt',
                                'inpaint,sd15_powerpaint_brushnet_clip_v2_1.bin,492401329,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/sd15_powerpaint_brushnet_clip_v2_1.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/sd15_powerpaint_brushnet_clip_v2_1.bin',
                                'inpaint,sd15_powerpaint_brushnet_v2_1.safetensors,3544366408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/inpaint/sd15_powerpaint_brushnet_v2_1.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/inpaint/sd15_powerpaint_brushnet_v2_1.safetensors',
                                'insightface,models/buffalo_l/1k3d68.onnx,143607619,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/1k3d68.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/1k3d68.onnx',
                                'insightface,models/buffalo_l/2d106det.onnx,5030888,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/2d106det.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/2d106det.onnx',
                                'insightface,models/buffalo_l/det_10g.onnx,16923827,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/det_10g.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/det_10g.onnx',
                                'insightface,models/buffalo_l/genderage.onnx,1322532,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/genderage.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/genderage.onnx',
                                'insightface,models/buffalo_l/w600k_r50.onnx,174383860,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/w600k_r50.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/w600k_r50.onnx',
                                'ipadapter,ip-adapter-faceid-plusv2_sd15.bin,156558509,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/ipadapter/ip-adapter-faceid-plusv2_sd15.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/ipadapter/ip-adapter-faceid-plusv2_sd15.bin',
                                'ipadapter,ip-adapter_sd15.safetensors,44642768,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/ipadapter/ip-adapter_sd15.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/ipadapter/ip-adapter_sd15.safetensors',
                                'loras,ip-adapter-faceid-plusv2_sd15_lora.safetensors,51059544,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/ip-adapter-faceid-plusv2_sd15_lora.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/ip-adapter-faceid-plusv2_sd15_lora.safetensors',
                                'upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                                'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors'],
                      'info_links': ['https://modelscope.cn/models/MusePublic/Realistic_Vision_V6.0_B1_SD_1_5'],
                      'preset_sample': []},
 'Depthstatue_package': {'id': 22,
                           'name': '[22]深度图、雕像扩展包',
                           'note': '深度图、白瓷雕像风格扩展|显存需求：★★ 速度：★★★★★',
                           'files': ['checkpoints,juggernautXL_juggXIByRundiffusion.safetensors,7105350536,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/juggernautXL_juggXIByRundiffusion.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/juggernautXL_juggXIByRundiffusion.safetensors',
                                     'loras,Hyper-SDXL-8steps-lora.safetensors,787359648,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/Hyper-SDXL-8steps-lora.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/Hyper-SDXL-8steps-lora.safetensors',
                                     'controlnet,xinsir_cn_union_sdxl_1.0_promax.safetensors,2513342408,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/xinsir_cn_union_sdxl_1.0_promax.safetensors',
                                     'controlnet,depth-anything/Depth-Anything-V2-Large/depth_anything_v2_vitl.pth,1341395338,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/depth-anything/Depth-Anything-V2-Large/depth_anything_v2_vitl.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/depth-anything/Depth-Anything-V2-Large/depth_anything_v2_vitl.pth',
                                     'controlnet,lllyasviel/Annotators/sk_model.pth,17173511,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/sk_model.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/sk_model.pth',
                                     'controlnet,lllyasviel/Annotators/sk_model2.pth,17173511,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/lllyasviel/Annotators/sk_model2.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/lllyasviel/Annotators/sk_model2.pth',
                                     'clip_vision,clip_vision_h.safetensors,1264219396,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/clip_vision/clip_vision_h.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/clip_vision/clip_vision_h.safetensors',
                                     'ipadapter,ip-adapter-plus_sdxl_vit-h.bin,1013454427,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/controlnet/ip-adapter-plus_sdxl_vit-h.bin,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/controlnet/ip-adapter-plus_sdxl_vit-h.bin'],
                           'info_links': ['https://modelscope.cn/models/depth-anything/Depth-Anything-V2-Large'],
                           'preset_sample': []},
 'one_key_pose_package': {'id': 23,
                          'name': '[23]一键Pose骨骼图预置包',
                          'note': '使用SDPose、DWpose进行预处理姿势|显存需求：★★ 速度：★★★★★',
                          'files': ['controlnet,hr16/DWPose-TorchScript-BatchSize5/dw-ll_ucoco_384_bs5.torchscript.pt,135059124,0,https://www.modelscope.cn/models/svjack/DWPose-TorchScript-BatchSize5/resolve/master/dw-ll_ucoco_384_bs5.torchscript.pt,https://huggingface.co/hr16/DWPose-TorchScript-BatchSize5/resolve/main/dw-ll_ucoco_384_bs5.torchscript.pt',
                                    'controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/blob/main/yolox_l.onnx',
                                    'checkpoints,sdpose_wholebody_fp16.safetensors,1916645792,0,https://modelscope.cn/models/Comfy-Org/SDPose/resolve/master/checkpoints/sdpose_wholebody_fp16.safetensors,https://huggingface.co/Comfy-Org/SDPose/resolve/main/checkpoints/sdpose_wholebody_fp16.safetensors'],
                          'info_links': ['https://modelscope.cn/models/Sunjian520/SDPose-Wholebody'],
                          'preset_sample': []},
 'LSnet_package': {'id': 24,
                   'name': '[24]LSnet画师串反推器',
                   'note': '用于反推二次元风格对应画师名|显存需求：★ 速度：★★★★★',
                   'files': ['lsnet,kaloscope/best_checkpoint.pth,2015978609,0,https://www.modelscope.cn/models/Heathcliff02/Kaloscope/resolve/master/best_checkpoint.pth,https://huggingface.co/heathcliff01/Kaloscope/resolve/main/best_checkpoint.pth',
                             'lsnet,kaloscope/class_mapping.csv,574531,0,https://www.modelscope.cn/models/Heathcliff02/Kaloscope/resolve/master/class_mapping.csv,https://huggingface.co/heathcliff01/Kaloscope/resolve/main/class_mapping.csv'],
                   'info_links': ['https://www.modelscope.cn/models/Heathcliff02/Kaloscope'],
                   'preset_sample': []},
 'wan_t2i_package': {'id': 25,
                     'name': '[25]Wan2.2 T2I文生图扩展包',
                     'note': '万相2.2文生图扩展包，使用万相视频模型用于生成图片|显存需求：★★★ 速度：★★',
                     'files': ['diffusion_models,wan2.2_bernini_r_low_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors',
                               'diffusion_models,Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors,3052113849,0,https://www.modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors',
                               'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                               'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                               'loras,Bernini-R_LightX2V_high_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_high_noise.safetensors,https://huggingface.co/rzgar/Bernini-R-LightX2V-4step-loras/resolve/main/Bernini-R_LightX2V_high_noise.safetensors',
                               'loras,Bernini-R_LightX2V_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_low_noise.safetensors,https://huggingface.co/rzgar/Bernini-R-LightX2V-4step-loras/resolve/main/Bernini-R_LightX2V_low_noise.safetensors',
                               'loras,WAN2.1_SmartphoneSnapshotPhotoReality_v1_by-AI_Characters.safetensors,306848672,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/WAN2.1_SmartphoneSnapshotPhotoReality_v1_by-AI_Characters.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/WAN2.1_SmartphoneSnapshotPhotoReality_v1_by-AI_Characters.safetensors',
                               'upscale_models,4x-UltraSharp.pth,66961958,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4x-UltraSharp.pth,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4x-UltraSharp.pth',
                               'upscale_models,4xNomosUniDAT_bokeh_jpg.safetensors,154152604,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/upscale_models/4xNomosUniDAT_bokeh_jpg.safetensors'],
                     'info_links': ['https://modelscope.cn/models/Wan-AI/Wan2.2-T2V-A14B'],
                     'preset_sample': []},
 'wan_i2v_package': {'id': 26,
                     'name': '[26]Wan2.2图生视频扩展包',
                     'note': '通义万相2.2图生视频扩展包，包含SVI-Pro视频延长|显存需求：★★★★ 速度：★',
                     'files': ['diffusion_models,Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf,9651728896,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf',
                               'diffusion_models,Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf,9651728896,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/checkpoints/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/checkpoints/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf',
                               'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                               'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                               'loras,Wan2.2_I2V_LightX2V_2step_high_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Wan2.2_I2V_LightX2V_2Step/resolve/master/Wan2.2_I2V_LightX2V_2step_high_noise.safetensors,https://huggingface.co/rzgar/Wan2.2_I2V_LightX2V_2Step/resolve/main/Wan2.2_I2V_LightX2V_2step_high_noise.safetensors?download=true',
                               'loras,Wan2.2_I2V_LightX2V_2step_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Wan2.2_I2V_LightX2V_2Step/resolve/master/Wan2.2_I2V_LightX2V_2step_low_noise.safetensors,https://huggingface.co/rzgar/Wan2.2_I2V_LightX2V_2Step/resolve/main/Wan2.2_I2V_LightX2V_2step_low_noise.safetensors?download=true',
                               'loras,SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors,1226934120,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors',
                               'loras,SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors,1226934120,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors',
                               'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                     'info_links': ['https://modelscope.cn/models/Wan-AI/Wan2.2-I2V-A14B'],
                     'preset_sample': []},
 'dasiwa_i2v_package': {'id': 27,
                     'name': '[27]Wan2.2 Dasiwa动漫向图生视频扩展包',
                     'note': '万相2.2 Dasiwa动漫向图生视频扩展包，包含SVI-Pro视频延长|显存需求：★★★☆ 速度：★☆',
                     'files': ['diffusion_models,DasiwaWAN22I2V14BLightspeed_synthseductionHighV9.safetensors,14528641504,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/DasiwaWAN22I2V14BLightspeed_synthseductionHighV9.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/diffusion_models/DasiwaWAN22I2V14BLightspeed_synthseductionHighV9.safetensors',
                               'diffusion_models,DasiwaWAN22I2V14BLightspeed_synthseductionLowV9.safetensors,14528641504,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/DasiwaWAN22I2V14BLightspeed_synthseductionLowV9.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/diffusion_models/DasiwaWAN22I2V14BLightspeed_synthseductionLowV9.safetensors',
                               'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                               'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                               'loras,SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors,1226934120,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors',
                               'loras,SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors,1226934120,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/loras/SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors',
                               'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                     'info_links': ['https://civitai.com/models/1981116/dasiwa-wan-22-i2v-14b-or-lightspeed-or-safetensors'],
                     'preset_sample': []},
 'wan_t2v_package': {'id': 28,
                     'name': '[28]Wan2.2文生视频扩展包',
                     'note': '通义万相2.2文生视频扩展包|显存需求：★★★★ 速度：★',
                     'files': ['diffusion_models,Wan2.2_Remix_SFW_t2v_14b_high_lighting_v1.0_dyno.safetensors,14289633352,0,https://www.modelscope.cn/models/huyuefeitool/wan2.2-Remix/resolve/master/Wan2.2_Remix_SFW_t2v_14b_high_lighting_v1.0_dyno.safetensors,https://huggingface.co/FX-FeiHou/wan2.2-Remix/resolve/main/SFW/Wan2.2_Remix_SFW_t2v_14b_high_lighting_v1.0_dyno.safetensors',
                               'diffusion_models,wan2.2_bernini_r_low_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors',
                               'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                               'loras,Bernini-R_LightX2V_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_low_noise.safetensors',
                               'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                               'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                     'info_links': ['https://modelscope.cn/models/Wan-AI/Wan2.2-T2V-A14B'],
                     'preset_sample': []},
 'wan_ttp_package': {'id': 29,
                     'name': '[29]Wan2.2 TTP超清放大扩展包',
                     'note': '万相2.2TTP超清放大扩展包|显存需求：★★★ 速度：★★',
                     'files': ['diffusion_models,wan2.2_bernini_r_low_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors',
                               'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                               'loras,Bernini-R_LightX2V_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_low_noise.safetensors',
                               'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                               'vae,Wan2.1_VAE_upscale2x_imageonly_real_v1.safetensors,507684560,0,https://www.modelscope.cn/models/spacepxl/Wan2.1-VAE-upscale2x/resolve/master/Wan2.1_VAE_upscale2x_imageonly_real_v1.safetensors,https://huggingface.co/spacepxl/Wan2.1-VAE-upscale2x/resolve/main/Wan2.1_VAE_upscale2x_imageonly_real_v1.safetensors',
                               'SEEDVR2,ema_vae_fp16.safetensors,501324814,0,https://www.modelscope.cn/models/numz/SeedVR2_comfyUI/resolve/master/ema_vae_fp16.safetensors,https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/ema_vae_fp16.safetensors',
                               'SEEDVR2,seedvr2_ema_3b_fp16.safetensors,6783018808,0,https://www.modelscope.cn/models/numz/SeedVR2_comfyUI/resolve/master/seedvr2_ema_3b_fp16.safetensors,https://huggingface.co/numz/SeedVR2_comfyUI/resolve/main/seedvr2_ema_3b_fp16.safetensors'],
                     'info_links': ['https://modelscope.cn/models/Wan-AI/Wan2.2-T2V-A14B',
                                    'https://modelscope.cn/models/numz/SeedVR2_comfyUI'],
                     'preset_sample': []},
 'wan_scail_package': {'id': 30,
                       'name': '[30]Wan SCAIL2扩展包',
                       'note': '万相SCAIL2角色替换/动作迁移扩展包|显存需求：★★★ 速度：★',
                       'files': ['diffusion_models,wan2.1_14B_SCAIL_2_int8_convrot.safetensors,16654506256,0,https://modelscope.cn/models/Comfy-Org/SCAIL-2/resolve/master/diffusion_models/wan2.1_14B_SCAIL_2_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/SCAIL-2/resolve/main/diffusion_models/wan2.1_14B_SCAIL_2_int8_convrot.safetensors',
                                 'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                                 'clip_vision,clip_vision_h.safetensors,1264219396,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/clip_vision/clip_vision_h.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/clip_vision/clip_vision_h.safetensors',
                                 'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                                 'loras,lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,738005744,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors',
                                 'loras,wan2.1_SCAIL_2_DPO_lora_bf16.safetensors,1226936552,0,https://modelscope.cn/models/Comfy-Org/SCAIL-2/resolve/master/loras/wan2.1_SCAIL_2_DPO_lora_bf16.safetensors,https://huggingface.co/Comfy-Org/SCAIL-2/resolve/main/loras/wan2.1_SCAIL_2_DPO_lora_bf16.safetensors',
                                 'loras,wan2.1_SCAIL_2_relight_lora_bf16.safetensors,1226936552,0,https://modelscope.cn/models/Comfy-Org/SCAIL-2/resolve/master/loras/wan2.1_SCAIL_2_relight_lora_bf16.safetensors,https://huggingface.co/Comfy-Org/SCAIL-2/resolve/main/loras/wan2.1_SCAIL_2_relight_lora_bf16.safetensors',
                                 'checkpoints,sam3.1_multiplex_fp16.safetensors,1745546848,0,https://www.modelscope.cn/models/Comfy-Org/sam3.1/resolve/master/checkpoints/sam3.1_multiplex_fp16.safetensors,https://huggingface.co/Comfy-Org/sam3.1/resolve/main/checkpoints/sam3.1_multiplex_fp16.safetensors',
                                 'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'
                                 ],
                       'info_links': ['https://modelscope.cn/models/ZhipuAI/SCAIL-2'],
                       'preset_sample': []},
 "wan-animate-video-edit": {"id": 31,
                         "name": "[31]Wan-Animate视频编辑",
                         "note": "Wan-Animate物体替换/人物替换/动作迁移/视频消除|显存需求：★★★★ 速度：★★",
                         "files": ['diffusion_models,wan2.2_animate_14B_int8_convrot.safetensors,18413068672,0,https://modelscope.cn/models/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/master/split_files/diffusion_models/wan2.2_animate_14B_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files/diffusion_models/wan2.2_animate_14B_int8_convrot.safetensors',
                                    'diffusion_models,Wan2_1-MiniMaxRemover_1_3B_fp16.safetensors,2254156824,0,https://www.modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/Wan2_1-MiniMaxRemover_1_3B_fp16.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan2_1-MiniMaxRemover_1_3B_fp16.safetensors',
                                    'checkpoints,sam3.1_multiplex_fp16.safetensors,1745546848,0,https://www.modelscope.cn/models/Comfy-Org/sam3.1/resolve/master/checkpoints/sam3.1_multiplex_fp16.safetensors,https://huggingface.co/Comfy-Org/sam3.1/resolve/main/checkpoints/sam3.1_multiplex_fp16.safetensors',
                                    'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                                    'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                                    'clip_vision,clip_vision_h.safetensors,1264219396,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/clip_vision/clip_vision_h.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/clip_vision/clip_vision_h.safetensors',
                                    'loras,lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,738005744,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors',
                                    'loras,WanAnimate_relight_lora_fp16.safetensors,1436672440,0,https://modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/LoRAs/Wan22_relight/WanAnimate_relight_lora_fp16.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/LoRAs/Wan22_relight/WanAnimate_relight_lora_fp16.safetensors',
                                    'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl',
                                    'detection,vitpose_h_wholebody_data.bin,2548958740,0,https://modelscope.cn/models/Kijai/vitpose_comfy/resolve/master/onnx/vitpose_h_wholebody_data.bin,https://huggingface.co/Kijai/vitpose_comfy/resolve/main/onnx/vitpose_h_wholebody_data.bin',
                                    'detection,vitpose_h_wholebody_model.onnx,420252,0,https://modelscope.cn/models/Kijai/vitpose_comfy/resolve/master/onnx/vitpose_h_wholebody_model.onnx,https://huggingface.co/Kijai/vitpose_comfy/resolve/main/onnx/vitpose_h_wholebody_model.onnx',
                                    'detection,yolov10m.onnx,61659339,0,https://modelscope.cn/models/Wan-AI/Wan2.2-Animate-14B/resolve/master/process_checkpoint/det/yolov10m.onnx,https://huggingface.co/Wan-AI/Wan2.2-Animate-14B/resolve/main/process_checkpoint/det/yolov10m.onnx'
                         ],
                         "info_links": ["https://www.modelscope.cn/models/Wan-AI/Wan2.2-Animate-14B"],
                         "preset_sample": []},
 'wan_infinitetalk': {'id': 32, 'name': '[32]Wan-InfiniteTalk对口型预置包',
                        'note': 'Wan-InfiniteTalk音频驱动数字人对口型预置包|显存需求：★★★ 速度：★★',
                        'files': ['diffusion_models,Wan2_1-I2V-14B-480P_fp8_e4m3fn.safetensors,16993877896,0,https://www.modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/Wan2_1-I2V-14B-480P_fp8_e4m3fn.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan2_1-I2V-14B-480P_fp8_e4m3fn.safetensors',
                                'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                                'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                                'loras,lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,738005744,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/loras/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors',
                                'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl',
                                'diffusion_models,MelBandRoformer_fp16.safetensors,456479072,0,https://www.modelscope.cn/models/Kijai/MelBandRoFormer_comfy/resolve/master/MelBandRoformer_fp16.safetensors,https://huggingface.co/Kijai/MelBandRoFormer_comfy/resolve/main/MelBandRoformer_fp16.safetensors',
                                'model_patches,wan2.1_infiniteTalk_single_fp16.safetensors,5125258232,0,https://www.modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/model_patches/wan2.1_infiniteTalk_single_fp16.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/model_patches/wan2.1_infiniteTalk_single_fp16.safetensors',
                                'audio_encoders,wav2vec2-chinese-base_fp16.safetensors,190115368,0,https://www.modelscope.cn/models/Kijai/wav2vec2_safetensors/resolve/master/wav2vec2-chinese-base_fp16.safetensors,https://huggingface.co/Kijai/wav2vec2_safetensors/resolve/main/wav2vec2-chinese-base_fp16.safetensors'],
                        'info_links': ['https://www.modelscope.cn/models/MeiGen-AI/InfiniteTalk'],
                        "preset_sample": []},
 'ltx_package': {'id': 33, 'name': '[33]LTX文生、图生音视频和视频配音预置包',
                    'note': 'LTX文生、图生音视频生成、视频外扩、视频配音预置包|显存需求：★★★☆ 速度：★★☆',
                    'files': [
                        'diffusion_models,ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors,21504034224,0,https://www.modelscope.cn/models/Lightricks/LTX-2.5/resolve/master/diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors',
                        'loras,ltx/ltx-2.3-22b-ic-lora-outpaint.safetensors,1308756416,0,https://www.modelscope.cn/models/oumoumad-ai/LTX-2.3-22b-IC-LoRA-Outpaint/resolve/master/ltx-2.3-22b-ic-lora-outpaint.safetensors,https://huggingface.co/oumoumad/LTX-2.3-22b-IC-LoRA-Outpaint/resolve/main/ltx-2.3-22b-ic-lora-outpaint.safetensors',
                        'text_encoders,gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors,15372969374,0,https://www.modelscope.cn/models/Lightricks/LTX-2.5/resolve/master/text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors',
                        'vae,ltx-2.5-video-vae-bf16.safetensors,1472223346,0,https://www.modelscope.cn/models/Lightricks/LTX-2.5/resolve/master/vae/ltx-2.5-video-vae-bf16.safetensors',
                        'vae,ltx-2.5-audio-vae-bf16.safetensors,364866540,0,https://www.modelscope.cn/models/Lightricks/LTX-2.5/resolve/master/vae/ltx-2.5-audio-vae-bf16.safetensors',
                        'latent_upscale_models,ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors,995778752,0,https://www.modelscope.cn/models/Lightricks/LTX-2.5/resolve/master/latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors',
                        'text_encoders,qwen3vl_4b_fp8_scaled.safetensors,5242467968,0,https://modelscope.cn/models/Comfy-Org/Krea-2/resolve/master/text_encoders/qwen3vl_4b_fp8_scaled.safetensors,https://huggingface.co/Comfy-Org/Krea-2/resolve/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors',
                        'loras,ltx/ltx2.3-video-restoration-general.safetensors,100767488,0,https://www.modelscope.cn/models/joyfox/LTX2.3-ICEdit-Insight/resolve/master/ltx2.3-video-restoration-general.safetensors,https://huggingface.co/joyfox/LTX2.3-ICEdit-Insight/resolve/main/ltx2.3-video-restoration-general.safetensors',
                        'loras,ltx/ltx2.3-ic-video-upscale-general.safetensors,327287384,0,https://www.modelscope.cn/models/joyfox/LTX2.3-ICEdit-Insight/resolve/master/ltx2.3-ic-video-upscale-general.safetensors,https://huggingface.co/joyfox/LTX2.3-ICEdit-Insight/resolve/main/ltx2.3-ic-video-upscale-general.safetensors',
                        'loras,ltx/ltx2.3-ic-watermark-remove-general.safetensors,327287384,0,https://www.modelscope.cn/models/joyfox/LTX2.3-ICEdit-Insight/resolve/master/ltx2.3-ic-watermark-remove-general.safetensors,https://huggingface.co/joyfox/LTX2.3-ICEdit-Insight/resolve/main/ltx2.3-ic-watermark-remove-general.safetensors',
                        'loras,ltx/ltx2.3-ic-subtitles-remove-general.safetensors,327287384,0,https://www.modelscope.cn/models/joyfox/LTX2.3-ICEdit-Insight/resolve/master/ltx2.3-ic-subtitles-remove-general.safetensors,https://huggingface.co/joyfox/LTX2.3-ICEdit-Insight/resolve/main/ltx2.3-ic-subtitles-remove-general.safetensors',
                        'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                    'info_links': ['https://www.modelscope.cn/models/Lightricks/LTX-2.5'],
                    'preset_sample': []},
 'hunyuan_foley_package': {'id': 34, 'name': '[34]腾讯混元Foley音效生成预置包',
                    'note': '腾讯混元Foley音效生成预置包|显存需求：★★☆ 速度：★★☆',
                    'files': [
                        'hunyuan_foley,clap/config.json,643,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/clap/config.json,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/clap/config.json',
                        'hunyuan_foley,clap/merges.txt,456318,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/clap/merges.txt,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/clap/merges.txt',
                        'hunyuan_foley,clap/pytorch_model.bin,776444665,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/clap/pytorch_model.bin,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/clap/pytorch_model.bin',
                        'hunyuan_foley,clap/vocab.json,798293,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/clap/vocab.json,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/clap/vocab.json',
                        'hunyuan_foley,hunyuanvideo_foley_xl.pth,5854140970,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/hunyuanvideo_foley_xl.pth,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/hunyuanvideo_foley_xl.pth',
                        'hunyuan_foley,siglip2/config.json,276,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/siglip2/config.json,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/siglip2/config.json',
                        'hunyuan_foley,siglip2/model.safetensors,1503344520,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/siglip2/model.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/siglip2/model.safetensors',
                        'hunyuan_foley,siglip2/preprocessor_config.json,394,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/siglip2/preprocessor_config.json,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/siglip2/preprocessor_config.json',
                        'hunyuan_foley,synchformer_state_dict.pth,950058171,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/synchformer_state_dict.pth,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/synchformer_state_dict.pth',
                        'hunyuan_foley,vae_128d_48k.pth,1486465965,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/hunyuan_foley/vae_128d_48k.pth,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/hunyuan_foley/vae_128d_48k.pth'],
                    'info_links': ['https://modelscope.cn/models/Tencent-Hunyuan/HunyuanVideo-Foley/'],
                    'preset_sample': []},
 'qwen_tts_0_6b': {'id': 35, 'name': '[35]Qwen3-TTS 0.6B模型包',
                        'note': 'Qwen3-TTS 0.6B语音生成、克隆模块|显存需求：★ 速度：★★★', 
                        'files': ['qwen-tts,Qwen3-TTS-Tokenizer-12Hz/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/config.json,4494,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/configuration.json,47,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/generation_config.json,245,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/generation_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/merges.txt,1671839,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/merges.txt',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/model.safetensors,1829344272,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/preprocessor_config.json,127,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/speech_tokenizer/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/speech_tokenizer/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/speech_tokenizer/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/speech_tokenizer/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/speech_tokenizer/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/speech_tokenizer/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/speech_tokenizer/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/speech_tokenizer/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/speech_tokenizer/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/speech_tokenizer/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/speech_tokenizer/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/speech_tokenizer/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/tokenizer_config.json,7344,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/tokenizer_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-Base/vocab.json,2776833,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/resolve/main/vocab.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/config.json,4908,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/configuration.json,47,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/generation_config.json,245,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/generation_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/merges.txt,1671839,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/merges.txt',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/model.safetensors,1811626576,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/preprocessor_config.json,127,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/speech_tokenizer/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/speech_tokenizer/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/speech_tokenizer/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/speech_tokenizer/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/speech_tokenizer/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/speech_tokenizer/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/speech_tokenizer/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/speech_tokenizer/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/speech_tokenizer/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/speech_tokenizer/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/speech_tokenizer/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/speech_tokenizer/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/tokenizer_config.json,7344,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/tokenizer_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-0.6B-CustomVoice/vocab.json,2776833,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice/resolve/main/vocab.json'],
                        'info_links': ['https://www.modelscope.cn/collections/Qwen/Qwen3-TTS'],
                        "preset_sample": []},
 'qwen_tts_1_7b': {'id': 36, 'name': '[36]Qwen3-TTS 1.7B模型包',
                        'note': 'Qwen3-TTS 1.7B语音生成、克隆模块|显存需求：★☆ 速度：★★★', 
                        'files': ['qwen-tts,Qwen3-TTS-Tokenizer-12Hz/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-Tokenizer-12Hz/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-Tokenizer-12Hz/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/config.json,4494,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/configuration.json,47,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/generation_config.json,245,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/generation_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/merges.txt,1671839,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/merges.txt',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/model.safetensors,3857413744,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/preprocessor_config.json,127,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/speech_tokenizer/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/speech_tokenizer/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/speech_tokenizer/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/speech_tokenizer/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/speech_tokenizer/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/speech_tokenizer/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/speech_tokenizer/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/speech_tokenizer/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/speech_tokenizer/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/speech_tokenizer/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/speech_tokenizer/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/speech_tokenizer/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/tokenizer_config.json,7344,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/tokenizer_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-Base/vocab.json,2776833,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/resolve/main/vocab.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/config.json,4908,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/configuration.json,47,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/generation_config.json,245,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/generation_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/merges.txt,1671839,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/merges.txt',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/model.safetensors,3833402552,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/preprocessor_config.json,127,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/speech_tokenizer/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/speech_tokenizer/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/speech_tokenizer/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/speech_tokenizer/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/speech_tokenizer/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/speech_tokenizer/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/speech_tokenizer/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/speech_tokenizer/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/speech_tokenizer/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/speech_tokenizer/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/speech_tokenizer/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/speech_tokenizer/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/tokenizer_config.json,7344,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/tokenizer_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-CustomVoice/vocab.json,2776833,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/resolve/main/vocab.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/config.json,4421,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/configuration.json,47,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/generation_config.json,245,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/generation_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/merges.txt,1671839,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/merges.txt',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/model.safetensors,3833402552,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/preprocessor_config.json,127,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/speech_tokenizer/config.json,2336,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/speech_tokenizer/config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/speech_tokenizer/config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/speech_tokenizer/configuration.json,76,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/speech_tokenizer/configuration.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/speech_tokenizer/configuration.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/speech_tokenizer/model.safetensors,682293092,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/speech_tokenizer/model.safetensors,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/speech_tokenizer/model.safetensors',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/speech_tokenizer/preprocessor_config.json,234,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/speech_tokenizer/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/speech_tokenizer/preprocessor_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/tokenizer_config.json,7344,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/tokenizer_config.json',
                                'qwen-tts,Qwen3-TTS-12Hz-1.7B-VoiceDesign/vocab.json,2776833,0,https://www.modelscope.cn/models/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign/resolve/main/vocab.json'],
                        'info_links': ['https://www.modelscope.cn/collections/Qwen/Qwen3-TTS'],
                        "preset_sample": []},
 'pose_studio_sam3d_body_package': {'id': 37,
                                    'name': '[37]Pose Studio SAM 3D Body姿势解析模型包',
                                    'note': '参考图姿势解析，供Pose Studio、QwenPose和MiniMax-H3(Pose)使用|显存需求：★★☆ 速度：★★★',
                                    'files': ['controlnet,yzd-v/DWPose/yolox_l.onnx,216746733,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/yolox_l.onnx,https://huggingface.co/yzd-v/DWPose/resolve/main/yolox_l.onnx',
                                              'sam3dbody,model.ckpt,2109129346,0,https://www.modelscope.cn/models/facebook/sam-3d-body-dinov3/resolve/master/model.ckpt,https://huggingface.co/jetjodh/sam-3d-body-dinov3/resolve/main/model.ckpt',
                                              'sam3dbody,model_config.yaml,1488,0,https://www.modelscope.cn/models/facebook/sam-3d-body-dinov3/resolve/master/model_config.yaml,https://huggingface.co/jetjodh/sam-3d-body-dinov3/resolve/main/model_config.yaml',
                                              'sam3dbody,assets/mhr_model.pt,696110248,0,https://www.modelscope.cn/models/facebook/sam-3d-body-dinov3/resolve/master/assets/mhr_model.pt,https://huggingface.co/jetjodh/sam-3d-body-dinov3/resolve/main/assets/mhr_model.pt',
                                              'birefnet,BiRefNet_lite/BiRefNet_config.py,298,,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/birefnet/BiRefNet_lite/BiRefNet_config.py,https://huggingface.co/ZhengPeng7/BiRefNet_lite/resolve/main/BiRefNet_config.py',
                                              'birefnet,BiRefNet_lite/birefnet.py,92134,,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/birefnet/BiRefNet_lite/birefnet.py,https://huggingface.co/ZhengPeng7/BiRefNet_lite/resolve/main/birefnet.py',
                                              'birefnet,BiRefNet_lite/config.json,410,,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/birefnet/BiRefNet_lite/config.json,https://huggingface.co/ZhengPeng7/BiRefNet_lite/resolve/main/config.json',
                                              'birefnet,BiRefNet_lite/model.safetensors,177634392,,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/birefnet/BiRefNet_lite/model.safetensors,https://huggingface.co/ZhengPeng7/BiRefNet_lite/resolve/main/model.safetensors',
                                              'loras,VNCCS_QI2_PoseStudioV1.1.safetensors,159436408,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/VNCCS_QI2_PoseStudioV1.1.safetensors,https://huggingface.co/MIUProject/VNCCS_PoseStudio_QI2.1/resolve/main/VNCCS_QI2_PoseStudioV1.1.safetensors',
                                              'loras,qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,913314512,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors'

],
                                    'info_links': ['https://modelscope.cn/models/facebook/sam-3d-body-dinov3',
                                                   'https://github.com/AHEKOT/ComfyUI_VNCCS_Utils'],
                                    'preset_sample': []},
 'gaussian_studio_sharp_package': {'id': 38,
                                   'name': '[38]Qwen2.1自由视角+SHARP 3DGS预置包',
                                   'note': 'Qwen2.1自由视角生成，图1原图，图2高斯调整视角图|显存需求：★★★ 速度：★★',
                                   'files': ['sharp,sharp_2572gikvuh.pt,2809738232,0,https://modelscope.cn/models/apple/Sharp/resolve/master/sharp_2572gikvuh.pt,https://huggingface.co/apple/Sharp/resolve/main/sharp_2572gikvuh.pt',
                                             'diffusion_models,qwen_image_2.1_int8_convrot.safetensors,7256783064,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/diffusion_models/qwen_image_2.1_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/diffusion_models/qwen_image_2.1_int8_convrot.safetensors',
                                             'text_encoders,qwen3vl_8b_int8_convrot.safetensors,9350798360,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/text_encoders/qwen3vl_8b_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/text_encoders/qwen3vl_8b_int8_convrot.safetensors',
                                             'vae,qwen_image_2.1_vae_bf16.safetensors,675509688,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/vae/qwen_image_2.1_vae_bf16.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/vae/qwen_image_2.1_vae_bf16.safetensors',
                                             'loras,QI2.1_AnyAngle.safetensors,119590312,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/QI2.1_AnyAngle.safetensors,https://huggingface.co/lilylilith/QI_2.1_AnyAngle/resolve/main/QI2.1_AnyAngle.safetensors',
                                             'loras,qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,913314512,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors'],
                                   'info_links': ['https://modelscope.cn/models/apple/Sharp/',
                                                  'https://huggingface.co/lilylilith/QI_2.1_AnyAngle'],
                                   'preset_sample': []},
 'bernini_r_package': {'id': 39,
                       'name': '[39]Bernini-R图像编辑/多图视频/视频编辑模型包',
                       'note': 'Bernini图像编辑、多图视频和视频编辑共用模型包，包含RIFE插帧|显存需求：★★★★★ 速度：★',
                       'files': ['diffusion_models,wan2.2_bernini_r_high_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_high_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_high_noise_int8_convrot.safetensors',
                                 'diffusion_models,wan2.2_bernini_r_low_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors',
                                 'diffusion_models,Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors,3052113849,0,https://www.modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan2_1-VACE_module_14B_fp8_e4m3fn.safetensors',
                                 'loras,Bernini-R_LightX2V_high_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_high_noise.safetensors,https://huggingface.co/rzgar/Bernini-R-LightX2V-4step-loras/resolve/main/Bernini-R_LightX2V_high_noise.safetensors',
                                 'loras,Bernini-R_LightX2V_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_low_noise.safetensors,https://huggingface.co/rzgar/Bernini-R-LightX2V-4step-loras/resolve/main/Bernini-R_LightX2V_low_noise.safetensors',
                                 'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                                 'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                                 'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                       'info_links': ['https://www.modelscope.cn/models/Comfy-Org/Bernini-R'],
                       'preset_sample': []},
 'krea2_package': {'id': 40,
                   'name': '[40]Krea2全功能/图像编辑/动漫转真人模型包',
                   'note': 'Krea2全功能、图像编辑与动漫转真人共用模型包，支持深度图、姿势控图和重绘|显存需求：★★★ 速度：★★★',
                   'files': ['diffusion_models,krea2_turbo_int8_convrot.safetensors,13492686496,0,https://modelscope.cn/models/Comfy-Org/Krea-2/resolve/master/diffusion_models/krea2_turbo_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Krea-2/resolve/main/diffusion_models/krea2_turbo_int8_convrot.safetensors',
                             'loras,krea2_identity_edit_v1_2.safetensors,1828256432,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/krea2_identity_edit_v1_2.safetensors,https://huggingface.co/conradlocke/krea2-identity-edit/resolve/main/krea2_identity_edit_v1_2.safetensors',
                             'loras,Krea2_Anything2RealCharacters-V3.safetensors,228587720,0,https://modelscope.cn/models/zhouwenbin1994/Krea2_Anything2RealCharacters-V3/resolve/20260823031930/Krea2_Anything2RealCharacters-V3.safetensors,https://huggingface.co/WarmBloodAban/Krea2_Anything2RealCharacters/resolve/main/Krea2_Anything2RealCharacters-V3.safetensors',
                             'loras,depth-control-lora.safetensors,861995928,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/depth-control-lora.safetensors,https://huggingface.co/Patil/Krea-2-depth-controlnet/resolve/main/depth-control-lora.safetensors',
                             'loras,krea2_turbo_openpose_controlnet.safetensors,228587504,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/krea2_turbo_openpose_controlnet.safetensors,https://huggingface.co/thedeoxen/Krea-2-pose-controlnet/resolve/main/krea2_turbo_openpose_controlnet.safetensors',
                             'loras,krea2_anypaint_rank32.safetensors,228587752,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/krea2_anypaint_rank32.safetensors,https://huggingface.co/yijunwang2/krea2-anypaint/resolve/main/krea2_anypaint_rank32.safetensors',
                             'loras,krea2filterbypass3.safetensors,160,0,https://hf-mirror.com/uzumix/krea2filterbypass3.safetensors/resolve/main/krea2filterbypass3.safetensors,https://huggingface.co/uzumix/krea2filterbypass3.safetensors/resolve/main/krea2filterbypass3.safetensors',
                             'text_encoders,qwen3vl_4b_fp8_scaled.safetensors,5242467968,0,https://modelscope.cn/models/Comfy-Org/Krea-2/resolve/master/text_encoders/qwen3vl_4b_fp8_scaled.safetensors,https://huggingface.co/Comfy-Org/Krea-2/resolve/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors',
                             'vae,qwen_image_vae.safetensors,253806246,0,https://modelscope.cn/models/Comfy-Org/Krea-2/resolve/master/vae/qwen_image_vae.safetensors,https://huggingface.co/Comfy-Org/Krea-2/resolve/main/vae/qwen_image_vae.safetensors',
                             'upscale_models,4x-AnimeSharp.pth,67010245,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/upscale_models/4x-AnimeSharp.pth,https://huggingface.co/Kim2091/AnimeSharp/resolve/main/4x-AnimeSharp.pth'],
                   'info_links': ['https://modelscope.cn/models/krea/Krea-2-Turbo',
                                  'https://huggingface.co/WarmBloodAban/Krea2_Anything2RealCharacters',
                                  'https://www.modelscope.cn/models/hf/conradlocke-krea2-identity-edit'],
                   'preset_sample': []},
 'liveportrait_exp_package': {'id': 41,
                              'name': '[41]LivePortrait Exp表情编辑模型包',
                              'note': 'LivePortrait图像/视频表情编辑|显存需求：★ 速度：★★★★',
                              'files': ['liveportrait,appearance_feature_extractor.safetensors,3361936,0,https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/resolve/master/appearance_feature_extractor.safetensors,https://huggingface.co/Kijai/LivePortrait_safetensors/resolve/main/appearance_feature_extractor.safetensors',
                                        'liveportrait,motion_extractor.safetensors,112496256,0,https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/resolve/master/motion_extractor.safetensors,https://huggingface.co/Kijai/LivePortrait_safetensors/resolve/main/motion_extractor.safetensors',
                                        'liveportrait,warping_module.safetensors,182158564,0,https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/resolve/master/warping_module.safetensors,https://huggingface.co/Kijai/LivePortrait_safetensors/resolve/main/warping_module.safetensors',
                                        'liveportrait,spade_generator.safetensors,221771768,0,https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/resolve/master/spade_generator.safetensors,https://huggingface.co/Kijai/LivePortrait_safetensors/resolve/main/spade_generator.safetensors',
                                        'liveportrait,stitching_retargeting_module.safetensors,911836,0,https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/resolve/master/stitching_retargeting_module.safetensors,https://huggingface.co/Kijai/LivePortrait_safetensors/resolve/main/stitching_retargeting_module.safetensors',
                                        'ultralytics,face_yolov8n.pt,6230011,0,https://www.modelscope.cn/models/Bingsu/adetailer/resolve/master/face_yolov8n.pt,https://huggingface.co/Bingsu/adetailer/resolve/main/face_yolov8n.pt'],
                              'info_links': ['https://www.modelscope.cn/models/Kijai/LivePortrait_safetensors/files',
                                             'https://github.com/PowerHouseMan/ComfyUI-AdvancedLivePortrait'],
                              'preset_sample': []},
 'wan_uni3c_t2v_package': {'id': 42,
                           'name': '[42]Wan-Uni3C T2V运镜模型包',
                           'note': '万相Uni3C文生视频，使用参考视频控制运镜|显存需求：★★★★ 速度：★',
                           'files': ['diffusion_models,wan2.1_t2v_14B_fp8_scaled.safetensors,14293896178,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/diffusion_models/wan2.1_t2v_14B_fp8_scaled.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/diffusion_models/wan2.1_t2v_14B_fp8_scaled.safetensors',
                                     'diffusion_models,wan2.2_bernini_r_low_noise_int8_convrot.safetensors,14535868680,0,https://www.modelscope.cn/models/Comfy-Org/Bernini-R/resolve/master/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Bernini-R/resolve/main/diffusion_models/wan2.2_bernini_r_low_noise_int8_convrot.safetensors',
                                     'loras,lightx2v_T2V_14B_cfg_step_distill_v2_lora_rank64_bf16.safetensors,630697104,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/loras/lightx2v_T2V_14B_cfg_step_distill_v2_lora_rank64_bf16.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Lightx2v/lightx2v_T2V_14B_cfg_step_distill_v2_lora_rank64_bf16.safetensors',
                                     'loras,Bernini-R_LightX2V_low_noise.safetensors,1244141856,0,https://modelscope.cn/models/rzgar/Bernini-R-LightX2V-4step-loras/resolve/master/Bernini-R_LightX2V_low_noise.safetensors,https://huggingface.co/rzgar/Bernini-R-LightX2V-4step-loras/resolve/main/Bernini-R_LightX2V_low_noise.safetensors',
                                     'text_encoders,nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors,6749480621,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/wan_umt5_xxl_v2_int8-convrot.safetensors,https://huggingface.co/rzgar/NSFW-Wan-UMT5-XXL-V2/resolve/main/encoders/nsfw_wan_umt5_xxl_v2_int8-convrot.safetensors',
                                     'vae,wan_2.1_vae.safetensors,253815318,0,https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/master/split_files/vae/wan_2.1_vae.safetensors,https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors',
                                     'model_patches,Wan21_Uni3C_controlnet_fp16.safetensors,1997314376,0,https://www.modelscope.cn/models/Kijai/WanVideo_comfy/resolve/master/Wan21_Uni3C_controlnet_fp16.safetensors,https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan21_Uni3C_controlnet_fp16.safetensors',
                                     'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl'],
                           'info_links': ['https://modelscope.cn/models/Comfy-Org/Wan_2.1_ComfyUI_repackaged'],
                           'preset_sample': []},
 'minimax_h3_package': {'id': 43,
                        'name': '[43]MiniMax H3文生、图生、多参考图、片段重建模型包',
                        'note': 'MiniMax H3文生视频、首尾帧图生视频、多参考图视频和片段重建，支持原生音频及RIFE插帧|显存需求：★★★ 速度：★',
                        'files': ['diffusion_models,minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors,20970379632,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors,https://huggingface.co/smhfacct/Minimax-H3-fl2va-ref2va-hybrid-models/resolve/main/minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors',
                                  'loras,minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors,1956193000,0,https://modelscope.cn/models/lightx2v/Minimax-h3-Turbo/resolve/master/minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors,https://huggingface.co/lightx2v/Minimax-h3-Turbo/resolve/main/minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors',
                                  'text_encoders,qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors,15687142551,0,https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',
                                  'vae,minimax_h3_video_vae_int8_convrot.safetensors,3171670912,0,https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/vae/minimax_h3_video_vae_int8_convrot.safetensors,https://huggingface.co/Kijai/MiniMax-H3-experimental/resolve/main/minimax_h3_video_vae_int8_convrot.safetensors',
                                  'vae_approx,taeh3.safetensors,9791388,0,https://modelscope.cn/models/Kijai/MiniMax-H3-TAE/resolve/master/vae_approx/taeh3.safetensors,https://huggingface.co/Kijai/MiniMax-H3-TAE/resolve/main/vae_approx/taeh3.safetensors',
                                  'vae,minimax_h3_audio_vae_fp32.safetensors,605254808,0,https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/vae/minimax_h3_audio_vae_fp32.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/vae/minimax_h3_audio_vae_fp32.safetensors',
                                  'latent_upscale_models,minimax_h3_latent_upscaler_3d_bf16.safetensors,690592992,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/latent_upscale_models/minimax_h3_latent_upscaler_3d_bf16.safetensors,https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/resolve/main/minimax_h3_latent_upscaler_3d_conv_v1/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors',
                                  'model_patches,minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors,4531220608,0,https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/model_patches/minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors',
                                  'controlnet,rife/flownet.pkl,24636301,0,https://www.modelscope.cn/models/windecay/rife/resolve/master/flownet.pkl,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/controlnet/rife/flownet.pkl',
                                  'insightface,models/buffalo_l/det_10g.onnx,16923827,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/det_10g.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/det_10g.onnx',
                                  'detection,mediapipe_face_fp32.safetensors,5423900,0,https://www.modelscope.cn/models/Comfy-Org/mediapipe/resolve/master/detection/mediapipe_face_fp32.safetensors,https://huggingface.co/Comfy-Org/mediapipe/resolve/main/detection/mediapipe_face_fp32.safetensors',
                                  'controlnet,dw-ll_ucoco_384.onnx,134399116,0,https://www.modelscope.cn/models/zhangjin/DWPose/resolve/master/dw-ll_ucoco_384.onnx,https://huggingface.co/yzd-v/DWPose/resolve/main/dw-ll_ucoco_384.onnx',
                                  'insightface,models/buffalo_l/w600k_r50.onnx,174383860,0,https://www.modelscope.cn/models/metercai/SimpleSDXL2/resolve/master/SimpleModels/insightface/models/buffalo_l/w600k_r50.onnx,https://huggingface.co/metercai/SimpleSDXL2/resolve/main/SimpleModels/insightface/models/buffalo_l/w600k_r50.onnx'],
                        'info_links': ['https://modelscope.cn/models/Comfy-Org/MiniMax-H3'],
                        'preset_sample': []},
 'topaz_starlight_package': {'id': 44,
                             'name': '[44]Topaz Starlight SLP-26视频超分/增强资源包',
                             'note': 'Topaz星光模型视频超分/增强所需的后端、模型，仅供学习试用，喜欢请支持Topaz！|显存需求：★★★★★ 速度：★',
                             'min_launcher_version': '4.0.8',
                             'files': [],
                             'resource_bundles': [
                                 {
                                     'id': 'topaz_engine_slp26',
                                     'type': 'archive',
                                     'version': 'neuroserver171-slp26',
                                     'min_launcher_version': '4.0.8',
                                     'display_name': {
                                         'en': 'Topaz Starlight runtime + SLP-26 model',
                                         'cn': 'Topaz星光运行环境与SLP-26模型'
                                     },
                                     'file_name': 'topaz_engine.zip',
                                     'url': 'https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/topaz_engine.zip',
                                     'size': 13372663393,
                                     'sha256': 'cc06eb17488c24f12171d6e6b67d8c75f43b0b2d983538ae7cbae3300636cb8c',
                                     'install_base': 'models_root',
                                     'install_subdir': 'topaz_engine',
                                     'archive_root': '',
                                     'required_paths': [
                                         'neuroserver171/neuroserver.exe',
                                         'bin171/ffmpeg.exe',
                                         'bin171/ffprobe.exe',
                                         'models/slp26/'
                                     ]
                                 }
                             ],
                             'info_links': ['https://www.topazlabs.com/'],
                             'preset_sample': []},
 'qwen_image21_package': {'id': 45,
                          'name': '[45]Qwen2.1图像编辑预置包',
                          'note': 'Qwen2.1多图编辑，最多支持九图，包含扩图、换装|显存需求：★★★ 速度：★★',
                          'files': ['diffusion_models,qwen_image_2.1_int8_convrot.safetensors,7256783064,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/diffusion_models/qwen_image_2.1_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/diffusion_models/qwen_image_2.1_int8_convrot.safetensors',
                                    'text_encoders,qwen3vl_8b_int8_convrot.safetensors,9350798360,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/text_encoders/qwen3vl_8b_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/text_encoders/qwen3vl_8b_int8_convrot.safetensors',
                                    'vae,qwen_image_2.1_vae_bf16.safetensors,675509688,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/vae/qwen_image_2.1_vae_bf16.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/vae/qwen_image_2.1_vae_bf16.safetensors',
                                    'loras,qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,913314512,0,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/loras/qwen_image_2.1_turbo_lora_avg_rank_178_bf16.safetensors',
                                    'loras,qwen-image-2.1-outpaint-v2.safetensors,159436576,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/qwen-image-2.1-outpaint-v2.safetensors,https://huggingface.co/ausboss/Qwen-Image-2.1-Outpaint-LoRA/resolve/main/qwen-image-2.1-outpaint-v2.safetensors',
                                    'loras,qwen-image-2.1-outfit-swap.safetensors,159436488,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/qwen-image-2.1-outfit-swap.safetensors,https://huggingface.co/ausboss/Qwen-Image-2.1-Outfit-Swap-Consistency-LoRA/resolve/main/qwen-image-2.1-outfit-swap.safetensors'],
                          'info_links': ['https://modelscope.cn/models/Qwen/Qwen-Image-2.1/summary', 'https://modelscope.cn/models/windecay/SimpAI_dev/tree/master/SimpleModels/loras', 'https://huggingface.co/ausboss/Qwen-Image-2.1-Outpaint-LoRA', 'https://huggingface.co/ausboss/Qwen-Image-2.1-Outfit-Swap-Consistency-LoRA'],
                          'preset_sample': []},
 'vosr2_package': {'id': 46,
                    'name': '[46]VOSR2图像放大模型包',
                    'note': 'VOSR2图像超清放大，支持文字修复|显存需求：★★★ 速度：★★',
                    'files': ['vosr2,VOSR2/args.json,816,0,https://modelscope.cn/models/LULALULALU/VOSR_CKPT/resolve/c8b0ae70beb01a011a74e4d5cfa242f52645a77a/VOSR2/args.json,https://huggingface.co/CSWRY/VOSR/resolve/f24b3061b7f350b81e1907bdcfc27f71fb4ff3f3/VOSR2/args.json',
                              'vosr2,VOSR2/checkpoints/ema_model.safetensors,5576385424,0,https://modelscope.cn/models/LULALULALU/VOSR_CKPT/resolve/c8b0ae70beb01a011a74e4d5cfa242f52645a77a/VOSR2/checkpoints/ema_model.safetensors,https://huggingface.co/CSWRY/VOSR/resolve/f24b3061b7f350b81e1907bdcfc27f71fb4ff3f3/VOSR2/checkpoints/ema_model.safetensors',
                              'vosr2,VOSR2/Qwen-Image-vae-2d/config.json,754,0,https://modelscope.cn/models/LULALULALU/VOSR_CKPT/resolve/c8b0ae70beb01a011a74e4d5cfa242f52645a77a/Qwen-Image-vae-2d/config.json,https://huggingface.co/CSWRY/VOSR/resolve/f24b3061b7f350b81e1907bdcfc27f71fb4ff3f3/Qwen-Image-vae-2d/config.json',
                              'vosr2,VOSR2/Qwen-Image-vae-2d/diffusion_pytorch_model.safetensors,178418892,0,https://modelscope.cn/models/LULALULALU/VOSR_CKPT/resolve/c8b0ae70beb01a011a74e4d5cfa242f52645a77a/Qwen-Image-vae-2d/diffusion_pytorch_model.safetensors,https://huggingface.co/CSWRY/VOSR/resolve/f24b3061b7f350b81e1907bdcfc27f71fb4ff3f3/Qwen-Image-vae-2d/diffusion_pytorch_model.safetensors',
                              'vosr2,VOSR2/dinov2_vitl14_pretrain.pth,1217586395,0,https://modelscope.cn/models/LULALULALU/VOSR_CKPT/resolve/c8b0ae70beb01a011a74e4d5cfa242f52645a77a/torch_cache/checkpoints/dinov2_vitl14_pretrain.pth,https://huggingface.co/CSWRY/VOSR/resolve/f24b3061b7f350b81e1907bdcfc27f71fb4ff3f3/torch_cache/checkpoints/dinov2_vitl14_pretrain.pth'],
                    'info_links': ['https://github.com/cswry/VOSR'],
                    'preset_sample': []},
 'flux3_klein_package': {
     'id': 47,
     'name': '[47]Flux3-Klein图像编辑预置包',
     'note': 'Flux3-Klein图像编辑与文生图-默认模型[INT8蒸馏版]|显存需求：★★★ 速度：★★★',
     'files': [
         'diffusion_models,flux3_image_klein_sd_int8_convrot.safetensors,5827874779,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/flux3_image_klein_sd_int8_convrot.safetensors,https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/resolve/main/diffusion_models/flux3_image_klein_sd_int8_convrot.safetensors',
         'text_encoders,qwen3vl_4b_fp8_scaled.safetensors,5242467968,0,https://modelscope.cn/models/Comfy-Org/Krea-2/resolve/master/text_encoders/qwen3vl_4b_fp8_scaled.safetensors,https://huggingface.co/Comfy-Org/Krea-2/resolve/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors',
         'vae,flux2-vae.safetensors,336211292,0,https://www.modelscope.cn/models/Comfy-Org/flux2-klein-4B/resolve/master/split_files/vae/flux2-vae.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/vae/flux2-vae.safetensors',
         'text_encoders,qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors,6724090780,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors,https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/resolve/main/text_encoders/qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/black-forest-labs/flux-3-image-klein-comfy'],
     'preset_sample': [],
 },
 'moss_image_package': {
     'id': 48,
     'name': '[48]MOSS-Image图像生成预置包',
     'note': 'MOSS文生图、图像变化、放大、局部细化及控图，包含Turbo加速|显存需求：★★★ 速度：★★☆',
     'files': [
         'diffusion_models,moss_image_sft_int8_convrot.safetensors,5413698958,0,https://modelscope.cn/models/Comfy-Org/MOSS-Image/resolve/master/diffusion_models/moss_image_sft_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/diffusion_models/moss_image_sft_int8_convrot.safetensors',
         'text_encoders,qwen3.5_9b_w4a8_gptq.safetensors,7343591088,0,https://modelscope.cn/models/Comfy-Org/MOSS-Image/resolve/master/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors,https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors',
         'vae,flux2-vae.safetensors,336211292,0,https://www.modelscope.cn/models/Comfy-Org/flux2-klein-4B/resolve/master/split_files/vae/flux2-vae.safetensors,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/vae/flux2-vae.safetensors',
         'upscale_models,4x-AnimeSharp.pth,67010245,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/upscale_models/4x-AnimeSharp.pth',
         'loras,8-steps-dmd2-lora.safetensors,1189176800,0,https://modelscope.cn/models/lodestones/Kromoss/resolve/master/8-steps-dmd2-lora.safetensors,https://huggingface.co/lodestones/Kromoss/resolve/main/8-steps-dmd2-lora.safetensors',
         'loras,moss_image_color_depth_control.safetensors,313063368,e5c0c3efd05e4269207a39de6005798f14c90c6687c89c54eaffe4b76c43a763,https://modelscope.cn/models/Comfy-Org/MOSS-Image/resolve/master/loras/moss_image_color_depth_control.safetensors,https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/loras/moss_image_color_depth_control.safetensors',
         'loras,snapref_moss_v4_fp8.safetensors,740043664,b8ab715273184e04524ac20be11fde44883d8a54acb3a330a5953fae3584eae9,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/snapref_moss_v4_fp8.safetensors,https://huggingface.co/0ppxnhximxr/SnapRef-Moss-v4/resolve/main/snapref_moss_v4_fp8.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/MOSS-Image', 'https://huggingface.co/Comfy-Org/MOSS-Image', 'https://github.com/OpenMOSS/MOSS-Image', 'https://modelscope.cn/models/lodestones/Kromoss', 'https://huggingface.co/lodestones/Kromoss', 'https://github.com/ArcAnima/SnapRef', 'https://huggingface.co/0ppxnhximxr/SnapRef-Moss-v4'],
     'preset_sample': [],
 },
 'pixai_tagger_package': {
     'id': 49,
     'name': '[49]PixAI标签反推模型包',
     'note': '图片标签反推，可在应用设置中选择使用|显存需求：★ 速度：★★★★★',
     'files': [
         'clip_vision,pixai-tagger-v1.0-fp16.onnx,992916002,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/clip_vision/pixai-tagger-v1.0-fp16.onnx,https://huggingface.co/Mexes/pixai-tagger-v1.0-onnx-fp32-fp16-int8/resolve/0800778563144a0e6fdf41ddadd84aae3cb0dbcf/model_fp16.onnx',
         'clip_vision,pixai-tagger-v1.0-fp16.csv,804671,0,https://hf-mirror.com/Mexes/pixai-tagger-v1.0-onnx-fp32-fp16-int8/resolve/0800778563144a0e6fdf41ddadd84aae3cb0dbcf/selected_tags.csv,https://huggingface.co/Mexes/pixai-tagger-v1.0-onnx-fp32-fp16-int8/resolve/0800778563144a0e6fdf41ddadd84aae3cb0dbcf/selected_tags.csv',
     ],
     'info_links': ['https://modelscope.cn/models/pixai-labs/pixai-tagger-v1.0'],
     'preset_sample': [],
 },
 'bonsai_package': {
     'id': 50,
     'name': '[50]Bonsai-2-27B多模态模型包',
     'note': 'Bonsai-2本地多模态模型-默认模型[Q2_0-MTP]|显存需求：★★ 速度：★★☆',
     'files': [
         'LLM,Bonsai/Ternary-Bonsai-2-27B-Converted-v2-Q2_0-MTP.gguf,8077329696,358969add43565908fcb6dc447cdc410b0fb3117b1bf47155693f1cebbb97e49,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/LLM/Bonsai/Ternary-Bonsai-2-27B-Converted-v2-Q2_0-MTP.gguf,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/LLM/Bonsai/Ternary-Bonsai-2-27B-Converted-v2-Q2_0-MTP.gguf',
         'LLM,Bonsai/Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf,629246976,6807ede61d570bb86ba34b756a0fa109edc33668604de867c6ea6d8f1d631903,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/LLM/Bonsai/Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf,https://huggingface.co/windecay/SimpleSDXL2/resolve/main/SimpleModels/LLM/Bonsai/Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf',
     ],
     'info_links': ['https://modelscope.cn/models/prism-ml/Ternary-Bonsai-2-27B-gguf'],
     'preset_sample': [],
 },
 'moss_edit_package': {
    'id': 51,
    'name': '[51]MOSS-Edit图像编辑预置包',
    'note': 'MOSS单图编辑，与MOSS-Image共用主模型|显存需求：★★ 速度：★★',
    'files': [
        'diffusion_models,moss_image_sft_int8_convrot.safetensors,5413698958,0,https://modelscope.cn/models/Comfy-Org/MOSS-Image/resolve/master/diffusion_models/moss_image_sft_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/diffusion_models/moss_image_sft_int8_convrot.safetensors',
        'text_encoders,qwen3.5_9b_w4a8_gptq.safetensors,7343591088,0,https://modelscope.cn/models/Comfy-Org/MOSS-Image/resolve/master/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors,https://huggingface.co/Comfy-Org/MOSS-Image/resolve/main/text_encoders/qwen3.5_9b_w4a8_gptq.safetensors',
        'vae,moss_image_vae_bf16.safetensors,124774710,81a27c7135775f149648fa35a58eec6d78a3e6a9bb9273885b51895cbc212d5d,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/vae/moss_image_vae_bf16.safetensors',
        'loras,moss_edit/adapter_model.safetensors,297382216,17a48b8c605dcffdedb92a2b887d18cf316505be90802717669fb6556098dcdf,https://modelscope.cn/models/ChenkinLab/Moss-Image-Edit/resolve/master/adapter_model.safetensors,https://huggingface.co/chinoll/Moss-Image-Edit/resolve/2e6ecc52b6c773dcf02723834239d7e1ac807793/adapter_model.safetensors',
        'loras,moss_edit/adapter_config.json,53712,b6b471cf7bc77b0874af03be618f8a06b6997d92b35de12c47a06b292ade2669,https://modelscope.cn/models/ChenkinLab/Moss-Image-Edit/resolve/master/adapter_config.json,https://huggingface.co/chinoll/Moss-Image-Edit/resolve/2e6ecc52b6c773dcf02723834239d7e1ac807793/adapter_config.json',
    ],
    'info_links': ['https://modelscope.cn/models/ChenkinLab/Moss-Image-Edit', 'https://github.com/Chenkin-x/ComfyUI-Moss-Image-Edit', 'https://huggingface.co/chinoll/Moss-Image-Edit'],
    'preset_sample': [],
 },
 'p_h3_image_package': {
     'id': 52,
     'name': '[52]P-H3-Image图像生成预置包',
     'note': 'P-H3文生图与多图编辑，使用H3混合模型，固定8步|显存需求：★★★ 速度：★★★',
     'files': [
         'diffusion_models,minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors,20970379632,0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors,https://huggingface.co/smhfacct/Minimax-H3-fl2va-ref2va-hybrid-models/resolve/main/minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors',
         'loras,p-h3-image_lora_bf16.safetensors,1956195360,0e9013ae2873e3415dcb7bb59a9677293bdbdb6f663e138a79bb9bdced00ea61,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/p-h3-image_lora_bf16.safetensors,https://huggingface.co/PrunaAI/P-H3-Image-Comfy/resolve/main/loras/p-h3-image_lora_bf16.safetensors',
         'text_encoders,p-h3-image_text_encoder_int8_convrot.safetensors,5120870504,fb42c9ff0597e61729475d0b48b69b591ffe06d0b442a79dde22b14fadbe1c0f,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors,https://huggingface.co/PrunaAI/P-H3-Image-Comfy/resolve/main/text_encoders/p-h3-image_text_encoder_int8_convrot.safetensors',
         'vae,p-h3-image_vae_int8_convrot.safetensors,3146996440,583e0d43354b6b833aa9a0815a5fac831b1ef6d0c19a7eaa0616980a3dab5ffe,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/vae/p-h3-image_vae_int8_convrot.safetensors,https://huggingface.co/PrunaAI/P-H3-Image-Comfy/resolve/main/vae/p-h3-image_vae_int8_convrot.safetensors',
     ],
     'info_links': ['https://huggingface.co/PrunaAI/P-H3-Image-Comfy'],
     'preset_sample': [],
 },
 'relayvsr_package': {
     'id': 53,
     'name': '[53]RelayVSR视频放大预置包',
     'note': '视频2倍、4倍超清放大，保留原帧率和音轨|显存需求：★ 速度：★★★★',
     'files': [
         'diffusion_models,relayvsr_x2_int8_convrot.safetensors,5163295248,240e75e0c17cf2845d559b25254a230ff7458f81449d7a8c5e7e3fb8275c7b3c,https://modelscope.cn/models/Comfy-Org/RelayVSR/resolve/e3fa046f9e828f1040fede44cd23422374914e3d/diffusion_models/relayvsr_x2_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/RelayVSR/resolve/340486a3adf9544e660e9146911c3ced59e58dd3/diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors',
         'diffusion_models,relayvsr_x4_int8_convrot.safetensors,5164179952,21303b3c5f9ab4e1fd3fe00df5dd2e0b343f0cf2e3d269e03a9872000a313a2e,https://modelscope.cn/models/Comfy-Org/RelayVSR/resolve/e3fa046f9e828f1040fede44cd23422374914e3d/diffusion_models/relayvsr_x4_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/RelayVSR/resolve/340486a3adf9544e660e9146911c3ced59e58dd3/diffusion_models/relayvsr_x4_int8_convrot.safetensors',
         'vae,relayvsr_flash_vae_x2_fp32.safetensors,127759464,b5bb0339acb5b52545911ea29a51b4c5b805776a779222b5a14591571f42e21c,https://modelscope.cn/models/Comfy-Org/RelayVSR/resolve/e3fa046f9e828f1040fede44cd23422374914e3d/vae/relayvsr_flash_vae_x2_fp32.safetensors,https://huggingface.co/Comfy-Org/RelayVSR/resolve/340486a3adf9544e660e9146911c3ced59e58dd3/vae/relayvsr_flash_vae_x2_fp32.safetensors',
         'vae,relayvsr_flash_vae_x4_fp32.safetensors,127759784,7b8b8c99275fd5c4501b0589cc7b4c4506456a5df83160ef4e207e147b30f714,https://modelscope.cn/models/Comfy-Org/RelayVSR/resolve/e3fa046f9e828f1040fede44cd23422374914e3d/vae/relayvsr_flash_vae_x4_fp32.safetensors,https://huggingface.co/Comfy-Org/RelayVSR/resolve/340486a3adf9544e660e9146911c3ced59e58dd3/vae/relayvsr_flash_vae_x4_fp32.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/RelayVSR', 'https://huggingface.co/Comfy-Org/RelayVSR', 'https://github.com/kopperx/RelayVSR'],
     'preset_sample': [],
 },
 'minimax_h3_image_package': {
     'id': 54,
     'name': '[54]MiniMax H3 Image图像生成预置包',
     'note': 'MiniMax H3文生图与多图编辑-默认模型[INT8剪枝版]|显存需求：★★★ 速度：★★★',
     'files': [
         'diffusion_models,minimax_h3_image_pruned_int8_convrot.safetensors,20979314802,83eb140f1ff95c068f8a6886e6d3f3d0d4ab2e07bb2fe6d2ef992a51146ee622,https://modelscope.cn/models/Comfy-Org/MiniMax-H3-Image/resolve/b8ebf14be96f02e5c58960620a101de71b0bd9f3/diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/diffusion_models/minimax_h3_image_pruned_int8_convrot.safetensors',
         'text_encoders,qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors,15687142551,0,https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',
         'vae,minimax_h3_image_vae_fp16.safetensors,1168505312,d80e9c2e5cfc9844869961ff5a58c9a9e52182df6bfb30b26018dd7f348721af,https://modelscope.cn/models/Comfy-Org/MiniMax-H3-Image/resolve/b8ebf14be96f02e5c58960620a101de71b0bd9f3/vae/minimax_h3_image_vae_fp16.safetensors,https://huggingface.co/Comfy-Org/MiniMax-H3-Image/resolve/main/vae/minimax_h3_image_vae_fp16.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/MiniMax-H3-Image', 'https://huggingface.co/Comfy-Org/MiniMax-H3-Image'],
     'preset_sample': [],
 },
 'idol_package': {
     'id': 55,
     'name': '[55]Idol单图转3D预置包',
     'note': '从单张图片生成带顶点颜色的 GLB 网格及转台预览视频',
     'files': [
         'diffusion_models,idol_fp16.safetensors,741106994,9abf6a99fc6bdad701901b12de8fe1b256f02cae4948f7489d25d86b11b52a93,https://modelscope.cn/models/Comfy-Org/Idol/resolve/master/diffusion_models/idol_fp16.safetensors,https://huggingface.co/Comfy-Org/Idol/resolve/main/diffusion_models/idol_fp16.safetensors',
         'clip_vision,dino_v3_vit_h_bf16.safetensors,1681247696,a29ef35101a16966972a0d50732a6f3a608ff7cfffb2afa9bbe9007cb842cc53,https://modelscope.cn/models/Comfy-Org/Idol/resolve/master/clip_vision/dino_v3_vit_h_bf16.safetensors,https://huggingface.co/Comfy-Org/Idol/resolve/main/clip_vision/dino_v3_vit_h_bf16.safetensors',
         'vae,idol_decoder_fp16.safetensors,576148442,6a146a1e6b2653f74422f7ea835eb8715c547c7de8fc4545051f15c247ae54a9,https://modelscope.cn/models/Comfy-Org/Idol/resolve/master/vae/idol_decoder_fp16.safetensors,https://huggingface.co/Comfy-Org/Idol/resolve/main/vae/idol_decoder_fp16.safetensors',
         'vae,flux2-vae.safetensors,336211292,868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3,https://modelscope.cn/models/Comfy-Org/Idol/resolve/master/vae/flux2-vae.safetensors,https://huggingface.co/Comfy-Org/Idol/resolve/main/vae/flux2-vae.safetensors',
         'background_removal,birefnet.safetensors,444473596,9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154,https://modelscope.cn/models/Comfy-Org/BiRefNet/resolve/master/background_removal/birefnet.safetensors,https://huggingface.co/Comfy-Org/BiRefNet/resolve/main/background_removal/birefnet.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/Idol', 'https://huggingface.co/Comfy-Org/Idol'],
     'preset_sample': [],
 },
 'minimax_music3_package': {
     'id': 56,
     'name': '[56]MiniMax Music 3音乐生成预置包',
     'note': 'MiniMax Music 3文生音乐与人声歌曲-默认模型[FP16主模型+INT8剪枝文本编码器]|显存需求：★★ 速度：★★★',
     'files': [
         'diffusion_models,minimax_music3_dit_fp16.safetensors,4914197682,45494a2b6b69af115902ff28eaf54118d19067aa54da01000f3e3efce7ba0e34,https://modelscope.cn/models/Comfy-Org/MiniMax-Music-3/resolve/master/diffusion_models/minimax_music3_dit_fp16.safetensors,https://huggingface.co/Comfy-Org/MiniMax-Music-3/resolve/main/diffusion_models/minimax_music3_dit_fp16.safetensors',
         'text_encoders,minimax_music3_text_encoder_pruned_int8_convrot.safetensors,9196611886,010b7416d2336a08c711bc22ee65849c9623069ddb7d89bec011a75699e52014,https://modelscope.cn/models/Comfy-Org/MiniMax-Music-3/resolve/master/text_encoders/minimax_music3_text_encoder_pruned_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/MiniMax-Music-3/resolve/main/text_encoders/minimax_music3_text_encoder_pruned_int8_convrot.safetensors',
         'vae,minimax_music3_dav.safetensors,216696128,2a32155b769be01445fcc2a8663b910fc9e1751e18dc1c3ec528064512d9ef0c,https://modelscope.cn/models/Comfy-Org/MiniMax-Music-3/resolve/master/vae/minimax_music3_dav.safetensors,https://huggingface.co/Comfy-Org/MiniMax-Music-3/resolve/main/vae/minimax_music3_dav.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/MiniMax-Music-3', 'https://huggingface.co/Comfy-Org/MiniMax-Music-3'],
     'preset_sample': [],
 },
 'kandinsky_image_sr_package': {
     'id': 57,
     'name': '[57]Kandinsky图像放大预置包',
     'note': '图像2倍、4倍放大，共用INT8主模型；魔搭为默认源，已有FLUX.1 VAE时无需重复下载',
     'files': [
         'diffusion_models,kandinsky-sr/kandinsky_image_sr_2.0_int8_convrot.safetensors,5135652200,a9e7029891ae737dca2b91710282ca7316f310ea5f5fd13e45ac13ac737d218f,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/kandinsky-sr/kandinsky_image_sr_2.0_int8_convrot.safetensors,https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI/resolve/53fcfe9ef88b3ded2e7dc8af6b4f86184abd0786/diffusion_models/kandinsky-sr/kandinsky_image_sr_2.0_int8_convrot.safetensors',
         'vae,ae.safetensors,335304388,afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38,https://modelscope.cn/models/metercai/SimpleSDXL2/resolve/d0e7a754c6aab54ba26fabf5e5728faeeabc7a5a/SimpleModels/vae/ae.safetensors,https://huggingface.co/black-forest-labs/FLUX.1-schnell/resolve/169573f54945f633efbe126a40a5676b4228363c/ae.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/windecay/SimpAI_dev/tree/master/SimpleModels', 'https://modelscope.cn/models/kandinskylab/Kandinsky-ImageSR-2.0', 'https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI'],
     'preset_sample': [],
 },
 'kandinsky_video_sr_package': {
     'id': 58,
     'name': '[58]Kandinsky视频放大预置包',
     'note': '2倍视频放大（实验），保留源帧数、标称帧率和原音轨；魔搭为默认源，不需要4倍权重',
     'files': [
         'diffusion_models,kandinsky-sr/kandinsky6_vsr_2.0_distilled2steps_int8_convrot.safetensors,1956649720,cc5a360022a89475e436fa321ab4fc7d8f6eb42fec33c0a4c06ddf0689f75d83,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/diffusion_models/kandinsky-sr/kandinsky6_vsr_2.0_distilled2steps_int8_convrot.safetensors,https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI/resolve/53fcfe9ef88b3ded2e7dc8af6b4f86184abd0786/diffusion_models/kandinsky-sr/kandinsky6_vsr_2.0_distilled2steps_int8_convrot.safetensors',
         'vae,kandinsky-sr/kandinsky_kvae_3d_2.0_t4s16_bf16.safetensors,3477800630,f53d23209308a04f0a0732ee362fb9930b8190ae86ca0a46360d7585c33be491,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/vae/kandinsky-sr/kandinsky_kvae_3d_2.0_t4s16_bf16.safetensors,https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI/resolve/53fcfe9ef88b3ded2e7dc8af6b4f86184abd0786/vae/kandinsky-sr/kandinsky_kvae_3d_2.0_t4s16_bf16.safetensors',
         'latent_upscale_models,kandinsky-sr/kandinsky6_sr_latent_upscaler_x2_bf16.safetensors,1525535752,809b689e6c7d0a77c09407b840056a2392ed879c5721330302c8d8817af29de0,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/latent_upscale_models/kandinsky-sr/kandinsky6_sr_latent_upscaler_x2_bf16.safetensors,https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI/resolve/53fcfe9ef88b3ded2e7dc8af6b4f86184abd0786/latent_upscale_models/kandinsky-sr/kandinsky6_sr_latent_upscaler_x2_bf16.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/windecay/SimpAI_dev/tree/master/SimpleModels', 'https://modelscope.cn/models/kandinskylab/Kandinsky-6.0-VSR-2.0-distilled2steps-Diffusers', 'https://huggingface.co/PedroMarinhoDev/Kandinsky-SR-ComfyUI'],
     'preset_sample': [],
 },
 'yue2_music_package': {
     'id': 59,
     'name': '[59]YuE2音乐生成预置包',
     'note': '原创歌曲与按ABC谱重编；默认使用魔搭INT8权重',
     'files': [
         'checkpoints,yue2_3b_int8_convrot.safetensors,3960938800,96fe199377309001ed8cd26a944baeee8cc31a20ba7c36d1d3c0a7e1f4149db6,https://modelscope.cn/models/Comfy-Org/YuE2/resolve/8ccf24f3722edf5bffa0ef00fba4616c396fcb21/checkpoints/yue2_3b_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/YuE2/resolve/8e6fcf0f23252ed188b634bd50d44f4b01fba890/checkpoints/yue2_3b_int8_convrot.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/YuE2', 'https://huggingface.co/Comfy-Org/YuE2'],
     'preset_sample': [],
 },
 'yue2_cover_package': {
     'id': 60,
     'name': '[60]YuE2参考音频翻唱预置包',
     'note': '共用YuE2主模型，另需SheetSage2把参考音频转成旋律谱',
     'files': [
         'checkpoints,yue2_3b_int8_convrot.safetensors,3960938800,96fe199377309001ed8cd26a944baeee8cc31a20ba7c36d1d3c0a7e1f4149db6,https://modelscope.cn/models/Comfy-Org/YuE2/resolve/8ccf24f3722edf5bffa0ef00fba4616c396fcb21/checkpoints/yue2_3b_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/YuE2/resolve/8e6fcf0f23252ed188b634bd50d44f4b01fba890/checkpoints/yue2_3b_int8_convrot.safetensors',
         'audio_encoders,sheetsage2_bf16.safetensors,1386868122,5fd960ce3df281e3f3a889d174584d88f96247711480cf96377b12d7e8b6adc5,https://modelscope.cn/models/Comfy-Org/YuE2/resolve/8ccf24f3722edf5bffa0ef00fba4616c396fcb21/audio_encoders/sheetsage2_bf16.safetensors,https://huggingface.co/Comfy-Org/YuE2/resolve/a45d8b161c14c6cab4a373ded84a0f14dafbc6d1/audio_encoders/sheetsage2_bf16.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/YuE2', 'https://huggingface.co/Comfy-Org/YuE2'],
     'preset_sample': [],
 },
 'unlimited_svg_package': {
     'id': 61,
     'name': '[61]Unlimited图转SVG',
     'note': '将单张图片转换为 SVG 矢量图',
     'files': [
         'text_encoders,unlimited_svg.safetensors,6681443528,864b016f16c87869efd82f81d85399a4ec4efe8ab8a8f7c273919431aa7c82d9,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/text_encoders/unlimited_svg.safetensors,https://huggingface.co/jtydhr88/Unlimited-SVG-ComfyUI/resolve/653891abd55c4b3b36d2738e04f8f0a4b37d919d/unlimited_svg.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/baidu/Unlimited-SVG', 'https://huggingface.co/jtydhr88/Unlimited-SVG-ComfyUI'],
     'preset_sample': [],
 },
 'trellis2_texturing_package': {
     'id': 65,
     'name': '[65]TRELLIS.2预置包',
     'note': '将已有 GLB 白模和参考图转换为 PBR 贴图，默认使用 INT8 ConvRot 权重。',
     'files': [
         'diffusion_models,trellis_2_int8_convrot.safetensors,5253048192,d01952ad137213f6a868f86b6b877026276f84af5eec23069217475a0bad3a31,https://modelscope.cn/models/Comfy-Org/TRELLIS.2/resolve/master/diffusion_models/trellis_2_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/TRELLIS.2/resolve/main/diffusion_models/trellis_2_int8_convrot.safetensors',
         'vae,shape_enc_next_dc_f16c32_fp16.safetensors,708797208,f37c5ff5b983b68e9946060000f09bc131f3e84318a2c8b7430a81e4b4636c41,https://modelscope.cn/models/microsoft/TRELLIS.2-4B/resolve/master/ckpts/shape_enc_next_dc_f16c32_fp16.safetensors,https://huggingface.co/microsoft/TRELLIS.2-4B/resolve/main/ckpts/shape_enc_next_dc_f16c32_fp16.safetensors',
         'vae,trellis_2_texture_vae_bf16.safetensors,948461364,714e5ebf094a610e12a8e3b5175c18a62f37f6ea4218acb6073644456b73ab0e,https://modelscope.cn/models/Comfy-Org/TRELLIS.2/resolve/master/vae/trellis_2_texture_vae_bf16.safetensors,https://huggingface.co/Comfy-Org/TRELLIS.2/resolve/main/vae/trellis_2_texture_vae_bf16.safetensors',
         'clip_vision,dino_v3_vit_l.safetensors,1212559776,5cb785e458de7c460579082418af81f5c62380c181599344bdc60898c63468ee,https://modelscope.cn/models/Comfy-Org/TRELLIS.2/resolve/master/clip_vision/dino_v3_vit_l.safetensors,https://huggingface.co/Comfy-Org/TRELLIS.2/resolve/main/clip_vision/dino_v3_vit_l.safetensors',
         'background_removal,birefnet.safetensors,444473596,9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154,https://modelscope.cn/models/Comfy-Org/BiRefNet/resolve/master/background_removal/birefnet.safetensors,https://huggingface.co/Comfy-Org/BiRefNet/resolve/main/background_removal/birefnet.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/TRELLIS.2'],
     'preset_sample': [],
 },
 'direct3d_v3_package': {
     'id': 64,
     'name': '[64]Direct3D-V3 1.1 图片转 3D 预置包',
     'note': '用正面图生成粗网格，可增加左、右、背、顶、底视图参与两级细化，输出 GLB 几何网格。',
     'files': [
         'checkpoints,hunyuan_3d_v2.1.safetensors,7365943290,5f21e98a6cb99b13b5e224abaee33929570fff7af2b6a0060001559a04ba9d72,https://modelscope.cn/models/Comfy-Org/hunyuan3D_2.1_repackaged/resolve/master/hunyuan_3d_v2.1.safetensors,https://huggingface.co/Comfy-Org/hunyuan3D_2.1_repackaged/resolve/main/hunyuan_3d_v2.1.safetensors',
         'diffusion_models,direct3d_v3_1.1_512_bf16.safetensors,3041896250,3a68b77e940f4a682e91f7ae588cfd82e51d9fcd9311c81bac0a5dffe4f185d4,https://modelscope.cn/models/Comfy-Org/Direct3D-V3/resolve/master/diffusion_models/direct3d_v3_1.1_512_bf16.safetensors,https://huggingface.co/Comfy-Org/Direct3D-V3/resolve/main/diffusion_models/direct3d_v3_1.1_512_bf16.safetensors',
         'diffusion_models,direct3d_v3_1.1_1024_bf16.safetensors,3041896250,be7c985be1f7634f482ed81cc832bc8cba8efd734e5c450b5804cbfe835c142f,https://modelscope.cn/models/Comfy-Org/Direct3D-V3/resolve/master/diffusion_models/direct3d_v3_1.1_1024_bf16.safetensors,https://huggingface.co/Comfy-Org/Direct3D-V3/resolve/main/diffusion_models/direct3d_v3_1.1_1024_bf16.safetensors',
         'clip_vision,dino_v3_vit_h_bf16.safetensors,1681247696,a29ef35101a16966972a0d50732a6f3a608ff7cfffb2afa9bbe9007cb842cc53,https://modelscope.cn/models/Comfy-Org/Direct3D-V3/resolve/master/clip_vision/dino_v3_vit_h_bf16.safetensors,https://huggingface.co/Comfy-Org/Direct3D-V3/resolve/main/clip_vision/dino_v3_vit_h_bf16.safetensors',
         'background_removal,birefnet.safetensors,444473596,9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154,https://modelscope.cn/models/Comfy-Org/BiRefNet/resolve/master/background_removal/birefnet.safetensors,https://huggingface.co/Comfy-Org/BiRefNet/resolve/main/background_removal/birefnet.safetensors',
     ],
     'info_links': ['https://modelscope.cn/models/Comfy-Org/Direct3D-V3', 'https://huggingface.co/Comfy-Org/Direct3D-V3'],
     'preset_sample': [],
 },
 'ideogram46_package': {
     'id': 62,
     'name': '[62]Ideogram 4.6 图像预置包',
     'note': 'Ideogram 4.6 文生图、多图编辑与修复放大共用。下载前请确认来源方的模型许可与使用条件。',
     'files': [
         'diffusion_models,ideogram_4.6_int8_convrot.safetensors,9588217306,065b12b2ccd96cf7a79a89d8bb8bd932e7fd756b24ed249c980d1a712042d5af,https://modelscope.cn/models/ideogram-ai/Ideogram-4.6-dev-Comfy/resolve/master/diffusion_models/ideogram_4.6_int8_convrot.safetensors,https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy/resolve/main/diffusion_models/ideogram_4.6_int8_convrot.safetensors',
         'text_encoders,qwen3vl_8b_int8_convrot.safetensors,9350798360,8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f,https://modelscope.cn/models/Comfy-Org/Qwen-Image-2.1/resolve/master/text_encoders/qwen3vl_8b_int8_convrot.safetensors,https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main/text_encoders/qwen3vl_8b_int8_convrot.safetensors',
         'loras,qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors,840052936,6619532aa6cd3ee869a5efeb7f808b35fbdf48c0e96e52bcba24fdcedf2670c0,https://modelscope.cn/models/ideogram-ai/Ideogram-4.6-dev-Comfy/resolve/master/loras/qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors,https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy/resolve/main/loras/qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors',
         'vae,flux2-vae.safetensors,336211292,868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3,https://modelscope.cn/models/Comfy-Org/flux2-klein-4B/resolve/master/split_files/vae/flux2-vae.safetensors,https://huggingface.co/Comfy-Org/flux2-klein-4B/resolve/main/split_files/vae/flux2-vae.safetensors',
         'loras,ID4.6_Up_lora.safetensors,99639576,ef9eb42d86ed5645d36a48113b1fa91ad2be775d247617a22453541e9eb9e374,https://modelscope.cn/models/windecay/SimpAI_dev/resolve/master/SimpleModels/loras/ID4.6_Up_lora.safetensors,https://huggingface.co/Mayradai/ID4.6_Upscale_lora/resolve/main/ID4.6_Up_lora.safetensors',
     ],
     'info_links': [
         'https://modelscope.cn/models/ideogram-ai/Ideogram-4.6-dev-Comfy',
         'https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy',
         'https://huggingface.co/Mayradai/ID4.6_Upscale_lora',
         'https://github.com/ideogram-oss/ideogram4.6/blob/8d4685de27e2ba222dee8c757842c923f4cbb67d/model_licenses/LICENSE-IDEOGRAM-4-6-NON-COMMERCIAL',
     ],
     'preset_sample': [],
 },
}
packages["qwen4_unbound_package"] = {
    "id": qwen4_unbound.PACKAGE_ID,
    "name": "[63]Qwen4 35B A3B Unbound 多模态模型包",
    "note": "RCO-IQ3_XXS 双分片，含 Q8_0 视觉组件和内置 MTP。国内下载使用 ModelScope，支持 Strata 和 llama.cpp。",
    "files": qwen4_unbound.package_files(),
    "info_links": [f"https://hf-mirror.com/{qwen4_unbound.REPO}/tree/main/RCO-IQ3_XXS"],
    "preset_sample": [],
}
packages["qwen3_asr_06b_package"] = {
    "id": 66,
    "name": "[66]Qwen3-ASR 0.6B 语音输入模型包",
    "note": "独立 Agent、Studio VLM Chat 和 Qwen TTS 语音克隆共用的本地语音识别模型。默认优先魔搭，支持 HF 镜像备用。",
    "files": [
        "ASR,Qwen3-ASR-0.6B/chat_template.json,1161,75a8cfca24f00de72d796fbfed6858fc9614ef3dabd8696684cc3bc03a9c58ff,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/chat_template.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/chat_template.json",
        "ASR,Qwen3-ASR-0.6B/config.json,6193,76d3ae4601ce939830b2517f4a6cadb86cc51316c3900af6b020b051c21a478c,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/config.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/config.json",
        "ASR,Qwen3-ASR-0.6B/configuration.json,56,c57f6a580d63f7465c6a22ba95847aee05a1ae1181f5abddffb943d9febda061,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/configuration.json,",
        "ASR,Qwen3-ASR-0.6B/generation_config.json,142,1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/generation_config.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/generation_config.json",
        "ASR,Qwen3-ASR-0.6B/merges.txt,1671853,8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/merges.txt,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/merges.txt",
        "ASR,Qwen3-ASR-0.6B/model.safetensors,1876091704,79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/model.safetensors,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/model.safetensors",
        "ASR,Qwen3-ASR-0.6B/preprocessor_config.json,330,45e120a4eda2c20c5d7f2ea9354e63536bf35e27aa573fb7cdf78017b378770d,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/preprocessor_config.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/preprocessor_config.json",
        "ASR,Qwen3-ASR-0.6B/tokenizer_config.json,12487,4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/tokenizer_config.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/tokenizer_config.json",
        "ASR,Qwen3-ASR-0.6B/vocab.json,2776833,ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910,https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B/resolve/master/vocab.json,https://huggingface.co/Qwen/Qwen3-ASR-0.6B/resolve/main/vocab.json",
    ],
    "info_links": [
        "https://modelscope.cn/models/Qwen/Qwen3-ASR-0.6B",
        "https://huggingface.co/Qwen/Qwen3-ASR-0.6B",
    ],
    "preset_sample": [],
}
packages["magi2_package"] = {
    "id": 67,
    "name": "[67]MAGI-2 文生视频、首帧图生和全能参考模型包",
    "note": "单文件 QTIP 2bit，含音视频解码、首帧与参考图编码、DMD v3 快速档、INT8 Refiner 补帧放大模型及单步 LoRA、动漫 v2 专家风格。其他风格按需下载到 style_models\\magi2-profiles。建议使用高速 NVMe。|显存需求：★★★ 速度：★",
    "files": [
        "diffusion_models,magi2_qtip_2bit.safetensors,137270249600,b04a9b47def13389c554f50eee032012e999ada9c9e2eada3140543764373eb2,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/magi2_qtip_2bit.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/magi2_qtip_2bit.safetensors",
        "diffusion_models,audio_latent_stats.safetensors,672,5a8b278f115f7dc8e4ef2a3a6b3e49037e380383d6c8f2d9e715eaa44098ff2d,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/audio_latent_stats.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/audio_latent_stats.safetensors",
        "text_encoders,qwen3.5_27b_w4a8_int.safetensors,18253926187,418b9f9d3cf36605cb4c2b25449d2e8dc68c3f8ea404d7acbf0622a75dd9c9cb,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/qwen3.5_27b_w4a8_int.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/qwen3.5_27b_w4a8_int.safetensors",
        "vae_approx,lighttaew2_2_v2.safetensors,45684280,8a85b34fcf31c639c8f9d66dc09ce5d63ead7c57910f54bc4089549306aa8c32,https://modelscope.cn/models/lightx2v/Autoencoders/resolve/master/lighttaew2_2_v2.safetensors,https://huggingface.co/lightx2v/Autoencoders/resolve/main/lighttaew2_2_v2.safetensors",
        "style_models,magi2-profiles/anime_v2.safetensors,29073781,4708ce209f8f6900d37def62c40f7affa08c871f75c5cd7b41dfa296c0256b1d,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/magi2-profiles/anime_v2.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/magi2-profiles/anime_v2.safetensors",
        "vae,turbo_vae/model.safetensors,428501176,7cb0c2478cbfa51d34634a290cbb17b4f8225708370d0f21d3f468d20c542b94,https://modelscope.cn/models/sand-ai/MAGI-2-TurboVAED/resolve/master/model.safetensors,https://huggingface.co/sand-ai/MAGI-2-TurboVAED/resolve/main/model.safetensors",
        "vae,turbo_vae/config.json,700,5d0a43babc4e07a02409e407d58dac17b53fbab8f963fa9da981eaa2e5925c90,https://modelscope.cn/models/sand-ai/MAGI-2-TurboVAED/resolve/master/config.json,https://huggingface.co/sand-ai/MAGI-2-TurboVAED/resolve/main/config.json",
        "vae,ear_vae/pretrained_weight/ear_vae_44k.pyt,591453838,0362dc7e96566869747dbe079b0a6d71c090b0a3a5d5077779e7be17c096d9d5,https://modelscope.cn/models/earlab/EAR_VAE/resolve/master/pretrained_weight/ear_vae_44k.pyt,https://huggingface.co/earlab/EAR_VAE/resolve/main/pretrained_weight/ear_vae_44k.pyt",
        "vae,ear_vae/config/model_config.json,665,ef19bcb81717fe1c924316419fc5a7040651e8e3ca47b6e17e29241b6bb36303,https://modelscope.cn/models/earlab/EAR_VAE/resolve/master/config/model_config.json,https://huggingface.co/earlab/EAR_VAE/resolve/main/config/model_config.json",
        "vae,Wan2.2_VAE.pth,2818839170,20eb789667fa5e60e7516bf509512f6cb61f01b0aa0695eadaea930c13892b36,https://modelscope.cn/models/Wan-AI/Wan2.2-TI2V-5B/resolve/master/Wan2.2_VAE.pth,https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B/resolve/main/Wan2.2_VAE.pth",
        "loras,magi2_dmd2_v3_4-6step_WIP_g0042.safetensors,113280072,585b6825aece1ddd41f399cbbce8c6ce0b1e72c09ab2717adb2a31f92e521091,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/loras/magi2_dmd2_v3_4-6step_WIP_g0042.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/loras/magi2_dmd2_v3_4-6step_WIP_g0042.safetensors",
        "diffusion_models,magi2_refiner_int8_convrot.safetensors,7010257912,e215a61656fee506b52c2ab89ced424d2d208f49ffb8c102f04ae177f3c0aa8d,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/magi2_refiner/magi2_refiner_int8_convrot.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/magi2_refiner/magi2_refiner_int8_convrot.safetensors",
        "loras,magi2_refiner_distill_1step_lora.safetensors,1175492664,4357ab97e3a4414114607572671a3df679619ba685ee05b9c33f06b32f768650,https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI/resolve/master/loras/magi2_refiner_distill_1step_lora.safetensors,https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/resolve/main/loras/magi2_refiner_distill_1step_lora.safetensors"
    ],
    "info_links": [
        "https://modelscope.cn/models/Alissonerdx/MAGI-2-ComfyUI",
        "https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI"
    ],
    "preset_sample": []
}
MANUAL_DOWNLOAD_MAP = {
}

MANUAL_DOWNLOAD_LIST = [
    f"https://hf-mirror.com/windecay/SimpleSDXL2/resolve/main/SimpleModels/{category}/{filename}"
    for category, files in MANUAL_DOWNLOAD_MAP.items() 
    for filename in files
]

OBSOLETE_MODELS = [
    'flux-2-klein-9b-fp8.safetensors',
    'Flux2-Klein-9B-True-v2-fp8mixed.safetensors',
    'krea2_turbo_fp8_scaled.safetensors',
    'ltx-2-3-22b-dev_transformer_only_fp8_input_scaled.safetensors',
    'ltx-2.3-22b-dev_transformer_only_int8_convrot.safetensors',
    'ltx-2.3-22b-distilled-1.1_lora-dynamic_fro09_avg_rank_111_bf16.safetensors',
    'gemma-3-12b-it-abliterated_heretic_lora_rank64_bf16.safetensors',
    'ltx-2.3_text_projection_bf16.safetensors',
    'gemma_3_12B_it_fpmixed.safetensors',
    'ltx-2.3-spatial-upscaler-x2-1.1.safetensors',
    'LTX23_audio_vae_bf16.safetensors',
    'LTX23_video_vae_bf16.safetensors',
    'taeltx2_3.safetensors',
    'wan2.1_14B_SCAIL_2_fp8_scaled.safetensors',
    'wan2.2_bernini_r_high_noise_fp8_scaled.safetensors',
    'wan2.2_bernini_r_low_noise_fp8_scaled.safetensors',
    'z_image_turbo_bf16.safetensors',
    'krea2_identity_edit_v1_1.safetensors',
    'wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors',
    'wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors',
    'umt5-xxl-encoder-Q8_0.gguf',
    'nsfw_wan_umt5-xxl_bf16_fixed.safetensors',
    'minimax_h3_video_vae_fp16.safetensors',
    'minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors',
    'minimax_h3_fl2va_pruned_int8_convrot.safetensors',
]

MODELSCOPE_FILE_CACHE = {}

def get_modelscope_file_sha256(url, verbose=True):
    """
    尝试从ModelScope API获取文件的SHA256
    URL格式: https://www.modelscope.cn/models/{namespace}/{repo_name}/resolve/{revision}/{file_path}
    API格式: https://modelscope.cn/api/v1/models/{namespace}/{repo_name}/repo/files?Revision={revision}&Recursive=true
    """
    pattern = r'https?://(?:www\.)?modelscope\.cn/models/([^/]+)/([^/]+)/resolve/([^/]+)/(.*)'
    match = re.match(pattern, url)

    if not match:
        return None

    namespace, repo_name, revision, file_path = match.groups()
    cache_key = (namespace, repo_name, revision)

    try:
        from urllib.parse import unquote
        file_path = unquote(file_path)
    except:
        pass

    if cache_key not in MODELSCOPE_FILE_CACHE:
        api_url = f"https://modelscope.cn/api/v1/models/{namespace}/{repo_name}/repo/files?Revision={revision}&Recursive=true"
        try:
            if verbose:
                print(f"{Fore.CYAN}正在获取官方校验数据: {namespace}/{repo_name} ({revision})...{Style.RESET_ALL}")
            # 设置较短超时，避免卡住
            response = requests.get(api_url, timeout=15)
            if response.status_code == 200:
                data = response.json()
                file_map = {}
                if 'Data' in data and 'Files' in data['Data']:
                    for f in data['Data']['Files']:
                        if f['Type'] == 'blob':
                            file_map[f['Path']] = f['Sha256']
                MODELSCOPE_FILE_CACHE[cache_key] = file_map
                if verbose:
                    print(f"{Fore.GREEN}√ 获取成功，已缓存 {len(file_map)} 个文件的特征值{Style.RESET_ALL}")
            else:
                if verbose:
                    print(f"{Fore.RED}无法获取官方数据 (HTTP {response.status_code}){Style.RESET_ALL}")
                MODELSCOPE_FILE_CACHE[cache_key] = None
        except Exception as e:
            if verbose:
                print(f"{Fore.RED}获取官方数据失败: {e}{Style.RESET_ALL}")
            MODELSCOPE_FILE_CACHE[cache_key] = None

    file_map = MODELSCOPE_FILE_CACHE.get(cache_key)
    if file_map:
        return file_map.get(file_path)
    return None

def calculate_sha256(file_path):
    """计算文件的SHA256哈希值"""
    sha256_hash = hashlib.sha256()
    try:
        with open(file_path, "rb") as f:
            # Read and update hash string value in blocks of 4K
            for byte_block in iter(lambda: f.read(4096), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()
    except Exception as e:
        return f"Error: {e}"


def verify_package_strict(package_id, packages):
    """严格校验包内文件的SHA256"""
    # Find package
    target_package = None
    for pkg_name, pkg_info in packages.items():
        if pkg_info["id"] == package_id:
            target_package = pkg_info
            break

    if not target_package:
        print(f"{Fore.RED}△未找到ID为 {package_id} 的模型包{Style.RESET_ALL}")
        return

    if not _package_supported_by_launcher(target_package):
        _print_launcher_upgrade_required(target_package)
        return

    print(f"{Fore.CYAN}正在严格校验模型包: {target_package['name']} (计算SHA256需要时间，请耐心等待)...{Style.RESET_ALL}")

    path_mapping = load_model_paths()
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    entries = list(iter_package_file_entries(target_package.get("files", [])))
    resource_entries = list(iter_resource_bundle_entries(target_package.get("resource_bundles", [])))
    corrupted_files = []
    corrupted_resources = []

    for entry in entries:
        expected_path = entry["expected_path"]
        expected_size = select_download_size(entry)
        path_parts = expected_path.split('/')
        path_type = path_parts[0] if len(path_parts) > 0 else ''
        rel_path = entry["relative_path"].replace("/", os.sep)

        search_dirs = sorted(
            _get_search_dirs(path_mapping, path_type),
            key=lambda x: (
                0 if "SimpleModels" in x else
                1 if any(part == "models" for part in x.split(os.sep)) else
                2,
                x
            )
        )
        if not search_dirs:
            simplemodels_default = os.path.join(root, "SimpleModels")
            search_dirs = [os.path.join(simplemodels_default, path_type)]

        found = False
        actual_path = None

        for base_dir in search_dirs:
            full_path = os.path.normpath(os.path.join(base_dir, rel_path))
            if os.path.exists(full_path):
                actual_path = full_path
                found = True
                break

        config_file = vosr2_model_files.is_vae_config_path(expected_path)
        pinned_sha = qwen4_unbound.checksum(entry.get("hf_url") or "")
        target_url = select_download_url(entry) if config_file or pinned_sha else entry.get("modelscope_url")

        if found and actual_path:
            print(f"正在计算: {os.path.basename(actual_path)} ...", end="", flush=True)
            sha256_val = calculate_sha256(actual_path)
            print(f"\r{Fore.GREEN}文件: {os.path.basename(actual_path)}{Style.RESET_ALL}")
            print(f"  路径: {actual_path}")
            print(f"  SHA256: {Fore.YELLOW}{sha256_val}{Style.RESET_ALL}")
            print(f"  大小: {os.path.getsize(actual_path)} bytes (预期: {expected_size})")

            if config_file:
                if vosr2_model_files.vae_config_matches(actual_path, expected_size):
                    print(f"  校验结果: {Fore.GREEN}√ 通过 / Verified VOSR2 config (LF or CRLF){Style.RESET_ALL}")
                else:
                    print(f"  校验结果: {Fore.RED}× VOSR2 VAE 配置校验失败 / Configuration checksum mismatch{Style.RESET_ALL}")
                    corrupted_files.append((actual_path, target_url, expected_size, sha256_val, vosr2_model_files.VAE_CONFIG_LF_SHA256))
                continue

            # 尝试获取官方SHA256
            official_sha256 = pinned_sha
            if target_url and not official_sha256:
                official_sha256 = get_modelscope_file_sha256(target_url)

            if official_sha256:
                if sha256_val.lower() == official_sha256.lower():
                     print(f"  校验结果: {Fore.GREEN}√ 通过 (与官方一致){Style.RESET_ALL}")
                else:
                     print(f"  校验结果: {Fore.RED}× 失败 (官方: {official_sha256}){Style.RESET_ALL}")
                     corrupted_files.append((actual_path, target_url, expected_size, sha256_val, official_sha256))
            else:
                 print(f"  校验结果: {Fore.YELLOW}? 未能获取官方数据，请人工比对{Style.RESET_ALL}")

        else:
            print(f"{Fore.RED}×文件缺失: {expected_path}{Style.RESET_ALL}")

    for resource in resource_entries:
        resource_id = str(resource.get("id") or resource.get("file_name") or "资源包")
        resource_name = str(resource.get("file_name") or resource_id)
        expected_hash = str(resource.get("sha256") or "").strip().lower()
        try:
            target_root = _resource_install_root(resource)
        except (OSError, ValueError, TypeError):
            target_root = ""

        print(f"正在校验资源包: {resource_name} ...")
        if is_resource_bundle_installed(resource):
            _cleanup_installed_resource_archives(resource)
            print(f"  路径: {target_root}")
            if expected_hash:
                print(f"  校验结果: {Fore.YELLOW}? 资源包已安装，原始压缩包已清理，无法重算 SHA256{Style.RESET_ALL}")
            else:
                print(f"  校验结果: {Fore.YELLOW}? 资源包已安装，但未提供 SHA256{Style.RESET_ALL}")
            continue

        archive_path = next(
            (candidate for candidate in _resource_archive_candidates(resource) if os.path.isfile(candidate)),
            None,
        )
        if not archive_path:
            print(f"{Fore.RED}×资源包缺失: {resource_id}{Style.RESET_ALL}")
            continue

        actual_hash = calculate_sha256(archive_path)
        try:
            actual_size = os.path.getsize(archive_path)
            _verify_resource_archive(archive_path, resource)
        except Exception as error:
            print(f"  路径: {archive_path}")
            print(f"  本地SHA256: {actual_hash}")
            print(f"  校验结果: {Fore.RED}× 失败 ({error}){Style.RESET_ALL}")
            corrupted_resources.append((resource, archive_path, actual_hash, str(error)))
            continue

        print(f"  路径: {archive_path}")
        print(f"  SHA256: {Fore.YELLOW}{actual_hash}{Style.RESET_ALL}")
        print(f"  大小: {actual_size} bytes (预期: {_normalize_expected_size(resource.get('size'))})")
        if expected_hash:
            print(f"  校验结果: {Fore.GREEN}√ 通过 (资源包SHA256一致，尚未解压){Style.RESET_ALL}")
        else:
            print(f"  校验结果: {Fore.YELLOW}? 未提供资源包SHA256{Style.RESET_ALL}")

    if corrupted_files or corrupted_resources:
        if corrupted_files:
            print(f"\n{Fore.RED}发现 {len(corrupted_files)} 个文件的SHA256与官方不匹配：{Style.RESET_ALL}")
            for path, _, _, local_sha256, official_sha256 in corrupted_files:
                print(f"- {os.path.basename(path)}")
                print(f"  路径: {path}")
                print(f"  本地SHA256: {local_sha256}")
                print(f"  官方SHA256: {official_sha256}")

        if corrupted_resources:
            print(f"\n{Fore.RED}发现 {len(corrupted_resources)} 个资源包校验失败：{Style.RESET_ALL}")
            for resource, path, local_sha256, error in corrupted_resources:
                print(f"- {resource.get('file_name') or resource.get('id')}")
                print(f"  路径: {path}")
                print(f"  本地SHA256: {local_sha256}")
                print(f"  失败原因: {error}")

        print(f"\n{Fore.YELLOW}是否删除这些受损文件并重新下载？(y/n): {Style.RESET_ALL}", end="")
        choice = input().strip().lower()
        if choice == 'y':
            if corrupted_files:
                with open("downloadlist.txt", "w", encoding="utf-8") as f1:
                    for path, url, size, _, _ in corrupted_files:
                        try:
                            os.remove(path)
                            print(f"已删除: {path}")
                            f1.write(f"{url},{size}\n")
                        except Exception as e:
                            print(f"删除失败 {path}: {e}")

            for resource, path, _, _ in corrupted_resources:
                try:
                    _remove_resource_path(path)
                    print(f"已删除资源包: {path}")
                except Exception as e:
                    print(f"删除失败 {path}: {e}")
            _write_resource_download_list([resource for resource, _, _, _ in corrupted_resources])

            print("启动自动下载...")
            auto_download_missing_files_with_retry()

    print(f"\n{Fore.CYAN}校验完成。{Style.RESET_ALL}")

def run_cli_command(argv):
    parser = argparse.ArgumentParser(prog="model_checker", add_help=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list-packages", action="store_true")
    group.add_argument("--validate", action="store_true")
    group.add_argument("--download-packages", type=str)
    group.add_argument("--download-files", type=str)
    group.add_argument("--verify-sha", type=str)
    group.add_argument("--delete-packages", type=str)
    group.add_argument("--force-delete-packages", type=str)
    group.add_argument("--download-previews", action="store_true")
    group.add_argument("--package-status", nargs="?", const="ALL")
    group.add_argument("--cleanup-cache", action="store_true")
    args = parser.parse_args(argv)

    if args.list_packages:
        filtered_packages = filter_packages_by_gpu_arch(packages)
        output = []
        for pkg_key, pkg_info in filtered_packages.items():
            pkg_entry = {
                "key": pkg_key,
                "id": pkg_info.get("id"),
                "name": pkg_info.get("name"),
                "note": pkg_info.get("note", ""),
                "min_launcher_version": pkg_info.get("min_launcher_version", ""),
                "info_links": get_package_info_links(pkg_info),
                "files": list(iter_package_file_entries(pkg_info.get("files", []))),
                "resource_bundles": list(iter_resource_bundle_entries(pkg_info.get("resource_bundles", []))),
            }
            output.append(pkg_entry)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return

    if args.validate:
        validate_files(packages)
        return

    if args.download_previews:
        trigger_manual_download()
        return

    if args.cleanup_cache:
        delete_partial_files()
        delete_specific_image_files()
        delete_log_files()
        return

    if getattr(args, "package_status", None) is not None:
        spec = args.package_status
        package_ids = None
        if spec and spec.upper() != "ALL":
            normalized_input = spec.replace('，', ',')
            ids = []
            for pkg_id_str in normalized_input.split(','):
                pkg_id_str = pkg_id_str.strip()
                if not pkg_id_str:
                    continue
                if pkg_id_str.isdigit():
                    ids.append(int(pkg_id_str))
                else:
                    print(f"{Fore.RED}△输入格式错误：'{pkg_id_str}' 不是有效的模型包编号{Style.RESET_ALL}")
            package_ids = ids
        with redirect_stdout(sys.stderr):
            status = get_package_status(packages, package_ids)
            _print_obsolete_models_report()
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return

    if args.verify_sha:
        input_content = args.verify_sha.strip()
        normalized_input = input_content.replace('，', ',')
        if ',' in normalized_input:
            pkg_ids = normalized_input.split(',')
            valid_ids = []
            for pid in pkg_ids:
                pid = pid.strip()
                if pid.isdigit():
                    valid_ids.append(int(pid))
                elif pid:
                    print(f"{Fore.RED}△无效的模型包编号：{pid}{Style.RESET_ALL}")
            for pid in valid_ids:
                verify_package_strict(pid, packages)
        elif input_content.isdigit():
            verify_package_strict(int(input_content), packages)
        else:
            print(f"{Fore.RED}△输入格式错误，请输入类似 1 或 1,3,5 来校验对应模型包。{Style.RESET_ALL}")
        return

    if args.download_files:
        spec = args.download_files.strip()
        if not spec:
            print(f"{Fore.RED}△未指定要下载的文件{Style.RESET_ALL}")
            return
        expected_paths = [p for p in (part.strip() for part in spec.split(";")) if p]
        download_files_by_expected_paths(expected_paths)
        return

    if args.download_packages:
        spec = args.download_packages.strip()
        if spec.lower() == "all":
            print("※启动自动下载模块,支持断点续传，关闭窗口可中断。")
            download_missing_for_packages(None)
            return

        normalized_input = spec.replace('，', ',')
        package_ids = normalized_input.split(',')
        valid_input = True
        selected_ids = []

        for pkg_id_str in package_ids:
            pkg_id_str = pkg_id_str.strip()
            if not pkg_id_str.isdigit():
                print(f"{Fore.RED}△输入格式错误：'{pkg_id_str}' 不是有效的模型包编号{Style.RESET_ALL}")
                valid_input = False
                break

            package_id = int(pkg_id_str)
            exists = any(pkg_info.get("id") == package_id for pkg_info in packages.values())
            if not exists:
                print(f"{Fore.RED}△模型包编号{package_id} 无效，请输入正确的模型包ID。{Style.RESET_ALL}")
                valid_input = False
                break
            selected_ids.append(package_id)

        if valid_input and selected_ids:
            print(f"{Fore.GREEN}√已选择 {len(selected_ids)} 个模型包，正在生成合并的下载列表...{Style.RESET_ALL}")
            download_missing_for_packages(selected_ids)
        return

    if args.delete_packages:
        package_spec = args.delete_packages.strip()
        normalized_input = package_spec.replace('，', ',')
        package_ids = normalized_input.split(',')
        for pkg_id_str in package_ids:
            pkg_id_str = pkg_id_str.strip()
            if not pkg_id_str.isdigit():
                print(f"{Fore.RED}△输入格式错误，请输入类似 1 或 1,3,5 来删除对应模型包。{Style.RESET_ALL}")
                continue
            package_id = int(pkg_id_str)
            selected_package = None
            selected_pkg_name = None
            for pkg_name, pkg_info in packages.items():
                if pkg_info["id"] == package_id:
                    selected_package = pkg_info
                    selected_pkg_name = pkg_name
                    break
            if selected_package:
                print(f"{Fore.YELLOW}△即将删除模型包：[{selected_package['name']}]{Style.RESET_ALL}")
                delete_package(selected_pkg_name, packages)
            else:
                print(f"{Fore.RED}△无效的模型包编号！{Style.RESET_ALL}")
        return

    if args.force_delete_packages:
        package_spec = args.force_delete_packages.strip()
        normalized_input = package_spec.replace('，', ',')
        package_ids = normalized_input.split(',')
        for pkg_id_str in package_ids:
            pkg_id_str = pkg_id_str.strip()
            if not pkg_id_str.isdigit():
                print(f"{Fore.RED}△输入格式错误，请输入类似 1 或 1,3,5 来强制删除对应模型包。{Style.RESET_ALL}")
                continue
            package_id = int(pkg_id_str)
            selected_package = None
            selected_pkg_name = None
            for pkg_name, pkg_info in packages.items():
                if pkg_info["id"] == package_id:
                    selected_package = pkg_info
                    selected_pkg_name = pkg_name
                    break
            if selected_package:
                delete_package_force(selected_pkg_name, packages)
            else:
                print(f"{Fore.RED}△无效的模型包编号！{Style.RESET_ALL}")
        return

def main():
    print()
    print_colored("★★★★★★★★★★★★★★★★★★欢迎使用SimpleAI模型检测器★★★★★★★★★★★★★★★★★★", Fore.CYAN)
    time.sleep(0.1)
    print()
    check_python_embedded()
    time.sleep(0.1)
    check_script_file()
    time.sleep(0.1)
    total_virtual = get_total_virtual_memory()
    time.sleep(0.1)
    check_virtual_memory(total_virtual)
    time.sleep(0.1)
    print_instructions()
    time.sleep(0.1)
    validate_files(packages)
    print()
    print_colored("★★★★★★★★★★★★★★★★★★检测已结束执行自动下载模块★★★★★★★★★★★★★★★★★★", Fore.CYAN)

if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_cli_command(sys.argv[1:])
    else:
        main()
        print()
        while True:
            print(f">>>输入【{Fore.YELLOW}ALL{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】----------------启动全部文件下载<<<     备注：支持断点续传，顺序从小文件开始。")
            print(f">>>输入【{Fore.YELLOW}模型包编号{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】----------启动预置包补全<<<     备注：可输入多个编号，例如1,5,7")
            print(f">>>数字【{Fore.YELLOW}0{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】-清理日志/下载/图片缓存与坏文件<<<     备注：△谨慎执行。慎防误删私有模型")
            print(f">>>输入【{Fore.YELLOW}DEL{Style.RESET_ALL}】【{Fore.YELLOW}模型包编号{Style.RESET_ALL}】----------删除已有模型包文件<<<     备注：△谨慎执行。自动避开关联文件")
            print(f">>>输入【{Fore.YELLOW}*DEL{Style.RESET_ALL}】【{Fore.YELLOW}模型包编号{Style.RESET_ALL}】-------强制删除模型包文件<<<     备注：△谨慎执行。不检查关联性直接删除")
            print(f">>>输入【{Fore.YELLOW}R{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】-----------------------重新检测<<<     备注：再玩一遍，玩不腻")
            print(f">>>输入【{Fore.YELLOW}S{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】-----------------下载模型预览图<<<     备注：只下载checkpoints和lora预览图")
            print(f">>>输入【{Fore.YELLOW}SHA{Style.RESET_ALL}】【{Fore.YELLOW}模型包编号{Style.RESET_ALL}】-------------校验模型包SHA256<<<     备注：严格校验,支持多个编号")
            print(f">>>输入【{Fore.YELLOW}H{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】--------切换下载源到Huggingface<<<     备注：当前使用源：{current_source}")
            print(f">>>输入【{Fore.YELLOW}M{Style.RESET_ALL}】 【{Fore.YELLOW}回车{Style.RESET_ALL}】--------切换下载源到ModelScope<<<<     备注：当前使用源：{current_source}")
            print("请选择操作(不需要括号):", flush=True)
            user_input = input()

            stripped_input = user_input.strip()

            if stripped_input.lower() == "all":
                print("※启动自动下载模块,支持断点续传，关闭窗口可中断。")
                auto_download_missing_files_with_retry(max_threads=5)
            elif stripped_input.lower().startswith("sha"):
                input_content = stripped_input[3:].strip()
                normalized_input = input_content.replace('，', ',')
                if ',' in normalized_input:
                    pkg_ids = normalized_input.split(',')
                    valid_ids = []
                    for pid in pkg_ids:
                        pid = pid.strip()
                        if pid.isdigit():
                            valid_ids.append(int(pid))
                        elif pid:
                            print(f"{Fore.RED}△无效的模型包编号：{pid}{Style.RESET_ALL}")
                    for pid in valid_ids:
                        verify_package_strict(pid, packages)
                elif input_content.isdigit():
                    verify_package_strict(int(input_content), packages)
                else:
                    print(f"{Fore.RED}△输入格式错误，请输入类似 sha 1 或 sha 1,3,5 来校验对应模型包。{Style.RESET_ALL}")
            elif ',' in stripped_input or '，' in stripped_input:
                selected_packages = {}
                normalized_input = stripped_input.replace('，', ',')
                package_ids = normalized_input.split(',')
                valid_input = True

                for pkg_id_str in package_ids:
                    pkg_id_str = pkg_id_str.strip()
                    if not pkg_id_str.isdigit():
                        print(f"{Fore.RED}△输入格式错误：'{pkg_id_str}' 不是有效的模型包编号{Style.RESET_ALL}")
                        valid_input = False
                        break

                    package_id = int(pkg_id_str)
                    found = False

                    for package_name, package_info in packages.items():
                        if package_info["id"] == package_id:
                            selected_packages[package_name] = package_info
                            found = True
                            break

                    if not found:
                        print(f"{Fore.RED}△模型包编号{package_id} 无效，请输入正确的模型包ID。{Style.RESET_ALL}")
                        valid_input = False
                        break

                if valid_input and selected_packages:
                    print(f"{Fore.GREEN}√已选择 {len(selected_packages)} 个模型包，正在生成合并的下载列表...{Style.RESET_ALL}")
                    get_download_links_for_package(selected_packages, "downloadlist.txt")
                    auto_download_missing_files_with_retry(max_threads=5)
            elif stripped_input.isdigit():
                package_id = int(stripped_input)
                selected_package = None
                for package_name, package_info in packages.items():
                    if package_info["id"] == package_id:
                        selected_package = package_info
                        break

                if selected_package:
                    get_download_links_for_package({package_name: selected_package}, "downloadlist.txt")
                    auto_download_missing_files_with_retry(max_threads=5)
                elif package_id == 0:
                    delete_partial_files()
                    delete_specific_image_files()
                    delete_log_files()
                else:
                    print(f"{Fore.RED}△模型包编号{package_id} 无效，请输入正确的模型包ID。{Style.RESET_ALL}")
            elif stripped_input.lower().startswith("*del"):
                try:
                    path_mapping = load_model_paths()
                    package_id_str = stripped_input[4:].strip()

                    if not package_id_str.isdigit():
                        print(f"{Fore.RED}△输入格式错误，请输入类似 *del1 来强制删除对应模型包。{Style.RESET_ALL}")
                    else:
                        package_id = int(package_id_str)
                        selected_package = None
                        selected_pkg_name = None

                        for pkg_name, pkg_info in packages.items():
                            if pkg_info["id"] == package_id:
                                selected_package = pkg_info
                                selected_pkg_name = pkg_name
                                break

                        if selected_package:
                            delete_package_force(selected_pkg_name, packages)
                        else:
                            print(f"{Fore.RED}△无效的模型包编号！{Style.RESET_ALL}")
                except Exception as e:
                    print(f"{Fore.RED}△强制删除过程中发生错误：{str(e)}{Style.RESET_ALL}")
            elif stripped_input.lower().startswith("del"):
                try:
                    path_mapping = load_model_paths()
                    package_id_str = stripped_input[3:].strip()

                    if not package_id_str.isdigit():
                        print(f"{Fore.RED}△输入格式错误，请输入类似 del1 来删除对应模型包。{Style.RESET_ALL}")
                    else:
                        package_id = int(package_id_str)
                        selected_package = None

                        for pkg_name, pkg_info in packages.items():
                            if pkg_info["id"] == package_id:
                                selected_package = pkg_info
                                break

                        if selected_package:
                            print(f"{Fore.YELLOW}△即将删除模型包：[{selected_package['name']}]{Style.RESET_ALL}")
                            delete_package(pkg_name, packages)
                        else:
                            print(f"{Fore.RED}△无效的模型包编号！{Style.RESET_ALL}")
                except Exception as e:
                    print(f"{Fore.RED}△删除过程中发生错误：{str(e)}{Style.RESET_ALL}")
            elif stripped_input.lower() == "r":
                print("重新检测文件...")
                validate_files(packages)
            elif stripped_input.lower() == "s":
                print("下载预览图...")
                trigger_manual_download()
            elif stripped_input.lower() == "h":
                CURRENT_DOWNLOAD_SOURCE = "huggingface"
                CURRENT_DOWNLOAD_PREFIX = HF_DOWNLOAD_PREFIX
                current_source = "HuggingFace拥抱脸国外源"
                validate_files(packages)
                print(f"{Fore.GREEN}√下载源已切换到Huggingface：{CURRENT_DOWNLOAD_PREFIX}{Style.RESET_ALL}")
                print(f"{Fore.YELLOW}※提示：此切换只在本次运行有效，重启程序后将恢复默认设置。{Style.RESET_ALL}")
            elif stripped_input.lower() == "m":
                CURRENT_DOWNLOAD_SOURCE = "modelscope"
                CURRENT_DOWNLOAD_PREFIX = DEFAULT_DOWNLOAD_PREFIX
                current_source = "ModelScope魔搭国内源"
                validate_files(packages)
                print(f"{Fore.GREEN}√下载源已切换到ModelScope：{CURRENT_DOWNLOAD_PREFIX}{Style.RESET_ALL}")
                print(f"{Fore.YELLOW}※提示：此切换只在本次运行有效，重启程序后将恢复默认设置。{Style.RESET_ALL}")
            else:
                print(f"{Fore.RED}△无效的输入，请输入回车或有效的模型包编号（不需要括号）。{Style.RESET_ALL}")
