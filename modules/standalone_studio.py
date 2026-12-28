"""Private Studio connection for the launcher's Agent. No secrets in model messages."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlencode

from modules.agent_mcp_client import ConnectionError, CredentialStore, StudioConnection
from modules import agent_lora_intent, standalone_diagnostics as diagnostics, vlm_creative_planner as planner
from modules.lora_stack import TAG_PATTERN
from modules.prompt_targets import image_prompting_excerpt


# Studio also has read-only tools that run GPU inference, enumerate private
# assets or expose host information. Those are not part of creative planning.
CREATIVE_READS = frozenset({
    "simpai.presets.list", "simpai.presets.get", "simpai.models.list", "simpai.models.status",
    "simpai.parameter_profiles.list", "simpai.parameter_profiles.get", "simpai.prompts.guidance",
    "simpai.prompts.validate", "simpai.prompts.tags", "simpai.skills.read",
    "simpai.help.search", "simpai.help.read",
})
PLAN_READS = frozenset({"simpai.routes.preview", "simpai.presets.get", "simpai.prompts.validate"})


def _explicit_settings(plan):
    """Only unambiguous numeric controls override a preset or saved profile."""
    from modules.constants import MAX_SEED

    text = plan["instruction"]
    fields = {"seed": r"种子(?:值)?|(?<![a-z])seed", "overwrite_step": r"(?:采样)?步数|(?<![a-z])steps?",
              "guidance_scale": r"引导系数|引导强度|提示词相关性|(?<![a-z])cfg(?:[ _]scale)?|guidance_scale"}
    for name, label in fields.items():
        matches = re.findall(rf"(?:{label})\s*(?:设置为|设为|改为|为|[:：=])?\s*(-?\d+(?:\.\d+)?)(?![\d.])",
                             text, re.I)
        if not matches:
            continue
        if len(set(matches)) != 1 or len(matches[0]) > 24:
            raise ConnectionError("invalid_parameter")
        if name == "seed":
            if "." in matches[0] or not -1 <= int(matches[0]) <= MAX_SEED:
                raise ConnectionError("invalid_parameter")
            plan.setdefault("output", {})["seed"] = int(matches[0])
        else:
            value = float(matches[0])
            if name == "overwrite_step" and (not value.is_integer() or value < 1):
                raise ConnectionError("invalid_parameter")
            plan.setdefault("parameters", {})[name] = int(value) if value.is_integer() else value


def model_data(value):
    """Keep transport details, identity and local paths out of provider messages."""
    if isinstance(value, list):
        return [model_data(item) for item in value]
    if isinstance(value, dict):
        return {key: model_data(item) for key, item in value.items()
                if not key.endswith("_url") and key not in {
                    "url", "path", "user_id", "identity_binding", "storage", "did", "selection", "download"}}
    return value


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


_BASE_MODEL_FILE = re.compile(
    r"(?<![\w])([A-Za-z0-9][A-Za-z0-9_./()+\- ]{1,220}\.(?:safetensors|ckpt|pt|bin|gguf))",
    re.I,
)
_BASE_MODEL_CUE = re.compile(
    r"(?:使用|用|选用|改用|换成|切换到|指定(?:的)?主模型(?:为|是)?|主模型(?:为|是)?|底模(?:为|是)?)"
    r"\s*[\"'“‘「【]?([A-Za-z0-9][A-Za-z0-9_./()+\- ]{2,180}?)"
    r"(?:\s*模型)?\s*(?:生成|生图|出图|画|制作)",
    re.I,
)


def requested_base_model(instruction):
    """Extract only an explicit model filename, never a model claim from prose."""
    if not isinstance(instruction, str):
        return ""
    matches = [match.group(1).strip(" \t\r\n\"'“”‘’「」【】") for match in _BASE_MODEL_FILE.finditer(instruction)]
    matches = list(dict.fromkeys(item for item in matches if item))
    if len(matches) == 1:
        return matches[0]
    if matches:
        return ""
    for match in _BASE_MODEL_CUE.finditer(instruction):
        candidate = match.group(1).strip(" \t\r\n\"'“”‘’「」【】")
        # A bare preset/family word after “用” is handled by route selection.
        # Keep extensionless model support for names with a stable filename-like
        # marker, or when the user explicitly says “模型”. This prevents
        # phrases such as “用 MOSS 画图” from becoming a false base-model
        # lookup while still accepting “使用 MOSS_BASE_v1 模型生成”.
        if "模型" in match.group(0) or re.search(r"[_0-9.]", candidate):
            return candidate
    return ""


class Studio:
    def __init__(self, base):
        self.base = base
        # Pairing belongs to the Windows account, not to a removable project.
        private = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SimpAI" / "Agent" / "connections"
        self.client = StudioConnection(base, store=CredentialStore(base, private))
        self.client.http.trust_env = False
        self.lock = threading.RLock()
        self.index = None
        self.calls = {}
        self.reads = None
        self.operations = frozenset()
        self.can_generate = None
        self.scopes = None
        self.authorization = None
        self.pairing = None
        self.queue_url = ""
        self.instance_id = ""

    def connect(self, *, refresh=False):
        with self.lock:
            authenticated = self.client.authenticate()
            if isinstance(authenticated, tuple):
                session = authenticated[1]
                self.scopes = session.get("authorization", {}).get("scopes")
                self.authorization = session.get("authorization", {}).get("id")
                self.can_generate = session.get("permissions", {}).get("can_generate")
            if refresh or not self.index:
                caps = self.client.call("GET", "api/v1/capabilities")
                if caps.get("service") != "SimpAI Studio" or not caps.get("tool_index_url"):
                    raise ConnectionError("incompatible_studio")
                self.index = caps["tool_index_url"]
                self.queue_url = caps.get("queue_url") or ""
                self.reads = None
                self.operations = frozenset()
                self.calls.clear()
            if self.queue_url:
                # The queue instance changes when Studio restarts. Keep it
                # separate from the user identity so persisted Agent jobs can
                # explicitly enter the recovery path and poll their original
                # run_id again without submitting a duplicate run.
                try:
                    separator = "&" if "?" in self.queue_url else "?"
                    queue = self.client.call("GET", self.queue_url + separator + "scope=user&limit=1")
                    instance = queue.get("instance_id")
                    self.instance_id = instance if isinstance(instance, str) else ""
                except (ConnectionError, KeyError, TypeError):
                    self.instance_id = ""
            return fingerprint(self.client.identity)

    def require_upload(self):
        if self.scopes is not None and "assets.write" not in self.scopes:
            raise ConnectionError("insufficient_scope")

    def pair(self, *, roleplay=False, visual=False, lang=""):
        with self.lock:
            if self.pairing is not None and not self.pairing.get("error"):
                return
            self.pairing = {}
            scopes = ["read", "roleplay.read"] if roleplay else ["read", "assets.write", "runs.submit", "runs.cancel"]
            if visual:
                scopes = ["read", "characters.read", "characters.create", "runs.submit", "runs.cancel"]
            # One connection, one Studio identity. Keep previously approved app
            # features on the new consent screen without widening old grants.
            scopes.extend(s for s in (self.scopes or []) if s not in scopes and s in
                          ("roleplay.read", "characters.read", "characters.create", "assets.write", "runs.submit", "runs.cancel"))

        def run():
            def display(url, code):
                self.pairing = {"url": url, "code": code}
            try:
                session = self.client.pair(display, scopes=scopes, client_name="SimpAI Agent", lang=lang,
                                           expected_did=(self.client.identity or {}).get("did") or "")
                with self.lock:
                    self.scopes = session["authorization"]["scopes"]
                    self.reads = self.index = None
                    self.calls.clear()
            except Exception:
                self.pairing = {"error": "pairing_failed"}
            else:
                self.pairing = None

        threading.Thread(target=run, name="studio-pairing", daemon=True).start()

    def creative_reads(self):
        with self.lock:
            if self.reads is None:
                if not self.index:
                    self.connect()
                names, operations = set(), set()
                url = self.index + "?limit=100"
                for _ in range(4):
                    page = self.client.call("GET", url)
                    operations.update(row["name"] for row in page["tools"])
                    names.update(row["name"] for row in page["tools"] if row.get("read_only") is True)
                    url = page.get("next_url")
                    if not url:
                        break
                self.reads = (CREATIVE_READS | {"simpai.routes.preview"}).intersection(names)
                self.operations = frozenset(operations)
            return self.reads

    def read_tool(self, name, args, context):
        try:
            if name not in self.creative_reads():
                raise ConnectionError("studio_tool_missing")
            return model_data(self.tool(name, **args))
        except ConnectionError as exc:
            return {"ok": False, "code": exc.code}
        except Exception:
            return {"ok": False, "code": "studio_connection_failed"}

    def tool(self, name, /, **args):
        with self.lock:
            if not self.index:
                self.connect()
            if name not in self.calls:
                index = self.client.call("GET", self.index + "?" + urlencode({"query": name}))
                row = next((item for item in index["tools"] if item["name"] == name), None)
                if not row:
                    raise ConnectionError("studio_tool_missing")
                detail = self.client.call("GET", row["detail_url"])
                if (detail["name"] != name or not detail["input_schema"]
                        or (name in CREATIVE_READS and detail.get("read_only") is False)):
                    raise ConnectionError("studio_tool_missing")
                self.calls[name] = detail["call_url"]
            return self.client.call("POST", self.calls[name], {"name": name, "arguments": args})

    def presets(self, task, *, automatic=False):
        if task not in planner.IMAGE_GENERATION_TASKS | planner.VIDEO_GENERATION_TASKS | {"audio_to_music"}:
            raise ValueError("task")
        result = []
        for offset in range(0, 1000, 100):
            data = self.tool("simpai.presets.list", task=task, limit=100, offset=offset)
            result.extend(item["preset_id"] for item in data["items"]
                          if task in item["tasks"] and item.get("prompt_mode") not in ("none", "preset_fixed")
                          and (not automatic or (item.get("automatic_routing") is not False
                                                and item["preset_id"] != "GeneralAPIImage")))
            if data["total"] <= offset + 100:
                break
        return result

    def named_preset(self, task, instruction, *, correction="", suggested=""):
        """Resolve explicit choices against this user's live catalog, including older Studio servers."""
        names = (correction,) if correction else tuple(planner.preset_directives(instruction))
        if not names and not suggested:
            return ""
        available = {name.casefold(): name for name in self.presets(task, automatic=True)}
        candidates = planner.preset_choices(names, available)
        if not candidates:
            if not correction:
                # A tool argument is only a suggestion. Unknown or task-incompatible IDs must
                # not bypass Studio's route preview. Never silently replace a named choice.
                key = suggested.strip().casefold()
                if key and key in instruction.casefold() and key not in available:
                    raise ConnectionError("incompatible_preset")
                return available.get(key, "")
            family = planner._explicit_preset_family(instruction)
            candidates = planner.PRESET_FAMILY_ALIASES.get(family, ())
        for item in candidates:
            if item.casefold() in available:
                return available[item.casefold()]
        raise ConnectionError("incompatible_preset")

    def resolve_plan(self, job, *, reusable_loras=()):
        """Only the live Studio resolves available routes, models, and private settings."""
        instruction = job["instruction"]
        preset = job.get("requested_preset", job["preset"])
        plan, choose = planner.text_generation_request(instruction, job["task"], preset, job["lang"],
                                                       inputs=job.get("inputs"))
        if job.get("image_count"):
            plan.setdefault("output", {})["count"] = min(4, job["image_count"])
        if job.get("sample"):
            plan["output"] = {"count":1, "width":1536, "height":1024}
        hint = job.get("profile_hint", "")
        selected = job.get("selected_profile")
        needs_profile = choose or hint or job.get("choose_profile") or agent_lora_intent.mentions_saved_profiles(instruction)
        if needs_profile and not selected:
            rows = self.choices("profile", preset)
            if not rows:
                raise ConnectionError("parameter_profile_missing")
            match, _, error = planner.resolve_profile_hint(hint, instruction, rows, preset)
            if choose or job.get("choose_profile") or error or not match:
                return None, {"choice": "profile", "options": rows}
            selected = match
        if selected:
            selection = selected["selection"]
            detail = self.tool("simpai.parameter_profiles.get", preset_id=selection["preset_id"],
                               name=selection["parameter_profile"],
                               expected_fingerprint=selection["expected_parameter_profile_fingerprint"])
            if (detail.get("selection") != selection or (preset and selection["preset_id"] != preset)):
                raise ConnectionError("parameter_profile_changed")
            plan.update(selection)
            if detail.get("scene_theme"):
                plan["theme"] = detail["scene_theme"]
        if not plan.get("preset_id"):
            lookup = plan
            if plan.get("output", {}).get("aspect_ratio") in ("7:4", "4:7"):
                # These planner ratios require pixels; the preset determines their area and step.
                lookup = dict(plan, output={k:v for k,v in plan["output"].items() if k != "aspect_ratio"})
            route = self.tool("simpai.routes.preview", **lookup)
            resolved = route.get("plan") or {}
            if (not route.get("preset_id") or resolved.get("task") != plan["task"]
                    or resolved.get("status") not in ("ready", "needs_prompt")):
                raise ConnectionError(diagnostics.preview_code(route))
            if (route["preset_id"] == "GeneralAPIImage" or route.get("cloud_binding")
                    or resolved.get("task_method") in ("cloud_image_generate", "scene_cloud_image_generate")):
                raise ConnectionError("choose_image_provider")
            plan["preset_id"] = route["preset_id"]
            if resolved.get("theme"):
                plan["theme"] = resolved["theme"]
        explicit_model = str(
            job.get("requested_model")
            or ("" if job.get("ignore_instruction_model") else requested_base_model(instruction))
        ).strip()
        if explicit_model:
            def _model_key(value):
                return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

            # A phrase naming the selected preset, such as “用 MOSS-Turbo
            # 画图”, must remain a preset request. The route has already
            # resolved that name at this point, so it is safe to discard the
            # duplicate model-looking cue.
            if _model_key(explicit_model) == _model_key(plan.get("preset_id")):
                explicit_model = ""
        if explicit_model:
            files = self.tool(
                "simpai.models.list",
                preset_id=plan["preset_id"],
                theme=plan.get("theme", ""),
                kind="base",
                query=explicit_model,
                limit=100,
            )
            target = explicit_model.replace("\\", "/").rsplit("/", 1)[-1].casefold()
            rows = [item for item in files.get("items") or [] if isinstance(item, dict)]
            matches = [item for item in rows
                       if str(item.get("name") or "").replace("\\", "/").rsplit("/", 1)[-1].casefold() == target]
            if len(matches) != 1:
                code = "model_not_found" if not matches else "model_ambiguous"
                raise ConnectionError(code)
            resolved_model = str(matches[0].get("name") or "").strip()
            if not resolved_model:
                raise ConnectionError("model_not_found")
            job["requested_model"] = resolved_model
            plan["base_model"] = resolved_model
        # The route API accepts preset-specific controls only after a preset has been selected.
        if not job.get("cast") and not job.get("sample"):
            _explicit_settings(plan)
        if (not job.get("selected_lora") and not job.get("selected_loras")
                and job.get("reuse_session_loras", True) is not False
                and not job.get("choose_lora") and not agent_lora_intent.requests_lora(instruction)):
            for previous in reusable_loras:
                if (previous.get("preset_id") == plan["preset_id"]
                        and str(previous.get("theme") or "") == str(plan.get("theme") or "")
                        and previous.get("items")):
                    job["selected_loras"] = [dict(item) for item in previous["items"]]
                    job["selected_loras_selected_at"] = previous.get("selected_at")
                    break
        if (not job.get("selected_lora") and not job.get("selected_loras") and
                (job.get("choose_lora") or agent_lora_intent.requests_lora(instruction))):
            rows = self.choices("lora", plan["preset_id"], plan.get("theme", ""))
            if not rows:
                raise ConnectionError("lora_unavailable")
            return None, {"choice": "lora", "options": rows, "preset": plan["preset_id"],
                          "requested_preset": plan["preset_id"]}
        return plan, None

    def choices(self, kind, preset="", theme=""):
        profiles = kind == "profile"
        tool = "simpai.parameter_profiles.list" if profiles else "simpai.models.list"
        extra = {} if profiles else {"kind": "lora", "theme": theme}
        rows = []
        for offset in range(0, 1000, 100):
            page = self.tool(tool, preset_id=preset, offset=offset, limit=100, **extra)
            for item in page["items"]:
                if profiles:
                    selection = item.get("selection") or {}
                    if (set(selection) != {"preset_id", "parameter_profile", "expected_parameter_profile_fingerprint"}
                            or selection["preset_id"] != item["preset_id"] or selection["parameter_profile"] != item["name"]
                            or not re.fullmatch("[a-f0-9]{64}", selection["expected_parameter_profile_fingerprint"])):
                        raise ConnectionError("parameter_profile_changed")
                    rows.append({key: item[key] for key in ("name", "preset_id", "selection")})
                elif item.get("prompt_tag") and item.get("path_exists") is not False:
                    match = TAG_PATTERN.fullmatch(item["prompt_tag"])
                    if match:
                        rows.append({"name": match[1], "preset_id": preset})
            if offset + 100 >= page["total"]:
                return rows
        raise ConnectionError("catalog_limit")

    def prompt_spec(self, plan):
        spec = self.tool("simpai.presets.get", preset_id=plan["preset_id"], lang=plan["lang"], theme=plan.get("theme", ""))
        if (plan["task"] not in spec["tasks"] or spec["preset_id"] != plan["preset_id"]
                or spec.get("prompt_mode") in ("none", "preset_fixed")):
            raise ConnectionError("incompatible_preset")
        if plan.get("parameter_profile"):
            status = self.tool("simpai.models.status", **{k: plan[k] for k in (
                "preset_id", "theme", "lang", "parameter_profile", "expected_parameter_profile_fingerprint") if k in plan})
            if not status.get("ready"):
                raise ConnectionError("models_missing" if status.get("missing_count") else "task_not_ready")
            if status.get("prompt_guidance"):
                spec = dict(spec, prompt_guidance=status["prompt_guidance"])
        return spec

    def guidance(self, plan, budget, *, controls=None):
        spec = self.prompt_spec(plan)
        if controls is not None and not plan.get("parameter_profile"):
            from modules.standalone_iteration import QUALITY_FIELDS
            for name, field in spec.get("parameter_schema", {}).get("properties", {}).items():
                if name in QUALITY_FIELDS and field.get("type") == "number" and not field.get("readOnly"):
                    controls[name] = {k: field[k] for k in ("minimum", "maximum", "multipleOf", "x-step", "default") if k in field}
        guide = spec["prompt_guidance"]
        from modules.standalone_resolution import policy
        from modules.standalone_settings import controls as editable_controls
        material = {k: guide[k] for k in ("format", "prompt_language", "preferred_prompt_language", "workflow", "reference_format") if k in guide}
        material["_resolution"] = policy(plan, spec)
        material["_editable"] = editable_controls(plan, spec)
        target = guide.get("target") or {}
        if target.get("prompt_compiler"):
            material["prompt_compiler"] = target["prompt_compiler"]
            canvas = (spec.get("resolution_defaults") or {}).get("resolution_control") or {}
            if canvas.get("source") == "scene_canvas":
                size = {key: canvas.get("base_" + key) for key in ("width", "height")}
                if all(type(value) is int and value > 0 for value in size.values()):
                    material["default_canvas"] = size
        if "simpai.prompts.tags" in guide.get("tools", []):
            tags = self.tool("simpai.prompts.tags", query=plan["instruction"][:4000], limit=20)
            material["tags"] = [row.get("prompt_tag") for row in tags.get("matches", [])]
        material["skills"] = []
        material["_read_skills"] = []
        for skill in guide.get("skill_ids", []):
            args = {"skill_id": skill, "max_chars": 8000}
            parts = []
            remaining = 48000 if skill == "builtin:image_prompting" else budget
            while args:
                part = self.tool("simpai.skills.read", **args)
                remaining -= len(part["content"])
                if remaining < 0 or not part["content"] or (part.get("id") and part["id"] != skill):
                    raise ConnectionError("context_too_short")
                parts.append(part["content"])
                args = part.get("next_read")
                if args and (args.get("skill_id") != skill or args.get("offset") != sum(map(len, parts))):
                    raise ConnectionError("skill_changed")
            content = "".join(parts)
            if skill == "builtin:image_prompting":
                key = (guide.get("target") or {}).get("key")
                family = {"wan_video_cn": "wan", "video_natural": "wan", "flux_t5_en": "flux",
                          "qwen_natural": "qwen", "natural_zh": "qwen", "natural_en": "general"}.get(key)
                if family:
                    content = image_prompting_excerpt(content, family)
            budget -= len(content)
            if budget < 0:
                raise ConnectionError("context_too_short")
            material["skills"].append(content)
            material["_read_skills"].append(skill)
        return material

    def preview(self, plan):
        if plan.get("mode") == "voice_design":
            from modules.standalone_samples import preview_voice
            return preview_voice(self, plan)
        if "workflow_id" in plan:
            from modules.standalone_workflows import check_issues
            result = self.tool("simpai.workflows.preview", **plan, include_api_prompt=True)
            if not result["ready_to_submit"]:
                check_issues(result["issues"])
                raise ConnectionError("invalid_workflow")
            return {"graph": result["api_prompt"], "outputs": result["outputs"],
                    "preview_fingerprint": result["preview_fingerprint"]}
        for name, weight in TAG_PATTERN.findall(plan["prompt"]):
            if not math.isfinite(float(weight)):
                raise ConnectionError("lora_unavailable")
            files = self.tool("simpai.models.list", preset_id=plan["preset_id"], theme=plan.get("theme", ""),
                              kind="lora", query=name, limit=100)
            if not any(item.get("prompt_tag") == f"<lora:{name}:1>" and item.get("path_exists") is not False
                       for item in files["items"]):
                raise ConnectionError("lora_unavailable")
        # The route preview validates the applied profile. An unqualified validation
        # would reject a prompt using the base preset's (different) encoder rules.
        if not plan.get("parameter_profile"):
            validation = self.tool("simpai.prompts.validate", **{
                k: plan[k] for k in ("preset_id", "instruction", "prompt", "lang", "theme") if k in plan})
            if validation.get("state") == "block":
                raise ConnectionError("needs_prompt")
        preview = self.tool("simpai.routes.preview", **plan)
        if (not preview.get("ready_to_submit") or preview.get("preset_id") != plan["preset_id"]
                or preview.get("requires_upload") or preview.get("unbound_inputs")):
            raise ConnectionError(diagnostics.preview_code(preview))
        if any((preview.get("parameter_values") or {}).get(key) != value
               for key, value in plan.get("parameters", {}).items()):
            raise ConnectionError("preview_changed")
        route = preview.get("plan") or {}
        canvas, output = preview.get("resolution") or {}, plan.get("output") or {}
        if output.get("width") and canvas and any(canvas.get(k) != output.get(k) for k in ("width", "height")):
            raise ConnectionError("preview_changed")
        if (route.get("task", plan["task"]) != plan["task"] or
                route.get("parameter_profile_fingerprint") != plan.get("expected_parameter_profile_fingerprint")):
            raise ConnectionError("preview_changed")
        model_rows = [(row, str(row["name"]).replace("\\", "/").rsplit("/", 1)[-1][:180])
                      for row in (preview.get("models") or {}).get("selected_models", [])
                      if isinstance(row, dict) and row.get("name")]
        names = [name for _, name in model_rows]
        base_model = next((name for row, name in model_rows
                           if str(row.get("category") or row.get("catalog") or row.get("type") or "").casefold()
                           in {"base", "checkpoint", "checkpoints", "diffusion_model", "diffusion_models"}), "")
        return {**{key: preview.get(key) for key in ("preset_id", "prompt", "parameter_values")},
                **({"selected_models": list(dict.fromkeys(names))[:12]} if names else {}),
                **({"base_model": base_model} if base_model else {}),
                **({"resolution": preview["resolution"]} if preview.get("resolution") else {}),
                **({"profile_output":preview["profile_output"]} if preview.get("profile_output") else {}),
                **({"cloud_binding": preview["cloud_binding"]} if preview.get("cloud_binding") else {}),
                "model_fingerprint": (preview.get("models") or {}).get("model_fingerprint"),
                "route": {key: route.get(key) for key in ("task", "theme", "task_method", "parameter_profile_fingerprint",
                                                          "parameter_overrides", "media_bindings")},
                "inputs": plan.get("inputs", []), "media_bindings": preview.get("media_bindings", [])}

    def submit(self, plan, request_id, **options):
        if plan.get("mode") == "voice_design":
            return self.tool("simpai.tts.submit", **plan, request_id=request_id)
        if "workflow_id" in plan:
            return self.tool("simpai.workflows.submit", **plan, request_id=request_id, **options)
        return self.tool("simpai.runs.submit", **plan, request_id=request_id, **options)

    def upload(self, url):
        from modules.standalone_references import EXTENSIONS
        mime = url[5:].partition(";")[0]
        ext = EXTENSIONS.get(mime, "webp")
        return self.tool("simpai.assets.upload", data_url=url, name="reference." + ext)["asset_id"]

    def node_types(self, names):
        return [row for i in range(0, len(names), 32)
                for row in self.tool("simpai.workflows.node_types", class_types=names[i:i + 32])["nodes"]]

    def status(self, job):
        url = job["status_url"]
        if "after_preview_serial" in job:
            url += ("&" if "?" in url else "?") + urlencode({"after_preview_serial": job["after_preview_serial"]})
        with self.lock:
            result = self.client.call("GET", url, timeout_seconds=20)
        if result.get("run_id") != job["run_id"]:
            raise ConnectionError("unexpected_run")
        return result

    def cancel_run(self, run_id):
        if self.scopes is not None and "runs.cancel" not in self.scopes:
            raise ConnectionError("insufficient_scope")
        result = self.tool("simpai.runs.cancel", run_id=run_id)
        if result.get("run_id") != run_id:
            raise ConnectionError("unexpected_run")
        return result

    def asset(self, asset_id, *, original=False):
        with self.lock:
            if original:
                return self.client.asset(asset_id, max_bytes=256 * 1024 * 1024)
            return self.client.asset(asset_id)
