"use strict";
const $ = selector => document.querySelector(selector);
const stage = window.stage;
const t = text => stage.__lang === "cn" ? stage.translations[text] || text : text;
document.documentElement.lang = stage.__lang === "cn" ? "zh-CN" : "en";
for (const el of document.querySelectorAll("#new,h2,small,#appearance span,#status,h1,#hint,#ideas button,#attach,#folder,#think,#messageRetry")) {
    el.textContent = t(el.textContent);
}
for (const attr of ["aria-label", "placeholder"]) {
    for (const el of document.querySelectorAll(`[${attr}]`)) el.setAttribute(attr, t(el.getAttribute(attr)));
}
const [access, destination] = location.hash.slice(1).split("?chat=");
const key = access || sessionStorage.getItem("agentAccess");
if (/^[a-zA-Z0-9_:-]{1,80}$/.test(destination || "")) sessionStorage.setItem("agentSelectedId", destination);
history.replaceState(null, "", "/");
if (key) sessionStorage.setItem("agentAccess", key);
const input = $("#compose");
const messages = $("article");
const messageRetry = $("#messageRetry");
const errors = {
    vector_incompatible:t("This model does not match the selected projection. Refresh or turn it off in System prompt."),
    vector_unavailable:t("The projection file is missing or damaged. Update Studio or turn it off in System prompt."),
    image_api_unconfigured:t("Open Create and configure the direct image API for this chat. Never paste your key into chat."),
    image_api_changed:t("Image API settings changed. Reopen the panel and preview again."),
    goal_requires_tools:t("Goal mode requires a model connection with tools enabled."),
    file_workspace_unavailable:t("The local folder is no longer connected."),
    project_disconnected:t("Reconnect the project folder before sending a message."),
    file_workspace_timeout:t("The local file operation timed out."),
    unsupported_task: t("This task type is not supported in the current preview. Check the task type."),
    task_media_mismatch: t("The selected task cannot use all attached media. Check the task type."),
    invalid_arguments: t("The tool arguments are invalid. Check the request and try again."),
    choose_image: t("Choose the images to use, in order."),
    choose_media: t("Check the reference types and counts for this task."),
    image_api_images_only:t("The direct image API only accepts images. Choose a Studio task for video or audio."),
    invalid_media:t("The media format does not match the file. Choose another file."),
    reference_expired:t("The attachment expired. Please add it again."),
    reference_storage_full:t("Local reference storage is full. Remove unused chats or try again after temporary references expire."),
    asset_too_large:t("Video and audio files must be at most 80 MB each."),
    asset_unavailable:t("Output unavailable."),
    insufficient_scope:t("Pair with Studio again to allow media uploads and workflow imports."),
    pairing_required:t("Pair with Studio to continue."),
    identity_context_changed: t("Studio identity changed. Reconnect."),
    provider_auth: t("API authorization failed. Check the Key in the launcher."),
    provider_error: t("API request failed. Check the address, model and supported options."),
    provider_limit: t("The API rate or quota limit was reached. Check your quota or try later."),
    provider_timeout: t("The API timed out. Check the provider and your connection."),
    provider_connection: t("Could not reach the API. Check its address and your connection."),
    model_load_timeout: t("Model loading timed out. Check disk activity and available memory before retrying."),
    model_load_failed: t("The model could not load. Check the model files and inference settings."),
    engine_start_failed: t("The inference engine failed to start. Check the runtime and model settings."),
    engine_process_exited: t("The inference process stopped. Check the launcher log and restart Agent."),
    gpu_memory: t("GPU memory allocation failed. Free GPU memory or reduce the context size."),
    out_of_memory: t("Memory allocation failed. Check available RAM and GPU memory."),
    missing_file: t("A required file was not found. Check the model and its components."),
    dependency_missing: t("A runtime dependency is missing. Check the installed inference engine."),
    access_denied: t("File access was denied. Check the model and cache folder permissions."),
    disk_full: t("The disk is full. Free some space before retrying."),
    inference_timeout: t("Model inference timed out. Check the engine log before retrying."),
    queue_timeout: t("Timed out waiting for the model or GPU. Check running tasks."),
    task_timeout: t("The time limit for this turn was reached."),
    gpu_task_cancelled: t("The GPU task was interrupted."),
    stream_disconnected: t("The model stream disconnected before the reply finished."),
    missing_finish: t("The model stopped sending data without a finish reason."),
    empty_response: t("The model returned no reply. Check the model and response format."),
    reasoning_only: t("Only reasoning was received. Increase the reply limit or reduce reasoning."),
    invalid_response: t("The response could not be decoded. Check the model and API format."),
    context_limit: t("The model ran out of context. Shorten the input or increase context."),
    connection_lost: t("Lost contact with Agent. Reopen the chat to check the saved result."),
    browser_disconnected: t("The chat window disconnected."),
    request_rejected: t("Agent could not accept this request. Check the input and connection."),
    task_not_ready: t("Check required models and inputs in Studio."),
    mission_job_unavailable: t("The original generation card is unavailable in this connection. Check the original backend and account before continuing. Nothing was resubmitted."),
    mission_not_active: t("Resume the task card before continuing."),
    mission_step_not_ready: t("Check the original task step and its result before continuing. Nothing was resubmitted."),
    invalid_parameter: t("The preset rejected the proposed settings."),
    models_missing: t("Required models are missing. Check the task card before retrying."),
    studio_connection_failed: t("Could not connect to Studio. Check the service and retry."),
    interrupted: t("No final status was saved. Check the Agent log before resending."),
    unauthorized: t("Connection expired. Reopen the chat from the launcher."),
    busy: t("The model is busy. Try again shortly."),
    memory_failed: t("Could not change GPU sleep state. Check available memory and retry."),
    host_unavailable: t("Shared inference is offline. Restart Studio and Agent from the launcher."),
    invalid_request: t("Check the message length and attachment format."),
    invalid_size: t("Request too large. Remove some attachments and try again."),
    cancelled: t("Generation stopped."),
    incomplete: t("Incomplete response. Please try again."),
    speech_model_missing: t("The speech model is missing. Open Voice setup to choose and download Qwen3-ASR."),
    speech_runtime_missing: t("Speech recognition runtime is missing. Open Voice setup to install it."),
    speech_empty: t("No speech was recognized."),
    speech_transcription_failed: t("Voice input failed. Check the speech model."),
    NotFoundError: t("No microphone was found. Connect a microphone and try again."),
    NotAllowedError: t("Microphone access was denied. Allow microphone access for this page."),
    NotReadableError: t("The microphone is busy or unavailable. Close other recording apps and try again."),
    OverconstrainedError: t("The selected microphone is unavailable. Choose another input device."),
    output_limit: t("The model reached its output limit before completing the reply."),
    content_filter: t("The model service filtered the response."),
    unfinished_sentence: t("The last sentence of the reply was left unfinished."),
    unclosed_dialogue: t("The character stopped in the middle of a quotation."),
    invalid_story_update: t("The story update could not be verified. Previous notes were kept."),
    task_unavailable:t("The task is no longer running. Reopen this chat to check the saved result."),
    chat_has_active_jobs:t("Stop the active creation task before deleting this chat."),
    workspace_expired:t("Background access expired. Authorize the folder again."),
    command_busy:t("Another task is using this project. Wait for it to finish."),
    question_expired:t("This question is no longer waiting for an answer."),
    storage_failed:t("The chat could not be saved. Keep this window open and retry."),
    chat_changed:t("This chat changed in another window. Save your edits as a new chat."),
    roleplay_state_changed:t("The story changed while this image was generating. Review the new state before adopting it."),
    character_not_found:t("This character is no longer in the story."),
    harness_context_limit:t("The current request and tools exceed the model context. Shorten the input or increase context."),
    roleplay_context_budget:t("Story materials do not fit. Shorten the input or increase context in the launcher."),
    memory_selection:t("Select one to twenty memories."),
    memory_text:t("Memory text must contain 1 to 1600 characters."),
    memory_visibility:t("Check memory visibility and the selected characters."),
    memory_merge_scope:t("Only active memories with the same chapter and knowledge scope can be merged."),
    memory_changed:t("The memory changed in another edit. Refresh before saving."),
    memory_undo_unavailable:t("There is no safe memory change to undo."),
    tool_limit: t("This round reached its tool limit. Review saved progress and any pending approvals before continuing unfinished steps."),
    file_read_stalled: t("The model repeated the same file request without progress. Try specifying a function or search term."),
    invalid_tool_calls: t("Could not interpret the tool request. Try again."),
    inference_failed: t("Inference failed. Check GPU memory, context and model settings.")
};
const labels = {local_time:t("Check local time"), calculate:t("Calculate"), "vlm.list_documents":t("List documents"),
    image_api_plan:t("Prepare image API draft"),
    comfy_status:t("Check standalone ComfyD"), find_workflows:t("Search workflows"), inspect_workflow:t("Inspect workflow"),
    generation_details:t("Read generation settings"), generation_log:t("Read generation log"),
    inference_log:t("Read inference performance"), model_sleep:t("Sleep GPU"), model_wake:t("Wake model"),
    model_status:t("Check GPU scheduling"),
    ask_user:t("Asked for your input"), run_workspace_tests:t("Project tests"),
    update_plan:t("Task plan"), delegate_tasks:t("Subagents"), compact_context:t("Conversation summary"),
    previous_image:t("Read the previous image"),
    previous_media:t("Reference a previous result"), workspace_media:t("Use workspace media"),
    select_image_context:t("Select conversation images"),
    "web.search":t("Search the public web"), "web.read":t("Read a public page"),
    "web.search_github":t("Search GitHub repositories"),
    "workspace.files.list":t("Browse local files"), "workspace.files.read":t("Reading local files..."),
    "workspace.files.search":t("Search files"), "workspace.files.write":t("Writing a local file..."),
    list_skills:t("Find skills"), load_skill:t("Read skill"),
    draft_cast:t("Draft character cards"), studio_plan:t("Prepare preview"), workflow_plan:t("Draft workflow"), "simpai.presets.list":t("Find presets"), "simpai.presets.get":t("Read preset"),
    "simpai.parameter_profiles.list":t("Find saved profiles"), "simpai.parameter_profiles.get":t("Read saved profile"),
    "simpai.models.list":t("Find models"), "simpai.models.status":t("Check model files"),
    "vlm.read_document":t("Read document")};
const lookupTools = new Set(["generation_services","generation_details","generation_log","comfy_status",
    "find_workflows","inspect_workflow","simpai_help_search","simpai_help_read","simpai.presets.list",
    "simpai.presets.get","simpai.models.list","simpai.models.status","workspace.files.list","workspace.files.search",
    "vlm.list_documents","vlm.read_document","vlm.list_skills","vlm.load_skill","list_skills","load_skill",
    "vlm.tool_schema","web.search","web.read","web.search_github","simpai.vlm.models","simpai.vlm.status",
    "simpai.vlm.analyze","simpai.assets.read","simpai.workflows.get","simpai.workflows.node_types",
    "simpai.workflows.preview","simpai.runs.get"]);
