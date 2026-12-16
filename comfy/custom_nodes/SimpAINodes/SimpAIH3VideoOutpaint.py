"""Native H3 spatial outpaint, adapted from TwoAbove/ComfyUI-H3VideoOutpaint.

MIT License
Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import math

import torch
import torch.nn.functional as F

import node_helpers
from comfy.nested_tensor import NestedTensor
from comfy.ldm.minimax.model import FRAME_PER_TOKEN
from comfy_extras.nodes_minimax_h3 import FPS, _empty_av_latent, temporal_shape

from .h3_video_edit import edit_inputs, read_video, resize, sample_window, video_fingerprint
from .SimpAIH3UpscaleLoop import _fit_frames, _throw_if_interrupted


def _geometry(width, height, percentages):
    if not any(percentages) or not all(0 <= p <= 200 for p in percentages):
        raise ValueError("Choose at least one video edge to expand (1-200%).")
    # The output keeps the original raster. Only the internal canvas is
    # quantized, so a disabled edge stays at zero even on non-grid sources.
    bands = tuple(max(2, 2 * round(size * p / 200)) if p else 0
                  for size, p in zip((height, height, width, width), percentages))
    top, bottom, left, right = bands
    scale = min(1.0, math.sqrt(1_000_000 / ((width + left + right) * (height + top + bottom))))
    grid = lambda n: max(32, round(n * scale / 32) * 32) if n else 0
    model_bands = tuple(map(grid, bands))
    w, h = grid(width), grid(height)
    if min(w, h) < 96:
        raise ValueError("The H3 source rectangle must be at least 96 pixels on each axis.")
    return bands, model_bands, w, h


def _windows(count, width, height):
    total = temporal_shape(count)[0]
    size = min(total, max(n for n in (56, 73, 90, 107) if n * width * height <= 90_000_000))
    # H3 resets its 1,4,4,4,4 VAE phase every 17 frames.
    last = total - size
    for start in [*range(0, last, 34), last]:
        yield start, size


def _observed_tokens(count, latent_t):
    frames = 0
    for i in range(latent_t):
        frames += FRAME_PER_TOKEN[i % len(FRAME_PER_TOKEN)]
        if frames > count:
            return i
    return latent_t


def _condition(clip, vae, prompt, frames, observed, bands, audio_latent, carry):
    top, bottom, left, right = bands
    length, h, w = frames.shape[:3]
    positive = clip.encode_from_tokens_scheduled(clip.tokenize(prompt, images=[frames[:1]]))
    latent, _ = _empty_av_latent(w + left + right, h + top + bottom, length)
    video, audio = latent["samples"].unbind()
    source = vae.encode(frames)
    if tuple(source.shape) != (1, 24, video.shape[2], h // 16, w // 16):
        raise ValueError("H3 video VAE returned an incompatible source latent.")
    y, x = top // 16, left // 16
    video[..., y:y + h // 16, x:x + w // 16].copy_(source)
    # Leave one latent row facing each new band unpinned, then restrict
    # the positioned guide to whole 2x2 patches inside the pinned area.
    y0, y1 = y + bool(top), y + h // 16 - bool(bottom)
    x0, x1 = x + bool(left), x + w // 16 - bool(right)
    observed_t = _observed_tokens(observed, video.shape[2])
    mask = torch.ones_like(video[:, :1])
    mask[:, :, :observed_t, y0:y1, x0:x1] = 0
    ky, kx = y0 + y0 % 2, x0 + x0 % 2
    guide = video[:, :, :observed_t, ky:y1 - y1 % 2, kx:x1 - x1 % 2].clone()
    guides = [{"resolved_frame_index": 0, "latent": guide, "latent_y": ky, "latent_x": kx}]
    audio_mask = torch.ones_like(audio[:, :1])
    if audio_latent is not None:
        n = min(audio_latent.shape[-1], audio.shape[-1])
        audio[..., :n].copy_(audio_latent[..., :n])
        audio_mask[..., :n] = 0
        guides[0]["audio_latent"] = audio[..., :n].clone()
    if carry is not None:
        previous_video, previous_audio = carry
        video[:, :, :previous_video.shape[2]].copy_(previous_video)
        mask[:, :, :previous_video.shape[2]] = 0
        audio[..., :previous_audio.shape[-1]].copy_(previous_audio)
        audio_mask[..., :previous_audio.shape[-1]] = 0
        guides.append({"resolved_frame_index": 0, "latent": previous_video, "audio_latent": previous_audio})
    latent["noise_mask"] = NestedTensor((mask, audio_mask))
    return node_helpers.conditioning_set_values(positive, {"minimax_keyframes": guides}), latent


def _audio_window(audio, audio_vae, start, count, fps):
    if audio is None:
        return None
    rate = audio["sample_rate"]
    waveform = audio["waveform"][:1, :2, round(start * rate / fps):round((start + count) * rate / fps)]
    if not waveform.shape[-1]:
        return None
    # One original frame per model frame; only the conditioning audio is
    # retimed. The original waveform goes directly to the output encoder.
    n = round(count * audio_vae.audio_sample_rate / FPS)
    samples = F.interpolate(waveform.expand(-1, 2, -1), size=n, mode="linear", align_corners=False)
    return audio_vae.encode(samples.movedim(1, -1))


def _composite(frames, source, bands):
    top, bottom, left, right = bands
    h, w = source.shape[1:3]
    weight = source.new_ones((h, w, 1))
    for axis, before, after in ((1, top, bottom), (2, left, right)):
        f, s = frames.movedim(axis, 1), source.movedim(axis, 1)
        fade = weight.movedim(axis - 1, 0)
        for reverse, band in enumerate((before, after)):
            if not band:
                continue
            edge = f.shape[1] - band if reverse else band
            rows = min(4, band)
            a = f[:, edge:edge + rows] if reverse else f[:, edge - rows:edge]
            b = s[:, -rows:] if reverse else s[:, :rows]
            offset = a.mean((1, 2), keepdim=True) - b.mean((1, 2), keepdim=True)
            span = min(16, s.shape[1] // 2)
            ramp = torch.cat((torch.arange(1, band + 1) / band, torch.ones(span)))
            alpha = torch.linspace(0, 1, span)
            alpha = alpha.square() * (3 - 2 * alpha)
            if reverse:
                f[:, edge - span:].sub_(offset * ramp.flip(0).view(1, -1, 1, 1))
                fade[-span:].mul_(alpha.flip(0).view(-1, 1, 1))
            else:
                f[:, :edge + span].sub_(offset * ramp.view(1, -1, 1, 1))
                fade[:span].mul_(alpha.view(-1, 1, 1))
    frames[:, top:top + h, left:left + w].lerp_(source, weight)
    # The source rectangle is protected exactly. Generated bands may use a
    # short seam blend, but no source pixel is allowed to drift.
    frames[:, top:top + h, left:left + w].copy_(source)
    return frames.clamp_(0, 1)


class SimpAIH3VideoOutpaint:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            **edit_inputs(), "prompt": ("STRING", {"default": "", "multiline": True}),
            **{f"expand_{edge}": ("INT", {"default": default, "min": 0, "max": 200})
               for edge, default in (("up", 20), ("down", 20), ("left", 0), ("right", 0))},
        }, "optional": {"audio_vae": ("VAE",)}}

    IS_CHANGED = staticmethod(video_fingerprint)
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    FUNCTION = "outpaint"
    CATEGORY = "SimpAI/MiniMax H3"

    def outpaint(self, model, clip, vae, video, prompt, seed, steps, sampler_name, scheduler,
                 expand_up, expand_down, expand_left, expand_right, audio_vae=None):
        pixels, fps, audio = read_video(video)
        count, height, width = pixels.shape[:3]
        bands, grid, w, h = _geometry(width, height, (expand_up, expand_down, expand_left, expand_right))
        top, bottom, left, right = bands
        out_w, out_h = width + left + right, height + top + bottom
        canvas_w, canvas_h = w + sum(grid[2:]), h + sum(grid[:2])
        windows = list(_windows(count, canvas_w, canvas_h))
        output = torch.empty((count, out_h, out_w, 3), dtype=torch.float32)
        committed, carry = 0, None
        for index, (start, length) in enumerate(windows):
            _throw_if_interrupted()
            stop = min(count, start + length)
            frames = _fit_frames(resize(pixels[start:stop].float().div_(255), w, h), length)
            encoded_audio = _audio_window(audio, audio_vae, start, stop - start, fps) if audio_vae is not None else None
            cond, latent = _condition(clip, vae, prompt, frames, stop - start, grid, encoded_audio, carry)
            del frames, carry
            decoded, sampled = sample_window(model, vae, cond, latent, seed + start, steps,
                                             sampler_name, scheduler, length)
            if index + 1 < len(windows):
                # Re-encode newly generated pixels before anchoring the next
                # window; keep the clean, pinned source tokens unchanged.
                delta = windows[index + 1][0] - start
                video_z, audio_z = sampled["samples"].unbind()
                mask = latent["noise_mask"].unbind()[0]
                clean = torch.where(mask > 0, vae.encode(decoded).to(video_z), video_z)
                carry = (clean[:, :, delta // 17 * 5:].clone(),
                         audio_z[..., round(delta * 40 / FPS):].clone())
                del clean, video_z, audio_z
            del sampled, cond, latent
            for i in range(committed, stop, 8):
                j = min(i + 8, stop)
                raw = decoded[i - start:j - start]
                # Align the generated bands to the exact, even output sizes.
                target = output[i:j]
                oy = sy = 0
                for oh, sh in zip((top, height, bottom), (grid[0], h, grid[1])):
                    ox = sx = 0
                    for ow, sw in zip((left, width, right), (grid[2], w, grid[3])):
                        if oh and ow:
                            target[:, oy:oy + oh, ox:ox + ow] = resize(raw[:, sy:sy + sh, sx:sx + sw], ow, oh)
                        ox, sx = ox + ow, sx + sw
                    oy, sy = oy + oh, sy + sh
                _composite(target, pixels[i:j].float().div_(255), bands)
            committed = stop
            del decoded
        return output, audio, fps


NODE_CLASS_MAPPINGS = {"SimpAIH3VideoOutpaint": SimpAIH3VideoOutpaint}
NODE_DISPLAY_NAME_MAPPINGS = {"SimpAIH3VideoOutpaint": "H3 Video Outpaint"}
