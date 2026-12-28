"""Private standalone chats. Studio identities, jobs and file grants live elsewhere."""
from contextlib import closing
import json
import re
import secrets
import sqlite3
import time

from modules import standalone_goal
from modules.agent_mcp_client import ConnectionError, _protect
from modules.vlm_document_runtime import MAX_DOCUMENT_CHARS
from modules.vlm_system_prompt_templates import (
    DEFAULT_TEMPLATE_CSV, MAX_TEMPLATE_CHARS, list_vlm_system_prompt_templates,
)


class RevisionConflict(Exception):
    pass


def text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError("text")
    return value


def system_prompt(body, default):
    # An empty custom prompt is distinct from an old client omitting the field.
    return text(body.get("system_prompt", default), MAX_TEMPLATE_CHARS)


def result_options(body):
    """Read the user's post-generation choice, never a model tool argument."""
    mode = body.get("result_mode", "off")
    if mode not in ("off", "review", "improve"):
        raise ValueError("result_mode")
    options = dict(result_mode=mode, followup=text(body.get("followup", ""), 2000).strip() if mode != "off" else "")
    # Opaque browser attachment, never an OS path or a grant for native file access.
    folder = body.get("output_folder")
    if folder and body.get("permission") != "read" and not body.get("workspace_read_only"):
        if not isinstance(folder, str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", folder):
            raise ValueError("output_folder")
        options["output_folder"] = folder
    return options


def chat_effort(body, *, remote):
    # Earlier API chats sent medium for "on" and omitted the parameter for "off".
    # Local chats instead used the model default for "on" and explicitly disabled thinking for "off".
    enabled = body.get("thinking") is True
    fallback = ("medium" if enabled else "auto") if remote else ("on" if enabled else "none")
    value = body.get("reasoning_effort", fallback)
    if value not in ("auto", "none", "on", "low", "medium", "high", "xhigh", "max"):
        raise ValueError("reasoning_effort")
    return value


def _activity(rows):
    """A small display record. File snapshots, tool payloads and stream IDs stay out of chat history."""
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError("activity")
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.get("state") not in ("running", "done", "failed", "stopped"):
            raise ValueError("activity")
        name = text(row.get("name"), 96)
        entry = {"name": name, "state": row["state"]}
        for key in ("at", "end", "ms"):
            if key in row:
                if type(row[key]) is not int or not 0 <= row[key] <= 2**53 - 1:
                    raise ValueError("activity")
                entry[key] = row[key]
        if name in ("calculate", "local_time", "load_skill") and "detail" in row:
            entry["detail"] = text(row["detail"], 256)
        if name == "studio_plan" and row["state"] == "failed":
            from modules.standalone_chat_diagnostics import ERRORS
            if isinstance(row.get("issue"), str) and row["issue"] in ERRORS:
                entry["issue"] = row["issue"]
        if name == "update_plan" and "steps" in row:
            from modules.vlm_coordination import plan
            entry["steps"] = plan(row["steps"])
        if name == "delegate_tasks" and "workers" in row:
            workers = row["workers"]
            if not isinstance(workers, list) or not 2 <= len(workers) <= 3:
                raise ValueError("workers")
            entry["workers"] = []
            for item in workers:
                if not isinstance(item, dict) or item.get("state") not in ("queued", "running", "done", "failed", "stopped"):
                    raise ValueError("worker")
                entry["workers"].append({"title": text(item.get("title"), 64), "state": item["state"]})
        if name == "compact_context" and "through" in row:
            if type(row["through"]) is not int or not 0 < row["through"] <= 50000:
                raise ValueError("through")
            entry.update(through=row["through"], extract=row.get("extract") is True)
        if name == "ask_user":
            if row.get("issue") == "question_expired":
                entry["issue"] = "question_expired"
            for key, limit in (("question", 480), ("reply", 2000)):
                if key in row:
                    entry[key] = text(row[key], limit)
        if name in ("run_command", "run_workspace_tests"):
            if name == "run_workspace_tests" and row.get("suite") in ("unittest", "pytest", "node"):
                entry["suite"] = row["suite"]
            if "program" in row:
                entry["program"] = text(row["program"], 64)
            if type(row.get("exitCode")) is int:
                entry["exitCode"] = row["exitCode"]
            if "issue" in row:
                entry["issue"] = text(row["issue"], 64)
        if name.startswith("workspace.files."):
            if row["state"] == "failed" and "issue" in row:
                entry["issue"] = text(row["issue"], 64)
            if "path" in row:
                entry["path"] = text(row["path"], 512)
            if row["state"] == "failed" and "error" in row:
                entry["error"] = text(row["error"], 512)
            if name == "workspace.files.read" and row["state"] == "done" and "byteRange" in row:
                span = row["byteRange"]
                if (not isinstance(span, list) or len(span) != 3 or not all(type(n) is int for n in span)
                        or not 0 <= span[0] <= span[1] <= span[2] < 2**53):
                    raise ValueError("activity")
                entry["byteRange"] = span
            if name == "workspace.files.write" and row["state"] == "done":
                if row.get("operation") in ("created", "updated"):
                    entry["operation"] = row["operation"]
                for key in ("added", "removed", "lines"):
                    if key in row:
                        if type(row[key]) is not int or not 0 <= row[key] <= 2**53 - 1:
                            raise ValueError("activity")
                        entry[key] = row[key]
        result.append(entry)
    return result


def _turn(row, *, story=False, variant=False):
    if not isinstance(row, dict) or row.get("role") not in ("user", "assistant"):
        raise ValueError("turn")
    result = {"role": row["role"], "text": text(row.get("text"), 1_000_000)}
    for key, limit in (("turnId", 100), ("reasoning", 1_000_000)):
        if key in row:
            result[key] = text(row[key], limit)
    for key in ("failed", "incomplete", "story_pending", "edited"):
        if row.get(key) is True:
            result[key] = True
    for key in ("names", "tools"):
        if key in row:
            if not isinstance(row[key], list) or len(row[key]) > 100:
                raise ValueError("turn")
            result[key] = [text(item, 2048) for item in row[key]]
    if row["role"] == "user" and not story and "documents" in row:
        documents = row["documents"]
        if not isinstance(documents, list) or len(documents) > 4 or any(not isinstance(item, dict) for item in documents):
            raise ValueError("turn")
        result["documents"] = [
            {"name": text(item.get("name"), 2048), "ref": text(item.get("ref"), 174),
             "text": text(item.get("text"), MAX_DOCUMENT_CHARS)}
            for item in documents
        ]
    if "media" in row:
        media = row["media"]
        if not isinstance(media, list) or len(media) > 4:
            raise ValueError("turn")
        result["media"] = []
        for item in media:
            if not isinstance(item, dict):
                raise ValueError("turn")
            name = text(item.get("name"), 160).strip()
            kind = text(item.get("type"), 16).strip()
            if kind not in ("image", "video", "audio"):
                raise ValueError("turn")
            source = {key: item[key] for key in ("local", "job", "index", "url") if key in item}
            if set(source) == {"local"}:
                if not isinstance(source["local"], str) or not re.fullmatch(r"[a-f0-9]{32}", source["local"]):
                    raise ValueError("turn")
            elif set(source) == {"job", "index"}:
                if (not isinstance(source["job"], str) or not re.fullmatch(r"[a-f0-9]{32}", source["job"])
                        or type(source["index"]) is not int or not 0 <= source["index"] < 100):
                    raise ValueError("turn")
            elif set(source) == {"url"}:
                if not isinstance(source["url"], str) or len(source["url"]) > 2_000_000 or not source["url"].startswith("data:image/"):
                    raise ValueError("turn")
            else:
                raise ValueError("turn")
            result["media"].append({"name": name, "type": kind, **source})
    if len(result.get("media", ())) + len(result.get("documents", ())) > 4:
        raise ValueError("turn")
    if row["role"] == "assistant" and "activity" in row:
        result["activity"] = _activity(row["activity"])
    if not story and row["role"] == "assistant" and row.get("existing_job"):
        result["existing_job"] = text(row["existing_job"], 64)
    if not story and row["role"] == "assistant" and isinstance(row.get("creation"), dict):
        info = row["creation"]
        result["creation"] = dict(creation_issue=text(info.get("creation_issue"), 100),
                                  creation_request=text(info.get("creation_request"), 16000),
                                  video=info.get("video") is True)
    if not story and row["role"] == "assistant" and row.get("goal_state") in standalone_goal.STATES:
        result["goal_state"] = row["goal_state"]
    if not story and row["role"] == "assistant" and "castDraft" in row:
        from modules.standalone_cast import review_draft
        result["castDraft"] = review_draft(row["castDraft"])
    if row["role"] == "assistant" and "metrics" in row:
        from modules.standalone_metrics import clean
        if metrics := clean(row["metrics"]):
            result["metrics"] = metrics
    if row["role"] == "assistant" and "diagnostic" in row:
        from modules.standalone_chat_diagnostics import clean
        diagnostic = clean(row["diagnostic"])
        if diagnostic.get("code") and (result.get("incomplete") or result.get("story_pending") or diagnostic["code"] == "storage_failed"):
            result["diagnostic"] = diagnostic
    if story:
        from modules.standalone_history import turn_fields
        result.update(turn_fields(row))
        if row["role"] == "assistant" and result.get("after") and not result.get("story_pending"):
            if row.get("scene_prompt"):
                result["scene_prompt"] = text(row["scene_prompt"], 24000)
            elif row.get("scene_unavailable") is True:
                result["scene_unavailable"] = True
            suggestion = row.get("location_suggestion")
            if isinstance(suggestion, str) and 0 < len(suggestion) <= 80 and suggestion.isprintable():
                result["location_suggestion"] = suggestion
        if row.get("variants"):
            variants = row["variants"]
            index = row.get("variant", 0)
            if (variant or not isinstance(variants, list) or len(variants) > 500
                    or type(index) is not int or not 0 <= index < len(variants)):
                raise ValueError("variants")
            result.update(variants=[_turn(item, story=True, variant=True) for item in variants], variant=index)
    return result


def _conversation(body, default):
    turns = body.get("turns")
    if not isinstance(turns, list) or len(turns) > 50000:
        raise ValueError("turns")
    record = {
        "name": text(body.get("name", ""), 80).strip(),
        "turns": [_turn(row, story="roleplay" in body) for row in turns],
        "system_prompt": system_prompt(body, default),
        "thinking": body.get("thinking") is True,
        "draft": text(body.get("draft", ""), 24000),
        "followup": text(body.get("followup", ""), 2000),
    }
    if "reasoning_effort" in body:
        record["reasoning_effort"] = chat_effort(body, remote=False)
    if body.get("control_vector") in ("qwen4", "flash-next"):
        record["control_vector"] = body["control_vector"]
    if "roleplay" not in body:
        if "result_mode" in body:
            record["result_mode"] = result_options(body)["result_mode"]
        if "image_size" in body:
            from modules.standalone_cloud import valid_size
            size = body["image_size"]
            if not valid_size(size):
                raise ValueError("image_size")
            record["image_size"] = size
        if isinstance(body.get("direct_image"), bool):
            record["direct_image"] = body["direct_image"]
        if "project" in body:
            # The sidebar stores a grouping label only. No path, handle or execution grant.
            group = body["project"]
            if not isinstance(group, dict) or set(group) != {"id", "name"}:
                raise ValueError("project")
            identifier = text(group["id"], 36)
            name = text(group["name"], 255).strip()
            if (not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identifier)
                    or not name or name in (".", "..") or re.search(r"[/\\:\x00-\x1f]", name)):
                raise ValueError("project")
            record["project"] = {"id": identifier, "name": name}
        if "goal" in body:
            goal = body["goal"]
            if not isinstance(goal, dict) or not goal.get("turn"):
                raise ValueError("goal")
            record["goal"] = dict(text=standalone_goal.objective(goal.get("text")), turn=text(goal["turn"], 100))
        if "branch" in body:
            branch = body["branch"]
            if not isinstance(branch, dict) or set(branch) != {"parent_id", "turn_id", "created_at"}:
                raise ValueError("branch")
            parent_id = text(branch["parent_id"], 80)
            turn_id = text(branch["turn_id"], 100)
            created_at = branch["created_at"]
            if (not parent_id or "/" in parent_id or "\\" in parent_id
                    or type(created_at) is not int or not 0 <= created_at < 2**53):
                raise ValueError("branch")
            record["branch"] = {"parent_id": parent_id, "turn_id": turn_id, "created_at": created_at}
        # Full access is a live tab decision, never an archive preference.
        if body.get("permission") in ("read", "auto"):
            record["permission"] = body["permission"]
    if "skill_names" in body or "skill_auto" in body:
        from modules.standalone_skills import selection
        record.update(selection(body, "roleplay" if "roleplay" in body else "chat"))
    if "memory" in body and "roleplay" not in body:
        from modules.standalone_context import memory
        record["memory"] = memory(body["memory"])
        if record["memory"]["through"] > len(turns):
            raise ValueError("through")
    if "roleplay" in body:
        from modules.standalone_roleplay import scene_library, snapshot
        from modules.standalone_history import routes
        record["roleplay"] = snapshot(body["roleplay"], body["id"])
        if "scene_library" in body and not body.get("ticket"):
            record["scene_library"] = scene_library(body["scene_library"])
        legacy = record["roleplay"]["autoplay_config"].get("mode") == "story_control"
        intent = body.get("roleplay_turn_intent", "story_control" if legacy else "auto")
        if intent not in ("auto", "character", "story_control"):
            raise ValueError("roleplay_turn_intent")
        record["roleplay_turn_intent"] = intent
        record["autoAttachPreviousImage"] = body.get("autoAttachPreviousImage") is True
        record["unloadAfterChat"] = body.get("unloadAfterChat") is True
        record.update(routes(body, record["roleplay"], _turn))
    return record


