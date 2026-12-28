"use strict";

// The transcript is a view of the turn, not a second copy of the conversation.
// Offsets keep prose, thinking and tool results in the order they arrived.
const transcript = (() => {
    const fileTools = {
        "workspace.files.list":"Browsed folder", "workspace.files.search":"Searched files",
        "workspace.files.read":"Read file", "workspace.files.write":"Edited file"
    };
    const marks = {
        thought:"M9 18h6M10 21h4M8 15a7 7 0 1 1 8 0",
        file:"M6 3h8l4 4v14H6z M14 3v5h4 M9 12h6 M9 16h4",
        edit:"M13 6l5 5 M5 15 16 4a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L9 19l-6 2z",
        rewind:"M9 4 3 10l6 6M4 10h10a7 7 0 0 1 7 7v3",
        branch:"M7 3v18 M7 3h7a4 4 0 0 1 0 8H7 M7 11h7a4 4 0 0 1 0 8H7",
        search:"M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0 M15 15l6 6",
        tool:"M4 5h16v14H4z M7 9l3 3-3 3 M13 15h4",
        copy:"M9 9h11v12H9z M15 6V3H4v12h2",
        check:"M4 12l5 5L20 6",
        wait:"M20 12a8 8 0 1 1-8-8"
    };
    function icon(name) {
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        const path = document.createElementNS(svg.namespaceURI, "path");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("aria-hidden", "true");
        path.setAttribute("d", marks[name]);
        svg.append(path);
        if (name === "wait") svg.classList.add("run-spinner");
        return svg;
    }
    function copyButton(value, label, withText = false) {
        const button = node("button", "", "turn-copy");
        button.type = "button";
        function show(mark, text) {
            button.title = text;
            button.setAttribute("aria-label", text);
            button.replaceChildren(icon(mark));
            if (withText || mark !== "copy" || text !== label) button.append(text);
        }
        show("copy", label);
        button.onclick = async () => {
            try {
                await navigator.clipboard.writeText(value);
                show("check", t("Copied"));
            } catch { show("copy", t("Copy failed")); }
            setTimeout(() => show("copy", label), 1800);
        };
        return button;
    }
    const outputPath = /(?:^|[\s([{"'`])((?:\.\/)?outputs\/[A-Za-z0-9_./-]+\.(?:mp4|webm|mov|mkv|avi|png|jpe?g|webp|gif|wav|mp3|flac|ogg|m4a|weba|txt|json|csv|md|html?))(?=$|[\s)\]}"'`,.!?;:])/gi;
    function linkOutputPaths(text) {
        return String(text || "").replace(outputPath, (match, path, offset) => {
            const prefix = match.slice(0, match.length - path.length);
            return `${prefix}[${path}](#simpai-output=${encodeURIComponent(path)})`;
        });
    }
    function bindOutputLinks(host) {
        for (const link of host.querySelectorAll('a[href^="#simpai-output="]')) {
            const encoded = link.getAttribute("href").slice("#simpai-output=".length);
            let path = "";
            try { path = decodeURIComponent(encoded); } catch { link.removeAttribute("href"); continue; }
            link.title = t("Open file") + " · " + path;
            link.onclick = event => {
                event.preventDefault();
                if (typeof workspace === "undefined" || !workspace?.browseOutput) return;
                workspace.browseOutput(path);
            };
        }
    }
    function markdown(host, text, dialogue, live) {
        if (host.source === text && host.live === live) return;
        host.source = text;
        host.live = live;
        host.hidden = !text;
        if (!text || !window.SimpAIChatRichText) {
            host.textContent = text;
            return;
        }
        // Shared Studio renderer: raw HTML and remote Markdown images are disabled.
        const scroll = Array.from(host.querySelectorAll("pre,.describe-vlm-chat-table-scroll"), n => n.scrollLeft);
        host.innerHTML = window.SimpAIChatRichText.render(linkOutputPaths(text), {emphasizeDialogue:dialogue});
        bindOutputLinks(host);
        for (const pre of host.querySelectorAll("pre")) {
            const code = pre.querySelector("code");
            if (!code) continue;
            const bar = node("div", "", "code-bar");
            bar.append(node("span", code.className.match(/(?:^|\s)language-(\S+)/)?.[1] || t("Code")));
            bar.append(copyButton(code.textContent, t("Copy code"), true));
            const block = node("div", "", "code-block");
            pre.replaceWith(block);
            block.append(bar, pre);
        }
        host.querySelectorAll("pre,.describe-vlm-chat-table-scroll").forEach((el, i) => {
            if (scroll[i]) el.scrollLeft = scroll[i];
        });
    }
    function duration(ms) {
        if (ms < 1000) return t("<1s");
        const seconds = Math.floor(ms / 1000);
        return (seconds >= 60 ? `${Math.floor(seconds / 60)} ${t("min")} ` : "") + `${seconds % 60} ${t("sec")}`;
    }
    function complete(stream, state, ms) {
        const entry = stream.live;
        if (!entry) return;
        entry.state = state;
        for (const child of entry.workers || []) {
            if (["queued","running"].includes(child.state)) child.state = "stopped";
        }
        entry.ms = ms ?? Math.round(performance.now() - stream.since);
        stream.live = null;
    }
    function begin(stream, name) {
        stream.since = performance.now();
        stream.live = {name, at:stream.answer.text.length, state:"running"};
        stream.answer.activity.push(stream.live);
        return stream.live;
    }
    function receive(stream, part) {
        const {answer} = stream;
        if (part.thinking) {
            const entry = stream.live?.name === "reasoning" ? stream.live : begin(stream, "reasoning");
            answer.reasoning += part.thinking;
            entry.end = answer.reasoning.length;
        }
        if (stream.live?.name === "reasoning" && (part.text || part.tool || part.done || part.stage)) {
            complete(stream, "done");
        }
        if (part.tool) begin(stream, part.tool);
        if (part.plan && stream.live?.name === "update_plan") stream.live.steps = part.plan;
        if (part.workers && stream.live?.name === "delegate_tasks") stream.live.workers = part.workers;
        if (part.memory && stream.live?.name === "compact_context") {
            Object.assign(stream.live, {through:part.memory.through, extract:part.memory.extract});
        }
        if (part.native_file && stream.live) stream.live.path = part.native_file.path;
        if (part.question && stream.live) stream.live.question = part.question.text;
        if (part.user_reply && stream.live) stream.live.reply = part.user_reply;
        if (part.command_started && ["run_command","run_workspace_tests"].includes(stream.live?.name)) {
            stream.live.started = true;
            if (part.suite) Object.assign(stream.live,{suite:part.suite,program:part.program});
            stream.since = performance.now();
        }
        if (part.file_workspace_request && stream.live?.name === part.file_workspace_request.name) {
            const args = part.file_workspace_request.arguments;
            stream.live.path = args.path || args.directory || "";
        }
        const result = part.tool_result;
        if (result && stream.live?.name === result.name) {
            if (result.detail) stream.live.detail = result.detail;
            if (result.byteRange) stream.live.byteRange = result.byteRange;
            if (result.code) {
                stream.live.issue = result.code;
            }
            if (["run_command","run_workspace_tests"].includes(result.name)) commandReview.finish(stream.live, result);
            if (result.name === "workspace.files.write" && result.ok) {
                for (const key of ["operation","added","removed","lines"]) if (result[key] != null) stream.live[key] = result[key];
            }
            const stopped = result.code === "command_declined" || result.code === "cancelled";
            complete(stream, result.ok ? "done" : stopped ? "stopped" : "failed", result.ms);
        }
    }
    function fileResult(stream, result, counts) {
        const entry = stream.live;
        if (!entry) return;
        if (result.ok && entry.name === "workspace.files.read" && Number.isSafeInteger(result.size_bytes)) {
            entry.byteRange = [result.offset, result.next_offset ?? result.size_bytes, result.size_bytes];
        } else if (result.ok && result.status === "written") {
            Object.assign(entry, {operation:result.operation, lines:result.lines, path:result.path});
            if (result.operation === "created") Object.assign(entry, {added:result.lines, removed:0});
            else if (counts) Object.assign(entry, counts);
        } else if (!result.ok) {
            if (result.code) entry.issue = result.code;
            if (result.error) entry.error = t(result.error);
        }
        // The browser has verified this operation, even if sending the receipt later fails.
        complete(stream, result.ok ? "done" : "failed");
    }
    function describe(entry, live) {
        const name = entry.name;
        if (name === "reasoning") return t(live ? "Thinking…" : "Reasoning");
        if (name === "run_command") return commandReview.describe(entry, live);
        if (name === "ask_user" && live) return t("Waiting for your reply");
        if (live) return labels[name] || name;
        if (entry.state !== "done") return labels[name] || name;
        if (entry.operation === "created") return t("Created file");
        if (fileTools[name]) return t(fileTools[name]);
        if (name === "calculate" || name === "local_time") return t("Ran tool") + " · " + labels[name];
        return labels[name] || name;
    }
    function lineCounts(added, removed) {
        const counts = node("span", "", "run-counts");
        counts.append(node("span", `+${added}`, "run-added"), node("span", `−${removed}`, "run-removed"));
        return counts;
    }
    function condense(row, steps) {
        const log = row.querySelector(".run-log");
        const history = node("details", "", "run-history");
        const head = node("summary");
        head.append(icon("tool"), node("span", t("{n} steps").replace("{n}", steps.length)));
        const writes = steps.filter(e => e.operation && e.state === "done");
        if (writes.length) {
            const files = new Set(writes.map(e => e.path));
            head.append(node("span", t("Files changed: {n}").replace("{n}", files.size)));
            // Totals describe the operations, including multiple edits to the same file.
            if (writes.every(e => e.added != null && e.removed != null)) {
                const total = key => writes.reduce((sum, e) => sum + e[key], 0);
                head.append(lineCounts(total("added"), total("removed")));
            }
        }
        const failed = steps.filter(e => e.state !== "done").length;
        if (failed) head.append(node("span", t("Unsuccessful: {n}").replace("{n}", failed), "run-failed"));
        log.replaceWith(history);
        history.append(head, log);
    }
    function activityLine(entry, live, thought) {
        const box = node("details", "", "run-step");
        const head = node("summary");
        const thinking = entry.name === "reasoning";
        const symbol = thinking ? "thought" : entry.name.endsWith(".write") ? "edit" :
            entry.name.endsWith(".search") ? "search" : fileTools[entry.name] ? "file" : "tool";
        head.append(icon(live ? "wait" : symbol), node("span", describe(entry, live)));
        if (entry.path) {
            const file = node("bdi", entry.path.split("/").at(-1), "run-file");
            file.title = entry.path;
            head.append(file);
        }
        if (entry.byteRange) {
            const [from, to, size] = entry.byteRange;
            const percent = n => n === size ? 100 : Math.floor(100 * n / size);
            const span = from === 0 && to === size ? t("Entire file") :
                `${percent(from)}–${percent(to)}%`;
            head.append(node("span", span, "run-range"));
        } else if (entry.added != null && entry.removed != null) {
            head.append(lineCounts(entry.added, entry.removed));
        } else if (entry.lines != null) {
            head.append(node("span", t("Lines: {lines}").replace("{lines}", entry.lines)));
        }
        if (!live && entry.state !== "done" && entry.issue !== "command_declined") {
            const failed = entry.state === "failed";
            head.append(node("span", t(failed ? "Failed" : "Interrupted"), failed ? "run-failed" : ""));
        }
        if (live || (thinking && entry.ms != null)) head.append(node("time", live ? "" : duration(entry.ms)));
        const body = node("div", "", "run-body");
        if (thinking) body.textContent = thought;
        else if (["run_command", "run_workspace_tests"].includes(entry.name)) commandReview.expand(entry, head, body);
        else if (entry.name === "ask_user") {
            if (entry.question) body.append(node("div",entry.question));
            if (entry.reply) body.append(node("div", t("Your answer") + ": " + entry.reply));
            if (entry.issue === "question_expired") body.append(node("div",errors.question_expired));
        }
        else if (entry.steps || entry.workers) {
            const items = entry.steps || entry.workers;
            const states = {pending:"Pending", in_progress:"In progress", blocked:"Blocked", completed:"Completed",
                running:"In progress", queued:"Queued", done:"Completed", failed:"Failed", stopped:"Interrupted"};
            const done = items.filter(row => row.status === "completed" || row.state === "done").length;
            head.append(node("span", `${done}/${items.length}`));
            const active = items.find(row => row.status === "in_progress" || row.state === "running");
            if (active) head.append(node("bdi", active.step || active.title, "run-file"));
            for (const row of items) {
                const state = row.status || row.state;
                const line = node("div", "", "run-assignment");
                line.append(node("span", t(states[state]), `run-${state}`), node("bdi", row.step || row.title));
                body.append(line);
            }
            box.open = live;
        } else if (entry.through) {
            body.append(node("div", t(entry.extract ? "Earlier messages kept as excerpts: {n}" :
                "Earlier messages summarized: {n}").replace("{n}", entry.through)));
        }
        else {
            body.append(node("code", entry.name));
            if (entry.ms != null) body.append(node("span", duration(entry.ms)));
            for (const name of ["path","detail","error"]) if (entry[name]) body.append(node("div", entry[name]));
            if (entry.issue && !entry.error && !entry.name.startsWith("workspace.files.")
                && entry.name !== "studio_plan") {
                body.append(node("div", errors[entry.issue] || entry.issue));
            }
            if (entry.name === "studio_plan" && Object.hasOwn(errors, entry.issue)) {
                body.append(node("div", errors[entry.issue]));
            }
            if (entry.byteRange) {
                const [from, to, size] = entry.byteRange;
                body.append(node("div", t("Byte range: {start}–{end} of {size}").replace("{start}", from)
                    .replace("{end}", to).replace("{size}", size)));
            }
            if (entry.issue && !entry.error && entry.name.startsWith("workspace.files.")) {
                const issue = entry.issue === "file_too_large" ? "The file exceeds 2 MiB." :
                    entry.issue !== "file_operation_failed" && window.SimpAIVlmFileWorkspace.errorMessage(entry.issue);
                body.append(node("div", t(issue || "The file operation failed. Check the folder and file permissions.")));
            }
            if (entry.lines != null) body.append(node("div", t("Lines: {lines}").replace("{lines}", entry.lines)));
        }
        box.append(head, body);
        return box;
    }
    function clock(stream) {
        const time = stream.row?.querySelector(".run-step.is-live time,.run-status:not([hidden]) time");
        if (time) time.textContent = duration(performance.now() - (stream.live ? stream.since : stream.start));
    }
    const ignoredOptions = new WeakMap();
    function paint(row, item, stream) {
        const log = row.querySelector(".run-log");
        const prose = row.querySelector(".reply-text");
        const choices = row.querySelector(".reply-options");
        const status = row.querySelector(".run-status");
        if (choices.source !== item.text || choices.live !== !!stream) {
            choices.source = item.text;
            choices.live = !!stream;
            choices.parsed = item.text.includes("<") && window.SimpAIChatRichText?.replyOptions(item.text, [], !!stream);
            choices.replaceChildren();
            const options = !stream && ignoredOptions.get(item) !== item.text && choices.parsed?.options;
            choices.hidden = !options?.length;
            if (!choices.hidden) {
                for (const option of options) {
                    const button = node("button", option);
                    button.type = "button";
                    button.title = t("Add to draft");
                    button.onclick = () => {
                        const input = $("#compose");
                        if (input.disabled || input.readOnly) return;
                        const end = input.value.length;
                        const separator = end && !input.value.endsWith("\n") ? "\n" : "";
                        input.setRangeText(separator + option, end, end, "end");
                        input.dispatchEvent(new Event("input", {bubbles:true}));
                        input.focus();
                    };
                    choices.append(button);
                }
                const ignore = node("button", t("Ignore reply options"), "reply-options-ignore");
                ignore.type = "button";
                ignore.onclick = () => {
                    ignoredOptions.set(item, item.text);
                    choices.hidden = true;
                };
                choices.append(ignore);
            }
        }
        // Project hidden protocol ranges onto the original tool offsets.
        function visible(start, end) {
            let text = "";
            for (const [left, right] of choices.parsed?.hiddenRanges || []) {
                if (left >= end) break;
                if (right <= start) continue;
                text += item.text.slice(start, Math.max(start, left));
                start = Math.min(right, end);
            }
            return text + item.text.slice(start, end);
        }
        let offset = 0, reason = 0;
        const steps = item.activity || [];
        for (const [i, entry] of steps.entries()) {
            const live = entry === stream?.live;
            const at = Math.max(offset, Math.min(item.text.length, entry.at || 0));
            const end = entry.end || reason;
            let group = log.children[i];
            if (!group) {
                group = node("div", "", "run-group");
                log.append(group);
            }
            if (at > offset) {
                let note = group.querySelector(".run-note");
                if (!note) {
                    note = node("div", "", "reply-markdown run-note");
                    group.prepend(note);
                }
                const text = visible(offset, at);
                markdown(note, text.trim() ? text : "", false, false);
            }
            const stamp = `${entry.state}:${entry.path || ""}:${live}:${entry.program || ""}:${!!entry.started}:${JSON.stringify(entry.steps || entry.workers)}`;
            if (group.stamp !== stamp) {
                const old = group.querySelector(".run-step");
                const next = activityLine(entry, live, item.reasoning?.slice(reason, end));
                next.classList.toggle("is-live", live);
                if (old) {
                    if (old.dataset.hasAssignments || !(entry.workers || entry.steps)) next.open = old.open;
                    old.replaceWith(next);
                } else group.append(next);
                if (entry.workers || entry.steps) next.dataset.hasAssignments = "1";
                group.stamp = stamp;
            } else if (live && entry.name === "reasoning") {
                const body = group.querySelector(".run-body");
                body.textContent = item.reasoning.slice(reason, end);
            }
            if (live && stream.commandCard && stream.commandCard.parentNode !== group) group.append(stream.commandCard);
            offset = at;
            reason = end;
        }
        const text = visible(offset, item.text.length);
        markdown(prose, text.trim() ? text : "", !!row.dataset.speaker, !!stream);
        status.hidden = !stream || (!!stream.live && !stream.stopping);
        if (stream) {
            status.querySelector("span").textContent = stream.stopping ? t("Stopping") :
                stream.status || t(item.text ? "Generating" : "Working");
            clock(stream);
        }
    }
    function mount(row, item, stream) {
        if (item.tools?.length) row.append(node("div", item.tools.join(" · "), "trace"));
        if (item.reasoning && !item.activity?.some(entry => entry.name === "reasoning")) {
            row.append(activityLine({name:"reasoning",state:"done"}, false, item.reasoning));
        }
        const status = node("div", "", "run-status");
        status.setAttribute("role", "status");
        status.append(icon("wait"), node("span"), node("time"));
        row.append(node("div", "", "run-log"), node("div", "", "reply-markdown reply-text"),
            node("div", "", "reply-options"), status);
        paint(row, item, stream);
        if (!stream && item.activity?.length >= 6) condense(row, item.activity);
    }
    function refresh(stream, immediate = false) {
        if (!stream.row?.isConnected) return;
        const draw = () => {
            stream.timer = null;
            if (!stream.row?.isConnected || streams.get(current) !== stream) return;
            const pane = $("#scroll");
            const follow = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 90;
            paint(stream.row, stream.answer, stream);
            if (follow) pane.scrollTop = pane.scrollHeight;
        };
        if (immediate) {
            clearTimeout(stream.timer);
            draw();
        } else if (!stream.timer) {
            stream.timer = setTimeout(draw, stream.answer.text.length > 20000 ? 180 : 65);
        }
    }
    // Keep the saved text and activity offsets intact. Only the final prose is
    // typeset again when the matching generation records arrive or disappear.
    function illustrate(host, outputs, preview, completeSet, missing) {
        if (!host?.source || host.live || (!outputs.length && !missing && !host.delivery)) return;
        const source = host.source;
        const refs = new Map();
        missing?.forEach((state,key) => refs.set(key, {state,key}));
        for (const {job,index} of outputs) {
            const key = `chat-image:${job.id}:${index}`;
            refs.set(key, {job,index,key});
            if (job.replaces_image && index === 0) refs.set(`missing-image:${job.replaces_image}`, refs.get(key));
            const file = `outputs/simpai-${job.id}-${String(index+1).padStart(2,"0")}`;
            for (const ext of ["webp","png","jpg","jpeg"]) refs.set(`${file}.${ext}`, refs.get(key));
        }
        const token = /```[\s\S]*?(?:```|$)|(?:!?\[[^\]\n]{0,240}\]\(|`)?(?:\.\/)?(missing-image:[\w-]+|chat-image:[\w-]+:\d+|outputs\/simpai-[\w-]+\.(?:webp|png|jpe?g))[`)]?/g;
        const slots = [];
        for (const match of source.matchAll(token)) {
            const output = refs.get(match[1]);
            if (output) slots.push({at:match.index, end:match.index+match[0].length, output});
        }
        // Older answers sometimes left one empty caption per illustrated item.
        // Never shift a later success into a failed item's empty slot.
        if (completeSet && !slots.length && !/```|chat-image:|outputs\/simpai-/.test(source)) {
            const captions = [...source.matchAll(/^[ \t]*(?:[-*+] )?\**(?:附图|配图|插图|Illustration)\**[：:]\**[ \t]*$/gmi)];
            if (captions.length === outputs.length && outputs.every(o => o.job.mission_id && o.job.assets.length === 1)) {
                const ordered = [...outputs].sort((a,b) => (a.job.illustration_created ?? a.job.created) -
                                                           (b.job.illustration_created ?? b.job.created));
                captions.forEach((m,i) => {
                    const {job,index} = ordered[i];
                    slots.push({at:m.index, end:m.index+m[0].length, output:refs.get(`chat-image:${job.id}:${index}`)});
                });
            }
        }
        // Pre-slot replies used a numbered section with a plain status line.
        // Only replace that line, never another section's result or the saved text.
        if (!source.includes("```") && outputs.some(o => o.job.replaces_image)) {
            const sections = [...source.matchAll(/^[ \t]*(?:#{1,6}\s+)?\**\d+[.、．)]\s*/gm)];
            for (const {job} of outputs) {
                if (!job.replaces_image || slots.some(s => s.output.job === job)) continue;
                const n = job.illustration_position, start = sections[n-1]?.index;
                if (start == null) continue;
                const end = sections[n]?.index ?? source.length;
                if (slots.some(s => s.at >= start && s.at < end)) continue;
                const status = /^[ \t]*(?:[-*+] )?\**(?:配图|附图|插图)(?:状态)?\**[：:][^\n]*$/m.exec(source.slice(start,end));
                if (!status) continue;
                const at = start + status.index;
                slots.push({at, end:at+status[0].length, output:refs.get(`missing-image:${job.replaces_image}`)});
            }
            slots.sort((a,b) => a.at-b.at);
        }
        const stamp = slots.map(slot => slot.output.key).join(",");
        if ((host.delivery || "") === stamp) return;
        host.delivery = stamp;
        for (const el of host.querySelectorAll(".reply-image img")) URL.revokeObjectURL(el.src);
        host.replaceChildren();
        let start = 0;
        function prose(text) {
            if (!text.trim()) return;
            const block = node("div");
            markdown(block, text, false, false);
            host.append(block);
        }
        for (const slot of slots) {
            prose(source.slice(start, slot.at));
            const {job,index,state} = slot.output;
            const figure = node("figure", "", "reply-image");
            if (state) figure.append(node("span", t(state === "uncertain" ?
                "Image submission uncertain. Check provider history." : "Illustration unavailable."), "job-state"));
            else figure.append(preview(job,index));
            host.append(figure);
            start = slot.end;
        }
        prose(source.slice(start));
    }
    return {mount, receive, complete, fileResult, clock, refresh, copyButton, icon, illustrate};
})();
