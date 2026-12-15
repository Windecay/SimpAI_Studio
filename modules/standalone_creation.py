"""Route explicit chat commands to the same reviewed drafts as the creation panel."""
import re

from modules import standalone_media as media, vlm_creative_planner as planner
from modules.agent_mcp_client import ConnectionError
from modules.standalone_conversations import result_options, system_prompt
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
_ONE_MORE = re.compile(
    r"(?:请|麻烦|帮我|给我|按原样|照刚才的|按上次的|用同样的参数|继续)?\s*"
    r"(?:再|重新)(?:(?:给我|帮我)?(?:来|画|生成|做|出|绘制|渲染)|给我)\s*(?:一|1)?[张幅](?:图片|图像|图|照片)?(?:吧|啊)?"
    r"|(?:please )?(?:(?:generate|draw|make|render) )?(?:another|one more) (?:image|picture|photo)", re.I)
_CARD_QUERY = re.compile(
    r"(?:(?:刚才|之前|上次|这次|新的?|我的|那张|这个)的?)?(?:任务卡片?|生成卡片?|卡片?|任务)"
    r"(?:呢|在哪(?:里|儿)?|去哪(?:里|儿)?了|怎么没(?:有|了|出来|显示)|没(?:有|了|出来|显示|看到)|出来了吗|创建了吗)"
    r"|(?:怎么|为什么)?(?:没(?:有)?(?:看到|显示|出现|弹出|弹|出来)?|看不到|找不到|显示一下|看看|查看|找一下)(?:任务卡片?|生成卡片?|卡片?)"
    r"|(?:where(?:'s| is) (?:the |my )?(?:task|job) card|show (?:the |my )?(?:task|job) card)", re.I)
CARD_NOTICES = {"cn": "已创建任务卡，生成进度和结果会显示在下方。",
                "en": "Task card created. Progress and results will appear below."}
_NOTICE_STARTS = ("已创建任务卡", "任务卡已创建", "任务卡已经创建", "任务卡已经创建了", "Task card created.")


def card_notice(text, *, partial=False):
    """Recognize an imitated UI receipt, including one streamed in several chunks."""
    candidate = text.lstrip()
    if partial and any(phrase.startswith(candidate) for phrase in _NOTICE_STARTS):
        return True
    return any(candidate.startswith(phrase) and (len(candidate) == len(phrase)
               or candidate[len(phrase)] in " ，,。！!\n") for phrase in _NOTICE_STARTS)


def chat_history(messages):
    # Keep the summary cursor intact, but never teach the model to imitate UI receipts.
    result = []
    for row in messages:
        text = row.get("content")
        if row["role"] == "assistant" and isinstance(text, str):
            for notice in CARD_NOTICES.values():
                if text.endswith(notice):
                    row = dict(row, content=text.removesuffix(notice).rstrip() or "[Previous creation request]")
                    break
        result.append(row)
    return result


def one_more(text):
    return len(text) <= 80 and bool(_ONE_MORE.fullmatch(text.strip().rstrip("。.!！ ")))


def card_question(text, messages):
    if len(text) > 80:
        return False
    query = text.strip().rstrip("。.!！?？ ")
    if not query and re.fullmatch(r"[?？]+", text.strip()):
        for row in reversed(messages[-9:-1]):
            if row.get("role") != "user":
                continue
            previous = row.get("content")
            if not isinstance(previous, str) or len(previous) > 80:
                return False
            if re.fullmatch(r"[?？]+", previous.strip()):
                continue
            if one_more(previous):
                return True
            query = previous.strip().rstrip("。.!！?？ ")
            break
    return bool(_CARD_QUERY.fullmatch(query))


def card_status(jobs, chat):
    records = _records(jobs, chat)
    cn = jobs.lang == "cn"
    if not records:
        return {"text": ("当前对话没有可核实的任务卡。请描述要生成的画面。" if cn else
                         "There is no verified task card in this chat. Describe what you want to generate.")}
    _, job = records[0]
    return {"text": ("最近的任务卡：" if cn else "Latest task card: ") + _status(job, cn), "existing_job": job["id"]}


