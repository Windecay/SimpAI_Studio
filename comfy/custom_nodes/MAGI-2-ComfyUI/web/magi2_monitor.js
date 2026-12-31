import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// Visual language aligned with TARA-H3 / H3-Hourglass live panels.
const C = {
    back: "#0b1020",
    card: "#111a31",
    line: "#293854",
    track: "#18223c",
    text: "#dce6ff",
    soft: "#a9bad8",
    muted: "#8ea3d8",
    cyan: "#4fe3ce",
    indigo: "#7f93ff",
    sky: "#5fc3f0",
    amber: "#ffd166",
    coral: "#ff9a6b",
};

const PANEL_HEIGHT = 278;
const FILM_HEIGHT = 224;
const SIM_HEIGHT = 212;
const DENSE_LAYERS = new Set([0, 1, 38, 39]);

const still = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const shiftCurve = (u, s) => (s * u) / (1 + (s - 1) * u);
const fmtSec = (s) => {
    if (s == null || !Number.isFinite(s)) return "–";
    const n = Math.max(0, Math.round(s));
    if (n < 60) return `${s < 10 ? s.toFixed(1) : n} s`;
    const m = Math.floor(n / 60);
    const rem = n % 60;
    return rem ? `${m} min ${rem} s` : `${m} min`;
};

function widgetValue(node, name, fallback) {
    const w = node?.widgets?.find((it) => it.name === name);
    return w ? w.value : fallback;
}

function upstreamNode(node, inputName) {
    const inp = node?.inputs?.find((i) => i.name === inputName);
    if (!inp || inp.link == null || !node.graph) return null;
    const link = node.graph.links?.[inp.link];
    return link ? node.graph.getNodeById?.(link.origin_id) : null;
}

function estimateTokens(w, h, seconds, fps) {
    const sec = Math.max(0, Number(seconds) || 0);
    if (sec === 0) return { frames: 1, vLat: 1, aLat: 0, vTok: Math.max(1, (h / 16) | 0) * Math.max(1, (w / 16) | 0) };
    const tail = Number(fps) === 25 ? 1 : 0;
    const vLat = Math.max(1, Math.ceil((Math.round(sec * fps) - 1 - tail) / 4) + 1);
    const clip = (1 + 4 * (vLat - 1) + tail) / fps;
    const aLat = Math.max(1, Math.ceil((clip * 44100) / 1024));
    const vTok = vLat * Math.max(1, (h / 16) | 0) * Math.max(1, (w / 16) | 0);
    return { frames: 4 * vLat - 3, vLat, aLat, vTok };
}

function readPlan(node) {
    let modelNode = upstreamNode(node, "model");
    let guard = 0;
    while (modelNode && modelNode.comfyClass === "MAGI2W4A8LoadLoRA" && guard < 6) {
        modelNode = upstreamNode(modelNode, "model");
        guard += 1;
    }
    const latNode = upstreamNode(node, "latent_image");

    const width = Number(widgetValue(latNode, "width", 640)) || 640;
    const height = Number(widgetValue(latNode, "height", 352)) || 352;
    const seconds = Number(widgetValue(latNode, "seconds", 5.0));
    const fps = Number(widgetValue(latNode, "fps", 12.5)) || 12.5;
    const batch = Math.max(1, Number(widgetValue(latNode, "batch_size", 1)) || 1);
    const steps = Math.max(1, Number(widgetValue(node, "steps", 16)) || 16);
    const speedMode = String(widgetValue(node, "speed_mode", "Exact"));
    const vShift = Number(widgetValue(node, "video_shift", 7.0)) || 7.0;
    const aShift = Number(widgetValue(node, "audio_shift", 3.0)) || 3.0;
    const modelName = String(widgetValue(modelNode, "model", "") || "").split(/[\\/]/).pop();

    return { width, height, seconds: Number.isFinite(seconds) ? seconds : 5.0, fps, batch, steps, speedMode, vShift, aShift, modelName };
}

function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
}

