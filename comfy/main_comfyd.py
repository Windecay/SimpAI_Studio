import argparse
import os
import sys
import platform
root = os.path.dirname(os.path.abspath(__file__))
sys.path.append(root)
script_dir = os.path.dirname(os.path.abspath(__file__))
target_dir = os.path.abspath(os.path.join(script_dir, '..'))
os.chdir(target_dir)
_gpu_channel = os.environ.pop("SIMPAI_COMFYD_GPU_CHANNEL", "")
_gpu_host = None
if _gpu_channel:
    import importlib.util
    _gpu_spec = importlib.util.spec_from_file_location(
        "simpai_comfyd_gpu", os.path.join(target_dir, "modules", "strata_shared.py"))
    _gpu_host = importlib.util.module_from_spec(_gpu_spec)
    _gpu_spec.loader.exec_module(_gpu_host)
    _gpu_host.configure(_gpu_channel)
del _gpu_channel
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)


def _load_llama_cpp_runtime_helpers():
    import importlib.util

    module_path = os.path.join(target_dir, "modules", "llama_cpp_runtime.py")
    spec = importlib.util.spec_from_file_location("simpai_llama_cpp_runtime", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load llama.cpp runtime helpers: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return (
        module.LLAMA_CPP_RUNTIME_VERSION,
        module.llama_cpp_runtime_verification_error,
        module.llama_cpp_version_matches,
        module.select_llama_cpp_wheel,
    )


(
    LLAMA_CPP_RUNTIME_VERSION,
    llama_cpp_runtime_verification_error,
    llama_cpp_version_matches,
    select_llama_cpp_wheel,
) = _load_llama_cpp_runtime_helpers()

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


def _pip_env():
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    env["PIP_USER"] = "0"
    env["PIP_PROGRESS_BAR"] = "raw"
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


def _torch_package_dirs_noimport():
    try:
        import importlib.util
        torch_spec = importlib.util.find_spec("torch")
        if torch_spec is None:
            return []
        return [os.path.abspath(folder) for folder in torch_spec.submodule_search_locations or []]
    except Exception:
        return []


def _torch_version_noimport():
    try:
        for folder in _torch_package_dirs_noimport():
            version_path = os.path.join(folder, "version.py")
            if not os.path.isfile(version_path):
                continue
            import importlib.util
            spec = importlib.util.spec_from_file_location("simpai_torch_version", version_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return str(getattr(module, "__version__", ""))
    except Exception:
        return ""
    return ""


def _torch_lib_dir_noimport():
    for folder in _torch_package_dirs_noimport():
        lib_dir = os.path.join(folder, "lib")
        if os.path.isdir(lib_dir):
            return lib_dir
    return ""


def _installed_package_version(package):
    try:
        import importlib.metadata
        return importlib.metadata.version(package)
    except Exception:
        return None


def _installed_onnxruntime_cuda_info():
    import json
    import re
    import subprocess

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
            [sys.executable, "-s", "-X", "utf8", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_pip_env(),
            timeout=60,
        )
    except Exception:
        return {}

    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    info = {}
    for line in output.splitlines():
        if not line.startswith(ORT_CUDA13_INFO_PREFIX):
            continue
        try:
            info = json.loads(line[len(ORT_CUDA13_INFO_PREFIX):])
        except Exception:
            info = {}
        break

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


def _onnxruntime_cuda13_install_commands():
    commands = []
    if ORT_CUDA13_WHEEL_URL:
        commands.append((
            "ModelScope wheel",
            [
                sys.executable,
                "-s",
                "-m",
                "pip",
                "install",
                "--pre",
                "--no-deps",
                "--force-reinstall",
                ORT_CUDA13_WHEEL_URL,
            ],
        ))
    commands.append((
        "ONNX Runtime nightly index",
        [
            sys.executable,
            "-s",
            "-m",
            "pip",
            "install",
            "--pre",
            "--no-deps",
            "--force-reinstall",
            "--index-url",
            ORT_CUDA13_INDEX_URL,
            ORT_CUDA13_PACKAGE,
        ],
    ))
    return commands


def install_onnxruntime_gpu_cuda13_for_comfyd():
    torch_version = _torch_version_noimport()
    if "+cu130" not in torch_version:
        return None

    if _onnxruntime_cuda13_ready():
        return None

    import subprocess

    print("[Comfyd] Installing ONNX Runtime GPU CUDA 13.")
    subprocess.run(
        [sys.executable, "-s", "-m", "pip", "uninstall", "-y", "onnxruntime", "onnxruntime-gpu"],
        check=False,
        env=_pip_env(),
    )
    for source_name, command in _onnxruntime_cuda13_install_commands():
        print(f"[Comfyd] Trying ONNX Runtime GPU CUDA 13 source: {source_name}")
        result = subprocess.run(command, check=False, env=_pip_env())
        if result.returncode != 0:
            print(f"[Comfyd] ONNX Runtime GPU CUDA 13 source failed: {source_name}")
            continue
        if _onnxruntime_cuda13_ready():
            print(f"[Comfyd] ONNX Runtime GPU CUDA 13 is ready from {source_name}.")
            return None
        print(f"[Comfyd] ONNX Runtime GPU CUDA 13 source is not ready after install: {source_name}")
    print("[Comfyd] ONNX Runtime GPU CUDA 13 wheel is not ready after install.")
    return None


def _llama_cpp_runtime_probe_for_comfyd():
    import json
    import subprocess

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
    probe_env = _pip_env()
    if platform.system() == "Windows":
        torch_lib = _torch_lib_dir_noimport()
        if torch_lib:
            current_path = probe_env.get("PATH", "")
            probe_env["PATH"] = torch_lib + (os.pathsep + current_path if current_path else "")
    try:
        result = subprocess.run(
            [sys.executable, "-s", "-X", "utf8", "-c", code],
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


def _cleanup_legacy_llama_cpp_wheel_cache_for_comfyd():
    cache_dir = os.path.join(target_dir, "cache", "llama_cpp")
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
            print(f"[Comfyd] Could not remove legacy llama.cpp wheel cache / 无法清理旧 llama.cpp wheel 缓存: {path} / {exc}")
    try:
        os.rmdir(cache_dir)
    except OSError:
        pass


def install_llama_cpp_runtime_for_comfyd():
    if os.environ.get("SIMPAI_SKIP_LLAMA_CPP_RUNTIME", "").strip().lower() in {"1", "true", "yes"}:
        print("[Comfyd] llama.cpp runtime check skipped / 已跳过 llama.cpp 运行环境检查。")
        return False

    _cleanup_legacy_llama_cpp_wheel_cache_for_comfyd()
    torch_version = _torch_version_noimport()
    if "+cu" not in torch_version.lower():
        print("[Comfyd] NVIDIA CUDA runtime is unavailable; skipping llama.cpp CUDA wheel / 当前不是 NVIDIA CUDA 运行环境，已跳过 llama.cpp CUDA wheel。")
        return False

    artifact = select_llama_cpp_wheel()
    if not artifact:
        print(
            f"[Comfyd] No packaged llama.cpp {LLAMA_CPP_RUNTIME_VERSION} wheel for this platform / "
            f"当前平台没有可用的 llama.cpp {LLAMA_CPP_RUNTIME_VERSION} wheel: "
            f"system={platform.system()}, machine={platform.machine()}, Python={sys.version_info.major}.{sys.version_info.minor}"
        )
        return False

    installed_version = _installed_package_version("llama-cpp-python")
    if llama_cpp_version_matches(installed_version, artifact):
        probe = _llama_cpp_runtime_probe_for_comfyd()
        verification_error = llama_cpp_runtime_verification_error(installed_version, artifact, probe)
        if not verification_error:
            print(
                "[Comfyd] llama.cpp VLM runtime is ready / llama.cpp VLM 运行环境已就绪: "
                f"{installed_version} ({artifact['cuda_tag']})"
            )
            return True
        if (
            llama_cpp_version_matches(probe.get("version"), artifact)
            and probe.get("cuda_backend_present")
            and not probe.get("missing_handlers")
        ):
            print(
                "[Comfyd] llama.cpp CUDA backend failed to initialize; identical reinstall skipped / "
                "llama.cpp CUDA backend 初始化失败，已跳过相同 wheel 的重复安装: "
                f"{verification_error}"
            )
            return False
        print(
            "[Comfyd] llama.cpp runtime verification failed; reinstalling / "
            f"llama.cpp 运行环境检查失败，正在重新安装: {verification_error}"
        )
    else:
        print(
            "[Comfyd] Updating llama.cpp VLM runtime / 正在更新 llama.cpp VLM 运行环境: "
            f"{installed_version or 'missing'} -> {artifact['version']}"
        )

    import subprocess

    install_url = f"{artifact['url']}#sha256={artifact['sha256']}"
    command = [
        sys.executable,
        "-s",
        "-m",
        "pip",
        "install",
        "--no-deps",
        "--force-reinstall",
        "--no-cache-dir",
        install_url,
    ]
    result = subprocess.run(command, check=False, env=_pip_env())
    if result.returncode != 0:
        print(
            "[Comfyd] llama.cpp VLM runtime installation failed / llama.cpp VLM 运行环境安装失败: "
            f"exit_code={result.returncode}"
        )
        return False

    installed_version = _installed_package_version("llama-cpp-python")
    probe = _llama_cpp_runtime_probe_for_comfyd()
    verification_error = llama_cpp_runtime_verification_error(installed_version, artifact, probe)
    if verification_error:
        print(
            "[Comfyd] llama.cpp VLM runtime verification failed / llama.cpp VLM 运行环境安装后检查失败: "
            f"version={installed_version}, expected={artifact['version']}, error={verification_error}"
        )
        return False

    print(
        "[Comfyd] llama.cpp VLM runtime installed / llama.cpp VLM 运行环境安装完成: "
        f"{installed_version}"
    )
    return True


def _load_package_index_router():
    import importlib.util

    module_path = os.path.join(target_dir, "modules", "package_index_router.py")
    spec = importlib.util.spec_from_file_location("simpai_package_index_router", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load package index router: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.install_with_routing


def install_requirements_sequential():
    requirements_path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "requirements.txt")
    if not os.path.isfile(requirements_path):
        return None

    import importlib.metadata

    try:
        import packaging.requirements
        import packaging.version
    except Exception as e:
        print(f"[Comfyd] requirements check skipped (packaging missing): {e}")
        return None

    python_exe = sys.executable
    timeout_seconds = int(os.environ.get("COMFY_REQUIREMENTS_INSTALL_TIMEOUT", "300"))
    index_url = os.environ.get("INDEX_URL", "https://mirrors.aliyun.com/pypi/simple")
    extra_index_url = os.environ.get("EXTRA_INDEX_URL", "https://pypi.tuna.tsinghua.edu.cn/simple")
    install_with_routing = _load_package_index_router()

    force_reinstall_names = set()
    try:
        importlib.metadata.version('aiohttp')
    except importlib.metadata.PackageNotFoundError:
        force_reinstall_names.add("aiohttp")
    except Exception:
        force_reinstall_names.add("aiohttp")

    def is_requirement_satisfied(req_line: str) -> bool:
        try:
            req = packaging.requirements.Requirement(req_line)
            if req.marker and not req.marker.evaluate():
                return True
            if req.name in force_reinstall_names:
                return False
            installed_version = importlib.metadata.version(req.name)
            if not req.specifier:
                return True
            return req.specifier.contains(packaging.version.parse(installed_version), prereleases=True)
        except importlib.metadata.PackageNotFoundError:
            return False
        except Exception:
            return False

    requirements_to_install = []
    with open(requirements_path, "r", encoding="utf8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#"):
                continue
            if line.startswith(("--", "-r ")):
                continue
            if "#" in line:
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
            if not is_requirement_satisfied(line):
                try:
                    req = packaging.requirements.Requirement(line)
                    requirements_to_install.append((line, req.name in force_reinstall_names))
                except Exception:
                    requirements_to_install.append((line, False))

    if not requirements_to_install:
        return None

    for req_line, force_reinstall in requirements_to_install:
        pip_args = ["install", "-U", "--upgrade-strategy", "only-if-needed"]
        if force_reinstall:
            pip_args.append("--force-reinstall")
        pip_args.append(req_line)
        no_user_site = sys.flags.no_user_site or "python_embeded" in python_exe or "python_embedded" in python_exe
        if not install_with_routing(
            pip_args, primary_url=index_url, extra_url=extra_index_url,
            python=python_exe, python_args=("-s",) if no_user_site else (),
            env=_pip_env(), cwd=target_dir, download_timeout=timeout_seconds,
            description=f"[Comfyd] {req_line}",
        ):
            print(f"[Comfyd] 依赖安装失败 / Requirement install failed: {req_line}")

    return None

if __name__ == "__main__":
    try:
        install_requirements_sequential()
    except Exception as e:
        print(f"[Comfyd] Requirements install step failed: {e}")
    try:
        install_onnxruntime_gpu_cuda13_for_comfyd()
    except Exception as e:
        print(f"[Comfyd] ONNX Runtime CUDA 13 install step failed: {e}")
    try:
        install_llama_cpp_runtime_for_comfyd()
    except Exception as e:
        print(f"[Comfyd] llama.cpp runtime install step failed / llama.cpp 运行环境安装步骤失败: {e}")

def _comfyd_compiler_args(argv):
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    compiler = parser.add_mutually_exclusive_group()
    compiler.add_argument("--enable-comfy-compiler", action="store_true")
    compiler.add_argument("--disable-comfy-compiler", action="store_true")
    options, remaining = parser.parse_known_args(argv)
    if options.disable_comfy_compiler:
        remaining.append("--disable-comfy-compiler")
    return remaining


# Apply before Comfy parses flags so its CUDA graph settings stay consistent.
sys.argv[1:] = _comfyd_compiler_args(sys.argv[1:])

import comfy.options
comfy.options.enable_args_parsing()

from comfy.cli_args import args, enables_dynamic_vram, get_console_log_level, get_file_log_outputs, vram_headroom_defaulted

if args.list_feature_flags:
    import json
    from comfy_api.feature_flags import CLI_FEATURE_FLAG_REGISTRY
    print(json.dumps(CLI_FEATURE_FLAG_REGISTRY, indent=2))  # noqa: T201
    raise SystemExit(0)

import importlib.util
import shutil
import importlib.metadata
import folder_paths
import time
from app import governance
from app.logger import setup_logger
from app.database.db import dependencies_available, get_database_url, get_default_database_url, get_db_path, init_db, lock_holder_db_path, missing_dependencies
from app.assets.event_log import error_kind
from utils.install_util import get_missing_requirements_message
from app.assets.lifecycle import cleanup_temp_filesystem
import itertools
import utils.extra_config
import simpai_extra_paths
from utils.mime_types import init_mime_types
import faulthandler
import logging
import signal
import sys
from comfy_execution.progress import get_progress_state
from comfy_execution.utils import get_executing_context
from comfy_api import feature_flags
import app.agent_host

if __name__ == "__main__":
    os.environ['TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['DO_NOT_TRACK'] = '1'

console_log_level = get_console_log_level(args.verbose)
file_log_outputs = get_file_log_outputs(args.verbose)
setup_logger(log_level=console_log_level, file_outputs=file_log_outputs, use_stdout=args.log_stdout)

if __name__ == "__main__":
    import cuda_malloc

    if (
        os.name == "nt"
        and args.cuda_device is None
        and args.default_device is None
        and os.environ.get("CUDA_VISIBLE_DEVICES") is None
    ):
        os.environ["CUDA_VISIBLE_DEVICES"] = "0"
        logging.warning("Windows defaults to single GPU mode due to an NVIDIA issue; use --cuda-device all to enable all GPUs. / Windows 因 NVIDIA 相关问题默认使用单 GPU；使用 --cuda-device all 可启用所有 GPU。")

    if args.enable_asset_hashing and args.disable_assets:
        logging.warning("--enable-asset-hashing is ignored while assets are disabled; use --enable-assets without --disable-assets. / 当前未启用资源库，--enable-asset-hashing 不生效；请使用 --enable-assets，并移除 --disable-assets。")

    if args.disable_api_nodes:
        logging.warning("--disable-api-nodes is deprecated and currently behaves like --offline. Use --offline or --disable-partner-nodes. / --disable-api-nodes 已弃用，当前等同于 --offline；请使用 --offline 或 --disable-partner-nodes。")

faulthandler.enable(file=sys.stderr, all_threads=args.debug_hang)
if __name__ == "__main__" and args.debug_hang:
    dumping_traceback = False

    def dump_traceback_on_sigint(signum, frame):
        global dumping_traceback
        if dumping_traceback:
            raise KeyboardInterrupt
        dumping_traceback = True
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, dump_traceback_on_sigint)

import comfy_aimdo.control

if enables_dynamic_vram():
    simple_vram_headroom = None if args.reserve_vram is None else int(args.reserve_vram * 1024 ** 3)
    comfy_aimdo.control.init(simple_vram_headroom=simple_vram_headroom, nvml_pressure=not args.disable_nvml_pressure)

if os.name == "nt":
    os.environ['MIMALLOC_PURGE_DELAY'] = '0'

if __name__ == "__main__":
    os.environ['TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL'] = '1'
    if args.default_device is not None and args.cuda_device != "all":
        default_dev = args.default_device
        devices = list(range(32))
        devices.remove(default_dev)
        devices.insert(0, default_dev)
        devices = ','.join(map(str, devices))
        os.environ['CUDA_VISIBLE_DEVICES'] = str(devices)
        os.environ['HIP_VISIBLE_DEVICES'] = str(devices)

    if args.cuda_device == "all":
        logging.info("Set cuda devices to all")
    elif args.cuda_device is not None:
        os.environ['CUDA_VISIBLE_DEVICES'] = str(args.cuda_device)
        os.environ['HIP_VISIBLE_DEVICES'] = str(args.cuda_device)
        os.environ["ASCEND_RT_VISIBLE_DEVICES"] = str(args.cuda_device)
        logging.info("Set cuda device to: {}".format(args.cuda_device))

    if args.oneapi_device_selector is not None:
        os.environ['ONEAPI_DEVICE_SELECTOR'] = args.oneapi_device_selector
        logging.info("Set oneapi device selector to: {}".format(args.oneapi_device_selector))

    if args.deterministic:
        if 'CUBLAS_WORKSPACE_CONFIG' not in os.environ:
            os.environ['CUBLAS_WORKSPACE_CONFIG'] = ":4096:8"

    if "rocm" in cuda_malloc.get_torch_version_noimport():
        os.environ['OCL_SET_SVM_SIZE'] = '4194304'  # 4TB. Much larger than the ROCM 64GB/256GB defaults for Aimdos liberal VA use


def handle_comfyui_manager_unavailable():
    manager_req_path = os.path.join(os.path.dirname(os.path.abspath(folder_paths.__file__)), "manager_requirements.txt")
    uv_available = shutil.which("uv") is not None

    pip_cmd = f"{sys.executable} -m pip install -r {manager_req_path}"
    msg = f"\n\nTo use the `--enable-manager` feature, the `comfyui-manager` package must be installed first.\ncommand:\n\t{pip_cmd}"
    if uv_available:
        msg += f"\nor using uv:\n\tuv pip install -r {manager_req_path}"
    msg += "\n"
    logging.warning(msg)
    args.enable_manager = False


def write_simpai_extra_model_paths_from_config(yaml_path):
    return simpai_extra_paths.write_simpai_extra_model_paths_from_config(yaml_path)


if args.enable_agent:
    logging.info("[agent-event] flag_enabled")
    app.agent_host.load()


def apply_custom_paths():
    # extra model paths
    extra_model_paths_config_path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "extra_model_paths.yaml")
    write_simpai_extra_model_paths_from_config(extra_model_paths_config_path)
    if os.path.isfile(extra_model_paths_config_path):
        utils.extra_config.load_extra_path_config(extra_model_paths_config_path)

    if args.extra_model_paths_config:
        for config_path in itertools.chain(*args.extra_model_paths_config):
            utils.extra_config.load_extra_path_config(config_path)

    # --base-directory
    if args.base_directory:
        logging.info(f"Setting base directory to: {folder_paths.base_path}")

    # --models-directory
    if args.models_directory:
        logging.info(f"Setting models directory to: {folder_paths.models_dir}")

    # --output-directory, --input-directory, --user-directory
    if args.output_directory:
        output_dir = os.path.abspath(args.output_directory)
        # 检查目录是否存在，如果不存在则创建
        if not os.path.exists(output_dir):
            try:
                os.makedirs(output_dir)
                logging.info(f"Created output directory: {output_dir}")
            except Exception as e:
                logging.error(f"Failed to create output directory {output_dir}: {e}")
        logging.info(f"Setting output directory to: {output_dir}")
        folder_paths.set_output_directory(output_dir)
    # These are the default folders that checkpoints, clip and vae models will be saved to when using CheckpointSave, etc.. nodes
    folder_paths.add_model_folder_path("checkpoints", os.path.join(folder_paths.get_output_directory(), "checkpoints"))
    folder_paths.add_model_folder_path("clip", os.path.join(folder_paths.get_output_directory(), "clip"))
    folder_paths.add_model_folder_path("vae", os.path.join(folder_paths.get_output_directory(), "vae"))
    folder_paths.add_model_folder_path("diffusion_models", os.path.join(folder_paths.get_output_directory(), "diffusion_models"))
    folder_paths.add_model_folder_path("loras", os.path.join(folder_paths.get_output_directory(), "loras"))

    if args.input_directory:
        input_dir = os.path.abspath(args.input_directory)
        logging.info(f"Setting input directory to: {input_dir}")
        folder_paths.set_input_directory(input_dir)

    if args.previews_directory:
        previews_dir = os.path.abspath(args.previews_directory)
        logging.info(f"Setting previews directory / 预览目录: {previews_dir}")
        folder_paths.set_previews_directory(previews_dir)

    if args.user_directory:
        user_dir = os.path.abspath(args.user_directory)
        logging.info(f"Setting user directory to: {user_dir}")
        folder_paths.set_user_directory(user_dir)


def _configure_comfyd_database():
    if args.database_url is not None or not dependencies_available():
        return
    args.database_url = get_default_database_url("comfyd.db")
    logging.info("Comfyd asset database: %s", get_db_path())


def execute_prestartup_script():
    if args.disable_all_custom_nodes and len(args.whitelist_custom_nodes) == 0:
        return

    def execute_script(script_path):
        module_name = os.path.splitext(script_path)[0]
        try:
            spec = governance.pack_module_spec(module_name, script_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return True
        except Exception as e:
            logging.error(f"Failed to execute startup-script: {script_path} / {e}")
        return False

    node_paths = folder_paths.get_folder_paths("custom_nodes")
    node_prestartup_times = []
    for custom_node_path in node_paths:
        possible_modules = os.listdir(custom_node_path)

        for possible_module in possible_modules:
            module_path = os.path.join(custom_node_path, possible_module)
            if os.path.isfile(module_path) or module_path.endswith(".disabled") or module_path == "__pycache__":
                continue

            if args.enable_manager:
                if comfyui_manager.should_be_disabled(module_path):
                    continue

            refusal = governance.pack_refusal(module_path)
            if refusal is not None:
                logging.warning(refusal)
                continue

            script_path = os.path.join(module_path, "prestartup_script.py")
            if os.path.exists(script_path):
                if args.disable_all_custom_nodes and possible_module not in args.whitelist_custom_nodes:
                    logging.info(f"Prestartup Skipping {possible_module} due to disable_all_custom_nodes and whitelist_custom_nodes")
                    continue
                time_before = time.perf_counter()
                success = execute_script(script_path)
                node_prestartup_times.append((time.perf_counter() - time_before, module_path, success))
    if len(node_prestartup_times) > 0:
        logging.info("\nPrestartup times for custom nodes:")
        for n in sorted(node_prestartup_times):
            if n[2]:
                import_message = ""
            else:
                import_message = " (PRESTARTUP FAILED)"
            logging.info("{:6.1f} seconds{}: {}".format(n[0], import_message, n[1]))
        logging.info("")

governance.initialize()
apply_custom_paths()
_configure_comfyd_database()
init_mime_types()

if args.enable_manager:
    if importlib.util.find_spec("comfyui_manager"):
        import comfyui_manager

        if not comfyui_manager.__file__ or not comfyui_manager.__file__.endswith('__init__.py'):
            handle_comfyui_manager_unavailable()
    else:
        handle_comfyui_manager_unavailable()

if args.enable_manager:
    comfyui_manager.prestartup()

execute_prestartup_script()

# Main code
import asyncio
import shutil
import threading
import gc

if 'torch' in sys.modules:
    logging.warning("WARNING: Potential Error in code: Torch already imported, torch should never be imported before this point.")


import comfy.utils

import execution
import server
from app.assets.manager import AssetManager, default_asset_manager
from protocol import BinaryEventTypes
import nodes
import comfy.model_management
import torch
import comfyui_version
import app.logger
import hook_breaker_ac10a0

import comfy.memory_management
import comfy.model_patcher


def dynamic_vram_supported():
    if comfy.model_management.is_nvidia():
        return True
    if comfy.model_management.is_amd():
        if comfy.model_management.rocm_version >= (7, 14):
            return True
    return False


def _comfyd_aimdo_devices():
    auto_headroom = (os.name == "nt" and vram_headroom_defaulted and args.reserve_vram is None
                     and not args.disable_comfy_compiler and comfy.model_management.is_nvidia())
    devices = []
    for device in comfy.model_management.get_all_torch_devices():
        headroom = int(args.vram_headroom * 1024 ** 3)
        if auto_headroom:
            headroom = min(comfy.model_management.get_total_memory(device) // 16, 2 * 1024 ** 3)
            logging.info("Requesting %d MiB extra DynamicVRAM headroom for %s (compiler auto)", headroom // 1024 ** 2, device)
        devices.append((device.index, headroom))
    return devices


if args.enable_dynamic_vram or (enables_dynamic_vram() and dynamic_vram_supported()):
    if (not args.enable_dynamic_vram) and (comfy.model_management.torch_version_numeric < (2, 8)):
        logging.warning("Unsupported Pytorch detected. DynamicVRAM support requires Pytorch version 2.8 or later (2.12+ is recommended). Falling back to legacy ModelPatcher. VRAM estimates may be unreliable especially on Windows")
    else:
        aimdo_devices = _comfyd_aimdo_devices()
        try:
            aimdo_initialized = comfy_aimdo.control.init_devices(aimdo_devices)
        except TypeError:
            # comfy-aimdo 0.4.9 protocol.
            logging.warning("This comfy-aimdo version does not support per-device VRAM headroom")
            aimdo_initialized = comfy_aimdo.control.init_devices(device_id for device_id, _ in aimdo_devices)

        if aimdo_initialized:
            if console_log_level == 'DEBUG':
                comfy_aimdo.control.set_log_debug()
            elif console_log_level == 'DETAIL':
                try:
                    comfy_aimdo.control.set_log_detail()
                except AttributeError:
                    comfy_aimdo.control.set_log_info()
            elif console_log_level == 'CRITICAL':
                comfy_aimdo.control.set_log_critical()
            elif console_log_level == 'ERROR':
                comfy_aimdo.control.set_log_error()
            elif console_log_level == 'WARNING':
                comfy_aimdo.control.set_log_warning()
            else: #INFO
                comfy_aimdo.control.set_log_info()

            comfy.model_patcher.CoreModelPatcher = comfy.model_patcher.ModelPatcherDynamic
            comfy.memory_management.aimdo_enabled = True
            logging.info("DynamicVRAM support detected and enabled")
        else:
            logging.warning("No working comfy-aimdo install detected. DynamicVRAM support disabled. Falling back to legacy ModelPatcher. VRAM estimates may be unreliable especially on Windows")


def cuda_malloc_warning():
    device = comfy.model_management.get_torch_device()
    device_name = comfy.model_management.get_torch_device_name(device)
    cuda_malloc_warning = False
    if "cudaMallocAsync" in device_name:
        for b in cuda_malloc.blacklist:
            if b in device_name:
                cuda_malloc_warning = True
        if cuda_malloc_warning:
            logging.warning("\nWARNING: this card most likely does not support cuda-malloc, if you get \"CUDA error\" please run ComfyUI with: --disable-cuda-malloc\n")

def prompt_worker(q, server_instance, asset_manager):
    cache_ram = 0
    cache_ram_inactive = 0
    if not args.cache_classic and not args.cache_none and args.cache_lru <= 0:
        cache_ram = min(10.0, max(2.0, comfy.model_management.total_ram * 0.10 / 1024.0))
        cache_ram_inactive = min(128.0, comfy.model_management.total_ram / 1024.0)
        if len(args.cache_ram) > 0:
            cache_ram = args.cache_ram[0]
        if len(args.cache_ram) > 1:
            cache_ram_inactive = args.cache_ram[1]

    cache_type = execution.CacheType.RAM_PRESSURE
    if args.cache_classic:
        cache_type = execution.CacheType.CLASSIC
    elif args.cache_lru > 0:
        cache_type = execution.CacheType.LRU
    elif args.cache_none:
        cache_type = execution.CacheType.NONE

    e = execution.PromptExecutor(server_instance, cache_type=cache_type, cache_args={ "lru" : args.cache_lru, "ram" : cache_ram, "ram_inactive" : cache_ram_inactive }, asset_manager=asset_manager )
    q.interrupt_prompt = e.interrupt
    with torch.inference_mode():
        asyncio.run(prompt_worker_loop(q, server_instance, asset_manager, e))


async def prompt_worker_loop(q, server_instance, asset_manager, e):
    current_time: float = 0.0
    last_gc_collect = 0
    need_gc = False
    gc_collect_interval = 10.0
    background_scan_paused = False
    running = set()
    gpu_lease = None
    gpu_host = getattr(server_instance, "simpai_gpu_host", None)
    displaced_engine = False
    returning = set()
    server_instance.simpai_returning_gpu = returning
    changed = asyncio.Event()
    loop = asyncio.get_running_loop()
    q.on_change = lambda: loop.call_soon_threadsafe(changed.set)

    async def run_prompt(item, item_id):
        execution_start_time = time.perf_counter()
        prompt_id = item[1]
        server_instance.workflow_metadata[prompt_id] = item[3].get("workflow_metadata", {})

        sensitive = item[5]
        extra_data = item[3].copy()
        for key in sensitive:
            extra_data[key] = sensitive[key]
        previews = getattr(server_instance, "simpai_previews", None)
        if extra_data.pop("simpai_sampling_preview", False) is True and previews:
            previews.start(prompt_id)

        try:
            try:
                if torch.cuda.is_available() and torch.backends.cudnn.is_available() and torch.backends.cudnn.benchmark:
                    logging.info("Forcing torch.backends.cudnn.benchmark = False before prompt execution.")
                    torch.backends.cudnn.benchmark = False
            except Exception:
                pass

            run = await e.execute_async(item[2], prompt_id, extra_data, item[4])
            try:
                if torch.cuda.is_available() and torch.backends.cudnn.is_available() and torch.backends.cudnn.benchmark:
                    logging.warning("torch.backends.cudnn.benchmark was re-enabled during prompt execution. Forcing it back to False.")
                    torch.backends.cudnn.benchmark = False
            except Exception:
                pass

            remove_sensitive = lambda prompt: prompt[:5] + prompt[6:]
            q.task_done(item_id,
                        run.history_result,
                        status=execution.PromptQueue.ExecutionStatus(
                            status_str='success' if run.success else 'error',
                            completed=run.success,
                            messages=run.status_messages), process_item=remove_sensitive)
            if q.get_tasks_remaining() == 0:
                asset_manager.resume_background_scan()
            if run.client_id is not None:
                server_instance.send_sync("executing", {"node": None, "prompt_id": prompt_id}, run.client_id)
        finally:
            if previews:
                previews.finish(prompt_id)
            server_instance.workflow_metadata.pop(prompt_id)

        execution_time = time.perf_counter() - execution_start_time
        if execution_time > 600:
            execution_time = time.strftime("%H:%M:%S", time.gmtime(execution_time))
            logging.info(f"Prompt executed in {execution_time}")
        else:
            logging.info("Prompt executed in {:.2f} seconds".format(execution_time))

    while True:
        try:
            for task in [task for task in running if task.done()]:
                running.remove(task)
                need_gc = True
                task.result()

            # Returning the reservation alone leaves the diffusion weights on
            # the device, blocking the sleeping LLM's wake. Keep graph caches,
            # and only offload after the last concurrent workflow has finished.
            if not running and (displaced_engine or returning):
                try:
                    if not getattr(args, "cache_clear_on_finish", False):
                        comfy.model_management.unload_all_models()
                        comfy.model_management.soft_empty_cache()
                except Exception:
                    logging.warning("Could not release ComfyD GPU memory for local inference", exc_info=True)
                finally:
                    returning.clear()
                    displaced_engine = False
            if gpu_lease is not None and not running:
                gpu_lease.close()
                gpu_lease = None
            queue_item = None
            if len(running) < args.max_concurrent_workflows:
                await e.wait_for_start()
                if gpu_host and gpu_lease is None and q.get_tasks_remaining():
                    gpu_lease, displaced_engine = await asyncio.to_thread(gpu_host.reserve_backend)
                if not gpu_host or gpu_lease is not None:
                    queue_item = q.get(timeout=0)
                if queue_item is None and not running and gpu_lease is not None:
                    gpu_lease.close()
                    gpu_lease = None
                    displaced_engine = False
            if queue_item is not None:
                item, item_id = queue_item
                if item[3].get("simpai_return_gpu") is True:
                    returning.add(item[1])
                asset_manager.pause_background_scan()
                background_scan_paused = True
                task = asyncio.create_task(run_prompt(item, item_id))
                task.add_done_callback(lambda finished: changed.set())
                running.add(task)
                await asyncio.sleep(0)
                continue

            if running:
                await changed.wait()
                changed.clear()
                continue

            flags = q.get_flags()
            free_memory = flags.get("free_memory", False)

            if flags.get("unload_models", free_memory):
                comfy.model_management.unload_all_models()
                need_gc = True
                last_gc_collect = 0

            if free_memory:
                e.reset()
                need_gc = True
                last_gc_collect = 0

            if need_gc:
                current_time = time.perf_counter()
                if (current_time - last_gc_collect) > gc_collect_interval:
                    gc.collect()
                    comfy.model_management.soft_empty_cache()
                    last_gc_collect = current_time
                    need_gc = False
                    hook_breaker_ac10a0.restore_functions()

                    asset_manager.queue_output_scan()
                    asset_manager.resume_background_scan()
                    background_scan_paused = False

            timeout = 1000.0
            if need_gc:
                timeout = max(gc_collect_interval - (current_time - last_gc_collect), 0.0)
            try:
                await asyncio.wait_for(changed.wait(), timeout)
            except asyncio.TimeoutError:
                pass
            changed.clear()
        # Resume also when the worker exits before its delayed garbage collection.
        except BaseException:
            returning.clear()
            if gpu_lease is not None:
                gpu_lease.close()
            if background_scan_paused:
                try:
                    asset_manager.resume_background_scan()
                except Exception:
                    logging.exception("Failed to resume background asset scanning after prompt worker failure / 任务线程异常后无法恢复后台资源扫描")
            raise


async def run(server_instance, address='', port=8188, verbose=True, call_on_start=None):
    addresses = []
    for addr in address.split(","):
        addresses.append((addr, port))
    await asyncio.gather(
        server_instance.start_multi_address(addresses, call_on_start, verbose), server_instance.publish_loop()
    )

def hijack_progress(server_instance):
    def hook(value, total, preview_image, prompt_id=None, node_id=None):
        executing_context = get_executing_context()
        if prompt_id is None and executing_context is not None:
            prompt_id = executing_context.prompt_id
        if node_id is None and executing_context is not None:
            node_id = executing_context.node_id
        comfy.model_management.throw_exception_if_processing_interrupted()
        # The legacy last_prompt_id fallback may refer to a different concurrent run.
        if prompt_id is not None and preview_image is not None:
            previews = getattr(server_instance, "simpai_previews", None)
            if previews:
                previews.update(prompt_id, preview_image)
        if prompt_id is None:
            prompt_id = server_instance.last_prompt_id
        if node_id is None:
            node_id = server_instance.last_node_id
        progress = {"value": value, "max": total, "prompt_id": prompt_id, "node": node_id}
        registry = get_progress_state()
        registry.update_progress(node_id, value, total, preview_image)

        server_instance.send_sync("progress", progress, registry.client_id)
        if preview_image is not None:
            if isinstance(preview_image, tuple) and len(preview_image) >= 2 and preview_image[0] in ["WEBM", "MP4"]:
                server_instance.send_sync(BinaryEventTypes.PREVIEW_VIDEO, preview_image, registry.client_id)
            else:
                # Only send old method if client doesn't support preview metadata
                if not feature_flags.supports_feature(
                    server_instance.sockets_metadata,
                    registry.client_id,
                    "supports_preview_metadata",
                ):
                    server_instance.send_sync(
                        BinaryEventTypes.UNENCODED_PREVIEW_IMAGE,
                        preview_image,
                        registry.client_id,
                    )

    comfy.utils.set_progress_bar_global_hook(hook)

def setup_database(asset_manager):
    if not dependencies_available():
        return

    if not asset_manager.enabled:
        warn_if_database_in_use()
        asset_manager.startup()
        return

    try:
        init_db()
        asset_manager.startup()
    except Exception as e:
        failure, message = database_failure_message(e, get_database_url())
        if failure != "unsupported_url":
            logging.debug("Asset database startup failed", exc_info=True)
        stop_startup(failure, message)


WITHOUT_ASSETS = "Or start ComfyUI without the assets system: --disable-assets / 或使用 --disable-assets 关闭资源库后启动。"


def stop_startup(kind, message):
    logging.error(f"ASSETS_STARTUP_FAILED: {kind}\n{message}")
    sys.exit(74 if kind == "disk_io" else 1)  # EX_IOERR, also on Windows


def database_failure_message(error, db_url):
    if not (db_url.startswith("sqlite:///") or db_url == "sqlite://"):
        return "unsupported_url", ("--database-url must start with sqlite:///, like sqlite:///path/to/comfyui.db, "
                                   f"or be left out to use the default database.\n{WITHOUT_ASSETS}")
    location = get_db_path() if db_url.startswith("sqlite:///") else db_url
    kind = error_kind(error)
    detail = getattr(error, "orig", None) or error
    if "Could not acquire lock on database" in str(error):
        failure = "in_use"
        what = f"Another ComfyUI is already using this database: '{location}'."
        fix = "Close the other ComfyUI and start this one again. / 请关闭占用数据库的 ComfyUI 后重试。"
    elif kind in ("database_locked", "file_locked"):
        failure = "locked"
        what = f"The asset database '{location}' is locked by another program ({detail})."
        fix = "Close any program that has it open, such as another ComfyUI or a database viewer, and start again. / 请关闭占用数据库的程序后重试。"
    elif "Can't locate revision" in str(error):
        failure = "newer_revision"
        what = f"The asset database '{location}' was last used by a newer version of ComfyUI ({detail})."
        fix = "Update ComfyUI, or move that file aside and start again to create a new database. / 请更新 ComfyUI，或备份并移走此数据库后重试。"
    elif isinstance(error, (FileExistsError, NotADirectoryError)):
        failure = "path_blocked"
        what = f"A file is in the way of the folder for the asset database '{location}' ({detail})."
        fix = "Move that file, or choose another folder. / 请移走阻挡目录创建的文件，或选择其他目录。"
    elif kind == "disk_io":
        failure = kind
        what = f"SQLite could not access the asset database '{location}' ({detail})."
        fix = ("Check for processes holding its database, WAL or SHM files and check the storage device. Keep all three files together."
               " / 请检查数据库、WAL 或 SHM 文件是否被占用，并检查存储设备；不要分开这三个文件。")
    elif kind in ("read_only", "unable_to_open") or isinstance(error, OSError):
        failure = "not_writable"
        what = f"ComfyUI can't create, open or write the asset database '{location}' ({detail})."
        fix = ("Make sure its folder is a writable directory, the database path is a writable file (or doesn't exist yet), "
               "and no other program has it open. / 请检查目录和数据库的写入权限，并关闭占用它的程序。")
    elif kind == "database_corrupt":
        failure = "corrupt"
        what = f"The asset database '{location}' is corrupt ({detail})."
        fix = "Back up and move that file aside, then start again to rebuild the asset catalog. / 请备份并移走损坏的数据库，再启动以重建资源库。"
    else:
        failure = "other"
        what = f"Could not open or upgrade the asset database '{location}': {detail}"
        fix = ("If the database is damaged, back it up and move it aside, then start again. "
               "Run with --verbose DEBUG for the full error. / 请使用 --verbose DEBUG 查看完整错误；数据库损坏时请备份并移走后重试。")
    lines = [what, fix]
    if failure in ("in_use", "locked"):
        lines.append("For multiple instances, add a different fixed name to each startup command, "
                     "for example: --instance-id instance-b. Reuse the same name after restarting.")
        lines.append("If you specified --database-url, change or remove it first; "
                     "--database-url takes precedence over --instance-id.")
        if args.database_url is None:
            lines.append("Or give this ComfyUI its own database: --database-url sqlite:///path/to/another.db / 可用 --database-url 指定独立数据库。")
    return failure, "\n".join(lines + [WITHOUT_ASSETS])


def warn_if_database_in_use():
    db_path = lock_holder_db_path()
    if db_path is None:
        return
    app.logger.log_startup_warning(
        f"Another ComfyUI is using the asset database: {db_path}\n"
        "Assets are disabled; this instance will start without using that database.\n"
        "For a separate database, use --database-url sqlite:///path/to/another.db\n"
        f"其他 ComfyUI 正在使用资源数据库：{db_path}\n"
        "当前未启用资源库，本实例不会使用该数据库，仍会启动。\n"
        "如需独立数据库，请使用 --database-url sqlite:///path/to/another.db"
    )

def start_comfyui(asyncio_loop=None, *, gpu_host=None):
    """
    Starts the ComfyUI server using the provided asyncio event loop or creates a new one.
    Returns the event loop, server instance, and a function to start the server asynchronously.
    """
    if args.temp_directory:
        temp_dir = os.path.join(os.path.abspath(args.temp_directory), "temp")
        logging.info(f"Setting temp directory to: {temp_dir}")
        folder_paths.set_temp_directory(temp_dir)

    if not args.disable_assets and not dependencies_available():
        missing = ", ".join(missing_dependencies()) or "run with --verbose DEBUG / 请使用 --verbose DEBUG 查看导入错误"
        stop_startup("missing_packages", f"The assets system needs packages that could not be imported / 资源库依赖无法导入: {missing}.\n"
                                         f"{get_missing_requirements_message()}\n{WITHOUT_ASSETS}")
    asset_manager: AssetManager = default_asset_manager()
    feature_flags.SERVER_FEATURE_FLAGS["assets"] = asset_manager.enabled
    if not asset_manager.enabled:
        cleanup_temp_filesystem()

    if args.windows_standalone_build:
        try:
            import new_updater
            new_updater.update_windows_updater()
        except:
            pass

    if not asyncio_loop:
        asyncio_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(asyncio_loop)
    prompt_server = server.PromptServer(asyncio_loop, asset_manager)

    if args.enable_manager and not args.disable_manager_ui:
        comfyui_manager.start()

    hook_breaker_ac10a0.save_functions()
    asyncio_loop.run_until_complete(nodes.init_extra_nodes(
        init_custom_nodes=(not args.disable_all_custom_nodes) or len(args.whitelist_custom_nodes) > 0,
        init_api_nodes=not args.disable_partner_nodes
    ))
    if not args.multi_user and all(host in ("127.0.0.1", "::1", "localhost") for host in args.listen.split(",")):
        chat_module = os.path.join(os.path.dirname(nodes.__file__), "comfy_extras", "nodes_chat.py")
        asyncio_loop.run_until_complete(nodes.load_custom_node(chat_module, module_parent="comfy_extras"))
    disabled_nodes = governance.load_disabled_nodes(args.disabled_nodes_config) if args.disabled_nodes_config else set()
    governance.apply_disabled_nodes(disabled_nodes)

    # Re-apply Comfy's cuDNN benchmark policy after custom-node imports. Benchmark
    # mode can request near-card-sized autotune workspaces, and some custom nodes set it at import time.
    comfy.model_management.set_cudnn_benchmark()

    hook_breaker_ac10a0.restore_functions()

    cuda_malloc_warning()
    setup_database(asset_manager)

    # Only this standalone entry point offers direct Agent access. Studio's
    # managed backend uses main.py and its own identity / queue contract.
    from aiohttp import web
    import uuid
    import importlib.util
    diagnostics_spec = importlib.util.spec_from_file_location(
        "simpai_workflow_diagnostics", os.path.join(target_dir, "modules", "agent_workflow_diagnostics.py"))
    diagnostics = importlib.util.module_from_spec(diagnostics_spec)
    diagnostics_spec.loader.exec_module(diagnostics)
    preview_spec = importlib.util.spec_from_file_location(
        "simpai_sampling_preview", os.path.join(target_dir, "modules", "agent_sampling_preview.py"))
    preview_module = importlib.util.module_from_spec(preview_spec)
    preview_spec.loader.exec_module(preview_module)
    prompt_server.simpai_previews = preview_module.ComfyPreviews()
    prompt_server.simpai_standalone_id = uuid.uuid4().hex
    prompt_server.simpai_gpu_host = gpu_host

    @prompt_server.routes.get("/simpai/standalone")
    async def standalone_info(request):
        info = {"service": "SimpAI ComfyD", "instance": prompt_server.simpai_standalone_id, "pid": os.getpid(),
                "gpu_group": gpu_host.group_id() if gpu_host else "", "sampling_previews": True}
        prompt_id = request.query.get("prompt_id")
        if prompt_id:
            queue = prompt_server.prompt_queue
            running, pending = queue.get_current_queue_volatile()
            history = queue.get_history(prompt_id=prompt_id).get(prompt_id)
            if prompt_id in getattr(prompt_server, "simpai_returning_gpu", ()):
                # Manual ComfyD has no broker lease: the Agent uses this status
                # to decide when it is safe to start local inference again.
                info["state"] = "running"
            elif history is not None:
                status = history.get("status") or {}
                success = status.get("completed") is True and status.get("status_str") == "success"
                info.update(state="finished" if success else "failed", outputs=history.get("outputs", {}))
                if not success:
                    events = [item for item in status.get("messages") or []
                              if isinstance(item, (list, tuple)) and len(item) == 2]
                    if any(name == "execution_interrupted" for name, _ in events):
                        info["failure_kind"] = "cancelled"
                    else:
                        for name, event in reversed(events):
                            if name == "execution_error":
                                info["workflow_issue"] = diagnostics.execution_issue(event)
                                if reason := diagnostics.memory_issue(event):
                                    info["failure_kind"] = reason
                                break
            else:
                info["state"] = ("running" if any(item[1] == prompt_id for item in running) else
                                 "queued" if any(item[1] == prompt_id for item in pending) else "unknown")
            info["prompt_id"] = prompt_id
            after = request.query.get("after_preview_serial", "")
            if info["state"] == "running" and after.isdecimal() and len(after) <= 16:
                frame = prompt_server.simpai_previews.latest(prompt_id, int(after))
                if frame:
                    info["sampling_preview"] = frame
        return web.json_response(info)

    prompt_server.add_routes()
    hijack_progress(prompt_server)

    threading.Thread(target=prompt_worker, daemon=True, args=(prompt_server.prompt_queue, prompt_server, asset_manager)).start()

    if args.quick_test_for_ci:
        exit(0)

    os.makedirs(folder_paths.get_temp_directory(), exist_ok=True)
    call_on_start = None
    if args.auto_launch:
        def startup_server(scheme, address, port):
            import webbrowser
            if os.name == 'nt' and address == '0.0.0.0':
                address = '127.0.0.1'
            if ':' in address:
                address = "[{}]".format(address)
            webbrowser.open(f"{scheme}://{address}:{port}")
        call_on_start = startup_server

    if args.enable_agent:
        open_browser = call_on_start

        def start_agent(scheme, address, port):
            if open_browser is not None:
                open_browser(scheme, address, port)
            app.agent_host.start(prompt_server, scheme, address, port)
        call_on_start = start_agent

    def announce_endpoint(scheme, address, port):
        local = {"0.0.0.0": "127.0.0.1", "127.0.0.1": "127.0.0.1", "localhost": "localhost",
                 "::": "[::1]", "::1": "[::1]"}.get(address)
        if local and port:
            print(f"SIMPAI_COMFYD_ENDPOINT {scheme}://{local}:{port}", flush=True)
        if call_on_start:
            call_on_start(scheme, address, port)

    async def start_all():
        await prompt_server.setup()

        # Auto-find free port
        import socket
        test_ip = args.listen.split(",")[0]
        original_port = args.port
        while True:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind((test_ip, args.port))
                break
            except OSError as e:
                # 13: Permission denied (excluded port), 98/10048: Address in use
                if e.errno in (13, 98, 10048, 10013): 
                    logging.warning(f"Port {args.port} is not available (Errno {e.errno}), trying {args.port+1}")
                    args.port += 1
                else:
                    raise e
        
        if args.port != original_port:
             logging.info(f"Port automatically switched from {original_port} to {args.port}")

        await run(prompt_server, address=args.listen, port=args.port, verbose=not args.dont_print_server, call_on_start=announce_endpoint)

    # Returning these so that other code can integrate with the ComfyUI loop and server
    return asyncio_loop, prompt_server, start_all

if __name__ == "__main__":
    # Running directly, just start ComfyUI.
    logging.info("Python version: {}".format(sys.version))
    logging.info("ComfyUI version: {}".format(comfyui_version.__version__))
    logging.info("┌────────────────────────────────────────────────┐")
    logging.info("         启动SimpAI_Comfyd后端工作流模式          ")
    logging.info("         内置节点与工作流均为专属适配版本         ")
    logging.info("         随意增删节点导致的报错需自行处理         ")
    logging.info("└────────────────────────────────────────────────┘")
    logging.info("请确保已安装git，否则会导致管理器和采样预览失效：https://git-scm.com/install/windows")
    logging.info("")
    for package in ("comfy-aimdo", "comfy-kitchen"):
        try:
            logging.info("{} version: {}".format(package, importlib.metadata.version(package)))
        except:
            pass
    if sys.version_info.major == 3 and sys.version_info.minor < 10:
        logging.warning("WARNING: You are using a python version older than 3.10, please upgrade to a newer one. 3.12 and above is recommended.")
    if sys.version_info.major == 3 and sys.version_info.minor == 10:
        logging.warning("WARNING: Python 3.10 will be EOL on October 31 2026, please consider upgrading to a newer version.")

    if args.disable_dynamic_vram:
        logging.warning(
            "Dynamic vram disabled with argument. If you have any issues with "
            "dynamic vram enabled please give us a detailed reports as this "
            "argument will be removed soon. If you use gguf we recommend keeping "
            "dynamic vram enabled and using native ComfyUI model formats instead. "
            "ComfyUI native formats like fp8, int8 and w4a8 will be faster even if they are larger than your memory."
        )

    event_loop, prompt_server, start_all_func = start_comfyui(gpu_host=_gpu_host)
    try:
        x = start_all_func()
        comfy.model_management.cuda_version_warning()
        app.logger.print_startup_warnings()
        event_loop.run_until_complete(x)
    except KeyboardInterrupt:
        logging.info("\nStopped server")
    finally:
        app.agent_host.stop()
        prompt_server.asset_manager.shutdown()
