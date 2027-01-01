import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// TARA-H3 / H3-Hourglass palette matching web/magi2_monitor.js
const C = {
  bg: "#0b1020",
  panel: "#111a31",
  border: "#293854",
  text: "#e6edf7",
  muted: "#8ea0bd",
  teal: "#4fe3ce",
  cyan: "#5fc3f0",
  indigo: "#7f93ff",
  amber: "#ff9a6b",
};

function makeStyle() {
  if (document.getElementById("magi2-advisor-style")) return;
  const st = document.createElement("style");
  st.id = "magi2-advisor-style";
  st.textContent = `
    .m2a-card {
      background: ${C.bg};
      border: 1px solid ${C.border};
      border-radius: 10px;
      padding: 10px 11px;
      color: ${C.text};
      font: 11.5px/1.38 ui-sans-serif, system-ui, -apple-system, sans-serif;
      box-sizing: border-box;
      width: 100%;
    }
    .m2a-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 8px; }
    .m2a-title { font-weight: 700; letter-spacing: 0.04em; font-size: 11px; color: ${C.cyan}; text-transform: uppercase; }
    .m2a-pill { font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 999px; border: 1px solid ${C.border}; background: ${C.panel}; white-space: nowrap; }
    .m2a-pill.ram { color: ${C.teal}; border-color: rgba(79,227,206,0.45); }
    .m2a-pill.hyb { color: ${C.cyan}; border-color: rgba(95,195,240,0.45); }
    .m2a-pill.str { color: ${C.amber}; border-color: rgba(255,154,107,0.45); }
    .m2a-hw { background: ${C.panel}; border: 1px solid ${C.border}; border-radius: 7px; padding: 6px 8px; margin-bottom: 7px; color: ${C.muted}; font-size: 11px; }
    .m2a-hw b { color: ${C.text}; font-weight: 600; }
    .m2a-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; margin-bottom: 7px; }
    .m2a-kv { background: ${C.panel}; border: 1px solid ${C.border}; border-radius: 6px; padding: 4px 7px; }
    .m2a-kv .k { font-size: 9.5px; color: ${C.muted}; text-transform: uppercase; letter-spacing: 0.04em; }
    .m2a-kv .v { font-size: 11.5px; font-weight: 600; color: ${C.text}; margin-top: 1px; }
    .m2a-cmd { font: 10.5px/1.3 ui-monospace, SFMono-Regular, Menlo, monospace; background: #070b16; border: 1px solid ${C.border}; border-radius: 6px; padding: 5px 7px; color: ${C.teal}; word-break: break-all; margin-bottom: 7px; }
    .m2a-warn { background: rgba(255,154,107,0.10); border: 1px solid rgba(255,154,107,0.40); color: #ffd4bf; border-radius: 6px; padding: 5px 7px; font-size: 10.5px; margin-bottom: 7px; }
    .m2a-actions { display: flex; gap: 6px; align-items: center; }
    .m2a-btn { flex: 1; border: 1px solid ${C.border}; border-radius: 6px; padding: 6px 8px; cursor: pointer; font-weight: 600; font-size: 11px; color: ${C.bg}; background: linear-gradient(90deg, ${C.teal}, ${C.cyan}); }
    .m2a-btn.sec { flex: 0 0 auto; white-space: nowrap; color: ${C.text}; background: ${C.panel}; }
    .m2a-btn:hover { filter: brightness(1.08); }
    .m2a-btn:disabled { opacity: 0.55; cursor: default; filter: none; }
    .m2a-btn svg { width: 12px; height: 12px; vertical-align: -2px; margin-right: 4px; }
    .m2a-time { background: ${C.panel}; border: 1px solid ${C.border}; border-radius: 7px; padding: 7px 8px; margin-bottom: 7px; font-size: 11px; color: ${C.muted}; }
    .m2a-time .big { font-size: 17px; font-weight: 700; color: ${C.teal}; }
    .m2a-time .row { display: flex; justify-content: space-between; margin-top: 2px; }
    .m2a-time .row b { color: ${C.text}; font-weight: 600; }
    .m2a-status { margin-top: 5px; font-size: 10px; color: ${C.muted}; min-height: 13px; }
  `;
  document.head.appendChild(st);
}

