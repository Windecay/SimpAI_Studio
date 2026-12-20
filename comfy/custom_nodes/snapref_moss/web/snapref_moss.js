// SnapRef Moss (the simple node) front end: a "reference card" panel in the node.
// - Up to four picture slots in two columns, each with upload, removal and its own Weight.
// - The raw filename combos and the number widgets are hidden (they still hold and save the values).
// - Strength and Fidelity are sliders in the same panel; adapter stays a normal widget.
// - A picture pasted or dropped anywhere on the node goes to the first free slot.
// - GET /snapref_moss/status tells the panel what would silently change a run (no adapter file, no background
//   removal); the panel says so before the run instead of after.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE = "SnapRefMoss";
const MAX_REFERENCES = 4;
const NONE = "none";
const PANEL_MIN = 392;   // smallest panel height (px) with one row of cards; the panel grows with the node
const ROW = 236;         // extra height per further row of cards
const HIDDEN = ["strength", "fidelity", "upload", "image_upload"];
for (let i = 1; i <= MAX_REFERENCES; i++) HIDDEN.push(`reference_${i}`, `weight_${i}`);

async function uploadFile(file) {
  const body = new FormData();
  body.append("image", file);
  body.append("type", "input");
  const resp = await api.fetchApi("/upload/image", { method: "POST", body });
  if (resp.status !== 200) throw new Error(`SnapRef Moss: upload failed (${resp.status})`);
  const data = await resp.json();
  return data.subfolder ? `${data.subfolder}/${data.name}` : data.name;
}

// What a drop carries: a local image file, or an image dragged from ComfyUI itself (queue, assets panel, another
// node's preview), which arrives as a same-origin URL rather than a file. Synchronous: the DataTransfer is emptied
// once the event has been handled.
function transferSource(dt) {
  const file = Array.from(dt?.files || []).find((f) => f?.type?.startsWith("image/"));
  if (file) return { file };
  const uri = (dt?.getData?.("text/uri-list") || "").split(/\r?\n/).find((l) => l && !l.startsWith("#"));
  if (!uri) return null;
  let url;
  try { url = new URL(uri, location.href); } catch { return null; }
  return url.origin === location.origin ? { url } : null;
}

async function resolveImage(source) {
  if (!source) return null;
  if (source.file) return source.file;
  try {
    const resp = await fetch(source.url);
    if (!resp.ok) return null;
    const blob = await resp.blob();
    if (!blob.type.startsWith("image/")) return null;
    const name = source.url.searchParams.get("filename") || source.url.pathname.split("/").pop() || "image.png";
    return new File([blob], name, { type: blob.type });
  } catch { return null; }
}

// Slot (0-based) for a picture pasted or dropped on the node outside the cards: the first empty shown slot, else
// one more slot while there is room, else the first slot.
export function pickSlot(filled, shown, max) {
  const empty = filled.slice(0, shown).findIndex((f) => !f);
  if (empty >= 0) return { slot: empty, shown };
  if (shown < max) return { slot: shown, shown: shown + 1 };
  return { slot: 0, shown };
}

// The line under the Fidelity slider: what this value does, in the ranges that were tested.
export function fidelityHint(f) {
  if (f >= 0.9) return "1 keeps every detail of the picture · lower gives the prompt more room";
  if (f >= 0.45) return "the prompt can change the outfit · the character holds";
  if (f > 0.2) return "the prompt leads · the character starts to drift";
  return "close to no reference: the character itself drifts";
}

// The warning line, most important first; "" when there is nothing to say.
export function statusNotice(status, pictures) {
  if (!status || typeof status !== "object") return "";
  if (Array.isArray(status.adapters) && status.adapters.length === 0) {
    return "No adapter file yet: put the SnapRef Moss .safetensors into models/snapref_moss, then press R.";
  }
  const m = status.matting;
  if (pictures > 0 && m && m.ready === false) {
    return "Backgrounds are not removed (onnxruntime is not installed). Pictures with a transparent background are unaffected.";
  }
  return "";
}

function viewUrl(name) {
  if (typeof name !== "string" || !name || name === NONE) return null;
  const parts = name.split("/");
  const filename = parts.pop();
  return api.apiURL(`/view?filename=${encodeURIComponent(filename)}&type=input&subfolder=${encodeURIComponent(parts.join("/"))}`);
}

function hideWidget(w) {
  if (!w) return;
  w.hidden = true;
  w.options = { ...(w.options || {}), hidden: true };
  w.computeSize = () => [0, -4];
  w.computeLayoutSize = () => ({ minHeight: 0, maxHeight: 0, minWidth: 0 });
  w.draw = () => {};
  w.drawWidget = () => {};
}

