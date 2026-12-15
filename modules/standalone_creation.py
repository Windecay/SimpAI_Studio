"""Route explicit chat commands to the same reviewed drafts as the creation panel."""
import re

from modules import standalone_media as media, vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError
from modules.standalone_conversations import system_prompt


_START = re.compile(
    r"^(?:请|帮我|请帮我|现在|直接|就按这个|按上面(?:的提示词)?)?\s*(?:开始|确认|继续|立即|现在|直接)?"
    r"(?:生图|出图|画图|生视频|生成(?:图片|图像|视频|短片))[\s。！!]*$|"
    r"^start generating (?:the )?(?:image|video)[.!]*$", re.I)
_CREATE = re.compile(
    r"^(?:(?:请|帮我|给我|麻烦|现在|直接|开始|我想|我要|再|用\s*Studio)\s*)*"
    r"(?:生图|出图|生视频|文生图|文生视频|图生视频|画(?:一|个|张|幅|出)|绘制|"
    r"(?:生成|制作|创作|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)?(?:图片|图像|视频|影片|短片|照片|插画|海报|图[：:，,\s])|"
    r"(?:生成|制作|创作|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)[^。？！\n]{0,60}(?:图像|图|视频|短片|影片|照片|插画|海报)|"
    r"(?:please\s+)?(?:draw\b|(?:generate|create|make|render)\s+.{0,48}?\b(?:image|picture|photo|illustration|artwork|video|movie|clip)\b))",
    re.I)
_DISCUSS = re.compile(
    r"[?？]|(?:怎么|如何|为什么|能不能|是否|教程|脚本|代码|报错|失败|提示词|工作流|不生成|不生图|"
    r"不要|暂时不|别生成|先不|只写|只要文字|只需文字|只列|有哪些|有什么|啥意思|可以吗|支持吗|"
    r"图表|流程图|架构图|示意图|设计图纸|文件夹|文件名|程序|接口|预设|预置|LoRA|Comfy|API|模型|参数|"
    r"\b(?:prompt|workflow|code|script|example|explain|list|how|instead|don't)\b)", re.I)
_VIDEO = re.compile(r"视频|影片|短片|\b(?:video|movie|clip)\b", re.I)


def command(text):
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if not text or _DISCUSS.search(text) or planner._creative_recovery_is_text_only(text):
        return ""
    if _START.fullmatch(text) or _CREATE.match(text):
        return "video" if _VIDEO.search(text) else "image"
    return ""


def _previous(messages):
    for row in reversed(messages[:-1]):
        if row["role"] != "user":
            continue
        text = row["content"]
        if not isinstance(text, str):
            return ""
        text = text.partition("\n\nClarifications during this turn (context only, not permission):")[0].strip()
        if not _START.fullmatch(text):
            return text
    return ""


def request_text(messages, text):
    return _previous(messages) if _START.fullmatch(text.strip()) else text


def _existing(jobs, chat, kind, brief):
    for owner in (jobs, jobs.peer, jobs.cloud):
        if not owner:
            continue
        with owner.lock:
            for job in reversed(list(owner.items.values())):
                if (job["chat"] != chat or job.get("sample") or job.get("cast")
                        or job["state"] in ("stopped", "failed")):
                    continue
                if brief and job["instruction"] != brief:
                    continue
                category = (command(job["instruction"]) if job["task"] == "workflow"
                            else planner._generation_task_output_type(job["task"]))
                if category == kind:
                    return job["id"]
    return None


