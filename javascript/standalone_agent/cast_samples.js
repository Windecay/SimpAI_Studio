"use strict";
// The cast editor is the only place where these identity-bound jobs are shown.
function createCastSamples({rows, add, call, vector, fail}) {
    const restore = $("#castRestore");
    let session, timer, sequence = 0, items = [];
    const labels = {image:"Character sheet", audio:"Voice sample"};
    const moving = new Set(["planning","confirmed","submitting","waiting"]);
    const messages = {
        voice_models_missing:"Qwen TTS voice models are missing. Install them in Studio, then retry.",
        voice_design_fields_required:"Enter a voice description and a line to read.",
        character_image_prompt_required:"Describe the character’s appearance first.",
        voice_design_unavailable:"Voice design is unavailable in this Studio.",
        tts_not_ready:"Check voice settings and generation permission in Studio.",
        sample_changed:"The sample no longer matches this draft. Restore the original or prepare a new sample.",
        sample_pending:"Finish or remove the pending samples first.",
        invalid_name:"Give each role a name.",
        task_not_ready:"Check that the selected preset and its models are available in Studio.",
        incompatible_preset:"Choose a different image preset.",
        missing_output:"Studio did not return a usable sample.",
        character_media_unavailable:"Check the references in Studio or choose text only.",
        preview_changed:"Settings changed. Preview again.",
        submission_uncertain:"Submission is uncertain. Check Studio before trying again."
    };
    const describe = code => messages[code] ? t(messages[code]) : errors[code] || t("Check the service and permissions.");
    const send = (s, data) => call({...data, ticket:s.ticket, chat:s.chat});
    function repaint() {
        const groups = new Map();
        for (const j of items) {
            if (!groups.has(j.sample.group)) groups.set(j.sample.group, []);
            groups.get(j.sample.group).push(j);
        }
        for (const row of rows.children) {
            const group = row.samples?.group;
            row.samples?.update(groups.get(group) || []);
            groups.delete(group);
        }
        restore.replaceChildren();
        restore.hidden = !session || !groups.size;
        if (restore.hidden) return;
        const picker = node("select"), use = node("button", t("Restore samples"));
        picker.ariaLabel = t("Previous sample jobs");
        for (const [group, jobs] of groups) {
            const types = jobs.map(j => t(labels[j.sample.kind])).join(" / ");
            const time = new Date(jobs[0].created * 1000).toLocaleString();
            picker.add(new Option(`${jobs[0].sample.card.name} · ${types} · ${time}`, group));
        }
        use.disabled = rows.childElementCount >= 6;
        use.onclick = () => {
            const jobs = groups.get(picker.value);
            const card = jobs[0].sample.card;
            add({...card, sample_text:jobs.find(j => j.sample.kind === "audio")?.sample.line}, picker.value);
            repaint();
            rows.lastElementChild.scrollIntoView({block:"nearest"});
        };
        restore.append(picker, use);
    }
    async function refresh() {
        const s = session, seq = ++sequence;
        clearTimeout(timer);
        if (!s) return;
        try {
            const result = await send(s, {action:"visual_samples"});
            if (session !== s || sequence !== seq) return;
            items = result.items;
            repaint();
        } catch (e) {
            if (session !== s || sequence !== seq) return;
            if (studioStories.denied(e)) return fail(e);
            timer = setTimeout(refresh, 4000);
            return;
        }
        if (items.some(j => moving.has(j.state))) timer = setTimeout(refresh, 1800);
    }
    function connect(ticket, chat) {
        if (session?.ticket !== ticket || session?.chat !== chat) {
            session = ticket ? {ticket, chat} : null;
            items = [];
            repaint();
        }
        refresh();
    }
    function mount(section, editors, read, initial, restoredGroup) {
        const group = restoredGroup || crypto.randomUUID();
        const box = node("details", "", "cast-samples");
        const summary = node("summary", t("Character sheet & voice"));
        const setup = node("div", "", "sample-setup"), line = node("textarea"), presets = node("select");
        const picks = node("div", "", "prompt-tools"), prepare = node("button", t("Preview samples"));
        const notice = node("p"), results = node("div", "", "sample-results");
        const options = {}, media = new Map();
        let jobs = [], pending = false, signature = "", enabled = false;
        box.hidden = true;
        line.rows = 2;
        line.maxLength = 1000;
        line.value = initial || "";
        line.placeholder = t("Only the words this character will speak.");
        line.ariaLabel = t("Audition line");
        presets.ariaLabel = t("Image preset");
        presets.add(new Option(t("Let Studio choose the image preset"), ""));
        for (const kind of ["image", "audio"]) {
            const check = options[kind] = node("input"), label = node("label", "", "cast-ref");
            check.type = "checkbox";
            check.checked = true;
            check.onchange = layout;
            label.append(check, node("span", t(labels[kind])));
            picks.append(label);
        }
        picks.append(prepare);
        setup.append(picks, presets, line);
        notice.setAttribute("role","status");
        box.append(summary, setup, notice, results);
        section.append(box);
        const valid = s => session === s && section.isConnected && !box.hidden;
        function layout() {
            for (const [kind, el] of Object.entries(options)) {
                el.parentElement.hidden = jobs.some(j => j.sample.kind === kind);
            }
            setup.hidden = jobs.length === 2;
            line.hidden = options.audio.parentElement.hidden || !options.audio.checked;
            presets.hidden = options.image.parentElement.hidden || !options.image.checked;
            prepare.disabled = pending || (line.hidden && presets.hidden);
            for (const el of Object.values(editors)) el.readOnly = enabled && (pending || !!jobs.length);
            summary.textContent = t("Character sheet & voice") + (jobs.length ?
                ` · ${jobs.filter(j => j.state === "done").length}/${jobs.length}` : "");
        }
        box.ontoggle = async () => {
            const s = session;
            if (!box.open || !s || presets.options.length > 1) return;
            try {
                const data = await (await request("/jobs", {action:"presets", task:"text_to_image"})).json();
                if (valid(s) && presets.options.length === 1) for (const name of data.presets) presets.add(new Option(name, name));
            } catch (e) { if (valid(s) && studioStories.denied(e)) fail(e); }
        };
        async function perform(fn) {
            const s = session;
            if (!s || pending) return;
            pending = true;
            notice.textContent = "";
            results.inert = setup.inert = true;
            layout();
            try { await fn(s); }
            catch (e) {
                if (valid(s)) {
                    if (studioStories.denied(e)) fail(e);
                    else notice.textContent = describe(e.message);
                }
            } finally {
                if (s === session) await refresh();
                pending = false;
                results.inert = setup.inert = false;
                layout();
            }
        }
        prepare.onclick = () => perform(async s => {
            const card = read();
            if (!card.name) throw new Error("invalid_name");
            if (!presets.hidden && !card.appearance) throw new Error("character_image_prompt_required");
            if (!line.hidden && (!line.value.trim() || !card.voice_description)) throw new Error("voice_design_fields_required");
            // A fresh, empty chat has no durable ID until its first save.
            const chat = current;
            if (!chat || chat.id !== s.chat || chat.ticket) return;
            if (!chat.revision) {
                if (!chat.name && !chat.turns.length) chat.name = t("Script & cast");
                await archive.save(chat);
                if (!chat.revision || chat.error) throw new Error("storage_failed");
            }
            for (const kind of ["image","audio"]) {
                if (!valid(s) || (kind === "audio" ? line.hidden : presets.hidden)) continue;
                await send(s, {action:"visual_sample_plan", kind, group, card, line:line.value, preset:presets.value, ...vector()});
            }
        });
        function dispose() {
            for (const el of media.values()) {
                if (el.tagName === "AUDIO") el.pause();
                if (el.src) URL.revokeObjectURL(el.src);
            }
            media.clear();
        }
        function output(job) {
            if (media.has(job.id)) return media.get(job.id);
            const s = session, audio = job.sample.kind === "audio";
            const el = node(audio ? "audio" : "img");
            if (audio) { el.controls = true; el.ariaLabel = job.sample.card.name; }
            else el.alt = job.sample.card.name;
            media.set(job.id, el);
            request(`/result/${job.id}/0`).then(res => res.blob()).then(blob => {
                if (valid(s) && media.get(job.id) === el) el.src = URL.createObjectURL(blob);
            }).catch(() => {
                if (valid(s) && media.get(job.id) === el) {
                    media.delete(job.id);
                    const retry = node("button", t("Reload sample"));
                    retry.onclick = () => retry.replaceWith(output(job));
                    el.replaceWith(retry);
                }
            });
            return el;
        }
        function render(job) {
            const panel = node("div", "", "sample-result"), bar = node("div", "", "prompt-tools");
            const state = job.state;
            bar.append(node("strong", t(labels[job.sample.kind]) + (job.preset ? ` · ${job.preset}` : "")));
            const command = (cmd, label) => {
                const button = node("button", t(label));
                button.onclick = () => perform(s => send(s, {action:"visual_sample_action", id:job.id, revision:job.revision, command:cmd}));
                bar.append(button);
            };
            panel.append(bar);
            if (state === "ready") {
                command("confirm", "Confirm generation");
                panel.append(node("p", job.prompt, "cast-text"));
            } else if (state === "done") {
                panel.append(output(job));
                if (job.sample.line) panel.append(node("p", job.sample.line, "cast-text"));
            } else if (moving.has(state)) {
                panel.append(node("p", state === "planning" ? t("Preparing prompt and checking models") :
                    `${t("Generating sample")} · ${Math.round((job.percent || 0)*100)}%`));
            } else if (state !== "stopped") {
                panel.append(node("p", describe(job.error)));
                if (state === "paused") command("retry", "Retry");
            }
            if (["done","failed","stopped","uncertain"].includes(state)) command("forget", "Remove");
            else if (state !== "submitting") command("stop", state === "waiting" ? "Stop follow-up only" : "Discard plan");
            return panel;
        }
        function update(next) {
            jobs = next;
            box.hidden = !session || !enabled;
            layout();
            const sig = JSON.stringify([box.hidden, jobs.map(j => [j.id, j.revision])]);
            if (sig === signature) return;
            signature = sig;
            if (box.hidden) { dispose(); results.replaceChildren(); return; }
            for (const [id, el] of media) if (!jobs.some(j => j.id === id)) {
                if (el.tagName === "AUDIO") el.pause();
                if (el.src) URL.revokeObjectURL(el.src);
                media.delete(id);
            }
            results.replaceChildren(...jobs.map(render));
        }
        if (restoredGroup) box.open = true;
        return {group, update, dispose, show(value) { enabled = value; update(jobs); },
            selection() {
                if (!enabled || !jobs.length && !pending) return {};
                if (pending || jobs.some(j => j.state !== "done")) throw new Error("sample_pending");
                return {group, samples:jobs.map(j => j.id)};
            }};
    }
    return {connect, mount, repaint, describe};
}