function css() {
  if (document.getElementById("snapref-moss-css")) return;
  const s = document.createElement("style");
  s.id = "snapref-moss-css";
  s.textContent = `
  .srm-panel { --srm-bg: #15171a; --srm-card: #1d2024; --srm-line: #2b3036; --srm-text: #e8eae6; --srm-dim: #8b9189;
    --srm-accent: #8fbf5a; box-sizing: border-box; width: 100%; height: 100%; min-height: ${PANEL_MIN}px; overflow: hidden;
    padding: 10px; display: flex; flex-direction: column; gap: 10px; background: var(--srm-bg); border-radius: 12px;
    color: var(--srm-text); font: 500 12px/1.3 Inter, "Segoe UI", system-ui, sans-serif; user-select: none; }
  .srm-head { display: flex; align-items: center; gap: 8px; height: 30px; flex: 0 0 30px; }
  .srm-title { flex: 1; min-width: 0; color: var(--srm-dim); font-size: 10px; font-weight: 700; letter-spacing: .08em;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .srm-title b { color: var(--srm-accent); font-weight: 700; margin-right: 6px; }
  .srm-add { flex: 0 0 30px; width: 30px; height: 30px; padding: 0; border: 1px solid #485048; border-radius: 8px;
    background: var(--srm-card); color: var(--srm-text); font: 20px/1 system-ui; cursor: pointer; }
  .srm-add[hidden], .srm-card[hidden] { display: none; }
  .srm-add:disabled { opacity: .35; cursor: default; }
  .srm-cards { display: grid; grid-template-columns: 1fr 1fr; grid-auto-rows: minmax(176px, 1fr); gap: 10px; flex: 1 1 auto; min-height: 0; }
  .srm-card { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; }
  .srm-pic { position: relative; flex: 1 1 auto; min-height: 146px; border-radius: 10px; overflow: hidden;
    background: var(--srm-card); border: 1px dashed var(--srm-line); cursor: pointer; display: grid; place-items: center;
    transition: border-color .15s; }
  .srm-pic:hover { border-color: #485048; }
  .srm-pic.drag { border-color: var(--srm-accent); border-style: solid; }
  .srm-pic.has { border-style: solid; }
  .srm-pic img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 22%; }
  .srm-empty { text-align: center; color: var(--srm-dim); padding: 10px; pointer-events: none; }
  .srm-empty .srm-plus { display: block; width: 28px; height: 28px; margin: 0 auto 6px; border-radius: 50%;
    border: 1.5px solid #485048; line-height: 25px; font-size: 18px; color: #c9cdc6; }
  .srm-empty b { display: block; color: #c9cdc6; font-weight: 600; margin-bottom: 2px; }
  .srm-label { position: absolute; left: 7px; bottom: 7px; padding: 3px 8px; border-radius: 6px; font-size: 10px;
    font-weight: 700; letter-spacing: .06em; background: rgba(12,14,13,.68); backdrop-filter: blur(6px); color: #fff; }
  .srm-label::before { content: ""; display: inline-block; width: 6px; height: 6px; margin-right: 5px; border-radius: 50%;
    background: var(--srm-accent); vertical-align: 1px; }
  .srm-x { position: absolute; right: 7px; top: 7px; width: 24px; height: 24px; border-radius: 7px; border: 0;
    background: rgba(12,14,13,.68); backdrop-filter: blur(6px); color: #e9ebe7; font-size: 14px; line-height: 24px;
    cursor: pointer; transition: background .15s; }
  .srm-x[hidden] { display: none; }
  .srm-x:hover { background: var(--srm-accent); color: #10140c; }
  .srm-slider { display: grid; grid-template-columns: 58px 1fr 34px; align-items: center; gap: 8px; }
  .srm-slider label { color: var(--srm-dim); font-weight: 600; }
  .srm-slider output { text-align: right; font-variant-numeric: tabular-nums; color: var(--srm-text); font-weight: 600; }
  .srm-slider input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 4px; border-radius: 4px;
    background: linear-gradient(90deg, var(--srm-accent) var(--p, 50%), #333831 var(--p, 50%)); outline: none; }
  .srm-slider input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 14px; height: 14px; border-radius: 50%;
    background: #fff; border: 0; box-shadow: 0 1px 3px rgba(0,0,0,.5); cursor: pointer; }
  .srm-slider input[type=range]::-moz-range-thumb { width: 14px; height: 14px; border-radius: 50%; background: #fff; border: 0; }
  .srm-card.off .srm-slider, .srm-card.solo .srm-slider { opacity: .35; }
  .srm-card.off .srm-slider { pointer-events: none; }
  .srm-foot { border-top: 1px solid var(--srm-line); padding-top: 10px; margin-top: auto; display: flex; flex-direction: column; gap: 8px; }
  .srm-hint { color: var(--srm-dim); font-size: 11px; font-weight: 500; margin-top: -4px; }
  .srm-prompt { color: #c9cdc6; font-size: 11px; font-weight: 500; }
  .srm-prompt b { color: var(--srm-accent); font-weight: 700; margin-right: 6px; }
  .srm-warn { color: #ffb454; font-size: 11px; font-weight: 600; }
  .srm-warn[hidden] { display: none; }
  `;
  document.head.appendChild(s);
}

