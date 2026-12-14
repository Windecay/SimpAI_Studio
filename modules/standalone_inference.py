"""Local Agent model discovery and construction, shared by both scheduling modes."""
import hashlib
import json
from pathlib import Path

from modules import qwen4_unbound, vlm_model_catalog as catalog


DEFAULT_CONTEXT = 32768
MAX_CONTEXT = 1048576


def model_key(model):
    """Stable across a drive-letter change. Include all main GGUF shards, not optional adapters."""
    digest = hashlib.sha256()
    try:
        for part in catalog.gguf_split_paths(Path(model).resolve(strict=True)):
            path = Path(part)
            stat = path.stat()
            digest.update(f"{path.name.casefold()}\0{stat.st_size}:{stat.st_mtime_ns}\0".encode())
    except (OSError, ValueError):
        return ""
    return digest.hexdigest()


def context_size(value):
    if type(value) is not int or not 2048 <= value <= MAX_CONTEXT:
        raise ValueError("context")
    return value


def capacity(metadata):
    # The Studio UI's loading cap is not the context declared by the GGUF.
    return next((n for key, n in metadata.items() if key.endswith(".context_length")
                 and type(n) is int and n > 0), None)


def models(roots):
    items = []
    for row in catalog._scan_gguf_items(roots, set()):
        if not row["installed"]:
            continue
        path = Path(row["resolved_files"][0]).resolve()
        meta = catalog._cached_gguf_metadata(str(path))
        if not meta.get("general.architecture") or catalog.is_ple_component_filename(path):
            continue
        engines = ["llamacpp"]
        if row["architecture"] in ("Qwen4", "Qwen3.8") and meta["general.architecture"] == "qwen4exp":
            engines.insert(0, "strata")
        cfg = row["runtime_config"]
        projector = next((p for p in row["resolved_files"] if catalog.is_visual_component_filename(p)), "")
        builtin = path.name.casefold() == qwen4_unbound.FIRST.casefold()
        if builtin:
            if any((path.parent / name).stat().st_size != qwen4_unbound.FILES[name][0]
                   for name in (qwen4_unbound.FIRST, qwen4_unbound.SECOND)):
                continue
            candidate = path.parent / qwen4_unbound.PROJECTOR
            if candidate.is_file():
                projector = str(candidate) if candidate.stat().st_size == qwen4_unbound.FILES[candidate.name][0] else ""
        items.append(dict(path=str(path), name=qwen4_unbound.LABEL if builtin else path.name,
                          family=row["architecture"], context=capacity(meta), builtin=builtin,
                          engines=engines, projector=projector, mtp=builtin or bool(cfg.get("mtp_file"))))
    items.sort(key=lambda row: not row["builtin"])
    return items


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


_STRATA = {
    "kv": lambda v: v in ("int8", "fp16", "q4_0", "k8v4"),
    "prefill": lambda v: v in ("auto", "auto:16384", "auto:32768", 512, 1024, 2048, 4096, 8192),
    "vram_reserve_mib": lambda v: _integer(v, 0, 262144),
    "expert_cache": lambda v: _integer(v, 0, 65536),
    "prompt_cache": lambda v: _integer(v, 0, 64),
    "prompt_cache_every": lambda v: _integer(v, 0, MAX_CONTEXT),
    "kv_resident": lambda v: _integer(v, 20480, MAX_CONTEXT) or type(v) is int and v == 0,
    "pool_workers": lambda v: _integer(v, 0, 256),
    "pool_affinity": lambda v: v in ("auto", "all", "p-cores"),
    "conversation_cache_mib": lambda v: _integer(v, 0, 1048576),
    "ple_io": lambda v: v in ("direct", "mmap", "ram"),
    "tail_skip": lambda v: _integer(v, 0, 9),
    "spec": lambda v: _integer(v, 2, 8),
    "vision_gpu": lambda v: type(v) is bool,
    "vision_tokens": lambda v: v in (256, 512, 1024, 2048, 4096),
}
_LLAMA = {
    "gpu_layers": lambda v: _integer(v, -1, 1024),
    "threads": lambda v: _integer(v, 0, 512),
    "batch": lambda v: v in (128, 256, 512, 1024, 2048, 4096),
    "kv": lambda v: v in ("f16", "q8_0"),
    "flash": lambda v: v in ("auto", "on", "off"),
    "vision_gpu": lambda v: type(v) is bool,
}


def tuning(engine, values):
    schema = {"strata": _STRATA, "llamacpp": _LLAMA}[engine]
    if not isinstance(values, dict) or any(k not in schema or type(v) is float or not schema[k](v)
                                          for k, v in values.items()):
        raise ValueError("invalid_tuning")
    if engine == "llamacpp" and values.get("kv") == "q8_0" and values.get("flash") == "off":
        raise ValueError("kv_flash")
    return dict(values)


