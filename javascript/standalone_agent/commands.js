"use strict";

function deadlineLabel(item) {
    if (!item.expires_at) return "";
    const time = new Date(item.expires_at).toLocaleTimeString(document.documentElement.lang, {hour12:false});
    return t("Respond by {time}").replace("{time}", time);
}

// Arguments, local paths and terminal output are transient, not part of the saved chat.
const commandReview = (() => {
    const folders = new WeakMap(), details = new WeakMap();
    const messages = {
        command_directory:"Use the absolute path of the selected folder on the Agent machine.",
        command_busy:"Another command is using this directory. Try again when it finishes.",
        command_expired:"The request expired. Nothing was run.",
        command_declined:"Declined",
        command_timeout:"Command timed out.",
        command_failed:"The program returned a nonzero exit code.",
        command_start_failed:"The program could not start.",
        test_limit:"Test run limit reached.",
        invalid_arguments:"Invalid program or arguments.",
        cancelled:"Stopped"
    };
    function commandLine(argv) {
        return argv.map(arg => arg && !/[\s"'`|;&<>]/u.test(arg) ? arg : JSON.stringify(arg)).join(" ");
    }
    function ask(stream, chat, binding, proposal) {
        const entry = stream.live;
        entry.program = proposal.program;
        const [executable, ...args] = proposal.argv;
        const command = commandLine([proposal.program, ...args]);
        details.set(entry, {command, executable});
        const card = node("section", "", "command-review");
        card.setAttribute("aria-label", t("Review command"));
        const why = node("strong", proposal.purpose);
        const line = node("pre", command);
        line.dir = "ltr";
        const binary = node("p", executable, "command-binary");
        binary.dir = "ltr";
        const directory = node("textarea");
        directory.rows = 2;
        directory.wrap = "soft";
        directory.dir = "ltr";
        directory.spellcheck = false;
        directory.autocomplete = "off";
        const remembered = folders.get(chat);
        directory.value = binding ? folderChoice.remembered(chat, stream.attachment) :
            remembered && remembered.attachment === stream.attachment ? remembered.directory : proposal.default_directory || "";
        directory.placeholder = binding ? t("Select {folder} on this computer").replace("{folder}", binding.folderName) :
            t("Chat workspace (default)");
        const label = node("label", t("Working directory") + (binding ? ` · ${binding.folderName}` : ""));
        if (proposal.fixed_directory) {
            directory.value = proposal.fixed_directory;
            directory.readOnly = true;
        } else if (!binding) {
            const studio = node("button", t("Use Studio folder"));
            studio.type = "button";
            studio.title = proposal.project;
            studio.onclick = () => { if (!directory.disabled) directory.value = proposal.project; };
            label.append(studio);
        }
        const warning = node("p", t("Runs as your OS user, outside the browser sandbox. Output goes to the selected model."));
        const reuse = node("input");
        reuse.type = "checkbox";
        const preference = node("label", t("Allow this exact check again for this folder in this tab"));
        preference.prepend(reuse);
        preference.hidden = !(binding && proposal.reusable);
        const issue = node("p", "", "command-issue");
        issue.setAttribute("role", "alert");
        let editor = label;
        if (proposal.fixed_directory) label.append(directory);
        else {
            const row = node("div", "", "folder-choice"), pick = node("button");
            pick.type = "button";
            folderChoice.attach(pick, directory, issue, () => currentRequest() && card);
            row.append(directory, pick);
            if (binding) {
                editor = node("details", "", "command-directory");
                const summary = node("summary");
                const update = () => {
                    summary.textContent = `${t("Working directory")} · ${directory.value || binding.folderName}`;
                    if (!directory.dataset.edited) editor.open = !directory.value;
                };
                update();
                directory.addEventListener("input", update);
                editor.append(summary, row, node("p", t("Select this project folder once. Its path is remembered in this browser, not permission to run commands.")));
                directory.setAttribute("aria-label", t("Working directory"));
            } else label.append(row);
        }
        const actions = node("div", "", "command-actions");
        const reject = node("button", t("Decline"));
        const stop = node("button", t("Decline and stop"), "command-stop");
        const allow = node("button", t("Run once"), "command-allow");
        if (proposal.proof && !binding) {
            allow.disabled = true;
            issue.textContent = t("The local folder is no longer connected.");
        }
        reject.type = stop.type = allow.type = "button";
        actions.append(node("span", t("Timeout: {n}s").replace("{n}", proposal.timeout)), reject, stop, allow);
        card.append(why, line, binary, editor, warning);
        if (proposal.expires_at) card.append(node("p", deadlineLabel(proposal)));
        if (!preference.hidden) card.append(preference);
        card.append(issue, actions);
        stream.commandCard = card;
        if (binding && !proposal.fixed_directory) void folderChoice.prefill(chat, stream.attachment, directory, currentRequest);
        function currentRequest() {
            return streams.get(chat) === stream && stream.live === entry && !stream.stopping &&
                stream.commandCard === card && chat === current && card.isConnected;
        }
        const signature = path => JSON.stringify([path,proposal.argv,proposal.timeout]);
        async function decide(yes, auto = false, policyPath = "", stopAfter = false) {
            if (!currentRequest() || directory.disabled || (yes && proposal.proof && !binding)) return;
            const path = directory.value.trim();
            if (yes && !path) {
                issue.textContent = t(messages.command_directory);
                if (binding) editor.open = true;
                directory.focus();
                return;
            }
            reuse.disabled = directory.disabled = allow.disabled = reject.disabled = stop.disabled = true;
            issue.textContent = "";
            const submit = async () => {
                const rule = controls.automatic(stream, chat, proposal);
                const authorized = policyPath && policyPath === path && (rule === policyPath ||
                    (rule === null && binding && remembered?.attachment === stream.attachment && remembered.directory === path));
                if (!currentRequest() || (auto && !authorized && !binding?.approved(signature(path)))) throw new Error("file_workspace_unavailable");
                return request("/command-decision", {id:proposal.id, request_id:stream.id,
                    chat:chat.id, allow:yes, ...(yes ? {directory:path} : {})});
            };
            try {
                if (yes) details.get(entry).directory = path;
                if (yes && binding) await binding.confirmDirectory(proposal.id, proposal.proof, submit);
                else await submit();
                if (yes) {
                    folders.set(chat, {attachment:stream.attachment, directory:path});
                    if (binding) folderChoice.remember(chat, stream.attachment, path);
                }
                if (yes && proposal.reusable && reuse.checked) binding?.remember(signature(path));
                card.remove();
                if (stream.commandCard === card) stream.commandCard = null;
                if (stopAfter) {
                    stream.stopping = true;
                    if (current === chat) {
                        stopping = true;
                        update();
                        transcript.refresh(stream, true);
                    }
                    try {
                        await request("/cancel", {chat:chat.id, request_id:stream.id});
                    } catch {
                        if (current === chat && streams.get(chat) === stream) {
                            stream.stopping = false;
                            stopping = false;
                            update();
                            transcript.refresh(stream, true);
                        }
                    }
                }
            } catch (error) {
                if (binding) editor.open = true;
                issue.textContent = t(messages[error.message] || "Could not confirm this request. Check the folder and try again.");
                reuse.disabled = directory.disabled = allow.disabled = reject.disabled = stop.disabled = false;
            }
        }
        allow.onclick = () => decide(true);
        reject.onclick = () => decide(false);
        stop.onclick = () => decide(false, false, "", true);
        const automatic = controls.automatic(stream, chat, proposal);
        if (automatic && !allow.disabled) {
            directory.value = automatic;
            queueMicrotask(() => decide(true, true, automatic));
        } else if (automatic === null && remembered?.attachment === stream.attachment && binding && !allow.disabled) {
            queueMicrotask(() => decide(true, true, remembered.directory));
        } else if (proposal.reusable && binding?.approved(signature(directory.value))) {
            queueMicrotask(() => decide(true, true));
        }
    }
    function finish(entry, result) {
        if (Number.isInteger(result.exit_code)) entry.exitCode = result.exit_code;
        if (result.code) entry.issue = result.code;
        if (entry.name === "run_workspace_tests" && !details.has(entry)) details.set(entry, {});
        const info = details.get(entry);
        if (info) Object.assign(info, {output:result.output, truncated:result.truncated});
    }
    function progress(stream, part) {
        if (stream.live?.name === "run_workspace_tests" && !details.has(stream.live)) details.set(stream.live, {});
        const info = details.get(stream.live);
        if (!info) return;
        info.output = part.command_output;
        info.truncated = part.truncated;
        const body = stream.row?.querySelector(".run-step.is-live .run-body");
        if (!body) return;
        const follow = body.scrollHeight - body.scrollTop - body.clientHeight < 30;
        let output = body.querySelector("pre");
        if (!output) body.append(output = node("pre"));
        output.textContent = info.output;
        if (follow) body.scrollTop = body.scrollHeight;
    }
    function describe(entry, live) {
        if (live) return t(entry.started ? "Running command" : "Awaiting confirmation");
        if (entry.issue === "command_declined") return t("Declined");
        return t(entry.exitCode != null ? "Ran command" : "Command");
    }
    function expand(entry, head, body) {
        const info = details.get(entry);
        if (entry.program) head.append(node("bdi", entry.suite || entry.program, "run-file"));
        if (entry.exitCode != null) head.append(node("span", `${t("Exit")} ${entry.exitCode}`));
        if (info?.command) body.append(node("code", info.command));
        if (entry.ms != null && entry.exitCode != null) body.append(node("span", `${entry.ms} ms`));
        if (info?.directory && entry.started) body.append(node("div", info.directory));
        if (entry.issue && messages[entry.issue]) body.append(node("div", t(messages[entry.issue])));
        if (info?.truncated) body.append(node("div", t("Showing the end of the output.")));
        if (info?.output) body.append(node("pre", info.output));
        if (!info && entry.program) body.append(node("div", t("Arguments and output were not saved.")));
    }
    return {ask, finish, describe, expand, progress};
})();