function slider(label, min, max, step, get, set, title) {
  const el = document.createElement("div");
  el.className = "srm-slider";
  const l = document.createElement("label");
  l.textContent = label;
  const r = document.createElement("input");
  r.type = "range"; r.min = min; r.max = max; r.step = step;
  r.setAttribute("aria-label", label);
  const o = document.createElement("output");
  el.append(l, r, o);
  if (title) el.title = title;
  const paint = () => {
    o.textContent = Number(r.value).toFixed(2);
    r.style.setProperty("--p", `${((r.value - min) / (max - min)) * 100}%`);
  };
  r.addEventListener("input", () => { set(Number(r.value)); paint(); });
  r.addEventListener("pointerdown", (e) => e.stopPropagation());
  return { el, sync: () => { r.value = get(); paint(); } };
}

function picture(node, slot, w, remove, changed) {
  let uploadVersion = 0;
  const card = document.createElement("div");
  card.className = "srm-card";
  const pic = document.createElement("div");
  pic.className = "srm-pic";
  pic.setAttribute("role", "button");
  pic.tabIndex = 0;
  pic.setAttribute("aria-label", `Choose picture ${slot}`);
  const label = document.createElement("div");
  label.className = "srm-label";
  label.textContent = slot === 1 ? "REFERENCE" : `REFERENCE ${slot}`;
  const x = document.createElement("button");
  x.className = "srm-x";
  x.title = "remove";
  x.textContent = "×";
  x.setAttribute("aria-label", `Remove picture ${slot}`);
  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/png,image/jpeg,image/webp";
  file.style.display = "none";
  const weight = slider("Weight", 0, 2, 0.05, () => w.weight?.value ?? 1, (v) => { w.weight.value = v; node.setDirtyCanvas(true, true); },
    "How much this picture counts against the other pictures (linear: 0.25 = a quarter of their pull). " +
    "The total stays what Strength says, so with one picture it changes nothing.");

  const render = (count) => {
    const url = viewUrl(w.name?.value);
    pic.querySelectorAll("img,.srm-empty").forEach((e) => e.remove());
    if (url) {
      const img = document.createElement("img");
      img.src = url;
      img.draggable = false;
      img.alt = `picture ${slot}`;
      pic.prepend(img);
    } else {
      const e = document.createElement("div");
      e.className = "srm-empty";
      const plus = document.createElement("span");
      plus.className = "srm-plus";
      plus.textContent = "+";
      const head = document.createElement("b");
      head.textContent = slot === 1 ? "Character picture" : `Picture ${slot}`;
      e.append(plus, head, slot === 1 ? "click, drop or paste" : "optional · same character");
      pic.prepend(e);
    }
    pic.classList.toggle("has", !!url);
    x.hidden = !url;
    card.classList.toggle("off", !url);
    card.classList.toggle("solo", !!url && count < 2);
    weight.sync();
  };

  const setFile = async (f) => {
    if (!f || !f.type.startsWith("image/")) return;
    const version = ++uploadVersion;
    const name = await uploadFile(f);
    if (version !== uploadVersion) return;
    const values = w.name.options?.values;
    if (Array.isArray(values) && !values.includes(name)) values.push(name);
    w.name.value = name;
    w.name.callback?.(name);
    changed();
    node.setDirtyCanvas(true, true);
  };

  pic.addEventListener("click", () => file.click());
  pic.addEventListener("keydown", (e) => { if (e.target === pic && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); file.click(); } });
  pic.addEventListener("pointerdown", (e) => e.stopPropagation());
  file.addEventListener("change", () => { setFile(file.files?.[0]); file.value = ""; });
  pic.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); pic.classList.add("drag"); });
  pic.addEventListener("dragleave", () => pic.classList.remove("drag"));
  pic.addEventListener("drop", async (e) => {
    e.preventDefault(); e.stopPropagation(); pic.classList.remove("drag");
    setFile(await resolveImage(transferSource(e.dataTransfer)));
  });
  x.addEventListener("click", (e) => { e.stopPropagation(); remove(slot); });
  x.addEventListener("pointerdown", (e) => e.stopPropagation());
  pic.append(label, x, file);
  card.append(pic, weight.el);
  return { el: card, render, setFile, invalidateUpload: () => { uploadVersion++; } };
}

