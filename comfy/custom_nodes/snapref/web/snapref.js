// SnapRef (simple node) front end: a "reference card" panel in the node.
// - Up to eight picture slots in two columns, each with upload, removal and its own Strength.
// - The raw filename combos and the strength number widgets are hidden (they still hold and save the values).
// - Mode and Fidelity are drawn as a segmented switch and a slider in the same panel; adapter stays a normal widget.
// - Each mode has its own accent colour, card labels, Fidelity hint and prompt line. The Style button is dimmed for
//   an adapter that GET /snapref/adapters reports without a style branch (a saved Style value is kept, with a warning).
// - Mix: every card has its own mode (C&S / Char / Style), kept in the hidden mix_roles text ("char,style,..."),
//   so a character picture and a style picture work in one generation. Mix is dimmed like Style.
// - Two characters: one check under the cards (the hidden two_characters toggle). On, every character picture is a
//   different character, two at most. Dimmed in Style, in a mode the node does not offer it in, and for an adapter
//   that GET /snapref/adapters reports without a 2-character branch (a saved value is kept, with a warning).
// SnapRef (Mix), the socket node: coloured character / style sockets and a strip that says what is connected.
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE = "SnapRefSimple";
const MIX_NODE = "SnapRefMixSockets";
const MIX_ROW = 34;      // extra height of a card row in Mix (the role switch)
const PANEL_MIN = 408;   // smallest panel height (px); the panel grows with the node
const MAX_REFERENCES = 8;
const HIDDEN = ["reference", "reference_2", "strength", "strength_2", "mode", "fidelity", "upload", "image_upload", "mix_roles", "two_characters"];
for (let i = 3; i <= MAX_REFERENCES; i++) HIDDEN.push(`reference_${i}`, `strength_${i}`);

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
function pickSlot(filled, shown, max) {
  const empty = filled.slice(0, shown).findIndex((f) => !f);
  if (empty >= 0) return { slot: empty, shown };
  if (shown < max) return { slot: shown, shown: shown + 1 };
  return { slot: 0, shown };
}

