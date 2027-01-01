"""Experimental EntroPack middle-block approximation inspired by LiteCa.

Each mHC branch maps streams S to R @ S + B. Freeze the composed R and
the aggregate B for one evaluation. Only the two edge layers stay live.
"""
from contextlib import contextmanager

import torch


def copy_gb(tokens: int) -> float:
    """GiB on the card for the copy of the state (24,576 numbers per token) and the small matrices."""
    return tokens * (24576 * 2 + 64) / 2**30


def fits(tokens: int, needed_gb: float, free_gb: float) -> bool:
    """Whether a step that needs ``needed_gb`` has room for the copy as well."""
    return needed_gb + copy_gb(tokens) <= free_gb


class StreamCache:
    def __init__(self, steps):
        self.steps = steps
        self.clear()

    def clear(self):
        self.anchor = -1
        self.mix = self.offset = None
        self.replay = self.capture = False

    def scheduled(self, step):
        return 4 <= step < self.steps - 3 and step % 2 == 0

    def begin(self, step):
        self.replay = self.scheduled(step) and self.anchor == step - 1
        if not self.replay:
            self.clear()
            self.capture = self.scheduled(step + 1)

    @contextmanager
    def track(self, layer):
        # Wrap instance methods only for the duration of a full layer.
        def observe(pre):
            def measured(*args, **kwargs):
                result = pre(*args, **kwargs)
                matrix = result[1].float()
                self.mix = matrix if self.mix is None else torch.bmm(matrix, self.mix)
                return result
            return measured

        modules = (layer.mhc_attn, layer.mhc_mlp)
        originals = [vars(m).get("pre") for m in modules]
        try:
            for m in modules:
                m.pre = observe(m.pre)
            yield
        finally:
            for m, original in zip(modules, originals):
                if original is None:
                    del m.pre
                else:
                    m.pre = original

    def start(self, x):
        # HyperConnection.post may overwrite its input in place.
        self.offset = x.clone()

    def transform(self, x, output=None):
        n = self.mix.size(-1)
        for i in range(0, len(x), 256):
            rows = slice(i, i + 256)
            mixed = torch.bmm(self.mix[rows], x[rows].unflatten(-1, (n, -1)).float()).flatten(1)
            if output is None:
                x[rows].copy_(mixed.add_(self.offset[rows]))
            else:
                self.offset[rows].copy_(mixed.neg_().add_(output[rows]))

    def finish(self, step, output):
        self.transform(self.offset, output)
        self.anchor = step


def check_settings(entropack: bool, native_sampler: bool, steps: int, clips: int, grow: bool, lora: bool, sampler: str) -> None:
    """Say what to change when the cache cannot run. ``sampler`` is what is chosen now."""
    wrong = [text for bad, text in (
        (not entropack, "choose an EntroPack model in Load Model"),
        (not native_sampler, "set sampler_name to unipc2_bh2_logsnr, unipc2_bh2_shifted or euler, scheduler to magi2_shifted, video_shift to 7 "
                             f"and audio_shift to 3, with nothing connected to sampler and sigmas (now: {sampler})"),
        (steps < 8, f"set steps to 8 or more (now: {steps})"),
        (clips != 1, "make one clip at a time, with one prompt and batch_size 1"),
        (grow, "set grow to Off"),
        (lora, "remove or bypass the LoRA"),
    ) if bad]
    if wrong:
        raise ValueError(f"mHC Cache cannot run with these settings. Please {'; '.join(wrong)}.")
