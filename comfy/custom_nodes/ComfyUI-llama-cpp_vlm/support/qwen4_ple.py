import os
import re


_GGUF_SPLIT_RE = re.compile(
    r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<count>\d{5})\.gguf$",
    re.IGNORECASE,
)
_QUANT_SUFFIX_RE = re.compile(
    r"[-_.](?:q\d+(?:_[a-z0-9]+)*|(?:b?f|fp)(?:8|16|32))$",
    re.IGNORECASE,
)


def is_ple_component_filename(filename):
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].lower()
    return bool(re.search(r"(?:^|[-_.])ple(?:$|[-_.])", stem))


def is_gguf_secondary_shard(filename):
    match = _GGUF_SPLIT_RE.fullmatch(os.path.basename(os.fspath(filename)))
    return bool(match and int(match.group("index")) > 1)


def gguf_model_paths(path):
    path = os.path.abspath(os.fspath(path))
    match = _GGUF_SPLIT_RE.fullmatch(os.path.basename(path))
    if not match:
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        return [path]

    prefix = match.group("prefix")
    count = int(match.group("count"))
    paths = [
        os.path.join(os.path.dirname(path), f"{prefix}-{index:05d}-of-{count:05d}.gguf")
        for index in range(1, count + 1)
    ]
    missing = [candidate for candidate in paths if not os.path.isfile(candidate)]
    if missing:
        raise FileNotFoundError(f"Missing GGUF model shard: {missing[0]}")
    return paths


def gguf_file_bytes(model_path, model_shards=()):
    model_paths = gguf_model_paths(model_path)
    extra_paths = [os.path.abspath(os.fspath(path)) for path in model_shards]
    if set(model_paths).intersection(extra_paths):
        raise ValueError("A model shard cannot also be listed as an extra GGUF shard.")
    missing = [path for path in extra_paths if not os.path.isfile(path)]
    if missing:
        raise FileNotFoundError(missing[0])
    return (
        sum(os.path.getsize(path) for path in model_paths),
        sum(os.path.getsize(path) for path in extra_paths),
    )


def _gguf_component_info(path, reader_factory=None):
    if reader_factory is None:
        try:
            from gguf import GGUFReader
        except Exception as exc:
            raise RuntimeError("Reading Qwen4 GGUF metadata requires the gguf package.") from exc
        reader_factory = GGUFReader

    reader = reader_factory(path)
    try:
        fields = getattr(reader, "fields", {}) or {}
        architecture_field = fields.get("general.architecture")
        architecture = architecture_field.contents() if architecture_field is not None else None
        if isinstance(architecture, (list, tuple)):
            architecture = architecture[0] if architecture else None
        if isinstance(architecture, bytes):
            architecture = architecture.decode("utf-8", errors="replace")
        architecture = str(architecture).strip().lower() if architecture is not None else None
        tensor_names = {
            str(tensor.name)
            for tensor in getattr(reader, "tensors", ())
            if getattr(tensor, "name", None) is not None
        }
        return architecture or None, tensor_names
    finally:
        close = getattr(reader, "close", None)
        if callable(close):
            close()


def _is_visual_component_filename(filename):
    name = os.path.basename(str(filename or "")).lower()
    return (
        "mmproj" in name
        or "projector" in name
        or bool(re.search(r"(?<![a-z0-9])vision(?![a-z0-9])", name))
    )


def _is_mtp_component_filename(filename):
    name = os.path.basename(str(filename or "")).lower()
    return name.startswith(("mtp-", "mtp_"))


def _model_identity(filename):
    stem = os.path.splitext(os.path.basename(os.fspath(filename)))[0].lower()
    stem = re.sub(r"-\d{5}-of-\d{5}$", "", stem)
    return _QUANT_SUFFIX_RE.sub("", stem)


def _ple_identity(filename):
    stem = _model_identity(filename)
    stem = re.sub(r"^ple[-_.]", "", stem)
    stem = re.sub(r"[-_.]ple$", "", stem)
    stem = _QUANT_SUFFIX_RE.sub("", stem)
    return "" if stem == "ple" else stem


def _select_ple_path(model_path, candidates, main_models):
    model_identity = _model_identity(model_path)
    exact = [path for path in candidates if _ple_identity(path) == model_identity]
    if len(exact) == 1:
        return exact[0]
    if exact or len(main_models) != 1 or len(candidates) != 1:
        raise ValueError(
            "Qwen4 PLE file is ambiguous; keep one matching PLE beside the selected model."
        )
    return candidates[0]


def resolve_qwen4_ple_path(model_path, reader_factory=None):
    model_path = os.path.abspath(os.fspath(model_path))
    if not model_path.lower().endswith(".gguf"):
        raise ValueError("The Qwen4 handler requires a GGUF model.")
    if is_ple_component_filename(model_path):
        raise ValueError("A Qwen4 PLE file cannot be selected as the main model.")

    model_paths = gguf_model_paths(model_path)
    main_architecture = None
    main_tensor_names = set()
    for path in model_paths:
        architecture, tensor_names = _gguf_component_info(path, reader_factory)
        if architecture and main_architecture and architecture != main_architecture:
            raise ValueError("Qwen4 model shard architectures differ.")
        main_architecture = main_architecture or architecture
        main_tensor_names.update(tensor_names)

    if main_architecture != "qwen4exp":
        raise ValueError("The selected model is not a qwen4exp GGUF.")

    directory = os.path.dirname(model_path)
    gguf_files = [
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if name.lower().endswith(".gguf")
        and os.path.isfile(os.path.join(directory, name))
    ]
    ple_candidates = sorted(
        (path for path in gguf_files if is_ple_component_filename(path)),
        key=str.lower,
    )
    if "per_layer_token_embd.weight" in main_tensor_names or not ple_candidates:
        return None

    main_models = [
        path for path in gguf_files
        if not is_ple_component_filename(path)
        and not _is_visual_component_filename(path)
        and not _is_mtp_component_filename(path)
        and not is_gguf_secondary_shard(path)
    ]
    if os.path.normcase(model_path) not in {
        os.path.normcase(path) for path in main_models
    }:
        raise ValueError("The selected file is not a primary Qwen4 GGUF model shard.")

    ple_path = _select_ple_path(model_path, ple_candidates, main_models)
    ple_architecture, ple_tensor_names = _gguf_component_info(ple_path, reader_factory)
    if ple_architecture and ple_architecture != main_architecture:
        raise ValueError("Qwen4 model and PLE architectures differ.")
    if (
        "per_layer_token_embd.weight" not in ple_tensor_names
        or main_tensor_names.intersection(ple_tensor_names)
    ):
        raise ValueError("Qwen4 PLE is incompatible: its PLE tensor is missing or duplicated.")
    return ple_path
