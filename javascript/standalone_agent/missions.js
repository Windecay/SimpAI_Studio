"use strict";
(() => {
    const dock = $("#missionDock"), cards = $("#missionCards"), resize = $("#missionResize"), scroll = $("#scroll");
    const dialog = $("#missionDialog"), title = $("#missionTitle"), objective = $("#missionObjective"), stepText = $("#missionStepText");
    const issue = $("#missionIssue"), dockIssue = $("#missionDockIssue");
    let rows = [], selected = null, activeStep = null, flight = null, timer = null;
    let chatId, view = {}, loading = null, drag = null;
    const dockTitle = $("#missionDockTitle"), newTask = $("#missionNew");
    for (const el of [dockTitle, newTask, ...dialog.querySelectorAll("label span, button")]) {
        el.textContent = t(el.textContent);
    }
    stepText.placeholder = t(stepText.placeholder);
    cards.setAttribute("aria-label", dockTitle.textContent);
    resize.setAttribute("aria-label", t(resize.getAttribute("aria-label")));
    const viewKey = () => `agentMissionView:${chatId}`;
    function saveView() {
        try { sessionStorage.setItem(viewKey(), JSON.stringify(view)); } catch { /* Keep the in-memory state. */ }
    }
    const chatAtBottom = () => scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop <= 2;
    function resizeRange() {
        const chrome = dock.offsetHeight - cards.offsetHeight;
        const cap = Math.round(parseFloat(getComputedStyle(dock).maxHeight) || dock.offsetHeight);
        const spare = Math.max(0, scroll.clientHeight - (parseFloat(getComputedStyle(scroll).minHeight) || 0));
        const max = Math.max(0, Math.floor(Math.min(cap - chrome, cards.offsetHeight + spare)));
        return {min:Math.min(44, max), max};
    }
    function syncResize() {
        if (resize.hidden) return;
        const {min, max} = resizeRange();
        resize.setAttribute("aria-valuemin", min);
        resize.setAttribute("aria-valuemax", max);
        resize.setAttribute("aria-valuenow", cards.offsetHeight);
    }
    function setHeight(height, range) {
        const atBottom = chatAtBottom();
        view.height = Math.round(Math.max(range.min, Math.min(range.max, height)));
        cards.style.setProperty("--mission-height", `${view.height}px`);
        syncResize();
        if (atBottom) scroll.scrollTop = scroll.scrollHeight;
    }
    resize.onpointerdown = event => {
        if (!event.isPrimary || event.button !== 0) return;
        event.preventDefault();
        resize.focus({preventScroll:true});
        resize.setPointerCapture(event.pointerId);
        drag = {id:event.pointerId, y:event.clientY, height:cards.offsetHeight, range:resizeRange()};
    };
    resize.onpointermove = event => {
        if (event.pointerId === drag?.id) setHeight(drag.height + event.clientY - drag.y, drag.range);
    };
    resize.onlostpointercapture = event => {
        if (event.pointerId !== drag?.id) return;
        drag = null;
        saveView();
    };
    resize.onkeydown = event => {
        const range = resizeRange();
        const height = {ArrowUp:cards.offsetHeight - 16, ArrowDown:cards.offsetHeight + 16, Home:range.min, End:range.max}[event.key];
        if (height === undefined) return;
        event.preventDefault();
        setHeight(height, range);
        saveView();
    };
    const layout = new ResizeObserver(syncResize);
    layout.observe(cards);
    layout.observe(scroll);
    const labels = {
        planned:"Planned", running:"In progress", paused:"Paused", completed:"Completed",
        blocked:"Blocked", failed:"Failed", pending:"Pending", in_progress:"In progress",
        review:"Needs review", skipped:"Skipped"
    };
    const status = value => t(labels[value] || value);
    const api = async (body, chat) => (await request("/missions", body, false, chat?.id || current?.id || "")).json();
    const currentMission = () => rows.find(row => row.id === selected) || null;
    function stepFor(mission) {
        if (!mission) return null;
        const preferred = mission.steps.find(row => row.id === activeStep && row.status !== "completed");
        if (preferred) return preferred;
        return mission.steps.find(row => ["in_progress", "review", "pending"].includes(row.status)) || null;
    }
    function progress(mission) {
        const complete = mission.steps.filter(row => ["completed", "skipped"].includes(row.status)).length;
        return `${complete}/${mission.steps.length}`;
    }
    function render(reveal = null) {
        const atBottom = chatAtBottom(), top = cards.scrollTop;
        const focused = document.activeElement;
        const focusedCard = cards.contains(focused) ? focused.closest(".mission-card") : null;
        const focusedIndex = focusedCard ? [...focusedCard.querySelectorAll("button")].indexOf(focused) : -1;
        const visible = rows.filter(row => row.chat === chatId);
        const expanded = visible.some(row => row.id === view.expanded);
        dock.hidden = !current || !!current.roleplay;
        cards.hidden = !visible.length;
        resize.hidden = !expanded;
        dock.classList.toggle("is-expanded", expanded);
        cards.tabIndex = visible.length ? 0 : -1;
        if (Number.isFinite(view.height)) cards.style.setProperty("--mission-height", `${view.height}px`);
        else cards.style.removeProperty("--mission-height");
        cards.replaceChildren();
        if (!visible.some(row => row.id === selected)) {
            selected = expanded ? view.expanded : visible.find(row => row.id === view.selected)?.id || visible[0]?.id || null;
            activeStep = null;
        }
        for (const [index, mission] of visible.entries()) {
            const card = node("article", "", "mission-card");
            card.dataset.mission = mission.id;
            card.classList.toggle("is-selected", mission.id === selected);
            const head = node("div", "", "mission-head");
            const button = node("button", "", "mission-select");
            button.type = "button";
            const details = node("div");
            details.id = `missionDetails-${index}`;
            details.hidden = mission.id !== view.expanded;
            button.setAttribute("aria-controls", details.id);
            button.setAttribute("aria-expanded", String(!details.hidden));
            button.title = mission.title;
            button.append(node("strong", mission.title), node("span", `${status(mission.state)} · ${progress(mission)}`));
            button.onclick = () => {
                if (selected !== mission.id) activeStep = null;
                selected = view.selected = mission.id;
                view.expanded = details.hidden ? mission.id : null;
                saveView();
                render(mission.id);
            };
            const actions = node("div", "", "mission-actions");
            const paused = mission.state === "paused";
            const pause = node("button", t(paused ? "Resume task" : "Pause task"));
            pause.type = "button";
            pause.onclick = () => changeMission(mission, "update", {state:paused ? "running" : "paused", event:"manual_state"});
            const remove = node("button", t("Delete task"));
            remove.type = "button";
            remove.onclick = () => {
                if (!flight && confirm(`${t("Delete this task card? Generated results will be kept and submitted jobs will not be canceled.")}\n${mission.title}`)) {
                    changeMission(mission, "delete");
                }
            };
            actions.append(pause, remove);
            head.append(button, actions);
            card.append(head, details);
            cards.append(card);
            if (details.hidden) continue;
            const list = node("div", "", "mission-steps"), next = stepFor(mission);
            for (const step of mission.steps) {
                const row = node("div", "", "mission-step");
                row.classList.toggle("is-active", mission.id === selected && step.id === next?.id);
                const mark = node("button", status(step.status), "mission-step-state");
                mark.type = "button";
                mark.title = t("Set task step status");
                mark.onclick = () => {
                    const next = step.status === "completed" ? "review" :
                        step.status === "review" ? "blocked" : "completed";
                    changeMission(mission, "update", {step_id:step.id, status:next, event:"manual_step"});
                };
                const text = node("span", step.title);
                if (step.assets?.length) text.append(node("small", ` · ${step.assets.length} ${t("outputs")}`));
                const use = node("button", step.id === next?.id ? t("Selected") : t("Use next"));
                use.type = "button";
                use.className = "mission-step-use";
                use.disabled = step.status === "completed" || step.id === next?.id;
                use.onclick = () => { selected = mission.id; activeStep = step.id; render(); };
                row.append(mark, text, use);
                if (step.review) row.append(node("small", step.review, "mission-step-note"));
                list.append(row);
            }
            details.append(node("p", mission.objective, "mission-objective"), list);
        }
        cards.scrollTop = top;
        if (focusedCard || reveal) {
            const replacement = [...cards.children].find(card => card.dataset.mission === (reveal || focusedCard.dataset.mission));
            const control = replacement?.querySelector(".mission-select");
            const nextFocus = replacement?.querySelectorAll("button")[focusedIndex];
            if (focusedCard) (nextFocus && !nextFocus.disabled ? nextFocus : control || (visible.length ? cards : newTask)).focus({preventScroll:true});
            if (reveal && control) control.scrollIntoView({block:"nearest"});
        }
        syncResize();
        if (atBottom) scroll.scrollTop = scroll.scrollHeight;
    }
    async function refresh(chat = current) {
        if (chat !== current) return;
        const id = chat && !chat.roleplay ? chat.id : null;
        if (id !== chatId) {
            if (drag) {
                saveView();
                const pointer = drag.id;
                drag = null;
                if (resize.hasPointerCapture(pointer)) resize.releasePointerCapture(pointer);
            }
            chatId = id;
            loading = null;
            dockIssue.textContent = "";
            try { view = JSON.parse(sessionStorage.getItem(viewKey())) || {}; } catch { view = {}; }
            rows = [];
            selected = view.expanded || null;
            activeStep = null;
            cards.scrollTop = 0;
            render();
        }
        if (!id || flight || loading) return;
        const pending = loading = Symbol();
        try {
            const result = await api({action:"list", chat:id}, chat);
            if (chat !== current || loading !== pending) return;
            const next = Array.isArray(result.missions) ? result.missions : [];
            if (next.length === rows.length && next.every((row, i) => row.id === rows[i].id && row.revision === rows[i].revision)) return;
            rows = next;
            render();
        } catch { /* The chat remains usable if the ledger is temporarily unavailable. */ }
        finally { if (loading === pending) loading = null; }
    }
    async function changeMission(mission, action, patch) {
        if (flight) return;
        const chat = current, deleting = action === "delete";
        loading = null;
        flight = true;
        dockIssue.textContent = "";
        try {
            const result = await api({action, id:mission.id, revision:mission.revision, ...patch}, chat);
            if (chat !== current) return;
            if (deleting) {
                rows = rows.filter(row => row.id !== mission.id);
                if (view.expanded === mission.id) view.expanded = null;
                if (view.selected === mission.id) view.selected = null;
                saveView();
            } else {
                const index = rows.findIndex(row => row.id === result.id);
                if (index >= 0) rows[index] = result;
            }
            render();
        } catch (error) {
            if (chat !== current) return;
            const changed = error.message === "mission_changed";
            dockIssue.textContent = t(deleting ?
                (changed ? "Task changed elsewhere and was not deleted. Refreshing." : "Task deletion failed.") :
                (changed ? "Task changed elsewhere. Refreshing." : "Task update failed."));
        } finally {
            flight = null;
            refresh(current);
        }
    }
    newTask.onclick = () => {
        if (!current || current.roleplay) return;
        title.value = objective.value = stepText.value = issue.textContent = "";
        dialog.showModal();
        title.focus();
    };
    $("#missionCancel").onclick = () => dialog.close();
    $("#missionCreate").onclick = async () => {
        const name = title.value.trim(), goal = objective.value.trim() || name;
        const steps = stepText.value.split(/\r?\n/).map(item => item.trim()).filter(Boolean);
        if (!name || !steps.length || steps.length > 64) {
            issue.textContent = t("Enter a task name and one to 64 steps.");
            return;
        }
        const button = $("#missionCreate"), chat = current;
        button.disabled = true;
        try {
            const result = await api({action:"create", chat:chat.id, title:name, objective:goal,
                steps:steps.map((text, index) => ({id:`step-${String(index + 1).padStart(2, "0")}`, title:text, kind:"task"}))}, chat);
            dialog.close();
            if (chat !== current) return;
            loading = null;
            rows = [result, ...rows.filter(row => row.id !== result.id)];
            selected = view.selected = view.expanded = result.id;
            activeStep = result.steps[0]?.id || null;
            saveView();
            render(result.id);
        } catch (error) {
            issue.textContent = t(error.message || "Task creation failed.");
        } finally { button.disabled = false; }
    };
    window.refreshMissions = refresh;
    window.missionPlanBinding = chat => {
        if (chat !== current) return null;
        const mission = currentMission(), step = stepFor(mission);
        if (!mission || !step || mission.state === "paused" || step.status === "completed") return null;
        activeStep = step.id;
        return {id:mission.id, step_id:step.id};
    };
    timer = setInterval(() => refresh(current), 4000);
    window.addEventListener("beforeunload", () => clearInterval(timer));
})();
