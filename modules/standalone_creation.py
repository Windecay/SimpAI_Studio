"""Route explicit chat commands to the same reviewed drafts as the creation panel."""
import re

from modules import standalone_media as media, vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError
from modules.standalone_conversations import system_prompt
from modules.standalone_studio import PLAN_READS


_PREFIX = r"(?:(?:请|帮我|给我|麻烦|现在|直接|开始|我想|我要|立即|继续|就|确认|再|重新)\s*)*"
_STUDIO = r"(?:(?:调用|使用|用|通过|让)?\s*(?:SimpAI\s*)?Studio\s*[，,：:]?\s*)?"
_REFERENCE = r"(?:刚才|之前|上面|上述|前面|上次|上一个|这个|那个)(?:我|你)?(?:说过|说|写|给出|提供|描述|提到|生成)?的?(?:提示词|描述|要求|需求|方案)?"
_START = re.compile(
    _PREFIX + _STUDIO + _PREFIX + rf"(?:(?:按照|按|根据|用){_REFERENCE}\s*[，,]?\s*)?"
    rf"(?:生图|出图|画图|生视频|生成(?:{_REFERENCE}的?)?(?:图片|图像|照片|视频|短片|图)|生成一次)"
    r"(?:一次|一遍)?[\s。！!]*|start generating (?:the )?(?:image|video)[.!]*|"
    r"(?:please )?(?:re)?generate (?:the |that |this )?(?:image|video) again[.!]*", re.I)
_REPEAT = re.compile(r"再|重新|又|一遍|一次|again", re.I)
_CONFIRM = re.compile(r"(?:确认(?:生成|生图|执行)?|确定生成|confirm(?: generation)?)[。.!！\s]*", re.I)
_STATUS = re.compile(
    r"(?:请问|请|帮我|查看|查询|看看|查一下|现在|目前|刚才的|上次的|Studio|图片|图像|视频|生图|生成任务|任务|那张图|图|\s)*"
    r"(?:(?:是否|有没有|已经|还在|正在|还没|已)*生成(?:完(?:成)?|好|成功|出来|结束)?(?:了|了吗|了没|没有|没|吗|嘛|么|了没有)?|"
    r"(?:生成|出图)?(?:进度|状态)(?:如何|怎样|怎么样|是多少|到哪了)?|生成到哪了|出图了吗|出来了吗|生成了几张|生成了多少张)"
    r"[\s?？。!！]*|(?:is (?:the |my )?(?:image|video) (?:ready|done)|(?:image|generation|video) (?:progress|status))[?!. ]*", re.I)
_CREATE = re.compile(
    r"^" + _PREFIX + _STUDIO + _PREFIX +
    r"(?:(?:使用|用|选用|通过|调用|按照|按|根据)[^。？！?\n]{1,60}?[，,：:\s]*)?"
    r"(?:生图|出图|生视频|文生图|文生视频|图生视频|画(?:一|个|张|幅|出|[两二三四五六七八九十\d]+张)|绘制|"
    r"(?:生成|制作|创作|做|画)\s*(?:\d+|[一两二三四五六七八九十]+)\s*[张幅]|"
    r"(?:生成|制作|创作|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)?(?:图片|图像|视频|影片|短片|照片|插画|海报|图[：:，,\s])|"
    r"(?:生成|制作|创作|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)[^。？！\n]{0,60}(?:图像|图|视频|短片|影片|照片|插画|海报)|"
    r"(?:please\s+)?(?:draw\b|(?:generate|create|make|render)\s+.{0,48}?\b(?:image|picture|photo|illustration|artwork|video|movie|clip)s?\b))",
    re.I)
