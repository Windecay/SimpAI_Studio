"""Shared local speech-to-text service for Agent and Studio UI.

The service deliberately keeps model loading optional.  A user can place a
Qwen3-ASR or Whisper-compatible model under ``SimpleModels/ASR`` and both the
standalone Agent and the Studio pages will resolve the same model.  No network
download is started from this module.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any
import wave

import numpy as np

from modules.gpu_task_lock import exclusive_gpu_task


MAX_AUDIO_BYTES = 80 * 1024 * 1024
DEFAULT_MODEL_ID = "Qwen3-ASR-0.6B"
DEFAULT_MODEL_NAMES = (
    "Qwen3-ASR-0.6B",
    "Qwen3-ASR-1.7B",
    "Qwen3-ASR-0.6B-Instruct",
    "Qwen3-ASR-1.7B-Instruct",
    "whisper-large-v3-turbo",
    "whisper-large-v3",
)
_MODEL_LOCK = threading.RLock()
_MODEL_CACHE: dict[str, Any] = {}
_PATH_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class SpeechTranscriptionError(RuntimeError):
    """A user-facing, stable speech recognition failure."""

    def __init__(self, code: str, message: str | None = None):
        self.code = str(code or "speech_transcription_failed")
        super().__init__(message or self.code)


def _safe_name(value: str) -> str:
    value = _PATH_RE.sub("-", str(value or "").strip()).strip(".-")
    return value[:120] or "audio"


def _configured_model_path() -> Path | None:
    for key in ("SIMPAI_ASR_MODEL", "SIMPAI_ASR_MODEL_DIR"):
        value = os.environ.get(key, "").strip()
        if value:
            path = Path(os.path.expandvars(os.path.expanduser(value)))
            if path.is_file():
                path = path.parent
            return path
    return None


def _model_roots() -> list[Path]:
    """Return candidate ASR roots without importing the heavy Studio config."""
    roots: list[Path] = []
    configured = os.environ.get("SIMPAI_ASR_ROOT", "").strip()
    if configured:
        roots.append(Path(os.path.expandvars(os.path.expanduser(configured))))

    # Respect an already-loaded Studio config, while avoiding its import from
    # the standalone Agent process.
    try:
        import sys

        config = sys.modules.get("modules.config")
        model_root = getattr(config, "path_models_root", None) if config else None
        if model_root:
            roots.append(Path(model_root) / "ASR")
    except Exception:
        pass

    studio_root = Path(__file__).resolve().parents[1]
    roots.extend(
        [
            studio_root / "models" / "ASR",
            studio_root.parent.parent / "SimpleModels" / "ASR",
            studio_root.parent / "SimpleModels" / "ASR",
            Path("SimpleModels") / "ASR",
            Path("models") / "ASR",
        ]
    )
    result: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            key = os.path.normcase(str(root.resolve()))
        except OSError:
            key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            result.append(root)
    return result


def _looks_like_model(path: Path) -> bool:
    if not path.is_dir():
        return False
    markers = (
        "config.json",
        "preprocessor_config.json",
        "processor_config.json",
        "tokenizer_config.json",
        "model.safetensors",
        "model.safetensors.index.json",
        "model.bin",
    )
    return any((path / marker).is_file() for marker in markers)


def resolve_model_path() -> Path | None:
    configured = _configured_model_path()
    if configured is not None:
        return configured if configured.is_dir() else None
    selected_id = ""
    try:
        from modules.speech_model_catalog import _selection_path, selected_model_id

        if os.environ.get("SIMPAI_ASR_MODEL_ID", "").strip() or _selection_path().is_file():
            selected_id = selected_model_id().casefold()
    except Exception:
        pass
    candidates: list[Path] = []
    for root in _model_roots():
        if _looks_like_model(root):
            candidates.append(root)
            continue
        if not root.is_dir():
            continue
        if selected_id:
            candidate = root / selected_id
            if _looks_like_model(candidate):
                return candidate
        for name in DEFAULT_MODEL_NAMES:
            candidate = root / name
            if _looks_like_model(candidate):
                candidates.append(candidate)
        try:
            for candidate in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
                if candidate not in candidates and _looks_like_model(candidate):
                    candidates.append(candidate)
        except OSError:
            continue
    if selected_id:
        return None
    if not candidates:
        return None
    # Prefer Qwen3-ASR when both families are present, then the smallest
    # documented Qwen model, then a Whisper-compatible directory.
    def rank(path: Path) -> tuple[int, int, str]:
        name = path.name.casefold()
        if "qwen3-asr-0.6b" in name:
            return (0, 0, name)
        if "qwen3-asr" in name:
            return (0, 1, name)
        if "whisper-large-v3-turbo" in name:
            return (1, 0, name)
        if "whisper" in name:
            return (1, 1, name)
        return (2, 0, name)

    return sorted(candidates, key=rank)[0]


def _provider_availability() -> dict[str, bool]:
    try:
        from modules.speech_runtime import activate_runtime

        activate_runtime()
    except Exception:
        pass
    available = {"qwen_asr": False, "faster_whisper": False, "transformers": False}
    try:
        from qwen_asr import Qwen3ASRModel  # noqa: F401

        available["qwen_asr"] = True
    except Exception:
        pass
    try:
        from faster_whisper import WhisperModel  # noqa: F401

        available["faster_whisper"] = True
    except Exception:
        pass
    try:
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline  # noqa: F401

        available["transformers"] = True
    except Exception:
        pass
    return available


def _provider_for(path: Path, available: dict[str, bool]) -> str | None:
    name = path.name.casefold()
    if "qwen3-asr" in name:
        return "qwen_asr" if available["qwen_asr"] else None
    if available["faster_whisper"] and "whisper" in name:
        return "faster_whisper"
    if available["transformers"]:
        return "transformers"
    if available["qwen_asr"]:
        return "qwen_asr"
    if available["faster_whisper"]:
        return "faster_whisper"
    return None


def _device() -> str:
    value = os.environ.get("SIMPAI_ASR_DEVICE", "auto").strip().lower()
    if value in {"cpu", "cuda"}:
        return value
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def status() -> dict[str, Any]:
    path = resolve_model_path()
    available = _provider_availability()
    provider = _provider_for(path, available) if path else None
    return {
        "engine": "local_asr",
        "model_id": path.name if path else DEFAULT_MODEL_ID,
        "model_ready": bool(path and provider),
        "model_configured": bool(path),
        "provider": provider or "",
        "device": _device(),
        "providers": [key for key, value in available.items() if value],
        "model_directory": path.name if path else "",
        "automatic_download": False,
        "model_root": "SimpleModels/ASR",
    }


def _load_qwen(path: Path):
    from qwen_asr import Qwen3ASRModel

    kwargs: dict[str, Any] = {"local_files_only": True}
    device = _device()
    if device == "cuda":
        try:
            import torch

            kwargs.update(dtype=torch.bfloat16, device_map="cuda:0")
        except Exception:
            kwargs["device_map"] = "cuda:0"
    else:
        kwargs["device_map"] = "cpu"
    try:
        return Qwen3ASRModel.from_pretrained(str(path), **kwargs)
    except TypeError:
        kwargs.pop("local_files_only", None)
        return Qwen3ASRModel.from_pretrained(str(path), **kwargs)


def _load_faster_whisper(path: Path):
    from faster_whisper import WhisperModel

    device = _device()
    return WhisperModel(
        str(path),
        device=device,
        compute_type="float16" if device == "cuda" else "int8",
        local_files_only=True,
    )


def _load_transformers(path: Path):
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline

    device = _device()
    dtype = torch.float16 if device == "cuda" else torch.float32
    processor = AutoProcessor.from_pretrained(str(path), local_files_only=True)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        str(path),
        torch_dtype=dtype,
        low_cpu_mem_usage=True,
        use_safetensors=True,
        local_files_only=True,
    )
    model.to(device)
    return pipeline(
        "automatic-speech-recognition",
        model=model,
        tokenizer=processor.tokenizer,
        feature_extractor=processor.feature_extractor,
        chunk_length_s=30,
        device=0 if device == "cuda" else -1,
    )


def _load(path: Path, provider: str):
    key = f"{provider}:{os.path.normcase(str(path))}:{_device()}"
    with _MODEL_LOCK:
        cached = _MODEL_CACHE.get(key)
        if cached is not None:
            return cached
        if provider == "qwen_asr":
            model = _load_qwen(path)
        elif provider == "faster_whisper":
            model = _load_faster_whisper(path)
        else:
            model = _load_transformers(path)
        _MODEL_CACHE[key] = model
        # Keep only the newest model. ASR and generation share a constrained
        # machine, so stale recognizers should not remain resident.
        for old_key in tuple(_MODEL_CACHE):
            if old_key != key:
                _MODEL_CACHE.pop(old_key, None)
        return model


def _write_audio_value(audio: Any, filename: str = "") -> tuple[Path, bool]:
    if isinstance(audio, (str, os.PathLike)):
        path = Path(audio)
        if path.is_file():
            return path, False
        raise SpeechTranscriptionError("audio_not_found", "The audio file is unavailable.")
    if isinstance(audio, (bytes, bytearray, memoryview)):
        raw = bytes(audio)
        if not raw:
            raise SpeechTranscriptionError("audio_empty", "The audio recording is empty.")
        if len(raw) > MAX_AUDIO_BYTES:
            raise SpeechTranscriptionError("audio_too_large", "The audio recording is too large.")
        suffix = Path(str(filename or "")).suffix or ".webm"
        temp = tempfile.NamedTemporaryFile(prefix="simpai_asr_", suffix=suffix, delete=False)
        temp.write(raw)
        temp.close()
        return Path(temp.name), True
    if isinstance(audio, (tuple, list)) and len(audio) == 2:
        sample_rate, samples = audio
        try:
            rate = int(sample_rate)
            array = np.asarray(samples)
        except Exception as exc:
            raise SpeechTranscriptionError("audio_invalid", "The audio value is invalid.") from exc
        if rate <= 0 or array.size == 0:
            raise SpeechTranscriptionError("audio_empty", "The audio recording is empty.")
        if array.ndim > 1:
            # Gradio may return channels-first or channels-last arrays.
            array = array.mean(axis=0 if array.shape[0] <= 8 else 1)
        array = np.asarray(array, dtype=np.float32).reshape(-1)
        if np.max(np.abs(array), initial=0.0) > 1.5:
            array = array / 32768.0
        array = np.clip(array, -1.0, 1.0)
        temp = tempfile.NamedTemporaryFile(prefix="simpai_asr_", suffix=".wav", delete=False)
        temp.close()
        try:
            import soundfile as sf

            sf.write(temp.name, array, rate, subtype="PCM_16")
        except Exception:
            pcm = (array * 32767.0).astype(np.int16).tobytes()
            with wave.open(temp.name, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm)
        return Path(temp.name), True
    raise SpeechTranscriptionError("audio_invalid", "The audio value is invalid.")


def _normalize_audio_file(path: Path) -> tuple[Path, bool]:
    """Convert browser containers such as WebM/M4A to a small mono WAV."""
    if path.suffix.casefold() in {".wav", ".wave"}:
        return path, False
    try:
        import subprocess
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        temp = tempfile.NamedTemporaryFile(prefix="simpai_asr_", suffix=".wav", delete=False)
        temp.close()
        completed = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", temp.name,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            check=False,
        )
        if completed.returncode == 0 and Path(temp.name).is_file() and Path(temp.name).stat().st_size > 44:
            return Path(temp.name), True
        Path(temp.name).unlink(missing_ok=True)
    except Exception:
        pass
    return path, False


def _text_from_result(result: Any) -> tuple[str, str]:
    language = ""
    if isinstance(result, (list, tuple)):
        result = result[0] if result else None
    if isinstance(result, dict):
        text = result.get("text") or result.get("transcription") or result.get("content") or ""
        language = result.get("language") or result.get("lang") or ""
    else:
        text = getattr(result, "text", "") or getattr(result, "transcription", "") or ""
        language = getattr(result, "language", "") or getattr(result, "lang", "") or ""
    return str(text or "").strip(), str(language or "").strip()


def _run(model: Any, provider: str, path: Path, language: str = "", prompt: str = "") -> tuple[str, str]:
    language = str(language or "").strip()
    prompt = str(prompt or "").strip()
    if provider == "qwen_asr":
        kwargs: dict[str, Any] = {"audio": str(path)}
        if language:
            kwargs["language"] = language
        if prompt:
            kwargs["context"] = prompt
        result = model.transcribe(**kwargs)
        return _text_from_result(result)
    if provider == "faster_whisper":
        segments, info = model.transcribe(
            str(path),
            language=language or None,
            initial_prompt=prompt or None,
            vad_filter=True,
        )
        text = " ".join(str(segment.text or "").strip() for segment in segments).strip()
        return text, str(getattr(info, "language", "") or "")
    generate_kwargs: dict[str, Any] = {}
    if language:
        generate_kwargs["language"] = language
    if prompt:
        generate_kwargs["prompt"] = prompt
    result = model(str(path), generate_kwargs=generate_kwargs or None)
    return _text_from_result(result)


def transcribe(audio: Any, *, filename: str = "", language: str = "", prompt: str = "",
               cancel_check=None, on_wait=None) -> dict[str, Any]:
    """Transcribe an audio path, bytes value, or Gradio ``(rate, samples)`` tuple."""
    source_path, cleanup = _write_audio_value(audio, filename)
    path, normalized_cleanup = _normalize_audio_file(source_path)
    try:
        selected = resolve_model_path()
        available = _provider_availability()
        provider = _provider_for(selected, available) if selected else None
        if selected is None:
            raise SpeechTranscriptionError(
                "speech_model_missing",
                "Install a local Qwen3-ASR or Whisper model under SimpleModels/ASR.",
            )
        if not provider:
            raise SpeechTranscriptionError(
                "speech_runtime_missing",
                "Install qwen-asr, faster-whisper or a Transformers speech runtime.",
            )
        context = exclusive_gpu_task(cancel_check=cancel_check, on_wait=on_wait)
        with context:
            if callable(cancel_check) and cancel_check():
                raise SpeechTranscriptionError("cancelled", "Speech recognition was stopped.")
            model = _load(selected, provider)
            text, detected_language = _run(model, provider, path, language, prompt)
        if not text:
            raise SpeechTranscriptionError("speech_empty", "No speech was recognized.")
        return {
            "text": text,
            "language": detected_language or language,
            "model": selected.name,
            "provider": provider,
            "engine": "local_asr",
        }
    except SpeechTranscriptionError:
        raise
    except Exception as exc:
        raise SpeechTranscriptionError("speech_transcription_failed", str(exc)[:400]) from exc
    finally:
        if normalized_cleanup:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if cleanup:
            try:
                source_path.unlink(missing_ok=True)
            except OSError:
                pass


def transcribe_data_url(data_url: str, *, filename: str = "", language: str = "", prompt: str = "",
                        cancel_check=None, on_wait=None) -> dict[str, Any]:
    import base64

    match = re.fullmatch(r"data:[^;,]+;base64,([A-Za-z0-9+/=\r\n]+)", str(data_url or ""))
    if not match:
        raise SpeechTranscriptionError("audio_invalid", "Supply a base64 audio data URL.")
    try:
        raw = base64.b64decode(re.sub(r"\s", "", match.group(1)), validate=True)
    except Exception as exc:
        raise SpeechTranscriptionError("audio_invalid", "The audio data URL is invalid.") from exc
    return transcribe(raw, filename=filename, language=language, prompt=prompt,
                      cancel_check=cancel_check, on_wait=on_wait)