_CONFIRM = re.compile(r"(?:确认(?:生成|生图|执行)?|确定生成|confirm(?: generation)?)[。.!！\s]*", re.I)
_CHANGE_PRESET = re.compile(
    r"""(?:请|就|还是|我要|我说了?|说了|不是[，,]\s*)*\s*(?:改用|换用|换成|改成|切换到|使用|选用|用|"""
    r"""(?:please\s+)?(?:use|switch\s+to)\s+)\s*["'“‘「【]?"""
    r"""(?P<name>[a-z0-9][a-z0-9._+()\-]*(?:[ ]+[a-z0-9][a-z0-9._+()\-]*){0,3})"""
    r"""["'”’」】]?\s*(?:预置|模型)?(?:啊|呀|吧|呢|嘛|啦)?[。！!.\s]*""", re.I)
_STATUS = re.compile(
    r"(?:请问|请|帮我|查看|查询|看看|查一下|现在|目前|刚才的|上次的|Studio|图片|图像|视频|生图|生成任务|任务|那张图|图|\s)*"
    r"(?:(?:是否|有没有|已经|还在|正在|还没|已)*生成(?:完(?:成)?|好|成功|出来|结束)?(?:了|了吗|了没|没有|没|吗|嘛|么|了没有)?|"
    r"(?:生成|出图)?(?:进度|状态)(?:如何|怎样|怎么样|是多少|到哪了)?|生成到哪了|出图了吗|出来了吗|生成了几张|生成了多少张)"
    r"[\s?？。!！]*|(?:is (?:the |my )?(?:image|video) (?:ready|done)|(?:image|generation|video) (?:progress|status))[?!. ]*", re.I)
_CREATE = re.compile(
    r"^" + _PREFIX + _STUDIO + _PREFIX +
    r"(?:(?:使用|用|选用|通过|调用|按照|按|根据|参考|把|将)[^。？！?\n]{1,60}?[，,：:\s]*)?"
    r"(?:生图|出图|生视频|文生图|文生视频|图生视频|画(?:一|个|张|幅|出|[两二三四五六七八九十\d]+张)|绘制|"
    r"(?:生成|制作|创作|做|画)\s*(?:\d+|[一两二三四五六七八九十]+)\s*[张幅]|"
    r"(?:生成|制作|创作|做成|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)?(?:\s*[\d一二三四五六七八九十]+\s*秒的?\s*)?(?:图片|图像|视频|影片|短片|照片|插画|海报|图[：:，,\s])|"
    r"(?:生成|制作|创作|做)(?:一[张幅段个部条]|张|个|段|幅|部|条)[^。？！\n]{0,60}(?:图像|图|视频|短片|影片|照片|插画|海报)|"
    r"(?:please\s+)?(?:draw\b|(?:generate|create|make|render)\s+.{0,48}?\b(?:image|picture|photo|illustration|artwork|video|movie|clip)s?\b))",
    re.I)
_DISCUSS = re.compile(
    r"[?？]|(?:怎么|如何|为什么|能不能|是否|教程|脚本|代码|报错|失败|工作流|不生成|不生图|"
    r"暂时不|别生成|先不|只写|只要文字|只需文字|只列|有哪些|什么|啥意思|可以吗|支持吗|"
    r"(?:不要|别|禁止|无需|不必|不想).{0,8}(?:生成|执行|画图|生图|出图)|"
    r"图表|流程图|架构图|示意图|统计图|设计图纸|文件夹|文件名|程序|接口|Comfy|API|Python|本机直连|直连生图|"
    r"的(?:提示词|参数|步骤|方法|教程|说明)(?:[。！!，,\s]|$)|"
    r"(?:生图|出图|画图|图像|图片|视频|照片|插画|海报|风景图|音乐|歌曲|翻唱)(?:用的|的|所需的)?(?:提示词|预置|参数|模型|方法|步骤|需要|要多久|要多少)|"
    r"(?:写|优化|改写|整理|翻译|扩写|设计|推荐|生成)(?:一个|一段)?(?:生图|绘图)?提示词|"
    r"\b(?:workflow|code|script|example|explain|list|how|instead|don't)\b|\b(?:image|video|photo)s? prompts?\b)", re.I)
_VIDEO = re.compile(r"视频|影片|短片|\b(?:video|movie|clip)\b", re.I)
_MUSIC = re.compile(_PREFIX + _STUDIO + _PREFIX +
                    r"(?:(?:参考|根据|使用|用|按)[^。？！?\n]{1,48}?[，,：:\s]*)?"
                    r"(?:翻唱|(?:生成|创作|制作)(?:一[首段])?(?:歌曲|音乐|乐曲|配乐))")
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


