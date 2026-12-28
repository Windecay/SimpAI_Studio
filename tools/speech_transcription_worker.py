"""Isolated Qwen ASR worker for the standalone Agent.

The worker is intentionally a separate process. A native CUDA or audio
backend failure must not terminate the Agent HTTP server.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _emit(payload: dict) -> None:
    """Write a transport-safe JSON line to the parent process.

    The worker may inherit a Windows console code page when it is started by
    the launcher.  Escaping non-ASCII characters keeps the pipe ASCII-only,
    while ``json.loads`` in the parent restores the original transcript.
    """
    data = (json.dumps(payload, ensure_ascii=True) + "\n").encode("ascii")
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except AttributeError:
        print(data.decode("ascii"), end="", flush=True)


def main() -> int:
    if len(sys.argv) < 2:
        _emit({
            "ok": False,
            "code": "audio_not_found",
            "message": "The audio file is unavailable.",
        })
        return 2
    audio_path = Path(sys.argv[1])
    try:
        from modules.speech_transcription import SpeechTranscriptionError, transcribe

        result = transcribe(
            str(audio_path),
            filename=audio_path.name,
            language=sys.argv[2] if len(sys.argv) > 2 else "",
            prompt=sys.argv[3] if len(sys.argv) > 3 else "",
        )
        _emit({"ok": True, "result": result})
        return 0
    except SpeechTranscriptionError as exc:
        _emit({
            "ok": False,
            "code": exc.code,
            "message": str(exc)[:400],
        })
        return 3
    except Exception as exc:
        _emit({
            "ok": False,
            "code": "speech_transcription_failed",
            "message": str(exc)[:400],
        })
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