def model_spec(options, ctx):
    engine = options.get("engine", "strata")
    if engine not in ("strata", "llamacpp"):
        raise ValueError("engine")
    model = Path(options["model"]).resolve(strict=True)
    if (not model.is_file() or model.suffix.lower() != ".gguf" or catalog.is_visual_component_filename(model)
            or catalog.is_mtp_component_filename(model) or catalog.is_ple_component_filename(model)):
        raise ValueError("model_component")
    parts = catalog.gguf_split_paths(model)
    if Path(parts[0]) != model or not all(Path(p).is_file() for p in parts):
        raise ValueError("missing_shard")
    meta = catalog._cached_gguf_metadata(str(model))
    limit = capacity(meta)
    if limit and ctx > limit:
        raise ValueError("model_context")
    nearby = [str(p) for p in model.parent.glob("*.gguf")]
    projector = None
    if options.get("vision", True):
        projector = options.get("projector") or catalog.select_mmproj_for_model(
            str(model), [p for p in nearby if catalog.is_visual_component_filename(p)])
        if projector and not Path(projector).is_file():
            raise ValueError("missing_projector")
    settings = tuning(engine, options.get("tuning", {}))
    if settings.get("kv_resident", 0) > ctx:
        raise ValueError("kv_resident")
    spec = dict(model_path=str(model), context_size=ctx, projector=projector or None)
    if settings:
        spec["tuning"] = settings
    if engine == "llamacpp":
        if not meta.get("general.architecture"):
            raise ValueError("model_component")
        detected = catalog.infer_gguf_handler(meta, model.name) or {}
        spec.update(engine=engine, handler=detected.get("handler", ""), drafting="off")
    else:
        policy = options.get("drafting", "auto")
        if policy == "off" and "spec" in settings:
            raise ValueError("invalid_tuning")
        spec.update(shard2=catalog.select_qwen4_ple_for_model(str(model), nearby), drafting=policy,
                    mtp=catalog.select_mtp_for_model(model, nearby) if policy == "mtp" else None)
    return spec


def configure_strata(config, values):
    """Modify only the per-process launch recipe generated by the installed wheel."""
    settings = tuning("strata", values)
    args = config["args"]
    explicit = config.setdefault("user_args", [])
    for key in ("kv", "prefill", "vram_reserve_mib", "expert_cache", "prompt_cache", "ple_io",
                "pool_workers", "pool_affinity", "kv_resident", "prompt_cache_every", "conversation_cache_mib"):
        if key not in settings:
            continue
        flag, value = "--" + key.replace("_", "-"), str(settings[key])
        for target in (args, explicit):
            if flag in target:
                target[target.index(flag)+1] = value
            else:
                target.extend([flag, value])
    if "tail_skip" in settings:
        config.setdefault("env", {})["STRATA_ROUTE_TAIL_SKIP"] = str(settings["tail_skip"])
    if "spec" in settings:
        if config.get("qwen4_mtp"):
            config["qwen4_mtp_spec"] = settings["spec"]
        elif "--mtp" in args:
            args[args.index("--spec")+1] = str(settings["spec"])
            explicit.extend(["--spec", str(settings["spec"])])
        else:
            raise ValueError("missing_mtp")
    if "vision" in config and "vision_tokens" in settings:
        config["vision"]["max_tokens"] = settings["vision_tokens"]


def create_client(spec, *, snapshots=False, cache_dir=None):
    params = dict(spec)
    engine = params.pop("engine", "strata")
    context_size(params["context_size"])
    settings = tuning(engine, params.pop("tuning", {}))
    if engine == "llamacpp":
        from modules.standalone_llama import LlamaClient
        return LlamaClient(params, settings)
    from simpai_strata import Strata
    factory = Strata
    if settings.keys() - {"vision_gpu"}:
        # 1.0.1 starts the native server AFTER prepare() returns. The temporary
        # config is private to this client; never change site-packages or the pack.
        if not hasattr(Strata, "_directory") or not hasattr(Strata, "prepare"):
            raise ValueError("unsupported_tuning")

        class ConfiguredStrata(Strata):
            def prepare(self):
                with self._lock:
                    result = super().prepare()
                    path = self._directory() / "config.json"
                    config = json.loads(path.read_text(encoding="utf-8"))
                    configure_strata(config, settings)
                    path.write_text(json.dumps(config), encoding="utf-8")
                    return result

        factory = ConfiguredStrata
    if snapshots and hasattr(Strata, "save_session"):
        from modules.strata_shared import agent_home
        params["session_dir"] = agent_home() / "snapshots"
    if cache_dir:
        params["cache_dir"] = cache_dir
    return factory(**params, gpu_sleep=True, vision_gpu=settings.get("vision_gpu", False))
