"use strict";
(() => {
    const studio = $("#creation"), presets = $("#preset"), plan = $("#plan"), notice = $("#connection");
    const medium = $("#medium"), workflow = $("#workflow");
    const mode = $("#workflowMode"), workflowFile = $("#workflowFile");
    workflowFile.onclick = () => workflow.click();
    const isWorkflow = () => ["studio_workflow","workflow"].includes(medium.value);
    const jobs = new Map();
    const pendingEdits = new Map();
    const checkedRevisions = new Map();
    const resultPreferences = new Map();
    const states = {
        proposed:"Approve preview to send the selected references to the generation service.",
        choosing:"Choose settings before preview",
        planning:"Preparing prompt and checking models", ready:"Review the prompt before generating",
        confirmed:"Checking the approved plan", submitting:"Submitting to Studio", waiting:"Generating in Studio",
        review:"Reviewing the result", assessing:"Checking the result against your goal",
        done:"Completed", paused:"Paused", failed:"Generation failed",
        uncertain:"Submission was not confirmed. Check Studio before starting another job.",
        stopped:"Follow-up stopped. Any Studio generation continues."
    };
    const reasons = {
        approval_expired:"Automatic generation ended. Review this draft before submitting.",
        ...imageAPI.messages,
        cast_reference_mismatch:"The prompt lost or mixed up character references. Retry to rewrite it.",
        character_changed:"The card changed or was removed. Refresh and select it again.",
        character_not_found:"The card changed or was removed. Refresh and select it again.",
        roleplay_scope_required:"Pair with Studio to use your audiovisual library.",
        asset_not_found:"Check the references in Studio or choose text only.",
        character_media_conflict:"The script excludes references. Choose text only for the cast.",
        invalid_assessment:"The model did not return a usable assessment. The result was kept.",
        iteration_scope:"The proposed edit changed protected settings. Start a separate task to make those changes.",
        iteration_unavailable:"The current controls cannot make this improvement. Review the original result.",
        iteration_repeated:"This draft repeats earlier settings. No new generation was submitted.",
        iteration_limit:"The revision limit was reached.",
        assessment_stopped:"Iteration stopped. The result is still available.",
        choose_output:"Select one result to assess.",
        invalid_parameter:"The preset rejected the proposed settings.",
        prompt_lora_changed:"Keep the selected LoRA tags unchanged.",
        invalid_resolution:"This size is outside the preset's range. Choose a supported ratio and MP value.",
        cancel_unconfirmed:"Studio has not confirmed cancellation. Still tracking this run.",
        parameter_profile_changed:"The saved profile changed. Retry and select it again.",
        parameter_profile_missing:"No matching saved profile. Check the selected preset.",
        lora_unavailable:"No matching installed LoRA. Check the file or select another.",
        catalog_limit:"Too many results. Select a more specific preset.",
        incompatible_preset:"The selected preset does not support this task.",
        preset_not_found:"Preset not found in Studio. Check the preset name and task type in Create.",
        no_compatible_preset:"No compatible presets.",
        choose_image_provider:"Only an image API route was found. Select it in Create to use that provider.",
        comfy_connection_failed:"Cannot reach standalone ComfyD. Check its local address.",
        comfy_incompatible:"Use the updated standalone main_comfyd.py service.",
        comfy_changed:"ComfyD restarted. Preview the workflow again.",
        comfy_rejected:"ComfyD rejected the workflow. Check its nodes and inputs.",
        missing_model:"A model required by this workflow is missing.",
        missing_node:"A required workflow node is missing.",
        node_not_approved:"This workflow includes unsupported nodes.",
        needs_asset_binding:"Check the number of images, videos and audio files required by the workflow.",
        workflow_asset_changed:"The input changed. Attach the file and preview again.",
        workflow_upload_failed:"Could not upload the reference file.",
        insufficient_scope:"Pair with Studio again to allow media uploads and workflow imports.",
        invalid_workflow_edit:"The requested node edit is invalid. Check the workflow and try again.",
        workflow_unchanged:"The proposed workflow is unchanged. Specify which nodes or settings to change.",
        repair_limit:"Two repair attempts failed. Inspect the draft before editing it.",
        repair_repeated:"The model returned a previously rejected draft. Automatic repair stopped.",
        repair_changed_scope:"The revision dropped a node or changed a protected input or output. It was discarded.",
        repair_unavailable:"No compatible repair was found with the installed nodes and models.",
        needs_api_export:"Export the workflow in Comfy API format and try again.",
        invalid_workflow:"Workflow validation failed. Check inputs and links.",
        submission_uncertain:"Checking the original submission. Do not submit again.",
        studio_connection_failed:"Waiting to reconnect to Studio", identity_context_changed:"Studio identity changed. Reconnect.",
        pairing_required:"Pair with Studio to continue.", task_not_ready:"Check required models and inputs in Studio.",
        needs_prompt:"The prompt did not pass validation.", context_too_short:"Increase the model context size.",
        missing_output:"Some requested outputs are missing or unsupported.", preview_changed:"Settings changed. Preview again.",
        interrupted:"The service was restarted.", asset_unavailable:"Output unavailable.",
        mission_not_active:"Resume the task card before continuing.",
        job_changed:"This task changed. Check its current status."
    };
    const verdicts = {met:"Goal met", revise:"Revision proposed", uncertain:"Not enough visual evidence",
        repeated:"The result matches an earlier version. Iteration stopped.", limit:"Revision limit reached"};
    function iterationOptions(job, after) {
        const panel = node("div", "", "iteration-options");
        const choice = node("select");
        const finalVersion = job.iteration === job.iteration_limit;
        if (!after) {
            const label = node("label");
            label.append(node("span", t("After this task")));
            choice.ariaLabel = t("After this task");
            choice.className = "result-mode";
            choice.append(new Option(t("Finish without review"),"off"),
                new Option(t(vision && job.task !== "audio_to_music" ? "Review only" : "Summarize only"),"review"));
            if ((job.can_iterate || finalVersion) && !job.batch_total) {
                choice.append(new Option(t(finalVersion ? "Check this final version against the goal" : "Review and improve"),"improve"));
            }
            choice.value = job.iterate && choice.options.length > 2 ? "improve" : job.auto_review ? "review" : "off";
            label.append(choice);
            panel.append(label);
        }
        const fields = node("div");
        const goal = node("input");
        goal.type = "text"; goal.maxLength = 1200; goal.value = job.goal || "";
        goal.placeholder = t("Visual goal (optional). Defaults to your original request.");
        goal.ariaLabel = t("Visual goal");
        fields.append(goal);
        const pick = node("select");
        if (after && job.assets.length > 1) {
            pick.ariaLabel = t("Result to assess");
            if (job.assets.length <= 4) pick.append(new Option(t("Assess all results"), ""));
            job.assets.forEach((asset,i) => pick.append(new Option(`${t("Result")} ${i+1} · ${t(
                asset.mime.startsWith("image/") ? "Image" : "Video")}`, String(i))));
            if (job.assess_index != null) pick.value = String(job.assess_index);
            fields.append(pick);
        }
        fields.append(node("div", t(finalVersion ? "Assessment only. No further drafts." :
            "Up to two revisions per result."), "job-state"));
        if (remote && job.task === "workflow" && !finalVersion) fields.append(node("div",
            t("The API model receives sampled results and, if needed, the graph and node settings."), "job-state"));
        fields.hidden = !after && choice.value !== "improve";
        choice.onchange = () => { fields.hidden = choice.value !== "improve"; };
        if (!after) {
            const remembered = resultPreferences.get(job.id);
            if (remembered && [...choice.options].some(o => o.value === remembered.mode)) {
                choice.value = remembered.mode;
                goal.value = remembered.goal;
                choice.onchange();
            }
            const remember = () => resultPreferences.set(job.id,{mode:choice.value,goal:goal.value});
            choice.addEventListener("change",remember);
            goal.addEventListener("input",remember);
        }
        panel.append(fields);
        return {panel, values:() => ({auto_review:after || choice.value !== "off", iterate:after || choice.value === "improve", goal:goal.value.trim(),
            ...(pick.value ? {index:Number(pick.value)} : {})})};
    }
    function comparison(job, row) {
        const previous = jobs.get(job.parent_id);
        if (!previous || previous.chat !== job.chat || previous.backend !== job.backend) return;
        const index = previous.assess_index ?? 0;
        if (!previous.assets?.[index] || !job.assets?.[index]) return;
        const button = node("button", t("Compare versions"));
        button.onclick = async () => {
            button.disabled = true;
            try {
                const pair = [previous, job];
                const blobs = await Promise.all(pair.map(async item => (await request(`/result/${item.id}/${index}`)).blob()));
                if (!button.isConnected || current.id !== job.chat) return;
                const grid = node("div", "", "version-compare");
                pair.forEach((item, i) => {
                    const figure = node("figure");
                    const media = node(item.assets[index].mime.startsWith("image/") ? "img" : "video");
                    media.controls = true;
                    media.src = URL.createObjectURL(blobs[i]);
                    const title = `${t("Version")} ${(item.iteration || 0)+1} · ${t("Result")} ${index+1}`;
                    media.setAttribute("aria-label", title);
                    figure.append(node("figcaption", title), media);
                    grid.append(figure);
                });
                button.replaceWith(grid);
            } catch (e) { error(e); button.disabled = false; }
        };
        row.append(button);
    }
    const issueNames = {
        invalid_input_value:"Invalid input value", missing_input:"Required input missing",
        unknown_input:"Unknown input",
        missing_model:"Model not installed", missing_node:"Node not installed",
        invalid_link:"Invalid connection", link_type_mismatch:"Incompatible node connection",
        workflow_cycle:"Circular connection", missing_output_node:"No output node",
        batch_limit_exceeded:"Batch limit exceeded", shape_mismatch:"Incompatible tensor sizes",
        invalid_dimensions:"Invalid dimensions", node_value_error:"Node rejected a value",
        node_type_error:"Unexpected type", node_index_error:"Index out of range",
        node_key_error:"Missing field", division_by_zero:"Division by zero"
    };
    function repairReport(job) {
        const report = node("div", "", "repair-report");
        const entries = [...job.repair_history];
        if (job.problem && (job.can_repair || job.error === "repair_limit")) entries.push(job.problem);
        entries.forEach((entry, i) => {
            const title = t(entry.phase === "execution" ? "Execution failed" : "Preview failed");
            const issues = entry.issues.map(item => {
                const location = [item.node_id, item.input].filter(Boolean).join(".");
                return [location, t(issueNames[item.code] || "Workflow validation failed. Check inputs and links.")].filter(Boolean).join(" · ");
            });
            const attempt = i < job.repair_count ? `${t("Repair")} ${i+1}/${job.repair_limit} · ` : "";
            report.append(node("div", `${attempt}${title}: ${issues.join("; ")}`));
        });
        if (job.can_repair) report.append(node("div", t(remote
            ? "Repair sends the graph and node settings to your API model. Review the result before running."
            : "The model can revise a copy. Review it before running.")));
        return report;
    }
    for (const el of document.querySelectorAll("#creation option,#plan,#creation p,#resultOptions label span")) el.textContent = t(el.textContent);
    $("#create").textContent = t("Studio creation");
    const call = async data => (await request("/jobs", data)).json();
    const routes = {cloud:"Image API · Direct", studio_cloud:"Image API · Studio account", studio:"Studio presets",
        studio_workflow:"ComfyD · Studio", comfy:"ComfyD · Standalone"};
    let grants = [];
    // Messages and cards arrive separately. Rebuild their original positions without
    // remounting active replies, previews, or the media player on a status update.
    window.orderJobCards = (chat, mounted = false) => {
        const cards = [], inputs = new Map(), replies = new Map(), turns = new Map(), plain = [];
        for (const item of chat.turns) {
            if (item.job) cards.push(item);
            else if (item.jobInput) inputs.set(item.jobInput, item);
            else {
                plain.push(item);
                if (item.turnId) turns.set(item.turnId, plain.length);
                if (item.existing_job) replies.set(item.existing_job, plain.length);
            }
        }
        if (!cards.length) return;
        const groups = new Map(), positions = new Map();
        cards.sort((a,b) => jobs.get(a.job).created - jobs.get(b.job).created);
        let earlierRows = 0;
        for (const card of cards) {
            const job = jobs.get(card.job), source = turns.get(job.source_turn);
            const scene = ["scene", "scene_reference"].includes(job.roleplay_target?.kind);
            const anchor = turns.get(job.after_turn) ?? source;
            let at = replies.get(job.id) ?? positions.get(job.parent_id);
            if (at == null && anchor != null) at = anchor + Number(!scene && plain[anchor]?.role === "assistant");
            if (at == null && scene) at = plain.length;
            if (at == null && job.after_turn === "") at = 0;
            if (at == null && job.history_count < 24) {
                // Older panel jobs kept a bounded history that included earlier cards.
                at = Math.max(0, job.history_count - earlierRows);
                if (plain[at]?.role === "assistant") at++;
            }
            at = Math.min(at ?? plain.length, plain.length);
            positions.set(job.id, at);
            if (!groups.has(at)) groups.set(at, []);
            const group = groups.get(at);
            if (!source && inputs.has(job.id)) group.push(inputs.get(job.id));
            group.push(card);
            earlierRows += !source && inputs.has(job.id) ? 2 : 1;
        }
        const ordered = [];
        for (let i = 0; i <= plain.length; i++) {
            if (groups.has(i)) ordered.push(...groups.get(i));
            if (i < plain.length) ordered.push(plain[i]);
        }
        if (mounted) {
            const shown = chat.roleplay ? chat.turns.slice(-messages.children.length) : chat.turns;
            const nodes = new Map(shown.map((item, i) => [item, messages.children[i]]));
            const visible = chat.roleplay ? ordered.slice(-80) : ordered;
            if (chat.roleplay) {
                const keep = new Set(visible);
                for (const item of shown) if (!keep.has(item)) nodes.get(item)?.remove();
            }
            for (let i = visible.length - 1; i >= 0; i--) {
                const item = visible[i], existing = nodes.get(item);
                if (existing && !item.job && !item.jobInput) continue;
                const el = existing || render(item), next = nodes.get(visible[i + 1]) || null;
                if (!el.isConnected || el.nextElementSibling !== next) messages.insertBefore(el, next);
                nodes.set(item, el);
            }
        }
        chat.turns = ordered;
    };
    window.creationTarget = id => {
        const job = jobs.get(id);
        if (pendingEdits.has(id) || promptEditor.blocked(id)) return;
        if (job?.chat === current?.id && job.state === "ready" && job.approval_route === "studio") {
            return {id, revision:job.revision};
        }
    };
    window.creationSettingsTarget = () => {
        const latest = [...jobs.values()].filter(job => job.chat === current?.id && !job.cast)
            .sort((a,b) => b.created - a.created)[0];
        if (latest?.backend === "studio" && ["ready","stopped"].includes(latest.state) &&
            !pendingEdits.has(latest.id) && !promptEditor.blocked(latest.id)) {
            return {id:latest.id, revision:latest.revision};
        }
    };
    window.flushJobEdits = async chat => {
        for (const edit of pendingEdits.values()) {
            if (edit.chat === chat && !await edit.flush()) return false;
        }
        return true;
    };
    window.jobResultOverride = id => [...messages.querySelectorAll(".job[data-state=ready]")]
        .find(row => row.dataset.job === id)?.resultOptions?.();
    // Only fetch nearby previews. A long chat may contain hundreds of older results.
    const previews = new IntersectionObserver(entries => {
        for (const {target, isIntersecting} of entries) {
            if (isIntersecting && target.isConnected && !target.disabled) target.click();
        }
    }, {root:$("#scroll"), rootMargin:"480px"});
    const collapsedJobs = new Set(), expandedJobs = new Set();
    const autoCollapsedJobs = new Set(), deliveredJobs = new Set();
    const sampling = new IntersectionObserver(entries => {
        for (const {target, isIntersecting} of entries) {
            target.classList.toggle("nearby", isIntersecting);
            if (isIntersecting) loadSamplingFrame(target);
        }
    }, {root:$("#scroll"), rootMargin:"480px"});
    async function loadSamplingFrame(figure) {
        const {job, frame} = figure.dataset;
        if (!figure.isConnected || document.hidden || !figure.classList.contains("nearby") ||
            figure.dataset.loaded === frame || figure.dataset.loading === frame) return;
        figure.dataset.loading = frame;
        let url;
        try {
            const response = await request(`/sampling-preview/${job}/${frame}`);
            const image = new Image();
            image.alt = figure.querySelector("figcaption").textContent;
            image.src = url = URL.createObjectURL(await response.blob());
            await image.decode();
            if (!figure.isConnected || figure.dataset.frame !== frame || jobs.get(job)?.preview_id !== frame) return;
            image.style.setProperty("--frame-ratio", String(image.naturalWidth/image.naturalHeight));
            const pane = $("#scroll"), bottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 100;
            const old = figure.querySelector("img");
            if (old) {
                URL.revokeObjectURL(old.src);
                old.replaceWith(image);
            } else figure.prepend(image);
            figure.dataset.loaded = frame;
            url = null;
            if (bottom) pane.scrollTop = pane.scrollHeight;
        } catch {
            // A newer frame or the finished output may already have replaced this frame.
        } finally {
            if (url) URL.revokeObjectURL(url);
            if (figure.dataset.loading === frame) delete figure.dataset.loading;
        }
    }
    function samplingFigure(job) {
        const old = [...messages.querySelectorAll(".job-sampling")].find(el => el.dataset.job === job.id);
        const figure = old || node("figure", "", "job-sampling");
        if (!old) {
            figure.dataset.job = job.id;
            figure.tabIndex = 0;
            figure.setAttribute("role","button");
            figure.setAttribute("aria-label",t("Enlarge sampling preview"));
            figure.setAttribute("aria-expanded","false");
            figure.onclick = () => {
                const enlarged = figure.classList.toggle("enlarged");
                figure.setAttribute("aria-expanded",String(enlarged));
                figure.setAttribute("aria-label",t(enlarged ? "Shrink sampling preview" : "Enlarge sampling preview"));
                figure.scrollIntoView({block:"nearest"});
            };
            figure.onkeydown = event => {
                if (event.key === "Enter" || event.key === " " || (event.key === "Escape" && figure.classList.contains("enlarged"))) {
                    event.preventDefault();
                    figure.click();
                }
            };
            figure.append(node("figcaption", t(job.task.includes("video") ? "Video sampling preview" : "Sampling preview")));
            sampling.observe(figure);
        }
        figure.dataset.frame = job.preview_id;
        if (old) queueMicrotask(() => loadSamplingFrame(figure));
        return figure;
    }
    async function loadOutput(job, index, button) {
        previews.unobserve(button);
        button.disabled = true;
        button.textContent = t("Loading result…");
        try {
            const blob = await (await request(`/result/${job.id}/${index}`)).blob();
            if (!button.isConnected || current.id !== job.chat) return;
            const image = job.assets[index].mime.startsWith("image/");
            const media = node(image ? "img" : job.assets[index].mime.startsWith("audio/") ? "audio" : "video");
            media.dataset.outputIndex = index;
            if (image) {
                media.alt = `${t("Result")} ${index + 1}`;
                media.tabIndex = 0;
                media.setAttribute("role","button");
                media.onclick = () => explorer.result(job.id, index);
                media.onkeydown = e => {
                    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); media.click(); }
                };
            } else media.controls = true;
            media.onerror = () => {
                URL.revokeObjectURL(media.src);
                if (media.isConnected) media.replaceWith(button);
            };
            const pane = $("#scroll");
            const pinned = () => pane.scrollHeight - pane.scrollTop - pane.clientHeight < 95;
            media.src = URL.createObjectURL(blob);
            if (image) {
                try { await media.decode(); }
                catch { URL.revokeObjectURL(media.src); return; }
                if (!button.isConnected || current.id !== job.chat) {
                    URL.revokeObjectURL(media.src);
                    return;
                }
            }
            const bottom = pinned();
            button.replaceWith(media);
            if (bottom) {
                pane.scrollTop = pane.scrollHeight;
                if (!image) {
                    const position = pane.scrollTop;
                    media.addEventListener("loadedmetadata", () => {
                        if (media.isConnected && pane.scrollTop >= position - 1) pane.scrollTop = pane.scrollHeight;
                    }, {once:true});
                }
            }
        } catch {
            // Keep the manual retry in place for unavailable or expired assets.
        } finally {
            button.disabled = false;
            button.textContent = `${t("View output")} ${index + 1}`;
        }
    }

    window.useJobReference = (job, index) => {
        if (current.id !== job.chat || active || reading || job.state !== "done") return;
        if (pending.some(x => x.job === job.id && x.index === index)) return;
        const type = job.assets[index].mime.split("/")[0];
        if (pending.length >= 4 || (type !== "image" && pending.filter(x => x.type === type).length >= 3)) {
            $("#message").textContent = t("Attach up to four files, including up to three videos or three audio files.");
            return;
        }
        pending.push({job:job.id, index, type, name:`${t("Result")} ${index+1} · ${job.instruction.slice(0,24)}`});
        attachmentsChanged();
        input.focus();
    };
    function outputButton(job, index) {
        const view = node("button", `${t("View output")} ${index + 1}`);
        view.dataset.outputIndex = index;
        view.onclick = () => loadOutput(job, index, view);
        if (job.assets[index].mime.startsWith("image/")) previews.observe(view);
        return view;
    }
    window.layoutIllustrations = chat => {
        if (!chat || chat !== current || chat.roleplay) return;
        const previousDelivery = new Set(deliveredJobs);
        deliveredJobs.clear();
        const byTurn = new Map(), incomplete = new Set(), missing = new Map();
        const repaired = new Set([...jobs.values()].filter(j => j.chat === chat.id && j.replaces_image &&
            j.state === "done" && j.assets?.length).map(j => j.replaces_image));
        for (const job of jobs.values()) {
            if (job.chat !== chat.id || !job.source_turn) continue;
            if (job.state !== "done" || !job.assets?.length) {
                if (repaired.has(job.replaces_image || job.id)) continue;
                if (job.mission_id && ["failed","uncertain","stopped"].includes(job.state)) {
                    if (!missing.has(job.source_turn)) missing.set(job.source_turn, new Map());
                    missing.get(job.source_turn).set(`missing-image:${job.id}`, job.state);
                }
                incomplete.add(job.source_turn);
                continue;
            }
            for (const [index,asset] of (job.assets || []).entries()) {
                if (!asset.mime.startsWith("image/")) continue;
                if (!byTurn.has(job.source_turn)) byTurn.set(job.source_turn, []);
                byTurn.get(job.source_turn).push({job,index});
            }
        }
        let turn;
        chat.turns.forEach((item,i) => {
            if (item.job || item.jobInput) return;
            if (item.role === "user") turn = item.turnId;
            else if (item.role === "assistant" && turn) {
                const host = messages.children[i]?.querySelector(".reply-text");
                transcript.illustrate(host, byTurn.get(turn) || [], outputButton,
                                      !incomplete.has(turn), missing.get(turn));
                for (const match of host?.delivery?.matchAll(/chat-image:([\w-]+):\d+/g) || []) {
                    deliveredJobs.add(match[1]);
                }
                turn = null;
            }
        });
        for (const job of jobs.values()) {
            if (job.chat !== chat.id || job.state !== "done" || !job.assets?.length) continue;
            const delivered = deliveredJobs.has(job.id);
            let cardChanged = previousDelivery.has(job.id) !== delivered;
            if (delivered && !collapsedJobs.has(job.id) && !expandedJobs.has(job.id)) {
                collapsedJobs.add(job.id);
                autoCollapsedJobs.add(job.id);
                cardChanged = true;
            } else if (!delivered && autoCollapsedJobs.delete(job.id)) {
                collapsedJobs.delete(job.id);
                cardChanged = true;
            }
            if (cardChanged) {
                const item = chat.turns.find(turn => turn.job === job.id);
                const card = messages.querySelector(`.job[data-job="${CSS.escape(job.id)}"]`);
                if (item && card) card.replaceWith(window.jobCard(item));
            }
        }
    };
    function outputs(job, row, controls) {
        const gallery = node("div", "", "job-gallery");
        const old = [...messages.querySelectorAll(".job")].find(card => card.dataset.job === job.id);
        for (const [index, asset] of job.assets.entries()) {
            const figure = node("figure");
            const previous = old?.querySelector(`[data-output-index="${index}"]`);
            if (previous) figure.append(previous);
            else figure.append(outputButton(job,index));
            const tools = job.assets.length === 1 ? controls : node("figcaption", "", "job-output-tools");
            const label = {image:"Use image",video:"Use video",audio:"Use audio"}[asset.mime.split("/")[0]];
            if (job.state === "done" && label) {
                const reuse = node("button", `${t(label)} ${index + 1}`);
                reuse.onclick = () => window.useJobReference(job, index);
                tools.append(reuse);
            }
            if (job.state === "done" && asset.mime.startsWith("image/") &&
                ["state_image", "scene_reference"].includes(job.roleplay_target?.kind) && window.adoptRoleplayJob) {
                const adopt = (label, mode) => {
                    const button = node("button", `${t(label)} ${index + 1}`);
                    button.onclick = async () => {
                        button.disabled = true;
                        try {
                            await window.adoptRoleplayJob(job, index, mode);
                            await refresh();
                        } catch (errorValue) { error(errorValue); button.disabled = false; }
                    };
                    tools.append(button);
                };
                if (job.roleplay_target.kind === "scene_reference") adopt("Add to scene library", "scene_reference");
                else {
                    adopt("Adopt as current state", "current");
                    adopt("Add to state history", "history");
                }
            }
            projectOutputs.mount(job, index, tools);
            if (tools !== controls) figure.append(tools);
            gallery.append(figure);
        }
        row.append(gallery);
        const settings = job.settings || {};
        const models = settings.models || (settings.base_model ? [settings.base_model] : []);
        const loras = settings.selected_loras || [];
        if (models.length || loras.length) {
            const details = [];
            if (settings.base_model) details.push(`${t("Main model")}: ${settings.base_model}`);
            const secondary = models.filter(name => name !== settings.base_model);
            if (secondary.length) details.push(`${t("Models")}: ${secondary.join(" · ")}`);
            if (loras.length) details.push(`LoRA: ${loras.map(item => `${item.name} · ${item.weight}`).join(" · ")}`);
            row.append(node("div", details.join(" · "), "job-result-model-info"));
        }
    }

    function updatePlanLabel() {
        const route = medium.value === "cloud" ? "cloud" : medium.value === "workflow" ? "comfy" :
            medium.value === "studio_workflow" ? "studio_workflow" : presets.value === "GeneralAPIImage" ? "studio_cloud" : "studio";
        const auto = grants.some(g => g.chat === current?.id && g.scope === "chat" && g.route === route);
        plan.textContent = t(route === "cloud" ? (cloudDraftPending === generation ? "Creating image draft…" : auto ? "Draft and generate" : "Prepare image draft") :
            auto ? "Preview and run" : "Preview");
        if (route === "cloud") plan.title = t(auto ? "An existing approval allows automatic generation." :
            "Create a task card to check the prompt and confirm generation.");
        else plan.removeAttribute("title");
    }
    presets.onchange = updatePlanLabel;
    window.showGenerationGrants = () => {
        updatePlanLabel();
        const bar = $("#generationGrants");
        const visible = grants.filter(g => g.chat === current?.id && !current.roleplay);
        const version = JSON.stringify(visible);
        if (bar.dataset.version === version) return;
        bar.dataset.version = version;
        bar.hidden = !visible.length;
        bar.replaceChildren();
        for (const g of visible) {
            const remaining = g.remaining == null ? t("Unlimited") : t("{n} submissions left").replace("{n}", g.remaining);
            const line = node("div");
            const text = [t(g.scope === "chat" ? "Auto · This chat" : g.mission_id ? "Auto · This task" : "Auto · This generation card"),
                t(routes[g.route]),g.label,remaining].filter(Boolean).join(" · ");
            const revoke = node("button", t("Revoke"));
            revoke.type = "button";
            revoke.onclick = async () => {
                revoke.disabled = true;
                try {
                    await call({action:"revoke_approval", approval_id:g.id, chat:g.chat, backend:g.backend});
                    await refresh();
                } catch (e) { error(e); revoke.disabled = false; }
            };
            line.append(node("span",text),revoke);
            bar.append(line);
        }
    };
    function approvals(job, row) {
        const panel = node("div","","generation-approval");
        const mode = node("select"), limit = node("select");
        mode.ariaLabel = t("Generation approval");
        limit.ariaLabel = t("Submission limit including this one");
        mode.append(new Option(t("Ask every time"),"ask"),
            new Option(t(job.approval_mission ? "Auto · This task" : "Auto · This generation card"),"task"),
            new Option(t("Auto · This chat"),"chat"));
        for (const n of [2,3,5,10,0]) limit.append(new Option(n ? t("{n} submissions").replace("{n}",n) : t("Unlimited"),String(n)));
        limit.value = "5";
        limit.hidden = true;
        const hint = node("div","","job-state");
        mode.onchange = () => {
            const manual = mode.value === "ask";
            limit.hidden = manual;
            const scopeHint = mode.value === "task" ? (job.approval_mission ?
                "Includes this submission and later image steps in this task on the same route. Ends when the task finishes or Agent stops." :
                "Only this generation card and its follow-up iterations. Includes this submission.") :
                "Includes this submission. Ends when Agent stops.";
            hint.textContent = manual ? "" : `${t(routes[job.approval_route])} · ${t(scopeHint)}`;
        };
        panel.append(mode,limit,hint);
        row.append(panel);
        return () => mode.value === "ask" ? {} : {approval:{scope:mode.value, limit:Number(limit.value)}};
    }
    $("#pickWorkflow").textContent = t("Workflow library");
    $("#pickWorkflow").onclick = () => resources.open(true);
    window.selectAgentWorkflow = (file, edit) => {
        const available = value => Array.from(medium.options).some(o => o.value === value && !o.disabled);
        if ($("#create").hidden || active || current.roleplay || reading) return false;
        if (!isWorkflow() || !available(medium.value)) medium.value = available("workflow") ? "workflow" : "studio_workflow";
        if (!available(medium.value)) return false;
        editing = file;
        workflow.value = "";
        mode.value = edit ? "edit" : "original";
        studio.hidden = false;
        list();
        return true;
    };
    function error(e) {
        $("#message").textContent = errors[e.message] || t(reasons[e.message] || "Check the service and permissions.");
    }
    let generation = 0, pairing = null, editing = null, cloudDraftPending = null;
    window.syncImageDraftButton = () => {
        if (!studio.hidden && medium.value === "cloud") {
            plan.disabled = cloudDraftPending === generation || !imageAPI.ready() || !input.value.trim();
        }
    };
    const guide = $("#creationGuide"), action = $("#creationAction");
    const labels = {offline:"Not connected", connecting:"Connecting", pairing:"Pairing required",
        unavailable:"Unavailable", connected:"Connected"};
    const service = () => medium.value === "cloud" ? "cloud" : medium.value === "workflow" ? "comfy" : "studio";
    let connections = {}, lastStatus = "";
    const cloudStatusByChat = new Map();
    function showServices() {
        const selected = service(), create = $("#create");
        const state = key => (key === selected && studio.dataset.blocked) || connections[key] || "offline";
        const cloud = selected === "cloud" && !studio.hidden;
        if (cloud && current?.id) cloudStatusByChat.set(current.id, imageAPI.configured());
        const cloudConfigured = cloud ? imageAPI.configured() : cloudStatusByChat.get(current?.id) === true;
        const selectedState = selected === "cloud"
            ? cloudConfigured ? "configured" : connections.cloud || "offline"
            : state(selected);
        studio.toggleAttribute("data-image-api", cloud);
        const cloudLabel = cloud ? t(imageAPI.configured() ? "Image API configured" : "Image API not configured") : "";
        const summary = [selected, state("studio"), state("comfy"), selectedState, studio.dataset.label, cloudLabel].join("|");
        if (summary === lastStatus) return;
        lastStatus = summary;
        const badges = (cloud ? [] : selected === "comfy" ? ["comfy","studio"] : ["studio","comfy"]).map(key => {
            const name = key === "studio" ? "Studio" : t("ComfyD · Standalone");
            const label = (key === selected && studio.dataset.label) || t(labels[state(key)] || "Unavailable");
            const badge = node("span", `${name}: ${label}`, "creation-service");
            badge.dataset.state = state(key);
            if (key === selected) badge.setAttribute("aria-current","true");
            return badge;
        });
        if (cloudLabel) {
            const badge = node("span", cloudLabel, "creation-service");
            badge.dataset.state = imageAPI.configured() ? "configured" : "offline";
            badge.setAttribute("aria-current", "true");
            badges.unshift(badge);
        }
        $("#creationServices").replaceChildren(...badges);
        create.title = badges.length ? badges.map(badge => badge.textContent).join("  ·  ") :
            selected === "cloud" ? t(cloudConfigured ? "Image API configured" : "Image API not configured") : "";
        create.dataset.state = selectedState;
    }
    window.syncImageService = showServices;
    function clearAccess() {
        clearTimeout(pairing);
        delete studio.dataset.blocked;
        delete studio.dataset.label;
        action.replaceChildren();
        guide.textContent = "";
    }
    function blocked(state, label, message, control) {
        studio.dataset.blocked = state;
        studio.dataset.label = t(label);
        plan.disabled = true;
        if (!presets.hidden) {
            presets.disabled = true;
            presets.replaceChildren(new Option(t(state === "pairing" ? "Presets load after approval" : "Presets unavailable"), ""));
        }
        guide.textContent = t(message);
        action.replaceChildren(control);
        showServices();
    }
    function pairPrompt(serial, reason) {
        const failed = reason === "pairing_failed", limited = reason === "insufficient_scope";
        const button = node("button", t(failed ? "Retry pairing" : limited ? "Update permissions" : "Pair with Studio"));
        button.type = "button";
        blocked("pairing", failed ? "Pairing failed" : limited ? "More permissions needed" : "Pairing required",
            failed ? "Authorization was not completed. Try pairing again." :
            limited ? "Allow the Agent to submit tasks and upload media in Studio." :
            "Pair to use Studio presets and workflows. Standalone ComfyD is not required.", button);
        button.onclick = async () => {
            button.disabled = true;
            button.textContent = t("Requesting access…");
            const stale = () => serial !== generation || studio.hidden;
            const poll = async () => {
                if (stale()) return;
                try {
                    const {pairing: info} = await call({action:"pairing"});
                    if (stale()) return;
                    if (!info) return list();
                    if (info.error) throw new Error(info.error);
                    if (info.url && action.firstElementChild?.getAttribute("href") !== info.url) {
                        const link = node("a", t("Open Studio to approve"));
                        link.href = info.url;
                        link.target = "_blank";
                        link.rel = "noopener noreferrer";
                        blocked("pairing", "Waiting for approval", "Check the code and click Allow in Studio:", link);
                        guide.append(" ", node("strong",info.code));
                    }
                    pairing = setTimeout(poll, 2000);
                } catch {
                    if (!stale()) pairPrompt(serial, "pairing_failed");
                }
            };
            try {
                await call({action:"pair"});
                await poll();
            } catch {
                if (!stale()) pairPrompt(serial, "pairing_failed");
            }
        };
    }
    function workflowOptions() {
        const fresh = mode.value === "new", file = workflow.files[0];
        workflowFile.hidden = fresh;
        plan.disabled = !fresh && !editing && (!file || file.size > 2097152);
        notice.textContent = file && plan.disabled ? t("Select a workflow JSON up to 2 MB.") : "";
        $("#creationHint").textContent = t(mode.value === "original"
            ? "Run the original workflow. Add files of the same type in node order."
            : remote ? "The API model receives node settings and the graph for editing. Review the draft before running."
                     : "Describe the workflow or changes below. Add files of the same type in node order.");
    }
    async function list() {
        const serial = ++generation;
        syncResultOptions();
        clearAccess();
        showServices();
        imageAPI.reset();
        presets.replaceChildren();
        presets.disabled = true;
        updatePlanLabel();
        plan.disabled = true;
        notice.replaceChildren();
        const direct = isWorkflow();
        $("#pickWorkflow").hidden = !direct;
        mode.hidden = !direct;
        workflowFile.hidden = !direct || mode.value === "new";
        const filename = editing?.name || workflow.files[0]?.name;
        workflowFile.textContent = filename || t("Choose workflow JSON");
        workflowFile.title = filename ? `${t("Replace workflow")} · ${filename}` : workflowFile.textContent;
        const cloud = medium.value === "cloud";
        presets.hidden = direct || cloud;
        $("#combination").hidden = direct || cloud;
        if (cloud) {
            guide.textContent = t("Direct Image API works without Studio or ComfyD.");
            return imageAPI.open();
        }
        $("#creationHint").textContent = t(medium.value.startsWith("text_")
            ? "Describe the result below. Task history is saved on this computer."
            : "Preview sends the selected files to Studio. Add the target first, then the references.");
        if (medium.value === "workflow") return workflowOptions();
        try {
            if (direct) {
                await call({action:"connect"});
                if (generation === serial) workflowOptions();
                return;
            }
            presets.append(new Option(t("Loading presets…"), ""));
            const result = await call({action:"presets", task:medium.value,
                upload:sources().some(x => x.url || jobs.get(x.job)?.backend !== "studio")});
            if (generation !== serial) return;
            presets.replaceChildren();
            if (result.presets.length) presets.append(new Option(t("Auto-select preset"), ""));
            for (const id of result.presets) presets.append(new Option(id === "GeneralAPIImage"
                ? t("Image API · Studio account") : id, id));
            presets.disabled = plan.disabled = !presets.options.length;
            updatePlanLabel();
            if (plan.disabled) presets.append(new Option(t("No compatible presets."), ""));
        } catch (e) {
            if (generation !== serial) return;
            if (["pairing_required","insufficient_scope","authorization_expired","authorization_revoked",
                "invalid_agent_credential"].includes(e.message)) return pairPrompt(serial, e.message);
            const retry = node("button", t("Retry"));
            retry.type = "button";
            retry.onclick = list;
            blocked("unavailable", "Unavailable", e.message === "studio_connection_failed" ?
                "Check that Studio is running in the launcher, then retry." :
                errors[e.message] || reasons[e.message] || "Check the service and permissions.", retry);
        }
    }
    let fallbackRoute = false, referenceBase = "";
    function withReferences(task) {
        const types = pending.filter(x => x.job || x.local || x.url).map(x => x.type || "image");
        const images = types.filter(x => x === "image").length;
        if (types.includes("video")) {
            if (["video_edit","video_extend","video_upscale","video_object_removal","video_outpaint"].includes(task)) return task;
            return "video_audio_to_video";
        }
        if (types.includes("audio")) {
            if (!images && task === "audio_to_music") return task;
            return images ? "image_audio_to_video" : "audio_to_video";
        }
        if (task.includes("video")) return images > 1 ? "multi_image_to_video" : images ? "image_to_video" : "text_to_video";
        if (images > 1 && task === "image_object_transfer") return task;
        return images > 1 ? "multi_image_edit" : images ? "image_edit" : "text_to_image";
    }
    function matchAttachments() {
        if (isWorkflow() || medium.value === "cloud") return false;
        const base = referenceBase || medium.value;
        const task = sources().length ? withReferences(base) : base;
        referenceBase = task === base ? "" : base;
        if (medium.value === task) return false;
        medium.value = task;
        return true;
    }
    window.syncCreationInputs = () => {
        if (!studio.hidden && matchAttachments()) list();
    };
    medium.onchange = () => {
        referenceBase = ""; fallbackRoute = false; editing = null; workflow.value = ""; mode.value = "original";
        if (!current.roleplay && !current.ticket) {
            current.direct_image = medium.value === "cloud";
            archive.save(current);
        }
        list();
    };
    mode.onchange = () => { if (mode.value === "new") editing = null; list(); };
    workflow.onchange = () => { editing = null; list(); };
    $("#dismiss").ariaLabel = t("Close");
    $("#dismiss").onclick = () => {
        const roleplayTarget = window.getRoleplayGenerationContext?.(current);
        if (roleplayTarget) {
            window.clearRoleplayGenerationContext?.(current);
            input.value = roleplayTarget.composer_draft || "";
            const index = pending.findIndex(item => roleplayTarget.scene_reference && item.local === roleplayTarget.scene_reference);
            if (index >= 0) {
                pending.splice(index, 1);
                files();
            }
            input.oninput?.();
        }
        generation++;
        imageAPI.reset();
        clearAccess();
        studio.hidden = true;
        if (referenceBase && !isWorkflow() && medium.value !== "cloud") medium.value = referenceBase;
        referenceBase = "";
        showServices();
        editing = null;
        mode.value = "original";
        workflow.value = "";
        $("#combination").value = "";
    };
    $("#create").onclick = () => {
        if (!studio.hidden) return $("#dismiss").click();
        const enabled = value => [...medium.options].some(option => option.value === value && !option.disabled);
        if (current.direct_image === true && !current.roleplay && !current.ticket && enabled("cloud")) medium.value = "cloud";
        else if (medium.value === "cloud") medium.value = enabled("text_to_image") ? "text_to_image" : enabled("workflow") ? "workflow" : "cloud";
        studio.hidden = false;
        $("#message").textContent = "";
        matchAttachments();
        list();
        input.focus();
    };
    window.openCreation = (prompt, video, issue) => {
        const roleplayTarget = window.getRoleplayGenerationContext?.(current);
        if (!current || (current.roleplay && !roleplayTarget) || active || reading) return false;
        const base = video ? "text_to_video" : "text_to_image";
        const preferred = withReferences(base);
        const enabled = value => [...medium.options].some(o => o.value === value && !o.disabled);
        if (["scene", "scene_reference"].includes(roleplayTarget?.kind) && !enabled(preferred)) return false;
        const cloud = !video && issue !== "creation_studio_offline" && enabled("cloud");
        if (!enabled(preferred) && !cloud) return false;
        if (cloud && !roleplayTarget && (current.direct_image === true || issue === "image_api_not_configured")) {
            referenceBase = "";
            medium.value = "cloud";
        } else if (enabled(preferred)) {
            referenceBase = preferred === base ? "" : base;
            medium.value = preferred;
        } else if (enabled("workflow")) {
            medium.value = "workflow";
            mode.value = "new";
        } else if (cloud) medium.value = "cloud";
        if (!input.value.trim()) {
            input.value = prompt;
            input.dispatchEvent(new Event("input"));
        }
        studio.hidden = false;
        list();
        input.focus();
        return true;
    };
    plan.onclick = async () => {
        const direct = isWorkflow(), author = direct && mode.value !== "original";
        if (plan.disabled) {
            $("#message").textContent = t("Preview is unavailable until the selected preset and references are ready.");
            return;
        }
        if (active) {
            $("#message").textContent = t("Wait for the current chat task to finish before creating a preview task.");
            return;
        }
        if (reading) {
            $("#message").textContent = t("Wait for the current file operation to finish.");
            return;
        }
        if ((!direct || author) && !input.value.trim()) {
            $("#message").textContent = t("Describe the requested generation before creating a preview task.");
            return;
        }
        const refs = sources();
        if (pending.length !== refs.length || (!direct && medium.value.startsWith("text_") && refs.length)) {
            $("#message").textContent = t("Choose a matching reference task and remove document attachments first.");
            return;
        }
        if (medium.value === "cloud" && pending.some(x => ["video","audio"].includes(x.type))) {
            $("#message").textContent = errors.image_api_images_only;
            return;
        }
        const chat = current, draft = input.value, file = workflow.files[0], followup = $("#nextStep").value;
        const roleplay_target = window.getRoleplayGenerationContext?.(chat);
        const sceneTask = ["scene", "scene_reference"].includes(roleplay_target?.kind);
        const after_turn = sceneTask ? roleplay_target.turn_id : chat.turns.findLast(row => row.turnId)?.turnId || "";
        const system_prompt = chat.system_prompt, skill_names = [...(chat.skill_names || [])], vector = vectorFor(chat);
        const serial = generation, selectedTask = medium.value;
        const task = refs.length && !direct && selectedTask !== "cloud" ? withReferences(selectedTask) : selectedTask;
        if (task !== selectedTask) {
            medium.value = task;
            await list();
        }
        const fresh = mode.value === "new", result = resultOptions(chat);
        const preset = direct ? (fresh ? "Agent.json" : editing?.name || file.name) : presets.value;
        if (task === "cloud") cloudDraftPending = serial;
        plan.disabled = true;
        updatePlanLabel();
        try {
            const history = sceneTask ? [] :
                chat.turns.filter(x => !x.incomplete && !x.failed && !x.awaiting && x.text)
                    .slice(-24).map(x => ({role:x.role, content:x.text}));
            const settingsChoice = $("#combination").value;
            const extra = task === "cloud" ? imageAPI.values() : direct ? {backend:task === "workflow" ? "comfy" : "studio", author,
                json_text:fresh ? "" : editing?.text || await file.text()} :
                {choose_profile:["profile","profile_lora"].includes(settingsChoice),
                 choose_lora:["lora","profile_lora"].includes(settingsChoice),
                 reuse_session_loras:settingsChoice !== "no_session_loras"};
            if (serial !== generation || current !== chat) return;
            const imageTask = !refs.length ? "text_to_image" : refs.length === 1 ? "image_edit" : "multi_image_edit";
            const mission = window.missionPlanBinding?.(chat);
            const {id} = await call({action:"plan", task:direct ? "workflow" : task === "cloud" ? imageTask : task, sources:refs, preset, chat:chat.id, after_turn, ...extra, ...vector,
                        instruction:draft.trim() || t("Run the selected workflow."), ...result, history, system_prompt, skill_names,
                        ...(mission ? {mission_id:mission.id, mission_step_id:mission.step_id} : {}),
                        ...(roleplay_target ? {roleplay_target} : {})});
            if (serial === generation && current === chat && input.value === draft && $("#nextStep").value === followup && medium.value === task) {
                input.value = chat.draft = roleplay_target?.composer_draft || "";
                if (result.followup) $("#nextStep").value = chat.followup = "";
                archive.save(chat);
                $("#dismiss").click();
                update();
            }
            if (task === "cloud") await refreshDraft(id, chat);
            else await refresh();
            if (sceneTask && current === chat) {
                messages.querySelector(`.job[data-job="${CSS.escape(id)}"]`)?.scrollIntoView({block:"nearest"});
            }
        } catch (e) {
            if (generation !== serial || current !== chat) return;
            if (e.message === "insufficient_scope" || e.message === "pairing_required") return list();
            error(e);
        } finally {
            if (task === "cloud" && cloudDraftPending === serial) cloudDraftPending = null;
            if (serial === generation) {
                if (task === "cloud") window.syncImageDraftButton();
                else plan.disabled = false;
                updatePlanLabel();
            }
        }
    };
    // Coalesce keystrokes, serialize previews for a single card and never submit an unchecked edit.
    function cardEditor(row, job, result) {
        const id = job.id;
        function update(key, value) {
            let edit = pendingEdits.get(id);
            if (!edit) {
                edit = {chat:job.chat, revision:checkedRevisions.get(id) ?? job.revision, changes:{}, invalid:new Set()};
                pendingEdits.set(id, edit);
                edit.flush = async () => {
                    clearTimeout(edit.timer);
                    if (edit.flight) return edit.flight;
                    if (edit.invalid.size) return false;
                    edit.flight = (async () => {
                        try {
                            while (pendingEdits.get(id) === edit && !edit.invalid.size) {
                                const {changes, size_choice, new_prompt} = edit;
                                if (!size_choice && new_prompt == null && !Object.keys(changes).length) break;
                                edit.changes = {};
                                delete edit.size_choice;
                                delete edit.new_prompt;
                                const response = await call({action:"edit", backend:job.backend, id, chat:job.chat,
                                    revision:edit.revision, changes, ...(size_choice ? {size_choice} : {}),
                                    ...(new_prompt != null ? {new_prompt} : {})});
                                edit.revision = response.revision;
                                checkedRevisions.set(id, response.revision);
                                if (new_prompt != null) promptEditor.checked(id, new_prompt, edit.revision);
                            }
                            if (edit.invalid.size || pendingEdits.get(id) !== edit) return false;
                            clearTimeout(edit.timer);
                            pendingEdits.delete(id);
                            await refresh();
                            return jobs.get(id)?.revision === edit.revision;
                        } catch (e) {
                            if (pendingEdits.get(id) !== edit) return false;
                            pendingEdits.delete(id);
                            const inline = promptEditor.rejected(id, t(reasons[e.message] || "The prompt could not be checked. Retry or undo the edit."));
                            // Restore the checked parameters, retaining any unaccepted text for correction.
                            if (current?.id === job.chat) {
                                if (!inline) error(e);
                                if (row.isConnected) replaceCard(row, jobCard({job:id}));
                            }
                            await refresh().catch(error);
                            return false;
                        } finally { edit.flight = null; }
                    })();
                    return edit.flight;
                };
            }
            clearTimeout(edit.timer);
            if (value == null) edit.invalid.add(key);
            else {
                edit.invalid.delete(key);
                if (key === "new_prompt") edit.new_prompt = value;
                else if (key === "size_choice") edit.size_choice = value;
                else edit.changes[key] = value;
            }
            const confirm = row.querySelector("button.primary");
            if (confirm) confirm.disabled = true;
            result.textContent = key === "new_prompt" ? "" :
                t(edit.invalid.size ? "Check the highlighted value." : "Checking settings…");
            if (!edit.invalid.size) edit.timer = setTimeout(edit.flush, key === "new_prompt" ? 650 : 350);
        }
        return update;
    }
    function replaceCard(old, next) {
        if (old.dataset.state === "ready" && next.dataset.state === "ready") {
            for (const selector of [".result-mode", ".iteration-options input", ".generation-approval select:first-child",
                                    ".generation-approval select:nth-child(2)"]) {
                const from = old.querySelector(selector), to = next.querySelector(selector);
                if (from && to && (to.tagName !== "SELECT" || [...to.options].some(o => o.value === from.value))) {
                    to.value = from.value;
                    to.onchange?.();
                }
            }
            for (const details of old.querySelectorAll("details[data-editor]")) {
                const target = next.querySelector(`details[data-editor="${details.dataset.editor}"]`);
                if (target) target.open = details.open;
            }
        }
        const focused = old.contains(document.activeElement) && document.activeElement.dataset.setting;
        const cursor = focused === "prompt" && document.activeElement;
        old.replaceWith(next);
        if (focused) {
            const control = next.querySelector(`[data-setting="${focused}"]`);
            control?.focus({preventScroll:true});
            if (control && cursor) {
                control.setSelectionRange(cursor.selectionStart,cursor.selectionEnd,cursor.selectionDirection);
                control.scrollTop = cursor.scrollTop;
            }
        }
    }
    function generationSettings(row, job) {
        const {theme, parameter_profile, duration, parameters = {}, models = [],
            resolution = {}, size_choice} = job.settings || {};
        const output = {...job.settings?.profile_output,...job.settings?.output};
        const policy = job.resolution_policy;
        const unit = t(policy?.video || job.settings?.video ? "MP/frame" : "MP");
        const selectedLoras = job.settings?.selected_loras || [];
        const pixels = (w,h) => `${w} × ${h} · ${+(w*h/1e6).toFixed(3)} ${unit}`;
        const {width, height} = resolution.width ? resolution : output;
        const taskLabel = job.task !== "workflow" && [...medium.options].find(item => item.value === job.task)?.textContent;
        const summary = [taskLabel,theme,parameter_profile,output.count && `× ${job.batch_total || output.count}`,
            size_choice?.ratio || output.aspect_ratio, width && height && pixels(width,height),
            output.resolution_tier === "default" ? t("Provider default") : output.resolution_tier,
            (duration || parameters.scene_video_duration) && `${duration || parameters.scene_video_duration} s`,
            parameters.scene_video_fps && `${parameters.scene_video_fps} fps`,
            ...selectedLoras.map(item => `${item.name} · ${item.weight}`)].filter(Boolean);
        if (summary.length) row.append(node("div", summary.join(" · "), "job-state job-spec"));
        const seed = job.run_seeds?.length ? job.run_seeds.map(v => `#${v.first_output}: ${v.seed}`).join(", ") : output.seed ?? parameters.seed;
        const fields = job.editable || {};
        const entries = [["Steps",parameters.overwrite_step ?? parameters.steps,"overwrite_step"],
            ["CFG",parameters.guidance_scale ?? parameters.cfg,"guidance_scale"],["Sampler",parameters.sampler_name,"sampler_name"],
            ["Scheduler",parameters.scheduler_name,"scheduler_name"],["Denoise",parameters.denoise,"denoise"],
            ["Sharpness",parameters.sharpness,"sharpness"],["Seed",seed,"seed"]];
        if (["text_to_video","image_to_video","multi_image_to_video","audio_to_video","image_audio_to_video",
            "video_audio_to_video","video_edit","video_extend","video_upscale","video_object_removal",
            "video_outpaint"].includes(job.task)) {
            entries.splice(entries.findIndex(item => item[2] === "sharpness"), 1);
        }
        const settings = entries.filter(([,v,k]) => !fields[k] && v != null && v !== "").map(([name,v]) => `${t(name)} ${v}`);
        if (settings.length) row.append(node("div", settings.join(" · "), "job-state job-parameters"));
        if (models.length) row.append(node("div", `${t("Models")}: ${models.join(" · ")}`, "job-state job-models"));
        if (job.prompt_skills?.length) row.append(node("div",
            `${t("Prompt skills read")}: ${job.prompt_skills.map(s => s.replace(/^builtin:/,"")).join(" · ")}`, "job-state job-skills"));
        if (job.nodes?.length) {
            const details = node("details");
            details.append(node("summary", t("Workflow settings")));
            for (const item of job.nodes) details.append(node("div", `#${item.id} ${item.type} · ` +
                Object.entries(item.fields).map(([k,v]) => `${k}: ${v}`).join(" · "), "job-state"));
            row.append(details);
        }
        if (!policy && !job.editable && job.prompt_mode !== "edit") return;
        const result = node("span", "", "job-state job-check");
        result.setAttribute("aria-live","polite");
        const update = cardEditor(row, job, result);
        row.updateSetting = update;
        const box = node("div", "", "job-size"), sampling = node("div", "", "job-tuning");
        const more = node("div", "", "job-tuning");
        function control(parent, name, value, key) {
            const field = fields[key];
            if (!field) return;
            const label = node("label",t(field.label || name)), el = node(field.choices ? "select" : "input");
            el.dataset.setting = key;
            el.setAttribute("aria-label",t(name));
            if (field.choices) {
                for (const option of field.choices) el.append(new Option(option,option));
                el.onchange = () => update(key, el.value);
            } else {
                el.type = "number";
                el.required = true;
                el.step = field.step;
                if (field.minimum != null) el.min = field.minimum;
                if (field.maximum != null) el.max = field.maximum;
                el.oninput = () => update(key, el.validity.valid ? el.valueAsNumber : null);
                el.onkeydown = event => {
                    if (event.key === "Escape" && pendingEdits.has(job.id)) {
                        event.preventDefault();
                        el.value = String(value ?? field.default ?? "");
                        el.oninput();
                    }
                };
                el.onblur = () => {
                    if (!el.validity.valid && el.isConnected) {
                        el.value = String(value ?? field.default ?? "");
                        el.oninput();
                    }
                };
                if (key === "seed") el.title = t("Use -1 for a random seed");
            }
            el.value = String(value ?? field.default ?? "");
            label.append(el);
            parent.append(label);
        }
        if (policy) sizeControls();
        control(box,"Duration (s)",duration ?? parameters.scene_video_duration,"scene_video_duration");
        control(box,"FPS",parameters.scene_video_fps,"scene_video_fps");
        control(box,"Image count",output.count,"count");
        for (const entry of entries) control(["seed","sharpness","denoise"].includes(entry[2]) ? more : sampling, ...entry);
        for (const [key, field] of Object.entries(fields)) {
            if (["scene_video_duration", "scene_video_fps", "count", "seed", "sharpness", "denoise",
                 "overwrite_step", "guidance_scale", "sampler_name", "scheduler_name"].includes(key)) continue;
            control(more, field.label || key, parameters[key], key);
        }
        if (box.childElementCount) row.append(box);
        if (sampling.childElementCount) row.append(sampling);
        if (more.childElementCount) {
            const details = node("details", "", "job-extra");
            details.dataset.editor = "more";
            details.append(node("summary",t("More settings")),more);
            row.append(details);
        }
        row.append(result);
        function sizeControls() {
            const ratio = node("select"), mp = node("select");
            ratio.dataset.setting = "ratio";
            mp.dataset.setting = "mp";
            const [w,h] = width && height ? [width,height] : policy.base;
            const distance = r => {
                const [a,b] = r.split(":");
                return Math.abs(Math.log((a/b)/(w/h)));
            };
            const initialRatio = size_choice?.ratio || (policy.ratios.includes(output.aspect_ratio) ? output.aspect_ratio :
                policy.ratios.reduce((best,r) => distance(r) < distance(best) ? r : best));
            const initialMP = size_choice?.mp || Math.min(w*h/1e6,policy.maximum);
            const follow = !width && !size_choice && !output.aspect_ratio;
            const options = [...new Set([...policy.choices, initialMP])].sort((a,b) => a-b);
            if (follow) ratio.append(new Option(t("Preset or source"),""));
            for (const r of policy.ratios) ratio.append(new Option(r,r));
            for (const n of options) mp.append(new Option(`${+n.toFixed(3)} ${unit}`,String(n)));
            ratio.value = follow ? "" : initialRatio;
            mp.value = String(initialMP);
            for (const [name, select] of [["Aspect ratio",ratio],["Pixel budget",mp]]) {
                const label = node("label",t(name));
                label.append(select);
                box.append(label);
            }
            const fallback = follow ? (policy.preset_area && !job.references?.length ? `${t("Preset base")}: ${pixels(w,h)}` :
                t("Follow preset or source")) : "";
            const hint = node("span",fallback,"job-state");
            box.append(hint);
            ratio.onchange = mp.onchange = event => {
                if (!ratio.value && event.target === mp) ratio.value = initialRatio;
                if (!ratio.value) mp.value = String(initialMP);
                const [a,b] = (ratio.value || initialRatio).split(":").map(Number);
                const scale = Math.sqrt(Number(mp.value)*1e6/(a*b));
                const align = (v,round = Math.round) => Math.max(32,policy.step,round(v*scale/policy.step)*policy.step);
                let x = align(a), y = align(b);
                if (policy.limit && x*y > policy.limit) [x,y] = [align(a,Math.floor),align(b,Math.floor)];
                hint.textContent = ratio.value ? pixels(x,y) : fallback;
                update("size_choice",ratio.value ? {ratio:ratio.value,mp:Number(mp.value)} : {reset:true});
            };
        }
    }
    const referenceThumbs = new IntersectionObserver(entries => {
        for (const {target,isIntersecting} of entries) {
            if (!isIntersecting || !target.isConnected) continue;
            referenceThumbs.unobserve(target);
            request(target.dataset.thumb, null, false, encodeURIComponent(current.id)).then(r=>r.blob()).then(blob=>{
                if (target.isConnected) target.src = URL.createObjectURL(blob);
            }).catch(()=>{ target.hidden = true; });
        }
    }, {root:$("#scroll"), rootMargin:"160px"});
    function references(row,job) {
        const group = node("div","","job-references");
        const old = messages.querySelector(`.job[data-job="${CSS.escape(job.id)}"]`);
        job.references.forEach((ref,i)=>{
            const type = t(({video:"Video",audio:"Audio"})[ref.type] || "Image");
            const name = ref.name || (ref.job && jobs.get(ref.job)?.instruction?.slice(0,60)) || type;
            const button = node("button","","job-ref");
            button.title = `#${i+1} ${type} · ${name}`;
            if (!ref.type || ref.type === "image") {
                const img = old?.querySelector(`img[data-ref="${i}"]`) || node("img");
                img.alt = "";
                img.dataset.ref = i;
                img.dataset.thumb = `/reference-thumb/${job.id}/${i}`;
                if (!img.src) referenceThumbs.observe(img);
                button.append(img);
            } else button.append(node("span","▶"));
            button.append(node("span",`#${i+1} ${name}`));
            button.onclick = ()=>explorer.reference(job,i,name);
            group.append(button);
        });
        row.append(group);
        if (job.settings?.video && job.references.some(ref=>!ref.type || ref.type==="image") && job.prompt_images != null) {
            row.append(node("div",job.prompt_images ? t("Drafted with {n} reference images").replace("{n}",job.prompt_images)
                : t("Text-only draft · reference images used for generation"),"job-state"));
        }
    }
    window.jobCard = item => {
        const job = jobs.get(item.job);
        const row = node("div", "", "turn assistant job");
        row.dataset.job = item.job;
        if (!job) return row;
        const direct = job.task === "workflow";
        const cloud = job.backend === "cloud";
        const route = job.backend === "comfy" ? "ComfyD · Standalone" : "ComfyD · Studio";
        const version = job.iteration || job.next_id ? `${t("Version")} ${(job.iteration || 0)+1} · ` : "";
        const kind = job.roleplay_target?.kind;
        const scene = kind === "scene_reference" ? `${t("Scene reference")} · ${job.roleplay_target.location} · ` :
            kind === "scene" ? `${t("Illustrate scene")} · ` : "";
        row.append(node("strong", scene + version + (cloud ? t("Image API · Direct") + " · " : direct ? t(route) + " · " : "") +
            (job.preset === "GeneralAPIImage" && !cloud ? t("Image API · Studio account") : job.preset || t("Auto-select preset"))));
        if (cloud) row.append(node("div", job.provider + " · " + t("References") + ": " + job.references.length, "job-state"));
        if (job.cast) for (const actor of job.cast) {
            const refs = actor.references.map(ref => ref.replace("image_", t("Image") + " ").replace("audio_", t("Audio") + " "));
            row.append(node("div", `${actor.role} · ${actor.name} · ${refs.join(" / ") || t("Text only")}`, "job-state"));
        }
        if (job.goal) row.append(node("div", `${t("Visual goal")}: ${job.goal}`, "job-state"));
        if (job.automatic) row.append(node("div", t("Automatically approved"), "job-state"));
        if (job.assess_index != null) row.append(node("div", `${t("Result to assess")}: ${job.assess_index+1}`, "job-state"));
        if (job.feedback) row.append(node("div", `${t("Change from last version")}: ${job.feedback.change}`, "job-state"));
        if (job.parameter_changes) for (const [name, values] of Object.entries(job.parameter_changes)) {
            row.append(node("div", `${name}: ${values[0]} → ${values[1]}`, "job-state"));
        }
        if (job.references?.length && !job.cast) references(row,job);
        generationSettings(row,job);
        const workflowStates = {proposed:"Approve drafting with the selected model and saving the workflow for preview.",
            planning:"Checking workflow", repairing:"Repairing the workflow and checking it again",
            ready:job.repair_count ? "Revised draft passed preview. Confirm to run it." : "Review the workflow before generating",
            confirmed:"Waiting for resources and checking workflow", submitting:"Submitting to ComfyD",
            waiting:"Generating in ComfyD", stopped:"Follow-up stopped. Submitted jobs continue."};
        const queued = job.state === "waiting" && ["queued","pending"].includes(job.run_state);
        const progress = !queued && job.state === "waiting" && Number.isFinite(job.percent);
        const percent = progress ? ` · ${Math.round(job.percent * 100)}%` : "";
        const cloudStates = {proposed:"Review the selected references before drafting.", planning:"Preparing image prompt",
            ready:"Review the draft and confirm generation. No image has been submitted.",
            submitting:"Generating with the image provider", stopped:"Stopped",
            uncertain:"Submission uncertain. Check provider history before retrying.",
            failed:reasons[job.error] || "Generation failed"};
        const delivered = deliveredJobs.has(job.id);
        const completed = job.state === "done" && job.assets?.length
            ? t(delivered ? "Result added to chat" : "Generation completed.") : "";
        const retryable = job.state === "paused" && job.can_retry !== false;
        const recovery = job.recovery_phase === "reconnecting" ? t("Reconnecting to Studio and resuming the existing task") :
            job.recovery_phase === "retrying" ? t("Waiting to reconnect to Studio · attempt {n}").replace("{n}", job.recovery_attempts || 1) :
            job.recovery_phase === "resubmitting" ? t("Restoring the task with the same request") :
            job.recovery_phase === "reconnected" ? t("Existing Studio task resumed") : "";
        const label = job.state === "planning" && job.inference?.retry_limit ?
            t("Prompt truncated. Retrying with up to {n} tokens.").replace("{n}", job.inference.retry_limit) :
            (recovery || (job.draft_stopped ? t("Draft cancelled. Nothing was submitted.") :
            job.cancelled ? t(job.run_state === "finished" ? "Batch stopped. Completed images kept." : "Generation cancelled by Studio.") :
            job.cancel_requested ? t("Stopping generation · Waiting for Studio") :
            completed || (retryable ? t("Failed, retry available") :
            job.state === "stopped" && job.assets?.length && job.percent === 1 ? t("Review stopped. Results are available.") :
            job.position ? `${t("Queued")} · ${job.position}` : queued ? t("Queued") :
            job.state === "waiting" && job.run_state === "submitted" ? t("Submitted · Awaiting progress") :
            t((cloud && cloudStates[job.state]) || (direct && workflowStates[job.state]) || states[job.state]) + percent)));
        const status = node("div", label, "job-state job-status");
        status.setAttribute("role", "status");
        row.dataset.state = job.state;
        row.append(status);
        if (job.state === "ready" && job.uncertain_original) {
            row.append(node("div",t("Check the provider history first. Confirming this replacement submits a new request and may incur another charge."),"job-state job-check"));
        }
        if (["done","failed","stopped","uncertain"].includes(job.state)) {
            if (job.state === "done" && delivered && !collapsedJobs.has(job.id) && !expandedJobs.has(job.id)) {
                collapsedJobs.add(job.id);
                autoCollapsedJobs.add(job.id);
            }
            const fold = node("button", collapsedJobs.has(job.id) ? t("Expand card") : t("Collapse card"),
                              "job-collapse-toggle");
            fold.type = "button";
            fold.setAttribute("aria-expanded", String(!collapsedJobs.has(job.id)));
            row.firstElementChild.title = row.firstElementChild.textContent;
            fold.onclick = () => {
                if (collapsedJobs.has(job.id)) {
                    collapsedJobs.delete(job.id);
                    expandedJobs.add(job.id);
                } else {
                    collapsedJobs.add(job.id);
                    expandedJobs.delete(job.id);
                }
                autoCollapsedJobs.delete(job.id);
                const next = window.jobCard(item);
                row.replaceWith(next);
            };
            row.append(fold);
            if (collapsedJobs.has(job.id)) row.classList.add("job-collapsed");
        }
        const resourceLabels = {
            scheduling: "Coordinating GPU resources",
            waiting_gpu: "Waiting for GPU scheduling",
            reclaiming_vram: "Retrieving GPU memory",
            gpu_reserved: "GPU memory reserved",
            submitting: "Submitting after GPU handoff",
            backend_running: "GPU task running",
            returning_vram: "Returning GPU memory"
        };
        const resourceLabel = resourceLabels[job.resource_phase];
        if (resourceLabel && !["done","failed","stopped","paused","uncertain"].includes(job.state)) {
            const resource = node("div", t(resourceLabel), "job-state job-resource");
            resource.setAttribute("role", "status");
            resource.setAttribute("aria-live", "polite");
            row.append(resource);
        }
        if (job.batch_total) {
            row.append(node("div", t("Images received: {done}/{total} · Up to 4 per submission")
                .replace("{done}",job.assets?.length || 0).replace("{total}",job.batch_total), "job-state"));
        }
        if (["planning","repairing","confirmed","submitting","waiting","review","assessing"].includes(job.state)) {
            const bar = node("progress");
            bar.max = 1;
            if (progress) bar.value = job.percent;
            bar.setAttribute("aria-label", label);
            row.append(bar);
        }
        if (job.state === "waiting" && job.preview_id) row.append(samplingFigure(job));
        if (job.followup) row.append(node("div", t("Next step") + ": " + job.followup, "job-state"));
        if (direct && (job.problem || job.repair_count)) row.append(repairReport(job));
        const recovering = ["waiting","confirmed"].includes(job.state) &&
            ["reconnecting","retrying","resubmitting","reconnected"].includes(job.recovery_phase);
        if (job.error && !job.can_repair && !["uncertain","failed"].includes(job.state) && !recovering) {
            const reason = job.error === "output_limit" && !job.run_token && !job.assets?.length
                ? t("The prompt reached the output limit. Shorten the request or plan it in sections.")
                : job.error === "prompt_too_long" ? t("The prompt exceeds 16,000 characters. Shorten the request.")
                : errors[job.error] || t(reasons[job.error] || "Check the service and permissions.");
            const info = job.inference;
            row.append(node("div", [reason, info?.max_tokens && `max_tokens=${info.max_tokens}`,
                info?.finish_reason && `finish_reason=${info.finish_reason}`,
                info && t("Reply characters: {n}").replace("{n}", info.output_chars)].filter(Boolean).join(" · "), "job-state"));
        }
        if (job.prompt_mode === "edit") {
            row.append(promptEditor.mount(job, row, call, () => pendingEdits.has(job.id)));
        } else if (job.prompt) {
            const details = node("details");
            details.open = job.state === "ready";
            details.dataset.editor = "prompt";
            details.append(node("summary", t(direct ? "Workflow summary" : "Generation prompt")), node("div", job.prompt));
            if (job.prompt_mode === "copy") {
                const line = node("div", "", "job-prompt-copy");
                const copy = node("button", t("Edit as new draft"));
                copy.onclick = async () => {
                    copy.disabled = true;
                    try {
                        const after_turn = current.turns.findLast(item => item.turnId)?.turnId || "";
                        const {id} = await call({action:"redraft",backend:job.backend,chat:job.chat,id:job.id,
                            revision:job.revision,after_turn});
                        await refresh();
                        if (current?.id === job.chat) {
                            const editor = messages.querySelector(`.job[data-job="${id}"] .prompt-text`);
                            editor?.focus({preventScroll:true});
                            editor?.scrollIntoView({block:"center"});
                        }
                    } catch (e) { error(e); }
                    finally { copy.disabled = false; }
                };
                line.append(details,copy);
                row.append(line);
            } else row.append(details);
        }
        if (job.has_graph) {
            if (job.draft_file !== undefined) {
                const draft = node("button", job.draft_file ? t("Saved draft") + " · " + job.draft_file : t("Draft file could not be saved."));
                draft.onclick = () => resources.open(true, job.draft_file || "", "drafts");
                row.append(draft);
            }
            const details = node("details"), code = node("pre");
            details.append(node("summary", t("Inspect workflow JSON")), code);
            details.ontoggle = async () => {
                if (!details.open || code.textContent) return;
                try {
                    const {graph} = await call({action:"graph", chat:job.chat, id:job.id, backend:job.backend, revision:job.revision});
                    if (!details.isConnected) return;
                    code.textContent = JSON.stringify(graph, null, 2);
                    const revise = node("button", t("Edit with Agent"));
                    revise.onclick = () => {
                        if (active || current.id !== job.chat) return;
                        editing = {name:job.preset, text:JSON.stringify(graph)};
                        medium.value = job.backend === "comfy" ? "workflow" : "studio_workflow";
                        workflow.value = "";
                        mode.value = "edit";
                        studio.hidden = false;
                        list();
                        input.focus();
                    };
                    const download = node("button", t("Download API JSON"));
                    download.onclick = () => {
                        const link = node("a");
                        link.href = URL.createObjectURL(new Blob([code.textContent], {type:"application/json"}));
                        link.download = `workflow-${job.id.slice(0,8)}.json`;
                        link.click();
                        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
                    };
                    const publish = node("button", t("Save to ComfyD"));
                    publish.onclick = () => resources.publish(job);
                    details.append(revise, publish, download);
                } catch (e) { error(e); }
            };
            row.append(details);
        }
        const controls = node("div", "", "job-actions");
        const buttons = node("div", "", "job-buttons");
        function action(label, name, values = () => ({})) {
            const button = node("button", t(label), name === "confirm" ? "primary" : "");
            button.onclick = async () => {
                if (name === "forget" && !confirm(t("Delete this local task record?"))) return;
                button.disabled = true;
                try {
                    await call({action:name,id:job.id,chat:job.chat,prompt:job.prompt,backend:job.backend,revision:job.revision,...values()});
                    await refresh();
                } catch (e) { error(e); button.disabled = false; }
            };
            buttons.append(button);
            return button;
        }
        if (job.state === "choosing") {
            const lora = job.choice === "lora";
            const label = t(lora ? "Choose LoRA" : "Choose saved profile");
            const choose = node("select");
            choose.ariaLabel = label;
            choose.append(new Option(label,""));
            job.options.forEach((item,index) => choose.append(new Option(
                lora ? item.name : `${item.preset} · ${item.name}`, String(index))));
            let apply;
            let rows = [];
            let validate = () => {};
            if (lora) {
                rows = [];
                const list = node("div", "", "lora-choice-list");
                const add = node("button", t("Add another LoRA"), "lora-choice-add");
                add.type = "button";
                validate = () => {
                    const indices = rows.map(({choose}) => choose.value).filter(Boolean);
                    const unique = new Set(indices).size === indices.length;
                    const ready = rows.length > 0 && unique && rows.every(({choose,weight}) =>
                        !!choose.value && Number.isFinite(weight.valueAsNumber));
                    if (apply) apply.disabled = !ready;
                    add.disabled = rows.length >= 20;
                    rows.forEach(({remove}) => { remove.hidden = rows.length === 1; });
                };
                function addRow() {
                    const row = node("div", "", "lora-choice-row");
                    const select = node("select"), weight = node("input"), remove = node("button");
                    select.ariaLabel = label;
                    select.append(new Option(label,""));
                    job.options.forEach((item,index) => select.append(new Option(item.name, String(index))));
                    weight.type = "number"; weight.step = "any"; weight.value = "1";
                    weight.ariaLabel = t("Weight");
                    remove.type = "button"; remove.textContent = t("Remove LoRA");
                    remove.onclick = () => {
                        rows.splice(rows.findIndex(item => item.row === row), 1);
                        row.remove();
                        validate();
                    };
                    select.onchange = weight.oninput = validate;
                    const field = node("label", t("Weight") + " ");
                    field.append(weight);
                    row.append(select, field, remove);
                    rows.push({row,choose:select,weight,remove});
                    list.append(row);
                    validate();
                }
                add.onclick = addRow;
                addRow();
                controls.append(list,add);
            } else {
                controls.append(choose);
                choose.onchange = () => apply.disabled = !choose.value;
            }
            const select = action("Use and preview", "select", () => lora ?
                {selections:rows.map(({choose,weight}) => ({index:Number(choose.value),weight:weight.valueAsNumber}))} :
                {index:Number(choose.value)});
            apply = select;
            select.classList.add("primary");
            if (lora) validate();
            else select.disabled = true;
        }
        if (job.can_track) action("Resume tracking", "track");
        if (job.can_load_controls) action("Edit settings", "load_controls");
        if (job.state === "proposed") action(direct ? "Draft and preview" : "Use references and preview", "preview").classList.add("primary");
        if (job.state === "ready") {
            const options = iterationOptions(job, false);
            row.resultOptions = options.values;
            controls.append(options.panel);
            const permission = job.approval_route ? approvals(job, controls) : () => ({});
            action("Confirm generation", "confirm", () => ({...options.values(), ...permission()})).disabled =
                pendingEdits.has(job.id) || promptEditor.blocked(job.id);
        }
        if (job.can_repair && ["paused","failed"].includes(job.state)) {
            action("Repair with Agent", "repair", () => ({chat:job.chat})).classList.add("primary");
        }
        if (job.state === "paused" && job.can_retry !== false) action(job.can_repair ? "Recheck original" : "Retry", "retry");
        if (job.run_token && !job.cancel_requested) {
            if (job.cancel_scope_required) {
                const pair = node("button", t("Authorize cancellation"));
                pair.onclick = () => {
                    medium.value = direct ? "studio_workflow" : job.task;
                    studio.hidden = false;
                    pairPrompt(++generation,"insufficient_scope");
                    guide.textContent = t("Allow the Agent to cancel your Studio tasks, then click Stop generation.");
                };
                buttons.append(pair);
            } else {
                const cancel = action(queued ? "Cancel queued task" : "Stop generation", "cancel",
                    () => ({run_token:job.run_token}));
                cancel.classList.add("job-interrupt");
            }
        }
        if (!job.cancel_requested && ["proposed","ready","choosing","planning","repairing","confirmed","waiting","review","paused"].includes(job.state)) {
            action(job.state === "waiting" ? "Stop follow-up only" : job.state === "review" ? "Stop review" :
                job.state === "ready" && !job.assets?.length ? "Cancel draft" : "Stop", "stop");
        }
        if (job.answer) row.append(node("div", job.answer));
        if (job.verdict) {
            const review = node("div", "", "assessment");
            review.append(node("strong", t(verdicts[job.verdict])));
            if (job.observation) review.append(node("div", job.observation));
            if (job.suggestion) review.append(node("div", `${t("Suggested change")}: ${job.suggestion}`));
            row.append(review);
        }
        if (job.assessment_error) row.append(node("div", errors[job.assessment_error] ||
            t(reasons[job.assessment_error] || "Unable to assess this result. The original is still available."), "job-state"));
        if (job.state === "assessing") action("Stop iteration", "stop");
        if (job.assets?.length) {
            const inspect = node("button", t("View in side panel"));
            inspect.onclick = () => explorer.result(job.id);
            controls.append(inspect);
            outputs(job, row, controls);
        }
        if (job.state === "done" && job.parent_id) comparison(job, row);
        if (job.state === "done" && job.can_iterate && job.assets?.length) {
            const details = node("details");
            const options = iterationOptions(job, true);
            const start = action("Assess and draft", "iterate", options.values);
            details.append(node("summary", t("Improve this result")), options.panel, start);
            row.append(details);
        }
        if (["stopped","done","failed","uncertain"].includes(job.state)) action("Delete record", "forget");
        if (buttons.childElementCount) controls.append(buttons);
        if (controls.childElementCount) row.append(controls);
        return row;
    };
    let polling = null, requested = false;
    async function refresh(force = true) {
        if (polling) {
            if (force) requested = true;
            return polling;
        }
        polling = (async () => {
            do {
                requested = false;
                await readJobs();
            } while (requested);
        })();
        try { await polling; } finally { polling = null; }
    }
    async function readJobs() {
        if (!connected || reading || document.hidden) return;
        const data = await call();
        if (reading || !connected) return;
        grants = data.approvals || [];
        window.showGenerationGrants();
        const hasBackend = !!(data.studio || data.comfy || data.cloud);
        $("#create").hidden = false;
        $("#create").textContent = t(data.cloud || (data.comfy && data.studio) ? "Create" : data.comfy ? "ComfyD" : "Studio creation");
        const previousStudio = connections.studio;
        connections = data.connections || {};
        for (const option of medium.options) {
            option.disabled = option.hidden = option.value === "cloud" ? !data.cloud :
                option.value === "workflow" ? !data.comfy : !data.studio;
        }
        if (medium.selectedOptions[0]?.disabled) {
            if (!studio.hidden && hasBackend) $("#dismiss").click();
            medium.value = data.studio ? "text_to_image" : data.comfy ? "workflow" : data.cloud ? "cloud" : "text_to_image";
            fallbackRoute = !data.studio;
        } else if (data.studio && fallbackRoute && studio.hidden) {
            medium.value = "text_to_image";
            fallbackRoute = false;
        }
        showServices();
        // A service can disconnect or be authorized elsewhere while this panel is open.
        // Leave an in-progress browser approval and the user's preset selection alone.
        if (!studio.hidden && service() === "studio" && previousStudio !== connections.studio &&
            (connections.studio === "connected" && action.querySelector("button:enabled") ||
             ["pairing","unavailable"].includes(connections.studio) && !studio.dataset.blocked && !plan.disabled)) {
            void list();
        }
        let changed = false, addedCards = false;
        const pane = $("#scroll"), bottom = pane.scrollHeight-pane.scrollTop-pane.clientHeight < 100;
        for (const job of data.jobs.slice().reverse()) {
            const prior = jobs.get(job.id);
            if (pendingEdits.has(job.id) && job.state === "ready") continue;
            if (job.state === "ready" && job.revision < checkedRevisions.get(job.id)) continue;
            checkedRevisions.delete(job.id);
            if (job.state !== "ready") {
                pendingEdits.delete(job.id);
                resultPreferences.delete(job.id);
                promptEditor.clear(job.id);
            }
            if (job.preview_id && prior?.preview_id && job.revision === prior.revision &&
                job.cancel_scope_required === prior.cancel_scope_required) {
                jobs.set(job.id, job);
                if (job.chat === current?.id) {
                    const figure = [...messages.querySelectorAll(".job-sampling")].find(el => el.dataset.job === job.id);
                    if (figure) {
                        figure.dataset.frame = job.preview_id;
                        loadSamplingFrame(figure);
                    }
                }
                continue;
            }
            if (JSON.stringify(prior) === JSON.stringify(job)) continue;
            jobs.set(job.id, job);
            let chat = chats.find(x => x.id === job.chat);
            if (!chat) {
                chat = {id:job.chat,turns:[],system_prompt:archive.defaultPrompt};
                chats.push(chat);
            }
            const item = chat.turns.find(x => x.job === job.id);
            const answer = job.observation || job.answer || (job.state === "done" ? t("Generation completed.") : "");
            if (!item) {
                const turns = [];
                if (!["scene", "scene_reference"].includes(job.roleplay_target?.kind) && !job.parent_id &&
                    (!job.source_turn || !chat.turns.some(x => x.turnId === job.source_turn))) {
                    turns.push({role:"user", text:job.instruction, jobInput:job.id, awaiting:!answer});
                }
                turns.push({role:"assistant", job:job.id, text:answer, incomplete:!answer});
                chat.turns.push(...turns);
                if (chat === current) {
                    messages.append(...turns.map(render));
                    addedCards = true;
                }
            } else {
                item.text = answer;
                item.incomplete = !item.text;
                const user = chat.turns.find(x => x.jobInput === job.id);
                if (user) user.awaiting = !item.text;
                if (chat === current) {
                    const old = messages.querySelector(`.job[data-job="${CSS.escape(job.id)}"]`);
                    if (old) replaceCard(old,render(item));
                }
            }
            changed = true;
        }
        for (const id of jobs.keys()) {
            if (data.jobs.some(x => x.id === id)) continue;
            jobs.delete(id);
            pendingEdits.delete(id);
            checkedRevisions.delete(id);
            resultPreferences.delete(id);
            promptEditor.clear(id);
            for (const chat of chats) {
                const mounted = chat === current;
                const children = mounted ? Array.from(messages.children) : [];
                const offset = chat.roleplay ? chat.turns.length - children.length : 0;
                chat.turns = chat.turns.filter((x, index) => {
                    if (x.job !== id && x.jobInput !== id) return true;
                    children[index - offset]?.remove();
                    return false;
                });
            }
            changed = true;
        }
        projectOutputs.observe(jobs);
        if (changed) {
            if (addedCards) window.orderJobCards(current, true);
            window.layoutIllustrations(current);
            explorer.jobs(jobs);
            $("#empty").hidden = !!current.turns.length || !!current.roleplay;
            navigation();
            if (bottom) pane.scrollTop = pane.scrollHeight;
            archive.status();
        }
    }
    async function refreshDraft(id, chat) {
        await refresh();
        if (current === chat && jobs.get(id)?.backend === "cloud") {
            messages.querySelector(`[data-job="${CSS.escape(id)}"]`)?.scrollIntoView({block:"nearest"});
        }
    }
    window.refreshAgentJobs = (id, chat = current) => (typeof id === "string" ? refreshDraft(id, chat) : refresh()).catch(error);
    window.hasLiveCreationTasks = chat => [...jobs.values()].some(job =>
        job.chat === chat?.id && ["planning", "repairing", "confirmed", "submitting", "waiting", "review", "assessing"].includes(job.state));
    async function pollJobs() {
        try { await refresh(false); } catch { /* Retry on the next tick. */ }
        const sampling = !document.hidden && [...jobs.values()].some(job => job.chat === current?.id &&
            job.state === "waiting" && !["pending","queued"].includes(job.run_state));
        setTimeout(pollJobs, sampling ? 900 : 2000);
    }
    setTimeout(pollJobs, 2000);
    document.addEventListener("visibilitychange", () => refresh().catch(() => {}));
    new MutationObserver(records => {
        for (const record of records) for (const removed of record.removedNodes) {
            for (const el of removed.querySelectorAll?.("img,video,audio,button[data-output-index],.job-sampling") || []) {
                if (el.isConnected) continue;
                if (el.dataset.thumb) referenceThumbs.unobserve(el);
                if (el.classList.contains("job-sampling")) sampling.unobserve(el);
                else if (el.tagName === "BUTTON") previews.unobserve(el);
                else if (el.src.startsWith("blob:")) URL.revokeObjectURL(el.src);
            }
        }
    }).observe(messages, {childList:true});
})();
