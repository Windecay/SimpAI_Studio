"""Private, chat-scoped staging for media too large for chat JSON or browser storage."""
from contextlib import closing
import hashlib
import sqlite3
import time

from modules.agent_api_contract import MAX_ASSET_BYTES
from modules.agent_mcp_client import ConnectionError, _protect


EXTENSIONS = {
    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
    "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov", "video/x-matroska": "mkv",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/mpeg": "mp3", "audio/ogg": "ogg",
    "audio/flac": "flac", "audio/mp4": "m4a", "audio/webm": "weba",
}
RETENTION_SECONDS = 7 * 86400
MAX_STORAGE_BYTES = 2 * 1024**3


def matches(mime, header):
    if mime == "image/png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/jpeg":
        return header.startswith(b"\xff\xd8\xff")
    if mime == "image/webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if mime in ("video/mp4", "video/quicktime", "audio/mp4"):
        return header[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free")
    if mime in ("video/webm", "video/x-matroska", "audio/webm"):
        return header.startswith(b"\x1aE\xdf\xa3")
    if mime in ("audio/wav", "audio/x-wav"):
        return header[:4] in (b"RIFF", b"RF64") and header[8:12] == b"WAVE"
    if mime == "audio/mpeg":
        return header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224)
    return (mime == "audio/flac" and header.startswith(b"fLaC")
            or mime == "audio/ogg" and header.startswith(b"OggS"))


class References:
    """The browser holds opaque handles. Job revisions never duplicate the media bytes."""
    def __init__(self, directory):
        self.path = directory / "references.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("""CREATE TABLE IF NOT EXISTS refs
                       (id TEXT PRIMARY KEY, chat TEXT, mime TEXT, touched REAL, size INTEGER, data BLOB)""")
            if "label" not in {row[1] for row in db.execute("PRAGMA table_info(refs)")}:
                db.execute("ALTER TABLE refs ADD COLUMN label BLOB")
            self._expire(db)

    @staticmethod
    def _expire(db):
        db.execute("DELETE FROM refs WHERE touched < ?", (time.time() - RETENTION_SECONDS,))

    @staticmethod
    def _scope(chat):
        if not isinstance(chat, str) or not 0 < len(chat) <= 80:
            raise ValueError("chat")
        return hashlib.sha256(chat.encode()).hexdigest()

    def put(self, chat, mime, data, *, name=""):
        scope = self._scope(chat)
        if not 0 < len(data) <= MAX_ASSET_BYTES or not matches(mime, data[:12]):
            raise ConnectionError("invalid_media")
        # Deduplicate only within a chat, without duplicating the file in memory.
        digest = hashlib.sha256(f"{scope}:{mime}:".encode())
        digest.update(data)
        label = None
        if name:
            name = name.replace("\\", "/").split("/")[-1][:180]
            label = _protect(name.encode("utf-8"))
            digest.update(b"\0" + name.encode("utf-8"))
        key = digest.hexdigest()[:32]
        with closing(sqlite3.connect(self.path)) as db, db:
            self._expire(db)
            if db.execute("UPDATE refs SET touched=? WHERE id=? AND chat=?", (time.time(), key, scope)).rowcount:
                return key
            if db.execute("SELECT coalesce(sum(size),0) FROM refs").fetchone()[0] + len(data) > MAX_STORAGE_BYTES:
                raise ConnectionError("reference_storage_full")
            db.execute("INSERT INTO refs VALUES (?,?,?,?,?,?,?)", (key, scope, mime, time.time(), len(data), _protect(data), label))
        return key

    def name(self, chat, key):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT label FROM refs WHERE id=? AND chat=?", (key, self._scope(chat))).fetchone()
            return _protect(row[0], decrypt=True).decode("utf-8") if row and row[0] else ""

    def get(self, chat, key, *, content=False):
        with closing(sqlite3.connect(self.path)) as db, db:
            scope = self._scope(chat)
            fields = "mime,data" if content else "mime"
            row = db.execute(f"SELECT {fields} FROM refs WHERE id=? AND chat=? AND touched>=?",
                             (key, scope, time.time() - RETENTION_SECONDS)).fetchone()
            if not row:
                raise ConnectionError("reference_expired")
            if content:
                db.execute("UPDATE refs SET touched=? WHERE id=? AND chat=?", (time.time(), key, scope))
                return _protect(row[1], decrypt=True), row[0]
            return row[0]

    def delete_chat(self, chat):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM refs WHERE chat=?", (self._scope(chat),))
