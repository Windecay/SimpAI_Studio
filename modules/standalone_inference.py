"""Local Agent model discovery and construction, shared by both scheduling modes."""
import hashlib
import inspect
import json
from pathlib import Path

from modules import qwen4_unbound, strata_components as components, strata_vectors, vlm_model_catalog as catalog


DEFAULT_CONTEXT = 32768
MAX_CONTEXT = 1048576


def model_key(model):
    """Stable across drive changes; never reuse measurements for different selected weights."""
    digest = hashlib.sha256()
    try:
        if isinstance(model, dict):
            spec = model_spec(model, model.get("context", DEFAULT_CONTEXT))
            # Keep old tuning profiles reachable with default automatic adapters.
            if not model.get("manual_projector"):
                spec.pop("projector", None)
            if not model.get("mtp"):
                spec.pop("mtp", None)
            parts = components.weight_files(spec)
            if model.get("control_vector"):
                digest.update(strata_vectors.PROFILES[spec["vector"]].sha256.encode())
        else:
            parts = catalog.gguf_split_paths(Path(model).resolve(strict=True))
        for part in parts:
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
    from modules import strata_runtime

    items = []
    glimmer_ready = strata_runtime.glimmer_available()
    for row in catalog._scan_gguf_items(roots, set()):
        cfg = row["runtime_config"]
        choices = cfg.get("strata_second_choices")
        ple_choices = cfg.get("strata_ple_choices")
        path = Path(row["resolved_files"][0]).resolve()
        meta = catalog._cached_gguf_metadata(str(path))
        glimmer = glimmer_ready and meta.get("general.architecture") == "muse-glimmer"
        if not row["installed"] and choices is None and not ple_choices and not glimmer:
            continue
        if not meta.get("general.architecture") or catalog.is_ple_component_filename(path):
            continue
        engines = ["llamacpp"] if row["installed"] else []
        if row["architecture"] in ("Qwen4", "Qwen3.8") and meta["general.architecture"] == "qwen4exp":
            engines.insert(0, "strata")
        if glimmer:
            engines.insert(0, "strata")
        if not engines:
            continue
        root = path.parents[len(Path(cfg["model_file"]).parts) - 1]
        seconds = [str(root / p) for p in choices or ()]
        parts = catalog.gguf_split_paths(path)
        if choices is None and len(parts) == 2:
            seconds = [parts[1]]
        ples = [str(root / p) for p in ple_choices or ()]
        projector = next((p for p in row["resolved_files"] if catalog.is_visual_component_filename(p)), "")
        builtin = choices is None and path.name.casefold() == qwen4_unbound.FIRST.casefold()
        if builtin:
            if any((path.parent / name).stat().st_size != qwen4_unbound.FILES[name][0]
                   for name in (qwen4_unbound.FIRST, qwen4_unbound.SECOND)):
                continue
            candidate = path.parent / qwen4_unbound.PROJECTOR
            if candidate.is_file():
                projector = str(candidate) if candidate.stat().st_size == qwen4_unbound.FILES[candidate.name][0] else ""
        draft_file = cfg.get("dflash_file") if glimmer else cfg.get("mtp_file")
        mtp = str(root / draft_file) if draft_file else ""
        if glimmer:
            packs = [mtp] if mtp else []
        else:
            packs = components.draft_packs(
                path, 2048 if row["architecture"] == "Qwen4" else 2560
            ) if "strata" in engines else []
        items.append(dict(path=str(path), name=qwen4_unbound.LABEL if builtin else path.name,
                          family=row["architecture"], context=capacity(meta), builtin=builtin,
                          glimmer_tuning=glimmer,
                          engines=engines, projector=projector, mtp=builtin or bool(mtp), mtp_path=mtp,
                          control_vector=strata_vectors.available(path) if "strata" in engines else "",
                          shard2_choices=seconds, ple_gguf_choices=ples,
                          needs_shard2=choices is not None and len(seconds) != 1 and len(ples) != 1,
                          needs_ple_gguf=bool(ple_choices) and len(ples) != 1,
                          dflash2_choices=packs))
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
_GLIMMER = {
    "kv": lambda v: v in ("auto", "fp16", "q8_0", "q5_0", "q4_0", "q4_1", "nvfp4"),
    "kv_swa": lambda v: v in ("auto", "fp16", "q8_0"),
    "prefill": lambda v: v in (64, 128, 256, 512, 1024, 2048, 4096),
    "kv_layers": lambda v: _integer(v, 0, 13),
    "elastic": lambda v: _integer(v, 0, 1),
    "cpu_ffn": lambda v: _integer(v, 0, 78),
    "draft_k": lambda v: v in (4, 8, 15),
    "vision_gpu": _STRATA["vision_gpu"],
}
_LLAMA = {
    "gpu_layers": lambda v: _integer(v, -1, 1024),
    "threads": lambda v: _integer(v, 0, 512),
    "batch": lambda v: v in (128, 256, 512, 1024, 2048, 4096),
    "kv": lambda v: v in ("f16", "q8_0"),
    "flash": lambda v: v in ("auto", "on", "off"),
    "vision_gpu": lambda v: type(v) is bool,
}


