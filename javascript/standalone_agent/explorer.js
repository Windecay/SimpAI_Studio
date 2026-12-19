"use strict";

// Browsing never connects a folder or sends a file to the model.
const explorer = (() => {
    const panel = $("#fileDesk"), trigger = $("#deskOpen"), source = $("#deskSource");
    const files = $("#deskFiles"), results = $("#deskResults"), wide = $("#deskWide");
    const list = $("#deskList"), preview = $("#deskPreview"), info = $("#deskInfo"), tools = $("#deskTools");
    const up = $("#deskUp"), refresh = $("#deskRefresh"), viewToggle = $("#deskView"), addSelected = $("#deskAddSelected");
    const title = $("#deskPath"), mode = $("#deskMode");
    const copy = $("#deskCopy"), connect = $("#deskConnect"), reveal = $("#deskReveal");
    let owner, attached = "", view = "", path = "", file = false, serial = 0, url = "", frame;
    let jobs = new Map(), outputs = [], selected = "", grid = false;
    const selectedFiles = new Set(), thumbUrls = new Set();
    const contextMenu = node("div", "", "desk-context-menu");
    contextMenu.hidden = true;
    contextMenu.append(node("button", t("Open")), node("button", t("Add as reference")));
    document.body.append(contextMenu);
    const label = (el, name) => { el.title = el.ariaLabel = t(name); };
    for (const el of document.querySelectorAll("#deskOpen span,#deskFiles,#deskResults span,#fileDesk option,#deskConnect,#deskReveal,#deskCopy,#deskLocations,#deskLibrary")) {
        el.textContent = t(el.textContent);
    }
    label(trigger, "Files & results");
    label(source, "File location");
    label(up, "Back to folder");
    label(refresh, "Refresh");
    label(viewToggle, "Switch file view");
    label(addSelected, "Add selected");
    label($("#deskClose"), "Close side panel");
    const available = () => owner && current === owner && !owner.deleted && !owner.roleplay && !owner.ticket;
    const valid = id => id === serial && !panel.hidden && available();
    const api = body => request("/resources", {...body, kind:"chat", chat:owner.id});
    const errorText = err => errors[err.message] || t({
        file_too_large:"This file is too large to preview.", file_not_found:"The file or folder is no longer available.",
        asset_unavailable:"This result is unavailable. Check the generation service.",
    }[err.message] || "Could not open this file. Refresh and try again.");
    let releaseZoom;
    function imageViewer(host, image) {
        const stage = node("div", "", "desk-zoom-stage");
        const bar = node("div", "", "desk-zoom-bar");
        let scale = 1, x = 0, y = 0, drag;
        function control(text, name, action) {
            const button = node("button", text);
            button.type = "button";
            label(button, name);
            button.onclick = action;
            bar.append(button);
            return button;
        }
        const out = control("−", "Zoom out", () => zoom(scale / 1.25));
        const reset = control("100%", "Fit to window", () => zoom(1));
        const plus = control("+", "Zoom in", () => zoom(scale * 1.25));
        function paint() {
            const w = stage.clientWidth, h = stage.clientHeight;
            if (!w || !h || !image.naturalWidth) return;
            const fit = Math.min(w / image.naturalWidth, h / image.naturalHeight);
            const clamp = (v, extent) => Math.sign(v) * Math.min(Math.abs(v), Math.max(0, extent / 2));
            x = clamp(x, image.naturalWidth * fit * scale - w);
            y = clamp(y, image.naturalHeight * fit * scale - h);
            image.style.transform = `translate(${x}px,${y}px) scale(${scale})`;
            stage.classList.toggle("zoomed", scale > 1);
            reset.textContent = `${Math.round(scale * 100)}%`;
            out.disabled = scale === 1;
            plus.disabled = scale === 8;
        }
        function zoom(value, event) {
            const next = Math.max(1, Math.min(8, value));
            const rect = stage.getBoundingClientRect();
            const dx = event ? event.clientX - rect.left - rect.width / 2 : 0;
            const dy = event ? event.clientY - rect.top - rect.height / 2 : 0;
            x = dx + (x - dx) * next / scale;
            y = dy + (y - dy) * next / scale;
            scale = next;
            paint();
        }
        stage.addEventListener("wheel", e => {
            if (!e.deltaY) return;
            e.preventDefault();
            zoom(scale * (e.deltaY < 0 ? 1.15 : 1 / 1.15), e);
        }, {passive:false});
        stage.ondblclick = e => zoom(scale > 1 ? 1 : 2, e);
        stage.onpointerdown = e => {
            if (scale === 1 || e.button !== 0 || !e.isPrimary) return;
            stage.setPointerCapture(e.pointerId);
            drag = {id:e.pointerId, x:e.clientX - x, y:e.clientY - y};
        };
        stage.onpointermove = e => {
            if (drag?.id !== e.pointerId) return;
            x = e.clientX - drag.x;
            y = e.clientY - drag.y;
            paint();
        };
        stage.onlostpointercapture = () => { drag = null; };
        image.draggable = false;
        image.onload = paint;
        stage.append(image);
        host.replaceChildren(stage, bar);
        const observer = new ResizeObserver(paint);
        observer.observe(stage);
        return () => observer.disconnect();
    }
    function clear() {
        serial++;
        releaseZoom?.();
        releaseZoom = null;
        if (url) URL.revokeObjectURL(url);
        url = "";
        frame = null;
        preview.replaceChildren();
        for (const value of thumbUrls) URL.revokeObjectURL(value);
        thumbUrls.clear();
        preview.hidden = mode.hidden = copy.hidden = true;
        copy.onclick = mode.onclick = null;
        info.textContent = "";
    }
    function closeContext() { contextMenu.hidden = true; contextMenu.dataset.path = ""; }
    function showContext(event, item, result = null) {
        event.preventDefault();
        const [open, add] = contextMenu.querySelectorAll("button");
        contextMenu.dataset.path = item.path || "";
        contextMenu.dataset.key = result ? result.key : "";
        open.onclick = () => { closeContext(); result ? output(result) : browse(item.path, true); };
        add.onclick = () => {
            closeContext();
            if (result) window.useJobReference?.(result.job, result.index);
            else {
                selectedFiles.clear();
                selectedFiles.add(result ? `result:${result.key}` : item.path);
                updateSelection();
                void addMarked();
            }
        };
        contextMenu.hidden = false;
        contextMenu.style.left = `${Math.min(event.clientX, innerWidth - 190)}px`;
        contextMenu.style.top = `${Math.min(event.clientY, innerHeight - 90)}px`;
    }
    function updateSelection() {
        for (const entry of list.querySelectorAll("[data-desk-path],[data-desk-key]")) {
            const key = entry.dataset.deskPath || `result:${entry.dataset.deskKey}`;
            entry.classList.toggle("is-selected", selectedFiles.has(key));
            entry.setAttribute("aria-selected", String(selectedFiles.has(key)));
        }
        addSelected.hidden = !selectedFiles.size;
        addSelected.textContent = t("Add selected") + ` (${selectedFiles.size})`;
    }
    async function addMarked() {
        if (!selectedFiles.size) return;
        const id = serial, paths = [...selectedFiles];
        try {
            const files = [];
            for (const value of paths) {
                if (value.startsWith("result:")) {
                    const [, job, index] = value.split(":");
                    const item = outputs.find(row => row.job.id === job && String(row.index) === index);
                    if (item) window.useJobReference?.(item.job, item.index);
                    continue;
                }
                const response = await api({action:"preview", path:value});
                if (!response.ok) throw new Error("file_not_found");
                const blob = await response.blob();
                files.push(new File([blob], value.split("/").at(-1), {type:blob.type || "application/octet-stream"}));
            }
            if (valid(id)) {
                const issue = await addAttachments(files, () => valid(id));
                if (!issue) selectedFiles.clear();
            }
        } catch (error) {
            if (valid(id)) info.textContent = errorText(error);
        } finally {
            updateSelection();
        }
    }
    function entryThumb(item, entry) {
        if (item.kind !== "file" || !/\.(?:png|jpe?g|webp|gif)$/i.test(item.path)) return;
        void api({action:"preview", path:item.path}).then(async response => {
            if (!response.ok || !entry.isConnected) return;
            const blob = await response.blob();
            if (!entry.isConnected) return;
            const image = node("img", "", "desk-thumb");
            image.alt = item.path.split("/").at(-1);
            image.src = URL.createObjectURL(blob);
            thumbUrls.add(image.src);
            entry.prepend(image);
        }).catch(() => {});
    }
    function resultThumb(item, entry) {
        if (!item.job.assets[item.index]?.mime.startsWith("image/")) return;
        void request(`/result/${item.job.id}/${item.index}`).then(async response => {
            if (!response.ok || !entry.isConnected) return;
            const blob = await response.blob();
            const image = node("img", "", "desk-thumb");
            image.alt = item.name;
            image.src = URL.createObjectURL(blob);
            thumbUrls.add(image.src);
            entry.prepend(image);
        }).catch(() => {});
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
        selectedFiles.clear();
        updateSelection();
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
        preview.oncontextmenu = event => showContext(event, result || {path:name}, result);
        if (kind === "image") releaseZoom = imageViewer(preview, el);
        else preview.replaceChildren(el);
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
        if (kind === "image") preview.lastElementChild.prepend(add);
        else preview.append(add);
    }
    function textPreview(text, id) {
        preview.hidden = copy.hidden = false;
        preview.replaceChildren(node("pre", text));
        preview.oncontextmenu = event => showContext(event, {path}, null);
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
            entry.draggable = isFile;
            entry.dataset.deskPath = item.path;
            entry.setAttribute("aria-selected", String(selectedFiles.has(item.path)));
            const name = item.path.split("/").at(-1);
            entry.append(node("span", isFile ? name.split(".").at(-1).toUpperCase() : "▸", "desk-kind"), node("bdi", name));
            entry.title = item.path;
            entry.onclick = event => {
                if (event.ctrlKey || event.metaKey) {
                    if (isFile) {
                        if (selectedFiles.has(item.path)) selectedFiles.delete(item.path);
                        else selectedFiles.add(item.path);
                        updateSelection();
                    }
                    return;
                }
                browse(item.path, isFile);
            };
            entry.oncontextmenu = event => showContext(event, item);
            entry.ondragstart = event => {
                if (!isFile) return;
                event.dataTransfer.effectAllowed = "copy";
                event.dataTransfer.setData("application/x-simpai-workspace-file", item.path);
                event.dataTransfer.setData("text/plain", item.path);
            };
            entryThumb(item, entry);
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
            row.dataset.deskKey = item.key;
            row.draggable = true;
            row.append(node("span", item.type, "desk-kind"), node("bdi", item.name));
            row.title = item.name;
            row.setAttribute("aria-pressed", String(selected === item.key));
            row.onclick = event => {
                if (event.ctrlKey || event.metaKey) {
                    const key = `result:${item.key}`;
                    if (selectedFiles.has(key)) selectedFiles.delete(key);
                    else selectedFiles.add(key);
                    updateSelection();
                    return;
                }
                output(item);
            };
            row.oncontextmenu = event => showContext(event, item, item);
            row.ondragstart = event => {
                event.dataTransfer.effectAllowed = "copy";
                event.dataTransfer.setData("application/x-simpai-result", JSON.stringify({job:item.job.id, index:item.index}));
                event.dataTransfer.setData("text/plain", item.name);
            };
            list.append(row);
            resultThumb(item, row);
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
    async function reference(job, index, name) {
        if (!available() || job.chat !== owner.id) return;
        setView("reference");
        const id = serial;
        list.hidden = true;
        $("#deskFolders").hidden = true;
        info.textContent = t("Working");
        try {
            const blob = await (await request(`/reference-preview/${job.id}/${index}`, null, false, encodeURIComponent(job.chat))).blob();
            if (!valid(id)) return;
            info.textContent = name;
            media(blob, name);
        } catch (e) { if (valid(id)) info.textContent = errorText(e); }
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
    files.onclick = () => { if (view === "results" || view === "reference") attached ? workspace.browseFolder() : browse(); };
    results.onclick = () => { if (view !== "results") result(); };
    source.onchange = () => source.value === "local" ? workspace.browseFolder() : browse();
    viewToggle.onclick = () => {
        grid = !grid;
        viewToggle.setAttribute("aria-pressed", String(grid));
        viewToggle.textContent = grid ? "☷" : "▦";
        panel.classList.toggle("desk-grid", grid);
    };
    addSelected.onclick = () => void addMarked();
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
    document.addEventListener("click", event => {
        if (!contextMenu.hidden && !contextMenu.contains(event.target)) closeContext();
    });
    document.addEventListener("dragover", event => {
        if (!event.dataTransfer?.types.includes("application/x-simpai-workspace-file")
            && !event.dataTransfer?.types.includes("application/x-simpai-result")) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
    });
    document.addEventListener("drop", event => {
        const transfer = event.dataTransfer;
        if (!transfer) return;
        const path = transfer.getData("application/x-simpai-workspace-file");
        const resultData = transfer.getData("application/x-simpai-result");
        if (!path && !resultData) return;
        event.preventDefault();
        if (!event.target.closest("#compose,form,#dropLayer")) return;
        if (path) {
            selectedFiles.clear();
            selectedFiles.add(path);
            void addMarked();
            return;
        }
        try {
            const item = JSON.parse(resultData);
            const job = jobs.get(item.job);
            if (job) window.useJobReference?.(job, item.index);
        } catch {}
    });
    return {select, folder, local, result, reference, imageViewer, jobs(data) { jobs = data; collect(); },
        written() { if (view === "chat" && !file) void browse(path); }};
})();
