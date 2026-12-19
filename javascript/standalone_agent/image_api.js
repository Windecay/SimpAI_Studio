"use strict";
const imageAPI = (() => {
    const dialog = $("#imageDialog"), settings = $("#imageSettings"), size = $("#imageSize");
    const base = $("#imageBase"), keyField = $("#imageKey"), model = $("#imageModel");
    const protocol = $("#imageProtocol"), remember = $("#imageRemember"), useProxy = $("#imageUseProxy");
    const save = $("#imageApply"), forget = $("#imageForget"), error = $("#imageError");
    for (const el of dialog.querySelectorAll("h2,span,p,option,button:not(#imageClose)")) el.textContent = t(el.textContent);
    $("#imageClose").ariaLabel = t("Close");
    const dimensions = $("#imageDimensions"), ratios = $("#imageRatios"), pixels = $("#imagePixels");
    const resolutionLabel = $("#imageResolutionLabel"), auto = "auto";
    $("#imageRatioLabel").textContent = t("Aspect ratio");
    const shapes = {"2:1":"Wide landscape", "16:9":"Wide screen", "3:2":"Landscape", "1:1":"Square",
        "2:3":"Portrait", "9:16":"Vertical screen", "1:2":"Tall portrait", "7:4":"Landscape", "4:7":"Portrait"};
    let selected = {ratio:auto, resolution:auto};
    function resolutions(ratio) {
        const choices = profile.canvas.choices;
        return ratio === auto ? [...new Set(Object.values(choices).flatMap(row => Object.keys(row)))] : Object.keys(choices[ratio] || {});
    }
    function selectSize(value, persist = false) {
        const policy = profile.canvas;
        selected = typeof value === "object" && value ? value : policy.legacy[value] || {ratio:auto, resolution:auto};
        const {ratio, resolution} = selected, options = resolutions(ratio);
        const valid = (ratio === auto || options.length > 0) && (resolution === auto || options.includes(resolution));
        const tier = policy.mode === "tier";
        resolutionLabel.textContent = t(tier ? "Resolution tier" : "Resolution (MP)");
        ratios.replaceChildren();
        for (const id of [auto, ...Object.keys(policy.choices)]) {
            const button = node("button", "", "image-ratio"), icon = node("span", id === auto ? "A" : "", "image-ratio-icon");
            if (id !== auto) {
                const [w,h] = id.split(":").map(Number), scale = 20 / Math.max(w,h);
                icon.style.width = `${w*scale}px`;
                icon.style.height = `${h*scale}px`;
            }
            icon.setAttribute("aria-hidden", "true");
            button.type = "button";
            button.dataset.ratio = id;
            button.disabled = id !== auto && !resolutions(id).length;
            const label = id === auto ? t("Auto") : `${t(shapes[id])} ${id}`;
            button.ariaLabel = label;
            button.title = button.disabled ? `${label} · ${t("This image model does not offer this size.")}` : label;
            button.setAttribute("aria-pressed", String(id === ratio));
            button.append(icon, node("span", id === auto ? t("Auto") : id));
            button.onclick = () => {
                const next = resolutions(id);
                selectSize({ratio:id, resolution:next.includes(resolution) ? resolution : auto}, true);
                ratios.querySelector(`[data-ratio="${id}"]`)?.focus();
            };
            ratios.append(button);
        }
        const label = id => id === auto ? t("Auto · Agent chooses") : id === "default" ? t("Provider default") : id;
        size.replaceChildren(...[auto, ...options].map(id => new Option(label(id), id)));
        if (resolution !== auto && !options.includes(resolution)) {
            const option = new Option(label(resolution), resolution);
            option.disabled = true;
            size.append(option);
        }
        size.value = resolution;
        const exact = policy.choices[ratio]?.[resolution];
        const [w,h] = exact ? exact.split("x").map(Number) : [];
        pixels.textContent = !valid ? t("This image model does not offer this size.") : exact ?
            `${w} × ${h} · ${+(w*h/1e6).toFixed(2)} MP` : ratio === auto || resolution === auto ? t("Set in draft") : t("Provider-sized");
        pixels.title = policy.mode === "compatible" ? t("The provider may restrict these sizes.") : "";
        if (persist && owner === current) {
            current.image_size = selected;
            if (!current.roleplay && !current.ticket) archive.save(current);
        }
        dimensions.dataset.valid = String(valid);
        window.syncImageDraftButton?.();
    }
    size.onchange = () => selectSize({ratio:selected.ratio, resolution:size.value}, true);
    const fetchModels = $("#imageFetchModels"), choices = $("#imageModelChoices"), modelsStatus = $("#imageModelsStatus");
    choices.ariaLabel = t(choices.ariaLabel);
    let serial = 0, modelQuery = 0, profile = {}, owner = null;
    function clearModels() {
        modelQuery++;
        fetchModels.disabled = false;
        choices.hidden = true;
        choices.replaceChildren();
        modelsStatus.textContent = "";
    }
    const call = async data => (await request("/image-api", data)).json();
    const messages = {
        image_api_address:"Enter an HTTPS address or a local loopback URL without credentials or query parameters.",
        image_api_invalid:"Check the address, protocol and image model.",
        image_api_key:"Enter a key for this address.",
        image_api_changed:"Image API settings changed. Reopen the panel and preview again.",
        image_api_single:"This provider accepts one reference image.",
        image_api_canvas_invalid:"Agent did not return a supported canvas. Retry, or choose a ratio and resolution in Create.",
        image_api_auth:"The image provider rejected this key.",
        image_api_models_timeout:"Connection to the image provider timed out. Check your network or enable the system proxy if configured.",
        image_api_models_proxy:"Could not connect through the system proxy. Check its settings.",
        image_api_models_network:"Could not connect to the image provider. Check your network and proxy settings.",
        image_api_models_tls:"Could not verify the image provider's TLS certificate.",
        image_api_models_rejected:"The provider rejected the model list request. Check whether this address supports model listing.",
        image_api_models_invalid:"The provider returned an invalid model list. Enter the model ID manually.",
        image_api_rejected:"The image provider rejected the request. Check the model and size.",
        image_api_output:"No usable image returned. Check provider history before retrying."
    };
    function show() {
        const configured = !!profile.revision;
        settings.textContent = configured ? profile.model : t("Configure image API");
        settings.title = settings.ariaLabel = configured ? `${profile.model} · ${t("Configure image API")}` : settings.textContent;
        settings.disabled = false;
        dimensions.hidden = !configured;
        if (configured) selectSize(owner.image_size);
        window.syncImageDraftButton?.();
        window.syncImageService?.();
        $("#creationHint").textContent = t(configured
            ? "Describe the image below. Review the draft in chat before generating, unless you enabled automatic generation."
            : "Configure your image API to create images in this chat.");
        $("#creationGuide").textContent = t(configured && !owner.roleplay
            ? "You can close this panel and ask for an image directly in this chat."
            : "Direct Image API works without Studio or ComfyD.");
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
        settings.hidden = dimensions.hidden = true;
    }
    async function open() {
        reset();
        const n = serial;
        owner = current;
        settings.hidden = false;
        settings.disabled = true;
        settings.ariaLabel = settings.textContent = t("Configure image API");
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
        useProxy.checked = !!profile.use_proxy;
        forget.hidden = !profile.revision;
        save.disabled = forget.disabled = false;
        base.oninput();
        dialog.showModal();
        (profile.revision ? model : base).focus();
    };
    base.oninput = () => {
        clearModels();
        keyField.value = "";
        keyField.placeholder = profile.base_url === base.value.trim().replace(/\/+$/, "") ? t("Leave blank to keep this key") : "";
    };
    keyField.oninput = protocol.onchange = useProxy.onchange = clearModels;
    dialog.onclose = () => { if (!dialog.open) { keyField.value = ""; clearModels(); } };
    $("#imageClose").onclick = $("#imageCancel").onclick = () => dialog.close();
    fetchModels.onclick = async () => {
        if (current !== owner || !dialog.open || save.disabled) return;
        clearModels();
        error.textContent = "";
        const n = modelQuery;
        const activeQuery = () => n === modelQuery && owner === current && dialog.open;
        fetchModels.disabled = true;
        modelsStatus.textContent = t("Fetching model list…");
        try {
            const {models} = await call({action:"models", chat:owner.id, revision:profile.revision || "",
                base_url:base.value.trim(), protocol:protocol.value, model:model.value.trim(), key:keyField.value,
                use_proxy:useProxy.checked});
            if (!activeQuery()) return;
            if (!models.length) {
                modelsStatus.textContent = t("No model candidates returned. Enter the model ID manually.");
                return;
            }
            choices.append(new Option(t("Select an upstream model"), ""), ...models.map(id => new Option(id, id)));
            choices.value = models.includes(model.value.trim()) ? model.value.trim() : "";
            choices.hidden = false;
            modelsStatus.textContent = "";
        } catch (e) {
            if (activeQuery()) modelsStatus.textContent = t(messages[e.message] ||
                "Could not fetch the model list. Check the address and protocol, or enter the model ID manually.");
        } finally {
            if (activeQuery()) fetchModels.disabled = false;
        }
    };
    choices.onchange = () => { if (choices.value) model.value = choices.value; };
    model.oninput = () => { choices.value = ""; };
    async function apply(action) {
        if (current !== owner || !dialog.open || save.disabled) return;
        if (action === "forget" && !confirm(t("Forget the image API key and settings for this chat?"))) return;
        const n = serial;
        const data = {action,chat:owner.id,revision:profile.revision || ""};
        if (action === "save") Object.assign(data, {base_url:base.value.trim(), protocol:protocol.value,
            key:keyField.value, model:model.value.trim(), remember:remember.checked, use_proxy:useProxy.checked});
        keyField.value = "";
        save.disabled = forget.disabled = true;
        try {
            const result = await call(data);
            if (n !== serial || current !== owner) return;
            profile = result;
            if (!owner.roleplay && !owner.ticket) {
                owner.direct_image = action === "save";
                archive.save(owner);
            }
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
    return {open,reset,messages, configured:() => owner === current && !!profile.revision,
        ready:() => owner === current && !!profile.revision && dimensions.dataset.valid === "true",
        values:() => ({backend:"cloud",size:selected,profile_revision:profile.revision})};
})();