app.registerExtension({
  name: "SnapRefMoss.Node",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE) return;
    css();
    const onCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onCreated?.apply(this, arguments);
      const node = this;
      const W = (n) => node.widgets?.find((w) => w.name === n);
      for (const w of node.widgets || []) {
        if (HIDDEN.includes(w.name) || (w.type === "button" && /upload/i.test(w.name || w.label || ""))) hideWidget(w);
      }
      const panel = document.createElement("div");
      panel.className = "srm-panel";
      node.properties ??= {};

      const refWidgets = Array.from({ length: MAX_REFERENCES }, (_, i) => ({ name: W(`reference_${i + 1}`), weight: W(`weight_${i + 1}`) }));
      const filled = () => refWidgets.map((w) => !!viewUrl(w.name?.value));
      const remove = (slot) => {
        const count = node.properties.snapref_moss_slots;
        pictures.slice(slot - 1).forEach((p) => p.invalidateUpload());
        for (let i = slot - 1; i < count - 1; i++) {     // the later pictures move up
          refWidgets[i].name.value = refWidgets[i + 1].name.value;
          refWidgets[i].weight.value = refWidgets[i + 1].weight.value;
        }
        refWidgets[count - 1].name.value = NONE;
        refWidgets[count - 1].weight.value = 1;
        if (count > 2) node.properties.snapref_moss_slots = count - 1;
        syncAll();
        node.setDirtyCanvas(true, true);
      };

      const head = document.createElement("div");
      head.className = "srm-head";
      const title = document.createElement("div");
      title.className = "srm-title";
      const titleTag = document.createElement("b");
      titleTag.textContent = "PICTURES";
      title.append(titleTag, "one character · up to four");
      const add = document.createElement("button");
      add.className = "srm-add";
      add.textContent = "+";
      add.title = "add a picture slot";
      add.setAttribute("aria-label", "Add picture slot");
      add.addEventListener("pointerdown", (e) => e.stopPropagation());
      add.addEventListener("click", (e) => {
        e.stopPropagation();
        if (node.properties.snapref_moss_slots >= MAX_REFERENCES) return;
        node.properties.snapref_moss_slots++;
        syncAll();
        node.setDirtyCanvas(true, true);
      });
      head.append(title, add);

      const cards = document.createElement("div");
      cards.className = "srm-cards";
      const pictures = refWidgets.map((w, i) => picture(node, i + 1, w, remove, () => syncAll()));
      node.snaprefMossCancelUploads = () => pictures.forEach((p) => p.invalidateUpload());
      cards.append(...pictures.map((p) => p.el));

      const foot = document.createElement("div");
      foot.className = "srm-foot";
      const strW = W("strength");
      const fidW = W("fidelity");
      const hint = document.createElement("div");
      hint.className = "srm-hint";
      const str = slider("Strength", 0, 2, 0.05, () => strW?.value ?? 1, (v) => { strW.value = v; node.setDirtyCanvas(true, true); },
        "How strongly the pictures are read, linear: 1 = as trained, 0 = off.");
      const fid = slider("Fidelity", 0, 1, 0.05, () => fidW?.value ?? 1,
        (v) => { fidW.value = v; hint.textContent = fidelityHint(v); node.setDirtyCanvas(true, true); },
        "1 = keep every detail of the picture. 0.5 to 0.75 lets the prompt change the outfit while the character holds.");
      const promptLine = document.createElement("div");
      promptLine.className = "srm-prompt";
      const promptTag = document.createElement("b");
      promptTag.textContent = "Prompt";
      promptLine.append(promptTag, "Write the scene · name an outfit only to change it");
      const warn = document.createElement("div");
      warn.className = "srm-warn";
      warn.setAttribute("role", "status");
      warn.hidden = true;
      foot.append(str.el, fid.el, hint, promptLine, warn);

      panel.append(head, cards, foot);
      let rows = 1;
      let status = null;      // GET /snapref_moss/status; null = unknown
      const minHeight = () => PANEL_MIN + (rows - 1) * ROW;
      const dom = node.addDOMWidget("snapref_moss_panel", "SNAPREF_MOSS_PANEL", panel, {
        serialize: false, hideOnZoom: false, getMinHeight: minHeight,
      });
      // no maxHeight: the frontend gives the panel all the height the node has left, so resizing the node resizes it
      dom.computeLayoutSize = () => ({ minHeight: minHeight(), minWidth: 360 });

      const syncWarn = () => {
        warn.textContent = statusNotice(status, filled().filter(Boolean).length);
        warn.hidden = !warn.textContent;
      };
      const syncAll = (resize = true) => {
        const have = filled();
        const lastFilled = have.reduce((last, f, i) => (f ? i + 1 : last), 0);
        const saved = Number(node.properties.snapref_moss_slots);
        const count = Math.min(MAX_REFERENCES, Math.max(2, Number.isInteger(saved) ? saved : 2, lastFilled));
        node.properties.snapref_moss_slots = count;
        const n = have.filter(Boolean).length;
        pictures.forEach((p, i) => { p.el.hidden = i >= count; if (i < count) p.render(n); });
        add.hidden = n < 2;                       // a third slot only once two pictures are in
        add.disabled = count >= MAX_REFERENCES;
        const nextRows = Math.ceil(count / 2);
        if (nextRows !== rows) {
          const delta = resize ? (nextRows - rows) * ROW : 0;
          rows = nextRows;
          panel.style.minHeight = `${minHeight()}px`;
          node.setSize([node.size[0], Math.max(node.computeSize()[1], node.size[1] + delta)]);
        }
        str.sync();
        fid.sync();
        hint.textContent = fidelityHint(Number(fidW?.value ?? 1));
        syncWarn();
      };
      node.snaprefMossSync = syncAll;

      let statusVersion = 0;
      const refreshStatus = async () => {
        const version = ++statusVersion;
        let next = null;
        try {
          const resp = await api.fetchApi("/snapref_moss/status");
          next = resp.ok ? await resp.json() : null;
        } catch { next = null; }
        if (version !== statusVersion) return;
        status = next;
        syncWarn();
      };

      // The frontend sends pasted pictures and pictures dropped on the node (outside the cards) to the upload widget
      // of reference_1, so they would always replace the first picture. Send them to a free slot instead.
      const toFreeSlot = async (file) => {
        if (!file) return false;
        const shown = Number(node.properties.snapref_moss_slots) || 2;
        const pick = pickSlot(filled(), shown, MAX_REFERENCES);
        if (pick.shown !== shown) { node.properties.snapref_moss_slots = pick.shown; syncAll(); }
        await pictures[pick.slot].setFile(file);
        return true;
      };
      const pasteFiles = node.pasteFiles;
      node.pasteFiles = function (files) {
        const file = Array.from(files || []).find((f) => f?.type?.startsWith("image/"));
        if (!file) return pasteFiles?.apply(this, arguments) ?? false;
        toFreeSlot(file);
        return true;
      };
      const onDragDrop = node.onDragDrop;
      node.onDragDrop = function (e) {
        const source = transferSource(e?.dataTransfer);
        if (!source) return onDragDrop?.apply(this, arguments) ?? false;
        return resolveImage(source).then(toFreeSlot);
      };
      for (const name of HIDDEN) {
        const w = W(name);
        if (!w) continue;
        const cb = w.callback;
        w.callback = function () { const v = cb?.apply(this, arguments); setTimeout(syncAll, 0); return v; };
      }
      const adapterW = W("adapter");
      if (adapterW) {
        const cb = adapterW.callback;
        adapterW.callback = function () { const v = cb?.apply(this, arguments); refreshStatus(); return v; };
      }
      setTimeout(syncAll, 0);
      refreshStatus();
      const want = node.computeSize();
      node.setSize([Math.max(want[0], 440), Math.max(want[1], 560)]);
      return r;
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      this.snaprefMossCancelUploads?.();
      const r = onConfigure?.apply(this, arguments);
      // Saved values are positional. A workflow written by another frontend version (where the value of the upload
      // button sits elsewhere) or by hand can put a number where a file name belongs: reset what cannot be right.
      for (const w of this.widgets || []) {
        if (/^reference_\d+$/.test(w.name) && typeof w.value !== "string") w.value = NONE;
        if ((/^weight_\d+$/.test(w.name) || w.name === "strength" || w.name === "fidelity") && !Number.isFinite(Number(w.value))) w.value = 1;
      }
      this.snaprefMossSync?.(false);
      return r;
    };
    // the panel shows the pictures; skip the default image preview the upload widget would draw
    const onDraw = nodeType.prototype.onDrawBackground;
    nodeType.prototype.onDrawBackground = function () { this.imgs = undefined; return onDraw?.apply(this, arguments); };
  },
});
