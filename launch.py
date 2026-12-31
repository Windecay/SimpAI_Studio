import os
import ssl
import sys
import json
import platform
import re
import hashlib
import importlib
from importlib import metadata as importlib_metadata
from packaging import specifiers as packaging_specifiers
from packaging import version as packaging_version
import shared
from modules.access_mode import is_local_mode
import comfy.comfy_version as comfy_version
import enhanced.version as version
import socket
import logging
import shutil
import subprocess
import requests
from build_launcher import download_if_updated
from modules.launch_util import (
    detect_runtime_profile,
    is_installed,
    is_installed_version,
    run,
    python,
    requirements_met,
    index_url,
    extra_index_url,
    target_path_install,
)
from modules.llama_cpp_runtime import (
    LLAMA_CPP_RUNTIME_VERSION,
    llama_cpp_runtime_verification_error,
    llama_cpp_version_matches,
    select_llama_cpp_wheel,
)
from modules.package_index_router import install_with_routing
from modules.translator_runtime import ensure_translator_runtime
from enhanced.logger import setup_logger, now_string, get_log_file
os.environ["NO_ALBUMENTATIONS_UPDATE"] = "1"
os.environ["RUST_LOG"] = os.environ.get("SIMPAI_RUST_LOG", "off")
setup_logger(log_level='INFO')
logger = logging.getLogger(__name__)

logger.debug('[System ARGV] ' + str(sys.argv))

def _launch_arg_was_set(flag, argv=None):
    argv = sys.argv if argv is None else argv
    prefix = f"{flag}="
    return any(str(arg) == flag or str(arg).startswith(prefix) for arg in argv)


def _runtime_profile_summary(runtime_profile):
    vendor_text = ",".join(runtime_profile.vendor_ids) if runtime_profile.vendor_ids else "unknown"
    backend_text = runtime_profile.backend_kind or "unknown"
    return (
        f"profile={runtime_profile.profile_name}, "
        f"backend={backend_text}, vendor_ids={vendor_text}, source={runtime_profile.detection_source}"
    )


def _optional_accel_requirements_path():
    req_file = OPTIONAL_ACCEL_REQUIREMENTS_FILE
    if os.path.isfile(req_file):
        return req_file
    return os.path.join(root, req_file)


def _optional_speech_requirements_path():
    req_file = OPTIONAL_SPEECH_REQUIREMENTS_FILE
    if os.path.isfile(req_file):
        return req_file
    return os.path.join(root, req_file)

root = os.path.dirname(os.path.abspath(__file__))
sys.path.append(root)
os.chdir(root)

PYPI_INDEX_URL = "https://pypi.org/simple"
ORT_CUDA13_INDEX_URL = os.environ.get(
    "ORT_CUDA13_INDEX_URL",
    "https://aiinfra.pkgs.visualstudio.com/PublicPackages/_packaging/ort-cuda-13-nightly/pypi/simple/",
)
ORT_CUDA13_DEFAULT_PACKAGE = "onnxruntime-gpu==1.27.0.dev20260511001"
ORT_CUDA13_DEFAULT_WHEEL_URL = (
    "https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/libs/"
    "onnxruntime-gpu/onnxruntime_gpu-1.27.0.dev20260511001-cp313-cp313-win_amd64.whl"
)

def _default_ort_cuda13_wheel_url():
    is_windows_cp313_amd64 = (
        platform.system() == "Windows"
        and sys.version_info[:2] == (3, 13)
        and platform.machine().lower() in ("amd64", "x86_64")
    )
    return ORT_CUDA13_DEFAULT_WHEEL_URL if is_windows_cp313_amd64 else ""

ORT_CUDA13_PACKAGE = os.environ.get("ORT_CUDA13_PACKAGE", ORT_CUDA13_DEFAULT_PACKAGE)
ORT_CUDA13_WHEEL_URL = os.environ.get(
    "ORT_CUDA13_WHEEL_URL",
    _default_ort_cuda13_wheel_url() if "ORT_CUDA13_PACKAGE" not in os.environ else "",
)
ORT_CUDA13_INFO_PREFIX = "SIMPAI_ORT_INFO="
OPTIONAL_ACCEL_REQUIREMENTS_FILE = os.environ.get("OPTIONAL_ACCEL_REQUIREMENTS_FILE", "requirements-optional-accel.txt")
OPTIONAL_SPEECH_REQUIREMENTS_FILE = os.environ.get("OPTIONAL_SPEECH_REQUIREMENTS_FILE", "requirements-optional-speech.txt")

OBSOLETE_CUSTOM_NODE_FOLDERS = ()

SIMPLEAI_BASE_WHEEL_SHA256 = {
    "simpleai_base-0.3.53-cp313-cp313-win_amd64.whl": "e181a55ff32a2f49115db1399762fee8d8f7ca2622f4ecfccf85097b182b15e9",
    "simpleai_base-0.3.54-cp313-cp313-win_amd64.whl": "730cfd3b34626e2bb0ddca1c31de549dffb733d7baca777ab40f36ced84ef7b5",
    "simpleai_base-0.3.54-cp313-cp313-macosx_11_0_arm64.whl": "9c7947645002d13d136de22c1d314828a72caafac45c1177acd829766324bd7b",
    "simpleai_base-0.3.54-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "12894412eedda36a0032b349e5a2d2090600790b594818c9a53fb36cdde6c0cf",
    "simpleai_base-0.3.54-cp312-cp312-win_amd64.whl": "944fe3a86a67b5057c0c90a8c21f47c9a8eba0945db12e15e3f27ec203bd0e25",
    "simpleai_base-0.3.54-cp312-cp312-macosx_11_0_arm64.whl": "e376bda22e098823d75835475ae33c66b189e828ffae94c6b2d152cb28ac6583",
    "simpleai_base-0.3.54-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "40a1912c48c858fc72fc130fc00d756870ee991e3c08b354b72b9866f3217a72",
    "simpleai_base-0.3.55-cp313-cp313-win_amd64.whl": "150d77ab5336f262c26583ab1627d46516fa47a97e451ae356551ad93858ad8a",
    "simpleai_base-0.3.55-cp313-cp313-macosx_11_0_arm64.whl": "d3e134c8f04fe816cf5084fce0832e7337bf45a86f65d31b5da0fe0c8fbb07e9",
    "simpleai_base-0.3.55-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "76bba510074d1535734f05bd3f97fd35e5eba5b91a3c8f1d9ddd561e5d3cee7b",
    "simpleai_base-0.3.55-cp312-cp312-win_amd64.whl": "86892dbe7160f6d8bf6b5b7ecaffb136c0ac0c78a13f2af82cf11482d86a549a",
    "simpleai_base-0.3.55-cp312-cp312-macosx_11_0_arm64.whl": "4c9ba25d8111e71f801b72f150538a56d19f78bc9bc20e0a08a667b14bbdf65b",
    "simpleai_base-0.3.55-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "4df42a35e5e5c5d743382d3e73eddedcae0a9aba34cf3775dc1a72ffaaa90b18",
    "simpleai_base-0.3.56-cp313-cp313-win_amd64.whl": "226a8b557edff00942e886da6214c7bf17d7b9b733542d2dde1bb028200e7610",
    "simpleai_base-0.3.56-cp313-cp313-macosx_11_0_arm64.whl": "3eb1cbef8d261c1b2d95036a6b834e57138857007ed3a41b64541fad48e6029c",
    "simpleai_base-0.3.56-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "81aabca18493d5876c69126858bac4bea26dc71593eded1e99620afa54f740d8",
    "simpleai_base-0.3.56-cp312-cp312-win_amd64.whl": "db632cffa7436ac85fbabcd14d7792272f9d9185d5823f4826ec1cbdd75e7374",
    "simpleai_base-0.3.56-cp312-cp312-macosx_11_0_arm64.whl": "07e155420542f487de5715205b544fdac3465396304f268aa406a4d29fac2284",
    "simpleai_base-0.3.56-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "eba8145d1cd9970c8b4854d5ba7700578f0ec7b0fd8b64146a686adf7fd53389",
    "simpleai_base-0.3.57-cp313-cp313-win_amd64.whl": "34315965de927c732dfe493d162e15cf4edf9ab2b2351a7c25b72699ccef228f",
    "simpleai_base-0.3.57-cp313-cp313-macosx_11_0_arm64.whl": "f923e47f97af0133263b1356a175afa1d34eb1cccb13ca8be8693cdd7b00326f",
    "simpleai_base-0.3.57-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "d138c444637cb2582ca4c287c590cd7c8a3813983637bceb3b28742b56543352",
    "simpleai_base-0.3.57-cp312-cp312-win_amd64.whl": "17e9eee18dee70b0fed0970ab97b668453692e15fc9f00fed4ce337ae1ce1f09",
    "simpleai_base-0.3.57-cp312-cp312-macosx_11_0_arm64.whl": "2865a86aee3ef25e0b3f51be641d6b02829b5625f36f8ba2bc3d61e5ce8aa9eb",
    "simpleai_base-0.3.57-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl": "54557ff2ac39cf1b5eab69214d28c23a6ae9c10058d34eea8a6e66497726622e",
}

