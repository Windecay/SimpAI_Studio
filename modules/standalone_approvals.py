"""Generation authority lives only in the active Agent service, under Jobs.lock."""
import sqlite3
import uuid

from modules.agent_mcp_client import ConnectionError
from modules.vlm_creative_planner import IMAGE_GENERATION_TASKS


def route(job, backend):
    if job.get("cast") or job.get("sample"):
        return None
    if backend == "cloud":
        return "cloud", job["cloud"]["revision"]
    if job["task"] == "workflow":
        return ("comfy" if backend == "comfy" else "studio_workflow"), ""
    if job.get("preset") == "GeneralAPIImage" or job.get("cloud_route"):
        # A legacy Studio cannot attest to the provider currently selected by this user.
        return ("studio_cloud", job["cloud_binding"]) if job.get("cloud_binding") else None
    return "studio", ""


def mission_scope(job):
    # 生图卡的任务授权只沿同一长线任务的图片步骤传递，不授权视频或工作流。
    if job.get("mission_step_id") and job.get("task") in IMAGE_GENERATION_TASKS:
        return job.get("mission_id", "")
    return ""


def _mission(missions, chat, ident, step):
    if missions:
        try:
            return missions.validate_assignment(chat, ident, step)
        except (ConnectionError, OSError, sqlite3.Error):
            pass
    return None


def _active_step(missions, job):
    mission = _mission(missions, job["chat"], job["mission_id"], job["mission_step_id"])
    return bool(mission and mission["state"] in ("planned", "running") and any(
        step["id"] == job["mission_step_id"] and step["job_id"] == job["id"]
        and step["status"] in ("in_progress", "review") for step in mission["steps"]
    ))


class GenerationApprovals:
    def __init__(self, backend):
        self.backend = backend
        self.active = {}

    def clear(self, chat=None):
        for key, grant in list(self.active.items()):
            if chat is None or grant["chat"] == chat:
                del self.active[key]

    def revoke(self, chat, key):
        grant = self.active.get(key)
        if not grant or grant["chat"] != chat:
            raise ConnectionError("job_changed")
        del self.active[key]

    def prune(self, missions):
        # 任务已完成或被删除后，旧授权不能因重新打开任务而复活。
        for key, grant in list(self.active.items()):
            if not grant["mission_id"]:
                continue
            mission = _mission(missions, grant["chat"], grant["mission_id"], grant["step_id"])
            if not mission or mission["state"] in ("completed", "failed"):
                del self.active[key]

    def public(self):
        return [dict(id=key, chat=g["chat"], scope=g["scope"], backend=self.backend,
                     route=g["route"][0], remaining=g["remaining"], label=g["label"],
                     **({"mission_id": g["mission_id"]} if g["mission_id"] else {}))
                for key, g in self.active.items()]

    def candidates(self, job):
        # 新授权不追溯已经建好的卡。同任务额度优先于会话额度。
        mission = mission_scope(job)
        scoped, chat = [], []
        for key, grant in self.active.items():
            if grant["chat"] != job["chat"] or grant["binding"] != job["binding"]:
                continue
            if mission and grant["mission_id"] == mission:
                scoped.append(key)
            elif grant["scope"] == "chat":
                chat.append(key)
        return scoped + chat

    def issue(self, job, body, missions=None):
        option = body.get("approval")
        if option is None:
            return None
        if (not isinstance(option, dict) or set(option) != {"scope", "limit"}
                or option["scope"] not in ("task", "chat") or type(option["limit"]) is not int
                or option["limit"] not in (0, 2, 3, 5, 10)):
            raise ValueError("approval")
        target = route(job, self.backend)
        if (not target or body.get("chat") != job["chat"] or body.get("revision") != job["revision"]
                or not job.get("preview") or not job.get("plan")):
            raise ConnectionError("job_changed")
        scope = option["scope"]
        mission = mission_scope(job) if scope == "task" else ""
        if mission and not _active_step(missions, job):
            raise ConnectionError("mission_not_active")
        for key, previous in list(self.active.items()):
            same_task = previous["mission_id"] == mission if mission else previous["job"] == job["id"]
            if (previous["chat"] == job["chat"] and previous["route"][0] == target[0]
                    and previous["scope"] == scope and (scope == "chat" or same_task)):
                del self.active[key]
        key = uuid.uuid4().hex
        self.active[key] = dict(chat=job["chat"], job=job["id"], scope=scope, route=target,
                                mission_id=mission, step_id=job.get("mission_step_id", ""),
                                label=job.get("cloud", {}).get("host", ""), binding=job["binding"],
                                remaining=option["limit"] or None)
        return key

    def matching(self, job, key, missions=None):
        grant = self.active.get(key)
        if (grant and grant["chat"] == job["chat"] and grant["binding"] == job["binding"]
                and grant["route"] == route(job, self.backend)
                and (not grant["mission_id"] or (grant["mission_id"] == mission_scope(job)
                                                and _active_step(missions, job)))):
            return grant

    def auto_confirm(self, job, missions=None):
        target = route(job, self.backend)
        for key in job.pop("approval_candidates", ()):
            grant = self.matching(job, key, missions)
            if grant:
                job.update(state="confirmed", approval_id=key, automatic=True)
                return
            old = self.active.get(key)
            if old and target and old["route"][0] == target[0] and old["route"] != target:
                del self.active[key]

    def complete(self, job, child, missions=None):
        for candidate in job.get("approval_candidates", ()):
            grant = self.active.get(candidate)
            if grant and grant["scope"] == "task" and not grant["mission_id"]:
                del self.active[candidate]
        key = job.get("approval_id")
        grant = self.active.get(key)
        if grant and child is None and (job["state"] == "uncertain" or (
                grant["scope"] == "task" and (not grant["mission_id"] or job["state"] in ("failed", "stopped")))):
            del self.active[key]
        if job.get("mission_id"):
            self.prune(missions)

    def debit(self, job):
        key = job.get("approval_id")
        grant = self.active.get(key)
        if grant and grant["remaining"] is not None:
            grant["remaining"] -= 1
            if not grant["remaining"]:
                del self.active[key]
