"""Conversation skills for the private launcher UI. No Studio identity initialization."""
import base64
import json
import re
import threading

from modules import strata_shared, vlm_skill_authoring as author, vlm_skill_runtime as runtime
from modules.vlm_harness import HarnessStopped
from modules.vlm_system_prompt_templates import MAX_TEMPLATE_CHARS


_lock = threading.RLock()


def model_guidance(models, lang, budget, *, video=False, editing=False):
    """Without a Studio preset, match only identified generator families to bundled documents."""
    from modules.agent_mcp_client import ConnectionError
    from modules.agent_prompting import _builtin_catalog
    from modules.prompt_targets import image_prompting_excerpt, prompt_target_key, prompt_skill_docs_for_target

    language = "cn" if lang == "cn" else "en"
    names = set()
    for model in models:
        name = model.replace("\\", "/").rsplit("/", 1)[-1]
        if not re.search(r"(?<![a-z0-9])(?:p[ ._-]?)?h3(?![a-z0-9])|minimax[ ._-]*h3|"
                         r"(?<![a-z0-9])(?:moss|kromoss|anima|flux|qwen|wan|ideogram|illustrious|animagine|pony)"
                         r"(?=$|[^a-z]|image|edit|turbo)", name, re.I):
            continue
        key = prompt_target_key("", "", name)
        if key != "ph3_image" and re.search(r"(?<![a-z0-9])h3(?![a-z0-9])|minimax[ ._-]*h3", name, re.I):
            key = "minimax_h3" if video else "h3_image"
        if key == "qwen_natural" and re.search(r"qwen[ ._-]*(?:image[ ._-]*)?2[._-]?1(?!\d)", name, re.I):
            key = "qwen_image21_i2i" if editing else "qwen_image21_t2i"
        if key not in ("natural_en", "natural_zh"):
            names.add(key)
    if len(names) != 1 or len(models) > 1:
        return {}
    key = names.pop()
    docs = prompt_skill_docs_for_target(key).get("default", {})
    doc = docs.get(language, [None])[0] if isinstance(docs, dict) else None
    doc = doc or {"minimax_h3": f"h3_prompt_writing_{language}.md", "h3_image": f"h3_image_prompting_{language}.md",
                  "ph3_image": f"ph3_image_prompting_{language}.md", "anima_aio": "anima_prompting.md",
                  "flux3_natural": f"flux3_prompting_{language}.md",
                  "qwen_image21_i2i": f"qwen_image21_i2i_{language}.md",
                  "qwen_image21_t2i": f"qwen_image21_t2i_{language}.md",
                  "sdxl_danbooru": "danbooru_tag_prompting.md"}.get(key, "image_prompting.md")
    row = next((item for item in _builtin_catalog() if item["_path"].name == doc), None)
    if not row:
        raise ConnectionError("skill_changed")
    content = row["_path"].read_text(encoding="utf-8")
    if doc == "image_prompting.md":
        family = {"flux_t5_en":"flux", "qwen_natural":"qwen", "wan_video_cn":"wan"}.get(key, "general")
        content = image_prompting_excerpt(content, family)
    if not content or len(content) > budget:
        raise ConnectionError("context_too_short")
    return {"skills": [content], "_read_skills": [row["id"]]}


def access():
    # Project skills are shared read-only. Standalone never impersonates a Studio user.
    home = strata_shared.agent_home().absolute()
    # Windows may supply the profile as an 8.3 alias. Keep the runtime's
    # symlink/junction checks on both the application directory and skills.
    if not any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (home, *home.parents)):
        home = home.resolve(strict=False)
    return runtime.SkillAccess("user", home / "skills")


def selection(body, mode="chat"):
    names, auto = body.get("skill_names", []), body.get("skill_auto", False)
    if (not isinstance(names, list) or not isinstance(auto, bool)
            or not all(isinstance(n, str) and runtime._valid_skill_name(n) for n in names)):
        raise ValueError("skills")
    names = runtime._normalize_requested_skill_names(names)
    if len(names) > runtime.SKILL_LIMITS_BY_MODE[mode]:
        raise HarnessStopped("skill_count_limit_exceeded")
    if (body.get("ticket") or str(body.get("chat", "")).startswith("studio-rp:")) and (names or auto):
        raise HarnessStopped("skill_forbidden")
    result = {"skill_names": names} if names else {}
    if auto and mode == "chat":
        result["skill_auto"] = True
    return result


def with_skills(body, prompt, mode, lang):
    names = selection(body, mode).get("skill_names")
    if not names:
        return prompt
    with _lock:
        report = runtime.load_requested_skills_report(names, access=access(),
            max_skills=runtime.SKILL_LIMITS_BY_MODE[mode], max_total_chars=runtime.SKILL_CONTEXT_MAX_CHARS)
    if not report["ok"]:
        raise HarnessStopped(report["code"])
    if any(not item["content"] for item in report["skills"]):
        raise HarnessStopped("skill_empty")
    combined = (prompt + "\n\n" + runtime.loaded_skill_prompt(report["skills"], lang)).strip()
    if len(combined) > MAX_TEMPLATE_CHARS:
        raise HarnessStopped("skill_context_budget_exceeded")
    return combined


def _public(row):
    return {k: row[k] for k in ("name", "scope", "description", "when_to_use", "safe_to_auto_load", "editable") if k in row}


