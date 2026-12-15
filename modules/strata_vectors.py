"""Bundled Strata control vectors. Paths and layer ranges are never supplied by clients."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1] / "vendor/strata/control-vectors"


@dataclass(frozen=True)
class Vector:
    filename: str
    size: int
    sha256: str
    first: int
    last: int
    width: int


PROFILES = {
    "qwen4": Vector("Qwen4-35B-A3B-refusal-vector.gguf", 214304,
                    "eba9e50324261b8769ac177c40e49f6af7c00c817f61d5835ff956f59f30c515", 8, 33, 2048),
    "flash-next": Vector("Qwen3.8-Flash-Next-experimental-speed-projection.gguf", 483520,
                         "ef0724c5b79297e481017be85769832bc26eb220c984ecba2b0e1b0c8426312b", 4, 44, 2560),
}


def family(model):
    from modules.strata_components import index
    from modules.vlm_model_catalog import _cached_gguf_metadata
    meta, _ = index(Path(model))
    if meta.get("general.architecture") != "qwen4exp":
        return ""
    width = meta.get("qwen4exp.embedding_length")
    layers = meta.get("qwen4exp.block_count")
    if width == 2048 and layers in (40, 41) and meta.get("qwen4exp.expert_count") == 256:
        return "qwen4"
    if width == 2560 and layers == 48:
        header = _cached_gguf_metadata(str(model))
        name = " ".join(str(s) for s in (Path(model).name, Path(model).parent.name,
                                         header.get("general.name", ""), header.get("general.basename", "")))
        if re.search(r"flash[-_. ]?next", name, re.I) and not re.search(r"swift|coder", name, re.I):
            return "flash-next"
    return ""


@lru_cache(maxsize=8)
def _verified(path, profile, size, modified):
    # These hashes pin the complete GGUF header, direction tensors and dimensions.
    return size == profile.size and hashlib.sha256(path.read_bytes()).hexdigest() == profile.sha256


def resource(key):
    profile = PROFILES[key]
    path = ROOT / profile.filename
    try:
        stat = path.stat()
        if _verified(path, profile, stat.st_size, stat.st_mtime_ns):
            return path
    except OSError:
        pass
    raise ValueError("vector_unavailable")


def available(model, requested=None):
    key = family(model)
    if requested not in ("", None):
        return selection(requested, key)
    if key:
        try:
            resource(key)
        except ValueError:
            return ""
    return key


def selection(value, key):
    if value in ("", None):
        return ""
    if not isinstance(value, str) or value not in PROFILES or value != key:
        raise ValueError("vector_incompatible")
    resource(key)
    return key


class RequestClient:
    """Bind one Studio request, including tool rounds, without mutating a shared client."""
    def __init__(self, client, enabled):
        self.client = client
        self.enabled = enabled

    def chat(self, *args, **kwargs):
        kwargs["experimental_speed_projection"] = self.enabled
        return self.client.chat(*args, **kwargs)


def configure(config, key):
    profile = PROFILES[key]
    if (key == "qwen4") != bool(config.get("qwen4_gguf")):
        raise ValueError("vector_incompatible")
    for arg in (*config["args"], *config.get("user_args", ())):
        if str(arg).startswith(("--control-vector", "--cvec-")):
            raise ValueError("vector_conflict")
    if config.get("launcher_qwen4_refusal_vector"):
        raise ValueError("vector_conflict")
    config["args"].extend(["--control-vector", str(resource(key)), "--control-vector-layer-range",
                           str(profile.first), str(profile.last), "--cvec-mode", "project", "--cvec-dir", "per-layer"])
    # The native default when a vector is mounted is ON. Unspecified requests, including
    # API clients and old tabs, must keep the unmodified model behavior.
    config.setdefault("sampling", {})["experimental_speed_projection"] = False
