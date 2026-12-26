"""Chat-scoped generation receipts. Never forward raw worker or provider logs."""
from datetime import datetime
import time

from modules.agent_workflow_diagnostics import memory_issue
from modules import standalone_resource_diagnostics as resource_log


_HINTS = {
    "preset_not_found": ("当前 Studio 预置列表中找不到这个预置。请核对预置名称和任务类型。", "Preset not found in the current Studio catalog. Check its name and task type."),
    "models_missing": ("缺少模型。检查该预置的模型状态，或选择已安装的同类预置。", "Check missing preset models or choose an installed alternative."),
    "model_not_found": ("没有在当前预置的已安装主模型中找到用户指定的文件，未回退到默认模型。请提供完整文件名。", "The requested base model is not installed for this preset. No default fallback was used. Provide the exact filename."),
    "model_ambiguous": ("用户指定的主模型匹配到多个文件，未开始生成。请提供完整文件名。", "The requested base model matched multiple files. Generation did not start. Provide the exact filename."),
    "model_requirements_changed": ("主模型目录或预置要求已变化，请重新查询并预览。", "The base model catalog or preset requirements changed. Query and preview again."),
    "missing_model": ("工作流缺少模型，先核对对应节点的模型选择。", "Check the model selected by the workflow node."),
    "missing_node": ("当前后端没有所需节点，先核对工作流与后端。", "Check the workflow against the connected backend's nodes."),
    "needs_media": ("缺少输入素材，请检查类型、数量和顺序。", "Check input types, counts and order."),
    "needs_mask": ("该操作需要蒙版，请补充蒙版。", "This operation requires a mask."),
    "needs_interaction": ("该预置还需要交互操作，请先在 Studio 完成。", "Complete the required interaction in Studio."),
    "needs_parameters": ("预置缺少必填参数，请检查参数要求。", "Check the required preset parameters."),
    "backend_disabled": ("当前生成后端未启用，请检查服务状态。", "Check the disabled generation backend."),
    "storage_full": ("素材空间不足，请检查当前账户的可用空间。", "Check available asset storage."),
    "storage_check_incomplete": ("素材空间检查尚未完成，请稍后重新预览。", "Wait for the storage check and preview again."),
    "gpu_memory": ("后端报告显存不足。可降低分辨率或批量，检查其他 GPU 任务后再试。", "GPU memory exhausted. Check competing tasks or reduce resolution or batch size."),
    "memory": ("后端报告内存分配失败。请检查可用内存和任务规模。", "Memory allocation failed. Check available memory and task size."),
    "cancelled": ("后端已报告取消。", "The backend reported cancellation."),
    "submission_uncertain": ("提交结果不确定。先核实原任务，不要重复提交。", "Submission uncertain. Verify the original run; do not resubmit."),
    "studio_connection_failed": ("Studio 连接中断，请检查原服务连接。", "Check the original Studio connection."),
    "comfy_connection_failed": ("独立 ComfyD 连接中断，请检查原服务连接。", "Check the original standalone ComfyD connection."),
    "comfy_memory_release_failed": ("生成已完成，但独立 ComfyD 未能确认卸载显存；请检查后端状态。", "Generation finished, but standalone ComfyD could not confirm GPU memory release. Check the backend status."),
    "preview_changed": ("预览条件已变化，请重新核对方案。", "Preview changed. Review the plan again."),
    "image_api_auth": ("生图服务拒绝授权，请在原配置中核对凭据。", "Check authorization in the original image API settings."),
    "image_api_rejected": ("生图服务拒绝请求，请核对模型、尺寸和参考图。", "Check the image provider's model, size and reference requirements."),
    "image_api_output": ("服务没有返回可用图片，先核对原请求的处理结果。", "No usable image returned. Check the original request before retrying."),
    "missing_output": ("未收到全部预期结果，先核对已返回的素材。", "Check partial results before retrying."),
    "invalid_parameter": ("参数不受支持或超出范围，请核对当前预置。", "Check the selected preset's supported fields and ranges."),
    "invalid_resolution": ("尺寸超出预置范围或同时指定了多个 MP 值。视频按单帧像素计算。", "Check the preset's MP range and supply one value, per frame for video."),
    "skill_changed": ("提示词技能已变更或不可用，请刷新后重新预览。", "The prompt guide changed or is unavailable. Refresh and preview again."),
    "task_not_ready": ("预览未通过，请核对模型、参数和输入素材。", "Check the preset models, parameters and inputs."),
    "generation_failed": ("生成失败，当前回执没有提供更具体的原因。", "Generation failed without a more specific diagnostic."),
    "incomplete": ("模型未正常结束输出，未能确认具体原因。", "The model did not finish normally. The cause is unknown."),
    "output_limit": ("模型输出达到上限，未使用截断的内容。建议缩短单次任务或分段规划。", "Output limit reached. The partial response was discarded. Shorten the task or plan it in sections."),
    "prompt_too_long": ("生成提示词超过 16000 字符，请缩短单次任务或分段规划。", "The prompt exceeds 16,000 characters. Shorten the task or plan it in sections."),
    "empty_response": ("模型没有返回正文，请检查模型和响应格式。", "The model returned no text. Check the model and response format."),
    "reasoning_only": ("模型只返回了思考内容，没有正文。", "The model returned reasoning without an answer."),
    "missing_finish": ("模型没有返回结束标记，未使用可能不完整的内容。", "No finish reason was received. The response was not used."),
    "content_filter": ("模型服务报告内容被过滤。", "The model service reported a content filter."),
    "invalid_tool_calls": ("模型返回了工具调用，未能得到所需的正文。", "The model returned a tool call instead of the requested text."),
    "context_too_short": ("输入内容和预置指引占用过多上下文，请缩短输入或增加上下文。", "The input and preset guidance leave too little room. Shorten the input or increase context."),
}
_STAGES = {
    "proposed": "待许可", "planning": "准备方案", "choosing": "待选择", "ready": "已预览",
    "confirmed": "已确认", "submitting": "提交中", "waiting": "等待结果", "review": "复核",
    "assessing": "评估", "repairing": "修订工作流", "done": "完成", "stopped": "停止跟踪",
    "paused": "暂停", "failed": "失败", "uncertain": "提交未确认",
}
_RUN = {"submitted": "已提交", "queued": "排队", "pending": "排队", "running": "运行中",
        "processing": "处理中", "preparing": "准备中", "starting": "启动中",
        "canceling": "取消中", "cancelling": "取消中", "skipping": "跳过中"}
