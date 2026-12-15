"use strict";
(() => {
    const studio = $("#creation"), presets = $("#preset"), plan = $("#plan"), notice = $("#connection");
    const medium = $("#medium"), workflow = $("#workflow");
    const mode = $("#workflowMode");
    const isWorkflow = () => ["studio_workflow","workflow"].includes(medium.value);
    const jobs = new Map();
    const states = {
        proposed:"Approve preview to send the selected images to the generation service.",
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
        parameter_profile_changed:"The saved profile changed. Retry and select it again.",
        parameter_profile_missing:"No matching saved profile. Check the selected preset.",
        lora_unavailable:"No matching installed LoRA. Check the file or select another.",
        catalog_limit:"Too many results. Select a more specific preset.",
        incompatible_preset:"The selected preset does not support this task.",
        no_compatible_preset:"No compatible presets.",
        choose_image_provider:"Only an image API route was found. Select it in Create to use that provider.",
        comfy_connection_failed:"Cannot reach standalone ComfyD. Check its local address.",
        comfy_incompatible:"Use the updated standalone main_comfyd.py service.",
        comfy_changed:"ComfyD restarted. Preview the workflow again.",
        comfy_rejected:"ComfyD rejected the workflow. Check its nodes and inputs.",
        missing_model:"A model required by this workflow is missing.",
        missing_node:"A required workflow node is missing.",
        node_not_approved:"This workflow includes unsupported nodes.",
        needs_asset_binding:"Attach one image per image input, in node order. Video files cannot be bound here.",
        workflow_asset_changed:"The input changed. Attach the image and preview again.",
        workflow_upload_failed:"Could not upload the reference image.",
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
        job_changed:"This task changed. Check its current status."
    };
    const verdicts = {met:"Goal met", revise:"Revision proposed", uncertain:"Not enough visual evidence",
        repeated:"The result matches an earlier version. Iteration stopped.", limit:"Revision limit reached"};
    function iterationOptions(job, after) {
        const panel = node("div", "", "iteration-options");
        const label = node("label"), enabled = node("input");
        const finalVersion = job.iteration === job.iteration_limit;
        enabled.type = "checkbox";
        enabled.checked = after || !!job.iteration;
        enabled.className = "assess-toggle";
        label.append(enabled, node("span", t(finalVersion ? "Check this final version against the goal"
            : "Prepare another draft if the result misses the goal")));
        if (!after) panel.append(label);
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
        fields.hidden = !enabled.checked;
        enabled.onchange = () => { fields.hidden = !enabled.checked; };
        panel.append(fields);
        return {panel, values:() => ({chat:job.chat, iterate:enabled.checked, goal:goal.value.trim(),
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
    for (const el of document.querySelectorAll("#creation option,#plan,#creation p")) el.textContent = t(el.textContent);
    $("#create").textContent = t("Studio creation");
    const call = async data => (await request("/jobs", data)).json();
    const routes = {cloud:"Image API · Direct", studio_cloud:"Image API · Studio account", studio:"Studio presets",
        studio_workflow:"ComfyD · Studio", comfy:"ComfyD · Standalone"};
    let grants = [];
    // Job cards and messages are restored independently. Show one live card at
    // the most recent reply about that job, even after a refresh or status query.
    window.orderJobCards = (chat, mounted = false) => {
        const cards = new Map(), replies = new Map();
        for (const item of chat.turns) {
            if (item.job) cards.set(item.job, item);
            if (item.existing_job) replies.set(item.existing_job, item);
        }
        if (!cards.size || !replies.size) return;
        const ordered = [];
        for (const item of chat.turns) {
            if (item.job && replies.has(item.job)) continue;
            ordered.push(item);
            if (item.existing_job && replies.get(item.existing_job) === item && cards.has(item.existing_job)) {
                ordered.push(cards.get(item.existing_job));
            }
        }
        if (mounted) {
            const nodes = new Map(chat.turns.map((item, i) => [item, messages.children[i]]));
            for (const [id, reply] of replies) {
                const card = nodes.get(cards.get(id)), anchor = nodes.get(reply);
                if (card && anchor && anchor.nextElementSibling !== card) anchor.after(card);
            }
        }
        chat.turns = ordered;
    };
    window.creationTarget = id => {
        const job = jobs.get(id);
        if (job?.chat === current?.id && job.state === "ready" && job.approval_route === "studio") {
            return {id, revision:job.revision};
        }
    };
    // Only fetch nearby previews. A long chat may contain hundreds of older results.
    const previews = new IntersectionObserver(entries => {
        for (const {target, isIntersecting} of entries) {
            if (isIntersecting && target.isConnected && !target.disabled) target.click();
        }
    }, {root:$("#scroll"), rootMargin:"480px"});
    async function loadOutput(job, index, button) {
        previews.unobserve(button);
        button.disabled = true;
        button.textContent = t("Loading result…");
        try {
            const blob = await (await request(`/result/${job.id}/${index}`)).blob();
            if (!button.isConnected || current.id !== job.chat) return;
            const image = job.assets[index].mime.startsWith("image/");
            const media = node(image ? "img" : "video");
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
            media.src = URL.createObjectURL(blob);
            button.replaceWith(media);
        } catch {
            // Keep the manual retry in place for unavailable or expired assets.
        } finally {
            button.disabled = false;
            button.textContent = `${t("View output")} ${index + 1}`;
        }
    }

    function outputs(job, row) {
        const gallery = node("div", "", "job-gallery");
        const old = [...messages.querySelectorAll(".job")].find(card => card.dataset.job === job.id);
        for (const [index, asset] of job.assets.entries()) {
            const figure = node("figure");
            const previous = old?.querySelector(`[data-output-index="${index}"]`);
            if (previous) figure.append(previous);
            else {
                const view = node("button", `${t("View output")} ${index + 1}`);
                view.dataset.outputIndex = index;
                view.onclick = () => loadOutput(job, index, view);
                figure.append(view);
                if (asset.mime.startsWith("image/")) previews.observe(view);
            }
            if (job.state === "done" && asset.mime.startsWith("image/")) {
                const reuse = node("button", `${t("Use image")} ${index + 1}`);
                reuse.onclick = () => {
                    if (current.id !== job.chat || active || reading) return;
                    if (pending.length >= 4) return error(new Error("choose_image"));
                    if (!pending.some(x => x.job === job.id && x.index === index)) {
                        pending.push({job:job.id, index, name:`${t("Result")} ${index+1} · ${job.instruction.slice(0,24)}`});
                        files();
                        archive.attachments(current);
                    }
                    if (!studio.hidden && !isWorkflow() && medium.value !== "cloud") {
                        medium.value = job.backend === "cloud" ? "cloud" : sources().length === 1 ? "image_edit" : "multi_image_edit";
                        list();
                    }
                    input.focus();
                };
                figure.append(reuse);
            }
            gallery.append(figure);
        }
        row.append(gallery);
    }

    function updatePlanLabel() {
        const route = medium.value === "cloud" ? "cloud" : medium.value === "workflow" ? "comfy" :
            medium.value === "studio_workflow" ? "studio_workflow" : presets.value === "GeneralAPIImage" ? "studio_cloud" : "studio";
        const auto = grants.some(g => g.chat === current?.id && g.scope === "chat" && g.route === route);
        plan.textContent = t(auto ? "Preview and run" : "Preview");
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
            const text = [t(g.scope === "chat" ? "Auto · This chat" : "Auto · This task"),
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
    function approvals(job, row, options) {
        const panel = node("div","","generation-approval");
        const mode = node("select"), limit = node("select");
        mode.ariaLabel = t("Generation approval");
        limit.ariaLabel = t("Submission limit including this one");
        mode.append(new Option(t("Ask every time"),"ask"),new Option(t("Auto · This task"),"task"),
            new Option(t("Auto · This chat"),"chat"));
        for (const n of [2,3,5,10,0]) limit.append(new Option(n ? t("{n} submissions").replace("{n}",n) : t("Unlimited"),String(n)));
        limit.value = "5";
        limit.hidden = true;
        const hint = node("div","","job-state");
        const toggle = options?.panel.querySelector(".assess-toggle");
        mode.onchange = () => {
            const manual = mode.value === "ask";
            limit.hidden = manual;
            if (!manual && mode.value === "task" && !job.batch_total && toggle && !toggle.checked) toggle.click();
            hint.textContent = manual ? "" : `${t(routes[job.approval_route])} · ${t("Includes this submission. Ends when Agent stops.")}`;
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
    let generation = 0, pairing = null, editing = null;
    function workflowOptions() {
        const fresh = mode.value === "new", file = workflow.files[0];
        workflow.hidden = fresh || !!editing;
        plan.disabled = !fresh && !editing && (!file || file.size > 2097152);
        notice.textContent = editing ? editing.name : file && plan.disabled ? t("Select a workflow JSON up to 2 MB.") : "";
        $("#creationHint").textContent = t(mode.value === "original"
            ? "Run the selected workflow without sending its graph to the model. Attach images in node order."
            : remote ? "The API model receives node settings and the graph for editing. Review the draft before running."
                     : "Describe the workflow or changes below. Attach images in node order.");
    }
    async function list() {
        const serial = ++generation;
        imageAPI.reset();
        presets.replaceChildren();
        updatePlanLabel();
        plan.disabled = true;
        notice.replaceChildren();
        const direct = isWorkflow();
        $("#pickWorkflow").hidden = !direct;
        mode.hidden = !direct;
        workflow.hidden = !direct;
        const cloud = medium.value === "cloud";
        presets.hidden = direct || cloud;
        $("#combination").hidden = direct || cloud;
        if (cloud) return imageAPI.open();
        $("#creationHint").textContent = t(medium.value.startsWith("text_")
            ? "Describe the result below. Task history is saved on this computer."
            : "Preview sends the selected images to Studio. Attach the target first, then the references.");
        if (direct) workflowOptions();
        if (medium.value === "workflow") return;
        try {
            if (direct) {
                await call({action:"connect"});
                return;
            }
            const result = await call({action:"presets", task:medium.value,
                upload:sources().some(x => x.url || jobs.get(x.job)?.backend !== "studio")});
            if (generation !== serial) return;
            if (result.presets.length) presets.append(new Option(t("Auto-select preset"), ""));
            for (const id of result.presets) presets.append(new Option(id === "GeneralAPIImage"
                ? t("Image API · Studio account") : id, id));
            plan.disabled = !presets.options.length;
            updatePlanLabel();
            if (plan.disabled) notice.textContent = t("No compatible presets.");
        } catch (e) {
            if (generation !== serial) return;
            if (!["pairing_required","insufficient_scope"].includes(e.message)) return error(e);
            plan.disabled = true;
            if (e.message === "insufficient_scope") notice.textContent = t(reasons.insufficient_scope);
            const pair = node("button", t("Pair with Studio"));
            pair.onclick = async () => {
                pair.disabled = true;
                try {
                    await call({action:"pair"});
                    const poll = async () => {
                        if (serial !== generation) return;
                        try {
                            const {pairing: info} = await call({action:"pairing"});
                            if (!info) return list();
                            if (info.error) throw new Error(info.error);
                            if (info.url) {
                                const link = node("a", `${t("Approve in Studio")} · ${info.code}`);
                                link.href = info.url;
                                link.target = "_blank";
                                link.rel = "noopener noreferrer";
                                notice.replaceChildren(link);
                            }
                            pairing = setTimeout(poll, 2000);
                        } catch (err) { error(err); }
                    };
                    await poll();
                } catch (err) { error(err); }
            };
            notice.append(pair);
        }
    }
    let fallbackRoute = false;
    medium.onchange = () => { fallbackRoute = false; editing = null; workflow.value = ""; mode.value = "original"; list(); };
    mode.onchange = () => { if (mode.value === "new") editing = null; list(); };
    workflow.onchange = () => { editing = null; list(); };
    $("#dismiss").onclick = () => {
        generation++;
        imageAPI.reset();
        clearTimeout(pairing);
        studio.hidden = true;
        editing = null;
        mode.value = "original";
        workflow.value = "";
        $("#combination").value = "";
    };
    $("#create").onclick = () => {
        if (!studio.hidden) return $("#dismiss").click();
        studio.hidden = false;
        $("#message").textContent = "";
        list();
        input.focus();
    };
    window.openCreation = (prompt, video) => {
        if (!current || current.roleplay || active || reading) return;
        const preferred = video ? "text_to_video" : "text_to_image";
        const enabled = value => [...medium.options].some(o => o.value === value && !o.disabled);
        if (enabled(preferred)) medium.value = preferred;
        else if (/Studio/i.test(prompt)) {
            $("#message").textContent = t("Connect Studio to use its presets.");
            return;
        } else if (enabled("workflow")) {
            medium.value = "workflow";
            mode.value = "new";
        } else if (!video && enabled("cloud")) medium.value = "cloud";
        else {
            $("#message").textContent = t("Start Studio or standalone ComfyD in the launcher to generate video.");
            return;
        }
        if (!input.value.trim()) {
            input.value = prompt;
            input.dispatchEvent(new Event("input"));
        }
        studio.hidden = false;
        list();
        input.focus();
    };
    plan.onclick = async () => {
        const direct = isWorkflow(), author = direct && mode.value !== "original";
        if (plan.disabled || active || reading || ((!direct || author) && !input.value.trim())) return;
        const refs = sources();
        if (pending.length !== refs.length || (!direct && medium.value.startsWith("text_") && refs.length)) {
            $("#message").textContent = t("Use an image input task for pictures. Remove document attachments first.");
            return;
        }
        const chat = current, draft = input.value, file = workflow.files[0], followup = $("#nextStep").value;
        const system_prompt = chat.system_prompt, skill_names = [...(chat.skill_names || [])], vector = vectorFor(chat);
        const serial = generation, task = medium.value, fresh = mode.value === "new";
        const preset = direct ? (fresh ? "Agent.json" : editing?.name || file.name) : presets.value;
        plan.disabled = true;
        try {
            const history = chat.turns.filter(x => !x.incomplete && !x.failed && !x.awaiting && x.text)
                .slice(-24).map(x => ({role:x.role, content:x.text}));
            const extra = task === "cloud" ? imageAPI.values() : direct ? {backend:task === "workflow" ? "comfy" : "studio", author,
                json_text:fresh ? "" : editing?.text || await file.text()} :
                {choose_profile:$("#combination").value === "profile", choose_lora:$("#combination").value === "lora"};
            if (serial !== generation || current !== chat) return;
            const imageTask = !refs.length ? "text_to_image" : refs.length === 1 ? "image_edit" : "multi_image_edit";
            await call({action:"plan", task:direct ? "workflow" : task === "cloud" ? imageTask : task, sources:refs, preset, chat:chat.id, ...extra, ...vector,
                        instruction:draft.trim() || t("Run the selected workflow."), followup:followup.trim(), history, system_prompt, skill_names});
            if (serial === generation && current === chat && input.value === draft && $("#nextStep").value === followup && medium.value === task) {
                input.value = chat.draft = "";
                $("#nextStep").value = chat.followup = "";
                archive.save(chat);
                $("#dismiss").click();
            }
            await refresh();
        } catch (e) {
            if (generation !== serial || current !== chat) return;
            if (e.message === "insufficient_scope" || e.message === "pairing_required") return list();
            error(e);
        }
        finally { if (serial === generation) plan.disabled = false; }
    };
    window.jobCard = item => {
        const job = jobs.get(item.job);
        const row = node("div", "", "turn assistant job");
        row.dataset.job = item.job;
        if (!job) return row;
        const direct = job.task === "workflow";
        const cloud = job.backend === "cloud";
        const route = job.backend === "comfy" ? "ComfyD · Standalone" : "ComfyD · Studio";
        const version = job.iteration || job.next_id ? `${t("Version")} ${(job.iteration || 0)+1} · ` : "";
        row.append(node("strong", version + (cloud ? t("Image API · Direct") + " · " : direct ? t(route) + " · " : "") +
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
        if (job.references?.length) row.append(node("div", job.references.map((ref, i) =>
            `#${i+1} ${ref.job ? `${t("Result")} ${ref.index+1} · ${jobs.get(ref.job)?.instruction?.slice(0,32) || ref.job.slice(0,6)}` : t("Attachment")}`
        ).join(" / "), "job-state"));
        if (job.settings) {
            const {theme, parameter_profile, duration, output = {}} = job.settings;
            const items = [theme, parameter_profile, output.count && `× ${job.batch_total || output.count}`, output.aspect_ratio, duration && `${duration} s`,
                output.width && `${output.width} × ${output.height}`].filter(Boolean);
            if (items.length) row.append(node("div", items.join(" · "), "job-state"));
        }
        const workflowStates = {proposed:"Approve drafting with the selected model and saving the workflow for preview.",
            planning:"Checking workflow", repairing:"Repairing the workflow and checking it again",
            ready:job.repair_count ? "Revised draft passed preview. Confirm to run it." : "Review the workflow before generating",
            confirmed:"Waiting for resources and checking workflow", submitting:"Submitting to ComfyD",
            waiting:"Generating in ComfyD", stopped:"Follow-up stopped. Submitted jobs continue."};
        const queued = job.state === "waiting" && ["queued","pending"].includes(job.run_state);
        const progress = !queued && job.state === "waiting" && Number.isFinite(job.percent);
        const percent = progress ? ` · ${Math.round(job.percent * 100)}%` : "";
        const cloudStates = {proposed:"Review the selected references before drafting.", planning:"Preparing image prompt",
            submitting:"Generating with the image provider", stopped:"Stopped",
            uncertain:"Submission uncertain. Check provider history before retrying.",
            failed:reasons[job.error] || "Generation failed"};
        const label = job.state === "stopped" && job.assets?.length && job.percent === 1 ? t("Review stopped. Results are available.") :
            job.position ? `${t("Queued")} · ${job.position}` : queued ? t("Queued") :
            job.state === "waiting" && job.run_state === "submitted" ? t("Submitted · Awaiting progress") :
            t((cloud && cloudStates[job.state]) || (direct && workflowStates[job.state]) || states[job.state]) + percent;
        const status = node("div", label, "job-state job-status");
        status.setAttribute("role", "status");
        row.dataset.state = job.state;
        row.append(status);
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
        if (job.followup) row.append(node("div", t("Next step") + ": " + job.followup, "job-state"));
        if (direct && (job.problem || job.repair_count)) row.append(repairReport(job));
        if (job.error && !job.can_repair && !["uncertain","failed"].includes(job.state)) {
            row.append(node("div", errors[job.error] || t(reasons[job.error] || "Check the service and permissions."), "job-state"));
        }
        if (job.prompt) {
            const details = node("details");
            details.open = job.state === "ready";
            details.append(node("summary", t(direct ? "Workflow summary" : "Generation prompt")), node("div", job.prompt));
            row.append(details);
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
            row.append(button);
            return button;
        }
        if (job.state === "choosing") {
            const choose = node("select"), lora = job.choice === "lora";
            const label = t(lora ? "Choose LoRA" : "Choose saved profile");
            choose.ariaLabel = label;
            choose.append(new Option(label,""));
            job.options.forEach((item,index) => choose.append(new Option(
                lora ? item.name : `${item.preset} · ${item.name}`, String(index))));
            row.append(choose);
            const weight = node("input");
            if (lora) {
                weight.type = "number"; weight.step = "any"; weight.value = "1";
                weight.ariaLabel = t("Weight");
                const field = node("label", t("Weight") + " ");
                field.append(weight);
                row.append(field);
            }
            const select = action("Use and preview", "select", () => lora ?
                {index:Number(choose.value),weight:weight.valueAsNumber} : {index:Number(choose.value)});
            select.classList.add("primary");
            const validate = () => select.disabled = !choose.value || (lora && !Number.isFinite(weight.valueAsNumber));
            choose.onchange = weight.oninput = validate;
            validate();
        }
        if (job.state === "proposed") action(direct ? "Draft and preview" : "Use images and preview", "preview").classList.add("primary");
        if (job.state === "ready") {
            const options = job.can_iterate || job.iteration === job.iteration_limit ? iterationOptions(job, false) : null;
            if (options) row.append(options.panel);
            const permission = job.approval_route ? approvals(job, row, options) : () => ({});
            action("Confirm generation", "confirm", () => ({...options?.values(), ...permission()}));
        }
        if (job.can_repair && ["paused","failed"].includes(job.state)) {
            action("Repair with Agent", "repair", () => ({chat:job.chat})).classList.add("primary");
        }
        if (job.state === "paused" && job.can_retry !== false) action(job.can_repair ? "Recheck original" : "Retry", "retry");
        if (["proposed","ready","choosing","planning","repairing","confirmed","waiting","review","paused"].includes(job.state)) {
            action(job.state === "waiting" ? "Stop follow-up only" : job.state === "review" ? "Stop review" : "Stop", "stop");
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
            row.append(inspect);
            outputs(job, row);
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
        $("#create").hidden = !data.studio && !data.comfy && !data.cloud;
        $("#create").textContent = t(data.cloud || (data.comfy && data.studio) ? "Create" : data.comfy ? "ComfyD" : "Studio creation");
        if (data.connections) {
            const labels = {offline:"Not connected", connecting:"Connecting", pairing:"Pairing required",
                unavailable:"Unavailable", connected:"Connected"};
            const services = ["studio","comfy"].map(key =>
                `${key === "studio" ? "Studio" : t("ComfyD · Standalone")}: ${t(labels[data.connections[key]] || "Unavailable")}`);
            const detail = services.join("  ·  ");
            $("#create").title = detail;
            if ($("#creationServices").textContent !== detail) $("#creationServices").textContent = detail;
        }
        for (const option of medium.options) {
            option.disabled = option.hidden = option.value === "cloud" ? !data.cloud :
                option.value === "workflow" ? !data.comfy : !data.studio;
        }
        if ($("#create").hidden || medium.selectedOptions[0]?.disabled) {
            if (!studio.hidden) $("#dismiss").click();
            medium.value = data.studio ? "text_to_image" : data.comfy ? "workflow" : "cloud";
            fallbackRoute = !data.studio;
        } else if (data.studio && fallbackRoute && studio.hidden) {
            medium.value = "text_to_image";
            fallbackRoute = false;
        }
        let changed = false;
        const pane = $("#scroll"), bottom = pane.scrollHeight-pane.scrollTop-pane.clientHeight < 100;
        for (const job of data.jobs.slice().reverse()) {
            if (JSON.stringify(jobs.get(job.id)) === JSON.stringify(job)) continue;
            jobs.set(job.id, job);
            let chat = chats.find(x => x.id === job.chat);
            if (!chat) {
                chat = {id:job.chat,turns:[],system_prompt:archive.defaultPrompt};
                chats.push(chat);
            }
            const item = chat.turns.find(x => x.job === job.id);
            if (!item) {
                const turns = [];
                if (!job.parent_id && (!job.source_turn || !chat.turns.some(x => x.turnId === job.source_turn))) {
                    turns.push({role:"user", text:job.instruction, jobInput:job.id, awaiting:!job.answer && !job.observation});
                }
                const answer = job.observation || job.answer || "";
                turns.push({role:"assistant", job:job.id, text:answer, incomplete:!answer});
                chat.turns.push(...turns);
                if (chat === current) {
                    messages.append(...turns.map(render));
                    window.orderJobCards(chat, true);
                }
            } else {
                item.text = job.observation || job.answer || "";
                item.incomplete = !item.text;
                const user = chat.turns.find(x => x.jobInput === job.id);
                if (user) user.awaiting = !item.text;
                if (chat === current) {
                    const old = messages.children[chat.turns.indexOf(item)];
                    if (old?.dataset.job !== job.id) continue;
                    old.replaceWith(render(item));
                }
            }
            changed = true;
        }
        for (const id of jobs.keys()) {
            if (data.jobs.some(x => x.id === id)) continue;
            jobs.delete(id);
            for (const chat of chats) {
                chat.turns = chat.turns.filter((x, index) => {
                    if (x.job !== id && x.jobInput !== id) return true;
                    if (chat === current) messages.children[index]?.setAttribute("data-removed", "true");
                    return false;
                });
            }
            for (const el of messages.querySelectorAll("[data-removed]")) el.remove();
            changed = true;
        }
        if (changed) {
            explorer.jobs(jobs);
            $("#empty").hidden = !!current.turns.length || !!current.roleplay;
            navigation();
            if (bottom) pane.scrollTop = pane.scrollHeight;
            archive.status();
        }
    }
    window.refreshAgentJobs = () => refresh().catch(error);
    setInterval(() => refresh(false).catch(() => {}), 2000);
    document.addEventListener("visibilitychange", () => refresh().catch(() => {}));
    new MutationObserver(records => {
        for (const record of records) for (const removed of record.removedNodes) {
            for (const el of removed.querySelectorAll?.("img,video,button[data-output-index]") || []) {
                if (el.isConnected) continue;
                if (el.tagName === "BUTTON") previews.unobserve(el);
                else if (el.src.startsWith("blob:")) URL.revokeObjectURL(el.src);
            }
        }
    }).observe(messages, {childList:true});
})();
