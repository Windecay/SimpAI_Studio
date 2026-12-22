import os
import gc
import math
import torch
import numpy as np
import logging
import threading
import time
import inspect
from contextlib import contextmanager, nullcontext
from PIL import Image

from modules.llama_cpp_cancellation import llama_cpp_request_cancellation
from modules.llama_cpp_usage import completion_token_usage, complete_token_usage
from enhanced.logger import format_name
logger = logging.getLogger(format_name(__name__))

def setup_cuda_environment():
    """
    Setup CUDA environment variables to prioritize portable CUDA and avoid version mismatches.
    """
    import platform
    import glob

    current_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(current_dir)
    portable_root = os.path.dirname(project_root)

    cuda_paths = []
    is_portable = False

    if os.name == 'nt':
        python_embeded = os.path.join(portable_root, 'python_embeded')
        if os.path.exists(python_embeded):
            is_portable = True
            site_packages = os.path.join(python_embeded, 'Lib', 'site-packages')
            if os.path.exists(site_packages):
                nvidia_paths = glob.glob(os.path.join(site_packages, 'nvidia', '*', 'bin'))
                cuda_paths.extend(nvidia_paths)

                torch_lib = os.path.join(site_packages, 'torch', 'lib')
                if os.path.exists(torch_lib):
                    cuda_paths.append(torch_lib)

            bin_path = os.path.join(python_embeded, 'bin')
            if os.path.exists(bin_path):
                cuda_paths.append(bin_path)
    else:
        try:
            import sys
            for path in sys.path:
                if 'site-packages' in path:
                    nvidia_paths = glob.glob(os.path.join(path, 'nvidia', '*', 'lib'))
                    if nvidia_paths:
                        is_portable = True
                        cuda_paths.extend(nvidia_paths)
        except Exception as e:
            logger.debug(f"Failed to search site-packages for CUDA: {e}")

    if is_portable and cuda_paths:
        logger.debug(f"Detected portable environment. Prioritizing CUDA paths: {cuda_paths}")

        for env_var in ["CUDA_PATH", "CUDA_HOME", "CUDA_ROOT"]:
            if env_var in os.environ:
                logger.debug(f"Unsetting global {env_var}={os.environ[env_var]} to force portable CUDA usage")
                del os.environ[env_var]

        if os.name == 'nt':
            current_path = os.environ.get("PATH", "")
            new_path = ";".join(cuda_paths) + ";" + current_path
            os.environ["PATH"] = new_path
        else:
            current_ld = os.environ.get("LD_LIBRARY_PATH", "")
            new_ld = ":".join(cuda_paths) + (":" + current_ld if current_ld else "")
            os.environ["LD_LIBRARY_PATH"] = new_ld

    if not is_portable:
        if os.name == 'nt':
            if "CUDA_PATH" in os.environ:
                _cuda_path = os.environ["CUDA_PATH"]
                _cuda_bin = os.path.join(_cuda_path, "bin")
                if not os.path.exists(_cuda_bin):
                    del os.environ["CUDA_PATH"]
                    logger.info("Removed invalid CUDA_PATH from environment")
        else:
            std_cuda_paths = ["/usr/local/cuda/lib64"]
            try:
                found_paths = glob.glob("/usr/local/cuda-*/lib64")
                if found_paths:
                    std_cuda_paths.extend(sorted(found_paths, reverse=True))
            except:
                pass

            for path in std_cuda_paths:
                if os.path.exists(path):
                    current_ld = os.environ.get("LD_LIBRARY_PATH", "")
                    if path not in current_ld:
                        os.environ["LD_LIBRARY_PATH"] = path + (":" + current_ld if current_ld else "")
                        logger.info(f"Added system CUDA path {path} to LD_LIBRARY_PATH")

    if not os.name == 'nt':
        ld_path = os.environ.get("LD_LIBRARY_PATH", "")
        if "cuda-13" in ld_path and "cuda-12" not in ld_path:
            has_12 = False
            for p in ld_path.split(":"):
                if p and os.path.exists(os.path.join(p, "libcublas.so.12")):
                    has_12 = True
                    break
            if not has_12:
                logger.warning("Detected CUDA 13 but libcublas.so.12 is missing. Clearing CUDA paths to avoid crash.")
                new_ld = ":".join([p for p in ld_path.split(":") if "cuda" not in p.lower()])
                os.environ["LD_LIBRARY_PATH"] = new_ld

setup_cuda_environment()

Llama = None
Llava15ChatHandler = None
Llava16ChatHandler = None
MoondreamChatHandler = None
NanoLlavaChatHandler = None
Llama3VisionAlphaChatHandler = None
MiniCPMv26ChatHandler = None
MiniCPMv45ChatHandler = None
MiniCPMV46ChatHandler = None
Qwen25VLChatHandler = None
Qwen3VLChatHandler = None
Qwen35ChatHandler = None
Qwen3ASRChatHandler = None
MTMDChatHandler = None
GenericMTMDChatHandler = None
Gemma3ChatHandler = None
Gemma4ChatHandler = None
GLM46VChatHandler = None
GLM41VChatHandler = None
LFM2VLChatHandler = None
LFM25VLChatHandler = None
GraniteDoclingChatHandler = None
PaddleOCRChatHandler = None
Step3VLChatHandler = None
Jinja2ChatFormatter = None
chat_formatter_to_chat_completion_handler = None

LLAMA_CPP_AVAILABLE = False
SpecConfig = None
SpeculativeType = None
# Avoid paying the reload cost for small, noisy GPU-layer estimates.
LLAMA_CPP_AUTO_RELOAD_MIN_LAYER_DELTA = 5
LLAMA_CPP_AUTO_RELOAD_MIN_LAYER_RATIO = 0.10
LLAMA_CPP_AUTO_RELOAD_RETRY_FREE_GAIN_GB = 2.0
LLAMA_CPP_AUTO_RELOAD_EXTERNAL_PRESSURE_GB = 1.0
try:
    from llama_cpp import Llama
    LLAMA_CPP_AVAILABLE = True
except Exception as e:
    logger.error(f"Failed to import llama_cpp: {e}")
    logger.error("Please ensure CUDA libraries are correctly installed and in your library path.")

if LLAMA_CPP_AVAILABLE:
    try:
        from llama_cpp.llama_speculative import SpecConfig, SpeculativeType
    except Exception:
        SpecConfig = None
        SpeculativeType = None

    try:
        from llama_cpp.llama_chat_format import (
            Llava15ChatHandler, Llava16ChatHandler, MoondreamChatHandler,
            NanoLlavaChatHandler, Llama3VisionAlphaChatHandler, MiniCPMv26ChatHandler
        )
    except Exception as e:
        logger.error(f"Failed to import llama_cpp chat handlers: {e}")

    try:
        from llama_cpp.llama_chat_format import Qwen25VLChatHandler
    except Exception:
        Qwen25VLChatHandler = None

    try:
        from llama_cpp.llama_chat_format import Qwen3VLChatHandler
    except Exception:
        Qwen3VLChatHandler = None

    try:
        from llama_cpp.llama_chat_format import Qwen35ChatHandler
    except Exception:
        Qwen35ChatHandler = None

    try:
        from llama_cpp.llama_chat_format import MTMDChatHandler
    except Exception:
        MTMDChatHandler = None

    try:
        from llama_cpp.llama_multimodal import GenericMTMDChatHandler
    except Exception:
        GenericMTMDChatHandler = None

    try:
        from llama_cpp.llama_chat_format import Gemma3ChatHandler
    except Exception:
        Gemma3ChatHandler = None

    try:
        from llama_cpp.llama_chat_format import Gemma4ChatHandler
    except Exception:
        Gemma4ChatHandler = None

    try:
        from llama_cpp.llama_chat_format import GLM46VChatHandler, GLM41VChatHandler, LFM2VLChatHandler
    except Exception:
        GLM46VChatHandler = None
        GLM41VChatHandler = None
        LFM2VLChatHandler = None

    try:
        from llama_cpp.llama_chat_format import LFM25VLChatHandler
    except Exception:
        LFM25VLChatHandler = None

    try:
        from llama_cpp.llama_chat_format import GraniteDoclingChatHandler
    except Exception:
        GraniteDoclingChatHandler = None

    try:
        from llama_cpp.llama_chat_format import MiniCPMv45ChatHandler, MiniCPMV46ChatHandler
    except Exception:
        MiniCPMv45ChatHandler = None
        MiniCPMV46ChatHandler = None

    try:
        from llama_cpp.llama_chat_format import PaddleOCRChatHandler, Qwen3ASRChatHandler, Step3VLChatHandler
    except Exception:
        PaddleOCRChatHandler = None
        Qwen3ASRChatHandler = None
        Step3VLChatHandler = None

    try:
        from llama_cpp.llama_chat_format import (
            Jinja2ChatFormatter,
            chat_formatter_to_chat_completion_handler,
        )
    except Exception:
        Jinja2ChatFormatter = None
        chat_formatter_to_chat_completion_handler = None

import modules.config as config
from modules.custom_llm_api import strip_reasoning_text
from modules.vlm_reasoning_settings import QWEN4_EFFORTS, expansion_level, local_reasoning_kwargs
from modules.llama_cpp_runtime import (
    FixedTemplateArgsChatFormatter,
    LLAMA_CPP_GEMMA4_N_UBATCH,
    estimate_llama_cpp_kv_cache_gb,
    is_llama_cpp_memory_error,
    llama_cpp_gpu_budget,
    llama_cpp_batch_plan,
    llama_cpp_batch_attempts,
    llama_cpp_gpu_layer_attempts,
    llama_cpp_kv_cache_type_config,
    normalize_llama_cpp_n_ctx,
    normalize_llama_cpp_vram_policy,
    normalize_llama_cpp_kv_cache_type,
    is_llama_cpp_slot_error,
)
from modules.llama_cpp_multimodal import (
    QWEN_HYBRID_CTX_CHECKPOINTS,
    build_numbered_contact_sheet,
    create_text_only_chat_completion,
    is_qwen_hybrid_vision_handler,
    messages_have_media,
    select_request_text_handler,
    should_merge_qwen_hybrid_images,
)
from modules.model_path_utils import find_model_in_dirs, first_model_dir
from modules.llama_cpp_moe import (
    read_qwen_moe_layout, qwen_moe_cache_plan, available_host_memory_gb,
    resolve_qwen4_ple_path,
)
from modules.llama_cpp_mtp import embedded_mtp_availability
from modules.vlm_model_catalog import (
    gguf_int_values,
    gguf_split_paths,
    is_visual_component_filename,
    select_dflash_for_model,
    select_mtp_for_model,
)
import ldm_patched.modules.model_management


class LlamaCppOutputLimitError(RuntimeError):
    pass


