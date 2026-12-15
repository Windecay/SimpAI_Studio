"use strict";

// A path is only a hint. Every approval still proves the actual directory handle.
const folderChoice = (() => {
    const verified = new WeakMap();
    function remembered(chat, folder) {
        const row = verified.get(chat);
        return folder && row?.folder === folder ? row.directory : "";
    }
    function remember(chat, folder, directory) {
        if (folder && directory && current === chat && workspace?.attachment() === folder) {
            verified.set(chat, {folder, directory});
            void workspace.projectDirectory(folderScope(chat), folder, directory);
        }
    }
    async function prefill(chat, folder, field, valid) {
        if (!folder || field.value || !workspace) return;
        const directory = await workspace.projectDirectory(folderScope(chat), folder);
        if (!directory || !valid() || current !== chat || workspace.attachment() !== folder ||
            field.disabled || field.value || field.dataset.edited) return;
        verified.set(chat, {folder, directory});
        field.value = directory;
        field.dispatchEvent(new Event("input"));
    }
    function attach(button, field, issue, valid) {
        button.textContent = t("Choose folder");
        field.addEventListener("input", event => {
            if (event.isTrusted) field.dataset.edited = "true";
        });
        button.onclick = async () => {
            const check = valid();
            if (!check || field.disabled) return;
            const initial = field.value;
            button.disabled = true;
            button.setAttribute("aria-busy", "true");
            button.textContent = t("Choosing…");
            const hint = t("Check the Windows folder picker. You can also paste a path here.");
            issue.textContent = hint;
            try {
                const {directory} = await (await request("/resources", {action:"choose"})).json();
                if (!directory || check !== valid() || field.disabled || field.value !== initial) return;
                field.value = directory;
                field.dispatchEvent(new Event("input"));
            } catch {
                if (check === valid()) {
                    if (field.hidden) {
                        field.hidden = false;
                        $("#accessDefault").hidden = true;
                        $("#accessReset").hidden = false;
                    }
                    issue.textContent = t("Could not open the folder picker. You can paste the path instead.");
                }
            } finally {
                if (issue.textContent === hint) issue.textContent = "";
                button.disabled = false;
                button.removeAttribute("aria-busy");
                button.textContent = t("Choose folder");
            }
        };
    }
    async function verify(chat, folder, directory, valid) {
        const binding = workspace.bind(folderScope(), folder, valid);
        if (!binding || binding.readOnly) throw new Error("file_workspace_unavailable");
        const action = async body => (await request("/workspace", {...body,chat:chat.id,folder})).json();
        let challenge;
        try {
            challenge = await action({action:"challenge"});
            const {id, proof} = challenge;
            await binding.confirmDirectory(id, proof, () => action({action:"verify",id,directory}));
            if (valid()) remember(chat, folder, directory);
        } catch (e) {
            if (challenge) void action({action:"revoke",id:challenge.id}).catch(() => {});
            throw e;
        } finally { await binding.finish(); }
    }
    return {attach, remembered, remember, prefill, verify};
})();

