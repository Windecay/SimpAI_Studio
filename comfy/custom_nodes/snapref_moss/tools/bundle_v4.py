"""Make one self-contained SnapRef Moss adapter from matching v4 exports."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import torch
from safetensors import safe_open
from safetensors.torch import save_file


def bundle(base, style, out):
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
    h = hashlib.sha256()
    with open(base, "rb") as stream:
        for block in iter(lambda: stream.read(8 << 20), b""):
            h.update(block)
    with safe_open(base, framework="pt") as b, safe_open(style, framework="pt") as s:
        metadata = s.metadata()
        m = json.loads(metadata["snapref"])
        old = json.loads(b.metadata()["snapref"])
        rank = int(old["rank"])
        if (m.get("arm") != "v4_style" or m["branch"]["base_sha256"] != h.hexdigest()
                or m["alpha"] != m["rank"] or old["alpha"] != rank or rank >= m["rank"]
                or set(b.keys()) != set(s.keys())):
            raise ValueError("Use matching unscaled v4 base and merged style exports.")
        data = {k: s.get_tensor(k) for k in s.keys()}
        for k in b.keys():
            if k == "lam":
                continue
            part = data[k]
            if k.endswith(".A"):
                part = part[:rank]
            if k.endswith(".B"):
                part = part[:, :rank]
            if not torch.equal(part, b.get_tensor(k)):
                raise ValueError(f"Base mismatch in {k}")
        data["character.lam"] = b.get_tensor("lam")
        m.update(character_rank=rank, modes=["cs","char","style","mix"])
        metadata["snapref"] = json.dumps(m, sort_keys=True)
        tmp = out.with_suffix(".part")
        save_file(data, str(tmp), metadata=metadata)
        os.replace(tmp, out)
    print(f"{out.name}: {rank} character / {m['rank']} style, all base factors verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for param in ("base","style","out"):
        parser.add_argument(param)
    args=parser.parse_args()
    bundle(args.base, args.style, args.out)