function createPanel(node) {
    const host = document.createElement("section");
    host.style.cssText = `background:${C.back};color:${C.text};border:1px solid ${C.line};border-radius:12px;padding:8px 12px;box-sizing:border-box;font:12px system-ui;width:100%;height:100%;overflow:hidden`;

    const head = document.createElement("div");
    head.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:8px;white-space:nowrap";
    const title = document.createElement("b");
    title.textContent = "MAGI-2 · Stream & Schedule";
    const badge = document.createElement("span");
    badge.style.cssText = `color:${C.cyan};font-size:10px;letter-spacing:0.06em;font-weight:600;font-variant-numeric:tabular-nums`;
    badge.textContent = "PLAN VIEW";
    head.append(title, badge);

    const track = document.createElement("div");
    track.style.cssText = `height:3px;background:${C.track};border-radius:2px;margin:7px 0 8px;overflow:hidden`;
    const bar = document.createElement("div");
    bar.style.cssText = `height:100%;width:0%;background:${C.cyan};transition:width .35s`;
    track.append(bar);

    const headline = document.createElement("div");
    headline.style.cssText = "font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
    const subnote = document.createElement("div");
    subnote.style.cssText = `color:${C.soft};font-size:11px;line-height:15px;height:15px;margin:1px 0 5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis`;

    const canvas = document.createElement("canvas");
    canvas.style.cssText = "display:block;width:100%;height:166px";

    const foot = document.createElement("div");
    foot.style.cssText = `display:flex;justify-content:space-between;gap:8px;margin-top:4px;line-height:14px;font-size:10px;color:${C.muted};font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden`;
    const footLeft = document.createElement("span");
    const footRight = document.createElement("span");
    foot.append(footLeft, footRight);

    const filmBox = document.createElement("div");
    filmBox.style.cssText = `display:none;margin-top:8px;height:${FILM_HEIGHT - 8}px;background:#000;border-radius:8px;overflow:hidden;position:relative`;
    const film = document.createElement("img");
    film.alt = "The clip as it looks so far";
    film.style.cssText = "width:100%;height:100%;object-fit:contain;display:block";
    const filmNote = document.createElement("span");
    filmNote.style.cssText = `position:absolute;left:8px;bottom:6px;padding:1px 6px;border-radius:6px;background:rgba(11,16,32,.75);color:${C.text};font-size:10px`;
    filmBox.append(film, filmNote);

    // Inline EntroPack live simulation & bottleneck drawer (hidden unless show_simulations emits data)
    const simBox = document.createElement("div");
    simBox.style.cssText = `display:none;position:relative;margin-top:8px;height:${SIM_HEIGHT - 8}px;background:${C.card};border:1px solid ${C.line};border-radius:8px;padding:8px 10px;box-sizing:border-box;overflow:visible`;
    const simHead = document.createElement("div");
    simHead.style.cssText = "display:flex;justify-content:space-between;align-items:center;font-size:10px;color:#8ea3d8;margin-bottom:3px;white-space:nowrap;gap:6px";
    const simTitle = document.createElement("span");
    simTitle.style.cssText = `color:${C.cyan};font-weight:700;letter-spacing:.04em`;
    simTitle.textContent = "LIVE SIMULATIONS";
    const simMeta = document.createElement("span");
    simMeta.style.cssText = "font-variant-numeric:tabular-nums;white-space:nowrap;margin-left:auto";
    const simCopy = document.createElement("button");
    simCopy.type = "button";
    simCopy.title = "Copy live metrics & speedup simulations (Markdown)";
    simCopy.textContent = "Copy";
    simCopy.style.cssText = `background:${C.track};border:1px solid ${C.line};color:${C.text};border-radius:4px;padding:1px 6px;font:600 9.5px system-ui;cursor:pointer;margin-left:4px`;
    simHead.append(simTitle, simMeta, simCopy);

    async function copySimReport() {
        const d = lastSimData;
        if (!d) return;
        const plan = readPlan(node);
        const latest = d.latest || {};
        const lines = [
            `MAGI-2 Live Metrics (${d.backend_label || "MAGI-2"}) — ${d.device_name || "GPU"}`,
            `Run: ${plan.width}x${plan.height}, ${plan.seconds}s @ ${plan.fps}fps, ${d.total_steps || plan.steps} steps, ${d.target_bpp}b`,
            `Current: ${(latest.total_ms / 1000 || 0).toFixed(1)}s/step (${((latest.total_ms / 1000 || 0) * (d.total_steps || plan.steps) / 60).toFixed(1)} min total)`,
        ];
        if (d.has_breakdown !== false) {
            lines.push(`Cache: Disk ${(Number(d.ssd_mb_s || 0) / 1000).toFixed(1)} GB/s | GPU hits: ${latest.vram_hits || 0} | RAM hits: ${latest.ram_hits || 0} | Cold reads: ${latest.ssd_reads || 0}`);
        }
        if ((d.sims || []).length) {
            lines.push("Speedup estimates:");
            for (const s of d.sims) {
                lines.push(`- ${s.name}: ${s.step_s}s/step (${s.speedup_vs_current.toFixed(1)}x)${s.note ? ` — ${s.note}` : ""}`);
            }
        }
        if (d.tip) lines.push(`Tip: ${d.tip}`);
        const text = lines.join("\n");
        try {
            await navigator.clipboard.writeText(text);
        } catch {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.select();
            document.execCommand("copy");
            ta.remove();
        }
        const prev = simCopy.textContent;
        simCopy.textContent = "Copied!";
        simCopy.style.color = C.cyan;
        simCopy.style.borderColor = C.cyan;
        setTimeout(() => {
            simCopy.textContent = prev;
            simCopy.style.color = C.text;
            simCopy.style.borderColor = C.line;
        }, 1500);
    }
    simCopy.addEventListener("click", (e) => {
        e.stopPropagation();
        copySimReport();
    });
    const simSub = document.createElement("div");
    simSub.style.cssText = "display:flex;justify-content:space-between;font-size:9.5px;color:#8ea3d8;margin-bottom:2px;font-variant-numeric:tabular-nums";
    const simSubL = document.createElement("span");
    const simSubR = document.createElement("span");
    simSubR.textContent = "Estimated speed (hover column for tips)";
    simSub.append(simSubL, simSubR);
    const simCv = document.createElement("canvas");
    simCv.style.cssText = "display:block;width:100%;height:100px;cursor:pointer";
    const simBar = document.createElement("div");
    simBar.style.cssText = `height:5px;border-radius:3px;overflow:hidden;display:flex;background:${C.track};margin:4px 0 5px`;
    const simTip = document.createElement("div");
    simTip.style.cssText = `font-size:10px;color:${C.soft};line-height:14px;white-space:normal;word-break:break-word`;
    const simHover = document.createElement("div");
    simHover.style.cssText = `display:none;position:absolute;pointer-events:none;z-index:50;width:230px;padding:7px 9px;border-radius:7px;background:rgba(11,16,32,.98);border:1px solid ${C.cyan};color:${C.text};font-size:10.5px;line-height:14px;box-shadow:0 10px 26px rgba(0,0,0,.6);white-space:normal`;
    let simPoints = [];
    let simTotalSteps = 8;
    let lastSimData = null;
    let hoverIdx = -1;
    simBox.append(simHead, simSub, simCv, simBar, simTip, simHover);

    simCv.addEventListener("mousemove", (ev) => {
        if (!simPoints.length) {
            simHover.style.display = "none";
            return;
        }
        const rect = simCv.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        const cw = Math.max(260, simCv.clientWidth || 356);
        const ch = 100;
        const mx = (ev.clientX - rect.left) * (cw / rect.width);
        const my = (ev.clientY - rect.top) * (ch / rect.height);
        // Snap by nearest X column so hovering anywhere above/below a dot triggers immediately!
        let best = null;
        let bestDx = 28;
        let bi = -1;
        for (let i = 0; i < simPoints.length; i++) {
            const pt = simPoints[i];
            const dx = Math.abs(pt.x - mx);
            if (dx < bestDx) {
                bestDx = dx;
                best = pt;
                bi = i;
            }
        }
        if (!best) {
            simHover.style.display = "none";
            if (hoverIdx !== -1 && lastSimData) {
                hoverIdx = -1;
                drawSimPanel(lastSimData);
            }
            return;
        }
        if (bi !== hoverIdx && lastSimData) {
            hoverIdx = bi;
            drawSimPanel(lastSimData);
        }
        const s = best.sim;
        const mins = ((s.step_s * simTotalSteps) / 60).toFixed(1);
        simHover.innerHTML = `<b style="color:${C.cyan}">${s.name}</b><br>${s.step_s}s/step (${s.speedup_vs_current.toFixed(1)}x · ~${mins} min/${simTotalSteps} steps)${s.note ? `<br><span style="color:${C.soft}">${s.note}</span>` : ""}`;
        simHover.style.display = "block";
        const boxW = simBox.clientWidth || 360;
        const leftPx = Math.max(6, Math.min(boxW - 236, best.x - 115));
        simHover.style.left = `${leftPx}px`;
        simHover.style.top = `${Math.max(-6, Math.min(88, my - 56))}px`;
    });
    simCv.addEventListener("mouseleave", () => {
        simHover.style.display = "none";
        if (hoverIdx !== -1 && lastSimData) {
            hoverIdx = -1;
            drawSimPanel(lastSimData);
        }
    });

    function drawSimPanel(data) {
        lastSimData = data;
        // Supersample canvas >= 3x so text stays razor-sharp even when ComfyUI zooms the node!
        const dpr = Math.max(3, (window.devicePixelRatio || 1) * 2);
        const cw = Math.max(260, simCv.clientWidth || 356);
        const ch = 100;
        if (simCv.width !== Math.round(cw * dpr) || simCv.height !== Math.round(ch * dpr)) {
            simCv.width = Math.round(cw * dpr);
            simCv.height = Math.round(ch * dpr);
        }
        const ctx = simCv.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cw, ch);

        const latest = data.latest || {};
        const lbl = data.backend_label || "ENTROPACK";
        simTitle.textContent = `${lbl} · LIVE SIMULATIONS`;
        if (data.has_breakdown === false) {
            simMeta.textContent = `${(latest.total_ms / 1000 || 0).toFixed(0)}s/step · Free RAM ${data.ram_avail_gb || 0}G`;
        } else {
            simMeta.textContent = `${data.target_bpp}b · Disk ${(Number(data.ssd_mb_s || 0) / 1000).toFixed(1)} GB/s · V:${latest.vram_hits || 0} R:${latest.ram_hits || 0}`;
        }

        // Left half: live layer latency sparkline; right half: crisp simulation line chart
        const split = Math.floor(cw * 0.36);
        const layers = data.layers || [];
        if (layers.length > 0) {
            const vals = layers.map((x) => x.total_ms);
            const ssdV = layers.map((x) => x.ssd_ms || 0);
            const maxL = Math.max(10, ...vals) * 1.18;
            const lx = (i) => 4 + (split - 12) * (layers.length === 1 ? 0.5 : i / (layers.length - 1));
            const ly = (v) => ch - 8 - (ch - 18) * (v / maxL);
            if (data.has_breakdown !== false) {
                ctx.beginPath();
                ctx.moveTo(lx(0), ch - 8);
                ssdV.forEach((v, i) => ctx.lineTo(lx(i), ly(v)));
                ctx.lineTo(lx(ssdV.length - 1), ch - 8);
                ctx.closePath();
                ctx.fillStyle = "rgba(255,154,107,0.28)";
                ctx.fill();
            }
            ctx.beginPath();
            vals.forEach((v, i) => (i === 0 ? ctx.moveTo(lx(i), ly(v)) : ctx.lineTo(lx(i), ly(v))));
            ctx.strokeStyle = C.cyan;
            ctx.lineWidth = 2;
            ctx.stroke();
            simSubL.textContent = `Layer ${(data.layer_idx || 0) + 1}: ${vals[vals.length - 1].toFixed(0)} ms` + (data.has_breakdown !== false ? " (shade=Disk)" : "");
        }

        const labelMap = {
            "Current (live)": "Now",
            "+ INT8+ConvRot v2": "+INT8",
            "Tier -> 2.3b": "2.3b",
            "Tier -> 2.0b": "2.0b",
            "+ REAP 50% prune": "Prune",
            "+ 100% RAM cache": "AllRAM",
            "+ RAM + INT8 v2": "RAM+I8",
            "DMD2 8 steps": "8st",
            "DMD2 6 steps": "6st",
            "Spark / Sparse": "Sparse",
            "Balanced Reuse": "Reuse",
        };
        const sims = data.sims || [];
        simPoints = [];
        simTotalSteps = data.total_steps || 8;
        if (sims.length > 0) {
            const x0 = split + 14;
            const xw = cw - x0 - 18;
            const maxS = Math.max(1, ...sims.map((s) => s.step_s)) * 1.15;
            const sx = (i) => x0 + xw * (sims.length === 1 ? 0.5 : i / (sims.length - 1));
            const sy = (v) => ch - 28 - (ch - 48) * (v / maxS);
            ctx.strokeStyle = C.line;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(x0 - 8, 4);
            ctx.lineTo(x0 - 8, ch - 22);
            ctx.stroke();
            ctx.beginPath();
            sims.forEach((s, i) => (i === 0 ? ctx.moveTo(sx(i), sy(s.step_s)) : ctx.lineTo(sx(i), sy(s.step_s))));
            ctx.strokeStyle = C.sky;
            ctx.lineWidth = 2.2;
            ctx.stroke();
            sims.forEach((s, i) => {
                const px = sx(i), py = sy(s.step_s);
                simPoints.push({ x: px, y: py, sim: s });
                if (i === hoverIdx) {
                    ctx.beginPath();
                    ctx.strokeStyle = "rgba(79,227,206,0.35)";
                    ctx.lineWidth = 1;
                    ctx.moveTo(px, 4);
                    ctx.lineTo(px, ch - 26);
                    ctx.stroke();
                    ctx.beginPath();
                    ctx.arc(px, py, 6.5, 0, Math.PI * 2);
                    ctx.fillStyle = "rgba(79,227,206,0.28)";
                    ctx.fill();
                }
                ctx.beginPath();
                ctx.arc(px, py, i === hoverIdx ? 4.4 : 3.5, 0, Math.PI * 2);
                ctx.fillStyle = i === 0 ? C.coral : C.cyan;
                ctx.fill();
                ctx.fillStyle = C.text;
                ctx.font = "600 9.5px system-ui, -apple-system, sans-serif";
                ctx.textAlign = "center";
                ctx.fillText(`${s.speedup_vs_current.toFixed(1)}x`, px, py - 8);
                ctx.fillStyle = C.muted;
                ctx.font = "9px system-ui, -apple-system, sans-serif";
                const short = labelMap[s.name] || s.name.replace(/^\+\s*/, "").replace(/\s*\(.*\)/, "").slice(0, 6);
                ctx.fillText(short, px, ch - 13);
                ctx.fillStyle = C.soft;
                ctx.fillText(`${s.step_s < 10 ? s.step_s.toFixed(1) : Math.round(s.step_s)}s`, px, ch - 3);
            });
            ctx.textAlign = "left";
        }

        if (data.has_breakdown === false) {
            simBar.innerHTML = `<div style="width:100%;background:${C.sky};opacity:0.45"></div>`;
        } else {
            const tot = Math.max(1, latest.total_ms || 1);
            const segs = [
                ["Disk read", latest.ssd_ms || 0, C.coral],
                ["RAM to GPU", latest.h2d_ms || 0, C.sky],
                ["Unpack weights", latest.decode_ms || 0, C.indigo],
                ["GPU math", latest.gemm_ms || 0, C.cyan],
                ["Attention / other", latest.other_ms || 0, "#334155"],
            ];
            simBar.innerHTML = segs
                .map(([n, ms, col]) => {
                    const pct = Math.max(0, Math.min(100, (ms / tot) * 100));
                    return pct > 0.5 ? `<div title="${n}: ${pct.toFixed(1)}%" style="width:${pct}%;background:${col}"></div>` : "";
                })
                .join("");
        }
        simTip.textContent = data.tip || "Collecting live samples…";
    }

    function drawSimIdle() {
        const dpr = Math.max(3, (window.devicePixelRatio || 1) * 2);
        const cw = Math.max(260, simCv.clientWidth || 356);
        const ch = 100;
        if (simCv.width !== Math.round(cw * dpr) || simCv.height !== Math.round(ch * dpr)) {
            simCv.width = Math.round(cw * dpr);
            simCv.height = Math.round(ch * dpr);
        }
        const ctx = simCv.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cw, ch);
        ctx.fillStyle = C.soft;
        ctx.font = "600 11px system-ui, -apple-system, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Live simulations armed", cw / 2, ch / 2 - 6);
        ctx.fillStyle = C.muted;
        ctx.font = "10px system-ui, -apple-system, sans-serif";
        ctx.fillText("Click Queue Prompt — charts appear from Layer 1", cw / 2, ch / 2 + 12);
        ctx.textAlign = "left";
        simSubL.textContent = "Waiting for Layer 1…";
        simMeta.textContent = "Ready";
        simBar.innerHTML = "";
        simTip.textContent = "Shows live step speed and hoverable speedup tips during sampling.";
        simPoints = [];
    }

    host.append(head, track, headline, subnote, canvas, foot, filmBox, simBox);

    let guess = null;
    let asked = "";
    let timer = 0;
    // Asks once per change of the settings, not once per picture on the screen.
    function askTime(plan, steps) {
        const key = [plan.modelName, plan.width, plan.height, plan.seconds, plan.fps, plan.batch, steps, plan.speedMode].join("|");
        if (key === asked) return;
        asked = key;
        guess = null;
        clearTimeout(timer);
        timer = setTimeout(async () => {
            try {
                const q = new URLSearchParams({ model: plan.modelName, width: plan.width, height: plan.height, seconds: plan.seconds, fps: plan.fps, batch: plan.batch, steps, speed_mode: plan.speedMode });
                const got = await (await api.fetchApi(`/magi2/estimate?${q}`)).json();
                if (key === asked) guess = got.seconds;
            } catch { /* the panel works without it */ }
        }, 300);
    }

    let state = { phase: "idle", cur: 0, total: 0, step: 0, steps: 0, layer: 0, elapsed_s: null, eta_s: null, vram_cur_gb: null, vram_peak_gb: null };
    let raf = 0;
    let lastDraw = 0;
    let alive = true;
    let visible = true;

    function draw(now) {
        raf = 0;
        if (!alive || !visible || !host.isConnected || document.hidden) return;
        const plan = readPlan(node);
        const running = state.phase === "start" || state.phase === "running";
        if (running || !still()) {
            raf = requestAnimationFrame(draw);
        }
        if (now - lastDraw < 65) return;
        lastDraw = now;

        const { frames, vTok, aLat } = estimateTokens(plan.width, plan.height, plan.seconds, plan.fps);
        const steps = running || state.phase === "done" ? Math.max(1, state.steps || plan.steps) : plan.steps;
        const pct = state.total > 0 ? Math.min(100, (state.cur / state.total) * 100) : 0;
        bar.style.width = state.phase === "done" ? "100%" : `${pct.toFixed(1)}%`;

        if (state.phase === "running") {
            badge.style.color = C.cyan;
            badge.textContent = `STEP ${state.step}/${steps} · L${state.layer}/40`;
            headline.textContent = `Denoising step ${state.step} of ${steps} · layer ${state.layer}/40`;
            subnote.textContent = `${plan.speedMode} · elapsed ${fmtSec(state.elapsed_s)} · ETA ${fmtSec(state.eta_s)}`;
        } else if (state.phase === "start") {
            badge.style.color = C.sky;
            badge.textContent = "STARTING";
            headline.textContent = `Preparing ${steps} steps · 40 layers`;
            subnote.textContent = `${plan.modelName || "MAGI-2"} · ${plan.speedMode}`;
        } else if (state.phase === "done") {
            badge.style.color = C.cyan;
            badge.textContent = `DONE · ${fmtSec(state.elapsed_s)}`;
            headline.textContent = `Finished ${steps} steps in ${fmtSec(state.elapsed_s)}`;
            subnote.textContent = `${plan.width}×${plan.height} · ${plan.seconds}s @ ${plan.fps} fps = ${frames} frames · ${plan.speedMode}`;
        } else {
            badge.style.color = C.sky;
            badge.textContent = "PLAN VIEW";
            askTime(plan, steps);
            headline.textContent = `${plan.width}×${plan.height} · ${plan.seconds}s @ ${plan.fps} fps = ${frames} frames · ${steps} steps${guess ? ` · about ${fmtSec(guess)}` : ""}`;
            subnote.textContent = `${plan.modelName || "MAGI-2"} · ${plan.speedMode} · ~${(vTok / 1000).toFixed(1)}k vid + ${aLat} aud tokens`;
        }

        const W = Math.max(280, canvas.clientWidth);
        const H = 166;
        const dpr = Math.max(2, window.devicePixelRatio || 1);
        if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
            canvas.width = Math.round(W * dpr);
            canvas.height = Math.round(H * dpr);
        }
        const ctx = canvas.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, W, H);

        // Card 1: 40-Layer Architecture & Live Stream Strip
        roundRect(ctx, 0, 0, W, 58, 10);
        ctx.fillStyle = C.card;
        ctx.fill();
        ctx.strokeStyle = C.line;
        ctx.lineWidth = 1;
        ctx.stroke();

        ctx.font = "600 10px system-ui";
        ctx.fillStyle = C.soft;
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText("40 LAYERS  ·  first and last two dense, the rest MoE", 10, 14);

        const padX = 10;
        const gap = 2;
        const pillW = (W - padX * 2 - gap * 39) / 40;
        const pillY = 26;
        const pillH = 20;
        const cachedMode = plan.speedMode !== "Exact";
        const idleIdx = still() ? -1 : Math.floor((now / 140) % 40);

        for (let i = 0; i < 40; i++) {
            const x = padX + i * (pillW + gap);
            const isDense = DENSE_LAYERS.has(i);
            let fill = C.track;
            if (state.phase === "done") {
                fill = isDense ? C.sky : C.cyan;
            } else if (state.phase === "running") {
                const active = state.layer - 1;
                if (i < active) fill = isDense ? C.sky : C.cyan;
                else if (i === active) fill = "#ffffff";
                else fill = isDense ? "#233658" : C.track;
            } else {
                if (isDense) fill = C.sky;
                else if (i === idleIdx) fill = C.indigo;
                else if (cachedMode && i % 2 === 1) fill = "#2b2f45";
            }
            ctx.fillStyle = fill;
            roundRect(ctx, x, pillY, Math.max(2, pillW), pillH, 2);
            ctx.fill();
        }

        // Card 2: Shifted Euler Schedule (Video vs Audio)
        const c2Y = 66;
        const c2H = 98;
        roundRect(ctx, 0, c2Y, W, c2H, 10);
        ctx.fillStyle = C.card;
        ctx.fill();
        ctx.strokeStyle = C.line;
        ctx.stroke();

        ctx.font = "600 10px system-ui";
        ctx.fillStyle = C.soft;
        ctx.fillText("SHIFTED EULER SCHEDULE", 10, c2Y + 13);
        ctx.textAlign = "right";
        ctx.fillStyle = C.cyan;
        ctx.fillText(`● video s=${plan.vShift.toFixed(1)}`, W - 92, c2Y + 13);
        ctx.fillStyle = C.coral;
        ctx.fillText(`● audio s=${plan.aShift.toFixed(1)}`, W - 10, c2Y + 13);

        const pX0 = 14;
        const pY0 = c2Y + 26;
        const pW = W - 28;
        const pH = 52;

        // Grid baseline
        ctx.strokeStyle = C.track;
        ctx.lineWidth = 1;
        for (let g = 0; g <= 2; g++) {
            const gy = pY0 + (pH * g) / 2;
            ctx.beginPath();
            ctx.moveTo(pX0, gy);
            ctx.lineTo(pX0 + pW, gy);
            ctx.stroke();
        }

        const plotCurve = (shift, color, filledSteps) => {
            ctx.strokeStyle = color;
            ctx.lineWidth = 1.6;
            ctx.beginPath();
            for (let k = 0; k <= 40; k++) {
                const frac = k / 40;
                const u = 1 - frac;
                const t = shiftCurve(u, shift);
                const x = pX0 + frac * pW;
                const y = pY0 + (1 - t) * pH;
                if (k === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
            }
            ctx.stroke();

            for (let s = 0; s <= steps; s++) {
                const frac = s / steps;
                const t = shiftCurve(1 - frac, shift);
                const x = pX0 + frac * pW;
                const y = pY0 + (1 - t) * pH;
                ctx.beginPath();
                ctx.arc(x, y, s === filledSteps && running ? 4 : 2.6, 0, Math.PI * 2);
                ctx.fillStyle = s <= filledSteps ? color : C.back;
                ctx.fill();
                ctx.strokeStyle = color;
                ctx.lineWidth = 1.2;
                ctx.stroke();
            }
        };

        const doneSteps = state.phase === "done" ? steps : running ? Math.max(0, state.step - 1) : -1;
        plotCurve(plan.vShift, C.cyan, doneSteps);
        plotCurve(plan.aShift, C.coral, doneSteps);

        ctx.textAlign = "left";
        ctx.fillStyle = C.muted;
        ctx.font = "10px system-ui";
        ctx.fillText("t = 1.0 (noise)", pX0, c2Y + c2H - 9);
        ctx.textAlign = "right";
        ctx.fillText("t = 0.0 (clean)", pX0 + pW, c2Y + c2H - 9);

        // Footer
        const f = state.phase === "idle" ? null : state.fit;
        footLeft.title = f ? "What the sampler chose for this video and this computer" : "";
        if (f) footLeft.textContent = `${f.auto ? "Auto" : "Manual"}: ${Math.round(f.vram_cache_gb)} GB on card · ${Math.round(f.ram_cache_gb)} GB RAM · ${f.experts_per_batch} experts`;
        else footLeft.textContent = cachedMode ? "Amber slots = step-cacheable MoE" : "Full exact MoE on every step";
        if (state.vram_cur_gb != null) {
            footRight.textContent = `VRAM ${state.vram_cur_gb.toFixed(1)} / ${state.vram_peak_gb.toFixed(1)} GiB`;
        } else {
            footRight.textContent = plan.batch > 1 ? `${plan.batch} clips · shared SSD read` : "1 clip";
        }
    }

    const wake = () => {
        if (!raf && alive && visible) raf = requestAnimationFrame(draw);
    };

    return {
        host,
        wake,
        show(v) {
            visible = Boolean(v);
            host.style.display = visible ? "" : "none";
            if (visible) wake();
            else if (raf) {
                cancelAnimationFrame(raf);
                raf = 0;
            }
        },
        filmHeight: () => (filmBox.style.display === "none" ? 0 : FILM_HEIGHT),
        simHeight: () => (simBox.style.display === "none" ? 0 : SIM_HEIGHT),
        showSim(on) {
            if (!on) {
                simBox.style.display = "none";
                simHover.style.display = "none";
                return;
            }
            if (simBox.style.display === "none") {
                simBox.style.display = "";
                if (!simPoints.length) drawSimIdle();
            }
        },
        receive(detail) {
            let resized = false;
            if (detail.film) {
                if (filmBox.style.display === "none") resized = true;
                film.src = detail.film;
                filmNote.textContent = detail.film_sharp
                    ? `Preview after step ${detail.film_step}`
                    : `Rough preview after step ${detail.film_step}. For a sharp one, run download_models.py --preview`;
                filmBox.style.display = "";
                if (!detail.entropack_sim) return resized;
            }
            if (detail.entropack_sim) {
                if (simBox.style.display === "none") resized = true;
                simBox.style.display = "";
                drawSimPanel(detail.entropack_sim);
                return resized;
            }
            state = { ...state, ...detail };
            if (state.phase === "done") asked = "";
            wake();
            return resized;
        },
        reset() {
            asked = "";
            const simOn = Boolean(widgetValue(node, "show_simulations", false));
            if (!simOn) simBox.style.display = "none";
            else drawSimIdle();
            state = { ...state, phase: "idle", cur: 0, step: 0, layer: 0, eta_s: null };
            wake();
        },
        start() {
            alive = true;
            wake();
        },
        stop() {
            alive = false;
            if (raf) {
                cancelAnimationFrame(raf);
                raf = 0;
            }
        },
    };
}