function setWidget(node, name, value) {
  if (!node?.widgets || value === undefined || value === null) return false;
  const w = node.widgets.find((item) => item.name === name);
  if (!w) return false;
  if (w.options?.values && !w.options.values.includes(value)) return false;
  w.value = value;
  if (typeof w.callback === "function") {
    try { w.callback(value); } catch (_) { /* ignore widget callback errors */ }
  }
  return true;
}

const COPY_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
  '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';

function duration(seconds) {
  const s = Math.round(seconds || 0);
  if (s < 90) return `${s} s`;
  return s < 600 ? `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s` : `${Math.round(s / 60)} min`;
}

function widgetValue(type, name) {
  const n = (app?.graph?._nodes || []).find((x) => x.type === type && x.mode !== 2 && x.mode !== 4);
  return n?.widgets?.find((w) => w.name === name)?.value;
}

// The nodes worth sharing. Folder fields are left out: they can show the user's name.
const SHARED = [
  ["MAGI2LoadModel", "Model", ["model", "ram_gb", "vram_preset", "entropack_compute"], ["vram_cache_gb", "experts_per_batch", "token_chunk"]],
  ["MAGI2W4A8LoadLoRA", "LoRA", ["lora", "strength", "skip_layers"]],
  ["MAGI2EmptyLatent", "Video", ["width", "height", "seconds", "fps", "batch_size"]],
  ["MAGI2Sampler", "Sampler", ["steps", "sampler_name", "scheduler", "speed_mode", "top_k", "video_shift", "audio_shift", "attention_backend", "spark_warmup", "grow"]],
  ["MAGI2Decode", "Decode", ["tile_size"]],
];

function settingsText() {
  const lines = [];
  for (const [type, label, names, manual] of SHARED) {
    for (const n of app?.graph?._nodes || []) {
      if (n.type !== type || n.mode === 2 || n.mode === 4) continue;
      const get = (name) => n.widgets?.find((w) => w.name === name)?.value;
      const all = manual && get("vram_preset") === "Manual" ? [...names, ...manual] : names;
      const values = all.filter((name) => get(name) !== undefined).map((name) => `${name} ${String(get(name)).split(/[\\/]/).pop()}`);
      lines.push(`${label}: ${values.join(", ")}`);
    }
  }
  return lines.length ? lines : ["No MAGI-2 nodes on the canvas"];
}

function shareText(data) {
  const hw = data.hardware || {}, rec = data.recommendation || {}, est = rec.estimate, speed = rec.speed || {};
  const lines = ["MAGI-2 Hardware Advisor", "", `PC: ${hw.gpu_name} (${hw.vram_gb} GB), ${hw.ram_total_gb} GB RAM`];
  if (speed.disk_gb_s) lines.push(`Speed: disk ${speed.disk_gb_s} GB/s, card ${speed.card_tflops ?? "?"} TFLOPS`);
  const epCompute = rec.quant_key?.startsWith("entropack") && rec.entropack_compute ? `, entropack_compute ${rec.entropack_compute}` : "";
  lines.push("", "My settings", ...settingsText(), "", "Suggested",
    `Model: ${rec.quant_label}, ram_gb 0 (automatic), vram_preset ${rec.vram_preset}${epCompute}`,
    `Sampler: ${rec.steps} steps ${rec.use_dmd2_lora ? "with the DMD2 LoRA (8 without)" : "(no LoRA needed)"}, attention ${rec.attention_backend}`,
    `Decode: tile_size ${rec.tile_size}`);
  if (est) {
    lines.push("", `Time for ${rec.width}x${rec.height}, ${rec.video_seconds} s at ${rec.fps} fps: about ${duration(est.seconds)} (${est.from_runs ? "from my runs" : est.measured ? "estimate" : "rough estimate"})`,
      `Memory on the card: about ${est.vram_needed_gb} GB${est.fits ? "" : " (does not fit)"}`);
  }
  if (rec.warnings?.length) lines.push("", "Notes", ...rec.warnings.map((w) => `- ${w}`));
  return lines.join("\n");
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {  // a page that is not on localhost or https has no clipboard
    const area = document.createElement("textarea");
    area.value = text;
    area.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(area);
    area.select();
    const done = document.execCommand("copy");
    area.remove();
    return done;
  }
}

// Few steps only work with a distillation LoRA, so follow the model wire back to look for one.
function hasLora(node) {
  let cur = node;
  for (let i = 0; cur && i < 12; i++) {
    const slot = cur.inputs?.findIndex((x) => x.name === "model") ?? -1;
    cur = slot >= 0 ? cur.getInputNode?.(slot) : null;
    if (cur?.type === "MAGI2W4A8LoadLoRA" && cur.mode !== 2 && cur.mode !== 4) return true;
  }
  return false;
}