def cleanup_obsolete_custom_nodes():
    custom_nodes_root = os.path.join(root, "comfy", "custom_nodes")
    if not os.path.isdir(custom_nodes_root):
        return
    for folder_name in OBSOLETE_CUSTOM_NODE_FOLDERS:
        target_path = os.path.join(custom_nodes_root, folder_name)
        if not os.path.isdir(target_path):
            continue
        try:
            shutil.rmtree(target_path)
            logger.info(f"[Cleanup] Removed obsolete custom node folder: {target_path}")
        except Exception as e:
            logger.warning(f"[Cleanup] Failed to remove obsolete custom node folder: {target_path} ({e})")

# cleanup_obsolete_custom_nodes()

os.environ["SIMPAI_LOG_FILE"] = get_log_file()
os.environ.setdefault("PYOPENCL_CTX", "0")
os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"
os.environ["translators_default_region"] = "China"
if "GRADIO_SERVER_PORT" not in os.environ:
    os.environ["GRADIO_SERVER_PORT"] = "7865"

ssl._create_default_https_context = ssl._create_unverified_context

def _make_pip_env():
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    env["PIP_USER"] = "0"
    env["PIP_PROGRESS_BAR"] = "raw"
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env

def _package_install_spec(pkg_name, pkg_version=None, version_specifier=None):
    if pkg_version:
        return f"{pkg_name}=={pkg_version}"
    if version_specifier:
        return f"{pkg_name}{version_specifier}"
    return pkg_name

def install_package_with_retry(pkg_name, pkg_version=None, description=None, version_specifier=None):
    install_spec = _package_install_spec(pkg_name, pkg_version, version_specifier)
    success = install_with_routing(
        ["install", "-U", install_spec],
        primary_url=index_url, extra_url=extra_index_url, python=python,
        env=_make_pip_env(), description=description or install_spec, emit=logger.info,
    )
    if not success:
        return False
    importlib.invalidate_caches()
    if _package_requirement_met(pkg_name, pkg_version, version_specifier):
        return True
    logger.error(
        "Package verification failed after pip completed: required=%s, installed_metadata=%r",
        install_spec, _installed_package_versions(pkg_name),
    )
    return False

def ensure_online_translation_runtime():
    return ensure_translator_runtime(
        lambda pip_args: install_with_routing(
            pip_args,
            primary_url=index_url, extra_url=extra_index_url, python=python,
            env=_make_pip_env(), description="translators 6.0.4 runtime",
            emit=logger.info, download_timeout=300,
        ),
        emit=logger.warning,
    )

def _simpleai_base_wheel_filename(ver_required):
    current_tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    platform_os = platform.system()
    if platform_os == "Windows":
        cp313_filename = f"simpleai_base-{ver_required}-cp313-cp313-win_amd64.whl"
        if current_tag == "cp313":
            return cp313_filename
        return f"simpleai_base-{ver_required}-{current_tag}-{current_tag}-win_amd64.whl"

    if platform_os == "Darwin":
        if platform.machine() == "arm64":
            return f"simpleai_base-{ver_required}-{current_tag}-{current_tag}-macosx_11_0_arm64.whl"
        return f"simpleai_base-{ver_required}-{current_tag}-{current_tag}-macosx_10_12_x86_64.whl"

    return f"simpleai_base-{ver_required}-{current_tag}-{current_tag}-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"

def _file_sha256(path):
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha256.update(chunk)
    return sha256.hexdigest().upper()

def _simpleai_base_wheel_hash_matches(path, expected_sha256):
    try:
        actual_sha256 = _file_sha256(path)
    except Exception as e:
        logger.warning(f"读取 simpleai_base wheel 哈希失败，将重新下载: {path} ({e})")
        return False

    if actual_sha256 == expected_sha256.upper():
        return True

    logger.warning(
        f"simpleai_base wheel SHA256 校验失败，将删除后重新下载: "
        f"{os.path.basename(path)}, expected={expected_sha256.upper()}, actual={actual_sha256}"
    )
    return False

def _delete_simpleai_base_wheel(path):
    try:
        os.remove(path)
        logger.warning(f"已删除校验失败的 simpleai_base wheel: {path}")
        return True
    except FileNotFoundError:
        return True
    except Exception as e:
        logger.error(f"删除校验失败的 simpleai_base wheel 失败: {path} ({e})")
        return False

def _remote_sha256_from_headers(url):
    try:
        response = requests.head(url, allow_redirects=True, timeout=(5, 20))
        response.raise_for_status()
    except Exception as e:
        logger.warning(f"读取远端 simpleai_base wheel 哈希失败，将使用本地校验表: {e}")
        return None

    for header_name in ("X-Linked-Etag", "ETag"):
        raw_value = str(response.headers.get(header_name) or "").strip().strip('"')
        if re.fullmatch(r"[0-9a-fA-F]{64}", raw_value):
            return raw_value.upper()
    return None

def _expected_simpleai_base_wheel_sha256(base_url, base_file):
    return _remote_sha256_from_headers(base_url) or SIMPLEAI_BASE_WHEEL_SHA256.get(base_file)

def _ensure_simpleai_base_wheel(base_url, base_path, base_file):
    has_update_whl = download_if_updated(base_url, base_path)
    expected_sha256 = _expected_simpleai_base_wheel_sha256(base_url, base_file)
    if not os.path.exists(base_path):
        return has_update_whl, False
    if not expected_sha256:
        return has_update_whl, True
    if _simpleai_base_wheel_hash_matches(base_path, expected_sha256):
        return has_update_whl, True

    if not _delete_simpleai_base_wheel(base_path):
        return has_update_whl, False

    redownloaded = download_if_updated(base_url, base_path)
    if not os.path.exists(base_path):
        return redownloaded, False
    if _simpleai_base_wheel_hash_matches(base_path, expected_sha256):
        return True, True

    _delete_simpleai_base_wheel(base_path)
    return False, False