_DISCUSS = re.compile(
    r"[?？]|(?:怎么|如何|为什么|能不能|是否|教程|脚本|代码|报错|失败|工作流|不生成|不生图|"
    r"暂时不|别生成|先不|只写|只要文字|只需文字|只列|有哪些|什么|啥意思|可以吗|支持吗|"
    r"(?:不要|别|禁止|无需|不必|不想).{0,8}(?:生成|执行|画图|生图|出图)|"
    r"图表|流程图|架构图|示意图|统计图|设计图纸|文件夹|文件名|程序|接口|Comfy|API|Python|本机直连|直连生图|"
    r"的(?:提示词|参数|步骤|方法|教程|说明)(?:[。！!，,\s]|$)|"
    r"(?:生图|出图|画图|图像|图片|视频|照片|插画|海报|风景图)(?:用的|的|所需的)?(?:提示词|预置|参数|模型|方法|步骤|需要|要多久|要多少)|"
    r"(?:写|优化|改写|整理|翻译|扩写|设计|推荐|生成)(?:一个|一段)?(?:生图|绘图)?提示词|"
    r"\b(?:workflow|code|script|example|explain|list|how|instead|don't)\b|\b(?:image|video|photo)s? prompts?\b)", re.I)
_VIDEO = re.compile(r"视频|影片|短片|\b(?:video|movie|clip)\b", re.I)
_COUNT = re.compile(
    r"(?:生成|制作|创作|绘制|画|输出|生图|出图|共|数量[：:为]?|[，,。；;：:\n]|^|(?:generate|create|render)\b)\s*"
    r"(\d+|[一两二三四五六七八九十百千万]+)\s*(?:张|幅|images?\b|pictures?\b|photos?\b)"
    r"(?!参考|输入|上传|素材)", re.I)


def image_count(instruction):
    match = _COUNT.search(instruction)
    if match:
        value = planner._creative_semantic_number(match[1])
        if not value or value > 24:
            raise ConnectionError("batch_limit_exceeded")
        return int(value)


def command(text):
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if not text or _DISCUSS.search(text) or planner._creative_recovery_is_text_only(text):
        return ""
    if _START.fullmatch(text) or _CREATE.match(text):
        return "video" if _VIDEO.search(text) else "image"
    return ""


def studio_question(text, *, in_context=False):
    """Only capability/connection questions, never a request to generate or list specific assets."""
    if len(text) > 160:
        return False
    query = re.sub(r"[\s，,。？！!?:：.]+", "", text.casefold()).replace("simpaistudio", "studio")
    if "studio" not in query and not in_context:
        return False
    query = re.sub(r"^(?:请问|帮我看看|请检查一下)?(?:我|在)?(?:已经|刚刚|刚|现在|已)?"
                   r"(?:(?:打开|启动|开启|连接)(?:了)?studio|studio(?:已经|刚刚|刚|现在|已)?"
                   r"(?:打开|启动|开启|连接(?!状态|了?吗|正常)|运行)(?:了|成功|起来了|后|着)?)", "", query)
    query = re.sub(r"^(?:请问|帮我看看|看看|检查一下|请检查一下)", "", query)
    return bool(re.fullmatch(
        r"(?:现在|目前|当前|此时)?(?:你|agent)?(?:现在|目前|当前)?(?:在|通过|用|调用)?(?:studio)?(?:现在|目前|当前)?"
        r"(?:的)?(?:(?:能力|工具|功能|可用工具|权限)(?:有|都)?(?:哪些|什么|多少|变化吗)|"
        r"(?:有|具备|都能用|可以调用|能调用|能用|可以使用|能使用)(?:哪些|什么)(?:可用的?|新)?(?:能力|工具|功能|权限)|"
        r"(?:能|可以|能够)(?:帮我)?(?:(?:通过|使用|用|调用|在)studio)?(?:做什么|做哪些事|干什么|干嘛|调用哪些工具)|"
        r"(?:能|可以|能够|支持)(?:直接)?(?:生图|画图|生成图片|生成视频)(?:了)?(?:吗|么|嘛)|"
        r"(?:能否|能不能|是否|可以|能|已经|已|有没有)?(?:成功)?(?:连接到?|连上|访问|调用|操作|使用|用|控制|看到)"
        r"studio(?:的)?(?:生图|生成图片|生成视频|队列|界面)?(?:了)?(?:吗|么|没|没有)?|"
        r"(?:连接状态|连上了吗|连接了吗|连接正常吗|可用吗|能用吗))|"
        r"(?:whatcanyoudo(?:with|in)?(?:studio)?(?:now)?|areyouconnectedtostudio|"
        r"canyou(?:access|use|control)studio|isstudioconnected|studiocapabilities)", query))