def draft(jobs, body, text, kind, cancelled):
    """Never use a model's claim of progress as an instruction or confirmation."""
    chat = body["chat"]
    history = body["messages"]
    sources = body.get("sources", [])
    if _START.fullmatch(text.strip()):
        brief = _previous(history)
        existing = _existing(jobs, chat, kind, brief)
        if existing:
            return {"existing": existing}
        if command(brief) != kind:
            raise ConnectionError("creation_brief_required")
        text = brief
    owner = jobs if jobs.studio or re.search("Studio", text, re.I) else jobs.peer
    if not owner or not owner.studio:
        raise ConnectionError("creation_video_offline" if kind == "video" else "creation_image_offline")
    studio = owner.studio
    binding = owner.connect(studio)
    if cancelled():
        raise ConnectionError("cancelled")
    request = dict(action="plan", chat=chat, source_turn=body["request_id"], instruction=text,
                   control_vector=body.get("control_vector", ""),
                   system_prompt=system_prompt(body, owner.agent.instruction), followup="", sources=sources)
    if owner.direct:
        request.update(task="workflow", preset="Agent.json", author=True, json_text="", requested_output=kind)
    else:
        if studio.scopes is not None and "runs.submit" not in studio.scopes:
            raise ConnectionError("insufficient_scope")
        if not {"simpai.routes.preview", "simpai.presets.get", "simpai.prompts.validate"} <= studio.creative_reads():
            raise ConnectionError("studio_tool_missing")
        refs = media.select(jobs, chat, text, sources)
        task = media.task_for(text, "text_to_video" if kind == "video" else "text_to_image", len(refs))
        previous = [dict(role=m["role"], content=m["content"]) for m in history[:-1]
                    if m["role"] in ("user", "assistant") and isinstance(m["content"], str)]
        previous = previous[-24:]
        while previous and sum(len(m["content"]) for m in previous) > 64000:
            previous.pop(0)
        request.update(task=task, preset="", sources=refs, history=previous)
    if cancelled():
        raise ConnectionError("cancelled")
    return owner.action(request, expected_studio=studio, expected_binding=binding)


def blocked(code, lang):
    messages = {
        "creation_image_offline": (
            "尚未提交图片任务。聊天模型已连接，但未连接 Studio 或独立 ComfyD。请在启动器中启动 Studio 或工作流，连接后发送“开始生图”。也可以在「创作」里单独配置生图 API。",
            "No image job was submitted. Start Studio or ComfyD in the launcher and send “start generating the image” again. For a separate image API, open Create."),
        "creation_video_offline": (
            "尚未提交视频任务。请在启动器中启动 Studio 或独立 ComfyD，连接后发送“开始生成视频”。直连生图 API 不支持视频。",
            "No video job was submitted. Start Studio or ComfyD in the launcher and retry. The direct image API cannot generate video."),
        "creation_brief_required": (
            "还没有可接续的创作需求。请描述要生成的画面，或在「创作」里选择已有工作流。",
            "There is no matching request to resume. Describe the scene or choose a workflow in Create."),
        "creation_read_only": (
            "当前会话为只读，未创建生成任务。请先在输入框下方更改权限。",
            "This chat is read-only. Change permissions below the composer to create a draft."),
        "pairing_required": (
            "尚未提交任务。请在「创作」中点击「与 Studio 配对」，用自己的 Studio 账户授权后再试。",
            "Nothing was submitted. Open Create and pair with your Studio account, then retry."),
        "comfy_connection_failed": (
            "未连接到独立 ComfyD，尚未提交任务。请检查启动器 Agent 页的独立 ComfyD 地址和工作流运行状态。",
            "No job was submitted. Check the standalone ComfyD address and workflow status in the launcher."),
        "studio_tool_missing": (
            "当前 Studio 没有提供完整的创作工具，尚未提交任务。请更新 Studio 并重启服务。",
            "Studio did not provide the required creation tools. Update and restart Studio. No job was submitted."),
        "choose_image": ("请先选择要使用的参考图，尚未提交生成任务。",
                         "Choose the reference image first. Nothing was submitted."),
    }
    if code in ("insufficient_scope", "identity_context_changed", "authorization_expired", "authorization_revoked"):
        code = "pairing_required"
    if code == "comfy_incompatible":
        code = "comfy_connection_failed"
    default = ("创作服务连接或预览失败，未确认提交。请在「创作」中检查连接和素材，再查看任务卡。",
               "The creation service could not prepare the request. Check the connection, inputs and task cards in Create.")
    return messages.get(code, default)[0 if lang == "cn" else 1]