def tuning(engine, values, *, glimmer=False):
    schema = {"strata": _GLIMMER if glimmer else _STRATA, "llamacpp": _LLAMA}[engine]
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
    if engine != "strata" and (options.get("control_vector") or options.get("ple_gguf")):
        raise ValueError("vector_incompatible")
    model = Path(options["model"]).resolve(strict=True)
    if (not model.is_file() or model.suffix.lower() != ".gguf" or catalog.is_visual_component_filename(model)
            or catalog.is_mtp_component_filename(model) or catalog.is_ple_component_filename(model)):
        raise ValueError("model_component")
    parts = catalog.gguf_split_paths(model)
    if Path(parts[0]) != model:
        raise ValueError("missing_shard")
    meta = catalog._cached_gguf_metadata(str(model))
    if meta.get("general.architecture") == "controlvector":
        raise ValueError("model_component")
    glimmer = meta.get("general.architecture") == "muse-glimmer"
    shard2 = None
    ple_gguf = None
    if engine == "strata" and (options.get("shard2") or options.get("ple_gguf")
                               or meta.get("general.architecture") == "qwen4exp"):
        selected_shard = options.get("shard2")
        selected_ple = options.get("ple_gguf")
        if selected_shard and selected_ple:
            raise ValueError("invalid_shard")
        if selected_shard:
            if not Path(selected_shard).is_file():
                raise ValueError("missing_shard")
            try:
                matches = components.second_shards(model, selected_shard)
            except ValueError:
                matches = None
                selected_ple = selected_shard
            if matches is not None:
                shard2 = matches[0]
            else:
                try:
                    ple_gguf = components.ple_tables(model, selected_ple)
                except ValueError as exc:
                    raise ValueError("invalid_shard") from exc
                if len(ple_gguf) != 1:
                    raise ValueError("invalid_shard")
                ple_gguf = ple_gguf[0]
        elif selected_ple:
            matches = components.ple_tables(model, selected_ple)
            if len(matches) != 1:
                raise ValueError("invalid_ple")
            ple_gguf = matches[0]
        else:
            matches = components.second_shards(model)
            if matches is not None:
                if len(matches) != 1:
                    # A single external table is a useful fallback when no
                    # standard split shard was found.
                    ple_matches = components.ple_tables(model)
                    if len(matches) == 0 and len(ple_matches) == 1:
                        ple_gguf = ple_matches[0]
                    else:
                        raise ValueError("ambiguous_shard" if matches else "missing_shard")
                else:
                    shard2 = matches[0]
            elif not all(Path(p).is_file() for p in parts):
                ple_matches = components.ple_tables(model)
                if len(ple_matches) == 1:
                    ple_gguf = ple_matches[0]
                elif len(ple_matches) > 1:
                    raise ValueError("ambiguous_ple")
    if not shard2 and not ple_gguf and not all(Path(p).is_file() for p in parts):
        raise ValueError("missing_shard")
    limit = capacity(meta)
    if limit and ctx > limit:
        raise ValueError("model_context")
    nearby = [str(p) for p in model.parent.glob("*.gguf")]
    projector = None
    if options.get("vision", True):
        projector = options.get("projector") or catalog.select_mmproj_for_model(
            str(model), [p for p in nearby if catalog.is_visual_component_filename(p)])
        if projector and (not Path(projector).is_file() or Path(projector).suffix.lower() != ".gguf"
                          or Path(projector).resolve() == model
                          or catalog._cached_gguf_metadata(projector).get("general.architecture") == "controlvector"):
            raise ValueError("missing_projector")
    settings = tuning(engine, options.get("tuning", {}), glimmer=glimmer)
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
        vector = strata_vectors.available(model, options.get("control_vector"))
        if vector:
            spec["vector"] = vector
        policy = options.get("drafting", "auto")
        if policy not in ("auto", "mtp", "off", "dflash2") or policy == "off" and "spec" in settings:
            raise ValueError("invalid_tuning")
        mtp = None
        if glimmer and policy in ("auto", "mtp") and (options.get("dflash2") or options.get("mtp")):
            policy = "dflash2"
        if glimmer and policy == "mtp":
            raise ValueError("missing_dflash")
        if glimmer and "draft_k" in settings and policy != "dflash2":
            raise ValueError("invalid_tuning")
        if policy in ("auto", "mtp") and options.get("mtp"):
            mtp = Path(options["mtp"]).resolve()
            if not mtp.exists():
                raise ValueError("missing_mtp")
            width = components.index(model)[0].get("qwen4exp.embedding_length")
            if mtp.is_file() and catalog._cached_gguf_metadata(mtp).get("general.architecture") == "controlvector":
                raise ValueError("invalid_mtp")
            if (mtp == model or str(mtp) in (shard2, ple_gguf) or
                    not (mtp.is_dir() and width != 2048 or mtp.is_file() and width != 2560 and mtp.suffix.lower() == ".gguf")):
                raise ValueError("invalid_mtp")
            policy, mtp = "mtp", str(mtp)
        elif policy == "mtp":
            mtp = catalog.select_mtp_for_model(model, nearby)
            if mtp and (components.index(model)[0].get("qwen4exp.embedding_length") == 2560
                        or catalog._cached_gguf_metadata(mtp).get("general.architecture") == "controlvector"):
                raise ValueError("invalid_mtp")
        if policy == "dflash2":
            if glimmer:
                selected = options.get("dflash2") or options.get("mtp")
                if selected:
                    draft_path = Path(selected).resolve()
                    if (not draft_path.is_file() or draft_path.suffix.lower() != ".gguf"
                            or not catalog.is_dflash_component_filename(draft_path)):
                        raise ValueError("invalid_dflash")
                    dflash2 = catalog.select_dflash_for_model(str(model), [str(model), str(draft_path)])
                    if not dflash2:
                        raise ValueError("invalid_dflash")
                    spec["dflash2"] = str(draft_path)
                else:
                    dflash2 = catalog.select_dflash_for_model(str(model), nearby)
                    if not dflash2:
                        raise ValueError("missing_dflash")
                    spec["dflash2"] = dflash2
            else:
                spec["dflash2"] = components.dflash_pack(model, options.get("dflash2"))
        if glimmer:
            spec["glimmer"] = True
        spec.update(shard2=shard2, ple_gguf=ple_gguf, drafting=policy, mtp=mtp)
    return spec