const creationTools = new Set(["studio_plan","workflow_plan","image_api_plan"]);
const fileTools = new Set(["workspace.files.read","workspace.files.write","workspace.files.search",
    "workspace.files.list","run_command","run_workspace_tests"]);
function isLookupTool(tool) {
    return lookupTools.has(tool) || /^simpai\.(help|presets|models|parameter_profiles|prompts)\./.test(tool);
}
function planStatus(rows) {
    if (!Array.isArray(rows) || !rows.length) return "";
    const done = rows.filter(row => ["completed","done"].includes(row.status || row.state)).length;
    const activeStep = rows.find(row => ["in_progress","running"].includes(row.status || row.state));
    const current = Math.min(rows.length, done + (activeStep ? 1 : 0) || 1);
    return t("Executing step {current}/{total}")
        .replace("{current}", current).replace("{total}", rows.length);
}
function activityStatus(part) {
    if (part.stage === "video_sampling") return t("Reading video");
    const rows = part.plan || part.workers;
    const planned = planStatus(rows);
    if (planned) return planned;
    if (part.tool) {
        if (isLookupTool(part.tool)) return t("Checking information");
        if (creationTools.has(part.tool)) return t("Preparing creation task");
        if (fileTools.has(part.tool)) return t("Working with project files");
        if (part.tool === "ask_user") return t("Waiting for your reply");
        return labels[part.tool] || t("Executing task");
    }
    if (part.command_request) return t("Awaiting confirmation");
    if (part.question) return t("Waiting for your reply");
    if (part.proposal) return t("Task card created. Progress and results will appear below.");
    return "";
}
let active = null, connected = false, vision = false, remote = false, pending = [], reading = false, stopping = false;
let modelState = "";
const streams = new Map();
const MAX_TURN_QUEUE = 8;
const turnQueues = new Map();
const drainingTurnQueues = new Map();
function turnQueue(chat, create = true) {
    if (!chat?.id) return [];
    let queue = turnQueues.get(chat.id);
    if (!queue && create) {
        queue = [];
        turnQueues.set(chat.id, queue);
    }
    return queue || [];
}
function consumeQueuedMessage(chat, item) {
    if (!chat || !item) return;
    const queue = turnQueue(chat, false);
    const index = queue.indexOf(item);
    if (index >= 0) queue.splice(index, 1);
    if (!queue.length) turnQueues.delete(chat.id);
}
function enqueueCurrentMessage(chat = current) {
    const text = input.value.trim();
    if (!text && !pending.length) return false;
    const queue = turnQueue(chat);
    if (queue.length >= MAX_TURN_QUEUE) {
        $("#message").textContent = t("The message queue is full.");
        return false;
    }
    queue.push({id:crypto.randomUUID(), text, attachments:pending.slice()});
    input.value = chat.draft = "";
    input.style.height = "auto";
    setComposerAttachments(chat, []);
    archive.edit(chat);
    files();
    if ($("#message").textContent === t("The message queue is full.")) $("#message").textContent = "";
    return true;
}
async function drainTurnQueue(chat) {
    if (!chat || chat !== current || chat.deleted || chat.background || !connected || active ||
        stopping || reading || turnQueueView.holding(chat)) return;
    const item = turnQueue(chat, false)[0];
    if (!item) return;
    const ongoing = drainingTurnQueues.get(chat);
    if (ongoing) { ongoing.wake = true; return; }
    const drain = {wake:false};
    drainingTurnQueues.set(chat, drain);
    try {
        await sendMessage(0, null, null, item);
    } finally {
        drainingTurnQueues.delete(chat);
        if (drain.wake || turnQueue(chat, false)[0] !== item) queueMicrotask(() => drainTurnQueue(chat));
    }
}
const turnQueueView = (() => {
    const panel = $("#turnQueue"), title = $("#turnQueueTitle"), list = $("#turnQueueList");
    const label = "Message {position}: drag or use Up and Down to reorder";
    let shown = "", drag;
    function move(chat, id, index) {
        if (chat !== current) return;
        const queue = turnQueue(chat, false);
        const from = queue.findIndex(item => item.id === id);
        if (from < 0 || index < 0 || index >= queue.length || from === index) return;
        queue.splice(index, 0, queue.splice(from, 1)[0]);
        render(queue);
    }
    function render(queue) {
        const key = queue.map(item => item.id).join(",");
        if (key === shown) return;
        shown = key;
        release();
        const chat = current, focused = document.activeElement;
        const focusedRow = focused?.closest(".queued-turn");
        const focusedIndex = [...list.children].indexOf(focusedRow);
        panel.hidden = !queue.length;
        title.textContent = queue.length ? t("Queued messages · {count}").replace("{count}", queue.length) : "";
        list.replaceChildren(...queue.map((item, index) => {
            const row = node("li", "", "queued-turn");
            row.dataset.turnId = item.id;
            const grip = node("button", "", "queue-grip");
            grip.type = "button";
            grip.disabled = queue.length < 2;
            grip.title = grip.ariaLabel = t(label).replace("{position}", index + 1);
            grip.innerHTML = '<svg viewBox="0 0 14 16" aria-hidden="true"><circle cx="4" cy="3" r="1.2"/><circle cx="10" cy="3" r="1.2"/><circle cx="4" cy="8" r="1.2"/><circle cx="10" cy="8" r="1.2"/><circle cx="4" cy="13" r="1.2"/><circle cx="10" cy="13" r="1.2"/></svg>';
            const position = node("span", `${index + 1}.`, "queued-position");
            position.setAttribute("aria-hidden", "true");
            const body = node("div", "", "queued-body");
            const text = node("span", item.text || t("Attachments only"), "queued-text");
            text.title = item.text;
            body.append(text);
            if (item.attachments.length) {
                const names = item.attachments.map(file => file.name).join(" · ");
                const files = node("span", names, "queued-files");
                files.title = names;
                body.append(files);
            }
            const remove = node("button", "×", "queue-remove");
            remove.type = "button";
            remove.title = remove.ariaLabel = t("Remove queued message {position}").replace("{position}", index + 1);
            remove.onclick = () => {
                if (chat !== current || chat.deleted || !turnQueue(chat, false).includes(item)) return;
                consumeQueuedMessage(chat, item);
                if ($("#message").textContent === t("The message queue is full.")) $("#message").textContent = "";
                update();
                void drainTurnQueue(chat);
            };
            row.append(grip, position, body, remove);
            return row;
        }));
        if (focusedIndex >= 0) {
            const sameRow = [...list.children].find(row => row.dataset.turnId === focusedRow.dataset.turnId);
            const nextRow = list.children[Math.min(focusedIndex, list.children.length - 1)];
            const grip = focused.matches(".queue-grip") && sameRow?.querySelector(".queue-grip:not(:disabled)");
            (grip || (sameRow || nextRow)?.querySelector(".queue-remove") || input).focus();
        }
    }
    function release() {
        if (!drag) return;
        const state = drag;
        drag = null;
        cancelAnimationFrame(state.frame);
        state.row.classList.remove("is-dragging");
        state.target?.classList.remove("drop-before", "drop-after");
        if (list.hasPointerCapture(state.pointer)) list.releasePointerCapture(state.pointer);
        return state;
    }
    function paintTarget() {
        const {x, y, from} = drag;
        const bounds = list.getBoundingClientRect(), rows = [...list.children];
        let to = from;
        if (x >= bounds.left && x <= bounds.right && y >= bounds.top && y <= bounds.bottom) {
            const index = rows.findIndex(row => y < row.getBoundingClientRect().bottom);
            to = index < 0 ? rows.length - 1 : index;
        }
        if (drag.to === to) return;
        drag.target?.classList.remove("drop-before", "drop-after");
        drag.to = to;
        drag.target = to === from ? null : rows[to];
        drag.target?.classList.add(to < from ? "drop-before" : "drop-after");
    }
    function scrollDrag() {
        const bounds = list.getBoundingClientRect();
        const {x, y} = drag;
        if (x >= bounds.left && x <= bounds.right && y >= bounds.top && y <= bounds.bottom) {
            const edge = 18, before = list.scrollTop;
            if (y < bounds.top + edge) list.scrollTop -= 6;
            else if (y > bounds.bottom - edge) list.scrollTop += 6;
            if (list.scrollTop !== before) paintTarget();
        }
        drag.frame = requestAnimationFrame(scrollDrag);
    }
    function finish(commit) {
        const state = release();
        if (!state) return;
        if (commit) move(state.chat, state.row.dataset.turnId, state.to);
        void drainTurnQueue(state.chat);
    }
    list.onpointerdown = event => {
        const grip = event.target.closest(".queue-grip");
        if (!grip || grip.disabled || event.button !== 0 || drag) return;
        const row = grip.closest(".queued-turn"), from = [...list.children].indexOf(row);
        event.preventDefault();
        grip.focus({preventScroll:true});
        drag = {row, chat:current, pointer:event.pointerId, from, to:from, startY:event.clientY};
        list.setPointerCapture(event.pointerId);
    };
    list.onpointermove = event => {
        if (drag?.pointer !== event.pointerId) return;
        drag.x = event.clientX;
        drag.y = event.clientY;
        if (!drag.frame && Math.abs(drag.y - drag.startY) >= 4) {
            drag.row.classList.add("is-dragging");
            drag.frame = requestAnimationFrame(scrollDrag);
        }
        if (drag.frame) paintTarget();
    };
    list.onpointerup = event => {
        if (drag?.pointer !== event.pointerId) return;
        if (drag.frame) {
            drag.x = event.clientX;
            drag.y = event.clientY;
            paintTarget();
        }
        finish(true);
    };
    list.onpointercancel = list.onlostpointercapture = event => {
        if (drag?.pointer === event.pointerId) finish(false);
    };
    list.onkeydown = event => {
        const row = event.target.closest(".queued-turn");
        if (!row || !event.target.matches(".queue-grip") || drag || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        const index = [...list.children].indexOf(row);
        move(current, row.dataset.turnId, index + (event.key === "ArrowUp" ? -1 : 1));
        void drainTurnQueue(current);
    };
    document.addEventListener("keydown", event => { if (event.key === "Escape") finish(false); });
    window.addEventListener("blur", () => finish(false));
    return {render, holding:chat => drag?.chat === chat};
})();
let chats = [], current = null;
let vectorKey = "", defaultVector = "";
function vectorFor(chat) {
    return vectorKey && chat?.control_vector === vectorKey ? {control_vector:vectorKey} : {};
}
let workspace, folderOwner;
const folderScope = (chat = current) => ({owner:folderOwner, conversation:chat.id, project:chat.project?.id,
    chat:!chat.roleplay && !chat.ticket});
function node(tag, text, css) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (css) el.className = css;
    return el;
}
async function request(path, body, keepalive = false, resultChat = "") {
    const res = await fetch(path, {
        method: body ? "POST" : "GET",
        headers: {Authorization: `Bearer ${key}`, "Content-Type": "application/json",
            ...(resultChat ? {"X-Chat-Id":resultChat} : {})},
        body: body && JSON.stringify(body), redirect:"error", keepalive,
        signal: AbortSignal.timeout(path === "/chat" || path === "/task-resume" ? 1860000 :
            path === "/jobs" && body?.action === "polish" ? 900000 : path === "/model-memory" ? 330000 :
            path === "/resources" && body?.action === "choose" ? 50000 :
            path === "/image-api" && body?.action === "models" ? 20000 :
            path === "/conversations" || path === "/skills" || path === "/jobs" || path.startsWith("/result/") ||
            path.startsWith("/original/") ? 90000 : 10000)
    });
    if (!res.ok) {
        const {error} = await res.json();
        throw Object.assign(new Error(error.code), {status:res.status, diagnostic:error.diagnostic});
    }
    return res;
}
const memoryButton = $("#modelMemory");
let memoryState = "", memoryPending = false, memoryRevision = 0;
function showMemory() {
    memoryButton.hidden = !memoryState;
    memoryButton.disabled = !connected || !!active || memoryPending || !["asleep","loaded"].includes(memoryState);
    memoryButton.textContent = t(({asleep:"Wake model", sleeping:"Sleeping…", waking:"Waking…"})[memoryState] || "Sleep GPU");
    memoryButton.title = t(({idle:"Model not loaded", asleep:"The model is asleep. Restore it to VRAM.",
        loaded:"Release VRAM and keep the model in RAM. The next request wakes it automatically."})[memoryState] || "The model is busy. Try again shortly.");
}
memoryButton.onclick = async () => {
    if (memoryButton.disabled) return;
    const action = memoryState === "asleep" ? "wake" : "sleep";
    memoryPending = true;
    memoryRevision++;
    memoryState = action === "wake" ? "waking" : "sleeping";
    showMemory();
    try {
        memoryState = (await (await request("/model-memory", {action})).json()).state;
    } catch (error) {
        memoryState = "unknown";
        $("#message").textContent = errors[error.message] || errors.memory_failed;
    } finally {
        memoryPending = false;
        showMemory();
        void checkConnection();
    }
};
function update() {
    showMemory();
    messages.classList.toggle("history-busy", !!active || reading || !!current?.background);
    const queue = current ? turnQueue(current, false) : [];
    turnQueueView.render(queue);
    const canQueue = !!input.value.trim() || !!pending.length;
    $("#send").disabled = !connected || reading || stopping || (!active && !canQueue);
    const willQueue = canQueue && (active || queue.length);
    $("#send").textContent = willQueue ? "↗" : active ? "■" : "↑";
    $("#send").classList.toggle("is-stop", !!active);
    $("#send").ariaLabel = willQueue ? t("Queue message") : active ? t("Stop") : t("Send");
    for (const el of document.querySelectorAll("#attach,#think,#effort,#create,#files button,#ideas button")) {
        el.disabled = !current || !!active || reading || (el.id === "attach" && !!current.ticket);
    }
    for (const el of document.querySelectorAll("#plan,#pickWorkflow")) el.inert = !!active || reading;
    window.syncImageDraftButton?.();
    for (const el of document.querySelectorAll("#new,#promptOpen,body>aside .chat-row button")) el.disabled = reading || !current;
    $("#rpQuick").disabled = $("#rpNew").disabled = !connected || reading || !current;
    skillDesk.sync();
    storyInput.controls();
    controls.sync();
    projectList.sync();
    const stream = streams.get(current);
    $("#status").textContent = stopping ? t("Stopping") : stream?.commandCard?.classList.contains("task-question") ? t("Waiting for your reply") :
        stream?.commandCard ? t("Awaiting confirmation") :
        stream?.live?.name === "run_command" ? t("Running command") :
        active ? t("Working") : connected ? t(remote ? "API model" :
            ({loading:"Loading model", waiting:"Waiting for GPU", loaded:"Model loaded",
              asleep:"Asleep", waking:"Waking…", sleeping:"Sleeping…", idle:"Model not loaded"})[modelState] || "Local model") :
            t("Disconnected");
    if (current?.roleplay && !stopping && active) roleplay.progress(streams.get(current));
    messageRetry.hidden = !current?.retryPrompt || !!active || reading || !!current.roleplay || !!current.ticket;
}
async function trackLoad(id, row) {
    if (active !== id || !row.isConnected || stopping || streams.get(current)?.started) return;
    try {
        const status = await (await request("/position", {request_id:id, chat:current.id})).json();
        if (active !== id || !row.isConnected || stopping || streams.get(current)?.started) return;
        const stream = streams.get(current);
        const stages = {preparing:"Preparing request", video_sampling:"Reading video", queued:"Queued", gpu_wait:"Waiting for GPU",
            loading:"Loading model", first_output:"Waiting for output", streaming:"Receiving output",
            tool:"Running tool", saving:"Saving chat", connection:"Connecting to Agent", interrupted:"Interrupted"};
        const stage = stages[status.stage];
        if (status.position) {
            $("#status").textContent = `${t("Queued")} · ${status.position}`;
            stream.status = t("Another conversation is using the model. Your message is queued.");
        } else if (stage) {
            $("#status").textContent = t(stage);
            stream.status = t(stage);
        } else if (status.state === "waiting") {
            $("#status").textContent = t("Waiting for Studio");
            stream.status = t("Studio is using the GPU. This request will continue automatically.");
        } else if (status.state === "loading") {
            $("#status").textContent = t("Loading model");
            stream.status = t("Preparing the model. The first load can take a few minutes.");
        } else if (status.state === "generating") {
            $("#status").textContent = t("Generating");
            stream.status = t("Generating");
        }
        transcript.refresh(stream, true);
    } catch { /* The chat request reports its own connection errors. */ }
    setTimeout(() => trackLoad(id, row), 1500);
}
function files() {
    $("#files").replaceChildren();
    pending.forEach((entry, i) => {
        const label = entry.type === "video" ? t("Video") : entry.type === "audio" ? t("Audio") :
            entry.type === "image" || entry.url || entry.job || entry.local ? t("Image") : "";
        const button = node("button", `${i+1}. ${label ? label + " · " : ""}${entry.name}  ×`);
        button.type = "button";
        button.title = t("Attached to the next message. Click to remove.");
        button.onclick = () => { pending.splice(i, 1); attachmentsChanged(); };
        $("#files").append(button);
    });
    update();
}
function sources(attachments = pending) {
    return attachments.filter(x => x.url || x.job || x.local).map(x =>
        x.job ? {job:x.job,index:x.index} : x.local ? {local:x.local} : {url:x.url});
}
function turnAttachments(turn) {
    const entries = [...(turn.media || []).filter(item => item.local || item.job), ...(turn.documents || [])];
    const ordered = (turn.names || []).flatMap(name => {
        const index = entries.findIndex(item => item.name === name);
        return index < 0 ? [] : entries.splice(index, 1);
    });
    return ordered.concat(entries).map(item => ({...item}));
}
function setComposerAttachments(chat, attachments) {
    chat.attachments = attachments;
    if (chat === current) pending = attachments;
    archive.rememberAttachments(chat);
}
function attachmentsChanged() {
    files();
    archive.attachments(current);
    window.syncCreationInputs?.();
}
const seconds = ms => `${(ms/1000).toFixed(2)} s`;
function contextLabel(m) {
    if (!m?.context || m.prompt == null || m.output == null) return "";
    return `${t("Context")} ${((m.prompt + m.output) * 100 / m.context).toFixed(1)}%`;
}
function showUsage(chat) {
    if (current !== chat) return;
    const stream = streams.get(chat);
    const m = stream?.liveMetrics;
    if (m) {
        const ms = m.elapsed_ms + performance.now() - stream.liveSince;
        const label = m.first_ms == null ? t("Waiting for output") : `${t("First output")} ${seconds(m.first_ms)}`;
        $("#usage").textContent = [m.output > 0 ? `${m.output} tokens` : label, seconds(ms)].join(" · ");
    } else {
        const last = stream?.answer || chat.turns.findLast(row => !row.job && !row.jobInput);
        $("#usage").textContent = last?.metrics ? contextLabel(last.metrics) : chat.usage || "";
    }
}
function metricDetails(m) {
    const details = node("details", "", "inference-stats");
    const summary = [];
    if (m.output != null) summary.push(`${m.output} tokens`);
    if (m.decode_tps > 0) summary.push(`${t("Decode")} ${m.decode_tps} tok/s`);
    else if (m.average_tps > 0) summary.push(`${t("Request average")} ${m.average_tps} tok/s`);
    if (m.first_ms != null) summary.push(`${t("First output")} ${seconds(m.first_ms)}`);
    if (!summary.length) summary.push(t("Inference details"));
    const head = node("summary", summary.join(" · "));
    head.title = t("Inference details");
    const lines = [];
    if (m.calls > 1) lines.push([`${m.calls} ${t("model calls")}`, m.sum_output != null && `${t("Total output")} ${m.sum_output}`,
        `${t("Total inference")} ${seconds(m.sum_ms)}`].filter(Boolean).join(" · "));
    lines.push([t("Latest call"), m.prompt != null && `${t("Input tokens")} ${m.prompt}`,
        m.output != null ? `${t("Output tokens")} ${m.output}` : t("Token usage unavailable"),
        m.cached != null && `${t("Cached tokens")} ${m.cached}`].filter(Boolean).join(" · "));
    if (contextLabel(m)) lines.push(`${contextLabel(m)} · ${(m.prompt + m.output).toLocaleString()} / ${m.context.toLocaleString()}`);
    lines.push([`${t("Queue")} ${seconds(m.wait_ms)}`, m.load_ms != null && `${t("Model preparation")} ${seconds(m.load_ms)}`,
        `${t("Inference")} ${seconds(m.elapsed_ms)}`].filter(Boolean).join(" · "));
    const rates = [m.prefill_tps > 0 && `${t("Prefill")} ${m.prefill_tps} tok/s`,
        m.decode_tps > 0 && `${t("Decode")} ${m.decode_tps} tok/s`,
        m.average_tps > 0 && `${t("Request average")} ${m.average_tps} tok/s`,
        m.drafted > 0 && m.accepted != null && `${t("Drafts accepted")} ${m.accepted}/${m.drafted}`];
    if (rates.some(Boolean)) lines.push(rates.filter(Boolean).join(" · "));
    lines.push(t("First output includes reasoning or tool calls. Request average includes prefill. Queue, loading and tools are timed separately."));
    details.append(head, ...lines.map(line => node("div", line)));
    return details;
}
const storyPhases = {actor:"Character reply", speaker:"Speaker selection", director:"Story update",
    numeric:"Story values", memory:"Story memory", proxy:"Player draft", continuity:"Continuity check",
    outline:"Story outline", visual:"Scene image proposal"};