// A one-turn grant is kept only in this tab until admission. Closing the page
// never transfers the browser's directory handle or grants the next turn access.
const projects = (() => {
    const armed = new WeakMap(), dialog = $("#nativeDialog"), open = $("#nativeOpen");
    const bar = $("#nativeBar"), path = $("#nativePath"), suite = $("#nativeSuite");
    const allow = $("#nativeAllow"), notice = $("#nativeNotice");
    let draft;
    folderChoice.attach($("#nativePick"), path, notice, () => dialog.open && draft?.valid() && draft);
    path.oninput = () => { allow.disabled = !path.value.trim(); };
    for (const el of [open, $("#nativeTitle"), suite.options[0], ...dialog.querySelectorAll("label span")]) {
        el.textContent = t(el.textContent);
    }
    $("#nativeRisk").textContent = t("Tests run project code as your OS user, including edits made during the task. They can access files outside this folder. Up to three runs; the model receives the output.");
    suite.onchange = () => { $("#nativeRisk").hidden = !suite.value; };
    const action = async data => (await request("/workspace", data)).json();
    function disarm(chat) {
        const grant = armed.get(chat);
        if (!grant) return;
        armed.delete(chat);
        clearTimeout(grant.timer);
        void action({action:"revoke", chat:chat.id, folder:grant.folder, id:grant.id}).catch(() => {});
        if (current === chat) sync();
    }
    function sync() {
        if (!current) return;
        const stream = streams.get(current), pending = armed.get(current);
        const folder = workspace?.attachment();
        const enabled = !current.roleplay && !!folder && !workspace?.readOnly() && controls.policy(current) !== "read";
        if (pending && (pending.folder !== folder || !enabled)) return disarm(current);
        open.hidden = !enabled || !!stream || !!pending;
        bar.hidden = !(stream?.native || pending);
        if (!bar.hidden) {
            bar.querySelector("span").textContent = stream?.native ? t(stream.admitted ?
                "Background folder access is active for this task." : "Starting the task. Keep this page open for now.") :
                t(pending.suite ? "Next task: read, edit and run tests" : "Next task: read and edit") + " · " + pending.name;
            const stop = bar.querySelector("button");
            stop.textContent = t(stream?.native ? "Stop and revoke" : "Revoke");
            stop.onclick = () => stream?.native ? sendMessage() : disarm(current);
        }
    }
    open.onclick = () => {
        const chat = current, folder = workspace.attachment();
        const valid = () => current === chat && workspace.attachment() === folder && !streams.has(chat) && dialog.open;
        const binding = folder && workspace.bind(folderScope(), folder, valid);
        if (!binding || binding.readOnly || chat.roleplay) return;
        draft = {chat,folder,binding,valid};
        $("#nativeHelp").textContent = t("Allow Agent to read and edit supported text files in {folder} for the next message. Keep the Agent service running for up to 30 minutes. The selected model receives file excerpts. Return to this chat to answer questions or review commands. Stopping does not undo saved edits.").replace("{folder}", binding.folderName);
        notice.textContent = suite.value = "";
        path.value = folderChoice.remembered(chat, folder);
        delete path.dataset.edited;
        path.placeholder = t("Select {folder} on this computer").replace("{folder}", binding.folderName);
        suite.onchange();
        path.oninput();
        dialog.showModal();
        void folderChoice.prefill(chat, folder, path, valid);
        (path.value ? allow : $("#nativePick")).focus();
    };
    dialog.addEventListener("close", () => {
        if (!dialog.open) { void draft?.binding.finish(); draft = null; path.value = ""; }
    });
    allow.onclick = async () => {
        const item = draft;
        if (!item?.valid() || allow.disabled) return;
        const {chat,folder,binding} = item, directory = path.value.trim(), selected = suite.value;
        if (!directory) { path.focus(); return; }
        allow.disabled = path.disabled = suite.disabled = true;
        notice.textContent = "";
        try {
            const {id, proof} = await action({action:"challenge",chat:chat.id,folder});
            const grant = await binding.confirmDirectory(id, proof, () =>
                action({action:"grant",id,chat:chat.id,folder,directory,suite:selected}));
            if (!item.valid() || item !== draft) {
                void action({action:"revoke",chat:chat.id,folder,id}).catch(() => {});
                return;
            }
            folderChoice.remember(chat, folder, directory);
            armed.set(chat, {id,folder,name:grant.name,suite:selected,timer:setTimeout(() => disarm(chat),600000)});
            dialog.close();
            sync();
            input.focus();
        } catch (error) {
            if (item === draft) notice.textContent = t(error.message === "invalid_request"
                ? "The selected test program is unavailable." : "Choose the same folder you connected to this chat.");
        } finally {
            allow.disabled = path.disabled = suite.disabled = false;
        }
    };
    function take(chat, folder) {
        const grant = armed.get(chat);
        if (!grant || grant.folder !== folder) return "";
        clearTimeout(grant.timer);
        armed.delete(chat);
        return grant.id;
    }
    function ask(stream, chat, question) {
        const card = node("section", "", "command-review task-question");
        const answer = node("textarea");
        answer.rows = 2;
        answer.maxLength = 2000;
        answer.placeholder = t("Your answer");
        answer.setAttribute("aria-label", answer.placeholder);
        const send = node("button", t("Reply and continue"), "question-answer");
        send.type = "button";
        const issue = node("p","","command-issue");
        issue.setAttribute("role","alert");
        const actions = node("div","","command-actions");
        actions.append(node("span", deadlineLabel(question)), send);
        card.append(node("strong",question.text), answer, issue, actions);
        stream.commandCard = card;
        send.onclick = async () => {
            if (current !== chat || streams.get(chat) !== stream || stream.commandCard !== card || stream.stopping) return;
            if (!answer.value.trim()) { answer.focus(); return; }
            send.disabled = answer.disabled = true;
            try {
                await request("/task-reply", {chat:chat.id,request_id:stream.id,id:question.id,text:answer.value.trim()});
            } catch (error) {
                issue.textContent = errors[error.message] || t("Could not send. Try again.");
                send.disabled = answer.disabled = false;
            }
        };
    }
    return {sync,take,ask,disarm};
})();
