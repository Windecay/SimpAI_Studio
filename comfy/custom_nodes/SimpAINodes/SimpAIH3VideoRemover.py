"""SAM3-selected removal with the H3Remover two-video conditioning protocol."""

import math

import torch
import torch.nn.functional as F
from comfy_extras.nodes_minimax_h3 import FPS, MiniMaxH3ReferenceToVideo, adapt_canvas

from .h3_video_edit import edit_inputs, read_video, resize, sample_window, video_fingerprint
from .SimpAIH3UpscaleLoop import _node_result, _throw_if_interrupted


WINDOW, STRIDE = 124, 102
REMOVAL_PROMPT = (
    "Edit the original footage in <Video 1>. The translucent red regions outlined in white in "
    "<Video 2> identify the targets. Erase them in every frame, along with their cast shadows, "
    "reflections, headlight glow and light spill. Restore the occluded background with consistent "
    "motion, lighting and textures. Retain all other objects, colors, shadows, camera movement "
    "and timing. Return clean footage without outlines, red markings, flicker, blur or new objects."
)


def _marked_video(source, mask):
    # H3Remover uses a white inner contour two pixels wide.
    plane = mask.float().movedim(-1, 1)
    interior = -F.max_pool2d(-plane, 5, stride=1, padding=2)
    tint = source.new_tensor((1.0, 48 / 255, 48 / 255))
    marked = torch.where(mask, torch.lerp(source, tint, 0.35), source)
    return marked.masked_fill((plane > interior).movedim(1, -1), 1.0)


def _references(source, mask):
    height, width = source.shape[1:3]
    canvas_w, canvas_h = adapt_canvas(width, height)
    rect = (slice(None), slice(0, canvas_h), slice(0, canvas_w))
    frames = resize(source.float().div_(255), canvas_w, canvas_h)
    selected = resize(mask.float(), canvas_w, canvas_h, "nearest-exact").bool()
    if not selected.any():
        raise ValueError("The selected object is too small or too brief for the H3 sampling grid.")
    return frames, _marked_video(frames, selected), rect


def _generate(model, clip, vae, source, mask, seed, steps, sampler_name, scheduler):
    original, marked, rect = _references(source, mask)
    height, width = original.shape[1:3]
    positive, latent = _node_result(MiniMaxH3ReferenceToVideo.execute(
        clip=clip, vae=vae, prompt=REMOVAL_PROMPT, width=width, height=height, length=WINDOW,
        ref_videos={"ref_video_0": original, "ref_video_1": marked},
    ))
    del original, marked
    decoded, _ = sample_window(model, vae, positive, latent, seed, steps, sampler_name, scheduler, WINDOW)
    return decoded[rect]


class SimpAIH3VideoRemover:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {**edit_inputs(), "mask_video": ("STRING", {"default": ""})}}

    IS_CHANGED = staticmethod(video_fingerprint)
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    FUNCTION = "remove"
    CATEGORY = "SimpAI/MiniMax H3"

    def remove(self, model, clip, vae, video, mask_video, seed, steps, sampler_name, scheduler):
        source, fps, audio = read_video(video)
        mask, mask_fps, _ = read_video(mask_video, mask=True)
        if mask.shape[:3] != source.shape[:3] or not math.isclose(fps, mask_fps, abs_tol=0.001):
            raise ValueError("The SAM3 mask must match the source frame count, dimensions and frame rate.")
        count, height, width = source.shape[:3]
        # Map each original frame to its 24 fps model time. Only the final
        # window is padded; never stretch the footage to fill a model window.
        timeline = (torch.arange(count, dtype=torch.float64) * (FPS / fps)).round().long()
        output = source.float().div_(255)
        for start in range(0, int(timeline[-1]) + 1, STRIDE):
            _throw_if_interrupted()
            first, stop = torch.searchsorted(timeline, torch.tensor([start, start + WINDOW])).tolist()
            if mask[first:stop].any():
                indices = ((torch.arange(WINDOW, dtype=torch.float64) + start) * (fps / FPS))
                indices = indices.round().long().clamp_max_(count - 1)
                result = _generate(model, clip, vae, source[indices], mask[indices],
                                   seed + start, steps, sampler_name, scheduler)
                for i in range(first, stop, 8):
                    j = min(i + 8, stop)
                    relative = timeline[i:j] - start
                    generated = resize(result[relative], width, height)
                    if start:
                        fade = ((relative + 1) / (WINDOW - STRIDE + 1)).clamp_max_(1)
                        output[i:j].lerp_(generated, fade.view(-1, 1, 1, 1))
                    else:
                        output[i:j].copy_(generated)
                del result
            if stop == count:
                break
        return output, audio, fps


NODE_CLASS_MAPPINGS = {"SimpAIH3VideoRemover": SimpAIH3VideoRemover}
NODE_DISPLAY_NAME_MAPPINGS = {"SimpAIH3VideoRemover": "H3 Video Removal"}
