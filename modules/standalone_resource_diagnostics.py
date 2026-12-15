"""Bounded, phase-specific host observations. No raw logs, paths, device names or prompts."""
from copy import deepcopy
import math
import time
from urllib.parse import urlsplit


def _valid(value):
    return type(value) in (int, float) and 0 <= value < 10**10 and math.isfinite(value)


def _range(row, key, value):
    if not _valid(value):
        return
    lo, hi = key + "_min", key + "_peak"
    row[lo] = min(row.get(lo, value), value)
    row[hi] = max(row.get(hi, value), value)


def _load(row, key, value):
    if _valid(value) and value <= 100:
        row[key + "_sum"] = row.get(key + "_sum", 0) + value
        row[key + "_n"] = row.get(key + "_n", 0) + 1


def _memory(row, key, used, total, offset):
    if not (_valid(used) and _valid(total) and total and used <= total):
        return
    if used > row.get(key + "_peak", -1):
        row[key + "_peak_s"] = round(offset, 1)
    _range(row, key, used)
    row[key + "_total"] = total
    row[key + "_n"] = row.get(key + "_n", 0) + 1
    threshold = .95 if key == "vram" else .92
    row[key + "_high"] = row.get(key + "_high", 0) + int(used / total >= threshold)


class Window:
    """The monitor lock protects transitions, observations and snapshots together."""
    def __init__(self, phase, prior=None):
        self.phases = deepcopy(prior or {})
        self.phase = phase
        self.started = time.monotonic()

    def snapshot(self):
        phases = deepcopy(self.phases)
        row = phases.setdefault(self.phase, {})
        row["ms"] = row.get("ms", 0) + round(1000 * (time.monotonic() - self.started))
        return phases

    def switch(self, phase):
        if phase != self.phase:
            self.phases = self.snapshot()
            self.phase = phase
            self.started = time.monotonic()

    def add(self, sample, started):
        # Do not count a slow driver read that began before this stage, or queue time as execution.
        if self.phase == "queue" or started < self.started or not sample:
            return
        row = self.phases.setdefault(self.phase, {})
        row["samples"] = row.get("samples", 0) + 1
        _load(row, "cpu", sample.get("cpu"))
        offset = row.get("ms", 0) / 1000 + started - self.started
        _memory(row, "ram", sample.get("ram"), sample.get("capacity"), offset)
        for key in ("read", "write", "down", "up"):
            _range(row, key, sample.get(key))
        for gpu in sample.get("gpus", [])[:16]:
            if type(gpu.get("index")) is not int:
                continue
            card = row.setdefault("cards", {}).setdefault(str(gpu["index"]), {})
            _memory(card, "vram", gpu.get("used"), gpu.get("total"), offset)
            _load(card, "load", gpu.get("load"))
            _range(card, "temp", gpu.get("temp"))


def job_phase(owner, job):
    if (job["state"] not in ("submitting", "waiting") or owner.backend == "cloud"
            or job.get("cloud_binding") or job.get("cloud_route") or job.get("cast") or job.get("sample")):
        return None
    base = getattr(owner.studio, "base", "")
    if not isinstance(base, str) or urlsplit(base).hostname not in ("localhost", "127.0.0.1", "::1"):
        return None
    if job["state"] == "waiting" and not job.get("retries"):
        if job.get("run_state") in ("queued", "pending"):
            return "queue"
        if job.get("run_state") in ("running", "processing"):
            return "run"
    return "awaiting"


def _summary(row, card=False):
    load = "load" if card else "cpu"
    keys = (("vram_min", "vram_peak", "vram_total", "vram_n", "vram_high", "vram_peak_s", "temp_peak") if card else
            ("ms", "samples", "ram_min", "ram_peak", "ram_total", "ram_n", "ram_high", "ram_peak_s",
             "read_peak", "write_peak", "down_peak", "up_peak"))
    result = {k: round(row[k], 1) for k in keys if _valid(row.get(k))}
    if _valid(row.get(load + "_sum")) and _valid(row.get(load + "_n")) and row[load + "_n"]:
        result[load + "_avg"] = round(row[load + "_sum"] / row[load + "_n"], 1)
    return result


