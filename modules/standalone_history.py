"""Immutable RP states. The active dialogue holds small references, not growing copies."""
from functools import lru_cache
import re
import uuid

from modules.standalone_conversations import _open, _seal, text
from modules import vlm_roleplay as rp, vlm_roleplay_cognition as cognition


def _ref(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("snapshot")
    return value


def turn_fields(row):
    result = {key:text(row[key], limit) for key, limit in (
        ("speaker",160), ("speakerName",200), ("intent",32), ("visibility",32), ("messageId",240),
    ) if key in row}
    for key in ("before", "after"):
        if key in row:
            result[key] = _ref(row[key])
    if "known" in row:
        if not isinstance(row["known"], list) or len(row["known"]) > 21:
            raise ValueError("known")
        result["known"] = [text(key, 160) for key in row["known"]]
    if row.get("observations"):
        result["observations"] = cognition.normalize_observations(row["observations"])
    if row.get("control") is True:
        result["control"] = True
    return result


def routes(body, story, normalize):
    branches = body.get("branches", [])
    if not isinstance(branches, list) or len(branches) > 1024:
        raise ValueError("branches")
    result = []
    seen = {story["active_branch_id"]}
    for branch in branches:
        key = text(branch["id"], 160)
        turns = branch["turns"]
        if not key or key in seen or not isinstance(turns, list) or len(turns) > 50000:
            raise ValueError("branch")
        seen.add(key)
        result.append(dict(id=key, name=text(branch["name"], 200), ref=_ref(branch["ref"]),
                           parent=text(branch.get("parent",""), 160), turns=[normalize(t, story=True) for t in turns]))
    return dict(branches=result, routeName=text(body.get("routeName",""), 200),
                parentRoute=text(body.get("parentRoute",""), 160),
                suggestions=rp._clean_string_list(body.get("suggestions"), 6))


def read_state(db, chat, ref):
    row = db.execute("SELECT data FROM story_states WHERE chat=? AND ref=?", (chat, _ref(ref))).fetchone()
    if not row:
        raise ValueError("missing_state")
    return _open(row[0])


def restore_legacy_portraits(db, chat, record):
    """Old turns lost inline portraits on the first director commit."""
    from modules.standalone_roleplay import _avatar_data_url
    story = record["roleplay"]
    missing = {key for key, card in story["characters"].items() if not card.get("avatar_data_url")}
    for row in record["turns"]:
        if not missing:
            break
        if not row.get("before"):
            continue
        actors = missing.intersection(row.get("known", []))
        if not actors:
            continue
        missing.difference_update(actors)
        try:
            saved = read_state(db, chat, row["before"])
        except ValueError:
            continue
        for key in actors:
            card = saved.get("characters", {}).get(key, {})
            portrait = _avatar_data_url(card.get("avatar_data_url"))
            if portrait and card.get("name") == story["characters"][key].get("name"):
                story["characters"][key]["avatar_data_url"] = portrait
                if key == story["active_character_id"]:
                    story["character"]["avatar_data_url"] = portrait


def _references(record):
    for route in [record, *record["branches"]]:
        if "ref" in route:
            yield route["ref"]
        for row in route["turns"]:
            for item in [row, *row.get("variants", [])]:
                for key in ("before", "after"):
                    if key in item:
                        yield item[key]


def store_states(db, chat, record, pending, copy_from):
    from modules.standalone_roleplay import snapshot
    if not isinstance(pending, dict):
        raise ValueError("states")
    keep = set(_references(record))
    existing = {row[0] for row in db.execute("SELECT ref FROM story_states WHERE chat=?", (chat,))}
    for ref in keep - existing:
        state = pending.get(ref)
        if state is None and copy_from:
            state = read_state(db, text(copy_from, 80), ref)
        db.execute("INSERT INTO story_states VALUES (?,?,?)", (chat, ref, _seal(snapshot(state, chat))))
    db.executemany("DELETE FROM story_states WHERE chat=? AND ref=?", ((chat, ref) for ref in existing - keep))


MESSAGE_FIELDS = {"speaker":"roleplay_speaker_id", "speakerName":"roleplay_speaker_name",
                  "known":"roleplay_known_by", "visibility":"roleplay_visibility", "observations":"roleplay_observations",
                  "control":"roleplay_control_only", "intent":"roleplay_turn_intent", "story_pending":"story_pending"}


def export_story(chat, record, read):
    from modules.standalone_roleplay import CONVERSATION_SCHEMA
    state = lru_cache(maxsize=None)(read)

    def message(row, index, speaker):
        data = {"role":row["role"], "content":row["text"],
                "id":row.get("messageId") or row.get("turnId") or f"message_{index}"}
        if row.get("turnId"):
            data["turn_id"] = row["turnId"]
        data.update({external:row[key] for key, external in MESSAGE_FIELDS.items() if key in row})
        if row["role"] == "assistant" and not row.get("speaker"):
            data.update(roleplay_speaker_id=speaker["id"], roleplay_speaker_name=speaker["name"])
        for key in ("before", "after"):
            if row.get(key):
                data["roleplay_session_" + key] = state(row[key])
        if row.get("variants"):
            data.update(variants=[message(v, i, speaker) for i, v in enumerate(row["variants"])],
                        active_variant_index=row["variant"])
        return data

    def messages(rows, story):
        return [message(row, i, story["character"]) for i, row in enumerate(rows)
                if not row.get("failed") and not row.get("incomplete") and row["text"].strip()]

    story = record["roleplay"]
    branches = []
    for route in record.get("branches", []):
        saved = state(route["ref"])
        branches.append(dict(branch_id=route["id"], title=route["name"], parent_branch_id=route["parent"],
                             session=saved, messages=messages(route["turns"], saved)))
    return dict(schema=CONVERSATION_SCHEMA, version=9, conversation_id=chat, chatMode="roleplay",
                roleplayTurnIntent=record.get("roleplay_turn_intent", "auto"),
                autoAttachPreviousImage=record.get("autoAttachPreviousImage", False),
                title=record["name"], messages=messages(record["turns"], story), roleplay_branches=branches,
                roleplay_session=story, systemPromptManualOverride=True, customSystemPrompt=record["system_prompt"],
                roleplay_route_title=record.get("routeName",""), roleplay_parent_branch_id=record.get("parentRoute",""))


def import_story(data, chat):
    from modules.standalone_roleplay import CONVERSATION_SCHEMA, snapshot
    if (not isinstance(data, dict) or data.get("schema") != CONVERSATION_SCHEMA
            or data.get("version") not in (8, 9) or data.get("chatMode") != "roleplay"
            or any(data.get(k) for k in ("roleplay_archive_format", "roleplay_message_pool", "roleplay_state_history"))):
        raise ValueError("archive")
    states = {}

    def validated(raw):
        if (not isinstance(raw, dict) or type(raw.get("state_version")) is not int or raw["state_version"] < 0
                or not isinstance(raw.get("story_state"), dict)
                or raw["story_state"].get("state_version") != raw["state_version"]):
            raise ValueError("story")
        session = snapshot(raw, chat)
        for group, field in (("memory_store","items"), ("world_book","entries"), ("chapters","items")):
            store = raw.get(group, {})
            if (not isinstance(store, dict) or not isinstance(store.get(field, []), list)
                    or len(store.get(field, [])) > len(session[group][field])):
                raise ValueError("resources")
        return session

    def remember(raw):
        ref = uuid.uuid4().hex
        states[ref] = validated(raw)
        return ref

    def message(item, role=None):
        if (not isinstance(item, dict) or item.get("role", role) not in ("user", "assistant")
                or any(item.get(k) for k in ("images", "documents", "actions", "media_assets", "pending",
                                             "roleplay_history_before", "roleplay_history_after"))):
            raise ValueError("message")
        row = dict(role=item.get("role", role), text=text(item.get("content", item.get("text")), 1_000_000))
        if not row["text"].strip():
            raise ValueError("message")
        if item.get("id"):
            row["messageId"] = item["id"]
        if item.get("turn_id"):
            row["turnId"] = item["turn_id"]
        for key, external in MESSAGE_FIELDS.items():
            if item.get(external) is not None:
                row[key] = item[external]
        for key in ("before", "after"):
            raw = item.get("roleplay_session_" + key)
            if raw is not None:
                row[key] = remember(raw)
        if item.get("variants"):
            if role or not isinstance(item["variants"], list):
                raise ValueError("variant")
            row.update(variants=[message(v, row["role"]) for v in item["variants"]],
                       variant=item.get("active_variant_index", 0))
        return row

    def messages(source):
        if not isinstance(source, list):
            raise ValueError("messages")
        return [message(item) for item in source]

    session = validated(data["roleplay_session"])
    branches, seen = [], set()
    index = data.get("roleplay_branches", [])
    if not isinstance(index, list) or len(index) > 1025:
        raise ValueError("branches")
    for branch in index:
        key = branch["branch_id"]
        raw = branch["session"]
        if raw["active_branch_id"] != key or key in seen:
            raise ValueError("branch")
        seen.add(key)
        if key == session["active_branch_id"]:
            # Studio includes the active route in its index as well as at the root.
            validated(raw)
            if not isinstance(branch["messages"], list):
                raise ValueError("messages")
            continue
        rows = messages(branch["messages"])
        branches.append(dict(id=key, name=branch.get("title") or branch.get("name") or key,
                             parent=branch.get("parent_branch_id") or "", ref=remember(raw), turns=rows))
    legacy = "story_control" if session["autoplay_config"].get("mode") == "story_control" else "auto"
    return dict(id=chat, roleplay=session, turns=messages(data["messages"]), branches=branches, states=states,
                roleplay_turn_intent=data.get("roleplayTurnIntent") or data.get("roleplay_turn_intent") or legacy,
                autoAttachPreviousImage=data.get("autoAttachPreviousImage") is True,
                routeName=data.get("roleplay_route_title",""), parentRoute=data.get("roleplay_parent_branch_id",""),
                name=data.get("title","")[:80], system_prompt=data.get("customSystemPrompt",""))