class LlamaCppVLM:
    def __init__(self):
        self.llm = None
        self.chat_handler = None
        self.text_chat_handler = None
        self.thinking_text_chat_handler = None
        self.lock = threading.RLock()
        self.current_model_path = None
        self.current_mmproj_path = None
        self.current_ple_path = None
        self.current_chat_handler_name = None
        self.current_n_ctx = None
        self.current_image_min_tokens = None
        self.current_image_max_tokens = None
        self.current_vram_policy = "extreme"
        self.current_kv_cache_type = "f16"
        self.current_requested_kv_cache_type = "f16"
        self.current_kv_cache_type_supported = None
        self.current_mtp_requested = False
        self.current_mtp_enabled = False
        self.current_mtp_supported = None
        self.current_mtp_failure = ""
        self.current_mtp_path = None
        self.current_dflash_requested = False
        self.current_dflash_enabled = False
        self.current_dflash_supported = None
        self.current_dflash_failure = ""
        self.current_dflash_path = None
        self.current_ctx_checkpoints = None
        self.current_target_n_gpu_layers = None
        self.current_n_gpu_layers = None
        self.current_total_layers = None
        self.current_gpu_layer_size_gb = None
        self.current_kv_cache_gb = None
        self.current_mmproj_size_gb = None
        self.current_offload_kqv = None
        self.current_post_load_free_vram_gb = None
        self.current_post_load_external_vram_gb = None
        self.current_post_load_external_process_count = None
        self.current_external_vram_gb = None
        self.current_external_process_count = None
        self.current_vram_estimate = {}
        self.last_completion_stats = {}
        self.conversation_messages = {}
        self.conversation_system_prompts = {}
        self.runtime_unhealthy = False
        self._non_thinking_template_active = False

    def _record_completion_stats(self, output, elapsed_seconds):
        response = output if isinstance(output, dict) else {}
        usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
        timings = response.get("timings") if isinstance(response.get("timings"), dict) else {}

        def numeric(*values):
            for value in values:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number >= 0:
                    return number
            return 0.0

        input_tokens = numeric(
            usage.get("input_tokens"),
            usage.get("prompt_tokens"),
            timings.get("prompt_n"),
        )
        output_tokens = numeric(
            usage.get("output_tokens"),
            usage.get("completion_tokens"),
            timings.get("predicted_n"),
        )
        total_tokens = numeric(usage.get("total_tokens")) or (
            input_tokens + output_tokens if input_tokens or output_tokens else 0.0
        )
        elapsed = numeric(elapsed_seconds)
        predicted_ms = numeric(timings.get("predicted_ms"))
        generation_seconds = predicted_ms / 1000 if predicted_ms else elapsed
        tokens_per_second = numeric(
            timings.get("predicted_per_second"),
            output_tokens / generation_seconds if output_tokens and generation_seconds else 0,
        )
        choices = response.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        finish_reason = choice.get("finish_reason") or ""
        self.last_completion_stats = {
            "input_tokens": int(round(input_tokens)) if input_tokens else 0,
            "output_tokens": int(round(output_tokens)) if output_tokens else 0,
            "total_tokens": int(round(total_tokens)) if total_tokens else 0,
            "elapsed_seconds": round(elapsed, 3) if elapsed else 0,
            "tokens_per_second": round(tokens_per_second, 2) if tokens_per_second else 0,
            "finish_reason": finish_reason,
            "output_limited": finish_reason == "length",
        }
        speculative_kind = (
            "mtp" if self.current_mtp_enabled
            else "dflash" if self.current_dflash_enabled
            else ""
        )
        if speculative_kind:
            speculative = getattr(self.llm, "last_speculative_stats", None)
            speculative = speculative if isinstance(speculative, dict) else {}
            speculative_stats = {
                "active": True,
                "drafted": int(speculative.get("drafted") or 0),
                "verified": int(speculative.get("verified") or 0),
                "accepted": int(speculative.get("accepted") or 0),
                "accepted_draft_tokens": int(speculative.get("accepted_draft_tokens") or 0),
                "draft_token_acceptance_rate": round(
                    float(speculative.get("draft_token_acceptance_rate") or 0.0),
                    4,
                ),
            }
            if speculative_kind == "mtp":
                mtp_stats = speculative_stats
                self.last_completion_stats["mtp"] = mtp_stats
            else:
                self.last_completion_stats["dflash"] = speculative_stats
            logger.info(
                "llama.cpp %s generation stats: drafted=%s, verified=%s, accepted=%s, "
                "accepted_draft_tokens=%s, draft_token_acceptance_rate=%.2f%%",
                "DFlash2" if speculative_kind == "dflash" else "MTP",
                speculative_stats["drafted"],
                speculative_stats["verified"],
                speculative_stats["accepted"],
                speculative_stats["accepted_draft_tokens"],
                speculative_stats["draft_token_acceptance_rate"] * 100.0,
            )

    def _estimate_completion_tokens(self, text):
        """Count visible output tokens when a streaming chunk has no usage block."""
        value = str(text or "")
        if not value or self.llm is None:
            return 0
        try:
            return max(0, len(self.llm.tokenize(value.encode("utf-8"), add_bos=False, special=False)))
        except Exception as exc:
            logger.debug("LlamaCpp output token estimate unavailable: %s", exc)
            return 0

    def get_last_completion_stats(self):
        with self.lock:
            return dict(self.last_completion_stats or {})

    @staticmethod
    def _supports_kv_cache_quantization():
        if not LLAMA_CPP_AVAILABLE or Llama is None:
            return False
        try:
            parameters = inspect.signature(Llama).parameters
            return "type_k" in parameters and "type_v" in parameters
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _supports_mtp_speculative():
        if (
            not LLAMA_CPP_AVAILABLE
            or Llama is None
            or SpecConfig is None
            or SpeculativeType is None
        ):
            return False
        try:
            return "speculative" in inspect.signature(Llama.__init__).parameters
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _supports_dflash_speculative():
        if (
            not LLAMA_CPP_AVAILABLE
            or Llama is None
            or SpecConfig is None
            or SpeculativeType is None
            or not hasattr(SpeculativeType, "DRAFT_DFLASH2")
        ):
            return False
        try:
            return "speculative" in inspect.signature(Llama.__init__).parameters
        except (TypeError, ValueError):
            return False

    def get_chat_handler_class(self, name):
        handlers = {
            "Qwen3-VL": Qwen3VLChatHandler,
            "Qwen3-VL-Thinking": Qwen3VLChatHandler,
            "Qwen2.5-VL": Qwen25VLChatHandler,
            "MinerU2.5-Pro": Qwen25VLChatHandler,
            "Qwen3.5": Qwen35ChatHandler,
            "Qwen3.5-Thinking": Qwen35ChatHandler,
            "Qwen3.6": Qwen35ChatHandler,
            "Qwen3.6-Thinking": Qwen35ChatHandler,
            "Qwen3.8": Qwen35ChatHandler,
            "Qwen3.8-Thinking": Qwen35ChatHandler,
            "Qwen4": GenericMTMDChatHandler,
            "Qwen4-Thinking": GenericMTMDChatHandler,
            "Muse-Glimmer": GenericMTMDChatHandler,
            "Qwen3-ASR": Qwen3ASRChatHandler,
            "LLaVA-1.5": Llava15ChatHandler,
            "LLaVA-1.6": Llava16ChatHandler,
            "Moondream2": MoondreamChatHandler,
            "nanoLLaVA": NanoLlavaChatHandler,
            "llama3-Vision-Alpha": Llama3VisionAlphaChatHandler,
            "MiniCPM-v2.6": MiniCPMv26ChatHandler,
            "MiniCPM-v4": MiniCPMv26ChatHandler,
            "MiniCPM-v4.5": MiniCPMv45ChatHandler,
            "MiniCPM-v4.5-Thinking": MiniCPMv45ChatHandler,
            "MiniCPM-v4.6": MiniCPMV46ChatHandler,
            "MiniCPM-v4.6-Thinking": MiniCPMV46ChatHandler,
            "Gemma3": Gemma3ChatHandler,
            "Gemma4": Gemma4ChatHandler,
            "GLM-4.6V": GLM46VChatHandler,
            "GLM-4.6V-Thinking": GLM46VChatHandler,
            "GLM-4.1V-Thinking": GLM41VChatHandler,
            "LFM2-VL": LFM2VLChatHandler,
            "LFM2.5-VL": LFM25VLChatHandler,
            "Granite-Docling": GraniteDoclingChatHandler,
            "DeepSeek-OCR": MTMDChatHandler,
            "PaddleOCR-VL-1.5": PaddleOCRChatHandler,
            "Step3-VL": Step3VLChatHandler,
        }
        return handlers.get(name)

    def _create_chat_handler(self, handler_class, mmproj_path, chat_handler_name, image_min_tokens=0, image_max_tokens=0, use_gpu=True):
        if handler_class is None:
            return None

        think_mode = "Thinking" in (chat_handler_name or "")
        kwargs = {"verbose": False}
        if mmproj_path:
            try:
                signature = inspect.signature(handler_class.__init__)
                parameters = signature.parameters
            except Exception:
                parameters = {}
            if "mmproj_path" in parameters or any(
                getattr(parameter, "kind", None) == inspect.Parameter.VAR_KEYWORD
                for parameter in parameters.values()
            ):
                kwargs["mmproj_path"] = mmproj_path
            else:
                kwargs["clip_model_path"] = mmproj_path

        if chat_handler_name in ("Qwen4", "Qwen4-Thinking"):
            kwargs["chat_format"] = None
            kwargs["extra_template_arguments"] = {"enable_thinking": think_mode}
        elif chat_handler_name == "Muse-Glimmer":
            kwargs["chat_format"] = None
        elif chat_handler_name in ("Qwen3-VL", "Qwen3-VL-Thinking"):
            kwargs["force_reasoning"] = think_mode
            kwargs["image_max_tokens"] = int(image_max_tokens or 0)
            kwargs["image_min_tokens"] = int(image_min_tokens or 0)
        elif chat_handler_name in (
            "Qwen3.5", "Qwen3.5-Thinking",
            "Qwen3.6", "Qwen3.6-Thinking",
            "Qwen3.8", "Qwen3.8-Thinking",
            "Gemma4",
        ):
            kwargs["enable_thinking"] = think_mode
        elif chat_handler_name in (
            "MiniCPM-v4.5", "MiniCPM-v4.5-Thinking",
            "MiniCPM-v4.6", "MiniCPM-v4.6-Thinking",
            "GLM-4.6V", "GLM-4.6V-Thinking",
        ):
            kwargs["enable_thinking"] = think_mode
        elif think_mode and (chat_handler_name or "").startswith("MiniCPM-v4"):
            kwargs["enable_thinking"] = True

        is_mtmd_handler = False
        if handler_class is not None and MTMDChatHandler is not None:
            try:
                is_mtmd_handler = issubclass(handler_class, MTMDChatHandler)
            except TypeError:
                is_mtmd_handler = False
        if is_mtmd_handler:
            kwargs["image_max_tokens"] = int(image_max_tokens or 0)
            kwargs["image_min_tokens"] = int(image_min_tokens or 0)
        if mmproj_path and not use_gpu:
            if not is_mtmd_handler and "use_gpu" not in parameters:
                raise RuntimeError("This vision handler cannot guarantee CPU-only mmproj loading")
            kwargs["use_gpu"] = False

        try:
            return handler_class(**kwargs)
        except TypeError:
            reduced = dict(kwargs)
            for key in ("enable_thinking", "force_reasoning", "image_max_tokens", "image_min_tokens", "mmproj_path", "clip_model_path"):
                if key not in kwargs:
                    continue
                reduced.pop(key, None)
                try:
                    return handler_class(**reduced)
                except TypeError:
                    continue
            raise

    @staticmethod
    def _is_qwen35_family(chat_handler_name, model_path):
        handler_name = str(chat_handler_name or "").strip().lower()
        model_name = os.path.basename(str(model_path or "")).lower()
        if handler_name in {
            "qwen3.5", "qwen3.5-thinking",
            "qwen3.6", "qwen3.6-thinking",
            "qwen3.8", "qwen3.8-thinking",
        }:
            return True
        return any(
            marker in model_name
            for marker in (
                "qwen3.5", "qwen35", "qwen-3.5",
                "qwen3.6", "qwen36", "qwen-3.6",
                "qwen3.8", "qwen38", "qwen-3.8",
            )
        )

    def _create_text_only_qwen_chat_handler(self, llm, chat_handler_name, model_path, enable_thinking=False):
        if not self._is_qwen35_family(chat_handler_name, model_path):
            return None
        if Jinja2ChatFormatter is None or chat_formatter_to_chat_completion_handler is None:
            return None

        template = str(getattr(Qwen35ChatHandler, "CHAT_FORMAT", "") or "")
        if not template:
            metadata = getattr(llm, "metadata", {}) or {}
            template = str(metadata.get("tokenizer.chat_template") or "")
        if not template:
            return None

        try:
            formatter = Jinja2ChatFormatter(
                template=template,
                eos_token="<|im_end|>",
                bos_token="",
            )
            formatter = FixedTemplateArgsChatFormatter(
                formatter,
                {
                    "enable_thinking": enable_thinking,
                    "preserve_thinking": False,
                    "add_vision_id": False,
                },
            )
            return chat_formatter_to_chat_completion_handler(formatter)
        except Exception as exc:
            logger.warning("Unable to configure text-only Qwen non-thinking template: %s", exc)
            return None

    @staticmethod
    def _text_template_token_config(llm):
        def token_id(method_name):
            method = getattr(llm, method_name, None)
            if not callable(method):
                return -1
            try:
                return int(method())
            except Exception:
                return -1

        def token_text(value):
            if value < 0:
                return ""
            model = getattr(llm, "_model", None)
            getter = getattr(model, "token_get_text", None)
            if callable(getter):
                try:
                    text = getter(value)
                    if isinstance(text, bytes):
                        text = text.decode("utf-8", errors="replace")
                    if isinstance(text, str):
                        return text
                except Exception:
                    pass
            detokenize = getattr(llm, "detokenize", None)
            if callable(detokenize):
                try:
                    text = detokenize([value], special=True)
                    if isinstance(text, bytes):
                        text = text.decode("utf-8", errors="replace")
                    return str(text or "")
                except Exception:
                    pass
            return ""

        token_ids = {
            name: token_id(method_name)
            for name, method_name in {
                "bos_token": "token_bos",
                "eos_token": "token_eos",
                "eot_token": "token_eot",
                "sep_token": "token_sep",
                "nl_token": "token_nl",
                "pad_token": "token_pad",
                "mask_token": "token_mask",
            }.items()
        }
        special_tokens_map = {
            name: text
            for name in ("eot_token", "sep_token", "nl_token", "pad_token", "mask_token")
            if token_ids[name] >= 0 and (text := token_text(token_ids[name]))
        }
        stop_token_ids = []
        for name in ("eos_token", "eot_token"):
            value = token_ids[name]
            if value >= 0 and value not in stop_token_ids:
                stop_token_ids.append(value)
        return {
            "eos_token": token_text(token_ids["eos_token"]),
            "bos_token": token_text(token_ids["bos_token"]),
            "stop_token_ids": stop_token_ids or None,
            "special_tokens_map": special_tokens_map,
        }

    def _create_text_only_thinking_chat_handler(self, llm, enable_thinking=True, *, qwen4=False):
        handler = self.chat_handler
        if not qwen4 and (handler is None or not self._chat_handler_controls_thinking()):
            return None
        if Jinja2ChatFormatter is None or chat_formatter_to_chat_completion_handler is None:
            return None

        # GenericMTMD inherits a USER:/ASSISTANT: fallback that ignores Qwen4's thinking flags.
        native = (getattr(llm, "metadata", {}) or {}).get("tokenizer.chat_template")
        template = str(native or "") if qwen4 else str(
            getattr(handler, "chat_format", "") or getattr(handler, "CHAT_FORMAT", "") or native or "")
        if not template:
            return None

        template_args = {"enable_thinking": bool(enable_thinking)} if qwen4 else dict(
            getattr(handler, "extra_template_arguments", {}) or {})
        controls_thinking = False
        for name in ("enable_thinking", "force_reasoning"):
            if hasattr(handler, name) or name in template_args:
                template_args[name] = bool(enable_thinking)
                controls_thinking = True
        if not controls_thinking:
            return None
        if hasattr(handler, "preserve_thinking") or "preserve_thinking" in template_args:
            template_args["preserve_thinking"] = False
        if "add_vision_id" in template_args:
            template_args["add_vision_id"] = False

        try:
            formatter = Jinja2ChatFormatter(
                template=template,
                **self._text_template_token_config(llm),
            )
            formatter = FixedTemplateArgsChatFormatter(formatter, template_args)
            if qwen4 and enable_thinking:
                def qwen4_formatter(**kwargs):
                    level = expansion_level()
                    if level in QWEN4_EFFORTS:
                        kwargs["reasoning_effort"] = level
                    return formatter(**kwargs)
                return chat_formatter_to_chat_completion_handler(qwen4_formatter)
            return chat_formatter_to_chat_completion_handler(formatter)
        except Exception as exc:
            logger.warning("Unable to configure text-only thinking template: %s", exc)
            return None

    def _configure_thinking_template(self, llm, chat_handler_name):
        if chat_handler_name in ("Qwen4", "Qwen4-Thinking"):
            self.thinking_text_chat_handler = self._create_text_only_thinking_chat_handler(llm, qwen4=True)
        elif self.chat_handler is None and self._is_qwen35_family(chat_handler_name, ""):
            self.thinking_text_chat_handler = self._create_text_only_qwen_chat_handler(
                llm, chat_handler_name, "", enable_thinking=True)
        else:
            self.thinking_text_chat_handler = self._create_text_only_thinking_chat_handler(llm)
        if self.thinking_text_chat_handler is not None:
            logger.info(
                "Configured %s text-only thinking request handler without MTMD preprocessing.",
                chat_handler_name or "llama.cpp",
            )

    def _configure_non_thinking_template(self, llm, chat_handler_name, model_path, mmproj_path):
        self.text_chat_handler = None
        self._non_thinking_template_active = False
        if not self._is_qwen35_family(chat_handler_name, model_path):
            self.text_chat_handler = self._create_text_only_thinking_chat_handler(
                llm, enable_thinking=False, qwen4=chat_handler_name in ("Qwen4", "Qwen4-Thinking")
            )
            self._non_thinking_template_active = self.text_chat_handler is not None
            if self._non_thinking_template_active:
                logger.info(
                    "Configured %s text-only request handler with enable_thinking=False.",
                    chat_handler_name or "llama.cpp",
                )
            return

        text_handler = self._create_text_only_qwen_chat_handler(
            llm,
            chat_handler_name,
            model_path,
        )
        if text_handler is None:
            logger.warning(
                "Text-only Qwen model has no fixed non-thinking template; reasoning budget fallback remains active."
            )
            return
        self.text_chat_handler = text_handler
        if not mmproj_path:
            llm.chat_handler = text_handler
        self._non_thinking_template_active = True
        logger.info("Configured Qwen text-only request handler with enable_thinking=False.")

    def _get_layer_count(self, path):
        import struct
        def read_u32(f):
            return struct.unpack("<I", f.read(4))[0]
        def read_u64(f):
            return struct.unpack("<Q", f.read(8))[0]
        def read_string(f):
            ln = read_u64(f)
            return f.read(ln).decode("utf-8")
        def read_value(f):
            vtype = read_u32(f)
            if vtype == 0: return struct.unpack("<B", f.read(1))[0]
            if vtype == 1: return struct.unpack("<b", f.read(1))[0]
            if vtype == 2: return struct.unpack("<H", f.read(2))[0]
            if vtype == 3: return struct.unpack("<h", f.read(2))[0]
            if vtype == 4: return struct.unpack("<I", f.read(4))[0]
            if vtype == 5: return struct.unpack("<i", f.read(4))[0]
            if vtype == 6: return struct.unpack("<f", f.read(4))[0]
            if vtype == 7: return struct.unpack("<?", f.read(1))[0]
            if vtype == 8: return read_string(f)
            if vtype == 9:
                atype = read_u32(f)
                count = read_u64(f)
                return [read_value_of_type(f, atype) for _ in range(count)]
            if vtype == 10: return struct.unpack("<Q", f.read(8))[0]
            if vtype == 11: return struct.unpack("<q", f.read(8))[0]
            if vtype == 12: return struct.unpack("<d", f.read(8))[0]
            raise ValueError(f"Unknown value type {vtype}")
        def read_value_of_type(f, atype):
            if atype == 0: return struct.unpack("<B", f.read(1))[0]
            if atype == 1: return struct.unpack("<b", f.read(1))[0]
            if atype == 2: return struct.unpack("<H", f.read(2))[0]
            if atype == 3: return struct.unpack("<h", f.read(2))[0]
            if atype == 4: return struct.unpack("<I", f.read(4))[0]
            if atype == 5: return struct.unpack("<i", f.read(4))[0]
            if atype == 6: return struct.unpack("<f", f.read(4))[0]
            if atype == 7: return struct.unpack("<?", f.read(1))[0]
            if atype == 8: return read_string(f)
            if atype == 10: return struct.unpack("<Q", f.read(8))[0]
            if atype == 11: return struct.unpack("<q", f.read(8))[0]
            if atype == 12: return struct.unpack("<d", f.read(8))[0]
            raise ValueError(f"Unknown array item type {atype}")

        try:
            with open(path, "rb") as f:
                if f.read(4) != b"GGUF":
                    raise ValueError("Not a GGUF file")
                version = read_u32(f)
                tensor_count = read_u64(f)
                kv_count = read_u64(f)
                for _ in range(kv_count):
                    key = read_string(f)
                    value = read_value(f)
                    if key.lower().endswith(".block_count"):
                        return int(value)
        except Exception as e:
            logger.debug(f"Fast GGUF parse failed: {e}. Trying GGUFReader...")
            try:
                from gguf import GGUFReader
                reader = GGUFReader(path)
                for key in reader.fields.keys():
                    if key.endswith(".block_count") or key == "block_count":
                        return int(reader.get_field(key).parts[-1][0])
            except Exception as e2:
                logger.error(f"GGUFReader also failed: {e2}")
        return 32

    def _get_gguf_hparams(self, path, model_shards=()):
        try:
            moe_layout = (read_qwen_moe_layout(path, model_shards) if model_shards
                          else read_qwen_moe_layout(path))
            if moe_layout:
                return moe_layout
        except (OSError, ValueError, EOFError) as exc:
            logger.warning("qwen4exp tensor index unavailable: %s", exc)
        try:
            from gguf import GGUFReader
            reader = GGUFReader(path)

            architecture_field = reader.fields.get("general.architecture")
            gguf_architecture = (
                str(architecture_field.contents()).strip().lower()
                if architecture_field is not None else None
            )
            embedding_length = None
            head_count = None
            head_count_kv = None
            gemma4_hparams = {}

            for key in reader.fields.keys():
                k = key.lower()
                if k.endswith(".embedding_length") or k == "embedding_length":
                    values = gguf_int_values(reader.get_field(key))
                    embedding_length = values[0] if values else None
                elif k.endswith(".head_count") or k == "head_count":
                    values = gguf_int_values(reader.get_field(key))
                    head_count = values[0] if values else None
                elif k.endswith(".head_count_kv") or k == "head_count_kv":
                    values = gguf_int_values(reader.get_field(key))
                    head_count_kv = values if len(values) > 1 else (values[0] if values else None)
                if k.startswith("gemma4."):
                    gemma4_hparams["architecture"] = "gemma4"
                    field = k.removeprefix("gemma4.attention.")
                    if field in {
                        "sliding_window", "sliding_window_pattern",
                        "key_length", "value_length", "key_length_swa", "value_length_swa",
                    }:
                        values = gguf_int_values(reader.get_field(key))
                        if values:
                            gemma4_hparams[field] = values if len(values) > 1 else values[0]

            result = {
                "gguf_architecture": gguf_architecture,
                "embedding_length": embedding_length,
                "head_count": head_count,
                "head_count_kv": head_count_kv,
                **gemma4_hparams,
            }
            counts = gguf_int_values(reader.fields.get(f"{gguf_architecture}.block_count"))
            if counts and counts[0] > 0:
                try:
                    blocks, ple, other = self._get_gguf_block_weight_bytes(
                        path, int(counts[0]), first_reader=reader,
                        require_ple=gguf_architecture == "qwen4exp", model_shards=model_shards)
                    result.update(block_weight_bytes=blocks, ple_bytes=ple, other_gpu_bytes=other)
                except Exception as exc:
                    result["block_weight_bytes"] = []
                    logger.warning("GGUF tensor estimate unavailable; using file sizes: %s", exc)
            return result
        except Exception:
            return {}

    def _get_qwen4exp_block_weight_bytes(self, model_path, total_layers):
        return self._get_gguf_block_weight_bytes(model_path, total_layers, require_ple=True)

    def _get_gguf_block_weight_bytes(self, model_path, total_layers, first_reader=None, require_ple=False, model_shards=()):
        from gguf import GGUFReader

        if not 1 <= total_layers <= 4096:
            raise ValueError("Invalid GGUF layer count")
        block_bytes = [0] * total_layers
        ple_bytes = 0
        other_gpu_bytes = 0
        seen = set()
        for path in [*gguf_split_paths(model_path), *model_shards]:
            # Metadata and tensor sizes are obtained from the same reader on
            # the first load, avoiding a second tokenizer/tensor-index parse.
            reader = first_reader if first_reader is not None and str(path) == str(model_path) else GGUFReader(path)
            for tensor in reader.tensors:
                if tensor.name in seen:
                    raise ValueError("Duplicate GGUF tensor across shards")
                seen.add(tensor.name)
                size = int(tensor.n_bytes)
                if size <= 0:
                    raise ValueError("Invalid GGUF tensor size")
                if require_ple and tensor.name == "per_layer_token_embd.weight":
                    ple_bytes += size
                elif tensor.name.startswith("blk."):
                    parts = tensor.name.split(".", 2)
                    if len(parts) == 3 and parts[1].isdigit():
                        index = int(parts[1])
                        if index >= total_layers:
                            raise ValueError("GGUF block index exceeds layer count")
                        block_bytes[index] += size
                    else:
                        raise ValueError("Invalid GGUF block tensor name")
                elif tensor.name != "token_embd.weight":
                    other_gpu_bytes += size
            if reader.tensors:
                del tensor
            del reader

        if not all(block_bytes) or require_ple and not ple_bytes:
            raise ValueError("GGUF block tensors or required PLE are missing")
        return block_bytes, ple_bytes, other_gpu_bytes

    def _resolve_mmproj_path(self, model_path, mmproj_name=None):
        model_dir = os.path.dirname(model_path)
        if not os.path.exists(model_dir):
            return None
        if mmproj_name:
            resolved = find_model_in_dirs(config.paths_LLM, mmproj_name)
            if resolved and os.path.isfile(resolved):
                return resolved
            candidate = os.path.join(model_dir, os.path.basename(str(mmproj_name)))
            if os.path.isfile(candidate):
                return candidate
            logger.warning("Configured mmproj file not found: %s", mmproj_name)
            return None
        candidates = sorted(
            (
                os.path.join(model_dir, name)
                for name in os.listdir(model_dir)
                if is_visual_component_filename(name) and name.lower().endswith(".gguf")
            ),
            key=lambda value: value.lower(),
        )
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            logger.warning("Multiple mmproj files found beside %s; select one in the model catalog.", model_path)
        return None

    def _resolve_mtp_path(self, model_path):
        model_dir = os.path.dirname(model_path)
        if not os.path.isdir(model_dir):
            return None
        candidates = [
            os.path.join(model_dir, name)
            for name in os.listdir(model_dir)
            if name.lower().endswith(".gguf")
        ]
        return select_mtp_for_model(model_path, candidates)

    def _resolve_dflash_path(self, model_path, dflash_name=None):
        model_dir = os.path.dirname(model_path)
        if not os.path.isdir(model_dir):
            return None
        if dflash_name:
            normalized = str(dflash_name).replace("\\", "/")
            resolved = find_model_in_dirs(config.paths_LLM, normalized)
            if resolved and os.path.isfile(resolved):
                return resolved
            candidate = os.path.join(model_dir, os.path.basename(normalized))
            if os.path.isfile(candidate):
                return candidate
            logger.warning(
                "Configured DFlash2 draft file not found: %s; checking compatible draft files beside the model.",
                dflash_name,
            )
        candidates = [
            os.path.join(model_dir, name)
            for name in os.listdir(model_dir)
            if name.lower().endswith(".gguf")
            and not name.lower().endswith(".gguf.part")
        ]
        return select_dflash_for_model(model_path, candidates)

    def _prepare_chat_handler(self, handler_class, mmproj_path, model_path, chat_handler_name, image_min_tokens=0, image_max_tokens=0, use_gpu=True):
        if not handler_class:
            self.chat_handler = None
            return None

        model_dir = os.path.dirname(model_path)
        if mmproj_path:
            logger.info(f"Using mmproj: {mmproj_path}")
            self.chat_handler = self._create_chat_handler(
                handler_class,
                mmproj_path=mmproj_path,
                chat_handler_name=chat_handler_name,
                image_min_tokens=image_min_tokens,
                image_max_tokens=image_max_tokens,
                use_gpu=use_gpu,
            )
        else:
            logger.warning(
                "No mmproj file found in %s. Loading text-only mode without the multimodal chat handler.",
                model_dir,
            )
            self.chat_handler = None
        return self.chat_handler

    def _gpu_layer_score(self, n_gpu_layers, total_layers):
        if n_gpu_layers == -1:
            return int(total_layers or 0) + 1
        try:
            return int(n_gpu_layers)
        except Exception:
            return 0

    @staticmethod
    def _auto_gpu_layer_reload_threshold(total_layers):
        try:
            total = max(0, int(total_layers or 0))
        except (TypeError, ValueError):
            total = 0
        ratio_threshold = int(math.ceil(total * LLAMA_CPP_AUTO_RELOAD_MIN_LAYER_RATIO))
        return max(LLAMA_CPP_AUTO_RELOAD_MIN_LAYER_DELTA, ratio_threshold)

    @staticmethod
    def _current_free_vram_gb():
        try:
            return max(
                0.0,
                float(ldm_patched.modules.model_management.get_free_memory()) / (1024 ** 3),
            )
        except Exception:
            return None

    @staticmethod
    def _current_vram_snapshot():
        memory_management = ldm_patched.modules.model_management
        snapshot = {
            "free_vram_gb": None,
            "external_vram_gb": None,
            "external_process_count": None,
        }
        try:
            snapshot["free_vram_gb"] = max(
                0.0,
                float(memory_management.get_free_memory()) / (1024 ** 3),
            )
        except Exception:
            pass
        try:
            if (
                getattr(memory_management, "is_nvidia", lambda: False)()
                and hasattr(memory_management, "get_vram_process_snapshot_by_nvml_for_nvidia")
            ):
                process_snapshot = memory_management.get_vram_process_snapshot_by_nvml_for_nvidia()
                if process_snapshot:
                    external_bytes = process_snapshot.get("external_used_bytes")
                    if external_bytes is not None:
                        snapshot["external_vram_gb"] = max(0.0, float(external_bytes) / (1024 ** 3))
                    snapshot["external_process_count"] = process_snapshot.get("external_process_count")
        except Exception as e:
            logger.debug("Unable to inspect external GPU memory pressure: %s", e)
        return snapshot

    def _estimate_current_gpu_layer_credit_gb(self, model_path):
        if self.llm is None or self.current_model_path != model_path:
            return 0.0
        credit_gb = 0.0
        try:
            if self.current_vram_estimate.get("moe_cache_active") or self.current_vram_estimate.get("moe_resident"):
                estimate = self.current_vram_estimate
                expected = sum(float(estimate.get(key, 0) or 0) for key in (
                    "moe_cache_gb", "moe_expert_gpu_gb", "moe_dense_gpu_gb", "moe_runtime_reserve_gb",
                    "moe_vision_reserve_gb", "moe_mtp_reserve_gb",
                ))
                return min(expected, float(estimate.get("observed_allocation_gb", expected)))
            block_bytes = self.current_vram_estimate.get("block_weight_bytes")
            loaded_layers = self.current_n_gpu_layers
            if block_bytes and loaded_layers not in (None, -1) and int(loaded_layers) > 0:
                # Count one fewer block so either native output-layer convention
                # cannot overstate the amount reclaimed by unloading the model.
                credited_blocks = max(0, int(loaded_layers) - 1)
                credit_gb += (
                    (sum(block_bytes[-credited_blocks:]) if credited_blocks else 0)
                    * self.current_vram_estimate["weight_overhead"] / (1024 ** 3)
                )
            elif self.current_gpu_layer_size_gb and loaded_layers not in (None, -1):
                credit_gb += max(0.0, float(self.current_n_gpu_layers) * float(self.current_gpu_layer_size_gb))
            if self.current_offload_kqv and self.current_kv_cache_gb:
                credit_gb += max(0.0, float(self.current_kv_cache_gb))
            if self.current_mmproj_size_gb:
                credit_gb += max(0.0, float(self.current_mmproj_size_gb))
            observed = self.current_vram_estimate.get("observed_allocation_gb")
            if observed is not None and float(observed) > 0:
                # A reserve/weight multiplier is not allocated GPU memory. Do
                # not count it as reclaimable and repeatedly reload at the same
                # layer count when an external client sends another turn.
                credit_gb = min(credit_gb, float(observed))
            return credit_gb
        except Exception:
            return 0.0

    def _prepare_gpu_memory_for_reload(self, reason):
        logger.info("Preparing GPU memory for llama.cpp reload: %s", reason)
        self.free_model()
        memory_management = ldm_patched.modules.model_management
        try:
            memory_management.soft_empty_cache(True)
        except Exception as e:
            logger.debug("Unable to soft-empty the GPU cache before llama.cpp reload: %s", e)
        try:
            memory_management.print_memory_info("before llama.cpp VRAM calculation")
        except Exception:
            pass

    def _calculate_auto_n_gpu_layers(
        self,
        model_path,
        mmproj_path,
        n_ctx,
        loaded_model_credit_gb=0.0,
        vram_policy="extreme",
        kv_cache_type="f16",
        mtp_path=None,
        mtp_requested=False,
        dflash_path=None,
        dflash_requested=False,
        model_shards=(),
    ):
        memory_management = ldm_patched.modules.model_management
        kv_cache_type = normalize_llama_cpp_kv_cache_type(kv_cache_type)
        memory_management.soft_empty_cache(True)
        budget = llama_cpp_gpu_budget(
            memory_management.get_free_memory(),
            memory_management.get_total_memory(),
            reclaimable_gb=loaded_model_credit_gb,
            policy=vram_policy,
        )
        batch_plan = llama_cpp_batch_plan(budget, n_ctx)
        if (
            self.llm is not None
            and self.current_model_path == model_path
            and self.current_ple_path == (model_shards[0] if model_shards else None)
            and self.current_n_ctx == n_ctx
            and self.current_kv_cache_type == kv_cache_type
            and self.current_total_layers
            and self.current_kv_cache_gb is not None
        ):
            total_layers = self.current_total_layers
            kv_cache_gb = self.current_kv_cache_gb
            kv_cache_from_metadata = self.current_vram_estimate.get("kv_cache_from_metadata", False)
            gguf_architecture = self.current_vram_estimate.get("gguf_architecture")
            block_weight_bytes = self.current_vram_estimate.get("block_weight_bytes")
            ple_bytes = self.current_vram_estimate.get("ple_bytes", 0)
            other_gpu_bytes = self.current_vram_estimate.get("other_gpu_bytes", 0)
            hparams = dict(self.current_vram_estimate)
        else:
            total_layers = self._get_layer_count(model_path)
            hparams = (self._get_gguf_hparams(model_path, model_shards=model_shards)
                       if model_shards else self._get_gguf_hparams(model_path))
            gguf_architecture = hparams.get("gguf_architecture")
            block_weight_bytes = hparams.get("block_weight_bytes")
            ple_bytes = hparams.get("ple_bytes", 0)
            other_gpu_bytes = hparams.get("other_gpu_bytes", 0)
            n_embd = hparams.get("embedding_length")
            n_head = hparams.get("head_count")
            n_kv_heads = hparams.get("head_count_kv") or n_head
            kv_cache_gb, kv_cache_from_metadata = estimate_llama_cpp_kv_cache_gb(
                n_ctx,
                total_layers,
                n_embd,
                n_head,
                n_kv_heads,
                kv_cache_type=kv_cache_type,
                gemma4_hparams=hparams if hparams.get("architecture") == "gemma4" else None,
                n_ubatch=batch_plan["n_ubatch"],
            )
        # Reused Gemma metadata must follow the new SWA microbatch as VRAM changes.
        gemma4_swa_full = hparams.get("architecture") == "gemma4" and bool(mtp_requested)
        if hparams.get("architecture") == "gemma4":
            # A large model can leave little graph/vision space even on a 24 GB
            # GPU. Size physical batches for the remaining model budget too.
            factor = 1.05 if vram_policy == "extreme" else 1.15
            full_weights_gb = (
                sum(hparams.get("block_weight_bytes") or []) + hparams.get("other_gpu_bytes", 0)
                + (os.path.getsize(mmproj_path) if mmproj_path else 0)
            ) / (1024 ** 3) * factor
            if mmproj_path:
                # MTMD submits image batches up to n_batch with non-causal
                # attention. Smaller n_ubatch can abort the native process.
                batch_plan = {"n_batch": 512, "n_ubatch": 512}
            elif full_weights_gb + kv_cache_gb > budget["gpu_budget_gb"]:
                batch_plan["n_ubatch"] = min(batch_plan["n_ubatch"], 128)
            kv_cache_gb, kv_cache_from_metadata = estimate_llama_cpp_kv_cache_gb(
                n_ctx, total_layers, hparams.get("embedding_length"), hparams.get("head_count"),
                hparams.get("head_count_kv"), kv_cache_type=kv_cache_type,
                gemma4_hparams=hparams, n_ubatch=batch_plan["n_ubatch"],
                swa_full=gemma4_swa_full,
            )
        _, kv_type_config = llama_cpp_kv_cache_type_config(kv_cache_type)
        offload_kqv = kv_cache_gb <= budget["gpu_budget_gb"]
        kv_cache_reserved_gb = (
            kv_cache_gb
            if (budget.get("reserve_kv_cache") or hparams.get("architecture") == "gemma4") and offload_kqv
            else 0.0
        )
        # Gemma4 reserves KV even in extreme mode: a text load can succeed yet
        # leave too little space for its lazily initialized visual projector.
        # Other architectures retain the existing policy-specific KV behavior.
        available_vram_gb = budget["gpu_budget_gb"]
        if kv_cache_reserved_gb:
            available_vram_gb = max(0.0, available_vram_gb - kv_cache_reserved_gb)

        # External drafts allocate weights/graphs in addition to the main model.
        # Gemma's assistant shares KV, but still needs its own weights and graph.
        mtp_reserve_gb = (
            os.path.getsize(mtp_path) / (1024 ** 3) * 1.10 + 0.5
            if mtp_requested and mtp_path else 0.0
        )
        dflash_reserve_gb = (
            os.path.getsize(dflash_path) / (1024 ** 3) * 1.10 + 0.5
            if dflash_requested and dflash_path else 0.0
        )
        available_vram_gb = max(0.0, available_vram_gb - mtp_reserve_gb - dflash_reserve_gb)
        vision_workspace_reserve_gb = 0.0
        if mmproj_path and hparams.get("architecture") == "gemma4":
            # Cold CUDA/context overhead is material when few weights fit on
            # GPU; keep room for the first image as well as model loading.
            vision_workspace_reserve_gb = 1.5 if budget["gpu_budget_gb"] < 8 else 1.0
        available_vram_gb = max(0.0, available_vram_gb - vision_workspace_reserve_gb)

        weight_overhead = 1.05 if vram_policy == "extreme" else 1.15
        mmproj_size_gb = 0.0
        if mmproj_path:
            mmproj_size_gb = os.path.getsize(mmproj_path) * weight_overhead / (1024 ** 3)
        estimate = {
            **{key: value for key, value in hparams.items() if key in {
                "moe_dense_gpu_bytes", "moe_expert_bytes", "moe_expert_block_bytes",
                "moe_expert_count", "moe_quant_types", "moe_metadata", "moe_model_bytes",
                "architecture", "embedding_length", "head_count", "head_count_kv",
                "sliding_window", "sliding_window_pattern", "key_length", "value_length",
                "key_length_swa", "value_length_swa",
            }},
            **budget,
            **batch_plan,
            "loaded_model_credit_gb": max(0.0, float(loaded_model_credit_gb or 0.0)),
            "kv_cache_gb": kv_cache_gb,
            "kv_cache_type": kv_cache_type,
            "kv_cache_type_bytes_per_element": kv_type_config["bytes_per_element"],
            "kv_cache_type_savings_ratio": max(
                0.0,
                1.0 - float(kv_type_config["bytes_per_element"]) / 2.0,
            ),
            "kv_cache_from_metadata": kv_cache_from_metadata,
            "kv_cache_reserved_gb": kv_cache_reserved_gb,
            "swa_full": gemma4_swa_full,
            "mtp_reserve_gb": mtp_reserve_gb,
            "dflash_reserve_gb": dflash_reserve_gb,
            "vision_workspace_reserve_gb": vision_workspace_reserve_gb,
            "offload_kqv": offload_kqv,
            "mmproj_size_gb": mmproj_size_gb,
            "available_vram_gb": available_vram_gb,
            "layer_budget_gb": available_vram_gb,
            "total_layers": total_layers,
            "layer_size_gb": None,
            "weight_overhead": weight_overhead,
            "gguf_architecture": gguf_architecture,
        }
        logger.info(
            "llama.cpp VRAM budget: free=%.2fGB, total=%.2fGB, reserve=%.2fGB, "
            "budget=%.2fGB, policy=%s, kv_cache=%.2fGB (%s, type=%s), offload_kqv=%s, weight_factor=%.2f, layer_budget=%.2fGB",
            budget["free_vram_gb"],
            budget["total_vram_gb"],
            budget["reserve_gb"],
            budget["gpu_budget_gb"],
            budget["policy"],
            kv_cache_gb,
            "metadata" if kv_cache_from_metadata else "fallback",
            kv_cache_type,
            offload_kqv,
            weight_overhead,
            available_vram_gb,
        )
        logger.debug(
            "llama.cpp reclaimable GPU memory: %.2fGB",
            estimate["loaded_model_credit_gb"],
        )

        if available_vram_gb <= 0:
            logger.warning("No VRAM remains for model layers after the llama.cpp reserve. Using CPU layers.")
            return 0, estimate

        gguf_size_gb = sum(os.path.getsize(path) for path in [*gguf_split_paths(model_path), *model_shards]) / (1024 ** 3)
        if gguf_architecture and block_weight_bytes is None:
            try:
                extra_kwargs = {"model_shards": model_shards} if model_shards else {}
                block_weight_bytes, ple_bytes, other_gpu_bytes = self._get_gguf_block_weight_bytes(
                    model_path, total_layers, require_ple=gguf_architecture == "qwen4exp", **extra_kwargs)
            except Exception as e:
                logger.warning("GGUF tensor estimate unavailable; using file sizes: %s", e)
                block_weight_bytes = []
        if gguf_architecture:
            estimate["block_weight_bytes"] = block_weight_bytes
            estimate["ple_bytes"] = ple_bytes
            estimate["other_gpu_bytes"] = other_gpu_bytes

        if block_weight_bytes and len(block_weight_bytes) == total_layers:
            layer_size_gb = (
                sum(block_weight_bytes) * weight_overhead / (1024 ** 3) / total_layers
            )
            other_gpu_gb = other_gpu_bytes * weight_overhead / (1024 ** 3)
            layer_budget_gb = max(0.0, available_vram_gb - mmproj_size_gb - other_gpu_gb)
            n_gpu_layers = 0
            offloaded_bytes = 0
            for block_size in reversed(block_weight_bytes):
                if (offloaded_bytes + block_size) * weight_overhead / (1024 ** 3) > layer_budget_gb:
                    break
                offloaded_bytes += block_size
                n_gpu_layers += 1
            logger.info(
                "GGUF GPU layer weights: architecture=%s, files=%.2fGB, CPU PLE=%.2fGB, blocks=%.2fGB, "
                "other_reserved=%.2fGB, "
                "offloaded_blocks=%.2fGB",
                gguf_architecture,
                gguf_size_gb,
                ple_bytes / (1024 ** 3),
                sum(block_weight_bytes) / (1024 ** 3),
                other_gpu_gb,
                offloaded_bytes / (1024 ** 3),
            )
        else:
            layer_size_gb = gguf_size_gb * weight_overhead / total_layers
            n_gpu_layers = max(
                0, int(max(0.0, available_vram_gb - mmproj_size_gb) / layer_size_gb)
            )
        estimate["layer_size_gb"] = layer_size_gb

        n_gpu_layers = min(n_gpu_layers, total_layers)
        estimate["target_n_gpu_layers"] = n_gpu_layers
        # Cache only reviewed qwen4exp layouts on NVIDIA. Keep explicit layer/CPU
        # requests and bindings without expert-cache support on their existing path.
        try:
            supports_cache = {"n_cpu_moe", "moe_cache_size", "flash_attn_type", "load_mode", "lazy_mode"}.issubset(
                inspect.signature(Llama.__init__).parameters
            )
        except (TypeError, ValueError):
            supports_cache = False
        if (
            supports_cache
            and memory_management.is_nvidia()
            and (not mtp_requested or mtp_path)
            and (not dflash_requested or dflash_path)
        ):
            host_available = available_host_memory_gb()
            host_credit = 0.0
            if self.llm is not None and self.current_model_path == model_path:
                model_gb = float(hparams.get("moe_model_bytes", 0)) / 1024**3
                host_before = self.current_vram_estimate.get("host_available_before_load_gb", host_available)
                host_credit = min(model_gb, max(0, float(host_before) - host_available))
            plan = qwen_moe_cache_plan(
                hparams, budget, n_ctx, kv_cache_type,
                mmproj_bytes=os.path.getsize(mmproj_path) if mmproj_path else 0,
                mtp_bytes=(
                    (os.path.getsize(mtp_path) if mtp_requested and mtp_path else 0)
                    + (os.path.getsize(dflash_path) if dflash_requested and dflash_path else 0)
                ),
                available_ram_gb=host_available + host_credit,
            )
            if plan:
                estimate.update(plan)
                estimate["fallback_n_gpu_layers"] = n_gpu_layers
                estimate["target_n_gpu_layers"] = total_layers
                estimate["offload_kqv"] = True
                logger.info("llama.cpp experts: mode=%s, cache=%.1f GiB, CPU expert layers=%s, batch=%s/%s",
                            plan["moe_mode"], plan["moe_cache_gb"], plan["n_cpu_moe"], plan["n_batch"], plan["n_ubatch"])
                return total_layers, estimate
        logger.info(f"Result: n_gpu_layers = {n_gpu_layers}")
        return n_gpu_layers, estimate

    @contextmanager
    def _cleanup_failed_model_load(self):
        try:
            yield
        except Exception:
            if self.llm is None:
                handler = self.chat_handler
                self.chat_handler = None
                self.text_chat_handler = None
                self.thinking_text_chat_handler = None
                if handler is not None:
                    try:
                        close_handler = getattr(handler, "close", None)
                        if callable(close_handler):
                            close_handler()
                        else:
                            handler._exit_stack.close()
                    except Exception:
                        logger.exception("Unable to release chat handler after llama.cpp model load failure")
            raise

    def load_model(
        self,
        model_name,
        chat_handler_name,
        n_gpu_layers=-1,
        n_ctx=8192,
        image_min_tokens=0,
        image_max_tokens=0,
        mmproj_name=None,
        vram_policy="extreme",
        kv_cache_type="f16",
        load_mtp=False,
        load_dflash=False,
        dflash_name=None,
    ):
        if not LLAMA_CPP_AVAILABLE:
            logger.error("llama-cpp-python is not correctly installed or CUDA libraries are missing.")
            return

        with self.lock, self._cleanup_failed_model_load():
            n_ctx = normalize_llama_cpp_n_ctx(n_ctx, default=8192)
            vram_policy = normalize_llama_cpp_vram_policy(vram_policy)
            cpu_only = vram_policy == "cpu"
            if cpu_only:
                n_gpu_layers = 0
            requested_kv_cache_type = normalize_llama_cpp_kv_cache_type(kv_cache_type)
            requested_mtp = bool(load_mtp)
            requested_dflash = bool(load_dflash)
            if requested_mtp and requested_dflash:
                raise ValueError(
                    "MTP and DFlash2 speculative decoding cannot be enabled together."
                )
            mtp_binding_supported = self._supports_mtp_speculative()
            mtp_attempt_allowed = requested_mtp and mtp_binding_supported
            mtp_failure = ""
            if requested_mtp and not mtp_binding_supported:
                mtp_failure = "llama-cpp-python does not expose SpecConfig/DRAFT_MTP through Llama(speculative=...)."
                logger.warning(
                    "llama.cpp MTP requested but unavailable in the installed binding; using standard decoding. "
                    "llama-cpp-python 0.3.48 or newer is required."
                )
            dflash_support_check = getattr(self, "_supports_dflash_speculative", None)
            dflash_binding_supported = (
                bool(dflash_support_check()) if callable(dflash_support_check) else False
            )
            dflash_attempt_allowed = requested_dflash and dflash_binding_supported
            dflash_failure = ""
            if requested_dflash and not dflash_binding_supported:
                dflash_failure = (
                    "llama-cpp-python does not expose SpecConfig/DRAFT_DFLASH2 "
                    "through Llama(speculative=...)."
                )
                logger.warning(
                    "llama.cpp DFlash2 requested but unavailable in the installed binding; "
                    "using standard decoding. llama-cpp-python 0.4.11 or newer is recommended."
                )
            kv_cache_quantization_supported = self._supports_kv_cache_quantization()
            effective_kv_cache_type = requested_kv_cache_type
            if requested_kv_cache_type != "f16" and not kv_cache_quantization_supported:
                effective_kv_cache_type = "f16"
                logger.warning(
                    "llama.cpp binding does not expose type_k/type_v; falling back from KV cache %s to FP16",
                    requested_kv_cache_type,
                )
            model_path = find_model_in_dirs(config.paths_LLM, model_name) or os.path.join(first_model_dir(config.paths_LLM), model_name)
            ple_path = (resolve_qwen4_ple_path(model_path)
                        if chat_handler_name in ("Qwen4", "Qwen4-Thinking") else None)
            model_shard_kwargs = {"model_shards": (ple_path,)} if ple_path else {}
            handler_class = self.get_chat_handler_class(chat_handler_name)
            mmproj_path = self._resolve_mmproj_path(model_path, mmproj_name=mmproj_name) if handler_class else None
            mtp_path = self._resolve_mtp_path(model_path) if requested_mtp else None
            dflash_path = (
                self._resolve_dflash_path(model_path, dflash_name=dflash_name)
                if requested_dflash else None
            )
            if mtp_attempt_allowed and not mtp_path:
                mtp_attempt_allowed, mtp_failure = embedded_mtp_availability(model_path)
                if not mtp_attempt_allowed:
                    logger.warning(
                        "llama.cpp MTP requested but no usable embedded draft weights were found; "
                        "using standard decoding: %s",
                        mtp_failure,
                    )
            if dflash_binding_supported and requested_dflash and not dflash_path:
                dflash_attempt_allowed = False
                dflash_failure = (
                    "No compatible external DFlash2 draft model was found. Put the "
                    "matching dflash-*.gguf beside the target model or select it in the model catalog."
                )
                logger.warning(
                    "llama.cpp DFlash2 requested but no compatible draft model was found; "
                    "using standard decoding: %s",
                    dflash_failure,
                )
            qwen_hybrid_vision = bool(mmproj_path) and is_qwen_hybrid_vision_handler(chat_handler_name)
            logger.info(
                "llama.cpp VLM runtime wiring: handler_name=%s handler_class=%s mmproj=%s vision_enabled=%s image_min_tokens=%s image_max_tokens=%s mtp_requested=%s dflash_requested=%s",
                chat_handler_name or "",
                getattr(handler_class, "__name__", "") if handler_class else "",
                mmproj_path or "",
                bool(handler_class and mmproj_path),
                int(image_min_tokens or 0),
                int(image_max_tokens or 0),
                requested_mtp,
                requested_dflash,
            )
            same_model_identity = (
                self.llm is not None
                and self.current_model_path == model_path
                and self.current_mmproj_path == mmproj_path
                and self.current_ple_path == ple_path
                and self.current_chat_handler_name == chat_handler_name
                and self.current_n_ctx == int(n_ctx)
                and self.current_image_min_tokens == int(image_min_tokens or 0)
                and self.current_image_max_tokens == int(image_max_tokens or 0)
                and self.current_mtp_requested == requested_mtp
                and self.current_mtp_path == mtp_path
                and getattr(self, "current_dflash_requested", False) == requested_dflash
                and getattr(self, "current_dflash_path", None) == dflash_path
            )
            same_loaded_model = (
                same_model_identity
                and self.current_vram_policy == vram_policy
                and self.current_requested_kv_cache_type == requested_kv_cache_type
            )

            if self.runtime_unhealthy:
                logger.warning(
                    "Previous llama.cpp slot/decode failure invalidated the runtime; forcing a full context rebuild."
                )
                self.free_model(clear_conversations=False)
                self.runtime_unhealthy = False
                same_model_identity = False
                same_loaded_model = False

            auto_n_gpu_layers = n_gpu_layers == -1
            auto_estimate = {}
            upward_auto_reload = False
            reload_reason = "model or runtime settings changed"
            if same_loaded_model:
                if not auto_n_gpu_layers:
                    if self.current_n_gpu_layers == n_gpu_layers:
                        return
                    reload_reason = "manual GPU layer count changed"
                else:
                    current_vram_snapshot = self._current_vram_snapshot()
                    current_free_vram_gb = current_vram_snapshot.get("free_vram_gb")
                    current_external_vram_gb = current_vram_snapshot.get("external_vram_gb")
                    self.current_external_vram_gb = current_external_vram_gb
                    self.current_external_process_count = current_vram_snapshot.get("external_process_count")
                    external_vram_delta_gb = None
                    external_process_delta = None
                    external_pressure = False
                    if (
                        current_external_vram_gb is not None
                        and self.current_post_load_external_vram_gb is not None
                    ):
                        external_vram_delta_gb = current_external_vram_gb - self.current_post_load_external_vram_gb
                        external_pressure = (
                            external_vram_delta_gb >= LLAMA_CPP_AUTO_RELOAD_EXTERNAL_PRESSURE_GB
                        )
                    if (
                        current_vram_snapshot.get("external_process_count") is not None
                        and self.current_post_load_external_process_count is not None
                    ):
                        external_process_delta = (
                            int(current_vram_snapshot["external_process_count"])
                            - int(self.current_post_load_external_process_count)
                        )
                        external_pressure = external_pressure or external_process_delta > 0
                    if external_pressure:
                        logger.warning(
                            "Detected external GPU memory pressure: external_used=%.2fGB, "
                            "baseline=%.2fGB, delta=%.2fGB, process_delta=%s, processes=%s",
                            current_external_vram_gb if current_external_vram_gb is not None else -1.0,
                            self.current_post_load_external_vram_gb
                            if self.current_post_load_external_vram_gb is not None else -1.0,
                            external_vram_delta_gb if external_vram_delta_gb is not None else -1.0,
                            external_process_delta,
                            current_vram_snapshot.get("external_process_count"),
                        )
                    current_score = self._gpu_layer_score(self.current_n_gpu_layers, self.current_total_layers)
                    current_cache = float(self.current_vram_estimate.get("moe_cache_gb", 0) or 0)
                    if current_free_vram_gb is not None:
                        external_pressure = external_pressure or current_free_vram_gb < float(
                            self.current_vram_estimate.get("moe_reserve_gb", self.current_vram_estimate.get("reserve_gb", 1.0))
                        )
                    try:
                        current_credit_gb = self._estimate_current_gpu_layer_credit_gb(model_path)
                        estimated_layers, auto_estimate = self._calculate_auto_n_gpu_layers(
                            model_path,
                            mmproj_path,
                            n_ctx,
                            loaded_model_credit_gb=current_credit_gb,
                            vram_policy=vram_policy,
                            kv_cache_type=effective_kv_cache_type,
                            mtp_path=mtp_path,
                            mtp_requested=mtp_attempt_allowed,
                            dflash_path=dflash_path,
                            dflash_requested=dflash_attempt_allowed,
                            **model_shard_kwargs,
                        )
                    except Exception as e:
                        logger.warning(
                            "llama.cpp VRAM calculation failed while checking the loaded model: %s",
                            e,
                        )
                        estimated_layers = self.current_n_gpu_layers or 0
                    target_score = self._gpu_layer_score(
                        estimated_layers,
                        auto_estimate.get("total_layers") or self.current_total_layers,
                    )
                    reload_threshold = self._auto_gpu_layer_reload_threshold(
                        auto_estimate.get("total_layers") or self.current_total_layers
                    )
                    logger.info(
                        "llama.cpp VLM auto offload check: current_gpu_layers=%s/%s, "
                        "target_gpu_layers=%s, free=%.2fGB, layer_threshold=%s",
                        self.current_n_gpu_layers,
                        self.current_total_layers,
                        estimated_layers,
                        current_free_vram_gb if current_free_vram_gb is not None else -1.0,
                        reload_threshold,
                    )
                    target_cache = float(auto_estimate.get("moe_cache_gb", 0) or 0)
                    current_mode = self.current_vram_estimate.get("moe_mode", "layers")
                    target_mode = auto_estimate.get("moe_mode", "layers")
                    free_gain = (
                        current_free_vram_gb - self.current_post_load_free_vram_gb
                        if current_free_vram_gb is not None and self.current_post_load_free_vram_gb is not None else 0
                    )
                    mode_retry_ready = not self.current_vram_estimate.get("moe_plan_limited") or free_gain >= 2
                    batch_up = auto_estimate.get("n_ubatch", 0) > self.current_vram_estimate.get("n_ubatch", 512)
                    batch_down = auto_estimate.get("n_ubatch", 512) < self.current_vram_estimate.get("n_ubatch", 512)
                    if current_mode != target_mode and (
                        external_pressure or target_mode in ("cache", "resident") and mode_retry_ready
                    ):
                        n_gpu_layers = estimated_layers
                        reload_reason = "automatic expert placement changed"
                    elif batch_down and external_pressure or batch_up and free_gain >= 2:
                        n_gpu_layers = estimated_layers
                        reload_reason = "automatic prefill batch budget changed"
                    elif current_cache:
                        cache_growth = target_cache - current_cache
                        cache_retry_ready = (
                            not self.current_vram_estimate.get("moe_cache_limited")
                            or current_free_vram_gb is not None
                            and self.current_post_load_free_vram_gb is not None
                            and current_free_vram_gb >= self.current_post_load_free_vram_gb + 2
                        )
                        if cache_growth >= 2 and cache_retry_ready:
                            n_gpu_layers = estimated_layers
                            reload_reason = "automatic expert cache budget improved"
                        elif external_pressure and cache_growth <= -0.5:
                            n_gpu_layers = estimated_layers
                            reload_reason = "expert cache budget reduced by GPU memory pressure"
                        else:
                            return
                    elif target_score > current_score:
                        layer_delta = target_score - current_score
                        if layer_delta < reload_threshold:
                            logger.debug(
                                "Skipping llama.cpp VLM auto reload: GPU layer improvement=%s, "
                                "threshold=%s, current=%s, target=%s",
                                layer_delta,
                                reload_threshold,
                                self.current_n_gpu_layers,
                                estimated_layers,
                            )
                            return
                        # A first retry must remain possible when generation finishes during loading.
                        # Only throttle a repeated upward reload that already hit allocation limits.
                        if (
                            self.current_vram_estimate.get("auto_reload_limited")
                            and current_free_vram_gb is not None
                            and self.current_post_load_free_vram_gb is not None
                            and current_free_vram_gb
                            < self.current_post_load_free_vram_gb + LLAMA_CPP_AUTO_RELOAD_RETRY_FREE_GAIN_GB
                        ):
                            logger.info(
                                "Skipping repeated llama.cpp VLM auto reload after allocation fallback: "
                                "current_gpu_layers=%s, target_gpu_layers=%s, free=%.2fGB, "
                                "retry_free=%.2fGB",
                                self.current_n_gpu_layers,
                                estimated_layers,
                                current_free_vram_gb,
                                self.current_post_load_free_vram_gb + LLAMA_CPP_AUTO_RELOAD_RETRY_FREE_GAIN_GB,
                            )
                            return
                        n_gpu_layers = estimated_layers
                        upward_auto_reload = True
                        auto_reload_layer_size_gb = float(self.current_gpu_layer_size_gb or 0.0)
                        reload_reason = "automatic GPU layer budget improved"
                        logger.info(
                            "Reloading llama.cpp VLM with higher GPU offload: current_n_gpu_layers=%s, target_n_gpu_layers=%s",
                            self.current_n_gpu_layers,
                            n_gpu_layers,
                        )
                    elif external_pressure and target_score < current_score:
                        n_gpu_layers = estimated_layers
                        reload_reason = "external GPU memory pressure increased"
                        logger.warning(
                            "Reloading llama.cpp VLM with lower GPU offload: "
                            "current_n_gpu_layers=%s, target_n_gpu_layers=%s, external_delta=%.2fGB",
                            self.current_n_gpu_layers,
                            n_gpu_layers,
                            external_vram_delta_gb if external_vram_delta_gb is not None else -1.0,
                        )
                    else:
                        return

            if cpu_only:
                self.free_model(clear_gpu_cache=False)
            else:
                self._prepare_gpu_memory_for_reload(reload_reason)

            if auto_n_gpu_layers:
                try:
                    n_gpu_layers, auto_estimate = self._calculate_auto_n_gpu_layers(
                        model_path,
                        mmproj_path,
                        n_ctx,
                        loaded_model_credit_gb=0.0,
                        vram_policy=vram_policy,
                        kv_cache_type=effective_kv_cache_type,
                        mtp_path=mtp_path,
                        mtp_requested=mtp_attempt_allowed,
                        dflash_path=dflash_path,
                        dflash_requested=dflash_attempt_allowed,
                        **model_shard_kwargs,
                    )
                except Exception as e:
                    total_layers = self._get_layer_count(model_path)
                    logger.error(
                        "llama.cpp VRAM calculation failed after releasing the previous model: %s. "
                        "Probing GPU layers through the staged loader instead of selecting CPU-only mode.",
                        e,
                    )
                    n_gpu_layers = total_layers
                    auto_estimate = {
                        "total_layers": total_layers,
                        "offload_kqv": False,
                        "kv_cache_type": effective_kv_cache_type,
                        "target_n_gpu_layers": total_layers,
                        "vram_calculation_failed": True,
                    }

            target_n_gpu_layers = n_gpu_layers
            if cpu_only:
                auto_estimate = {"offload_kqv": False, "target_n_gpu_layers": 0}
            auto_estimate.setdefault("n_batch", min(int(n_ctx), 512))
            auto_estimate.setdefault("n_ubatch", min(int(n_ctx), 512))
            auto_estimate.setdefault("swa_full", chat_handler_name == "Gemma4" and mtp_attempt_allowed)
            if chat_handler_name == "Gemma4":
                auto_estimate["swa_full"] = mtp_attempt_allowed
                if mmproj_path:
                    auto_estimate.update(n_batch=512, n_ubatch=512)
            auto_estimate["host_available_before_load_gb"] = available_host_memory_gb()

            logger.info(f"Loading Main LLM from: {model_path}")
            if mtp_attempt_allowed:
                logger.info(
                    "llama.cpp MTP speculative decoding requested: model=%s, draft_model=%s, draft_n_max=2, draft_p_min=0.0",
                    os.path.basename(model_path),
                    mtp_path or "(embedded)",
                )
            if dflash_attempt_allowed:
                logger.info(
                    "llama.cpp DFlash2 speculative decoding requested: model=%s, draft_model=%s, draft_n_max=15, draft_p_min=0.0",
                    os.path.basename(model_path),
                    dflash_path,
                )

            self._non_thinking_template_active = False
            self.thinking_text_chat_handler = None
            handler_uses_gpu = (
                not cpu_only
                and bool(n_gpu_layers or auto_estimate.get("offload_kqv", True))
                and chat_handler_name != "Muse-Glimmer"
            )
            self._prepare_chat_handler(
                handler_class,
                mmproj_path=mmproj_path,
                model_path=model_path,
                chat_handler_name=chat_handler_name,
                image_min_tokens=image_min_tokens,
                image_max_tokens=image_max_tokens,
                use_gpu=handler_uses_gpu,
            )

            total_layers = auto_estimate.get("total_layers") or self._get_layer_count(model_path)
            offload_kqv = False if cpu_only else bool(auto_estimate.get("offload_kqv", True))
            load_attempts = [
                (layer_count, offload_kqv, 0)
                for layer_count in llama_cpp_gpu_layer_attempts(
                    auto_estimate.get("fallback_n_gpu_layers", n_gpu_layers),
                    total_layers,
                    include_nearby=True,
                )
            ]
            if offload_kqv and (0, False, 0) not in load_attempts:
                load_attempts.append((0, False, 0))
            target_moe_cache = int(auto_estimate.get("moe_cache_size", 0) or 0)
            fallback_cache = int(auto_estimate.get("moe_fallback_cache_size", target_moe_cache) or 0)
            if fallback_cache:
                cache_attempts = [int(fallback_cache * ratio) for ratio in (1, .75, .5, .25)]
                load_attempts = [(total_layers, True, size) for size in cache_attempts if size >= 2 * 1024**3] + load_attempts
            if auto_estimate.get("moe_resident"):
                load_attempts.insert(0, (total_layers, True, 0))
            batch_attempts = llama_cpp_batch_attempts(auto_estimate["n_batch"], auto_estimate["n_ubatch"])
            if chat_handler_name == "Gemma4" and mmproj_path:
                batch_attempts = [(512, 512)]
            # Try smaller activations at the original placement first. Later
            # placement retries keep the small batch, bounding the attempt count.
            load_attempts = list(dict.fromkeys(
                (*placement, *batch)
                for index, placement in enumerate(load_attempts)
                for batch in (batch_attempts if index == 0 else batch_attempts[-1:])
            ))

            loaded_layers = None
            loaded_offload_kqv = None
            loaded_kv_cache_type = None
            loaded_mtp = False
            loaded_dflash = False
            loaded_moe_cache = 0
            oom_type = getattr(ldm_patched.modules.model_management, "OOM_EXCEPTION", None)
            quantization_fallback = False
            kv_cache_load_types = [effective_kv_cache_type]
            if effective_kv_cache_type != "f16":
                kv_cache_load_types.append("f16")
            rebuild_handler = False
            for kv_type_index, attempt_kv_cache_type in enumerate(kv_cache_load_types):
                _, kv_type_config = llama_cpp_kv_cache_type_config(attempt_kv_cache_type)
                for attempt_index, (attempt_layers, attempt_offload_kqv, attempt_moe_cache, attempt_batch, attempt_ubatch) in enumerate(load_attempts):
                    attempt_uses_gpu = not cpu_only and bool(attempt_layers or attempt_offload_kqv)
                    if rebuild_handler or attempt_uses_gpu != handler_uses_gpu:
                        # Leave the previous exception scope before collecting
                        # partially initialized native models and their handlers.
                        gc.collect()
                        if self.chat_handler is not None:
                            close_handler = getattr(self.chat_handler, "close", None)
                            if callable(close_handler):
                                close_handler()
                            else:
                                exit_stack = getattr(self.chat_handler, "_exit_stack", None)
                                if exit_stack is not None:
                                    exit_stack.close()
                        self._prepare_chat_handler(
                            handler_class, mmproj_path=mmproj_path, model_path=model_path,
                            chat_handler_name=chat_handler_name,
                            image_min_tokens=image_min_tokens, image_max_tokens=image_max_tokens,
                            use_gpu=attempt_uses_gpu,
                        )
                        handler_uses_gpu = attempt_uses_gpu
                        rebuild_handler = False
                    try:
                        attempt_loaded_mtp = False
                        attempt_loaded_dflash = False
                        llama_kwargs = {
                            "model_path": model_path,
                            "chat_handler": self.chat_handler,
                            "n_gpu_layers": attempt_layers,
                            "n_ctx": n_ctx,
                            "offload_kqv": attempt_offload_kqv,
                            "n_batch": attempt_batch, "n_ubatch": attempt_ubatch,
                            "verbose": False,
                        }
                        if ple_path:
                            llama_kwargs["model_shards"] = [ple_path]
                        if not attempt_uses_gpu:
                            llama_kwargs["op_offload"] = False
                        attempt_resident = bool(auto_estimate.get("moe_resident") and attempt_layers == total_layers and not attempt_moe_cache)
                        if attempt_resident:
                            llama_kwargs.update(n_gpu_layers=-1, n_cpu_moe=0, moe_cache_size=0,
                                                load_mode=0, lazy_mode=0, flash_attn_type=1)
                        if attempt_moe_cache:
                            # FP16 fallback must reserve its additional state before retrying.
                            if attempt_kv_cache_type != effective_kv_cache_type:
                                attempt_moe_cache = max(0, attempt_moe_cache - int(n_ctx / 8192 * .25 * 1024**3))
                            llama_kwargs.update(
                                n_gpu_layers=-1, n_cpu_moe=total_layers,
                                moe_cache_size=attempt_moe_cache,
                                load_mode=auto_estimate["load_mode"], lazy_mode=auto_estimate["lazy_mode"],
                                n_threads=min(12, max(1, os.cpu_count() or 1)),
                                n_threads_batch=min(12, max(1, os.cpu_count() or 1)),
                                flash_attn_type=1,
                            )
                        if chat_handler_name == "Gemma4":
                            # 0.4.3 cannot restore exact compact-SWA checkpoints
                            # after Gemma4 assistant rejection. Full SWA uses
                            # ordinary KV rollback and is budgeted above.
                            llama_kwargs["swa_full"] = auto_estimate["swa_full"]
                        if qwen_hybrid_vision:
                            llama_kwargs["ctx_checkpoints"] = QWEN_HYBRID_CTX_CHECKPOINTS
                        if attempt_kv_cache_type != "f16":
                            llama_kwargs.update({
                                "type_k": kv_type_config["type_k"],
                                "type_v": kv_type_config["type_v"],
                            })
                        if dflash_attempt_allowed:
                            dflash_kwargs = dict(llama_kwargs)
                            dflash_kwargs["speculative"] = SpecConfig(
                                spec_type=SpeculativeType.DRAFT_DFLASH2,
                                draft_n_max=15,
                                draft_p_min=0.0,
                                draft_model_path=dflash_path,
                                draft_n_gpu_layers="auto" if attempt_uses_gpu else 0,
                            )
                            try:
                                self.llm = Llama(**dflash_kwargs)
                                attempt_loaded_dflash = True
                            except Exception as dflash_error:
                                self.llm = None
                                dflash_attempt_allowed = False
                                dflash_failure = (
                                    str(dflash_error).strip()[:500]
                                    or type(dflash_error).__name__
                                )
                                logger.warning(
                                    "llama.cpp DFlash2 initialization failed (draft_model=%s); "
                                    "retrying this load with standard decoding: %s",
                                    dflash_path,
                                    dflash_failure,
                                )
                            if not attempt_loaded_dflash:
                                # Leave the exception scope before collecting its partially initialized Llama.
                                gc.collect()
                                if self.chat_handler is not None:
                                    close_handler = getattr(self.chat_handler, "close", None)
                                    if callable(close_handler):
                                        close_handler()
                                    else:
                                        exit_stack = getattr(self.chat_handler, "_exit_stack", None)
                                        if exit_stack is not None:
                                            exit_stack.close()
                                self._prepare_chat_handler(
                                    handler_class,
                                    mmproj_path=mmproj_path,
                                    model_path=model_path,
                                    chat_handler_name=chat_handler_name,
                                    image_min_tokens=image_min_tokens,
                                    image_max_tokens=image_max_tokens,
                                    use_gpu=attempt_uses_gpu,
                                )
                                llama_kwargs["chat_handler"] = self.chat_handler
                                dflash_kwargs.clear()
                                if not cpu_only:
                                    ldm_patched.modules.model_management.soft_empty_cache(True)
                                logger.info(
                                    "llama.cpp DFlash2 fallback cleanup completed; loading standard decoding "
                                    "with n_gpu_layers=%s, offload_kqv=%s, kv_cache_type=%s, n_ctx=%s",
                                    attempt_layers,
                                    attempt_offload_kqv,
                                    attempt_kv_cache_type,
                                    n_ctx,
                                )
                                self.llm = Llama(**llama_kwargs)
                        elif mtp_attempt_allowed:
                            mtp_kwargs = dict(llama_kwargs)
                            mtp_kwargs["speculative"] = SpecConfig(
                                spec_type=SpeculativeType.DRAFT_MTP,
                                draft_n_max=2,
                                draft_p_min=0.0,
                                draft_model_path=mtp_path,
                                draft_n_gpu_layers="auto" if attempt_uses_gpu else 0,
                            )
                            try:
                                self.llm = Llama(**mtp_kwargs)
                                attempt_loaded_mtp = True
                            except Exception as mtp_error:
                                self.llm = None
                                mtp_attempt_allowed = False
                                mtp_failure = str(mtp_error).strip()[:500] or type(mtp_error).__name__
                                logger.warning(
                                    "llama.cpp MTP initialization failed (draft_model=%s); "
                                    "retrying this load with standard decoding: %s",
                                    mtp_path or "(embedded)",
                                    mtp_failure,
                                )
                            if not attempt_loaded_mtp:
                                # Leave the exception scope before collecting its partially initialized Llama.
                                gc.collect()
                                if self.chat_handler is not None:
                                    close_handler = getattr(self.chat_handler, "close", None)
                                    if callable(close_handler):
                                        close_handler()
                                    else:
                                        exit_stack = getattr(self.chat_handler, "_exit_stack", None)
                                        if exit_stack is not None:
                                            exit_stack.close()
                                self._prepare_chat_handler(
                                    handler_class,
                                    mmproj_path=mmproj_path,
                                    model_path=model_path,
                                    chat_handler_name=chat_handler_name,
                                    image_min_tokens=image_min_tokens,
                                    image_max_tokens=image_max_tokens,
                                    use_gpu=attempt_uses_gpu,
                                )
                                llama_kwargs["chat_handler"] = self.chat_handler
                                mtp_kwargs.clear()
                                if not cpu_only:
                                    ldm_patched.modules.model_management.soft_empty_cache(True)
                                logger.info(
                                    "llama.cpp MTP fallback cleanup completed; loading standard decoding "
                                    "with n_gpu_layers=%s, offload_kqv=%s, kv_cache_type=%s, n_ctx=%s",
                                    attempt_layers,
                                    attempt_offload_kqv,
                                    attempt_kv_cache_type,
                                    n_ctx,
                                )
                                self.llm = Llama(**llama_kwargs)
                        else:
                            self.llm = Llama(**llama_kwargs)
                        self._configure_non_thinking_template(
                            self.llm,
                            chat_handler_name,
                            model_path,
                            mmproj_path,
                        )
                        self._configure_thinking_template(self.llm, chat_handler_name)
                        loaded_layers = attempt_layers
                        loaded_offload_kqv = attempt_offload_kqv
                        loaded_kv_cache_type = attempt_kv_cache_type
                        loaded_mtp = attempt_loaded_mtp
                        loaded_dflash = attempt_loaded_dflash
                        loaded_moe_cache = attempt_moe_cache
                        loaded_batch, loaded_ubatch = attempt_batch, attempt_ubatch
                        loaded_resident = attempt_resident
                        break
                    except Exception as e:
                        self.llm = None
                        memory_error = is_llama_cpp_memory_error(e, oom_type)
                        has_next_attempt = attempt_index + 1 < len(load_attempts)
                        if memory_error and has_next_attempt:
                            next_layers, next_offload_kqv, next_cache, next_batch, next_ubatch = load_attempts[attempt_index + 1]
                            logger.warning(
                                "llama.cpp memory allocation failed with n_gpu_layers=%s, offload_kqv=%s, kv_cache_type=%s, expert_cache=%.2f GiB; "
                                "retrying with n_gpu_layers=%s, offload_kqv=%s, expert_cache=%.2f GiB, batch=%s/%s",
                                attempt_layers,
                                attempt_offload_kqv,
                                attempt_kv_cache_type,
                                attempt_moe_cache / 1024**3,
                                next_layers,
                                next_offload_kqv,
                                next_cache / 1024**3,
                                next_batch, next_ubatch,
                            )
                            rebuild_handler = True
                            gc.collect()
                            if not cpu_only:
                                ldm_patched.modules.model_management.soft_empty_cache(True)
                            continue
                        if attempt_kv_cache_type != "f16" and kv_type_index + 1 < len(kv_cache_load_types):
                            logger.warning(
                                "llama.cpp rejected KV cache type %s (%s); retrying with FP16 KV cache",
                                attempt_kv_cache_type,
                                type(e).__name__,
                            )
                            quantization_fallback = True
                            rebuild_handler = True
                            gc.collect()
                            if not cpu_only:
                                ldm_patched.modules.model_management.soft_empty_cache(True)
                            break
                        raise
                if self.llm is not None:
                    break

            if self.llm is None or loaded_kv_cache_type is None:
                raise RuntimeError("llama.cpp failed to load the selected VLM")

            if loaded_mtp:
                logger.info(
                    "llama.cpp MTP speculative decoding enabled: model=%s, draft_model=%s, draft_n_max=2, draft_p_min=0.0",
                    os.path.basename(model_path),
                    mtp_path or "(embedded)",
                )
            if loaded_dflash:
                logger.info(
                    "llama.cpp DFlash2 speculative decoding enabled: model=%s, draft_model=%s, draft_n_max=15, draft_p_min=0.0",
                    os.path.basename(model_path),
                    dflash_path,
                )

            logger.info(
                "llama.cpp load result: target_gpu_layers=%s, loaded_gpu_layers=%s/%s, cpu_layers=%s, "
                "offload_kqv=%s, kv_cache_type=%s, ctx_checkpoints=%s, mtp_requested=%s, "
                "mtp_active=%s, mtp_supported=%s, mtp_failure=%s, dflash_requested=%s, "
                "dflash_active=%s, dflash_supported=%s, dflash_failure=%s",
                target_n_gpu_layers,
                loaded_layers,
                total_layers,
                max(0, total_layers - int(loaded_layers or 0)),
                loaded_offload_kqv,
                loaded_kv_cache_type,
                QWEN_HYBRID_CTX_CHECKPOINTS if qwen_hybrid_vision else "default",
                requested_mtp,
                loaded_mtp,
                bool(mtp_binding_supported and (not requested_mtp or loaded_mtp)),
                mtp_failure or "none",
                requested_dflash,
                bool(loaded_dflash),
                bool(dflash_binding_supported and (not requested_dflash or loaded_dflash)),
                dflash_failure or "none",
            )
            if auto_n_gpu_layers and int(loaded_layers or 0) == 0 and int(target_n_gpu_layers or 0) > 0:
                logger.warning(
                    "llama.cpp auto offload ended at 0/%s GPU layers after staged allocation attempts; "
                    "CPU fallback is active because GPU allocation attempts failed (target=%s)",
                    total_layers,
                    target_n_gpu_layers,
                )

            if loaded_kv_cache_type != effective_kv_cache_type or loaded_ubatch != auto_estimate["n_ubatch"]:
                quantization_fallback = loaded_kv_cache_type != effective_kv_cache_type
                try:
                    hparams = self._get_gguf_hparams(model_path)
                    fallback_kv_cache_gb, fallback_from_metadata = estimate_llama_cpp_kv_cache_gb(
                        n_ctx,
                        total_layers,
                        hparams.get("embedding_length"),
                        hparams.get("head_count"),
                        hparams.get("head_count_kv") or hparams.get("head_count"),
                        kv_cache_type=loaded_kv_cache_type,
                        gemma4_hparams=hparams if hparams.get("architecture") == "gemma4" else None,
                        n_ubatch=loaded_ubatch,
                        swa_full=auto_estimate.get("swa_full", False),
                    )
                    auto_estimate["kv_cache_gb"] = fallback_kv_cache_gb
                    auto_estimate["kv_cache_from_metadata"] = fallback_from_metadata
                    auto_estimate["kv_cache_type"] = loaded_kv_cache_type
                    _, fallback_type_config = llama_cpp_kv_cache_type_config(loaded_kv_cache_type)
                    auto_estimate["kv_cache_type_bytes_per_element"] = fallback_type_config["bytes_per_element"]
                    auto_estimate["kv_cache_type_savings_ratio"] = max(
                        0.0,
                        1.0 - float(fallback_type_config["bytes_per_element"]) / 2.0,
                    )
                except Exception:
                    pass

            self.current_model_path = model_path
            self.current_mmproj_path = mmproj_path
            self.current_ple_path = ple_path
            self.current_chat_handler_name = chat_handler_name
            self.current_n_ctx = int(n_ctx)
            self.current_image_min_tokens = int(image_min_tokens or 0)
            self.current_image_max_tokens = int(image_max_tokens or 0)
            self.current_vram_policy = vram_policy
            self.current_kv_cache_type = loaded_kv_cache_type
            self.current_requested_kv_cache_type = requested_kv_cache_type
            self.current_kv_cache_type_supported = kv_cache_quantization_supported
            self.current_mtp_requested = requested_mtp
            self.current_mtp_enabled = bool(loaded_mtp)
            self.current_mtp_supported = bool(
                mtp_binding_supported and (not requested_mtp or loaded_mtp)
            )
            self.current_mtp_failure = mtp_failure
            self.current_mtp_path = mtp_path
            self.current_dflash_requested = requested_dflash
            self.current_dflash_enabled = bool(loaded_dflash)
            self.current_dflash_supported = bool(
                dflash_binding_supported and (not requested_dflash or loaded_dflash)
            )
            self.current_dflash_failure = dflash_failure
            self.current_dflash_path = dflash_path
            self.current_ctx_checkpoints = (
                QWEN_HYBRID_CTX_CHECKPOINTS if qwen_hybrid_vision else None
            )
            self.current_target_n_gpu_layers = target_n_gpu_layers
            self.current_n_gpu_layers = loaded_layers
            self.current_total_layers = total_layers
            self.current_gpu_layer_size_gb = auto_estimate.get("layer_size_gb")
            self.current_kv_cache_gb = auto_estimate.get("kv_cache_gb")
            self.current_mmproj_size_gb = auto_estimate.get("mmproj_size_gb")
            self.current_offload_kqv = loaded_offload_kqv
            post_load_vram_snapshot = {} if cpu_only else self._current_vram_snapshot()
            self.current_post_load_free_vram_gb = post_load_vram_snapshot.get("free_vram_gb")
            self.current_post_load_external_vram_gb = post_load_vram_snapshot.get("external_vram_gb")
            self.current_post_load_external_process_count = post_load_vram_snapshot.get("external_process_count")
            self.current_external_vram_gb = post_load_vram_snapshot.get("external_vram_gb")
            self.current_external_process_count = post_load_vram_snapshot.get("external_process_count")
            self.current_vram_estimate = dict(auto_estimate)
            self.current_vram_estimate.update(
                moe_mode="resident" if loaded_resident else "cache" if loaded_moe_cache else "layers",
                moe_resident=loaded_resident,
                moe_expert_gpu_gb=auto_estimate.get("moe_expert_gpu_gb", 0) if loaded_resident else 0,
                moe_plan_limited=bool(auto_estimate.get("moe_resident") and not loaded_resident or target_moe_cache and loaded_moe_cache < target_moe_cache),
                moe_cache_active=bool(loaded_moe_cache),
                moe_cache_gb=loaded_moe_cache / 1024**3,
                moe_cache_size=loaded_moe_cache,
                moe_cache_limited=bool(target_moe_cache and loaded_moe_cache < target_moe_cache),
                n_cpu_moe=total_layers if loaded_moe_cache else 0,
                n_batch=loaded_batch, n_ubatch=loaded_ubatch,
                batch_limited=loaded_ubatch < auto_estimate["n_ubatch"],
            )
            before_free = auto_estimate.get("free_vram_gb")
            if before_free is not None and self.current_post_load_free_vram_gb is not None:
                observed = float(before_free) - self.current_post_load_free_vram_gb
                if observed > 0:
                    self.current_vram_estimate["observed_allocation_gb"] = observed
            free_gain_during_reload_gb = 0.0
            if (
                upward_auto_reload
                and current_free_vram_gb is not None
                and self.current_post_load_free_vram_gb is not None
            ):
                # Discount the layer redistribution when checking for memory released by other work.
                free_gain_during_reload_gb = (
                    self.current_post_load_free_vram_gb - current_free_vram_gb
                    + (self._gpu_layer_score(loaded_layers, total_layers) - current_score)
                    * auto_reload_layer_size_gb
                )
            self.current_vram_estimate["auto_reload_limited"] = bool(
                upward_auto_reload
                and self._gpu_layer_score(loaded_layers, total_layers)
                < self._gpu_layer_score(target_n_gpu_layers, total_layers)
                and free_gain_during_reload_gb < LLAMA_CPP_AUTO_RELOAD_RETRY_FREE_GAIN_GB
            )
            self.current_vram_estimate["target_n_gpu_layers"] = target_n_gpu_layers
            self.current_vram_estimate["loaded_n_gpu_layers"] = loaded_layers
            self.current_vram_estimate["loaded_offload_kqv"] = loaded_offload_kqv
            self.current_vram_estimate["requested_kv_cache_type"] = requested_kv_cache_type
            self.current_vram_estimate["loaded_kv_cache_type"] = loaded_kv_cache_type
            self.current_vram_estimate["kv_cache_quantization_supported"] = kv_cache_quantization_supported
            self.current_vram_estimate["kv_cache_quantization_fallback"] = quantization_fallback
            self.current_vram_estimate["mtp_requested"] = requested_mtp
            self.current_vram_estimate["mtp_active"] = bool(loaded_mtp)
            self.current_vram_estimate["mtp_supported"] = self.current_mtp_supported
            self.current_vram_estimate["mtp_failure"] = mtp_failure
            self.current_vram_estimate["dflash_requested"] = requested_dflash
            self.current_vram_estimate["dflash_active"] = bool(loaded_dflash)
            self.current_vram_estimate["dflash_supported"] = self.current_dflash_supported
            self.current_vram_estimate["dflash_failure"] = dflash_failure
            self.runtime_unhealthy = False
            if not cpu_only:
                ldm_patched.modules.model_management.print_memory_info("after load llama.cpp model")

    def _runtime_context_summary(self, messages=None, max_tokens=None):
        llm = self.llm
        n_ctx = None
        if llm is not None:
            try:
                n_ctx_method = getattr(llm, "n_ctx", None)
                n_ctx = int(n_ctx_method()) if callable(n_ctx_method) else None
            except (TypeError, ValueError, AttributeError):
                n_ctx = None
        return {
            "model": os.path.basename(self.current_model_path or ""),
            "handler": self.current_chat_handler_name or "",
            "mmproj": os.path.basename(self.current_mmproj_path or ""),
            "n_ctx": n_ctx,
            "n_tokens": int(getattr(llm, "n_tokens", 0) or 0) if llm is not None else 0,
            "n_batch": int(getattr(llm, "n_batch", 0) or 0) if llm is not None else 0,
            "ctx_checkpoints": (
                int(getattr(llm, "ctx_checkpoints", self.current_ctx_checkpoints) or 0)
                if llm is not None and (
                    getattr(llm, "ctx_checkpoints", None) is not None
                    or self.current_ctx_checkpoints is not None
                )
                else None
            ),
            "max_tokens": int(max_tokens or 0),
            "prompt_chars": self._messages_text_length(messages) if messages else 0,
            "media": self._message_media_summary(messages or []),
            "vision_enabled": self._vision_runtime_enabled(),
            "mtp_requested": self.current_mtp_requested,
            "mtp_active": self.current_mtp_enabled,
            "mtp_supported": self.current_mtp_supported,
            "mtp_failure": self.current_mtp_failure,
            "dflash_requested": self.current_dflash_requested,
            "dflash_active": self.current_dflash_enabled,
            "dflash_supported": self.current_dflash_supported,
            "dflash_failure": self.current_dflash_failure,
        }

    def _invalidate_runtime_after_slot_error(self, operation, error, context):
        self.runtime_unhealthy = True
        logger.warning(
            "llama.cpp %s hit a slot/decode failure; the current context will be rebuilt before the next request. "
            "context=%s error=%s",
            operation,
            context,
            error,
        )
        self.free_model(clear_conversations=False)
        self.runtime_unhealthy = True

    def free_model(self, clear_conversations=False, clear_gpu_cache=None):
        with self.lock:
            if clear_gpu_cache is None:
                clear_gpu_cache = self.current_vram_policy != "cpu" or bool(self.current_n_gpu_layers)
            if self.llm:
                self.llm.close()
                self.llm = None
            if self.chat_handler:
                try:
                    self.chat_handler._exit_stack.close()
                except:
                    pass
            self.chat_handler = None
            self.text_chat_handler = None
            self.thinking_text_chat_handler = None
            self.current_model_path = None
            self.current_mmproj_path = None
            self.current_ple_path = None
            self.current_chat_handler_name = None
            self.current_n_ctx = None
            self.current_image_min_tokens = None
            self.current_image_max_tokens = None
            self.current_kv_cache_type = "f16"
            self.current_requested_kv_cache_type = "f16"
            self.current_kv_cache_type_supported = None
            self.current_mtp_requested = False
            self.current_mtp_enabled = False
            self.current_mtp_supported = None
            self.current_mtp_failure = ""
            self.current_mtp_path = None
            self.current_dflash_requested = False
            self.current_dflash_enabled = False
            self.current_dflash_supported = None
            self.current_dflash_failure = ""
            self.current_dflash_path = None
            self.current_ctx_checkpoints = None
            self.current_n_gpu_layers = None
            self.current_total_layers = None
            self.current_target_n_gpu_layers = None
            self.current_gpu_layer_size_gb = None
            self.current_kv_cache_gb = None
            self.current_mmproj_size_gb = None
            self.current_offload_kqv = None
            self.current_post_load_free_vram_gb = None
            self.current_post_load_external_vram_gb = None
            self.current_post_load_external_process_count = None
            self.current_external_vram_gb = None
            self.current_external_process_count = None
            self.current_vram_estimate = {}
            self.last_completion_stats = {}
            self._non_thinking_template_active = False
            self.runtime_unhealthy = False
            if clear_conversations:
                self.clear_conversation()
            gc.collect()
            if clear_gpu_cache and torch.cuda.is_available():
                torch.cuda.empty_cache()

    def get_runtime_status(
        self, vram_policy=None, kv_cache_type=None, n_ctx=None, load_mtp=None,
        load_dflash=None,
    ):
        acquired = self.lock.acquire(blocking=False)
        try:
            return self._runtime_status_snapshot(
                vram_policy, kv_cache_type, n_ctx, load_mtp, load_dflash,
            )
        finally:
            if acquired:
                self.lock.release()

    def _runtime_status_snapshot(
        self, vram_policy=None, kv_cache_type=None, n_ctx=None, load_mtp=None,
        load_dflash=None,
    ):
        requested_policy = normalize_llama_cpp_vram_policy(vram_policy or self.current_vram_policy)
        requested_kv_cache_type = normalize_llama_cpp_kv_cache_type(
            kv_cache_type or self.current_requested_kv_cache_type
        )
        requested_n_ctx = normalize_llama_cpp_n_ctx(
            n_ctx,
            default=self.current_n_ctx or 8192,
        )
        requested_mtp = self.current_mtp_requested if load_mtp is None else bool(load_mtp)
        mtp_binding_supported = self._supports_mtp_speculative()
        requested_dflash = (
            self.current_dflash_requested
            if load_dflash is None else bool(load_dflash)
        )
        dflash_support_check = getattr(self, "_supports_dflash_speculative", None)
        dflash_binding_supported = (
            bool(dflash_support_check()) if callable(dflash_support_check) else False
        )
        memory_management = ldm_patched.modules.model_management
        gpu_total_gb = 0.0
        gpu_free_gb = 0.0
        try:
            gpu_total_gb = max(0.0, float(memory_management.get_total_memory()) / (1024 ** 3))
            gpu_free_gb = max(0.0, float(memory_management.get_free_memory()) / (1024 ** 3))
        except Exception:
            pass

        total_layers = max(0, int(self.current_total_layers or 0))
        gpu_layers = self.current_n_gpu_layers
        if gpu_layers == -1:
            gpu_layers = total_layers
        elif gpu_layers is None:
            gpu_layers = 0
        gpu_layers = max(0, min(total_layers, int(gpu_layers)))
        loaded = self.llm is not None
        loaded_policy = normalize_llama_cpp_vram_policy(self.current_vram_policy)
        estimate = dict(self.current_vram_estimate or {})
        external_vram_delta_gb = None
        external_process_delta = None
        if (
            self.current_external_vram_gb is not None
            and self.current_post_load_external_vram_gb is not None
        ):
            external_vram_delta_gb = self.current_external_vram_gb - self.current_post_load_external_vram_gb
        if (
            self.current_external_process_count is not None
            and self.current_post_load_external_process_count is not None
        ):
            external_process_delta = (
                int(self.current_external_process_count)
                - int(self.current_post_load_external_process_count)
            )
        return {
            "loaded": loaded,
            "state": "ready" if loaded else "not_loaded",
            "policy": loaded_policy if loaded else requested_policy,
            "requested_policy": requested_policy,
            "policy_pending": bool(loaded and loaded_policy != requested_policy),
            "kv_cache_type": self.current_kv_cache_type if loaded else requested_kv_cache_type,
            "requested_kv_cache_type": requested_kv_cache_type,
            "kv_cache_type_pending": bool(
                loaded and self.current_requested_kv_cache_type != requested_kv_cache_type
            ),
            "kv_cache_quantization_supported": self.current_kv_cache_type_supported,
            "kv_cache_quantized": bool(loaded and self.current_kv_cache_type != "f16"),
            "kv_cache_quantization_fallback": bool(
                loaded and estimate.get("kv_cache_quantization_fallback")
            ),
            "n_ctx": int(self.current_n_ctx or requested_n_ctx) if loaded else requested_n_ctx,
            "requested_n_ctx": requested_n_ctx,
            "n_ctx_pending": bool(loaded and int(self.current_n_ctx or 0) != requested_n_ctx),
            "mtp_requested": requested_mtp,
            "mtp_active": bool(loaded and self.current_mtp_enabled),
            "mtp_supported": (
                self.current_mtp_supported
                if loaded and self.current_mtp_supported is not None
                else mtp_binding_supported
            ),
            "mtp_pending": bool(loaded and self.current_mtp_requested != requested_mtp),
            "mtp_failure": self.current_mtp_failure if loaded else "",
            "dflash_requested": requested_dflash,
            "dflash_active": bool(loaded and self.current_dflash_enabled),
            "dflash_supported": (
                self.current_dflash_supported
                if loaded and self.current_dflash_supported is not None
                else dflash_binding_supported
            ),
            "dflash_pending": bool(
                loaded and self.current_dflash_requested != requested_dflash
            ),
            "dflash_failure": self.current_dflash_failure if loaded else "",
            "dflash_available": bool(
                self.current_dflash_path
                or (loaded and self.current_dflash_enabled)
            ),
            "model": os.path.basename(self.current_model_path or ""),
            "model_path": self.current_model_path or "",
            "gpu_layers": gpu_layers if loaded else 0,
            "total_layers": total_layers if loaded else 0,
            "cpu_layers": max(0, total_layers - gpu_layers) if loaded else 0,
            "moe_cache_active": bool(loaded and estimate.get("moe_cache_active")),
            "moe_mode": estimate.get("moe_mode", "layers") if loaded else None,
            "moe_resident": bool(loaded and estimate.get("moe_resident")),
            "moe_cache_gb": estimate.get("moe_cache_gb", 0) if loaded else 0,
            "cpu_expert_layers": estimate.get("n_cpu_moe", 0) if loaded else 0,
            "n_batch": int(getattr(self.llm, "n_batch", 0) or 0) if loaded else 0,
            "n_ubatch": int(getattr(getattr(self.llm, "context_params", None), "n_ubatch", 0) or 0) if loaded else 0,
            "swa_full": bool(getattr(getattr(self.llm, "context_params", None), "swa_full", False)) if loaded else False,
            "target_gpu_layers": int(self.current_target_n_gpu_layers or 0) if loaded else 0,
            "offload_kqv": bool(self.current_offload_kqv) if loaded else False,
            "gpu_used_gb": max(0.0, gpu_total_gb - gpu_free_gb),
            "gpu_free_gb": gpu_free_gb,
            "gpu_total_gb": gpu_total_gb,
            "gpu_budget_gb": estimate.get("gpu_budget_gb"),
            "layer_budget_gb": estimate.get("layer_budget_gb"),
            "kv_cache_gb": estimate.get("kv_cache_gb"),
            "kv_cache_savings_ratio": estimate.get("kv_cache_type_savings_ratio"),
            "external_gpu_used_gb": self.current_external_vram_gb if loaded else None,
            "external_gpu_baseline_gb": self.current_post_load_external_vram_gb if loaded else None,
            "external_gpu_delta_gb": external_vram_delta_gb if loaded else None,
            "external_gpu_process_count": self.current_external_process_count if loaded else None,
            "external_gpu_process_delta": external_process_delta if loaded else None,
        }

    def clear_conversation(self, conversation_id=None):
        with self.lock:
            if conversation_id is None:
                self.conversation_messages.clear()
                self.conversation_system_prompts.clear()
                return
            key = str(conversation_id)
            self.conversation_messages.pop(key, None)
            self.conversation_system_prompts.pop(key, None)

    def reset_runtime_context(self):
        with self.lock:
            try:
                if hasattr(self.llm, "n_tokens"):
                    self.llm.n_tokens = 0
                ctx = getattr(self.llm, "_ctx", None)
                if ctx is not None and hasattr(ctx, "memory_clear"):
                    ctx.memory_clear(True)
                if getattr(self.llm, "is_hybrid", False) and getattr(self.llm, "_hybrid_cache_mgr", None) is not None:
                    self.llm._hybrid_cache_mgr.clear()
            except Exception:
                pass

    def _clear_cancelled_completion(self):
        self.last_completion_stats = {}
        reset = getattr(self.llm, "reset", None)
        if callable(reset):
            reset()
        else:
            self.reset_runtime_context()

    def _default_system_prompt(self):
        return "You are a helpful visual assistant. Answer directly and use the conversation context when it is relevant."

    def _vision_runtime_enabled(self):
        return bool(self.chat_handler is not None and self.current_mmproj_path)

    def _message_media_summary(self, messages):
        image_url_lengths = []
        text_parts = 0
        for message in messages if isinstance(messages, list) else []:
            content = message.get("content") if isinstance(message, dict) else None
            items = content if isinstance(content, list) else [content]
            for item in items:
                if isinstance(item, dict) and item.get("type") == "image_url":
                    image_url = item.get("image_url")
                    url = image_url.get("url") if isinstance(image_url, dict) else image_url
                    image_url_lengths.append(len(str(url or "")))
                elif isinstance(item, dict) and item.get("type") == "text":
                    text_parts += 1
                elif isinstance(item, str) and item:
                    text_parts += 1
        return {
            "messages": len(messages) if isinstance(messages, list) else 0,
            "image_url_count": len(image_url_lengths),
            "image_url_lengths": image_url_lengths,
            "text_parts": text_parts,
        }

    def _image_to_base64(self, image):
        import io
        import base64
        if image is None:
            return None
        if isinstance(image, np.ndarray):
            img = Image.fromarray(image)
        elif isinstance(image, Image.Image):
            img = image
        else:
            return None
        if img.mode != 'RGB':
            img = img.convert('RGB')
        img = self._resize_image_for_llamacpp(img)
        buffered = io.BytesIO()
        img.save(buffered, format="JPEG", quality=85)
        return base64.b64encode(buffered.getvalue()).decode('utf-8')

    def _resize_image_for_llamacpp(self, img):
        try:
            max_side = 512 if self.current_chat_handler_name in ("Qwen3-VL", "Qwen3-VL-Thinking") else 1024
            max_pixels = max_side * max_side
            w, h = img.size
            scale = min(1.0, max_side / max(1, w, h), (max_pixels / max(1, w * h)) ** 0.5)
            if scale >= 0.999:
                return img
            next_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
            return img.resize(next_size, Image.Resampling.LANCZOS)
        except Exception:
            return img

    def _build_user_message(self, image, prompt):
        if image is None:
            return {"role": "user", "content": prompt}

        user_content = []
        source_images = image if isinstance(image, (list, tuple)) else [image]
        images = []
        for source in source_images:
            if isinstance(source, np.ndarray):
                try:
                    source = Image.fromarray(source)
                except Exception:
                    continue
            if isinstance(source, Image.Image):
                images.append(source)

        merged_image_count = 0
        if should_merge_qwen_hybrid_images(self.current_chat_handler_name, len(images)):
            contact_sheet = build_numbered_contact_sheet(images, max_side=1024)
            if contact_sheet is not None:
                merged_image_count = len(images)
                images = [contact_sheet]
                prompt = (
                    f"Visual input note: the numbered contact sheet contains {merged_image_count} "
                    "separate reference images in left-to-right, top-to-bottom order. "
                    "Treat each numbered tile as an independent input image.\n\n"
                    f"{prompt}"
                )
                logger.warning(
                    "Qwen hybrid multi-image compatibility mode: merged %s images into one numbered "
                    "contact sheet before MTMD evaluation",
                    merged_image_count,
                )
        converted_lengths = []
        for img in images:
            base64_image = self._image_to_base64(img)
            if base64_image:
                converted_lengths.append(len(base64_image))
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
                })
        user_content.append({"type": "text", "text": prompt})
        logger.info(
            "LlamaCpp image payload: input_type=%s input_images=%s payload_images=%s "
            "converted_images=%s merged_images=%s base64_lengths=%s",
            type(image).__name__,
            len(source_images),
            len(images),
            len(converted_lengths),
            merged_image_count,
            converted_lengths,
        )
        return {"role": "user", "content": user_content}

    def _sanitize_messages(self, messages):
        placeholder = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAACXBIWXMAAAsTAAALEwEAmpwYAAAADElEQVQImWP4//8/AAX+Av5Y8msOAAAAAElFTkSuQmCC"
        clean_messages = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            clean_msg = {"role": msg.get("role", "user")}
            content = msg.get("content", "")
            if isinstance(content, list):
                clean_content = []
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "image_url":
                        clean_content.append({"type": "image_url", "image_url": {"url": placeholder}})
                    elif isinstance(item, dict):
                        clean_content.append(dict(item))
                    else:
                        clean_content.append(item)
                clean_msg["content"] = clean_content
            else:
                clean_msg["content"] = content
            clean_messages.append(clean_msg)
        return clean_messages

    def _message_text_length(self, value):
        if value is None:
            return 0
        if isinstance(value, str):
            return len(value)
        if isinstance(value, dict):
            return sum(self._message_text_length(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return sum(self._message_text_length(item) for item in value)
        return len(str(value))

    def _messages_text_length(self, messages):
        return sum(self._message_text_length(message.get("content")) for message in messages if isinstance(message, dict))

    def _trim_history(self, messages, max_history):
        if max_history is None or int(max_history) <= 0:
            return messages
        limit = max(2, int(max_history) * 2)
        system_messages = [m for m in messages[:1] if m.get("role") == "system"]
        rest = messages[1:] if system_messages else messages
        if len(rest) > limit:
            rest = rest[-limit:]
        return system_messages + rest

    def _clear_hybrid_cache_if_needed(self):
        if self.current_chat_handler_name not in (
            "Qwen3-VL", "Qwen3-VL-Thinking",
            "Qwen3.5", "Qwen3.5-Thinking",
            "Qwen3.6", "Qwen3.6-Thinking",
            "Qwen3.8", "Qwen3.8-Thinking",
        ):
            return
        try:
            if hasattr(self.llm, "n_tokens"):
                self.llm.n_tokens = 0
            ctx = getattr(self.llm, "_ctx", None)
            if ctx is not None and hasattr(ctx, "memory_clear"):
                ctx.memory_clear(True)
            if getattr(self.llm, "is_hybrid", False) and getattr(self.llm, "_hybrid_cache_mgr", None) is not None:
                self.llm._hybrid_cache_mgr.clear()
        except Exception:
            pass

    def _thinking_mode_enabled(self, enable_thinking):
        if enable_thinking is not None:
            return bool(enable_thinking)
        handler_name = str(self.current_chat_handler_name or "").lower()
        model_name = os.path.basename(str(self.current_model_path or "")).lower()
        return "thinking" in handler_name or "thinking" in model_name

    def _chat_handler_controls_thinking(self):
        handler = self.chat_handler
        if handler is None:
            return False
        if hasattr(handler, "enable_thinking") or hasattr(handler, "force_reasoning"):
            return True
        template_args = getattr(handler, "extra_template_arguments", None)
        return isinstance(template_args, dict) and any(
            key in template_args for key in ("enable_thinking", "force_reasoning")
        )

    @contextmanager
    def _request_thinking_mode(self, enable_thinking):
        handler = self.chat_handler
        if handler is None:
            yield
            return

        enabled = bool(enable_thinking)
        previous_attributes = {}
        for name in ("enable_thinking", "force_reasoning"):
            if hasattr(handler, name):
                previous_attributes[name] = getattr(handler, name)
                setattr(handler, name, enabled)

        template_args = getattr(handler, "extra_template_arguments", None)
        previous_template_args = {}
        if isinstance(template_args, dict):
            for name in ("enable_thinking", "force_reasoning"):
                if name in template_args or name in previous_attributes:
                    previous_template_args[name] = (name in template_args, template_args.get(name))
                    template_args[name] = enabled
            if (enabled and self.current_chat_handler_name in ("Qwen4", "Qwen4-Thinking")
                    and expansion_level() in QWEN4_EFFORTS):
                previous_template_args["reasoning_effort"] = (
                    "reasoning_effort" in template_args, template_args.get("reasoning_effort"))
                template_args["reasoning_effort"] = expansion_level()

        try:
            yield
        finally:
            for name, value in previous_attributes.items():
                setattr(handler, name, value)
            if isinstance(template_args, dict):
                for name, (was_present, value) in previous_template_args.items():
                    if was_present:
                        template_args[name] = value
                    else:
                        template_args.pop(name, None)

    def _text_handler_for_request(self, messages, enable_thinking):
        return select_request_text_handler(
            messages,
            enable_thinking=enable_thinking,
            text_handler=self.text_chat_handler,
            thinking_handler=self.thinking_text_chat_handler,
        )

    def _with_non_thinking_guard(self, system_msg, enable_thinking=None):
        if self._thinking_mode_enabled(enable_thinking):
            return system_msg
        handler_name = str(self.current_chat_handler_name or "")
        model_name = os.path.basename(str(self.current_model_path or ""))
        if not any(name in handler_name for name in ("Qwen", "MiniCPM", "GLM", "Gemma")) and not any(
            name in model_name.lower()
            for name in ("qwen", "minicpm", "glm", "gemma")
        ):
            return system_msg
        guard = (
            "Do not output thinking, reasoning traces, chain-of-thought, analysis notes, "
            "'Thinking Process' sections, <think> blocks, or thought channels. Return only the final requested result."
        )
        system_msg = str(system_msg or "").strip()
        if guard in system_msg:
            return system_msg
        return (system_msg + "\n" + guard).strip() if system_msg else guard

    def _qwen38_non_thinking_kwargs(self, enable_thinking=None, template_controlled=False):
        if self._thinking_mode_enabled(enable_thinking):
            return {}
        handler_name = str(self.current_chat_handler_name or "")
        model_path = str(self.current_model_path or "").lower()
        if handler_name in ("Qwen3.8", "Qwen3.8-Thinking") or "qwen3.8" in model_path or "qwen38" in model_path:
            if template_controlled:
                return {}
            return {
                "reasoning_budget": 0,
                "reasoning_start_in_prompt": True,
            }
        return {}

    def _create_request_chat_completion(self, messages, enable_thinking=None, **kwargs):
        thinking_enabled = self._thinking_mode_enabled(enable_thinking)
        has_media = messages_have_media(messages)
        text_handler = self._text_handler_for_request(messages, thinking_enabled)
        template_controlled = bool(text_handler) or (
            has_media and self._chat_handler_controls_thinking()
        )
        if has_media:
            text_route = "multimodal_handler"
        elif text_handler is not None and text_handler is self.thinking_text_chat_handler:
            text_route = "thinking_template"
        elif text_handler is not None and text_handler is self.text_chat_handler:
            text_route = "non_thinking_template"
        elif thinking_enabled:
            text_route = "metadata_template_without_thinking_override"
        else:
            text_route = "metadata_template"
        logger.info(
            "llama.cpp request routing: thinking=%s, media=%s, text_route=%s, thinking_template_available=%s",
            thinking_enabled,
            has_media,
            text_route,
            callable(self.thinking_text_chat_handler),
        )
        request_kwargs = dict(kwargs)
        request_kwargs.update(local_reasoning_kwargs(
            self.current_chat_handler_name, kwargs.get("max_tokens"),
            thinking_enabled=thinking_enabled,
            template_opens_thinking=template_controlled,
        ))
        for key, value in self._qwen38_non_thinking_kwargs(
            thinking_enabled,
            template_controlled=template_controlled,
        ).items():
            request_kwargs.setdefault(key, value)
        with self._request_thinking_mode(thinking_enabled):
            return create_text_only_chat_completion(
                self.llm,
                messages=messages,
                text_handler=text_handler,
                **request_kwargs,
            )

    def _api_default_thinking_mode(self):
        """Read the native handler default without inheriting the Studio UI switch."""
        if self._thinking_mode_enabled(None):
            return True
        handler_class = (type(self.chat_handler) if self.chat_handler is not None
                         else self.get_chat_handler_class(self.current_chat_handler_name))
        if handler_class is not None:
            try:
                parameters = inspect.signature(handler_class.__init__).parameters
                for name in ("enable_thinking", "force_reasoning"):
                    parameter = parameters.get(name)
                    if parameter is not None and isinstance(parameter.default, bool):
                        if name == "force_reasoning" and not parameter.default:
                            return None
                        return parameter.default
            except (TypeError, ValueError):
                pass
        # A plain text model can define its own behavior in the GGUF template.
        return None

    def completion_messages(self, messages, cancel_check=None, enable_thinking=False, **kwargs):
        """Yield stateless API chunks without UI settings, history or tool execution."""
        with self.lock, completion_token_usage(self.llm) as token_usage, llama_cpp_request_cancellation(
            self.llm, cancel_check, on_cancel=self._clear_cancelled_completion,
        ) as cancellation_checkpoint:
            if self.llm is None:
                raise RuntimeError("Local model is not loaded")
            if self.current_dflash_enabled and messages_have_media(messages):
                raise ValueError(
                    "DFlash2 speculative decoding currently supports text-only requests. "
                    "Disable DFlash2 and reload the model for image or video input."
                )
            thinking = self._api_default_thinking_mode() if enable_thinking is None else enable_thinking
            messages = [dict(message) for message in messages]
            guard = self._with_non_thinking_guard("", False) if enable_thinking is False else ""
            if guard:
                if messages and messages[0].get("role") == "system":
                    content = messages[0].get("content")
                    if isinstance(content, str):
                        messages[0]["content"] = self._with_non_thinking_guard(content, False)
                    elif isinstance(content, list):
                        messages[0]["content"] = [*content, {"type": "text", "text": guard}]
                else:
                    messages.insert(0, {"role": "system", "content": guard})
            try:
                with self._request_thinking_mode(thinking) if thinking is not None else nullcontext():
                    yield {"_simpai_thinking_enabled": thinking}
                    if thinking is None:
                        stream = create_text_only_chat_completion(self.llm, messages=messages, stream=True, **kwargs)
                    else:
                        stream = self._create_request_chat_completion(
                            messages=messages, enable_thinking=thinking, stream=True, **kwargs)
                    try:
                        supplied_usage = False
                        for chunk in stream:
                            cancellation_checkpoint()
                            supplied_usage = supplied_usage or complete_token_usage(chunk.get("usage"))
                            yield chunk
                        cancellation_checkpoint()
                        usage = token_usage.result()
                        if not supplied_usage and usage is not None:
                            yield {"choices": [], "usage": usage}
                    finally:
                        if hasattr(stream, "close"):
                            stream.close()
            except Exception as error:
                cancellation_checkpoint()
                if is_llama_cpp_slot_error(error):
                    context = self._runtime_context_summary(messages, kwargs.get("max_tokens"))
                    try:
                        self._invalidate_runtime_after_slot_error("completion_messages", error, context)
                    except Exception:
                        logger.exception("Unable to release llama.cpp runtime after an API slot/decode failure")
                raise
            finally:
                self._clear_hybrid_cache_if_needed()

    def chat(self, image, prompt, conversation_id="default", system_prompt=None, save_state=True, max_history=24,
             max_tokens=1024, temperature=0.8, top_p=0.9, top_k=40, repetition_penalty=1.1, seed=-1,
             enable_thinking=None, cancel_check=None):
        with self.lock, llama_cpp_request_cancellation(
            self.llm, cancel_check, on_cancel=self._clear_cancelled_completion,
        ) as cancellation_checkpoint:
            self.last_completion_stats = {}
            if self.llm is None:
                logger.error("Model not loaded")
                return "Error: Model not loaded"
            if image is not None and self.current_dflash_enabled:
                return "Error during inference: DFlash2 speculative decoding currently supports text-only requests."

            conversation_key = str(conversation_id or "default")
            system_msg = self._default_system_prompt() if system_prompt is None else str(system_prompt)
            system_msg = self._with_non_thinking_guard(system_msg, enable_thinking)
            cached_system = self.conversation_system_prompts.get(conversation_key)
            if save_state and cached_system == system_msg:
                messages = self.conversation_messages.get(conversation_key, [])
                messages = self._sanitize_messages(messages)
            else:
                messages = []
                if system_msg.strip():
                    messages.append({"role": "system", "content": system_msg})
                if save_state:
                    self.conversation_system_prompts[conversation_key] = system_msg

            messages.append(self._build_user_message(image, prompt))
            logger.info(
                "LlamaCpp Chat: id=%s, prompt=%s... (image=%s, media=%s, vision_enabled=%s, context=%s)",
                conversation_key,
                prompt[:50],
                "Yes" if image is not None else "No",
                self._message_media_summary(messages),
                self._vision_runtime_enabled(),
                self._runtime_context_summary(messages, max_tokens),
            )

            try:
                started = time.monotonic()
                output = self._create_request_chat_completion(
                    messages=messages,
                    enable_thinking=enable_thinking,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=top_p,
                    top_k=top_k,
                    repeat_penalty=repetition_penalty,
                    seed=seed if seed != -1 else None,
                )
                cancellation_checkpoint()
                result = strip_reasoning_text(output['choices'][0]['message']['content'])
                elapsed = time.monotonic() - started
                self._record_completion_stats(output, elapsed)
                logger.info(
                    "LlamaCpp Chat stats: elapsed=%.3fs, prompt_chars=%s, result_chars=%s, usage=%s",
                    elapsed,
                    self._messages_text_length(messages),
                    len(result),
                    output.get("usage") if isinstance(output, dict) else None,
                )
                if save_state:
                    messages.append({"role": "assistant", "content": result})
                    messages = self._trim_history(messages, max_history)
                    self.conversation_messages[conversation_key] = self._sanitize_messages(messages)
                return result
            except Exception as e:
                cancellation_checkpoint()
                context = self._runtime_context_summary(messages, max_tokens)
                if is_llama_cpp_slot_error(e):
                    self._invalidate_runtime_after_slot_error("chat", e, context)
                self.last_completion_stats = {}
                logger.error("LlamaCpp Chat Error: %s; context=%s", str(e), context)
                return f"Error during inference: {str(e)}"
            finally:
                self._clear_hybrid_cache_if_needed()

    def inference(self, image, prompt, chat_handler_override=None, max_tokens=1024, temperature=0.8, top_p=0.9, top_k=40, repetition_penalty=1.1, seed=-1, system_prompt=None, enable_thinking=None, cancel_check=None, *, response_format=None, reject_truncated=False):
        with self.lock, llama_cpp_request_cancellation(
            self.llm, cancel_check, on_cancel=self._clear_cancelled_completion,
        ) as cancellation_checkpoint:
            self.last_completion_stats = {}
            if self.llm is None:
                logger.error("Model not loaded")
                return "Error: Model not loaded"
            if image is not None and self.current_dflash_enabled:
                raise ValueError(
                    "DFlash2 speculative decoding currently supports text-only requests."
                )

            if chat_handler_override and self.current_chat_handler_name != chat_handler_override:
                 logger.info(f"Inference with chat_handler_override: {chat_handler_override}")

            messages = []
            default_system_msg = "You are a helpful assistant. Follow instructions precisely. For any task (captioning, translation, expansion), output ONLY the result. Do not include any preamble, introduction, explanation, or conversational filler."
            system_msg = default_system_msg if system_prompt is None else str(system_prompt or "").strip()
            system_msg = self._with_non_thinking_guard(system_msg, enable_thinking)
            if system_msg:
                messages.append({"role": "system", "content": system_msg})

            messages.append(self._build_user_message(image, prompt))

            logger.info(
                "LlamaCpp Inference: prompt=%s... (image=%s, media=%s, vision_enabled=%s, context=%s)",
                prompt[:50],
                "Yes" if image is not None else "No",
                self._message_media_summary(messages),
                self._vision_runtime_enabled(),
                self._runtime_context_summary(messages, max_tokens),
            )
            
            try:
                started = time.monotonic()
                track_answer = bool(enable_thinking and expansion_level())
                tracking = completion_token_usage(
                    self.llm, reasoning_end=self.llm.tokenize(b"</think>", add_bos=False, special=True),
                ) if track_answer else nullcontext()
                with tracking as usage:
                    output = self._create_request_chat_completion(
                        messages=messages,
                        enable_thinking=enable_thinking,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        top_p=top_p,
                        top_k=top_k,
                        repeat_penalty=repetition_penalty,
                        seed=seed if seed != -1 else None,
                        **({"response_format": response_format} if response_format is not None else {}),
                    )
                cancellation_checkpoint()
                result = strip_reasoning_text(output['choices'][0]['message']['content'])
                if track_answer:
                    message = output["choices"][0]["message"]
                    if usage.answer_ids is not None:
                        logger.info("Prompt expansion tokens: reasoning_with_delimiter=%s answer=%s",
                                    usage.completion_tokens - len(usage.answer_ids), len(usage.answer_ids))
                        if "</think>" not in (message.get("content") or ""):
                            answer = self.llm.detokenize(usage.answer_ids).decode("utf-8", errors="replace")
                            result = strip_reasoning_text(answer)
                    elif not message.get("reasoning_content") and "</think>" not in (message.get("content") or ""):
                        result = ""
                elapsed = time.monotonic() - started
                self._record_completion_stats(output, elapsed)
                logger.info(
                    "LlamaCpp Inference stats: elapsed=%.3fs, prompt_chars=%s, result_chars=%s, usage=%s, finish_reason=%s",
                    elapsed,
                    self._messages_text_length(messages),
                    len(result),
                    output.get("usage") if isinstance(output, dict) else None,
                    output["choices"][0].get("finish_reason"),
                )
                if reject_truncated and output["choices"][0].get("finish_reason") == "length":
                    raise LlamaCppOutputLimitError("The model reached its output token limit.")
                return result
            except LlamaCppOutputLimitError:
                raise
            except Exception as e:
                cancellation_checkpoint()
                context = self._runtime_context_summary(messages, max_tokens)
                if is_llama_cpp_slot_error(e):
                    self._invalidate_runtime_after_slot_error("inference", e, context)
                self.last_completion_stats = {}
                logger.error("LlamaCpp Inference Error: %s; context=%s", str(e), context)
                return f"Error during inference: {str(e)}"
            finally:
                self._clear_hybrid_cache_if_needed()

    def inference_stream(self, image, prompt, chat_handler_override=None, max_tokens=1024,
                         temperature=0.8, top_p=0.9, top_k=40, repetition_penalty=1.1,
                         seed=-1, system_prompt=None, on_delta=None, enable_thinking=None, cancel_check=None):
        """Run one stateless llama.cpp completion and emit assistant text deltas."""
        callback = on_delta if callable(on_delta) else None
        with self.lock, llama_cpp_request_cancellation(
            self.llm, cancel_check, on_cancel=self._clear_cancelled_completion,
        ) as cancellation_checkpoint:
            self.last_completion_stats = {}
            if self.llm is None:
                logger.error("Model not loaded")
                return "Error: Model not loaded"
            if image is not None and self.current_dflash_enabled:
                raise ValueError(
                    "DFlash2 speculative decoding currently supports text-only requests."
                )

            messages = []
            default_system_msg = (
                "You are a helpful assistant. Follow instructions precisely. For any task (captioning, translation, expansion), "
                "output ONLY the result. Do not include any preamble, introduction, explanation, or conversational filler."
            )
            system_msg = default_system_msg if system_prompt is None else str(system_prompt or "").strip()
            system_msg = self._with_non_thinking_guard(system_msg, enable_thinking)
            if system_msg:
                messages.append({"role": "system", "content": system_msg})
            messages.append(self._build_user_message(image, prompt))
            logger.info(
                "LlamaCpp Streaming Inference: prompt=%s... (image=%s, media=%s, vision_enabled=%s, context=%s)",
                prompt[:50],
                "Yes" if image is not None else "No",
                self._message_media_summary(messages),
                self._vision_runtime_enabled(),
                self._runtime_context_summary(messages, max_tokens),
            )

            try:
                started = time.monotonic()
                output = self._create_request_chat_completion(
                    messages=messages,
                    enable_thinking=enable_thinking,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=top_p,
                    top_k=top_k,
                    repeat_penalty=repetition_penalty,
                    seed=seed if seed != -1 else None,
                    stream=True,
                )
                pieces = []
                final_event = {}

                def event_delta(event):
                    if not isinstance(event, dict):
                        return ""
                    choices = event.get("choices")
                    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                    value = delta.get("content")
                    if isinstance(value, list):
                        value = "".join(
                            str(item.get("text") or "")
                            for item in value
                            if isinstance(item, dict) and item.get("text") is not None
                        )
                    if isinstance(value, str) and value:
                        return value
                    value = delta.get("text")
                    if isinstance(value, str):
                        return value
                    value = choice.get("text")
                    return value if isinstance(value, str) else ""

                if isinstance(output, dict):
                    cancellation_checkpoint()
                    final_event = output
                    value = output.get("choices", [{}])[0].get("message", {}).get("content", "")
                    if isinstance(value, str) and value:
                        pieces.append(value)
                        if callback:
                            callback(value)
                else:
                    try:
                        for event in output:
                            cancellation_checkpoint()
                            if not isinstance(event, dict):
                                continue
                            final_event = event
                            value = event_delta(event)
                            if not value:
                                continue
                            pieces.append(value)
                            if callback:
                                callback(value)
                    finally:
                        close = getattr(output, "close", None)
                        if callable(close):
                            close()

                raw_text = "".join(pieces)
                result = strip_reasoning_text(raw_text)
                elapsed = time.monotonic() - started
                stats_event = dict(final_event) if isinstance(final_event, dict) else {}
                usage = stats_event.get("usage") if isinstance(stats_event.get("usage"), dict) else {}
                has_output_tokens = any(
                    usage.get(key) not in (None, "")
                    for key in ("output_tokens", "completion_tokens")
                )
                if not has_output_tokens:
                    estimated_tokens = self._estimate_completion_tokens(result)
                    if estimated_tokens:
                        stats_event["usage"] = dict(usage, completion_tokens=estimated_tokens)
                self._record_completion_stats(stats_event, elapsed)
                logger.info(
                    "LlamaCpp Streaming Inference stats: elapsed=%.3fs, prompt_chars=%s, result_chars=%s, usage=%s",
                    elapsed,
                    self._messages_text_length(messages),
                    len(result),
                    stats_event.get("usage") if isinstance(stats_event, dict) else None,
                )
                return result
            except Exception as e:
                cancellation_checkpoint()
                context = self._runtime_context_summary(messages, max_tokens)
                if is_llama_cpp_slot_error(e):
                    self._invalidate_runtime_after_slot_error("inference_stream", e, context)
                self.last_completion_stats = {}
                logger.error("LlamaCpp Streaming Inference Error: %s; context=%s", str(e), context)
                return f"Error during inference: {str(e)}"
            finally:
                self._clear_hybrid_cache_if_needed()

llamacpp_vlm = LlamaCppVLM()