def command(text, *, has_sources=False):
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if not text or _DISCUSS.search(text) or planner._creative_recovery_is_text_only(text):
        return ""
    if one_more(text):
        return "image"
    if _MUSIC.match(text) and (has_sources or "翻唱" in text or "音频" in text or media.previous_kind(text) == "audio"):
        return "audio"
    if re.match(_PREFIX + _STUDIO + _PREFIX + r"(?:(?:续写|续拍|延长|编辑|修改|放大).{0,10}视频|"
                r"(?:(?:把|将).{0,10})?视频(?:续写|续拍|延长|编辑|放大)|"
                r"(?:extend|continue|edit|upscale)\b.{0,18}\bvideo\b)", text, re.I):
        return "video"
    if _START.fullmatch(text) or _CREATE.match(text):
        return "video" if _VIDEO.search(text) else "image"
    return ""


_COMFY = r"(?:独立(?:运行的|版)?|本机|本地|standalone|local)?comfy(?:ui|d)?"
_COMFY_FOLLOWUP = re.compile(
    r"(?:那?(?:现在|这下|这次|目前)(?:呢|怎么样|如何|可以了吗|好了没|行了吗)|"
    r"(?:再|重新)(?:检查|试|连接|测试)(?:一次|一下|试)?|连上了吗|连接了吗|连接状态|好了没|"
    r"whataboutnow|hownow|checkagain|retry|isitconnectednow)")


def comfy_question(text, history):
    """Resolve short follow-ups only while the last user topic was a ComfyD connection check."""
    def compact(value):
        return re.sub(r"[\s，,。？！!?:：.]+", "", value.casefold()) if isinstance(value, str) and len(value) <= 160 else ""

    query = compact(text)
    if _COMFY_FOLLOWUP.fullmatch(query):
        for row in reversed(history[-7:-1]):
            if row.get("role") != "user":
                continue
            query = compact(row.get("content"))
            if not _COMFY_FOLLOWUP.fullmatch(query):
                break
    return bool(re.fullmatch(
        rf"(?:(?:请问|请|帮我|给我|现在|重新|再|试着|麻烦|你|能否|能不能|可以|是否|已|已经|检查一下|检查|测试|看看|查询|查看|确认|一下|直接))*"
        rf"(?:(?:连接|连上|接入|访问|调用|连通|使用|启动状态|连接状态)(?:一下|到|了)?)?{_COMFY}"
        r"(?:的|本地|服务|接口|api|现在|是否|已经|能|可以|正常|连接|连上|连通|正在|运行|启动|可用|状态|成功|了|吗|么|没|没有|呢|如何|怎么样)*"
        rf"|(?:please)?(?:connectto|connect|reconnectto|check|test|is|areyouconnectedto|canyouconnectto)?{_COMFY}"
        r"(?:connection|status|available|running|connected|online|now)*", query))


def comfy_report(state, lang, permission):
    cn = lang == "cn"
    if state == "connected":
        if permission == "read":
            return ("独立 ComfyD 已连接。当前为只读模式，可以查看工作流，不能提交生成任务。" if cn else
                    "Standalone ComfyD is connected. This chat is read-only: you can inspect workflows but cannot submit jobs.")
        return ("独立 ComfyD 已连接，无需启动 Studio。可以直接描述要新建的工作流，或用 /workflows 选择已有工作流。" if cn else
                "Standalone ComfyD is connected. Studio is not required. Describe a new workflow or use /workflows to select an existing one.")
    if state == "offline":
        return ("还没收到独立 ComfyD 的地址。请在启动器中启动独立 ComfyD；如果已在外部启动，请在启动器填写「独立 ComfyD 地址」。" if cn else
                "No standalone ComfyD address yet. Start it in the launcher or set its local address there if started separately.")
    if state == "comfy_incompatible":
        return ("服务有响应，但不是兼容的独立 ComfyD。请检查启动器中的地址，使用更新后的 main_comfyd.py 启动。" if cn else
                "The service responded but is not a compatible standalone ComfyD. Check the address and use the updated main_comfyd.py.")
    return ("暂时无法连接独立 ComfyD。请在启动器检查服务状态和地址，就绪后发送「现在呢」重新检查。" if cn else
            "Standalone ComfyD is unreachable. Check the service and address in the launcher, then say “check again”.")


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
        if (one_more(text) or card_question(text, []) or _START.fullmatch(text) or _CONFIRM.fullmatch(text)
                or _STATUS.fullmatch(text) or studio_question(text, in_context=True)):
            continue
        if command(text) or re.search(r"提示词|画面|预置|摄影|\bprompt\b", text, re.I):
            return text
        break
    return ""


