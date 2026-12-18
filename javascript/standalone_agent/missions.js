"use strict";
(() => {
    const dock = $("#missionDock"), cards = $("#missionCards"), dialog = $("#missionDialog");
    const title = $("#missionTitle"), objective = $("#missionObjective"), stepText = $("#missionStepText");
    const issue = $("#missionIssue");
    let rows = [], selected = null, activeStep = null, flight = null, timer = null;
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
    function render() {
        const visible = rows.filter(row => row.chat === current?.id);
        dock.hidden = !visible.length && current?.roleplay !== false;
        cards.replaceChildren();
        if (!visible.length) return;
        if (!visible.some(row => row.id === selected)) selected = visible[0].id;
        for (const mission of visible) {
            const card = node("article", "", "mission-card");
            card.dataset.mission = mission.id;
            card.classList.toggle("is-selected", mission.id === selected);
            const head = node("div", "", "mission-head");
            const button = node("button", "", "mission-select");
            button.type = "button";
            button.append(node("strong", mission.title), node("span", `${status(mission.state)} · ${progress(mission)}`));
            button.onclick = () => { selected = mission.id; render(); };
            const actions = node("div", "", "mission-actions");
            const pause = node("button", status(mission.state === "paused" ? "running" : "paused"));
            pause.type = "button";
            pause.title = t(mission.state === "paused" ? "Resume task" : "Pause task");
            pause.onclick = () => updateMission(mission, {state:mission.state === "paused" ? "running" : "paused", event:"manual_state"});
            actions.append(pause);
            head.append(button, actions);
            card.append(head, node("p", mission.objective, "mission-objective"));
            const list = node("div", "", "mission-steps");
            for (const step of mission.steps) {
                const row = node("div", "", "mission-step");
                row.classList.toggle("is-active", mission.id === selected && step.id === stepFor(mission)?.id);
                const mark = node("button", status(step.status), "mission-step-state");
                mark.type = "button";
                mark.title = t("Set task step status");
                mark.onclick = () => {
                    const next = step.status === "completed" ? "review" :
                        step.status === "review" ? "blocked" : "completed";
                    updateMission(mission, {step_id:step.id, status:next, event:"manual_step"});
                };
                const text = node("span", step.title);
                if (step.assets?.length) text.append(node("small", ` · ${step.assets.length} ${t("outputs")}`));
                const use = node("button", step.id === stepFor(mission)?.id ? t("Selected") : t("Use next"));
                use.type = "button";
                use.className = "mission-step-use";
                use.disabled = step.status === "completed" || step.id === stepFor(mission)?.id;
                use.onclick = () => { selected = mission.id; activeStep = step.id; render(); };
                row.append(mark, text, use);
                if (step.review) row.append(node("small", step.review, "mission-step-note"));
                list.append(row);
            }
            card.append(list);
            cards.append(card);
        }
    }
    async function refresh(chat = current) {
        if (!chat || chat.roleplay || flight) return;
        try {
            const result = await api({action:"list", chat:chat.id}, chat);
            rows = Array.isArray(result.missions) ? result.missions : [];
            render();
        } catch { /* The chat remains usable if the ledger is temporarily unavailable. */ }
    }
    async function updateMission(mission, patch) {
        if (flight) return;
        flight = true;
        try {
            const result = await api({action:"update", id:mission.id, revision:mission.revision, ...patch}, current);
            const index = rows.findIndex(row => row.id === result.id);
            if (index >= 0) rows[index] = result;
            render();
        } catch (error) {
            issue.textContent = t(error.message === "mission_changed" ? "Task changed elsewhere. Refreshing." : "Task update failed.");
            await refresh(current);
        } finally { flight = null; }
    }
    $("#missionNew").onclick = () => {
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
        const button = $("#missionCreate");
        button.disabled = true;
        try {
            const result = await api({action:"create", chat:current.id, title:name, objective:goal,
                steps:steps.map((text, index) => ({id:`step-${String(index + 1).padStart(2, "0")}`, title:text, kind:"task"}))}, current);
            rows.unshift(result);
            selected = result.id;
            activeStep = result.steps[0]?.id || null;
            dialog.close();
            render();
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
