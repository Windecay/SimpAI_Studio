"use strict";
const imageAPI = (() => {
    const dialog = $("#imageDialog"), settings = $("#imageSettings"), size = $("#imageSize");
    const base = $("#imageBase"), keyField = $("#imageKey"), model = $("#imageModel");
    const protocol = $("#imageProtocol"), remember = $("#imageRemember");
    const save = $("#imageApply"), forget = $("#imageForget"), error = $("#imageError");
    for (const el of dialog.querySelectorAll("h2,span,p,option,button:not(#imageClose)")) el.textContent = t(el.textContent);
    $("#imageClose").ariaLabel = t("Close");
    size.ariaLabel = t("Image size");
    for (const value of ["1024x1024","1024x1536","1536x1024","2048x1024","1024x2048","2048x2048"]) {
        const [w,h] = value.split("x").map(Number);
        const gcd = (a,b) => b ? gcd(b,a%b) : a;
        const d = gcd(w,h);
        size.append(new Option(`${w/d}:${h/d} · ${+(w*h/1e6).toFixed(2)} MP · ${w} × ${h}`, value));
    }
    let serial = 0, profile = {}, owner = null;
    const call = async data => (await request("/image-api", data)).json();
    const messages = {
        image_api_address:"Enter an HTTPS address or a local loopback URL without credentials or query parameters.",
        image_api_invalid:"Check the address, protocol and image model.",
        image_api_key:"Enter a key for this address.",
        image_api_changed:"Image API settings changed. Reopen the panel and preview again.",
        image_api_single:"This provider accepts one reference image.",
        image_api_auth:"The image provider rejected this key.",
        image_api_rejected:"The image provider rejected the request. Check the model and size.",
        image_api_output:"No usable image returned. Check provider history before retrying."
    };
    function show() {
        const configured = !!profile.revision;
        settings.textContent = configured ? profile.model : t("Configure image API");
        settings.title = configured ? `${profile.model} · ${t("Configure image API")}` : settings.textContent;
        settings.disabled = false;
        $("#plan").disabled = !configured;
        $("#creationHint").textContent = t("The prompt and selected images go to the image provider only after confirmation.");
        $("#connection").textContent = configured ? `${new URL(profile.base_url).host} · ${t(profile.remember
            ? "Saved for this local chat" : "This local chat · Until Agent stops")}` : t("Local chat only. Studio account keys stay in Studio.");
    }
    function reset() {
        serial++;
        owner = null;
        profile = {};
        dialog.close();
        keyField.value = base.value = model.value = "";
        settings.textContent = settings.title = "";
        settings.hidden = size.hidden = true;
    }
    async function open() {
        reset();
        const n = serial;
        owner = current;
        settings.hidden = size.hidden = false;
        settings.disabled = true;
        settings.textContent = t("Configure image API");
        $("#creationHint").textContent = "";
        try {
            const data = await call({action:"status",chat:owner.id});
            if (n !== serial || owner !== current) return;
            profile = data;
            show();
        } catch (e) {
            if (n === serial) $("#connection").textContent = t(messages[e.message] || "Unable to read image API settings.");
        }
    }
    settings.onclick = () => {
        if (owner !== current || !owner) return;
        error.textContent = "";
        protocol.value = profile.protocol || "auto";
        base.value = profile.base_url || "";
        model.value = profile.model || "";
        keyField.value = "";
        remember.checked = !!profile.remember;
        forget.hidden = !profile.revision;
        save.disabled = forget.disabled = false;
        base.oninput();
        dialog.showModal();
        (profile.revision ? model : base).focus();
    };
    base.oninput = () => {
        keyField.value = "";
        keyField.placeholder = profile.base_url === base.value.trim().replace(/\/+$/, "") ? t("Leave blank to keep this key") : "";
    };
    dialog.onclose = () => { keyField.value = ""; };
    $("#imageClose").onclick = $("#imageCancel").onclick = () => dialog.close();
    async function apply(action) {
        if (current !== owner || !dialog.open || save.disabled) return;
        if (action === "forget" && !confirm(t("Forget the image API key and settings for this chat?"))) return;
        const n = serial;
        const data = {action,chat:owner.id,revision:profile.revision || ""};
        if (action === "save") Object.assign(data, {base_url:base.value.trim(), protocol:protocol.value,
            key:keyField.value, model:model.value.trim(), remember:remember.checked});
        keyField.value = "";
        save.disabled = forget.disabled = true;
        try {
            const result = await call(data);
            if (n !== serial || current !== owner) return;
            profile = result;
            dialog.close();
            show();
        } catch (e) {
            if (n === serial) error.textContent = t(messages[e.message] || "Could not update image API settings.");
        } finally {
            if (n === serial) save.disabled = forget.disabled = false;
        }
    }
    save.onclick = () => apply("save");
    forget.onclick = () => apply("forget");
    return {open,reset,messages, values:() => ({backend:"cloud",size:size.value,profile_revision:profile.revision})};
})();
