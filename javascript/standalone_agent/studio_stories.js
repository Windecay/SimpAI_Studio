"use strict";
// A Studio picker is a separate view: private material never becomes a local card draft.
const studioStories = (() => {
    const dialog = $("#rpStudioDialog"), status = $("#rpStudioStatus"), cards = $("#rpCards");
    const stories = $("#rpStories"), use = $("#rpUse"), pairing = $("#rpStudioPair");
    const preview = $("#rpPreview");
    let serial = 0, ticket = "", mode = "", catalog = [], offset, timer, checking = false, casting = null;
    const call = async body => (await request("/roleplay", body)).json();
    const auth = ["pairing_required", "roleplay_scope_required", "invalid_agent_credential", "authorization_expired",
        "insufficient_scope", "credential_expired", "account_not_allowed", "identity_context_changed"];
    const denied = e => [...auth, "studio_offline", "studio_connection_failed"].includes(e.message);
    const locked = t("Studio access changed. Reopen Studio characters to verify your identity.");
    function clear() {
        serial++;
        clearTimeout(timer);
        ticket = mode = "";
        catalog = [];
        cards.replaceChildren();
        stories.replaceChildren();
        pairing.replaceChildren();
        preview.replaceChildren();
        $("#rpStudioPlayer").value = "";
        $("#rpPast").hidden = $("#rpPicker").hidden = use.hidden = true;
        $("#rpReload").disabled = false;
    }
    dialog.onclose = () => {
        if (dialog.open) return;
        casting = null;
        clear();
    };
    function lock(expired) {
        if (!expired) return;
        if (ticket === expired) {
            clear();
            status.textContent = locked;
        }
        const lost = chats.filter(chat => chat.ticket === expired);
        if (!lost.length) return;
        $("#chatMenu").close();
        chats = chats.filter(chat => !lost.includes(chat));
        for (const chat of lost) {
            clearTimeout(chat.timer);
            chat.deleted = true;
            const stream = streams.get(chat);
            if (stream) {
                stream.stopping = true;
                request("/cancel", {request_id:stream.id, chat:chat.id}).catch(() => {});
            }
        }
        if (lost.includes(current)) {
            if (casting) dialog.close();
            $("#rpRecord").replaceChildren();
            $("#rpJournal").close();
            $("#promptDialog").close();
            $("#promptText").value = $("#chatName").value = "";
            current = null;
            newChat();
            $("#message").textContent = locked;
        } else navigation();
    }
    async function verify(value) {
        try { await call({action:"check", ticket:value}); return true; }
        catch { lock(value); return false; }
    }
    async function check() {
        if (checking) return;
        checking = true;
        try {
            const keys = new Set([ticket, ...chats.map(chat => chat.ticket)].filter(Boolean));
            for (const value of keys) await verify(value);
        } finally { checking = false; }
    }
    setInterval(check, 5000);
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });

    function fail(error, seq) {
        if (!dialog.open || seq !== serial) return;
        if (denied(error)) lock(ticket);
        clear();
        if (auth.includes(error.message)) {
            status.textContent = t("Approve access to your roleplay cards in Studio. You can keep using local characters without pairing.");
            const pair = node("button", t("Pair with Studio"));
            pairing.append(pair);
            pair.onclick = () => pairStudio(pair);
        } else if (error.message === "character_changed" || error.message === "character_not_found") {
            status.textContent = t("The card changed or was removed. Refresh and select it again.");
        } else if (error.message === "roleplay_unavailable") {
            status.textContent = t("This Studio version cannot share roleplay cards. Import a JSON or PNG card instead.");
        } else status.textContent = t("Start Studio from the launcher, then refresh. You can also import a card from a file.");
    }
    async function pairStudio(button) {
        button.disabled = true;
        const seq = ++serial;
        async function poll() {
            try {
                const {pairing:info} = await call({action:"pairing"});
                if (seq !== serial || !dialog.open) return;
                if (!info) return load();
                if (info.error) throw new Error("pairing_required");
                if (info.url && !pairing.querySelector("a")) {
                    const link = node("a", `${t("Approve in Studio")} · ${info.code}`);
                    link.href = info.url;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    pairing.replaceChildren(link);
                }
                timer = setTimeout(poll, 1800);
            } catch (error) { fail(error, seq); }
        }
        try { await call({action:"pair"}); if (seq === serial) await poll(); }
        catch (error) { fail(error, seq); }
    }
    async function load(more = false) {
        if (!more) clear();
        const seq = ++serial;
        $("#rpReload").disabled = $("#rpMoreCards").disabled = cards.disabled = true;
        use.hidden = true;
        status.textContent = t("Checking Studio access…");
        try {
            const data = await call(more ? {action:"page", ticket, offset} : {action:"catalog"});
            if (seq !== serial || !dialog.open) return;
            for (const chat of [...chats]) if (chat.ticket && chat.ticket !== data.ticket) lock(chat.ticket);
            ticket = data.ticket;
            mode = data.mode;
            const privateMode = mode === "multi-user";
            if (casting && (casting.chat !== current || (casting.chat.ticket || "") !== (privateMode ? ticket : ""))) {
                clear();
                status.textContent = t("Choose a card from the same Studio identity as this story.");
                return;
            }
            status.textContent = t(casting ? "Add to current story" : privateMode
                ? "Private stories are saved separately. This Studio identity must stay authorized to read or continue them."
                : "Select a card to copy its settings into your local draft. Studio keeps the original.");
            if (!more) {
                cards.append(new Option(t("Choose a Studio character"), ""));
                $("#rpPast").hidden = !!casting || !data.stories?.length;
                for (const story of data.stories || []) stories.append(new Option(story.title, story.id));
                $("#rpStudioPlayer").value = $("#rpPlayer").value;
                $("#rpDisclosure").hidden = !privateMode || !remote;
                $("#rpDisclosure").textContent = $("#rpApi").textContent;
            }
            for (const row of data.characters) {
                cards.append(new Option(row.name, String(catalog.length)));
                catalog.push(row);
            }
            offset = data.next_offset;
            $("#rpMoreCards").hidden = offset == null;
            $("#rpPicker").hidden = !catalog.length;
            if (!catalog.length) status.textContent += " " + t("No roleplay cards in this library.");
            $("#rpAlias").hidden = !!casting || !privateMode;
            cards.disabled = $("#rpReload").disabled = $("#rpMoreCards").disabled = false;
            if (more && cards.value) await select();
        } catch (error) { fail(error, seq); }
    }
    const choice = () => ({id:catalog[cards.value].id, fingerprint:catalog[cards.value].fingerprint});
    async function select() {
        const seq = ++serial;
        use.hidden = true;
        preview.replaceChildren();
        if (!cards.value) return;
        try {
            const data = await call({action:"preview", ticket, ...choice()});
            if (seq !== serial || !dialog.open) return;
            const card = data.character;
            preview.append(node("h3", card.name));
            const portrait = storyDesk.avatarSource(card);
            if (portrait) {
                const image = Object.assign(new Image(), {src:portrait, alt:t("Character portrait")});
                image.className = "rp-studio-card-avatar";
                preview.append(image);
            }
            for (const value of [card.identity, card.personality]) if (value) preview.append(node("p", value));
            if (card.first_message) preview.append(node("blockquote", card.first_message));
            preview.append(node("small", `${t("World book")} · ${data.entries}`));
            use.textContent = t(casting ? "Add to current story" : mode === "local" ? "Use this card" : "Start private story");
            use.hidden = false;
        } catch (error) { fail(error, seq); }
    }
    async function open(existing) {
        const seq = ++serial;
        dialog.inert = true;
        try {
            if (casting) {
                const {chat, add} = casting;
                const data = await call({action:"cast_card", story_id:chat.id, ticket, ...choice()});
                if (!dialog.open || seq !== serial || current !== chat || chat.deleted) return;
                dialog.close();
                await add(data.character);
                return;
            }
            const data = existing ? {id:stories.value} : await call({action:"start", ticket, ...choice(),
                persona:{name:$("#rpStudioPlayer").value, identity:$("#rpPersona").value},
                location:$("#rpLocation").value, event:$("#rpEvent").value});
            if (!dialog.open || seq !== serial) return;
            if (mode === "local") {
                roleplay.useStudioCard(data.character);
                dialog.close();
                return;
            }
            let chat = chats.find(entry => entry.id === data.id && entry.ticket === ticket);
            if (!chat) {
                const saved = await archive.call({action:"load", ticket, id:data.id});
                if (!dialog.open || seq !== serial || !await verify(ticket) || seq !== serial) return;
                chat = {...saved, ticket};
                chats.unshift(chat);
            }
            if (seq !== serial) return;
            dialog.close();
            $("#rpDialog").close();
            await archive.choose(chat);
        } catch (error) { fail(error, seq); }
        finally { dialog.inert = false; }
    }
    dialog.oncancel = event => { if (dialog.inert) event.preventDefault(); };
    function chooseForStory(chat, add) {
        casting = {chat, add};
        dialog.showModal();
        load();
    }
    $("#rpStudio").onclick = () => { casting = null; dialog.showModal(); load(); };
    $("#rpReload").onclick = () => load();
    $("#rpMoreCards").onclick = () => load(true);
    $("#rpContinue").onclick = () => open(true);
    cards.onchange = select;
    use.onclick = () => open(false);
    return {lock, verify, denied, chooseForStory};
})();
