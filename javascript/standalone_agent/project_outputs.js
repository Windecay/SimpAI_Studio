"use strict";

// Only the original browser attachment can receive automatic writes. A project name,
// a model-supplied path, or an imported conversation never grants file access.
const projectOutputs = (() => {
    const option = $("#projectAutosave"), toggle = option.querySelector("input");
    option.querySelector("span").textContent = t("Save new results to outputs/");
    const extensions = {"image/png":"png", "image/jpeg":"jpg", "image/webp":"webp", "video/mp4":"mp4",
        "video/webm":"webm", "video/quicktime":"mov", "video/x-matroska":"mkv", "audio/ogg":"ogg",
        "audio/mpeg":"mp3", "audio/wav":"wav", "audio/x-wav":"wav", "audio/flac":"flac",
        "audio/mp4":"m4a", "audio/webm":"weba"};
    const state = new Map(), disabled = new Set(), stamps = new Map();
    let jobs = new Map(), tail = Promise.resolve();
    const read = key => { try { return localStorage.getItem(key); } catch { return null; } };
    const store = (key, value) => { try { localStorage.setItem(key, value); } catch {} };
    const setting = chat => `simpai:auto-output:${folderOwner}:${chat.id}`;
    const enabled = chat => !disabled.has(setting(chat)) && read(setting(chat)) !== "off";
    function attachment(chat) {
        if (!workspace || !chat?.project || chat.deleted || chat.ticket || chat.roleplay || chat.permission === "read") return "";
        const scope = folderScope(chat);
        return workspace.readOnly(scope) ? "" : workspace.outputFolder(scope);
    }
    function destination(chat) {
        const id = attachment(chat);
        return id && enabled(chat) ? {output_folder:id} : {};
    }
    function filepath(job, index) {
        const ext = extensions[job.assets[index]?.mime];
        if (!ext || !/^[0-9a-f]{32}$/.test(job.id)) return "";
        return `simpai-${job.id}-${String(index+1).padStart(2,"0")}.${ext}`;
    }
    function receipt(folder, job, index) {
        return `simpai:output:${folderOwner}:${job.chat}:${folder}:${job.id}:${index}`;
    }
    async function matches(root, name, key) {
        try {
            const dir = await root.getDirectoryHandle("outputs");
            const file = await (await dir.getFileHandle(name)).getFile();
            return `${file.size}:${file.lastModified}` === (stamps.get(key) || read(key));
        } catch { return false; }
    }
    function display(job, index, host) {
        if (current?.id !== job.chat) return;
        const folder = attachment(current);
        const key = receipt(folder, job, index), value = state.get(key);
        const agentPath = job.agent_outputs?.[index]?.path || "";
        if (host.outputKey === key && host.outputStatus === value && host.outputAgentPath === agentPath) return;
        host.outputKey = key;
        host.outputStatus = value;
        host.outputAgentPath = agentPath;
        host.replaceChildren();
        const agentOutput = agentPath && job.agent_outputs[index];
        if (agentOutput?.path) {
            const path = agentOutput.path;
            const open = node("button", path, "output-path");
            open.title = t("Open in project") + " · " + path;
            open.onclick = () => {
                if (current.id === job.chat && attachment(current) === folder) workspace.browseOutput(path);
            };
            host.append(node("span", t("Saved to project")), open, transcript.copyButton(path, t("Copy relative path")));
            return;
        }
        if (value === "saving") {
            host.append(node("span", t("Saving to project…")));
        } else if (value === "saved") {
            const path = "outputs/" + filepath(job, index);
            const open = node("button", path, "output-path");
            open.title = `${t("Open in project")} · ${path}`;
            open.onclick = () => {
                if (current.id === job.chat && attachment(current) === folder) workspace.browseOutput(path);
            };
            host.append(node("span", t("Saved to project")), open, transcript.copyButton(path, t("Copy relative path")));
        } else if (folder) {
            if (value) host.append(node("span", t(value), "output-warning"));
            else if (job.output_folder && job.output_folder !== folder)
                host.append(node("span", t("The original folder is no longer connected.")));
            const save = node("button", t(value ? "Retry saving" : "Save to current project"));
            save.onclick = () => {
                if (current.id === job.chat && attachment(current) === folder) queue(current, job, index, true);
            };
            host.append(save);
        } else if (current.project || job.output_folder) {
            host.append(node("span", t("Connect a writable project folder to save this result.")));
        }
    }
    function update(job, index) {
        if (current?.id !== job.chat) return;
        const host = messages.querySelector(`.job[data-job="${job.id}"] [data-project-output="${index}"]`);
        if (host) display(job, index, host);
    }
    async function save(chat, job, index, folder, key, manual) {
        const scope = folderScope(chat), root = workspace?.selectedRoot(scope);
        const valid = () => root && chats.includes(chat) && attachment(chat) === folder &&
            workspace.selectedRoot(scope) === root && jobs.get(job.id)?.chat === chat.id &&
            jobs.get(job.id)?.assets?.[index]?.mime === job.assets[index].mime;
        const check = (writing = false) => {
            if (!valid() || (writing && !manual && (!enabled(chat) || job.output_folder !== folder)))
                throw new Error("folder_changed");
        };
        check();
        const name = filepath(job, index);
        if (await root.queryPermission({mode:"readwrite"}) !== "granted") throw new Error("folder_changed");
        check();
        const stamp = read(key);
        if (stamp && !manual) {
            if (await matches(root,name,key)) return;
            throw new Error("changed");
        }
        check(true);
        const response = await request(`/original/${job.id}/${index}`, null, false, chat.id);
        const blob = await response.blob();
        if (!blob.size || extensions[blob.type] !== extensions[job.assets[index].mime]) throw new Error("asset_unavailable");
        check(true);
        const dir = await root.getDirectoryHandle("outputs", {create:true});
        check(true);
        let existing;
        try { existing = await dir.getFileHandle(name); }
        catch (error) { if (error.name !== "NotFoundError") throw error; }
        if (existing) {
            const file = await existing.getFile();
            const signature = `${file.size}:${file.lastModified}`;
            if (signature === read(key)) return;
            if (!manual || file.size || read(key) !== "incomplete:" + signature) throw new Error("collision");
        }
        check(true);
        const handle = await dir.getFileHandle(name, {create:true});
        const empty = await handle.getFile();
        if (empty.size) throw new Error("collision");
        store(key, `incomplete:0:${empty.lastModified}`);
        const writer = await handle.createWritable({mode:"exclusive"});
        try {
            check(true);
            const before = await handle.getFile();
            if (before.size || before.lastModified !== empty.lastModified) throw new Error("collision");
            await writer.write(blob);
            check(true);
            await writer.close();
        } catch (error) {
            await writer.abort().catch(() => {});
            throw error;
        }
        const saved = await handle.getFile();
        if (saved.size !== blob.size) throw new Error("changed");
        stamps.set(key, `${saved.size}:${saved.lastModified}`);
        store(key, stamps.get(key));
    }
    function queue(chat, job, index, manual = false) {
        if (!manual && projectList.connecting()) return;
        const folder = attachment(chat);
        if (!folder || !filepath(job, index) || chat.id !== job.chat) return;
        const key = receipt(folder, job, index);
        const autoAllowed = job.output_folder === folder;
        if (state.get(key) === "saving" || (!manual && (state.has(key) ||
            (!read(key) && (!enabled(chat) || !autoAllowed))))) return;
        state.set(key, "saving");
        update(job, index);
        tail = tail.then(async () => {
            const work = () => save(chat, job, index, folder, key, manual);
            try {
                if (navigator.locks) await navigator.locks.request(key, work);
                else await work();
                state.set(key, "saved");
            } catch (error) {
                state.set(key, ({collision:"A file with this name already exists. It was not overwritten.",
                    changed:"The saved file was moved or changed.", folder_changed:"Project access changed. Check folder permissions.",
                    asset_too_large:"This file exceeds the transfer limit. Save it from the generation service.",
                    asset_unavailable:"The original result is unavailable. Check the generation service."})[error.message]
                    || "Could not save the result. Check free space and folder permissions.");
            }
            update(job, index);
        });
    }
    function sync() {
        const folder = attachment(current);
        option.hidden = !folder;
        if (folder) toggle.checked = enabled(current);
        for (const host of messages.querySelectorAll("[data-project-output]")) {
            const job = jobs.get(host.closest(".job")?.dataset.job);
            if (job?.chat !== current?.id || !job) continue;
            const index = Number(host.dataset.projectOutput);
            display(job, index, host);
            queue(current, job, index);
        }
    }
    toggle.onchange = () => {
        if (!attachment(current)) return;
        const key = setting(current);
        if (toggle.checked) disabled.delete(key);
        else disabled.add(key);
        store(key, toggle.checked ? "on" : "off");
        sync();
    };
    window.syncProjectOutputs = sync;
    return {destination,
        mount(job, index, tools) {
            const host = node("div", "", "project-output");
            host.dataset.projectOutput = index;
            tools.append(host);
            display(job, index, host);
        },
        observe(latest) {
            jobs = latest;
            for (const job of jobs.values()) {
                if (!job.assets?.length) continue;
                const chat = chats.find(item => item.id === job.chat);
                if (attachment(chat)) job.assets.forEach((_, index) => queue(chat, job, index));
            }
        },
        async saved(chat, prompt) {
            if (!/在哪|保存|找不到|没找到|文件|拷贝|复制|放哪|存哪|放在|存到|输出目录|where|save|copy|path|folder/i.test(prompt)) return [];
            const folder = attachment(chat);
            if (!folder) return [];
            const root = workspace.selectedRoot(folderScope(chat));
            const records = [...jobs.values()].filter(job => job.chat === chat.id && job.assets?.length)
                .sort((a,b) => b.created - a.created).slice(0,8);
            const result = [];
            for (const job of records) {
                const indices = [];
                for (const index of job.assets.keys()) {
                    const key = receipt(folder,job,index);
                    if (job.agent_outputs?.[index]?.path) {
                        indices.push(index);
                        continue;
                    }
                    if (state.get(key) !== "saved") continue;
                    if (await matches(root,filepath(job,index),key)) indices.push(index);
                    else {
                        state.set(key,"The saved file was moved or changed.");
                        update(job,index);
                    }
                }
                if (indices.length) result.push({job:job.id,indices});
            }
            return attachment(chat) === folder ? result : [];
        }
    };
})();
