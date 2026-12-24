// SnapRef Moss: the Anima reference card panel using the original Moss widget order.
// - Up to eight picture slots in two columns, each with upload, removal and its own Strength.
// - The raw filename combos and the strength number widgets are hidden (they still hold and save the values).
// - Mode and Fidelity are drawn as a segmented switch and a slider in the same panel; adapter stays a normal widget.
// - Each mode has its own accent colour, card labels, Fidelity hint and prompt line. The Style button is dimmed for
//   an adapter that GET /snapref_moss/adapters reports without a style branch (a saved Style value is kept, with a warning).
// - Mix: every card has its own mode (C&S / Char / Style), kept in the hidden mix_roles text ("char,style,..."),
//   so a character picture and a style picture work in one generation. Mix is dimmed like Style.
// Each active role has its own strength. Keep the old share slot for saved workflows.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE = "SnapRefMoss";
const MIX_ROW = 34;
const PANEL_MIN = 405;
const MAX_REFERENCES = 8;
const NONE = "none";
const HIDDEN = ["strength","style_share","character_strength","style_strength","mode","fidelity","upload","image_upload","mix_roles"];
for (let i = 1; i <= MAX_REFERENCES; i++) HIDDEN.push(`reference_${i}`, `weight_${i}`);

async function uploadFile(file) {
  const body = new FormData();
  body.append("image", file);
  body.append("type", "input");
  const resp = await api.fetchApi("/upload/image", { method: "POST", body });
  if (resp.status !== 200) throw new Error(`SnapRef: upload failed (${resp.status})`);
  const data = await resp.json();
  return data.subfolder ? `${data.subfolder}/${data.name}` : data.name;
}

// What a drop carries: a local image file, or an image dragged from ComfyUI itself (queue, assets panel,
// another node's preview), which arrives as a same-origin URL rather than a file. Synchronous: the DataTransfer
// is emptied once the event has been handled.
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

// Slot (0-based) for a picture pasted or dropped on the node outside the cards: the first empty shown slot,
// else one more slot while there is room, else the first slot (the node's single upload target before).
export function pickSlot(filled, shown, max) {
  const empty = filled.slice(0, shown).findIndex((f) => !f);
  if (empty >= 0) return { slot: empty, shown };
  if (shown < max) return { slot: shown, shown: shown + 1 };
  return { slot: 0, shown };
}

