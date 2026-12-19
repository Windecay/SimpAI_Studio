"use strict";
const storyDesk = (() => {
    const edit = $("#rpEdit"), fields = $("#rpFields"), warning = $("#rpWarning"), apply = $("#rpApply");
    const journal = $("#rpJournal"), next = $("#rpNext"), play = $("#rpPlay"), group = $("#rpCompanions");
    const uid = () => crypto.randomUUID();
    const cards = s => Object.values(s.characters || {[s.character.id]:s.character});
    const plain = chat => chat.turns.filter(row => !row.job && !row.jobInput);
    const live = chat => chat === current && !chat.deleted && !streams.has(chat);
    const auth = chat => ({id:chat.id, ...(chat.ticket ? {ticket:chat.ticket} : {})});
    function imageSource(value) {
        const text = String(value || "");
        if (/^data:image\/webp;base64,/.test(text)) return text;
        if (/^\[image omitted\][A-Za-z0-9+/=]+$/.test(text))
            return `data:image/webp;base64,${text.slice("[image omitted]".length)}`;
        return "";
    }
    function avatarSource(card) {
        const value = imageSource(card?.avatar_data_url);
        if (value) return value;
        const state = imageSource(card?.current_state_image_data_url);
        if (state) return state;
        const fallback = Array.isArray(card?.reference_data_urls) ? String(card.reference_data_urls[0] || "") : "";
        return imageSource(fallback);
    }
    const speakerColors = ["#3b82f6", "#0f9f83", "#c46b1a", "#b84d72", "#4f8a3d", "#168aad"];
    function speakerColor(id) {
        let hash = 0;
        for (const char of String(id || "")) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
        return speakerColors[hash % speakerColors.length];
    }
    function messageCard(chat, item) {
        const story = chat?.roleplay;
        if (!story) return null;
        if (item.role === "user") return item.control || item.intent === "story_control"
            ? {id:"director", name:t("Director")} : playerCard(story);
        if (!item.speaker) return story.character;
        return story.characters?.[item.speaker] || chat.states?.[item.after]?.characters?.[item.speaker]
            || {id:item.speaker, name:item.speakerName};
    }
    function playerCard(story) {
        const persona = story?.persona || {};
        return {...persona, id:persona.id || "player", name:persona.name || t("Player")};
    }
    function decorateMessage(chat, item, row) {
        const card = messageCard(chat, item);
        if (!card) return;
        row.classList.add("roleplay-message");
        row.style.setProperty("--speaker-color", speakerColor(card.id || item.speakerName));
        const head = node("button", "", "roleplay-message-head");
        head.type = "button";
        const participant = card.id === storyPlayerId(chat) || Object.hasOwn(chat.roleplay.characters, card.id);
        if (participant) {
            head.title = t("View current character status");
            head.setAttribute("aria-haspopup", "dialog");
            head.onclick = () => participantStatus(chat, card.id);
        } else head.disabled = true;
        const source = avatarSource(card);
        const avatar = source ? Object.assign(new Image(), {src:source, alt:""}) :
            node("span", (card.name || item.speakerName || "?").trim().slice(0, 1) || "?", "rp-avatar-fallback");
        avatar.classList.add("roleplay-message-avatar");
        head.append(avatar, node("strong", card.name || item.speakerName || t("Character")));
        const previous = row.querySelector(".roleplay-message-head");
        if (previous) previous.replaceWith(head);
        else row.prepend(head);
    }
    function storyPlayerId(chat) {
        return chat.roleplay.persona.id || "player";
    }
    function participantStatus(chat, id) {
        const s = chat.roleplay, state = s.story_state, player = id === storyPlayerId(chat);
        const card = player ? playerCard(s) : s.characters[id];
        const runtime = player ? state.player_state : state.characters[id];
        const present = player ? runtime.status !== "absent" : state.scene.present_character_ids.includes(id);
        if (!card || !open(chat, card.name, "Correct current state", () => {
            closeEditors();
            settings(chat, "person", id);
        })) return;
        const portrait = avatarSource(card);
        if (portrait) fields.append(Object.assign(new Image(), {src:portrait, alt:card.name, className:"rp-profile-image"}));
        fields.append(node("strong", t(present ? "Present" : "Absent")));
        for (const value of [card.identity, runtime?.state_text, runtime?.location, runtime?.emotion,
            runtime?.current_action, ...(runtime?.condition || []),
            ...(runtime?.state_fields || []).map(field => `${field.label} · ${field.value}`)]) {
            if (value) fields.append(node("p", value));
        }
        if (!player && present && s.character.id !== id) fields.append(button("Speak next", () => {
            closeEditors();
            next.value = id;
            next.onchange();
        }));
    }
    const setup = $("#rpSetup"), branches = $("#rpBranches"), book = $("#rpWorld");
    setup.onclick = () => { journal.close(); settings(current); };
    branches.onclick = () => { journal.close(); tree(current); };
    $("#rpMemory").onclick = () => { journal.close(); settings(current, "memory"); };
    $("#rpAgenda").onclick = () => { journal.close(); settings(current, "agenda"); };
    $("#rpOutline").onclick = () => { journal.close(); settings(current, "outline"); };
    book.onclick = () => { journal.close(); settings(current, "world"); };
    let editing, autoplay, paused, pendingTask, owner, changing = false, generationContext = null;
    const cancelling = new WeakMap();
    errors.no_speaker = t("Choose a character present in this scene.");
    errors.player_choice = t("The scene needs a decision from you.");
    const notice = (chat, message) => {
        if (chat === current) chat.notice = $("#message").textContent = message;
    };
    function fail(chat, error) {
        if (chat.ticket && studioStories.denied(error)) return studioStories.lock(chat.ticket);
        const message = error.message === "scene_library_full" ? t("Scene library is full. Remove an old reference first.") :
            errors[error.message] || t("Could not save or load the story. Check the file and try again.");
        if (edit.open && editing === chat) warning.textContent = message;
        else if (current === chat && journal.open) $("#rpExportStatus").textContent = message;
        else notice(chat, message);
    }
    window.getRoleplayGenerationContext = chat => {
        if (!generationContext || generationContext.chat_id !== chat?.id) return null;
        return structuredClone(generationContext);
    };
    window.clearRoleplayGenerationContext = chat => {
        if (!chat || !generationContext || generationContext.chat_id === chat.id) generationContext = null;
    };
    function stateImagePrompt(card, runtime, lang) {
        const fields = (runtime?.state_fields || []).map(item => `${item.label}=${item.value}`).join("; ");
        const current = [runtime?.state_text, runtime?.appearance, runtime?.current_action,
            runtime?.emotion, ...(runtime?.condition || []), fields].filter(Boolean).join("\n");
        const fixed = [card?.identity, card?.appearance, card?.background, card?.image_prompt].filter(Boolean).join("\n");
        const language = lang === "cn" ? "Chinese" : "English";
        return [
            `Create one current-state character image. Prompt language: ${language}.`,
            "Keep the character's identity, face, hairstyle, body proportions, age and recognizable traits consistent with the fixed character description.",
            "Show the current clothing, condition, pose, expression and action clearly. One character only; no captions, interface text, logos or unrelated people.",
            `Character: ${card?.name || "Character"}`,
            `Fixed character description:\n${fixed || "Use the character card as the identity anchor."}`,
            `Current story state:\n${current || "Use a natural neutral current state."}`,
            card?.negative_prompt ? `Negative prompt:\n${card.negative_prompt}` : "",
        ].filter(Boolean).join("\n\n").slice(0, 16000);
    }
    function startRoleplayGeneration(chat, kind, characterId, prompt, turnId = chat.roleplay?.active_turn_id || "", location = "") {
        if (!live(chat) || chat.ticket || reading || !prompt.trim()) return false;
        const previous = window.getRoleplayGenerationContext(chat);
        const draft = input.value;
        generationContext = {
            chat_id: chat.id,
            kind,
            character_id: characterId || "",
            state_version: chat.roleplay?.state_version ?? 0,
            turn_id: turnId,
            location,
            updated_at: chat.roleplay?.updated_at || "",
            composer_draft: previous?.composer_draft ?? draft,
        };
        input.value = "";
        if (!window.openCreation?.(prompt, false)) {
            input.value = draft;
            generationContext = previous;
            return false;
        }
        closeEditors();
        input.focus();
        return true;
    }
    async function imageDataUrl(response) {
        if (!response.ok || !String(response.headers.get("content-type") || "").startsWith("image/"))
            throw new Error("asset_unavailable");
        const source = URL.createObjectURL(await response.blob());
        try {
            const image = new Image();
            image.src = source;
            await image.decode();
            const scale = Math.min(1, 1024 / Math.max(image.naturalWidth, image.naturalHeight));
            const canvas = document.createElement("canvas");
            canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
            canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
            canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
            let data = canvas.toDataURL("image/webp", 0.82);
            if (data.length > 400000) data = canvas.toDataURL("image/webp", 0.6);
            if (!imageSource(data) || data.length > 400000) throw new Error("asset_too_large");
            return data;
        } finally { URL.revokeObjectURL(source); }
    }
    function sceneSlot(chat, location) {
        const slots = chat.scene_library?.slots || {};
        return Object.hasOwn(slots, location) ? slots[location] : {description:"", images:{}, default:"", background:""};
    }
    function sceneLocation(chat) {
        return chat.roleplay?.story_state.scene.location.trim() || "";
    }
    function sceneBackground(chat) {
        const slot = chat.ticket ? null : sceneSlot(chat, sceneLocation(chat));
        const image = imageSource(slot?.images?.[slot.background]?.image);
        const pane = $("main");
        pane.classList.toggle("rp-scene-background", !!image);
        if (image) pane.style.setProperty("--scene-background", `url("${image}")`);
        else pane.style.removeProperty("--scene-background");
    }
    async function saveSceneSlot(chat, location, slot) {
        const slots = slot ? {...chat.scene_library?.slots, [location]:slot} : {...chat.scene_library?.slots};
        if (!slot) delete slots[location];
        const size = Object.values(slots).reduce((sum, item) =>
            sum + Object.values(item.images).reduce((size, item) => size + item.image.length, 0), 0);
        if (Object.keys(slots).length > 32 || (slot && Object.keys(slot.images).length > 8) || size > 4000000)
            throw new Error("scene_library_full");
        chat.scene_library = {slots};
        if (current === chat) sceneBackground(chat);
        await archive.save(chat);
        if (chat.error) throw new Error(chat.error);
    }
    async function addSceneImage(chat, location, data, name) {
        const slot = sceneSlot(chat, location);
        const existing = Object.keys(slot.images).find(key => slot.images[key].image === data);
        if (existing) return existing;
        const id = uid();
        await saveSceneSlot(chat, location, {...slot, images:{...slot.images, [id]:{name:name.slice(0,160), image:data}}});
        return id;
    }
    async function adoptStateImage(job, index, mode) {
        const target = job?.roleplay_target;
        const chat = current;
        if (!target || target.kind !== "state_image" || !live(chat) || chat.id !== job.chat || !job.assets?.[index])
            throw new Error("job_changed");
        if (chat.roleplay.state_version !== target.state_version ||
            (target.updated_at && chat.roleplay.updated_at !== target.updated_at))
            throw new Error("roleplay_state_changed");
        const source = structuredClone(chat.roleplay);
        const card = source.characters?.[target.character_id];
        if (!card) throw new Error("character_not_found");
        const data = await imageDataUrl(await request(`/result/${encodeURIComponent(job.id)}/${index}`));
        const history = [data, ...(card.state_image_data_urls || []).filter(item => item !== data)].slice(0, 5);
        card.state_image_data_urls = history;
        if (mode === "current") card.current_state_image_data_url = data;
        source.characters[target.character_id] = card;
        if (source.active_character_id === target.character_id) source.character = card;
        const result = await archive.call({action:"edit_story", ...auth(chat), roleplay:source});
        if (!live(chat)) throw new Error("chat_changed");
        chat.roleplay = result.roleplay;
        chat.notice = "";
        await archive.save(chat);
        roleplay.show(chat);
    }
    window.adoptRoleplayJob = async (job, index, mode) => {
        if (job.roleplay_target?.kind !== "scene_reference") return adoptStateImage(job, index, mode);
        const chat = current, location = job.roleplay_target.location;
        if (!live(chat) || chat.ticket || chat.id !== job.chat) throw new Error("job_changed");
        const data = await imageDataUrl(await request(`/result/${encodeURIComponent(job.id)}/${index}`));
        if (!live(chat)) throw new Error("chat_changed");
        await addSceneImage(chat, location, data, `${t("Scene reference")} ${index + 1}`);
        notice(chat, `${t("Scene reference saved")} · ${location}`);
    };
    function button(label, action, id = "") {
        const b = node("button", t(label));
        b.type = "button";
        if (id) b.id = id;
        b.onclick = action;
        return b;
    }
    function field(parent, name, value = "", rows = 0, limit = 4000) {
        const label = node("label"), el = node(rows ? "textarea" : "input");
        el.value = value || "";
        if (rows) el.rows = rows;
        el.maxLength = limit;
        label.append(node("span", t(name)), el);
        parent.append(label);
        return el;
    }
    function check(parent, title, checked) {
        const label = node("label", "", "story-check"), el = node("input");
        el.type = "checkbox";
        el.checked = checked;
        label.append(el, node("span", t(title)));
        parent.append(label);
        return el;
    }
    function choice(parent, title, values, initial) {
        const label = node("label"), select = node("select");
        for (const [value, text] of Object.entries(values)) select.add(new Option(t(text), value));
        select.value = initial;
        label.append(node("span", t(title)), select);
        parent.append(label);
        return select;
    }
    function fold(parent, title, open = false) {
        const d = node("details");
        d.open = open;
        d.append(node("summary", title));
        parent.append(d);
        return d;
    }
    function codec(data) {
        return new Promise((resolve, reject) => {
            const worker = new Worker("/story_archive.js");
            const finish = value => {
                clearTimeout(timeout);
                worker.terminate();
                if (!value || value.invalid) reject(new Error("invalid_archive"));
                else resolve(value);
            };
            const timeout = setTimeout(() => finish(), 90000);
            worker.onerror = () => finish();
            worker.onmessage = event => finish(event.data);
            worker.postMessage(data);
        });
    }
    function library(select) {
        $("#rpExtraLibrary").replaceChildren(...Array.from(select.options, opt => opt.cloneNode(true)));
        $("#rpExtraLibrary").selectedIndex = 0;
    }
    function reset() {
        group.replaceChildren();
        $("#rpGroupCount").textContent = "0";
        $("#rpGroup").open = false;
        $("#rpExtraLibrary").replaceChildren();
    }
    function presenceCard(chat, card, present, isPlayer = false) {
        const button = node("button", "", "rp-presence-card");
        button.type = "button";
        button.disabled = !live(chat) || !!autoplay || !!pendingTask;
        button.draggable = true;
        button.dataset.presenceId = card.id;
        button.dataset.presenceRole = isPlayer ? "player" : "character";
        button.classList.toggle("rp-presence-player", isPlayer);
        button.style.setProperty("--speaker-color", speakerColor(card.id));
        button.title = t(isPlayer
            ? (present ? "Click to move the player out of the scene." : "Click to bring the player into the scene.")
            : (present ? "Click to move this character out of the scene." : "Click to bring this character into the scene."));
        const source = avatarSource(card);
        button.append(source ? Object.assign(new Image(), {src:source, alt:""}) : node("span", isPlayer ? "☻" : "♙", "rp-avatar-fallback"),
            node("span", card.name || t("Unnamed character")));
        button.onclick = () => isPlayer ? setPlayerPresence(chat, present ? "absent" : "present")
            : setPresence(chat, card.id, present ? "absent" : "present");
        button.ondragstart = event => {
            event.dataTransfer?.setData("text/plain", card.id);
            event.dataTransfer.effectAllowed = "move";
            button.classList.add("is-dragging");
        };
        button.ondragend = () => button.classList.remove("is-dragging");
        return button;
    }
    function renderPresence(chat) {
        const root = $("#rpPresence");
        if (!root || !chat?.roleplay) return;
        const story = chat.roleplay, presentIds = new Set(story.story_state.scene.present_character_ids || []);
        const present = $("#rpPresentPeople"), absent = $("#rpAbsentPeople");
        present.replaceChildren(); absent.replaceChildren();
        root.querySelector('[data-presence-zone="present"] strong').textContent = t("Present");
        root.querySelector('[data-presence-zone="absent"] strong').textContent = t("Absent");
        const player = playerCard(story), playerPresent = story.story_state.player_state?.status !== "absent";
        (playerPresent ? present : absent).append(presenceCard(chat, player, playerPresent, true));
        for (const card of cards(story)) (presentIds.has(card.id) ? present : absent)
            .append(presenceCard(chat, card, presentIds.has(card.id)));
        root.hidden = false;
        for (const zone of root.querySelectorAll("[data-presence-zone]")) {
            zone.ondragover = event => { event.preventDefault(); zone.classList.add("is-drag-over"); };
            zone.ondragleave = () => zone.classList.remove("is-drag-over");
            zone.ondrop = event => {
                event.preventDefault();
                zone.classList.remove("is-drag-over");
                const id = event.dataTransfer?.getData("text/plain");
                if (!id) return;
                const playerId = playerCard(chat.roleplay).id;
                if (id === playerId) setPlayerPresence(chat, zone.dataset.presenceZone);
                else setPresence(chat, id, zone.dataset.presenceZone);
            };
        }
    }
    async function setPlayerPresence(chat, status) {
        if (!live(chat) || !chat.roleplay || autoplay || pendingTask) return;
        const source = structuredClone(chat.roleplay);
        source.story_state.player_state = {...source.story_state.player_state, status};
        try {
            const result = await archive.call({action:"edit_story", ...auth(chat), roleplay:source});
            if (!live(chat)) return;
            chat.roleplay = result.roleplay;
            chat.notice = "";
            await archive.save(chat);
            roleplay.show(chat);
        } catch (error) { fail(chat, error); }
    }
    async function setPresence(chat, id, status) {
        if (!live(chat) || !chat.roleplay || !Object.hasOwn(chat.roleplay.characters, id) || autoplay || pendingTask) return;
        const source = structuredClone(chat.roleplay);
        const ids = new Set(source.story_state.scene.present_character_ids || []);
        if (status === "present") ids.add(id);
        else if (ids.size > 1) ids.delete(id);
        else return notice(chat, t("At least one character must remain in the scene."));
        source.story_state.scene.present_character_ids = [...ids];
        if (!ids.has(source.active_character_id)) {
            source.active_character_id = [...ids][0];
            source.character = source.characters[source.active_character_id];
        }
        try {
            const result = await archive.call({action:"edit_story", ...auth(chat), roleplay:source});
            if (!live(chat)) return;
            chat.roleplay = result.roleplay;
            chat.notice = "";
            await archive.save(chat);
            roleplay.show(chat);
        } catch (error) { fail(chat, error); }
    }
    function portraitField(parent, card) {
        const row = node("div", "", "rp-portrait-tools");
        const preview = Object.assign(new Image(), {className:"rp-avatar-preview", alt:t("Character portrait")});
        const upload = Object.assign(node("input"), {type:"file", hidden:true, accept:"image/png,image/jpeg,image/webp"});
        const replace = button("Change portrait", () => upload.click());
        const remove = button("Remove portrait", () => { delete card.avatar_data_url; refresh(); });
        function refresh() {
            const source = avatarSource(card);
            if (source) preview.src = source;
            else preview.removeAttribute("src");
            preview.hidden = !source;
            remove.hidden = !card.avatar_data_url;
        }
        upload.onchange = async () => {
            const file = upload.files[0];
            upload.value = "";
            if (!file) return;
            const save = parent.closest("#rpDialog") ? $("#rpStart") : apply;
            replace.disabled = save.disabled = true;
            try {
                card.avatar_data_url = await roleplay.avatarDataUrl(file);
                refresh();
            } catch {
                (save === apply ? warning : $("#rpFeedback")).textContent = t("Cannot read this portrait.");
            } finally { if (row.isConnected) replace.disabled = save.disabled = false; }
        };
        row.append(preview, replace, remove, upload);
        parent.append(row);
        refresh();
    }
    function characterFields(parent, card) {
        const name = field(parent, "Character name", card.name, 0, 200);
        const identity = field(parent, "Character description", card.identity, 2, 240000);
        portraitField(parent, card);
        const extra = fold(parent, t("Character details"));
        const controls = Object.entries({appearance:"Appearance", personality:"Personality",
            background:"Background", speech_style:"Speech style", behavior_rules:"Rules, one per line",
            example_dialogues:"Example lines, one per line"}).map(([key, title]) => {
            const list = ["behavior_rules","example_dialogues"].includes(key);
            const original = list ? (card[key] || []).join("\n") : card[key];
            return {key, list, original, el:field(extra, title, original, 2, 240000)};
        });
        return () => {
            if (!name.value.trim()) throw new Error("character_name");
            const out = {...card, name:name.value.trim(), identity:identity.value};
            for (const {key, el, list, original} of controls) {
                if (el.value !== original) out[key] = list ? el.value.split("\n").filter(Boolean) : el.value;
            }
            return out;
        };
    }
    function addCompanion(card) {
        const row = fold(group, card.name || t("New character"), true);
        row.read = characterFields(row, card);
        row.querySelector("input").oninput = e => row.querySelector("summary").textContent = e.target.value || t("New character");
        row.append(button("Remove", () => { row.remove(); $("#rpGroupCount").textContent = group.childElementCount; }));
        $("#rpGroupCount").textContent = group.childElementCount;
        row.querySelector("input").focus();
    }
    $("#rpExtraAdd").onclick = async () => {
        if (group.childElementCount >= 19) return;
        const id = $("#rpExtraLibrary").value, dialog = $("#rpDialog");
        $("#rpExtraAdd").disabled = true;
        try {
            const card = id ? (await archive.call({action:"character", id})).character : {id:uid()};
            if (dialog.open) addCompanion(card);
        } catch { $("#rpFeedback").textContent = t("Cannot load this chat. Refresh the list and try again."); }
        finally { $("#rpExtraAdd").disabled = false; }
    };
    function metadata(row) {
        const {speaker, known, visibility, intent, control, observations} = row;
        return {speaker, known, visibility, intent, control, observations};
    }
    function stateChanges(row, before, after) {
        const changes = [];
        const speaker = row.speaker || after.active_character_id;
        const beforeRuntime = before.story_state?.characters?.[speaker] || {};
        const afterRuntime = after.story_state?.characters?.[speaker] || {};
        for (const [key, label] of [["state_text", "State"], ["appearance", "Appearance"], ["current_action", "Action"], ["emotion", "Emotion"], ["location", "Location"]]) {
            if (String(beforeRuntime[key] || "") !== String(afterRuntime[key] || ""))
                changes.push(`${t(label)}: ${String(afterRuntime[key] || t("Empty")).slice(0, 500)}`);
        }
        if (JSON.stringify(beforeRuntime.state_fields || []) !== JSON.stringify(afterRuntime.state_fields || []))
            changes.push(`${t("Attributes")}: ${(afterRuntime.state_fields || []).map(item => `${item.label}=${item.value}`).join("; ") || t("Empty")}`);
        const beforeScene = before.story_state?.scene || {}, afterScene = after.story_state?.scene || {};
        for (const [key, label] of [["location", "Scene location"], ["time", "Time"], ["weather", "Weather"], ["current_event", "Current event"]]) {
            if (String(beforeScene[key] || "") !== String(afterScene[key] || ""))
                changes.push(`${t(label)}: ${String(afterScene[key] || t("Empty")).slice(0, 500)}`);
        }
        return changes;
    }
    function remember(chat, state) {
        const ref = uid();
        (chat.states ??= {})[ref] = structuredClone(state);
        return ref;
    }
    function begin(chat, user, answer) {
        const s = chat.roleplay, known = [...s.story_state.scene.present_character_ids];
        const absent = s.story_state.player_state.status === "absent";
        if (!absent) known.push(s.persona.id);
        const before = remember(chat, s);
        const selectedIntent = roleplay.storedTurnIntent?.(chat) ||
            roleplay.normalizeTurnIntent?.($("#rpTurnIntent")?.value || "auto") || "auto";
        const intent = roleplay.effectiveTurnIntent?.(s, selectedIntent)
            || (absent || selectedIntent === "story_control" ? "story_control" : "character");
        Object.assign(user, {
            before, known, intent,
            roleplay_turn_intent:selectedIntent,
            control:intent === "story_control"
        });
        chat.roleplay_turn_intent = selectedIntent;
        Object.assign(answer, {before, known, speaker:s.character.id, speakerName:s.character.name, messageId:uid()});
    }
    function commit(chat, stream, part) {
        const s = chat.roleplay, answer = stream.answer;
        const rows = part.performances || [{after:part.roleplay, turnId:stream.id, observations:part.observations,
            scene_prompt:part.scene_prompt, scene_unavailable:part.scene_unavailable,
            location_suggestion:part.location_suggestion}];
        for (const [i, item] of rows.entries()) {
            const state = item.after;
            if (state?.conversation_id !== chat.id || state.active_branch_id !== s.active_branch_id ||
                state.active_turn_id !== item.turnId || state.state_version !== s.state_version + i + 1 ||
                item.turnId !== (i ? `${stream.id}:${i}` : stream.id)) throw new Error("incomplete");
        }
        let before = answer.before;
        const results = rows.map((item, i) => {
            const after = remember(chat, item.after);
            const row = {...answer, ...item, before, after, incomplete:false, messageId:uid()};
            if (i) {
                delete row.reasoning;
                delete row.activity;
            }
            before = after;
            return row;
        });
        if (stream.previous && results.length === 1) {
            const versions = stream.previous.variants || [stream.previous];
            results[0].variants = [...versions, {...results[0]}];
            results[0].variant = versions.length;
        }
        const index = chat.turns.indexOf(answer);
        // One aggregate for the cast, attached only to the last speaker.
        for (const row of results.slice(0, -1)) delete row.metrics;
        chat.turns.splice(index, 1, ...results);
        chat.roleplay = part.roleplay;
    }
    async function saved(chat) {
        if (chat.dirty || chat.saving) await archive.flush(chat);
        if (!live(chat) || chat.error || chat.dirty) throw new Error("chat_changed");
    }
    function closeEditors() {
        edit.close();
        journal.close();
        fields.replaceChildren();
        editing = null;
    }
    function cancelTask() {
        if (pendingTask) {
            cancelling.set(owner, pendingTask);
            request("/cancel", pendingTask).catch(() => {});
            pendingTask = null;
        }
    }
    function stop() {
        autoplay = null;
        cancelTask();
        play.textContent = t("Autoplay");
    }
    function display(chat) {
        if (owner !== chat) {
            stop();
            paused = null;
            closeEditors();
            owner = chat;
        }
        storyInput.sync(chat);
        sceneBackground(chat);
        const s = chat.roleplay, choices = $("#rpChoices");
        choices.replaceChildren();
        choices.hidden = true;
        if (!s) {
            $("#rpPresence").hidden = true;
            return;
        }
        renderPresence(chat);
        if (paused && (paused.session !== s || streams.has(chat))) paused = null;
        play.textContent = t(autoplay ? "Pause" : paused ? "Resume autoplay" : "Autoplay");
        $("#rpStop").hidden = !autoplay && !paused;
        $("#rpStep").hidden = !!autoplay;
        for (const button of [
            setup, $("#rpLibraryOpen"), branches, book, $("#rpIllustrateQuick"), $("#rpPackQuick"),
            $("#rpMemory"), $("#rpAgenda"), $("#rpOutline"), $("#rpStep"), $("#rpChatTools"), $("#rpCurrentLocation")
        ]) button.disabled = streams.has(chat) || !!autoplay || !!pendingTask || cancelling.has(chat);
        branches.title = `${chat.routeName || t("Main route")} · ${1 + (chat.branches?.length || 0)}`;
        book.title = `${t("World book")} · ${s.world_book.entries.length}`;
        const present = cards(s).filter(c => s.story_state.scene.present_character_ids.includes(c.id));
        next.replaceChildren(...present.map(c => new Option(c.name, c.id)),
            new Option(t("Director picks"), ":auto"), new Option(t("Group exchange"), ":multi"));
        const mode = s.autoplay_config?.speaker_mode || "current";
        next.value = mode === "current" ? s.character.id : ":" + mode;
        next.hidden = present.length < 2;
        next.disabled = streams.has(chat) || !!autoplay || !!pendingTask;
        play.disabled = autoplay ? !!autoplay.pausing : streams.has(chat) || !!pendingTask || cancelling.has(chat);
        if (!chat.turns.some(r => r.role === "user") && chat.suggestions?.length) {
            choices.hidden = false;
            for (const line of chat.suggestions) choices.append(button(line, () => {
                input.value = line; input.oninput(); input.focus();
            }));
        }
    }
    next.onchange = async () => {
        const chat = current;
        if (!live(chat) || autoplay) return;
        const s = structuredClone(chat.roleplay);
        if (next.value.startsWith(":")) s.autoplay_config.speaker_mode = next.value.slice(1);
        else {
            s.autoplay_config.speaker_mode = "current";
            s.active_character_id = next.value;
            s.character = s.characters[next.value];
        }
        chat.roleplay = s;
        roleplay.show(chat);
        await archive.save(chat);
    };
    async function change(chat, action) {
        if (changing || !live(chat) || autoplay || pendingTask) return;
        changing = true;
        const start = chat.roleplay;
        try {
            await saved(chat);
            const patch = await action(start);
            if (!patch || !live(chat) || chat.roleplay !== start) return;
            if (patch.turns) patch.turns.push(...chat.turns.filter(row => row.job || row.jobInput));
            Object.assign(chat, patch);
            closeEditors();
            show(chat);
            await archive.save(chat);
            return !chat.error && live(chat);
        } catch (err) { fail(chat, err); }
        finally { changing = false; }
    }
    function checkpoint(chat) {
        const s = chat.roleplay;
        return {id:s.active_branch_id, ref:remember(chat, s), name:chat.routeName || t("Main route"),
            parent:chat.parentRoute || "", turns:structuredClone(plain(chat))};
    }
    async function recall(chat, ref) {
        if (chat.states?.[ref]) return structuredClone(chat.states[ref]);
        return (await archive.call({action:"story_state", ...auth(chat), ref})).roleplay;
    }
    function rebind(state, branch, from) {
        state.active_branch_id = branch;
        for (const key of ["autoplay_config","visual_config","director_config"]) state[key] = from[key];
        for (const item of [...state.chapters.items, ...state.memory_store.items]) if (item.branch_id) item.branch_id = branch;
        for (const item of [state.memory_store.maintenance_undo, state.story_state.agenda?.undo]) {
            if (item) { item.session_id = state.id; item.branch_id = branch; }
        }
        return state;
    }
    const mismatch = t("No snapshot for this point. The current notes were kept and may differ from the dialogue.");
    async function reroll(chat, row) {
        const rows = plain(chat), last = rows.at(-2);
        if (row !== rows.at(-1) || last?.role !== "user" || !row.before || chat.draft) return;
        const ready = await change(chat, async s => {
            const state = rebind(await recall(chat, row.before), uid(), s);
            state.autoplay_config = {...state.autoplay_config, speaker_mode:"current"};
            if (state.characters[row.speaker]) {
                state.active_character_id = row.speaker;
                state.character = state.characters[row.speaker];
            }
            return {turns:rows.slice(0,-2), branches:[...(chat.branches || []), checkpoint(chat)],
                parentRoute:s.active_branch_id, routeName:`${t("Reply")} ${(row.variants?.length || 1)+1}`,
                roleplay:state, draft:last.text, notice:""};
        });
        if (ready && input.value === last.text) await sendMessage(0, row);
    }
    function editLine(chat, row) {
        if (!open(chat, "Edit line", "Save as new route", () => change(chat, s => {
            const turns = plain(chat), index = turns.indexOf(row);
            if (index < 0 || !value.value.trim() || value.value === row.text) return;
            const edited = {...row, text:value.value, story_pending:true};
            for (const key of ["after", "observations", "variants", "variant", "reasoning", "activity"]) delete edited[key];
            turns[index] = edited;
            return {turns, branches:[...(chat.branches || []), checkpoint(chat)], parentRoute:s.active_branch_id,
                routeName:t("Edited dialogue"), roleplay:rebind(structuredClone(s),uid(),s),
                notice:t("Dialogue edited. Review story notes before continuing.")};
        }))) return;
        const value = field(fields, "Dialogue", row.text, 6, 1000000);
        fields.append(node("p", t("Editing keeps the original route and does not rewrite story notes.")));
    }
    function cut(chat, row, op, variant) {
        return change(chat, async s => {
            const rows = plain(chat), index = rows.indexOf(row);
            if (index < 0) return;
            const after = op === "fork" || op === "variant";
            const ref = (variant || row)[after ? "after" : "before"];
            if (op === "fork" && !ref) return;
            let state;
            try { if (ref) state = await recall(chat, ref); }
            catch (error) { if (error.message !== "invalid_request") throw error; }
            if (op === "fork" && !state) throw new Error("invalid_archive");
            const branches = [...(chat.branches || []), checkpoint(chat)];
            let turns = rows.slice(0, index + Number(after));
            if (op === "delete") turns = rows.filter(item => item !== row);
            if (op === "variant") turns[index] = {...variant, variants:row.variants, variant:row.variants.indexOf(variant)};
            const patch = {branches, turns, parentRoute:s.active_branch_id,
                roleplay:rebind(state || structuredClone(s), uid(), s),
                routeName:`${t("Route")} ${branches.length + 1} · ${t("Turn")} ${state?.state_version ?? s.state_version}`,
                notice:state ? "" : mismatch};
            if (op === "rewind" && row.role === "user" && !chat.draft) patch.draft = row.text;
            if (op === "delete" && index < rows.length - 1) {
                patch.roleplay = rebind(structuredClone(s), patch.roleplay.active_branch_id, s);
                patch.notice = t("Dialogue edited. Later notes may still refer to the removed line.");
            }
            return patch;
        });
    }
    function actions(chat, row, parent) {
        if (row.before && row.after) {
            const detail = node("details", "", "story-state-changes");
            const title = node("summary", t("State changes"));
            detail.append(title);
            detail.ontoggle = async () => {
                if (!detail.open || detail.childElementCount > 1) return;
                detail.append(node("small", t("Working")));
                try {
                    const [before, after] = await Promise.all([recall(chat, row.before), recall(chat, row.after)]);
                    if (!detail.isConnected || current !== chat) return;
                    const changes = stateChanges(row, before, after);
                    title.textContent = `${t("State changes")} · ${changes.length}`;
                    detail.replaceChildren(title, ...changes.map(item => node("div", item)),
                        button("Correct current state", () => settings(chat, "person", row.speaker)));
                } catch (error) {
                    if (detail.isConnected && current === chat) {
                        detail.replaceChildren(title);
                        fail(chat, error);
                    }
                }
            };
            parent.append(detail);
        }
        if (!chat.ticket && row.scene_prompt) {
            const proposal = button("Illustrate scene", () => picture(chat, row.scene_prompt, row.turnId, row.after).catch(err => fail(chat, err)),
                "rpSceneProposal");
            proposal.className = "story-scene-proposal";
            proposal.title = t("Review the proposed scene image before creating it.");
            parent.append(proposal);
        }
        if (row.location_suggestion && row.location_suggestion !== sceneLocation(chat)) {
            const proposal = node("div", "", "story-tools");
            proposal.append(node("span", `${t("Suggested location")}: ${row.location_suggestion}`),
                button("Review location suggestion", () => editLocation(chat, row)),
                button("Ignore location suggestion", async () => {
                    if (!live(chat) || autoplay || changing || !plain(chat).includes(row)) return;
                    clearLocationSuggestion(row);
                    proposal.remove();
                    await archive.save(chat);
                }));
            parent.append(proposal);
        }
        const menu = node("details", "", "story-actions"), summary = node("summary","•••");
        summary.ariaLabel = t("Story actions");
        menu.append(summary);
        menu.ontoggle = () => {
            if (!menu.open) return;
            menu.replaceChildren(summary);
            if (!live(chat) || autoplay) return menu.append(node("small", t("Wait for the current reply.")));
            if (row.after) menu.append(button("Continue from here", () => cut(chat, row, "fork")));
            if (row.role === "assistant" && row.before && plain(chat).at(-1) === row &&
                plain(chat).at(-2)?.role === "user" && !chat.draft)
                menu.append(button("New reply", () => reroll(chat, row)));
            menu.append(button("Edit line", () => editLine(chat, row)));
            menu.append(button("Rewind to before", () => cut(chat, row, "rewind")),
                button("Delete line", () => cut(chat, row, "delete")));
            for (const [i, variant] of (row.variants || []).entries()) {
                const item = button(`${t("Reply")} ${i+1}`, () => cut(chat, row, "variant", variant));
                item.disabled = i === row.variant;
                menu.append(item);
            }
        };
        parent.append(menu);
    }
    function open(chat, name, label, action) {
        if (!live(chat) || autoplay || pendingTask) return false;
        editing = chat;
        fields.replaceChildren();
        warning.textContent = "";
        $("#rpEditTitle").textContent = t(name);
        apply.textContent = t(label);
        apply.hidden = !action;
        apply.disabled = false;
        apply.onclick = async () => {
            apply.disabled = true;
            try { await action(); }
            catch (error) { fail(chat, error); }
            finally { apply.disabled = false; }
        };
        edit.showModal();
        fields.scrollTop = 0;
        return true;
    }
    edit.onclose = () => {
        if (!edit.open) {
            if (pendingTask && !autoplay) stop();
            fields.replaceChildren();
            editing = null;
        }
    };
    function tree(chat) {
        if (!open(chat, "Story branches", "Rename route", () => change(chat, () => ({routeName:name.value.trim()})))) return;
        const name = field(fields, "Current route", chat.routeName || t("Main route"), 0, 200);
        const fork = node("div", "", "rp-fork");
        const branch = field(fork, "New branch name", "", 0, 200);
        branch.placeholder = `${t("Route")} ${(chat.branches?.length || 0) + 2}`;
        fork.append(button("Branch from here", () => change(chat, s => {
            const original = checkpoint(chat);
            original.name = name.value.trim() || original.name;
            return {branches:[...(chat.branches || []), original], parentRoute:s.active_branch_id,
                routeName:branch.value.trim() || branch.placeholder,
                roleplay:rebind(structuredClone(s), uid(), s), notice:""};
        }), "rpFork"));
        fields.append(fork);
        fields.append(node("p", t("Rewinding or deleting keeps a copy of the original route here.")));
        const titles = new Map((chat.branches || []).map(row => [row.id, row.name]));
        titles.set(chat.roleplay.active_branch_id, name.value);
        for (const route of chat.branches || []) {
            const line = node("div", "", "story-tools");
            const restore = button(`${route.name} · ${route.turns.length}`, () => change(chat, async s => ({
                branches:[...chat.branches.filter(b => b !== route), checkpoint(chat)],
                roleplay:await recall(chat, route.ref), turns:[...route.turns],
                routeName:route.name, parentRoute:route.parent, notice:""
            })));
            restore.className = "rp-restore";
            line.append(restore, button("Remove", () => {
                if (confirm(`${t("Delete this saved route?")}\n${route.name}`)) change(chat, () => ({
                    branches:chat.branches.filter(b => b !== route).map(b => b.parent === route.id ? {...b, parent:route.parent} : b),
                    parentRoute:chat.parentRoute === route.id ? route.parent : chat.parentRoute
                }));
            }));
            const parent = titles.get(route.parent);
            if (parent) line.append(node("small", `${t("Branched from")} ${parent}`));
            fields.append(line);
        }
        const all = plain(chat);
        const history = node("div", "", "story-log");
        function page(end) {
            const from = Math.max(0, end-40);
            history.replaceChildren();
            if (from) history.append(button("Earlier", () => page(from)));
            for (const item of all.slice(from, end)) {
                const row = node("section");
                row.append(node("strong", item.speakerName || (item.role === "user" ? chat.roleplay.persona.name : chat.roleplay.character.name)),
                           node("p", item.text));
                actions(chat, item, row);
                history.append(row);
            }
            if (end < all.length) history.append(button("Later", () => page(Math.min(all.length, end+40))));
        }
        page(all.length);
        fields.append(history);
    }
    $("#rpCurrentLocation").onclick = () => editLocation(current);
    function editLocation(chat, suggestionRow) {
        const suggestion = suggestionRow?.location_suggestion;
        if (!open(chat, suggestion ? "Review location suggestion" : "Change location", "Save location", async () => {
            const name = location.value.trim();
            if (!location.reportValidity()) return;
            const state = structuredClone(chat.roleplay);
            state.story_state.scene.location = name;
            await saveSettings(chat, state, suggestionRow);
        })) return;
        const location = field(fields, "Location to use", suggestion || sceneLocation(chat), 0, 500);
        location.id = "rpLocationName";
        location.onkeydown = event => {
            if (event.key === "Enter" && !event.isComposing) {
                event.preventDefault();
                apply.click();
            }
        };
        if (!chat.ticket) locationLibrary(chat, location);
        location.focus();
        location.select();
    }
    function locationLibrary(chat, location) {
        const layout = node("div", "", "rp-location-library");
        const tree = node("div", "", "rp-location-tree");
        const editor = node("div", "", "rp-location-editor");
        layout.append(tree, editor);
        fields.append(layout);
        const collapsed = new Map();
        let selected = "";
        function drawTree() {
            for (const branch of tree.querySelectorAll("details")) collapsed.set(branch.dataset.group, !branch.open);
            tree.replaceChildren(node("strong", t("Scene library")));
            const groups = new Map();
            const slots = chat.scene_library?.slots || {};
            for (const name of new Set([...Object.keys(slots), sceneLocation(chat)].filter(Boolean))) {
                const slot = sceneSlot(chat, name), group = slot.group || "";
                if (!groups.has(group)) groups.set(group, []);
                groups.get(group).push([name, slot]);
            }
            if (!groups.size) tree.append(node("p", t("No saved scenes yet.")));
            for (const [group, entries] of groups) {
                const branch = fold(tree, group || t("Ungrouped scenes"),
                    !collapsed.get(group) || entries.some(([name]) => name === selected));
                branch.dataset.group = group;
                for (const [name, slot] of entries) {
                    const item = button("", () => {
                        location.value = name;
                        inspect(name);
                        tree.querySelector('[aria-pressed="true"]')?.focus();
                    });
                    item.className = "rp-location-item";
                    item.setAttribute("aria-pressed", String(name === selected));
                    const source = imageSource(slot.images[slot.background || slot.default]?.image || Object.values(slot.images)[0]?.image);
                    const thumb = source ? Object.assign(new Image(), {src:source, alt:"", loading:"lazy"})
                        : node("span", "", "rp-location-placeholder");
                    const title = node("span", name);
                    if (name === sceneLocation(chat)) title.append(node("small", t("Current location")));
                    item.append(thumb, title);
                    branch.append(item);
                }
            }
        }
        function inspect(name) {
            selected = name;
            drawTree();
            editor.replaceChildren();
            if (!name) {
                editor.append(node("p", t("Enter a location name to manage its scene.")));
                return;
            }
            const slot = sceneSlot(chat, name);
            editor.append(node("strong", name));
            const group = field(editor, "Scene group", slot.group, 0, 120);
            const groups = node("datalist");
            groups.id = "rpSceneGroups";
            groups.append(...[...new Set(Object.values(chat.scene_library?.slots || {}).map(slot => slot.group).filter(Boolean))]
                .map(group => new Option(group, group)));
            group.setAttribute("list", groups.id);
            group.placeholder = t("For example: Home or Outdoors");
            const actions = node("div", "", "story-tools");
            const saveGroup = button("Save scene group", async event => {
                const button = event.currentTarget;
                button.disabled = true;
                try {
                    await saveSceneSlot(chat, name, {...sceneSlot(chat, name), group:group.value.trim()});
                    if (button.isConnected) inspect(name);
                } catch (error) { fail(chat, error); }
                finally { button.disabled = false; }
            });
            const removeScene = button("Remove saved scene", async event => {
                if (!confirm(t("Remove this saved scene and its reference images? The current story location will not change."))) return;
                const button = event.currentTarget;
                button.disabled = true;
                try {
                    await saveSceneSlot(chat, name, null);
                    if (button.isConnected) inspect(name);
                } catch (error) { fail(chat, error); }
                finally { button.disabled = false; }
            });
            const syncActions = () => {
                const exists = Object.hasOwn(chat.scene_library?.slots || {}, name);
                saveGroup.textContent = t(exists ? "Save scene group" : "Add scene to library");
                removeScene.hidden = !exists;
            };
            syncActions();
            actions.append(saveGroup, removeScene);
            editor.append(groups, actions);
            const media = node("div");
            editor.append(media);
            sceneEditor(chat, name, chat.roleplay.active_turn_id, media, () => {
                if (!media.isConnected) return;
                drawTree();
                syncActions();
            });
        }
        location.oninput = () => {
            editor.replaceChildren(button("Manage this scene", () => inspect(location.value.trim())));
            selected = "";
            drawTree();
        };
        inspect(location.value.trim());
    }
    function clearLocationSuggestion(row) {
        delete row.location_suggestion;
        const variant = row.variants?.[row.variant];
        if (variant) delete variant.location_suggestion;
    }
    function saveSettings(chat, s, suggestionRow) {
        return change(chat, async () => {
            const result = await archive.call({action:"edit_story", ...auth(chat), roleplay:s});
            if (!edit.open || editing !== chat) return;
            if (suggestionRow) clearLocationSuggestion(suggestionRow);
            return {roleplay:result.roleplay, notice:""};
        });
    }
    function runtimeFields(parent, runtime) {
        const description = field(parent, "Current state", runtime.state_text, 2);
        const original = (runtime.state_fields || []).map(r => `${r.label} = ${r.value}`).join("\n");
        const rows = field(parent, "Attributes · one name = value per line",
            original, 2, 24000);
        rows.placeholder = t("Trust = 70/100");
        return () => {
            if (rows.value === original) return {...runtime, state_text:description.value};
            const state_fields = rows.value.split("\n").filter(line => line.trim()).map(line => {
                const i = line.indexOf("="), label = line.slice(0, i).trim(), value = line.slice(i+1).trim();
                if (i < 1 || !label || label.length > 120 || value.length > 500) throw new Error("invalid_attribute");
                return {...runtime.state_fields?.find(r => r.label === label), label, value};
            });
            if (state_fields.length > 40 || new Set(state_fields.map(r => r.label)).size !== state_fields.length)
                throw new Error("invalid_attribute");
            return {...runtime, state_text:description.value, state_fields};
        };
    }
    errors.invalid_attribute = t("Use one unique name = value per line, up to 40 attributes.");
    errors.book_full = t("A story can contain up to 400 world book entries.");
    errors.invalid_priority = t("Enter a priority between -100 and 100.");
    errors.invalid_keywords = t("Enter keywords or choose Always active.");
    function visibilityEditor(row, item, key, roster) {
        const permission = fold(row, t("Who knows this?"));
        const everyone = check(permission, "Everyone", !item[key]?.length &&
            !["restricted","private"].includes(item.visibility));
        const list = node("div"), selected = new Set(item[key] || []);
        permission.append(list);
        let changed = false;
        // Characters can be added or renamed in the same, still unsaved form.
        permission.ontoggle = () => {
            if (!permission.open) return;
            list.replaceChildren();
            for (const actor of roster()) {
                const input = check(list, actor.name, selected.has(actor.id));
                input.disabled = everyone.checked;
                input.onchange = () => {
                    changed = true;
                    if (input.checked) selected.add(actor.id);
                    else selected.delete(actor.id);
                };
            }
        };
        everyone.onchange = () => {
            changed = true;
            for (const el of list.querySelectorAll("input")) el.disabled = everyone.checked;
        };
        return () => changed ? {
            visibility:everyone.checked ? "public" : "restricted",
            [key]:everyone.checked ? [] : roster().map(c => c.id).filter(id => selected.has(id))
        } : {};
    }
    function worldEditor(chat, s, commits, roster) {
        const world = s.world_book;
        const box = fold(fields, t("World book"));
        box.id = "rpWorldSettings";
        const count = () => box.firstChild.textContent = `${t("World book")} · ${world.entries.length}`;
        count();
        box.ontoggle = () => {
            if (!box.open || box.childElementCount > 1) return;
            const enabled = check(box, "Use world book", world.enabled !== false);
            const bar = node("div", "", "prompt-tools"), search = node("input"), upload = node("input");
            search.type = "search";
            search.placeholder = search.ariaLabel = t("Search titles, keywords or text");
            Object.assign(upload, {type:"file", accept:".json,application/json", hidden:true});
            const entries = node("div"), empty = node("p");
            entries.id = "rpWorldEntries";
            const update = () => {
                const query = search.value.trim().toLowerCase();
                let visible = 0;
                for (const row of entries.children) {
                    row.hidden = !!query && !row.matchesQuery(query);
                    if (!row.hidden) visible++;
                }
                box.firstChild.textContent = `${t("World book")} · ${entries.childElementCount}`;
                empty.hidden = !!visible;
                empty.textContent = t(query ? "No matching entries." : "Add or import lore to use in this story.");
            };
            function add(item, fresh = false) {
                const title = roleplay.loreTitle(item);
                const row = fold(entries, title, fresh);
                row.read = () => item;
                row.matchesQuery = query => [title, item.content, ...(item.keys || [])].join("\n").toLowerCase().includes(query);
                // A large imported book can have hundreds of long entries. Mount only opened editors.
                const mount = () => {
                    if (!row.open || row.childElementCount > 1) return;
                    const original = title === item.title ? item.title : "";
                    const heading = field(row, "Title", original, 0, 240);
                    heading.placeholder = title;
                    const value = field(row, "World book entry", item.content, 4, 240000);
                    const words = field(row, "Keywords", (item.keys || []).join(", "), 0, 24000);
                    const flags = node("div", "", "rp-flags");
                    row.append(flags);
                    const use = check(flags, "Enabled", item.enabled !== false);
                    const always = check(flags, "Always active", item.mode === "always");
                    const locked = check(flags, "Protect from automatic edits", !!item.locked);
                    words.placeholder = t("Separate keywords with commas.");
                    words.oninput = () => { if (words.value.trim()) always.checked = false; };
                    const priority = field(row, "Priority", String(item.priority ?? 0));
                    Object.assign(priority, {type:"number", min:-100, max:100, required:true});
                    const access = visibilityEditor(row, item, "visible_to", roster);
                    const summarize = () => {
                        const text = heading.value.trim() || words.value.trim().slice(0,58) || value.value.trim().slice(0,58) || t("New entry");
                        row.firstChild.textContent = use.checked ? text : `${t("Disabled")} · ${text}`;
                    };
                    heading.oninput = value.oninput = use.onchange = summarize;
                    words.addEventListener("input", summarize);
                    row.append(button("Remove", () => { row.remove(); update(); }));
                    row.matchesQuery = query => [heading, value, words].some(el => el.value.toLowerCase().includes(query));
                    row.read = () => {
                        const keys = words.value === (item.keys || []).join(", ") ? item.keys || [] :
                            words.value.split(/[,，]/).map(x => x.trim()).filter(Boolean);
                        const invalid = !value.value.trim() && (fresh || item.content) ? "invalid_entry" :
                            !priority.checkValidity() ? "invalid_priority" : !always.checked && !keys.length &&
                            (fresh || item.keys?.length || item.mode === "always") ? "invalid_keywords" : "";
                        if (invalid) {
                            search.value = "";
                            update();
                            box.open = row.open = true;
                            (invalid === "invalid_entry" ? value : invalid === "invalid_priority" ? priority : words).focus();
                            throw new Error(invalid);
                        }
                        return {...item, ...access(), title:heading.value === original ? item.title : heading.value.trim(),
                            content:value.value.trim(), keys,
                            mode:always.checked ? "always" : "keyword", priority:Number(priority.value),
                            locked:locked.checked, enabled:use.checked};
                    };
                    if (fresh) heading.focus();
                };
                if (item.enabled === false) row.firstChild.textContent = `${t("Disabled")} · ${title}`;
                row.ontoggle = mount;
                if (fresh) mount();
            }
            const create = button("Add entry", () => {
                if (entries.childElementCount >= 400) return fail(chat, new Error("book_full"));
                search.value = "";
                add({id:uid(), mode:"always", source:"manual"}, true);
                update();
            }, "rpWorldAdd");
            const load = button("Import world book", () => upload.click());
            upload.id = "rpWorldFile";
            upload.onchange = async () => {
                const file = upload.files[0];
                upload.value = "";
                if (!file) return;
                load.disabled = apply.disabled = true;
                try {
                    const result = await roleplay.readFile(file, true);
                    if (editing !== chat || !box.isConnected || !edit.open) return;
                    const incoming = result.world_book.entries;
                    if (entries.childElementCount + incoming.length > 400) return fail(chat, new Error("book_full"));
                    search.value = "";
                    for (const item of incoming) add({...item, id:uid()});
                    update();
                    warning.textContent = t(result.warnings?.length ? "Imported. Some advanced Tavern options may not apply." :
                        "Imported for review. Apply to use these entries in this story.");
                } catch {
                    if (box.isConnected) fail(chat, new Error("invalid_book"));
                } finally { if (box.isConnected) load.disabled = apply.disabled = false; }
            };
            bar.append(search, create, load, upload);
            box.append(bar, empty, entries);
            search.oninput = update;
            world.entries.forEach(item => add(item));
            update();
            commits.push(() => {
                world.entries = Array.from(entries.children, row => row.read());
                world.enabled = enabled.checked;
            });
        };
        return box;
    }
    function settings(chat, focus = "cast", personId) {
        const s = structuredClone(chat.roleplay), state = s.story_state, scene = state.scene;
        const people = [], commits = [];
        function commitSettings() {
            const list = people.filter(p => p.box.isConnected);
            const present = list.filter(p => p.present.checked);
            if (!present.length || list.length > 20) throw new Error("no_speaker");
            const cast = list.map(p => p.read());
            const runtimes = Object.fromEntries(list.map(p => [p.id, p.runtime()]));
            const avatar = playerState();
            if (!interval.reportValidity()) return;
            for (const commit of commits) commit();
            s.characters = Object.fromEntries(cast.map(card => [card.id, card]));
            state.characters = runtimes;
            scene.present_character_ids = present.map(p => p.id);
            if (!scene.present_character_ids.includes(s.active_character_id)) s.active_character_id = present[0].id;
            s.character = s.characters[s.active_character_id];
            for (const [key, el] of controls) scene[key] = el.value;
            s.persona.name = name.value.trim() || s.persona.name;
            s.persona.identity = identity.value;
            for (const [key, el] of persona) s.persona[key] = el.value;
            state.player_state = {...avatar, status:here.checked ? "present" : "absent"};
            s.director_config.allow_time_advance = advance.checked;
            s.director_config.summary_every_turns = Number(interval.value);
            for (const p of list) {
                for (const entry of p.imports) {
                    if (!s.world_book.entries.some(row => row.id === entry.id)) s.world_book.entries.push(entry);
                }
            }
            return saveSettings(chat, s);
        }
        if (!open(chat, "Story settings", "Apply to story", commitSettings)) return;
        const setting = fold(fields, t("Scene"), focus === "cast");
        setting.id = "rpSceneSettings";
        const compact = node("div", "", "rp-scene-grid");
        setting.append(compact);
        const controls = Object.entries({location:"Location", time:"Time", weather:"Weather", current_event:"Current event",
            scene_goal:"Scene goal"}).map(([key, label]) => [key, field(compact, label, scene[key], key.startsWith("current") ? 2 : 0,
                key === "location" ? 500 : ["weather","time"].includes(key) ? 200 : 1000)]);
        const director = fold(setting, t("Director settings"));
        const advance = check(director, "Allow time to advance", s.director_config.allow_time_advance);
        const interval = field(director, "Summarize every N turns", s.director_config.summary_every_turns);
        Object.assign(interval, {type:"number", min:1, max:20, required:true});
        const player = fold(fields, s.persona.name + " · " + t("Your role"));
        const name = field(player, "Your name", s.persona.name, 0, 200);
        const identity = field(player, "Your role", s.persona.identity, 2);
        portraitField(player, s.persona);
        const persona = Object.entries({appearance:"Appearance", personality:"Personality", relationship_seed:"Initial relationship"})
            .map(([key,label]) => [key, field(player, label, s.persona[key], 2)]);
        const playerState = runtimeFields(player, state.player_state);
        const here = check(player, "Player present", state.player_state.status !== "absent");
        const actors = node("div"), actions = node("div", "", "prompt-tools");
        actors.id = "rpPeople";
        actions.id = "rpLibrarySettings";
        function add(card, fresh = false) {
            const box = fold(actors, card.name || t("New character"), fresh || (focus === "cast" && s.active_character_id === card.id));
            const present = check(box, "In this scene", fresh || scene.present_character_ids.includes(card.id));
            const read = characterFields(box, card);
            const runtime = runtimeFields(box, state.characters[card.id] || {state_fields:card.initial_state_fields});
            if (!chat.ticket) box.append(button("Generate state image", async event => {
                const trigger = event.currentTarget;
                trigger.disabled = true;
                try {
                    const prompt = stateImagePrompt(read(), runtime(), stage.__lang);
                    if (await commitSettings() && !startRoleplayGeneration(chat, "state_image", card.id, prompt)) {
                        notice(chat, t("Connect Studio or ComfyD before creating a state image."));
                    }
                } catch (error) { fail(chat, error); }
                finally { if (trigger.isConnected) trigger.disabled = false; }
            }));
            box.append(button("Remove from cast", () => box.remove()));
            const imports = fresh ? (card.world_book?.entries || []).map(entry => ({...entry, id:uid()})) : [];
            const label = box.querySelector("input:not([type=checkbox])");
            label.oninput = () => box.firstChild.textContent = label.value.trim() || t("New character");
            people.push({id:card.id, box, present, read, runtime, imports, label});
        }
        cards(s).forEach(c => add(c));
        fields.append(actors, actions);
        actions.append(button("Add character", () => {
            add({id:uid()}, true);
            actors.lastChild.querySelector("input:not([type=checkbox])").focus();
        }));
        if (!chat.ticket) archive.call({action:"characters"}).then(result => {
            if (editing !== chat || !actors.isConnected || !result.characters.length) return;
            const select = node("select");
            select.id = "rpCastLibrary";
            select.ariaLabel = t("Local characters");
            select.append(new Option(t("Add from local characters"), ""),
                ...result.characters.map(c => new Option(c.name, c.id)));
            select.onchange = async () => {
                if (!select.value) return;
                try {
                    const {character:card} = await archive.call({action:"character", id:select.value});
                    if (!actors.isConnected || editing !== chat) return;
                    if (people.some(p => p.id === card.id)) card.id = uid();
                    add(card, true);
                } catch (e) { fail(chat, e); }
                select.value = "";
            };
            actions.append(select);
        }).catch(err => fail(chat, err));
        const roster = () => [...people.filter(p => p.box.isConnected)
            .map(p => ({id:p.id, name:p.label.value.trim() || t("New character")})),
            {id:s.persona.id, name:name.value.trim() || s.persona.name}];
        const world = worldEditor(chat, s, commits, roster);
        resources(s, commits, roster);
        const plan = fold(fields, t("Story outline"));
        plan.id = "rpPlanSettings";
        plan.ontoggle = () => {
            if (plan.open && plan.childElementCount === 1) outline(chat, s, commits, plan);
        };
        const target = focus === "person" ? (personId === s.persona.id ? player : people.find(p => p.id === personId)?.box)
            : focus === "world" ? world
            : focus === "memory" ? $("#rpMemories")
            : focus === "agenda" ? $("#rpAgendaSettings")
            : focus === "outline" ? plan : null;
        if (target) {
            target.open = true;
            requestAnimationFrame(() => {
                if (target.isConnected) target.scrollIntoView({block:"start"});
            });
        }
    }
    function openLibrary(chat) {
        if (!chat?.roleplay || editing || !live(chat)) return;
        const original = chat.roleplay;
        let selected, revision = 0;
        async function add(card) {
            if (!card || !live(chat) || chat.roleplay !== original || !preview.isConnected || !edit.open) return;
            const s = structuredClone(original);
            if (cards(s).length >= 20) {
                warning.textContent = t("A story can have up to 20 characters.");
                return;
            }
            const id = Object.hasOwn(s.characters, card.id) || s.persona.id === card.id ? uid() : card.id;
            s.characters[id] = {...card, id};
            s.story_state.scene.present_character_ids.push(id);
            for (const entry of card.world_book?.entries || []) {
                s.world_book.entries.push({...entry, id:uid(),
                    visible_to:(entry.visible_to || []).map(key => key === card.id ? id : key)});
            }
            if (await saveSettings(chat, s)) notice(chat, `${card.name} · ${t("Added to this scene.")}`);
        }
        if (!open(chat, "Character library", "Add to current story", () => add(selected))) return;
        apply.disabled = true;
        const tools = node("div", "", "prompt-tools"), preview = node("div", "", "rp-library-preview");
        fields.append(tools, preview);
        const studio = button("Studio characters", () => studioStories.chooseForStory(chat, add), "rpCastStudio");
        if (chat.ticket) {
            tools.append(studio);
            apply.hidden = true;
            studio.click();
            return;
        }
        const select = node("select"), file = Object.assign(node("input"), {
            type:"file", accept:".json,.png,application/json,image/png", hidden:true, id:"rpCastFile"
        });
        select.id = "rpCastLibrary";
        select.ariaLabel = t("Local characters");
        select.disabled = true;
        select.add(new Option(t("Loading characters…"), ""));
        tools.append(select, button("Import card", () => file.click()), file, studio);
        async function choose(load) {
            const seq = ++revision;
            selected = null;
            apply.disabled = true;
            preview.replaceChildren();
            warning.textContent = "";
            if (!load) return;
            try {
                const {character:card} = await load();
                if (seq !== revision || !preview.isConnected || !edit.open) return;
                selected = card;
                const source = avatarSource(card);
                if (source) preview.append(Object.assign(new Image(), {src:source, alt:t("Character portrait")}));
                preview.append(node("h3", card.name), node("p", card.identity || card.personality || ""),
                    node("small", `${t("World book")} · ${card.world_book?.entries?.length || 0}`));
                apply.disabled = false;
            } catch (err) {
                if (seq === revision && preview.isConnected) fail(chat, err);
            }
        }
        select.onchange = () => choose(select.value && (() => archive.call({action:"character", id:select.value})));
        file.onchange = () => {
            const card = file.files[0];
            file.value = "";
            if (card) { select.value = ""; choose(() => roleplay.readFile(card, false)); }
        };
        archive.call({action:"characters"}).then(({characters}) => {
            if (!preview.isConnected) return;
            for (const card of characters) select.add(new Option(card.name, card.id));
            select.options[0].text = t(characters.length ? "Add from local characters" : "No roleplay cards in this library.");
            select.disabled = !characters.length;
            if (!revision && edit.open) select.focus();
        }).catch(err => {
            if (!preview.isConnected) return;
            select.options[0].text = t("Could not load local characters. You can still create one.");
            fail(chat, err);
        });
    }
    function agendaFields(row, item, s, roster, fresh) {
        const kind = choice(row, "Obligation type", {task:"Task", promise:"Promise", foreshadowing:"Foreshadowing"}, item.kind || "task");
        const status = choice(row, "Status", {pending:"pending", active:"active", completed:"completed", cancelled:"Cancelled"}, item.status || "pending");
        const condition = field(row, "Complete when", item.condition, 2, 500);
        const note = field(row, "Progress note", item.note, 2, 700);
        const present = [...s.story_state.scene.present_character_ids];
        if (s.story_state.player_state.status !== "absent") present.push(s.persona.id);
        function group(title, selected) {
            const box = fold(row, t(title), fresh);
            const choices = roster().map(person => [person.id, check(box, person.name, selected.includes(person.id))]);
            return () => choices.filter(([, el]) => el.checked).map(([id]) => id);
        }
        const participants = group("Participants", item.participant_ids || [s.active_character_id]);
        const known = group("Who knows this?", item.known_by || present);
        if (item.source?.evidence) row.append(node("blockquote", item.source.evidence));
        if (item.progress?.length) {
            const log = fold(row, t("Progress"));
            for (const event of item.progress) log.append(node("p", [t(event.status), event.note, event.evidence].filter(Boolean).join(" · ")));
        }
        return out => {
            const known_by = known(), participant_ids = participants();
            const changed = fresh || item.title !== out.title || kind.value !== item.kind || status.value !== item.status ||
                condition.value !== item.condition || note.value !== item.note ||
                JSON.stringify(known_by) !== JSON.stringify(item.known_by) ||
                JSON.stringify(participant_ids) !== JSON.stringify(item.participant_ids);
            if (!changed) return;
            const source = {origin:"manual", branch_id:s.active_branch_id, turn_id:s.active_turn_id, chapter_id:s.chapters.active_id};
            Object.assign(out, {kind:kind.value, status:status.value, condition:condition.value, note:note.value,
                known_by, participant_ids, source:fresh ? source : item.source, revision:(item.revision || 0)+1,
                updated_at:new Date().toISOString(), progress:[...(item.progress || []), {
                    ...source, known_by, status:status.value, note:note.value
                }]});
        };
    }
    function resources(s, commits, roster) {
        const agenda = s.story_state.agenda ??= {items:[]};
        for (const [title, store, key, prop] of [["Memories",s.memory_store,"items","text"],
            ["Chapters",s.chapters,"items","summary"], ["Open threads",agenda,"items","title"]]) {
            const box = fold(fields, `${t(title)} · ${store[key].length}`);
            box.id = prop === "text" ? "rpMemories" : prop === "title" ? "rpAgendaSettings" : "rpChapters";
            box.ontoggle = () => {
                if (!box.open || box.childElementCount > 1) return;
                const entries = node("div"), editors = [];
                const search = node("input");
                search.type = "search";
                search.placeholder = search.ariaLabel = t("Search story entries");
                search.oninput = () => {
                    const query = search.value.trim().toLowerCase();
                    for (const editor of editors) {
                        const text = [...editor.row.querySelectorAll("input,textarea")].map(el => el.value).join("\n");
                        editor.row.hidden = !text.toLowerCase().includes(query);
                    }
                };
                box.append(search);
                let mergeDraft = null;
                const add = (item, fresh = false) => {
                    const row = fold(entries, (item.title || item[prop] || t("New entry")).slice(0, 65), fresh);
                    const select = prop === "text" && node("input");
                    if (select) { select.type = "checkbox"; select.ariaLabel = t("Select memory"); row.insertBefore(select, row.firstChild.nextSibling); }
                    const value = field(row, title, item[prop], 3, ({title:200, text:1600, summary:6000, content:240000})[prop]);
                    const enabled = prop === "text" && check(row, "Enabled", item.enabled !== false);
                    const locked = prop === "text" && check(row, "Locked", item.locked === true);
                    const pinned = prop === "text" && check(row, "Pinned", item.pinned === true);
                    const status = prop === "text" && node("select");
                    if (status) {
                        status.ariaLabel = t("Memory status");
                        status.append(new Option(t("Active"), "active"), new Option(t("Invalid"), "invalid"), new Option(t("Merged"), "superseded"));
                        status.value = item.status || "active";
                        row.append(status);
                    }
                    const heading = prop === "summary" && field(row, "Chapter title", item.title);
                    const currentChapter = prop === "summary" && check(row, "Active chapter", item.id === store.active_id);
                    const obligation = prop === "title" && agendaFields(row, item, s, roster, fresh);
                    const keywords = enabled && field(row, "Keywords", (item.keywords || []).join(", "));
                    const aliases = enabled && field(row, "Aliases", (item.aliases || []).join(", "));
                    if (currentChapter) currentChapter.onchange = () => {
                        for (const other of editors) if (other.currentChapter !== currentChapter) other.currentChapter.checked = false;
                    };
                    const access = enabled && visibilityEditor(row, item, "known_by", roster);
                    const refresh = () => {
                        const label = String(heading?.value || "").trim() || String(value?.value || "").trim() || t("New entry");
                        row.firstChild.textContent = prop === "text" && status.value !== "active" ? `${t("Disabled")} · ${label}` : label;
                    };
                    const remove = button(prop === "text" ? "Mark invalid" : "Remove", () => {
                        if (prop === "text") { status.value = "invalid"; enabled.checked = false; refresh(); }
                        else row.remove();
                    });
                    row.append(remove);
                    value.oninput = refresh;
                    if (enabled) enabled.onchange = refresh;
                    if (status) status.onchange = refresh;
                    editors.push({row, select, value, enabled, locked, pinned, status, currentChapter, access, read:() => {
                        const out = {...item, [prop]:value.value.trim()};
                        if (prop !== "summary" && !out[prop]) throw new Error("invalid_entry");
                        if (enabled) Object.assign(out, access(), {enabled:enabled.checked, locked:locked.checked,
                            pinned:pinned.checked, status:status.value});
                        if (enabled) {
                            for (const [key, el] of [["keywords", keywords], ["aliases", aliases]]) {
                                if (el.value !== (item[key] || []).join(", "))
                                    out[key] = el.value.split(/[,，]/).map(word => word.trim()).filter(Boolean);
                            }
                            if (status.value === "active" && item.status !== "active") {
                                out.merged_into = "";
                                out.invalid_reason = "";
                            }
                        }
                        if (heading) out.title = heading.value;
                        if (obligation) obligation(out);
                        if (currentChapter?.checked) store.active_id = item.id;
                        return out;
                    }});
                };
                if (prop === "text") {
                    const review = s.story_state.resource_review || {};
                    const issues = [...(review.pending || []), ...(review.failed || [])];
                    if (issues.length) {
                        const detail = node("details", "", "story-resource-warning");
                        detail.append(node("summary", `${t("Resource review needs attention")} · ${issues.length}`));
                        for (const issue of issues.slice(0, 20)) detail.append(node("p", [issue.kind, issue.reason || issue.failure_reason,
                            issue.id, String(issue.source || "").slice(0, 420)].filter(Boolean).join(" · ")));
                        box.append(detail);
                    }
                    const toolbar = node("div", "", "prompt-tools"), count = node("span", "0");
                    const merge = button("Merge selected"), undo = button("Undo memory change");
                    toolbar.append(node("span", t("Selected") + " "), count, merge, undo);
                    box.append(toolbar);
                    const mergePanel = node("div", "", "story-memory-merge");
                    const mergeText = field(mergePanel, "Merged memory text", "", 4, 1600);
                    const applyMerge = button("Apply merge");
                    mergePanel.append(applyMerge); mergePanel.hidden = true; box.append(mergePanel);
                    const selected = () => editors.filter(editor => editor.select?.checked && editor.row.isConnected);
                    const updateToolbar = () => { count.textContent = String(selected().length); merge.disabled = selected().length < 2; undo.disabled = !store.maintenance_undo; };
                    merge.onclick = () => { const rows = selected(); if (rows.length < 2) return; mergeText.value = rows.map(row => row.value.value.trim()).filter(Boolean).join("\n"); mergePanel.hidden = false; mergeText.focus(); };
                    applyMerge.onclick = () => { if (selected().length < 2 || !mergeText.value.trim()) return; mergeDraft = {rows:selected(), text:mergeText.value.trim()}; mergePanel.hidden = true; warning.textContent = t("Merge prepared. Apply the story settings to save it."); };
                    undo.onclick = () => {
                        const receipt = store.maintenance_undo;
                        if (!receipt) return;
                        const currentRows = new Map(store.items.map(item => [item.id, item]));
                        if ((receipt.after || []).some(item => JSON.stringify(currentRows.get(item.id)) !== JSON.stringify(item))) return;
                        const before = new Map((receipt.before || []).map(item => [item.id, item]));
                        store.items = store.items.map(item => before.get(item.id) || item);
                        delete store.maintenance_undo;
                        warning.textContent = t("Last memory change undone. Apply the story settings to save it.");
                        box.replaceChildren(box.firstChild);
                        box.open = true;
                        box.ontoggle();
                    };
                    box.addEventListener("change", updateToolbar);
                }
                store[key].forEach(item => add(item));
                box.append(entries, button("New entry", () => add({id:uid(), branch_id:s.active_branch_id, source:"manual"}, true)));
                commits.push(() => {
                    const current = editors.filter(e => e.row.isConnected).map(e => e.read());
                    if (prop === "title" && JSON.stringify(store[key]) !== JSON.stringify(current)) {
                        store.revision = (store.revision || 0)+1;
                        delete store.undo;
                    }
                    if (prop !== "text" || !mergeDraft) { store[key] = current; return; }
                    const selectedIds = new Set(mergeDraft.rows.filter(e => e.row.isConnected).map(e => e.read().id));
                    const selectedRows = current.filter(item => selectedIds.has(item.id));
                    if (selectedRows.length < 2) throw new Error("memory_selection");
                    const scope = item => JSON.stringify([item.visibility, item.known_by || [], item.chapter_id || "", item.branch_id || ""]);
                    if (selectedRows.some(item => item.status !== "active" || item.enabled === false || scope(item) !== scope(selectedRows[0]))) throw new Error("memory_merge_scope");
                    const target = {...selectedRows[0], text:mergeDraft.text, keywords:[...new Set(selectedRows.flatMap(item => item.keywords || []))].slice(0,24),
                        locked:selectedRows.some(item => item.locked), pinned:selectedRows.some(item => item.pinned)};
                    const before = selectedRows;
                    const next = current.map(item => selectedRows.slice(1).some(other => other.id === item.id)
                        ? {...item, status:"superseded", merged_into:target.id, enabled:false} : item.id === target.id ? target : item);
                    store.maintenance_undo = {session_id:s.id, branch_id:s.active_branch_id, action:"merge", before,
                        after:next.filter(item => selectedRows.some(row => row.id === item.id))};
                    store[key] = next;
                    mergeDraft = null;
                });
            };
        }
    }
    async function infer(chat, action, prompt, previous = "") {
        if (pendingTask || cancelling.has(chat) || !live(chat)) throw new Error("busy");
        const original = chat.roleplay, rows = plain(chat).filter(r => !r.incomplete && !r.failed).slice(-127);
        const task = {request_id:uid(), chat:chat.id};
        pendingTask = task;
        try {
            const selectedIntent = roleplay.storedTurnIntent?.(chat) || "auto";
            const response = await request("/chat", {...task, roleplay:original, story_action:action, ...effortFor(chat),
                ...(previous ? {previous_draft:previous} : {}),
                turn_intent:roleplay.effectiveTurnIntent?.(original, selectedIntent) || selectedIntent,
                story_history:rows.map(metadata),
                messages:[...rows.map(r => ({role:r.role, content:r.text})), {role:"user", content:prompt}],
                ...(chat.ticket ? {ticket:chat.ticket} : {})});
            for await (const part of events(response)) {
                if (part.error) throw new Error(part.error);
                if (part.done && pendingTask === task && live(chat) && chat.roleplay === original) return part;
            }
            throw new Error("cancelled");
        } finally {
            if (pendingTask === task) pendingTask = null;
            if (cancelling.get(chat) === task) {
                cancelling.delete(chat);
                if (chat === current) { display(chat); update(); }
            }
        }
    }
    function outline(chat, s, commits, container) {
        let plan = structuredClone(s.story_outline), changed = false;
        container.addEventListener("input", () => { changed = true; });
        commits.push(() => {
            if (!changed) return;
            plan.current_node_id = "";
            const beats = Array.from(list.children, el => el.read());
            if (beats.length > 12) throw new Error("invalid_entry");
            s.story_outline = {...plan, source:source.value, nodes:beats, revision:plan.revision+1, enabled:enabled.checked};
        });
        const source = field(container, "Private outline brief", plan.source, 3, 24000);
        const enabled = check(container, "Use this outline", plan.enabled);
        const list = node("div");
        function beat(item) {
            const row = fold(list, item.title || t("New beat"), !item.title);
            const title = field(row, "Title", item.title, 0, 160);
            const criterion = field(row, "Complete when", item.complete_when, 2, 500);
            const prompts = cards(s).map(c => [c.id, field(row, c.name, item.briefs?.[c.id], 2, 600)]);
            const manual = check(row, "Wait for my confirmation", item.requires_confirmation || item.trigger_mode === "manual");
            const trigger = field(row, "Trigger word", item.trigger_text, 0, 200);
            const progress = plan.progress[item.id] ??= {status:"pending"};
            const state = node("select");
            state.ariaLabel = t("Progress");
            for (const key of ["pending","active","completed","skipped","blocked"]) state.add(new Option(t(key),key));
            state.value = progress.status;
            state.onchange = () => {
                if (state.value === "active") for (const other of list.querySelectorAll("select")) {
                    if (other !== state && other.value === "active") other.value = "pending";
                }
            };
            row.append(state, node("p", progress.evidence || ""), button("Remove", () => {
                changed = true;
                row.remove();
                delete plan.progress[item.id];
            }));
            row.read = () => {
                const briefs = Object.fromEntries(prompts.map(([key, el]) => [key, el.value.trim()]).filter(([,v]) => v));
                if (!title.value.trim() || !criterion.value.trim() || !Object.keys(briefs).length) throw new Error("invalid_entry");
                progress.status = state.value;
                if (state.value === "active") plan.current_node_id = item.id;
                return {...item, title:title.value, complete_when:criterion.value, briefs,
                    trigger_mode:manual.checked ? "manual" : trigger.value ? "keyword" : "after_previous",
                    trigger_text:trigger.value, requires_confirmation:manual.checked};
            };
        }
        const draft = button("Draft outline", async () => {
            if (!source.value.trim() || pendingTask) return;
            draft.disabled = apply.disabled = true;
            warning.textContent = t("Working");
            try {
                const result = await infer(chat, "outline", source.value);
                if (!list.isConnected || !edit.open) return;
                plan = result.outline;
                changed = true;
                enabled.checked = false;
                list.replaceChildren();
                plan.nodes.forEach(beat);
                warning.textContent = t("Review the beats, then enable the outline.");
            } catch (e) { if (list.isConnected) fail(chat, e); }
            finally { if (list.isConnected) draft.disabled = apply.disabled = false; }
        });
        container.append(draft, list, button("New beat", () => {
            if (list.childElementCount < 12) { changed = true; beat({id:uid()}); }
        }));
        plan.nodes.forEach(beat);
    }
    const reasons = {duplicate_turn:"Repeated dialogue. Autoplay paused.", chapter_goal:"Chapter goal reached.",
        pause_keyword:"Pause word found. Review the draft before sending.",
        review_required:"Continuity check did not pass. Review the draft before sending.",
        target_turns:"Autoplay complete.", director_failure:"The story update needs review."};
    async function run(chat, preview, single = false) {
        if (!live(chat) || autoplay || pendingTask || reading) return;
        if (input.value.trim() || pending.length) return notice(chat, t("Send or clear your draft before autoplay."));
        const token = autoplay = {chat, turn:paused?.turn || 1};
        paused = null;
        const config = chat.roleplay.autoplay_config;
        display(chat);
        const valid = () => autoplay === token && live(chat) && !input.value.trim() && !pending.length && !chat.error;
        try {
            for (let i = token.turn; valid() && i <= config.target_turns; i++) {
                token.turn = i;
                notice(chat, `${t("Autoplay")} · ${i} / ${config.target_turns}`);
                const result = await infer(chat, preview ? "draft" : "proxy", "Continue");
                if (!valid()) return;
                input.value = result.proposal_text;
                input.oninput();
                if (preview || result.pause) {
                    notice(chat, t(reasons[result.pause] || "Draft ready. Review before sending."));
                    return;
                }
                const outcome = await sendMessage(i);
                if (autoplay !== token || !live(chat)) return;
                if (outcome?.should_continue && (single || token.pausing)) {
                    if (token.pausing) paused = {turn:i+1, session:chat.roleplay};
                    notice(chat, t(single ? "One turn complete." : "Autoplay paused."));
                    return;
                }
                if (!outcome?.should_continue) {
                    if (outcome) notice(chat, t(reasons[outcome.reason] || "Autoplay paused."));
                    else if (!chat.notice) notice(chat, t(reasons.director_failure));
                    return;
                }
            }
        } catch (e) { if (autoplay === token) fail(chat, e); }
        finally { if (autoplay === token) { stop(); display(chat); update(); } }
    }
    $("#rpStep").onclick = () => run(current, false, true);
    $("#rpStop").onclick = () => {
        const running = !!autoplay;
        paused = null;
        stop();
        if (running && active && !stopping) $("form").requestSubmit();
        notice(current, t("Autoplay stopped."));
        display(current);
        update();
    };
    play.onclick = () => {
        const chat = current;
        if (autoplay) {
            if (active) {
                autoplay.pausing = true;
                play.disabled = true;
                notice(chat, t("Pausing after this reply."));
                return;
            }
            paused = {turn:autoplay.turn, session:chat.roleplay};
            stop();
            notice(chat, t("Autoplay paused."));
            display(chat);
            return;
        }
        if (paused) return run(chat, false);
        if (input.value.trim() || pending.length) return notice(chat, t("Send or clear your draft before autoplay."));
        const s = structuredClone(chat.roleplay), cfg = s.autoplay_config;
        async function start(preview) {
            if (!rounds.checkValidity() || !live(chat)) return rounds.reportValidity();
            cfg.target_turns = Number(rounds.value);
            cfg.initiative = initiative.value;
            cfg.reply_length = length.value;
            cfg.continuous = false;
            cfg.chapter_goal = goal.value;
            cfg.guidance = {...cfg.guidance, goal:direction.value, enabled:!!direction.value.trim(),
                pause_keywords:pause.value.split("\n").filter(Boolean), revision:cfg.guidance.revision+1};
            if (await saveSettings(chat, s)) await run(chat, preview);
        }
        if (!open(chat, "Autoplay", "Start autoplay", () => start(false))) return;
        fields.append(node("p", t("Each turn drafts your input, plays the scene and updates story notes. Switch chats to pause.")));
        if (remote) fields.append(node("p", t("Autoplay sends multiple requests per turn to your API.")));
        const rounds = field(fields, "Turns (1–100)", cfg.target_turns || 5);
        Object.assign(rounds, {type:"number", required:true, min:1, max:100});
        const initiative = choice(fields, "Initiative", {cautious:"Cautious", balanced:"Balanced", proactive:"Proactive"}, cfg.initiative);
        const length = choice(fields, "Reply length", {short:"Short", standard:"Standard", detailed:"Detailed"}, cfg.reply_length);
        const direction = field(fields, "Direction for the player", cfg.guidance.goal, 3, 1000);
        const pause = field(fields, "Pause words, one per line", cfg.guidance.pause_keywords.join("\n"), 2);
        const goal = field(fields, "Chapter goal", cfg.chapter_goal, 2, 1000);
        fields.append(button("Draft one input", () => start(true).catch(e => fail(chat,e)), "rpProxy"));
    };
    function sceneEditor(chat, location, turnId, parent = fields, onChange) {
        const box = fold(parent, t("Scene references and background"), true);
        const initial = sceneSlot(chat, location);
        const description = field(box, "Environment description", initial.description, 3, 2000);
        const select = node("select");
        select.setAttribute("aria-label", t("Reference for this scene image"));
        const preview = Object.assign(new Image(), {className:"rp-scene-thumb", alt:t("Scene reference")});
        const actions = node("div", "", "story-tools");
        const upload = node("input");
        upload.type = "file";
        upload.accept = "image/png,image/jpeg,image/webp";
        upload.hidden = true;
        const thumbnails = node("div", "", "rp-scene-thumbnails");
        const feedback = node("p", "", "rp-scene-feedback");
        feedback.setAttribute("role", "status");
        box.append(select, thumbnails, preview, actions, upload, feedback);
        let busy = false;
        const busyAction = action => async () => {
            if (busy) return;
            busy = true;
            const controls = [...box.querySelectorAll("button,input,select,textarea")].filter(el => !el.disabled);
            controls.forEach(el => el.disabled = true);
            let selection;
            try {
                selection = await action();
                if (box.isConnected) onChange?.();
            } catch (error) {
                feedback.textContent = "";
                fail(chat, error);
            } finally {
                busy = false;
                controls.forEach(el => el.disabled = false);
                if (box.isConnected) sync(selection ?? select.value);
            }
        };
        const setDefault = button("Save as default reference", busyAction(async () => {
            await saveSceneSlot(chat, location, {...sceneSlot(chat, location), default:select.value});
        }));
        const setBackground = button("Fill chat with this background", busyAction(async () => {
            await saveSceneSlot(chat, location, {...sceneSlot(chat, location), background:select.value});
        }));
        const clearBackground = button("Restore chat background", busyAction(async () => {
            await saveSceneSlot(chat, location, {...sceneSlot(chat, location), background:""});
        }));
        const remove = button("Remove selected reference", busyAction(async () => {
            const slot = structuredClone(sceneSlot(chat, location));
            const id = select.value;
            if (!id || !confirm(t("Remove this image from the scene library?"))) return;
            delete slot.images[id];
            if (slot.default === id) slot.default = "";
            if (slot.background === id) slot.background = "";
            await saveSceneSlot(chat, location, slot);
        }));
        function sync(id) {
            const slot = sceneSlot(chat, location);
            select.replaceChildren(new Option(t("No environment reference"), ""), ...Object.entries(slot.images)
                .map(([key, item]) => new Option(item.name + (key === slot.default ? ` · ${t("Default")}` : ""), key)));
            select.value = Object.hasOwn(slot.images, id) ? id : "";
            const image = imageSource(slot.images[select.value]?.image);
            preview.hidden = !image;
            if (image) preview.src = image;
            else preview.removeAttribute("src");
            thumbnails.replaceChildren(...Object.entries(slot.images).map(([key, item]) => {
                const thumb = button("", () => sync(key));
                thumb.title = item.name;
                thumb.setAttribute("aria-pressed", String(key === select.value));
                thumb.append(Object.assign(new Image(), {src:imageSource(item.image), alt:item.name, loading:"lazy"}));
                return thumb;
            }));
            setDefault.disabled = select.value === slot.default;
            setBackground.disabled = !image || select.value === slot.background;
            clearBackground.hidden = !slot.background;
            remove.disabled = !image;
        }
        select.onchange = () => sync(select.value);
        upload.onchange = busyAction(async () => {
            const file = upload.files[0];
            upload.value = "";
            if (!file) return;
            if (!/^image\/(png|jpeg|webp)$/.test(file.type) || file.size > 16 * 1024 * 1024) throw new Error("invalid_size");
            feedback.textContent = t("Saving scene reference…");
            const data = await imageDataUrl(new Response(file, {headers:{"content-type":file.type}}));
            if (!live(chat) || !box.isConnected) return;
            const id = await addSceneImage(chat, location, data, file.name);
            feedback.textContent = t("Scene reference saved and selected.");
            return id;
        });
        actions.append(button("Save environment description", busyAction(async () => {
            await saveSceneSlot(chat, location, {...sceneSlot(chat, location), description:description.value.trim()});
        })), button("Upload scene reference", () => upload.click()), button("Generate scene reference", () => {
            const text = `${t("Generate an empty environment reference image with readable architecture, layout and landmarks. No people or captions.")}\n${location}\n${description.value.trim()}`;
            if (!startRoleplayGeneration(chat, "scene_reference", "", text, turnId, location))
                warning.textContent = t("Connect Studio first, or copy the scene prompt to use later.");
        }), setDefault, setBackground, clearBackground, remove);
        sync(initial.default);
        return select;
    }
    async function picture(chat, suggestedPrompt = "", turnId = chat.roleplay?.active_turn_id || "", after = "") {
        if (!live(chat) || chat.ticket) return;
        if (window.getRoleplayGenerationContext(chat)) $("#dismiss").click();
        const snapshot = after ? await recall(chat, after) : chat.roleplay;
        const location = snapshot.story_state.scene.location.trim();
        const result = suggestedPrompt ? {prompt:suggestedPrompt} :
            await archive.call({action:"visual_story", id:chat.id, roleplay:snapshot});
        if (!open(chat, "Illustrate scene", "Open in Studio creation", async () => {
            if (!prompt.value.trim()) return;
            const slot = sceneSlot(chat, location), image = slot.images[select?.value];
            let reference;
            if (image) {
                if (pending.length >= 4 || pending.filter(item => item.type === "image").length >= 3) {
                    warning.textContent = t("Remove an attachment before adding a scene reference.");
                    return;
                }
                const bytes = Uint8Array.from(atob(imageSource(image.image).split(",")[1]), ch => ch.charCodeAt(0));
                reference = await stageReference(new File([bytes], `${image.name}.webp`, {type:"image/webp"}), "image", chat);
                if (!live(chat) || editing !== chat) return;
                pending.unshift(reference);
            }
            const environment = slot.description ? `\n\n${t("Environment description")}: ${slot.description}` : "";
            const guide = reference ? `\n\n${t("Use image 1 for the environment layout and landmarks only. Follow this turn for characters, action, time, weather and lighting.")}` : "";
            if (!startRoleplayGeneration(chat, "scene", "", prompt.value + environment + guide, turnId)) {
                if (reference) pending.splice(pending.indexOf(reference), 1);
                warning.textContent = t("Connect Studio first, or copy the scene prompt to use later.");
                return;
            }
            if (reference) {
                generationContext.scene_reference = reference.local;
                files();
            }
        })) return;
        const prompt = field(fields, "Visible scene", result.prompt, 9, 24000);
        const select = location ? sceneEditor(chat, location, turnId) : null;
        if (!location) fields.append(node("p", t("Set a story location to use the scene library.")));
        fields.append(node("p", t("Review the proposed scene image before creating it.")));
    }
    async function exportPack(chat) {
        if (chat.ticket || !confirm(t("Export reusable settings without dialogue history, memories or pictures?"))) return;
        try {
            const pack = await archive.call({action:"export_pack", id:chat.id, name:chat.name || chat.roleplay.character.name,
                opening:chat.roleplay.character.first_message, suggestions:chat.suggestions,
                system_prompt:chat.system_prompt, roleplay:chat.roleplay});
            if (live(chat)) roleplay.download(pack, `${pack.name} · ${t("Story pack")}`);
        } catch (err) { fail(chat, err); }
    }
    function importStory() {
        closeEditors();
        $("#rpNew").click();
        $("#rpResume").click();
    }
    $("#rpIllustrateQuick").onclick = () => {
        const chat = current;
        picture(chat).catch(error => fail(chat, error));
    };
    $("#rpPackQuick").onclick = () => {
        const chat = current;
        if (chat.ticket || !open(chat, "Story pack", "Export story pack", () => exportPack(chat))) return;
        fields.append(button("Import story or story pack", importStory));
    };
    $("#rpChatTools").textContent = t("Chat tools");
    $("#rpChatTools").onclick = () => {
        const chat = current;
        if (!open(chat, "Chat tools", "", null)) return;
        const actions = node("div", "", "story-tools");
        if (!chat.ticket) actions.append(button("Export story", roleplay.downloadStory), button("Import story or story pack", importStory));
        actions.append(button("Full conversation history", () => {
            tree(chat);
            fields.querySelector(".story-log")?.scrollIntoView({block:"start"});
        }), button("Chat options", () => { closeEditors(); archive.manage(chat, chat.name || chat.roleplay.character.name); }));
        fields.append(actions);
    };
    function tools(chat) {
        const el = $("#rpTools");
        el.replaceChildren();
        if (!live(chat) || autoplay) return;
        el.append(button("Story settings", () => { journal.close(); settings(chat); }));
        if (!chat.ticket) {
            el.append(button("Illustrate scene", () => picture(chat).catch(err => fail(chat,err)), "rpIllustrate"),
                button("Export story pack", () => exportPack(chat), "rpPack"));
        }
    }
    return {show:display, tools, library, reset, openLibrary, infer, cancelTask, imageSource,
        busy:() => !!autoplay || !!pendingTask || cancelling.has(current),
        cancelling:() => cancelling.has(current),
        companions:() => Array.from(group.children, row => row.read()),
        actions, codec, metadata, begin, commit, avatarSource, decorateMessage};
})();
