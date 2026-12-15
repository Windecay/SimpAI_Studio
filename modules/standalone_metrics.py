"""Per-turn, numeric-only inference telemetry. Tool and approval waits are outside each interval."""
import time


_COUNTS = ("calls", "context", "prompt", "output", "sum_output", "cached", "drafted", "accepted")
_MEASURES = ("wait_ms", "load_ms", "first_ms", "elapsed_ms", "sum_ms", "decode_tps", "prefill_tps", "average_tps")


def clean(data):
    if not isinstance(data, dict):
        return {}
    result = {}
    for key in (*_COUNTS, *_MEASURES):
        value = data.get(key)
        if type(value) not in (int, float) or not 0 <= value <= 1_000_000_000:
            continue
        if key not in _COUNTS or type(value) is int:
            result[key] = round(value, 2)
    return result


class TurnMetrics:
    def __init__(self, context, notify, emit=None, clock=time.monotonic):
        self.context, self.notify, self.emit, self.clock = context, notify, emit, clock
        self.calls = self.total = self.output = 0

    def begin(self):
        self.calls += 1
        self.values = {"calls": self.calls, "context": self.context}
        self.latest, self.completed, self.finish_reason = {}, False, None
        self.queued = self.clock()
        self.last_sent = None
        self.native = {}
        self.progress = {}

    def admitted(self):
        self.admission = self.clock()
        self.values["wait_ms"] = (self.admission-self.queued)*1000

    def generating(self, local):
        self.start = self.clock()
        if local:
            self.values["load_ms"] = (self.start-self.admission)*1000
        self._publish(self.start, False)

    def observe(self, event):
        now = self.clock()
        if not isinstance(event, dict):
            return
        choices = event.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        if choice.get("finish_reason"):
            self.finish_reason = choice["finish_reason"]
        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
        first = "first_ms" not in self.values and any(delta.get(k) for k in (
            "content", "reasoning_content", "reasoning", "tool_calls"))
        if first:
            self.values["first_ms"] = (now-self.start)*1000
        usage = event.get("usage")
        if isinstance(usage, dict):
            self.values.update(clean(dict(prompt=usage.get("prompt_tokens"), output=usage.get("completion_tokens"))))
            details = usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                self.values.update(clean(dict(cached=details.get("cached_tokens"))))
        timings = event.get("timings")
        if isinstance(timings, dict):
            self.native.update(clean(dict(decode_tps=timings.get("predicted_per_second"),
                                          prefill_tps=timings.get("prompt_per_second"),
                                          cached=timings.get("cache_n"), drafted=timings.get("draft_n"),
                                          accepted=timings.get("draft_n_accepted"))))
        progress = event.get("_progress")
        if isinstance(progress, dict):
            self.progress.update(clean(dict(prompt=progress.get("prompt_tokens"), output=progress.get("completion_tokens"))))
        if first or progress or now-self.last_sent >= .75:
            self._publish(now, False)

    def finish(self):
        now = self.clock()
        self.total += (now-self.start)*1000
        self.values.update(self.native)
        self.values["sum_ms"] = self.total
        count = self.values.get("output")
        if count is None:
            self.output = None
        elif self.output is not None:
            self.output += count
            self.values["sum_output"] = self.output
        if count is not None and count <= 1:
            self.values.pop("decode_tps", None)
        if count and count > 1 and now > self.start and "first_ms" in self.values:
            self.values["average_tps"] = count / (now-self.start)
        self._publish(now, True)

    def _publish(self, now, done):
        self.last_sent = now
        data = clean(dict(self.values, elapsed_ms=(now-self.start)*1000))
        if not done:
            data = {**self.progress, **data}
        # Keep live engine measurements out of the launcher's completed benchmark samples.
        self.latest = data if done else {**data, **self.native}
        self.completed = done
        self.notify(metrics=data, measured=done)
        if self.emit:
            self.emit({"metrics": data, "measured": done})
