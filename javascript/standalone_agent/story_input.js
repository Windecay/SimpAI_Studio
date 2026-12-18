"use strict";
const storyInput = (() => {
    const menu = $("#rpMentions"), review = $("#rpDraftReview"), previous = $("#rpPrevious");
    let owner, session, mode, revision = 0, task, result, cursor = 0;
    $("#rpPreviousWrap span").textContent = t("Use last image");
    $("#rpUnloadWrap span").textContent = t("Unload after reply");
    $("#rpUnload").onchange = event => {
        current.unloadAfterChat = event.target.checked;
        archive.edit(current);
    };
    previous.onchange = () => {
        current.autoAttachPreviousImage = previous.checked;
        archive.edit(current);
    };
    function lastImage(chat) {
        for (let i = chat.turns.length - 1; i >= 0; i--) {
            const row = chat.turns[i];
            if (row.incomplete || row.failed || row.job || row.jobInput) continue;
            const image = row.media?.findLast(item => item.type === "image");
            if (image) return image;
        }
    }
    function controls() {
        if (!current?.roleplay) return;
        const busy = !!active || reading || storyDesk.busy();
        for (const id of ["#rpTurnIntent","#rpDraft","#rpPolish","#rpMention"]) $(id).disabled = busy;
        if (task || storyDesk.cancelling()) $("#send").disabled = true;
        previous.disabled = busy || !vision;
        $("#rpUnload").disabled = busy;
        $("#rpPreviousWrap").title = t(vision ? "Manual attachments take priority." : "This model cannot view images.");
    }
    function sync(chat) {
        const intent = roleplay.storedTurnIntent(chat);
        if (owner !== chat || session !== chat.roleplay || mode !== intent || streams.has(chat)) {
            reset();
            hideMenu();
            owner = chat;
            session = chat.roleplay;
            mode = intent;
        }
        $("#rpPreviousWrap").hidden = !chat.roleplay || !!chat.ticket;
        $("#rpUnloadWrap").hidden = !chat.roleplay || remote;
        $("#rpUnload").checked = !!chat.unloadAfterChat;
        previous.checked = !!chat.autoAttachPreviousImage;
        controls();
    }
    function hideMenu() {
        menu.hidden = true;
        menu.replaceChildren();
        if (input.getAttribute("aria-controls") === menu.id) {
            input.removeAttribute("aria-controls");
            input.removeAttribute("aria-activedescendant");
            input.removeAttribute("aria-expanded");
        }
    }
    function query() {
        const end = input.selectionStart, start = input.value.lastIndexOf("@", end - 1);
        const fragment = input.value.slice(start + 1, end);
        if (start < 0 || start >= end || fragment.length > 48 || /[\s，。！？；;：:,、()[\]{}<>“”"']/u.test(fragment)) return;
        return {start, end, word:fragment.replace(/^(记忆|memory)/i, "").toLowerCase()};
    }
    function insert(id) {
        const match = query();
        if (!match) return hideMenu();
        const token = `@记忆[${id}] `;
        if (input.value.length + token.length - (match.end - match.start) > input.maxLength) return;
        input.setRangeText(token, match.start, match.end, "end");
        input.focus();
        input.oninput();
    }
    function mark(options, index) {
        cursor = index;
        options.forEach((option, i) => option.ariaSelected = String(i === cursor));
        input.setAttribute("aria-activedescendant", options[cursor].id);
        options[cursor].scrollIntoView({block:"nearest"});
    }
    function mentions() {
        const match = query(), story = current?.roleplay;
        if (!story || !match) return hideMenu();
        const chapters = new Map(story.chapters.items.map(row => [row.id, row.title]));
        const options = [];
        for (const item of story.memory_store.items) {
            if (!item.text || item.enabled === false || item.merged_into || (item.status && item.status !== "active")) continue;
            const tags = [...(item.keywords || []), ...(item.aliases || []), chapters.get(item.chapter_id)].filter(Boolean);
            if (![item.text, item.id, ...tags].some(str => str.toLowerCase().includes(match.word))) continue;
            const option = node("button");
            Object.assign(option, {type:"button", role:"option", id:`rpMemoryOption${options.length}`});
            if (item.visibility === "private" && !item.known_by?.length) tags.push(t("Private, shared only for this reply"));
            option.append(node("strong", item.text.slice(0, 120)), node("small", tags.join(" · ")));
            option.onmousedown = event => event.preventDefault();
            option.onclick = () => insert(item.id);
            options.push(option);
        }
        menu.replaceChildren(...(options.length ? options : [node("span", t("No matching memories"))]));
        menu.hidden = false;
        input.setAttribute("aria-controls", menu.id);
        input.setAttribute("aria-expanded", "true");
        if (options.length) mark(options, 0);
    }
    $("#rpMention").onclick = () => {
        input.focus();
        if (!query()) {
            input.setRangeText("@", input.selectionStart, input.selectionEnd, "end");
            input.oninput();
        } else mentions();
    };
    document.addEventListener("pointerdown", event => {
        if (!menu.hidden && !event.target.closest("#rpMention,#rpMentions,#compose")) hideMenu();
    });
    input.addEventListener("click", () => { if (current?.roleplay) mentions(); });
    input.addEventListener("compositionend", () => { if (current?.roleplay) mentions(); });
    function keydown(event) {
        if (menu.hidden || event.isComposing || event.shiftKey) return false;
        const options = [...menu.querySelectorAll("button")];
        if (event.key === "Escape") hideMenu();
        else if (!options.length) return false;
        else if (event.key === "ArrowDown" || event.key === "ArrowUp")
            mark(options, (cursor + (event.key === "ArrowUp" ? -1 : 1) + options.length) % options.length);
        else if (event.key === "Enter" || event.key === "Tab") options[cursor].click();
        else return false;
        event.preventDefault();
        return true;
    }
    function changed(event) {
        revision++;
        if (result?.applied) reset();
        if (event?.isComposing) hideMenu();
        else mentions();
    }
    function feedback(label) {
        review.hidden = !label;
        $("#rpDraftStatus").textContent = label ? t(label) : "";
        $("#rpDraftPreview").textContent = result && !result.applied ? result.text : "";
        $("#rpDraftApply").hidden = !result || result.applied;
        $("#rpDraftUndo").hidden = !result?.applied;
        $("#rpDraftAgain").hidden = result?.action !== "player_draft";
        $("#rpDraftCancel").hidden = !task;
        $("#rpDraftDismiss").hidden = !!task;
    }
    function reset() {
        if (task) {
            clearTimeout(task.timer);
            storyDesk.cancelTask();
        }
        task = result = null;
        feedback("");
    }
    function write(text, selection) {
        input.value = text;
        input.oninput();
        input.focus();
        if (selection) input.setSelectionRange(...selection);
    }
    function apply(candidate) {
        const original = input.value, selection = [input.selectionStart, input.selectionEnd];
        write(candidate.text);
        result = {...candidate, original, selection, applied:true};
        feedback(candidate.action === "polish" ? "Input polished." : "Player draft ready.");
    }
    function cancel() {
        reset();
        storyDesk.show(current);
        update();
    }
    async function draft(action, prior) {
        if (active || storyDesk.busy() || !current?.roleplay) return;
        const original = input.value, start = input.selectionStart, end = input.selectionEnd;
        const part = action === "polish" && end > start;
        const instruction = prior?.instruction ?? (part ? original.slice(start, end) : original);
        if (!instruction.trim() || instruction.length > 6000) {
            reset();
            feedback(!instruction.trim() ? "Enter guidance for this turn first." : "Limit the input to 6,000 characters.");
            return input.focus();
        }
        hideMenu();
        const chat = current, request = task = {revision};
        result = null;
        request.timer = setTimeout(() => { if (task === request) { cancel(); feedback("Draft timed out."); } }, 180000);
        feedback(action === "polish" ? "Polishing input…" : "Drafting the next player input…");
        try {
            const pending = storyDesk.infer(chat, action, instruction, prior?.text || "");
            storyDesk.show(chat);
            const response = await pending;
            if (task !== request) return;
            const generated = response.proposal_text;
            const text = part ? original.slice(0,start) + generated + original.slice(end) : generated;
            if (!generated || text.length > input.maxLength) throw new Error("invalid_input_draft");
            const candidate = {text, instruction, action};
            task = null;
            if (action === "polish" && generated === instruction.trim()) feedback("Input is already clear.");
            else if (original !== input.value || revision !== request.revision || (prior && !prior.applied)) {
                result = candidate;
                feedback("Draft ready. Review before sending.");
            } else {
                apply(candidate);
                if (prior?.applied) Object.assign(result, {original:prior.original, selection:prior.selection});
            }
        } catch (error) {
            if (task !== request) return;
            task = null;
            if (chat.ticket && studioStories.denied(error)) return studioStories.lock(chat.ticket);
            feedback("Could not prepare the draft. Your input was kept.");
        } finally {
            clearTimeout(request.timer);
            if (chat === current && !chat.deleted) { storyDesk.show(chat); update(); }
        }
    }
    $("#rpPolish").onclick = () => draft("polish");
    $("#rpDraft").onclick = () => draft("player_draft");
    $("#rpDraftAgain").onclick = () => draft("player_draft", result);
    $("#rpDraftApply").onclick = () => apply(result);
    $("#rpDraftCancel").onclick = cancel;
    $("#rpDraftDismiss").onclick = reset;
    $("#rpDraftUndo").onclick = () => {
        if (result?.applied && input.value === result.text) write(result.original, result.selection);
        reset();
    };
    return {sync, controls, changed, keydown, lastImage};
})();