def _simpleai_base_has_required_apis():
    required = [
        "get_local_did",
        "get_default_workspace_did",
        "can_user_generate",
        "can_user_download_models",
        "get_user_access_list",
        "approve_user_with_permissions",
        "reject_user",
        "set_user_can_generate",
        "set_user_can_download_models",
        "get_guest_can_generate",
        "set_guest_can_generate",
        "get_guest_can_download_models",
        "set_guest_can_download_models",
        "resolve_sstoken",
        "revoke_sstoken",
        "get_local_mode_vars",
        "set_local_mode_vars",
    ]
    code = (
        "import json, simpleai_base.simpleai_base as sb; "
        f"required={required!r}; "
        "print(json.dumps([name for name in required if not hasattr(sb.SimpleAI, name)]))"
    )
    try:
        result = subprocess.run(
            [python, "-s", "-c", code],
            capture_output=True,
            text=True,
            env=_make_pip_env(),
            timeout=30,
        )
    except Exception as e:
        logger.warning(f"检查 simpleai_base API 失败，将尝试重装: {e}")
        return False
    if result.returncode != 0:
        logger.warning(f"检查 simpleai_base API 失败，将尝试重装: {result.stderr.strip()}")
        return False
    try:
        missing = json.loads((result.stdout or "[]").strip().splitlines()[-1])
    except Exception:
        missing = []
    if missing:
        logger.warning(f"simpleai_base 缺少本地身份 API，将尝试重装: {', '.join(missing)}")
        return False
    return True

def _installed_package_versions(package):
    try:
        return [
            str(distribution.version)
            for distribution in importlib_metadata.distributions(name=package)
        ]
    except Exception as e:
        logger.debug(f"读取 {package} 已安装版本失败: {e}")
        return []

def _installed_package_version(package):
    versions = _installed_package_versions(package)
    if not versions:
        return None
    try:
        return str(max(packaging_version.parse(value) for value in versions))
    except Exception as e:
        logger.debug(f"比较 {package} 已安装版本失败: {e}")
        return versions[-1]


def _simpleai_base_version_satisfies(version_installed, version_required):
    try:
        return packaging_version.parse(version_installed) >= packaging_version.parse(version_required)
    except (TypeError, packaging_version.InvalidVersion):
        return False


