"""Pure-Python MAGI-2 prompt formatting, R2V @tag normalization, and enhancer JSON -> Markdown rendering.

Has zero ``torch`` imports so ComfyUI nodes can expose formatting helpers without violating lazy import.

Verified against ``SandAI-org/MAGI-2``:
- ``inference/model/text_encoder.py``: Qwen3.5-27B reads ``ref_N / figure_N``, ``ref_N / video_N``,
  and ``ref_N / audio_N`` before ``User Prompt:\\n<prompt>``.
- ``inference/prompt_enhancement/pe_markdown.py``: structured enhancer JSON captions
  (``global_layer``/``dynamic_layer`` for T2V; ``global_caption``/``shot_timeline`` for I2V)
  are rendered verbatim to MAGI-2 Markdown.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_HEADING_LEVEL = 6

_R2V_TAG_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![\w.@])@image(\d+)\b", re.IGNORECASE), r"figure_\1"),
    (re.compile(r"(?<![\w.@])@figure(\d+)\b", re.IGNORECASE), r"figure_\1"),
    (re.compile(r"(?<![\w.@])@video(\d+)\b", re.IGNORECASE), r"video_\1"),
    (re.compile(r"(?<![\w.@])@audio(\d+)\b", re.IGNORECASE), r"audio_\1"),
    (re.compile(r"(?<![\w.@])@ref(\d+)\b", re.IGNORECASE), r"ref_\1"),
)


def normalize_r2v_tags(prompt: str) -> str:
    """Normalize Prompt Guide @tags (@ImageN/@FigureN/@VideoN/@AudioN/@RefN) to MAGI-2 slot labels.

    Email-safe: skips ``@`` preceded by a word character, dot, or another ``@`` (e.g. ``test@Image1.com``).
    """
    out = prompt
    for pattern, repl in _R2V_TAG_RULES:
        out = pattern.sub(repl, out)
    return out


def _drop_empty(value: Any) -> Any:
    """``value`` without null, blank strings and empty lists / objects, recursively; None if nothing is left."""
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, dict):
        kept = {str(k): c for k, c in ((k, _drop_empty(c)) for k, c in value.items()) if c is not None}
        return kept or None
    if isinstance(value, list):
        kept = [c for c in map(_drop_empty, value) if c is not None]
        return kept or None
    return value


def _is_plain(value: Any) -> bool:
    return not isinstance(value, (dict, list))


def _is_one_line(value: Any) -> bool:
    return _is_plain(value) or (isinstance(value, list) and all(map(_is_plain, value)))


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return json.dumps(value, ensure_ascii=False)


def _heading(level: int, title: str) -> str:
    return f"{'#' * level} {title}" if level <= MAX_HEADING_LEVEL else f"*{title}*"


def _render(key: str | None, value: Any, level: int, lines: list[str]) -> None:
    if _is_plain(value):
        lines.append(_text(value) if key is None else f"{key}:{_text(value)}")
    elif isinstance(value, list):
        if key is not None:
            if all(map(_is_plain, value)):
                lines.append(f"{key}:" + " | ".join(map(_text, value)))
                return
            lines += [_heading(level, key), ""]
        for idx, item in enumerate(value, start=1):
            title = f"{key}{idx}" if key else f"item{idx}"
            if _is_plain(item):
                lines.append(f"{title}:{_text(item)}")
            elif isinstance(item, list):
                lines += [_heading(level + 1, title), ""]
                _render(None, item, level + 2, lines)
            else:
                lines += [_heading(level + 1, title), ""]
                _render_fields(item, level + 2, lines)
                lines.append("")
    else:
        if key is not None:
            lines += [_heading(level, key), ""]
        _render_fields(value, level + (key is not None), lines)


def _render_fields(obj: dict, level: int, lines: list[str]) -> None:
    pairs = sorted(obj.items(), key=lambda pair: not _is_one_line(pair[1]))
    for idx, (key, child) in enumerate(pairs):
        if idx and not _is_plain(child) and lines and lines[-1] != "":
            lines.append("")
        _render(key, child, level, lines)


def render_magi2_markdown(data: Any) -> str:
    """Render a MAGI-2 enhancer JSON dict (or JSON string) to official MAGI-2 Markdown."""
    if isinstance(data, str):
        data = json.loads(data.strip())
    data = _drop_empty(data)
    if data is None:
        return ""
    lines: list[str] = []
    if isinstance(data, dict):
        for idx, (key, child) in enumerate(data.items()):
            if idx:
                lines.append("")
            _render(key, child, 1, lines)
    else:
        _render(None, data, 1, lines)

    out: list[str] = []
    blanks = 0
    for line in lines:
        blanks = blanks + 1 if line == "" else 0
        if blanks <= 1:
            out.append(line.rstrip())
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def _is_magi2_enhancer_dict(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    keys = set(obj.keys())
    return (
        {"global_layer", "dynamic_layer"} <= keys
        or {"global_caption", "shot_timeline"} <= keys
        or {"shot_timeline", "audio_event_timeline"} <= keys
    )


def maybe_render_enhancer_json(prompt: str) -> tuple[str, bool]:
    """If ``prompt`` is a MAGI-2 enhancer JSON object, render it to official Markdown."""
    stripped = prompt.strip()
    if not stripped.startswith("{"):
        return prompt, False
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return prompt, False
    if not _is_magi2_enhancer_dict(parsed):
        return prompt, False
    return render_magi2_markdown(parsed), True


def format_magi2_prompt(
    prompt: str = "",
    visual_and_subject: str = "",
    action_and_camera: str = "",
    audio_and_dialogue: str = "",
    constraints: str = "",
    convert_at_tags: bool = True,
    render_json_to_markdown: bool = True,
) -> str:
    """Format a prompt for MAGI-2 (enhancer JSON -> Markdown, optional structured prose blocks, @tag normalization)."""
    base = prompt or ""
    if render_json_to_markdown and base.strip():
        rendered, was_json = maybe_render_enhancer_json(base)
        if was_json:
            return normalize_r2v_tags(rendered) if convert_at_tags else rendered

    parts = [
        p.strip()
        for p in (prompt, visual_and_subject, action_and_camera, audio_and_dialogue, constraints)
        if p and p.strip()
    ]
    out = "\n\n".join(parts)
    if convert_at_tags:
        out = normalize_r2v_tags(out)
    return out