app.registerExtension({
    name: "MAGI2.LiveMonitor",
    beforeRegisterNodeDef(type, data) {
        if (data.name !== "MAGI2Sampler") return;
        const origCreated = type.prototype.onNodeCreated;
        type.prototype.onNodeCreated = function () {
            const res = origCreated ? origCreated.apply(this, arguments) : undefined;
            const toggle = this.widgets?.find((w) => w.name === "live_metrics");
            const simToggle = this.widgets?.find((w) => w.name === "show_simulations");
            if (!toggle) return res;

            const panel = createPanel(this);
            const height = () => (toggle.value ? PANEL_HEIGHT + panel.filmHeight() + panel.simHeight() : 0);
            const domWidget = this.addDOMWidget("magi2_monitor", "div", panel.host, {
                serialize: false,
                hideOnZoom: false,
                getMinHeight: height,
                getMaxHeight: height,
            });
            domWidget.computeSize = () => (toggle.value ? [380, height()] : [0, -4]);

            const sync = () => {
                panel.show(Boolean(toggle.value));
                panel.showSim(Boolean(toggle.value && simToggle?.value));
                domWidget.hidden = !toggle.value;
                const size = this.computeSize();
                this.setSize([Math.max(this.size?.[0] || 0, size[0], toggle.value ? 390 : 0), size[1]]);
                this.setDirtyCanvas?.(true, true);
            };

            for (const w of this.widgets) {
                const prev = w.callback;
                w.callback = function (...args) {
                    const v = prev ? prev.apply(this, args) : undefined;
                    queueMicrotask(w.name === "live_metrics" || w.name === "show_simulations" ? sync : panel.wake);
                    return v;
                };
            }

            const receive = ({ detail }) => {
                if (toggle.value && String(detail?.node) === String(this.id)) {
                    if (panel.receive(detail)) sync();
                }
            };
            const stopped = () => panel.reset();
            const events = [
                ["magi2-live-monitor", receive],
                ["execution_interrupted", stopped],
                ["execution_error", stopped],
            ];

            const origAdded = this.onAdded;
            const origRemoved = this.onRemoved;
            const origConn = this.onConnectionsChange;
            const origCfg = this.onConfigure;

            this.onAdded = function (...args) {
                for (const [ev, fn] of events) api.addEventListener(ev, fn);
                panel.start();
                queueMicrotask(sync);
                return origAdded ? origAdded.apply(this, args) : undefined;
            };
            this.onRemoved = function (...args) {
                for (const [ev, fn] of events) api.removeEventListener(ev, fn);
                panel.stop();
                return origRemoved ? origRemoved.apply(this, args) : undefined;
            };
            this.onConnectionsChange = function (...args) {
                const v = origConn ? origConn.apply(this, args) : undefined;
                queueMicrotask(panel.wake);
                return v;
            };
            this.onConfigure = function (...args) {
                const v = origCfg ? origCfg.apply(this, args) : undefined;
                queueMicrotask(sync);
                return v;
            };

            sync();
            return res;
        };
    },
});
