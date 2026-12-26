"""Cold-start estimates from GGUF headers and tensor offsets. No model load or CUDA context."""
from collections import Counter
from pathlib import Path
import re
import struct
import subprocess

from modules import standalone_inference as inference, vlm_model_catalog as gguf

MIB = 1 << 20
GIB = 1 << 30


def available(*, cpu=False):
    """Match the first CUDA-visible card by UUID, not by the order printed by nvidia-smi."""
    result = {}
    try:
        import psutil
        memory = psutil.virtual_memory()
        result.update(free_ram=memory.available, total_ram=memory.total)
    except (ImportError, OSError):
        pass
    if cpu:
        return result
    try:
        from tools.strata_devices import inspect
        devices = inspect(include_uuid=True)["devices"]
        result["cards"] = len(devices)
        if devices:
            result["device"] = devices[0]["name"]
            output = subprocess.run(
                ["nvidia-smi", "--query-gpu=uuid,memory.free,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in output.stdout.decode("ascii", "replace").splitlines():
                uid, free, total = [s.strip() for s in line.split(",")]
                if uid.lower() == devices[0].get("uuid"):
                    result.update(free_gpu=int(free)*MIB, total_gpu=int(total)*MIB)
                    break
    except (OSError, AttributeError, ValueError, subprocess.TimeoutExpired):
        pass
    return result


def _header(path):
    """Walk only the selected file's index, including splits with both PLE and ordinary layers."""
    with path.open("rb", buffering=256*1024) as f:
        size = path.stat().st_size
        if f.read(4) != b"GGUF":
            raise ValueError("model_component")
        version = f.read(4)
        endian = "<" if int.from_bytes(version, "little") in gguf.GGUF_SUPPORTED_VERSIONS else ">"
        if struct.unpack(endian+"I", version)[0] not in gguf.GGUF_SUPPORTED_VERSIONS:
            raise ValueError("model_component")
        def read(fmt):
            return gguf._gguf_read_uint(f, endian, fmt)

        count, keys = read("Q"), read("Q")
        if keys > gguf.GGUF_MAX_METADATA_ENTRIES or not 1 <= count <= 200000:
            raise ValueError("model_component")
        meta = {}
        for _ in range(keys):
            key = gguf._gguf_read_string(f, endian, size, True, 512)
            kind = read("I")
            if kind in gguf.GGUF_SCALAR_FORMATS or key == "general.architecture":
                meta[key] = gguf._gguf_read_value(f, endian, size, kind)
            else:
                gguf._gguf_skip_value(f, endian, size, kind)
        offsets = []
        for _ in range(count):
            name = gguf._gguf_read_string(f, endian, size, True, 512)
            dims = read("I")
            if not 1 <= dims <= 4 or not name:
                raise ValueError("model_component")
            gguf._gguf_skip_bytes(f, 8*dims + 4, size)
            offsets.append((read("Q"), name))
        alignment = meta.get("general.alignment", 32)
        if type(alignment) is not int or not 1 <= alignment <= 65536:
            raise ValueError("model_component")
        offsets.sort()
        offsets.append((size - ((f.tell()+alignment-1)//alignment)*alignment, ""))
        weights = Counter()
        for (pos, name), (end, _) in zip(offsets, offsets[1:]):
            if end <= pos:
                raise ValueError("model_component")
            weights[name] += end - pos
        return meta, weights


def _layout(meta, ctx, settings, strata):
    arch = meta.get("general.architecture")
    if strata and arch == "muse-glimmer":
        # Glimmer has a sliding ring, not Qwen's recurrent blocks and sparse index.
        return None
    def number(key, default=0):
        value = meta.get(f"{arch}.{key}", default)
        return value if type(value) is int and 0 <= value <= 1048576 else 0

    blocks = number("block_count") - number("nextn_predict_layers")
    heads = number("attention.head_count_kv")
    dim = number("embedding_length") // max(1, number("attention.head_count"))
    key = number("attention.key_length", dim)
    value = number("attention.value_length", dim)
    interval = number("full_attention_interval", 1)
    if not 1 <= interval <= blocks <= 4096 or not heads or not key or not value:
        return None
    full = blocks // interval
    # Hybrid GDN blocks store recurrent state, not one K/V pair per context position.
    state = (blocks-full) * number("ssm.time_step_rank") * number("ssm.state_size")**2 * 4
    if strata:
        # Same per-element formats and sparse indexer as Strata's qwen4_fit.
        width = {"fp16": 2, "int8": 33/32, "k8v4": 51/64, "q4_0": 18/32}[settings.get("kv", "int8")]
        state += ctx * full * number("attention.indexer.key_length")
    else:
        width = 34/32 if settings.get("kv") == "q8_0" else 2
    return blocks, full, interval, int(full * heads * (key+value) * width), state


def _inventory(tensors, blocks, strata):
    weights = Counter()
    experts = ple = embedded = 0
    for name, size in tensors.items():
        layer = re.match(r"blk\.(\d+)\.", name)
        if strata and name.startswith("per_layer_token_embd"):
            ple += size
        elif strata and (name.startswith("mtp.") or layer and int(layer[1]) >= blocks):
            embedded += size
        else:
            weights[int(layer[1]) if layer else blocks if name.startswith("output") else -1] += size
            if "_exps." in name:
                experts += size
    return weights, experts, ple, embedded


def _glimmer_plan(spec, tensors, hardware, vision, draft):
    """Muse-Glimmer 1.5 30B, one sequence. Placement is only known after the CUDA prescan."""
    cfg, ctx = spec.get("tuning", {}), max(4096, spec["context_size"])
    # glimmer_planner.hpp: 2 KV heads x 128 channels x K/V, including quantization scales.
    row = {"fp16": 1024, "q8_0": 544, "q5_0": 352, "q4_1": 320, "q4_0": 288, "nvfp4": 288}
    fmt = cfg.get("kv", "auto")
    global_rows = (288, 1024) if fmt == "auto" else (row[fmt], row[fmt])
    # In single-sequence mode automatic SWA stays FP16, even if global KV is quantized.
    swa_row = row["q8_0"] if cfg.get("kv_swa") == "q8_0" else row["fp16"]
    chunk = cfg.get("prefill")
    chunks = (chunk, chunk) if chunk else (128, 4096)
    full = [13 * ctx * size for size in global_rows]
    sliding = [39 * min(ctx, 2048 + n) * swa_row for n in chunks]
    weights = sum(tensors.values()) + (draft if spec.get("drafting") != "off" else 0)
    return dict(hardware, weights=weights, vision=vision, glimmer=True, global_kv=full, sliding_kv=sliding,
                kv_layers=cfg.get("kv_layers"), elastic=bool(cfg.get("elastic")),
                recommendation={"reason": "architecture"})


def plan(spec, meta, tensors, hardware, vision=0, draft=0, *, inventory=None):
    strata = spec.get("engine", "strata") == "strata"
    if strata and meta.get("general.architecture") == "muse-glimmer":
        return _glimmer_plan(spec, tensors, hardware, vision, draft)
    cfg, ctx = spec.get("tuning", {}), spec["context_size"]
    layout = _layout(meta, ctx, cfg, strata)
    result = dict(hardware, vision=vision)
    if not layout:
        return dict(result, weights=sum(tensors.values()))
    blocks, full, interval, per_token, state = layout
    kv = per_token * ctx
    reserve = cfg.get("vram_reserve_mib", 512 if strata else 0) * MIB
    free = hardware.get("free_gpu")
    budget = max(0, free-reserve) if free is not None else None
    weights, experts, ple, embedded = inventory or _inventory(tensors, blocks, strata)
    moved = spill = 0
    trunk = sum(weights.values())
    if strata:
        # Plan for the enabled drafter even when auto mode may skip it at run time.
        if spec.get("drafting") != "off" and (embedded or draft):
            trunk += draft or embedded
        resident = cfg.get("kv_resident") or ctx
        cold = (ctx-resident) * per_token
        ram = cold + (0 if cfg.get("ple_io") == "direct" else ple) + cfg.get("conversation_cache_mib", 0)*MIB
        work = 1536*MIB
        gpu = trunk + kv - cold + state + work
        slots = meta.get("qwen4exp.expert_count", 0)
        if "expert_cache" in cfg and type(slots) is int and slots > 0:
            moved = int(experts * (1 - min(1, cfg["expert_cache"]/(blocks*slots))))
            gpu -= moved
            ram += moved
        else:
            result.update(auto=True, movable=experts)
        result.update(ple=ple, cold=cold)
    else:
        layers = cfg.get("gpu_layers")
        if layers is None and hardware.get("cards") == 0:
            layers = 0
        count = blocks+1 if layers is None or layers == -1 else min(layers, blocks+1)
        offloaded = sum(size for layer, size in weights.items() if layer >= max(0, blocks-count)
                        and (layer < blocks or count > blocks))
        # The last N repeating layers are offloaded first. Only full-attention layers carry KV.
        gpu_full = full - (blocks-min(count, blocks)) // interval
        gpu_cache = int(kv * max(0, gpu_full) / full + state * min(count, blocks)/blocks)
        work = (512 + min(cfg.get("batch", 2048), 512))*MIB
        gpu = offloaded + gpu_cache + (work if count else 0)
        ram = trunk - offloaded + kv + state - gpu_cache + (0 if count else work)
        if layers is None:
            result.update(auto=True, movable=offloaded+gpu_cache)
        result["cpu"] = not count
    if vision:
        if cfg.get("vision_gpu") and not result.get("cpu"):
            gpu += vision + 384*MIB
        else:
            ram += vision + 384*MIB
    target = gpu
    if budget is not None and result.get("auto"):
        spill = min(result["movable"], max(0, gpu-budget))
        gpu -= spill
        ram += spill
    # Mapped expert pages can remain resident even after copying weights to the GPU.
    # Show that additional working set separately, not as a guaranteed allocation.
    mapped = max(0, experts - moved - spill) if strata else 0
    return dict(result, weights=trunk, kv=kv, state=state, reserve=reserve, work=work, gpu=gpu, ram=ram, mapped=mapped,
                target=target, gpu_short=budget is not None and gpu > budget,
                ram_short=ram > hardware.get("free_ram", float("inf")))


def _recommend(spec, meta, hardware, evaluate):
    """Search the launcher's supported settings at the requested context, without loading weights."""
    cfg = spec.get("tuning", {})
    strata = spec.get("engine", "strata") == "strata"
    ctx = spec["context_size"]
    if strata and meta.get("general.architecture") != "qwen4exp":
        return {"reason": "architecture"}
    cpu = not strata and (cfg.get("gpu_layers") == 0 or hardware.get("cards") == 0)
    if not cpu and hardware.get("cards") == 0:
        return {"reason": "no_gpu"}
    if "free_ram" not in hardware or (not cpu and "free_gpu" not in hardware):
        return {"reason": "telemetry"}
    # Allow for other applications and peaks not represented by the tensor inventory.
    headroom = min(2048, max(768, (hardware.get("total_gpu", hardware.get("free_gpu", 0)) // (4*GIB))*256))
    ram_limit = hardware["free_ram"] - 1024*MIB
    gpu_limit = 0 if cpu else max(0, hardware["free_gpu"] - headroom*MIB)

    def proposal(values, row):
        return dict(tuning=values, gpu=row["gpu"], ram=row["ram"], spill=row["target"]-row["gpu"],
                    headroom_mib=0 if row.get("cpu") else headroom)

    if strata:
        # Let Strata place the experts against the current free VRAM at load time.
        # Prefer a full INT8 cache, then Q4, then a smaller resident window.
        base = dict(cfg, vram_reserve_mib=headroom, prefill=2048 if gpu_limit >= 12*GIB else 512)
        base.pop("expert_cache", None)
        base.pop("kv_resident", None)
        best = None
        for resident in (0, 262144, 131072, 65536, 32768, 20480):
            if resident >= ctx:
                continue
            for kv in ("int8", "q4_0"):
                values = dict(base, kv=kv)
                if resident:
                    values["kv_resident"] = resident
                row = evaluate(values)
                if row["gpu"] > gpu_limit or row["ram"] > ram_limit:
                    continue
                candidate = proposal(values, row)
                if not candidate["spill"]:
                    return candidate
                # Avoid trading precision or streaming KV for a negligible reduction in CPU experts.
                if not best or candidate["spill"] + 512*MIB < best["spill"]:
                    best = candidate
        return best or {"reason": "capacity"}

    blocks = _layout(meta, ctx, cfg, False)[0]
    if not cpu:
        # With fixed KV and batch, adding GPU layers never decreases the VRAM estimate.
        best_count, best = 0, None
        for kv in ("f16", "q8_0"):
            if kv == "q8_0" and cfg.get("flash") == "off":
                continue
            values = dict(cfg, kv=kv, batch=1024 if gpu_limit >= 8*GIB else 256)
            if kv == "q8_0":
                values["flash"] = "on"
            last = min(1024, blocks) + 1  # The last UI option (-1) includes the output layer.
            low, high = 1, last
            while low <= high:
                n = (low + high) // 2
                values["gpu_layers"] = -1 if n == last else n
                row = evaluate(values)
                if row["gpu"] > gpu_limit:
                    high = n - 1
                else:
                    if row["ram"] <= ram_limit and n > best_count:
                        best_count, best = n, proposal(values.copy(), row)
                    low = n+1
            if best_count == last:
                return best
        if best:
            return best
    values = dict(cfg, gpu_layers=0, kv="f16", batch=512)
    values.pop("vision_gpu", None)
    row = evaluate(values)
    return proposal(values, row) if row["ram"] <= ram_limit else {"reason": "capacity"}


def benchmark_candidates(spec, recommendation, evaluate):
    """Only benchmark settings the UI can restore, at the selected context and drafting policy."""
    base = recommendation.get("tuning")
    if not base:
        return []
    current = spec.get("tuning", {})
    cpu = base.get("gpu_layers") == 0
    variants = [("current", current), ("suggested", base)]
    if spec.get("engine", "strata") == "strata":
        variants += [
            ("compact", dict(base, kv="q4_0", prefill=512)),
            ("throughput", dict(base, prefill=4096)),
            ("small_batch", dict(base, prefill=1024)),
        ]
    else:
        if not cpu and base.get("flash") != "off":
            variants.append(("compact", dict(base, kv="q8_0", batch=256, flash="on")))
        variants += [("throughput", dict(base, batch=2048)), ("small_batch", dict(base, batch=256)),
                     ("medium_batch", dict(base, batch=1024))]
    candidates = []
    for name, values in variants:
        if any(c["tuning"] == values for c in candidates):
            continue
        row = evaluate(values)
        # Do not mix CPU-only and GPU measurements, even when auto placement selected CPU.
        if bool(row.get("cpu")) != cpu or not benchmark_fits(row):
            continue
        candidates.append(dict(name=name, tuning=values, gpu=row["gpu"], ram=row["ram"]))
        if len(candidates) == 3:
            break
    return candidates


def benchmark_fits(row):
    if "gpu" not in row or "free_ram" not in row or row["ram"] + GIB > row["free_ram"]:
        return False
    return bool(row.get("cpu") or ("free_gpu" in row and not row["gpu_short"] and
                                    row["gpu"] + 512*MIB <= row["free_gpu"]))


def estimate(options, *, benchmark=False):
    spec = inference.model_spec(options, inference.context_size(options["context"]))
    paths = [Path(p) for p in inference.components.model_files(spec)]
    meta, tensors = _header(paths[0])
    for path in paths[1:]:
        tensors.update(_header(path)[1])
    hardware = available(cpu=spec.get("tuning", {}).get("gpu_layers") == 0)
    vision = Path(spec["projector"]).stat().st_size if spec.get("projector") else 0
    drafter = spec.get("dflash2") or spec.get("mtp")
    draft = 0
    if drafter:
        path = Path(drafter)
        if path.is_dir():
            draft = sum(p.stat().st_size for p in path.glob("*.bin"))
        elif spec.get("mtp"):
            # A full Qwen4 GGUF can donate its MTP layer without loading its trunk twice.
            _, weights = _header(path)
            draft = sum(size for name, size in weights.items() if name.startswith("blk.40.")) or path.stat().st_size
        else:
            draft = path.stat().st_size
    strata = spec.get("engine", "strata") == "strata"
    layout = _layout(meta, spec["context_size"], spec.get("tuning", {}), strata)
    inventory = _inventory(tensors, layout[0], strata) if layout else None

    def evaluate(values):
        return plan(dict(spec, tuning=values), meta, tensors, hardware, vision, draft, inventory=inventory)

    result = evaluate(spec.get("tuning", {}))
    if spec.get("vector"):
        result["control_vector"] = spec["vector"]
    if layout:
        result["recommendation"] = _recommend(spec, meta, hardware, evaluate)
        if benchmark:
            result["benchmarks"] = benchmark_candidates(spec, result["recommendation"], evaluate)
    return result
