"""Local main_comfyd.py workflow transport. No Studio identities or provider credentials."""
import base64
import hashlib
import json
import re
import time
import uuid
from urllib.parse import urlsplit

import httpx

from modules.agent_mcp_client import ConnectionError
from modules.standalone_studio import fingerprint
from modules.standalone_references import EXTENSIONS, matches


_MIME = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg", "jpeg": "image/jpeg",
         "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "mkv": "video/x-matroska"}
_INPUT_EXT = {"image/webp": "webp", **EXTENSIONS}


class Comfy:
    def __init__(self, base, *, return_gpu=False):
        self.base = base.rstrip("/")
        self.return_gpu = return_gpu
        self.sampling_previews = False
        url = urlsplit(self.base)
        if (url.scheme not in ("http", "https") or url.hostname not in ("127.0.0.1", "localhost", "::1")
                or url.username is not None or url.password is not None or url.port == 0 or url.netloc.endswith(":")
                or url.query or url.fragment or "\\" in base):
            raise ValueError("comfy")

    def _request(self, path, *, body=None, params=None, media=False, files=None):
        limit = (256 if media else 48) * 1024 * 1024
        deadline = time.monotonic() + 60
        try:
            with httpx.stream("GET" if body is None and not files else "POST", self.base + "/" + path, params=params,
                              json=body, files=files, timeout=httpx.Timeout(30, connect=3), trust_env=False,
                              follow_redirects=False) as response:
                if response.status_code != 200:
                    if path == "simpai/standalone" and response.status_code == 404:
                        raise ConnectionError("comfy_incompatible")
                    raise ConnectionError("comfy_rejected" if 400 <= response.status_code < 500 else "comfy_connection_failed")
                data = bytearray()
                for chunk in response.iter_bytes():
                    if len(data) + len(chunk) > limit or time.monotonic() > deadline:
                        raise ConnectionError("asset_too_large" if media else "comfy_connection_failed")
                    data.extend(chunk)
                if media:
                    return bytes(data), response.headers.get("content-type", "").split(";")[0].lower()
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise ValueError()
                return result
        except (httpx.HTTPError, OSError, ValueError, RecursionError):
            raise ConnectionError("comfy_connection_failed") from None

    def info(self, run_id=None, *, after_preview_serial=None):
        params = {"prompt_id": run_id} if run_id else None
        if params and after_preview_serial is not None:
            params["after_preview_serial"] = after_preview_serial
        result = self._request("simpai/standalone", params=params)
        if (result.get("service") != "SimpAI ComfyD" or not re.fullmatch("[0-9a-f]{32}", str(result.get("instance")))
                or result.get("prompt_id") != run_id):
            raise ConnectionError("comfy_incompatible")
        if not run_id:
            self.sampling_previews = result.get("sampling_previews") is True
        return result

    def connect(self):
        return fingerprint(["comfyd", self.base, self.info()["instance"]])

    def node_types(self, names):
        from modules import agent_service, agent_workflows
        return agent_workflows.node_types(names, self._request("object_info"))["nodes"]

    def upload(self, url):
        mime = url[5:].partition(";")[0]
        if mime not in _INPUT_EXT:
            raise ConnectionError("workflow_upload_failed")
        raw = base64.b64decode(url.partition(",")[2], validate=True)
        if mime in EXTENSIONS and not matches(mime, raw[:12]):
            raise ConnectionError("invalid_media")
        digest = hashlib.sha256(raw).hexdigest()
        name = "agent_" + digest + "." + _INPUT_EXT[mime]
        result = self._request("upload/image", files={"image": (name, raw, mime)})
        if result.get("type") != "input" or result.get("subfolder") or result.get("name") != name:
            raise ConnectionError("workflow_upload_failed")
        return "asset:" + digest

    def preview(self, plan):
        # The workflow module shares its exception and identity types with agent_service.
        from modules import agent_service, agent_workflows as workflows
        from modules.agent_api_contract import WorkflowBinding
        from modules.standalone_workflows import check_issues
        from modules.comfy_prompt_compat import normalize_comfy_prompt_enum_paths, restrict_studio_model_downloads
        source, _ = workflows.parse_source(plan["json_text"])
        info = self.info()
        schemas = self._request("object_info")
        prompt, issues = workflows.convert_source(source, schemas)
        if issues or not prompt:
            raise ConnectionError("needs_api_export")
        prompt, _ = normalize_comfy_prompt_enum_paths(prompt, schemas)
        bindings = [WorkflowBinding.model_validate(row) for row in plan.get("bindings", [])]
        input_mimes = plan.get("input_mimes", {})
        issues, outputs, _, _ = workflows.inspect_graph(prompt, schemas, bindings,
            lambda key: {"mime": input_mimes.get(key, "image/webp")})
        check_issues(issues)
        for item in bindings:
            digest = item.asset_id.removeprefix("asset:")
            expected = input_mimes.get(item.asset_id, "image/webp")
            name = "agent_" + digest + "." + _INPUT_EXT[expected]
            raw, mime = self._request("view", params={"filename": name, "type": "input"}, media=True)
            if hashlib.sha256(raw).hexdigest() != digest or (
                    mime != expected if expected == "image/webp" else not matches(expected, raw[:12])):
                raise ConnectionError("workflow_asset_changed")
            prompt[item.node_id]["inputs"][item.input] = name
        graph = {key: {"class_type": node["class_type"], "inputs": node["inputs"]} for key, node in prompt.items()}
        for output in outputs:
            node = graph[output["node_id"]]
            output["temporary"] = node["class_type"] == "PreviewImage"
            if "filename_prefix" in node["inputs"]:
                node["inputs"]["filename_prefix"] = node["inputs"]["filename_prefix"].replace("__RUN__", plan["id"])
        graph = restrict_studio_model_downloads(graph)
        validation = self._request("simpai/workflows/validate", body={"prompt": graph})
        if not validation.get("strict_submission_supported"):
            raise ConnectionError("comfy_incompatible")
        if not validation.get("valid") or validation.get("node_errors"):
            from modules.agent_workflow_diagnostics import validation_issues
            check_issues(validation_issues(validation.get("node_errors")))
            raise ConnectionError("invalid_workflow")
        classes = {node["class_type"] for node in graph.values()}
        return {"graph": graph, "outputs": outputs, "instance": info["instance"], "gpu_group": info.get("gpu_group", ""),
                "pid": info.get("pid"),
                "schema": fingerprint({key: workflows._bound_file_schema(key, schemas[key]) for key in classes})}

    def submit(self, preview, job_id, *, review=False):
        run_id = str(uuid.UUID(hex=job_id))
        body = {"prompt": preview["graph"], "prompt_id": run_id,
                "simpai_require_all_outputs": True, "simpai_standalone_id": preview["instance"]}
        if self.return_gpu and review:
            # A cold Agent or a manually launched backend may have no shared engine yet.
            body["extra_data"] = {"simpai_return_gpu": True}
        if self.sampling_previews:
            body.setdefault("extra_data", {})["simpai_sampling_preview"] = True
        reply = self._request("prompt", body=body)
        if reply.get("prompt_id") != run_id or reply.get("node_errors"):
            raise ConnectionError("unexpected_run")

    def free(self):
        """Request ComfyD to unload models and clear its allocator."""
        try:
            response = httpx.post(
                self.base + "/free",
                json={"unload_models": True, "free_memory": True},
                timeout=httpx.Timeout(10.0, connect=3.0),
                trust_env=False,
                follow_redirects=False,
            )
            if response.status_code != 200:
                raise ConnectionError("comfy_memory_release_failed")
        except ConnectionError:
            raise
        except (httpx.HTTPError, OSError) as exc:
            raise ConnectionError("comfy_memory_release_failed") from exc

    def status(self, job):
        options = {"after_preview_serial": job["after_preview_serial"]} if (
            self.sampling_previews and "after_preview_serial" in job) else {}
        result = self.info(job["run_id"], **options)
        if result["instance"] != job["instance"]:
            raise ConnectionError("comfy_changed")
        if result.get("state") != "finished":
            return result
        assets = []
        for output in job["outputs"]:
            fields = result.get("outputs", {}).get(output["node_id"]) or {}
            before = len(assets)
            for values in fields.values():
                if not isinstance(values, list):
                    continue
                for item in values:
                    if not isinstance(item, dict) or "filename" not in item:
                        continue
                    name, kind = item["filename"], item.get("type")
                    folder = item.get("subfolder", "").replace("\\", "/")
                    expected = (("temp", "") if output.get("temporary") else
                                ("output", "agent_workflows/" + job.get("attempt_id", job["id"])))
                    if (not isinstance(name, str) or not re.fullmatch(r"[^/\\:\x00-\x1f]+", name)
                            or (kind, folder) != expected):
                        raise ConnectionError("missing_output")
                    mime = _MIME.get(name.rpartition(".")[2].lower(), "")
                    if not mime.startswith(output["type"] + "/") or len(assets) >= 64:
                        raise ConnectionError("missing_output")
                    descriptor = {"filename": name, "subfolder": folder, "type": kind}
                    assets.append({"asset_id": descriptor, "mime": mime})
            if len(assets) == before:
                raise ConnectionError("missing_output")
        return {"state": "finished", "assets": assets}

    def asset(self, descriptor):
        return self._request("view", params=descriptor, media=True)
