"use strict";
const castDesk = (() => {
    const dialog = $("#castDialog"), script = $("#castScript"), rows = $("#castRows"), folder = $("#castFolder");
    const feedback = $("#castFeedback"), connection = $("#castConnection"), draft = $("#castDraft");
    const plan = $("#castPlan"), connect = $("#castLibrary");
    const fields = {name:"Character name", appearance:"Appearance", personality:"Personality", voice_description:"Voice description"};
    const storyFields = {name:"Character name", identity:"Character description", appearance:"Appearance",
        personality:"Personality", background:"Background", speech_style:"Speech style", behavior_rules:"Behavior rules",
        example_dialogues:"Example dialogue", image_prompt:"Image prompt", negative_prompt:"Negative prompt",
        initial_state_fields:"Initial state fields", first_message:"Opening message"};
    let serial = 0, lookup = 0, scope = "", catalog = [], origin, writing, timer, forStory = false;
    const call = async body => (await request("/roleplay", body)).json();
    const live = seq => dialog.open && serial === seq && current === origin;
    const samples = createCastSamples({rows, add, call, vector:() => vectorFor(origin), fail:error => failed(error, serial)});
    function clearRows() {
        for (const row of rows.children) row.samples?.dispose();
        rows.replaceChildren();
    }
    const currentCards = () => catalog.filter(row => folder.value === "*" || (row.folder_id || "") === folder.value);
    function updateCast() {
        plan.hidden = !scope || !rows.childElementCount || forStory;
        $("#castAdd").disabled = !!writing || rows.childElementCount >= 6;
        plan.disabled = !!writing;
        draft.textContent = t(writing ? "Stop" : forStory ? "Draft with Agent" : "Draft character cards");
        script.disabled = $("#castFileOpen").disabled = !!writing;
        rows.inert = !!writing;
    }
    function resetLibrary() {
        lookup++;
        clearTimeout(timer);
        scope = "";
        samples.connect(null);
        catalog = [];
        connection.replaceChildren();
        folder.replaceChildren();
        $("#castProject").hidden = true;
        for (const row of [...rows.children]) {
            if (row.restored) row.remove();
            else row.match();
        }
        updateCast();
    }
    function failed(error, seq) {
        if (!live(seq)) return;
        if (studioStories.denied(error)) {
            resetLibrary();
            const pair = node("button", t("Pair with Studio"));
            connection.append(pair);
            pair.onclick = async () => {
                pair.disabled = true;
                const poll = async () => {
                    if (!live(seq)) return;
                    try {
                        const {pairing:info} = await call({action:"pairing"});
                        if (!live(seq)) return;
                        if (!info) return load();
                        if (info.error) throw new Error("pairing_required");
                        if (info.url && !connection.querySelector("a")) {
                            const link = node("a", `${t("Approve in Studio")} · ${info.code}`);
                            link.href = info.url;
                            link.target = "_blank";
                            link.rel = "noopener noreferrer";
                            connection.replaceChildren(link);
                        }
                        timer = setTimeout(poll, 1800);
                    } catch (e) { failed(e, seq); }
                };
                try { await call({action:"pair", visual:true}); await poll(); }
                catch (e) { failed(e, seq); }
            };
        }
        const messages = {invalid_cast:"The model did not return usable cards. Try a shorter scene.",
            ambiguous:"Choose a card for each role with multiple matches.",
            character_changed:"The card changed or was removed. Refresh and select it again.",
            invalid_name:"Give each role a name.", roleplay_scope_required:"Pair with Studio to use your audiovisual library.",
            studio_offline:"Start Studio to use its library. You can still draft cards here.",
            roleplay_unavailable:"Update Studio to use the audiovisual library.",
            character_media_unavailable:"Check the references in Studio or choose text only.",
            too_many_references:"Choose fewer references or use text only.",
            character_media_conflict:"The script excludes references. Choose text only for the cast."};
        feedback.textContent = messages[error.message] ? t(messages[error.message]) : samples.describe(error.message);
    }
    async function load(created, savedRow) {
        const seq = serial, attempt = ++lookup, oldFolder = folder.options.length ? folder.value : "*";
        connect.disabled = true;
        feedback.textContent = t("Checking Studio access…");
        try {
            const first = await call({action:"visual_catalog"});
            const collected = first.characters;
            let offset = first.next_offset;
            while (offset != null && live(seq) && attempt === lookup) {
                const next = await call({action:"visual_page", ticket:first.ticket, offset});
                collected.push(...next.characters);
                if (next.next_offset != null && next.next_offset <= offset) throw new Error();
                offset = next.next_offset;
            }
            if (!live(seq) || attempt !== lookup) return;
            if (scope && first.ticket !== scope) resetLibrary();
            scope = first.ticket;
            catalog = collected;
            connection.replaceChildren();
            folder.replaceChildren(new Option(t("All productions"), "*"), new Option(t("Unfiled"), ""));
            for (const item of first.folders) folder.append(new Option(item.name, item.id));
            folder.value = [...folder.options].some(x => x.value === oldFolder) ? oldFolder : "*";
            $("#castProject").hidden = false;
            for (const row of rows.children) row.match(row === savedRow ? created : row.selected());
            samples.connect(first.sample_runs ? scope : null, origin.id);
            feedback.textContent = created ? t("New audiovisual card saved in Studio.") : t("Studio library connected. Check each role before preview.");
            updateCast();
        } catch (error) { if (attempt === lookup) failed(error, seq); }
        finally { if (live(seq)) connect.disabled = false; }
    }
    function add(card, restoredGroup) {
        const section = node("details"), heading = node("summary"), tools = node("div", "", "prompt-tools");
        const editors = {}, choice = node("select"), preview = node("p", "", "cast-text");
        const refs = node("label", "", "cast-ref"), check = node("input"), desc = node("span");
        check.type = "checkbox";
        refs.append(check, desc);
        choice.ariaLabel = t("Studio characters");
        section.append(heading);
        for (const [key, label] of Object.entries(forStory ? storyFields : fields)) {
            const el = node(key === "name" ? "input" : "textarea"), field = node("label");
            editors[key] = el;
            el.value = Array.isArray(card[key]) ? card[key].join("\n") : card[key] || "";
            el.maxLength = key === "name" ? 200 : forStory ? 240000 : key === "appearance" ? 2400 : 1200;
            field.append(node("span", t(label)), el);
            section.append(field);
            if (key === "name") section.append(choice, preview, refs);
        }
        const read = () => Object.fromEntries(Object.entries(editors).map(([key, el]) => [key, el.value.trim()]));
        if (!forStory) section.samples = samples.mount(section, editors, read, card.sample_text, restoredGroup);
        section.restored = !!restoredGroup;
        const role = node("button", t("Use for roleplay")), save = node("button", t("Save new Studio card"));
        const remove = node("button", t("Remove"));
        tools.append(role, save, remove);
        section.append(tools);
        let revision = 0, explicitDraft = !!restoredGroup, lastCard, needsChoice = false;
        const selected = () => catalog.find(item => item.id === choice.value);
        section.selected = () => explicitDraft ? "draft" : lastCard?.id;
        choice.onchange = async event => {
            const rev = ++revision, seq = serial, item = selected();
            if (event) {
                explicitDraft = choice.value === "draft";
                needsChoice = false;
            }
            for (const [key, el] of Object.entries(editors)) if (key !== "name") el.parentElement.hidden = !!item;
            heading.textContent = (editors.name.value || t("New character")) +
                (item && item.name !== editors.name.value ? ` · ${item.name}` : "");
            save.hidden = !scope || !!item || forStory;
            section.samples?.show(!item && !!scope && choice.value === "draft");
            role.hidden = !!item;
            preview.textContent = "";
            refs.hidden = !item?.media.length;
            if (lastCard?.id !== item?.id || lastCard?.fingerprint !== item?.fingerprint) check.checked = !refs.hidden;
            lastCard = item;
            if (!item) return;
            const images = item.media.filter(x => x.type === "image").length;
            const audio = item.media.filter(x => x.type === "audio").length;
            desc.textContent = `${t("Use card references")} · ${t("Image")} ${images} · ${t("Audio")} ${audio} · ` +
                (images ? t("Image slots are assigned in card order.") : t("No image slot")) + " · " +
                (audio ? t("Audio slots are assigned in card order.") : t("No audio slot"));
            try {
                const data = await call({action:"visual_detail", ticket:scope, id:item.id, fingerprint:item.fingerprint});
                if (rev === revision && live(seq)) preview.textContent = [data.appearance, data.personality, data.voice_description].filter(Boolean).join("\n");
            } catch (error) { if (rev === revision) failed(error, seq); }
        };
        section.match = preferred => {
            const available = currentCards();
            const matches = available.filter(item => item.name.trim().toLowerCase() === editors.name.value.trim().toLowerCase());
            if (lastCard && (!scope || (preferred === lastCard.id && !available.some(
                x => x.id === lastCard.id && x.fingerprint === lastCard.fingerprint)))) needsChoice = true;
            if (preferred && preferred !== "draft" && preferred !== lastCard?.id) explicitDraft = needsChoice = false;
            choice.replaceChildren(new Option(t("Use edited draft"), "draft"));
            if (matches.length > 1 || needsChoice) choice.add(new Option(t("Select a matching card"), ""));
            for (const row of available) {
                const project = [...folder.options].find(option => option.value === (row.folder_id || ""))?.text;
                choice.add(new Option(`${row.name} · ${project || t("Unfiled")} · ${row.id.slice(-5)}`, row.id));
            }
            choice.hidden = !scope || forStory;
            choice.value = needsChoice ? "" : explicitDraft ? "draft" : preferred && available.some(x => x.id === preferred) ? preferred :
                matches.length > 1 ? "" : matches[0]?.id || "draft";
            choice.onchange();
        };
        section.value = () => {
            if (!editors.name.value.trim()) throw new Error("invalid_name");
            if (!choice.value) throw new Error("ambiguous");
            const item = selected();
            return item ? {name:editors.name.value.trim(), id:item.id, fingerprint:item.fingerprint, references:check.checked}
                : {...read(), ...section.samples?.selection()};
        };
        editors.name.onchange = () => { section.match(); feedback.textContent = ""; };
        remove.onclick = () => { revision++; section.samples?.dispose(); section.remove(); samples.repaint(); updateCast(); };
        save.onclick = async () => {
            const seq = serial;
            if (!editors.name.value.trim()) return failed(new Error("invalid_name"), seq);
            save.disabled = true;
            try {
                const value = {...read(), ...section.samples?.selection()};
                if (!confirm(t(value.samples ? "Save this character and its finished samples as a new Studio card?" :
                    "Save this text as a new Studio audiovisual card? Existing cards will not change."))) return;
                const result = await call({action:"visual_create", ticket:scope, card:value, chat:origin.id, confirmed:true,
                    folder_id:folder.value === "*" ? "" : folder.value});
                if (live(seq)) await load(result.id, section);
            } catch (error) { failed(error, seq); }
            finally { save.disabled = false; }
        };
        role.onclick = () => {
            const value = read();
            if (!value.name) return failed(new Error("invalid_name"), serial);
            dialog.close();
            if (!$("#rpDialog").open) $("#rpNew").click();
            roleplay.useStudioCard(forStory ? value : {...value, speech_style:value.voice_description}, true);
        };
        section.open = !!restoredGroup || !rows.childElementCount;
        rows.append(section);
        section.match();
        updateCast();
    }
    function open(story = false, excerpt) {
        if (current.ticket || dialog.open) return;
        serial++;
        origin = current;
        forStory = story;
        $("aside").classList.remove("open");
        clearRows();
        resetLibrary();
        feedback.textContent = "";
        connect.disabled = false;
        connect.hidden = story;
        $("#castAdd").hidden = story;
        $("#castTitle").textContent = t(story ? "Draft with Agent" : "Script & cast");
        const brief = story ? roleplay.brief() :
            origin.roleplay ? origin.turns.filter(row => !row.failed && !row.incomplete).slice(-12)
                .map(row => `${row.role === "user" ? origin.roleplay.persona.name : row.speakerName || origin.roleplay.character.name}：${row.text}`).join("\n") :
            excerpt ?? input.value;
        script.value = origin.roleplay && !story ? brief.slice(-16000) : brief.slice(0, 16000);
        if (brief.length > 16000) feedback.textContent = t("Only part of the text fits. Review the excerpt before drafting.");
        $("#castHint").textContent = t(story ? (remote ? "Your brief will be sent to the current API to draft one roleplay card." :
            "Describe one character. Review the draft before applying it to your story.") : remote ?
            "Drafting sends this script to the API. Video preview also sends the chosen cast descriptions." :
            "Draft with the current model. Connect Studio to match characters by name and prepare a video.");
        dialog.showModal();
        script.focus();
        if (!story && !remote) void load();
        return true;
    }
    function command() {
        const excerpt = input.value.trim().replace(/^\/\S*\s*/, "");
        if (!open(false, excerpt)) return;
        input.value = excerpt;
        input.oninput();
    }
    function review(result) {
        if (!open(false, result.script)) return;
        for (const card of result.characters) add(card);
        feedback.textContent = t("Drafts ready. Review each role before saving.");
        rows.firstElementChild?.scrollIntoView({block:"nearest"});
    }
    $("#castOpen").onclick = command;
    $("#rpWrite").onclick = () => open(true);
    $("#rpCast").onclick = () => { $("#rpJournal").close(); open(); };
    $("#castAdd").onclick = () => add({});
    $("#castFileOpen").onclick = () => $("#castFile").click();
    $("#castFile").onchange = async event => {
        const file = event.target.files[0], seq = serial;
        event.target.value = "";
        if (!file) return;
        const text = file.size <= 64000 ? await file.text() : null;
        if (!live(seq)) return;
        if (text == null || text.length > 16000) feedback.textContent = t("Use a script of up to 16,000 characters.");
        else script.value = text;
    };
    connect.onclick = () => load();
    folder.onchange = () => { feedback.textContent = ""; for (const row of rows.children) row.match(); };
    const cancel = () => {
        if (!writing) return;
        request("/cancel", writing).catch(() => {});
        writing = null;
    };
    dialog.onclose = () => { serial++; cancel(); clearRows(); resetLibrary(); script.value = ""; };
    draft.onclick = async () => {
        if (writing) { cancel(); updateCast(); feedback.textContent = t("Generation stopped."); return; }
        if (!script.value.trim()) return script.focus();
        if (rows.childElementCount && !confirm(t("Replace the current drafts with new ones?"))) return;
        const seq = serial, task = writing = {request_id:crypto.randomUUID(), chat:origin.id};
        feedback.textContent = t("Drafting character cards…");
        updateCast();
        try {
            const res = await request("/chat", {...task, ...vectorFor(origin), cast_script:true, story_card:forStory, messages:[{role:"user",content:script.value}]});
            for await (const event of events(res)) {
                if (!live(seq) || writing !== task) return;
                if (event.error) throw new Error(event.error);
                if (event.done) {
                    clearRows();
                    for (const card of event.characters) add(card);
                    samples.repaint();
                    feedback.textContent = t("Drafts ready. Review each role before saving.");
                    rows.firstElementChild.scrollIntoView({block:"nearest"});
                    return;
                }
            }
            throw new Error("incomplete");
        } catch (error) { if (writing === task) failed(error, seq); }
        finally { if (writing === task) { writing = null; updateCast(); } }
    };
    plan.onclick = async () => {
        const seq = serial;
        if (!script.value.trim()) return script.focus();
        plan.disabled = true;
        try {
            const characters = Array.from(rows.children, row => row.value());
            const chat = origin.roleplay ? crypto.randomUUID() : origin.id;
            await call({action:"visual_video", ticket:scope, chat, source_chat:origin.id, instruction:script.value.trim(), characters,
                ...projectOutputs.destination(origin),
                ...vectorFor(origin), result_mode:origin.roleplay ? "off" : origin.result_mode || "off",
                system_prompt:origin.roleplay ? "" : origin.system_prompt, skill_names:origin.roleplay ? [] : origin.skill_names});
            if (!live(seq)) return;
            dialog.close();
            if (origin.roleplay) {
                const target = chats.find(x => x.id === chat) || {id:chat, turns:[]};
                Object.assign(target, {system_prompt:"", ...vectorFor(origin), name:t("Video cast")});
                if (!chats.includes(target)) chats.unshift(target);
                show(target);
                archive.save(target);
            }
            await window.refreshAgentJobs?.();
        } catch (error) { failed(error, seq); }
        finally { plan.disabled = false; }
    };
    setInterval(async () => {
        const seq = serial, ticket = scope;
        if (!live(seq) || !ticket) return;
        try { await call({action:"visual_check", ticket}); }
        catch (error) { if (scope === ticket && live(seq)) { resetLibrary(); failed(error, seq); } }
    }, 5000);
    return {command, review};
})();