def request_text(messages, text):
    return _previous(messages) if one_more(text) or _START.fullmatch(text.strip()) else text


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
        kinds = {row["type"] for row in job.get("outputs", [])}
        if len(kinds) == 1:
            return next(iter(kinds))
        return job.get("requested_output") or command(job["instruction"])
    return planner._generation_task_output_type(job["task"])


_DETAIL_QUESTION = re.compile(
    r"(?:(?:请问|帮我看看|查一下|刚才|刚刚|刚生成|刚画|这次|这张|上次|上一张|那张|这个|这份|图片|图|视频|工作流|生成|生图|出图|的|JSON)\s*){0,10}"
    r"(?:(?:用|使用|选用)(?:的|了)?是?)?(?:什么|哪一?[个款种]|哪些|啥)"
    r"(?:大模型|底模|主模型|模型|预置|采样器|采样参数|参数|种子|LoRA|VAE|CLIP|节点)"
    r"|(?:刚才|这次|这张图|这个工作流|上次|上一张图)?的?(?:模型|种子|参数|采样器|采样参数|底模|LoRA|步数|分辨率)(?:是多少|是什么|是哪个|有哪些|呢)"
    r"|(?:what|which) (?:model|sampler|settings|seed|parameters|lora)(?:s)? (?:did you use|was used|were used)", re.I)


def generation_details(owner, job):
    """Summarize the saved, reviewed version, never the assistant's proposed JSON or chat model."""
    result = dict(backend=owner.backend, task=job["task"], state=job["state"], preset=job.get("preset", ""),
                  results=len(job.get("assets", ())))
    if job["task"] == "workflow":
        from modules.standalone_workflows import generation_nodes
        nodes = list(generation_nodes(job.get("graph") or {}))
        result["node_types"] = list(dict.fromkeys(node["type"] for node in nodes))[:48]
        settings = [node for node in nodes if node["fields"]]
        result["nodes"] = settings[:32]
        result["limited"] = len(settings) > 32
    else:
        plan = job.get("plan") or {}
        if owner.backend == "cloud":
            result["image_model"] = job["cloud"]["model"]
            result["size"] = job["cloud"].get("size")
        result.update({key: plan[key] for key in ("theme", "parameter_profile", "output") if key in plan})
        result["parameters"] = {key: value for key, value in (plan.get("parameters") or {}).items()
                                if key in ("seed", "steps", "cfg", "cfg_scale", "sampler_name", "scheduler",
                                           "denoise", "width", "height") and type(value) in (int, float, str)}
    return result


