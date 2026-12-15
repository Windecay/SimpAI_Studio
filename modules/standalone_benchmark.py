"""One cold model load, a warm-up and three comparable text workloads per worker."""
from contextlib import closing, contextmanager, nullcontext
from statistics import median
from threading import Event, Thread
import time

from modules import standalone_budget as budget, standalone_inference as inference
from modules.standalone_metrics import TurnMetrics


TOKENS = 96
TOPICS = ("mountain observatory", "coastal lighthouse", "forest research station")


def _prompt(topic):
    # Separate prefixes prevent an exact replay from turning the prefill test into a cache hit.
    return (f"At a {topic}, write a detailed field report of at least 450 words in English. "
            "Use continuous prose and begin immediately. Explain how the conditions change hourly, "
            "using the measurements below as evidence. Include observations, possible causes and a "
            "plan for tomorrow. Do not copy the table.\n" +
            "\n".join(f"{hour:02}:00 | {12+hour%9} C | {40+hour%11}% | wind {5+hour%7} km/h"
                      for hour in range(24)))


@contextmanager
def _sample_memory(cpu):
    """Sample device-wide free memory without starting a CUDA context or timing nvidia-smi."""
    import psutil
    nv = handle = None
    if not cpu:
        try:
            from tools.strata_devices import inspect
            import pynvml as nv
            uid = inspect(include_uuid=True)["devices"][0]["uuid"]
            nv.nvmlInit()
            handle = nv.nvmlDeviceGetHandleByUUID("GPU-" + uid[4:])
        except Exception:
            handle = None
    baseline, lowest, metrics = {}, {}, {}
    stopped = Event()

    def sample():
        try:
            values = {"ram": psutil.virtual_memory().available}
            if not cpu:
                if handle is not None:
                    values["gpu"] = nv.nvmlDeviceGetMemoryInfo(handle).free
                elif (free := budget.available().get("free_gpu")) is not None:
                    values["gpu"] = free
            for key, value in values.items():
                baseline.setdefault(key, value)
                lowest[key] = min(value, lowest.get(key, value))
        except Exception:
            metrics["monitor_failed"] = True

    def observe():
        while not stopped.wait(.15 if cpu or handle is not None else 1.5):
            sample()

    sample()
    monitor = Thread(target=observe, daemon=True)
    monitor.start()
    try:
        yield metrics
    finally:
        stopped.set()
        monitor.join(timeout=4)
        sample()
        for key, value in lowest.items():
            metrics[key + "_peak"] = baseline[key] - value
            metrics[key + "_free"] = value
        if nv is not None:
            try:
                nv.nvmlShutdown()
            except Exception:
                pass


def _measure(client, spec, topic):
    measured = {}

    def capture(**event):
        if event["measured"]:
            measured.update(event["metrics"])

    warmup = topic is None
    prompt = "Write a short paragraph about the seasons." if warmup else _prompt(topic)
    args = dict(stream=True, temperature=0, reasoning_effort="none", max_tokens=16 if warmup else TOKENS,
                stream_options={"include_usage": True})
    if spec.get("engine") == "llamacpp":
        args["_measure"] = True
    meter = TurnMetrics(spec["context_size"], capture)
    meter.begin()
    meter.admitted()
    meter.generating(True)
    text = False
    with closing(client.chat([dict(role="user", content=prompt)], **args)) as stream:
        for event in stream:
            if event.get("error"):
                raise ValueError("inference")
            for choice in event.get("choices") or ():
                text |= bool(str((choice.get("delta") or {}).get("content") or "").strip())
            meter.observe(event)
    meter.finish()
    if not text:
        raise ValueError("empty")
    if not warmup and (measured.get("output", 0) < TOKENS * .9 or not measured.get("average_tps")
                       or "first_ms" not in measured):
        raise ValueError("incomplete")
    return measured


def summarize(samples, memory, cpu):
    if len(samples) != len(TOPICS):
        raise ValueError("incomplete")
    speeds = [s["average_tps"] for s in samples]
    result = dict(memory, count=len(samples))
    for key in ("average_tps", "first_ms", "decode_tps", "prefill_tps", "prompt", "output"):
        if all(key in s for s in samples):
            result[key] = median(s[key] for s in samples)
    result["spread"] = round(100 * (max(speeds)-min(speeds)) / median(speeds), 1)
    if memory.get("monitor_failed") or "ram_free" not in memory or not cpu and "gpu_free" not in memory:
        result["warning"] = "telemetry"
    elif memory["ram_free"] < 512*budget.MIB or not cpu and memory["gpu_free"] < 256*budget.MIB:
        result["warning"] = "headroom"
    elif result["spread"] > 35:
        result["warning"] = "unstable"
    return result


def run(options, key, notify):
    if not key or inference.model_key(options) != key:
        raise ValueError("changed")
    spec = inference.model_spec(options, inference.context_size(options["context"]))
    row = budget.estimate(options)
    if not budget.benchmark_fits(row):
        raise ValueError("capacity")
    cpu = bool(row.get("cpu"))
    engine = spec.get("engine", "strata")
    if engine == "strata":
        from tools.strata_install import runtime_access
        guard = runtime_access()
    else:
        guard = nullcontext()
    with guard, closing(inference.create_client(spec)) as client:
        notify(stage="loading")
        with _sample_memory(cpu) as memory:
            started = time.monotonic()
            inference.validate_client(client, spec)
            client.load()
            if spec.get("vector"):
                from modules.strata_vectors import RequestClient
                client = RequestClient(client, bool(options.get("control_vector")))
            load_ms = round((time.monotonic() - started)*1000)
            notify(stage="warmup")
            _measure(client, spec, None)
            samples = []
            for i, topic in enumerate(TOPICS, 1):
                notify(stage="measuring", iteration=i)
                samples.append(_measure(client, spec, topic))
            notify(stage="releasing")
    if inference.model_key(options) != key:
        raise ValueError("changed")
    return dict(summarize(samples, memory, cpu), load_ms=load_ms, device="CPU" if cpu else row.get("device", ""))
