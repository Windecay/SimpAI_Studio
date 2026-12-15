"use strict";

// Only checked prompt text goes to the job journal. Unaccepted edits and suggestions live in this tab.
window.promptEditor = (() => {
    const drafts = new Map();
    const blocked = id => {
        const draft = drafts.get(id);
        return !!draft && (draft.text != null || !!draft.proposal);
    };
    function checked(id, text, revision) {
        const draft = drafts.get(id);
        if (!draft) return;
        draft.saved = revision;
        if (draft.text === text) delete draft.text;
    }
    function rejected(id, reason) {
        const draft = drafts.get(id);
        if (draft?.text == null) return false;
        draft.error = reason;
        return true;
    }
    function mount(job, row, call, pending) {
        const {id, revision, backend, chat, prompt} = job;
        let draft = drafts.get(id);
        if (!draft) {
            draft = {revision, undo:[]};
            drafts.set(id, draft);
        }
        if (draft.revision !== revision) {
            delete draft.proposal;
            if (draft.saved !== revision && draft.text != null) {
                draft.error = t("The draft changed. Check your text before editing again.");
            }
            draft.revision = revision;
        }
        const details = node("details", "", "prompt-editor");
        details.open = true;
        details.dataset.editor = "prompt";
        const summary = node("summary", t("Generation prompt"));
        const text = node("textarea", "", "prompt-text");
        text.value = draft.text ?? prompt;
        text.dataset.setting = "prompt";
        text.ariaLabel = t("Edit generation prompt");
        text.spellcheck = false;
        text.rows = 2;
        const bar = node("div","","prompt-actions");
        const polish = node("button"), undo = node("button",t("Undo")), restore = node("button",t("Restore original"));
        const retry = node("button",t("Retry"));
        const status = node("span","","prompt-status");
        status.setAttribute("role","status");
        bar.append(polish,undo,restore,retry,status);
        const panel = node("div","","prompt-suggestion");
        details.append(summary,text,bar,panel);
        const resize = () => {
            if (!details.open || !text.isConnected) return;
            const top = text.scrollTop;
            text.style.height = "auto";
            text.style.height = `${text.scrollHeight + 2}px`;
            text.scrollTop = top;
        };
        details.ontoggle = resize;
        requestAnimationFrame(resize);
        const original = job.original_prompt ?? prompt;
        function buttons() {
            const selecting = !!text.value.slice(text.selectionStart,text.selectionEnd).trim();
            polish.textContent = t(selecting ? "Polish selection" : "Polish full prompt");
            polish.disabled = !!draft.proposal || draft.text != null || pending();
            undo.disabled = (!draft.undo.length && draft.text == null) || !!draft.proposal;
            restore.disabled = text.value === original || !!draft.proposal;
            retry.hidden = !draft.error || !text.value.trim() || text.value.length > 16000;
            status.textContent = draft.error || (draft.text != null ? t("Checking prompt…") :
                draft.saved === revision ? t("Prompt saved") : "");
            text.setAttribute("aria-invalid",String(!!draft.error));
            const confirm = row.querySelector(".job-buttons .primary");
            if (confirm) confirm.disabled = pending() || blocked(id);
        }
        function remember(value) {
            if (draft.undo.at(-1) !== value) draft.undo.push(value);
            if (draft.undo.length > 12) draft.undo.shift();
        }
        function changed(composing = false) {
            draft.text = text.value;
            draft.error = !text.value.trim() ? t("Enter a prompt before generating.") :
                text.value.length > 16000 ? t("Shorten the prompt to 16,000 characters.") : "";
            row.updateSetting("new_prompt", composing || draft.error ? null : text.value);
            resize();
            buttons();
        }
        function replace(value, start = 0, end = text.value.length, saveUndo = true) {
            if (saveUndo) remember(text.value);
            text.setRangeText(value, start, end, "end");
            text.focus({preventScroll:true});
            changed();
        }
        text.oninput = event => {
            if (draft.text == null) remember(prompt);
            changed(event.isComposing);
        };
        text.oncompositionend = () => changed();
        text.onselect = text.onkeyup = text.onpointerup = buttons;
        text.onkeydown = event => {
            if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === "z" &&
                    draft.text == null && draft.undo.length && !draft.proposal) {
                event.preventDefault();
                undo.click();
            }
        };
        undo.onclick = () => replace(draft.undo.pop() ?? prompt,0,text.value.length,false);
        restore.onclick = () => replace(original);
        retry.onclick = () => changed();

        const request = action => ({action,id,chat,backend,revision});
        function showProposal() {
            const proposal = draft.proposal;
            panel.replaceChildren();
            panel.hidden = !proposal;
            text.readOnly = !!proposal;
            buttons();
            if (!proposal) return;
            const {start, end} = proposal;
            const whole = start === 0 && end === prompt.length;
            const commands = node("div","","prompt-actions");
            const dismiss = node("button",t(proposal.running ? "Stop polishing" : "Cancel"));
            dismiss.onclick = () => {
                if (proposal.running) void call(request("stop_polish")).catch(() => {});
                delete draft.proposal;
                showProposal();
                text.focus({preventScroll:true});
                text.setSelectionRange(start,end);
            };
            if (proposal.replacement != null) {
                const suggestion = node("div",proposal.replacement,"prompt-replacement");
                const accept = node("button",t(whole ? "Replace prompt" : "Replace selection"));
                accept.onclick = () => {
                    if (draft.proposal !== proposal || draft.revision !== revision || text.value !== prompt) return;
                    delete draft.proposal;
                    showProposal();
                    replace(proposal.replacement,start,end);
                };
                commands.append(accept,dismiss);
                panel.append(node("span",t("Suggested wording")),suggestion,commands);
                if (proposal.reveal) {
                    delete proposal.reveal;
                    requestAnimationFrame(() => {
                        if (panel.isConnected && details.open) panel.scrollIntoView({block:"nearest"});
                    });
                }
            } else {
                const direction = node("input");
                direction.type = "text";
                direction.maxLength = 1200;
                direction.placeholder = t("How should it change? (optional)");
                direction.ariaLabel = t("Polishing instructions");
                direction.value = proposal.instruction;
                direction.disabled = proposal.running;
                direction.oninput = () => { proposal.instruction = direction.value; };
                const run = node("button",t(proposal.running ? "Polishing…" : "Get suggestion"));
                run.disabled = proposal.running;
                direction.onkeydown = e => {
                    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); run.click(); }
                    if (e.key === "Escape") dismiss.click();
                };
                run.onclick = async () => {
                    if (pending() || draft.proposal !== proposal || draft.revision !== revision) return;
                    proposal.running = true;
                    proposal.error = "";
                    showProposal();
                    try {
                        // DOM selection offsets count UTF-16 units; Python indexes Unicode code points.
                        const reply = await call({...request("polish"),instruction:proposal.instruction,
                            start:Array.from(prompt.slice(0,start)).length,end:Array.from(prompt.slice(0,end)).length});
                        if (draft.proposal === proposal && reply.revision === revision) {
                            proposal.replacement = reply.replacement;
                            proposal.reveal = true;
                        }
                    } catch {
                        proposal.error = t("No suggestion received. Your text is unchanged.");
                    } finally {
                        proposal.running = false;
                        if (draft.proposal === proposal && drafts.get(id) === draft) draft.renderProposal();
                    }
                };
                commands.append(direction,run,dismiss);
                panel.append(node("span",t(whole ? "Polish full prompt" : "Polish selection")),commands);
                if (proposal.error) panel.append(node("div",proposal.error,"prompt-error"));
            }
        }
        draft.renderProposal = showProposal;
        polish.onclick = () => {
            if (pending() || blocked(id) || text.value !== prompt) return;
            const selected = !!text.value.slice(text.selectionStart,text.selectionEnd).trim();
            draft.proposal = {start:selected ? text.selectionStart : 0,
                end:selected ? text.selectionEnd : prompt.length,instruction:""};
            showProposal();
            panel.querySelector("input").focus();
        };
        showProposal();
        return details;
    }
    return {mount,blocked,checked,rejected,clear:id => drafts.delete(id)};
})();