function applyRecommendationToGraph(rec) {
  const nodes = app?.graph?._nodes || [];
  let touched = 0;
  for (const n of nodes) {
    let changed = false;
    if (n.type === "MAGI2LoadModel") {
      changed = setWidget(n, "ram_gb", 0) || changed;  // automatic: the free RAM changes between runs
      changed = setWidget(n, "vram_preset", rec.vram_preset) || changed;
      changed = setWidget(n, "vram_cache_gb", rec.vram_cache_gb) || changed;
      changed = setWidget(n, "experts_per_batch", rec.experts_per_batch) || changed;
      changed = setWidget(n, "token_chunk", rec.token_chunk) || changed;
      changed = setWidget(n, "prefetch", rec.prefetch) || changed;
      changed = setWidget(n, "fast_grouped_mm", rec.fast_grouped_mm) || changed;
      changed = setWidget(n, "direct_io", rec.direct_io) || changed;
      if (rec.entropack_compute) {
        changed = setWidget(n, "entropack_compute", rec.entropack_compute) || changed;
      }
    } else if (n.type === "MAGI2EmptyLatent") {
      changed = setWidget(n, "width", rec.width) || changed;
      changed = setWidget(n, "height", rec.height) || changed;
      changed = setWidget(n, "seconds", rec.video_seconds) || changed;
      changed = setWidget(n, "fps", rec.fps) || changed;
    } else if (n.type === "MAGI2Sampler") {
      changed = setWidget(n, "steps", hasLora(n) ? rec.steps : 8) || changed;
      changed = setWidget(n, "attention_backend", rec.attention_backend) || changed;
      changed = setWidget(n, "video_shift", rec.video_shift) || changed;
      changed = setWidget(n, "audio_shift", rec.audio_shift) || changed;
    } else if (["MAGI2Decode", "MAGI2W4A8Decode", "MAGI2W4A8DecodeBatch"].includes(n.type)) {
      changed = setWidget(n, "tile_size", rec.tile_size) || changed;
    } else if (n.type === "MAGI2W4A8BlockSwap") {
      changed = setWidget(n, "vram_preset", rec.vram_preset) || changed;
      changed = setWidget(n, "ram_cache_gb", rec.ram_gb) || changed;
      changed = setWidget(n, "vram_cache_gb", rec.vram_cache_gb) || changed;
      changed = setWidget(n, "experts_per_batch", rec.experts_per_batch) || changed;
      changed = setWidget(n, "token_chunk", rec.token_chunk) || changed;
      changed = setWidget(n, "prefetch", rec.prefetch) || changed;
      changed = setWidget(n, "fast_grouped_mm", rec.fast_grouped_mm) || changed;
      changed = setWidget(n, "direct_io", rec.direct_io) || changed;
    } else if (n.type === "MAGI2W4A8Sampler") {
      changed = setWidget(n, "width", rec.width) || changed;
      changed = setWidget(n, "height", rec.height) || changed;
      changed = setWidget(n, "steps", hasLora(n) ? rec.steps : 8) || changed;
      changed = setWidget(n, "attention_backend", rec.attention_backend) || changed;
      changed = setWidget(n, "video_shift", rec.video_shift) || changed;
      changed = setWidget(n, "audio_shift", rec.audio_shift) || changed;
    }
    if (changed) {
      touched += 1;
      n.setDirtyCanvas?.(true, true);
    }
  }
  app.graph?.setDirtyCanvas?.(true, true);
  return touched;
}

