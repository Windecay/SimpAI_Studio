"""Local Agent resources. Only the launcher chooses roots; clients use resource kinds."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from modules.standalone_workspace import Project, ProjectError, _stat, _read, _decode
from modules.strata_shared import agent_home

_picker_lock = threading.Lock()


def choose_folder():
    """Return a user selection to the local UI. This never grants file or command access."""
    if os.name != "nt":
        raise ProjectError("picker_unavailable")
    if not _picker_lock.acquire(blocking=False):
        raise ProjectError("busy")
    try:
        # Use the system dialog in a separate process so closing the chat cannot block shutdown.
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$picker = New-Object System.Windows.Forms.FolderBrowserDialog
$picker.ShowNewFolderButton = $false
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.StartPosition = 'CenterScreen'
$owner.FormBorderStyle = 'None'
$owner.Size = New-Object System.Drawing.Size(1,1)
try {
    $owner.Show()
    $owner.Activate()
    if ($picker.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::Out.Write($picker.SelectedPath)
    }
} finally { $picker.Dispose(); $owner.Dispose() }
"""
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=45,
                                creationflags=subprocess.CREATE_NO_WINDOW, check=True)
        return {"directory": result.stdout}
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        raise ProjectError("picker_unavailable") from None
    finally:
        _picker_lock.release()


