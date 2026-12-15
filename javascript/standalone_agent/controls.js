"use strict";

const controls = (() => {
    const trigger = $("#permissionOpen"), menu = $("#permissionMenu"), access = $("#accessDialog");
    const dialog = $("#goalDialog"), bar = $("#goalBar"), info = $("#goalInfo"), steps = $("#goalSteps");
    const action = $("#goalAction"), clear = $("#goalClear"), text = $("#goalText"), directory = $("#accessDirectory");
    const modes = {
        read:["Read only", "Inspect files and information. No edits, commands or creation plans."],
        ask:["Ask for approval", "Edit the connected folder. Ask before commands unless already approved."],
        auto:["Help me approve", "Also allow version and syntax checks automatically. Ask before other commands."],
        full:["Full access", "Run supported programs without asking. They can access other files and the internet."]
    };
    const states = {running:"In progress", paused:"Paused", completed:"Completed", blocked:"Blocked",
        review:"Needs review", limit:"Limit reached", unverified:"Progress not verified"};
    // Never grant authority from a saved conversation, assistant output or a resumed stream.
    const grants = new WeakMap();
    let tools = false, owner, pendingFolder, shown, accessDraft;
    const confirm = $("#accessConfirm"), issue = $("#accessIssue");
    const liveDraft = () => access.open && current === owner && !active && folder() === pendingFolder &&
        !workspace?.readOnly() && accessDraft;
    folderChoice.attach($("#accessPick"), directory, issue, liveDraft);
    const folder = () => workspace?.attachment() || "";
    const ordinary = () => current && !current.roleplay && !current.ticket;
    function policy(chat) {
        if (chat === current && grants.has(chat) &&
            (grants.get(chat).folder !== folder() || workspace?.readOnly())) grants.delete(chat);
        return grants.has(chat) ? "full" : ["read","auto"].includes(chat?.permission) ? chat.permission : "ask";
    }
    function automatic(stream, chat, proposal) {
        if (!proposal.automatic || stream.stopping || streams.get(chat) !== stream) return "";
        if (stream.permission === "full") {
            const grant = grants.get(chat);
            if (grant && grant === stream.grant && grant.folder === stream.attachment &&
                (!proposal.fixed_directory || grant.directory === proposal.fixed_directory)) return grant.directory || proposal.default_directory || "";
        }
        if (stream.permission === "auto" && chat.permission === "auto") {
            return proposal.fixed_directory || (!stream.attachment ? proposal.default_directory || "" : null);
        }
        return "";
    }
    function closeMenu(focus = false) {
        menu.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        if (focus) trigger.focus();
    }
    function choose(value) {
        closeMenu();
        if (!ordinary() || active || reading) return;
        if (value === "full") {
            owner = current;
            pendingFolder = folder();
            accessDraft = {};
            directory.disabled = false;
            issue.textContent = "";
            directory.value = folderChoice.remembered(current, pendingFolder) || grants.get(current)?.directory || "";
            delete directory.dataset.edited;
            directory.placeholder = pendingFolder ? t("Select {folder} on this computer").replace("{folder}",
                $("[data-file-workspace-name]").textContent) : t("Chat workspace (default)");
            $("#accessHelp").textContent = t(pendingFolder ?
                "Choose the same folder you connected to this chat. The selection is checked locally." :
                "No setup needed. Commands start in this chat's workspace. Choosing another starting folder does not move chat files.");
            $("#accessRisk").textContent = t("Programs run as your system user and may change any accessible file or use the network. Output goes to the selected model. Only this chat in this tab, until reload or a folder change.");
            locationChoice();
            access.showModal();
            const draft = accessDraft;
            void folderChoice.prefill(owner, pendingFolder, directory, () => liveDraft() === draft);
            return;
        }
        grants.delete(current);
        current.permission = value;
        if (value === "read") projects.disarm(current);
        window.syncProjectOutputs?.();
        archive.save(current);
        projects.sync();
        sync();
        input.focus();
    }
    for (const [key, [name, description]] of Object.entries(modes)) {
        const item = node("button");
        item.type = "button";
        item.dataset.mode = key;
        item.setAttribute("role", "menuitemradio");
        item.append(node("strong", t(name)), node("span", t(description)));
        item.onclick = () => choose(key);
        menu.append(item);
    }
    function openMenu() {
        if (trigger.disabled || trigger.hidden) return;
        if (!menu.hidden) return closeMenu(true);
        for (const item of menu.children) {
            item.setAttribute("aria-checked", String(item.dataset.mode === policy(current)));
            item.disabled = item.dataset.mode === "full" && !!workspace?.readOnly();
        }
        menu.hidden = false;
        const rect = trigger.getBoundingClientRect();
        menu.style.left = Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8)) + "px";
        menu.style.top = Math.max(8, rect.top - menu.offsetHeight - 6) + "px";
        trigger.setAttribute("aria-expanded", "true");
        menu.querySelector('[aria-checked="true"]').focus({preventScroll:true});
    }
    trigger.onclick = openMenu;
    menu.onkeydown = event => {
        if (event.key === "Escape") closeMenu(true);
        else if (["ArrowUp","ArrowDown"].includes(event.key)) {
            const choices = [...menu.querySelectorAll("button:enabled")];
            choices[(choices.indexOf(document.activeElement) + (event.key === "ArrowUp" ? -1 : 1) + choices.length) % choices.length].focus();
        } else return;
        event.preventDefault();
    };
    for (const event of ["pointerdown", "focusin"]) document.addEventListener(event, e => {
        if (!menu.hidden && !menu.contains(e.target) && !trigger.contains(e.target)) closeMenu();
    });
    window.addEventListener("resize", () => closeMenu());
    for (const el of document.querySelectorAll("#accessDialog :is(h2,span,button),#goalDialog :is(h2,button)")) el.textContent = t(el.textContent);
    function locationChoice() {
        const useDefault = !pendingFolder && !directory.value.trim();
        $("#accessDefault").hidden = !useDefault;
        $("#accessReset").hidden = useDefault || !!pendingFolder;
        directory.hidden = useDefault;
        confirm.disabled = !!pendingFolder && !directory.value.trim();
    }
    directory.oninput = () => {
        if (directory.hidden || pendingFolder) locationChoice();
    };
    $("#accessReset").onclick = () => { directory.value = ""; locationChoice(); };
    $("#accessCancel").onclick = () => access.close();
    confirm.onclick = async () => {
        const draft = liveDraft(), path = directory.value.trim();
        if (!draft || !ordinary() || confirm.disabled || (pendingFolder && !path)) return;
        confirm.disabled = directory.disabled = true;
        issue.textContent = "";
        try {
            if (pendingFolder) await folderChoice.verify(owner, pendingFolder, path, () => liveDraft() === draft);
            if (liveDraft() !== draft) return;
            grants.set(current, {folder:pendingFolder, directory:path});
            access.close();
            projects.sync();
            sync();
            input.focus();
        } catch {
            if (liveDraft() === draft) issue.textContent = t("Choose the same folder you connected to this chat.");
        } finally {
            if (accessDraft === draft) confirm.disabled = directory.disabled = false;
        }
    };
    function consume() {
        input.value = "";
        input.oninput();
    }
    function menuCommand() {
        if (!tools) return void ($("#message").textContent = t("This model connection has no tools enabled."));
        consume();
        openMenu();
    }
    function editGoal() {
        if (!tools) return void ($("#message").textContent = errors.goal_requires_tools);
        owner = current;
        text.value = current.goal?.text || "";
        text.oninput();
        $("#goalHelp").textContent = t("The Agent tracks a plan and checks progress for up to 30 minutes. You can pause and resume. Your permission settings still apply.");
        dialog.showModal();
        text.focus();
    }
    text.oninput = () => { $("#goalStart").disabled = !text.value.trim(); };
    $("#goalCancel").onclick = () => dialog.close();
    $("#goalStart").onclick = () => {
        dialog.close();
        if (current === owner && text.value.trim() && !active) void sendMessage(0, null, {text:text.value.trim()});
    };
    function resume() {
        if (!current.goal || active) return;
        if (goalAnswer(current)?.goal_state === "completed") return showStatus();
        void sendMessage(0, null, {text:current.goal.text, resume:true});
    }
    function showStatus() {
        consume();
        if (!current.goal) return void ($("#message").textContent = t("No goal set for this chat."));
        steps.hidden = false;
        goalProgress();
    }
    function liveCommand() {
        if (!ordinary() || !active || current.goal?.turn !== active) return false;
        const prompt = input.value.trim();
        if (/^\/(?:goal|目标)(?:\s+(?:status|状态))?$/i.test(prompt)) {
            showStatus();
            return true;
        }
        if (!/^\/(?:goal|目标)\s+(?:pause|暂停)$/i.test(prompt)) return false;
        consume();
        void sendMessage();
        return true;
    }
    clear.onclick = () => {
        if (active) return;
        delete current.goal;
        sync();
        archive.save(current);
    };
    function command(prompt) {
        if (!ordinary()) return false;
        if (/^\/(?:permissions?|权限)$/i.test(prompt)) { menuCommand(); return true; }
        const match = /^\/(?:goal|目标)(?:\s+([\s\S]*))?$/i.exec(prompt);
        if (!match) return false;
        const arg = match[1]?.trim();
        if (!arg) editGoal();
        else if (/^(status|状态|pause|暂停)$/i.test(arg)) showStatus();
        else if (/^(clear|清除)$/i.test(arg)) { consume(); clear.click(); }
        else if (/^(resume|继续)$/i.test(arg)) {
            if (current.goal) resume();
            else editGoal();
        } else return {text:arg};
        return true;
    }
    function goalAnswer(chat) {
        if (!chat.goal) return;
        const index = chat.turns.findLastIndex(row => row.turnId === chat.goal.turn);
        if (index >= 0) return chat.turns[index+1];
    }
    const plan = chat => goalAnswer(chat)?.activity?.findLast(e => e.steps)?.steps;
    function goalProgress() {
        const goal = ordinary() && current.goal;
        bar.hidden = !goal;
        if (!goal) return;
        if (shown !== goal) { shown = goal; steps.hidden = true; }
        const running = active === goal.turn, answer = goalAnswer(current);
        const state = running ? "running" : answer?.goal_state || "paused";
        const rows = plan(current) || [];
        const progress = rows.length ? ` · ${rows.filter(s => s.status === "completed").length}/${rows.length}` : "";
        info.querySelector("strong").textContent = t("Goal") + " · " + t(states[state]) + progress;
        info.querySelector("span").textContent = goal.text;
        info.title = goal.text;
        info.setAttribute("aria-expanded", String(!steps.hidden));
        steps.replaceChildren(node("div", goal.text), ...rows.map(row => node("div",
            `${t(({pending:"Pending", ...states, in_progress:"In progress"})[row.status])} · ${row.step}`)));
        action.hidden = state === "completed";
        action.textContent = t(running ? "Pause goal" : "Resume goal");
        action.disabled = stopping || reading || !connected || (!!active && !running);
        action.onclick = running ? () => sendMessage() : resume;
        clear.disabled = !!active;
    }
    info.onclick = () => { steps.hidden = !steps.hidden; goalProgress(); };
    function sync() {
        trigger.hidden = !ordinary() || !tools;
        trigger.disabled = !connected || !!active || reading;
        if (trigger.hidden || trigger.disabled) closeMenu();
        if (!ordinary()) { bar.hidden = true; return; }
        const mode = policy(current);
        trigger.dataset.mode = mode;
        trigger.querySelector("span").textContent = t(modes[mode][0]);
        trigger.title = t(modes[mode][1]);
        goalProgress();
    }
    return {sync, policy, command, liveCommand, menuCommand, editGoal, goalProgress, plan, automatic,
        grant:chat => grants.get(chat),
        configure(data) { tools = data.tools; }};
})();
