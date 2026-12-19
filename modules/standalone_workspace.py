"""Single-turn, locally verified project access for standalone Agent."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time


TESTS = {
    "unittest": ("python", ["-B", "-m", "unittest", "discover", "-s", "tests"]),
    "pytest": ("python", ["-B", "-m", "pytest", "-q", "tests"]),
    "node": ("node", ["--test"]),
}
MAX_BYTES = 2 * 1024 * 1024
PAGE_BYTES = 12 * 1024
_TEXT = re.compile(r"\.(txt|md|py|html?|json|css|m?js|ts|csv|toml|ya?ml)$", re.I)
_PRIVATE = re.compile(r"(?:^|[._-])(?:secrets?|credentials?|tokens?|api[_-]?keys?)(?:[._-]|$)|^(?:id_(?:rsa|ed25519)|env)(?:\.|$)", re.I)
_SKIP = {"node_modules", "__pycache__", "venv", "dist", "build"}
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
          ".gif": "image/gif", ".mp4": "video/mp4", ".webm": "video/webm", ".wav": "audio/wav",
          ".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".m4a": "audio/mp4",
          ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".weba": "audio/webm"}


def media_type(path):
    return _MEDIA.get(Path(path).suffix.lower(), "").partition("/")[0]


class ProjectError(ValueError):
    pass


class FileProgress:
    """Per-turn progress, independent of the model's tool call IDs."""
    def __init__(self):
        self.seen = set()
        # Successful writes are progress too, but an identical write with a
        # fresh model tool id is not. Keep this separate from read pagination:
        # a real write should reset read-loop detection without authorizing the
        # model to repeat the same write forever.
        self.writes = set()
        self.content_writes = set()
        self.content_attempts = set()
        self.stalled = 0
        self.repeated = set()

    @property
    def paused(self):
        return self.repeated if self.stalled >= 2 else ()

    def observe(self, call, result):
        name, args = call["name"], call["arguments"]
        if name == "workspace.files.write":
            path = args.get("path")
            # A full-content write without a revision is the creation form.
            # Once that path succeeded, another full replacement in this turn
            # is almost always the model retrying a write it already received.
            # Real incremental work must use the returned revision + edits.
            content_mode = args.get("edits") is None and not args.get("revision")
            path_seen = path in self.content_attempts
            fingerprint = hashlib.sha256(json.dumps(
                [path, args.get("revision"), args.get("content"), args.get("edits")],
                sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")).digest()
            repeated = fingerprint in self.writes or (content_mode and path_seen)
            self.writes.add(fingerprint)
            if content_mode:
                self.content_attempts.add(path)
            if result.get("ok") and content_mode:
                self.content_writes.add(path)
            self.seen.clear()
            return repeated
        if name in ("run_command", "run_workspace_tests") and result.get("ok"):
            self.seen.clear()
        if name not in ("workspace.files.read", "workspace.files.search", "workspace.files.list"):
            return False
        data = result.get("data") or {}
        if not result.get("ok"):
            key = [name, args.get("path"), args.get("directory"), args.get("query"), result.get("code")]
        elif name == "workspace.files.read":
            key = [name, data.get("path"), data.get("revision"), data.get("offset", 0), data.get("next_offset")]
        else:
            key = [name, args.get("directory", ""), args.get("query"), args.get("offset", 0), data]
        fingerprint = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).digest()
        repeated = fingerprint in self.seen
        self.seen.add(fingerprint)
        return repeated

    def finish_batch(self, repeated, batch_size):
        # A read/search/read/search cycle also makes no progress. One useful batch
        # restores all options, including reading a changed file after a write.
        if len(repeated) == batch_size:
            self.stalled += 1
            self.repeated.update(repeated)
        else:
            self.stalled = 0
            self.repeated.clear()


def _parts(path, file=False):
    parts = path.split("/") if path else []
    if len(parts) > 12 or len(path) > 512 or (file and (not parts or not _TEXT.search(parts[-1]))):
        raise ProjectError("invalid_path")
    for part in parts:
        if (not part or len(part) > 180 or part.startswith(".") or part.endswith((".", " "))
                or part.lower() in _SKIP or _PRIVATE.search(part)
                or re.search(r'[\\:*?"<>|\x00-\x1f\x7f]', part)
                or re.match(r"^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?: *\.|$)", part, re.I)):
            raise ProjectError("invalid_path")
    return parts


def _stat(path, directory, *, entry=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    attributes = getattr(info, "st_file_attributes", 0)
    if (not expected(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (entry and attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))
            or (entry and os.name == "nt" and "~" in path.name and path.resolve(strict=True) != path)
            or (not directory and info.st_nlink != 1)):
        raise ProjectError("invalid_path")
    return info


def _identity(path):
    info = _stat(path, True)
    return info.st_dev, info.st_ino


def _decode(data):
    if len(data) > MAX_BYTES:
        raise ProjectError("file_too_large")
    if b"\0" in data:
        raise ProjectError("invalid_text")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProjectError("invalid_text") from None


def _revision(data):
    return hashlib.sha256(data).hexdigest()


def _read_bytes(path, limit):
    before = _stat(path, False, entry=True)
    if before.st_size > limit:
        raise ProjectError("file_too_large")
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ProjectError("file_conflict")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ProjectError("file_too_large")
    return raw


def _read(path):
    raw = _read_bytes(path, MAX_BYTES)
    _decode(raw)
    return raw


def _changes(before, after):
    a, b = before.splitlines(), after.splitlines()
    if not a:
        return {"added": len(b), "removed": 0}
    if len(a) * len(b) > 2_000_000:
        return {}
    common = sum(block.size for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return {"added": len(b) - common, "removed": len(a) - common}


class Project:
    def __init__(self, root, suite):
        self.root = root
        self.identity = _identity(root)
        self.suite = suite
        self.remaining = 3
        self.revisions = {}
        self.closed = threading.Event()

    def check(self):
        try:
            if not self.closed.is_set() and self.root.resolve(strict=True) == self.root and _identity(self.root) == self.identity:
                return
        except (OSError, RuntimeError, ValueError):
            pass
        raise ProjectError("file_workspace_unavailable")

    def _directory(self, parts, create=False):
        self.check()
        current = self.root
        for name in parts:
            current = current / name
            if create:
                current.mkdir(exist_ok=True)
            _stat(current, True, entry=True)
        return current

    def save_output(self, name, data, check):
        """Publish one generated original, without opening binary paths to the text tools."""
        if not re.fullmatch(r"simpai-[0-9a-f]{32}-[0-9]{2,4}\.[a-z0-9]+", name):
            raise ProjectError("invalid_path")
        check()
        parent = self._directory(["outputs"], create=True)
        identity = _identity(parent)
        path = parent / name
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".simpai-output-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                check()
                if _identity(self._directory(["outputs"])) != identity:
                    raise ProjectError("file_conflict")
                if os.name == "nt":
                    os.rename(temporary, path)
                else:
                    os.link(temporary, path)
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
        if _stat(path, False, entry=True).st_size != len(data):
            raise ProjectError("file_conflict")
        return "outputs/" + name

    def _browse(self, args, search, check, *, preview=False, include_media=False):
        prefix = args.get("directory", "")
        queue = [prefix]
        found = []
        seen = scanned = 0
        limited = False
        offset = args.get("offset", 0)
        query = args.get("query", "").strip().casefold()
        if search and not query:
            raise ProjectError("invalid_arguments")
        while queue:
            folder = queue.pop(0)
            with os.scandir(self._directory(_parts(folder))) as entries:
                for entry in entries:
                    check()
                    seen += 1
                    if seen > (500 if search else 2048):
                        limited = True
                        queue.clear()
                        break
                    relative = folder + "/" + entry.name if folder else entry.name
                    directory = entry.is_dir(follow_symlinks=False)
                    try:
                        media = (preview or include_media) and not directory and _MEDIA.get(Path(entry.name).suffix.lower())
                        _parts(relative, not directory and not media)
                        _stat(Path(entry.path), directory, entry=True)
                    except (ProjectError, OSError):
                        continue
                    meta = {"media_type": media.split("/")[0]} if media and not preview else {}
                    if not search:
                        found.append({"path": relative, "kind": "directory" if directory else "file", **meta})
                    elif directory:
                        queue.append(relative)
                    elif query in relative.casefold():
                        found.append({"path": relative, **meta})
                    elif media:
                        continue
                    elif scanned < 80:
                        scanned += 1
                        try:
                            raw = _read(self._directory(_parts(folder)) / entry.name)
                            body = _decode(raw)
                            match = re.search(re.escape(args["query"].strip()), body, re.I)
                            if match:
                                found.append({"path": relative, "line": body.count("\n", 0, match.start()) + 1,
                                              "offset": len(body[:match.start()].encode("utf-8"))
                                                        + (3 if raw.startswith(b"\xef\xbb\xbf") else 0),
                                              "excerpt": body[max(0, match.start()-40):match.end()+60]})
                        except (OSError, ValueError):
                            limited = True
                    else:
                        limited = True
                    if search and len(found) >= 8:
                        return {"matches": found, "limited": True}
        if search:
            return {"matches": found, "limited": limited}
        found.sort(key=lambda item: (preview and item["kind"] != "directory", item["path"].casefold()))
        end = offset + (200 if preview else 12)
        return {"items": found[offset:end], "limited": limited, "next_offset": end if end < len(found) else None}

    def browse_preview(self, directory, offset):
        if not isinstance(directory, str) or type(offset) is not int or not 0 <= offset <= 2048:
            raise ProjectError("invalid_request")
        return self._browse({"directory": directory, "offset": offset}, False, lambda: None, preview=True)

    def preview(self, relative):
        """Bounded snapshot for the UI or private media staging, never a model tool response."""
        if not isinstance(relative, str) or not relative:
            raise ProjectError("invalid_request")
        mime = _MEDIA.get(Path(relative).suffix.lower())
        parts = _parts(relative, file=not mime)
        path = self._directory(parts[:-1]) / parts[-1]
        if mime:
            return _read_bytes(path, (64 if mime.startswith("image/") else 80) * 1024 * 1024), mime
        return _read(path), "text/plain; charset=utf-8"

    def _write(self, args, check):
        name = args["path"]
        parts = _parts(name, True)
        parent = self._directory(parts[:-1], create="revision" not in args)
        identity = _identity(parent)
        path = parent / parts[-1]
        old = None
        try:
            old = _read(path)
        except FileNotFoundError:
            if "revision" in args:
                raise ProjectError("file_conflict")
        if old is not None:
            if not args.get("revision"):
                raise ProjectError("file_exists")
            if self.revisions.get(name) != args["revision"] or _revision(old) != args["revision"]:
                raise ProjectError("file_conflict")
        before = _decode(old or b"")
        eol = "\r\n" if "\r\n" in before else "\n"

        def normalized(value):
            return value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", eol)

        if "content" in args:
            after = normalized(args["content"])
        else:
            replacements = []
            for edit in args["edits"]:
                key = normalized(edit["old_text"])
                start = before.find(key)
                if start < 0 or before.find(key, start + 1) >= 0:
                    raise ProjectError("invalid_edit")
                replacements.append((start, start + len(key), normalized(edit["new_text"])))
            after, boundary = before, len(before)
            for start, end, replacement in sorted(replacements, reverse=True):
                if end > boundary:
                    raise ProjectError("invalid_edit")
                after = after[:start] + replacement + after[end:]
                boundary = start
        data = (b"\xef\xbb\xbf" if (old or b"").startswith(b"\xef\xbb\xbf") else b"") + after.encode("utf-8")
        _decode(data)
        if old == data:
            raise ProjectError("no_changes")
        changes = _changes(before, after)
        check()
        if _identity(self._directory(parts[:-1])) != identity:
            raise ProjectError("file_conflict")
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".simpai-write-", delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
                output.close()
                check()
                if _identity(self._directory(parts[:-1])) != identity:
                    raise ProjectError("file_conflict")
                if old is None:
                    if os.name == "nt":
                        os.rename(temporary, path)  # Windows refuses an existing destination.
                    else:
                        os.link(temporary, path)
                else:
                    if _read(path) != old:
                        raise ProjectError("file_conflict")
                    if os.name != "nt":
                        temporary.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
                    os.replace(temporary, path)
            finally:
                output.close()
                temporary.unlink(missing_ok=True)
        if _read(path) != data:
            raise ProjectError("file_conflict")
        self.revisions[name] = _revision(data)
        return {"path": name, "status": "written", "operation": "created" if old is None else "updated",
                "lines": len(after.splitlines()), "revision": self.revisions[name], **changes}

    def dispatch(self, name, args, context):
        deadline = time.monotonic() + min(15, context.get("tool_timeout_seconds", 15))

        def check():
            if self.closed.is_set() or context["cancel_check"]() or time.monotonic() >= deadline:
                raise ProjectError("file_workspace_unavailable")

        try:
            check()
            if name == "workspace_media" and context.get("stage_media"):
                path = args["path"]
                if Path(path).suffix.lower() not in _MEDIA:
                    raise ProjectError("invalid_media")
                raw, mime = self.preview(path)
                check()
                return context["stage_media"](raw, mime, path)
            if name in ("workspace.files.list", "workspace.files.search"):
                return self._browse(args, name.endswith("search"), check, include_media=context.get("include_media", False))
            if name == "workspace.files.write":
                return self._write(args, check)
            if name != "workspace.files.read":
                raise ProjectError("invalid_arguments")
            path = args["path"]
            parts = _parts(path, True)
            raw = _read(self._directory(parts[:-1]) / parts[-1])
            digest = _revision(raw)
            if args.get("revision") and args["revision"] != digest:
                raise ProjectError("file_conflict")
            offset = args.get("offset", 0)
            if offset > len(raw) or (offset < len(raw) and raw[offset] & 0xc0 == 0x80):
                return {"ok": False, "code": "invalid_arguments", "size_bytes": len(raw),
                        "error": "Use an exact UTF-8 byte offset from search or next_offset, not a line number."}
            start = 3 if not offset and raw.startswith(b"\xef\xbb\xbf") else offset
            end = min(len(raw), start + context.get("read_bytes", PAGE_BYTES))
            while end < len(raw) and raw[end] & 0xc0 == 0x80:
                end -= 1
            if end < len(raw):
                newline = raw.rfind(b"\n", start + (end - start) * 3 // 4, end)
                if newline >= 0:
                    end = newline + 1
            text = raw[start:end].decode("utf-8")
            self.revisions[path] = digest
            return {"path": path, "revision": digest, "offset": offset, "text": text, "size_bytes": len(raw),
                    "next_offset": end if end < len(raw) else None}
        except ProjectError as exc:
            return {"ok": False, "code": str(exc)}
        except FileNotFoundError:
            return {"ok": False, "code": "file_not_found"}
        except FileExistsError:
            return {"ok": False, "code": "file_conflict"}
        except (OSError, ValueError):
            return {"ok": False, "code": "file_operation_failed"}


class Grants:
    """The browser proves the native path once. Only the next matching request may consume it."""
    def __init__(self):
        self.pending = {}
        self.active = {}
        self.lock = threading.Lock()

    def _expire(self):
        now = time.monotonic()
        for key, item in list(self.pending.items()):
            if item["expires"] <= now:
                self.pending.pop(key)

    def action(self, body, programs):
        chat, folder = body.get("chat"), body.get("folder")
        if not all(isinstance(k, str) and 0 < len(k) <= 100 for k in (chat, folder)):
            raise ProjectError("invalid_request")
        with self.lock:
            self._expire()
            if body.get("action") == "challenge":
                if len(self.pending) >= 64:
                    raise ProjectError("busy")
                key, proof = secrets.token_hex(16), secrets.token_hex(16)
                self.pending[key] = {"chat": chat, "folder": folder, "proof": proof, "expires": time.monotonic()+90}
                return {"id": key, "proof": proof}
            key = body.get("id")
            item = self.pending.get(key) if isinstance(key, str) else None
            if not item or (chat, folder) != (item["chat"], item["folder"]):
                raise ProjectError("workspace_expired")
            if body.get("action") == "revoke":
                self.pending.pop(key)
                return {"ok": True}
            if body.get("action") not in ("grant", "verify") or "project" in item:
                raise ProjectError("invalid_request")
            raw, suite = body.get("directory"), body.get("suite", "")
            if not isinstance(suite, str) or (suite and (suite not in TESTS or TESTS[suite][0] not in programs)):
                raise ProjectError("invalid_request")
            if not isinstance(raw, str) or not Path(raw).is_absolute() or raw.startswith(("//", "\\\\")):
                raise ProjectError("command_directory")
            try:
                selected = Path(raw)
                path = selected.resolve(strict=True)
                if path.parent == path or path == Path.home().resolve() or ".." in selected.parts:
                    raise ProjectError("command_directory")
                if selected != path:
                    # Windows can supply a short 8.3 spelling for a real folder.
                    # Resolve it only after excluding junctions and symlink ancestors.
                    if os.name != "nt" or path.drive != selected.drive:
                        raise ProjectError("command_directory")
                    for parent in (*reversed(selected.parents), selected):
                        _stat(parent, True)
                marker = path / (".simpai-check-" + key)
                if _stat(marker, False).st_size != 32 or marker.read_bytes() != item["proof"].encode("ascii"):
                    raise ProjectError("command_directory")
                if body["action"] == "verify":
                    self.pending.pop(key)
                else:
                    item.update(project=Project(path, suite), expires=time.monotonic()+600)
            except (OSError, ValueError, RuntimeError):
                raise ProjectError("command_directory") from None
            return {"ok": True, "name": path.name}

    def take(self, chat, folder, key, task):
        with self.lock:
            self._expire()
            item = self.pending.get(key) if isinstance(key, str) else None
            if not item or "project" not in item or (chat, folder) != (item["chat"], item["folder"]):
                raise ProjectError("workspace_expired")
            project = item["project"]
            project.check()
            for root in self.active:
                if root.is_relative_to(project.root) or project.root.is_relative_to(root):
                    raise ProjectError("command_busy")
            self.pending.pop(key)
            self.active[project.root] = task
            return project

    def release(self, task):
        with self.lock:
            for root, owner in list(self.active.items()):
                if owner is task:
                    owner.project.closed.set()
                    del self.active[root]
