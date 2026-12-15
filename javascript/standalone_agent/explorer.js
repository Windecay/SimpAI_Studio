"use strict";

// Browsing never connects a folder or sends a file to the model.
const explorer = (() => {
    const panel = $("#fileDesk"), trigger = $("#deskOpen"), source = $("#deskSource");
    const files = $("#deskFiles"), results = $("#deskResults"), wide = $("#deskWide");
    const list = $("#deskList"), preview = $("#deskPreview"), info = $("#deskInfo"), tools = $("#deskTools");
    const up = $("#deskUp"), refresh = $("#deskRefresh"), title = $("#deskPath"), mode = $("#deskMode");
    const copy = $("#deskCopy"), connect = $("#deskConnect"), reveal = $("#deskReveal");
    let owner, attached = "", view = "", path = "", file = false, serial = 0, url = "", frame;
    let jobs = new Map(), outputs = [], selected = "";
    const label = (el, name) => { el.title = el.ariaLabel = t(name); };
    for (const el of document.querySelectorAll("#deskOpen span,#deskFiles,#deskResults span,#fileDesk option,#deskConnect,#deskReveal,#deskCopy,#deskLocations,#deskLibrary")) {
        el.textContent = t(el.textContent);
    }
    label(trigger, "Files & results");
    label(source, "File location");
    label(up, "Back to folder");
    label(refresh, "Refresh");
    label($("#deskClose"), "Close side panel");
    const available = () => owner && current === owner && !owner.deleted && !owner.roleplay && !owner.ticket;
    const valid = id => id === serial && !panel.hidden && available();
    const api = body => request("/resources", {...body, kind:"chat", chat:owner.id});
    const errorText = err => errors[err.message] || t({
        file_too_large:"This file is too large to preview.", file_not_found:"The file or folder is no longer available.",
        asset_unavailable:"This result is unavailable. Check the generation service.",
    }[err.message] || "Could not open this file. Refresh and try again.");
    function clear() {
        serial++;
        if (url) URL.revokeObjectURL(url);
        url = "";
        frame = null;
        preview.replaceChildren();
        preview.hidden = mode.hidden = copy.hidden = true;
        copy.onclick = mode.onclick = null;
        info.textContent = "";
    }
    function expand(value) {
        panel.classList.toggle("expanded", value);
        wide.setAttribute("aria-pressed", String(value));
        label(wide, value ? "Restore panel size" : "Expand panel");
    }
    function setView(next) {
        const wasLocal = view === "local";
        view = next;
        clear();
        list.replaceChildren();
        selected = "";
        panel.hidden = !next;
        trigger.setAttribute("aria-expanded", String(!!next));
        if (!next) expand(false);
        files.setAttribute("aria-pressed", String(next !== "results"));
        results.setAttribute("aria-pressed", String(next === "results"));
        $("#deskFolders").hidden = next === "results";
        $("#deskLocal").hidden = next !== "local";
        source.value = next === "local" ? "local" : "chat";
        tools.hidden = next !== "chat";
        list.hidden = next === "local";
        reveal.hidden = next !== "chat";
        if (wasLocal && next !== "local") workspace?.closeBrowser();
    }
    function close() {
        setView("");
        if (!trigger.hidden) trigger.focus({preventScroll:true});
    }
    function media(blob, name, result) {
        const kind = blob.type.split("/")[0];
        if (!["image", "video", "audio"].includes(kind)) throw new Error("asset_unavailable");
        const el = node(kind === "image" ? "img" : kind);
        el.controls = true;
        el.alt = name;
        el.ariaLabel = name;
        el.onerror = () => { if (el.isConnected) info.textContent = t("Could not display this media."); };
        el.src = url = URL.createObjectURL(blob);
        preview.hidden = false;
        preview.replaceChildren(el);
        if (result && result.job.state !== "done") return;
        const add = node("button", t("Add as reference"));
        const id = serial;
        add.onclick = async () => {
            if (!valid(id)) return;
            if (result) return window.useJobReference(result.job, result.index);
            add.disabled = true;
            const file = new File([blob], name.split("/").at(-1), {type:blob.type});
            const issue = await addAttachments([file], () => valid(id));
            if (valid(id)) {
                add.disabled = false;
                info.textContent = issue || t("Reference added.");
            }
        };
        preview.append(add);
    }
    function textPreview(text, id) {
        preview.hidden = copy.hidden = false;
        preview.replaceChildren(node("pre", text));
        copy.onclick = async () => {
            try {
                await navigator.clipboard.writeText(text);
                if (valid(id)) info.textContent = t("File contents copied.");
            } catch { if (valid(id)) info.textContent = t("Could not copy the file contents."); }
        };
        if (/\.html?$/i.test(path)) {
            mode.hidden = false;
            mode.textContent = t("Preview");
            mode.onclick = () => browse(path, true, true);
        }
    }
    async function pagePreview(id) {
        const check = () => { if (!valid(id)) throw new Error("cancelled"); };
        const renderer = await import("/vlm_workspace_preview.js?v=2");
        let remaining = 64 * 1024 * 1024, count = 0;
        const read = async relative => {
            check();
            if (++count > 96 || remaining <= 0) throw new Error("file_too_large");
            const blob = await (await api({action:"preview", path:relative})).blob();
            check();
            remaining -= blob.size;
            if (remaining < 0) throw new Error("file_too_large");
            return blob;
        };
        const result = await renderer.createPage(path, read, check);
        check();
        preview.hidden = false;
        frame = renderer.mountPage(preview, result.document, path, "/preview.html");
        info.textContent = result.limited ? t("Some preview resources could not be loaded.") : "";
    }
    window.addEventListener("message", event => {
        if (frame && event.origin === "null" && event.source === frame.contentWindow?.frames[0] &&
            event.data === "simpai-workspace-preview-error") info.textContent = t("The preview page reported a script error.");
    });
    async function entries(id, offset = 0) {
        const data = !owner.revision ? {items:[]} : await (await api({action:"browse", directory:path, offset})).json();
        if (!valid(id)) return;
        info.textContent = data.limited ? t("Only the first 2,048 directory entries were checked.") : "";
        for (const item of data.items) {
            const isFile = item.kind === "file";
            const entry = node("button", "", "desk-entry");
            const name = item.path.split("/").at(-1);
            entry.append(node("span", isFile ? name.split(".").at(-1).toUpperCase() : "▸", "desk-kind"), node("bdi", name));
            entry.title = item.path;
            entry.onclick = () => browse(item.path, isFile);
            list.append(entry);
        }
        if (data.next_offset) {
            const more = node("button", t("Show more"));
            more.onclick = async () => {
                more.disabled = true;
                try { await entries(id, data.next_offset); more.remove(); }
                catch (e) { if (valid(id)) { more.disabled = false; info.textContent = errorText(e); } }
            };
            list.append(more);
        }
        if (!list.childElementCount) list.append(node("p", t(path ? "No supported files in this folder." :
            "Files saved by the Agent in this chat will appear here."), "desk-empty"));
    }
    async function browse(relative = "", isFile = false, page = false) {
        if (!available()) return;
        setView("chat");
        const id = serial;
        path = relative;
        file = isFile;
        up.disabled = !path;
        title.textContent = title.title = path || t("Chat workspace");
        refresh.onclick = () => browse(path, file, page);
        list.hidden = file;
        info.textContent = t("Working");
        try {
            if (!file) return await entries(id);
            if (page) {
                mode.hidden = false;
                mode.textContent = t("Source code");
                mode.onclick = () => browse(path, true);
                return await pagePreview(id);
            }
            const blob = await (await api({action:"preview", path})).blob();
            if (!valid(id)) return;
            info.textContent = "";
            if (blob.type.startsWith("text/")) {
                const text = await blob.text();
                if (valid(id)) textPreview(text, id);
            } else media(blob, path);
        } catch (e) { if (valid(id)) info.textContent = errorText(e); }
    }
    async function output(item) {
        clear();
        const id = serial;
        selected = item.key;
        for (const button of list.children) button.setAttribute("aria-pressed", String(button.dataset.key === selected));
        info.textContent = t("Working");
        try {
            const blob = await (await request(`/result/${item.job.id}/${item.index}`)).blob();
            if (!valid(id)) return;
            info.textContent = "";
            media(blob, item.name, item);
        } catch (e) { if (valid(id)) info.textContent = errorText(e); }
    }
    function renderResults(key) {
        list.replaceChildren();
        if (!outputs.length) {
            clear();
            selected = "";
            list.append(node("p", t("Images, videos and audio generated in this chat will appear here."), "desk-empty"));
            return;
        }
        for (const item of outputs) {
            const row = node("button", "", "desk-entry");
            row.dataset.key = item.key;
            row.append(node("span", item.type, "desk-kind"), node("bdi", item.name));
            row.title = item.name;
            row.setAttribute("aria-pressed", String(selected === item.key));
            row.onclick = () => output(item);
            list.append(row);
        }
        const target = outputs.find(item => item.key === key) || outputs[0];
        if (selected !== target.key) void output(target);
    }
    function collect() {
        outputs = [];
        if (available()) for (const turn of [...owner.turns].reverse()) {
            const job = jobs.get(turn.job);
            if (!job || job.chat !== owner.id || !job.assets?.length) continue;
            job.assets?.forEach((asset, index) => {
                const type = asset.mime.split("/").at(-1).toUpperCase();
                outputs.push({job, index, type, key:`${job.id}:${index}`,
                    name:`${t("Result")} ${index+1} · ${job.instruction || job.preset || type}`});
            });
        }
        results.lastElementChild.hidden = !outputs.length;
        results.lastElementChild.textContent = outputs.length;
        if (view === "results") renderResults(selected);
    }
    function result(job, index = 0) {
        if (!available()) return;
        setView("results");
        renderResults(job && `${job}:${index}`);
    }
    function local(open) {
        if (open && available()) setView("local");
        else if (view === "local") setView("");
    }
    function folder(id) {
        attached = id;
        source.options[1].hidden = !id;
        source.hidden = !id;
        connect.hidden = !workspace;
        connect.textContent = t(workspace?.hasSelection() ? "Folder settings" : "Connect folder");
        if (id) source.options[1].textContent = $("[data-file-workspace-name]").textContent || t("Connected folder");
        if (!id && view === "local") void browse();
    }
    function select(chat) {
        if (chat === owner && !chat.roleplay) return;
        const keepOpen = !!view;
        setView("");
        owner = chat;
        trigger.hidden = !available();
        folder("");
        collect();
        if (keepOpen && available()) void browse();
    }
    expand(false);
    trigger.onclick = () => view ? close() : attached ? workspace.browseFolder() : browse();
    files.onclick = () => { if (view === "results") attached ? workspace.browseFolder() : browse(); };
    results.onclick = () => { if (view !== "results") result(); };
    source.onchange = () => source.value === "local" ? workspace.browseFolder() : browse();
    connect.onclick = () => workspace?.settings();
    reveal.onclick = async () => {
        const id = serial, chat = owner;
        try {
            if (!chat.revision) await archive.save(chat);
            if (valid(id) && chat.revision) await api({action:"open"});
        } catch (e) { if (valid(id)) info.textContent = errorText(e); }
    };
    up.onclick = () => browse(path.split("/").slice(0,-1).join("/"));
    wide.onclick = () => expand(!panel.classList.contains("expanded"));
    $("#deskClose").onclick = close;
    $("#deskLibrary").onclick = () => resources.open(true);
    $("#deskLocations").onclick = () => resources.open(false);
    panel.addEventListener("keydown", event => {
        if (event.key !== "Escape" || event.defaultPrevented) return;
        if (panel.classList.contains("expanded")) expand(false);
        else close();
    });
    return {select, folder, local, result, jobs(data) { jobs = data; collect(); },
        written() { if (view === "chat" && !file) void browse(path); }};
})();
