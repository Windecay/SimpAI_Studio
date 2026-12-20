(function initSimpleAIPromptActions() {
    if (window.__simpleaiPromptActionsLoaded) return;
    window.__simpleaiPromptActionsLoaded = true;

    let modal = null;
    let toast = null;
    let boundButton = null;
    let regionalPromptButton = null;
    let regionalPromptField = null;
    let regionalPromptObserver = null;
    let regionalPromptFrame = 0;
    let pending = false;
    let pendingActionId = "";
    let pendingAgentService = null;
    let previousPrompt = "";
    let lastFocused = null;
    let activePromptField = null;
    let pendingPromptField = null;
    let pendingDirectRequest = null;
    let promptActionSpinnerTimer = 0;
    const promptActionReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let lastAppliedPromptField = null;
    let lastAppliedHistory = null;
    let mainPromptHistory = null;
    const promptHistories = new WeakMap();
    const PROMPT_HISTORY_LIMIT = 100;
    let presetPromptAgentHint = null;
    let presetPromptAgentHintRetryTimer = 0;
    let presetPromptAgentHintInitialSyncTimer = 0;
    let presetPromptAgentHintRepositionFrame = 0;
    let presetPromptAgentHintResizeObserver = null;
    let presetPromptAgentHintMutationObserver = null;
    let presetPromptAgentHintObservedAnchor = null;
    let presetPromptAgentHintAutoHideTimer = 0;
    let presetPromptAgentHintDismissedForPage = false;
    const PRESET_PROMPT_AGENT_HINT_AUTO_HIDE_MS = 10000;

    function catalogItems() {
        const catalog = window.SimpAIPromptActionCatalog;
        return Array.isArray(catalog?.items) ? catalog.items : [];
    }

    function paramsSource() {
        return window.simpleaiTopbarSystemParams
            || (typeof topbarLastSystemParams !== "undefined" ? topbarLastSystemParams : null)
            || {};
    }

    function currentLang() {
        const params = paramsSource();
        const lang = String(params.__lang || params.state?.__lang || window.locale_lang || "").toLowerCase();
        return lang.startsWith("en") ? "en" : "cn";
    }

    function text(en, cn) {
        return currentLang() === "en" ? (en || cn || "") : (cn || en || "");
    }

    function rootById(id) {
        return typeof getGradioRootById === "function" ? getGradioRootById(id) : document.getElementById(id);
    }

    function fieldById(id) {
        return rootById(id)?.querySelector?.("textarea, input") || null;
    }

    function readField(id) {
        return String(fieldById(id)?.value || "");
    }

    function setField(id, value) {
        if (typeof setGradioTextboxValue === "function" && setGradioTextboxValue(id, value)) return true;
        const field = fieldById(id);
        if (!field) return false;
        field.value = value;
        field.dispatchEvent(new Event("input", { bubbles: true }));
        field.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
    }

    function promptButton() {
        const root = rootById("super_prompter_button");
        if (!root) return null;
        return root.matches?.("button") ? root : root.querySelector?.("button");
    }

    function directorModeEnabled() {
        const root = rootById("scene_director_enabled");
        return !!root?.querySelector?.('input[type="checkbox"]')?.checked;
    }

    function activeDirectorPromptField() {
        if (!directorModeEnabled()) return null;
        const editor = rootById("scene_director_editor_root") || document.querySelector("#scene_director_editor_root");
        return editor?.querySelector?.('.scene-director-shot.is-active-shot [data-scene-director-field="prompt"]')
            || editor?.querySelector?.('[data-scene-director-shot][aria-current="true"] [data-scene-director-field="prompt"]')
            || null;
    }

    function defaultPromptField() {
        return activeDirectorPromptField() || fieldById("positive_prompt");
    }

    function usablePromptField(field) {
        if (!field || !field.isConnected) return null;
        if (field.matches?.('[data-scene-director-field="prompt"]') && !directorModeEnabled()) return null;
        return field;
    }

    function promptField(field = null) {
        return usablePromptField(field) || defaultPromptField();
    }

    function setPromptFieldValue(field, value) {
        const target = usablePromptField(field);
        if (!target) return false;
        if (target === fieldById("positive_prompt")) return setField("positive_prompt", value);
        target.value = String(value ?? "");
        target.dispatchEvent(new Event("input", { bubbles: true }));
        target.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
    }

    function promptSnapshot(field) {
        return {
            value: String(field.value ?? ""),
            start: field.selectionStart ?? 0,
            end: field.selectionEnd ?? 0,
            scrollTop: field.scrollTop || 0,
        };
    }

    function promptHistory(field, create = false) {
        if (!usablePromptField(field)) return null;
        const main = field === fieldById("positive_prompt");
        const context = String(paramsSource().__preset || paramsSource().preset || "");
        let history = main ? mainPromptHistory : promptHistories.get(field);
        if (history?.context !== context) history = null;
        if (!history && create) {
            history = { context, entries: [promptSnapshot(field)], index: 0, applying: false, composing: false };
            if (main) mainPromptHistory = history;
            else promptHistories.set(field, history);
        }
        return history;
    }

    function rememberPrompt(field, history, inputType = "") {
        if (!history || history.applying || history.composing) return;
        const snapshot = promptSnapshot(field);
        const current = history.entries[history.index];
        if (current.value === snapshot.value) return;
        const now = Date.now();
        const typing = ["insertText", "deleteContentBackward", "deleteContentForward"].includes(inputType);
        const group = typing && history.editType === inputType && now - history.editTime < 800
            && history.index === history.entries.length - 1 && history.index > 0
            && history.beforeInput?.value === current.value
            && history.beforeInput.start === current.start && history.beforeInput.end === current.end;
        history.entries.splice(history.index + 1);
        if (group) history.entries[history.index] = snapshot;
        else {
            if (history.beforeInput?.value === current.value) history.entries[history.index] = history.beforeInput;
            history.entries.push(snapshot);
            if (history.entries.length > PROMPT_HISTORY_LIMIT) history.entries.shift();
            history.index = history.entries.length - 1;
        }
        history.beforeInput = null;
        history.editType = typing ? inputType : "";
        history.editTime = now;
    }

    function toastPromptField() {
        if (usablePromptField(lastAppliedPromptField)) return lastAppliedPromptField;
        // The main Gradio textbox can be remounted without changing its editing context.
        if (lastAppliedHistory && lastAppliedHistory === mainPromptHistory) return fieldById("positive_prompt");
        return null;
    }

    function historyAvailability(field, expectedHistory = null) {
        const history = promptHistory(field);
        if (!history || (expectedHistory && expectedHistory !== history) || history.composing) {
            return { undo: false, redo: false };
        }
        const changed = String(field.value ?? "") !== history.entries[history.index].value;
        return { undo: changed || history.index > 0, redo: !changed && history.index < history.entries.length - 1 };
    }

    function updatePromptHistoryControls() {
        const groups = [
            { node: modal, state: historyAvailability(promptField(activePromptField)), attribute: "data-prompt-action" },
            { node: toast, state: historyAvailability(toastPromptField(), lastAppliedHistory), attribute: "data-role" },
        ];
        for (const { node, state, attribute } of groups) {
            for (const action of ["undo", "redo"]) {
                const button = node?.querySelector(`[${attribute}="${action}"]`);
                if (!button) continue;
                const label = action === "undo" ? text("Undo prompt change", "撤销提示词修改") : text("Redo prompt change", "重做提示词修改");
                button.disabled = !state[action];
                button.title = label;
                button.setAttribute("aria-label", label);
            }
        }
    }

    function restorePromptHistory(field, direction, expectedHistory = null) {
        const history = promptHistory(field);
        if (!history || history.composing || (expectedHistory && history !== expectedHistory)) return false;
        rememberPrompt(field, history);
        const index = history.index + direction;
        if (index < 0 || index >= history.entries.length) return false;
        const snapshot = history.entries[index];
        history.applying = true;
        try {
            if (!setPromptFieldValue(field, snapshot.value)) return false;
            history.index = index;
            history.editType = "";
            history.beforeInput = null;
            field.setSelectionRange?.(snapshot.start, snapshot.end);
            field.scrollTop = snapshot.scrollTop;
        } finally {
            history.applying = false;
        }
        if (typeof syncPositivePromptMetaState === "function") {
            try { syncPositivePromptMetaState(); } catch (error) {}
        }
        if (toast?.classList.contains("is-open") && history === lastAppliedHistory) {
            toast.querySelector('[data-role="message"]').textContent = direction < 0
                ? text("Prompt change undone", "已撤销提示词修改")
                : text("Prompt change redone", "已重做提示词修改");
        }
        updatePromptHistoryControls();
        return true;
    }

    function handlePromptHistoryKeydown(event) {
        if (event.defaultPrevented || event.isComposing || event.altKey || !(event.ctrlKey || event.metaKey)) return;
        const key = String(event.key || "").toLowerCase();
        if (key !== "z" && key !== "y") return;
        const field = event.target;
        const history = promptHistory(field);
        if (!history || history.composing || field.readOnly || field.disabled) return;
        // Once an assistant write occurs, native undo no longer contains a coherent timeline.
        event.preventDefault();
        event.stopPropagation();
        restorePromptHistory(field, key === "y" || event.shiftKey ? 1 : -1);
    }

    document.addEventListener("keydown", handlePromptHistoryKeydown, true);
    document.addEventListener("beforeinput", (event) => {
        const history = promptHistory(event.target);
        if (!history || history.applying) return;
        if (event.inputType === "historyUndo" || event.inputType === "historyRedo") {
            if (!event.cancelable || history.composing || event.target.readOnly || event.target.disabled) return;
            event.preventDefault();
            restorePromptHistory(event.target, event.inputType === "historyRedo" ? 1 : -1);
            return;
        }
        history.beforeInput = promptSnapshot(event.target);
    }, true);
    document.addEventListener("compositionstart", (event) => {
        const history = promptHistory(event.target);
        if (history) history.composing = true;
    }, true);
    document.addEventListener("compositionend", (event) => {
        const history = promptHistory(event.target);
        if (!history) return;
        history.composing = false;
        rememberPrompt(event.target, history);
        updatePromptHistoryControls();
    }, true);
    document.addEventListener("input", (event) => {
        const history = promptHistory(event.target);
        if (!history || history.applying || event.isComposing) return;
        rememberPrompt(event.target, history, event.inputType);
        updatePromptHistoryControls();
    }, true);

    function currentPrompt() {
        return String(promptField(activePromptField)?.value || "");
    }

    function promptAgentRequired(params = paramsSource()) {
        if (params && typeof params === "object"
            && (params.__prompt_agent_required === true
                || params.__prompt_agent_required === "true"
                || params.prompt_agent_required === true
                || params.prompt_agent_required === "true")) return true;
        const prompts = currentSceneFrontend(params).multimodal_prompt;
        if (typeof prompts === "string") return !!prompts.trim();
        if (!prompts || typeof prompts !== "object") return false;
        const theme = String(params?.__scene_theme || params?.scene_theme || "").trim();
        if (theme && Object.prototype.hasOwnProperty.call(prompts, theme)) return !!String(prompts[theme] || "").trim();
        return Object.values(prompts).some((value) => !!String(value || "").trim());
    }

    function presetPromptAgentName(params = paramsSource()) {
        return String(params?.__preset || params?.preset || "").trim();
    }

    function cancelPresetPromptAgentHintInitialSync() {
        window.clearTimeout(presetPromptAgentHintInitialSyncTimer);
        presetPromptAgentHintInitialSyncTimer = 0;
    }

    function cancelPresetPromptAgentHintAutoHide() {
        window.clearTimeout(presetPromptAgentHintAutoHideTimer);
        presetPromptAgentHintAutoHideTimer = 0;
    }

    function schedulePresetPromptAgentHintAutoHide(preset) {
        cancelPresetPromptAgentHintAutoHide();
        presetPromptAgentHintAutoHideTimer = window.setTimeout(() => {
            presetPromptAgentHintAutoHideTimer = 0;
            const hint = presetPromptAgentHint;
            if (!hint?.classList.contains("is-open") || hint.dataset.preset !== preset) return;
            hidePresetPromptAgentHint();
        }, PRESET_PROMPT_AGENT_HINT_AUTO_HIDE_MS);
    }

    function cancelPresetPromptAgentHintReposition() {
        const frame = presetPromptAgentHintRepositionFrame;
        if (!frame) return;
        window.cancelAnimationFrame?.(frame);
        window.clearTimeout(frame);
        presetPromptAgentHintRepositionFrame = 0;
    }

    function disconnectPresetPromptAgentHintObservers() {
        presetPromptAgentHintResizeObserver?.disconnect?.();
        presetPromptAgentHintMutationObserver?.disconnect?.();
        presetPromptAgentHintResizeObserver = null;
        presetPromptAgentHintMutationObserver = null;
        presetPromptAgentHintObservedAnchor = null;
    }

    function dismissPresetPromptAgentHint() {
        presetPromptAgentHintDismissedForPage = true;
        cancelPresetPromptAgentHintInitialSync();
        hidePresetPromptAgentHint();
    }

    function repositionPresetPromptAgentHint() {
        const hint = presetPromptAgentHint;
        if (!hint?.classList.contains("is-open")) return;
        const button = promptButton();
        if (!button) return;
        positionPresetPromptAgentHint(button, hint);
    }

    function schedulePresetPromptAgentHintReposition() {
        if (!presetPromptAgentHint?.classList.contains("is-open")) return;
        if (presetPromptAgentHintRepositionFrame) return;
        const update = () => {
            presetPromptAgentHintRepositionFrame = 0;
            repositionPresetPromptAgentHint();
        };
        if (typeof window.requestAnimationFrame === "function") {
            presetPromptAgentHintRepositionFrame = window.requestAnimationFrame(update);
        } else {
            presetPromptAgentHintRepositionFrame = window.setTimeout(update, 16);
        }
    }

    function observePresetPromptAgentHintAnchor(button) {
        if (!button) return;
        const anchor = button.closest?.("#prompt_action_row") || button.parentElement || button;
        if (anchor === presetPromptAgentHintObservedAnchor
            && (presetPromptAgentHintResizeObserver || presetPromptAgentHintMutationObserver)) {
            return;
        }
        disconnectPresetPromptAgentHintObservers();
        presetPromptAgentHintObservedAnchor = anchor;

        if (typeof ResizeObserver === "function") {
            const observed = [button, anchor, anchor.parentElement].filter(
                (element, index, list) => element && list.indexOf(element) === index,
            );
            presetPromptAgentHintResizeObserver = new ResizeObserver(() => {
                schedulePresetPromptAgentHintReposition();
            });
            observed.forEach((element) => presetPromptAgentHintResizeObserver.observe(element));
        }
        if (typeof MutationObserver === "function" && anchor) {
            presetPromptAgentHintMutationObserver = new MutationObserver(() => {
                schedulePresetPromptAgentHintReposition();
            });
            presetPromptAgentHintMutationObserver.observe(anchor, {
                attributes: true,
                attributeFilter: ["class", "style", "hidden", "aria-hidden"],
                childList: true,
                subtree: true,
            });
        }
    }

    function schedulePresetPromptAgentHintInitialSync(attempt = 0) {
        cancelPresetPromptAgentHintInitialSync();
        if (attempt > 12) return;
        const delay = attempt === 0 ? 0 : Math.min(120 + attempt * 180, 800);
        presetPromptAgentHintInitialSyncTimer = window.setTimeout(() => {
            presetPromptAgentHintInitialSyncTimer = 0;
            const params = paramsSource();
            if (promptAgentRequired(params) && promptButton() && presetPromptAgentName(params)) {
                syncPresetPromptAgentHint(params);
                return;
            }
            schedulePresetPromptAgentHintInitialSync(attempt + 1);
        }, delay);
    }

    function ensurePresetPromptAgentHint() {
        if (presetPromptAgentHint?.isConnected) {
            return presetPromptAgentHint;
        }
        const host = document.body || document.documentElement;
        if (!host) return null;
        presetPromptAgentHint = document.createElement("div");
        presetPromptAgentHint.id = "simpleai_prompt_agent_hint";
        presetPromptAgentHint.className = "simpleai-prompt-agent-hint";
        presetPromptAgentHint.hidden = true;
        presetPromptAgentHint.setAttribute("role", "status");
        presetPromptAgentHint.innerHTML = `
            <span class="simpleai-prompt-agent-hint-icon" aria-hidden="true"><i class="fa-solid fa-wand-magic-sparkles"></i></span>
            <span class="simpleai-prompt-agent-hint-message" data-role="message"></span>
            <button type="button" class="simpleai-prompt-agent-hint-close" data-role="close" aria-label="Close">
                <i class="fa-solid fa-xmark"></i>
            </button>`;
        presetPromptAgentHint.querySelector('[data-role="close"]')?.addEventListener("click", (event) => {
            event.preventDefault();
            event.stopPropagation();
            dismissPresetPromptAgentHint();
        });
        host.appendChild(presetPromptAgentHint);
        return presetPromptAgentHint;
    }

    function hidePresetPromptAgentHint() {
        window.clearTimeout(presetPromptAgentHintRetryTimer);
        presetPromptAgentHintRetryTimer = 0;
        cancelPresetPromptAgentHintAutoHide();
        cancelPresetPromptAgentHintReposition();
        disconnectPresetPromptAgentHintObservers();
        if (!presetPromptAgentHint) return;
        presetPromptAgentHint.classList.remove("is-open");
        presetPromptAgentHint.hidden = true;
        presetPromptAgentHint.removeAttribute("data-preset");
    }

    function positionPresetPromptAgentHint(button, hint) {
        if (!button || !hint || !hint.classList.contains("is-open")) return;
        const buttonRect = button.getBoundingClientRect?.();
        if (!buttonRect) return;

        const margin = 10;
        const gap = 9;
        hint.style.visibility = "hidden";
        const hintRect = hint.getBoundingClientRect?.();
        const hintWidth = Number(hintRect?.width || 280);
        const hintHeight = Number(hintRect?.height || 60);
        const viewportWidth = Math.max(Number(window.innerWidth || 0), hintWidth + margin * 2);
        const viewportHeight = Math.max(Number(window.innerHeight || 0), hintHeight + margin * 2);
        const buttonCenter = buttonRect.left + buttonRect.width / 2;
        const left = Math.max(
            margin,
            Math.min(viewportWidth - margin - hintWidth, buttonCenter - hintWidth / 2),
        );
        const belowTop = buttonRect.bottom + gap;
        const aboveTop = buttonRect.top - gap - hintHeight;
        const placeBelow = belowTop + hintHeight <= viewportHeight - margin || aboveTop < margin;
        const top = placeBelow ? belowTop : aboveTop;
        const arrowLeft = Math.max(16, Math.min(hintWidth - 16, buttonCenter - left));

        hint.dataset.placement = placeBelow ? "below" : "above";
        hint.style.left = `${left}px`;
        hint.style.top = `${Math.max(margin, top)}px`;
        hint.style.setProperty("--sai-prompt-agent-hint-arrow-left", `${arrowLeft}px`);
        hint.style.visibility = "";
    }

    function showPresetPromptAgentHint(params, attempt = 0) {
        if (!promptAgentRequired(params) || presetPromptAgentHintDismissedForPage) {
            hidePresetPromptAgentHint();
            return;
        }
        const preset = presetPromptAgentName(params);
        if (!preset) {
            hidePresetPromptAgentHint();
            return;
        }
        const button = promptButton();
        if (!button) {
            if (attempt < 12) {
                window.clearTimeout(presetPromptAgentHintRetryTimer);
                presetPromptAgentHintRetryTimer = window.setTimeout(
                    () => showPresetPromptAgentHint(params, attempt + 1),
                    Math.min(80 + attempt * 80, 500),
                );
            }
            return;
        }

        const hint = ensurePresetPromptAgentHint();
        if (!hint) return;
        const wasOpenForPreset = hint.classList.contains("is-open") && hint.dataset.preset === preset;
        const hintText = "This preset works better with a detailed prompt. Click Prompt Tools and choose Smart Expand.";
        const message = currentLang() === "en" ? hintText : (window.localization?.[hintText] || hintText);
        const messageNode = hint.querySelector('[data-role="message"]');
        if (messageNode) messageNode.textContent = message;
        const close = hint.querySelector('[data-role="close"]');
        if (close) close.setAttribute("aria-label", text("Close", "关闭"));
        hint.dataset.preset = preset;
        hint.setAttribute("aria-label", message);
        hint.hidden = false;
        hint.classList.add("is-open");
        observePresetPromptAgentHintAnchor(button);
        positionPresetPromptAgentHint(button, hint);
        schedulePresetPromptAgentHintReposition();
        if (!wasOpenForPreset) schedulePresetPromptAgentHintAutoHide(preset);
        window.requestAnimationFrame?.(() => {
            if (hint.classList.contains("is-open") && hint.dataset.preset === preset) {
                positionPresetPromptAgentHint(promptButton(), hint);
            }
        });

    }

    function syncPresetPromptAgentHint(params = paramsSource()) {
        const source = params && typeof params === "object" ? params : paramsSource();
        showPresetPromptAgentHint(source);
    }

    function handlePresetSystemParamsUpdated(event) {
        const detail = event?.detail && typeof event.detail === "object" ? event.detail : null;
        bindRegionalPromptButton(detail || paramsSource());
        syncPresetPromptAgentHint(detail || paramsSource());
    }

    function handlePresetNavigationCompleted(event) {
        const detail = event?.detail && typeof event.detail === "object" ? event.detail : {};
        const currentPreset = presetPromptAgentName();
        const completedPreset = String(detail.preset || "").trim();
        if (completedPreset && currentPreset && completedPreset !== currentPreset) return;
        window.setTimeout(() => {
            const latestParams = paramsSource();
            const latestPreset = presetPromptAgentName(latestParams);
            if (completedPreset && latestPreset && completedPreset !== latestPreset) {
                hidePresetPromptAgentHint();
                return;
            }
            bindRegionalPromptButton(latestParams);
            syncPresetPromptAgentHint(latestParams);
        }, 80);
    }

    function handleWorkspaceRestored() {
        window.setTimeout(() => schedulePresetPromptAgentHintInitialSync(), 80);
    }

    function handlePresetPromptAgentHintViewportChange() {
        schedulePresetPromptAgentHintReposition();
    }

    function presetNavigationButtonFromEvent(event) {
        const target = event?.target;
        const candidate = target?.closest?.('[id^="bar"]');
        if (!candidate || !/^bar\d+$/.test(String(candidate.id || ""))) return null;
        return candidate.matches?.("button") ? candidate : candidate.querySelector?.("button");
    }

    function presetNameFromNavigationButton(button) {
        return String(
            button?.getAttribute?.("data-original-text")
            || button?.querySelector?.("[data-original-text]")?.getAttribute?.("data-original-text")
            || button?.textContent
            || "",
        ).replace(/\s*\u2B07\s*$/, "").trim();
    }

    function handlePresetNavigationButtonClick(event) {
        const button = presetNavigationButtonFromEvent(event);
        const requestedPreset = presetNameFromNavigationButton(button);
        if (!requestedPreset) return;
        const syncWhenSelected = () => {
            const latestParams = paramsSource();
            if (presetPromptAgentName(latestParams) !== requestedPreset) return;
            syncPresetPromptAgentHint(latestParams);
        };
        window.setTimeout(syncWhenSelected, 100);
        window.setTimeout(syncWhenSelected, 600);
    }

    function isSceneMode() {
        const params = paramsSource();
        if (params && typeof params === "object" && Object.prototype.hasOwnProperty.call(params, "__is_scene_frontend")) {
            return !!params.__is_scene_frontend;
        }
        if (document.documentElement?.classList?.contains("simpai-scene-frontend")) return true;
        const panel = rootById("scene_panel");
        if (!panel) return false;
        const style = window.getComputedStyle(panel);
        return style.display !== "none" && style.visibility !== "hidden" && panel.offsetParent !== null;
    }

    function isVlmEnabled() {
        if (typeof getGradioCheckboxById === "function") {
            const input = getGradioCheckboxById("vlm_checkbox");
            if (input) return !!input.checked;
        }
        const root = rootById("vlm_checkbox");
        const input = root?.querySelector?.('input[type="checkbox"]');
        return input ? !!input.checked : true;
    }

    function isGenerationActive() {
        const visible = (id) => {
            const root = rootById(id);
            if (!root) return false;
            if (typeof elementIsVisible === "function") return elementIsVisible(root);
            return root.offsetParent !== null;
        };
        return visible("skip_button") || visible("stop_button");
    }

    function videoSlotAvailable(slot) {
        const key = String(slot || "").trim();
        if (!key) return false;
        if (key === "scene_video" && readField("scene_video_first_frame_path").trim()) return true;
        const root = rootById(key);
        if (!root) return false;
        const video = root.querySelector?.("video");
        const sources = [
            video?.currentSrc,
            video?.src,
            video?.getAttribute?.("src"),
            ...Array.from(root.querySelectorAll?.("video source") || []).map((source) => source?.src || source?.getAttribute?.("src")),
        ].map((value) => String(value || "").trim()).filter(Boolean);
        if (sources.some((value) => !/^(about:blank|data:,)$/.test(value))) return true;

        // Gradio may expose the selected file before the compressed preview has
        // been written back to the component. Treat that state as available so
        // the prompt action does not silently fall back to an older media value.
        const fileInput = root.querySelector?.('input[type="file"]');
        if (fileInput?.files?.length) return true;
        return !!root.querySelector?.(".file-preview-holder, [data-testid^='file-preview']");
    }

    function videoSlotEnabled(slot) {
        const key = String(slot || "").trim();
        if (!key) return false;
        if (!isSceneMode()) return key === "scene_video";
        const params = paramsSource();
        const sceneFrontend = currentSceneFrontend(params);
        const hasResolvedHidden = Object.prototype.hasOwnProperty.call(params, "__scene_disvisible");
        const hidden = sceneList(hasResolvedHidden ? params.__scene_disvisible : sceneFrontend.disvisible);
        return !hidden.has(key);
    }

    function preferredVideoSlot() {
        const reference2Available = videoSlotEnabled("scene_reference_video2") && videoSlotAvailable("scene_reference_video2");
        const referenceAvailable = videoSlotEnabled("scene_reference_video") && videoSlotAvailable("scene_reference_video");
        const mainAvailable = videoSlotEnabled("scene_video") && videoSlotAvailable("scene_video");
        const compiler = currentPromptCompiler();
        if (reference2Available && /minimax[_\s-]*h3/i.test(compiler) && /ref2va|r2v|reference/i.test(compiler)) {
            return "scene_reference_video2";
        }
        if (referenceAvailable && /minimax[_\s-]*h3/i.test(compiler) && /ref2va|r2v|reference/i.test(compiler)) {
            return "scene_reference_video";
        }
        if (mainAvailable) return "scene_video";
        if (referenceAvailable) return "scene_reference_video";
        if (reference2Available) return "scene_reference_video2";
        return "";
    }

    function mainVideoAvailable() {
        return !!preferredVideoSlot();
    }

    function videoContextLabel(slot) {
        return slot === "scene_reference_video" || slot === "scene_reference_video2"
            ? text(
                "Use the reference video for visual expansion",
                "扩写时读取参考视频",
            )
            : text(
                "Use the main video for visual expansion",
                "扩写时读取主要传入视频",
            );
    }

    function currentSceneFrontend(params = paramsSource()) {
        const data = params && typeof params === "object" ? params : {};
        const prepared = data.__preset_prepared;
        const preparedScene = prepared?.engine?.scene_frontend;
        const currentPreset = String(data.__preset || data.preset || "").trim();
        const preparedPreset = String(prepared?.preset || "").trim();
        if (preparedScene && typeof preparedScene === "object"
                && currentPreset && preparedPreset && currentPreset === preparedPreset) {
            return preparedScene;
        }
        const candidates = [
            data.scene_frontend,
            preparedScene,
            prepared?.default_engine?.scene_frontend,
            data.default_engine?.scene_frontend,
        ];
        return candidates.find((value) => value && typeof value === "object") || {};
    }

    function currentPromptCompiler() {
        const params = paramsSource();
        const sceneFrontend = currentSceneFrontend(params);
        const theme = String(params.__scene_theme || params.scene_theme || "").trim();
        const raw = sceneFrontend.prompt_compiler;
        if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            if (theme && Object.prototype.hasOwnProperty.call(raw, theme)) return String(raw[theme] || "");
            if (raw.id || raw.compiler || raw.name) return JSON.stringify(raw);
            const firstKey = Object.keys(raw).find((key) => raw[key] !== undefined && raw[key] !== null && raw[key] !== "");
            return firstKey ? String(raw[firstKey] || "") : "";
        }
        return String(raw || "");
    }

    function usesMiniMaxH3PromptCompiler() {
        return /minimax[_\s-]*h3/i.test(currentPromptCompiler());
    }

    function sceneList(value) {
        const items = Array.isArray(value) ? value : String(value || "").split(",");
        return new Set(items.map((item) => String(item || "").trim()).filter(Boolean));
    }

    function presetAcceptsMainVideo() {
        if (!isSceneMode()) return false;
        const params = paramsSource();
        const sceneFrontend = currentSceneFrontend(params);
        const hasResolvedHidden = Object.prototype.hasOwnProperty.call(params, "__scene_disvisible");
        const hidden = sceneList(hasResolvedHidden ? params.__scene_disvisible : sceneFrontend.disvisible);
        if (hidden.has("scene_video") && hidden.has("scene_reference_video") && hidden.has("scene_reference_video2")) return false;

        const theme = String(params.__scene_theme || params.scene_theme || "").trim();
        const rawCapability = sceneFrontend.director_capability;
        const capability = rawCapability && typeof rawCapability === "object" && !Object.prototype.hasOwnProperty.call(rawCapability, "video_policy")
            ? rawCapability[theme]
            : rawCapability;
        return String(capability?.video_policy || "").trim().toLowerCase() !== "forbidden";
    }

    function mainVideoContextAvailable() {
        return presetAcceptsMainVideo() && mainVideoAvailable();
    }

    function currentContextText() {
        const params = paramsSource();
        const preset = String(params.__preset || params.preset || "").trim();
        const theme = String(params.__scene_theme || params.scene_theme || "").trim();
        const mode = isSceneMode() ? text("Scene mode", "场景模式") : text("Classic mode", "经典模式");
        return [mode, preset, theme].filter(Boolean).join(" · ");
    }

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;",
        })[ch]);
    }

    function actionLabel(item) {
        return currentLang() === "en" ? (item.label_en || item.label_cn || item.id) : (item.label_cn || item.label_en || item.id);
    }

    function actionDescription(item) {
        return currentLang() === "en"
            ? (item.description_en || item.description_cn || "")
            : (item.description_cn || item.description_en || "");
    }

    function actionAvailability(item) {
        const mode = isSceneMode() ? "scene" : "classic";
        if (Array.isArray(item.modes) && !item.modes.includes(mode)) {
            return { enabled: false, reason: text("Unavailable in this mode", "当前模式不可用") };
        }
        if ((item.requires_vlm || (mode === "scene" && item.requires_vlm_scene)) && !isVlmEnabled()) {
            return { enabled: false, reason: text("Enable VLM first", "需要启用 VLM") };
        }
        if (!currentPrompt().trim() && !["smart_expand", "detailed_expand"].includes(item.id)) {
            return { enabled: false, reason: text("Enter a prompt for this action", "此功能需要先填写提示词") };
        }
        return { enabled: !pending, reason: "" };
    }

    const effortLabels = {off: "Off", on: "On", low: "Low", medium: "Medium", high: "High", max: "Max", xhigh: "Extra high"};
    const expansionPreferences = new Map();

    function expansionModel() {
        const status = rootById("describe_vlm_model_status")?.querySelector("[data-vlm-version]");
        const version = status?.dataset.vlmVersion;
        const levels = (status?.dataset.expansionEfforts || "").split(/\s+/)
            .filter(level => Object.hasOwn(effortLabels, level) && level !== "off");
        if (!version || !levels.length || !isVlmEnabled()) return null;
        const key = `simpai.promptExpansion.${paramsSource().user_did || ""}.${version}`;
        let saved = expansionPreferences.get(key);
        if (!saved) {
            try { saved = localStorage.getItem(key); } catch { /* Session only. */ }
        }
        return {key, levels, value: levels.includes(saved) ? saved : "off"};
    }

    function renderExpansionEffort(node) {
        const model = expansionModel();
        const wrap = node.querySelector('[data-role="expansion-thinking"]');
        wrap.hidden = !model;
        if (!model) return;
        const localize = key => window.SimpAII18n?.localize(key, key, paramsSource()) || key;
        wrap.querySelector("span").textContent = localize("Expansion thinking");
        const select = wrap.querySelector("select");
        select.replaceChildren(...["off", ...model.levels].map(level => new Option(localize(effortLabels[level]), level)));
        select.value = model.value;
        select.disabled = pending;
        select.onchange = () => {
            expansionPreferences.set(model.key, select.value);
            try { localStorage.setItem(model.key, select.value); } catch { /* Session only. */ }
        };
    }

    function ensureModal() {
        if (modal && document.body.contains(modal)) return modal;
        modal = document.createElement("div");
        modal.className = "simpleai-prompt-action-modal";
        modal.setAttribute("aria-hidden", "true");
        modal.innerHTML = `
            <div class="simpleai-prompt-action-backdrop" data-prompt-action="close"></div>
            <section class="simpleai-prompt-action-panel" role="dialog" aria-modal="true" aria-labelledby="simpleai-prompt-action-title">
                <header class="simpleai-prompt-action-header">
                    <div>
                        <h2 id="simpleai-prompt-action-title" data-role="title"></h2>
                        <p data-role="context"></p>
                    </div>
                    <div class="simpleai-prompt-action-header-tools">
                        <button type="button" class="simpleai-prompt-action-icon-button" data-prompt-action="undo" disabled>
                            <i class="fa-solid fa-rotate-left"></i>
                        </button>
                        <button type="button" class="simpleai-prompt-action-icon-button" data-prompt-action="redo" disabled>
                            <i class="fa-solid fa-rotate-right"></i>
                        </button>
                        ${window.SimpAIStudioHelp?.button('prompt') || ''}
                        <button type="button" class="simpleai-prompt-action-icon-button" data-prompt-action="close" aria-label="Close">
                            <i class="fa-solid fa-xmark"></i>
                        </button>
                    </div>
                </header>
                <label class="simpleai-prompt-action-video-option" data-role="video-option">
                    <span>
                        <i class="fa-solid fa-film"></i>
                        <span data-role="video-label"></span>
                    </span>
                    <input type="checkbox" data-role="use-video" checked>
                </label>
                <div class="simpleai-prompt-action-instruction" data-role="instruction-wrap" hidden>
                    <div class="simpleai-prompt-action-instruction-title">
                        <label for="simpai-expansion-instruction" data-role="instruction-label"></label>
                        <small data-role="instruction-hint"></small>
                        <label data-role="expansion-thinking" hidden>
                            <span></span><select data-role="expansion-effort"></select>
                        </label>
                    </div>
                    <textarea data-role="instruction" rows="1" id="simpai-expansion-instruction" maxlength="4000"></textarea>
                </div>
                <div class="simpleai-prompt-action-list" data-role="list"></div>
                <div class="simpleai-prompt-action-status" data-role="status" aria-live="polite"></div>
            </section>`;
        modal.addEventListener("click", (event) => {
            const control = event.target?.closest?.("[data-prompt-action]");
            const action = control?.getAttribute?.("data-prompt-action");
            if (action === "close") {
                closeModal();
                return;
            }
            if (action === "undo" || action === "redo") {
                restorePromptHistory(promptField(activePromptField), action === "undo" ? -1 : 1);
                return;
            }
            if (action === "run") {
                const actionId = control.getAttribute("data-action-id") || "";
                runAction(actionId);
            }
        });
        document.body.appendChild(modal);
        return modal;
    }

    function setStatus(message, kind) {
        const node = ensureModal().querySelector('[data-role="status"]');
        if (!node) return;
        node.textContent = String(message || "");
        node.classList.remove("has-agent-service");
        node.classList.toggle("is-error", kind === "error");
        node.classList.toggle("is-busy", kind === "busy");
        node.removeAttribute("title");
    }

    function readControlValue(id) {
        const root = rootById(id);
        const control = root?.matches?.("input, select, textarea")
            ? root
            : root?.querySelector?.("input, select, textarea");
        return String(control?.value || "").trim();
    }

    function currentAgentService(item) {
        const serviceKind = String(
            item?.service_kind || (item?.id === "toggle_tag_separators" ? "local_script" : "agent")
        ).trim();
        if (serviceKind === "local_script") {
            return {
                agent_service_kind: "local_script",
                agent_model: "",
                agent_provider: text("Local script", "本地脚本"),
            };
        }

        const rawSelection = readControlValue("describe_vlm_model_dropdown")
            || readControlValue("describe_vlm_model");
        const modelUnavailable = /[⚠⬇↓]/.test(rawSelection);
        if (item?.id === "smart_expand" && !isSceneMode() && (!isVlmEnabled() || modelUnavailable)) {
            return {
                agent_service_kind: "agent",
                agent_model: "superprompt-v1",
                agent_provider: text("Local", "本地"),
            };
        }

        let display = rawSelection.replace(/[✓✔⚠⬇↓]/g, "").trim();
        let provider = "";
        const apiMatch = display.match(/^\[API\]\s*(.*)$/i);
        if (apiMatch) {
            const parts = apiMatch[1].split(/\s+·\s+/).map((part) => part.trim()).filter(Boolean);
            if (parts.length > 1) {
                provider = parts.shift() || "";
                display = parts.join(" · ");
            } else {
                display = parts[0] || "";
            }
        } else {
            display = display.replace(/^\[[^\]]+\]\s*/, "").trim();
            provider = text("Local VLM", "本地 VLM");
        }
        return {
            agent_service_kind: "agent",
            agent_model: display || text("Current Agent model", "当前 Agent 模型"),
            agent_provider: provider,
        };
    }

    function resolvedAgentService(result, fallback) {
        const source = result && typeof result === "object" ? result : {};
        const kind = String(source.agent_service_kind || fallback?.agent_service_kind || "agent").trim();
        if (kind === "local_script") {
            return {
                agent_service_kind: "local_script",
                agent_model: "",
                agent_provider: text("Local script", "本地脚本"),
            };
        }
        return {
            agent_service_kind: "agent",
            agent_model: String(source.agent_model || fallback?.agent_model || text("Current Agent model", "当前 Agent 模型")).trim(),
            agent_provider: String(source.agent_provider || fallback?.agent_provider || "").trim(),
        };
    }

    function agentServiceLabel(service) {
        if (service?.agent_service_kind === "local_script") return text("Local script", "本地脚本");
        return String(service?.agent_model || text("Current Agent model", "当前 Agent 模型")).trim();
    }

    function agentServiceTitle(service) {
        const label = agentServiceLabel(service);
        const provider = String(service?.agent_provider || "").trim();
        return provider && provider !== label ? `${provider} · ${label}` : label;
    }

    function setAgentStatus(service, phase, detail = "") {
        const node = ensureModal().querySelector('[data-role="status"]');
        if (!node) return;
        const label = agentServiceLabel(service);
        const isEnglish = currentLang() === "en";
        let prefix = "";
        let suffix = "";
        if (phase === "error") {
            prefix = isEnglish ? "“" : "「";
            suffix = isEnglish ? `” failed: ${detail}` : `」处理失败：${detail}`;
        } else {
            prefix = isEnglish ? "Using “" : "正在使用「";
            suffix = isEnglish ? "” to process the prompt..." : "」处理提示词…";
        }
        const model = document.createElement("span");
        model.className = "simpleai-prompt-action-status-model";
        model.textContent = label;
        model.setAttribute("title", agentServiceTitle(service));
        node.replaceChildren(document.createTextNode(prefix), model, document.createTextNode(suffix));
        node.classList.add("has-agent-service");
        node.classList.toggle("is-error", phase === "error");
        node.classList.toggle("is-busy", phase !== "error");
        node.setAttribute("title", `${prefix}${label}${suffix}${service?.agent_provider ? ` · ${service.agent_provider}` : ""}`);
    }

    function stopPromptActionSpinner() {
        if (promptActionSpinnerTimer) window.clearInterval(promptActionSpinnerTimer);
        promptActionSpinnerTimer = 0;
    }

    function activePromptActionSpinner() {
        if (!pending || document.hidden || promptActionReducedMotion.matches
                || !modal?.isConnected || !modal.classList.contains("is-open")) return null;
        return modal.querySelector(".simpleai-prompt-action-item.is-busy .simpleai-prompt-action-spinner");
    }

    function syncPromptActionSpinner() {
        if (!activePromptActionSpinner()) {
            stopPromptActionSpinner();
            return;
        }
        if (promptActionSpinnerTimer) return;
        // Update the angle at 4 Hz without a continuous CSS animation or transition.
        promptActionSpinnerTimer = window.setInterval(() => {
            const spinner = activePromptActionSpinner();
            if (!spinner) {
                stopPromptActionSpinner();
                return;
            }
            const transform = `rotate(${(Math.floor(Date.now() / 250) % 8) * 45}deg)`;
            if (spinner.style.transform !== transform) spinner.style.transform = transform;
        }, 250);
    }

    document.addEventListener("visibilitychange", syncPromptActionSpinner);
    promptActionReducedMotion.addEventListener("change", syncPromptActionSpinner);
    window.addEventListener("pagehide", stopPromptActionSpinner);
    window.addEventListener("pageshow", syncPromptActionSpinner);

    function renderModal() {
        const node = ensureModal();
        node.querySelector('[data-role="title"]').textContent = text("Prompt Tools", "提示工具");
        node.querySelector('[data-role="context"]').textContent = currentContextText();
        updatePromptHistoryControls();
        const closeButton = node.querySelector('button[data-prompt-action="close"]');
        closeButton.title = text("Close", "关闭");
        closeButton.setAttribute("aria-label", closeButton.title);
        const videoSlot = preferredVideoSlot();
        const hasVideo = mainVideoContextAvailable();
        const videoOption = node.querySelector('[data-role="video-option"]');
        videoOption.hidden = !hasVideo;
        node.querySelector('[data-role="use-video"]').disabled = !hasVideo;
        node.querySelector('[data-role="video-label"]').textContent = videoContextLabel(videoSlot);
        const instructionWrap = node.querySelector('[data-role="instruction-wrap"]');
        const instructionField = node.querySelector('[data-role="instruction"]');
        const instructionLabel = node.querySelector('[data-role="instruction-label"]');
        const instructionHint = node.querySelector('[data-role="instruction-hint"]');

        const mode = isSceneMode() ? "scene" : "classic";
        const h3Compiler = mode === "scene" && usesMiniMaxH3PromptCompiler();
        const items = catalogItems().filter((item) => !Array.isArray(item.modes) || item.modes.includes(mode));
        const supportsExtraInstruction = items.some((item) => item.id === "smart_expand" || item.id === "detailed_expand");
        instructionWrap.hidden = !supportsExtraInstruction;
        if (supportsExtraInstruction) renderExpansionEffort(node);
        instructionLabel.textContent = text("Extra instructions", "额外指令");
        instructionField.placeholder = text(
            "Optional constraints for duration, shots, action, camera, or output format",
            "可选：补充时长、分镜、动作、镜头或输出格式要求",
        );
        instructionField.setAttribute("aria-label", text("Extra instructions", "额外指令"));
        instructionHint.textContent = text(
            "Applied as constraints to Smart Expand and Detailed Expand.",
            "仅作为智能扩写和详细扩写的约束。",
        );
        const list = node.querySelector('[data-role="list"]');
        if (!items.length) {
            list.innerHTML = `<div class="simpleai-prompt-action-empty">${escapeHtml(text("No prompt actions are registered.", "没有可用的提示词能力。"))}</div>`;
            syncPromptActionSpinner();
            return;
        }
        list.innerHTML = items.map((item) => {
            const availability = actionAvailability(item);
            const badges = [];
            if (item.id === "smart_expand" && h3Compiler) badges.push(text("H3 compiler", "H3 编译器"));
            else if (item.id === "smart_expand" && mode === "scene") badges.push(text("Scene agent", "场景智能体"));
            if (hasVideo && item.media_policy === "main_video_auto") badges.push(text("Video", "视频"));
            if (item.requires_vlm || (mode === "scene" && item.requires_vlm_scene)) badges.push("VLM");
            const busy = pending && pendingActionId === item.id;
            const stateText = busy ? text("Working...", "处理中…") : availability.reason;
            const label = item.id === "smart_expand" && h3Compiler
                ? text("Compile MiniMax H3 Prompt", "编译 MiniMax H3 提示词")
                : actionLabel(item);
            const description = item.id === "smart_expand" && h3Compiler
                ? text("Build and validate the required H3 audiovisual prompt structure.", "生成并检查 H3 所需的结构化视听提示词。")
                : actionDescription(item);
            return `
                <button type="button"
                        class="simpleai-prompt-action-item${item.featured ? " is-featured" : ""}${busy ? " is-busy" : ""}"
                        data-prompt-action="run"
                        data-action-id="${escapeHtml(item.id)}"
                        ${availability.enabled ? "" : "disabled"}>
                    <span class="simpleai-prompt-action-item-icon"><i class="fa-solid ${escapeHtml(item.icon || "fa-wand-magic-sparkles")}"></i></span>
                    <span class="simpleai-prompt-action-item-main">
                        <span class="simpleai-prompt-action-item-title">${escapeHtml(label)}</span>
                        <span class="simpleai-prompt-action-item-description">${escapeHtml(description)}</span>
                        ${badges.length ? `<span class="simpleai-prompt-action-item-badges">${badges.map((badge) => `<span>${escapeHtml(badge)}</span>`).join("")}</span>` : ""}
                        ${stateText ? `<span class="simpleai-prompt-action-item-state">${escapeHtml(stateText)}</span>` : ""}
                    </span>
                    <span class="simpleai-prompt-action-item-arrow"><i class="fa-solid ${busy ? "fa-spinner simpleai-prompt-action-spinner" : "fa-chevron-right"}" aria-hidden="true"></i></span>
                </button>`;
        }).join("");
        syncPromptActionSpinner();
    }

    const regionalPromptDrafts = new Map();
    const regionalPromptReferences = new Map();
    const regionalPromptMaterials = new Map();
    const mossReferenceExchanges = new Map();
    window.completeMossReferenceExchange = value => {
        let result;
        try { result = typeof value === "string" ? JSON.parse(value) : value; } catch (_) { return; }
        const request = mossReferenceExchanges.get(result?.id);
        if (!request) return;
        mossReferenceExchanges.delete(result.id);
        window.clearTimeout(request.timer);
        if (result.ok) request.resolve(result);
        else request.reject(new Error(result.error || "MOSS reference inputs are unavailable."));
    };
    function exchangeMossReferences(operation, params, data = {}) {
        const localText = key => currentLang() === "en" ? key : (window.localization?.[key] || key);
        return new Promise((resolve, reject) => {
            const id = `moss-${Date.now()}-${Math.random()}`;
            const timer = window.setTimeout(() => {
                mossReferenceExchanges.delete(id);
                reject(new Error(localText("Reference image synchronization timed out. Reopen the layout editor.")));
            }, 20000);
            mossReferenceExchanges.set(id, { resolve, reject, timer });
            if (!setField("moss_reference_request", JSON.stringify({
                id, operation, preset: String(params.__preset || params.preset || ""),
                user: String(params.user_did || params.__user_did || ""), ...data,
            }))) {
                window.clearTimeout(timer);
                mossReferenceExchanges.delete(id);
                reject(new Error(localText("MOSS reference inputs are unavailable.")));
            }
        });
    }
    const anonymousRegionalPromptDrafts = new WeakMap();
    const REGIONAL_DRAFT_STORAGE_KEY = "simpai.regionalPromptDrafts.v1";
    const REGIONAL_DRAFT_LIMIT = 8;
    const REGIONAL_DRAFT_CHAR_LIMIT = 2 * 1024 * 1024;
    let regionalPromptDraftsLoaded = false;

    function regionalDraftStore(field, persistent) {
        if (persistent) {
            if (!regionalPromptDraftsLoaded) {
                regionalPromptDraftsLoaded = true;
                try {
                    const entries = JSON.parse(window.sessionStorage.getItem(REGIONAL_DRAFT_STORAGE_KEY));
                    if (Array.isArray(entries)) {
                        for (const entry of entries.slice(-REGIONAL_DRAFT_LIMIT)) {
                            if (!Array.isArray(entry) || entry.length !== 2) continue;
                            const [key, snapshot] = entry;
                            const clean = window.SimpAIRegionalJsonPrompt.normalizeSnapshot(snapshot);
                            if (typeof key === "string" && clean) regionalPromptDrafts.set(key, clean);
                        }
                    }
                } catch (_) {}
            }
            return regionalPromptDrafts;
        }
        if (!anonymousRegionalPromptDrafts.has(field)) anonymousRegionalPromptDrafts.set(field, new Map());
        return anonymousRegionalPromptDrafts.get(field);
    }

    function rememberRegionalDraft(store, key, snapshot, persistent) {
        store.delete(key);
        if (snapshot) {
            const clean = window.SimpAIRegionalJsonPrompt.normalizeSnapshot(snapshot);
            if (clean) {
                let encoded = JSON.stringify(clean);
                while (encoded.length > REGIONAL_DRAFT_CHAR_LIMIT && (clean.undo.length || clean.redo.length)) {
                    if (clean.undo.length >= clean.redo.length) clean.undo.shift();
                    else clean.redo.shift();
                    encoded = JSON.stringify(clean);
                }
                store.set(key, clean);
            }
        }
        while (store.size > REGIONAL_DRAFT_LIMIT) store.delete(store.keys().next().value);
        while (store.size > 1 && JSON.stringify([...store]).length > REGIONAL_DRAFT_CHAR_LIMIT) {
            store.delete(store.keys().next().value);
        }
        if (!persistent) return;
        try {
            const entries = [...store];
            while (entries.length && JSON.stringify(entries).length > REGIONAL_DRAFT_CHAR_LIMIT) entries.shift();
            window.sessionStorage.setItem(REGIONAL_DRAFT_STORAGE_KEY, JSON.stringify(entries));
        } catch (_) {}
    }

    function isMossPromptTarget(params = paramsSource()) {
        const preset = String(params.__preset || params.preset || "").trim();
        return /(?:^|[^a-z0-9])moss[._ -]?image(?:[^a-z0-9]|$)/i.test(
            preset || String(params.task_method || ""),
        );
    }
    function regionalJsonPromptTarget(params = paramsSource()) {
        if (isMossPromptTarget(params)) return "moss";
        const preset = String(params.__preset || params.preset || "").trim();
        const method = String(params.task_method || "").trim().toLowerCase().replace(/^scene_/, "");
        if (method === "ideogram46_t2i_cn") return "ideogram46";
        if (method === "ideogram46_edit_cn") return null;
        return /ideogram[._ -]?4[._ -]?6/i.test(preset) && !/edit/i.test(preset)
            ? "ideogram46" : null;
    }

    function positionRegionalPromptButton() {
        regionalPromptFrame = 0;
        const button = regionalPromptButton, field = regionalPromptField;
        if (!button?.isConnected || !field?.isConnected) return;
        const host = field.parentElement.getBoundingClientRect();
        const anchors = [rootById("tag_helper_btn"), field.parentElement.querySelector(".sai-vpe-entry")]
            .map(node => node?.getBoundingClientRect()).filter(rect => rect?.width > 0 && rect.left >= host.left && rect.right <= host.right + 1);
        const anchorLeft = anchors.length ? Math.min(...anchors.map(rect => rect.left)) : host.right;
        const right = `${Math.max(8, Math.ceil(host.right - anchorLeft + 8))}px`;
        if (button.style.right !== right) button.style.right = right;
    }

    function scheduleRegionalPromptPosition() {
        if (!regionalPromptFrame) regionalPromptFrame = requestAnimationFrame(positionRegionalPromptButton);
    }

    function bindRegionalPromptButton(params = paramsSource()) {
        const field = fieldById("positive_prompt");
        if (!field || field.readOnly || !regionalJsonPromptTarget(params)) {
            regionalPromptButton?.remove();
            regionalPromptField?.parentElement?.classList.remove("sai-rjp-input-host");
            regionalPromptObserver?.disconnect();
            regionalPromptButton = null;
            regionalPromptField = null;
            return;
        }
        if (regionalPromptField !== field || !regionalPromptButton?.isConnected) {
            regionalPromptButton?.remove();
            regionalPromptField?.parentElement?.classList.remove("sai-rjp-input-host");
            regionalPromptObserver?.disconnect();
            regionalPromptField = field;
            regionalPromptButton = document.createElement("button");
            regionalPromptButton.type = "button";
            regionalPromptButton.className = "sai-rjp-entry";
            regionalPromptButton.innerHTML = '<i class="fa-solid fa-vector-square" aria-hidden="true"></i><span></span>';
            regionalPromptButton.addEventListener("click", event => {
                event.preventDefault(); event.stopPropagation();
                openRegionalPromptEditor(field);
            });
            field.parentElement.classList.add("sai-rjp-input-host");
            field.insertAdjacentElement("afterend", regionalPromptButton);
            if (typeof ResizeObserver === "function") {
                regionalPromptObserver = new ResizeObserver(scheduleRegionalPromptPosition);
                regionalPromptObserver.observe(field);
                const tags = rootById("tag_helper_btn");
                if (tags) regionalPromptObserver.observe(tags);
            }
        }
        const label = currentLang() === "en" ? "Regional Prompt"
            : window.localization?.["Regional Prompt"] || "Regional Prompt";
        const text = currentLang() === "en" ? "Regional"
            : window.localization?.["Regional"] || "Regional";
        const caption = regionalPromptButton.querySelector("span");
        if (caption.textContent !== text) caption.textContent = text;
        if (regionalPromptButton.title !== label) regionalPromptButton.title = label;
        if (regionalPromptButton.getAttribute("aria-label") !== label) regionalPromptButton.setAttribute("aria-label", label);
        const disabled = field.disabled || pending || isGenerationActive();
        if (regionalPromptButton.disabled !== disabled) regionalPromptButton.disabled = disabled;
        scheduleRegionalPromptPosition();
    }

    function currentPromptImageSize() {
        const widgets = typeof _rc_getResolutionWidgets === "function" ? _rc_getResolutionWidgets()
            : Array.from(document.querySelectorAll(".simpai-resolution-control"));
        const widget = widgets.find(node => node.getClientRects().length) || widgets[0];
        if (widget?.querySelector('[data-role="random-toggle"]')?.checked
                || rootById("random_aspect_ratio_checkbox")?.querySelector('input[type="checkbox"]')?.checked) {
            throw new Error(currentLang() === "en" ? "Disable random output dimensions before editing a layout."
                : window.localization?.["Disable random output dimensions before editing a layout."] || "Disable random output dimensions before editing a layout.");
        }
        const info = widget?.__rc_render_info;
        if (info?.effectiveW > 0 && info?.effectiveH > 0) return { width: info.effectiveW, height: info.effectiveH };
        const effectiveSize = (width, height) => {
            const multiplier = Math.max(1, Number(readControlValue("resolution_multiplier")) || 1);
            const step = Math.max(1, Number(readControlValue("resolution_quantize_step")) || 1);
            const quantize = value => typeof _rc_quantize === "function" ? _rc_quantize(value, step)
                : Math.max(step, Math.round(value / step) * step);
            return { width: quantize(width * multiplier), height: quantize(height * multiplier) };
        };
        const width = Number(readControlValue("overwrite_width"));
        const height = Number(readControlValue("overwrite_height"));
        if (width > 0 && height > 0) return effectiveSize(width, height);
        const selected = rootById("aspect_ratios_selection")?.querySelector("input:checked,select,textarea");
        const selection = selected?.value || readControlValue("aspect_ratios_selection");
        if (!selection && !widget) {
            const accordion = rootById("aspect_ratios_accordion");
            const label = accordion?.querySelector('summary, .label-wrap, [role="button"], button');
            const displayed = String(label?.textContent || "").match(/(\d+)\s*[*x\u00d7]\s*(\d+)/);
            if (displayed) return { width: Number(displayed[1]), height: Number(displayed[2]) };
        }
        const params = paramsSource();
        const match = String(selection || params.aspect_ratios_selection || params.default_aspect_ratio || "").match(/(\d+)\s*[*x\u00d7]\s*(\d+)/);
        if (match) return effectiveSize(Number(match[1]), Number(match[2]));
        throw new Error(currentLang() === "en" ? "Output dimensions are unavailable."
            : window.localization?.["Output dimensions are unavailable."] || "Output dimensions are unavailable.");
    }

    async function setPromptImageSize(width, height, assertContext) {
        if (![width, height].every(value => Number.isInteger(value) && value > 0 && value <= 16384 && value % 16 === 0)) {
            throw new Error("Dimensions must be multiples of 16 between 16 and 16384");
        }
        const controls = ["resolution_multiplier", "resolution_quantize_step", "random_aspect_ratio_checkbox",
            "resolution_original_input_checkbox", "use_resolution_override_checkbox",
            "overwrite_width", "overwrite_height", "aspect_ratios_selection"];
        const ready = () => controls.every(id => fieldById(id));
        const unavailable = () => new Error("Output dimensions are unavailable.");
        if (!ready()) {
            const accordion = rootById("aspect_ratios_accordion");
            if (!accordion) throw unavailable();
            if (typeof _rc_syncResolutionAccordionShellOpen === "function") {
                _rc_syncResolutionAccordionShellOpen(true);
            } else {
                accordion.querySelector('summary, .label-wrap, [role="button"], button')?.click();
            }
            if (!ready()) await new Promise((resolve, reject) => {
                const observer = new MutationObserver(() => {
                    if (ready()) finish();
                });
                const timer = window.setTimeout(() => finish(unavailable()), 4000);
                function finish(error) {
                    observer.disconnect();
                    window.clearTimeout(timer);
                    if (error) reject(error);
                    else resolve();
                }
                observer.observe(accordion, { childList: true, subtree: true });
                if (ready()) finish();
            });
        }
        assertContext();
        const number = (id, value) => typeof _ro_setSliderValue === "function"
            ? _ro_setSliderValue(id, value, { commit: true }) : setField(id, value);
        const checkbox = (id, value) => {
            if (typeof setGradioCheckboxValue === "function") return setGradioCheckboxValue(id, value);
            const input = rootById(id)?.querySelector('input[type="checkbox"]');
            if (!input) return false;
            if (input.checked !== value) {
                input.checked = value;
                input.dispatchEvent(new Event("input", { bubbles: true }));
                input.dispatchEvent(new Event("change", { bubbles: true }));
            }
            return true;
        };
        const currentStep = Number(readControlValue("resolution_quantize_step")) || 16;
        const step = width % currentStep === 0 && height % currentStep === 0 ? currentStep : 16;
        const template = readControlValue("aspect_ratios_selection").split(",").slice(1).join(",") || "SDXL";
        const selection = typeof _rc_addRatio === "function" ? _rc_addRatio(width, height) : `${width}\u00d7${height}`;
        const flags = new Set(["random_aspect_ratio_checkbox", "resolution_original_input_checkbox",
            "use_resolution_override_checkbox"]);
        const previous = Object.fromEntries(controls.map(id =>
            [id, flags.has(id) ? fieldById(id).checked : readControlValue(id)]));
        const write = values => controls.map(id => flags.has(id) ? checkbox(id, values[id])
            : id === "aspect_ratios_selection" ? setField(id, values[id]) : number(id, values[id])).every(Boolean);
        const sync = () => {
            if (typeof syncResolutionControlWidgets === "function") syncResolutionControlWidgets({ force: true });
        };
        try {
            if (!write({
                resolution_multiplier: 1, resolution_quantize_step: step,
                random_aspect_ratio_checkbox: false, resolution_original_input_checkbox: false,
                use_resolution_override_checkbox: true, overwrite_width: width, overwrite_height: height,
                aspect_ratios_selection: `${selection},${template}`,
            })) throw unavailable();
            sync();
        } catch (error) {
            try { assertContext(); write(previous); sync(); } catch (_) {}
            throw error;
        }
    }

    function openRegionalPromptEditor(targetField = null) {
        const editor = window.SimpAIRegionalJsonPrompt;
        const field = promptField(targetField || fieldById("positive_prompt"));
        const params = paramsSource();
        const regionalTarget = regionalJsonPromptTarget(params);
        if (!editor || !field || pending || isGenerationActive() || !regionalTarget) return;
        const codec = regionalTarget === "ideogram46" ? window.SimpAIIdeogram46JsonPrompt : null;
        if (regionalTarget === "ideogram46" && !codec) return;
        const preset = String(params.__preset || params.preset || "");
        const user = String(params.user_did || params.__user_did || "");
        const task = String(params.task_method || "");
        const original = String(field.value || "");
        const target = field === fieldById("positive_prompt") ? "positive_prompt" : String(field.id || "");
        const persistent = !!user && !!target;
        const drafts = regionalDraftStore(field, persistent);
        const draftKey = JSON.stringify([window.location?.pathname || "", user, preset, task, target, original]);
        const localText = key => currentLang() === "en" ? key : (window.localization?.[key] || key);
        const materialBridge = task === "moss_image_sft_aio_cn" && !!rootById("moss_reference_request");
        let host = null;
        const assertContext = () => {
            const current = paramsSource();
            if (host?.isConnected === false || isGenerationActive() || !usablePromptField(field)
                    || regionalJsonPromptTarget(current) !== regionalTarget
                    || preset !== String(current.__preset || current.preset || "")
                    || user !== String(current.user_did || current.__user_did || "")
                    || task !== String(current.task_method || "")
                    || String(field.value || "") !== original) {
                throw new Error(localText("The prompt or preset changed. Reopen the layout editor."));
            }
        };
        try {
            const size = currentPromptImageSize();
            host = editor.open({
                value: original, ...size, langState: params, currentSize: currentPromptImageSize,
                outputModel: regionalTarget,
                outputModels: [{ value: regionalTarget, label: regionalTarget === "moss" ? "MOSS-Image" : "Ideogram4.6" }],
                ...(codec ? {
                    codec, exportName: "ideogram46-caption.json", agentEnabled: false, referenceEnabled: false,
                } : {}),
                snapshot: drafts.get(draftKey),
                onDraftChange: snapshot => rememberRegionalDraft(drafts, draftKey, snapshot, persistent),
                reference: regionalPromptReferences.get(draftKey),
                ...(materialBridge ? {
                    materialState: regionalPromptMaterials.get(draftKey),
                    async loadMaterials() {
                        assertContext();
                        const result = await exchangeMossReferences("read", params);
                        assertContext();
                        return result;
                    },
                    onMaterialsChange(value) {
                        regionalPromptMaterials.delete(draftKey);
                        regionalPromptMaterials.set(draftKey, value);
                        while (regionalPromptMaterials.size > 8) regionalPromptMaterials.delete(regionalPromptMaterials.keys().next().value);
                    },
                } : {}),
                onReferenceChange(reference) {
                    regionalPromptReferences.delete(draftKey);
                    if (reference) regionalPromptReferences.set(draftKey, reference);
                    while (regionalPromptReferences.size > 8) regionalPromptReferences.delete(regionalPromptReferences.keys().next().value);
                },
                assertContext,
                async onGenerate(request) {
                    assertContext();
                    if (typeof window.runSimpleAIPromptActionDirect !== "function") {
                        throw new Error(localText("Agent optimization is unavailable in this view."));
                    }
                    const result = await window.runSimpleAIPromptActionDirect("smart_expand", request.input, {
                        target_kind: "regional_prompt", regional_operation: "generate",
                        language: currentLang(), use_scene_agent_prompt: false, use_video: false,
                    });
                    assertContext();
                    return result;
                },
                async onOptimize(request) {
                    assertContext();
                    if (typeof window.runSimpleAIPromptActionDirect !== "function") {
                        throw new Error(localText("Agent optimization is unavailable in this view."));
                    }
                    const result = await window.runSimpleAIPromptActionDirect("smart_expand", request.input, {
                        target_kind: "regional_prompt",
                        language: currentLang(),
                        use_scene_agent_prompt: false,
                        use_video: false,
                    });
                    assertContext();
                    return result;
                },
                onApply(result) {
                    assertContext();
                    const currentSize = currentPromptImageSize();
                    const differentSize = result.width !== currentSize.width || result.height !== currentSize.height;
                    const resizedInEditor = result.width !== size.width || result.height !== size.height;
                    if (differentSize && !resizedInEditor) {
                        throw new Error(`${localText("Layout dimensions must match the output size")}: ${currentSize.width} x ${currentSize.height}`);
                    }
                    const applyPrompt = () => {
                        assertContext();
                        const history = promptHistory(field, true);
                        rememberPrompt(field, history);
                        history.applying = true;
                        let applied;
                        try { applied = setPromptFieldValue(field, result.prompt); }
                        finally { history.applying = false; }
                        if (!applied) throw new Error(localText("The prompt or preset changed. Reopen the layout editor."));
                        const reference = regionalPromptReferences.get(draftKey) || {};
                        if (reference) {
                            const appliedKey = JSON.stringify([window.location?.pathname || "", user, preset, task, target, result.prompt]);
                            regionalPromptReferences.delete(appliedKey);
                            regionalPromptReferences.set(appliedKey, result.referenceLayout
                                ? { ...reference, layoutState: result.referenceLayout, layoutPrompt: result.prompt } : reference);
                            while (regionalPromptReferences.size > 8) regionalPromptReferences.delete(regionalPromptReferences.keys().next().value);
                        }
                        rememberPrompt(field, history);
                        lastAppliedPromptField = field;
                        lastAppliedHistory = history;
                        if (result.optimized && field === fieldById("positive_prompt")) {
                            window.simpleaiMarkPromptExpanded?.(result.prompt);
                        }
                        if (typeof syncPositivePromptMetaState === "function") syncPositivePromptMetaState();
                        showSuccessToast({}, { agent_service_kind: "local_script" });
                        return true;
                    };
                    const applyMaterials = () => {
                        if (!materialBridge || !result.materialState) return applyPrompt();
                        assertContext();
                        return exchangeMossReferences("apply", params, result.materialState).then(response => {
                            assertContext();
                            if (result.referenceLayout) {
                                for (const ui of result.referenceLayout.regionUi || []) {
                                    if (ui.referenceSlot) ui.referenceKey = response.materials[ui.referenceSlot - 1].key;
                                }
                                result.referenceLayout.materials = response.materials;
                            }
                            regionalPromptMaterials.delete(draftKey);
                            if (response.materials.some(item => item.enabled)) {
                                rootById("image_input_tabs")?.querySelector('[role="tab"][data-tab-id="ip_tab"]')?.click();
                            }
                            return applyPrompt();
                        });
                    };
                    if (differentSize) return setPromptImageSize(result.width, result.height, assertContext).then(applyMaterials);
                    return applyMaterials();
                },
            });
            if (host) closeModal(false);
        } catch (error) {
            window.alert?.(error.message);
        }
    }

    function openModal(field = null) {
        activePromptField = promptField(field);
        if (isGenerationActive()) return;
        lastFocused = document.activeElement;
        renderModal();
        setStatus("", "");
        const node = ensureModal();
        node.classList.add("is-open");
        node.removeAttribute("aria-hidden");
        syncPromptActionSpinner();
        requestAnimationFrame(() => node.querySelector('[data-prompt-action="close"]')?.focus?.());
    }

    function closeModal(restoreFocus = true) {
        stopPromptActionSpinner();
        if (!modal) return;
        modal.classList.remove("is-open");
        modal.setAttribute("aria-hidden", "true");
        const instruction = modal.querySelector('[data-role="instruction"]');
        if (instruction) instruction.value = "";
        if (restoreFocus && lastFocused?.focus) requestAnimationFrame(() => lastFocused.focus());
    }

    function hiddenTriggerButton() {
        const root = rootById("prompt_action_trigger");
        if (!root) return null;
        return root.matches?.("button") ? root : root.querySelector?.("button");
    }

    async function clickPromptActionTrigger(trigger) {
        let flushOk = true;
        try {
            if (window.SimpAISketch?.flushAll) {
                // Dirty canvases are serialized by flushAll itself. Avoid forcing
                // unchanged high-resolution canvases through another input cycle.
                flushOk = await window.SimpAISketch.flushAll({
                    cache: true,
                    refreshCache: true
                });
            }
        } catch (error) {
            flushOk = false;
            console.warn("[UI-TRACE] prompt_action_sketch_flush_failed", error);
        }
        if (flushOk === false) {
            const messageKey = "Canvas data could not be restored. Reload the source image and try again.";
            const langState = window.simpleaiTopbarSystemParams || {};
            const message = window.SimpAII18n?.localize
                ? window.SimpAII18n.localize(messageKey, messageKey, langState)
                : messageKey;
            try { window.alert(message); } catch (error) {}
            throw new Error(message);
        }
        trigger.click();
    }

    function runAction(actionId) {
        if (pending) return;
        const item = catalogItems().find((candidate) => candidate.id === actionId);
        if (!item) return;
        const availability = actionAvailability(item);
        if (!availability.enabled) {
            setStatus(availability.reason, "error");
            return;
        }
        const trigger = hiddenTriggerButton();
        if (!trigger) {
            setStatus(text("Prompt action bridge is unavailable.", "提示工具执行组件不可用。"), "error");
            return;
        }

        pendingPromptField = promptField(activePromptField);
        previousPrompt = String(pendingPromptField?.value || "");
        const useVideoInput = ensureModal().querySelector('[data-role="use-video"]');
        const options = {
            use_video: item.media_policy === "main_video_auto" && mainVideoContextAvailable()
                ? !!useVideoInput?.checked
                : false,
            preferred_video_slot: item.media_policy === "main_video_auto" && mainVideoContextAvailable()
                ? preferredVideoSlot()
                : "",
            language: currentLang(),
            direction: "auto",
        };
        if (item.id === "smart_expand" || item.id === "detailed_expand") {
            const instruction = String(ensureModal().querySelector('[data-role="instruction"]')?.value || "").trim();
            if (instruction) options.instruction = instruction;
            const effort = expansionModel()?.value;
            if (effort && effort !== "off") options.expansion_effort = effort;
        }
        if (!setField("prompt_action_input", previousPrompt)
                || !setField("prompt_action_id", actionId)
                || !setField("prompt_action_options", JSON.stringify(options))) {
            pendingPromptField = null;
            setStatus(text("Prompt action parameters could not be prepared.", "提示工具参数写入失败。"), "error");
            return;
        }

        pending = true;
        pendingActionId = actionId;
        pendingAgentService = currentAgentService(item);
        setAgentStatus(pendingAgentService, "busy");
        renderModal();
        void clickPromptActionTrigger(trigger).catch((error) => {
            const service = pendingAgentService;
            pending = false;
            pendingActionId = "";
            pendingAgentService = null;
            pendingPromptField = null;
            previousPrompt = "";
            renderModal();
            setAgentStatus(service, "error", String(error?.message || error || text("Prompt action bridge is unavailable.", "提示工具执行组件不可用。")));
        });
    }

    function ensureToast() {
        if (toast && document.body.contains(toast)) return toast;
        toast = document.createElement("div");
        toast.className = "simpleai-prompt-action-toast";
        toast.innerHTML = `
            <span data-role="message" role="status" aria-live="polite"></span>
            <div class="simpleai-prompt-action-toast-tools">
                <button type="button" data-role="undo"><i class="fa-solid fa-rotate-left"></i></button>
                <button type="button" data-role="redo"><i class="fa-solid fa-rotate-right"></i></button>
                <button type="button" data-role="dismiss"><i class="fa-solid fa-xmark"></i></button>
            </div>`;
        toast.querySelector('[data-role="undo"]').addEventListener("click", () => {
            restorePromptHistory(toastPromptField(), -1, lastAppliedHistory);
        });
        toast.querySelector('[data-role="redo"]').addEventListener("click", () => {
            restorePromptHistory(toastPromptField(), 1, lastAppliedHistory);
        });
        toast.querySelector('[data-role="dismiss"]').addEventListener("click", () => {
            toast.classList.remove("is-open");
        });
        document.body.appendChild(toast);
        return toast;
    }

    function showSuccessToast(result, service) {
        const node = ensureToast();
        const frames = Number(result?.media?.sampled_frames || 0);
        const label = agentServiceLabel(service);
        const message = frames > 0
            ? text(`“${label}” finished · Prompt updated · read ${frames} video frames`, `「${label}」处理完成 · 提示词已更新 · 已读取 ${frames} 帧视频`)
            : text(`“${label}” finished · Prompt updated`, `「${label}」处理完成 · 提示词已更新`);
        const messageNode = node.querySelector('[data-role="message"]');
        messageNode.textContent = message;
        messageNode.setAttribute("title", `${message} · ${agentServiceTitle(service)}`);
        const dismiss = node.querySelector('[data-role="dismiss"]');
        dismiss.title = text("Dismiss notification", "关闭提示");
        dismiss.setAttribute("aria-label", dismiss.title);
        updatePromptHistoryControls();
        node.classList.add("is-open");
    }

    function parseResult(value) {
        if (value && typeof value === "object") return value;
        try {
            const parsed = JSON.parse(String(value || "{}"));
            return parsed && typeof parsed === "object" ? parsed : {};
        } catch (error) {
            return {};
        }
    }

    window.completeSimpleAIPromptAction = function completeSimpleAIPromptAction(value) {
        const result = parseResult(value);
        const target = pendingPromptField;
        const completedActionId = pendingActionId;
        const directRequest = pendingDirectRequest;
        const service = resolvedAgentService(result, pendingAgentService);
        pending = false;
        pendingActionId = "";
        pendingAgentService = null;
        pendingDirectRequest = null;
        stopPromptActionSpinner();
        if (directRequest) {
            pendingPromptField = null;
            previousPrompt = "";
            directRequest.resolve(result);
            return;
        }
        if (result.ok) {
            const history = promptHistory(target, true);
            if (history) {
                rememberPrompt(target, history);
                history.entries[history.index] = promptSnapshot(target);
                history.applying = true;
            }
            let applied = false;
            try {
                applied = setPromptFieldValue(target, String(result.text ?? previousPrompt));
            } finally {
                if (history) history.applying = false;
            }
            if (!applied) {
                pendingPromptField = null;
                renderModal();
                setAgentStatus(service, "error", text("The target prompt is no longer available.", "目标提示词已不可用。"));
                return;
            }
            if (["smart_expand", "detailed_expand"].includes(completedActionId)
                    && target === fieldById("positive_prompt")) {
                window.simpleaiMarkPromptExpanded?.(String(result.text ?? previousPrompt));
            }
            rememberPrompt(target, history);
            lastAppliedPromptField = target;
            lastAppliedHistory = history;
            pendingPromptField = null;
            closeModal();
            showSuccessToast(result, service);
            if (typeof syncPositivePromptMetaState === "function") {
                try { syncPositivePromptMetaState(); } catch (error) {}
            }
            return;
        }
        pendingPromptField = null;
        renderModal();
        setAgentStatus(service, "error", result.error || text("Prompt action failed.", "提示词处理失败。"));
    };

    function setButtonLabel() {
        const button = promptButton();
        if (!button) return;
        const label = text("Prompt Tools", "提示工具");
        const title = text("Open prompt tools", "打开提示工具");
        if (button.textContent !== label) button.textContent = label;
        if (button.getAttribute("title") !== title) button.setAttribute("title", title);
        if (button.getAttribute("aria-label") !== label) button.setAttribute("aria-label", label);
    }

    function onButtonClick(event) {
        const button = promptButton();
        if (!button || (event.target !== button && !button.contains(event.target))) return;
        cancelPresetPromptAgentHintInitialSync();
        hidePresetPromptAgentHint();
        event.preventDefault();
        event.stopPropagation();
        if (button.disabled || button.getAttribute("aria-disabled") === "true") return;
        openModal(defaultPromptField());
    }

    function bindButton() {
        bindRegionalPromptButton();
        const button = promptButton();
        setButtonLabel();
        updatePromptHistoryControls();
        if (!button || boundButton === button) return;
        if (boundButton) boundButton.removeEventListener("click", onButtonClick, true);
        button.addEventListener("click", onButtonClick, true);
        boundButton = button;
    }

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && modal?.classList.contains("is-open")) closeModal();
    });

    window.refreshSimpleAIPromptToolsButton = bindButton;
    window.showSimpleAIPromptAgentHint = function showSimpleAIPromptAgentHint() {
        if (!isGenerationActive()) syncPresetPromptAgentHint();
    };
    window.openSimpleAIPromptToolsForField = function openSimpleAIPromptToolsForField(field) {
        openModal(field);
    };
    window.runSimpleAIPromptActionForField = function runSimpleAIPromptActionForField(actionId, field) {
        const target = promptField(field);
        if (!target) return false;
        openModal(target);
        runAction(actionId);
        return pending && pendingActionId === actionId;
    };
    window.runSimpleAIPromptActionDirect = function runSimpleAIPromptActionDirect(actionId, inputText, options = {}) {
        return new Promise((resolve, reject) => {
            if (pending) {
                reject(new Error(text("Another prompt action is already running.", "已有提示词任务正在处理。")));
                return;
            }
            const item = catalogItems().find((candidate) => candidate.id === actionId);
            if (!item) {
                reject(new Error(text("Unknown prompt action.", "未找到对应的提示词功能。")));
                return;
            }
            const availability = actionAvailability(item);
            if (!availability.enabled) {
                reject(new Error(availability.reason || text("Prompt action is unavailable.", "当前无法使用该提示词功能。")));
                return;
            }
            if (isGenerationActive()) {
                reject(new Error(text("Prompt actions are unavailable during generation.", "生成期间无法处理提示词。")));
                return;
            }
            const trigger = hiddenTriggerButton();
            if (!trigger) {
                reject(new Error(text("Prompt action bridge is unavailable.", "提示词执行组件不可用。")));
                return;
            }

            const original = String(inputText ?? "");
            if (!original.trim() && !["smart_expand", "detailed_expand"].includes(item.id)) {
                reject(new Error(text("Prompt is empty.", "提示词不能为空。")));
                return;
            }
            const directOptions = options && typeof options === "object" && !Array.isArray(options)
                ? { ...options }
                : {};
            if (!Object.prototype.hasOwnProperty.call(directOptions, "use_video")) {
                directOptions.use_video = item.media_policy === "main_video_auto" && mainVideoContextAvailable();
            }
            if (!Object.prototype.hasOwnProperty.call(directOptions, "preferred_video_slot")
                    && item.media_policy === "main_video_auto"
                    && mainVideoContextAvailable()) {
                directOptions.preferred_video_slot = preferredVideoSlot();
            }
            if (!Object.prototype.hasOwnProperty.call(directOptions, "language")) directOptions.language = currentLang();
            if (!Object.prototype.hasOwnProperty.call(directOptions, "direction")) directOptions.direction = "auto";
            if (!setField("prompt_action_input", original)
                    || !setField("prompt_action_id", actionId)
                    || !setField("prompt_action_options", JSON.stringify(directOptions))) {
                reject(new Error(text("Prompt action parameters could not be prepared.", "提示词参数写入失败。")));
                return;
            }

            pending = true;
            pendingActionId = actionId;
            pendingAgentService = currentAgentService(item);
            pendingPromptField = null;
            previousPrompt = original;
            pendingDirectRequest = { resolve, reject };
            clickPromptActionTrigger(trigger).catch((error) => {
                pending = false;
                pendingActionId = "";
                pendingAgentService = null;
                pendingDirectRequest = null;
                stopPromptActionSpinner();
                previousPrompt = "";
                reject(error);
            });
        });
    };
    window.simpleAIPromptToolsHasText = function simpleAIPromptToolsHasText() {
        // The prompt tool is also the place where users can enter extra
        // instructions before an empty prompt is sent to the LLM.
        return !!promptButton();
    };
    window.addEventListener("simpai:system-params-updated", handlePresetSystemParamsUpdated);
    window.addEventListener("simpai:vlm-selection", () => {
        if (modal?.classList.contains("is-open")) renderExpansionEffort(modal);
    });
    window.addEventListener("simpai:preset-nav-completed", handlePresetNavigationCompleted);
    window.addEventListener("simpai:workspace-restored", handleWorkspaceRestored);
    window.addEventListener("resize", handlePresetPromptAgentHintViewportChange, { passive: true });
    window.addEventListener("resize", scheduleRegionalPromptPosition, { passive: true });
    window.addEventListener("scroll", handlePresetPromptAgentHintViewportChange, { capture: true, passive: true });
    window.visualViewport?.addEventListener("resize", handlePresetPromptAgentHintViewportChange, { passive: true });
    window.visualViewport?.addEventListener("scroll", handlePresetPromptAgentHintViewportChange, { passive: true });
    document.addEventListener("click", handlePresetNavigationButtonClick, true);
    if (typeof onUiLoaded === "function") onUiLoaded(() => {
        bindButton();
        schedulePresetPromptAgentHintInitialSync();
    });
    if (typeof onAfterUiUpdate === "function") onAfterUiUpdate(bindButton);
    schedulePresetPromptAgentHintInitialSync();
})();