def studio_report(jobs, permission, cancelled):
    """Check the launcher's current endpoint; chat history cannot establish a connection or grant."""
    cn = jobs.lang == "cn"
    studio = jobs.studio
    if not studio:
        if jobs.connection_state == "unavailable":
            return "Studio 地址暂不可用，请检查启动器中的服务状态。" if cn else "Studio is unavailable. Check its status in the launcher."
        return ("独立 Agent 还没有收到 Studio 的服务地址。请检查启动器里 Studio 是否就绪。连接后可在本会话直接生图。"
                if cn else "Agent has not received a Studio address yet. Check Studio in the launcher. This chat can use it once connected.")
    try:
        binding = jobs.connect(studio, refresh=True)
        if cancelled():
            raise ConnectionError("cancelled")
        reads = studio.creative_reads()
        if cancelled():
            raise ConnectionError("cancelled")
        if jobs.studio is not studio or jobs.binding != binding:
            raise ConnectionError("identity_context_changed")
    except (ConnectionError, KeyError, TypeError, ValueError) as exc:
        code = getattr(exc, "code", "")
        if code == "cancelled" or cancelled():
            raise ConnectionError("cancelled") from None
        if code in ("pairing_required", "insufficient_scope", "authorization_expired", "authorization_revoked"):
            return ("Studio 需要配对授权。请打开「创作」→「与 Studio 配对」，完成后可在本会话继续。"
                    if cn else "Studio needs authorization. Open Create → Pair with Studio, then continue in this chat.")
        if code == "identity_context_changed":
            return ("Studio 连接或身份已变化，请重新检查连接。" if cn else
                    "The Studio connection or identity changed. Check the connection again.")
        return ("已收到 Studio 地址，但暂时无法核实可用工具。请检查服务是否就绪，稍后可在本会话重试。"
                if cn else "Agent has a Studio address but could not verify its tools. Check the service and retry in this chat.")

    lines = ["Studio 已连接。" if cn else "Studio is connected."]
    needs_pairing = studio.scopes is not None and "runs.submit" not in studio.scopes
    if not needs_pairing and "simpai.presets.list" in reads:
        lines.append("可在「创作」中查看可用预置。" if cn else "Open Create to see available presets.")
    if permission == "read":
        lines.append("当前会话为只读，不能提交生成任务。" if cn else "This chat is read-only and cannot submit generation jobs.")
    elif needs_pairing:
        lines.append("尚未授权提交生成任务，请在「创作」中重新配对。" if cn else
                     "Generation is not authorized. Pair again in Create to allow submissions.")
    elif studio.can_generate is False:
        lines.append("当前 Studio 账户没有生成权限。" if cn else "This Studio account cannot generate media.")
    elif not PLAN_READS <= reads or "simpai.runs.submit" not in studio.operations:
        lines.append("当前服务缺少创作工具，暂时不能从聊天提交生成任务。" if cn else
                     "Required creation tools are missing. Chat cannot submit generation jobs right now.")
    else:
        lines.append("你可以直接描述要生成的图片或视频。我会自动匹配预置、检查模型，按本会话的授权提交任务。"
                     if cn else "Describe an image or video. I can match presets, check models and submit jobs according to this chat’s approval settings.")
        if studio.can_generate is not True:
            lines.append("Studio 尚未返回账户的生成权限，提交时仍需校验。" if cn else
                         "Studio did not report account permissions. Generation access still needs verification.")
        lines.append("任务卡会自动更新进度并显示返回的结果。" if cn else
                     "The task card tracks progress and displays returned results.")
    lines.append("我通过 Studio 接口处理任务，不能直接点击网页或管理整个队列。" if cn else
                 "I use Studio’s API. I cannot click its web controls or manage the entire queue.")
    return "\n\n".join(lines)


def _previous(messages):
    for row in reversed(messages[:-1]):
        if row["role"] != "user":
            continue
        text = row["content"]
        if not isinstance(text, str):
            return ""
        text = text.partition("\n\nClarifications during this turn (context only, not permission):")[0].strip()
        if _START.fullmatch(text) or _CONFIRM.fullmatch(text) or _STATUS.fullmatch(text) or studio_question(text, in_context=True):
            continue
        if command(text) or re.search(r"提示词|画面|预置|摄影|\bprompt\b", text, re.I):
            return text
        break
    return ""


