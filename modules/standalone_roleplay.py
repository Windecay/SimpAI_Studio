"""Model-independent story turns, using Studio's RP rules and the Agent queue."""

import base64
from contextlib import closing
import json
import time
import uuid

from modules import vlm_context_budget, vlm_roleplay as rp, vlm_roleplay_targets as targets, vlm_tavern
from modules import vlm_roleplay_requests as requests, vlm_roleplay_resources as resources
from modules import vlm_autoplay_guidance as guidance, vlm_roleplay_cognition as cognition, vlm_player_draft
from modules import vlm_roleplay_numeric as numeric, vlm_roleplay_outline as outline, vlm_story_packs as packs
from modules import standalone_chat_diagnostics as diagnostics
from modules.custom_llm_api import extract_stream_reasoning_delta, extract_stream_text_delta
from modules.vlm_harness import HarnessStopped
from modules.vlm_roleplay_reply import incomplete_reply_reason

CONVERSATION_SCHEMA = "simpai.describeVlmChat.conversation"


def _avatar_data_url(value):
    """Keep only small browser-generated WebP portraits in local RP cards."""
    prefix = "data:image/webp;base64,"
    if not isinstance(value, str) or len(value) > 420_000 or not value.startswith(prefix):
        return ""
    try:
        raw = base64.b64decode(value[len(prefix):], validate=True)
    except (ValueError, TypeError):
        return ""
    if not raw or len(raw) > 300_000:
        return ""
    return value


def character(value):
    if not isinstance(value, dict) or not isinstance(value.get("name"), str) or not value["name"].strip():
        raise ValueError("character")
    book = value.get("world_book")
    if isinstance(book, dict) and (not isinstance(book.get("entries", []), list)
                                  or len(book.get("entries", [])) > rp.MAX_WORLD_BOOK_ENTRIES):
        raise ValueError("world_book_limit")
    card = rp.default_character_card(value)
    avatar = _avatar_data_url(value.get("avatar_data_url"))
    if avatar:
        card["avatar_data_url"] = avatar
    # References and the raw import envelope are not portable between identities.
    card.update(avatar_asset_id="", reference_asset_ids=[], state_image_history=[])
    card["import_metadata"]["raw"] = {}
    card["example_dialogues"] = [row for row in card["example_dialogues"] if isinstance(row, str)]
    if card["id"] in ("player", "scene", "constructor", "prototype", "__proto__"):
        card["id"] = "character"
    return card


def preview(body):
    """Only the card's text chunks travel from the browser, never PNG pixels."""
    if "png_metadata" in body:
        raw = base64.b64decode(body["png_metadata"], validate=True)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("metadata")
        raw = rp._parse_tavern_png_metadata(raw, max_text_bytes=6 * 1024 * 1024)
    else:
        raw = body["data"]
    if not isinstance(raw, dict):
        raise ValueError("card")
    if body["action"] == "import_world":
        result = rp.import_tavern_world_book(raw)
        if not result.get("ok") or not result["world_book"]["entries"]:
            raise ValueError("world")
        return {"world_book": result["world_book"], "warnings": result.get("warnings", [])}
    if raw.get("schema") == rp.CHARACTER_SCHEMA:
        return {"character": character(raw), "warnings": []}
    result = rp.import_tavern_character_card(raw)
    if not result.get("ok"):
        raise ValueError("card")
    return {"character": character(result["character"]), "warnings": result.get("warnings", [])}


def _compact(session):
    # The core also materializes compatibility copies of the card and memories.
    # Rebuild those on demand instead of sending them with every draft save.
    result = {key: session[key] for key in (
        "schema", "version", "id", "conversation_id", "active_branch_id", "active_turn_id", "state_version",
        "character", "persona", "world_book", "story_state", "memory_store", "chapters", "skill_receipts",
        "created_at", "updated_at", "characters", "active_character_id", "story_origin", "entry_mode",
        "chat_partner_id", "tavern_preset", "story_outline", "director_config", "autoplay_config", "visual_config",
    ) if key in session}
    result["story_state"] = {k: v for k, v in result["story_state"].items() if k != "memories"}
    return result