def _seal(value):
    return _protect(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _open(blob):
    return json.loads(_protect(blob, decrypt=True))


def _readable(rows):
    # A portable disk may contain records protected by a different Windows
    # account. Leave them intact and never make one unavailable row block a list.
    for row in rows:
        try:
            yield (*row[:-1], _open(row[-1]))
        except ConnectionError as exc:
            if exc.code != "credential_store_unavailable":
                raise


class Conversations:
    """One revision per chat; a second tab must never replace a newer save."""

    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / "conversations.sqlite3"
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY, revision INTEGER, saved INTEGER, title BLOB, data BLOB, write_id TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS templates (id TEXT PRIMARY KEY, data BLOB)")
            db.execute("CREATE TABLE IF NOT EXISTS characters (id TEXT PRIMARY KEY, name BLOB, data BLOB)")
            db.execute("""CREATE TABLE IF NOT EXISTS story_states (
                chat TEXT, ref TEXT, data BLOB NOT NULL, PRIMARY KEY(chat, ref))""")
            db.execute("""CREATE TABLE IF NOT EXISTS chat_tasks (
                chat TEXT, request TEXT, result BLOB, PRIMARY KEY(chat, request))""")
            db.execute("""CREATE TABLE IF NOT EXISTS chat_task_events (
                chat TEXT, request TEXT, sequence INTEGER, created INTEGER, data BLOB NOT NULL,
                PRIMARY KEY(chat, request, sequence))""")
            db.execute("""CREATE INDEX IF NOT EXISTS chat_task_events_created
                         ON chat_task_events(chat, request, sequence)""")
            db.execute("CREATE TABLE IF NOT EXISTS workspace_names (chat TEXT PRIMARY KEY, name TEXT UNIQUE)")
            db.execute("CREATE TABLE IF NOT EXISTS chat_projects (chat TEXT PRIMARY KEY, metadata BLOB NOT NULL)")
            # Browser directory handles are scoped to an origin and this archive.
            # Neither a native path nor a command grant is stored here.
            db.execute("""CREATE TABLE IF NOT EXISTS browser_workspace (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), namespace TEXT NOT NULL, port INTEGER)""")
            with db:
                db.execute("INSERT OR IGNORE INTO browser_workspace VALUES (1,?,NULL)", (secrets.token_hex(16),))
            self.folder_owner, self.browser_port = db.execute(
                "SELECT namespace, port FROM browser_workspace WHERE singleton=1").fetchone()

    def remember_browser_port(self, port):
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.execute("UPDATE browser_workspace SET port=? WHERE singleton=1 AND port IS NULL", (port,))
            self.browser_port = db.execute("SELECT port FROM browser_workspace WHERE singleton=1").fetchone()[0]

    def workspace_name(self, chat, *, create):
        from modules.standalone_resources import workspace_name
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            if create:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT c.title, w.name FROM chats c LEFT JOIN workspace_names w ON c.id=w.chat
                              WHERE c.id=?""", (chat,)).fetchone()
            if row is None or chat.startswith("studio-rp:"):
                raise RevisionConflict()
            title = _open(row[0])
            if row[1] or not create:
                return row[1]
            name = workspace_name(chat, title)
            db.execute("INSERT INTO workspace_names VALUES (?,?)", (chat, name))
            return name

    @staticmethod
    def _pending(record, request):
        turns = record.get("turns", [])
        return ("roleplay" not in record and isinstance(turns, list) and len(turns) >= 2
                and isinstance(turns[-2], dict) and isinstance(turns[-1], dict) and turns[-2].get("turnId") == request
                and turns[-2].get("role") == "user" and turns[-1].get("role") == "assistant"
                and turns[-1].get("incomplete") is True)

    def reserve_task(self, chat, request, prompt, revision, *, use_chat_space=False):
        """A committed placeholder and a unique request are required before starting work."""
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM chats WHERE id=? AND revision=?", (chat, revision)).fetchone()
            record = _open(row[0]) if row else {}
            if not self._pending(record, request) or record["turns"][-2]["text"] != prompt:
                raise RevisionConflict()
            if record.get("project") and use_chat_space:
                from modules.standalone_workspace import ProjectError
                raise ProjectError("project_disconnected")
            if not db.execute("INSERT OR IGNORE INTO chat_tasks VALUES (?,?,NULL)", (chat, request)).rowcount:
                raise RevisionConflict()
            return record["name"][:40]

    def complete_task(self, chat, request, answer, memory=None, error=""):
        # Do not change the editor revision or save a stale copy of the model settings/draft.
        result = {"answer": _turn(answer), "error": text(error, 96)}
        if memory:
            from modules.standalone_context import memory as validate
            result["memory"] = validate(memory)
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            if not db.execute("UPDATE chat_tasks SET result=? WHERE chat=? AND request=? AND result IS NULL",
                              (_seal(result), chat, request)).rowcount:
                raise RevisionConflict()

    def record_task_event(self, chat, request, sequence, snapshot):
        """Persist a safe turn checkpoint without exposing transient tool payloads."""
        if (not isinstance(chat, str) or not isinstance(request, str)
                or type(sequence) is not int or sequence < 1 or not isinstance(snapshot, dict)):
            raise ValueError("task_event")
        payload = _seal(snapshot)
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            db.execute("""INSERT OR REPLACE INTO chat_task_events
                          (chat, request, sequence, created, data) VALUES (?,?,?,?,?)""",
                       (chat, request, sequence, time.time_ns(), payload))

    def read_task_events(self, chat, request, after=0, limit=128):
        """Read persisted checkpoints after an opaque sequence cursor."""
        if (not isinstance(chat, str) or not isinstance(request, str)
                or type(after) is not int or after < 0
                or type(limit) is not int or not 1 <= limit <= 512):
            raise ValueError("task_event")
        with closing(sqlite3.connect(self.path, timeout=4)) as db:
            rows = db.execute("""SELECT sequence, data FROM chat_task_events
                                 WHERE chat=? AND request=? AND sequence>?
                                 ORDER BY sequence LIMIT ?""",
                              (chat, request, after, limit)).fetchall()
        return [{"sequence": sequence, **_open(data)} for sequence, data in rows]

    def recover_unfinished_tasks(self):
        """Seal tasks left without a result when the Agent process was restarted."""
        recovered = 0
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            rows = db.execute("""SELECT c.id, c.data, t.request
                                 FROM chats c JOIN chat_tasks t ON t.chat=c.id
                                 WHERE t.result IS NULL""").fetchall()
            for chat, blob, request in rows:
                try:
                    record = _open(blob)
                    turns = record.get("turns", [])
                    if not self._pending(record, request):
                        continue
                    checkpoint = db.execute(
                        """SELECT data FROM chat_task_events
                           WHERE chat=? AND request=?
                           ORDER BY sequence DESC LIMIT 1""",
                        (chat, request),
                    ).fetchone()
                    snapshot = _open(checkpoint[0]) if checkpoint else {}
                    candidate = snapshot.get("answer") if isinstance(snapshot, dict) else None
                    answer = _turn(candidate if isinstance(candidate, dict) else turns[-1])
                    answer["incomplete"] = True
                    answer["diagnostic"] = {"code": "interrupted", "request": request}
                    result = {"answer": answer, "error": "interrupted"}
                    memory = snapshot.get("memory") if isinstance(snapshot, dict) else None
                    if memory:
                        result["memory"] = memory
                    if db.execute("""UPDATE chat_tasks SET result=?
                                     WHERE chat=? AND request=? AND result IS NULL""",
                                  (_seal(result), chat, request)).rowcount:
                        recovered += 1
                except (ConnectionError, ValueError, TypeError, KeyError):
                    continue
        return recovered

    def _merge_task(self, db, key, record):
        turns = record["turns"]
        if len(turns) < 2 or "roleplay" in record:
            return
        request = turns[-2].get("turnId")
        if not request or not self._pending(record, request) or turns[-1].get("edited"):
            return
        row = db.execute("SELECT result FROM chat_tasks WHERE chat=? AND request=?", (key, request)).fetchone()
        if not row or not row[0]:
            return
        result = _open(row[0])
        answer = result["answer"]
        # Browser-only line counts are more precise than the model-facing receipt.
        for prior, step in zip(turns[-1].get("activity", []), answer.get("activity", [])):
            if (step["name"] == prior["name"] == "workspace.files.write" and step.get("path") == prior.get("path")
                    and step["state"] == prior["state"] == "done"):
                step.update({k: prior[k] for k in ("added", "removed", "lines", "operation") if k in prior})
        turns[-1] = answer
        if result.get("memory"):
            record["memory"] = result["memory"]
        if result["error"]:
            if "diagnostic" not in answer:
                # Older workers kept the error separately and the editor discarded it on save.
                from modules.standalone_chat_diagnostics import clean, request_ref
                legacy = clean({"code": result["error"], "request": request_ref(request)})
                if "code" in legacy:
                    answer["diagnostic"] = legacy
            turns[-2]["failed"] = True
            if not record["draft"] and record.get("goal", {}).get("turn") != request:
                record["draft"] = turns[-2]["text"][:24000]
        else:
            turns[-2].pop("failed", None)

    def action(self, body, default, lang):
        op = body["action"]
        with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
            if op in ("import_character", "import_world"):
                from modules.standalone_roleplay import preview
                return preview(body)
            if op == "import_tavern":
                from modules.vlm_roleplay import import_tavern_preset
                result = import_tavern_preset(body["data"])
                if not result["ok"]:
                    raise ValueError("preset")
                return {"preset":result["preset"]}
            if op == "characters":
                rows = db.execute("SELECT id, name FROM characters ORDER BY rowid DESC")
                return {"characters": [{"id": key, "name": name} for key, name in _readable(rows)]}
            if op == "list":
                rows = db.execute("""SELECT c.id, c.revision, p.metadata, c.title FROM chats c
                                     LEFT JOIN chat_projects p ON p.chat=c.id ORDER BY c.saved DESC, c.rowid DESC""")
                return {"chats": [dict(id=key, revision=rev, title=title,
                                      **({"project": _open(project)} if project else {}))
                                  for key, rev, project, title in _readable(rows)],
                        "default": default, "max_chars": MAX_TEMPLATE_CHARS}
            if op == "templates":
                builtins = list_vlm_system_prompt_templates({"lang": lang}, root=DEFAULT_TEMPLATE_CSV)
                return {"templates": [dict(id=key, **data) for key, data in
                                      _readable(db.execute("SELECT id, data FROM templates ORDER BY rowid DESC"))],
                        "builtins": [{"name": item["name"], "content": item["content"]}
                                     for item in builtins["templates"]]}
            key = text(body["id"], 80)
            if not re.fullmatch(r"[a-zA-Z0-9_:-]+", key):
                raise ValueError("id")
            if op == "start_story":
                from modules.standalone_roleplay import start
                return start(body, key, lang)
            if op in ("edit_story", "visual_story", "memory_maintenance", "import_pack", "export_pack"):
                from modules.standalone_roleplay import edit_story
                return edit_story(body, key, lang)
            if op == "import_story":
                from modules.standalone_history import import_story
                imported = import_story(body["data"], key)
                return dict(_conversation(imported, default), states=imported["states"])
            if op == "story_state":
                from modules.standalone_history import read_state
                return {"roleplay":read_state(db, key, body["ref"])}
            if op == "export_story":
                from modules.standalone_history import export_story, read_state
                db.execute("BEGIN")
                row = db.execute("SELECT data FROM chats WHERE id=? AND revision=?", (key, body["revision"])).fetchone()
                if not row:
                    raise RevisionConflict()
                return export_story(key, _open(row[0]), lambda ref: read_state(db, key, ref))
            if op == "add_character":
                from modules.standalone_roleplay import character
                card = character(body["character"])
                if not db.execute("INSERT OR IGNORE INTO characters VALUES (?,?,?)",
                                  (key, _seal(card["name"]), _seal(card))).rowcount:
                    raise RevisionConflict()
                return {"ok": True}
            if op == "character":
                row = db.execute("SELECT data FROM characters WHERE id=?", (key,)).fetchone()
                if not row:
                    raise RevisionConflict()
                return {"character": _open(row[0])}
            if op == "remove_character":
                db.execute("DELETE FROM characters WHERE id=?", (key,))
                return {"ok": True}
            if op == "add_template":
                name = text(body["name"], 80).strip()
                content = text(body["content"], MAX_TEMPLATE_CHARS)
                if not name or not content.strip():
                    raise ValueError("template")
                db.execute("INSERT INTO templates VALUES (?,?)", (key, _seal(dict(name=name, content=content))))
                return {"ok": True}
            if op == "remove_template":
                db.execute("DELETE FROM templates WHERE id=?", (key,))
                return {"ok": True}
            if op == "load":
                db.execute("BEGIN")
                row = db.execute("SELECT revision, data FROM chats WHERE id=?", (key,)).fetchone()
                if not row:
                    raise RevisionConflict()
                record = _open(row[1])
                self._merge_task(db, key, record)
                if "roleplay" in record and "characters" not in record["roleplay"]:
                    from modules.standalone_roleplay import snapshot
                    record["roleplay"] = snapshot(record["roleplay"], key)
                if "roleplay" in record and "roleplay_turn_intent" not in record:
                    from modules.standalone_history import restore_legacy_portraits
                    restore_legacy_portraits(db, key, record)
                return dict(id=key, revision=row[0], **record)
            rev = body["revision"]
            if type(rev) is not int or not 0 <= rev < 2**53:
                raise ValueError("revision")
            if op == "delete":
                if not db.execute("DELETE FROM chats WHERE id=? AND revision=?", (key, rev)).rowcount:
                    raise RevisionConflict()
                db.execute("DELETE FROM story_states WHERE chat=?", (key,))
                db.execute("DELETE FROM chat_tasks WHERE chat=?", (key,))
                db.execute("DELETE FROM chat_task_events WHERE chat=?", (key,))
                db.execute("DELETE FROM workspace_names WHERE chat=?", (key,))
                db.execute("DELETE FROM chat_projects WHERE chat=?", (key,))
                return {"ok": True}
            if op != "save":
                raise ValueError("action")
            record = _conversation(body, default)
            write_id = text(body["write_id"], 80)
            if not write_id:
                raise ValueError("write_id")
            if rev and "roleplay" not in record:
                db.execute("BEGIN IMMEDIATE")
                self._merge_task(db, key, record)
            title = record["name"] or next(
                (turn["text"] for turn in record["turns"] if turn["role"] == "user"), record["draft"])
            values = (time.time_ns(), _seal(title[:120]), _seal(record), write_id, key)
            if rev:
                changed = db.execute("""UPDATE chats SET saved=?,title=?,data=?,write_id=?,revision=revision+1
                                        WHERE id=? AND revision=?""", (*values, rev)).rowcount
            else:
                changed = db.execute("""INSERT OR IGNORE INTO chats (saved,title,data,write_id,id,revision)
                                        VALUES (?,?,?,?,?,1)""", values).rowcount
            if not changed:
                # A lost response can be retried with exactly the same document.
                row = db.execute("SELECT revision, write_id, data FROM chats WHERE id=?", (key,)).fetchone()
                if not row or row[:2] != (rev + 1, write_id) or _open(row[2]) != record:
                    raise RevisionConflict()
            elif record.get("roleplay"):
                from modules.standalone_history import store_states
                store_states(db, key, record, body.get("states", {}), body.get("copyFrom") if not rev else None)
            elif rev:
                # Keep the last result until the next turn: a delayed draft save may
                # still contain the incomplete placeholder. Keep all idempotency keys.
                turns = record["turns"]
                if len(turns) >= 2 and turns[-2].get("turnId"):
                    db.execute("UPDATE chat_tasks SET result=? WHERE chat=? AND request<>? AND length(result)>0",
                               (b"", key, turns[-2]["turnId"]))
            if changed:
                if "project" in record:
                    db.execute("INSERT OR REPLACE INTO chat_projects VALUES (?,?)", (key, _seal(record["project"])))
                elif rev:
                    db.execute("DELETE FROM chat_projects WHERE chat=?", (key,))
            return {"revision": rev + 1}

    def validate_delete(self, body):
        """Check a delete revision before other stores are cleaned up."""
        key = text(body["id"], 80)
        rev = body.get("revision")
        if type(rev) is not int or not 0 <= rev < 2**53:
            raise ValueError("revision")
        with closing(sqlite3.connect(self.path, timeout=4)) as db:
            row = db.execute("SELECT revision FROM chats WHERE id=?", (key,)).fetchone()
            if not row or row[0] != rev:
                raise RevisionConflict()
        return True
