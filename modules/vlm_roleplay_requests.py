"""Shared roleplay request fitting, without Studio UI or runtime imports."""

import json

from modules import vlm_context_budget, vlm_roleplay, vlm_roleplay_resources, vlm_tavern


def resource_plan(session, parsed, user_message, assistant_reply, turn_id, history):
    """Only a review of grounded story facts may propose durable writes."""
    signals = vlm_roleplay.normalize_director_resource_signals(parsed.get("resource_signals"), session)
    parsed["resource_signals"] = signals
    plan = vlm_roleplay_resources.build_plan(
        session, signals, user_message, assistant_reply, turn_id, history=history,
        turn_facts=parsed.get("turn_facts"),
        read_only=(vlm_roleplay._director_instruction_is_read_only(user_message)
                   or vlm_roleplay._director_instruction_is_non_fact_command(user_message)),
    )
    parsed.update(memories=[], world_book_updates=[], memory_deletions=[], chapter_update={},
                  chapter_summary="", visual_candidate={})
    return plan


def commit_director(session, parsed, turn_id, speaker_id, user_message, assistant_reply, evidence_ids):
    exchange = "\n\n".join(item for item in (user_message, assistant_reply) if item)
    return vlm_roleplay.execute_roleplay_skill(session, {
        "session_id": session["id"], "branch_id": session["active_branch_id"],
        "turn_id": turn_id, "action_id": f"director:{turn_id}",
        "expected_state_version": session["state_version"], "action": "update_scene",
        "payload": {
            "patches": parsed.get("patches") or [],
            "memories": parsed.get("memories") or [],
            "world_book_updates": parsed.get("world_book_updates") or [],
            "memory_deletions": parsed.get("memory_deletions") or [],
            "chapter_update": parsed.get("chapter_update") or {},
            "chapter_summary": parsed.get("chapter_summary") or "",
            "warnings": parsed.get("warnings") or [],
            "visual_candidate": parsed.get("visual_candidate") or {},
            "turn_facts": parsed.get("turn_facts") or {},
            "story_items": parsed.get("story_items") or [],
            "resource_signals": parsed["resource_signals"],
            "_incremental_runtime_state": True,
            "_director_attribution": {
                "enabled": True, "agenda_assistant_reply": assistant_reply,
                "speaker_id": speaker_id, "text": exchange,
                "user_message": user_message, "assistant_reply": exchange,
            },
        },
        "evidence_message_ids": evidence_ids, "confidence": 1.0,
    })


def fit_actor_context(session, context, params, history, latest_user_text):
    selected = list(history)
    original_prompt = params["prompt"]
    use_tavern = vlm_tavern.has_actor_instructions(session, context.get("speaker_id", ""))
    removed = 0
    while True:
        context["history"]["messages"] = selected
        prompt = vlm_roleplay.build_actor_turn_task(context, original_prompt)
        tavern = vlm_tavern.build_actor_messages(
            session, context, params["user_system_prompt"], selected, prompt,
            latest_user_text=latest_user_text,
        ) if use_tavern else {}
        messages = tavern.get("messages") or [
            {"role": "system", "content": params["user_system_prompt"]},
            *selected,
            {"role": "user", "content": prompt},
        ]
        budget = vlm_context_budget.request_budget(messages, context["n_ctx"], params["max_tokens"])
        budget["history_omitted"] = int(context.get("history_omitted") or 0) + removed
        if budget["fits"] or not selected:
            break
        # Remove only an oldest prefix. Persistent story data and the current input stay intact.
        excess = budget["input_tokens"] - budget["input_budget_tokens"]
        drop = 0
        released = 0
        while drop < len(selected) and released < excess:
            released += vlm_context_budget.estimate_message_tokens(selected[drop])
            drop += 1
        selected = selected[max(1, drop):]
        removed += max(1, drop)
    context["request_budget"] = budget
    context["history_omitted"] = budget["history_omitted"]
    history_chars = sum(len(row["role"]) + len(row["content"]) + 16 for row in selected)
    context["history_chars"] = history_chars
    context["history"].update(messages=selected, chars=history_chars, omitted=budget["history_omitted"])
    for block in context.get("blocks", []):
        if block.get("id") == "recent_dialogue":
            block.update(
                content="\n".join(f"{row['role']}: {row['content']}" for row in selected) or "(no recent dialogue)",
                items=len(selected), omitted=budget["history_omitted"],
            )
            block["chars"] = len(block["content"])
    params["prompt"] = prompt
    params["describe_roleplay_turn_task"] = prompt != original_prompt
    params["max_history"] = max(1, len(selected))
    params["describe_context_budget"] = budget
    report_content = json.dumps(budget, ensure_ascii=False, indent=2)
    context.setdefault("blocks", []).append({
        "id": "request_budget", "transport": "report",
        "content": report_content, "chars": len(report_content), "items": len(messages), "omitted": 0,
    })
    return selected, tavern, budget