def _llama_cpp_runtime_probe():
    code = r"""
import ctypes
import json
from pathlib import Path

required_handlers = [
    "Gemma3ChatHandler",
    "Gemma4ChatHandler",
    "MiniCPMv45ChatHandler",
    "MiniCPMV46ChatHandler",
    "MTMDChatHandler",
    "GenericMTMDChatHandler",
    "Qwen3VLChatHandler",
    "Qwen35ChatHandler",
]
result = {
    "ok": False,
    "handlers": [],
    "missing_handlers": [],
    "gpu_offload": False,
    "cuda_backend_present": False,
}
try:
    import llama_cpp
    import llama_cpp.llama_cpp as llama_cpp_lib
    import llama_cpp.llama_chat_format as chat_format
    from llama_cpp import _ggml

    result["version"] = getattr(llama_cpp, "__version__", "")
    result["handlers"] = [name for name in required_handlers if hasattr(chat_format, name)]
    result["missing_handlers"] = [name for name in required_handlers if not hasattr(chat_format, name)]
    lib_dir = Path(llama_cpp_lib.__file__).resolve().parent / "lib"
    result["cuda_backend_present"] = any(
        path.is_file()
        for pattern in ("ggml-cuda.dll", "libggml-cuda.so", "libggml-cuda.dylib")
        for path in lib_dir.glob(pattern)
    )
    backend_init = getattr(llama_cpp, "llama_backend_init", None)
    if callable(backend_init):
        backend_init()
    backend_loader = getattr(llama_cpp, "ggml_backend_load_all_from_path", None)
    if callable(backend_loader) and lib_dir.is_dir():
        backend_loader(ctypes.c_char_p(str(lib_dir).encode("utf-8")))
    registry_count = getattr(llama_cpp, "ggml_backend_reg_count", None)
    if callable(registry_count):
        result["backend_registry_count"] = int(registry_count())
    cuda_backend = _ggml.ggml_backend_reg_by_name(b"CUDA")
    result["cuda_device_count"] = int(_ggml.ggml_backend_reg_dev_count(cuda_backend)) if cuda_backend else 0
    gpu_probe = getattr(llama_cpp, "llama_supports_gpu_offload", None)
    result["gpu_offload"] = bool(result["cuda_device_count"] and callable(gpu_probe) and gpu_probe())
    result["ok"] = not result["missing_handlers"] and result["gpu_offload"]
    if result["missing_handlers"]:
        result["error"] = "missing handlers: " + ", ".join(result["missing_handlers"])
    elif not result["gpu_offload"]:
        result["error"] = "local CUDA offload is unavailable"
except Exception as exc:
    result["error"] = f"{type(exc).__name__}: {exc}"
print("SIMPAI_LLAMA_CPP_PROBE=" + json.dumps(result, ensure_ascii=False))
"""
    probe_env = _make_pip_env()
    if platform.system() == "Windows":
        torch_file = getattr(torch, "__file__", "")
        torch_lib = os.path.join(os.path.dirname(os.path.abspath(torch_file)), "lib") if torch_file else ""
        if os.path.isdir(torch_lib):
            current_path = probe_env.get("PATH", "")
            probe_env["PATH"] = torch_lib + (os.pathsep + current_path if current_path else "")
    try:
        result = subprocess.run(
            [python, "-s", "-X", "utf8", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=probe_env,
            timeout=60,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    for line in output.splitlines():
        if not line.startswith("SIMPAI_LLAMA_CPP_PROBE="):
            continue
        try:
            return json.loads(line.split("=", 1)[1])
        except Exception:
            break
    return {"ok": False, "error": output.strip()[-1200:]}


def _cleanup_legacy_llama_cpp_wheel_cache():
    cache_dir = os.path.join(root, "cache", "llama_cpp")
    if not os.path.isdir(cache_dir):
        return
    for name in os.listdir(cache_dir):
        lowered = name.lower()
        if not lowered.startswith("llama_cpp_python-") or not lowered.endswith((".whl", ".whl.part")):
            continue
        path = os.path.join(cache_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            os.remove(path)
        except Exception as exc:
            logger.warning("Could not remove legacy llama.cpp wheel cache %s: %s", path, exc)
    try:
        os.rmdir(cache_dir)
    except OSError:
        pass


def ensure_llama_cpp_runtime(runtime_profile):
    if os.environ.get("SIMPAI_SKIP_LLAMA_CPP_RUNTIME", "").strip().lower() in {"1", "true", "yes"}:
        logger.info("SIMPAI_SKIP_LLAMA_CPP_RUNTIME is enabled; llama.cpp runtime check skipped.")
        return False
    _cleanup_legacy_llama_cpp_wheel_cache()
    if bool(getattr(shared.args, "disable_backend", False)):
        return False
    if (
        getattr(runtime_profile, "profile_name", "") != "nvidia_cuda"
        or getattr(runtime_profile, "backend_kind", None) != "cuda"
    ):
        logger.info("llama.cpp CUDA runtime is unavailable in the current runtime profile.")
        return False

    artifact = select_llama_cpp_wheel()
    if not artifact:
        logger.warning(
            "llama.cpp %s has no packaged wheel for this platform: system=%s, machine=%s, Python=%s.%s",
            LLAMA_CPP_RUNTIME_VERSION,
            platform.system(),
            platform.machine(),
            sys.version_info.major,
            sys.version_info.minor,
        )
        return False

    installed_version = _installed_package_version("llama-cpp-python")
    if llama_cpp_version_matches(installed_version, artifact):
        probe = _llama_cpp_runtime_probe()
        verification_error = llama_cpp_runtime_verification_error(installed_version, artifact, probe)
        if not verification_error:
            logger.info("llama.cpp VLM runtime ready: %s (%s)", installed_version, artifact["cuda_tag"])
            return True
        if (
            llama_cpp_version_matches(probe.get("version"), artifact)
            and probe.get("cuda_backend_present")
            and not probe.get("missing_handlers")
        ):
            logger.error(
                "llama.cpp CUDA backend is installed but failed to initialize; skipping identical reinstall: %s",
                verification_error,
            )
            return False
        logger.warning("llama.cpp %s runtime verification failed; reinstalling: %s", installed_version, verification_error)
    else:
        logger.info("Updating llama.cpp VLM runtime: %s -> %s", installed_version or "missing", artifact["version"])

    try:
        install_url = f'{artifact["url"]}#sha256={artifact["sha256"]}'
        run(
            f'"{python}" -s -m pip install --no-deps --force-reinstall --no-cache-dir "{install_url}"',
            f'Installing llama.cpp VLM runtime {artifact["version"]}',
            f'Could not install llama.cpp VLM runtime {artifact["version"]}',
            custom_env=_make_pip_env(),
            live=True,
        )
    except Exception as exc:
        logger.error("llama.cpp VLM runtime installation failed: %s", exc)
        return False

    installed_version = _installed_package_version("llama-cpp-python")
    probe = _llama_cpp_runtime_probe()
    verification_error = llama_cpp_runtime_verification_error(installed_version, artifact, probe)
    if verification_error:
        logger.error(
            "llama.cpp VLM runtime verification failed: version=%s, expected=%s, error=%s",
            installed_version,
            artifact["version"],
            verification_error,
        )
        return False
    logger.info("llama.cpp VLM runtime installed: %s", installed_version)
    return True

def _package_requirement_met(package, pkg_version=None, version_specifier=None):
    versions_installed = _installed_package_versions(package)
    if not versions_installed:
        return False
    try:
        required = packaging_version.parse(pkg_version) if pkg_version else None
        specifier = packaging_specifiers.SpecifierSet(version_specifier or "")
        for version_installed in versions_installed:
            installed = packaging_version.parse(version_installed)
            if required is not None and installed == required:
                return True
            if required is None and version_specifier and installed in specifier:
                return True
    except Exception as e:
        logger.debug(f"比较 {package} 已安装版本失败: {e}")
        return False
    return not pkg_version and not version_specifier

def _installed_onnxruntime_cuda_info():
    code = r"""
import contextlib
import io
import json

info = {"version": None, "providers": [], "cuda_build": None, "debug": ""}
try:
    import onnxruntime as ort
    info["version"] = getattr(ort, "__version__", None)
    info["providers"] = list(ort.get_available_providers())
    debug_buffer = io.StringIO()
    with contextlib.redirect_stdout(debug_buffer), contextlib.redirect_stderr(debug_buffer):
        try:
            ort.print_debug_info()
        except Exception as e:
            print(f"print_debug_info failed: {e}")
    info["debug"] = debug_buffer.getvalue()
except Exception as e:
    info["debug"] = f"import onnxruntime failed: {e}"
print("SIMPAI_ORT_INFO=" + json.dumps(info, ensure_ascii=False))
"""
    try:
        result = subprocess.run(
            [python, "-s", "-X", "utf8", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_make_pip_env(),
            timeout=60,
        )
    except Exception as e:
        logger.debug(f"检查 ONNX Runtime CUDA build 失败: {e}")
        return {}

    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    info = {}
    for line in output.splitlines():
        if not line.startswith(ORT_CUDA13_INFO_PREFIX):
            continue
        try:
            info = json.loads(line[len(ORT_CUDA13_INFO_PREFIX):])
        except Exception as e:
            logger.debug(f"解析 ONNX Runtime CUDA 信息失败: {e}")
        break

    if not info:
        logger.debug(f"无法读取 ONNX Runtime CUDA 信息: {output.strip()}")
        return {}

    debug_text = info.get("debug") or output
    match = re.search(r"CUDA version used in build:\s*([0-9.]+)", debug_text)
    if match:
        info["cuda_build"] = match.group(1)
    return info

def _onnxruntime_cuda13_ready():
    info = _installed_onnxruntime_cuda_info()
    cuda_build = str(info.get("cuda_build") or "")
    providers = info.get("providers") or []
    has_cpu_ort_package = _installed_package_version("onnxruntime") is not None
    return not has_cpu_ort_package and cuda_build.startswith("13.") and "CUDAExecutionProvider" in providers

def _onnxruntime_cuda13_install_attempts():
    attempts = []
    if ORT_CUDA13_WHEEL_URL:
        attempts.append((
            "ModelScope wheel",
            f'"{python}" -s -m pip install --pre --no-deps --force-reinstall "{ORT_CUDA13_WHEEL_URL}"',
        ))
    attempts.append((
        "ONNX Runtime nightly index",
        f'"{python}" -s -m pip install --pre --no-deps --force-reinstall --index-url {ORT_CUDA13_INDEX_URL} {ORT_CUDA13_PACKAGE}',
    ))
    return attempts

def install_onnxruntime_gpu_cuda13():
    info = _installed_onnxruntime_cuda_info()
    cuda_build = str(info.get("cuda_build") or "")
    providers = info.get("providers") or []
    has_cpu_ort_package = _installed_package_version("onnxruntime") is not None
    if not has_cpu_ort_package and cuda_build.startswith("13.") and "CUDAExecutionProvider" in providers:
        logger.info(f"ONNX Runtime CUDA 13 already installed: {info.get('version')} (CUDA build {cuda_build})")
        return True
    if has_cpu_ort_package:
        logger.info("检测到 onnxruntime 与 onnxruntime-gpu 同时存在，将重装 ONNX Runtime GPU。")

    logger.info(
        f"安装 ONNX Runtime CUDA 13 nightly。当前版本: {info.get('version') or 'missing'}, "
        f"CUDA build: {cuda_build or 'unknown'}, providers: {providers or 'unknown'}"
    )

    try:
        run(
            f'"{python}" -s -m pip uninstall -y onnxruntime onnxruntime-gpu',
            "Removing old ONNX Runtime packages",
            "Could not remove old ONNX Runtime packages",
            custom_env=_make_pip_env(),
            live=True,
        )
    except Exception as e:
        logger.warning(f"卸载旧 ONNX Runtime 包失败，将继续尝试安装 CUDA 13 版: {e}")

    for source_name, command in _onnxruntime_cuda13_install_attempts():
        try:
            run(
                command,
                f"Installing ONNX Runtime GPU CUDA 13 from {source_name}",
                f"Could not install ONNX Runtime GPU CUDA 13 from {source_name}",
                custom_env=_make_pip_env(),
                live=True,
            )
        except Exception as e:
            logger.warning(f"安装 ONNX Runtime CUDA 13 来源失败：{source_name}: {e}")
            continue

        if _onnxruntime_cuda13_ready():
            logger.info(f"ONNX Runtime CUDA 13 已从 {source_name} 安装完成。")
            return True

        installed = _installed_onnxruntime_cuda_info()
        logger.warning(
            f"ONNX Runtime CUDA 13 来源校验未通过：{source_name}, "
            f"version={installed.get('version')}, cuda_build={installed.get('cuda_build')}, "
            f"providers={installed.get('providers')}"
        )

    installed = _installed_onnxruntime_cuda_info()
    logger.error(
        f"ONNX Runtime CUDA 13 安装后校验失败: version={installed.get('version')}, "
        f"cuda_build={installed.get('cuda_build')}, providers={installed.get('providers')}"
    )
    return False

def init_base_environment():
    print(f"{now_string()} Python {sys.version}")
    print(f"{now_string()} Comfyd version: {comfy_version.version}")
    print(f'{now_string()} {version.get_branch()} version: {version.get_simpai_ver()}')
    print(f'{now_string()} ✦ | 兴趣使然的版本 | ✦ by冰華 ✦')

    base_pkg = "simpleai_base"
    ver_required = "0.3.57"
    REINSTALL_BASE = False
    base_branch = "studio"
    base_url = f"https://www.modelscope.cn/models/windecay/SimpAI_dev/resolve/master/libs/{base_branch}"
    base_file = _simpleai_base_wheel_filename(ver_required)
    base_path = os.path.abspath(os.path.join(root, f'enhanced/libs/{base_file}'))
    base_url = f'{base_url}/{base_file}'
    has_required_base_apis = _simpleai_base_has_required_apis() if is_installed(base_pkg) else False
    version_satisfies = _simpleai_base_version_satisfies(_installed_package_version(base_pkg), ver_required)
    if version_satisfies and has_required_base_apis and not REINSTALL_BASE:
        has_update_whl, has_valid_base_wheel = False, False
    else:
        has_update_whl, has_valid_base_wheel = _ensure_simpleai_base_wheel(base_url, base_path, base_file)
    if has_update_whl or REINSTALL_BASE or not version_satisfies or not has_required_base_apis:
        if has_valid_base_wheel:
            if not is_installed(base_pkg):
                run(f'"{python}" -s -m pip install {base_path}', f'Install {base_pkg} {ver_required}', custom_env=_make_pip_env())
            else:
                version_installed = _installed_package_version(base_pkg)
                version_mismatch = not _simpleai_base_version_satisfies(version_installed, ver_required)
                if REINSTALL_BASE or version_mismatch or not has_required_base_apis:
                    logger.info(f"正在更新 {base_pkg}: {version_installed} -> {ver_required}")
                    run(f'"{python}" -s -m pip install -U {base_path}', f'Update {base_pkg} {ver_required}', custom_env=_make_pip_env())
        else:
            if os.path.exists(base_path):
                logger.error(f"{base_pkg} 安装包未通过完整性校验，已阻止安装: {base_path}")
            if not is_installed(base_pkg):
                logger.error(f"缺失必要的包 {base_pkg} 且下载失败或安装包校验失败，程序可能无法正常运行。请检查网络连接并重新启动。")
            else:
                version_installed = _installed_package_version(base_pkg) or "unknown"
                if not version_satisfies:
                    logger.warning(f"无法下载或校验更新包 {base_pkg} {ver_required}，当前版本为 {version_installed}，将尝试继续启动。")
                elif not has_required_base_apis:
                    logger.warning(f"无法下载或校验更新包 {base_pkg} {ver_required}，当前版本 {version_installed} 缺少本地身份 API，将尝试继续启动。")
                else:
                    logger.warning(f"无法下载或校验更新包 {base_pkg}，将继续使用当前版本 {version_installed}。")

    if not is_installed(base_pkg):
        logger.error(f"FATAL ERROR: {base_pkg} is not installed and could not be downloaded/installed.")
        logger.error("程序缺失必要的组件且下载失败，无法继续启动。请检查网络连接并重新启动程序。")
        sys.exit(1)

    from simpleai_base import simpleai_base
    logger.info("Checking ...")
    token = simpleai_base.init_local()
    sysinfo = json.loads(token.get_sysinfo().to_json())
    sysinfo.update(dict(did=token.get_sys_did()))
    logger.info(f'GPU: {sysinfo.get("gpu_name")}, RAM: {sysinfo.get("ram_total")}MB, SWAP: {sysinfo.get("ram_swap")}MB, VRAM: {sysinfo.get("gpu_memory")}MB, DiskFree: {sysinfo.get("disk_free")}MB, CUDA: {sysinfo.get("cuda")}, HOST: {sysinfo.get("host_type")}')
    return token, sysinfo


def check_base_environment():
    token, sysinfo = shared.token, shared.sysinfo
    runtime_profile = detect_runtime_profile(torch)

    if runtime_profile.profile_name == "nvidia_cuda" and torch.__version__ == '2.9.1+cu130':
        logger.info(f'当前环境：PyTorch 2.9.1+CUDA 13.0. 50系以上显卡支持Nvfp4模型加速推理.')
        if not install_onnxruntime_gpu_cuda13():
            logger.error("无法安装 ONNX Runtime CUDA 13 nightly，DWPose/ReActor 等 ONNX 节点可能降到 CPU。")
    elif runtime_profile.profile_name == "nvidia_cuda":
        logger.warning(f'Current PyTorch is {torch.__version__}; SimpAI_Studio now targets PyTorch 2.9.1+cu130.')
        logger.warning(f'当前 PyTorch 是 {torch.__version__}；SimpAI_Studio 当前启动流程只保留 PyTorch 2.9.1+cu130 路径。')
        logger.info(f'环境缺失必要组件或系统不匹配。请参考SimpAI.cn的安装说明重新部署。')
        logger.info(f'The program running environment lacks necessary components or the system does not match. Please refer to the installation instructions on SimpAI.cn to redeploy.')
    else:
        logger.info(
            f"检测到非 NVIDIA 兼容运行模式 ({_runtime_profile_summary(runtime_profile)})，"
            "将跳过 CUDA 13 专属安装流程并保留当前环境。"
        )
        logger.info(
            "Detected a non-NVIDIA compatibility runtime. CUDA 13 specific launch steps are skipped and the current environment is preserved."
        )

    ensure_llama_cpp_runtime(runtime_profile)

    if not ensure_online_translation_runtime():
        logger.error("Online translation dependencies are unavailable; see the dependency report above.")

    update_pkgs = [
        ('comfyui-frontend-package', '1.62.3', None),
        ('comfyui-workflow-templates', '0.11.142', None),
        ('comfyui-embedded-docs', '0.5.20', None),
        ('comfy-kitchen', '0.2.44', None),
        ('comfy-aimdo', '0.6.2', None),
        ('tokenizers', '0.22.2', None),
        ('Pillow', None, '>=10.1.0'),
        ('pillow-lunasvg', '0.1.1', None),
        ('imageio', None, '>=2.37.0'),
        ('av', '17.1.0', None),
        ('PyOpenGL', None, '>=3.1.8'),
        ('comfy-angle', None, None),
        ('lmdb', '2.2.1', None),
        ('shtab', '1.8.0', None),
        ('tyro', '0.8.5', None)
    ]
    for (update_pkg_name, update_pkg_version, update_pkg_specifier) in update_pkgs:
        if not _package_requirement_met(update_pkg_name, update_pkg_version, update_pkg_specifier):
            success = install_package_with_retry(
                update_pkg_name,
                update_pkg_version,
                version_specifier=update_pkg_specifier,
            )
            if not success:
                logger.error(f"无法安装{update_pkg_name}，请检查网络状态")

    if runtime_profile.profile_name == "nvidia_cuda" and platform.system() in ("Windows", "Linux"):
        bnb_version = "0.45.5"
        if not _package_requirement_met("bitsandbytes", bnb_version, None):
            success = install_package_with_retry("bitsandbytes", bnb_version)
            if not success:
                logger.error("无法安装 bitsandbytes，请检查网络状态")

    logger.info(f"Launch runtime profile: {_runtime_profile_summary(runtime_profile)}")
    #print(f'[SimpleAI] root: {sysinfo["root_dir"]}, sys_name: {sysinfo["root_name"]}, dev_name:{sysinfo["host_name"]}')

    cuda_raw = sysinfo.get("cuda", None) if isinstance(sysinfo, dict) else None
    min_cuda_code = 12040
    if runtime_profile.profile_name == "nvidia_cuda" and torch.__version__ == '2.9.1+cu130':
        min_cuda_code = 13000
    cuda_code = None

    def cuda_code_to_string(code: int) -> str:
        major = code // 1000
        minor = (code % 1000) // 10
        patch = code % 10
        if patch:
            return f"{major}.{minor}.{patch}"
        return f"{major}.{minor}"

    try:
        if isinstance(cuda_raw, (int, float)) and not isinstance(cuda_raw, bool):
            cuda_code = int(cuda_raw)
        elif isinstance(cuda_raw, str):
            s = cuda_raw.strip()
            if s.isdigit():
                cuda_code = int(s)
            else:
                m = re.search(r"\bcu(\d{3})\b", s, flags=re.IGNORECASE)
                if m:
                    cu = int(m.group(1))
                    cuda_code = (cu // 10) * 1000 + (cu % 10) * 10
                else:
                    m = re.search(r"(\d+)\.(\d+)", s)
                    if m:
                        major = int(m.group(1))
                        minor = int(m.group(2))
                        cuda_code = major * 1000 + minor * 10
    except Exception:
        cuda_code = None

    if runtime_profile.profile_name == "nvidia_cuda" and cuda_code is not None and cuda_code < min_cuda_code:
        cuda_display = cuda_code_to_string(cuda_code)
        min_display = cuda_code_to_string(min_cuda_code)
        min_cu_display = f"cu{(min_cuda_code // 1000) * 10 + ((min_cuda_code % 1000) // 10)}"
        logger.warning(f'CUDA driver/runtime version is too low (CUDA: {cuda_display}). Requires CUDA >= {min_display} ({min_cu_display}). Please update your GPU driver: https://www.nvidia.cn/drivers/')
        logger.warning(f'检测到CUDA驱动/运行时版本过低(CUDA: {cuda_display})。需要CUDA >= {min_display} ({min_cu_display})。请更新显卡驱动否则无法启动：https://www.nvidia.cn/drivers/')

    if (sysinfo.get("ram_total", 0)+sysinfo.get("ram_swap", 0))<65536 and not shared.args.disable_backend:
        logger.info(f'The total virtual memory capacity of the system is too small, which will affect the loading and computing efficiency of the model. Please expand the total virtual memory capacity of the system to be greater than 40G.')
        logger.info(f'系统虚拟内存总容量过小，容易引发后端崩溃，建议扩充系统虚拟内存总容量(RAM+SWAP)大于64G。')
        logger.info(f'有任何疑问可到SimpAI_Studio的QQ群交流: 1005085136')

    return token, sysinfo


    #Intel Arc
    #conda install pkg-config libuv
    #python -m pip install torch==2.1.0.post2 torchvision==0.16.0.post2 torchaudio==2.1.0.post2 intel-extension-for-pytorch==2.1.30 --extra-index-url https://pytorch-extension.intel.com/release-whl/stable/xpu/cn/

def prepare_environment():
    REINSTALL_ALL = False
    runtime_profile = detect_runtime_profile(torch)
    compatibility_mode = runtime_profile.profile_name != "nvidia_cuda"
    torch_ver = '2.9.1+cu130'
    torchvision_ver = '0.24.1+cu130'
    torchaudio_ver = '2.9.1+cu130'
    torch_index_url = os.environ.get('TORCH_INDEX_URL', 'https://download.pytorch.org/whl/cu130')
    torch_command = os.environ.get(
        'TORCH_COMMAND',
        f'pip install torch=={torch_ver} torchvision=={torchvision_ver} torchaudio=={torchaudio_ver} --extra-index-url {torch_index_url}',
    )
    requirements_file = os.environ.get('REQS_FILE', 'requirements.txt')
    optional_accel_requirements = _optional_accel_requirements_path()
    torch_command += target_path_install
    torch_command += f' -i {index_url} '

    missing_torch_family = not is_installed('torch') or not is_installed('torchvision') or not is_installed('torchaudio')

    if compatibility_mode:
        logger.info(
            f"当前启动使用非 NVIDIA 兼容模式 ({_runtime_profile_summary(runtime_profile)})，"
            "将保留现有 torch 环境，不自动覆盖为 CUDA 13 构建。"
        )
        if (REINSTALL_ALL or missing_torch_family) and 'TORCH_COMMAND' in os.environ:
            run(f'"{python}" -m {torch_command}', 'Installing torch, torchvision and torchaudio', 'Could not install PyTorch', live=True)
        elif REINSTALL_ALL or missing_torch_family:
            logger.warning(
                "检测到当前环境缺少 torch/torchvision/torchaudio，但兼容模式不会自动安装 CUDA 13 版本。"
                "如需继续，请通过 TORCH_COMMAND 或手动安装适配 AMD/Intel 的 PyTorch。"
            )
    elif REINSTALL_ALL or missing_torch_family:
        run(f'"{python}" -m {torch_command}', 'Installing torch, torchvision and torchaudio', 'Could not install PyTorch', live=True)

    if REINSTALL_ALL or not requirements_met(requirements_file):
        logger.info('Runtime dependencies do not match requirements.txt. Please redeploy the environment if startup fails.')
    if runtime_profile.profile_name == "nvidia_cuda" and os.path.isfile(optional_accel_requirements):
        if REINSTALL_ALL or not requirements_met(optional_accel_requirements):
            logger.info('Optional accelerator dependencies do not match requirements-optional-accel.txt. NVIDIA launch flow will try to repair them during startup.')
    optional_speech_requirements = _optional_speech_requirements_path()
    if (
        os.path.isfile(optional_speech_requirements)
        and not os.environ.get("SIMPAI_DISABLE_SPEECH_RUNTIME_INSTALL")
        and (REINSTALL_ALL or not requirements_met(optional_speech_requirements))
    ):
        logger.info("ASR runtime dependencies are missing. Installing requirements-optional-speech.txt during Studio startup.")
        installed = install_with_routing(
            ["install", "-U", "-r", optional_speech_requirements],
            primary_url=index_url,
            extra_url=extra_index_url,
            python=python,
            env=_make_pip_env(),
            description="local ASR runtime",
            emit=logger.info,
            download_timeout=1800,
        )
        if installed and requirements_met(optional_speech_requirements):
            logger.info("Local ASR runtime is ready.")
        else:
            logger.warning("Local ASR runtime installation did not complete. Studio will continue without voice input.")
    return

def create_placeholder_files():
    checkpoints_dir = config.paths_checkpoints
    if isinstance(checkpoints_dir, list) and checkpoints_dir:
        checkpoints_dir = checkpoints_dir[0]
    if not os.path.exists(checkpoints_dir):
        try:
            os.makedirs(checkpoints_dir)
            logger.info(f"Created checkpoints directory at {checkpoints_dir}")
        except Exception as e:
            logger.error(f"Failed to create checkpoints directory: {e}")
            return

    safetensors_path = os.path.join(checkpoints_dir, "placeholder.safetensors")
    if not os.path.exists(safetensors_path):
        try:
            with open(safetensors_path, 'w') as f:
                f.write("This is a placeholder file for ComfyUI workflow list.")
            logger.info(f"Created placeholder file: {safetensors_path}")
        except Exception as e:
            logger.error(f"Failed to create safetensors placeholder: {e}")

    gguf_path = os.path.join(checkpoints_dir, "placeholder.gguf")
    if not os.path.exists(gguf_path):
        try:
            with open(gguf_path, 'w') as f:
                f.write("This is a placeholder file for ComfyUI workflow list.")
            logger.info(f"Created placeholder file: {gguf_path}")
        except Exception as e:
            logger.error(f"Failed to create gguf placeholder: {e}")

    loras_dir = config.paths_loras
    if isinstance(loras_dir, list) and loras_dir:
        loras_dir = loras_dir[0]
    if not os.path.exists(loras_dir):
        try:
            os.makedirs(loras_dir)
            logger.info(f"Created loras directory at {loras_dir}")
        except Exception as e:
            logger.error(f"Failed to create loras directory: {e}")
            return

    loras_placeholder_path = os.path.join(loras_dir, "placeholder.safetensors")
    if not os.path.exists(loras_placeholder_path):
        try:
            with open(loras_placeholder_path, 'w') as f:
                f.write("This is a placeholder file for LoRA models.")
            logger.info(f"Created placeholder file: {loras_placeholder_path}")
        except Exception as e:
            logger.error(f"Failed to create loras placeholder: {e}")

    clip_dir = config.paths_clip
    if isinstance(clip_dir, list) and clip_dir:
        clip_dir = clip_dir[0]
    if not os.path.exists(clip_dir):
        try:
            os.makedirs(clip_dir)
            logger.info(f"Created clip directory at {clip_dir}")
        except Exception as e:
            logger.error(f"Failed to create clip directory: {e}")
            return

    clip_placeholder_path = os.path.join(clip_dir, "placeholder.safetensors")
    if not os.path.exists(clip_placeholder_path):
        try:
            with open(clip_placeholder_path, 'w') as f:
                f.write("This is a placeholder file for CLIP text encoder models.")
            logger.info(f"Created placeholder file: {clip_placeholder_path}")
        except Exception as e:
            logger.error(f"Failed to create clip placeholder: {e}")
def ini_args():
    import args_manager
    if not platform.system() == "Darwin" and args_manager.args.disable_backend:
        args_manager.args.always_cpu = 2
    return args_manager.args


def is_ipynb():
    return True if 'ipykernel' in sys.modules and hasattr(sys, '_jupyter_kernel') else False


def download_models(default_model, previous_default_models, checkpoint_downloads, embeddings_downloads, lora_downloads, vae_downloads):
    from modules.model_loader import load_file_from_url

    vae_approx_filenames = [
        ('xlvaeapp.pth', 'https://huggingface.co/lllyasviel/misc/resolve/main/xlvaeapp.pth'),
        ('vaeapp_sd15.pth', 'https://huggingface.co/lllyasviel/misc/resolve/main/vaeapp_sd15.pt'),
        ('xl-to-v1_interposer-v4.0.safetensors',
        'https://huggingface.co/mashb1t/misc/resolve/main/xl-to-v1_interposer-v4.0.safetensors')
    ]

    for file_name, url in vae_approx_filenames:
        load_file_from_url(url=url, model_dir=config.paths_vae_approx[0], file_name=file_name)

    load_file_from_url(
        url='https://huggingface.co/lllyasviel/misc/resolve/main/fooocus_expansion.bin',
        model_dir=config.path_fooocus_expansion,
        file_name='pytorch_model.bin'
    )

    if shared.args.disable_preset_download:
        print('Skipped model download.')
        return default_model, checkpoint_downloads

    if not shared.args.always_download_new_model:
        if not os.path.isfile(shared.modelsinfo.get_file_path_by_name('checkpoints', default_model)):
            for alternative_model_name in previous_default_models:
                if os.path.isfile(shared.modelsinfo.get_file_path_by_name('checkpoints', alternative_model_name)):
                    print(f'You do not have [{default_model}] but you have [{alternative_model_name}].')
                    print(f'SimpAI_Studio will use [{alternative_model_name}] to avoid downloading new models, '
                          f'but you are not using the latest models.')
                    print('Use --always-download-new-model to avoid fallback and always get new models.')
                    checkpoint_downloads = {}
                    default_model = alternative_model_name
                    break

    for file_name, url in checkpoint_downloads.items():
        model_dir = os.path.dirname(shared.modelsinfo.get_file_path_by_name('checkpoints', file_name))
        load_file_from_url(url=url, model_dir=model_dir, file_name=os.path.basename(file_name))
    for file_name, url in embeddings_downloads.items():
        load_file_from_url(url=url, model_dir=config.paths_embeddings[0], file_name=file_name)
    for file_name, url in lora_downloads.items():
        model_dir = os.path.dirname(shared.modelsinfo.get_file_path_by_name('loras', file_name))
        load_file_from_url(url=url, model_dir=model_dir, file_name=os.path.basename(file_name))
    for file_name, url in vae_downloads.items():
        load_file_from_url(url=url, model_dir=config.paths_vae[0], file_name=file_name)

    return default_model, checkpoint_downloads

def download_required_assets():
    from modules.model_loader import load_file_from_url

    vae_approx_filenames = [
        ('xlvaeapp.pth', 'https://huggingface.co/lllyasviel/misc/resolve/main/xlvaeapp.pth'),
        ('vaeapp_sd15.pth', 'https://huggingface.co/lllyasviel/misc/resolve/main/vaeapp_sd15.pt'),
        ('xl-to-v1_interposer-v4.0.safetensors',
        'https://huggingface.co/mashb1t/misc/resolve/main/xl-to-v1_interposer-v4.0.safetensors')
    ]

    for file_name, url in vae_approx_filenames:
        load_file_from_url(url=url, model_dir=config.paths_vae_approx[0], file_name=file_name)

def is_port_available(port, host='127.0.0.1'):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((host, port))
            return True
    except Exception:
        return False

def find_available_port(start_port=7865, max_attempts=100, suppress_logging=False):
    excluded_ports = {7890, 8187, 8188, 8189, 8190}

    for i in range(max_attempts):
        port = start_port + i
        if port in excluded_ports:
            continue

        host = shared.args.listen if hasattr(shared.args, 'listen') else '127.0.0.1'

        if is_port_available(port, host):
            if not suppress_logging:
                if i > 0:
                    logger.info(f"端口 {start_port} 被占用，自动切换到端口: {port}")
                else:
                    logger.info(f"前端使用端口: {port}")
            return port

    return None

def reset_env_args():
    shared.sysinfo = json.loads(shared.token.get_sysinfo().to_json())
    shared.sysinfo.update(dict(did=shared.token.get_sys_did()))

    if _launch_arg_was_set('--location'):
        shared.sysinfo["location"] = args.location

    if shared.sysinfo["location"] == 'CN':
        os.environ['HF_MIRROR'] = 'hf-mirror.com'
        os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'
        if not _launch_arg_was_set('--language'):
            shared.args.language='cn'

    if not _launch_arg_was_set('--listen'):
        if is_ipynb():
            shared.args.listen = '127.0.0.1'
        else:
            from enhanced.simpleai import is_fake_or_suspicious_ip, get_best_local_ip
            local_ip = shared.sysinfo["local_ip"]
            if is_fake_or_suspicious_ip(local_ip):
                best_ip = get_best_local_ip()
                if best_ip != '127.0.0.1':
                    logger.info(f"检测到 Fake IP ({local_ip})，切换到本地 IP: {best_ip}")
                    shared.args.listen = best_ip
                else:
                    shared.args.listen = local_ip
            else:
                shared.args.listen = local_ip
    if not _launch_arg_was_set('--port'):
        shared.args.port = shared.sysinfo["local_port"]

    if is_local_mode():
        if not _launch_arg_was_set('--listen'):
            shared.args.listen = '127.0.0.1'
        if not _launch_arg_was_set('--port'):
            shared.args.port = 8186

    host = shared.args.listen
    if not is_port_available(shared.args.port, host):
        available_port = find_available_port(shared.args.port + 1, suppress_logging=True)
        if available_port:
            logger.info(f"端口 {shared.args.port} 被占用，自动切换到: {available_port}")
            shared.args.port = available_port
    else:
        if _launch_arg_was_set('--port'):
            logger.info(f"使用指定的前端端口: {shared.args.port}")
        else:
            logger.info(f"使用默认前端端口: {shared.args.port}")
    if shared.args.node_type and shared.args.node_type != "online" and not _launch_arg_was_set('--listen'):
        shared.sysinfo["local_ip"] = '127.0.0.1'
        shared.args.listen = '127.0.0.1'

    from enhanced.simpleai import reset_simpleai_args
    reset_simpleai_args()

shared.args = ini_args()
shared.token, shared.sysinfo = init_base_environment()

if shared.args.gpu_device_id is not None:
    os.environ['CUDA_VISIBLE_DEVICES'] = str(shared.args.gpu_device_id)
    logger.info(f"Set device to: {shared.args.gpu_device_id}")

if shared.sysinfo["gpu_memory"]<4000 and not shared.args.disable_backend:
    logger.info(f'The GPU memory capacity of the system is too small to run the latest models such as Flux, SD3m, Kolors, and HyDiT properly, and the Comfyd engine will be automatically disabled.')
    logger.info(f'系统GPU显存容量太小，或是检测不到GPU实际容量，可能是操作系统阻止或需要升级硬件。')
    logger.info(f'有任何疑问可到QQ群交流: 1005085136')
    shared.args.async_cuda_allocation = False
    shared.args.disable_async_cuda_allocation = True

if shared.args.async_cuda_allocation:
    env_var = os.environ.get('PYTORCH_CUDA_ALLOC_CONF', '')
    alloc_options = [
        option for option in env_var.split(',')
        if option.strip() and option.partition(':')[0].strip() != 'backend'
    ]
    os.environ['PYTORCH_CUDA_ALLOC_CONF'] = ','.join(alloc_options + ['backend:cudaMallocAsync'])

# The allocator backend is selected when PyTorch's native libraries are loaded.
import torch

shared.token, shared.sysinfo = check_base_environment()

prepare_environment()

try:
    from forge_neo.tipo_runtime import ensure_tipo_kgen_startup

    ensure_tipo_kgen_startup(python_executable=python)
except Exception as exc:
    logger.warning(f"TIPO dependency bootstrap failed: {type(exc).__name__}: {exc}")


shared.upstream_did = shared.token.get_upstream_did()

shared.upstream_did = '' if shared.args.node_type is not None and shared.args.node_type!='online' else shared.upstream_did
logger.debug(f'local_did/本地标识: {shared.token.get_sys_did()}')
logger.debug(f'nickname/用户昵称: {shared.token.get_guest_user_context().get_nickname()}, user_did/身份标识: {shared.token.get_guest_did()}')

if shared.args.node_type is not None:
    shared.token.reset_node_mode(shared.args.node_type)

if shared.args.reset_admin is not None:
    shared.token.reset_admin(shared.args.reset_admin)

launch_runtime_profile = detect_runtime_profile(torch)
if (
    launch_runtime_profile.profile_name != "nvidia_cuda"
    and not _launch_arg_was_set('--async-cuda-allocation')
    and not _launch_arg_was_set('--disable-async-cuda-allocation')
):
    shared.args.async_cuda_allocation = False
    shared.args.disable_async_cuda_allocation = True
    logger.info(
        f"Detected non-NVIDIA launch profile ({_runtime_profile_summary(launch_runtime_profile)}); "
        "defaulting to disable async cuda allocation in launcher."
    )

from modules import config
from modules.temp_cleanup import cleanup_temp_directory_on_launch
from modules.hash_cache import init_cache
os.environ["U2NET_HOME"] = config.paths_inpaint[0]
os.environ["BERT_HOME"] = config.paths_llms[0]
os.environ['GRADIO_TEMP_DIR'] = config.temp_path

if shared.args.hf_mirror is not None :
    os.environ['HF_MIRROR'] = str(shared.args.hf_mirror)
    logger.info(f"Set hf_mirror to:{shared.args.hf_mirror}")

if config.temp_path_cleanup_on_launch:
    cleanup_result = cleanup_temp_directory_on_launch(config.temp_path, config.temp_path_cleanup_interval_days)
    logger.info(
        "[Cleanup] Temporary media / 临时素材清理: status=%s, interval_days=%s, deleted=%s, retained=%s, errors=%s",
        cleanup_result["status"], config.temp_path_cleanup_interval_days,
        cleanup_result["deleted_files"], cleanup_result["retained_files"], cleanup_result["errors"],
    )

simpai_runtime_version = version.get_simpai_ver()
pyhash_key = shared.token.get_pyhash_key(simpai_runtime_version, comfy_version.version, simpai_runtime_version)
reset_env_args()
env_ready_code = shared.token.check_ready(simpai_runtime_version, comfy_version.version, simpai_runtime_version, config.path_models_root)
logger.info(f'Env_ready_code: {env_ready_code}')

if not shared.args.disable_backend:
    try:
        download_required_assets()
    except Exception as e:
        logger.error(f"下载必要资源失将在下次启动重试: {e}")

config.update_files()
init_cache(config.model_filenames, config.paths_checkpoints, config.lora_filenames, config.paths_loras)
create_placeholder_files()
from webui import *
