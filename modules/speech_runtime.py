"""Optional, isolated runtime management for local Qwen ASR.

Qwen's adapter packages are installed below the ASR model root so enabling
speech recognition does not silently replace Studio's main dependencies.
Installation is always explicit and a restart is required before an already
running process can import the new runtime.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any


RUNTIME_VERSION = "qwen-asr-0.0.6"
RUNTIME_PACKAGES = (
    "qwen-asr==0.0.6",
    "qwen-omni-utils==0.0.9",
    "nagisa==0.2.11",
    "soynlp==0.0.493",
    "sox==1.5.0",
    "accelerate==1.12.0",
)
_INSTALL_LOCK = threading.Lock()


def runtime_path() -> Path:
    from modules.speech_transcription import _model_roots

    roots = _model_roots()
    configured = os.environ.get("SIMPAI_ASR_ROOT", "").strip()
    if configured:
        return Path(os.path.expandvars(os.path.expanduser(configured))) / ".runtime"
    root = next(
        (candidate for candidate in roots
         if candidate.parent.name.casefold() == "simplemodels"),
        roots[0] if roots else Path("SimpleModels") / "ASR",
    )
    return root / ".runtime"


def _marker_path() -> Path:
    return runtime_path() / "runtime.json"


def activate_runtime() -> Path:
    """Make the private runtime importable for this process."""
    path = runtime_path()
    if path.is_dir():
        value = str(path)
        if value not in sys.path:
            sys.path.insert(0, value)
    return path


def _package_version(name: str) -> str:
    try:
        import importlib.metadata as metadata

        return str(metadata.version(name))
    except Exception:
        return ""


def status() -> dict[str, Any]:
    main_packages = {
        "qwen_asr": _package_version("qwen-asr"),
        "qwen_omni_utils": _package_version("qwen-omni-utils"),
        "nagisa": _package_version("nagisa"),
        "soynlp": _package_version("soynlp"),
        "sox": _package_version("sox"),
        "accelerate": _package_version("accelerate"),
    }
    main_ready = (
        importlib.util.find_spec("qwen_asr") is not None
        and all(main_packages.get(name) for name in ("qwen_asr", "qwen_omni_utils", "nagisa", "soynlp", "sox"))
    )
    path = Path("")
    packages = main_packages
    if not main_ready:
        path = activate_runtime()
        packages = {
            "qwen_asr": _package_version("qwen-asr"),
            "qwen_omni_utils": _package_version("qwen-omni-utils"),
            "nagisa": _package_version("nagisa"),
            "soynlp": _package_version("soynlp"),
            "sox": _package_version("sox"),
            "accelerate": _package_version("accelerate"),
        }
    packages = {
        key: str(value or "") for key, value in packages.items()
    }
    qwen_importable = importlib.util.find_spec("qwen_asr") is not None
    required = ("qwen_asr", "qwen_omni_utils", "nagisa", "soynlp", "sox")
    ready = qwen_importable and all(packages.get(name) for name in required)
    marker = {}
    try:
        marker = json.loads(_marker_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {
        "engine": "qwen_asr",
        "runtime_version": RUNTIME_VERSION,
        "runtime_ready": bool(ready),
        "runtime_directory": "" if main_ready else str(path),
        "packages": packages,
        "installing": bool(marker.get("installing", False)),
        "installed_at": marker.get("installed_at", ""),
        "restart_required": bool(ready),
        "python": sys.version.split()[0],
        "automatic_install": False,
    }


def install_runtime(*, timeout: int = 1800) -> dict[str, Any]:
    """Install the fixed ASR adapter set into the Studio Python environment."""
    with _INSTALL_LOCK:
        path = runtime_path()
        path.mkdir(parents=True, exist_ok=True)
        marker = _marker_path()
        marker.write_text(
            json.dumps({"installing": True, "runtime_version": RUNTIME_VERSION},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        command = [
            sys.executable, "-s", "-m", "pip", "install",
            "--disable-pip-version-check", "--no-warn-script-location",
            "--upgrade", *RUNTIME_PACKAGES,
        ]
        env = os.environ.copy()
        env["PYTHONNOUSERSITE"] = "1"
        env["PIP_USER"] = "0"
        try:
            result = subprocess.run(
                command,
                cwd=str(path.parent),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(60, int(timeout)),
                check=False,
            )
            if result.returncode != 0:
                marker.write_text(
                    json.dumps({
                        "installing": False,
                        "runtime_version": RUNTIME_VERSION,
                        "error": (result.stdout or "")[-2000:],
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                raise RuntimeError((result.stdout or "ASR runtime installation failed")[-2000:])
            marker.write_text(
                json.dumps({
                    "installing": False,
                    "runtime_version": RUNTIME_VERSION,
                    "installed_at": __import__("datetime").datetime.now().isoformat(),
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            importlib.invalidate_caches()
            return status()
        except Exception:
            if not marker.exists():
                marker.write_text(
                    json.dumps({"installing": False, "runtime_version": RUNTIME_VERSION},
                               ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            raise