def configure_strata(config, values, *, dflash2=None, vector=None):
    """Modify only the per-process launch recipe generated by the installed wheel."""
    glimmer = config.get("arch") == "muse-glimmer"
    settings = tuning("strata", values, glimmer=glimmer)
    args = config["args"]
    explicit = config.setdefault("user_args", [])
    def set_flag(flag, value):
        for target in (args, explicit):
            if flag in target:
                target[target.index(flag)+1] = str(value)
            else:
                target.extend([flag, str(value)])

    if glimmer:
        # The wheel owns --draft <gguf> and --vision-mode. Qwen's DF2P flags
        # and token-based --kv-resident are not understood by strata-glimmer.
        if "draft_k" in settings and "--draft" not in args:
            raise ValueError("missing_dflash")
        if "kv_layers" in settings:
            config.setdefault("env", {})["GLIMMER_KV_RESIDENT"] = str(settings["kv_layers"])
        for key in ("kv", "kv_swa", "prefill", "draft_k", "cpu_ffn", "elastic"):
            if key in settings:
                set_flag("--prefill-chunk" if key == "prefill" else "--" + key.replace("_", "-"), settings[key])
        return
    if vector:
        strata_vectors.configure(config, vector)
    for key in ("kv", "prefill", "vram_reserve_mib", "expert_cache", "prompt_cache", "ple_io",
                "pool_workers", "pool_affinity", "kv_resident", "prompt_cache_every", "conversation_cache_mib"):
        if key in settings:
            set_flag("--" + key.replace("_", "-"), settings[key])
    if "tail_skip" in settings:
        config.setdefault("env", {})["STRATA_ROUTE_TAIL_SKIP"] = str(settings["tail_skip"])
    if dflash2:
        # The 1.0.1 wheel prepares a plain GGUF pack. Its native server accepts
        # a pinned DF2P path via user_args, including for nonstandard model names.
        qwen4 = bool(config.get("qwen4_gguf"))
        runtime = Path(config["exe"]).parents[2 if qwen4 else 1]
        vocab = runtime / ("terminal/data" if qwen4 else "data") / "draft_vocab.bin"
        if not vocab.is_file() or "--mtp" in args or config.get("qwen4_mtp"):
            raise ValueError("unsupported_dflash")
        if "--spec" in args:
            pos = args.index("--spec")
            del args[pos:pos + 2]
        flags = ["--draft", "dflash2", "--draft-model", dflash2, "--draft-fallback", "none",
                 "--mtp-draft-vocab", str(vocab), "--spec", str(settings.get("spec", 6))]
        if qwen4:
            flags.extend(["--draft-tap", "block-input"])
        config["drafting"] = "dflash2"
        args.extend(flags)
        explicit.extend(flags)
    elif "spec" in settings:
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
    glimmer = bool(params.pop("glimmer", False))
    settings = tuning(engine, params.pop("tuning", {}), glimmer=glimmer)
    if engine == "llamacpp":
        from modules.standalone_llama import LlamaClient
        return LlamaClient(params, settings)
    from simpai_strata import Strata
    factory = Strata
    dflash2 = params.pop("dflash2", None)
    vector = params.pop("vector", None)
    ple_gguf = params.pop("ple_gguf", None)
    if ple_gguf:
        try:
            supports_ple = "ple_gguf" in inspect.signature(Strata).parameters
        except (TypeError, ValueError):
            supports_ple = False
        if not supports_ple:
            raise ValueError("unsupported_ple")
        params["ple_gguf"] = ple_gguf
    if vector:
        strata_vectors.selection(vector, strata_vectors.family(params["model_path"]))
    if glimmer and params.get("drafting") == "dflash2":
        if not dflash2 or params.get("mtp"):
            raise ValueError("missing_dflash")
        params["dflash2"] = dflash2
    elif params.get("drafting") == "dflash2":
        if not dflash2 or params.get("mtp"):
            raise ValueError("missing_dflash")
        params["drafting"] = "off"  # Never pack the embedded MTP alongside DFlash2.
    needs_configure = (settings.keys() - {"vision_gpu"} or vector or ple_gguf
                       or dflash2 and not glimmer)
    if needs_configure:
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
                    if glimmer != (config.get("arch") == "muse-glimmer"):
                        raise ValueError("unsupported_tuning")
                    configure_strata(config, settings, dflash2=dflash2, vector=vector)
                    path.write_text(json.dumps(config), encoding="utf-8")
                    return result

            def chat(self, messages, *, stream=False, **options):
                if vector:
                    options.setdefault("experimental_speed_projection", False)
                return super().chat(messages, stream=stream, **options)

        factory = ConfiguredStrata
    if snapshots and hasattr(Strata, "save_session"):
        from modules.strata_shared import agent_home
        params["session_dir"] = agent_home() / "snapshots"
    if cache_dir:
        params["cache_dir"] = cache_dir
    return factory(**params, gpu_sleep=True, vision_gpu=settings.get("vision_gpu", False))


def validate_client(client, spec):
    try:
        info = client.validate()
    except RuntimeError as exc:
        # The wheel returns diagnostics from its worker. Only send known codes to Qt.
        message = str(exc).lower()
        if "mtp requested but no compatible" in message:
            raise ValueError("missing_mtp") from exc
        if "inspect_projector" in message:
            raise ValueError("missing_projector") from exc
        if "inspect_qwen4_mtp" in message or "inspect_mtp" in message:
            raise ValueError("invalid_mtp") from exc
        if spec.get("shard2") and "inspect_model" in message:
            raise ValueError("invalid_shard") from exc
        raise
    if spec.get("vector") and info.get("family") != spec["vector"]:
        raise ValueError("vector_incompatible")
    if spec.get("tuning", {}).get("spec") and not (info.get("mtp") or spec.get("dflash2")):
        raise ValueError("missing_mtp")
    return info
