"""Private Studio browser bridge to the same one-shot runner as standalone Agent."""
from functools import lru_cache
import ipaddress
import time

from modules import standalone_commands as commands
from modules.agent_service import AgentAPIError


@lru_cache(maxsize=1)
def runner():
    return commands.Commands()


def local_browser(request, principal, identity):
    """Require the actual local browser listener, not merely a local workspace or admin role."""
    from modules.agent_auth import authorization_transport
    from modules.agent_auth_api import browser_post

    browser_post(request)
    try:
        host, port = request.scope["server"][:2]
        local_socket = ipaddress.ip_address(host).is_loopback and port == (
            request.url.port or (443 if request.url.scheme == "https" else 80))
    except (ValueError, KeyError, TypeError):
        local_socket = False
    headers = request.headers
    if (not local_socket or not authorization_transport(request)["loopback"] or headers.get("authorization")
            or any(key.startswith(("forwarded", "x-forwarded-", "x-real-ip")) for key in headers)
            or identity.get("access_mode") != "local" or not identity.get("binding_id")
            or principal.user_context.get("role") != "local" or principal.authorization is not None):
        raise AgentAPIError("local_command_unavailable", "Use a direct local Studio browser session.", 403)


class LocalExecution:
    """Created by the stream registry, never reconstructed from JSON or a tool call."""
    def __init__(self, session):
        self.session = session
        self.chat, self.request_id = session.key[1:3]
        self.command_declined = False
        self.cancel = self
        self.deadline = 0
        self.check = None
        self.next_check = 0
        self.stopped = False

    def is_set(self):
        from modules.describe_vlm_chat import is_describe_vlm_chat_cancelled
        now = time.monotonic()
        if self.stopped or now >= self.deadline or is_describe_vlm_chat_cancelled(self.chat, self.request_id):
            return True
        if now >= self.next_check and self.check:
            self.next_check = now + 1
            try:
                self.check()
            except Exception:
                self.stopped = True
        return self.stopped

    def execute(self, args, deadline, check):
        self.deadline, self.check = deadline, check
        check()

        def progress(frame):
            if "command_request" in frame:
                # This is transient approval UI only. Never put it into a model prompt or saved message.
                proposal = {k: v for k, v in frame["command_request"].items() if k not in ("project", "reusable")}
                self.session.emit({"type": "status", "phase": "command_review", "proposal": proposal})
            elif frame.get("command_started"):
                check()
                self.session.emit({"type": "status", "phase": "command_started", "program": args["program"]})

        try:
            return runner().execute(args, self, progress, deadline, folder=True)
        finally:
            self.check = None
            self.session.emit({"type": "status", "phase": "command_closed"})
