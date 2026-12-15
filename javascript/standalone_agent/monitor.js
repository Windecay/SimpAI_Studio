"use strict";
(() => {
    const page = $("#monitorPage"), open = $("#monitorOpen"), gpu = $("#monitorGpu");
    const text = (selector, value) => { $(selector).textContent = value; };
    for (const el of document.querySelectorAll("#monitorOpen span,#monitorTitle,.mon-modes button,#monitorPause,#monitorSave span,.mon-ram span")) {
        el.textContent = t(el.textContent);
    }
    const locale = document.documentElement.lang;
    const known = Number.isFinite;
    const fmt = (x, places=0) => known(x) ? x.toLocaleString(locale, {maximumFractionDigits:places}) : "—";
    const unit = (x, suffix, places=0) => known(x) ? `${fmt(x, places)} ${suffix}` : "—";
    const gib = x => fmt(x / 1024, 1);
    const clock = at => new Date(at).toLocaleTimeString(locale, {hour12:false});
    const speed = row => row?.decode_tps ?? row?.average_tps;
    const states = {loading:"Loading model", loaded:"Model loaded", waiting:"Waiting for GPU", generating:"Generating",
        asleep:"Asleep", waking:"Waking…", sleeping:"Sleeping…", idle:"Model not loaded", offline:"Disconnected"};
    const sources = {chat:"Chat", job:"Creation", aux:"Assistant task", api:"Local API"};
    const outcomes = {done:"Completed", cancelled:"Stopped", failed:"Failed"};
    const titles = ["Time","Request source","Status","Input tokens","Reused","Output tokens","Decode","First token","Duration"];
    let data, timer, revision = 0, paused = false, detailed = false, seen = "", samples = [], metrics = [];
    let selected = "all", savedScroll = 0, follow = false;

    // Never add partial capacities, or silently substitute GPU 0 for a missing card.
    function cards(hw) {
        return (hw?.gpus || []).filter(g => selected === "all" || String(g.index) === selected);
    }
    function reading(hw, key) {
        const list = cards(hw);
        const values = list.map(g => g[key]).filter(known);
        if (!values.length || values.length !== list.length) return null;
        if (["temp","fan","clock"].includes(key)) return Math.max(...values);
        return values.reduce((a, b) => a + b, 0) / (key === "load" ? values.length : 1);
    }
    function chooseGpu(hw) {
        if (!hw?.gpus.length) return;
        const choices = hw.gpus.map(g => [String(g.index), `GPU ${g.index} · ${g.name}`]);
        const fingerprint = JSON.stringify(choices);
        if (fingerprint === seen) return;
        seen = fingerprint;
        if (!choices.some(([id]) => id === selected)) selected = "all";
        if (choices.length > 1) choices.unshift(["all", `${t("All GPUs")} (${choices.length})`]);
        gpu.replaceChildren(...choices.map(([id, label]) => new Option(label, id)));
        gpu.value = choices.length === 1 ? choices[0][0] : selected;
        gpu.hidden = choices.length < 2;
    }
    function plot(canvas, values, maximum) {
        const ratio = Math.min(2, devicePixelRatio), w = canvas.clientWidth, h = canvas.clientHeight;
        if (!w || !h) return;
        canvas.width = w * ratio;
        canvas.height = h * ratio;
        const ctx = canvas.getContext("2d"), style = getComputedStyle(canvas);
        ctx.scale(ratio, ratio);
        const top = Math.max(1, maximum || 0, ...values.filter(known));
        ctx.strokeStyle = style.getPropertyValue("--line");
        ctx.globalAlpha = .55;
        ctx.setLineDash([3,4]);
        ctx.beginPath();
        for (const y of [5, h/2, h-5]) { ctx.moveTo(0,y); ctx.lineTo(w,y); }
        ctx.stroke();
        ctx.globalAlpha = 1;
        ctx.setLineDash([]);
        ctx.lineWidth = 1.8;
        ctx.strokeStyle = ctx.fillStyle = style.color;
        const dx = (w-8) / Math.max(1,values.length-1);
        let last;
        ctx.beginPath();
        values.forEach((v,i) => {
            if (!known(v)) { last = null; return; }
            const x = values.length === 1 ? w-4 : 4 + dx*i, y = h-5 - (h-10)*v/top;
            if (last) ctx.lineTo(x,y);
            else ctx.moveTo(x,y);
            last = [x,y];
            if (!known(values[i+1])) {
                ctx.stroke();
                ctx.beginPath();
                ctx.arc(x,y,2.6,0,Math.PI*2);
                ctx.fill();
                ctx.beginPath();
            }
        });
    }
    function metric(label, value, suffix, sub, values, maximum, warm=false) {
        const key = `monMetric${metrics.length}`;
        let el = $("#" + key);
        if (!el) {
            el = node("div", "", "mon-metric");
            el.id = key;
            const number = node("div","","mon-value");
            number.append(node("strong"),node("span","","mon-unit"));
            const chart = node("canvas");
            chart.setAttribute("aria-hidden", "true");
            el.append(node("h3"),number,node("div","","mon-sub"),chart);
            $("#monMetrics").append(el);
        }
        el.hidden = false;
        el.classList.toggle("warm", warm);
        el.querySelector("h3").textContent = label;
        el.querySelector("strong").textContent = value;
        el.querySelector("span").textContent = value === "—" ? "" : suffix;
        el.querySelector(".mon-sub").textContent = el.title = sub;
        const chart = el.querySelector("canvas");
        plot(chart, values, maximum);
        metrics.push({label,value,suffix:value === "—" ? "" : suffix,sub,chart});
    }
    function readings(hw, row) {
        const list = cards(hw), multiple = list.length > 1, g = key => reading(hw,key);
        const hint = (key, sub) => !list.length ? t("No GPU readings") :
            !known(g(key)) ? t("Sensor data incomplete") : sub;
        const history = key => samples.map(sample => reading(sample,key));
        const currentSpeed = speed(row), average = !known(row?.decode_tps) && known(row?.average_tps);
        const subtitle = average ? t("Average including first token") : data.current ? t("Current decode") :
            row ? t("Last decode") : t("Decode");
        metrics = [];
        const speeds = data.recent.slice().reverse().map(r => r.state === "done" ?
            (average ? r.average_tps : r.decode_tps) : null);
        if (data.current) speeds.push(currentSpeed);
        metric(t("Inference speed"), fmt(currentSpeed,1), "tok/s", subtitle, speeds, null, true);
        metric(t("GPU load"),fmt(g("load")), "%",hint("load",multiple ? t("Mean across GPUs") : list[0]?.name),history("load"),100);
        metric(t("VRAM"),gib(g("used") ?? NaN),known(g("total")) ? `/ ${gib(g("total"))} GiB` : "GiB",
            hint("used",known(g("total")) ? `${gib(g("total")-g("used"))} GiB ${t("free")}` : t("Sensor data incomplete")),
            history("used"),g("total"),true);
        metric("CPU",fmt(hw.cpu,1),"%",known(hw.threads) ? `${fmt(hw.threads)} ${t("logical processors")}` : t("System load"),
            samples.map(s => s.cpu),100);
        for (const el of [...$("#monMetrics").children].slice(4)) el.hidden = !detailed;
        $("#monSensors").hidden = !detailed;
        if (!detailed) return;
        metric(t("GPU temperature"),fmt(g("temp")),"°C",hint("temp",multiple ? t("Hottest GPU") : list[0]?.name),
            history("temp"),100,true);
        metric(t("GPU power"),fmt(g("power"),1),"W",hint("power",known(g("limit")) ?
            `${t("Power limit")} ${unit(g("limit"),"W")}` : t("Current draw")),history("power"),g("limit"));
        metric(t("Disk read"),fmt(hw.read,1),"MiB/s",`${t("Disk write")} ${unit(hw.write,"MiB/s",1)}`,samples.map(s => s.read));
        metric(t("Network receive"),fmt(hw.down,1),"MiB/s",`${t("Network send")} ${unit(hw.up,"MiB/s",1)}`,samples.map(s => s.down));
        const strip = [[multiple ? "Max fan" : "GPU fan",g("fan"),"%"],[multiple ? "Max clock" : "GPU clock",g("clock"),"MHz"],
            ["PCIe receive",g("rx"),"MiB/s"],["PCIe send",g("tx"),"MiB/s"]];
        $("#monSensors").replaceChildren(...strip.map(([name,v,u]) => {
            const item = node("span",t(name)+" ");
            item.append(node("b",unit(v,u,1)));
            return item;
        }));
    }
    function memory(hw, row) {
        const used = known(row?.prompt) && known(row.output) ? row.prompt + row.output : null;
        const percent = known(used) && data.context ? 100 * used / data.context : null;
        text("#monPercent", !known(percent) ? "—" : percent > 0 && percent < 1 ? "<1%" : `${fmt(percent)}%`);
        $("#monArc").setAttribute("stroke-dasharray", `${Math.min(100,percent || 0)} 100`);
        text("#monTokens", `${fmt(used)} / ${fmt(data.context)} tokens`);
        $("#monTokens").title = t("Reported input and output tokens for one call, relative to the configured context.");
        text("#monRam", hw.capacity ? `${gib(hw.ram)} / ${gib(hw.capacity)} GiB` : "—");
        const ram = hw.capacity ? 100 * hw.ram / hw.capacity : 0;
        $("#monRamFill").style.width = `${ram}%`;
        $("#monRamFill").classList.toggle("high",ram > 92);
    }
    function cells(r) {
        return [clock(r.at),t(sources[r.source]),t(outcomes[r.state]),fmt(r.prompt),fmt(r.cached),fmt(r.output),
            unit(r.decode_tps,"tok/s",1),unit(r.first_ms,"ms"),unit(r.duration_ms/1000,"s",2)];
    }
    function tableRow(values, tag="td") {
        const tr = node("tr");
        tr.append(...values.map(v => node(tag,v)));
        return tr;
    }
    $("#monTable thead").append(tableRow(titles.map(t),"th"));
    function requests(row) {
        const recent = data.recent, empty = !row;
        text("#monRequestTitle",t(detailed ? "Recent requests" : data.current ? "Current request" : "Last request"));
        text("#monWhen",detailed ? `${recent.length} / 32` : empty ? "" :
            [t(sources[row.source]),row.at ? `${t(outcomes[row.state])} · ${clock(row.at)}` : t("In progress")].join(" · "));
        $("#monTable").hidden = !detailed || !recent.length;
        $("#monSummary").hidden = detailed || empty;
        $("#monNote").classList.toggle("empty",detailed ? !recent.length : empty);
        if (detailed) {
            const rows = recent.map(r => {
                const tr = tableRow(cells(r));
                tr.className = r.state;
                return tr;
            });
            $("#monTable tbody").replaceChildren(...rows);
            const reuse = recent.filter(r => known(r.cached) && known(r.prompt) && r.state === "done");
            const cached = reuse.reduce((n,r) => n+r.cached,0), count = reuse.reduce((n,r) => n+r.prompt,0);
            text("#monNote", !recent.length ? t("Completed model calls will appear here.") :
                count ? `${t("Reported prompt reuse")}: ${fmt(cached)} / ${fmt(count)} tokens (${fmt(100*cached/count,1)}%)` :
                t("No prompt reuse data reported."));
        } else if (row) {
            const stats = [["Input tokens",fmt(row.prompt)],["Reused",fmt(row.cached)],["Output tokens",fmt(row.output)],
                ["First token",unit(row.first_ms,"ms")],["Prefill",unit(row.prefill_tps,"tok/s",1)],
                ["Duration",unit((row.duration_ms ?? row.elapsed_ms)/1000,"s",2)]];
            $("#monSummary").replaceChildren(...stats.map(([name,value]) => {
                const stat = node("div","","mon-stat");
                stat.append(node("span",t(name)), node("strong",value));
                return stat;
            }));
            const notes = [["Queue time",unit(row.wait_ms,"ms")],["Model preparation",unit(row.load_ms,"ms")],
                ["Average including first token",unit(row.average_tps,"tok/s",1)]];
            if (known(row.drafted) && known(row.accepted)) notes.push(["Draft tokens accepted",`${fmt(row.accepted)} / ${fmt(row.drafted)}`]);
            text("#monNote",notes.filter(([,v]) => v !== "—").map(([name,v]) => `${t(name)} ${v}`).join("  ·  ") || t("Unreported readings are shown as —."));
        } else text("#monNote",t("Send a message to see inference statistics."));
    }
    function render() {
        if (!data || page.hidden) return;
        const hw = data.hardware || {}, row = data.current || data.recent[0];
        chooseGpu(data.hardware);
        text("#monModel", $("#model").textContent);
        $("#monModel").title = $("#monModel").textContent;
        const phase = data.active && data.state === "idle" ? "Generating" :
            data.remote && data.state === "idle" ? "Idle" : states[data.state] || "Idle";
        text("#monPhase", t(phase));
        text("#monActivity", `${t("Active calls")} ${data.active}　${t("In queue")} ${data.queued}` +
            (data.current && known(row.output) ? `　${t("Output tokens")} ${fmt(row.output)}` : ""));
        text("#monScope", t(data.remote ? "Hardware readings are for this computer, not the API server." :
            "Hardware readings include all applications on this computer."));
        readings(hw,row);
        memory(hw,row);
        requests(row);
        text("#monLegend", t("Speed by request · Hardware over the last 60 seconds · — means not reported"));
        text("#monUpdated", paused ? t("Paused") : hw.at ? `${t("Updated")} ${clock(hw.at)}` : t("Reading sensors…"));
        $("#monitorSave").disabled = !hw.at;
    }
    async function refresh(id) {
        try {
            const next = await (await request("/monitor")).json();
            if (id !== revision) return;
            data = next;
            const hw = data.hardware;
            if (hw && samples.at(-1)?.at !== hw.at) {
                if (samples.length && (hw.at - samples.at(-1).at > 3500 || hw.at < samples.at(-1).at)) samples = [];
                samples.push(hw);
                samples = samples.filter(s => hw.at - s.at < 60000).slice(-60);
            }
            text("#monitorError","");
            render();
        } catch {
            if (id !== revision) return;
            text("#monitorError",t("Monitor disconnected. Showing the last readings while reconnecting."));
        }
        if (id === revision) timer = setTimeout(() => refresh(id), data && !data.hardware ? 500 : 1000);
    }
    function sync() {
        clearTimeout(timer);
        revision++;
        if (!page.hidden && !paused && !document.hidden) void refresh(revision);
    }
    function toggle(value) {
        if (page.hidden !== value) return;
        const scroll = $("#scroll");
        if (value) {
            savedScroll = scroll.scrollTop;
            follow = scroll.scrollHeight - scroll.clientHeight - savedScroll < 20;
        }
        $("aside").classList.remove("open");
        document.body.classList.toggle("monitoring",value);
        page.hidden = !value;
        open.setAttribute("aria-expanded",String(value));
        if (value) {
            $("#monitorBack").focus({preventScroll:true});
            if (!data) text("#monUpdated",t("Reading sensors…"));
            render();
        } else {
            scroll.scrollTop = follow ? scroll.scrollHeight : savedScroll;
            input.focus({preventScroll:true});
        }
        sync();
    }
    function view(details) {
        detailed = details;
        $("#monitorOverview").setAttribute("aria-pressed",String(!details));
        $("#monitorDetails").setAttribute("aria-pressed",String(details));
        render();
    }
    open.onclick = () => toggle(page.hidden);
    $("#monitorBack").title = t("Back to chat");
    $("#monitorBack").onclick = () => toggle(false);
    $("#monitorOverview").onclick = () => view(false);
    $("#monitorDetails").onclick = () => view(true);
    gpu.onchange = () => { selected = gpu.value; render(); };
    $("#monitorPause").onclick = () => {
        paused = !paused;
        text("#monitorPause",t(paused ? "Resume refresh" : "Pause refresh"));
        $("#monitorPause").setAttribute("aria-pressed",String(paused));
        render();
        sync();
    };
    $("aside").addEventListener("click", event => {
        if (event.target.closest("#new,#rpNew,#projectOpen,.project-new,.chat-row button:first-child,#rpPrivate button:not(.chat-more)")) toggle(false);
    },true);
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && !page.hidden && !document.querySelector("dialog[open]")) toggle(false);
    });
    document.addEventListener("visibilitychange",sync);
    window.addEventListener("pagehide",() => { clearTimeout(timer); revision++; });
    window.addEventListener("pageshow",sync);
    new ResizeObserver(render).observe(page);
    new MutationObserver(render).observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});

    // Draw only the dashboard, never the conversation list, workspace or chat content.
    $("#monitorSave").onclick = () => {
        if (!data?.hardware) return;
        const canvas = node("canvas"), ctx = canvas.getContext("2d"), style = getComputedStyle(page);
        const rows = detailed ? data.recent.slice(0,12).map(cells) : [];
        const height = 134 + metrics.length / 4 * 148 + 124 + (rows.length ? 34 + 30*rows.length : 0);
        canvas.width = 2400;
        canvas.height = height * 2;
        ctx.scale(2,2);
        const color = name => style.getPropertyValue("--"+name);
        ctx.fillStyle = color("panel");
        ctx.fillRect(0,0,1200,height);
        const label = (value,x,y,size=15,tone="ink",width=1110) => {
            ctx.font = `${size >= 20 ? 600 : 400} ${size}px ${style.fontFamily}`;
            ctx.fillStyle = color(tone);
            ctx.fillText(value,x,y,width);
        };
        const at = data.hardware.at;
        label(`SimpAI Agent   /   ${t("Resource monitor")}`,36,42,23);
        label(new Date(at).toLocaleString(locale),946,42,16,"muted",218);
        label(`${$("#monModel").textContent}   ·   ${$("#monPhase").textContent}   ·   ${$("#monActivity").textContent}`,36,76,17);
        label([gpu.hidden ? "" : gpu.selectedOptions[0].text,$("#monScope").textContent].filter(Boolean).join("   ·   "),36,104,15,"muted");
        metrics.forEach((m,i) => {
            const x = 36 + i%4 * 286, y = 143 + Math.floor(i/4)*148;
            label(m.label,x,y,15,"muted");
            label(`${m.value} ${m.suffix}`,x,y+32,24,"ink",258);
            label(m.sub,x,y+57,14,"muted",258);
            if (m.chart.width) ctx.drawImage(m.chart,x,y+66,254,50);
        });
        const y = 144 + metrics.length / 4 * 148;
        label(`${t("Context usage")}  ${$("#monPercent").textContent}   ${$("#monTokens").textContent}        ${t("System RAM")}  ${$("#monRam").textContent}`,36,y,18);
        const info = detailed ? [...$("#monSensors").children].map(el => el.textContent) :
            [...$("#monSummary").children].map(el => [...el.children].map(v => v.textContent).join(" "));
        label(info.join("     "),36,y+33,15);
        [titles.map(t),...rows].forEach((row,i) => {
            if (!rows.length) return;
            row.forEach((v,j) => label(v,36+j*126,y+70+i*30,14,i ? "ink" : "muted",119));
        });
        label($("#monLegend").textContent,36,height-27,14,"muted");
        canvas.toBlob(blob => {
            if (!blob || blob.type !== "image/webp") return text("#monitorError",t("WebP export is unavailable in this browser."));
            const link = node("a");
            link.href = URL.createObjectURL(blob);
            link.download = `SimpAI-monitor-${at}.webp`;
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href),30000);
        },"image/webp",.88);
    };
})();
