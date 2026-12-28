"""Server-owned ordinary chat turns. A subscriber can leave without cancelling the worker."""
from collections import deque
from contextlib import closing
from copy import deepcopy
import secrets
import threading
import time

from modules.standalone_conversations import RevisionConflict
from modules.standalone_resources import ChatSpace


class Turn:
    def __init__(self, task, folder, lang, notify=None, title="", archive=None):
        self.task = task
        self.folder = folder
        self.lang = lang
        self.condition = threading.Condition()
        self.events = deque(maxlen=256)
        self.sequence = 0
        self.reason_offset = 0
        self.ended = None
        self.terminal = None
        self.answer = dict(role="assistant", text="", reasoning="", incomplete=True, activity=[])
        self.live_metrics = None
        self.memory = self.live = self.approval = self.file_request = None
        self.file_claimed = False
        self.subscribers = 0
        self.notify = notify
        self.title = title
        self.archive = archive
        self.question = self.response = None
        self.reply_deadline = 0
        self.interactive = bool(task.project)
        self.last_state = ""
        task.ask = self.ask

    def status(self):
        stage = getattr(getattr(self.task, "trace", None), "data", {}).get("stage") or "preparing"
        phase = self.last_state if self.last_state not in ("", "running") else stage
        return {"id": self.task.request_id, "waiting": bool(self.approval or self.question),
                "folder": bool(self.folder) and not self.task.project, "native": bool(self.task.project),
                "phase": phase, "stage": stage}

    def report(self, state):
        if self.last_state == state:
            return
        self.last_state = state
        if self.notify and self.interactive:
            try:
                self.notify(task_update=dict(chat=self.task.chat, request=self.task.request_id,
                                             title=self.title, phase=state, native=bool(self.task.project)))
            except OSError:
                pass

    def ask(self, arguments, deadline):
        from modules.vlm_harness import HarnessStopped
        started = time.monotonic()
        question = arguments.get("question")
        if (set(arguments) != {"question"} or not isinstance(question, str)
                or not question.strip() or len(question) > 480 or "\x00" in question):
            return dict(name="ask_user", ok=False, result={"ok": False, "code": "invalid_arguments"},
                        meta={"duration_ms": 0})
        with self.condition:
            self.reply_deadline = deadline
            self.question = {"id": secrets.token_hex(16), "text": question.strip(),
                             "expires_at": int((time.time() + deadline - time.monotonic()) * 1000)}
            self.response = None
            self.emit({"question": self.question})
            try:
                while self.response is None:
                    if self.task.cancel.is_set():
                        raise HarnessStopped("cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise HarnessStopped("question_expired")
                    self.condition.wait(timeout=min(.25, remaining))
                reply = self.response
                self.emit({"user_reply": reply})
                return dict(name="ask_user", ok=True, result={"ok": True, "data": {"reply": reply}},
                            meta={"duration_ms": (time.monotonic() - started)*1000})
            finally:
                self.question = self.response = None

    def reply(self, body):
        with self.condition:
            text = body.get("text")
            if (not self.question or self.terminal or self.task.cancel.is_set() or self.response is not None
                    or time.monotonic() >= self.reply_deadline or body.get("id") != self.question["id"] or not isinstance(text, str)
                    or not text.strip() or len(text) > 2000 or "\x00" in text):
                return False
            self.response = text.strip()
            self.condition.notify_all()
            return True

    def discard_transient(self):
        if self.terminal and not self.subscribers:
            # Keep only a safe snapshot for lost terminal responses. A later
            # subscriber must not receive old command output or file proposals.
            self.events.clear()
            self.events.append((self.sequence, self.terminal))

    def _finish(self, state):
        if self.live:
            self.live["state"] = state
            for row in self.live.get("workers", []):
                if row["state"] in ("queued", "running"):
                    row["state"] = "stopped"
            self.live = None

    def _begin(self, name):
        self.live = {"name": name, "state": "running", "at": len(self.answer["text"].encode("utf-16-le")) // 2}
        self.answer["activity"].append(self.live)

    def emit(self, event):
        with self.condition:
            if self.terminal:
                return
            if event.get("metrics"):
                self.live_metrics = None if event.get("measured") else (event["metrics"], time.monotonic())
                if event.get("measured"):
                    self.answer["metrics"] = event["metrics"]
            if event.get("thinking"):
                if not self.live:
                    self._begin("reasoning")
                self.answer["reasoning"] += event["thinking"]
                self.live["end"] = self.live.get("end", self.reason_offset) + len(event["thinking"].encode("utf-16-le")) // 2
                self.reason_offset = self.live["end"]
            elif self.live and self.live["name"] == "reasoning":
                if event.get("text") or event.get("tool") or event.get("done"):
                    self._finish("done")
            if event.get("text"):
                self.answer["text"] += event["text"]
            if event.get("creation_issue"):
                self.answer["creation"] = {key: event[key] for key in ("creation_issue", "creation_request", "video")}
            if event.get("existing_job"):
                self.answer["existing_job"] = event["existing_job"]
            if event.get("castDraft"):
                self.answer["castDraft"] = event["castDraft"]
            if event.get("proposal"):
                from modules.standalone_creation import CARD_NOTICES
                self.answer["existing_job"] = event["proposal"]
                self.answer["text"] += ("\n\n" if self.answer["text"] else "") + CARD_NOTICES.get(self.lang, CARD_NOTICES["en"])
            if event.get("tool"):
                self._begin(event["tool"])
                if event["tool"].startswith("workspace.files."):
                    self.report("editing" if event["tool"].endswith(".write") else "reading")
            if event.get("native_file"):
                self.live["path"] = event["native_file"]["path"]
            if event.get("question"):
                self.interactive = True
                self.live["question"] = event["question"]["text"]
                self.report("question")
            if event.get("user_reply"):
                self.live["reply"] = event["user_reply"]
                self.report("running")
            if event.get("memory"):
                self.memory = event["memory"]
                self.live.update(through=self.memory["through"], extract=self.memory["extract"])
            if event.get("plan"):
                self.live["steps"] = event["plan"]
            if event.get("workers"):
                self.live["workers"] = deepcopy(event["workers"])
            if event.get("command_request"):
                self.interactive = True
                self.approval = event["command_request"]
                self.live["program"] = self.approval["program"]
                self.report("approval")
            if event.get("command_started"):
                self.approval = None
                self.live["started"] = True
                if event.get("suite"):
                    self.live.update(program=event["program"], suite=event["suite"])
                self.report("testing" if event.get("suite") else "executing")
            if event.get("file_workspace_request"):
                self.file_request = event["file_workspace_request"]
                self.file_claimed = False
                args = self.file_request["arguments"]
                self.live["path"] = str(args.get("path") or args.get("directory") or "")[:512]
            result = event.get("tool_result")
            if result and self.live:
                self.approval = self.file_request = None
                for source, key in (("ms", "ms"), ("detail", "detail"), ("exit_code", "exitCode"),
                                    ("added", "added"), ("removed", "removed"), ("byteRange", "byteRange"),
                                    ("code", "issue"), ("operation", "operation"), ("lines", "lines")):
                    if source in result:
                        self.live[key] = result[source]
                self._finish("done" if result["ok"] else "stopped" if result.get("code") in
                             ("command_declined", "cancelled") else "failed")
                self.report("running")
            if event.get("error"):
                if self.live and self.live["name"] == "ask_user" and event["error"] == "question_expired":
                    self.live["issue"] = "question_expired"
                self._finish("stopped" if event["error"] == "cancelled" else "failed")
                self.approval = self.file_request = None
            if event.get("done"):
                self.answer["incomplete"] = False
            if event.get("done") or event.get("error"):
                if event.get("goal_state"):
                    self.answer["goal_state"] = event["goal_state"]
                self.terminal = event
                self.ended = time.monotonic()
            self.sequence += 1
            self.events.append((self.sequence, event))
            if self.archive:
                try:
                    self.archive.record_task_event(
                        self.task.chat,
                        self.task.request_id,
                        self.sequence,
                        {
                            "phase": self.last_state or "running",
                            "terminal": bool(self.terminal),
                            "answer": deepcopy(self.answer),
                            "memory": deepcopy(self.memory),
                        },
                    )
                except Exception:
                    # Checkpointing must never turn a valid model result into a failed turn.
                    pass
            self.condition.notify_all()

    def read(self, cursor, folder):
        """Snapshot on reattachment. Never replay side effects from the event log."""
        with self.condition:
            if cursor == self.sequence and not self.terminal:
                self.condition.wait_for(lambda: self.sequence > cursor, timeout=5)
            if cursor is None or (self.events and cursor < self.events[0][0] - 1):
                snapshot = {"answer": deepcopy(self.answer), "memory": self.memory,
                            "folder_missing": bool(self.folder and not self.task.project and folder != self.folder)}
                frames = [{"snapshot": snapshot}]
                if self.live_metrics and not self.terminal:
                    metrics, at = self.live_metrics
                    frames.append({"metrics": dict(metrics, elapsed_ms=metrics["elapsed_ms"] + (time.monotonic()-at)*1000),
                                   "measured": False})
                if self.approval:
                    frames.append({"command_request": self.approval})
                if self.question and self.response is None:
                    frames.append({"question": self.question})
                if self.terminal:
                    # The localized preview notice has already been added to the snapshot text.
                    frames.append({k: v for k, v in self.terminal.items() if k != "proposal"})
            else:
                frames = [event for number, event in self.events if number > cursor and "file_workspace_request" not in event]
            if self.file_request and not self.file_claimed and folder and folder == self.folder:
                frames.append({"file_workspace_request": self.file_request})
                self.file_claimed = True
            return self.sequence, frames, bool(self.terminal)

    def run(self, agent, body, jobs, archive):
        from modules.vlm_harness import HarnessStopped
        trace = self.task.trace
        self.report("running")
        try:
            if self.task.project:
                self.emit({"workspace_ready": True})
            try:
                with closing(agent.turn(body, jobs=jobs, emit=self.emit, task=self.task)) as stream:
                    for event in stream:
                        if event.get("done"):
                            final = event
                            break
                        if event.get("error"):
                            raise HarnessStopped(event["error"])
                        if event.get("tool"):
                            trace.stage("tool")
                        self.emit(event)
                    else:
                        raise HarnessStopped("incomplete")
            except Exception as exc:
                diagnostic = trace.failure(self.task, exc)
                final = {"error": diagnostic["code"], "diagnostic": diagnostic}
            if body.get("goal") and final.get("error"):
                final["goal_state"] = "limit" if final["error"] == "tool_limit" else "paused"
            with self.condition:
                if final.get("diagnostic"):
                    self.answer["diagnostic"] = final["diagnostic"]
                self.emit(final)
                try:
                    archive.complete_task(self.task.chat, self.task.request_id, self.answer, self.memory, final.get("error", ""))
                except Exception as exc:
                    # A connected editor can still save the visible result. Do not rerun the turn.
                    final["storage_failed"] = True
                    trace.stage("saving")
                    storage = dict(trace.failure(self.task, exc), code="storage_failed")
                    trace.record(storage)
                    if not final.get("error"):
                        final["diagnostic"] = storage
                self.discard_transient()
                self.report("stopped" if final.get("error") == "cancelled" else
                            "failed" if final.get("error") or final.get("storage_failed") else "completed")
            if final.get("error") or not final.get("storage_failed"):
                trace.record(final.get("diagnostic"))
        finally:
            agent.end_chat(self.task)


class Background:
    def __init__(self, agent, archive, lang):
        self.agent, self.archive, self.lang = agent, archive, lang
        self.lock = threading.Lock()
        self.turns = {}
        self.recovered = archive.recover_unfinished_tasks()

    def _prune(self):
        finished = sorted((turn.ended, key) for key, turn in self.turns.items() if turn.ended is not None)
        for i, (ended, key) in enumerate(finished):
            if time.monotonic() - ended > 300 or i < len(finished) - 16:
                self.turns.pop(key, None)

    def start(self, body, jobs):
        key = chat, rid = body["chat"], body["request_id"]
        folder = body.get("folder_id", "")
        if (body.get("activity") is not True or not isinstance(folder, str) or len(folder) > 100
                or bool(folder) != (body.get("local_file_workspace") is True)
                or type(body.get("revision")) is not int or not 0 < body["revision"] < 2**53):
            raise RevisionConflict()
        with self.lock:
            self._prune()
            if key in self.turns:
                raise RevisionConflict()
            task = self.agent.begin_chat(rid, chat)
            if not task:
                return None
            try:
                if "native_grant" in body:
                    if (not folder or body.get("workspace_read_only") is True or body.get("permission") == "read"
                            or (self.agent.remote and not self.agent.client.tools)):
                        raise RevisionConflict()
                    task.project = self.agent.grants.take(chat, folder, body["native_grant"], task)
                use_chat_space = not folder and (not self.agent.remote or self.agent.client.tools)
                title = self.archive.reserve_task(chat, rid, body["messages"][-1]["content"], body["revision"],
                                                  use_chat_space=use_chat_space)
                if use_chat_space:
                    task.space = ChatSpace(self.archive, chat)
                turn = self.turns[key] = Turn(
                    task, folder, self.lang, self.agent.notify, title, archive=self.archive
                )
                threading.Thread(target=turn.run, args=(self.agent, body, jobs, self.archive),
                                 name="agent-background-turn", daemon=True).start()
                return turn
            except Exception:
                self.agent.end_chat(task)
                self.turns.pop(key, None)
                raise

    def get(self, chat, rid):
        with self.lock:
            self._prune()
            return self.turns.get((chat, rid))

    def events(self, chat, rid, after=0, limit=128):
        return self.archive.read_task_events(chat, rid, after, limit)

    def active(self):
        with self.lock:
            self._prune()
            return {chat: turn.status()
                    for (chat, rid), turn in self.turns.items() if not turn.ended}

    def conversation(self, body, default):
        """Serialize save/delete with admission; never let a second tab replace a live turn."""
        op = body.get("action")
        if op not in ("list", "load", "save", "delete"):
            return self.archive.action(body, default, self.lang)
        with self.lock:
            self._prune()
            key = body.get("id")
            turn = next((turn for (chat, _), turn in self.turns.items() if key == chat and not turn.ended), None)
            if turn and (op == "delete" or (op == "save" and not self.archive._pending(body, turn.task.request_id))):
                raise RevisionConflict()
            result = self.archive.action(body, default, self.lang)
            if op == "load":
                turns = result["turns"]
                latest = self.turns.get((key, turns[-2].get("turnId"))) if len(turns) >= 2 else None
                if latest and turns[-1].get("incomplete"):
                    with latest.condition:
                        if not latest.terminal or latest.terminal.get("storage_failed"):
                            result["background"] = latest.status()
                        else:
                            result = self.archive.action(body, default, self.lang)
        if op == "list":
            active = self.active()
            for row in result["chats"]:
                if row["id"] in active:
                    row["background"] = active[row["id"]]
        return result