def detail_answer(jobs, chat, prompt):
    text = prompt.strip().rstrip("。？！?.! ")
    if len(text) > 100 or not _DETAIL_QUESTION.fullmatch(text):
        return
    records = _records(jobs, chat)
    if not records:
        return
    owner, job = records[0]
    data = generation_details(owner, job)
    cn = jobs.lang == "cn"
    lines = [_status(job, cn)]
    parameters = re.search(r"采样|参数|种子|分辨率|步数|sampler|settings|seed|parameter", text, re.I)
    if data["task"] == "workflow":
        from modules.agent_workflows import MODEL_INPUTS
        if not data["node_types"]:
            lines.append("还没有可核对的工作流节点。" if cn else "No verified workflow nodes are available yet.")
        else:
            labels = {"ckpt_name": "主模型", "unet_name": "主模型", "vae_name": "VAE", "lora_name": "LoRA",
                      "control_net_name": "ControlNet", "model_name": "模型", "upscale_model": "放大模型",
                      "clip_name": "文本编码器", "clip_name1": "文本编码器 1", "clip_name2": "文本编码器 2",
                      "clip_name3": "文本编码器 3"} if cn else {}
            models = [(key, value) for node in data["nodes"] for key, value in node["fields"].items()
                      if key in MODEL_INPUTS]
            if models:
                lines.append("\n".join(f"- {labels.get(key, key)} `{value}`" for key, value in models))
            elif not data["limited"]:
                lines.append("这份工作流的输出分支没有指定模型文件。" if cn else
                             "The workflow’s output branches do not specify a model file.")
            if parameters:
                for node in data["nodes"]:
                    fields = ", ".join(f"{k}={v}" for k, v in node["fields"].items() if k not in MODEL_INPUTS)
                    if fields:
                        lines.append(f"- {node['type']} #{node['id']} · {fields}")
            if data["limited"]:
                lines.append("仅列出前 32 个参数节点。" if cn else "Showing the first 32 nodes with settings.")
            if "节点" in text or not data["nodes"]:
                lines.append(" · ".join(data["node_types"]))
    else:
        if data.get("image_model"):
            lines[0] = ("生图模型为 " if cn else "Image model: ") + _status(dict(job, preset=data["image_model"]), cn)
        elif re.search(r"模型|底模|model", text, re.I):
            lines.append("记录中只有预置名，无法确认具体的模型文件。" if cn else
                         "The record identifies the preset but does not confirm the model file.")
        for field in ("theme", "parameter_profile"):
            if data.get(field):
                label = {"theme": "主题", "parameter_profile": "参数预设"}[field] if cn else field
                lines.append(f"{label} · {data[field]}")
        for field in ("output", "parameters") if parameters else ():
            values = data.get(field)
            if values:
                lines.append(", ".join(f"{k}={v}" for k, v in values.items()))
    return "\n\n".join(lines)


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
    target = body.get("creation_target") or {}
    change = _CHANGE_PRESET.fullmatch(text) if len(text) <= 100 else None
    if change:
        name = change["name"].rstrip(".")
        if target or planner.preset_choices((name,)):
            return _change_preset(jobs, body, target, text, name, permission, cancelled)
    confirm = _CONFIRM.fullmatch(text)
    if not confirm and not _STATUS.fullmatch(text):
        return
    if not confirm and (text == "生成" or not re.search(r"生成|图|视频|Studio|image|generation|video", text, re.I)):
        return
    cn = jobs.lang == "cn"
    records = _records(jobs, body["chat"])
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
        override = body.get("result_override", {})
        if not isinstance(override, dict) or set(override) - {"auto_review", "iterate", "goal"}:
            raise ConnectionError("job_changed")
        owner.action(dict(action="confirm", chat=job["chat"], id=job["id"], revision=job["revision"],
                          prompt=job["prompt"], **override), expected_studio=owner.studio, expected_binding=job["binding"])
        job["state"] = "confirmed"
    return {"text": _status(job, cn), "existing_job": job["id"]}


def _change_preset(jobs, body, target, text, name, permission, cancelled):
    cn = jobs.lang == "cn"
    records = _records(jobs, body["chat"])
    if not records:
        return {"text": "请说明要用哪个预置生成什么画面。" if cn else "Describe what you want to create with that preset."}
    owner, job = records[0]
    if (owner is not jobs or job["state"] != "ready" or target != {"id": job["id"], "revision": job["revision"]}
            or sum(row["state"] in ("ready", "proposed", "choosing", "planning") for _, row in records) != 1):
        return {"text": "没有唯一可修改的待确认草稿。请检查当前任务卡，未创建新任务。" if cn else
                "There is no single draft awaiting confirmation to revise. Check the task cards. No new job was created."}
    if permission == "read":
        raise ConnectionError("creation_read_only")
    studio = jobs.studio
    if not studio or jobs.connect(studio) != job["binding"]:
        raise ConnectionError("identity_context_changed")
    try:
        preset = studio.named_preset(job["task"], text, correction=name)
    except ConnectionError as exc:
        if exc.code != "incompatible_preset":
            raise
        return {"text": (f"当前任务没有可用的 {name} 预置，已保留原草稿。" if cn else
                         f"No compatible {name} preset is available. The draft is unchanged."), "existing_job": job["id"]}
    if cancelled():
        raise ConnectionError("cancelled")
    changed = jobs.revise_preset(studio, target, job["chat"], preset, job["binding"])
    if changed:
        reply = (f"已改用 {preset}，正在按原要求重新准备提示词。" if cn else
                 f"Switched to {preset}. Preparing a new prompt for the original request.")
    else:
        reply = (f"当前草稿已使用 {preset}，请在下方确认生成。" if cn else
                 f"The draft already uses {preset}. Confirm it below to generate.")
    return {"text": reply, "existing_job": job["id"]}