def report(phases):
    """Rebuild from a small numeric allowlist, including after an archive restore."""
    result = {}
    for phase in ("queue", "awaiting", "run", "load", "decode"):
        row = phases.get(phase)
        if not isinstance(row, dict):
            continue
        stats = _summary(row)
        cards = row.get("cards")
        if isinstance(cards, dict):
            gpus = [dict(index=int(index), **_summary(card, True)) for index, card in cards.items()
                    if isinstance(index, str) and index.isascii() and index.isdigit() and len(index) <= 3
                    and isinstance(card, dict)]
            # Show the tightest cards first on large systems; never add their capacities.
            gpus.sort(key=lambda g: g.get("vram_total", float("inf")) - g.get("vram_peak", 0))
            if gpus:
                stats["gpus"] = gpus[:4]
                if len(gpus) > 4:
                    stats["more_gpus"] = len(gpus) - 4
        result[phase] = stats
    return result


def inference(monitor, chat, lang, index=1):
    evidence = monitor.inference_log(chat, index)
    if not evidence:
        return {"ok": False, "code": "no_inference_record"}
    return dict(evidence, resource_notes=describe(evidence, lang))


_FAILURES = {
    "gpu_memory": ("引擎报告显存不足。核对模型所在显卡，先降低上下文或减少 GPU 驻留。", "VRAM allocation failed. Check placement, context and GPU offload."),
    "out_of_memory": ("内存分配失败。先检查可用内存，卸载空闲模型后再试。", "Memory allocation failed. Check RAM and unload idle models."),
    "provider_auth": ("API 拒绝授权，请在原连接设置核对凭据。", "Check authorization in the API connection settings."),
    "provider_limit": ("API 触发限额或限速，请核对配额与并发请求。", "Check the API quota and request rate."),
    "provider_timeout": ("API 请求超时，请检查服务状态和连接。", "The API timed out. Check the service and connection."),
    "provider_error": ("API 拒绝或未完成请求，请核对模型和接口支持的参数。", "Check the model and supported API parameters."),
    "model_load_timeout": ("模型加载超时，先检查模型盘读取和可用内存。", "Model loading timed out. Check disk reads and available memory."),
    "context_limit": ("输入超出上下文，请压缩历史或精简附件。", "Shorten the history or attachments to fit the context."),
    "missing_file": ("加载所需的文件缺失，请核对模型和分片。", "Check for missing model files or shards."),
}


