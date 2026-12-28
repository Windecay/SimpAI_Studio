"use strict";

const messageActions = (() => {
    const dialog = $("#messageEditor"), field = $("#messageText"), issue = $("#messageIssue");
    const apply = $("#messageApply"), save = $("#messageSave"), cancel = $("#messageCancel");
    const plain = row => !row.job && !row.jobInput;
    let target, busy = false;
    for (const el of [save, cancel]) el.textContent = t(el.textContent);
    function available(chat, item) {
        return chat === current && !chat.deleted && !chat.background && !streams.has(chat) && !reading &&
            !chat.roleplay && !chat.ticket && chat.turns.includes(item);
    }
    function action(icon, label, click) {
        const button = node("button", "", "message-action");
        button.type = "button";
        button.title = button.ariaLabel = t(label);
        button.dataset.action = icon;
        button.append(transcript.icon(icon));
        button.onclick = click;
        return button;
    }
    function mount(chat, item, row) {
        const user = item.role === "user";
        const actions = user ? node("div", "", "user-actions") : row;
        if (item.text) actions.append(transcript.copyButton(item.text, t(user ? "Copy message" : "Copy reply")));
        if (!chat.roleplay && !chat.ticket && plain(item)) {
            if (item.text) actions.append(action("edit", "Edit message", () => open(chat, item, false)));
            actions.append(action("rewind", "Rewind this exchange", () => open(chat, item, true)));
            actions.append(action("branch", "Branch from here", async event => {
                const button = event.currentTarget;
                if (!available(chat, item) || button.disabled) return;
                button.disabled = true;
                try {
                    await archive.branch(chat, item);
                } catch (error) {
                    chat.notice = t(error.message === "busy" ? "Wait for the current reply." :
                        "Could not create the branch. Try again.");
                    if (current === chat) show(chat);
                } finally {
                    button.disabled = false;
                }
            }));
            if (item.edited) actions.append(node("span", t("Edited"), "message-edited"));
        }
        if (user && actions.childElementCount) {
            row.classList.add("with-actions");
            row.append(actions);
        }
    }
    function open(chat, item, rewind) {
        if (!available(chat, item) || busy || dialog.open) return;
        const turns = chat.turns.filter(plain);
        const index = turns.indexOf(item);
        const start = item.role === "assistant" && turns[index - 1]?.role === "user" ? index - 1 : index;
        const first = turns[start];
        const attachments = turnAttachments(first);
        target = {chat, item, first, rewind, draft:chat.draft || "", draftAttachments:pending.slice(), attachments};
        $("#messageEditorTitle").textContent = t(rewind ? "Rewind this exchange" : "Edit message");
        field.value = (rewind ? first : item).text;
        field.readOnly = rewind;
        field.maxLength = item.role === "user" ? 24000 : 1000000;
        field.rows = rewind ? 3 : 6;
        save.hidden = rewind;
        apply.hidden = !rewind && item.role !== "user";
        apply.textContent = t(rewind ? "Rewind" : "Edit and resend");
        const notes = [];
        if (rewind) {
            notes.push(t("Remove this exchange and later messages ({n} total). The prompt goes back to the composer.")
                .replace("{n}", turns.length - start));
        } else if (item.role === "user") {
            notes.push(t("Saving changes only this message. Resending replaces this exchange and all later messages."));
        } else notes.push(t("Only the reply text changes. Tool records and later messages are kept."));
        if (rewind || item.role === "user") {
            if (first.role === "user" && attachments.length)
                notes.push(t(rewind ? "The original attachments go back to the composer." :
                    "Edit and resend uses the original attachments."));
            if (first.names?.length > attachments.length)
                notes.push(t("Some original attachments are no longer available. Attach them again if needed."));
            notes.push(t("Saved files and creation tasks are kept."));
            if (target.draftAttachments.length || (target.draft && target.draft !== first.text))
                notes.push(t("Rewinding or resending replaces your current draft and its attachments."));
        }
        $("#messageEffect").textContent = notes.join(" ");
        issue.textContent = "";
        dialog.showModal();
        if (rewind) cancel.focus();
        else { field.focus(); field.setSelectionRange(field.value.length, field.value.length); }
    }
    async function commit(replace) {
        if (!target || busy) return;
        const {chat, item, first, rewind, draft, draftAttachments, attachments} = target, value = field.value;
        const unchanged = () => available(chat, item) && chat.turns.includes(first) && (chat.draft || "") === draft &&
            draftAttachments.length === pending.length && draftAttachments.every((entry, i) => entry === pending[i]);
        if (!rewind && (!value.trim() || value.length > field.maxLength)) {
            issue.textContent = errors.invalid_request;
            return;
        }
        if (replace && first.role === "user" && value.length > input.maxLength) {
            issue.textContent = errors.invalid_request;
            return;
        }
        busy = true;
        field.disabled = save.disabled = apply.disabled = cancel.disabled = true;
        try {
            await archive.flush(chat);
            if (!unchanged() || chat.error) {
                issue.textContent = errors[chat.error] || errors.chat_changed;
                return;
            }
            if (replace && !rewind) {
                if (!connected) { issue.textContent = t("Disconnected"); return; }
                if (workspace) await workspace.ready(folderScope());
                if (!unchanged() || projectList.connecting() ||
                    (workspace && (chat.project || workspace.hasSelection()) && !workspace.attachment())) {
                    issue.textContent = errors.project_disconnected;
                    return;
                }
            }
            const scroll = $("#scroll").scrollTop;
            if (replace) {
                const index = chat.turns.indexOf(first);
                chat.turns = chat.turns.filter((row, i) => i < index || !plain(row));
                chat.draft = first.role === "user" ? value : draft;
                if (first.role === "user") setComposerAttachments(chat, attachments);
                if (chat.goal && !chat.turns.some(row => row.turnId === chat.goal.turn)) delete chat.goal;
            } else {
                if (item.text === value) { dialog.close(); return; }
                if (item.role === "user" && item.failed && draft === item.text) chat.draft = value;
                item.text = value;
                item.edited = true;
                if (item.role === "assistant") {
                    // Old text offsets no longer refer to the edited answer.
                    for (const step of item.activity || []) step.at = 0;
                    delete item.metrics;
                }
                if (chat.goal?.turn === item.turnId && item.turnId) delete chat.goal;
            }
            delete chat.memory;
            chat.usage = chat.notice = "";
            await archive.save(chat);
            dialog.close();
            if (current !== chat) return;
            show(chat);
            if (replace) window.syncCreationInputs?.();
            if (!replace) $("#scroll").scrollTop = scroll;
            else if (!rewind && !chat.error) void sendMessage();
            else input.focus();
        } finally {
            busy = false;
            field.disabled = save.disabled = apply.disabled = cancel.disabled = false;
        }
    }
    save.onclick = () => commit(false);
    apply.onclick = () => commit(true);
    cancel.onclick = $("#messageClose").onclick = () => { if (!busy) dialog.close(); };
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    dialog.onclose = () => { if (!dialog.open) { field.value = ""; target = null; } };
    return {mount};
})();