def start(body, chat, lang):
    card = character(body["character"])
    if not isinstance(body.get("companions", []), list) or len(body.get("companions", [])) >= rp.MAX_ROLEPLAY_CHARACTERS:
        raise ValueError("cast")
    world = card.pop("world_book")
    cards = {card["id"]:card}
    for value in body.get("companions", []):
        other = character(value)
        if other["id"] in cards:
            other["id"] = uuid.uuid4().hex
        cards[other["id"]] = other
        for item in other["world_book"]["entries"]:
            world["entries"].append(dict(item, id=uuid.uuid4().hex))
    if len(cards) > rp.MAX_ROLEPLAY_CHARACTERS or len(world["entries"]) > rp.MAX_WORLD_BOOK_ENTRIES:
        raise ValueError("cast")
    persona = rp.default_persona(body.get("persona"))
    persona.update(id="player", reference_asset_ids=[])
    persona["name"] = persona["name"] or ("玩家" if lang == "cn" else "Player")
    session = rp.normalize_roleplay_session({
        "id": chat, "conversation_id": chat, "character": card, "characters":cards, "persona": persona, "world_book": world,
        "autoplay_config":{"speaker_mode": "current"},
        "tavern_preset":body.get("tavern_preset"),
        "story_state": {"scene": {"location": body.get("location"), "current_event": body.get("event"),
                                  "present_character_ids":list(cards)}},
    })
    return opening_story(session, card["first_message"])


def opening_story(session, opening):
    card = session["character"]
    opening = vlm_tavern.expand_macros(opening, {"char": card["name"], "user": session["persona"]["name"]})
    turns = [{"role":"assistant", "text":opening, "speaker":card["id"], "speakerName":card["name"],
              "known":cognition.observer_ids(session)}] if opening else []
    return {"roleplay": _compact(session), "turns": turns}


def snapshot(value, chat):
    if (not isinstance(value, dict) or value.get("schema") != rp.SESSION_SCHEMA
            or value.get("version") != rp.SESSION_VERSION or not isinstance(value.get("story_state"), dict)
            or not isinstance(value.get("memory_store"), dict) or not isinstance(value.get("world_book"), dict)):
        raise ValueError("story")
    if (type(value.get("state_version")) is not int or value["state_version"] < 0
            or value["story_state"].get("state_version") != value["state_version"]):
        raise ValueError("story_version")
    data = _compact(value)
    primary = character(data["character"])
    others = data.get("characters", {})
    if not isinstance(others, dict) or len(others) > rp.MAX_ROLEPLAY_CHARACTERS:
        raise ValueError("characters")
    cards = {}
    for key, item in others.items():
        card = character(item)
        if card["id"] != key:
            raise ValueError("character_id")
        cards[key] = card
    cards[primary["id"]] = primary
    active = data.get("active_character_id", primary["id"])
    if active not in cards or len(cards) > rp.MAX_ROLEPLAY_CHARACTERS:
        raise ValueError("speaker")
    data.update(id=chat, conversation_id=chat, character=cards[active], characters=cards)
    result = rp.normalize_roleplay_session(data)
    if set(result["characters"]) != set(cards):
        raise ValueError("characters")
    result["persona"]["reference_asset_ids"] = []
    result["visual_config"]["reference_asset_ids"] = []
    for runtime in [*result["story_state"]["characters"].values(), result["story_state"]["player_state"]]:
        runtime["current_appearance_asset_ids"] = []
    return _compact(result)