function diagnosticMessage(info) {
    const phase = storyPhases[info?.roleplay_phase];
    const code = info?.code === "incomplete" && ["length","max_tokens","max_output_tokens"].includes(info.finish)
        ? "output_limit" : info?.code;
    return [phase && t(phase), errors[code] || t("Incomplete response")].filter(Boolean).join(" · ");
}
function failureDetails(info) {
    const phases = {preparing:"Preparing request", queued:"Queued", gpu_wait:"Waiting for GPU",
        loading:"Loading model", first_output:"Waiting for output", streaming:"Receiving output",
        tool:"Running tool", saving:"Saving chat", connection:"Connecting to Agent", interrupted:"Interrupted"};
    const operations = {prepare:"Preparing model files", start:"Starting engine", load:"Requesting model load",
        status:"Reading engine status", wake:"Waking model", chat:"Sending model request", stream:"Reading model stream"};
    const details = node("details", "", "turn-diagnostic");
    const reason = diagnosticMessage(info);
    const lines = [reason, [
        Object.hasOwn(phases, info.stage) && t(phases[info.stage]),
        Object.hasOwn(operations, info.operation) && t(operations[info.operation]),
        Number.isFinite(info.elapsed_ms) && `${t("Total time")} ${seconds(info.elapsed_ms)}`,
        Number.isFinite(info.stage_ms) && `${t("Time in stage")} ${seconds(info.stage_ms)}`
    ], [
        ({strata:"Strata", llamacpp:"llama.cpp", api:"API"})[info.engine],
        info.runtime,
        info.mode === "shared" ? t("Shared inference") : info.mode === "independent" && t("Independent inference"),
        info.context && `${t("Context")} ${info.context}`,
        info.call > 0 && `${t("Model call")} ${info.call}`
    ], [
        info.first_ms != null && `${t("First output")} ${seconds(info.first_ms)}`,
        info.last_ms != null && `${t("Last output")} ${seconds(info.last_ms)}`,
        info.finish && `finish_reason=${info.finish}`, info.max_tokens && `max_tokens=${info.max_tokens}`,
        info.output_chars != null && t("Reply characters: {n}").replace("{n}", info.output_chars),
        info.attempt && t("Attempt {n}").replace("{n}", info.attempt)
    ], [
        info.code, info.kind && info.kind !== "HarnessStopped" && info.kind,
        info.http && `HTTP ${info.http}`, info.errno && `errno ${info.errno}`
    ], [
        info.started_ms && new Date(info.started_ms).toLocaleString(),
        info.request && `${t("Request ID")} ${info.request}`
    ]].map(line => Array.isArray(line) ? line.filter(Boolean).join(" · ") : line).filter(Boolean);
    const summary = node("summary", reason);
    summary.append(node("span", t("Diagnostic details")));
    details.append(summary, ...lines.slice(1).map(line => node("div", line)),
        transcript.copyButton(lines.join("\n"), t("Copy diagnostics"), true));
    return details;
}
function render(item) {
    if (item.job && window.jobCard) return window.jobCard(item);
    const row = node("div", "", `turn ${item.role}`);
    if (current?.roleplay && item.role === "assistant") row.dataset.speaker = item.speakerName || current.roleplay.character.name;
    if (current?.roleplay) storyDesk.decorateMessage(current, item, row);
    if (item.names?.length) row.append(node("div", item.names.join(" · "), "trace"));
    const stream = streams.get(current);
    if (item.role === "assistant") transcript.mount(row, item, stream?.answer === item ? stream : null);
    else row.append(node("span", item.text));
    if (stream?.answer !== item) {
        if (item.diagnostic) row.append(failureDetails(item.diagnostic));
        else if (item.incomplete) row.append(node("div", t("Incomplete response"), "trace"));
        messageActions.mount(current, item, row);
    }
    if (item.creation?.creation_request && !item.incomplete && item.creation.creation_issue !== "creation_read_only") {
        const recovery = node("button", t("Open creation settings"), "creation-recovery");
        recovery.type = "button";
        recovery.onclick = () => window.openCreation(item.creation.creation_request, item.creation.video, item.creation.creation_issue);
        row.append(recovery);
    }
    if (item.metrics?.elapsed_ms != null && !item.incomplete) row.append(metricDetails(item.metrics));
    if (item.story_pending) row.append(node("div", t("Dialogue saved without a story update. The last confirmed notes still apply."), "trace"));
    if (item.castDraft && !item.incomplete && !current.roleplay && !current.ticket) {
        const review = node("button", t("Review cast drafts") + ` · ${item.castDraft.characters.length}`, "cast-review");
        review.onclick = () => castDesk.review(item.castDraft);
        row.append(review);
    }
    if (current?.roleplay && !item.incomplete && !item.failed && !item.jobInput) storyDesk.actions(current, item, row);
    return row;
}
function navigation() {
    const groups = projectList.begin();
    const privateList = $("#rpPrivate div");
    privateList.replaceChildren();
    for (const entry of chats) {
        const stream = streams.get(entry);
        const card = stream?.commandCard;
        const question = card?.classList.contains("task-question") || entry.background?.phase === "question";
        const waiting = question || !!card || !!entry.background?.waiting;
        const running = !waiting && (!!stream || !!entry.background);
        const label = entry.background_notice && !entry.background ? `${t("Background task completed")} · ` :
            question ? `${t("Waiting for your reply")} · ` :
            waiting ? `${t("Awaiting confirmation")} · ` :
            entry.background && !stream ? `${t("Running in background")} · ` : "";
        const title = entry.name || entry.title || entry.turns[0]?.text?.slice(0,120) ||
            entry.draft?.slice(0,120) || t("New chat");
        const button = node("button");
        if (waiting) {
            const notice = node("span", "", "chat-waiting");
            notice.setAttribute("aria-hidden", "true");
            button.append(notice);
            button.setAttribute("data-state", question ? "question" : "waiting");
        } else if (running) {
            const spinner = node("span", "", "chat-running");
            spinner.setAttribute("aria-hidden", "true");
            button.append(spinner);
            button.setAttribute("aria-busy", "true");
            button.setAttribute("data-state", "running");
        }
        const text = node("span", label + title, "chat-title");
        button.append(text);
        if (entry.error) {
            const issue = node("span", "!", "chat-error");
            issue.setAttribute("aria-label", t("Not saved. Keep this window open and retry."));
            button.prepend(issue);
        }
        button.setAttribute("aria-current", String(entry === current));
        button.onclick = () => archive.choose(entry);
        const row = node("div", "", "chat-row"), more = node("button", "…", "chat-more");
        more.setAttribute("aria-haspopup", "dialog");
        more.ariaLabel = `${t("Chat options")} · ${button.textContent}`;
        more.title = t("Chat options");
        more.onclick = () => archive.manage(entry, button.textContent);
        row.append(button, more);
        if (entry.ticket) privateList.append(row);
        else groups.add(entry, row, button.textContent);
    }
    groups.render();
    $("#rpPrivate").hidden = !privateList.childElementCount;
}
function show(chat) {
    if (reading) return;
    chat.id ??= crypto.randomUUID();
    if (chat !== current || chat.roleplay || chat.ticket) $("#dismiss").onclick?.();
    current = chat;
    window.showGenerationGrants?.();
    archive.selected(chat);
    explorer.select(chat);
    workspace?.sync();
    projectList.selected(chat);
    projects.sync();
    const stream = streams.get(chat);
    active = stream?.id || null;
    stopping = !!stream?.stopping;
    $("aside").classList.remove("open");
    navigation();
    window.orderJobCards?.(chat);
    const visible = chat.roleplay ? chat.turns.slice(-80) : chat.turns;
    messages.replaceChildren(...visible.map(render));
    window.layoutIllustrations?.(chat);
    if (stream) {
        stream.row = messages.children[visible.indexOf(stream.answer)];
        transcript.clock(stream);
        if (!stream.started) setTimeout(() => trackLoad(stream.id, stream.row), 200);
    }
    roleplay.show(chat);
    $("#empty").hidden = !!chat.turns.length || !!chat.roleplay;
    $("#scroll").scrollTop = $("#scroll").scrollHeight;
    $("#message").textContent = chat.notice || "";
    messageRetry.hidden = !chat.retryPrompt || !!active || reading || !!chat.roleplay || !!chat.ticket;
    showUsage(chat);
    window.refreshMissions?.(chat);
    $("#think").setAttribute("aria-pressed", String(!!chat.thinking));
    selectEffort(chat);
    $("#nextStep").value = chat.followup || "";
    syncResultOptions();
    input.value = chat.draft || "";
    input.style.height = "auto";
    pending = chat.attachments ??= [];
    files();
    input.focus();
    if (!stream && turnQueue(chat, false).length) queueMicrotask(() => drainTurnQueue(chat));
}
function newChat() {
    if (current && !current.name && !current.revision && !current.turns.length && !current.draft && !current.followup
        && !current.attachments?.length && !workspace?.attachment() && !current.saving && !current.dirty
        && current.system_prompt === archive.defaultPrompt && !current.thinking && !current.reasoning_effort
        && (current.control_vector || "") === defaultVector
        && (!current.result_mode || current.result_mode === "off") && !current.image_size && current.direct_image === undefined
        && !current.skill_names?.length && !current.skill_auto && !current.roleplay && !current.goal
        && controls.policy(current) === "ask") return show(current);
    const chat = {id:crypto.randomUUID(), turns:[], system_prompt:archive.defaultPrompt, control_vector:defaultVector};
    chats.unshift(chat);
    show(chat);
}
$("#new").onclick = newChat;
for (const idea of document.querySelectorAll("#ideas button")) {
    idea.onclick = () => {
        input.value = idea.textContent;
        input.oninput();
        input.focus();
    };
}
$("#menu").onclick = () => $("aside").classList.toggle("open");
$("#scroll").onclick = () => $("aside").classList.remove("open");
$("#think").onclick = () => {
    current.thinking = !current.thinking;
    $("#think").setAttribute("aria-pressed", String(current.thinking));
    archive.save(current);
};
const effortPicker = $("#effort");
function selectedEffort(chat) {
    const has = level => Array.from(effortPicker.options).some(o => o.value === level);
    if (has(chat.reasoning_effort)) return chat.reasoning_effort;
    if (!chat.reasoning_effort && chat.thinking) {
        if (remote && has("medium")) return "medium";
        if (has("on")) return "on";
    }
    return remote ? "auto" : "none";
}
function selectEffort(chat) {
    effortPicker.value = selectedEffort(chat);
}
function setupEffort(data) {
    const labels = {auto:"Thinking: default", none:"Thinking: off", on:"Thinking: on", low:"Thinking: low",
        medium:"Thinking: medium", high:"Thinking: high", xhigh:"Thinking: very high", max:"Thinking: max"};
    const levels = (data.reasoning_efforts || []).filter(level => Object.hasOwn(labels, level));
    $("#think").hidden = remote || !!levels.length;
    effortPicker.hidden = !levels.length;
    if (remote) levels.unshift("auto");
    effortPicker.replaceChildren(...levels.map(level => new Option(t(labels[level]), level)));
    effortPicker.title = t(remote ? "Default follows the API service. Other levels apply to replies in this chat." : "Thinking effort");
    if (current) selectEffort(current);
}
effortPicker.onchange = () => {
    current.reasoning_effort = effortPicker.value;
    archive.save(current);
};
function effortFor(chat) {
    return {...vectorFor(chat), ...(!remote && effortPicker.hidden ? {} : {reasoning_effort:selectedEffort(chat)})};
}
function resultOptions(chat) {
    const mode = chat.result_mode || "off";
    return {result_mode:mode, followup:mode === "off" ? "" : (chat.followup || "").trim(),
        ...projectOutputs.destination(chat)};
}
function syncResultOptions() {
    const mode = current?.result_mode || "off";
    const canImprove = vision && $("#medium").value !== "audio_to_music";
    $("#autoReview").checked = mode !== "off";
    $("#autoImprove").checked = canImprove && mode === "improve";
    $("#autoImprove").disabled = !canImprove;
    $("#reviewScope").textContent = t(!vision ? "Text model: summary only" :
        !canImprove ? "Audio: summary only" : "This chat");
    $("#nextStep").hidden = mode === "off";
}
$("#autoReview").onchange = event => {
    current.result_mode = event.target.checked ? "review" : "off";
    syncResultOptions();
    archive.save(current);
};
$("#autoImprove").onchange = event => {
    current.result_mode = event.target.checked ? "improve" : "review";
    syncResultOptions();
    archive.save(current);
};
$("#nextStep").oninput = () => { current.followup = $("#nextStep").value; archive.edit(current); };
$("#attach").onclick = () => $("#upload").click();
$("#attach").title = t("Add images, video, audio or documents. You can also drop files here.");
const voiceInput = $("#voiceInput");
const voiceStatus = $("#voiceStatus");
const speechDialog = $("#speechDialog");
const speechSettings = $("#speechSettings");
const speechModel = $("#speechModel");
const speechSetupStatus = $("#speechSetupStatus");
const speechDownload = $("#speechDownload");
const speechTitle = $("#speechTitle");
const speechModelLabel = $("#speechModelLabel");
const speechClose = $("#speechClose");
if (voiceInput) voiceInput.textContent = t("Voice input");
if (speechSettings) speechSettings.textContent = t("Voice setup");
if (speechTitle) speechTitle.textContent = t("Voice input setup");
if (speechModelLabel) speechModelLabel.textContent = t("Speech model");
if (speechDownload) speechDownload.textContent = t("Download model");
if (speechClose) speechClose.textContent = t("Close");
let speechCatalog = null;
async function loadSpeechCatalogStatus() {
    const response = await fetch("/speech-model-status", {
        headers: {Authorization: `Bearer ${key}`},
        signal: AbortSignal.timeout(10000)
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload?.error?.code || "speech_status_failed");
    speechCatalog = payload;
    return payload;
}
async function loadSpeechCatalog() {
    const response = await fetch("/speech-models", {
        headers: {Authorization: `Bearer ${key}`},
        signal: AbortSignal.timeout(30000)
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload?.error?.code || "speech_catalog_failed");
    speechCatalog = payload;
    const models = payload.models?.items || [];
    speechModel.replaceChildren(...models.map(item => {
        const option = new Option(`${item.label}${item.ready ? ` · ${t("Ready")}` : ""}`, item.id);
        option.disabled = !item.files_available;
        return option;
    }));
    speechModel.value = payload.models?.selected_model_id || models[0]?.id || "";
    const runtime = payload.runtime || {};
    const selected = models.find(item => item.id === speechModel.value);
    speechSetupStatus.textContent = runtime.runtime_deferred
        ? (selected?.ready ? t("Model is ready. Runtime will be checked when voice input starts.") :
            t("Choose a model and download it. Runtime will be checked when voice input starts."))
        : runtime.runtime_ready
            ? (selected?.ready ? t("Runtime and selected model are ready.") :
                t("Runtime ready. Download the selected model to enable voice input."))
            : t("Restart Studio to install the voice runtime automatically.");
    speechDownload.disabled = !selected || !!selected.ready || !selected.files_available;
    return payload;
}
speechSettings?.addEventListener("click", async () => {
    speechDialog?.showModal();
    speechSetupStatus.textContent = t("Checking local speech runtime…");
    try { await loadSpeechCatalog(); }
    catch (_) { speechSetupStatus.textContent = t("Could not read the local speech catalog."); }
});
speechModel?.addEventListener("change", () => {
    const item = (speechCatalog?.models?.items || []).find(row => row.id === speechModel.value);
    speechDownload.disabled = !item || !!item.ready || !item.files_available;
});
speechDownload?.addEventListener("click", async () => {
    const modelId = speechModel.value;
    if (!modelId) return;
    speechDownload.disabled = true;
    speechSetupStatus.textContent = t("Adding the model files to the download queue…");
    try {
        const response = await fetch("/speech-model-download", {
            method: "POST", headers: {"Authorization": `Bearer ${key}`, "Content-Type": "application/json"},
            body: JSON.stringify({model_id: modelId}), signal: AbortSignal.timeout(30000)
        });
        if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            const error = payload?.error || {};
            throw new Error(error.details || error.code || "speech_model_download_failed");
        }
        speechSetupStatus.textContent = t("Download queued. This panel will update when it is ready.");
        const poll = async () => {
            try {
                const payload = await loadSpeechCatalogStatus();
                const item = (payload.models?.items || []).find(row => row.id === modelId);
                const downloads = payload.models?.downloads || [];
                const failed = downloads.find(row =>
                    String(row.task_id || "").startsWith(`asr/${modelId}/`) &&
                    String(row.status || "") === "error");
                const active = downloads.filter(row =>
                    String(row.task_id || "").startsWith(`asr/${modelId}/`) &&
                    String(row.status || "") !== "done");
                const current = active.find(row => String(row.status || "") === "downloading") || active[0];
                if (failed) {
                    speechSetupStatus.textContent = `${t("Model download failed")}: ${failed.error || t("Try again.")}`;
                    speechDownload.disabled = false;
                } else if (!item?.ready) {
                    if (current) {
                        const percent = Number(current.percent);
                        speechSetupStatus.textContent = Number.isFinite(percent) && percent > 0
                            ? `${t("Downloading")} ${current.file_name || t("model")} · ${percent.toFixed(0)}%`
                            : t("Preparing model download…");
                    }
                    window.setTimeout(poll, 2000);
                } else {
                    speechSetupStatus.textContent = t("Model ready. You can use voice input now.");
                }
            } catch (_) { window.setTimeout(poll, 3000); }
        };
        window.setTimeout(poll, 1500);
    } catch (error) {
        speechSetupStatus.textContent =
            `${t("Model download could not be started")}: ${error?.message || t("unknown error")}`;
        speechDownload.disabled = false;
    }
});
if (voiceInput && window.SimpAISpeechInput) {
    window.SimpAISpeechInput.bind({
        button: voiceInput,
        t,
        setStatus: value => {
            if (voiceStatus) voiceStatus.textContent = value || "";
        },
        errorText: error => errors[error?.name] || errors[error?.message] ||
            t("Voice input failed. Check the speech model."),
        transcribe: async (blob, metadata) => {
            const response = await fetch("/transcribe", {
                method: "POST",
                headers: {
                    Authorization: `Bearer ${key}`,
                    "Content-Type": blob.type || "audio/webm",
                    "X-File-Name": metadata.filename,
                    "X-Speech-Language": stage.__lang === "cn" ? "Chinese" : ""
                },
                body: blob,
                signal: AbortSignal.timeout(180000)
            });
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                throw Object.assign(new Error(payload?.error?.code || "speech_transcription_failed"),
                    { diagnostic: payload?.error?.diagnostic });
            }
            return response.json();
        },
        onText: text => {
            const currentText = String(input.value || "").trimEnd();
            input.value = currentText ? `${currentText}\n${text}` : text;
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.focus();
            update();
        }
    });
}
async function composerImage(bitmap, name, chat) {
    const width = bitmap.naturalWidth || bitmap.width, height = bitmap.naturalHeight || bitmap.height;
    const ratio = Math.min(1, 1600 / Math.max(width, height));
    const canvas = node("canvas");
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve, reject) => canvas.toBlob(value => value ? resolve(value) : reject(new Error(errors.invalid_media)), "image/webp", 0.85));
    const res = await fetch("/references", {method:"POST", body:blob, redirect:"error",
        headers:{Authorization:"Bearer " + key, "Content-Type":"image/webp", "X-Chat-Id":encodeURIComponent(chat.id),
            "X-File-Name":encodeURIComponent(name.slice(0, 160))}, signal:AbortSignal.timeout(90000)});
    const data = await res.json();
    if (!res.ok) throw new Error(errors[data.error?.code] || errors.invalid_media);
    return {name, local:data.local, type:"image"};
}
const referenceMimes = {mp4:"video/mp4", webm:"video/webm", mov:"video/quicktime", mkv:"video/x-matroska",
    wav:"audio/wav", mp3:"audio/mpeg", flac:"audio/flac", ogg:"audio/ogg", m4a:"audio/mp4", weba:"audio/webm"};
