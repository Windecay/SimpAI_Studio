"""Persistent long-running task ledgers for the standalone Agent."""
from contextlib import closing
import copy
import json
import threading
import time
import uuid

from modules.agent_mcp_client import ConnectionError, _protect
from modules.standalone_conversations import _readable


STEP_STATES = ("pending", "in_progress", "review", "completed", "blocked", "skipped")
MISSION_STATES = ("planned", "running", "paused", "completed", "blocked", "failed")
MAX_STEPS = 64


def _text(value, limit, *, required=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError("text")
    value = value.strip()
    if required and not value:
        raise ValueError("text")
    return value


def _step_id(value):
    return _text(value, 80, required=True)


def _asset(value):
    if not isinstance(value, dict):
        raise ValueError("asset")
    asset_id = _text(value.get("asset_id"), 200, required=True)
    mime = _text(value.get("mime"), 80, required=True)
    return {"asset_id": asset_id, "mime": mime}


def _step(row, index=0):
    if not isinstance(row, dict):
        raise ValueError("step")
    step_id = _step_id(row.get("id") or f"step-{index + 1:02d}")
    title = _text(row.get("title"), 240, required=True)
    kind = _text(row.get("kind", "task"), 40, required=True)
    status = row.get("status", "pending")
    if status not in STEP_STATES:
        raise ValueError("step_status")
    depends = row.get("depends_on", [])
    if not isinstance(depends, list) or len(depends) > MAX_STEPS:
        raise ValueError("depends_on")
    depends = [_step_id(item) for item in depends]
    assets = row.get("assets", [])
    if not isinstance(assets, list) or len(assets) > 32:
        raise ValueError("assets")
    return {
        "id": step_id,
        "title": title,
        "kind": kind,
        "status": status,
        "depends_on": depends,
        "run_id": _text(row.get("run_id", ""), 240),
        "job_id": _text(row.get("job_id", ""), 240),
        "assets": [_asset(item) for item in assets],
        "review": _text(row.get("review", ""), 4000),
        "note": _text(row.get("note", ""), 4000),
        "attempts": row.get("attempts", 0),
    }


def _steps(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STEPS:
        raise ValueError("steps")
    result = [_step(row, i) for i, row in enumerate(rows)]
    ids = {row["id"] for row in result}
    if len(ids) != len(result) or any(dep not in ids for row in result for dep in row["depends_on"]):
        raise ValueError("step_dependency")
    if sum(row["status"] == "in_progress" for row in result) > 1:
        raise ValueError("in_progress")
    return result


def _state(steps):
    statuses = {row["status"] for row in steps}
    if statuses <= {"completed", "skipped"}:
        return "completed"
    if "blocked" in statuses:
        finished = {s["id"] for s in steps if s["status"] in ("completed", "skipped")}
        if any(s["status"] in ("pending", "in_progress", "review")
               and finished.issuperset(s["depends_on"]) for s in steps):
            return "running"
        return "blocked"
    if statuses & {"in_progress", "review", "completed", "skipped"}:
        return "running"
    return "planned"


class MissionStore:
    """A separate journal from chat turns and generation cards."""

    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / "missions.sqlite3"
        self.lock = threading.RLock()
        with closing(__import__("sqlite3").connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS missions "
                       "(id TEXT PRIMARY KEY, chat TEXT, revision INTEGER, data BLOB)")

    def _public(self, mission):
        result = copy.deepcopy(mission)
        # Older ledgers marked the entire mission blocked on the first failed job.
        if result["state"] == "blocked" and _state(result["steps"]) == "running":
            result["state"] = "running"
        result.pop("binding", None)
        return result

    def list(self, chat=""):
        import sqlite3
        with self.lock, closing(sqlite3.connect(self.path)) as db:
            query = "SELECT revision,data FROM missions"
            args = ()
            if chat:
                query += " WHERE chat=?"
                args = (chat,)
            query += " ORDER BY rowid DESC"
            rows = []
            for revision, data in _readable(db.execute(query, args)):
                item = dict(data, revision=revision)
                rows.append(self._public(item))
            return rows

    def _load(self, mission_id, *, chat=""):
        """Load one internal mission, including its binding, under the store lock."""
        import sqlite3
        query = "SELECT revision,data FROM missions WHERE id=?"
        args = [mission_id]
        if chat:
            query += " AND chat=?"
            args.append(chat)
        with self.lock, closing(sqlite3.connect(self.path)) as db:
            row = db.execute(query, tuple(args)).fetchone()
            if not row:
                return None
            decoded = next(_readable([(row[0], row[1])]), None)
            if decoded is None:
                return None
            revision, data = decoded
            mission = dict(data)
            mission["revision"] = revision
            return mission

    def create(self, body, *, binding=""):
        chat = _text(body.get("chat"), 80, required=True)
        title = _text(body.get("title"), 240, required=True)
        objective = _text(body.get("objective", title), 4000, required=True)
        steps = _steps(body.get("steps"))
        mission_id = "mission-" + uuid.uuid4().hex
        now = time.time()
        mission = {
            "id": mission_id, "chat": chat, "title": title, "objective": objective,
            "state": _state(steps), "created": now, "updated": now, "binding": binding,
            "steps": steps, "history": [{"at": now, "event": "created"}],
        }
        import sqlite3
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO missions VALUES (?,?,?,?)",
                       (mission_id, chat, 1, _protect(json.dumps(mission, ensure_ascii=False).encode())))
        mission["revision"] = 1
        return self._public(mission)

    def update(self, body, *, binding=""):
        import sqlite3
        mission_id = _text(body.get("id"), 160, required=True)
        expected = body.get("revision")
        if type(expected) is not int or expected < 1:
            raise ValueError("revision")
        with self.lock, closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            row = db.execute("SELECT chat,revision,data FROM missions WHERE id=?", (mission_id,)).fetchone()
            if not row:
                raise ConnectionError("mission_not_found")
            chat = row[0]
            revision, data = next(_readable([row[1:]]), (None, None))
            if revision != expected:
                raise ConnectionError("mission_changed")
            mission = dict(data)
            if binding and mission.get("binding") and mission["binding"] != binding:
                raise ConnectionError("identity_context_changed")
            steps = copy.deepcopy(mission["steps"])
            step_id = body.get("step_id")
            if step_id:
                step_id = _step_id(step_id)
                target = next((item for item in steps if item["id"] == step_id), None)
                if target is None:
                    raise ConnectionError("mission_step_not_found")
                if "status" in body:
                    if body["status"] not in STEP_STATES:
                        raise ValueError("step_status")
                    target["status"] = body["status"]
                if "title" in body:
                    target["title"] = _text(body["title"], 240, required=True)
                if "kind" in body:
                    target["kind"] = _text(body["kind"], 40, required=True)
                if "run_id" in body:
                    target["run_id"] = _text(body["run_id"], 240)
                if "job_id" in body:
                    target["job_id"] = _text(body["job_id"], 240)
                if "assets" in body:
                    assets = body["assets"]
                    if not isinstance(assets, list) or len(assets) > 32:
                        raise ValueError("assets")
                    target["assets"] = [_asset(item) for item in assets]
                for key in ("review", "note"):
                    if key in body:
                        target[key] = _text(body[key], 4000)
                if "attempts" in body:
                    if type(body["attempts"]) is not int or not 0 <= body["attempts"] <= 1000:
                        raise ValueError("attempts")
                    target["attempts"] = body["attempts"]
            if "steps" in body:
                steps = _steps(body["steps"])
            if "state" in body:
                if body["state"] not in MISSION_STATES:
                    raise ValueError("mission_state")
                state = body["state"]
            else:
                state = mission["state"] if mission.get("state") in ("paused", "failed") else _state(steps)
            event = _text(body.get("event", "updated"), 120, required=True)
            now = time.time()
            mission.update(state=state, steps=steps, updated=now)
            history = mission.setdefault("history", [])
            history.append({"at": now, "event": event, **({"step_id": step_id} if step_id else {})})
            mission["history"] = history[-128:]
            payload = _protect(json.dumps(mission, ensure_ascii=False).encode())
            if not db.execute("UPDATE missions SET revision=revision+1,data=? WHERE id=? AND revision=?",
                              (payload, mission_id, expected)).rowcount:
                raise ConnectionError("mission_changed")
            mission["revision"] = expected + 1
            return self._public(mission)

    def continue_completed(self, chat, title, *, binding=""):
        """Reopen the latest completed card for an explicit follow-up step."""
        title = _text(title, 240, required=True)
        for mission in self.list(chat):
            if mission.get("state") != "completed":
                continue
            step_id = "continuation-" + uuid.uuid4().hex[:12]
            steps = copy.deepcopy(mission.get("steps") or [])
            steps.append({"id": step_id, "title": title, "kind": "image",
                          "depends_on": [], "status": "pending"})
            return self.update({"action": "update", "id": mission["id"],
                                "revision": mission["revision"], "steps": steps,
                                "event": "continuation_added"}, binding=binding)
        return None

    def delete(self, body, *, binding=""):
        import sqlite3
        mission_id = _text(body.get("id"), 160, required=True)
        revision = body.get("revision")
        if type(revision) is not int or revision < 1:
            raise ValueError("revision")
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT revision,data FROM missions WHERE id=?", (mission_id,)).fetchone()
            if not row:
                raise ConnectionError("mission_not_found")
            _, current = next(_readable([(row[0], row[1])]))
            if current.get("binding") and binding and current["binding"] != binding:
                raise ConnectionError("identity_context_changed")
            if row[0] != revision or not db.execute(
                    "DELETE FROM missions WHERE id=? AND revision=?", (mission_id, revision)).rowcount:
                raise ConnectionError("mission_changed")
        return {"id": mission_id}

    def delete_chat(self, chat, *, binding=""):
        """Remove the persistent task cards owned by one deleted chat."""
        chat = _text(chat, 80, required=True)
        import sqlite3
        with self.lock, closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            rows = db.execute("SELECT data FROM missions WHERE chat=?", (chat,)).fetchall()
            for (blob,) in rows:
                decoded = next(_readable([(None, blob)]), None)
                if decoded is None:
                    continue
                _, current = decoded
                if binding and current.get("binding") and current["binding"] != binding:
                    raise ConnectionError("identity_context_changed")
            db.execute("DELETE FROM missions WHERE chat=?", (chat,))
        return {"chat": chat}

    def sync_job(self, job):
        mission_id = job.get("mission_id")
        step_id = job.get("mission_step_id")
        if not mission_id or not step_id:
            return
        state = "in_progress" if job.get("state") in (
            "proposed", "planning", "repairing", "confirmed", "submitting", "waiting", "assessing"
        ) else "review" if job.get("state") in ("ready", "review") else "completed" if job.get("state") == "done" else "blocked"
        assets = [{"asset_id": item["asset_id"], "mime": item["mime"]}
                  for item in job.get("assets", []) if item.get("asset_id") and item.get("mime")]
        review = job.get("review") or job.get("verdict") or job.get("observation") or job.get("suggestion") or ""
        if not isinstance(review, str):
            review = str(review)[:4000]
        body = {"action": "update", "id": mission_id, "step_id": step_id,
                "status": state, "job_id": job.get("id", ""), "run_id": job.get("run_id", ""),
                "assets": assets, "review": review, "event": "job_" + str(job.get("state", "updated"))}
        for _ in range(2):
            try:
                current = self._load(mission_id, chat=job.get("chat", ""))
                if not current:
                    return
                body["revision"] = current["revision"]
                self.update(body, binding=current.get("binding", ""))
                return
            except ConnectionError:
                continue
            except (OSError, ValueError, TypeError):
                return

    def validate_assignment(self, chat, mission_id, step_id, *, binding=""):
        mission = self._load(mission_id, chat=chat)
        if not mission:
            raise ConnectionError("mission_not_found")
        if binding and mission.get("binding") and mission["binding"] != binding:
            raise ConnectionError("identity_context_changed")
        if not any(item["id"] == step_id for item in mission["steps"]):
            raise ConnectionError("mission_step_not_found")
        return self._public(mission)

    def action(self, body, *, binding=""):
        action = body.get("action")
        if action == "list":
            return {"missions": self.list(_text(body.get("chat", ""), 80))}
        if action == "create":
            return self.create(body, binding=binding)
        if action == "update":
            return self.update(body, binding=binding)
        if action == "delete":
            return self.delete(body, binding=binding)
        raise ValueError("action")