def edit_story(body, chat, lang):
    op = body["action"]
    if op == "import_pack":
        if (not isinstance(body.get("data"), dict) or body["data"].get("schema") != packs.SCHEMA
                or body["data"].get("assets") or not isinstance(body["data"].get("settings"), dict)):
            raise ValueError("pack")
        pack = packs.normalize_pack(body["data"])
        if len(pack["settings"]["characters"]) != len(body["data"]["settings"]["characters"]):
            raise ValueError("cast")
        raw = packs._session_from_settings(pack["settings"])
        session = rp.normalize_roleplay_session(dict(raw, id=chat, conversation_id=chat))
        return dict(opening_story(session, pack["opening"]), name=pack["name"][:80],
                    system_prompt=pack["narration_prompt"], suggestions=pack["suggested_actions"])
    session = snapshot(body["roleplay"], chat)
    if op == "export_pack":
        return packs.normalize_pack({"session":session, "name":body["name"], "opening":body.get("opening"),
                                     "narration_prompt":body.get("system_prompt", ""),
                                     "suggested_actions":body.get("suggestions", [])}, include_images=False)
    if op == "visual_story":
        candidate = {"should_generate":True, "prompt":body.get("hint", "")}
        result = rp.build_visual_generation_action(session, candidate, manual=True, lang=lang)
        return {"prompt":result["prompt"], "aspect_ratio":result["aspect_ratio"]}
    state = session["story_state"]
    for key, field in (("world_book","entries"), ("memory_store","items"), ("chapters","items")):
        if len(body["roleplay"][key][field]) > len(session[key][field]):
            raise ValueError("resources")
    present = state["scene"]["present_character_ids"]
    if not present or any(key not in session["characters"] for key in present):
        raise ValueError("presence")
    if session["active_character_id"] not in present:
        session["active_character_id"] = present[0]
        session["character"] = session["characters"][present[0]]
    return {"roleplay":session}


def _actor(session, history, prompt, custom, lang, ctx, limit, intent):
    speaker = session["active_character_id"]
    context = rp.build_roleplay_context(session, history, prompt, speaker, n_ctx=ctx, max_output_tokens=limit,
                                        reserved_input_chars=len(custom))
    system = rp.build_roleplay_system_prompt(session, lang, speaker, turn_intent=intent, context=context)
    if custom:
        system += "\n\n" + custom
    params = {"prompt": prompt, "user_system_prompt": system, "max_tokens": limit}
    selected, tavern, budget = requests.fit_actor_context(session, context, params, context["history"]["messages"], prompt)
    if not budget["fits"]:
        raise HarnessStopped("roleplay_context_budget")
    if tavern.get("messages"):
        return [{"role": row["role"], "content": row["content"]} for row in tavern["messages"]]
    return [
        {"role": "system", "content": system}, *selected, {"role": "user", "content": params["prompt"]},
    ]


def _check(task, deadline):
    if task.cancel.is_set():
        raise HarnessStopped("cancelled")
    if time.monotonic() >= deadline:
        raise HarnessStopped("task_timeout")


def _phase(task, name):
    if task.trace:
        task.trace.story_phase(name)


