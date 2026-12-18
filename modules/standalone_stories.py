"""The standalone UI's Studio card picker and authorized, per-identity story storage."""
import secrets
import threading
from urllib.parse import urlencode
import uuid

from modules.agent_mcp_client import ConnectionError
from modules.standalone_conversations import Conversations
from modules.standalone_studio import fingerprint


PRIVATE_PREFIX = "studio-rp:"


class StudioStories:
    def __init__(self, jobs, directory, lang):
        self.jobs, self.directory, self.lang = jobs, directory, lang
        self.lock = threading.RLock()
        self.owner = self.ticket = self.storage = None

    def _current(self, studio):
        if not studio or self.jobs.studio is not studio:
            raise ConnectionError("identity_context_changed")

    def _session(self, studio, ticket=None, scope="roleplay.read"):
        self._current(studio)
        try:
            token, session = studio.client.authenticate()
        except ConnectionError:
            self.owner = self.ticket = self.storage = None
            raise
        self._current(studio)
        identity = session["identity"]
        mode = identity.get("access_mode")
        storage = identity.get("storage") or {}
        auth = session.get("authorization") or {}
        studio.scopes = auth.get("scopes")
        if (not identity.get("did") or not identity.get("service_id") or not identity.get("binding_id")
                or identity.get("access_status") != "allowed" or not storage.get("namespace_id")
                or mode not in ("local", "multi-user")
                or storage.get("scope") != ("user_private" if mode == "multi-user" else "local_workspace")):
            self.owner = self.ticket = self.storage = None
            raise ConnectionError("identity_context_changed")
        if (mode == "multi-user" and (not token or not auth.get("id"))) or (
                token and scope not in (studio.scopes or [])):
            raise ConnectionError("roleplay_scope_required")
        partition = fingerprint(studio.client.binding(identity))
        owner = (studio, partition, auth.get("id"))
        if owner != self.owner:
            self.owner, self.ticket, self.storage = owner, secrets.token_urlsafe(24), None
        if ticket is not None and (not ticket or ticket != self.ticket):
            raise ConnectionError("identity_context_changed")
        if mode == "multi-user" and scope == "roleplay.read" and self.storage is None:
            self.storage = Conversations(self.directory / "studio-stories" / partition)
        return token, identity

    def _read(self, studio, body):
        op = body["action"]
        visual = op.startswith("visual_")
        scope = "characters.read" if visual else "roleplay.read"
        ticket = None if op in ("catalog", "visual_catalog") else body.get("ticket") or ""
        token, identity = self._session(studio, ticket, scope)
        ticket = self.ticket
        if op in ("check", "visual_check"):
            return {"ok": True}
        if op in ("visual_samples", "visual_sample_action", "visual_sample_plan"):
            from modules.standalone_samples import handle
            result = handle(self, studio, identity, body)
            self._session(studio, ticket, scope)
            return result
        caps = studio.client.raw("GET", "api/v1/capabilities", token=token)
        library = caps.get("visual_library" if visual else "roleplay_library") or {}
        if (caps.get("service") != "SimpAI Studio" or library.get("scope") != scope
                or not library.get("characters_url") or not library.get("character_url")):
            raise ConnectionError("roleplay_unavailable")
        if visual:
            from modules.standalone_cast import handle
            return handle(self, studio, token, identity, library, body)
        if op in ("catalog", "page"):
            offset = body.get("offset", 0) if op == "page" else 0
            url = library["characters_url"] + "?" + urlencode({"offset": offset, "limit": 100})
        elif op in ("preview", "start", "cast_card"):
            if op == "cast_card" and bool(self.storage) != str(body.get("story_id", "")).startswith(PRIVATE_PREFIX):
                raise ConnectionError("roleplay_scope_required")
            url = library["character_url"] + "?" + urlencode({"id": body["id"], "fingerprint": body["fingerprint"]})
        else:
            raise ValueError("action")
        data = studio.client.raw("GET", url, token=token)
        if data.get("binding_id") != identity["binding_id"]:
            raise ConnectionError("identity_context_changed")
        self._session(studio, ticket)
        if op in ("catalog", "page"):
            result = {"ticket": ticket, "mode": identity["access_mode"], "characters": data["characters"],
                      "next_offset": data.get("next_offset")}
            if self.storage and op == "catalog":
                result["stories"] = self.storage.action({"action":"list"}, "", self.lang)["chats"]
            return result
        from modules.standalone_roleplay import character, start
        if data["character"]["id"] != body["id"] or data["fingerprint"] != body["fingerprint"]:
            raise ConnectionError("character_changed")
        card = character(data["character"])
        if op == "preview":
            return {"character": {k: card[k] for k in ("name", "identity", "first_message", "personality",
                                                        "avatar_data_url") if card.get(k)},
                    "entries": len(card["world_book"]["entries"])}
        if op == "cast_card" or not self.storage:
            return {"character": card}
        key = PRIVATE_PREFIX + uuid.uuid4().hex
        story = start({**body, "character": card}, key, self.lang)
        record = dict(action="save", id=key, revision=0, write_id=key, name=("RP · " + card["name"])[:80],
                      system_prompt=self.jobs.agent.instruction, **story)
        if getattr(self.jobs.agent, "vector_default", False) is True:
            record["control_vector"] = self.jobs.agent.control_vector
        with self.jobs.lock:
            self._current(studio)
            self.storage.action(record, "", self.lang)
        return {"id": key}

    def action(self, body):
        if not isinstance(body.get("action"), str):
            raise ValueError("action")
        studio = self.jobs.studio
        if not studio:
            raise ConnectionError("studio_offline")
        with self.lock, studio.lock:
            self._current(studio)
            if body["action"] == "pair":
                discovery = studio.client.discover()
                visual = body.get("visual") is True
                if ("characters.read" if visual else "roleplay.read") not in discovery.get("scopes", []):
                    raise ConnectionError("roleplay_unavailable")
                studio.pair(roleplay=not visual, visual=visual, lang=self.lang)
                return {}
            if body["action"] == "pairing":
                return {"pairing": studio.pairing}
            return self._read(studio, body)

    def conversation(self, body):
        studio = self.jobs.studio
        if not studio:
            raise ConnectionError("studio_offline")
        with self.lock, studio.lock:
            ticket = body.get("ticket") or ""
            self._session(studio, ticket)
            if (not self.storage or not isinstance(body.get("id"), str) or not body["id"].startswith(PRIVATE_PREFIX)
                    or body["action"] not in ("save", "load", "delete", "edit_story", "story_state")
                    or (body["action"] == "save" and not body.get("roleplay"))):
                raise ConnectionError("roleplay_scope_required")
            with self.jobs.lock:
                self._current(studio)
                result = self.storage.action(body, "", self.lang)
            if body["action"] in ("load", "story_state", "edit_story"):
                self._session(studio, ticket)
            return result
