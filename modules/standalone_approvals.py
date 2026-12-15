"""Generation authority lives only in the active Agent service, under Jobs.lock."""
import uuid

from modules.agent_mcp_client import ConnectionError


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

    def public(self):
        return [dict(id=key, chat=g["chat"], scope=g["scope"], backend=self.backend,
                     route=g["route"][0], remaining=g["remaining"], label=g["label"])
                for key, g in self.active.items()]

    def candidates(self, job):
        # A new grant never covers an older draft, even if it is still planning.
        return [key for key, g in self.active.items() if g["scope"] == "chat"
                and g["chat"] == job["chat"] and g["binding"] == job["binding"]]

    def issue(self, job, body):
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
        for key, previous in list(self.active.items()):
            if (previous["chat"] == job["chat"] and previous["route"][0] == target[0]
                    and previous["scope"] == scope and (scope == "chat" or previous["job"] == job["id"])):
                del self.active[key]
        key = uuid.uuid4().hex
        self.active[key] = dict(chat=job["chat"], job=job["id"], scope=scope, route=target,
                                label=job.get("cloud", {}).get("host", ""), binding=job["binding"],
                                remaining=option["limit"] or None, iterate=body.get("iterate") is True)
        return key

    def matching(self, job, key):
        grant = self.active.get(key)
        if (grant and grant["chat"] == job["chat"] and grant["binding"] == job["binding"]
                and grant["route"] == route(job, self.backend)):
            return grant

    def auto_confirm(self, job):
        target = route(job, self.backend)
        for key in job.pop("approval_candidates", ()):
            grant = self.matching(job, key)
            if grant:
                job.update(state="confirmed", approval_id=key, automatic=True,
                           iterate=grant["iterate"] or bool(job.get("iteration")))
                return
            old = self.active.get(key)
            if old and target and old["route"][0] == target[0] and old["route"] != target:
                del self.active[key]

    def complete(self, job, child):
        for candidate in job.get("approval_candidates", ()):
            if self.active.get(candidate, {}).get("scope") == "task":
                del self.active[candidate]
        key = job.get("approval_id")
        grant = self.active.get(key)
        if not grant:
            return
        if child is None and (grant["scope"] == "task" or job["state"] == "uncertain"):
            del self.active[key]

    def debit(self, job):
        key = job.get("approval_id")
        grant = self.active.get(key)
        if grant and grant["remaining"] is not None:
            grant["remaining"] -= 1
            if not grant["remaining"]:
                del self.active[key]