// What the panel says in each mode (accent colour, card labels, empty cards, prompt line, Fidelity hint).
// Takes the mode name or its key; anything else gets the Character & Style copy.
export function fidelityHint(f) {
  if (f >= 0.9) return "1 keeps every detail as a guide · lower gives the prompt more room";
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

function modeCopy(mode) {
  const keep = "1 favors reference details · lower follows your prompt more freely";
  const all = [
    { name: "Character & Style", key: "cs", accent: "#ff6b35", tag: "REFERENCE", empty1: "Character picture",
      emptyN: "optional · character reference", prompt: "Write only the scene", fidelity: keep },
    { name: "Character", key: "char", accent: "#5b9cf5", tag: "REFERENCE", empty1: "Character picture",
      emptyN: "optional · character reference", prompt: "Write the scene · add artist tags for the style", fidelity: keep },
    { name: "Style", key: "style", accent: "#a98bf5", tag: "STYLE", empty1: "Artwork in the style you want",
      emptyN: "optional · same artist", prompt: "Write the character and the scene",
      fidelity: "1 follows the picture's look closely · lower follows your prompt more freely" },
    // Mix: the cards take their colour and wording from their own role (roleCopy), the prompt line from mixPrompt
    { name: "Mix", key: "mix", accent: "#3ecf8e", tag: "REFERENCE", empty1: "Character picture",
      emptyN: "optional", prompt: "Write only the scene", fidelity: keep },
  ];
  const { name, ...copy } = all.find((c) => c.name === mode || c.key === mode) || all[0];
  return copy;
}

// Mix: the mode of every picture slot from the mix_roles text ("char,style,cs", one entry per slot). A missing or
// unknown entry takes the slot's default: the first picture is the character, the others the style. The node reads
// the text the same way (mix_rules.parse_roles).
export function parseRoles(text, count) {
  const parts = String(text ?? "").split(",").map((part) => part.trim());
  return Array.from({ length: count }, (_, i) => (["cs", "char", "style"].includes(parts[i]) ? parts[i] : i === 0 ? "char" : "style"));
}

// The roles after slot (1-based) was removed from `count` shown slots: the later slots move up with their pictures
// and the freed last slot goes back to its default.
export function rolesAfterRemove(roles, slot, count) {
  const out = roles.slice();
  for (let i = slot - 1; i < count - 1; i++) out[i] = roles[i + 1];
  out[count - 1] = count === 1 ? "char" : "style";
  return out;
}

// The number a Mix card shows: its place among the slots up to it of the same kind (C&S and Char are both
// character pictures), so the first style picture is STYLE, not STYLE 2.
function roleRank(roles, slot) {
  const kind = (role) => (role === "style" ? "style" : "character");
  return roles.slice(0, slot).filter((role) => kind(role) === kind(roles[slot - 1])).length;
}

// What a card says in Mix for its role: the colour of the mode of the same name, the switch label, the card labels.
function roleCopy(role) {
  const same = "optional · character reference";
  const all = {
    cs: { key: "cs", short: "C&S", accent: "#ff6b35", tag: "CHARACTER", empty: "Character picture", more: same,
      title: "Character & Style: the character with this picture's own look" },
    char: { key: "char", short: "Char", accent: "#5b9cf5", tag: "CHARACTER", empty: "Character picture", more: same,
      title: "Character: only the character of this picture" },
    style: { key: "style", short: "Style", accent: "#a98bf5", tag: "STYLE", empty: "Artwork in the style you want",
      more: "optional · art style", title: "Style: only the art style of this picture" },
  };
  return Object.prototype.hasOwnProperty.call(all, role) ? all[role] : all.char;
}

// The prompt line in Mix, from the roles of the slots that hold a picture: a character picture needs only the
// scene; with style pictures alone the prompt names the character; a Character picture without any style source
// leaves the style to the prompt.
function mixPrompt(roles, filled) {
  const on = roles.filter((_, i) => filled[i]);
  const scene = "Write only the scene";
  if (!on.length) return scene;
  if (on.every((role) => role === "style")) return "Write the character and the scene";
  if (!on.includes("style") && !on.includes("cs")) return "Write the scene · add artist tags for the style";
  return scene;
}

// SnapRef (Mix), the socket node: the two lines of its status strip, from the number of connected character and
// style sockets and the character mode.
// Can this adapter run Style? true / false from GET /snapref_moss/adapters ({adapters: {file: {modes, style}}});
// null when unknown (no answer, the file is not listed, or it could not be read): the button then stays usable
// and the node itself reports a problem when it runs.
function styleSupport(info, adapter) {
  if (!info || typeof info !== "object") return null;
  const table = info.adapters && typeof info.adapters === "object" ? info.adapters : info;
  const entry = Object.prototype.hasOwnProperty.call(table, adapter) ? table[adapter] : null;
  if (!entry || typeof entry !== "object" || entry.error || typeof entry.style !== "boolean") return null;
  return entry.style;
}

// The warning under the prompt line: only for Style or Mix on an adapter known to have no Style mode.
function modeNotice(mode, support) {
  if (support !== false) return "";
  if (mode === "Character & Style") return "Choose SnapRef Moss v4 to use character and style together.";
  if (mode === "Style" || mode === "style") return "Select SnapRef Moss v4 to use Style.";
  if (mode === "Mix" || mode === "mix") return "Select SnapRef Moss v4 to use Mix.";
  return "";
}

// A click on a mode button: the dim Style and Mix buttons do nothing (a saved value is never changed here).
function pickMode(current, clicked, support) {
  return (clicked !== "Character") && support === false ? current : clicked;
}

function modeButton(mode, current, support) {
  const dis = (mode !== "Character") && support === false;
  return { on: mode === current, dis, title: dis ? `${mode} needs an adapter with a style branch (e.g. a v4 style adapter)` : "" };
}

async function fetchAdapterInfo() {
  try {
    const resp = await api.fetchApi("/snapref_moss/adapters");
    return resp.ok ? await resp.json() : null;
  } catch { return null; }
}

function viewUrl(name) {
  if (typeof name !== "string" || !name || name === "none") return null;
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
  .srm-panel { --srm-bg: #16171b; --srm-card: #1e2026; --srm-line: #2c2f37; --srm-text: #e8e9ec; --srm-dim: #8b909b;
    --srm-accent: #ff6b35; box-sizing: border-box; width: 100%; height: 100%; min-height: ${PANEL_MIN}px; overflow: hidden; padding: 10px; display: flex;
    flex-direction: column; gap: 10px; background: var(--srm-bg); border-radius: 12px; color: var(--srm-text);
    font: 500 12px/1.3 Inter, "Segoe UI", system-ui, sans-serif; user-select: none; }
  .srm-modebar { display: flex; gap: 8px; height: 38px; flex: 0 0 38px; }
  .srm-add { flex: 0 0 38px; width: 38px; height: 38px; padding: 0; border: 1px solid #4a4f5c; border-radius: 9px;
    background: var(--srm-card); color: var(--srm-text); font: 24px/1 system-ui; cursor: pointer; }
  .srm-add[hidden], .srm-card[hidden] { display: none; }
  .srm-add:disabled { opacity: .35; cursor: default; }
  .srm-seg { display: grid; flex: 1; min-width: 0; grid-auto-flow: column; grid-auto-columns: minmax(0, auto); background: var(--srm-card);
    border: 1px solid var(--srm-line); border-radius: 9px; padding: 3px; gap: 3px; }
  .srm-seg button { border: 0; border-radius: 7px; padding: 7px 6px; background: transparent; color: var(--srm-dim);
    font: inherit; font-weight: 600; cursor: pointer; transition: background .15s, color .15s;
    min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .srm-seg button:hover { color: var(--srm-text); }
  .srm-seg button.on { background: #2a2d35; color: var(--srm-text); box-shadow: inset 0 0 0 1px #3a3e48, inset 0 -2px 0 var(--srm-accent); }
  .srm-seg button.dis { opacity: .4; cursor: not-allowed; }
  .srm-seg button.dis:hover { color: var(--srm-dim); }
  .srm-seg button.on.dis { opacity: .6; }
  .srm-cards { display: grid; grid-template-columns: 1fr 1fr; grid-auto-rows: minmax(180px, 1fr); gap: 10px; flex: 1 1 auto; min-height: 0; }
  .srm-card { min-height: 0; }
  .srm-card { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; }
  .srm-pic { position: relative; flex: 1 1 auto; min-height: 150px; border-radius: 10px; overflow: hidden;
    background: var(--srm-card); border: 1px dashed var(--srm-line); cursor: pointer; display: grid; place-items: center;
    transition: border-color .15s, transform .15s; }
  .srm-pic:hover { border-color: #4a4f5c; }
  .srm-pic.drag { border-color: var(--srm-accent); border-style: solid; }
  .srm-pic.has { border-style: solid; }
  .srm-pic img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 22%; }
  .srm-empty { text-align: center; color: var(--srm-dim); padding: 10px; pointer-events: none; }
  .srm-empty .srm-plus { display: block; width: 28px; height: 28px; margin: 0 auto 6px; border-radius: 50%;
    border: 1.5px solid #4a4f5c; line-height: 25px; font-size: 18px; color: #c9ccd3; }
  .srm-empty b { display: block; color: #c9ccd3; font-weight: 600; margin-bottom: 2px; }
  .srm-label { position: absolute; left: 7px; bottom: 7px; padding: 3px 8px; border-radius: 6px; font-size: 10px;
    font-weight: 700; letter-spacing: .06em; background: rgba(12,13,16,.68); backdrop-filter: blur(6px); color: #fff; }
  .srm-label::before { content: ""; display: inline-block; width: 6px; height: 6px; margin-right: 5px; border-radius: 50%;
    background: var(--srm-accent); vertical-align: 1px; }
  .srm-x { position: absolute; right: 7px; top: 7px; width: 24px; height: 24px; border-radius: 7px; border: 0;
    background: rgba(12,13,16,.68); backdrop-filter: blur(6px); color: #e9eaee; font-size: 14px; line-height: 24px;
    cursor: pointer; opacity: 1; transition: background .15s; }
  .srm-pic.has:hover .srm-x { opacity: 1; }
  .srm-x:hover { background: var(--srm-accent); }
  .srm-slider { display: grid; grid-template-columns: auto 1fr 34px; align-items: center; gap: 8px; }
  .srm-slider label { color: var(--srm-dim); font-weight: 600; }
  .srm-slider output { text-align: right; font-variant-numeric: tabular-nums; color: var(--srm-text); font-weight: 600; }
  .srm-slider input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 4px; border-radius: 4px;
    background: linear-gradient(90deg, var(--srm-accent) var(--p, 50%), #33363f var(--p, 50%)); outline: none; }
  .srm-slider input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 14px; height: 14px; border-radius: 50%;
    background: #fff; border: 0; box-shadow: 0 1px 3px rgba(0,0,0,.5); cursor: pointer; }
  .srm-slider input[type=range]::-moz-range-thumb { width: 14px; height: 14px; border-radius: 50%; background: #fff; border: 0; }
  .srm-card.off .srm-slider { opacity: .35; pointer-events: none; }
  .srm-foot { border-top: 1px solid var(--srm-line); padding-top: 10px; margin-top: auto; }
  .srm-hint { color: var(--srm-dim); font-size: 11px; font-weight: 500; margin-top: 4px; }
  .srm-prompt { color: #c9ccd3; font-size: 11px; font-weight: 500; margin-top: 8px; }
  .srm-prompt b { color: var(--srm-accent); font-weight: 700; margin-right: 6px; }
  .srm-warn { color: #ffb454; font-size: 11px; font-weight: 600; margin-top: 4px; }
  .srm-warn[hidden] { display: none; }
  .srm-role { display: grid; flex: 0 0 auto; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 3px; padding: 3px;
    background: var(--srm-card); border: 1px solid var(--srm-line); border-radius: 8px; }
  .srm-role[hidden] { display: none; }
  .srm-role button { border: 0; border-radius: 6px; padding: 4px 2px; min-width: 0; background: transparent; color: var(--srm-dim);
    font: inherit; font-size: 11px; font-weight: 600; white-space: nowrap; cursor: pointer; transition: background .15s, color .15s; }
  .srm-role button:hover { color: var(--srm-text); }
  .srm-role button.on { background: #2a2d35; color: var(--srm-text); box-shadow: inset 0 0 0 1px #3a3e48, inset 0 -2px 0 var(--srm-accent); }
  .srm-panel[data-mode="mix"] .srm-cards { grid-auto-rows: minmax(${180 + MIX_ROW}px, 1fr); }
  .srm-mixbar { box-sizing: border-box; width: 100%; height: 100%; overflow: hidden; padding: 9px 11px; display: flex; flex-direction: column; gap: 7px;
    background: #16171b; border-radius: 10px; color: #e8e9ec; font: 500 11px/1.3 Inter, "Segoe UI", system-ui, sans-serif;
    user-select: none; --srm-accent: #5b9cf5; }
  .srm-chips { display: flex; flex-wrap: wrap; gap: 4px 16px; }
  .srm-chip { display: flex; align-items: center; gap: 6px; font-size: 10px; font-weight: 700; letter-spacing: .06em; }
  .srm-chip i { width: 7px; height: 7px; border-radius: 50%; background: var(--c); }
  .srm-chip span { color: #8b909b; font-size: 11px; font-weight: 500; letter-spacing: 0; }
  .srm-chip.off { opacity: .45; }
  .srm-mixbar .srm-prompt { margin-top: 0; }
  `;
  document.head.appendChild(s);
}

export function legacyStrengths(mode, share, activeRoles) {
  const both = mode === "Character & Style" || (mode === "Mix" &&
    activeRoles.some(r => r !== "style") && activeRoles.some(r => r !== "char"));
  return both ? [1 - share, share] : [1, 1];
}

function slider(label, min, max, step, get, set) {
  const el = document.createElement("div");
  el.className = "srm-slider";
  el.innerHTML = `<label>${label}</label><input type="range" min="${min}" max="${max}" step="${step}"><output></output>`;
  const r = el.querySelector("input");
  r.setAttribute("aria-label", label);
  const o = el.querySelector("output");
  const paint = () => {
    o.textContent = Number(r.value).toFixed(2);
    r.style.setProperty("--p", `${((r.value - min) / (max - min)) * 100}%`);
  };
  r.addEventListener("input", () => { set(Number(r.value)); paint(); });
  r.addEventListener("pointerdown", (e) => e.stopPropagation());
  return { el, sync: () => { r.value = get(); paint(); } };
}

function picture(node, slot, w, remove, copy, mix) {
  let uploadVersion = 0;
  const card = document.createElement("div");
  card.className = "srm-card";
  const pic = document.createElement("div");
  pic.className = "srm-pic";
  const label = document.createElement("div");
  label.className = "srm-label";
  const x = document.createElement("button");
  x.className = "srm-x";
  x.title = "Remove";
  x.textContent = "×";
  x.setAttribute("aria-label", `Remove reference ${slot}`);
  pic.setAttribute("role", "button");
  pic.tabIndex = 0;
  pic.setAttribute("aria-label", `Choose reference ${slot}`);
  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/png,image/jpeg,image/webp";
  file.style.display = "none";
  const strength = slider("Strength", 0, 2, 0.05, () => w.strength?.value ?? 1, (v) => { w.strength.value = v; node.setDirtyCanvas(true, true); });
  strength.el.title = "1 = default. 0 ignores this picture. Within each role, higher values give the picture more weight.";
  const roleBar = document.createElement("div");
  roleBar.className = "srm-role";
  roleBar.hidden = true;
  roleBar.setAttribute("role", "group");
  roleBar.setAttribute("aria-label", `Mode of reference ${slot}`);
  const roleButtons = ["cs", "char", "style"].map((key) => {
    const b = document.createElement("button");
    const c = roleCopy(key);
    b.textContent = c.short;
    b.title = c.title;
    b.dataset.role = key;
    b.addEventListener("click", (e) => { e.stopPropagation(); mix?.setRole(slot, key); });
    b.addEventListener("pointerdown", (e) => e.stopPropagation());
    roleBar.appendChild(b);
    return b;
  });

  const render = () => {
    const url = viewUrl(w.name?.value);
    const role = mix?.on() ? roleCopy(mix.role(slot)) : null;   // Mix: the card has its own mode, colour and labels
    const c = role ? { tag: role.tag, empty1: role.empty, emptyN: role.more } : copy();
    const n = role ? mix.rank(slot) : slot;   // the number on the card
    if (role) card.style.setProperty("--srm-accent", role.accent);
    else card.style.removeProperty("--srm-accent");
    roleBar.hidden = !role;
    roleButtons.forEach((b) => {
      const on = !!role && b.dataset.role === role.key;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", String(on));
    });
    label.textContent = n === 1 ? c.tag : `${c.tag} ${n}`;
    pic.querySelectorAll("img,.srm-empty").forEach((e) => e.remove());
    if (url) {
      const img = document.createElement("img");
      img.src = url;
      img.draggable = false;
      pic.prepend(img);
    } else {
      const e = document.createElement("div");
      e.className = "srm-empty";
      const plus = document.createElement("span");
      plus.className = "srm-plus";
      plus.textContent = "+";
      const head = document.createElement("b");
      head.textContent = n === 1 ? c.empty1 : `${c.tag === "STYLE" ? "Artwork" : "Reference"} ${n}`;
      e.append(plus, head, slot === 1 ? "click or drop" : c.emptyN);
      pic.prepend(e);
    }
    pic.classList.toggle("has", !!url);
    card.classList.toggle("off", !url);
    strength.sync();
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
    render();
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
  x.addEventListener("click", (e) => {
    e.stopPropagation();

    remove(slot);
  });
  pic.append(label, x, file);
  card.append(pic, roleBar, strength.el);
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

      const seg = document.createElement("div");
      seg.className = "srm-seg";
      const modeW = W("mode");
      const adapterW = W("adapter");
      // Set the initial choice before onConfigure restores any saved workflow.
      const available = adapterW?.options?.values;
      if (Array.isArray(available)) {
        const initial = available.find(n => n === "snapref_moss_v4.safetensors") ||
          available.find(n => n === "snapref_moss_v4_fp8.safetensors") ||
          available.find(n => n === "00_Moss_v4_Final_Multi_10K.safetensors") ||
          available.find(n => /^snapref_moss_v4_\d+\.safetensors$/i.test(n));
        if (initial && modeW) {
          adapterW.value = initial;
          modeW.value = "Character";
          if (W("multi_character")) W("multi_character").value = false;
        }
      }
      let adapterInfo = null;   // GET /snapref_moss/adapters; null = unknown
      const support = () => styleSupport(adapterInfo, adapterW?.value);
      const selected = () => modes.includes(modeW?.value) ? modeW.value :
        (support() === true ? "Style" : "Character");
      const modes = ["Character & Style", "Character", "Style", "Mix"];
      const segButtons = modes.map((m) => {
        const b = document.createElement("button");
        b.textContent = m;
        b.addEventListener("click", (e) => {
          e.stopPropagation();
          if (support() === false && m !== "Character") return;
          const next = pickMode(modeW.value, m, support());
          if (next !== modeW.value) { modeW.value = next; modeW.callback?.(next); }
          syncPanel();
          node.setDirtyCanvas(true, true);
        });
        b.addEventListener("pointerdown", (e) => e.stopPropagation());
        seg.appendChild(b);
        return b;
      });

      const cards = document.createElement("div");
      cards.className = "srm-cards";
      node.properties ??= {};
      const refWidgets = Array.from({ length: MAX_REFERENCES }, (_, i) => ({
        name: W(`reference_${i + 1}`), strength: W(`weight_${i + 1}`),
      }));
      const rolesW = W("mix_roles");   // "char,style,...": the mode of every slot in Mix
      const roles = () => parseRoles(rolesW?.value, MAX_REFERENCES);
      const mix = {
        on: () => !!rolesW && modeW?.value === "Mix",
        role: (slot) => roles()[slot - 1],
        rank: (slot) => roleRank(roles(), slot),
        setRole: (slot, key) => {
          const next = roles();
          next[slot - 1] = key;
          rolesW.value = next.join(",");
          syncPanel(false);
          node.setDirtyCanvas(true, true);
        },
      };
      const remove = (slot) => {
        const count = node.properties.snapref_moss_slots;
        pictures.slice(slot - 1).forEach(p => p.invalidateUpload());
        {
          for (let i = slot - 1; i < count - 1; i++) {
            refWidgets[i].name.value = refWidgets[i + 1].name.value;
            refWidgets[i].strength.value = refWidgets[i + 1].strength.value;
          }
          node.properties.snapref_moss_slots = Math.max(2, count - 1);
        }
        refWidgets[count - 1].name.value = "none";
        refWidgets[count - 1].strength.value = 1;
        if (rolesW) rolesW.value = rolesAfterRemove(roles(), slot, count).join(",");
        syncAll();
        node.setDirtyCanvas(true, true);
      };
      const pictures = refWidgets.map((w, i) => picture(node, i + 1, w, remove, () => modeCopy(selected()), mix));
      node.snaprefCancelUploads = () => pictures.forEach(p => p.invalidateUpload());
      cards.append(...pictures.map(p => p.el));
      const add = document.createElement("button");
      add.className = "srm-add";
      add.textContent = "+";
      add.setAttribute("aria-label", "Add reference");
      add.addEventListener("pointerdown", e => e.stopPropagation());
      add.addEventListener("click", (e) => {
        e.stopPropagation();
        if (node.properties.snapref_moss_slots >= MAX_REFERENCES) return;
        node.properties.snapref_moss_slots++;
        syncAll();
        node.setDirtyCanvas(true, true);
      });
      const modebar = document.createElement("div");
      modebar.className = "srm-modebar";
      modebar.append(seg, add);

      const foot = document.createElement("div");
      foot.className = "srm-foot";
      const fidW = W("fidelity");
      const fid = slider("Fidelity", 0, 1, 0.05, () => fidW?.value ?? 1, (v) => { fidW.value = v; node.setDirtyCanvas(true, true); });
      const hint = document.createElement("div");
      hint.className = "srm-hint";
      const promptLine = document.createElement("div");
      promptLine.className = "srm-prompt";
      const promptTag = document.createElement("b");
      promptTag.textContent = "Prompt";
      const promptText = document.createElement("span");
      promptLine.append(promptTag, promptText);
      const warn = document.createElement("div");
      warn.className = "srm-warn";
      warn.setAttribute("role", "status");
      warn.hidden = true;
      const gains = ["Character", "Style"].map(role => {
        const w = W(role.toLowerCase() + "_strength");
        const control = slider(role + " strength", 0, 2, 0.05, () => w?.value ?? 1,
          v => { w.value = v; node.setDirtyCanvas(true, true); });
        control.el.style.marginBottom = "5px";
        return control;
      });
      foot.append(...gains.map(g => g.el), fid.el, hint, promptLine, warn);

      panel.append(modebar, cards, foot);
      let rows = 1;
      const minHeight = () => PANEL_MIN + (rows - 1) * 240 + (mix.on() ? rows * MIX_ROW : 0)
        + (mix.on() || selected() === "Character & Style" ? 32 : 0);
      const dom = node.addDOMWidget("snapref_moss_panel", "SNAPREF_MOSS_PANEL", panel, {
        serialize: false, hideOnZoom: false, getMinHeight: minHeight,
      });
      // no maxHeight: the frontend gives the panel all the height the node has left, so resizing the node resizes it
      dom.computeLayoutSize = () => ({ minHeight: minHeight(), minWidth: 360 });

      const syncAll = (resize = true) => {
        segButtons.forEach((b) => b.classList.toggle("on", b.textContent === selected()));
        const lastFilled = refWidgets.reduce((last, w, i) => viewUrl(w.name?.value) ? i + 1 : last, 0);
        const saved = Number(node.properties.snapref_moss_slots);
        const count = Math.min(MAX_REFERENCES, Math.max(2, Number.isInteger(saved) ? saved : 2, lastFilled));
        node.properties.snapref_moss_slots = count;
        pictures.forEach((p, i) => { p.el.hidden = i >= count; if (i < count) p.render(); });
        add.hidden = false;
        add.disabled = count >= MAX_REFERENCES;
        const nextRows = Math.ceil(count / 2);
        if (nextRows !== rows) {
          const delta = resize ? (nextRows - rows) * 240 : 0;
          rows = nextRows;
          panel.style.minHeight = `${minHeight()}px`;
          node.setSize([node.size[0], Math.max(node.computeSize()[1], node.size[1] + delta)]);
        }
        fid.sync();
      };
      // mode colour and copy, the Style button and the warning (the cards read the copy when they render)
      const syncMode = () => {
        const mode = selected();
        const copy = modeCopy(mode);
        const s = support();
        const blend = mode === "Character & Style" || mode === "Mix";
        for (const gain of gains) {
          gain.el.style.display = blend ? "" : "none";
          gain.sync();
        }
        panel.style.setProperty("--srm-accent", copy.accent);
        panel.dataset.mode = copy.key;
        const need = `${minHeight()}px`;   // Mix rows are taller (the role switch)
        if (panel.style.minHeight !== need) {
          panel.style.minHeight = need;
          node.setSize([node.size[0], Math.max(node.computeSize()[1], node.size[1])]);
        }
        segButtons.forEach((b) => {
          const state = modeButton(b.textContent, mode, s);
          b.classList.toggle("dis", state.dis);
          b.setAttribute("aria-disabled", String(state.dis));
          b.setAttribute("aria-pressed", String(state.on));
          b.title = state.title;
        });
        hint.textContent = blend ? "Adjust each role separately. Set either to 0 to turn it off." : copy.fidelity;
        promptText.textContent = mix.on() ? mixPrompt(roles(), refWidgets.map((w) => !!viewUrl(w.name?.value))) : copy.prompt;
        const multi = W("multi_character")?.value === true;
        const packaged = adapterInfo?.adapters?.[adapterW?.value]?.multi;
        if (!blend && mode === "Character" && multi && packaged !== false) {
          hint.textContent = "Separate characters: add one picture per person and specify the count in the prompt.";
        }
        warn.textContent = modeNotice(mode, s) || (multi && packaged === false && mode !== "Style" ?
          "Select SnapRef Moss v4 to use separate character references." : "");
        warn.hidden = !warn.textContent;
      };
      const syncPanel = (resize = true) => { syncAll(resize); syncMode(); };
      node.snaprefSync = syncPanel;
      let infoVersion = 0;
      const refreshAdapterInfo = async () => {
        const version = ++infoVersion;
        const info = await fetchAdapterInfo();
        if (version !== infoVersion) return;   // a newer request answers for the current adapter
        adapterInfo = info;
        syncPanel(false);
      };
      if (adapterW) {
        const cb = adapterW.callback;
        adapterW.callback = function () {
          const v = cb?.apply(this, arguments);
          if (modeW && support() === false) modeW.value = "Character";
          syncPanel(false);
          refreshAdapterInfo();
          return v;
        };
      }
      // The frontend sends pasted pictures and pictures dropped on the node (outside the cards) to the upload
      // widget of `reference`, so they always replaced the first picture. Send them to a free slot instead.
      const toFreeSlot = async (file) => {
        if (!file) return false;
        const shown = Number(node.properties.snapref_moss_slots) || 2;
        const pick = pickSlot(refWidgets.map((w) => !!viewUrl(w.name?.value)), shown, MAX_REFERENCES);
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
      for (const name of [...HIDDEN, "multi_character"]) {
        const w = W(name);
        if (!w) continue;
        const cb = w.callback;
        w.callback = function () { const v = cb?.apply(this, arguments); setTimeout(syncPanel, 0); return v; };
      }
      setTimeout(syncPanel, 0);
      refreshAdapterInfo();
      const want = node.computeSize();
      node.setSize([Math.max(want[0], 440), Math.max(want[1], 560)]);
      return r;
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      this.snaprefCancelUploads?.();
      const r = onConfigure?.apply(this, arguments);
      // Older graphs wrote the upload button where the appended controls are now.
      const get = name => this.widgets?.find(w => w.name === name);
      const ad = get("adapter");
      if (typeof ad?.value === "string") {
        const replacement = ad.value.replace(/^snapref_moss_v4_style_(\d+)\.safetensors$/, "snapref_moss_v4_$1.safetensors");
        if (!ad.options?.values?.includes(ad.value) && ad.options?.values?.includes(replacement)) ad.value = replacement;
      }
      const mode = get("mode");
      const savedWidgets = arguments[0]?.widgets_values;
      if (mode && (!mode.value || mode.value === "image" || (savedWidgets && savedWidgets.length <= 11))) mode.value = "Auto";
      const roles = get("mix_roles");
      if (roles) {
        const saved = arguments[0]?.widgets_values || [];
        const prev = saved.length > 0 && saved.length <= 14;
        roles.value = parseRoles(prev ? "char,style,char,char" : roles.value, MAX_REFERENCES).join(",");
      }
      for (const w of this.widgets || []) {
        if (w.name === "multi_character" && typeof w.value !== "boolean") w.value = false;
        if (/^reference_\d+$/.test(w.name) && typeof w.value !== "string") w.value = NONE;
        if ((/^weight_\d+$/.test(w.name) || w.name === "strength" || w.name === "fidelity") && !Number.isFinite(Number(w.value))) w.value = 1;
        if (["character_strength", "style_strength"].includes(w.name) && !Number.isFinite(w.value)) w.value = 1;
      }
      // 4.0 saved the upload button where the first new number is now. Convert the
      // old balance once, including Mix graphs containing just one active role.
      const share = get("style_share");
      if (share && Number(share.value) >= 0 && Number(share.value) <= 1) {
        const active = parseRoles(roles?.value, MAX_REFERENCES).filter((_, i) =>
          viewUrl(get(`reference_${i + 1}`)?.value) && get(`weight_${i + 1}`)?.value > 0);
        const [c, s] = legacyStrengths(mode?.value, Number(share.value), active);
        get("character_strength").value = c;
        get("style_strength").value = s;
      }
      if (share) share.value = -1;
      this.snaprefSync?.(false);
      return r;
    };
    // the panel shows the pictures; skip the default image preview the upload widget would draw
    const onDraw = nodeType.prototype.onDrawBackground;
    nodeType.prototype.onDrawBackground = function () { this.imgs = undefined; return onDraw?.apply(this, arguments); };
  },
});
