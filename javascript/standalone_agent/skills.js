"use strict";
const skillDesk = (() => {
    const trigger = $("#skillsOpen"), dialog = $("#skillsDialog"), editor = $("#skillEditor");
    const search = $("#skillsSearch"), list = $("#skillsList"), auto = $("#skillsAuto"), apply = $("#skillsApply");
    const feedback = $("#skillsFeedback"), name = $("#skillName"), content = $("#skillText"), brief = $("#skillBrief");
    const file = $("#skillsFile"), draft = $("#skillDraft"), menu = $("#quickCommands");
    let owner, tools, busy, writing, record, original, mode, limit, items = [], selected = new Set();
    let cursor = 0, previous = "", dismissed = false;
    const commands = [
        {button:$("#skillsCommand"), aliases:["/skills", "/技能"], title:"Conversation skills", run:command},
        {button:$("#castOpen"), aliases:["/cast", "/选角"], title:"Script & cast", run:() => castDesk.command()},
        {button:$("#goalCommand"), aliases:["/goal", "/目标"], title:"Set a goal", run:() => controls.editGoal()},
        {button:$("#permissionCommand"), aliases:["/permissions", "/权限"], title:"Agent permissions", run:() => controls.menuCommand()},
        {button:$("#filesCommand"), aliases:["/files", "/文件"], title:"Agent files", run:() => resources.command(false)},
        {button:$("#workflowsCommand"), aliases:["/workflows", "/工作流"], title:"Workflow library", run:() => resources.command(true)}
    ];
    for (const {button, aliases, title, run} of commands) {
        button.replaceChildren(node("code", aliases[0]), node("span", t(title)));
        button.onclick = run;
    }
    for (const el of document.querySelectorAll("#skillsDialog button,#skillsDialog label span,#skillsOpen span")) {
        el.textContent = t(el.textContent);
    }
    const faults = {
        skill_count_limit_exceeded:"Too many skills for this mode. Deselect a skill and try again.",
        skill_context_budget_exceeded:"Selected skills exceed the limit. Use fewer skills or let the Agent look up sections on demand.",
        skill_not_found_in_selection:"A selected skill is missing. Open Skills to remove or replace it.",
        skill_content_truncated:"A selected skill exceeds 100 KB. Shorten it before use.",
        skill_forbidden:"Skills are not available for this chat.",
        skill_not_found:"This skill is no longer available. Refresh the list.",
        skill_invalid_name:"Use a valid skill name without path separators.",
        skill_empty:"Enter skill instructions before saving.",
        skill_too_large:"SKILL.md must be no larger than 100 KB.",
        skill_invalid_metadata:"Check the name and description in the SKILL.md header.",
        skill_name_mismatch:"The name must match the name in the SKILL.md header.",
        skill_changed:"The skill has changed. Reopen it before saving or deleting.",
        skill_read_only:"Project skills are read-only here.",
        skill_exists:"This name is already in use. Choose another name.",
        skill_package_invalid:"Select a valid ZIP containing one skill folder with SKILL.md.",
        skill_package_too_large:"The ZIP file must be no larger than 32 MB.",
        skill_draft_invalid:"The model did not return a valid skill draft. Your text was kept.",
        skill_scope_unsupported:"Automatic drafting supports media creation skills. You can write other skills manually."
    };
    for (const [code, text] of Object.entries(faults)) errors[code] = t(text);
    const api = async body => (await request("/skills", body)).json();
    const valid = () => dialog.open && current === owner && !owner.deleted && !owner.ticket;
    function options(chat) {
        if (chat.ticket) return {};
        return {...(chat.skill_names?.length ? {skill_names:[...chat.skill_names]} : {}),
            ...(chat.skill_auto && !chat.roleplay ? {skill_auto:true} : {})};
    }
    function sync() {
        const enabled = connected && current && !current.ticket && !reading && !active;
        trigger.disabled = !enabled;
        trigger.hidden = !!current?.ticket;
        if (dialog.open && !valid()) dialog.close();
        const names = current?.skill_names || [], discover = !!current?.skill_auto && tools && !current.roleplay;
        trigger.classList.toggle("configured", !!names.length || discover);
        const count = trigger.querySelector("b");
        count.hidden = !names.length && !discover;
        count.textContent = names.length || (discover ? t("Auto") : "");
        trigger.title = trigger.ariaLabel = [t("Conversation skills"), ...names, ...(discover ? [t("Auto")] : [])].join(" · ");
        const prefix = input.value.trimStart().toLowerCase();
        if (prefix !== previous) { cursor = 0; dismissed = false; previous = prefix; }
        for (const {button, aliases} of commands) {
            button.hidden = !enabled || !$("#creation").hidden || !prefix || dismissed ||
                (button.id !== "skillsCommand" && !!current.roleplay) || !aliases.some(a => a.startsWith(prefix));
        }
        const visible = commands.filter(c => !c.button.hidden);
        if (cursor >= visible.length) cursor = 0;
        menu.hidden = !visible.length;
        for (const [i, item] of visible.entries()) item.button.ariaSelected = String(i === cursor);
        if (visible[cursor]) input.setAttribute("aria-activedescendant", visible[cursor].button.id);
        else input.removeAttribute("aria-activedescendant");
    }
    function keydown(event) {
        if (menu.hidden || event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return false;
        const visible = commands.filter(c => !c.button.hidden);
        if (event.key === "Escape") dismissed = true;
        else if (event.key === "ArrowUp" || event.key === "ArrowDown")
            cursor = (cursor + (event.key === "ArrowUp" ? -1 : 1) + visible.length) % visible.length;
        else if (event.key === "Enter") visible[cursor].run();
        else return false;
        event.preventDefault();
        sync();
        return true;
    }
    function command() {
        if (trigger.disabled) return;
        const query = input.value.trim().replace(/^\/\S*\s*/, "");
        input.value = "";
        input.oninput();
        open(query);
    }
    function notice(text = "", error = false) {
        feedback.dataset.error = String(error);
        feedback.textContent = text;
    }
    async function run(fn) {
        if (busy || !valid()) return;
        busy = true;
        $("#skillsBody").inert = true;
        apply.disabled = true;
        notice(t("Working"));
        try {
            await fn();
            if (feedback.textContent === t("Working")) notice();
        } catch (e) {
            if (valid()) notice(errors[e.message] || (e.message.startsWith("skill_package_") ?
                errors.skill_package_invalid : t("Could not read or save the skill. Check the file and try again.")), true);
        } finally {
            busy = false;
            $("#skillsBody").inert = false;
            apply.disabled = !limit;
        }
    }
    function render() {
        const query = search.value.trim().toLowerCase();
        list.replaceChildren();
        const missing = [...selected].filter(n => !items.some(s => s.name === n)).map(name => ({name, missing:true}));
        for (const item of [...missing, ...items]) {
            if (!item.missing && ![item.name,item.description,item.when_to_use].join(" ").toLowerCase().includes(query)) continue;
            const row = node("div", "", "skill-row"), label = node("label"), check = node("input");
            check.type = "checkbox";
            check.checked = selected.has(item.name);
            check.ariaLabel = item.name;
            check.onchange = () => {
                if (check.checked && selected.size >= limit) {
                    check.checked = false;
                    return notice(errors.skill_count_limit_exceeded, true);
                }
                if (check.checked) selected.add(item.name);
                else selected.delete(item.name);
                notice();
                updateCount();
                if (item.missing) render();
            };
            const info = node("span", item.name);
            info.append(node("small", t(item.missing ? "Missing" : item.scope === "project" ? "Project" : "Local")));
            if (item.safe_to_auto_load === false) info.append(node("small", t("Manual only")));
            const description = [item.description, item.when_to_use].filter(Boolean).join(" · ");
            if (description) {
                info.title = description;
                info.append(node("span", description));
            }
            label.append(check, info);
            row.append(label);
            if (!item.missing) {
                const inspect = node("button", t(item.editable ? "Edit skill" : "View skill"));
                inspect.onclick = () => run(async () => {
                    const result = await api({action:"inspect", name:item.name});
                    if (valid()) showEditor(result);
                });
                row.append(inspect);
            }
            list.append(row);
        }
        $("#skillsEmpty").hidden = !!list.childElementCount;
        $("#skillsEmpty").textContent = t(query ? "No matching skills." : "Create a skill or import SKILL.md or a ZIP file.");
        updateCount();
    }
    function updateCount() {
        $("#skillsCount").textContent = `${t("Selected skills")} ${selected.size} / ${limit}`;
    }
    async function refresh() {
        const data = await api({action:"list"});
        if (!valid()) return;
        items = data.skills;
        limit = data.limits[mode];
        render();
        if (data.issues) notice(t("Some skills could not be read."), true);
    }
    function open(query = "") {
        if (trigger.disabled || dialog.open || busy) return;
        owner = current;
        mode = owner.roleplay ? "roleplay" : $("#creation").hidden ? "chat" : "creative";
        selected = new Set(owner.skill_names || []);
        auto.checked = !!owner.skill_auto;
        $("#skillsAutoRow").hidden = mode !== "chat" || !tools;
        $("#skillsHint").textContent = t(remote ? "The API receives selected instructions and skills read on demand." :
            "Selected instructions apply to this chat. Project skills are read-only.");
        search.value = query;
        limit = 0;
        items = [];
        list.replaceChildren();
        $("#skillsCount").textContent = "";
        $("#skillsEmpty").hidden = editor.hidden = true;
        dialog.showModal();
        $("#skillsBody").scrollTop = 0;
        run(refresh).then(() => { if (valid()) search.focus(); });
    }
    trigger.onclick = () => open();
    search.oninput = render;
    $("#skillsRefresh").onclick = () => run(refresh);
    apply.onclick = () => run(async () => {
        const skill_names = [...selected];
        await api({action:"check", mode, skill_names});
        if (!valid()) return;
        owner.skill_names = skill_names;
        owner.skill_auto = !owner.roleplay && auto.checked;
        sync();
        await archive.save(owner);
        if (valid()) dialog.close();
    });
    function showEditor(item = null, text = "", suggested = "") {
        record = item;
        const locked = item && !item.editable;
        name.value = item?.name || suggested;
        content.value = item?.content || text;
        brief.value = "";
        original = [name.value, content.value];
        name.readOnly = !!item;
        content.readOnly = !!locked;
        $("#skillHeading").textContent = t(locked ? "Project skill" : item ? "Edit skill" : "New skill");
        $("#skillDelete").hidden = !item || locked;
        $("#skillSave").hidden = !!locked;
        $("#skillCopy").hidden = !locked;
        $("#skillExport").hidden = !item;
        $("#skillAuthor").hidden = !!item;
        editor.hidden = false;
        $("#skillsBody").scrollTop = 0;
        notice(locked ? t("Project skills are read-only here.") : "");
    }
    function discard() {
        return editor.hidden || (name.value === original[0] && content.value === original[1]) ||
            confirm(t("Discard unsaved skill edits?"));
    }
    function back() {
        editor.hidden = true;
        record = null;
        brief.value = name.value = content.value = "";
        original = null;
        notice();
    }
    $("#skillsNew").onclick = () => { showEditor(); name.focus(); };
    $("#skillCopy").onclick = () => {
        const localName = record.name.slice(0, 89) + "-local";
        const text = content.value.replace(/^(\uFEFF?---[ \t]*\n(?:[^\n]*\n)*?name:[ \t]*)[^\n]*/, (_, start) =>
            start + JSON.stringify(localName));
        showEditor(null, text, localName);
        content.focus();
    };
    $("#skillBack").onclick = () => { if (discard()) back(); };
    $("#skillSave").onclick = () => run(async () => {
        const saved = await api({action:record ? "update" : "save", name:name.value.trim(),
            revision:record?.revision, content:content.value});
        if (!valid()) return;
        back();
        search.value = "";
        await refresh();
        notice(`${saved.name} · ${t("Saved to local skills.")}`);
    });
    $("#skillDelete").onclick = () => {
        if (!record?.editable || !confirm(`${t("Delete this local SKILL.md? Other files will remain.")}\n${record.name}`)) return;
        run(async () => {
            await api({action:"delete", name:record.name, revision:record.revision});
            if (!valid()) return;
            selected.delete(record.name);
            // Deletion is immediate even if the selection dialog is later dismissed.
            if (owner.skill_names?.includes(record.name)) {
                owner.skill_names = owner.skill_names.filter(n => n !== record.name);
                sync();
                await archive.save(owner);
            }
            back();
            await refresh();
        });
    };
    $("#skillExport").onclick = () => {
        const link = node("a");
        link.href = URL.createObjectURL(new Blob([content.value], {type:"text/markdown;charset=utf-8"}));
        link.download = "SKILL.md";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    $("#skillsImport").onclick = () => file.click();
    file.onchange = () => {
        const f = file.files[0];
        file.value = "";
        if (!f) return;
        run(async () => {
            if (/\.zip$/i.test(f.name)) {
                if (f.size > 32*1024*1024) throw new Error("skill_package_too_large");
                const archive = await new Promise((resolve, reject) => {
                    const reader = new FileReader();
                    reader.onload = () => resolve(reader.result.split(",")[1]);
                    reader.onerror = () => reject(new Error("skill_package_invalid"));
                    reader.readAsDataURL(f);
                });
                if (!valid()) return;
                const result = await api({action:"import", filename:f.name, archive});
                search.value = "";
                await refresh();
                notice(`${result.name} · ${t("Saved to local skills.")}`);
            } else {
                if (f.size > 100000) throw new Error("skill_too_large");
                const text = new TextDecoder("utf-8", {fatal:true}).decode(await f.arrayBuffer());
                const front = text.match(/^---\s*\r?\n([\s\S]*?)\r?\n---(?:\s|$)/);
                const suggested = front?.[1].match(/^name:\s*([^\r\n]+)$/m)?.[1].trim().replace(/^["']|["']$/g, "") ||
                    (/^skill\.md$/i.test(f.name) ? "" : f.name.replace(/\.md$/i, ""));
                if (valid()) showEditor(null, text, suggested);
            }
        });
    };
    function cancelDraft() {
        if (writing) request("/cancel", writing).catch(() => {});
    }
    draft.onclick = async () => {
        if (writing) return cancelDraft();
        if (!brief.value.trim()) return brief.focus();
        if (content.value.trim() && !confirm(t("Replace the editor text with a new draft?"))) return;
        const task = writing = {chat:owner.id, request_id:crypto.randomUUID()};
        draft.textContent = t("Stop");
        for (const el of editor.querySelectorAll("input,textarea,button:not(#skillDraft)")) el.disabled = true;
        notice(t("Working"));
        try {
            const response = await request("/chat", {...task, skill_draft:true, ...effortFor(owner),
                messages:[{role:"user", content:brief.value.trim()}]});
            for await (const part of events(response)) {
                if (!valid() || task !== writing) return;
                if (part.error) throw new Error(part.error);
                if (part.done && part.skill_draft) {
                    name.value = part.skill_draft.name;
                    content.value = part.skill_draft.content;
                    notice(t("Review the draft before saving. It has not been enabled."));
                    return;
                }
            }
            throw new Error("incomplete");
        } catch (e) {
            if (valid()) notice(errors[e.message] || errors.skill_draft_invalid, true);
        } finally {
            writing = null;
            draft.textContent = t("Draft skill with Agent");
            for (const el of editor.querySelectorAll("input,textarea,button")) el.disabled = false;
        }
    };
    function close() {
        if (writing) return cancelDraft();
        if (!busy && discard()) dialog.close();
    }
    $("#skillsClose").onclick = close;
    dialog.oncancel = e => { e.preventDefault(); close(); };
    dialog.onclose = () => {
        if (dialog.open) return;
        cancelDraft();
        back();
        owner = null;
        list.replaceChildren();
        input.focus();
    };
    return {sync, command, keydown, options, configure:data => { tools = data.tools; }};
})();
update();