_RESOURCE = {
    "scheduling": ("正在协调显存资源", "Coordinating GPU resources"),
    "waiting_gpu": ("正在等待显存调度", "Waiting for GPU scheduling"),
    "reclaiming_vram": ("正在取回显存", "Retrieving GPU memory"),
    "gpu_reserved": ("显存已协调，准备执行", "GPU memory reserved; preparing to run"),
    "submitting": ("显存交接完成，正在提交任务", "Submitting after GPU handoff"),
    "backend_running": ("显存任务执行中", "GPU task running"),
    "returning_vram": ("正在归还显存", "Returning GPU memory"),
    "releasing_vram": ("正在请求 ComfyD 卸载显存", "Requesting ComfyD GPU unload"),
    "release_failed": ("ComfyD 未能确认卸载显存", "ComfyD could not confirm GPU unload"),
    "vram_released": ("ComfyD 已收到卸载显存请求", "ComfyD accepted the GPU unload request"),
}


def preview_code(preview):
    status = (preview.get("plan") or {}).get("status")
    if status in {"models_missing", "needs_media", "needs_mask", "needs_interaction", "needs_parameters",
                  "backend_disabled", "storage_full", "storage_check_incomplete", "needs_prompt"}:
        return status
    if preview.get("requires_upload") or preview.get("unbound_inputs"):
        return "needs_media"
    return "task_not_ready"


def failure_kind(result):
    if result.get("state") in ("cancelled", "canceled") or result.get("failure_kind") == "cancelled":
        return "cancelled"
    if result.get("failure_kind") in ("gpu_memory", "memory"):
        return result["failure_kind"]
    error = result.get("error")
    if isinstance(error, dict):
        details = error.get("details")
        nodes = details.get("nodes") if isinstance(details, dict) else None
        if isinstance(nodes, list):
            for node in reversed(nodes[-16:]):
                kind = memory_issue(node)
                if kind:
                    return kind
        error = error.get("message")
    for text in (error, result.get("message")):
        if isinstance(text, str) and (kind := memory_issue({"exception_message": text})):
            return kind
    return "generation_failed"


def record(job):
    """Coalesce progress ticks, but retain transitions and reconnection attempts."""
    state = job["state"]
    entry = {"stage": state}
    if state == "waiting" and job.get("run_state") in _RUN:
        entry["run"] = job["run_state"]
    if state == "waiting" and job.get("retries"):
        entry["retries"] = job["retries"]
    if job.get("resource_phase") in _RESOURCE:
        entry["resource_phase"] = job["resource_phase"]
    if job.get("inference"):
        entry.update(job["inference"])
    code = (job.get("failure_kind") or job.get("error") or job.get("assessment_error")
            or job.get("resource_release_error"))
    if state == "uncertain":
        code = "submission_uncertain"
    if code:
        entry["code"] = code if code in _HINTS or code in {
            "needs_prompt", "repair_limit", "invalid_workflow", "no_compatible_preset", "incompatible_preset",
            "parameter_profile_changed", "parameter_profile_missing", "lora_unavailable", "provider_error",
            "context_too_short", "provider_auth", "inference_failed", "interrupted", "wait_timeout",
            "insufficient_scope", "pairing_required", "identity_context_changed", "image_api_changed",
            "asset_unavailable", "reference_expired", "comfy_changed", "invalid_assessment",
        } else "unknown_error"
    events = job.get("generation_events", [])
    if events and events[-1] == dict(entry, at=events[-1]["at"]):
        return
    job["generation_events"] = [*events[-23:], dict(entry, at=int(time.time()))]