app.registerExtension({
  name: "magi2.hardware_advisor",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "MAGI2HardwareAdvisor") return;
    makeStyle();

    const origCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function (...args) {
      const res = origCreated?.apply(this, args);
      const node = this;
      let latestRec = null;
      let latestData = null;

      const root = document.createElement("div");
      root.className = "m2a-card";
      root.innerHTML = `
        <div class="m2a-top">
          <div class="m2a-title">MAGI-2 · Hardware Advisor</div>
          <div class="m2a-pill hyb" data-role="pill">Detecting…</div>
        </div>
        <div class="m2a-hw" data-role="hw">Scanning GPU, RAM, disk, and models…</div>
        <div class="m2a-time" data-role="time" style="display:none"></div>
        <div class="m2a-grid" data-role="grid"></div>
        <div class="m2a-cmd" data-role="cmd"></div>
        <div class="m2a-warn" data-role="warn" style="display:none"></div>
        <div class="m2a-actions">
          <button class="m2a-btn" data-role="apply" type="button">Apply to MAGI-2 Nodes</button>
          <button class="m2a-btn sec" data-role="copy" type="button" title="Copy my settings and the suggestion as text">${COPY_ICON}Copy</button>
          <button class="m2a-btn sec" data-role="refresh" type="button">Refresh</button>
        </div>
        <div class="m2a-actions" style="margin-top:6px">
          <button class="m2a-btn sec" style="flex:1" data-role="measure" type="button" title="Reads part of the model files and runs a short test on the card. About 5 seconds, nothing is written to the model.">Measure Speed</button>
        </div>
        <div class="m2a-status" data-role="status"></div>
      `;

      const elPill = root.querySelector('[data-role="pill"]');
      const elHw = root.querySelector('[data-role="hw"]');
      const elTime = root.querySelector('[data-role="time"]');
      const elMeasure = root.querySelector('[data-role="measure"]');
      const elGrid = root.querySelector('[data-role="grid"]');
      const elCmd = root.querySelector('[data-role="cmd"]');
      const elWarn = root.querySelector('[data-role="warn"]');
      const elStatus = root.querySelector('[data-role="status"]');

      const getVal = (name, fallback) => {
        const w = node.widgets?.find((x) => x.name === name);
        return w ? w.value : fallback;
      };

      const render = (data) => {
        const hw = data.hardware || {};
        const rec = data.recommendation || {};
        latestRec = rec;
        latestData = data;

        elPill.textContent = rec.storage_mode || "—";
        elPill.className = "m2a-pill " + (rec.storage_short === "ALL_RAM" ? "ram" : rec.storage_short === "HYBRID" ? "hyb" : "str");

        const badge = rec.model_installed ? "Installed" : "Not downloaded";
        elHw.innerHTML =
          `<b>${hw.gpu_name || "GPU"}</b> · <b>${hw.vram_gb ?? 0} GiB</b> VRAM | ` +
          `<b>${hw.ram_total_gb ?? 0} GiB</b> RAM | <b>${hw.disk_free_gb ?? 0} GiB</b> free<br>` +
          `Quant: <b>${rec.quant_label || "—"}</b> (${badge})<br>` +
          (rec.speed?.disk_gb_s
            ? `Speed: disk <b>${rec.speed.disk_gb_s} GB/s</b> · card <b>${rec.speed.card_tflops ?? "?"} TFLOPS</b>`
            : "Speed: not measured yet");

        const est = rec.estimate;
        elTime.style.display = est ? "block" : "none";
        if (est) {
          const kind = est.from_runs ? "from your runs" : est.measured ? "estimate" : "rough estimate, press Measure Speed";
          const row = (k, v) => `<div class="row"><span>${k}</span><b>${v}</b></div>`;
          const others = (rec.estimates || []).filter((o) => o.attention !== est.attention);
          elTime.innerHTML =
            `<span class="big">≈ ${duration(est.seconds)}</span> ${kind}` +
            row("Video", `${rec.width}×${rec.height}, ${rec.video_seconds} s at ${rec.fps} fps, ${est.steps} steps`) +
            row("One step", duration(est.step)) +
            row("Reading the model, per step", duration(est.reading)) +
            row("Memory on the card", `${est.vram_needed_gb} GB${est.fits ? "" : ", does not fit"}`) +
            row("Longest at this size", `${est.longest_seconds} s`) +
            others.map((o) => row(`With ${o.attention}`, `≈ ${duration(o.seconds)}`)).join("");
        }

        const kvs = [
          ["ram_gb", `0 (automatic, ${rec.ram_gb ?? 0} GB now)`],
          ["vram_preset", rec.vram_preset === "Manual" ? `Manual (${rec.vram_cache_gb}G)` : rec.vram_preset],
          ["attention", rec.attention_backend || "Mamad Attention"],
          ["tile_size", (rec.tile_size ?? -1) < 0 ? "automatic" : String(rec.tile_size)],
          ["resolution", `${rec.width}×${rec.height}`],
          ["steps", rec.use_dmd2_lora ? `${rec.steps} with the DMD2 LoRA, 8 without` : `${rec.steps}, no LoRA needed`],
        ];
        if (rec.quant_key?.startsWith("entropack") && rec.entropack_compute) {
          kvs.push(["entropack_compute", rec.entropack_compute]);
        }
        elGrid.innerHTML = kvs.map(([k, v]) => `<div class="m2a-kv"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
        elCmd.textContent = rec.download_cmd || "";

        if (rec.warnings?.length) {
          elWarn.style.display = "block";
          elWarn.innerHTML = rec.warnings.map((w) => `• ${w}`).join("<br>");
        } else {
          elWarn.style.display = "none";
          elWarn.textContent = "";
        }
        node.setSize([Math.max(node.size[0] || 380, 380), Math.max(node.size[1] || 420, 420)]);
        node.setDirtyCanvas?.(true, true);
      };

      const samplerSteps = () => widgetValue("MAGI2Sampler", "steps") || widgetValue("MAGI2W4A8Sampler", "steps") || 0;
      let requestedSteps, requestId = 0;
      const fetchAdvice = async () => {
        const id = ++requestId;
        requestedSteps = samplerSteps();
        elStatus.textContent = "Checking hardware…";
        const qs = new URLSearchParams({
          goal: String(getVal("goal", "Balanced (Recommended)")),
          model_choice: String(getVal("model_choice", "Auto (Recommend Best)")),
          override_vram_gb: String(getVal("override_vram_gb", 0)),
          override_ram_gb: String(getVal("override_ram_gb", 0)),
          width: String(getVal("width", 0)),
          height: String(getVal("height", 0)),
          seconds: String(getVal("seconds", 0) || widgetValue("MAGI2EmptyLatent", "seconds") || 0),
          fps: String(getVal("fps", 0) || widgetValue("MAGI2EmptyLatent", "fps") || 0),
          steps: String(requestedSteps),
        });
        try {
          const resp = await api.fetchApi(`/magi2/hardware_advisor?${qs.toString()}`);
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          if (id !== requestId) return;
          render(data);
          elStatus.textContent = "Updated.";
        } catch (err) {
          if (id !== requestId) return;
          elStatus.textContent = `Could not query advisor: ${err}`;
        }
      };

      root.querySelector('[data-role="apply"]').addEventListener("click", () => {
        if (!latestRec) return;
        const count = applyRecommendationToGraph(latestRec);
        elStatus.textContent = count > 0
          ? `Applied recommended settings to ${count} MAGI-2 node(s).`
          : "No MAGI-2 nodes found on the canvas to update.";
      });
      root.querySelector('[data-role="refresh"]').addEventListener("click", fetchAdvice);
      root.querySelector('[data-role="copy"]').addEventListener("click", async () => {
        if (!latestData) return;
        elStatus.textContent = (await copyText(shareText(latestData))) ? "Copied." : "The browser did not allow copying.";
      });
      elMeasure.addEventListener("click", async () => {
        elMeasure.disabled = true;
        elStatus.textContent = "Measuring the disk and the card…";
        let message = "Speed measured.";
        try {
          const resp = await api.fetchApi(`/magi2/measure_speed?folder=${encodeURIComponent(latestRec?.quant_folder || "")}`, { method: "POST" });
          const row = await resp.json();
          if (row.error) message = row.error;
          else await fetchAdvice();
        } catch (err) {
          message = `Could not measure: ${err}`;
        }
        elStatus.textContent = message;
        elMeasure.disabled = false;
      });

      node.addDOMWidget("advisor_panel", "html", root, {
        serialize: false,
        hideOnZoom: false,
      });

      for (const wname of ["goal", "model_choice", "override_vram_gb", "override_ram_gb", "width", "height", "seconds", "fps"]) {
        const w = node.widgets?.find((x) => x.name === wname);
        if (!w) continue;
        const origCb = w.callback;
        w.callback = function (...cbArgs) {
          const r = origCb?.apply(this, cbArgs);
          fetchAdvice();
          return r;
        };
      }

      // Apply can switch from 6 to 8 steps without a LoRA. Also catch edits
      // made directly on the sampler and workflows loaded after this panel.
      const draw = node.onDrawForeground;
      let refreshTimer = setTimeout(fetchAdvice, 150);
      node.onDrawForeground = function (...drawArgs) {
        const steps = samplerSteps();
        if (steps !== requestedSteps) {
          requestedSteps = steps;
          clearTimeout(refreshTimer);
          refreshTimer = setTimeout(fetchAdvice, 250);
        }
        return draw?.apply(this, drawArgs);
      };
      return res;
    };
  },
});
