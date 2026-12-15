"use strict";

// Only a stored browser handle can restore access; group names are display labels.
const projectList = (() => {
    const list = $("#chatList"), search = $("#chatSearch"), open = $("#projectOpen");
    const context = $("#projectContext"), reconnect = $("#projectReconnect");
    const collapsed = new Set();
    let opening = false, selectedChat;
    for (const el of [open.querySelector("span"), reconnect, $("#projectSeparate")]) el.textContent = t(el.textContent);
    const scope = chat => folderScope(chat);
    const members = project => chats.filter(c => c.project?.id === project.id && !c.deleted && !c.ticket);
    const rootFor = chat => workspace?.selectedRoot(scope(chat));
    const canPick = () => workspace && typeof window.showDirectoryPicker === "function";

    function sync() {
        open.disabled = !connected || !current || reading || opening || !workspace;
        open.hidden = connected && !workspace;
        context.hidden = !current?.project || !!current.roleplay || !!current.ticket;
        window.syncProjectOutputs?.();
        if (context.hidden) return;
        const project = current.project;
        context.querySelector("strong").textContent = project.name;
        const restoring = workspace?.restoring(), attached = !!workspace?.attachment();
        context.querySelector("span").textContent = attached ? t("Project folder connected") :
            t(restoring ? "Connecting project folder…" : workspace?.canRestore() ?
                "Allow access to the saved project folder" : "Project folder disconnected");
        reconnect.textContent = t(workspace?.canRestore() ? "Restore project access" : "Reconnect folder");
        reconnect.hidden = attached || restoring || !workspace;
        if (attached && $("#message").textContent === errors.project_disconnected) $("#message").textContent = "";
        reconnect.disabled = opening || !!streams.get(current) || reading;
    }
    function selected(chat) {
        if (selectedChat !== chat) {
            selectedChat = chat;
            if (chat.project) collapsed.delete(chat.project.id);
        }
        sync();
    }
    async function same(root, other) {
        if (!other) return false;
        if (root === other) return true;
        try { return await root.isSameEntry(other); }
        catch { return false; }
    }
    function chooseGroup(name, choices) {
        const dialog = $("#projectMatch"), body = dialog.querySelector(".rp-body");
        $("#projectMatchTitle").textContent = t("Open project") + " · " + name;
        dialog.querySelector("p").textContent = t("There are saved projects with this name. Choose the original project by its chats, or keep this folder separate.");
        return new Promise(resolve => {
            let choice;
            const finish = value => { choice = value; dialog.close(); };
            for (const project of choices) {
                const button = node("button"), rows = members(project);
                button.append(node("strong", project.name + " · " + rows.length),
                    node("span", rows.slice(0,3).map(c => c.name || c.title || c.turns[0]?.text || c.draft || t("New chat"))
                        .map(value => value.slice(0,60)).join(" · ")));
                button.onclick = () => finish(project);
                body.append(button);
            }
            $("#projectCancel").onclick = () => dialog.close();
            $("#projectSeparate").onclick = () => finish(null);
            dialog.onclose = () => { body.replaceChildren(); resolve(choice); };
            dialog.showModal();
        });
    }
    async function find(root, allowChoice = true) {
        const seen = new Set(), known = new Set(), candidates = new Map();
        for (const chat of chats) {
            if (!chat.project || chat.ticket || chat.deleted) continue;
            if (chat.project.name === root.name.trim()) candidates.set(chat.project.id, chat.project);
            const other = rootFor(chat);
            if (other) known.add(chat.project.id);
            if (!other || seen.has(other)) continue;
            seen.add(other);
            if (await same(root, other)) return chat.project;
        }
        for (const project of candidates.values()) {
            if (known.has(project.id)) continue;
            const saved = await workspace.savedProject(project.id);
            if (saved) {
                known.add(project.id);
                if (await same(root, saved.root)) return project;
            }
        }
        const choices = [...candidates.values()].filter(project => !known.has(project.id));
        if (!allowChoice || !choices.length) return null;
        const choice = await chooseGroup(root.name, choices);
        if (choice === undefined) throw new DOMException("Cancelled", "AbortError");
        return choice;
    }
    async function assign(bound, root, explicit, sameFolder, valid) {
        const chat = current;
        if (!chat || chat.id !== bound.conversation || chat.roleplay || chat.ticket || chat.deleted) return false;
        const group = explicit || (sameFolder && chat.project) || await find(root);
        if (!valid() || current !== chat || chat.deleted) return false;
        const name = root.name.trim();
        if (!name || name.length > 255 || /[/\\:\x00-\x1f]/.test(name)) {
            $("#message").textContent = t("Choose a named project folder, not a drive.");
            return false;
        }
        const project = group || {id:crypto.randomUUID(), name};
        if (chat.project?.id !== project.id) {
            chat.project = project;
            collapsed.delete(project.id);
            search.value = "";
            navigation();
            void archive.save(chat);
        }
        return true;
    }
    async function start(project = null, reconnecting = false) {
        if (opening || reading || !current || !workspace) return;
        if (!canPick()) return workspace.settings();
        const previous = current;
        opening = true;
        sync();
        try {
            if (reconnecting && workspace.canRestore()) {
                if (!await workspace.restoreAccess() && current === previous) throw new Error("folder");
                return;
            }
            const existing = project && members(project).find(c => rootFor(c));
            let root = existing && rootFor(existing);
            let readOnly = existing && workspace.readOnly(scope(existing));
            if (project && !root && (!reconnecting || !workspace.hasSelection())) {
                const saved = await workspace.savedProject(project.id);
                if (current !== previous || reading) return;
                root = saved?.root;
                readOnly = saved?.readOnly;
            }
            if (!root) {
                root = await window.showDirectoryPicker({mode:"readwrite"});
                if (current !== previous || reading) return;
                const match = await find(root, !project);
                if (current !== previous || reading) return;
                if (project) {
                    if ((match && match.id !== project.id) || root.name.trim() !== project.name) {
                        throw new Error("wrong_project");
                    }
                    // A different browser origin may have only the archived group, not its handle.
                    if (!match && !confirm(t("Reconnect the selected folder to project “{name}”? Only continue if it is the original folder.")
                        .replace("{name}", project.name))) return;
                } else if (match) {
                    search.value = "";
                    collapsed.delete(match.id);
                    const recent = members(match)[0];
                    await archive.choose(recent);
                    await workspace.ready(scope(recent));
                    if (current !== recent || workspace.attachment() || active) return;
                    project = match;
                    reconnecting = true;
                } else project = {id:crypto.randomUUID(), name:root.name.trim()};
            }
            if (!reconnecting) {
                search.value = "";
                newChat();
            }
            if (current.roleplay || current.ticket || active || (reconnecting && current.project?.id !== project.id)) return;
            if (!await workspace.connectProject(root, project, !!readOnly)) throw new Error("folder");
        } catch (error) {
            if (error.name !== "AbortError") $("#message").textContent = t(error.message === "wrong_project"
                ? "This folder does not match the project. Choose its original folder."
                : "Could not connect the project folder. Try again.");
        } finally {
            opening = false;
            sync();
        }
    }
    function begin() {
        const groups = new Map(), plain = [], query = search.value.trim().toLocaleLowerCase();
        const matches = text => text.toLocaleLowerCase().includes(query);
        function add(chat, row, title) {
            const project = chat.project;
            if (!project) {
                if (matches(title)) plain.push(row);
                return;
            }
            if (!groups.has(project.id)) groups.set(project.id, {project, rows:[], waiting:false});
            const group = groups.get(project.id);
            if (matches(project.name) || matches(title)) group.rows.push(row);
            if (chat.background?.waiting || streams.get(chat)?.commandCard) group.waiting = true;
        }
        function render() {
            const fragment = document.createDocumentFragment();
            const shown = [...groups.values()].filter(g => g.rows.length);
            if (shown.length) fragment.append(node("h2", t("Projects")));
            for (const {project, rows, waiting} of shown) {
                const section = node("section", "", "project-group"), head = node("div", "", "project-head");
                const toggle = node("button"), create = node("button", "+", "project-new");
                const nested = node("div", "", "project-chats");
                const duplicate = [...groups.values()].some(g => g.project.id !== project.id && g.project.name === project.name);
                const name = project.name + (duplicate ? ` · ${project.id.slice(0,4)}` : "");
                section.dataset.project = project.id;
                section.classList.toggle("selected", current?.project?.id === project.id);
                toggle.title = name;
                toggle.append(node("bdi", name), node("small", waiting ? "●" : String(rows.length)));
                toggle.setAttribute("aria-expanded", String(!!query || !collapsed.has(project.id)));
                nested.hidden = !query && collapsed.has(project.id);
                toggle.onclick = () => {
                    nested.hidden = !nested.hidden;
                    toggle.setAttribute("aria-expanded", String(!nested.hidden));
                    if (nested.hidden) collapsed.add(project.id);
                    else collapsed.delete(project.id);
                };
                create.title = create.ariaLabel = t("New chat in {name}").replace("{name}", name);
                create.onclick = () => start(project);
                create.disabled = !workspace || reading;
                head.append(toggle, create);
                nested.append(...rows);
                section.append(head, nested);
                fragment.append(section);
            }
            if (plain.length) fragment.append(node("h2", t(groups.size ? "Other chats" : "Local chats")), ...plain);
            if (!fragment.childElementCount && query) fragment.append(node("p", t("No matching projects or chats.")));
            list.replaceChildren(fragment);
        }
        return {add, render};
    }
    open.onclick = () => start();
    reconnect.onclick = () => start(current.project, true);
    search.oninput = () => { navigation(); list.scrollTop = 0; };
    search.onkeydown = e => {
        if (e.isComposing) return;
        if (e.key === "Escape") { search.value = ""; search.oninput(); }
        if (e.key === "Enter") list.querySelector(".chat-row button")?.click();
    };
    return {begin, selected, sync, assign, connecting:() => opening};
})();
