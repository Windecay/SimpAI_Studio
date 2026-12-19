"use strict";
const roleplay = (() => {
    const dialog = $("#rpDialog"), journal = $("#rpJournal"), library = $("#rpLibrary");
    const feedback = $("#rpFeedback"), entries = $("#rpEntries");
    const fields = {name:"#rpName", identity:"#rpIdentity", first_message:"#rpOpening", appearance:"#rpAppearance",
        background:"#rpBackground", personality:"#rpPersonality", speech_style:"#rpSpeech",
        behavior_rules:"#rpBehavior", example_dialogues:"#rpExamples",
        image_prompt:"#rpImagePrompt", negative_prompt:"#rpNegativePrompt", initial_state_fields:"#rpInitialState"};
    const privacy = t("The API receives the selected character, relevant lore, dialogue and memories when you send a message.");
    const placeholder = input.placeholder;
    const uploadTypes = $("#upload").accept, uploadTitle = $("#attach").title;
    let draft = {}, busy = false, listSerial = 0, tavernPreset;
    const turnIntentOptions = [
        ["auto", "Auto · player state"],
        ["character", "Player voice/action"],
        ["story_control", "Story control"],
    ];
    function normalizeTurnIntent(value) {
        const intent = String(value || "").trim().toLowerCase().replace(/-/g, "_").replace(/\s+/g, "_");
        if (intent === "story_control" || intent === "storycontrol" || intent === "control" || intent === "director")
            return "story_control";
        if (intent === "character" || intent === "player" || intent === "player_action" || intent === "dialogue")
            return "character";
        return "auto";
    }
    function legacyTurnIntent(story) {
        return story?.autoplay_config?.mode === "story_control" ? "story_control" : "";
    }
    function storedTurnIntent(chat) {
        if (chat?.roleplay_turn_intent != null && String(chat.roleplay_turn_intent).trim())
            return normalizeTurnIntent(chat.roleplay_turn_intent);
        const legacy = legacyTurnIntent(chat?.roleplay);
        if (legacy) return legacy;
        return "auto";
    }
    function effectiveTurnIntent(story, setting) {
        if (story?.story_state?.player_state?.status === "absent") return "story_control";
        return normalizeTurnIntent(setting) === "story_control" ? "story_control" : "character";
    }
    function syncTurnIntent(chat) {
        const wrap = $("#rpTurnIntentWrap"), select = $("#rpTurnIntent");
        if (!wrap || !select) return;
        const story = chat?.roleplay;
        wrap.hidden = !story;
        if (!story) return;
        const selected = storedTurnIntent(chat);
        if (!chat.roleplay_turn_intent) chat.roleplay_turn_intent = selected;
        for (const [i, [, label]] of turnIntentOptions.entries()) select.options[i].text = t(label);
        select.value = selected;
        const effective = effectiveTurnIntent(story, selected);
        const absent = story.story_state.player_state.status === "absent";
        $("#rpTurnStatus").hidden = !absent;
        select.title = t(absent ? "Player absent · directing" : selected === "auto"
            ? "Input interpretation follows the current player state until you choose another mode."
            : effective === "story_control"
                ? "Story control remains active until you choose another input mode."
                : "Player voice/action remains active until you choose another input mode.");
    }
    function stateText(value) {
        return Array.isArray(value) ? value.filter(item => item && typeof item === "object").map(item => `${item.label || ""}=${item.value || ""}`).filter(Boolean).join("\n") : "";
    }
    function stateFields(value) {
        return String(value || "").split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {
            const index = line.indexOf("=");
            return index < 1 ? {label:line.slice(0,80), value:""} : {label:line.slice(0,index).trim().slice(0,80), value:line.slice(index + 1).trim().slice(0,240)};
        });
    }
    function renderCardPreview(card = {}) {
        const box = $("#rpCardPreview"), image = $("#rpCardPreviewImage");
        const source = storyDesk.avatarSource(card);
        box.hidden = !source && !card.name;
        image.hidden = !source;
        image.src = source || "";
        $("#rpCardPreviewName").textContent = card.name || t("New character");
        $("#rpCardPreviewIdentity").textContent = card.identity || card.appearance || t("No character description yet.");
    }
    function renderReferences(values = []) {
        const refs = $("#rpReferencePreview");
        refs.replaceChildren(...values.filter(src => /^data:image\/webp;base64,/.test(String(src || ""))).slice(0, 3).map((src, index) => {
            const item = node("div", "", "rp-reference-item");
            const image = Object.assign(new Image(), {src, alt:`${t("Reference image")} ${index + 1}`});
            const remove = node("button", t("Remove"));
            remove.type = "button";
            remove.title = t("Remove this reference image.");
            remove.onclick = () => {
                item.remove();
                feedback.textContent = t("Reference image removed.");
            };
            item.append(image, remove);
            return item;
        }));
    }
    function renderStateImages(values = []) {
        const root = $("#rpStatePreview");
        root.replaceChildren(...values.filter(src => /^data:image\/webp;base64,/.test(String(src || ""))).slice(0, 5).map((src, index) => {
            const item = node("div", "", "rp-reference-item");
            const image = Object.assign(new Image(), {src, alt:`${t("State image")} ${index + 1}`});
            const remove = node("button", t("Remove"));
            remove.type = "button";
            remove.title = t("Remove this state image.");
            remove.onclick = () => {
                item.remove();
                feedback.textContent = t("State image removed.");
            };
            item.append(image, remove);
            return item;
        }));
    }
    for (const el of document.querySelectorAll(
        "#rpNew span,#rpQuick,.rp-shortcuts button,.rp-dialog button,.rp-dialog label span,#rpScope,#rpMore summary,#rpBook summary span,#rpGroup summary span,#rpTurnIntentWrap span,#rpInputTools button,#rpDraftReview button"
    )) el.textContent = t(el.textContent);
    for (const button of document.querySelectorAll(".rp-dialog [data-close]")) {
        button.onclick = () => button.closest("dialog").close();
    }
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    journal.onclose = () => $("#rpRecord").replaceChildren();
    function show(chat) {
        const story = chat.roleplay;
        storyDesk.show(chat);
        $("main").classList.toggle("roleplaying", !!story);
        $("#rpDownload").hidden = !!chat.ticket;
        $("#rpCast").hidden = !!chat.ticket;
        $("#rpWrite").hidden = !!chat.ticket;
        $("#rpStrip").hidden = !story;
        $("#rpInputTools").hidden = !story;
        $("#rpChatTools").hidden = !story;
        $("#rpIllustrateQuick").hidden = $("#rpPackQuick").hidden = !!chat.ticket;
        $("#upload").accept = story ? "image/png,image/jpeg,image/webp,image/gif" : uploadTypes;
        $("#attach").title = story ? t("Attach images") : uploadTitle;
        $("#attach").hidden = !!chat.ticket;
        syncTurnIntent(chat);
        $("#rpEmpty").hidden = !story || !!chat.turns.length;
        input.placeholder = story ? t(effectiveTurnIntent(story, storedTurnIntent(chat)) === "story_control"
            ? "Direct the scene…" : "Speak or describe what you do next…") : placeholder;
        if (!story) {
            $("#rpSpeaker").textContent = $("#rpScene").textContent = "";
            return;
        }
        if (journal.open && !streams.has(chat)) $("#rpDownload").disabled = false;
        $("#rpEmpty").textContent = t("Set the scene with your first message.");
        $("#rpSpeaker").textContent = story.character.name;
        const scene = story.story_state.scene;
        const location = $("#rpCurrentLocation");
        location.textContent = `${t("Current location")}: ${scene.location || t("Not set")}`;
        location.title = `${location.textContent} · ${t("Change location")}`;
        $("#rpScene").textContent = [chat.routeName || t("Main route"), scene.time,
            `${t("Turn")} ${story.state_version}`].filter(Boolean).join(" · ");
        $("#rpScene").title = $("#rpScene").textContent;
        $("#rpPrivacy").hidden = !remote;
        $("#rpPrivacy").textContent = privacy;
        if (journal.open) notes();
    }
    $("#rpTurnIntent").onchange = () => {
        if (!current?.roleplay || active || storyDesk.busy()) return;
        current.roleplay_turn_intent = normalizeTurnIntent($("#rpTurnIntent").value);
        current.roleplay.autoplay_config = {
            ...current.roleplay.autoplay_config,
            mode: current.roleplay_turn_intent === "story_control" ? "story_control" : "manual"
        };
        void archive.save(current);
        show(current);
    };
    $("#rpLibraryOpen").onclick = () => storyDesk.openLibrary?.(current);
    function progress(stream) {
        if (stream?.retryLimit) $("#status").textContent = t("Retrying with more output space");
        else if (stream?.stage) $("#status").textContent = t(({director:"Updating story", actor:"Generating",
            speaker:"Choosing speakers", numeric:"Checking values", memory:"Organizing memories",
            visual:"Preparing a scene image proposal"})[stream.stage] || "Working");
    }
    function loreTitle(item) {
        // Imported books may have numbered placeholders instead of a useful title.
        if (item.title && !/^World (?:entry|fact) \d+$/.test(item.title)) return item.title;
        return item.keys?.join(", ").slice(0, 58) || item.content?.slice(0, 58) || t("New entry");
    }
    function notes() {
        const story = current.roleplay, record = $("#rpRecord");
        const state = story.story_state, scene = state.scene;
        const chapter = story.chapters.items.find(item => item.id === story.chapters.active_id);
        record.replaceChildren();
        function section(title, values) {
            const rows = values.filter(Boolean);
            if (!rows.length) return;
            record.append(node("h3", title), ...rows.map(value => node("p", value)));
        }
        for (const card of Object.values(story.characters || {[story.character.id]:story.character})) {
            const actor = state.characters[card.id];
            section(card.name, [card.identity, actor?.state_text, actor?.current_action,
                ...(actor?.state_fields || []).map(item => `${item.label} · ${item.value}`)]);
        }
        section(story.persona.name, [story.persona.identity, state.player_state.state_text]);
        section(t("Scene"), [[scene.location, scene.time, scene.weather].filter(Boolean).join(" · "), scene.current_event, scene.scene_goal]);
        section(t("Chapter summary"), [chapter?.summary]);
        const memories = story.memory_store.items.filter(item => item.enabled && !item.merged_into && (!item.status || item.status === "active"));
        section(t("Memories"), memories.length ? memories.map(item => item.text) : [t("No lasting memories yet.")]);
        if (state.resource_review?.pending?.length) record.append(node("p", `${t("Long passages will continue to be reviewed on the next turn.")} · ${state.resource_review.pending.length}`));
        if (state.resource_review?.failed?.length) record.append(node("p", `${t("Some story resources need manual review.")} · ${state.resource_review.failed.length}`, "story-resource-warning"));
        if (story.world_book.enabled) section(t("World book"), story.world_book.entries.filter(item => item.enabled)
            .map(item => loreTitle(item) === item.content ? item.content : `${loreTitle(item)} · ${item.content}`));
        section(t("Open threads"), (state.agenda?.items || []).map(item => item.text || item.title));
        storyDesk.tools(current);
    }
    $("#rpNotes").onclick = () => {
        notes();
        $("#rpExportStatus").textContent = "";
        $("#rpDownload").disabled = !!active;
        journal.showModal();
    };
    function download(data, name) {
        const file = data instanceof Blob ? data : new Blob([JSON.stringify(data)], {type:"application/json"});
        const link = node("a");
        link.href = URL.createObjectURL(file);
        link.download = name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").slice(0, 100) + ".json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }
    async function downloadStory() {
        if (active || current.ticket || !confirm(t("Export a readable JSON file with the character, completed dialogue, story notes and system prompt?"))) return;
        const chat = current;
        $("#rpDownload").disabled = true;
        try {
            if (chat.dirty || chat.saving) await archive.flush(chat);
            if (chat.error || chat.dirty) throw new Error();
            const data = await archive.call({action:"export_story", id:chat.id, revision:chat.revision});
            const result = await storyDesk.codec({export:data});
            if (current === chat && !chat.deleted) download(result.file, chat.name || chat.roleplay.character.name);
        } catch {
            $(journal.open ? "#rpExportStatus" : "#rpWarning").textContent = t("Save the latest changes before exporting.");
        } finally { $("#rpDownload").disabled = !!active; }
    }
    $("#rpDownload").onclick = downloadStory;

    // Disable editing while loading a different card or committing a new chat.
    async function run(action) {
        if (busy) return;
        busy = dialog.inert = true;
        feedback.textContent = "";
        try { await action(); }
        catch (error) {
            feedback.textContent = errors[error.message] || t("Could not save or load the story. Check the file and try again.");
        } finally {
            busy = dialog.inert = false;
            if (dialog.open && !$("#rpName").value) $("#rpName").focus();
        }
    }
    async function list(selected = "") {
        const serial = ++listSerial;
        library.disabled = true;
        let result;
        try { result = await archive.call({action:"characters"}); }
        finally { if (serial === listSerial) library.disabled = false; }
        if (serial !== listSerial || !dialog.open) return;
        library.replaceChildren(new Option(t("New character"), ""));
        for (const item of result.characters) library.append(new Option(item.name, item.id));
        library.value = selected;
        storyDesk.library(library);
        $("#rpRemove").hidden = !library.value;
    }
    function count() { $("#rpCount").textContent = String(entries.childElementCount); }
    function addEntry(item = {}) {
        const row = node("div", "", "rp-entry");
        const keys = node("input"), content = node("textarea"), remove = node("button", t("Remove"));
        const original = item.mode === "always" ? "" : (item.keys || []).join(", ");
        keys.placeholder = t("Keywords, separated by commas. Blank = always active.");
        keys.ariaLabel = keys.placeholder;
        keys.value = original;
        content.rows = 2;
        content.placeholder = content.ariaLabel = t("World book entry");
        content.value = item.content || "";
        remove.onclick = () => { row.remove(); count(); };
        const enabled = node("input");
        enabled.type = "checkbox";
        enabled.checked = item.enabled !== false;
        const title = node("label");
        title.append(enabled, node("span", loreTitle(item)));
        row.append(title, remove, keys, content);
        row.read = () => {
            const words = keys.value.split(/[,，]/).map(word => word.trim()).filter(Boolean);
            if (!content.value.trim() && !item.id) throw new Error("invalid_entry");
            const activation = item.id && keys.value === original ? {} :
                {keys:words, mode:words.length ? "keyword" : "always"};
            return {...item, ...activation, id:item.id || crypto.randomUUID(), content:content.value, enabled:enabled.checked};
        };
        entries.append(row);
        count();
        return keys;
    }
    function showPortrait(card) {
        const portrait = $("#rpAvatarPreview"), source = storyDesk.avatarSource(card);
        if (source) portrait.src = source;
        else portrait.removeAttribute("src");
        portrait.hidden = !source;
        $("#rpAvatarRemove").hidden = !card.avatar_data_url;
        renderCardPreview({...card, name:$("#rpName").value, identity:$("#rpIdentity").value});
    }
    function fill(card = {}) {
        draft = card;
        for (const [name, selector] of Object.entries(fields)) $(selector).value = name === "initial_state_fields" ? stateText(card[name])
            : ["behavior_rules", "example_dialogues"].includes(name) ? (Array.isArray(card[name]) ? card[name].join("\n") : card[name] || "")
            : card[name] || "";
        showPortrait(card);
        renderReferences(card.reference_data_urls || []);
        renderStateImages(card.state_image_data_urls || []);
        const greetings = [card.first_message || "", ...(card.import_metadata?.tavern?.alternate_greetings || [])];
        const choice = $("#rpGreeting");
        choice.replaceChildren(...greetings.map((line, i) => new Option(`${i+1}. ${line.slice(0, 55)}`, i)));
        choice.hidden = greetings.length < 2;
        choice.onchange = () => { $("#rpOpening").value = greetings[choice.selectedIndex]; };
        entries.replaceChildren();
        for (const item of card.world_book?.entries || []) addEntry(item);
        count();
    }
    function read() {
        const card = {...draft};
        for (const [name, selector] of Object.entries(fields)) card[name] = name === "initial_state_fields" ? stateFields($(selector).value)
            : ["behavior_rules", "example_dialogues"].includes(name) ? $(selector).value.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
            : $(selector).value.trim();
        if (!card.name) throw new Error("character_name");
        card.avatar_data_url = storyDesk.imageSource(draft.avatar_data_url);
        card.current_state_image_data_url = /^data:image\/webp;base64,/.test(String(draft.current_state_image_data_url || ""))
            ? draft.current_state_image_data_url : "";
        card.reference_data_urls = Array.from($("#rpReferencePreview").querySelectorAll("img"), image => image.src).slice(0, 3);
        card.state_image_data_urls = Array.from($("#rpStatePreview").querySelectorAll("img"), image => image.src).slice(0, 5);
        card.world_book = {...draft.world_book, entries:Array.from(entries.children, row => row.read())};
        return card;
    }
    errors.character_name = t("Enter a character name first.");
    errors.invalid_entry = t("Fill in or remove the empty world book entry.");
    errors.invalid_card = t("Select a character card in JSON or PNG format with embedded Tavern metadata.");
    errors.invalid_book = t("Select a world book JSON file containing entries.");
    $("#rpNew").onclick = $("#rpQuick").onclick = () => {
        $("aside").classList.remove("open");
        fill();
        storyDesk.reset();
        tavernPreset = undefined;
        $("#rpPresetRemove").hidden = true;
        $("#rpFromChat").checked = false;
        $("#rpFromChatLabel").hidden = !!current.roleplay || !!active || !current.turns.some(r => r.role === "assistant" && !r.job && !r.incomplete);
        for (const el of dialog.querySelectorAll("#rpPlayer,#rpPersona,#rpLocation,#rpEvent")) el.value = "";
        $("#rpBook").open = $("#rpMore").open = false;
        $("#rpApi").hidden = !remote;
        $("#rpApi").textContent = privacy;
        library.replaceChildren(new Option(t("New character"), ""));
        $("#rpRemove").hidden = true;
        dialog.showModal();
        dialog.querySelector(".rp-body").scrollTop = 0;
        feedback.textContent = "";
        $("#rpName").focus();
        list().catch(() => {
            if (dialog.open && !feedback.textContent) feedback.textContent = t("Could not load local characters. You can still create one.");
        });
    };
    library.onchange = () => run(async () => {
        const id = library.value;
        fill(id ? (await archive.call({action:"character", id})).character : {});
        $("#rpRemove").hidden = !id;
    });
    $("#rpRemove").onclick = () => run(async () => {
        if (!library.value || !confirm(t("Delete this local card? Existing stories keep their own copies."))) return;
        await archive.call({action:"remove_character", id:library.value});
        await list();
        fill();
    });
    $("#rpSave").onclick = () => run(async () => {
        const id = crypto.randomUUID();
        await archive.call({action:"add_character", id, character:read()});
        await list(id);
        feedback.textContent = t("New character saved locally.");
    });
    $("#rpExport").onclick = () => run(async () => {
        const card = read();
        const tavern = card.import_metadata?.tavern || {};
        const data = {id:card.id, name:card.name, description:card.identity, personality:card.personality, scenario:card.background,
            first_mes:card.first_message, speech_style:card.speech_style, appearance:card.appearance,
            example_dialogues:card.example_dialogues, behavior_rules:card.behavior_rules, initial_state_fields:card.initial_state_fields,
            image_prompt:card.image_prompt, negative_prompt:card.negative_prompt, avatar_data_url:card.avatar_data_url,
            reference_data_urls:card.reference_data_urls, current_state_image_data_url:card.current_state_image_data_url,
            state_image_data_urls:card.state_image_data_urls,
            system_prompt:tavern.system_prompt, post_history_instructions:tavern.post_history_instructions,
            alternate_greetings:tavern.alternate_greetings, character_book:card.world_book};
        download({spec:"chara_card_v2", spec_version:"2.0", data}, card.name);
    });
    $("#rpAddEntry").onclick = () => addEntry().focus();
    $("#rpImport").onclick = () => $("#rpFile").click();
    $("#rpImportBook").onclick = () => $("#rpBookFile").click();
    $("#rpPresetImport").onclick = () => $("#rpPresetFile").click();
    async function avatarDataUrl(file) {
        if (!/^image\/(?:png|jpeg|webp)$/.test(file.type) || file.size > 16 * 1024 * 1024)
            throw new Error("invalid_size");
        const source = URL.createObjectURL(file);
        try {
            const image = new Image();
            image.src = source;
            await image.decode();
            const scale = Math.min(1, 256 / Math.max(image.naturalWidth, image.naturalHeight));
            const canvas = document.createElement("canvas");
            canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
            canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
            canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
            return canvas.toDataURL("image/webp", 0.82);
        } finally { URL.revokeObjectURL(source); }
    }
    $("#rpAvatarFile").onchange = event => run(async () => {
        const file = event.target.files[0];
        event.target.value = "";
        if (!file) return;
        draft.avatar_data_url = await avatarDataUrl(file);
        showPortrait(draft);
        feedback.textContent = t("Portrait added to this character.");
    });
    $("#rpAvatarRemove").onclick = () => {
        delete draft.avatar_data_url;
        showPortrait(draft);
    };
    $("#rpReferenceFiles").onchange = event => run(async () => {
        const existing = Array.from($("#rpReferencePreview").querySelectorAll("img"), image => image.src);
        const files = Array.from(event.target.files || []).slice(0, Math.max(0, 3 - existing.length));
        event.target.value = "";
        for (const file of files) {
            if (!/^image\/(?:png|jpeg|webp)$/.test(file.type) || file.size > 16 * 1024 * 1024) throw new Error("invalid_size");
        }
        const images = await Promise.all(files.map(file => avatarDataUrl(file)));
        renderReferences([...existing, ...images.filter(Boolean)]);
        feedback.textContent = images.length ? t("Reference images added to this character.") : "";
    });
    $("#rpStateFiles").onchange = event => run(async () => {
        const existing = Array.from($("#rpStatePreview").querySelectorAll("img"), image => image.src);
        const files = Array.from(event.target.files || []).slice(0, Math.max(0, 5 - existing.length));
        event.target.value = "";
        for (const file of files) {
            if (!/^image\/(?:png|jpeg|webp)$/.test(file.type) || file.size > 16 * 1024 * 1024) throw new Error("invalid_size");
        }
        const images = await Promise.all(files.map(file => avatarDataUrl(file)));
        renderStateImages([...existing, ...images.filter(Boolean)]);
        feedback.textContent = images.length ? t("State images added to this character.") : "";
    });
    $("#rpPresetRemove").onclick = () => {
        tavernPreset = undefined;
        $("#rpPresetRemove").hidden = true;
        feedback.textContent = "";
    };
    $("#rpPresetFile").onchange = e => run(async () => {
        const file = e.target.files[0];
        e.target.value = "";
        if (!file) return;
        if (file.size > 4 * 1024 * 1024) throw new Error("invalid_size");
        const result = await archive.call({action:"import_tavern", data:JSON.parse(await file.text())});
        tavernPreset = result.preset;
        $("#rpPresetRemove").hidden = false;
        feedback.textContent = `${t("Tavern preset")} · ${tavernPreset.name || file.name}`;
    });

    async function metadata(buffer) {
        const bytes = new Uint8Array(buffer), view = new DataView(buffer);
        if (view.getUint32(0) !== 0x89504e47 || view.getUint32(4) !== 0x0d0a1a0a) throw new Error();
        const chunks = [bytes.subarray(0, 8)], decoder = new TextDecoder();
        for (let i = 8; i + 12 <= bytes.length;) {
            const end = i + 12 + view.getUint32(i);
            if (end > bytes.length) throw new Error();
            const type = decoder.decode(bytes.subarray(i + 4, i + 8));
            if (type === "IEND") break;
            if (["tEXt","zTXt","iTXt"].includes(type) &&
                /^(chara|ccv3|character_card)\0/i.test(decoder.decode(bytes.subarray(i + 8, Math.min(i + 24, end - 4))))) {
                chunks.push(bytes.subarray(i, end));
            }
            i = end;
        }
        const blob = new Blob(chunks);
        if (chunks.length === 1 || blob.size > 4194304) throw new Error();
        const reader = new FileReader();
        return new Promise((resolve, reject) => {
            reader.onload = () => resolve(reader.result.split(",")[1]);
            reader.onerror = reject;
            reader.readAsDataURL(blob);
        });
    }
    async function readFile(file, book) {
        if (file.size > 32 * 1024 * 1024) throw new Error("invalid_size");
        const buffer = await file.arrayBuffer();
        const bom = new DataView(buffer).getUint16(0);
        const encoding = bom === 0xfffe ? "utf-16le" : bom === 0xfeff ? "utf-16be" : "utf-8";
        const avatar = !book && /^image\/png$/i.test(file.type) ? await avatarDataUrl(file).catch(() => "") : "";
        const payload = !book && /\.png$/i.test(file.name)
            ? {png_metadata:await metadata(buffer)} : {data:JSON.parse(new TextDecoder(encoding).decode(buffer))};
        const result = await archive.call({action:book ? "import_world" : "import_character", ...payload});
        if (!book && avatar && result.character) result.character.avatar_data_url = avatar;
        return result;
    }
    $("#rpFile").onchange = $("#rpBookFile").onchange = event => run(async () => {
        const field = event.target, file = field.files[0], book = field.id === "rpBookFile";
        field.value = "";
        if (!file) return;
        try {
            const result = await readFile(file, book);
            if (book) {
                for (const item of result.world_book.entries) addEntry({...item, id:crypto.randomUUID()});
            } else {
                library.value = "";
                $("#rpRemove").hidden = true;
                fill(result.character);
            }
            feedback.textContent = result.warnings?.length
                ? t("Imported. Some advanced Tavern options may not apply.") : t("Imported for preview. Save a copy or start a story.");
        } catch { throw new Error(book ? "invalid_book" : "invalid_card"); }
    });
    async function openStory(chat) {
        await archive.save(chat);
        if (chat.error) throw new Error(chat.error);
        chats.unshift(chat);
        dialog.close();
        await archive.choose(chat);
    }
    $("#rpResume").onclick = () => $("#rpStoryFile").click();
    $("#rpStoryFile").onchange = event => run(async () => {
        const file = event.target.files[0];
        event.target.value = "";
        if (!file) return;
        const id = crypto.randomUUID();
        let story;
        try {
            if (file.size > 64 * 1024 * 1024) throw new Error();
            const data = await storyDesk.codec({file});
            story = await archive.call({action:data.pack ? "import_pack" : "import_story", id, data:data.pack || data.story});
        } catch {
            feedback.textContent = t("Cannot open this story. Check the file, snapshots, media and size. Your current chat is unchanged.");
            return;
        }
        if (confirm(`${story.name || story.roleplay.character.name} · ${t("Turn")} ${story.roleplay.state_version}\n` +
            t("Import as a new local chat, including its system prompt?"))) await openStory({...story, id});
    });
    $("#rpStart").onclick = () => run(async () => {
        const id = crypto.randomUUID(), card = read();
        const story = await archive.call({action:"start_story", id, character:card,
            companions:storyDesk.companions(), tavern_preset:tavernPreset,
            persona:{name:$("#rpPlayer").value, identity:$("#rpPersona").value},
            location:$("#rpLocation").value, event:$("#rpEvent").value});
        const continued = !$("#rpFromChatLabel").hidden && $("#rpFromChat").checked && !current.roleplay && !current.ticket;
        if (continued) {
            const s = story.roleplay;
            Object.assign(s, {entry_mode:"continue_chat", chat_partner_id:s.character.id});
            story.turns = current.turns.filter(row => row.text && !row.job && !row.jobInput && !row.failed && !row.incomplete)
                .map(({role,text}) => ({role,text,known:[s.persona.id,s.character.id],
                    ...(role === "assistant" ? {speaker:s.character.id,speakerName:s.character.name} : {})}));
        }
        await openStory({...story, id, name:`RP · ${card.name}`.slice(0, 80), system_prompt:continued ? current.system_prompt : archive.defaultPrompt,
            control_vector:continued ? current.control_vector : defaultVector});
    });
    function brief() {
        return Object.entries(fields).filter(([, selector]) => $(selector).value.trim())
            .map(([key, selector]) => `${key}: ${$(selector).value.trim()}`).join("\n");
    }
    function useStudioCard(card, generated = false) {
        library.value = "";
        $("#rpRemove").hidden = true;
        if (generated) {
            // A character draft edits only the visible fields, not the player's world book.
            for (const [name, selector] of Object.entries(fields)) {
                if (name in card) $(selector).value = name === "initial_state_fields" ? stateText(card[name])
                    : ["behavior_rules", "example_dialogues"].includes(name) ? (Array.isArray(card[name]) ? card[name].join("\n") : card[name] || "")
                    : card[name];
            }
            if (card.reference_data_urls) renderReferences(card.reference_data_urls);
            renderCardPreview(card);
        } else fill(card);
        feedback.textContent = t(generated ? "Draft ready. Edit the character before starting." :
            "Studio card copied into this draft. The original stays in Studio.");
    }
    return {
        show, progress, useStudioCard, brief, download, downloadStory, readFile, loreTitle,
        normalizeTurnIntent, storedTurnIntent, effectiveTurnIntent, avatarDataUrl
    };
})();