def request_text(messages, text):
    return _previous(messages) if _START.fullmatch(text.strip()) else text


def _records(jobs, chat):
    records = []
    for owner in (jobs, jobs.peer, jobs.cloud):
        if not owner:
            continue
        with owner.lock:
            records.extend((owner, job.copy()) for job in owner.items.values()
                           if job["chat"] == chat and not job.get("sample") and not job.get("cast")
                           and job["binding"] == owner.binding)
    return sorted(records, key=lambda pair: pair[1]["created"], reverse=True)


def _kind(job):
    if job["task"] == "workflow":
        return job.get("requested_output") or command(job["instruction"])
    return planner._generation_task_output_type(job["task"])


def _status(job, cn):
    state = job["state"]
    received = len(job.get("assets", ()))
    if state == "waiting" and job.get("run_id") and job.get("error") != "submission_uncertain":
        if job.get("retries"):
            line = ("正在重新连接，进度暂未更新", "Reconnecting; progress is not current")
        elif job.get("run_state") in ("queued", "pending"):
            line = ("已排队", "Queued")
        else:
            line = ("已提交，等待生成结果", "Submitted; waiting for results")
        if job.get("percent") is not None and job.get("run_state") not in ("queued", "pending"):
            percent = f" {job['percent']:.0%}"
            line = tuple(s + percent for s in line)
    else:
        line = {
            "proposed": ("等待预览许可，尚未提交", "Waiting for preview permission; not submitted"),
            "planning": ("正在准备方案，尚未提交", "Preparing the plan; not submitted"),
            "choosing": ("等待选择参数，尚未提交", "Waiting for settings; not submitted"),
            "ready": ("等待确认生成，尚未提交", "Waiting for confirmation; not submitted"),
            "confirmed": ("已确认，正在检查方案", "Confirmed; checking the plan"),
            "submitting": ("正在请求生成，尚未收到结果", "Requesting generation; no result yet"),
            "review": ("已生成，正在复核", "Generated; reviewing"),
            "assessing": ("已生成，正在评估", "Generated; assessing"),
            "done": ("生成完成", "Completed"),
            "paused": ("任务已暂停，请查看任务卡", "Paused; check the task card"),
            "stopped": ("已停止跟踪，已接收的结果仍可查看", "Follow-up stopped; received results remain available")
                       if received else ("已停止跟踪", "Follow-up stopped"),
            "uncertain": ("尚未确认提交结果，请勿重复提交", "Submission uncertain; do not resubmit"),
            "failed": ("生成失败", "Generation failed"),
        }.get(state, ("请查看任务卡", "Check the task card"))
    count = f"已收到 {received} 个结果" if cn else f"Results received: {received}"
    return " · ".join(filter(None, (job.get("preset"), line[0 if cn else 1], count)))


def followup(jobs, body, prompt, permission, cancelled):
    text = prompt.strip()
    context = jobs.studio is not None or any(
        row.get("role") == "user" and isinstance(row.get("content"), str) and "studio" in row["content"].casefold()
        for row in body["messages"][-5:-1])
    if studio_question(text, in_context=context):
        return {"text": studio_report(jobs, permission, cancelled)}
    confirm = _CONFIRM.fullmatch(text)
    if not confirm and not _STATUS.fullmatch(text):
        return
    if not confirm and (text == "生成" or not re.search(r"生成|图|视频|Studio|image|generation|video", text, re.I)):
        return
    cn = jobs.lang == "cn"
    records = _records(jobs, body["chat"])
    target = body.get("creation_target") or {}
    if confirm and not target and not _previous(body["messages"]) and not (
            records and re.search(r"生成|生图|generation", text, re.I)):
        return
    if not records:
        return {"text": "本会话没有可核实的生成记录。" if cn else "No generation record in this chat."}
    owner, job = records[0]
    if confirm and job["state"] == "ready":
        # A chat reply can approve only the precise Studio preview visible when it was sent.
        from modules.standalone_approvals import route
        if (permission == "read" or owner is not jobs or route(job, owner.backend) != ("studio", "")
                or target != {"id": job["id"], "revision": job["revision"]}
                or sum(j["state"] in ("ready", "proposed", "choosing") for _, j in records) != 1):
            return {"text": "请在对应的任务卡上确认生成。未提交新任务。" if cn else
                    "Confirm on the intended task card. No new submission was made."}
        if cancelled():
            raise ConnectionError("cancelled")
        owner.action(dict(action="confirm", chat=job["chat"], id=job["id"], revision=job["revision"],
                          prompt=job["prompt"]), expected_studio=owner.studio, expected_binding=job["binding"])
        job["state"] = "confirmed"
    return {"text": _status(job, cn), "existing_job": job["id"]}


