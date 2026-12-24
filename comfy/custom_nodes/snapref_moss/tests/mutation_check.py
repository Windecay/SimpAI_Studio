"""Do the tests bite? Each mutation breaks one behaviour of the runtime in the source, runs the tests and expects a
failure, then puts the original text back (the file is restored from the text read before the change, never from
version control).

    python tests/mutation_check.py          # exit code 0 = every mutation was caught"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNTIME = "core/runtime.py"
MUTATIONS = [
    ("fidelity scale dropped", RUNTIME,
     "    if row_scale is not None:                                             # the negative rows read a smaller share\n",
     "    if False:\n"),
    ("weights ignored", RUNTIME, "run.lam[i], bias=run.bias)", "run.lam[i], bias=None)"),
    ("rotation from the current keys instead of f = 0", RUNTIME,
     "        a0, b0 = self._f0\n",
     "        a0, b0 = a.clone(), b.clone()\n        f_shift, keep_f = f_shift - self.f_shift, f_shift\n"),
    ("role not added to the reference stream", RUNTIME,
     "                return out + role.to(device=out.device, dtype=out.dtype)", "                return out"),
    ("kept keys ignored", RUNTIME, "                if r.keep is not None:", "                if False:"),
    ("drawing-side q increment dropped", RUNTIME,
     'q_t = add_delta(C.take(q)[:, :HW].clone(), C.take(y)[:, :HW], draw.get("q"))', "q_t = C.take(q)[:, :HW].clone()"),
    ("drawing-side o increment dropped", RUNTIME,
     '    o = add_delta(o, r, draw.get("o"), rows=C.rows_arg, tokens=img, x_selected=True)\n', ""),
    ("the store never hits", RUNTIME, "        return self.cache if self.key == key else None", "        return None"),
    ("weight patches id missing from the cache key", RUNTIME,
     "self.digest, model_token(dm), self._weights_uuid(), str(x.device)",
     "self.digest, model_token(dm), None, str(x.device)"),
    ("text-key mask not passed on", RUNTIME, "out = ops.attention(block, q, k, v, pe, to, mask=mask)", "out = ops.attention(block, q, k, v, pe, to)"),
    ("a second node chained instead of replacing", RUNTIME,
     "            m.remove_wrappers_with_key(WRAPPER_TYPE, WRAPPER_KEY)\n", "            pass\n"),
    ("rows taken from the wrapper's batch", RUNTIME, "        key = (B, cu)\n        if key not in self._rows:",
     "        key = 0\n        if key not in self._rows:"),
    ("block replacements leak into the reference stream", RUNTIME, '"optimized_attention_override", "patches_replace")',
     '"optimized_attention_override")'),
    ("release keeps the adapters on the device", RUNTIME, "        self.clear()\n        AD.release_all()\n", "        self.clear()\n"),
]


def main() -> int:
    caught = 0
    for name, rel, old, new in MUTATIONS:
        path = ROOT / rel
        src = path.read_text(encoding="utf-8")
        if src.count(old) != 1:
            print(f"BROKEN  {name}: the text to change occurs {src.count(old)} times")
            continue
        path.write_text(src.replace(old, new), encoding="utf-8")
        try:
            r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-x", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                               capture_output=True, text=True)
        finally:
            path.write_text(src, encoding="utf-8")
        assert path.read_text(encoding="utf-8") == src
        red = r.returncode != 0
        caught += red
        where = [line for line in r.stdout.splitlines() if line.startswith(("FAILED", "ERROR"))][:1]
        print(("caught  " if red else "MISSED  ") + name + (f"  <- {where[0][:110]}" if where else ""))
    print(f"{caught}/{len(MUTATIONS)} mutations caught")
    return 0 if caught == len(MUTATIONS) else 1


if __name__ == "__main__":
    sys.exit(main())