def draft(jobs, body, text, kind, cancelled):
    """Never use a model's claim of progress as an instruction or confirmation."""
    chat = body["chat"]
    history = body["messages"]
    sources = body.get("sources", [])
    wants_studio = kind == "audio" or bool(re.search("Studio", text, re.I))
    repeat_of = None
    single = one_more(text)
    if single or (not sources and _START.fullmatch(text.strip())):
        brief = "" if single else _previous(history)
        previous = next(((owner, job) for owner, job in _records(jobs, chat)
                         if (not wants_studio or owner is jobs) and _kind(job) == kind
                         and (not brief or job["instruction"] == brief)), None)
        if previous:
            owner, job = previous
            if job["state"] not in ("stopped", "failed") and (
                    not (single or _REPEAT.search(text)) or job["state"] not in ("done", "review", "assessing")):
                return {"existing": job["id"], "text": _status(job, jobs.lang == "cn")}
            if single and (sources or job.get("inputs") or owner is not jobs or job["task"] != "text_to_image"
                           or not job.get("plan") or not job.get("assets")):
                return {"existing": job["id"], "text": blocked("creation_repeat_manual", jobs.lang)}
            if owner is not jobs or job["task"] not in ("text_to_image", "text_to_video") or job.get("inputs"):
                raise ConnectionError("creation_repeat_manual")
            brief = job["instruction"]
            wants_studio = True
            if job.get("plan") and job.get("assets"):
                repeat_of = job["id"]
        elif single:
            brief = _previous(history)
            if not brief or command(brief) != "image" or sources or (image_count(brief) or 1) > 1:
                raise ConnectionError("creation_brief_required")
        if not brief or (not previous and command(brief) not in ("", kind)):
            raise ConnectionError("creation_brief_required")
        text = brief
    wants_studio = wants_studio or bool(planner.preset_choices(planner.preset_directives(text)))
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
                   system_prompt=system_prompt(body, owner.agent.instruction), sources=sources, **result_options(body))
    if owner.direct:
        request.update(task="workflow", preset="Agent.json", author=True, json_text="", requested_output=kind)
    else:
        if studio.scopes is not None and "runs.submit" not in studio.scopes:
            raise ConnectionError("insufficient_scope")
        if not PLAN_READS <= studio.creative_reads():
            raise ConnectionError("studio_tool_missing")
        refs = [] if repeat_of else media.select(jobs, chat, text, sources)
        base_task = {"video": "text_to_video", "image": "text_to_image", "audio": "audio_to_music"}[kind]
        task = media.task_for(text, base_task, media.kinds(jobs, chat, refs))
        previous = [dict(role=m["role"], content=m["content"]) for m in history[:-1]
                    if m["role"] in ("user", "assistant") and isinstance(m["content"], str)]
        previous = previous[-24:]
        while previous and sum(len(m["content"]) for m in previous) > 64000:
            previous.pop(0)
        request.update(task=task, preset="", sources=refs, history=previous)
    if cancelled():
        raise ConnectionError("cancelled")
    return owner.action(request, expected_studio=studio, expected_binding=binding, repeat_of=repeat_of, repeat_one=single)


def blocked(code, lang):
    messages = {
        "incompatible_preset": (
            "当前 Studio 没有适用于这项任务的指定预置。请检查预置名称和素材，未改用其他模型。",
            "The requested preset is unavailable for this task. Check the name and inputs. No other model was used."),
        "preset_settings_bound": (
            "原草稿使用了专属参数预设或 LoRA，请在「创作」中为新预置重新选择。原草稿已保留。",
            "Choose compatible settings or LoRAs for the new preset in Create. The draft is unchanged."),
        "job_changed": (
            "任务卡状态已变化，请检查最新草稿。未创建新任务。",
            "The task card changed. Check the current draft. No new job was created."),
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
        "choose_media": ("请检查参考素材的类型和数量。视频续写和编辑需要原视频，音频驱动需要音频。未提交任务。",
                         "Check the reference types and counts. Editing or extending video needs a video. Audio-driven generation needs audio."),
        "reference_expired": ("附件已失效，请重新添加素材。", "This attachment expired. Please attach it again."),
    }
    if code in ("insufficient_scope", "identity_context_changed", "authorization_expired", "authorization_revoked"):
        code = "pairing_required"
    if code == "comfy_incompatible":
        code = "comfy_connection_failed"
    default = ("创作服务连接或预览失败，未确认提交。请在「创作」中检查连接和素材，再查看任务卡。",
               "The creation service could not prepare the request. Check the connection, inputs and task cards in Create.")
    return messages.get(code, default)[0 if lang == "cn" else 1]