def draft(jobs, body, text, kind, cancelled):
    """Never use a model's claim of progress as an instruction or confirmation."""
    chat = body["chat"]
    history = body["messages"]
    sources = body.get("sources", [])
    wants_studio = bool(re.search("Studio", text, re.I))
    repeat_of = None
    if _START.fullmatch(text.strip()):
        brief = _previous(history)
        previous = next(((owner, job) for owner, job in _records(jobs, chat)
                         if (not wants_studio or owner is jobs) and _kind(job) == kind
                         and (not brief or job["instruction"] == brief)), None)
        if previous and not sources:
            owner, job = previous
            if job["state"] not in ("stopped", "failed") and (
                    not _REPEAT.search(text) or job["state"] not in ("done", "review", "assessing")):
                return {"existing": job["id"], "text": _status(job, jobs.lang == "cn")}
            if owner is not jobs or job["task"] not in ("text_to_image", "text_to_video") or job.get("inputs"):
                raise ConnectionError("creation_repeat_manual")
            brief = job["instruction"]
            wants_studio = True
            if job.get("plan") and job.get("assets"):
                repeat_of = job["id"]
        if not brief or (not previous and command(brief) not in ("", kind)):
            raise ConnectionError("creation_brief_required")
        text = brief
    owner = jobs if jobs.studio or wants_studio or re.search("Studio", text, re.I) else jobs.peer
    if not owner or not owner.studio:
        if wants_studio:
            raise ConnectionError("creation_studio_offline")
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
        if not PLAN_READS <= studio.creative_reads():
            raise ConnectionError("studio_tool_missing")
        refs = [] if repeat_of else media.select(jobs, chat, text, sources)
        task = media.task_for(text, "text_to_video" if kind == "video" else "text_to_image", len(refs))
        previous = [dict(role=m["role"], content=m["content"]) for m in history[:-1]
                    if m["role"] in ("user", "assistant") and isinstance(m["content"], str)]
        previous = previous[-24:]
        while previous and sum(len(m["content"]) for m in previous) > 64000:
            previous.pop(0)
        request.update(task=task, preset="", sources=refs, history=previous)
    if cancelled():
        raise ConnectionError("cancelled")
    return owner.action(request, expected_studio=studio, expected_binding=binding, repeat_of=repeat_of)


def blocked(code, lang):
    messages = {
        "creation_studio_offline": (
            "尚未连接 Studio，未提交任务。请启动或连接 Studio 后重试。",
            "Studio is not connected. Start or connect Studio and retry. Nothing was submitted."),
        "creation_image_offline": (
            "尚未提交图片任务。聊天模型已连接，但未连接 Studio 或独立 ComfyD。请在启动器中启动 Studio 或工作流，连接后发送“开始生图”。也可以在「创作」里单独配置生图 API。",
            "No image job was submitted. Start Studio or ComfyD in the launcher and send “start generating the image” again. For a separate image API, open Create."),
        "creation_video_offline": (
            "尚未提交视频任务。请在启动器中启动 Studio 或独立 ComfyD，连接后发送“开始生成视频”。直连生图 API 不支持视频。",
            "No video job was submitted. Start Studio or ComfyD in the launcher and retry. The direct image API cannot generate video."),
        "creation_brief_required": (
            "还没有可接续的创作需求。请描述要生成的画面，或在「创作」里选择已有工作流。",
            "There is no matching request to resume. Describe the scene or choose a workflow in Create."),
        "creation_repeat_manual": (
            "请在「创作」中选择原来的生成方式和素材，尚未重复提交。",
            "Select the original route and references in Create. Nothing was resubmitted."),
        "batch_limit_exceeded": ("一次最多可请求 24 张图片，请减少数量。", "Request up to 24 images at a time."),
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
