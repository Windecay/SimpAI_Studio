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

import torch
import torch.nn.functional as F

import node_helpers
from comfy.nested_tensor import NestedTensor
from comfy.ldm.minimax.model import FRAME_PER_TOKEN
from comfy_extras.nodes_minimax_h3 import FPS, _empty_av_latent
from simpai_h3_outpaint_plan import _geometry, _windows

from .h3_video_edit import edit_inputs, read_video, resize, sample_window, video_fingerprint
from .SimpAIH3UpscaleLoop import _fit_frames, _throw_if_interrupted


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


def _source_weight(width, height, bands, model_w, model_h):
    top, bottom, left, right = bands
    weight = torch.ones((height, width, 1), dtype=torch.float32)
    # _condition leaves one 16px latent strip free. Blend through that
    # strip and into the pinned context, measured at the output resolution.
    for axis, size, internal, before, after in (
        (0, height, model_h, top, bottom), (1, width, model_w, left, right),
    ):
        if not (before or after):
            continue
        span = min(size // 3, round(48 * size / internal))
        t = torch.linspace(0, 1, span, dtype=weight.dtype)
        ramp = (t.square() * (3 - 2 * t)).view(-1, 1, 1)
        fade = weight.movedim(axis, 0)
        if before:
            fade[:span].mul_(ramp)
        if after:
            fade[-span:].mul_(ramp.flip(0))
    return weight


def _composite(frames, source, bands, weight):
    top, _, left, _ = bands
    h, w = source.shape[1:3]
    frames[:, top:top + h, left:left + w].lerp_(source, weight)
    return frames.clamp_(0, 1)


class SimpAIH3VideoOutpaint:
    @classmethod
    def INPUT_TYPES(cls):
        inputs = edit_inputs()
        inputs["steps"][1]["default"] = 12
        inputs["sampler_name"] = (inputs["sampler_name"][0], {"default": "er_sde"})
        inputs["scheduler"] = (inputs["scheduler"][0], {"default": "simple"})
        return {"required": {
            **inputs, "prompt": ("STRING", {"default": "", "multiline": True}),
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
        weight = _source_weight(width, height, bands, w, h)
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
                _composite(target, pixels[i:j].float().div_(255), bands, weight)
            committed = stop
            del decoded
        return output, audio, fps


NODE_CLASS_MAPPINGS = {"SimpAIH3VideoOutpaint": SimpAIH3VideoOutpaint}
NODE_DISPLAY_NAME_MAPPINGS = {"SimpAIH3VideoOutpaint": "H3 Video Outpaint"}