def _generate(agent, task, deadline, messages, limit, *, actor=False, phase="", autoplay=False):
    _check(task, deadline)
    if phase:
        _phase(task, phase)
    # Only retry the current RP operation. Other callers (cast and skill drafts)
    # have separate response contracts. Never replay a whole story turn.
    retry = min(12288 if actor else 6144, agent.ctx // 2) if phase and (not actor or autoplay) else 0
    limits = vlm_context_budget.text_output_limits(messages, agent.ctx, limit, retry)
    if not limits:
        raise HarnessStopped("roleplay_context_budget")
    for attempt, current_limit in enumerate(limits):
        _check(task, deadline)
        if phase and task.trace:
            task.trace.data.update(max_tokens=current_limit, attempt=attempt+1, output_chars=0)
        if attempt:
            yield {"stage":phase, "retry_limit":current_limit}
            _check(task, deadline)
        options = dict(stream=True, max_tokens=current_limit, temperature=0.75 if actor else 0.15,
                       stream_options={"include_usage": True})
        # Apply the selected level to dialogue, independently of the director's structured output.
        options.update(agent.thinking_options(task.effort, auxiliary=not actor))
        parts, finish, reasoning = [], "", False
        with closing(agent._chat_events(task, deadline, messages, options,
                                        meter=getattr(task, "meter", None) if actor else None)) as events:
            for event in events:
                _check(task, deadline)
                choice = (event.get("choices") or [{}])[0]
                finish = diagnostics.finish_reason(choice.get("finish_reason")) or finish
                if ((choice.get("delta") or {}).get("tool_calls") or event.get("strata_unread_tool_markup")
                        or event.get("strata_rejected_tool_calls")):
                    raise HarnessStopped("invalid_tool_calls")
                delta = extract_stream_text_delta(event)
                thought = extract_stream_reasoning_delta(event)
                reasoning = reasoning or bool(thought)
                if delta:
                    parts.append(delta)
                    if phase and task.trace:
                        task.trace.data["output_chars"] += len(delta)
                    if actor:
                        yield {"text": delta}
                if actor:
                    if thought:
                        yield {"thinking": thought}
                    if event.get("usage"):
                        yield {"usage": event["usage"]}
        _check(task, deadline)
        text = "".join(parts).strip()
        issue = diagnostics.output_error(finish, text, reasoning)
        if not issue and actor:
            issue = incomplete_reply_reason(text)
        if not issue:
            return text
        if issue != "output_limit" or attempt + 1 == len(limits):
            raise HarnessStopped(issue if phase else "incomplete")


def _direct(agent, task, deadline, session, prompt, reply, lang, history, intent, turn_id):
    speaker = session["active_character_id"]
    table = targets.entity_table(session, speaker)
    catalog = numeric.settlement_catalog(session, prompt, speaker, target_table=table)
    exchange = prompt + "\n\n" + reply
    context = rp.build_roleplay_context(session, [], exchange, speaker, audience="director", n_ctx=agent.ctx)
    request = targets.build_prompt(session, prompt, reply, table, speaker_id=speaker, lang=lang,
                                   n_ctx=agent.ctx, as_request=True, context=context, turn_intent=intent,
                                   numeric_enabled=bool(catalog))
    limit = min(3072, agent.ctx // 3)
    retry = ""
    for _ in range(2):
        text = yield from _generate(agent, task, deadline, [
            {"role": "system", "content": request["user_system_prompt"]},
            {"role": "user", "content": request["prompt"] + retry},
        ], limit, phase="director")
        proposal = rp._extract_json_object(text)
        if isinstance(proposal, dict) and isinstance(proposal.get("patches"), list):
            parsed = targets.decode_response(text, session, table, prompt, reply)
            if parsed["ok"] and not parsed.get("reference_issues"):
                break
        retry = ("\nCorrect the prior invalid output. Include patches and turn_facts. Use only the numbered "
                 "evidence IDs and target refs above. Omit unsupported changes. If this turn only recalls "
                 "existing facts, use patches: []. Return one JSON object.")
    else:
        raise ValueError("director")
    if catalog:
        yield {"stage":"numeric"}
        settlement_prompt = numeric.build_settlement_prompt(session, catalog, prompt, reply, speaker_id=speaker,
                                                             turn_intent=intent, lang=lang)
        response = yield from _generate(agent, task, deadline, [
            {"role":"system", "content": "Return the numeric settlement JSON contract only. Review every field. "
             "Use the specified evidence IDs. Keep entities separate."},
            {"role":"user", "content":settlement_prompt},
        ], min(6000, agent.ctx // 3), phase="numeric")
        settlement = numeric.parse_settlement(response, session, catalog, prompt, reply, speaker_id=speaker)
        if not settlement["ok"]:
            raise ValueError("numeric")
        parsed["patches"] = numeric.without_numeric_patches(session, parsed["patches"]) + settlement["patches"]
    plan = requests.resource_plan(session, parsed, prompt, reply, turn_id, history)
    report = resources.validate_response(plan, {}, session)
    if plan["tasks"]:
        yield {"stage": "memory"}
        resource_prompt = rp.build_director_resource_prompt(
            session, prompt, reply, parsed["turn_facts"], parsed["resource_signals"], lang,
            n_ctx=agent.ctx, resource_plan=plan)
        retry = ""
        # A corrected director response must not consume the memory writer's one repair attempt.
        for _ in range(2):
            text = yield from _generate(agent, task, deadline, [
                {"role": "system", "content": "Return only the JSON object requested by the resource director."},
                {"role": "user", "content": resource_prompt + retry},
            ], limit, phase="memory")
            resource_result = rp.parse_director_resource_response(text)
            report = resources.validate_response(plan, resource_result, session)
            if resource_result["ok"] and not report["missing"]:
                break
            reasons = ", ".join(issue["reason"] for issue in report["issues"][:4])
            retry = ("\nReturn a corrected complete JSON for every task. Copy task_id exactly. "
                     "Use exact, short quotes from the task source as evidence. Include specific memory keywords. "
                     "For an unchanged fact return a review with status unchanged, a reason and the matching "
                     "existing_ids from the candidates. Do not rewrite an existing memory for a recall question. "
                     "Rejected or missing: " + ", ".join(report["missing"]) + ". " + reasons)
        else:
            raise ValueError("resources")
        parsed.update(report["accepted"])
    parsed["chapter_update"].update(plan["chapter_update"])
    _check(task, deadline)
    result = requests.commit_director(session, parsed, turn_id, speaker, prompt, reply, [turn_id])
    if not result["ok"] or result.get("idempotent"):
        raise ValueError("unverified_story_update")
    if catalog:
        numeric.verify_settlement_commit(settlement, result["session"])
        if not settlement["ok"]:
            raise ValueError("numeric")
    if outline.actor_material(session, speaker) and not rp._director_instruction_is_read_only(prompt):
        result["session"]["story_outline"], _ = outline.apply_review(
            result["session"]["story_outline"], parsed.get("outline_progress"), reply,
            turn_id=turn_id, session=result["session"])
    verified = resources.verify_commit(plan, report, result["session"])
    # Long sources are paged. Keep the confirmed page and its continuation
    # cursor so the next turn doesn't keep rechecking page one forever.
    if not verified["ok"] and (
            not verified["chapter_transition_ok"] or verified["failed_count"]
            or any(row["status"] == "pending" and row["reason"] != "source_continues"
                   for row in verified["outcomes"])):
        raise ValueError("unverified_story_update")
    visual = plan.get("visual") and not plan["read_only"]
    return result["session"], result.get("visual_candidate") or {}, visual


def _scene_offer(agent, task, deadline, session, candidate, question, reply, lang, turn_id):
    """Reuse the verified resource proposal, or ask for one on a visual-only turn."""
    if not candidate:
        yield {"stage": "visual"}
        prompt = rp.build_director_resource_prompt(
            session, question, reply, {}, {"visual": True}, lang, n_ctx=agent.ctx)
        text = yield from _generate(agent, task, deadline, [
            {"role":"system", "content":"Return only the requested visual_candidate JSON. Do not update the story."},
            {"role":"user", "content":prompt},
        ], min(2048, agent.ctx // 4), phase="visual")
        parsed = rp.parse_director_resource_response(text)
        if not parsed["ok"]:
            raise ValueError("visual")
        candidate = parsed["visual_candidate"]
    if candidate.get("should_generate") is not True:
        return None
    # The model cannot opt into manual mode, supply asset IDs, or issue generation commands.
    visible = {k: candidate[k] for k in ("visible_characters", "visible_character_ids", "location", "time",
               "weather", "action", "camera", "lighting", "important_props", "appearance_changes") if k in candidate}
    action = rp.build_visual_generation_action(session, dict(visible, should_generate=True), turn_id=turn_id, lang=lang)
    if action and 0 < len(action["prompt"]) <= 24000 and "\x00" not in action["prompt"]:
        return action["prompt"]
    return None


def _history(body, session):
    rows = body["messages"][:-1]
    meta = body.get("story_history", [{} for _ in rows])
    if not isinstance(meta, list) or len(meta) != len(rows):
        raise HarnessStopped("invalid_request")
    result = []
    from modules.standalone_history import MESSAGE_FIELDS, turn_fields
    for row, entry in zip(rows, meta):
        if not isinstance(entry, dict):
            raise HarnessStopped("invalid_request")
        fields = turn_fields(entry)
        record = {**row, **{name:fields[key] for key, name in MESSAGE_FIELDS.items() if key in fields}}
        if row["role"] == "assistant" and not fields.get("speaker") and len(session["characters"]) == 1:
            record["roleplay_speaker_id"] = session["active_character_id"]
        result.append(record)
    return result


def _proposal(agent, task, deadline, session, history, lang, intent, *, autoplay):
    config = session["autoplay_config"]
    context = rp.build_roleplay_context(session, history, config["guidance"]["goal"],
                                        audience="player_proxy", n_ctx=agent.ctx)
    system = rp.build_player_proxy_prompt(session, history, lang, context=context, turn_intent=intent)
    prompt = "Propose the next input. " + json.dumps(
        {"initiative":config["initiative"], "length":config["reply_length"]})
    response = yield from _generate(agent, task, deadline, [
        {"role":"system", "content":system}, *context["history"]["messages"], {"role":"user", "content":prompt}
    ], min(1536, agent.ctx // 4), phase="proxy")
    directed = config["guidance"]
    policy = session["persona"].get("proxy_policy")
    result = guidance.review({"text":response}, directed, policy) if directed["enabled"] else {}
    proposal = vlm_player_draft.result_text({"text":result.get("candidate_text", response)})
    reasons = result.get("reasons") or guidance.pause_reasons(proposal, directed, policy)
    pause = reasons[0] if reasons else ""
    if not pause and rp.detect_repeated_player_turn(
            history, proposal, window=config["duplicate_window"],
            entity_names=[card["name"] for card in session["characters"].values()],
            scene_location=session["story_state"]["scene"]["location"])["duplicate"]:
        pause = "duplicate_turn"
    if autoplay and not pause:
        visible = {"chat_messages": context["history"]["messages"]}
        review_input = guidance.semantic_review_input(context, visible, proposal, intent)
        review = yield from _generate(agent, task, deadline, [
            {"role":"system", "content":guidance.SEMANTIC_REVIEW_SYSTEM},
            {"role":"user", "content":json.dumps(review_input, ensure_ascii=False, separators=(",", ":"))}
        ], min(1024, agent.ctx // 4), phase="continuity")
        decision = guidance.parse_semantic_review({"ok":True, "text":review}, proposal, review_input)
        if not decision or decision["verdict"] != "accept":
            pause = "review_required"
    return {"done":True, "proposal_text":proposal, "pause":pause}


def turn(agent, body, task, custom):
    """Only a completed turn can return a successor snapshot to the owning chat."""
    session = rp.normalize_roleplay_session(body["roleplay"])
    if body.get("ticket") or session["visual_config"]["frequency"] in ("off", "never", "disabled"):
        session["visual_config"]["enabled"] = False
    lang, history = body["language"], _history(body, session)
    prompt = body["messages"][-1]["content"]
    deadline = task.started + 600
    limit = min(6144, agent.ctx // 3)
    state = session["story_state"]
    intent = rp.normalize_roleplay_turn_intent(body.get("turn_intent"), state["player_state"])
    if body.get("story_action") == "outline":
        data = outline.draft_request(session, prompt, lang)
        text = yield from _generate(agent, task, deadline, [{"role":"system", "content":outline.SYSTEM_PROMPT},
            {"role":"user", "content":json.dumps(data, ensure_ascii=False)}], min(4096, agent.ctx // 3), phase="outline")
        yield {"done":True, "outline":outline.parse_draft({"text":text}, session, prompt)}
        return
    if body.get("story_action") in ("proxy", "draft"):
        yield (yield from _proposal(agent, task, deadline, session, history, lang, intent,
                                    autoplay=body["story_action"] == "proxy"))
        return
    present = [key for key in state["scene"]["present_character_ids"] if key in session["characters"]]
    if not present:
        raise HarnessStopped("no_speaker")
    selected = session["active_character_id"]
    speakers = [selected if selected in present else present[0]]
    mode = session["autoplay_config"]["speaker_mode"]
    if mode != "current" and len(present) > 1:
        yield {"stage":"speaker"}
        prior = next((row.get("roleplay_speaker_id") for row in reversed(history) if row["role"] == "assistant"), "")
        plan = yield from _generate(agent, task, deadline, [
            {"role":"system","content":rp.build_speaker_plan_prompt(session, mode, selected, prior, lang, intent)},
            {"role":"user","content":prompt}], min(1024, limit), phase="speaker")
        decision = rp.parse_speaker_plan_response(plan, session, mode, selected)
        if decision["stop_for_player"]:
            raise HarnessStopped("player_choice")
        speakers = decision["speakers"]
    session["story_outline"] = outline.prepare_turn(session["story_outline"], prompt, task.request_id, present)
    performances = []
    scene_request = None
    for index, speaker in enumerate(speakers):
        if speaker not in session["story_state"]["scene"]["present_character_ids"]:
            continue
        session["active_character_id"] = speaker
        session["character"] = session["characters"][speaker]
        turn_id = task.request_id if not index else f"{task.request_id[:92]}:{len(performances)}"
        # The same player action must not settle twice during a group exchange.
        question = prompt if not index else ("接着刚才的对话回应。" if lang == "cn" else "Respond to the preceding exchange.")
        perspective = intent if not index else "story_control"
        known = cognition.observer_ids(session)
        if len(session["characters"]) > 1:
            yield {"stage":"actor", "speaker":speaker, "speakerName":session["character"]["name"]}
        _phase(task, "actor")
        messages = _actor(session, history, question, custom, lang, agent.ctx, limit, perspective)
        reply = yield from _generate(agent, task, deadline, messages, limit, actor=True, phase="actor",
                                     autoplay=bool(body.get("autoplay_turn")))
        yield {"stage": "director"}
        _phase(task, "director")
        try:
            updated, candidate, visual = yield from _direct(
                agent, task, deadline, session, question, reply, lang, history, perspective, turn_id)
        except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
            if isinstance(exc, HarnessStopped) and exc.code in ("cancelled", "identity_context_changed", "browser_disconnected"):
                raise
            _check(task, deadline)
            pending = {"done": True, "finish": "stop", "story_pending": True}
            if task.trace:
                issue = HarnessStopped("invalid_story_update") if isinstance(exc, (ValueError, TypeError, KeyError)) else exc
                task.trace.pending_story = task.trace.failure(task, issue)
                if body.get("metrics") or body.get("autoplay_turn"):
                    pending["diagnostic"] = task.trace.pending_story
            if performances:
                # Retain each speaker's words, but commit no partial group state.
                pending["dialogue"] = [
                    {key:row[key] for key in ("speaker", "speakerName", "text", "known", "turnId")}
                    for row in performances
                ] + [dict(speaker=speaker, speakerName=session["character"]["name"], text=reply,
                          known=known, turnId=turn_id)]
            yield pending
            return
        fact = (updated["story_state"]["recent_turn_facts"] or [{}])[-1]
        observations = fact.get("observations", []) if fact.get("turn_id") == turn_id else []
        performances.append(dict(speaker=speaker, speakerName=session["character"]["name"], known=known,
                                 text=reply, turnId=turn_id, observations=observations, after=_compact(updated)))
        if visual:
            scene_request = (performances[-1], updated, candidate, question, reply, lang, turn_id)
        if not index:
            history.append(dict(role="user", content=prompt, roleplay_turn_intent=intent, roleplay_known_by=known))
        history.append(dict(role="assistant", content=reply, roleplay_speaker_id=speaker, roleplay_known_by=known,
                            roleplay_observations=observations))
        session = updated
    _check(task, deadline)
    if scene_request:
        row, *args = scene_request
        try:
            scene_prompt = yield from _scene_offer(agent, task, deadline, *args)
            if scene_prompt:
                row["scene_prompt"] = scene_prompt
        except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
            if isinstance(exc, HarnessStopped) and exc.code in ("cancelled", "identity_context_changed", "browser_disconnected"):
                raise
            _check(task, deadline)
            # An optional illustration must not invalidate the verified story.
            row["scene_unavailable"] = True
        _check(task, deadline)
    result = {"done":True, "finish":"stop", "roleplay":_compact(session)}
    if len(performances) > 1:
        result["performances"] = performances
    else:
        result["observations"] = performances[0]["observations"]
        for key in ("scene_prompt", "scene_unavailable"):
            if key in performances[0]:
                result[key] = performances[0][key]
    if body.get("autoplay_turn"):
        result["decision"] = rp.evaluate_autoplay_step(session, history=history[:-len(performances)-1],
            completed_turns=int(body["autoplay_turn"]), character_reply=reply)
    yield result
