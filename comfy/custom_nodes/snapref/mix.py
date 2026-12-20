"""Mix: a character picture and a style picture (or several) in one generation.

Every picture is encoded in its own mode, exactly as the single-mode nodes encode it (the mode exists only on the
reference side: its embedding row and, for style, the style branch). The target then reads all of them. This
combination was never trained; it works because the target stream is the same in every mode.

What Mix does differently from the single-mode path (measured on snapref_v2s_pre1, see mix_rules.STYLE_FROM):
  * one model forward for the whole batch (mix_attention.py) instead of one per CFG branch;
  * a style picture is read from 10/28 of the depth on, where its style is read, not in the blocks before;
  * keys that are not read in a call are left out of it.

make_engine gives the function both nodes call, apply(model, clip, vae, adapter, pictures, fidelity) -> MODEL with
pictures = [(IMAGE [1, H, W, C], mode, strength)]. make_node gives the socket node, SnapRef (Mix).
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import logging
from types import SimpleNamespace

import torch

import comfy.patcher_extension
import folder_paths

CHARACTER_MODES = {"Character": "char", "Character & Style": "cs"}


def make_engine(core, rules, attention):
    """core: the SnapRef module (adapters, LoRA hooks, reference encoding, kernels); rules / attention: mix_rules,
    mix_attention."""

    @contextmanager
    def class_scope(reading: bool):
        """One row class of a split batch: the attention and its output projection run on these rows only, so a
        target branch (a 2-character adapter has one on the output projection) follows the class - every row of
        it reads the pictures, or none - instead of the row list of the whole batch."""
        saved = core._STATE["reads_ref"], core._STATE["ref_rows"]
        core._STATE.update(reads_ref=reading, ref_rows=None)
        try:
            yield
        finally:
            core._STATE.update(reads_ref=saved[0], ref_rows=saved[1])

    def install(dm) -> None:
        """A forward patch on every self-attention, on top of the single-mode one; a no-op unless a read is set."""
        for index, block in enumerate(dm.blocks):
            attn = block.self_attn
            if getattr(attn, "_snapref_mix", "missing") != "missing":
                continue
            attn._snapref_mix = None
            prev = attn.forward

            def forward(x, context=None, rope_emb=None, transformer_options={}, _attn=attn, _i=index, _prev=prev):
                state = _attn._snapref_mix
                if state is None:
                    return _prev(x, context, rope_emb=rope_emb, transformer_options=transformer_options)
                q, k, v = _attn.compute_qkv(x, context, rope_emb=rope_emb, transformer_options=transformer_options)
                return attention.read(
                    q, k, v, state.kv[_i], state.classes, _i,
                    plain=lambda a, b, c: _attn.compute_attention(a, b, c, transformer_options=transformer_options),
                    project=lambda out: _attn.output_dropout(_attn.output_proj(out)),
                    lse=core._lse_attention, masked=core._masked_attention, scope=class_scope)
            attn.forward = forward

    def set_read(dm, state) -> None:
        for block in dm.blocks:
            block.self_attn._snapref_mix = state

    def digest(latents, cond, modes) -> str:
        """Content key of the cached K/V: the pictures and their modes (strength and fidelity only change the read)."""
        h = hashlib.sha1(("mix|" + "|".join(modes)).encode())
        for t in (*latents, cond[0]):
            t = t.detach().float().cpu().contiguous()
            h.update(str(tuple(t.shape)).encode())
            h.update(t.numpy().tobytes())
        return h.hexdigest()

    def make_wrappers(ad, latents, cond, modes, weights, negative):
        key_digest = digest(latents, cond, modes)

        def encode(dm, x):
            core._make_room(dm, x.device, core._estimate_kv_bytes(dm, latents, x.dtype))
            cross, meta = cond
            ids, tw = meta.get("t5xxl_ids"), meta.get("t5xxl_weights")
            context = dm.preprocess_text_embeds(
                cross.to(x.device, x.dtype), None if ids is None else ids.unsqueeze(0).to(x.device),
                None if tw is None else tw.unsqueeze(0).unsqueeze(-1).to(x.device, x.dtype))
            firsts = [rules.first_block(mode, len(dm.blocks)) for mode in modes]
            # Suffix-min keeps prefix spans aligned when a later picture starts earlier (e.g. [style, char]),
            # while trailing style pictures (the standard [char, style] order) skip storing unread early blocks.
            record_froms = [min(firsts[i:]) for i in range(len(firsts))]
            try:
                with core._reference_context(dm):
                    records = [core._encode_reference(ad, dm, latent.to(x.device, x.dtype), context,
                                                      tuple(x.shape[-2:]), mode, record_from=rf)
                               for latent, mode, rf in zip(latents, modes, record_froms)]
            finally:
                if hasattr(ad, "release_ref_cast"):
                    ad.release_ref_cast()
            spans, start = [], 0
            for record, rf in zip(records, record_froms):
                first_kv = record[rf] if rf < len(record) and record[rf] is not None else next(b for b in record if b is not None)
                n = first_kv[0].shape[1]
                spans.append((start, start + n))
                start += n
            return core._concat_kv(records), spans

        def cached(dm, x):
            """The adapter's cross-run cache, shared with the single-mode nodes: content-keyed, parked on the CPU
            between runs (_Adapter.release), dropped when ComfyUI unloads."""
            key = (key_digest, core._model_token(dm), tuple(x.shape[-2:]), x.dtype, x.device)
            store = ad.cache
            for other in [k for k in store if k != key]:
                if other[1] != key[1]:   # a replaced model: its K/V are never read again
                    del store[other]
                else:
                    store[other] = core._move_kv(store[other], torch.device("cpu"))
            if key in store:
                store[key] = core._move_kv(store.pop(key), x.device)
            else:
                store[key] = encode(dm, x)
                while len(store) > 2:
                    del store[next(iter(store))]
            return store[key]

        def wrapper(executor, x, timesteps, context, fps=None, padding_mask=None, **kwargs):
            dm = executor.class_obj
            ad.install(dm)
            install(dm)
            options = kwargs.get("transformer_options", {})
            with core._in_use():
                kv, spans = cached(dm, x)
                flags = options.get("cond_or_uncond") or [0]
                planned = rules.row_classes(weights, flags, x.shape[0] // len(flags), negative, off=bool(options.get(core.NO_REF_KEY)))
                firsts = [rules.first_block(mode, len(dm.blocks)) for mode in modes]
                reading = sorted(row for rows, groups in planned if groups for row in rows)
                read_modes = {modes[i] for _, groups in planned for i, _ in groups}
                branches = tuple(dict.fromkeys(b for mode in modes if mode in read_modes for b in ad.branches_for(mode)))
                state = SimpleNamespace(kv=kv, classes=attention.make_classes(planned, spans, firsts, x.shape[0], x.device))
                core._set_attn_state(dm, None)
                # the target LoRA is on in every target forward; a target branch only in the rows that read its picture
                core._STATE.update(core._IDLE, adapter=ad, stream="tgt", branches=branches, reads_ref=bool(reading),
                                   ref_rows=None if len(reading) == x.shape[0] else reading)
                set_read(dm, state)
                try:
                    return executor(x, timesteps, context, fps, padding_mask, **kwargs)
                finally:
                    set_read(dm, None)
                    core._STATE.update(core._IDLE)

        return wrapper, core._make_outer(ad)

    def attach(model, wrapper, outer):
        """A clone of model that reads the pictures. One SnapRef reader per model: a SnapRef node earlier in the
        chain is replaced. The diffusion-model wrapper goes outermost, as the single-mode nodes put theirs."""
        m = model.clone()
        kinds = comfy.patcher_extension.WrappersMP
        if m.get_wrappers(kinds.DIFFUSION_MODEL, core.WRAPPER_KEY):
            logging.warning("[SnapRef Mix] the model already carries a SnapRef node; Mix replaces it")
        for kind in (kinds.DIFFUSION_MODEL, kinds.OUTER_SAMPLE):
            m.remove_wrappers_with_key(kind, core.WRAPPER_KEY)
        m.add_wrapper_with_key(kinds.DIFFUSION_MODEL, core.WRAPPER_KEY, wrapper)
        wrappers = m.wrappers[kinds.DIFFUSION_MODEL]
        m.wrappers[kinds.DIFFUSION_MODEL] = {core.WRAPPER_KEY: wrappers.pop(core.WRAPPER_KEY), **wrappers}
        m.add_wrapper_with_key(kinds.OUTER_SAMPLE, core.WRAPPER_KEY, outer)
        return m

    def apply(model, clip, vae, adapter, pictures, fidelity: float = 1.0, two_characters: bool = False):
        """pictures: [(IMAGE [1, H, W, C], mode, strength)], strength linear (1 = as trained). fidelity as on the
        simple node: below 1 the negative branch reads every picture too, weighted (1 - fidelity). two_characters:
        every character picture (cs / char) is a different character, two at most, read with the adapter's
        2-character branches; the style pictures are read as before."""
        pictures = rules.pictures(pictures)
        if not pictures:
            return model
        if two_characters:
            pictures = core.duo_pictures(pictures)
        path = folder_paths.get_full_path_or_raise("loras", adapter)
        if path not in core._adapters:
            core._adapters[path] = core._Adapter(path)
        ad = core._adapters[path]
        modes = [mode for _, mode, _ in pictures]
        for mode in dict.fromkeys(modes):
            ad.check_mode(mode, adapter)   # a style picture needs a style branch: say so before any encoding
        dm = model.get_model_object("diffusion_model")
        core._adapter_block_map(ad.block_indices, dm)
        core._require_comfyui(dm)
        latents, sizes = [], []
        for image, _, _ in pictures:
            latent, size = core._encode_image(model, vae, image, 1.0)
            latents.append(latent)
            sizes.append(size)
        cond = clip.encode_from_tokens_scheduled(clip.tokenize(""))[0]
        weights = [strength for _, _, strength in pictures]
        wrapper, outer = make_wrappers(ad, latents, cond, modes, weights, max(0.0, 1.0 - float(fidelity)))
        blocks = len(dm.blocks)
        logging.info(f"[SnapRef Mix] {adapter}: " + ", ".join(
            f"{w}x{h} {mode} {strength:g}" + (f" (from block {rules.first_block(mode, blocks)})" if mode == "style" else "")
            for (w, h), mode, strength in zip(sizes, modes, weights)) + f", fidelity {fidelity:g}"
            + (", two characters" if two_characters else ""))
        return attach(model, wrapper, outer)

    apply.install, apply.set_read, apply.class_scope = install, set_read, class_scope   # the engine's parts, for tests
    return apply


def make_node(adapter_files, apply):
    """The socket node. adapter_files: () -> the adapter file names; apply: the engine (make_engine)."""

    class SnapRefMixSockets:
        @classmethod
        def INPUT_TYPES(cls):
            strength = {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05}
            return {"required": {
                "model": ("MODEL",),
                "clip": ("CLIP",),
                "vae": ("VAE",),
                "adapter": (adapter_files(), {"tooltip": "SnapRef weights (models/loras). Style pictures need an adapter "
                                                         "with a style branch, e.g. snapref_v2s_pre"}),
                "character_mode": (list(CHARACTER_MODES), {
                    "default": "Character",
                    "tooltip": "how the character pictures are read. Character: the character only, so the style "
                               "pictures set the look (most style). Character & Style: the character with its own "
                               "look; it stays closer to the picture and takes less from the style pictures"}),
                "character_strength": ("FLOAT", {**strength, "tooltip": "how much the character pictures count, LINEAR: "
                                                                        "1 = as trained, 0 = left out, 2 = twice"}),
                "style_strength": ("FLOAT", {**strength, "tooltip": "how much the style pictures count, LINEAR: "
                                                                    "1 = as trained, 0 = left out, 2 = twice"}),
                "fidelity": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05,
                                       "tooltip": "1 = keep every detail of the pictures; lower = follow the prompt more "
                                                  "freely (e.g. to change the outfit)"}),
            }, "optional": {
                "character": ("IMAGE", {"tooltip": "a picture of the character. Write only the scene in the prompt"}),
                "character_2": ("IMAGE", {"tooltip": "another picture of the SAME character (e.g. full body); with "
                                                     "two_characters on, the second character"}),
                "style": ("IMAGE", {"tooltip": "a picture in the art style you want; its character is not taken. "
                                               "Without a character picture, write the character in the prompt"}),
                "style_2": ("IMAGE", {"tooltip": "another picture in the same art style"}),
                # last on purpose: a new input before the others would shift the saved values of older workflows
                "two_characters": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "on: character and character_2 are two DIFFERENT characters (one picture each). Needs "
                               "an adapter with a 2-character branch (SnapRef v3 or later)"}),
            }}

        RETURN_TYPES = ("MODEL",)
        FUNCTION = "apply"
        CATEGORY = "SnapRef"
        DESCRIPTION = ("The character from one picture and the art style from another, in one generation. Connect "
                       "character, style or both; an IMAGE batch counts every picture in it (eight pictures at most). "
                       "Write only the scene in the prompt.")

        def apply(self, model, clip, vae, adapter, character_mode, character_strength, style_strength, fidelity,
                  character=None, character_2=None, style=None, style_2=None, two_characters=False):
            sides = (((character, character_2), CHARACTER_MODES[character_mode], character_strength),
                     ((style, style_2), "style", style_strength))
            pictures = [(image[i:i + 1], mode, float(strength)) for images, mode, strength in sides
                        for image in images if image is not None for i in range(image.shape[0])]
            if not pictures:
                return (model,)
            if two_characters:
                return (apply(model, clip, vae, adapter, pictures, float(fidelity), two_characters=True),)
            return (apply(model, clip, vae, adapter, pictures, float(fidelity)),)

    return SnapRefMixSockets
