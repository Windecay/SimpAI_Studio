"""Model auto-discovery and path resolution across ComfyUI's native folder_paths."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

DEFAULTS = {
    "model": "qtip_2bit_sharded",
    "progressive_experts": "Auto",
    "text_encoder": "qwen3.5_27b_w4a8_int.safetensors",
    "video_decoder": "turbo_vae",
    "audio_decoder": "ear_vae",
    "vae": "Wan2.2_VAE.pth",
    "lora": "No LoRA found in models/loras",
    "experts_profile": "No profile found in models/magi2-profiles",
}

_PROGRESSIVE_EXPERT_SUBDIRS = (
    "lf_experts_ternary_sharded",
    "lf_experts_1bit_sharded",
    "lf_experts_2bit_sharded",
    "lf_experts_2bit_to_4bit_sharded",
)


def is_progressive_experts_dir(path: Path) -> bool:
    """Return whether ``path`` contains at least one sharded LatentFlow progressive expert plane."""
    if not path.is_dir():
        return False
    for sub in _PROGRESSIVE_EXPERT_SUBDIRS:
        if (path / sub / "model.safetensors.index.json").is_file():
            return True
    return False


def auto_progressive_bpw(experts_dir: Path) -> str:
    """Pick the best default progressive bpw preset matching the planes present in ``experts_dir``."""
    has_t = (experts_dir / "lf_experts_ternary_sharded" / "model.safetensors.index.json").is_file()
    has_1 = (experts_dir / "lf_experts_1bit_sharded" / "model.safetensors.index.json").is_file()
    has_2 = (experts_dir / "lf_experts_2bit_sharded" / "model.safetensors.index.json").is_file()
    has_4 = (experts_dir / "lf_experts_2bit_to_4bit_sharded" / "model.safetensors.index.json").is_file()
    if has_2 and has_4:
        return "2.25 bpw (2+4-bit Max Quality)"
    if has_2:
        return "2.0 bpw (2-bit Pure, 118GB)"
    if has_t or has_1:
        return "1.60 bpw (Ternary 94GB, Fast)"
    return "Off"


def register_comfy_folders() -> None:
    """Register dedicated ``models/magi2`` and ``models/magi2-profiles`` folders inside ComfyUI without failing standalone."""
    try:
        import folder_paths  # type: ignore

        magi2_dir = os.path.join(folder_paths.models_dir, "magi2")
        if "magi2" not in folder_paths.folder_names_and_paths:
            folder_paths.folder_names_and_paths["magi2"] = ([magi2_dir], folder_paths.supported_pt_extensions)
        prof_dir = os.path.join(folder_paths.models_dir, "magi2-profiles")
        if "magi2-profiles" not in folder_paths.folder_names_and_paths:
            folder_paths.folder_names_and_paths["magi2-profiles"] = ([prof_dir], folder_paths.supported_pt_extensions)
    except Exception:
        pass


def _folder_roots(categories: tuple[str, ...]) -> list[Path]:
    roots: list[Path] = []
    try:
        import folder_paths  # type: ignore

        for cat in categories:
            try:
                roots.extend(Path(p) for p in folder_paths.get_folder_paths(cat))
            except KeyError:
                pass
        base = Path(folder_paths.models_dir)
        for cat in categories:
            roots.append(base / cat)
    except Exception:
        pass
    seen: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.append(r)
    return seen


def _is_experts_profile(path: Path) -> bool:
    """The folder may hold profiles of other kinds: the file itself says what it is. Reads only its header."""
    if path.suffix != ".safetensors" or not path.is_file():
        return False
    with path.open("rb") as f:
        size = int.from_bytes(f.read(8), "little")
        if not 2 <= size <= 1_000_000:
            return False
        try:
            meta = json.loads(f.read(size)).get("__metadata__", {})
        except ValueError:
            return False
    return meta.get("format") == "magi2_experts_profile_v1"


def _is_magi_name(name: str) -> bool:
    low = name.lower()
    return "magi" in low or low.startswith(("qtip_", "lf_progressive", "lf_experts", "w4a8_sharded", "entropack_"))


def _look_into(folder: Path) -> tuple[bool, list[Path]]:
    """Whether MAGI-2 files are directly in ``folder``, and its subfolders. Reads the folder once: disks can be slow."""
    holds, inside = False, []
    with os.scandir(folder) as entries:
        for e in entries:
            low = e.name.lower()
            if low == "model.safetensors.index.json":
                return False, []  # the parts of one model
            if low.startswith(".") or low.endswith((".safetensors", ".json", ".txt", ".md", ".gguf", ".ckpt", ".pt", ".pth", ".png")):
                holds = holds or (_is_magi_name(low) and low.endswith(".safetensors") and "lora" not in low and "dmd2" not in low)
            elif e.is_dir():
                inside.append(Path(e.path))
                holds = holds or low == "lf_progressive" or (_is_magi_name(low) and (inside[-1] / "model.safetensors.index.json").is_file())
    return holds, sorted(inside)


_FOUND: tuple[float, list[Path], list[Path]] = (0.0, [], [])  # time, folders to search, result


def _found_folders() -> list[Path]:
    """Folders with MAGI-2 files that are not registered as ``magi2``: under another name in extra_model_paths.yaml,
    next to a registered folder, or up to two folders deeper."""
    bases = _folder_roots(("magi2", "diffusion_models", "checkpoints"))
    try:
        import folder_paths  # type: ignore

        bases += _folder_roots(tuple(k for k in folder_paths.folder_names_and_paths if "magi" in k.lower() and k != "magi2"))
    except Exception:
        pass
    bases += [b.parent / "magi2" for b in bases]
    bases = list(dict.fromkeys(bases))
    global _FOUND
    if bases == _FOUND[1] and time.monotonic() - _FOUND[0] < 20:  # ComfyUI asks once per list, all at the same moment
        return list(_FOUND[2])
    found: list[Path] = []
    todo = [(b, 0) for b in bases]
    done: set[Path] = set()
    while todo and len(done) < 400:
        folder, depth = todo.pop(0)
        if folder in done:
            continue
        done.add(folder)
        try:
            holds, inside = _look_into(folder)
        except OSError:
            continue
        if holds and folder.name.lower() != "lf_progressive":
            found.append(folder)
        if depth < 2:
            todo += [(c, depth + 1) for c in inside]
    _FOUND = (time.monotonic(), bases, found)
    return list(found)


def magi2_roots() -> list[Path]:
    return list(dict.fromkeys([*_folder_roots(("magi2",)), *_found_folders()]))


def _is_lora_name(name: str) -> bool:
    low = name.lower()
    return (
        low.endswith(".safetensors")
        and low not in ("audio_latent_stats.safetensors", *TINY_DECODERS)
        and "refiner" not in low  # chosen in the Refiner node
        and not low.startswith(("qwen", "magi2_qtip", "magi2_w4a8", "magi2_lf_non_moe", "entropack_"))
    )


def _comfy_loras() -> list[str]:
    """LoRAs in ``models/loras`` and its subfolders. ComfyUI keeps this list ready for its own nodes."""
    try:
        import folder_paths  # type: ignore

        return [n for n in folder_paths.get_filename_list("loras") if _is_lora_name(re.split(r"[\\/]", n)[-1])]
    except Exception:
        return []


def _comfy_lora_path(name: str) -> Path | None:
    try:
        import folder_paths  # type: ignore

        path = folder_paths.get_full_path("loras", name)
        return Path(path) if path else None
    except Exception:
        return None


def _is_asset(kind: str, child: Path) -> bool:
    """Return whether ``child`` looks like a MAGI-2 asset of ``kind``."""
    ok = False
    if kind == "model":
        if child.is_file() and child.suffix.lower() == ".safetensors" and _is_magi_name(child.name):
            ok = True
        elif child.is_dir() and (
            (child / "model.safetensors.index.json").is_file()
            or (child / "entropack_dynamic.json").is_file()
        ):
            ok = True
    elif kind == "text_encoder":
        if child.is_file() and child.suffix.lower() == ".safetensors" and "qwen" in child.name.lower():
            ok = True
        elif child.is_dir() and (child / "config.json").is_file() and (
            (child / "tokenizer.json").is_file() or (child / "tokenizer_config.json").is_file()
        ):
            ok = True
    elif kind == "video_decoder":
        ok = child.is_dir() and (child / "config.json").is_file() and (child / "model.safetensors").is_file()
        ok = ok or (child.is_file() and child.suffix.lower() == ".pth" and "wan2.2" in child.name.lower())  # the full decoder
    elif kind == "audio_decoder":
        ok = (child.is_file() and child.suffix.lower() == ".pyt") or (
            child.is_dir() and (child / "pretrained_weight" / "ear_vae_44k.pyt").is_file()
        )
    elif kind == "vae":
        ok = child.is_file() and child.suffix.lower() == ".pth"
    elif kind == "experts_profile":
        ok = _is_experts_profile(child)
    elif kind == "lora":
        ok = _is_lora_name(child.name) and child.is_file()
    elif kind == "progressive_experts":
        ok = is_progressive_experts_dir(child)
    return ok


def _auto_text_encoder(options: dict[str, Path]) -> Path | None:
    """Pick the Qwen3.5-27B encoder; other Qwen sizes do not match MAGI-2."""
    preferred = options.get(DEFAULTS["text_encoder"])
    if preferred is not None:
        return preferred
    files = [p for name, p in options.items() if "27b" in name.lower() and p.is_file()]
    files.sort(key=lambda p: "w4a8" not in p.name.lower())
    if files:
        return files[0]
    for name, p in options.items():
        # A folder with only tokenizer/config JSONs is not an encoder
        if p.is_dir() and ("27b" in name.lower() or name == "text_encoder") and any(p.glob("*.safetensors")):
            return p
    return None


_FOUND_ONLY = {
    "model": lambda n: _is_magi_name(n) and not any(w in n for w in ("dmd2", "lora", "reflow", "lf_experts")),
    "progressive_experts": _is_magi_name,
    "text_encoder": lambda n: "27b" in n or n == "text_encoder",
    "video_decoder": lambda n: "vae" in n,
    "audio_decoder": lambda n: "ear_vae" in n,
    "vae": lambda n: "wan2" in n,
    "lora": lambda n: True,
    "experts_profile": lambda n: False,
}


def discover_models(kind: str) -> dict[str, Path]:
    """Scan configured ComfyUI model folders for MAGI-2 assets without opening weights."""
    result: dict[str, Path] = {}
    if kind in ("model", "progressive_experts"):
        roots = _folder_roots(("diffusion_models", "magi2"))
    elif kind == "text_encoder":
        roots = _folder_roots(("text_encoders", "clip", "magi2"))
    elif kind in ("video_decoder", "audio_decoder", "vae"):
        roots = _folder_roots(("vae", "magi2"))
    elif kind == "experts_profile":
        # Studio's model manager downloads these separately from ordinary LoRAs.
        roots = [p / 'magi2-profiles' for p in _folder_roots(('style_models',))]
        roots.extend(_folder_roots(("magi2-profiles",)))
    elif kind == "lora":
        roots = _folder_roots(("loras", "magi2"))
        roots.extend([r / "loras" for r in _folder_roots(("magi2",))])
    else:
        raise KeyError(f"Unknown MAGI-2 asset kind: {kind}")

    registered = set(roots)
    roots = list(dict.fromkeys([*roots, *((f / "loras" if kind == "lora" else f) for f in _found_folders())]))
    for root in roots:
        if kind == "progressive_experts":
            try:
                if is_progressive_experts_dir(root):
                    result.setdefault(root.name, root)
            except OSError:
                continue
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.casefold()) if root.is_dir() else []
        except OSError:
            continue
        for child in children:
            if child.name.startswith("."):
                continue
            # A folder found by its content may hold other models too: take only what belongs to MAGI-2.
            if root not in registered and not _FOUND_ONLY[kind](child.name.lower()):
                continue
            try:
                ok = _is_asset(kind, child)
            except OSError:  # unreadable entry, e.g. lost+found at the root of an ext4 disk
                continue
            if ok and not (kind == "model" and "refiner" in child.name.lower()):  # chosen in the Refiner node
                result.setdefault(child.name, child)
            if kind == "model":
                try:
                    scan_sub = child.is_dir() and (
                        child.name.lower() == "lf_progressive" or is_progressive_experts_dir(child)
                    )
                    if scan_sub:
                        for sub in sorted(child.iterdir(), key=lambda p: p.name.casefold()):
                            if sub.name.startswith("."):
                                continue
                            if sub.is_file() and sub.suffix.lower() == ".safetensors" and "magi" in sub.name.lower():
                                result.setdefault(f"{child.name}/{sub.name}", sub)
                except OSError:
                    continue
    if kind == "lora":
        for base in (r / "loras" for r in magi2_roots()):
            try:
                for path in sorted(base.rglob("*.safetensors")):
                    if _is_lora_name(path.name):
                        result.setdefault(str(path.relative_to(base)), path)
            except OSError:
                continue
    return result


def choices_for(kind: str) -> list[str]:
    """Return sorted UI dropdown options; keeps defaults openable even before downloading."""
    preferred = DEFAULTS[kind]
    names = [*discover_models(kind), *(_comfy_loras() if kind == "lora" else ())]
    options = sorted(dict.fromkeys(names), key=lambda s: (s != preferred, s.casefold()))
    if kind == "text_encoder":
        return list(dict.fromkeys(["auto", *options, preferred]))
    if kind == "progressive_experts":
        return list(dict.fromkeys(["Auto", "Off", *options]))
    return options or [preferred]


def resolve_progressive_experts(model_path: Path, selection: str = "Auto", bpw: str = "Auto") -> tuple[str | None, str]:
    """Resolve progressive experts folder dropdown/path and bpw preset (auto-detects for non_moe checkpoints)."""
    sel = (selection or "").strip()
    bpw_in = (bpw or "Auto").strip()
    if sel == "Off" or (bpw_in == "Off" and sel in ("", "Auto")):
        return None, "Off"

    discovered = discover_models("progressive_experts")
    experts_path: Path | None = None
    is_non_moe = "non_moe" in model_path.name.lower()

    if sel in ("", "Auto"):
        if not is_non_moe and bpw_in in ("", "Auto", "Off"):
            return None, "Off"
        candidates = [model_path.parent, model_path.parent / "lf_progressive", *discovered.values()]
        for cand in candidates:
            if is_progressive_experts_dir(cand):
                experts_path = cand.resolve()
                break
        if experts_path is None:
            if is_non_moe:
                raise FileNotFoundError(
                    f"No LatentFlow progressive expert shards found for {model_path.name}. "
                    "Place lf_experts_ternary_sharded/ (or 2bit/4bit) inside models/magi2/lf_progressive/ "
                    "or run download_models.py --quant lf-ternary."
                )
            return None, "Off"
    elif sel in discovered:
        experts_path = discovered[sel].resolve()
    else:
        cand = Path(sel).expanduser().resolve()
        if not cand.exists():
            raise FileNotFoundError(f"MAGI-2 progressive_experts_dir not found: {cand}")
        experts_path = cand

    resolved_bpw = auto_progressive_bpw(experts_path) if bpw_in in ("", "Auto") else bpw_in
    return str(experts_path), resolved_bpw


def resolve_asset(kind: str, name: str, override: str = "") -> Path:
    """Resolve a dropdown name or explicit override path (safe for external NVMe SSDs)."""
    if override and override.strip():
        p = Path(override.strip()).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"MAGI-2 {kind} override not found: {p}")
        return p

    options = discover_models(kind)
    if kind == "text_encoder" and name == "auto":
        # Prefer quantized W4A8 Qwen3.5-27B file if present (0.90 GiB VRAM vs 49.3 GiB BF16)
        found = _auto_text_encoder(options)
        if found is not None:
            return found
        raise FileNotFoundError(
            "No Qwen3.5-27B text encoder found in models/text_encoders (or models/magi2)."
        )

    if name in options:
        return options[name]
    if kind == "lora":
        found = _comfy_lora_path(name)
        if found is not None:
            return found

    if kind == "experts_profile":
        raise FileNotFoundError(f"The profile {name!r} is not in ComfyUI/models/magi2-profiles. Make one with MAGI-2 · Create Experts Profile.")

    # Also allow passing a direct absolute/relative path in standalone CLI or custom graphs
    direct = Path(name).expanduser()
    if direct.exists():
        return direct.resolve()

    raise FileNotFoundError(
        f"MAGI-2 {kind} {name!r} was not found under {', '.join(str(r) for r in _folder_roots(('diffusion_models', 'text_encoders', 'vae', 'magi2')))}."
    )


def new_profile_path(name: str) -> Path:
    """Where a new experts profile goes. ``name`` is only a name: the folder is always models/magi2-profiles."""
    name = re.sub(r"[^\w .-]", "_", name.strip().removesuffix(".safetensors")).strip(" .")
    if not name:
        raise ValueError("Give the profile a name.")
    roots = _folder_roots(("magi2-profiles",))
    if not roots:
        raise FileNotFoundError("The models folder of ComfyUI was not found.")
    return roots[0] / f"{name}.safetensors"


def find_magi2_code_dir() -> Path:
    """The MAGI-2 model code bundled with the nodes."""
    return Path(__file__).resolve().parent / "native"


def drop_old_code_dir(value: str | None) -> str:
    """Workflows saved before the code was bundled may carry its folder in the model path field. Ignore it."""
    value = (value or "").strip()
    if value and (Path(value).expanduser() / "inference" / "model" / "magi2.py").is_file():
        return ""
    return value


def find_tokenizer_dir(text_encoder_path: Path, code_dir: Path, override: str = "") -> Path:
    """Locate Qwen3.5-27B tokenizer/config JSON directory (does NOT require BF16 shards)."""
    candidates: list[Path] = []
    if override and override.strip():
        candidates.append(Path(override.strip()).expanduser())
    if text_encoder_path.is_dir():
        candidates.append(text_encoder_path)
    else:
        candidates.append(text_encoder_path.parent)
        candidates.append(text_encoder_path.parent / "text_encoder")
    candidates.append(code_dir / "ckpt" / "text_encoder")
    for root in [*_folder_roots(("text_encoders", "clip", "magi2")), *_found_folders()]:
        candidates.append(root / "Qwen3.5-27B")
        candidates.append(root / "text_encoder")
    for cand in candidates:
        if cand.is_dir() and (cand / "config.json").is_file() and (
            (cand / "tokenizer.json").is_file() or (cand / "tokenizer_config.json").is_file()
        ):
            return cand.resolve()
    raise FileNotFoundError(
        "Could not locate Qwen3.5-27B tokenizer/config JSON files. "
        "Place config.json + tokenizer files in models/text_encoders/Qwen3.5-27B (or models/magi2/text_encoder) or run download_models.py."
    )


def find_audio_stats(model_path: Path, code_dir: Path, override: str = "") -> Path:
    """Locate ``audio_latent_stats.safetensors``."""
    candidates: list[Path] = []
    if override and override.strip():
        candidates.append(Path(override.strip()).expanduser())
    if model_path.is_dir():
        candidates.append(model_path / "audio_latent_stats.safetensors")
        candidates.append(model_path.parent / "audio_latent_stats.safetensors")
    else:
        candidates.append(model_path.parent / "audio_latent_stats.safetensors")
        candidates.append(model_path.parent.parent / "audio_latent_stats.safetensors")
    for root in [*_folder_roots(("diffusion_models", "vae", "magi2")), *_found_folders()]:
        candidates.append(root / "audio_latent_stats.safetensors")
    candidates.append(code_dir / "ckpt" / "base" / "audio_latent_stats.safetensors")
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(
        "Could not locate audio_latent_stats.safetensors. "
        "Download it to models/diffusion_models/ (or next to your checkpoint) or run download_models.py."
    )


TINY_DECODERS = ("lighttaew2_2_v2.safetensors", "lighttaew2_2.safetensors", "taew2_2.safetensors")


def find_tiny_decoder() -> Path | None:
    """The small decoder for the moving preview, if it is there."""
    for root in [*_folder_roots(("vae_approx", "magi2", "vae")), *_found_folders()]:
        for name in TINY_DECODERS:
            if (root / name).is_file():
                return root / name
    return None


def is_valid_magi2_checkpoint(path: Path) -> bool:
    if path.is_file() and path.suffix.lower() == ".safetensors":
        return True
    if path.is_file() and (path.name.endswith(".index.json") or path.name == "entropack_dynamic.json"):
        return True
    if path.is_dir() and (
        (path / "model.safetensors.index.json").is_file()
        or (path / "entropack_dynamic.json").is_file()
    ):
        return True
    return False
