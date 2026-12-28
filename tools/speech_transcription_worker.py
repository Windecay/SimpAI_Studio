"""Isolated Qwen ASR worker for the standalone Agent.

The worker is intentionally a separate process. A native CUDA or audio
backend failure must not terminate the Agent HTTP server.
"""

from __future__ import annotations

import json
import os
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


def recognize(audio_path: Path, language="", prompt="") -> dict:
    try:
        from modules.speech_transcription import SpeechTranscriptionError, transcribe
    except Exception as exc:
        return {"ok": False, "code": "speech_transcription_failed", "message": str(exc)[:400]}

    try:
        result = transcribe(
            str(audio_path), filename=audio_path.name, language=language, prompt=prompt,
        )
        return {"ok": True, "result": result}
    except SpeechTranscriptionError as exc:
        return {"ok": False, "code": exc.code, "message": str(exc)[:400]}
    except Exception as exc:
        return {"ok": False, "code": "speech_transcription_failed", "message": str(exc)[:400]}


def serve() -> int:
    # Reserve stdout for replies before importing any native runtime. Python
    # and native library diagnostics go to stderr, not the private reply pipe.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as replies:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        for line in sys.stdin.buffer:
            request = json.loads(line)
            payload = recognize(Path(request["path"]), request["language"], request["prompt"])
            payload["id"] = request["id"]
            replies.write(b"\nSIMPAI-ASR " + json.dumps(payload, ensure_ascii=True).encode("ascii") + b"\n")
            replies.flush()
    return 0


def main() -> int:
    if sys.argv[1:] == ["--serve"]:
        return serve()
    if len(sys.argv) < 2:
        _emit({"ok": False, "code": "audio_not_found", "message": "The audio file is unavailable."})
        return 2
    payload = recognize(Path(sys.argv[1]), *sys.argv[2:4])
    _emit(payload)
    return 0 if payload["ok"] else 4 if payload["code"] == "speech_transcription_failed" else 3


if __name__ == "__main__":
    raise SystemExit(main())