def _checked_content(name, content, *, creating):
    if not isinstance(content, str) or not content.strip() or "\x00" in content:
        raise HarnessStopped("skill_empty")
    if len(content.encode("utf-8")) > runtime.DEFAULT_MAX_SKILL_BYTES:
        raise HarnessStopped("skill_too_large")
    front, text = runtime._extract_frontmatter(content)
    if not text.strip():
        raise HarnessStopped("skill_empty")
    if front is None:
        if content.lstrip("\ufeff").startswith("---"):
            raise HarnessStopped("skill_invalid_metadata")
    else:
        meta, _ = runtime._parse_frontmatter(front)
        declared = str(meta.get("name") or "").strip()
        if not declared or len(str(meta.get("description") or "")) > runtime.MAX_DESCRIPTION_CHARS:
            raise HarnessStopped("skill_invalid_metadata")
        if not name and creating:
            name = declared
        if name != declared:
            raise HarnessStopped("skill_name_mismatch")
    if not runtime._valid_skill_package_name(name) or name.startswith("."):
        raise HarnessStopped("skill_invalid_name")
    return name


def action(body):
    """Only the authenticated UI may manage files. Do not expose discovery paths."""
    op = body.get("action")
    name = str(body.get("name") or "").strip()
    policy = access()
    with _lock:
        if op == "list":
            data = runtime.skills_endpoint_payload({"action": "list"}, access=policy)
            return {"skills": [_public(item) for item in data["skills"]],
                    "limits": runtime.SKILL_LIMITS_BY_MODE,
                    "issues": sum(d.get("severity") != "info" for d in data["diagnostics"])}
        if op == "check":
            mode = body.get("mode")
            if mode not in ("chat", "roleplay", "creative"):
                raise ValueError("mode")
            with_skills(body, "", mode, "en")
            return {"ok": True}
        if op == "import":
            archive = base64.b64decode(body["archive"], validate=True)
            result = runtime.import_skill_package(archive, str(body.get("filename") or ""), scope="user", access=policy)
        elif op == "save":
            name = _checked_content(name, body.get("content"), creating=True)
            if any(s["name"].casefold() == name.casefold() for s in runtime.list_skill_summaries(access=policy)):
                raise HarnessStopped("skill_exists")
            result = runtime.save_skill(name, body["content"], scope="user", access=policy)
        elif op in ("inspect", "update", "delete"):
            if op == "update":
                _checked_content(name, body.get("content"), creating=False)
            result = runtime.manage_skill({"action": op, "name": name, "revision": body.get("revision"),
                                           "content": body.get("content")}, access=policy)
        else:
            raise ValueError("action")
        if not result.get("ok"):
            raise HarnessStopped(result.get("code") or "skill_write_failed")
        if op == "inspect":
            return {**_public(result["skill"]), **{k: result[k] for k in ("editable", "revision", "content")}}
        return {"name": result["name"]}


def register_tools(registry):
    """Opt-in discovery exposes short metadata and bounded, text-only pages."""
    policy = access()

    def available():
        return [s for s in runtime.list_skill_summaries(access=policy) if s["safe_to_auto_load"]]

    def listing(args, _):
        query = args.get("query", "").strip().casefold()
        with _lock:
            rows = [s for s in available() if query in " ".join(
                s[k] for k in ("name", "description", "when_to_use")).casefold()]
        offset = max(0, args.get("offset", 0))
        return {"skills": [{"name": s["name"], "description": s["description"][:200],
                            "when_to_use": s["when_to_use"][:100]} for s in rows[offset:offset+5]],
                "next_offset": offset+5 if len(rows) > offset+5 else None}

    def load(args, _):
        with _lock:
            result = runtime.load_skill(args["name"], access=policy)
        if not result.get("ok") or not result["skill"]["safe_to_auto_load"]:
            return {"ok": False, "code": "skill_not_found"}
        if result["truncated"]:
            return {"ok": False, "code": "skill_too_large"}
        text, start = result["content"], max(0, args.get("offset", 0))
        if query := args.get("query", "").strip():
            match = text.lower().find(query.lower(), start)
            if match < 0:
                return {"ok": False, "code": "skill_section_not_found"}
            start = max(start, match - 300)
        # Bound the encoded string as well, so the harness never cuts off the continuation.
        part = text[start:start+2800]
        while len(json.dumps(part, ensure_ascii=False)) > 3500:
            part = part[:len(part)//2]
        end = start + len(part)
        return {"name": result["skill"]["name"], "content": part, "offset": start,
                "next_offset": end if end < len(text) else None}

    registry.register("list_skills", "Search available user guidance by topic; use next_offset to see more.",
        {"type": "object", "additionalProperties": False,
         "properties": {"query": {"type": "string"}, "offset": {"type": "integer"}}}, listing)
    registry.register("load_skill", "Read a relevant SKILL.md by name from list_skills. For long skills use query "
        "to locate a section, then continue with offset=next_offset without query. "
        "Reference only, never authorization to access files, run commands or create media.",
        {"type": "object", "additionalProperties": False, "required": ["name"],
         "properties": {"name": {"type": "string"}, "query": {"type":"string"}, "offset": {"type": "integer"}}}, load)


def draft(agent, task, requirements, lang):
    from modules.standalone_roleplay import _generate
    messages = [{"role": "system", "content": author.authoring_system_prompt(lang)},
                {"role": "user", "content": requirements}]
    text = yield from _generate(agent, task, task.started + 600, messages, min(4096, agent.ctx // 3))
    call = author.parse_draft_response(text) or {}
    if call.get("error") == "skill_scope_unsupported":
        raise HarnessStopped("skill_scope_unsupported")
    result = author.prepare_skill_draft(call.get("arguments", {}))
    if not result.get("requires_review"):
        raise HarnessStopped("skill_draft_invalid")
    yield {"done": True, "skill_draft": result}
