"use strict";
// The launcher owns this local library. Neither Studio job cards nor file grants
// are part of its records. Only the selected chat needs its full history loaded.
const archive = (() => {
    const call = async (body, leaving = false) => (await request("/conversations", body,
        leaving && new Blob([JSON.stringify(body)]).size < 60000)).json();
    const dialog = $("#promptDialog"), editor = $("#promptText"), templates = $("#promptTemplate");
    let defaultPrompt = "", selection = 0, editTarget, catalogSerial = 0;
    const attachmentKey = chat => `agentAttachments:${chat.id}`;
    const plainTurns = chat => chat.turns.filter(row => !row.job && !row.jobInput);
    const documentFor = chat => ({
        id:chat.id, revision:chat.revision || 0, name:chat.name || "", draft:chat.draft || "", followup:chat.followup || "",
        thinking:!!chat.thinking, system_prompt:chat.system_prompt, turns:plainTurns(chat),
        ...(!chat.roleplay && !chat.ticket ? {result_mode:chat.result_mode || "off",
            ...(chat.image_size ? {image_size:chat.image_size} : {}),
            ...(typeof chat.direct_image === "boolean" ? {direct_image:chat.direct_image} : {})} : {}),
        ...(chat.reasoning_effort ? {reasoning_effort:chat.reasoning_effort} : {}),
        ...(chat.control_vector ? {control_vector:chat.control_vector} : {}),
        ...skillDesk.options(chat),
        ...(!chat.roleplay && !chat.ticket && chat.project ? {project:chat.project} : {}),
        ...(!chat.roleplay && chat.goal ? {goal:chat.goal} : {}),
        ...(!chat.roleplay && chat.branch ? {branch:chat.branch} : {}),
        ...(!chat.roleplay && ["read","auto"].includes(chat.permission) ? {permission:chat.permission} : {}),
        ...(!chat.roleplay && chat.memory ? {memory:chat.memory} : {}),
        ...(chat.roleplay ? {roleplay:chat.roleplay, scene_library:chat.scene_library, roleplay_turn_intent:chat.roleplay_turn_intent,
            autoAttachPreviousImage:!!chat.autoAttachPreviousImage,
            unloadAfterChat:!!chat.unloadAfterChat,
            states:chat.states, branches:chat.branches, routeName:chat.routeName,
            parentRoute:chat.parentRoute, suggestions:chat.suggestions, copyFrom:chat.copyFrom} : {}),
        ...(chat.ticket ? {ticket:chat.ticket} : {})
    });
    const trigger = $("#promptOpen");
    for (const el of document.querySelectorAll("#chatMenu button,#promptDialog button,#promptTitle,#promptScope,#promptOpen span,.prompt-name span,#vectorSetting span,#vectorSetting p,#runtimeRules summary,#runtimeRules li")) {
        el.textContent = t(el.textContent);
    }
    function status() {
        if (!current) return;
        const projected = !!vectorFor(current).control_vector;
        trigger.classList.toggle("configured", !!current.system_prompt || projected);
        trigger.title = t("System prompt") + " · " + t(current.system_prompt ? "Configured for this chat" : "No custom prompt");
        if (projected) trigger.title += " · " + t("Projection on");
        trigger.setAttribute("aria-label", trigger.title);
        const notice = $("#archiveNotice");
        const conflict = current.error === "chat_changed";
        notice.hidden = !current.error;
        if (current.error) {
            notice.querySelector("span").textContent = t(conflict
                ? "This chat changed in another window. Save your edits as a new chat."
                : "Not saved. Keep this window open and retry.");
            $("#archiveRetry").textContent = t(conflict ? "Save a copy" : "Retry");
            $("#archiveRetry").disabled = !!current.saving || (conflict && streams.has(current));
        }
    }
    function selected(chat) {
        selection++;
        if (editTarget && editTarget !== chat) dialog.close();
        if (chat.ticket) chat.attachments = [];
        else try { sessionStorage.setItem("agentSelectedId", chat.id); } catch { /* History is on disk. */ }
        if (!chat.attachments) {
            try { chat.attachments = JSON.parse(sessionStorage.getItem(attachmentKey(chat)) || "[]"); }
            catch { chat.attachments = []; }
        }
        status();
    }
    function rememberAttachments(chat) {
        try {
            sessionStorage.removeItem(attachmentKey(chat));
            const sceneReference = window.getRoleplayGenerationContext?.(chat)?.scene_reference;
            const attachments = sceneReference ? chat.attachments.filter(item => item.local !== sceneReference) : chat.attachments;
            if (attachments.length) sessionStorage.setItem(attachmentKey(chat), JSON.stringify(attachments));
        } catch {
            chat.notice = t("Tab storage full. Reattach files after refreshing.");
            if (current === chat) $("#message").textContent = chat.notice;
        }
    }
    function attachments(chat) {
        rememberAttachments(chat);
        if (!chat.revision && !chat.saving) save(chat);
    }
    async function choose(chat) {
        const serial = ++selection;
        if (chat.ticket && !await studioStories.verify(chat.ticket)) return;
        if (chat.deleted || serial !== selection) return;
        if (chat.unloaded) {
            let data;
            try { data = await call({action:"load", id:chat.id, ...(chat.ticket ? {ticket:chat.ticket} : {})}); }
            catch (error) {
                if (chat.ticket && studioStories.denied(error)) return studioStories.lock(chat.ticket);
                if (serial === selection) $("#message").textContent = t("Cannot load this chat. Refresh the list and try again.");
                return;
            }
            if (serial !== selection || !chats.includes(chat) || reading) return;
            // Job updates may arrive while loading; never replace the live task cards.
            data.turns.push(...chat.turns.filter(row => row.job || row.jobInput));
            Object.assign(chat, {background:null, goal:null, permission:"ask", project:null, control_vector:"", result_mode:"off", image_size:"", direct_image:undefined}, data, {unloaded:false, title:""});
            const last = data.turns.filter(row => !row.job && !row.jobInput).at(-1);
            if (last?.incomplete && !chat.background) {
                for (const entry of last.activity || []) {
                    if (entry.state === "running") entry.state = "stopped";
                    for (const child of entry.workers || []) {
                        if (["queued","running"].includes(child.state)) child.state = "stopped";
                    }
                }
                const user = plainTurns(chat).at(-2);
                if (user?.role === "user") {
                    user.failed = true;
                    if (!last.diagnostic && /^[0-9a-f-]{36}$/.test(user.turnId || "")) {
                        last.diagnostic = {code:"interrupted", request:user.turnId, stage:"interrupted"};
                    }
                    if (!chat.draft && chat.goal?.turn !== user.turnId) chat.draft = user.text;
                }
                const code = last.diagnostic?.code;
                if (!chat.roleplay && !["cancelled","interrupted","task_unavailable","storage_failed",
                    "chat_changed","connection_lost","identity_context_changed"].includes(code)) {
                    chat.retryPrompt = true;
                    chat.notice = [diagnosticMessage(last.diagnostic), t("Failed, retry available.")].filter(Boolean).join(" ");
                }
            }
        }
        if (serial === selection) {
            show(chat);
            if (connected) resumeTurn(chat);
        }
    }
    function flush(chat, leaving = false) {
        clearTimeout(chat.timer);
        if (chat.saving || !chat.dirty || chat.unloaded || chat.deleted || chat.error === "chat_changed") return chat.saving;
        chat.saving = (async () => {
            try {
                while (!chat.deleted && (chat.dirty || chat.retry)) {
                    if (!chat.retry) {
                        chat.dirty = false;
                        // Freeze mutable stream rows too, so a lost acknowledgement is retryable.
                        chat.retry = structuredClone({...documentFor(chat), action:"save", write_id:crypto.randomUUID()});
                    }
                    const result = await call(chat.retry, leaving);
                    chat.revision = result.revision;
                    for (const ref of Object.keys(chat.retry.states || {})) delete chat.states[ref];
                    delete chat.copyFrom;
                    chat.retry = chat.error = null;
                }
            } catch (error) {
                if (chat.ticket && studioStories.denied(error)) return studioStories.lock(chat.ticket);
                chat.error = error.message;
                chat.dirty = true;
            } finally {
                chat.saving = null;
                if (current === chat) status();
                navigation();
            }
        })();
        return chat.saving;
    }
    function save(chat) {
        chat.dirty = true;
        return flush(chat);
    }
    async function branch(chat, item) {
        if (!chat || chat.roleplay || chat.ticket || !plainTurns(chat).includes(item)) throw new Error("invalid_request");
        if (chat.saving) await chat.saving;
        if (chat.error || chat.deleted || streams.has(chat)) throw new Error(chat.error || "busy");
        const turns = plainTurns(chat);
        const index = turns.indexOf(item);
        if (index < 0) throw new Error("invalid_request");
        const hasReply = item.role === "user" && turns[index + 1]?.role === "assistant";
        const copied = structuredClone(turns.slice(0, index + (hasReply ? 2 : 1)));
        let draft = "";
        if (item.role === "user" && !hasReply) {
            draft = item.text;
            copied.pop();
        }
        const source = documentFor(chat);
        const id = crypto.randomUUID();
        const title = chat.name || turns.find(row => row.role === "user")?.text || t("New chat");
        const copy = {
            ...source,
            id,
            revision:0,
            name:`${title} · ${t("Branch")}`.slice(0, 80),
            turns:copied,
            draft,
            followup:"",
            branch:{parent_id:chat.id, turn_id:item.turnId || "", created_at:Date.now()},
            attachments:[],
            unloaded:false,
        };
        delete copy.memory;
        if (copy.goal && !copied.some(row => row.turnId === copy.goal.turn)) delete copy.goal;
        delete copy.error;
        delete copy.retry;
        delete copy.background;
        chats.unshift(copy);
        show(copy);
        await save(copy);
        if (copy.error) {
            chats = chats.filter(row => row !== copy);
            if (current === copy) {
                current = chat;
                await choose(chat);
            }
            throw new Error(copy.error);
        }
        navigation();
        return copy;
    }
    function edit(chat) {
        chat.dirty = true;
        clearTimeout(chat.timer);
        chat.timer = setTimeout(() => flush(chat), 350);
    }
    function finishEdits() {
        for (const chat of chats) if (chat.dirty && !chat.error) flush(chat, true);
    }
    window.addEventListener("pagehide", finishEdits);
    document.addEventListener("visibilitychange", () => { if (document.hidden) finishEdits(); });
    $("#archiveRetry").onclick = async () => {
        const chat = current;
        if (chat.error !== "chat_changed") return flush(chat);
        if (streams.has(chat)) return;
        const copy = structuredClone({...documentFor(chat), id:(chat.ticket ? "studio-rp:" : "") + crypto.randomUUID(), revision:0});
        if (copy.roleplay) {
            copy.roleplay.id = copy.roleplay.conversation_id = copy.id;
            copy.copyFrom = chat.id;
        }
        chats.unshift(copy);
        show(copy);
        await save(copy);
        if (!copy.error) {
            // Keep the other window's version intact. Fetch it again only on demand.
            chat.dirty = false;
            chat.retry = chat.error = null;
            chat.title = chat.turns[0]?.text?.slice(0,120) || t("New chat");
            chat.unloaded = true;
            navigation();
        }
    };
    async function migrate(legacy) {
        const rows = JSON.parse(legacy);
        if (!Array.isArray(rows)) throw new Error("invalid_archive");
        const index = Number(sessionStorage.getItem("agentSelected"));
        const imported = [];
        for (const row of rows) {
            if (!row.id || !Array.isArray(row.turns)) throw new Error("invalid_archive");
            const chat = {...row, system_prompt:defaultPrompt, turns:plainTurns(row)};
            const record = {...documentFor(chat), action:"save", write_id:chat.id};
            try {
                await call(record);
            } catch (error) {
                if (error.message !== "chat_changed") throw error;
                // Another tab may have been cloned from the same old chat.
                // Deduplicate identical migrations, but preserve divergent drafts.
                const bytes = new TextEncoder().encode(JSON.stringify(record));
                const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
                chat.id = "copy-" + Array.from(digest, n => n.toString(16).padStart(2, "0")).join("");
                await call({...record, id:chat.id});
            }
            chat.revision = 1;
            imported.push(chat);
        }
        // Release the old quota only after every conversation is durable.
        sessionStorage.removeItem("agentChats");
        sessionStorage.removeItem("agentSelected");
        for (const chat of imported) {
            if (chat.attachments?.length) rememberAttachments(chat);
            const old = chats.findIndex(item => item.id === chat.id);
            if (old < 0) chats.push(chat);
            else chats[old] = chat;
        }
        return imported[index]?.id;
    }
    async function open() {
        const data = await call({action:"list"});
        defaultPrompt = data.default;
        editor.maxLength = data.max_chars;
        chats = data.chats.map(row => ({...row, unloaded:true, turns:[]}));
        let selectedId = sessionStorage.getItem("agentSelectedId");
        const legacy = sessionStorage.getItem("agentChats");
        if (legacy) {
            try { selectedId = await migrate(legacy); }
            catch {
                if (chats.length) await choose(chats[0]);
                if (!current) newChat();
                current.notice = $("#message").textContent = t("Could not migrate old chats. Their tab data is still available. Refresh to retry.");
                return;
            }
        }
        if (chats.length) await choose(chats.find(chat => chat.id === selectedId) || chats[0]);
        if (!current) newChat();
    }
    const feedback = $("#promptFeedback");
    let catalog = [];
    function count() {
        $("#promptCount").textContent = `${editor.value.length.toLocaleString()} / ${editor.maxLength.toLocaleString()}`;
        $("#saveTemplate").disabled = !editor.value.trim();
        $("#removeTemplate").hidden = !catalog[templates.value]?.id;
    }
    function fill(content) {
        editor.value = content;
        feedback.textContent = "";
        count();
        editor.focus();
    }
    async function loadTemplates() {
        const serial = ++catalogSerial;
        templates.replaceChildren(new Option(t("Choose a template"), ""));
        catalog = [];
        count();
        try {
            const data = await call({action:"templates"});
            if (!dialog.open || serial !== catalogSerial) return;
            for (const [name, rows] of [["My templates", data.templates], ["Built-in templates", data.builtins]]) {
                if (!rows.length) continue;
                const group = node("optgroup");
                group.label = t(name);
                for (const row of rows) {
                    group.append(new Option(row.name, String(catalog.length)));
                    catalog.push(row);
                }
                templates.append(group);
            }
        } catch {
            if (serial === catalogSerial) feedback.textContent = t("Could not load templates. You can still type a prompt.");
        }
    }
    trigger.onclick = () => {
        if (!current) return;
        editTarget = current;
        $("#vectorSetting").hidden = !vectorKey;
        $("#controlVector").checked = !!vectorFor(current).control_vector;
        $("#saveTemplate").hidden = !!current.ticket;
        $("#templateEditor").hidden = true;
        $("#templateName").value = "";
        dialog.showModal();
        fill(current.system_prompt);
        loadTemplates();
    };
    dialog.onclose = () => {
        if (editTarget?.ticket) editor.value = "";
        editTarget = null;
        catalogSerial++;
    };
    dialog.oncancel = event => { if ($("#promptApply").disabled) event.preventDefault(); };
    $("#promptClose").onclick = $("#promptCancel").onclick = () => {
        if (!$("#promptApply").disabled) dialog.close();
    };
    templates.onchange = () => {
        if (templates.value) fill(catalog[templates.value].content);
        else count();
    };
    editor.oninput = () => { templates.value = ""; count(); };
    $("#promptClear").onclick = () => { templates.value = ""; fill(""); };
    $("#promptDefault").onclick = () => { templates.value = ""; fill(defaultPrompt); };
    $("#saveTemplate").onclick = () => {
        $("#templateEditor").hidden = !$("#templateEditor").hidden;
        if (!$("#templateEditor").hidden) $("#templateName").focus();
    };
    async function changeTemplate(button, body) {
        const serial = catalogSerial;
        button.disabled = true;
        try {
            await call(body);
            if (serial !== catalogSerial) return;
            $("#templateEditor").hidden = true;
            $("#templateName").value = "";
            feedback.textContent = t(body.action === "add_template" ? "Template saved locally." : "Template deleted.");
            await loadTemplates();
        } catch {
            if (serial === catalogSerial) feedback.textContent = t("Template update failed. Try again.");
        } finally { button.disabled = false; }
    }
    $("#addTemplate").onclick = () => {
        if (!editTarget || editTarget.ticket || current !== editTarget) return;
        const name = $("#templateName").value.trim();
        if (!name || !editor.value.trim()) {
            feedback.textContent = t("Enter a name and a prompt.");
            return;
        }
        changeTemplate($("#addTemplate"), {action:"add_template", id:crypto.randomUUID(), name, content:editor.value});
    };
    $("#removeTemplate").onclick = () => {
        const row = catalog[templates.value];
        if (row?.id && confirm(t("Delete this template? Existing chats will keep their prompts."))) {
            changeTemplate($("#removeTemplate"), {action:"remove_template", id:row.id});
        }
    };
    $("#promptApply").onclick = () => {
        if (current !== editTarget) return;
        const changed = vectorKey && $("#controlVector").checked !== !!vectorFor(current).control_vector;
        if (changed) current.control_vector = $("#controlVector").checked ? vectorKey : "";
        if (changed || editor.value !== current.system_prompt) {
            current.system_prompt = editor.value;
            save(current);
            status();
        }
        dialog.close();
    };
    const menu = $("#chatMenu"), name = $("#chatName"), issue = $("#chatFeedback");
    let target, title, committing = false;
    const available = chat => chat && chats.includes(chat) && !chat.deleted && !streams.has(chat) && !chat.background;
    const disable = value => { name.disabled = $("#leaveProject").disabled = $("#deleteChat").disabled = $("#renameChat").disabled = value; };
    function manage(chat, label) {
        target = chat;
        $("#leaveProject").hidden = !chat.project;
        $("#chatFiles").hidden = !!chat.ticket || !!chat.roleplay;
        $("#chatFiles").onclick = async () => {
            menu.close();
            if (chat !== current) await choose(chat);
            if (chat === current && !chat.roleplay && !chat.ticket) resources.open(false);
        };
        title = label;
        name.value = chat.name || "";
        name.placeholder = label;
        issue.textContent = available(chat) ? "" : t("Wait for the current reply.");
        disable(!available(chat));
        menu.showModal();
        name.select();
    }
    menu.onclose = () => {
        target = null;
        name.value = name.placeholder = title = issue.textContent = "";
    };
    menu.oncancel = e => { if (committing) e.preventDefault(); };
    $("#chatClose").onclick = () => { if (!committing) menu.close(); };
    name.onkeydown = e => { if (e.key === "Enter" && !e.isComposing) $("#renameChat").click(); };
    async function modify(remove, detach = false) {
        const chat = target, updated = name.value.trim();
        if (committing || !available(chat)) return;
        if (remove && window.hasLiveCreationTasks?.(chat)) {
            issue.textContent = errors.chat_has_active_jobs || t("Stop the active creation task before deleting this chat.");
            return;
        }
        if (remove && !confirm(`${t("Delete this chat and its messages?")}\n${title}`)) return;
        committing = true;
        disable(true);
        try {
            if (chat.saving) await chat.saving;
            if (chat.error || !available(chat) || target !== chat || !menu.open) throw new Error();
            const auth = {id:chat.id, ...(chat.ticket ? {ticket:chat.ticket} : {})};
            if (!remove) {
                if (chat.unloaded) {
                    const data = await call({action:"load", ...auth});
                    if (!available(chat) || target !== chat || !chat.unloaded || data.revision !== chat.revision) throw new Error();
                    data.turns.push(...chat.turns.filter(row => row.job || row.jobInput));
                    Object.assign(chat, data, {unloaded:false, title:""});
                }
                if (detach) {
                    delete chat.project;
                    workspace?.forget(chat.id);
                    projects.disarm(chat);
                    projectList.sync();
                } else chat.name = updated;
                await save(chat);
                if (chat.error) throw new Error(chat.error);
                menu.close();
                return;
            }
            clearTimeout(chat.timer);
            if (chat.revision) await call({action:"delete", ...auth, revision:chat.revision});
            chat.deleted = true;
            workspace?.forget(chat.id);
            projects.disarm(chat);
            sessionStorage.removeItem(attachmentKey(chat));
            chats = chats.filter(row => row !== chat);
            menu.close();
            if (current === chat) {
                current = null;
                newChat();
            } else navigation();
        } catch (error) {
            if (chat.ticket && studioStories.denied(error)) return studioStories.lock(chat.ticket);
            issue.textContent = remove && error.message === "chat_has_active_jobs"
                ? (errors.chat_has_active_jobs || t("Stop the active creation task before deleting this chat."))
                : t(remove ? "Could not delete this chat. Check for changes in another window."
                : "Could not rename this chat. Check for changes in another window.");
        } finally {
            committing = false;
            disable(!available(chat));
            if (!chat.deleted && chat.dirty && !chat.error) flush(chat);
        }
    }
    $("#deleteChat").onclick = () => modify(true);
    $("#leaveProject").onclick = () => modify(false, true);
    $("#renameChat").onclick = () => modify(false);
    return {open, choose, selected, attachments, rememberAttachments, save, edit, branch, status, call, flush, manage,
        get defaultPrompt() { return defaultPrompt; }};
})();
checkConnection();