def label(value):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', " ", value)
    name = " ".join(name.split())[:36].strip(" .")
    if not name or re.fullmatch(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", name, re.I):
        return "Agent"
    return name


def workspace_name(chat, title):
    return label(title) + "-" + hashlib.sha256(chat.encode()).hexdigest()[:12]


def workflows_root():
    override = os.environ.get("SIMPAI_AGENT_WORKFLOWS")
    if override == "disabled":
        raise ProjectError("workflow_library_unavailable")
    if override:
        if not Path(override).is_absolute():
            raise ProjectError("workflow_library_unavailable")
        return Path(override)
    return Path(__file__).resolve().parents[1] / "comfy" / "user" / "default" / "workflows"


def _directory(root, *parts, create=False):
    """Check each existing ancestor before creating its child, including junctions."""
    current = Path(root).absolute()
    for name in parts:
        if not name or name in (".", "..") or re.search(r'[/\\:\0]', name):
            raise ProjectError("invalid_path")
        current /= name
    for entry in (*reversed(current.parents), current):
        try:
            _stat(entry, True)
        except FileNotFoundError:
            if not create:
                raise
            entry.mkdir(exist_ok=True)
            _stat(entry, True)
    return current.resolve(strict=True)


class ChatSpace:
    """Create a directory on first use, not for every empty conversation."""
    def __init__(self, archive, chat):
        self.archive, self.chat = archive, chat
        self.project = None

    def path(self, create=True):
        if self.project:
            self.project.check()
            return self.project.root
        name = self.archive.workspace_name(self.chat, create=create)
        if not name:
            raise FileNotFoundError()
        return _directory(agent_home(), "workspace", name, create=create)

    def save_output(self, name, data, check):
        if not self.project:
            self.project = Project(self.path(), "")
        return self.project.save_output(name, data, check)

    def dispatch(self, name, args, context):
        try:
            if not self.project:
                self.project = Project(self.path(create=name == "workspace.files.write"), "")
            return self.project.dispatch(name, args, context)
        except FileNotFoundError:
            if name in ("workspace.files.list", "workspace.files.search") and not args.get("directory"):
                return {"items" if name.endswith(".list") else "matches": [], "limited": False}
            return {"ok": False, "code": "file_not_found"}
        except (OSError, ValueError, RuntimeError):
            return {"ok": False, "code": "file_workspace_unavailable"}


def _json_file(directory, stem, graph):
    data = json.dumps(graph, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    if len(data) > 2 * 1024 * 1024:
        data = json.dumps(graph, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > 2 * 1024 * 1024:
        raise ProjectError("file_too_large")
    # Publish a complete file without replacing edits or another writer's version.
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".agent-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            for number in range(1, 1001):
                target = directory / (stem + (f" ({number})" if number > 1 else "") + ".json")
                try:
                    if os.name == "nt":
                        os.rename(temporary, target)
                    else:
                        os.link(temporary, target)
                    return target.name
                except FileExistsError:
                    try:
                        if _read(target) == data:
                            return target.name
                    except (OSError, ValueError):
                        pass
            raise ProjectError("file_exists")
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def draft(job):
    directory = _directory(agent_home(), "drafts", "workflows", create=True)
    name = label(Path(job["preset"]).stem)
    return _json_file(directory, f'{name}-{job["id"][:12]}', job["graph"])


def publish(name, workflow):
    return _json_file(_directory(workflows_root(), "Agent", create=True), label(name), workflow)


def folder(kind, archive=None, chat="", *, create=False):
    if kind == "chat":
        return ChatSpace(archive, chat).path(create)
    if kind == "library":
        return _directory(workflows_root(), create=create)
    if kind == "published":
        return _directory(workflows_root(), "Agent", create=create)
    parts = {"workspace": ("workspace",), "drafts": ("drafts", "workflows"), "skills": ("skills",),
             "data": ("data",), "root": (), "snapshots": ("snapshots",)}
    if kind not in parts:
        raise ProjectError("invalid_path")
    return _directory(agent_home(), *parts[kind], create=create)


def catalog(kind, query=""):
    if kind not in ("library", "drafts") or not isinstance(query, str) or len(query) > 160:
        raise ProjectError("invalid_request")
    try:
        root = folder(kind)
    except FileNotFoundError:
        return {"items": [], "limited": False}
    found, queue, seen = [], [root], 0
    while queue:
        current = queue.pop()
        try:
            _stat(current, True)
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if seen > 5000 or len(found) >= 200:
                        return {"items": sorted(found, key=str.casefold), "limited": True}
                    if entry.name.startswith("."):
                        continue
                    path = Path(entry.path)
                    relative = path.relative_to(root)
                    if len(relative.parts) > 12:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        _stat(path, is_dir, entry=True)
                    except (ValueError, OSError):
                        continue
                    if is_dir:
                        queue.append(path)
                    elif path.suffix.lower() == ".json" and query.casefold() in relative.as_posix().casefold():
                        found.append(relative.as_posix())
        except (OSError, ValueError):
            continue
    return {"items": sorted(found, key=str.casefold), "limited": False}


def read_workflow(kind, relative):
    if kind not in ("library", "drafts") or not isinstance(relative, str) or len(relative) > 512:
        raise ProjectError("invalid_request")
    parts = relative.split("/")
    if (len(parts) > 12 or not relative.lower().endswith(".json") or
            any(not part or part.startswith(".") or part.endswith((" ", ".")) or re.search(r'[\\:\0]', part)
                or re.match(r"^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\.|$)", part, re.I) for part in parts)):
        raise ProjectError("invalid_path")
    root = folder(kind)
    path = _directory(root, *parts[:-1]) / parts[-1]
    if not path.resolve(strict=True).is_relative_to(root):
        raise ProjectError("invalid_path")
    raw = _decode(_read(path))
    from modules import agent_service, agent_workflows
    try:
        agent_workflows.parse_source(raw)
    except agent_service.AgentAPIError:
        raise ProjectError("invalid_workflow") from None
    return raw


def action(body, archive):
    op, kind, chat = body.get("action"), body.get("kind"), body.get("chat", "")
    if op == "choose" and set(body) == {"action"}:
        return choose_folder()
    if op in ("browse", "preview"):
        if kind != "chat" or not isinstance(chat, str) or not 0 < len(chat) <= 100:
            raise ProjectError("invalid_request")
        try:
            project = Project(folder("chat", archive, chat), "")
            if op == "preview":
                return project.preview(body.get("path"))
            return project.browse_preview(body.get("directory", ""), body.get("offset", 0))
        except FileNotFoundError:
            if op == "browse" and not body.get("directory"):
                return {"items": [], "limited": False, "next_offset": None}
            raise ProjectError("file_not_found") from None
    if op == "list":
        return catalog(kind, body.get("query", ""))
    if op == "read":
        return {"text": read_workflow(kind, body.get("name"))}
    if op == "open":
        target = folder(kind, archive, chat, create=True)
        if os.name != "nt":
            raise ProjectError("folder_open_failed")
        os.startfile(str(target))
        return {"ok": True}
    if op != "locations":
        raise ProjectError("invalid_request")
    result = {"root": str(agent_home())}
    if chat:
        try:
            result["chat"] = str(folder("chat", archive, chat))
        except FileNotFoundError:
            pass
    try:
        result["library"] = str(workflows_root())
    except ProjectError:
        pass
    return result


def register_tools(registry):
    """Expose library metadata on demand. A browser selection is required for editing."""
    def find(args, context):
        kind = args.get("kind", "library")
        try:
            result = catalog(kind, args.get("query", ""))
            return {"items": result["items"][:24], "limited": result["limited"] or len(result["items"]) > 24}
        except (ValueError, OSError):
            return {"ok": False, "code": "workflow_library_unavailable"}

    def inspect(args, context):
        from modules import agent_service, agent_workflows
        try:
            raw = read_workflow(args.get("kind", "library"), args["name"])
            source, fmt = agent_workflows.parse_source(raw)
            _, graph = agent_workflows.source_graph(source)
            types = [n["type"] for n in graph] if isinstance(graph, list) else [n["class_type"] for n in graph.values()]
            return {"format": fmt, "node_count": len(types), "node_types": list(dict.fromkeys(types))[:48]}
        except (ValueError, KeyError, OSError, agent_service.AgentAPIError):
            return {"ok": False, "code": "invalid_workflow"}

    kind = {"type": "string", "enum": ["library", "drafts"]}
    registry.register("find_workflows", "Find local ComfyD workflows or Agent drafts by part of a file name.",
                      {"type": "object", "properties": {"kind": kind, "query": {"type": "string", "maxLength": 160}},
                       "additionalProperties": False}, find)
    registry.register("inspect_workflow", "Inspect the node types of one relative JSON name returned by find_workflows.",
                      {"type": "object", "properties": {"kind": kind, "name": {"type": "string", "maxLength": 512}},
                       "required": ["name"], "additionalProperties": False}, inspect)
