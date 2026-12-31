// Models are chosen in the lists. The old path fields only show when a saved workflow uses them.
import { app } from "../../scripts/app.js";

const PATHS = new Set([
  "model_path_override",
  "lora_path_override",
  "tokenizer_dir",
  "audio_stats_override",
  "progressive_experts_dir",
]);

function tidy(node) {
  for (const w of node.widgets || []) {
    if (!PATHS.has(w.name)) continue;
    const unused = ["", "Auto"].includes(String(w.value ?? "").trim());
    w.hidden = unused;
    w.options = w.options || {};
    w.options.hidden = unused;
  }
}

app.registerExtension({
  name: "MAGI2.Paths",
  nodeCreated(node) {
    if (!String(node.comfyClass || node.type || "").startsWith("MAGI2")) return;
    tidy(node);
    const before = node.onConfigure;
    node.onConfigure = function (...args) {
      const out = before?.apply(this, args);
      tidy(this);
      return out;
    };
  },
});