def log(owner, job, lang):
    from modules import standalone_workflows as workflows
    data = dict(backend=owner.backend, task=job["task"], state=job["state"], results=len(job.get("assets", [])),
                events=job.get("generation_events", [])[-12:])
    if job.get("resource_phase") in _RESOURCE:
        data["resource_phase"] = job["resource_phase"]
    if job.get("percent") is not None:
        data["percent"] = round(100 * job["percent"], 1)
    if data["events"]:
        code = data["events"][-1].get("code")
        if code == "unknown_error" and job.get("error") in _HINTS:
            code = job["error"]
            data["events"][-1] = dict(data["events"][-1], code=code)
        if code in _HINTS:
            data["diagnosis"] = _HINTS[code][0 if lang == "cn" else 1]
    elif job.get("error") in _HINTS:
        data["diagnosis"] = _HINTS[job["error"]][0 if lang == "cn" else 1]
    problem = job.get("problem") or {}
    issues = workflows.safe_issues(problem.get("issues", []), workflows.PREVIEW_CODES | workflows.RUNTIME_CODES)
    if issues:
        data["issues"] = [{"code": row["code"], "node_id": row["node_id"]} for row in issues]
        data["can_repair"] = bool(job.get("can_repair"))
    if job.get("repair_count"):
        data["repairs"] = job["repair_count"]
    if job.get("run_id") and job["state"] in ("paused", "waiting", "stopped"):
        data["has_run"] = True
    return data


def query(owner, saved, chat, *, queue=False, resources=False):
    """Use the selected card, not a run ID supplied by the model."""
    with owner.lock:
        job = owner.items.get(saved["id"])
        if (not job or job["chat"] != chat or not owner.binding or job.get("cast") or job.get("sample")
                or job["binding"] != owner.binding or job["binding"] != saved["binding"]):
            return {"ok": False, "code": "job_changed"}
        data = log(owner, job, owner.lang)
        if resources:
            data["host_phases"] = owner.resource_report(job)
            data["resource_notes"] = resource_log.describe(data, owner.lang)
            plan, card = job.get("plan") or {}, job.get("card_fields") or {}
            # Keep request scale alongside the observations without sending the graph or prompt.
            scale = {}
            for fields in (card.get("profile_output"), plan.get("parameters"), plan.get("output"),
                           card.get("parameters"), card.get("resolution")):
                if isinstance(fields, dict):
                    scale.update({k: v for k, v in fields.items() if k in (
                        "width", "height", "count", "steps", "overwrite_step", "scene_video_duration", "scene_video_fps")
                                  and type(v) in (int, float) and 0 < v < 10**7})
            if scale:
                data["planned_settings"] = scale
        studio, run = owner.studio, job.get("run_id")
        if not (queue and owner.backend == "studio" and studio and run and job["state"] == "waiting"):
            return data
    # Only publish a matching position. Other jobs and node-wide counts are private.
    data["queue_position"] = None
    try:
        if owner.connect(studio) != saved["binding"]:
            return {"ok": False, "code": "identity_context_changed"}
        studio.creative_reads()
        if "simpai.queue.get" in studio.operations:
            page = studio.tool("simpai.queue.get", scope="user", limit=100)
            for row in page.get("items", []):
                if row.get("run_id") == run and type(row.get("queue_position")) is int:
                    data["queue_position"] = row["queue_position"]
                    break
    except (RuntimeError, OSError, ValueError, TypeError, AttributeError):
        data["queue_position"] = None
    with owner.lock:
        if (owner.studio is not studio or owner.binding != saved["binding"] or owner.items.get(saved["id"]) is not job
                or job.get("run_id") != run or job["state"] != "waiting"):
            return {"ok": False, "code": "job_changed"}
    return data


def describe(data, lang):
    cn = lang == "cn"
    lines = []
    for event in data["events"]:
        stage = event.get("run", event["stage"])
        label = _RUN.get(stage, _STAGES.get(stage, stage)) if cn else stage
        stamp = datetime.fromtimestamp(event["at"]).strftime("%H:%M:%S")
        details = [stamp, label, event.get("code")]
        if event.get("finish_reason"):
            details.append("finish_reason=" + event["finish_reason"])
        if event.get("max_tokens"):
            details.append(f"max_tokens={event['max_tokens']}")
        if "output_chars" in event:
            details.append(f"{event['output_chars']} 字符" if cn else f"{event['output_chars']} characters")
        lines.append(" · ".join(filter(None, details)))
    for row in data.get("issues", []):
        lines.append(f"#{row['node_id']} · {row['code']}")
    if data.get("resource_phase") in _RESOURCE:
        lines.append(_RESOURCE[data["resource_phase"]][0 if cn else 1])
    if data.get("queue_position") is not None:
        lines.append(("队列位置：" if cn else "Queue position: ") + str(data["queue_position"]))
    if data.get("diagnosis"):
        lines.append(data["diagnosis"])
    if data.get("can_repair"):
        lines.append("可在原任务卡修订工作流并重新预览。" if cn else "Repair and preview the workflow on its original card.")
    if data.get("has_run"):
        lines.append("已有运行记录，请核对原任务，勿重复提交。" if cn else "Check the existing run; do not resubmit.")
    lines.extend(data.get("resource_notes", []))
    return "\n\n".join(lines)
