"""Resolve local GGUF components without renaming, linking or loading weights."""
from functools import lru_cache
from pathlib import Path
import struct

from modules import vlm_model_catalog as catalog


PLE = "per_layer_token_embd.weight"
PLE_BLOCK_BYTES = {2: 18, 3: 20, 6: 22, 7: 24, 8: 34, 20: 18, 30: 64}
COMPONENT_ERRORS = {
    "vector_incompatible", "vector_unavailable", "vector_conflict",
    "missing_shard", "ambiguous_shard", "invalid_shard", "missing_projector",
    "missing_mtp", "invalid_mtp", "missing_dflash", "invalid_dflash", "unsupported_dflash",
    "unsupported_ple",
}


@lru_cache(maxsize=128)
def _index(path, size, modified):
    from modules.llama_cpp_moe import _read_index
    meta, tensors = _read_index(path)
    return meta, {t["name"]: t for t in tensors}


def index(path):
    try:
        stat = path.stat()
        return _index(path, stat.st_size, stat.st_mtime_ns)
    except (OSError, ValueError, EOFError, struct.error, OverflowError):
        return {}, {}


def _matches_split(first, second, *, manual=False):
    meta, tensors = first
    other, extra = index(second)
    total = meta.get("split.tensors.count")
    if (other.get("split.no") != 1 or other.get("split.count") != 2
            or other.get("general.architecture", "qwen4exp") != "qwen4exp"
            or (total is not None and (other.get("split.tensors.count") != total
                                       or len(tensors) + len(extra) != total))
            or not extra or tensors.keys() & extra.keys()):
        return False
    # Only a pure Qwen4 lookup table can safely be shared between differently
    # named builds. Mixed shards must belong to the named set or be chosen explicitly.
    if not manual and len(extra) != 1:
        return False
    table = extra.get(PLE) or (tensors.get(PLE) if manual else None)
    if not table or table["shape"] != [128, 160003584]:
        return False
    # Bytes per 32 elements for the PLE formats accepted by Strata's GGUF loader.
    block = PLE_BLOCK_BYTES.get(table["type"])
    return bool(block and table["n_bytes"] >= 128 * 160003584 // 32 * block)


def _matches_ple(first, second):
    """Return whether ``second`` is a standalone Qwen4 PLE/n-gram table.

    External tables such as ``Qwen4-35B-A3B-ngram-BF16.gguf`` intentionally do
    not carry the split.no/split.count metadata of a normal ``-00002-of-00002``
    shard.  They are still valid when the PLE tensor itself has the Qwen4
    geometry and a format understood by the Strata loader.
    """
    meta, _ = first
    other, extra = index(second)
    if other.get("general.architecture") not in (None, "qwen4exp"):
        return False
    table = extra.get(PLE)
    if not table or table["shape"] != [128, 160003584]:
        return False
    block = PLE_BLOCK_BYTES.get(table["type"])
    if not block or table["n_bytes"] < 128 * 160003584 // 32 * block:
        return False
    # A PLE sidecar must not also contain model tensors.  This catches a
    # different full model that happens to expose a similarly shaped tensor.
    return not (set(extra) - {PLE}) and meta.get("general.architecture") == "qwen4exp"


def second_shards(model, selected=None):
    """None = normal single file / standard split. Otherwise return compatible replacements."""
    model = Path(model)
    parts = catalog.gguf_split_paths(model)
    if not selected and len(parts) > 1 and Path(parts[1]).is_file():
        return None
    if len(parts) > 2 or Path(parts[0]) != model:
        if selected:
            raise ValueError("invalid_shard")
        return None
    first = index(model)
    meta = first[0]
    if (meta.get("general.architecture") != "qwen4exp" or meta.get("qwen4exp.embedding_length") != 2048
            or meta.get("split.no") != 0 or meta.get("split.count") != 2):
        if selected:
            raise ValueError("invalid_shard")
        return None
    if selected:
        path = Path(selected).resolve()
        if not path.is_file():
            raise ValueError("missing_shard")
        if (path.suffix.lower() != ".gguf" or path == model or path.name == model.name
                or not _matches_split(first, path, manual=True)):
            raise ValueError("invalid_shard")
        return [str(path)]
    matches = set()
    for folder in (model.parent, model.parent / "ngram", model.parent / "ple"):
        for path in folder.glob("*"):
            if (path.suffix.lower() != ".gguf" or path == model or not path.is_file()
                    or path.with_name(path.name + ".part").exists()):
                continue
            # Skip other main models without walking their tokenizer arrays.
            header = catalog._cached_gguf_metadata(str(path))
            if (header.get("general.architecture") not in (None, "qwen4exp")
                    or header.get("split.no", 1) != 1):
                continue
            if _matches_split(first, path):
                matches.add(str(path.resolve()))
    return sorted(matches, key=str.casefold)


def ple_tables(model, selected=None):
    """Find external PLE/n-gram tables for a Qwen4 model.

    This is deliberately separate from :func:`second_shards`: callers must
    never pass a BF16/Engram table through the standard split-shard path.
    """
    model = Path(model)
    first = index(model)
    meta = first[0]
    if (meta.get("general.architecture") != "qwen4exp"
            or meta.get("qwen4exp.embedding_length") != 2048):
        if selected:
            raise ValueError("invalid_ple")
        return []
    if selected:
        path = Path(selected).resolve()
        if not path.is_file():
            raise ValueError("missing_ple")
        if (path.suffix.lower() != ".gguf" or path == model
                or not _matches_ple(first, path)):
            raise ValueError("invalid_ple")
        return [str(path)]
    matches = set()
    for folder in (model.parent, model.parent / "ngram", model.parent / "ple"):
        for path in folder.glob("*.gguf"):
            if path == model or not path.is_file() or path.with_name(path.name + ".part").exists():
                continue
            if _matches_ple(first, path):
                matches.add(str(path.resolve()))
    return sorted(matches, key=str.casefold)


def model_files(spec):
    """All consumers must use the actual second path instead of the inferred filename."""
    if spec.get("shard2"):
        return [spec["model_path"], spec["shard2"]]
    if spec.get("ple_gguf"):
        return [spec["model_path"]]
    return catalog.gguf_split_paths(spec["model_path"])


def weight_files(spec):
    paths = model_files(spec)
    for key in ("projector", "mtp", "dflash2"):
        if not spec.get(key):
            continue
        path = Path(spec[key])
        if key == "mtp" and path.is_dir():
            paths.extend(str(path / name) for name in ("dense.bin", "dense.txt", "experts.bin", "draft_vocab.bin"))
        else:
            paths.append(str(path))
    if spec.get("ple_gguf") and str(Path(spec["ple_gguf"]).resolve()) not in {
        str(Path(path).resolve()) for path in paths
    }:
        paths.append(spec["ple_gguf"])
    return paths


def _draft_width(path):
    """Read only the DF2P v1 index. Reject a truncated pack or a conflicting target."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            magic, version, length = struct.unpack("<4sII", f.read(12))
            if magic != b"DF2P" or version != 1 or not 0 < length <= 4 << 20:
                return None
            lines = f.read(length).decode("utf-8").splitlines()
        cfg, end = {}, 0
        for line in lines:
            fields = line.split()
            if len(fields) >= 3 and fields[0] == "cfg":
                cfg[fields[1]] = fields[2]
            if fields and fields[0] == "t":
                offset, count = int(fields[5]), int(fields[6])
                if offset < 0 or count <= 0:
                    return None
                end = max(end, offset + count)
        width = int(cfg["hidden"])
        taps = {2048: "19,23,27,31,35", 2560: "5,15,25,35,45"}
        if (end and end + 12 + length <= size and cfg["vocab"] == "248320"
                and cfg["taps"] == taps[width]):
            return width
    except (OSError, ValueError, KeyError, IndexError, struct.error):
        pass
    return None


def draft_packs(model, width):
    folders = [model.parent, model.parent / "dflash2"]
    if model.parent.parent.name.lower() == "models":
        folders.append(model.parent.parent.parent / "dflash2")
    return sorted({str(p.resolve()) for folder in folders for p in folder.glob("*.pack")
                   if p.is_file() and _draft_width(p) == width}, key=str.casefold)


def dflash_pack(model, selected):
    meta, _ = index(model)
    width = meta.get("qwen4exp.embedding_length")
    if meta.get("general.architecture") != "qwen4exp" or width not in (2048, 2560):
        raise ValueError("unsupported_dflash")
    if not selected:
        packs = draft_packs(model, width)
        if len(packs) != 1:
            raise ValueError("missing_dflash")
        selected = packs[0]
    path = Path(selected).resolve()
    if not path.is_file():
        raise ValueError("missing_dflash")
    if path.suffix.lower() != ".pack" or _draft_width(path) != width:
        raise ValueError("invalid_dflash")
    return str(path)