// What the panel says in each mode (accent colour, card labels, empty cards, prompt line, Fidelity hint).
// Takes the mode name or its key; anything else gets the Character & Style copy.
function modeCopy(mode) {
  const keep = "1 keeps every detail of the picture · lower follows your prompt more freely";
  const all = [
    { name: "Character & Style", key: "cs", accent: "#ff6b35", tag: "REFERENCE", empty1: "Character picture",
      emptyN: "optional · same character", prompt: "Write only the scene", fidelity: keep },
    { name: "Character", key: "char", accent: "#5b9cf5", tag: "REFERENCE", empty1: "Character picture",
      emptyN: "optional · same character", prompt: "Write the scene · add artist tags for the style", fidelity: keep },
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
function parseRoles(text, count) {
  const parts = String(text ?? "").split(",").map((part) => part.trim());
  return Array.from({ length: count }, (_, i) => (["cs", "char", "style"].includes(parts[i]) ? parts[i] : i === 0 ? "char" : "style"));
}

// The roles after slot (1-based) was removed from `count` shown slots: the later slots move up with their pictures
// and the freed last slot goes back to its default.
function rolesAfterRemove(roles, slot, count) {
  const out = roles.slice();
  if (count > 2) for (let i = slot - 1; i < count - 1; i++) out[i] = roles[i + 1];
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
function roleCopy(role, duo = false) {
  const same = duo ? "optional · the other character" : "optional · same character";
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
function socketStatus(character, style, characterMode) {
  const says = (n) => (n ? `${n} connected` : "not connected");
  const role = characterMode === "Character & Style" ? "cs" : "char";
  const prompt = character + style === 0 ? "Connect a character or a style picture"
    : mixPrompt([role, "style"], [character > 0, style > 0]);
  return { character: says(character), style: says(style), prompt };
}

// Can this adapter run Style? true / false from GET /snapref/adapters ({adapters: {file: {modes, style}}});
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
  if (mode === "Style" || mode === "style") return "This adapter has no Style mode. Choose snapref_v2s_pre or another style adapter.";
  if (mode === "Mix" || mode === "mix") return "This adapter has no Style mode, which Mix needs. Choose snapref_v2s_pre or another style adapter.";
  return "";
}

// A click on a mode button: the dim Style and Mix buttons do nothing (a saved value is never changed here).
function pickMode(current, clicked, support) {
  return (clicked === "Style" || clicked === "Mix") && support === false ? current : clicked;
}

function modeButton(mode, current, support) {
  const dis = (mode === "Style" || mode === "Mix") && support === false;
  return { on: mode === current, dis, title: dis ? `${mode} needs an adapter with a style branch (e.g. snapref_v2s_pre)` : "" };
}

// Does this adapter have a 2-character branch? true / false from GET /snapref/adapters ({adapters: {file: {duo}}});
// null when unknown, as styleSupport.
function duoSupport(info, adapter) {
  if (!info || typeof info !== "object") return null;
  const table = info.adapters && typeof info.adapters === "object" ? info.adapters : info;
  const entry = Object.prototype.hasOwnProperty.call(table, adapter) ? table[adapter] : null;
  if (!entry || typeof entry !== "object" || entry.error || typeof entry.duo !== "boolean") return null;
  return entry.duo;
}

// The mode keys the Two characters check works in: the list GET /snapref/adapters sends (two_characters); every
// mode that reads a character when it sends none.
function duoModes(info) {
  return info && Array.isArray(info.two_characters) ? info.two_characters : ["cs", "char", "mix"];
}

// The Two characters check in this mode: on = the saved value; dimmed where it does nothing or cannot work. note is
// the text next to the check: what it does, or, when it is dimmed, why (visible without hovering).
function duoCheck(mode, on, support, modes) {
  const key = modeCopy(mode).key;
  let dis = false;
  let note = "every picture is a different character";
  let title = "On: every picture is a different character, two at most (off: every picture is the same character). "
    + "With one picture, describe the other character in the prompt.";
  if (key === "style") { dis = true; note = "not used in Style"; title = "Style takes no character from the pictures"; }
  else if (!modes.includes(key)) { dis = true; note = `not available in ${mode}`; title = `Two characters is not available in ${mode}`; }
  else if (support === false) {
    dis = true;
    note = "this adapter has no 2-character branch";
    title = "This adapter has no 2-character branch. Choose an adapter that has one (SnapRef v3 and later).";
  }
  return { on: !!on, dis, title, note };
}

// A click on the check: a dimmed check can only be turned off.
function pickDuo(on, dis) {
  return dis ? false : !on;
}

// The check as a workflow saved it. A workflow saved before the check existed carries another widget's value in its
// place (the upload widget's "image"), which would read as on: only a saved true is on.
function savedDuo(value) {
  return value === true;
}

// Card labels with the check on: the pictures are two characters, not one.
function duoCopy(copy, on) {
  if (!on || (copy.key !== "cs" && copy.key !== "char")) return copy;
  return { ...copy, tag: "CHARACTER", emptyN: "optional · the other character",
    prompt: copy.key === "cs" ? "Write only the scene" : "Write the scene · add artist tags for the style" };
}

// The prompt line with the check on, from the number of character pictures: with one, the prompt describes the
// other character (as trained). null = the check changes nothing (no character picture).
function duoPrompt(characters, base) {
  if (characters < 1) return null;
  if (characters === 1) return "Describe the OTHER character, then the scene · keep the people tag (e.g. 1girl, 1boy)";
  return `${base} · keep the people tag (e.g. 2girls)`;
}

// The warning with the check on: a mode or an adapter it cannot work with, or more than two character pictures.
function duoNotice(mode, on, support, modes, characters) {
  if (!on) return "";
  const key = modeCopy(mode).key;
  if (key === "style") return "";
  if (!modes.includes(key)) return `Two characters is not available in ${mode}. Turn it off, or use Character & Style.`;
  if (support === false) return "This adapter has no 2-character branch. Choose a SnapRef v3 adapter or turn Two characters off.";
  if (characters > 2) return "Two characters: one picture per character, two at most.";
  return "";
}

let adapterInfoCache = null;
let adapterInfoPending = null;

function hasAdapterEntry(info, adapter) {
  if (!info || typeof info !== "object") return false;
  if (!adapter) return true;
  const table = info.adapters && typeof info.adapters === "object" ? info.adapters : info;
  return Object.prototype.hasOwnProperty.call(table, adapter);
}

async function fetchAdapterInfo(adapter = null) {
  if (hasAdapterEntry(adapterInfoCache, adapter)) return adapterInfoCache;
  if (!adapterInfoPending) {
    adapterInfoPending = (async () => {
      try {
        const resp = await api.fetchApi("/snapref/adapters");
        const data = resp.ok ? await resp.json() : null;
        if (data) adapterInfoCache = data;
        return data;
      } catch { return null; }
      finally { adapterInfoPending = null; }
    })();
  }
  return adapterInfoPending;
}

function viewUrl(name) {
  if (!name || name === "none") return null;
  const parts = name.split("/");
  const filename = parts.pop();
  return api.apiURL(`/view?filename=${encodeURIComponent(filename)}&type=input&subfolder=${encodeURIComponent(parts.join("/"))}&preview=webp;85`);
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
  if (document.getElementById("snapref-css")) return;
  const s = document.createElement("style");
  s.id = "snapref-css";
  s.textContent = `
  .sr-panel { --sr-bg: #16171b; --sr-card: #1e2026; --sr-line: #2c2f37; --sr-text: #e8e9ec; --sr-dim: #8b909b;
    --sr-accent: #ff6b35; box-sizing: border-box; width: 100%; height: 100%; min-height: ${PANEL_MIN}px; overflow: hidden; padding: 10px; display: flex;
    flex-direction: column; gap: 10px; background: var(--sr-bg); border-radius: 12px; color: var(--sr-text);
    font: 500 12px/1.3 Inter, "Segoe UI", system-ui, sans-serif; user-select: none; }
  .sr-modebar { display: flex; gap: 8px; height: 38px; flex: 0 0 38px; }
  .sr-add { flex: 0 0 38px; width: 38px; height: 38px; padding: 0; border: 1px solid #4a4f5c; border-radius: 9px;
    background: var(--sr-card); color: var(--sr-text); font: 24px/1 system-ui; cursor: pointer; }
  .sr-add[hidden], .sr-card[hidden] { display: none; }
  .sr-add:disabled { opacity: .35; cursor: default; }
  .sr-seg { display: grid; flex: 1; min-width: 0; grid-auto-flow: column; grid-auto-columns: minmax(0, auto); background: var(--sr-card);
    border: 1px solid var(--sr-line); border-radius: 9px; padding: 3px; gap: 3px; }
  .sr-seg button { border: 0; border-radius: 7px; padding: 7px 6px; background: transparent; color: var(--sr-dim);
    font: inherit; font-weight: 600; cursor: pointer; transition: background .15s, color .15s;
    min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sr-seg button:hover { color: var(--sr-text); }
  .sr-seg button.on { background: #2a2d35; color: var(--sr-text); box-shadow: inset 0 0 0 1px #3a3e48, inset 0 -2px 0 var(--sr-accent); }
  .sr-seg button.dis { opacity: .4; cursor: not-allowed; }
  .sr-seg button.dis:hover { color: var(--sr-dim); }
  .sr-seg button.on.dis { opacity: .6; }
  .sr-cards { display: grid; grid-template-columns: 1fr 1fr; grid-auto-rows: minmax(180px, 1fr); gap: 10px; flex: 1 1 auto; min-height: 0; }
  .sr-card { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; }
  .sr-pic { position: relative; flex: 1 1 auto; min-height: 150px; border-radius: 10px; overflow: hidden;
    background: var(--sr-card); border: 1px dashed var(--sr-line); cursor: pointer; display: grid; place-items: center;
    transition: border-color .15s, transform .15s; }
  .sr-pic:hover { border-color: #4a4f5c; }
  .sr-pic.drag { border-color: var(--sr-accent); border-style: solid; }
  .sr-pic.has { border-style: solid; }
  .sr-pic img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 22%; }
  .sr-empty { text-align: center; color: var(--sr-dim); padding: 10px; pointer-events: none; }
  .sr-empty .sr-plus { display: block; width: 28px; height: 28px; margin: 0 auto 6px; border-radius: 50%;
    border: 1.5px solid #4a4f5c; line-height: 25px; font-size: 18px; color: #c9ccd3; }
  .sr-empty b { display: block; color: #c9ccd3; font-weight: 600; margin-bottom: 2px; }
  .sr-label { position: absolute; left: 7px; bottom: 7px; padding: 3px 8px; border-radius: 6px; font-size: 10px;
    font-weight: 700; letter-spacing: .06em; background: rgba(12,13,16,.82); color: #fff; }
  .sr-label::before { content: ""; display: inline-block; width: 6px; height: 6px; margin-right: 5px; border-radius: 50%;
    background: var(--sr-accent); vertical-align: 1px; }
  .sr-x { position: absolute; right: 7px; top: 7px; width: 24px; height: 24px; border-radius: 7px; border: 0;
    background: rgba(12,13,16,.82); color: #e9eaee; font-size: 14px; line-height: 24px;
    cursor: pointer; opacity: 1; transition: background .15s; }
  .sr-pic.has:hover .sr-x { opacity: 1; }
  .sr-x:hover { background: var(--sr-accent); }
  .sr-slider { display: grid; grid-template-columns: auto 1fr 34px; align-items: center; gap: 8px; }
  .sr-slider label { color: var(--sr-dim); font-weight: 600; }
  .sr-slider output { text-align: right; font-variant-numeric: tabular-nums; color: var(--sr-text); font-weight: 600; }
  .sr-slider input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 4px; border-radius: 4px;
    background: linear-gradient(90deg, var(--sr-accent) var(--p, 50%), #33363f var(--p, 50%)); outline: none; }
  .sr-slider input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 14px; height: 14px; border-radius: 50%;
    background: #fff; border: 0; box-shadow: 0 1px 3px rgba(0,0,0,.5); cursor: pointer; }
  .sr-slider input[type=range]::-moz-range-thumb { width: 14px; height: 14px; border-radius: 50%; background: #fff; border: 0; }
  .sr-card.off .sr-slider { opacity: .35; pointer-events: none; }
  .sr-foot { border-top: 1px solid var(--sr-line); padding-top: 10px; margin-top: auto; }
  .sr-hint { color: var(--sr-dim); font-size: 11px; font-weight: 500; margin-top: 4px; }
  .sr-prompt { color: #c9ccd3; font-size: 11px; font-weight: 500; margin-top: 8px; }
  .sr-prompt b { color: var(--sr-accent); font-weight: 700; margin-right: 6px; }
  .sr-warn { color: #ffb454; font-size: 11px; font-weight: 600; margin-top: 4px; }
  .sr-warn[hidden] { display: none; }
  .sr-duo { display: flex; align-items: center; gap: 8px; width: 100%; margin: 0 0 10px; padding: 0; border: 0;
    background: none; color: #c9ccd3; font: inherit; font-size: 12px; font-weight: 600; text-align: left; cursor: pointer; }
  .sr-duo i { flex: 0 0 16px; width: 16px; height: 16px; border: 1px solid #4a4f5c; border-radius: 4px; box-sizing: border-box; }
  .sr-duo.on i { background: var(--sr-accent); border-color: var(--sr-accent); box-shadow: inset 0 0 0 3px #1d1f25; }
  .sr-duo span { color: var(--sr-dim); font-weight: 500; }
  .sr-duo.dis { cursor: default; }
  .sr-duo.dis i, .sr-duo.dis b { opacity: .4; }
  .sr-duo.dis span { color: #ffb454; }
  .sr-role { display: grid; flex: 0 0 auto; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 3px; padding: 3px;
    background: var(--sr-card); border: 1px solid var(--sr-line); border-radius: 8px; }
  .sr-role[hidden] { display: none; }
  .sr-role button { border: 0; border-radius: 6px; padding: 4px 2px; min-width: 0; background: transparent; color: var(--sr-dim);
    font: inherit; font-size: 11px; font-weight: 600; white-space: nowrap; cursor: pointer; transition: background .15s, color .15s; }
  .sr-role button:hover { color: var(--sr-text); }
  .sr-role button.on { background: #2a2d35; color: var(--sr-text); box-shadow: inset 0 0 0 1px #3a3e48, inset 0 -2px 0 var(--sr-accent); }
  .sr-panel[data-mode="mix"] .sr-cards { grid-auto-rows: minmax(${180 + MIX_ROW}px, 1fr); }
  .sr-mixbar { box-sizing: border-box; width: 100%; height: 100%; overflow: hidden; padding: 9px 11px; display: flex; flex-direction: column; gap: 7px;
    background: #16171b; border-radius: 10px; color: #e8e9ec; font: 500 11px/1.3 Inter, "Segoe UI", system-ui, sans-serif;
    user-select: none; --sr-accent: #5b9cf5; }
  .sr-chips { display: flex; flex-wrap: wrap; gap: 4px 16px; }
  .sr-chip { display: flex; align-items: center; gap: 6px; font-size: 10px; font-weight: 700; letter-spacing: .06em; }
  .sr-chip i { width: 7px; height: 7px; border-radius: 50%; background: var(--c); }
  .sr-chip span { color: #8b909b; font-size: 11px; font-weight: 500; letter-spacing: 0; }
  .sr-chip.off { opacity: .45; }
  .sr-mixbar .sr-prompt { margin-top: 0; }
  `;
  document.head.appendChild(s);
}

function slider(label, min, max, step, get, set, onCommit) {
  const el = document.createElement("div");
  el.className = "sr-slider";
  el.innerHTML = `<label>${label}</label><input type="range" min="${min}" max="${max}" step="${step}"><output></output>`;
  const r = el.querySelector("input");
  const o = el.querySelector("output");
  const paint = () => {
    o.textContent = Number(r.value).toFixed(2);
    r.style.setProperty("--p", `${((r.value - min) / (max - min)) * 100}%`);
  };
  r.addEventListener("input", () => { set(Number(r.value)); paint(); });
  r.addEventListener("change", () => { onCommit?.(Number(r.value)); });
  r.addEventListener("pointerdown", (e) => e.stopPropagation());
  return { el, sync: () => { r.value = get(); paint(); } };
}

function picture(node, slot, w, remove, copy, mix) {
  let uploadVersion = 0;
  const card = document.createElement("div");
  card.className = "sr-card";
  const pic = document.createElement("div");
  pic.className = "sr-pic";
  const label = document.createElement("div");
  label.className = "sr-label";
  const x = document.createElement("button");
  x.className = "sr-x";
  x.title = slot === 1 ? "replace" : "remove";
  x.textContent = slot === 1 ? "↻" : "×";
  x.setAttribute("aria-label", slot === 1 ? "Replace reference" : `Remove reference ${slot}`);
  pic.setAttribute("role", "button");
  pic.tabIndex = 0;
  pic.setAttribute("aria-label", `Choose reference ${slot}`);
  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/png,image/jpeg,image/webp";
  file.style.display = "none";
  const strength = slider("Strength", 0, 2, 0.05, () => w.strength?.value ?? 1, (v) => { w.strength.value = v; }, () => node.setDirtyCanvas(true, false));
  strength.el.title = "Linear: 1 = as trained, 0 = off, 2 = twice. (SnapRef (Advanced) strength is log scale: 0 = as trained.)";
  const roleBar = document.createElement("div");
  roleBar.className = "sr-role";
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

  let imgEl = null;
  let imgUrl = null;
  let emptyEl = null;
  let emptyHead = null;
  let emptySub = null;

  const render = () => {
    const url = viewUrl(w.name?.value);
    const role = mix?.on() ? roleCopy(mix.role(slot), mix.duo?.()) : null;   // Mix: the card has its own mode, colour and labels
    const c = role ? { tag: role.tag, empty1: role.empty, emptyN: role.more } : copy();
    const n = role ? mix.rank(slot) : slot;   // the number on the card
    if (role) card.style.setProperty("--sr-accent", role.accent);
    else card.style.removeProperty("--sr-accent");
    roleBar.hidden = !role;
    roleButtons.forEach((b) => {
      const on = !!role && b.dataset.role === role.key;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", String(on));
    });
    label.textContent = n === 1 ? c.tag : `${c.tag} ${n}`;
    if (url) {
      if (emptyEl) { emptyEl.remove(); emptyEl = emptyHead = emptySub = null; }
      if (imgUrl !== url) {
        if (!imgEl) {
          imgEl = document.createElement("img");
          imgEl.draggable = false;
          imgEl.decoding = "async";
          imgEl.loading = "lazy";
          pic.prepend(imgEl);
        }
        imgEl.src = url;
        imgUrl = url;
      }
    } else {
      if (imgEl) { imgEl.remove(); imgEl = null; imgUrl = null; }
      if (!emptyEl) {
        emptyEl = document.createElement("div");
        emptyEl.className = "sr-empty";
        const plus = document.createElement("span");
        plus.className = "sr-plus";
        plus.textContent = "+";
        emptyHead = document.createElement("b");
        emptySub = document.createTextNode("");
        emptyEl.append(plus, emptyHead, emptySub);
        pic.prepend(emptyEl);
      }
      emptyHead.textContent = n === 1 ? c.empty1 : `${c.tag === "STYLE" ? "Artwork" : "Reference"} ${n}`;
      emptySub.nodeValue = slot === 1 ? "click or drop" : c.emptyN;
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
    if (slot === 1) { file.click(); return; }
    remove(slot);
  });
  pic.append(label, x, file);
  card.append(pic, roleBar, strength.el);
  return { el: card, render, setFile, invalidateUpload: () => { uploadVersion++; } };
}

// SnapRef (Mix), the socket node: the character and style sockets take the colours the panel uses for those modes,
// and a strip under the widgets says what is connected and what to write in the prompt.
function mixSocketsUi(nodeType) {
  const CHARACTER = "#5b9cf5";
  const STYLE = "#a98bf5";
  const onCreated = nodeType.prototype.onNodeCreated;
  nodeType.prototype.onNodeCreated = function () {
    const r = onCreated?.apply(this, arguments);
    const node = this;
    const bar = document.createElement("div");
    bar.className = "sr-mixbar";
    const chips = document.createElement("div");
    chips.className = "sr-chips";
    const chip = (name, color) => {
      const el = document.createElement("div");
      el.className = "sr-chip";
      el.style.setProperty("--c", color);
      const text = document.createElement("span");
      el.append(document.createElement("i"), name, text);
      chips.appendChild(el);
      return { el, text };
    };
    const character = chip("CHARACTER", CHARACTER);
    const style = chip("STYLE", STYLE);
    const prompt = document.createElement("div");
    prompt.className = "sr-prompt";
    const tag = document.createElement("b");
    tag.textContent = "Prompt";
    const promptText = document.createElement("span");
    prompt.append(tag, promptText);
    bar.append(chips, prompt);
    // two rows of text (the chips, the prompt line) with room for the prompt line to wrap once
    const HEIGHT = 74;
    const dom = node.addDOMWidget("snapref_mix_status", "SNAPREF_MIX_STATUS", bar, { serialize: false, hideOnZoom: false, getMinHeight: () => HEIGHT });
    dom.computeLayoutSize = () => ({ minHeight: HEIGHT, maxHeight: HEIGHT, minWidth: 340 });
    const modeW = node.widgets?.find((w) => w.name === "character_mode");
    const pictures = (side) => (node.inputs || []).filter((i) => i.type === "IMAGE" && i.name.startsWith(side));
    const sync = () => {
      for (const [side, color] of [["character", CHARACTER], ["style", STYLE]]) {
        for (const input of pictures(side)) { input.color_on = color; input.color_off = color; }
      }
      const linked = (side) => pictures(side).filter((i) => i.link != null).length;
      const status = socketStatus(linked("character"), linked("style"), modeW?.value);
      character.text.textContent = status.character;
      character.el.classList.toggle("off", !linked("character"));
      style.text.textContent = status.style;
      style.el.classList.toggle("off", !linked("style"));
      bar.style.setProperty("--sr-accent", linked("style") && !linked("character") ? STYLE : CHARACTER);
      promptText.textContent = status.prompt;
      node.setDirtyCanvas(true, true);
    };
    node.snaprefMixSync = sync;
    if (modeW) {
      const cb = modeW.callback;
      modeW.callback = function () { const v = cb?.apply(this, arguments); sync(); return v; };
    }
    setTimeout(sync, 0);
    const want = node.computeSize();
    node.setSize([Math.max(want[0], node.size[0], 360), Math.max(want[1], node.size[1])]);   // the chips fit in one row
    return r;
  };
  for (const hook of ["onConnectionsChange", "onConfigure"]) {
    const original = nodeType.prototype[hook];
    nodeType.prototype[hook] = function () {
      const r = original?.apply(this, arguments);
      setTimeout(() => this.snaprefMixSync?.(), 0);
      return r;
    };
  }
}

app.registerExtension({
  name: "SnapRef.SimpleNode",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name === MIX_NODE) { css(); mixSocketsUi(nodeType); return; }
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
      panel.className = "sr-panel";

      const seg = document.createElement("div");
      seg.className = "sr-seg";
      const modeW = W("mode");
      const adapterW = W("adapter");
      let adapterInfo = null;   // GET /snapref/adapters; null = unknown
      const support = () => styleSupport(adapterInfo, adapterW?.value);
      const modes = modeW?.options?.values || ["Character & Style", "Character"];
      const segButtons = modes.map((m) => {
        const b = document.createElement("button");
        b.textContent = m;
        b.addEventListener("click", (e) => {
          e.stopPropagation();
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
      cards.className = "sr-cards";
      node.properties ??= {};
      const refWidgets = Array.from({ length: MAX_REFERENCES }, (_, i) => ({
        name: W(i ? `reference_${i + 1}` : "reference"), strength: W(i ? `strength_${i + 1}` : "strength"),
      }));
      const rolesW = W("mix_roles");   // "char,style,...": the mode of every slot in Mix
      const roles = () => parseRoles(rolesW?.value, MAX_REFERENCES);
      const duoW = W("two_characters");   // the Two characters check (absent on an older node)
      const duoState = () => duoCheck(modeW?.value, duoW?.value, duoSupport(adapterInfo, adapterW?.value), duoModes(adapterInfo));
      const duoOn = () => { const state = duoState(); return state.on && !state.dis; };
      const mix = {
        duo: duoOn,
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
        const count = node.properties.snapref_slots;
        pictures.slice(slot - 1).forEach(p => p.invalidateUpload());
        if (count > 2) {
          for (let i = slot - 1; i < count - 1; i++) {
            refWidgets[i].name.value = refWidgets[i + 1].name.value;
            refWidgets[i].strength.value = refWidgets[i + 1].strength.value;
          }
          node.properties.snapref_slots = count - 1;
        }
        refWidgets[count - 1].name.value = "none";
        refWidgets[count - 1].strength.value = 1;
        if (rolesW) rolesW.value = rolesAfterRemove(roles(), slot, count).join(",");
        syncAll();
        node.setDirtyCanvas(true, true);
      };
      const pictures = refWidgets.map((w, i) => picture(node, i + 1, w, remove, () => duoCopy(modeCopy(modeW?.value), duoOn()), mix));
      node.snaprefCancelUploads = () => pictures.forEach(p => p.invalidateUpload());
      cards.append(...pictures.map(p => p.el));
      const add = document.createElement("button");
      add.className = "sr-add";
      add.textContent = "+";
      add.setAttribute("aria-label", "Add reference");
      add.addEventListener("pointerdown", e => e.stopPropagation());
      add.addEventListener("click", (e) => {
        e.stopPropagation();
        if (node.properties.snapref_slots >= MAX_REFERENCES) return;
        node.properties.snapref_slots++;
        syncAll();
        node.setDirtyCanvas(true, true);
      });
      const modebar = document.createElement("div");
      modebar.className = "sr-modebar";
      modebar.append(seg, add);

      const foot = document.createElement("div");
      foot.className = "sr-foot";
      const duo = document.createElement("button");
      duo.className = "sr-duo";
      duo.setAttribute("role", "checkbox");
      const duoLabel = document.createElement("span");
      const duoName = document.createElement("b");
      duoName.textContent = "Two characters";
      duo.append(document.createElement("i"), duoName, duoLabel);
      duo.hidden = !duoW;
      duo.addEventListener("pointerdown", (e) => e.stopPropagation());
      duo.addEventListener("click", (e) => {
        e.stopPropagation();
        if (!duoW) return;
        const next = pickDuo(!!duoW.value, duoState().dis);
        if (next !== !!duoW.value) { duoW.value = next; duoW.callback?.(next); }
        syncPanel(false);
        node.setDirtyCanvas(true, true);
      });
      const fidW = W("fidelity");
      const fid = slider("Fidelity", 0, 1, 0.05, () => fidW?.value ?? 1, (v) => { fidW.value = v; }, () => node.setDirtyCanvas(true, false));
      const hint = document.createElement("div");
      hint.className = "sr-hint";
      const promptLine = document.createElement("div");
      promptLine.className = "sr-prompt";
      const promptTag = document.createElement("b");
      promptTag.textContent = "Prompt";
      const promptText = document.createElement("span");
      promptLine.append(promptTag, promptText);
      const warn = document.createElement("div");
      warn.className = "sr-warn";
      warn.setAttribute("role", "status");
      warn.hidden = true;
      foot.append(duo, fid.el, hint, promptLine, warn);

      panel.append(modebar, cards, foot);
      let rows = 1;
      const minHeight = () => PANEL_MIN + (rows - 1) * 240 + (mix.on() ? rows * MIX_ROW : 0);
      const dom = node.addDOMWidget("snapref_panel", "SNAPREF_PANEL", panel, {
        serialize: false, hideOnZoom: false, getMinHeight: minHeight,
      });
      // no maxHeight: the frontend gives the panel all the height the node has left, so resizing the node resizes it
      dom.computeLayoutSize = () => ({ minHeight: minHeight(), minWidth: 360 });

      const syncAll = (resize = true) => {
        segButtons.forEach((b) => b.classList.toggle("on", b.textContent === modeW?.value));
        const lastFilled = refWidgets.reduce((last, w, i) => viewUrl(w.name?.value) ? i + 1 : last, 0);
        const saved = Number(node.properties.snapref_slots);
        const count = Math.min(MAX_REFERENCES, Math.max(2, Number.isInteger(saved) ? saved : 2, lastFilled));
        node.properties.snapref_slots = count;
        pictures.forEach((p, i) => { p.el.hidden = i >= count; if (i < count) p.render(); });
        add.hidden = refWidgets.filter(w => viewUrl(w.name?.value)).length < 2;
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
        const mode = modeW?.value;
        const copy = modeCopy(mode);
        const s = support();
        panel.style.setProperty("--sr-accent", copy.accent);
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
        hint.textContent = copy.fidelity;
        const filled = refWidgets.map((w) => !!viewUrl(w.name?.value));
        const base = mix.on() ? mixPrompt(roles(), filled) : copy.prompt;
        // character pictures: every picture, in Mix those whose role is not style
        const characters = filled.filter((f, i) => f && (!mix.on() || roles()[i] !== "style")).length;
        const state = duoState();
        duo.classList.toggle("on", state.on);
        duo.classList.toggle("dis", state.dis);
        duo.setAttribute("aria-checked", String(state.on));
        duo.setAttribute("aria-disabled", String(state.dis));
        duo.title = state.title;
        duoLabel.textContent = state.note;   // dimmed: the reason, in the warning colour
        promptText.textContent = (duoOn() && duoPrompt(characters, base)) || base;
        warn.textContent = modeNotice(mode, s)
          || duoNotice(mode, !!duoW?.value, duoSupport(adapterInfo, adapterW?.value), duoModes(adapterInfo), characters);
        warn.hidden = !warn.textContent;
      };
      const syncPanel = (resize = true) => { syncAll(resize); syncMode(); };
      node.snaprefSync = syncPanel;
      let infoVersion = 0;
      const refreshAdapterInfo = async () => {
        const version = ++infoVersion;
        const info = await fetchAdapterInfo(adapterW?.value);
        if (version !== infoVersion) return;   // a newer request answers for the current adapter
        adapterInfo = info;
        syncMode();
      };
      if (adapterW) {
        const cb = adapterW.callback;
        adapterW.callback = function () { const v = cb?.apply(this, arguments); syncMode(); refreshAdapterInfo(); return v; };
      }
      // The frontend sends pasted pictures and pictures dropped on the node (outside the cards) to the upload
      // widget of `reference`, so they always replaced the first picture. Send them to a free slot instead.
      const toFreeSlot = async (file) => {
        if (!file) return false;
        const shown = Number(node.properties.snapref_slots) || 2;
        const pick = pickSlot(refWidgets.map((w) => !!viewUrl(w.name?.value)), shown, MAX_REFERENCES);
        if (pick.shown !== shown) { node.properties.snapref_slots = pick.shown; syncAll(); }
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
      // Older workflows end with upload-widget values where the new reference inputs now sit.
      if (arguments[0]?.widgets_values?.length <= 9) {
        for (let i = 3; i <= MAX_REFERENCES; i++) {
          const name = this.widgets?.find(w => w.name === `reference_${i}`);
          const strength = this.widgets?.find(w => w.name === `strength_${i}`);
          if (name) name.value = "none";
          if (strength) strength.value = 1;
        }
      }
      // a workflow saved before Mix carries another widget's value here; keep one valid mode per slot
      const rolesW = this.widgets?.find(w => w.name === "mix_roles");
      if (rolesW) rolesW.value = parseRoles(rolesW.value, MAX_REFERENCES).join(",");
      // and a workflow saved before the Two characters check carries the upload widget's value there
      const duoW = this.widgets?.find(w => w.name === "two_characters");
      if (duoW) duoW.value = savedDuo(duoW.value);
      this.snaprefSync?.(false);
      return r;
    };
    // the panel shows the pictures; skip the default image preview the upload widget would draw
    const onDraw = nodeType.prototype.onDrawBackground;
    nodeType.prototype.onDrawBackground = function () { this.imgs = undefined; return onDraw?.apply(this, arguments); };
  },
});