def describe(data, lang):
    """An evidence-based fallback even when the model is unavailable or has no tools."""
    cn = lang == "cn"
    phases = data.get("host_phases", {})
    lines = []
    if data.get("inference"):
        call = data["inference"]
        state = {"done": "已完成", "failed": "未完成", "cancelled": "已停止"}[call["state"]] if cn else call["state"]
        diagnostic = data.get("diagnostic")
        if diagnostic:
            code = diagnostic["code"]
            state = f"{diagnostic['stage']} · {code}"
        lines.append(f"{'本次推理' if cn else 'Inference'} · {state} · {call['duration_ms']/1000:.1f} s")
        if diagnostic and code in _FAILURES:
            lines.append(_FAILURES[code][0 if cn else 1])
        for key, name, english, unit in (
                ("wait_ms", "等待推理位置", "Admission wait", "ms"), ("load_ms", "模型准备", "Model preparation", "ms"),
                ("first_ms", "首字延迟", "First token", "ms"), ("decode_tps", "解码", "Decode", "tok/s"),
                ("prefill_tps", "预填充", "Prefill", "tok/s"), ("average_tps", "含首字平均", "End-to-end average", "tok/s")):
            if key in call:
                lines.append(f"{name if cn else english}: {call[key]:g} {unit}")
        if call.get("wait_ms", 0) >= 2000:
            lines.append("等待时间较长，先检查队列，错开并行请求。" if cn else
                         "Admission was slow. Check the queue and stagger concurrent requests.")
        if call.get("load_ms", 0) >= 3000:
            lines.append("模型准备耗时较长。用同一模型连续试两次，对比首次加载与热启动。" if cn else
                         "Model preparation was slow. Compare a cold and warm request with the same model.")
        if call.get("first_ms", 0) >= 3000:
            lines.append("首字等待较长。用短上下文对照，检查输入长度和缓存复用。" if cn else
                         "First token was slow. Compare a shorter context and check prompt reuse.")
        if call.get("context") and call.get("prompt", 0) >= .85 * call["context"]:
            lines.append("输入已占配置上下文的 85% 以上。先压缩历史或精简附件，为输出留出空间。" if cn else
                         "Input used at least 85% of configured context. Summarize history or trim attachments to leave room for output.")
        if data.get("remote"):
            lines.append("API 只反映本次请求耗时，无法据此判断服务端显存或网络瓶颈。" if cn else
                         "API timings cannot identify provider VRAM pressure or a network bottleneck.")
    if not phases:
        if not data.get("remote"):
            lines.append("本次没有可核实的本机资源采样，不能用当前占用倒推当时的情况。" if cn else
                         "No host measurements for this request. Current usage cannot explain a past run.")
        return lines
    labels = {"queue": "排队", "awaiting": "等待执行状态", "run": "后端运行", "load": "模型准备", "decode": "推理"}
    pressure = ram_pressure = False
    for phase, stats in phases.items():
        readings = [f"{labels[phase] if cn else phase} {stats.get('ms', 0) / 1000:.1f} s"]
        if phase != "queue":
            count = stats.get("samples", 0)
            readings.append(f"{count} 次采样" if cn else f"{count} samples")
        if phase not in ("queue", "awaiting"):
            for gpu in stats.get("gpus", []):
                if not gpu.get("vram_total") or "vram_peak" not in gpu or "vram_min" not in gpu:
                    continue
                low, high, total = (gpu[k]/1024 for k in ("vram_min", "vram_peak", "vram_total"))
                detail = f"GPU {gpu['index']} {'显存' if cn else 'VRAM'} {low:.1f}–{high:.1f} / {total:.1f} GiB"
                if gpu.get("vram_high"):
                    detail += f" ({gpu['vram_high']}/{gpu['vram_n']} ≥95%)"
                if "load_avg" in gpu:
                    detail += f" · {'平均负载' if cn else 'mean load'} {gpu['load_avg']:g}%"
                readings.append(detail)
                pressure |= high / total >= .95
            if stats.get("ram_total") and "ram_peak" in stats:
                readings.append(f"RAM {stats['ram_peak']/1024:.1f} / {stats['ram_total']/1024:.1f} GiB")
                ram_pressure |= stats["ram_peak"] / stats["ram_total"] >= .92
            if "cpu_avg" in stats:
                readings.append(f"CPU {stats['cpu_avg']:g}%")
        lines.append(" · ".join(readings))
    if phases.get("queue", {}).get("ms", 0) > max(3000, phases.get("run", {}).get("ms", 0)):
        lines.append("排队时间超过已观察到的执行时间，先核对队列，不要重复提交。" if cn else
                     "Queue time exceeded observed execution. Check the queue; do not resubmit.")
    if pressure:
        if data.get("inference"):
            lines.append("有显卡的整机显存占用曾达到 95%。先核对模型所在卡，再对比更短上下文或减少 GPU 驻留。" if cn else
                         "Host VRAM reached 95% on a card. Check model placement before comparing a shorter context or less GPU offload.")
        else:
            lines.append("有显卡的整机显存占用曾达到 95%。先核对任务所在卡和并发占用；可单独降低批量或每帧像素做对照。" if cn else
                         "Host VRAM reached 95% on a card. Verify placement and competing work; compare a smaller batch or fewer pixels per frame.")
    if ram_pressure:
        lines.append("系统内存占用曾达到 92%。先减少并行任务，内存紧张时优先卸载空闲模型，不要把模型转存到内存。" if cn else
                     "RAM reached 92%. Reduce concurrency and unload idle models instead of moving them into RAM.")
    if any(p.get("samples") for p in phases.values()):
        lines.append("读数包含整机其他程序，采样峰值不能单独证明故障原因。" if cn else
                     "Samples include other applications. Peaks alone do not prove causation.")
    if not any(phases.get(k, {}).get("samples") for k in ("run", "load", "decode")):
        lines.append("未采到已确认运行阶段的数据，无法判断执行时的资源瓶颈。" if cn else
                     "No verified execution samples; the resource bottleneck is unknown.")
    return lines
