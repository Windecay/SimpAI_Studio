// The panel's decisions that do not need a browser (node tests/test_ui.mjs). The module imports ComfyUI's app, so
// the three exported functions are cut out of the source and evaluated on their own.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const src = readFileSync(fileURLToPath(new URL("../web/snapref_moss.js", import.meta.url)), "utf8");

function cut(name) {
  const start = src.indexOf(`export function ${name}(`);
  assert.ok(start >= 0, `${name} is exported`);
  const end = src.indexOf("\n}\n", start);
  return new Function(`${src.slice(start, end + 2).replace("export ", "")}; return ${name};`)();
}

const pickSlot = cut("pickSlot");
const fidelityHint = cut("fidelityHint");
const statusNotice = cut("statusNotice");

// a pasted or dropped picture goes to the first free slot, then to a new slot, and only then replaces the first
assert.deepEqual(pickSlot([false, false, false, false], 2, 4), { slot: 0, shown: 2 });
assert.deepEqual(pickSlot([true, false, false, false], 2, 4), { slot: 1, shown: 2 });
assert.deepEqual(pickSlot([true, true, false, false], 2, 4), { slot: 2, shown: 3 });
assert.deepEqual(pickSlot([true, true, true, false], 3, 4), { slot: 3, shown: 4 });
assert.deepEqual(pickSlot([true, true, true, true], 4, 4), { slot: 0, shown: 4 });
assert.deepEqual(pickSlot([false, true, false, false], 3, 4), { slot: 0, shown: 3 });

// the hint follows the tested ranges, and every value has one
assert.match(fidelityHint(1), /keeps every detail/);
assert.match(fidelityHint(0.6), /change the outfit/);
assert.match(fidelityHint(0.3), /starts to drift/);
assert.match(fidelityHint(0), /character itself drifts/);
for (let f = 0; f <= 1.0001; f += 0.05) assert.ok(fidelityHint(f).length > 10);

// the warning line: nothing when all is well or unknown, the adapter first, background removal only with a picture
const ready = { matting: { ready: true }, adapters: ["a.safetensors"] };
assert.equal(statusNotice(null, 1), "");
assert.equal(statusNotice(ready, 2), "");
assert.match(statusNotice({ matting: { ready: false }, adapters: [] }, 1), /No adapter file/);
assert.match(statusNotice({ matting: { ready: false }, adapters: ["a.safetensors"] }, 1), /Backgrounds are not removed/);
assert.equal(statusNotice({ matting: { ready: false }, adapters: ["a.safetensors"] }, 0), "");

// values are kept in hidden widgets under these names: the Python node must define the same ones
for (const name of ["reference_", "weight_", "strength", "fidelity"]) assert.ok(src.includes(name));
assert.ok(src.includes('const NODE = "SnapRefMoss"') && src.includes("const MAX_REFERENCES = 8"));
assert.deepEqual(cut('parseRoles')("style,cs,char",4), ["style","cs","char","style"]);
assert.deepEqual(cut('rolesAfterRemove')(["char","style","cs","char"],2,4), ["char","cs","char","style"]);
const legacy = cut("legacyStrengths");
assert.deepEqual(legacy("Mix", .6, ["style","char"]), [.4,.6]);
assert.deepEqual(legacy("Mix", .6, ["cs"]), [.4,.6]);
assert.deepEqual(legacy("Mix", .6, ["style"]), [1,1]);
assert.deepEqual(legacy("Character & Style", 1, ["char"]), [0,1]);
assert.deepEqual(legacy("Character", .5, ["char"]), [1,1]);
console.log("ui tests passed");
