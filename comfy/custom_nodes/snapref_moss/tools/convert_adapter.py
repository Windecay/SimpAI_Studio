"""Training export (float32, about 727 MB) -> a release file.

    python tools/convert_adapter.py <in.safetensors> <out.safetensors> [--dtype bf16|fp8] [--set key=value ...]
    python tools/convert_adapter.py --check <a.safetensors> <b.safetensors>

--dtype bf16 (default): bfloat16 matrices, about 363 MB. MOSS-Image computes in bf16 and the node casts the matrices
  to the model's dtype when it loads them, so this file gives the same pictures as the float32 one.
--dtype fp8: float8_e4m3fn matrices with one float32 scale per row (<key>_scale, [rows, 1]), about 190 MB. Each row
  is scaled so that its largest value sits at the top of FP8's range. FP8 keeps three bits of mantissa, so every
  value is rounded by up to about 6 % (about 2 % of a matrix's norm); the pictures differ slightly from the bf16
  file's. The node turns the matrices back into bf16 when it reads the file: FP8 saves disk and download, not
  memory during sampling, and it changes nothing about the speed.

lam and role stay float32 in both (they are tiny, and lam is scaled by Strength in float32 before it is cast).
The description in the header is kept, with format "snapref-moss/1", the dtype and what you add with --set.

--check: are two files the same adapter? Compares the matrices as the node will use them (in bf16) and prints the
largest relative difference of a matrix; exit code 0 when it is below 5 %."""
import argparse
import json
import sys

import torch
from safetensors import safe_open
from safetensors.torch import save_file

RELEASE_FORMAT = "snapref-moss/1"
KEEP_FLOAT32 = ("lam", "role", "character.lam", "multi.lam", "multi.role")
SCALE_SUFFIX = "_scale"
FP8_MAX = 448.0            # the largest finite float8_e4m3fn
DTYPES = {"bf16": "bfloat16", "fp8": "float8_e4m3fn, per-row float32 scale"}


def read(path):
    """({key: tensor as stored}, description)"""
    with safe_open(path, framework="pt") as f:
        meta = json.loads((f.metadata() or {}).get("snapref") or "{}")
        return {k: f.get_tensor(k) for k in f.keys()}, meta


def matrices(tensors: dict) -> dict:
    """{key: matrix in bf16, as the node uses it} (FP8 files: stored values times the per-row scale); lam and role
    in float32"""
    out = {}
    for k, t in tensors.items():
        if k.endswith(SCALE_SUFFIX) and k[:-len(SCALE_SUFFIX)] in tensors:
            continue
        if k in KEEP_FLOAT32:
            out[k] = t.float()
        elif k + SCALE_SUFFIX in tensors:
            out[k] = (t.float() * tensors[k + SCALE_SUFFIX].float()).to(torch.bfloat16)
        else:
            out[k] = t.to(torch.bfloat16)
    return out


def quantize_fp8(w: torch.Tensor):
    """(float8_e4m3fn values, float32 scale [rows, 1]): each row divided by its largest absolute value / 448"""
    w = w.float()
    scale = w.abs().amax(dim=1, keepdim=True).clamp_min(1e-12) / FP8_MAX
    return (w / scale).to(torch.float8_e4m3fn), scale


def convert(src: str, dst: str, dtype: str = "bf16", extra: dict | None = None) -> dict:
    tensors, meta = read(src)
    if meta.get("wiring") != "TA":
        raise SystemExit(f"{src}: wiring {meta.get('wiring')!r}; only TA adapters are released")
    if any(k.endswith(SCALE_SUFFIX) for k in tensors):
        raise SystemExit(f"{src} is already an FP8 file; convert from the float32 or bf16 file")
    out = {}
    for k, t in tensors.items():
        if k in KEEP_FLOAT32:
            out[k] = t.float().contiguous()
        elif dtype == "fp8":
            q, scale = quantize_fp8(t)
            out[k], out[k + SCALE_SUFFIX] = q.contiguous(), scale.contiguous()
        else:
            out[k] = t.to(torch.bfloat16).contiguous()
    meta = dict(meta, format=RELEASE_FORMAT, dtype=DTYPES[dtype], **(extra or {}))
    save_file(out, dst, metadata={"snapref": json.dumps(meta)})
    return meta


def check(a: str, b: str, limit: float = 0.05) -> dict:
    """the two files as the node uses them: how many matrices differ, and the largest relative difference"""
    ma, mb = matrices(read(a)[0]), matrices(read(b)[0])
    if set(ma) != set(mb):
        return dict(same_keys=False, only_in_one=sorted(set(ma) ^ set(mb))[:5], ok=False)
    differ, worst, worst_key = 0, 0.0, None
    for k in ma:
        x, y = ma[k].float(), mb[k].float()
        if torch.equal(x, y):
            continue
        differ += 1
        rel = float((x - y).norm() / x.norm().clamp_min(1e-12))
        if rel > worst:
            worst, worst_key = rel, k
    return dict(same_keys=True, tensors=len(ma), differ=differ, worst_rel_err=round(worst, 5), worst_key=worst_key,
                ok=worst < limit)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--dtype", choices=list(DTYPES), default="bf16")
    ap.add_argument("--check", action="store_true", help="compare two files instead of converting")
    ap.add_argument("--set", action="append", default=[], metavar="key=value", help="extra description entries, e.g. name=snapref_moss_v1")
    a = ap.parse_args()
    if not a.check:
        print(json.dumps(convert(a.src, a.dst, a.dtype, dict(s.split("=", 1) for s in a.set)), indent=1))
    r = check(a.src, a.dst)
    print(json.dumps(r))
    sys.exit(0 if r["ok"] else 1)
