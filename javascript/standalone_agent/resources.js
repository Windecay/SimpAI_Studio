"use strict";
const resources = (() => {
    const panel = $("#resourceDialog"), locations = $("#locations"), list = $("#resourceList");
    const kind = $("#resourceKind"), query = $("#resourceQuery"), notice = $("#resourceNotice");
    const save = $("#publishDialog"), name = $("#publishName"), submit = $("#publishSave"), issue = $("#publishIssue");
    const api = async body => (await request("/resources", body)).json();
    const faults = {
        invalid_workflow:"This file is not a supported Comfy workflow.",
        workflow_library_unavailable:"The active ComfyD user folder is unavailable. Select a file manually.",
        workflow_layout_unsupported:"Could not build an editable layout for these nodes. The API draft is still available.",
        file_too_large:"The file exceeds 2 MiB.",
        resource_unavailable:"Could not access this folder or file."
    };
    const message = e => errors[e.message] || t(faults[e.message] || faults.resource_unavailable);
    let owner, serial = 0, timer;
    const live = () => panel.open && current === owner && !owner.deleted;
    for (const el of document.querySelectorAll("#resourceDialog :is(button,h2,option),#publishDialog :is(button,h2)")) {
        el.textContent = t(el.textContent);
    }
    function command(workflows) {
        const filter = workflows ? input.value.trim().replace(/^\/\S*\s*/, "") : "";
        input.value = "";
        input.oninput();
        void open(workflows, filter);
    }
    async function reveal(key) {
        if (!live()) return;
        try {
            if (key === "chat" && !owner.revision) {
                await archive.save(owner);
                if (!live() || !owner.revision) throw new Error("storage_failed");
            }
            await api({action:"open", kind:key, chat:owner.id});
        } catch (e) { if (live()) notice.textContent = message(e); }
    }
    function locationRow(key, title, path) {
        const entry = node("div", "", "resource-row");
        const info = node("div");
        info.append(node("strong", t(title)));
        if (path) info.append(node("span", path));
        const button = node("button", t("Open folder"));
        button.onclick = () => reveal(key);
        entry.append(info, button);
        locations.append(entry);
    }
    async function refresh() {
        const ticket = ++serial, source = kind.value;
        list.replaceChildren();
        notice.textContent = t("Working");
        try {
            const data = await api({action:"list", kind:source, query:query.value.trim()});
            if (!live() || ticket !== serial) return;
            notice.textContent = data.limited ? t("More matches available. Narrow your search.") :
                !data.items.length ? t("No matching workflows.") : "";
            for (const relative of data.items) {
                const row = node("div", "", "resource-row");
                row.append(node("bdi", relative));
                for (const edit of [false, true]) {
                    const button = node("button", t(edit ? "Edit with Agent" : "Use original JSON"));
                    button.onclick = async () => {
                        if (!live() || ticket !== serial || active) return;
                        try {
                            const file = await api({action:"read", kind:source, name:relative});
                            if (!live() || ticket !== serial) return;
                            if (!window.selectAgentWorkflow({text:file.text, name:relative.split("/").at(-1)}, edit)) {
                                notice.textContent = t("Connect Studio or ComfyD before using a workflow.");
                                return;
                            }
                            panel.close();
                            input.focus();
                        } catch (e) { if (live() && ticket === serial) notice.textContent = message(e); }
                    };
                    row.append(button);
                }
                list.append(row);
            }
        } catch (e) { if (live() && ticket === serial) notice.textContent = message(e); }
    }
    async function open(workflows, filter = "", source = "library") {
        if (!current || current.ticket || current.roleplay) return;
        owner = current;
        const ticket = ++serial;
        locations.replaceChildren();
        locations.hidden = workflows;
        $("#resourceTitle").textContent = t(workflows ? "Workflow library" : "Agent files");
        list.replaceChildren();
        query.value = filter.slice(0,160);
        kind.value = source;
        notice.textContent = "";
        panel.showModal();
        if (!workflows) {
            try {
                const data = await api({action:"locations", chat:owner.revision ? owner.id : ""});
                if (!live() || ticket !== serial) return;
                locationRow("chat", "This chat's workspace", data.chat || t("Created when first used."));
                locationRow("root", "Agent folder", data.root);
                locationRow("data", "Chats and tasks");
                locationRow("skills", "My skills");
                locationRow("drafts", "Workflow drafts");
                locationRow("snapshots", "Inference snapshots");
                if (data.library) locationRow("published", "Published workflows", data.library + "\\Agent");
                locations.append(node("p",t("A connected folder takes priority. Removing chats or task records keeps your files.")));
            } catch (e) { if (live()) notice.textContent = message(e); return; }
        } else query.focus();
        await refresh();
    }
    kind.onchange = refresh;
    query.oninput = () => {
        serial++;
        clearTimeout(timer);
        timer = setTimeout(refresh, 180);
    };
    $("#resourceFolder").onclick = () => reveal(kind.value);
    $("#resourceClose").onclick = () => panel.close();
    panel.onclose = () => { serial++; clearTimeout(timer); };
    $("#publishCancel").onclick = () => save.close();
    function publish(job) {
        if (current.id !== job.chat || current.roleplay) return;
        name.value = job.preset && job.preset !== "Agent.json" ? job.preset.replace(/\.json$/i,"") : `Agent-${job.id.slice(0,8)}`;
        $("#publishHelp").textContent = t("Save a visual workflow in the Agent library folder. Existing versions are kept. Select input media again in ComfyD.");
        issue.textContent = "";
        submit.disabled = false;
        submit.onclick = async () => {
            if (!name.value.trim() || current.id !== job.chat) return;
            submit.disabled = true;
            try {
                const result = await (await request("/jobs", {action:"publish", chat:job.chat, id:job.id,
                    backend:job.backend, revision:job.revision, name:name.value.trim()})).json();
                if (!save.open || current.id !== job.chat) return;
                save.close();
                await open(true, result.name);
            } catch (e) { issue.textContent = message(e); submit.disabled = false; }
        };
        save.showModal();
        name.select();
    }
    return {open, command, publish};
})();
