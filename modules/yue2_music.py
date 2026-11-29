import json
import os

ORIGINAL = "yue2_song_cn"
REARRANGE = "yue2_score_cn"
COVER = "yue2_cover_cn"
METHODS = {ORIGINAL, REARRANGE, COVER}
ABC_TAG = "simpai_yue2_score"
MAX_ABC_LENGTH = 65536
ABC_REQUIRED = "Paste an ABC score to rearrange this song."
ABC_INVALID = "The ABC score is too long or contains an invalid character."
AUDIO_REQUIRED = "Upload reference audio to generate a YuE2 cover."


def method_key(method):
    return str(method or "").strip().lower().removeprefix("scene_")


def abc_input_error(value):
    if not isinstance(value, str) or not value.strip():
        return ABC_REQUIRED
    if len(value) > MAX_ABC_LENGTH or "\0" in value:
        return ABC_INVALID
    return None


def decode_score_tag(value):
    if not isinstance(value, str) or len(value) > MAX_ABC_LENGTH * 6 + 64:
        return None
    try:
        score = json.loads(value)
    except (ValueError, RecursionError):
        return None
    if not isinstance(score, dict) or score.get("mode") not in ("full", "melody") or abc_input_error(score.get("abc")):
        return None
    return {"abc": score["abc"], "mode": score["mode"]}


def read_score(path):
    if os.path.splitext(os.fspath(path))[1].lower() != ".flac":
        return None
    try:
        import av
    except ImportError:
        return None
    try:
        with av.open(os.fspath(path), format="flac") as audio:
            tag = next((value for key, value in audio.metadata.items() if key.lower() == ABC_TAG), None)
            return decode_score_tag(tag)
    except (OSError, ValueError, av.FFmpegError):
        return None
