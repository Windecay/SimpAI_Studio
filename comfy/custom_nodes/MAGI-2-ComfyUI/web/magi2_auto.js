import { app } from "../../scripts/app.js";

// Load Model: these fields count only when vram_preset is Manual. Grey them out otherwise.
const MANUAL_ONLY = ["vram_cache_gb", "experts_per_batch", "token_chunk"];

function refresh(node) {
    const preset = node.widgets?.find((w) => w.name === "vram_preset");
    if (!preset) return;
    for (const w of node.widgets) if (MANUAL_ONLY.includes(w.name)) w.disabled = preset.value !== "Manual";
    node.setDirtyCanvas?.(true, true);
}

app.registerExtension({
    name: "MAGI2.AutoFields",
    nodeCreated(node) {
        if (node.comfyClass !== "MAGI2LoadModel") return;
        const preset = node.widgets?.find((w) => w.name === "vram_preset");
        if (!preset) return;
        const before = preset.callback;
        preset.callback = function (...args) {
            const out = before?.apply(this, args);
            refresh(node);
            return out;
        };
        const configured = node.onConfigure;
        node.onConfigure = function (...args) {
            const out = configured?.apply(this, args);
            refresh(node);
            return out;
        };
        refresh(node);
    },
});