async function stageReference(file, type, chat) {
    if (type === "image") {
        const bitmap = await createImageBitmap(file);
        try { return await composerImage(bitmap, file.name, chat); }
        finally { bitmap.close(); }
    }
    const ext = file.name.split(".").pop().toLowerCase();
    const mime = ext === "webm" && file.type === "audio/webm" ? file.type : referenceMimes[ext];
    const res = await fetch("/references", {method:"POST", body:file, redirect:"error",
        headers:{Authorization:`Bearer ${key}`, "Content-Type":mime, "X-Chat-Id":encodeURIComponent(chat.id),
            "X-File-Name":encodeURIComponent(file.name.slice(0,160))}, signal:AbortSignal.timeout(90000)});
    const data = await res.json();
    if (!res.ok) throw new Error(errors[data.error?.code] || errors.invalid_media);
    return {name:file.name, local:data.local, type:data.type};
}
function attachmentBlock() {
    if (!current || active || reading) return t("Wait for the current task before adding files.");
    if (current.ticket) return t("Attachments are unavailable in this chat.");
    if (pending.length >= 4) return t("Attach up to four files at a time.");
    return "";
}
async function addAttachments(selected, valid = () => true) {
    const blocked = attachmentBlock();
    if (blocked) {
        $("#message").textContent = blocked;
        return blocked;
    }
    const chat = current;
    const entries = [];
    reading = true;
    update();
    $("#message").textContent = "";
    try {
        if (pending.length + selected.length > 4) throw new Error(t("Attach up to four files at a time."));
        for (const file of selected) {
            if (current !== chat || !valid()) return;
            if (chat.roleplay && !/^image\/(?:png|jpeg|webp|gif)$/.test(file.type))
                throw new Error(t("RP chat currently accepts image references only."));
            const ext = file.name.split(".").pop().toLowerCase();
            const mime = ext === "webm" && file.type === "audio/webm" ? file.type :
                Object.hasOwn(referenceMimes, ext) ? referenceMimes[ext] : "";
            if (mime) {
                const type = mime.split("/")[0];
                if (!file.size || file.size > 80 * 1024 * 1024) throw new Error(errors.asset_too_large);
                if ([...pending, ...entries].filter(x => x.type === type).length >= 3) throw new Error(errors.choose_media);
                $("#message").textContent = `${t("Adding reference…")} ${file.name}`;
                entries.push(await stageReference(file, type, chat));
                continue;
            }
            if (file.size > 16 * 1024 * 1024) throw new Error(t("Images and documents must be at most 16 MB each."));
            if (/\.(txt|md|json)$/i.test(file.name)) {
                const text = await file.text();
                if (text.length > 128000) throw new Error(t("Limit each document to 128,000 characters."));
                if (text.includes("\0")) throw new Error(t("This document contains invalid text."));
                entries.push({name:file.name, text, ref:"chat-document:" + crypto.randomUUID()});
            } else if (/^image\/(png|jpeg|webp|gif)$/.test(file.type)) {
                entries.push(await stageReference(file, "image", chat));
            } else throw new Error(t("Select an image, video, audio, TXT, MD or JSON file."));
        }
        if (current === chat && valid()) {
            pending.push(...entries);
            $("#message").textContent = "";
            attachmentsChanged();
        }
    } catch (error) {
        const issue = error instanceof TypeError ? errors.invalid_media : error.message;
        if (current === chat) $("#message").textContent = issue;
        return issue;
    } finally {
        if (current === chat && !valid() && $("#message").textContent.startsWith(t("Adding reference…"))) {
            $("#message").textContent = "";
        }
        reading = false;
        update();
    }
}
$("#upload").onchange = event => {
    const selected = [...event.target.files];
    event.target.value = "";
    void addAttachments(selected);
};
const dropLayer = $("#dropLayer");
let dragTarget = null;
function clearDrop() {
    dragTarget = null;
    dropLayer.hidden = true;
}
for (const name of ["dragenter", "dragover", "drop"]) document.addEventListener(name, event => {
    if (name === "drop") clearDrop();
    const transfer = event.dataTransfer;
    if (!transfer?.types.includes("Files")) return;
    if (document.querySelector("dialog[open]")) {
        clearDrop();
        if (!event.target.closest?.('dialog input[type="file"]')) event.preventDefault();
        return;
    }
    event.preventDefault();
    const blocked = attachmentBlock();
    if (name === "drop") {
        if (blocked) return void ($("#message").textContent = blocked);
        const chat = current;
        void addAttachments([...transfer.files]).then(issue => {
            if (!issue && chat === current && !document.querySelector("dialog[open]")) input.focus();
        });
        return;
    }
    dragTarget = event.target;
    transfer.dropEffect = blocked ? "none" : "copy";
    if (dropLayer.hidden || dropLayer.dataset.blocked !== blocked) {
        dropLayer.dataset.blocked = blocked;
        $("#dropTitle").textContent = blocked || t("Drop to attach to this chat");
        $("#dropTypes").textContent = blocked ? "" : t("Images, video, audio, TXT, MD or JSON · Up to 4 files");
        dropLayer.hidden = false;
    }
});
document.addEventListener("dragleave", event => {
    if (event.target === dragTarget && !event.relatedTarget) clearDrop();
});
document.addEventListener("dragend", clearDrop);
window.addEventListener("blur", clearDrop);
document.addEventListener("keydown", event => { if (event.key === "Escape") clearDrop(); });
input.addEventListener("paste", event => {
    if (!event.clipboardData?.files.length) return;
    event.preventDefault();
    void addAttachments([...event.clipboardData.files]);
});
input.oninput = event => {
    if (current?.retryPrompt) {
        current.retryPrompt = false;
        messageRetry.hidden = true;
    }
    const creating = window.getRoleplayGenerationContext?.(current);
    if (!creating) {
        current.draft = input.value;
        archive.edit(current);
    }
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
    update();
    if (current.roleplay && !creating) storyInput.changed(event);
};
input.onkeydown = event => {
    if (storyInput.keydown(event)) return;
    if (skillDesk.keydown(event)) return;
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        if (active) {
            if (controls.liveCommand()) event.preventDefault();
            else if (input.value.trim() || pending.length) {
                event.preventDefault();
                void sendMessage();
            }
            return;
        }
        event.preventDefault();
        $("form").requestSubmit();
    }
};
messageRetry.onclick = () => {
    if (!current?.retryPrompt || active || reading || !input.value.trim()) return;
    current.retryPrompt = false;
    messageRetry.hidden = true;
    void sendMessage();
};
async function* events(response) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    try {
        while (true) {
            const part = await reader.read();
            if (part.done) break;
            const rows = (buffer + part.value).split("\n");
            buffer = rows.pop();
            for (const row of rows) if (row) yield JSON.parse(row);
        }
    } finally { reader.releaseLock(); }
}
$("form").onsubmit = event => {
    event.preventDefault();
    if (controls.liveCommand()) return;
    if (window.getRoleplayGenerationContext?.(current)) return $("#plan").click();
    return sendMessage();
};
async function sendMessage(autoplayTurn = 0, previous = null, goal = null, queuedMessage = null) {
    if (stopping) return;
    if (!queuedMessage && (active || (!goal && turnQueue(current, false).length)) && (input.value.trim() || pending.length)) {
        if (enqueueCurrentMessage() && !active) void drainTurnQueue(current);
        return;
    }
    if (active) {
        if (queuedMessage) return;
        const id = active;
        const stream = streams.get(current);
        stream.stopping = stopping = true;
        update();
        transcript.refresh(stream, true);
        try { await request("/cancel", {request_id:id, chat:current.id}); }
        catch {
            stream.stopping = false;
            if (active === id) {
                stopping = false;
                update();
                transcript.refresh(stream, true);
                $("#message").textContent = t("Waiting for the model to stop.");
            }
        }
        return;
    }
    if (!connected || reading || (!goal && !queuedMessage && $("#send").disabled)) return;
    current.retryPrompt = false;
    messageRetry.hidden = true;
    let prompt = queuedMessage ? queuedMessage.text || t("Describe the attachments.") :
        input.value.trim() || t("Describe the attachments.");
    if (!goal) goal = controls.command(prompt);
    if (goal === true) return;
    if (!goal && !current.roleplay && !current.ticket) {
        if (/^\/(?:files|文件)$/i.test(prompt)) return resources.command(false);
        if (/^\/(?:workflows?|工作流)(?:\s|$)/i.test(prompt)) return resources.command(true);
    }
    if (goal) {
        if (!workspace) return void ($("#message").textContent = errors.goal_requires_tools);
        if (goal.text.length > 2000) return void ($("#message").textContent = t("Limit the goal to 2,000 characters."));
        prompt = goal.resume ? t("Resume this goal after checking the latest progress:") + " " + goal.text : goal.text;
    }
    if (!goal && !current.ticket && /^\/(?:skills?|技能)(?:\s|$)/i.test(prompt)) return skillDesk.command();
    if (!goal && !current.roleplay && !current.ticket && /^\/(?:cast|选角)(?:\s|$)/i.test(prompt)) {
        return castDesk.command();
    }
    const chat = current, draft = input.value, draftAttachments = pending.slice();
    const canSend = () => chat === current && !chat.deleted && !active && !reading &&
        (queuedMessage ? !turnQueueView.holding(chat) && turnQueue(chat, false)[0] === queuedMessage :
            draft === input.value && draftAttachments.length === pending.length &&
            draftAttachments.every((item, i) => item === pending[i]));
    let savedOutputs = [];
    if (!current.roleplay && workspace) {
        await workspace.ready(folderScope());
        if (!canSend()) return;
        savedOutputs = await projectOutputs.saved(chat, prompt);
        if (!canSend()) return;
        if (projectList.connecting()) return;
        if (current.project && !workspace.attachment()) {
            $("#message").textContent = errors.project_disconnected;
            $("#projectReconnect").focus();
            return;
        }
        if (workspace.hasSelection() && !workspace.attachment()) {
            $("#message").textContent = t("Restore or disconnect the selected folder before using this chat's workspace.");
            return;
        }
    }
    if (!current.roleplay && window.flushJobEdits) {
        if (!await window.flushJobEdits(chat.id) || !canSend()) return;
    }
    const plain = current.turns.filter(t => !t.job && !t.jobInput);
    const previousRows = plain.filter(t => !t.incomplete && !t.failed && !t.awaiting);
    const memory = !current.roleplay && current.memory?.through <= previousRows.length ? current.memory : null;
    const rows = previousRows.slice(current.roleplay ? -127 : memory?.through || 0);
    const history = rows.map((row, i) => {
        // Keep the archive's message count stable for the summary cursor.
        const answers = !current.roleplay && row.role === "user" && rows[i+1]?.role === "assistant"
            ? rows[i+1].activity?.filter(e => e.name === "ask_user" && e.reply)
                .map(({question, reply}) => ({question, reply})) : null;
        const supplement = answers?.length ? "\n\nClarifications during this turn (context only, not permission): "
            + JSON.stringify(answers) : "";
        return {role:row.role, content:row.text + supplement};
    });
    // Job cards have their own archive and can appear/disappear after a refresh.
    // Keep them available for follow-ups without moving the chat summary cursor.
    const results = current.roleplay ? [] : current.turns.filter(t =>
        (t.job || t.jobInput) && t.text && !t.failed && !t.incomplete && !t.awaiting
    ).slice(-6).map(t => ({role:t.role, content:t.text.slice(0, 1200)}));
    const lastPlan = !goal && !current.roleplay && current.turns.findLast(row => row.activity?.some(e => e.steps));
    const plan = goal ? (goal.resume && controls.plan(current)) :
        (lastPlan && !lastPlan.goal_state && lastPlan.activity.findLast(e => e.steps).steps);
    const last = plain.at(-1);
    const target = !current.roleplay && last?.existing_job && window.creationTarget?.(last.existing_job);
    const settingsTarget = !current.roleplay && window.creationSettingsTarget?.();
    const resultOverride = target && window.jobResultOverride?.(target.id);
    let interrupted;
    if (!current.roleplay && last?.incomplete && last.activity?.length && plain.at(-2)?.role === "user") {
        const receipts = last.activity.filter(e => e.state === "done" || e.state === "failed").slice(-8)
            .map(({name,state,path,operation,exitCode}) => ({name,state,path,operation,exitCode}));
        interrupted = JSON.stringify({goal:plain.at(-2).text.slice(0,900), receipts}).slice(0,2400);
    }
    const queuedAttachments = queuedMessage?.attachments || [];
    const previousImage = !queuedMessage && current.roleplay && !current.ticket && !pending.length && vision &&
        current.autoAttachPreviousImage && storyInput.lastImage(current);
    const attachments = queuedMessage ? queuedAttachments : previousImage ? [previousImage] : draftAttachments;
    if (current.roleplay && attachments.length && !vision) {
        $("#message").textContent = t("This model cannot view images.");
        return;
    }
    const references = sources(attachments);
    const docs = attachments.filter(t => !t.url && !t.job && !t.local).map(t => ({...t}));
    const imageHistory = rows.filter(row => Array.isArray(row.media) && row.media.length).slice(-48)
        .map(row => ({turn_id:row.turnId || "", message:row.text || "", media:row.media}));
    history.push({role:"user", content:prompt});
    const media = attachments.filter(t => t.url || t.job || t.local).map(t => {
        const source = t.job ? {job:t.job,index:t.index} : t.local ? {local:t.local} : {url:t.url};
        return {name:t.name, type:t.type || "image", ...source};
    });
    const user = {role:"user", text:prompt, names:attachments.map(t => t.name), ...(media.length ? {media} : {}),
        ...(docs.length ? {documents:docs} : {})};
    const answer = {role:"assistant", text:"", reasoning:"", activity:[], incomplete:true};
    const stream = {id:crypto.randomUUID(), answer, prompt:chat.system_prompt, previous, attachments,
        start:performance.now(), status:t("Understanding request")};
    const story = chat.roleplay;
    const folder = !story && workspace?.attachment();
    const binding = folder && workspace.bind(folderScope(), folder, () => streams.get(chat) === stream && !stream.stopping);
    if (folder && !binding) {
        $("#message").textContent = errors.file_workspace_unavailable;
        return;
    }
    stream.attachment = folder || "";
    stream.permission = controls.policy(chat);
    stream.grant = controls.grant(chat);
    const readOnly = stream.permission === "read" || !!binding?.readOnly;
    const grant = !story && binding && !readOnly && projects.take(chat, folder);
    stream.native = !!grant;
    user.turnId = stream.id;
    if (goal) chat.goal = {text:goal.text, turn:stream.id};
    if (story) storyDesk.begin(chat, user, answer);
    chat.turns.push(user, answer);
    chat.notice = chat.usage = "";
    if (queuedMessage) consumeQueuedMessage(chat, queuedMessage);
    else {
        chat.draft = goal?.resume && !/^\/(?:goal|目标)\s+(resume|继续)$/i.test(draft.trim()) ? draft : "";
        setComposerAttachments(chat, []);
    }
    streams.set(chat, stream);
    show(chat);
    window.syncCreationInputs?.();
    const saved = archive.save(chat);
    const body = {messages:history, documents:docs, request_id:stream.id, chat:chat.id,
        system_prompt:stream.prompt, sources:references, image_history:imageHistory, local_file_workspace:!!binding, thinking:!!chat.thinking,
        ...effortFor(chat), ...skillDesk.options(chat),
        activity:true, metrics:true, command_review:!story && !readOnly,
        ...(grant ? {native_grant:grant} : {}),
        ...(!story ? {coordination:true, workspace_read_only:readOnly, permission:stream.permission, ...resultOptions(chat),
            saved_outputs:savedOutputs,
            ...(chat.image_size ? {image_size:chat.image_size} : {}),
            ...(typeof chat.direct_image === "boolean" ? {direct_image:chat.direct_image} : {}),
            ...(resultOverride ? {result_override:resultOverride} : {}),
            ...(goal ? {goal:goal.text} : {}),
            ...(target ? {creation_target:target} : {}),
            ...(settingsTarget ? {settings_target:settingsTarget} : {}),
            ...(results.length ? {recent_jobs:results} : {}),
            ...(interrupted ? {interrupted} : {}),
            ...(memory ? {memory} : {}), ...(plan ? {plan} : {})} : {}),
        ...(story ? {roleplay:story, unload_after_chat:!remote && !!chat.unloadAfterChat,
                     story_history:rows.map(storyDesk.metadata), turn_intent:user.intent,
                     autoplay_turn:autoplayTurn} : {}), ...(chat.ticket ? {ticket:chat.ticket} : {})};
    return followTurn(chat, stream, user, binding, body, saved);
}
async function resumeTurn(chat) {
    const task = chat.background;
    if (!task || chat.roleplay || streams.has(chat) || chat !== current) return;
    const plain = chat.turns.filter(t => !t.job && !t.jobInput);
    const user = plain.at(-2), answer = plain.at(-1);
    if (user?.turnId !== task.id || !answer?.incomplete) return;
    const stream = {id:task.id, answer, native:!!task.native, admitted:true, start:performance.now(), status:t("Reconnecting to the task…")};
    const scope = folderScope();
    streams.set(chat, stream);
    show(chat);
    if (task.folder) await workspace?.ready(scope);
    if (chat.deleted || streams.get(chat) !== stream) return;
    const folder = task.folder && workspace?.attachment(scope);
    const binding = folder && workspace.bind(scope, folder, () => streams.get(chat) === stream && !stream.stopping);
    stream.attachment = folder || "";
    void followTurn(chat, stream, user, binding);
}
async function* turnEvents(chat, stream, body, saved) {
    if (chat.roleplay) {
        yield* events(await request("/chat", body));
        return;
    }
    if (body) {
        await saved;
        if (chat.error || !chat.revision) throw new Error(chat.error || "storage_failed");
        if (stream.stopping) throw new Error("cancelled");
        Object.assign(body, {background:true, revision:chat.revision, folder_id:stream.attachment});
    }
    for (let attempt = 0; attempt < 4; attempt++) {
        try {
            const res = body && !attempt ? await request("/chat", body) :
                await request("/task-resume", {chat:chat.id, request_id:stream.id, folder_id:stream.attachment});
            for await (const part of events(res)) {
                if (part.heartbeat) continue;
                yield part;
                if (part.done || part.error) return;
            }
        } catch (error) {
            if (!(error instanceof TypeError || error.name === "TimeoutError" || error.name === "AbortError")) throw error;
        }
        stream.status = t("Reconnecting to the task…");
        transcript.refresh(stream, true);
        await new Promise(resolve => setTimeout(resolve, 400 * (attempt + 1)));
    }
    throw new Error("task_unavailable");
}
async function followTurn(chat, stream, user, binding, body, saved) {
    const {answer} = stream, story = chat.roleplay, prompt = user.text;
    const clock = setInterval(() => {
        if (chat === current) {
            transcript.clock(stream);
            if (stream.liveMetrics) showUsage(chat);
        }
    }, 1000);
    try {
        for await (const part of turnEvents(chat, stream, body, saved)) {
            if (chat.deleted) break;
            if (stream.native && !stream.admitted && (part.workspace_ready || part.snapshot)) {
                stream.admitted = true;
                if (chat === current) projects.sync();
                if (part.workspace_ready) continue;
            }
            if (part.snapshot) {
                const restored = part.snapshot;
                stream.commandCard?.remove();
                stream.commandCard = null;
                Object.assign(answer, restored.answer);
                if (answer.existing_job) window.refreshAgentJobs?.();
                stream.liveMetrics = null;
                if (restored.memory) chat.memory = restored.memory;
                stream.live = answer.activity.findLast(row => row.state === "running");
                if (restored.folder_missing) {
                    binding = null;
                    chat.notice = t("This task needs its original folder for file changes and command approval.");
                }
                stream.since = performance.now();
                stream.started = true;
                stream.status = t("Reconnected to the running task.");
                delete chat.background;
                if (chat === current) show(chat);
                continue;
            }
            // The service commits native turns before it sends the terminal frame.
            // A second tab opened from a notification must not race the first one
            // for an editor revision just because both saw the same progress.
            if (stream.native && (part.done || part.error)) stream.archived = !part.storage_failed;
            if (part.goal_state) answer.goal_state = part.goal_state;
            if (part.diagnostic) answer.diagnostic = part.diagnostic;
            if (part.storage_failed) chat.notice = errors.storage_failed;
            if (part.error) throw new Error(part.error);
            if (part.metrics) {
                stream.liveMetrics = part.measured ? null : part.metrics;
                stream.liveSince = performance.now();
                if (part.measured) answer.metrics = part.metrics;
                showUsage(chat);
                continue;
            }
            if (part.command_output !== undefined) {
                commandReview.progress(stream, part);
                continue;
            }
            stream.started = true;
            stream.status = activityStatus(part) || stream.status || t("Working");
            if (part.stage) stream.stage = part.stage;
            transcript.receive(stream, part);
            if (part.tool_result?.name === "comfy_status") window.refreshAgentJobs?.();
            if (chat === current && chat.goal?.turn === stream.id && (part.plan || part.goal_review)) controls.goalProgress();
            if (part.memory) chat.memory = part.memory;
            if (!stream.native && (part.memory || part.plan || part.workers || part.user_reply ||
                part.tool_result?.name === "run_command")) archive.save(chat);
            if (part.question) projects.ask(stream, chat, part.question);
            if (part.command_request) commandReview.ask(stream, chat, part.command_request.fixed_directory ? null : binding, part.command_request);
            if (part.command_started || part.user_reply || part.tool_result?.name === "run_command") {
                stream.commandCard?.remove();
                stream.commandCard = null;
            }
            if (part.question || part.user_reply || part.command_request || part.command_started || part.tool_result?.name === "run_command") navigation();
            if (story && part.speaker) {
                if (answer.text) answer.text += `\n\n${part.speakerName}：`;
                else {
                    Object.assign(answer, {speaker:part.speaker, speakerName:part.speakerName});
                    if (chat === current) storyDesk.decorateMessage(chat, answer, stream.row);
                }
            }
            if (story && part.stage === "actor") {
                if (part.retry_limit) {
                    // A retry rewrites only this speaker; do not append the rejected draft twice.
                    const start = stream.actorStart || {text:0, reasoning:0, activity:0};
                    answer.text = answer.text.slice(0, start.text);
                    answer.reasoning = answer.reasoning.slice(0, start.reasoning);
                    answer.activity.length = start.activity;
                    stream.live = null;
                    if (current === chat) show(chat);
                } else {
                    stream.actorStart = {text:answer.text.length, reasoning:answer.reasoning.length,
                        activity:answer.activity.length};
                }
            }
            if (story && part.stage) stream.retryLimit = part.retry_limit;
            if (story && (part.text || part.thinking)) stream.retryLimit = null;
            if (part.file_workspace_request) {
                const event = part.file_workspace_request;
                if (!binding || event.conversation_id !== chat.id || event.request_id !== stream.id) throw new Error("file_workspace_unavailable");
                transcript.refresh(stream, true);
                let counts;
                const result = await binding.run(event, (before, after) => { counts = lineChanges(before, after); },
                    (file,type) => stageReference(file,type,chat));
                transcript.fileResult(stream, result, counts);
                transcript.refresh(stream, true);
                if (result.ok && result.status === "written") archive.save(chat);
                await request("/file-result", {conversation_id:chat.id, request_id:stream.id, stream_token:event.stream_token,
                    call_id:event.call_id, result});
                continue;
            }
            if (part.text) answer.text += part.text;
            if (part.creation_issue) answer.creation = {creation_issue:part.creation_issue,
                creation_request:part.creation_request,video:part.video};
            if (part.existing_job || part.proposal) {
                answer.existing_job = part.existing_job || part.proposal;
                window.refreshAgentJobs?.(part.proposal, chat);
            }
            if (part.castDraft) answer.castDraft = part.castDraft;
            if (part.proposal) {
                if (body?.followup && body.followup === chat.followup?.trim()) {
                    chat.followup = "";
                    if (current === chat) $("#nextStep").value = "";
                }
                answer.text += (answer.text ? "\n\n" : "") + t("Task card created. Progress and results will appear below.");
            }
            if (Number.isInteger(part.usage?.completion_tokens)) chat.usage = `${part.usage.completion_tokens} tokens`;
            if (part.done) {
                if (answer.existing_job) stream.status = t("Task card created. Progress and results will appear below.");
                if (story) {
                    if (part.unload_skipped) chat.notice = t("Reply saved. The model could not be unloaded.");
                    if (stream.stopping || streams.get(chat) !== stream || chat.roleplay !== story) throw new Error("cancelled");
                    if (part.story_pending) {
                        answer.story_pending = true;
                        if (part.diagnostic) chat.notice = diagnosticMessage(part.diagnostic);
                        if (part.dialogue) {
                            const lines = part.dialogue.map(item => ({role:"assistant", ...item,
                                before:answer.before, messageId:crypto.randomUUID(), story_pending:true}));
                            if (lines.length && answer.metrics) lines.at(-1).metrics = answer.metrics;
                            if (lines.length && part.diagnostic) lines.at(-1).diagnostic = part.diagnostic;
                            chat.turns.splice(chat.turns.indexOf(answer), 1, ...lines);
                        }
                    } else {
                        storyDesk.commit(chat, stream, part);
                        stream.decision = part.decision;
                    }
                    if (current === chat) roleplay.show(chat);
                }
                answer.incomplete = false;
                if (part.finish === "length") chat.notice = t("Response length limit reached.");
            }
            if (part.done) break;
            if (current !== chat) continue;
            if (!stopping) $("#status").textContent = stream.commandCard?.classList.contains("task-question") ? t("Waiting for your reply") :
                stream.commandCard ? t("Awaiting confirmation") :
                stream.live?.name === "run_command" ? t("Running command") : t("Generating");
            if (story && !stopping) {
                roleplay.progress(stream);
                stream.status = $("#status").textContent;
                if (answer.speakerName) stream.row.dataset.speaker = answer.speakerName;
            }
            if (part.usage) showUsage(chat);
            transcript.refresh(stream, !!(part.tool || part.tool_result || part.plan || part.workers || part.stage || part.question || part.user_reply || part.command_request || part.command_started));
        }
        if (answer.incomplete) throw new Error("incomplete");
    } catch (error) {
        if (chat.ticket && studioStories.denied(error)) studioStories.lock(chat.ticket);
        if (chat.goal?.turn === stream.id) answer.goal_state ||= "paused";
        if (stream.live?.name === "ask_user" && error.message === "question_expired") stream.live.issue = error.message;
        user.failed = true;
        transcript.complete(stream, stream.stopping || error.message === "cancelled" ? "stopped" : "failed");
        const code = Object.hasOwn(errors, error.message) ? error.message :
            error instanceof SyntaxError ? "invalid_response" : "connection_lost";
        answer.diagnostic ||= error.diagnostic || {code, request:stream.id, stage:"connection", http:error.status,
            elapsed_ms:Math.round(performance.now()-stream.start)};
        chat.notice = diagnosticMessage(answer.diagnostic);
        const retryable = !story && !stream.stopping && !["cancelled","interrupted","task_unavailable","storage_failed","chat_changed",
                "connection_lost","identity_context_changed"].includes(answer.diagnostic.code);
        const restoreDraft = !chat.deleted && !chat.draft && !chat.attachments?.length && chat.goal?.turn !== stream.id;
        if (retryable && restoreDraft) {
            chat.notice += " " + t("Failed, retry available.");
            chat.retryPrompt = true;
        }
        if (restoreDraft) {
            chat.draft = prompt;
            setComposerAttachments(chat, stream.attachments || turnAttachments(user));
            if (current === chat) {
                input.value = chat.draft;
                files();
                window.syncCreationInputs?.();
            }
        }
    } finally {
        clearInterval(clock);
        clearTimeout(stream.timer);
        if (binding) await binding.finish();
        delete chat.background;
        streams.delete(chat);
        projects.sync();
        if (current === chat) {
            active = null;
            stopping = false;
            const pane = $("#scroll"), atBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 95;
            if (story) {
                messages.replaceChildren(...chat.turns.slice(-80).map(render));
                roleplay.show(chat);
            } else {
                const next = render(answer);
                const open = [...stream.row.querySelectorAll(".run-step")].map(step => step.open);
                next.querySelectorAll(".run-step").forEach((step, i) => step.open = !!open[i]);
                const history = next.querySelector(".run-history");
                if (history && open.some(Boolean)) history.open = true;
                stream.row.replaceWith(next);
                if (answer.existing_job) window.orderJobCards?.(chat, true);
                window.layoutIllustrations?.(chat);
            }
            if (atBottom) pane.scrollTop = pane.scrollHeight;
            showUsage(chat);
            $("#message").textContent = chat.notice;
            messageRetry.hidden = !chat.retryPrompt;
            // An explicit media request that could not be prepared should take
            // the user to the creation panel directly. The recovery button stays
            // in the transcript, but the user should not have to discover it or
            // hunt for the top-right Create button.
            if (!chat.roleplay && answer.creation?.creation_request &&
                answer.creation.creation_issue !== "creation_read_only") {
                queueMicrotask(() => window.openCreation?.(
                    answer.creation.creation_request, answer.creation.video, answer.creation.creation_issue));
            }
            archive.status();
        }
        navigation();
        if (!chat.deleted && !stream.archived) await archive.save(chat);
        if (current === chat) explorer.written();
        update();
        if (current === chat && turnQueue(chat, false).length) queueMicrotask(() => drainTurnQueue(chat));
        if (memoryState) void checkConnection();
    }
    return stream.decision;
}
let connecting = false;
async function checkConnection() {
    // Keep the low-frequency status poll alive while another chat is streaming,
    // so background work in the sidebar does not look idle.
    if (connecting || document.hidden) return;
    connecting = true;
    try {
        const revision = memoryRevision;
        const data = await (await request("/status")).json();
        if (modelState !== data.state) {
            modelState = data.state;
            if (connected && !active) update();
        }
        if (revision === memoryRevision && !memoryPending) {
            memoryState = !data.remote && data.engine === "strata" ? data.state : "";
            showMemory();
        }
        let refreshList = false;
        for (const chat of chats) {
            if (!chat.unloaded || chat.ticket) continue;
            const task = data.background?.[chat.id];
            if (chat.background && !task) {
                chat.background_notice = true;
                chat.notice = t("Background task completed");
            }
            if (task?.id !== chat.background?.id || task?.phase !== chat.background?.phase) {
                chat.background = task;
                refreshList = true;
            }
        }
        if (refreshList) navigation();
        if (connected || active) return;
        remote = data.remote;
        vectorKey = !remote && data.engine === "strata" ? data.control_vector || "" : "";
        defaultVector = data.vector_default ? vectorKey : "";
        controls.configure(data);
        skillDesk.configure(data);
        setupEffort(data);
        if (!current) await archive.open();
        if (!workspace && data.tools) {
            folderOwner = "agent:" + (data.folder_owner || crypto.randomUUID());
            workspace = window.SimpAIVlmFileWorkspace.create($("#folder"), {
                tr:t, current:folderScope, previewShell:"/preview.html", commandReview:true,
                browserHost:$("#deskLocal"), onBrowser:explorer.local, imageViewer:explorer.imageViewer,
                onFolderSelected:projectList.assign,
                onRestore:() => {
                    if (!current) return;
                    explorer.folder(workspace.attachment());
                    projectList.sync();
                    controls.sync();
                    projects.sync();
                    update();
                },
                onAttachMedia:(file, valid) => addAttachments([file], valid),
                onAttachImage:async (image, snapshot, valid) => {
                    const blocked = attachmentBlock();
                    if (blocked) return blocked;
                    if (snapshot.size > 16 * 1024 * 1024) return t("Attach up to 4 files, 16 MB each.");
                    const chat = current;
                    reading = true;
                    update();
                    try {
                        const item = await composerImage(image, snapshot.name || "workspace-image.webp", chat);
                        if (chat !== current || !valid()) return;
                        if (pending.some(entry => entry.local === item.local)) return t("This image is already attached.");
                        pending.push(item);
                        attachmentsChanged();
                    } finally {
                        reading = false;
                        update();
                    }
                },
                onAccess:(scope, folder) => {
                    if (scope.conversation !== current?.id) return;
                    explorer.folder(folder);
                    projectList.sync();
                    controls.sync();
                    projects.sync();
                    const running = streams.get(current);
                    if (running?.native && running.attachment && (running.attachment !== folder || workspace?.readOnly()) && !running.stopping) {
                        void request("/cancel", {chat:current.id, request_id:running.id}).catch(() => {});
                    }
                }
            });
            explorer.folder(workspace.attachment());
            navigation();
            projects.sync();
        }
        const backend = {strata:"Strata", llamacpp:"llama.cpp"}[data.engine];
        const size = data.context === 1048576 ? "1M" : `${data.context / 1024}K`;
        $("#model").textContent = `${data.model}  ·  ${size} · ${t(data.vision ? "Vision" : "Text")}`;
        if (backend) $("#model").textContent = `${backend} · ${$("#model").textContent}`;
        $("#model").title = $("#model").textContent;
        vision = data.vision;
        syncResultOptions();
        if (vision) $("#hint").textContent = t("Chat locally about text, images and documents.");
        if (remote) $("#hint").textContent = t(vision
            ? "The API receives chat, document excerpts, prompts, images and review frames."
            : "The API receives chat, document excerpts and prompts. Visual review is off.");
        const reconnected = !connected;
        connected = true;
        input.disabled = false;
        resumeTurn(current);
        window.refreshAgentJobs?.();
        if ($("#message").textContent === errors.unauthorized) $("#message").textContent = "";
        update();
        if (reconnected) void drainTurnQueue(current);
    } catch (error) {
        if (!active) {
            connected = false;
            $("#message").textContent = error.message === "unauthorized" ? errors.unauthorized
                : t("Could not open local chats. Retrying…");
            update();
        }
    } finally { connecting = false; }
}
document.addEventListener("visibilitychange", checkConnection);
setInterval(checkConnection, 10000);
setInterval(() => {
    if (memoryState && connected && !memoryPending) void checkConnection();
}, 3500);
