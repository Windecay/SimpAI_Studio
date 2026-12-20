"""SnapRef: ComfyUI node for the SnapRef reference adapter for Anima (asymmetric attention + cached reference K/V).

The reference runs once per sampling run through its own stream (sigma 0, its own LoRA, RoPE frame t = ref_t,
centred on the target) and every block's self-attention K/V are kept. Each target forward then prepends those
K/V in self-attention, with the target LoRA, inside ComfyUI's own blocks, so any sampler / scheduler works.
The target LoRA is on in every target forward. By default only the positive (cond) branch reads the reference.

strength: a log-scale bias on the attention logits of the reference keys (0 = trained weight; > 0 stronger,
< 0 weaker). weight_1..3: per-reference attention weights (log w added to that reference's keys).
Both are applied without an attention mask: the keys are split into groups (target + weight-1 references, and each
other reference), each group runs the fused attention kernel with its log-sum-exp, and the groups are merged as
softmax over all keys would (out = sum_g w_g e^lse_g o_g / sum_g w_g e^lse_g). Same result as the masked form, at
about the speed of plain attention; falls back to the masked SDPA where the fused kernels are unavailable.

ref_guidance (switch ref_guidance_on): the reference goes into both CFG branches and a post-CFG step adds
(ref_guidance - 1) * (uncond with reference - uncond without reference), then APG (as in ElectronGirl's
ComfyUI-Anima-Ref-Adapter, Apache-2.0). One extra model call per step until ref_end.

Two characters: stitch two references side by side into one image and say who is left / right in the prompt.

Several references of ONE character (e.g. an upper-body shot and a full-body shot): connect image_2 / image_3 or
pass an image batch with use_batch on. Each reference is encoded on its own and the per-block K/V are concatenated,
so the target reads all of them (tested with v1a on 96 unseen characters: closer to the character than any single
reference, never two people; reports/2026-10-31_multi-ref-same-character). multi_layout "stitch" puts them side by
side in one ~ref_megapixels reference instead (what Image Stitch does).

Node: SnapRef (MODEL, CLIP, VAE, reference IMAGE, adapter) -> MODEL for KSampler.
Weight files keep the internal tensor format anima_ref_kv/1 (key prefix anima_ref_kv.*).

Mode-gated branches (SnapRef v2s and later, train/style_branch.py): an adapter may carry extra LoRAs,
anima_ref_kv.branch.<branch>.<module>.down / up / alpha, described in the metadata as branches.<branch> =
{stream, modes, rank, alpha, targets, combine: "add"}. A branch runs only in the modes it lists, added right after
its stream's LoRA on the same module (or on its own where that stream has no LoRA). A reference-stream branch runs
while the reference is encoded; a target-stream branch only in target calls (or batch rows) that read that
reference. With no branch active every hook computes exactly what it did before, so cs / char are unchanged.

Mode style (an adapter with a style branch, e.g. snapref_v2s_pre): the reference is a picture in the wanted art
style and only that style is taken; write the character and the scene in the prompt. One mode per node here.

Two characters (an adapter with a 2-character branch, SnapRef v3 and later): with the check on, every
picture is a different character (two at most; one picture = one of the two, the prompt describes the other).
The pictures are read as before (each encoded alone, K/V joined); what changes is the mode they are read in:
cs -> "duo", the adapter's own mode for it (its embedding row and its reference and target branches, as trained),
char -> "char_duo", the char row with the same branches. Nothing else keeps the two apart: no regions, no masks.

Mix (mix.py: the SnapRef (Mix) node and the Mix mode of the simple node) gives every picture its own mode, so a
character reference and a style reference work together. That combination was never trained; it reads through its
own path (mix_attention.py) and leaves the single-mode paths in this file as they are.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
import math
import os
import sys
import uuid
import weakref
from contextlib import contextmanager

import torch
import torch.nn.functional as F
from safetensors import safe_open
from safetensors.torch import load_file

import comfy.patcher_extension
from comfy.ldm.anima.model import Anima as AnimaModel
import comfy.samplers
import comfy.utils
import folder_paths

WRAPPER_KEY = "snapref"

NO_REF_KEY = "snapref_off"   # transformer_options flag: run this call without the reference
# LoRA hooks apply only while an adapter is active. branches: the branch LoRAs of the current mode; reads_ref: this
# target call reads the reference; ref_rows: only these batch rows read it (target branches are masked to them)
_IDLE = {"adapter": None, "stream": None, "branches": (), "reads_ref": False, "ref_rows": None}
_STATE = dict(_IDLE)
_REF_ROWS_CACHE: dict = {}   # (tuple(rows), device) -> LongTensor for target branch slicing
_BUSY = 0
_PENDING_UNLOAD = False
BRANCH_PREFIX = "anima_ref_kv.branch."
BRANCH_MODES = ("style", "duo", "char_duo")   # modes that exist only through a branch; cs / char work with every adapter
# The two-characters check: the mode a character picture is read in when it is on (a style picture stays style)
DUO_OF = {"cs": "duo", "char": "char_duo"}
DUO_MODES = tuple(DUO_OF.values())
DUO_MAX = 2   # one picture per character; more than one picture of a character was never trained
# Where the check is offered: cs is what the branch was trained in; char and mix are combinations that were never
# trained and stay in this list only while the measured separation holds (reports/2026-12-11_v3-duo-node).
TWO_CHARACTER_MODES = ("cs", "char", "mix")


def duo_mode(mode: str, on: bool = True) -> str:
    """The mode of a picture with the two-characters check on (off, or a style picture: unchanged)."""
    return DUO_OF.get(mode, mode) if on else mode


def check_duo(count: int, mode: str | None = None) -> None:
    """count: the character pictures read with the two-characters check on; mode: the node's mode key (cs, char
    or mix), checked against the modes the check is offered in."""
    if mode is not None and mode not in TWO_CHARACTER_MODES:
        raise ValueError(f"SnapRef: two characters is not available in mode {mode} (it works in: "
                         f"{', '.join(TWO_CHARACTER_MODES)}). Turn it off or change the mode.")
    if count > DUO_MAX:
        raise ValueError(f"SnapRef: with two characters on, give one picture per character, {DUO_MAX} at most "
                         f"({count} given). Several pictures of the same character work only with it off.")


def duo_pictures(pictures: list) -> list:
    """Mix with the two-characters check on: [(picture, mode, strength)] with every character picture in its
    two-character mode (two at most); the style pictures stay as they are."""
    out = [(picture, duo_mode(mode), strength) for picture, mode, strength in pictures]
    check_duo(sum(mode in DUO_MODES for _, mode, _ in out), "mix")
    return out
_adapters: dict[str, "_Adapter"] = {}


@contextmanager
def _reference_context(dm):
    # Spectrum Mod Guidance steers the target batch, never the clean reference.
    attrs = ((getattr(dm, "t_embedding_norm", None), "_anima_mod_delta"), (dm, "_anima_mod_block_state"))
    saved = [(obj, name, getattr(obj, name)) for obj, name in attrs if hasattr(obj, name)]
    try:
        for obj, name, _ in saved:
            setattr(obj, name, None)
        yield
    finally:
        for obj, name, value in saved:
            setattr(obj, name, value)


@contextmanager
def _in_use():
    """Mark a SnapRef model call as active: OOM-retry soft_empty_cache and free_memory keep the in-use reference
    K/V during the call, and unload_all_models waits until the call ends."""
    global _BUSY, _PENDING_UNLOAD
    _BUSY += 1
    try:
        yield
    finally:
        _BUSY -= 1
        if _BUSY == 0 and _PENDING_UNLOAD:
            _PENDING_UNLOAD = False
            _drop_reference_caches()


def _drop_reference_caches() -> None:
    _REF_ROWS_CACHE.clear()
    for ad in _adapters.values():
        ad._cast.clear()
        ad.cache.clear()


def _has_gpu_caches() -> bool:
    for ad in _adapters.values():
        if ad._cast:
            return True
        for kv, _ in ad.cache.values():
            for item in kv:
                if item is not None:
                    if item[0].device.type != "cpu":
                        return True
                    break
    return False


def _release_request(name: str, mm, a, k) -> None:
    """Translate a ComfyUI memory-management call into cache release for SnapRef."""
    global _PENDING_UNLOAD
    if name == "soft_empty_cache":
        if not (k.get("force") or (a and a[0])):
            return
        if _BUSY:   # attention OOM retry inside a SnapRef call: the K/V in use cannot be freed anyway
            return
        _drop_reference_caches()
    elif name == "free_memory":
        if _BUSY or k.get("for_dynamic") or not _has_gpu_caches():
            return
        need = k.get("memory_required", a[0] if a else 0)
        device = k.get("device", a[1] if len(a) > 1 else None)
        if device is not None and (torch.device(device).type == "cpu" or mm.get_free_memory(device) >= need):
            return   # CPU request or enough free VRAM already: keep caches on device
        for ad in _adapters.values():
            ad.release()   # drop device LoRA copies and park K/V on CPU before ComfyUI unloads models
    else:   # unload_all_models
        if _BUSY:
            _PENDING_UNLOAD = True
        else:
            _drop_reference_caches()


def _hook_memory_release() -> None:
    """Clear or offload the reference caches together with ComfyUI's own unload / free paths."""
    import comfy.model_management as mm
    for name in ("unload_all_models", "soft_empty_cache", "free_memory"):
        orig = getattr(mm, name, None)
        if orig is None or getattr(orig, "_snapref_hooked", False):
            continue

        def wrapped(*a, _orig=orig, _name=name, **k):
            try:
                _release_request(_name, mm, a, k)
            except Exception as e:
                logging.warning("[SnapRef] memory hook (%s): %s", _name, e)
            return _orig(*a, **k)
        wrapped._snapref_hooked = True
        setattr(mm, name, wrapped)


def _holds_model(loaded, dm) -> bool:
    patcher = getattr(loaded, "model", None)
    cur = getattr(getattr(patcher, "model", None), "diffusion_model", None)
    if cur is None:
        return False
    return getattr(cur, "_orig_mod", cur) is getattr(dm, "_orig_mod", dm)


def _estimate_kv_bytes(dm, ref_latents: list, dtype: torch.dtype) -> int:
    """Approximate GPU bytes for ref_latents' per-block K/V (plus one concat buffer for multi-ref).
    Excludes encoding activations and Mix sparse early-block savings; used only as a make_room hint."""
    blocks = getattr(dm, "blocks", None)
    if not blocks or not ref_latents:
        return 0
    attn = getattr(blocks[0], "self_attn", None)
    dim = getattr(getattr(attn, "k_proj", None), "out_features", None)
    if not dim:
        return 0
    elem = torch.empty((), dtype=dtype).element_size()
    per_tok = len(blocks) * 2 * int(dim) * elem
    tokens = [max(1, (int(lat.shape[-2]) // 2) * (int(lat.shape[-1]) // 2)) for lat in ref_latents]
    total = sum(tokens)
    extra = max(tokens) if len(tokens) > 1 else 0
    return int(per_tok * (total + extra))


def _make_room(dm, device, nbytes: int) -> None:
    """Ask ComfyUI to unload other models (e.g. text encoder, VAE) when the reference K/V do not fit, keeping dm."""
    if nbytes <= 0 or torch.device(device).type == "cpu":
        return
    try:
        import comfy.model_management as mm
        if mm.get_free_memory(device) >= nbytes:
            return
        keep = [lm for lm in mm.current_loaded_models if _holds_model(lm, dm)]
        if not keep:   # do not risk unloading the active diffusion model if it could not be identified
            return
        mm.free_memory(nbytes, device, keep_loaded=keep)
    except Exception as e:
        logging.debug("[SnapRef] make_room skipped: %s", e)


_hook_memory_release()


# Anima-2.9B inserts these blocks into the 28-block base, shifting its original layers.
_INSERTED_29B = frozenset((2, 5, 8, 11, 14, 17, 21, 24, 27, 30, 33, 36))


def _adapter_block_map(indices, model) -> tuple[int, ...]:
    indices = set(indices)
    if not indices:
        raise ValueError("Adapter has no diffusion block weights")
    model_blocks = len(model.blocks)
    if max(indices) + 1 == model_blocks:
        return tuple(range(model_blocks))
    if isinstance(model, AnimaModel) and model_blocks == 40 and indices == set(range(28)):
        return tuple(i for i in range(40) if i not in _INSERTED_29B)
    raise ValueError(f"Adapter covers {max(indices) + 1} blocks but the model has {model_blocks}. "
                     "Only native layouts and the 28-to-40-block Anima-2.9B expansion are supported.")


# Anima.preprocess_text_embeds(text_embeds, text_ids, t5xxl_weights): ComfyUI 0.14.0 (76a7fa9);
# Attention.compute_qkv(x, context, rope_emb, transformer_options): ComfyUI 0.29.0 (0f42ba5)
MIN_COMFYUI = "0.29.0"


def _accepts(fn, positional: int = 0, keyword: str | None = None) -> bool:
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return True   # cannot tell: let it run
    if keyword is not None and not any(p.name == keyword or p.kind is p.VAR_KEYWORD for p in params):
        return False
    return any(p.kind is p.VAR_POSITIONAL for p in params) or \
        sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params) >= positional


def _require_comfyui(dm) -> None:
    """Fail at the node, with a clear message, on a ComfyUI older than MIN_COMFYUI. Before 0.14.0 KSampler fails
    with "preprocess_text_embeds() takes 3 positional arguments but 4 were given", before 0.29.0 with
    "compute_qkv() got an unexpected keyword argument 'transformer_options'"."""
    missing = []
    fn = getattr(dm, "preprocess_text_embeds", None)
    if callable(fn) and not _accepts(fn, positional=3):
        missing.append("Anima.preprocess_text_embeds(..., t5xxl_weights)")
    try:
        fn = dm.blocks[0].self_attn.compute_qkv
    except (AttributeError, IndexError, TypeError):
        fn = None
    if callable(fn) and not _accepts(fn, keyword="transformer_options"):
        missing.append("Attention.compute_qkv(..., transformer_options)")
    if not missing:
        return
    try:
        from comfyui_version import __version__ as found
    except ImportError:
        found = "unknown"
    raise RuntimeError(f"SnapRef needs ComfyUI {MIN_COMFYUI} or newer (this ComfyUI: {found}; missing "
                       f"{' and '.join(missing)}). Update ComfyUI and restart it.")


class _Adapter:
    def __init__(self, path: str):
        tensors = load_file(path)
        with safe_open(path, "pt") as handle:
            md = handle.metadata() or {}
            self.meta = json.loads(md.get("snapref") or md.get("anima_ref_kv") or "{}")
        if self.meta.get("format") != "anima_ref_kv/1":
            raise ValueError(f"{path} is not an anima_ref_kv/1 adapter")
        self.ref_t = int(self.meta.get("ref_t", 10))
        self.modes = list(self.meta.get("modes", ["cs"]))
        self.mode_embed = tensors.get("anima_ref_kv.mode_embed")
        self.lora: dict[str, dict[str, list]] = {}   # module name -> stream -> [down, up, scale]
        for key, value in tensors.items():
            if not key.endswith(".lora_down"):
                continue
            root = key[: -len("lora_down")]
            _, stream, name = root[:-1].split(".", 2)
            down, up = (self._dequant(tensors, root + n) for n in ("lora_down", "lora_up"))
            alpha = float(tensors[root + "alpha"])
            self.lora.setdefault(name, {})[stream] = [down, up, alpha / down.shape[0]]
        self.branches = self._read_branches(path, tensors)
        modules = set(self.lora).union(*(b["modules"] for b in self.branches.values()))
        self.block_indices = {int(n.split(".")[1]) for n in modules if n.startswith("blocks.")}
        self.hooked = weakref.WeakSet()   # diffusion models carrying our hooks (id() is reused after unload)
        self.cache: dict = {}   # reference K/V, most recently used last, at most two (a SPEED run uses two target sizes)
        self._cast: dict = {}   # (hooked module, stream or branch, device, dtype) -> (down, up), current sampling run only

    def cast(self, key, w, x):
        """down / up of one LoRA in x's device and dtype. The stored bf16 CPU matrices stay untouched, so a later
        run in another dtype does not start from an fp16-rounded copy."""
        key = (*key, x.device, x.dtype)
        hit = self._cast.get(key)
        if hit is None:
            hit = self._cast[key] = (w[0].to(x.device, x.dtype), w[1].to(x.device, x.dtype))
        return hit

    def release_ref_cast(self) -> None:
        """Drop GPU copies of reference-stream LoRAs (and ref branches) once encoding finishes: they are never
        used during target sampling, so keeping them holds hundreds of MB of VRAM across every denoising step."""
        ref_branches = {name for name, b in self.branches.items() if b["stream"] == "ref"}
        for key in list(self._cast):
            if key[1] == "ref" or (key[1] == "branch" and key[2] in ref_branches):
                del self._cast[key]

    def release(self) -> None:
        """End of a sampling run: drop the device copies of the LoRA weights and park the reference K/V on the CPU,
        so no VRAM outside ComfyUI's model management stays held during VAE decode or in workflows without SnapRef."""
        self._cast.clear()
        for key in self.cache:
            self.cache[key] = _move_kv(self.cache[key], torch.device("cpu"))

    def _read_branches(self, path, tensors) -> dict:
        """anima_ref_kv.branch.<branch>.<module>.down / up / alpha -> {branch: {"stream", "modes", "modules":
        {module: [down, up, alpha / rank]}}}, in metadata order (train/style_branch.branch_tensors / load_adapter)."""
        specs = self.meta.get("branches") or {}
        found: dict[str, dict[str, list]] = {}
        for key in tensors:
            if not (key.startswith(BRANCH_PREFIX) and key.endswith(".down")):
                continue
            root = key[: -len("down")]
            branch, name = root[len(BRANCH_PREFIX):-1].split(".", 1)
            if branch not in specs:
                raise ValueError(f"{path}: branch {branch} has weights but no metadata (branches.{branch})")
            down, up = (self._dequant(tensors, root + n) for n in ("down", "up"))
            alpha = float(tensors[root + "alpha"])
            found.setdefault(branch, {})[name] = [down, up, alpha / down.shape[0]]
        out: dict[str, dict] = {}
        for branch, spec in specs.items():
            stream, combine = spec.get("stream"), spec.get("combine", "add")
            if stream not in ("ref", "tgt") or combine != "add":
                raise ValueError(f"{path}: branch {branch} (stream {stream}, combine {combine}) is not supported "
                                 "by this node (stream ref or tgt, combine add)")
            if branch in found:
                out[branch] = {"stream": stream, "modes": list(spec.get("modes") or []), "modules": found[branch]}
        return out

    def branches_for(self, mode: str) -> tuple[str, ...]:
        """The branches that run in this mode, in metadata order (style_branch.branches_for); () for cs / char.
        char_duo runs the branches of duo."""
        mode = "duo" if mode == "char_duo" else mode
        return tuple(name for name, b in self.branches.items() if mode in b["modes"])

    @staticmethod
    def row_mode(mode: str) -> str:
        """The mode whose embedding row the reference is encoded with: its own, except char_duo (the char row)."""
        return "char" if mode == "char_duo" else mode

    def check_mode(self, mode: str, label: str) -> None:
        """cs / char: never an error (as before). style: the adapter must list the mode, carry its mode_embed row
        and a branch for it; otherwise a clear error at the node instead of a silent cs-like render."""
        if mode not in BRANCH_MODES:
            return
        if mode in DUO_MODES:
            row = self.row_mode(mode)
            if "duo" not in self.modes or row not in self.modes or self.mode_embed is None \
                    or self.mode_embed.shape[0] <= self.modes.index(row) or not self.branches_for(mode):
                raise ValueError(f"SnapRef: {label} has no 2-character branch (its modes: {', '.join(self.modes)}). "
                                 "Turn two characters off, or use an adapter that has one (SnapRef v3 or later).")
            return
        if mode not in self.modes:
            raise ValueError(f"SnapRef: {label} has no '{mode}' mode (its modes: {', '.join(self.modes)}). "
                             "Style mode needs an adapter with a style branch, e.g. snapref_v2s_pre; "
                             "use mode cs or char with this adapter.")
        if self.mode_embed is None or self.mode_embed.shape[0] <= self.modes.index(mode) or not self.branches_for(mode):
            raise ValueError(f"SnapRef: {label} lists the '{mode}' mode but has no mode_embed row or branch weights "
                             "for it (anima_ref_kv.branch.*). Style mode needs an adapter such as snapref_v2s_pre.")

    @staticmethod
    def _dequant(tensors, key):
        """bf16 matrix; FP8 files (deploy/quantize_adapter_fp8.py) carry a per-row float32 <key>_scale."""
        w = tensors[key]
        if key + "_scale" in tensors:
            w = w.float() * tensors[key + "_scale"]
        return w.to(torch.bfloat16)

    def install(self, dm) -> None:
        """Forward hooks on the targeted Linears (LoRA delta of the active stream) and the self-attention
        record / prepend patch. Both are no-ops unless this adapter is active."""
        block_map = _adapter_block_map(self.block_indices, dm)
        if dm in self.hooked:
            return
        # Resolve everything first; a failed install must not be remembered as successful.
        targets = []
        names = list(self.lora) + sorted({n for b in self.branches.values() for n in b["modules"]} - set(self.lora))
        for name in names:
            streams = self.lora.get(name, {})
            # branch LoRAs on this module, metadata order: {branch: [down, up, scale, stream]}
            branches = {b: e["modules"][name] + [e["stream"]] for b, e in self.branches.items() if name in e["modules"]}
            if name.startswith("blocks."):
                _, index, suffix = name.split(".", 2)
                name = f"blocks.{block_map[int(index)]}.{suffix}"
            module = dm.get_submodule(name)
            targets.append((module, streams, branches))
        for index, (module, streams, branches) in enumerate(targets):

            def hook(mod, args, out, _streams=streams, _branches=branches, _me=self, _index=index):
                if _STATE["adapter"] is not _me:
                    return out
                stream = _STATE["stream"]
                x = args[0]
                w = _streams.get(stream)
                if w is not None:
                    down, up = _me.cast((_index, stream), w, x)
                    out = out + F.linear(F.linear(x, down), up) * w[2]
                if not _branches or not _STATE["branches"]:
                    return out
                # style_branch._forward: each active branch of this stream right after the stream LoRA; a target
                # branch only in calls that read the reference (and only in the rows that read it)
                for name in _STATE["branches"]:
                    b = _branches.get(name)
                    if b is None or b[3] != stream or (stream != "ref" and not _STATE["reads_ref"]):
                        continue
                    rows = _STATE["ref_rows"]
                    if rows is not None and stream != "ref":
                        if not rows:
                            continue
                        if max(rows) >= x.shape[0]:   # a Python error, not a CUDA assert that ends ComfyUI
                            raise RuntimeError(f"SnapRef: a target branch was given {x.shape[0]} batch rows "
                                               f"but the rows that read the reference are {list(rows)}")
                        down, up = _me.cast((_index, "branch", name), b, x)
                        if list(rows) == list(range(x.shape[0])):
                            out = out + F.linear(F.linear(x, down), up) * b[2]
                        else:
                            rkey = (tuple(rows), x.device)
                            idx = _REF_ROWS_CACHE.get(rkey)
                            if idx is None:
                                idx = _REF_ROWS_CACHE[rkey] = torch.as_tensor(list(rows), dtype=torch.long, device=x.device)
                            delta = F.linear(F.linear(x.index_select(0, idx), down), up) * b[2]
                            out = out.index_add(0, idx, delta.to(out.dtype))
                    else:
                        down, up = _me.cast((_index, "branch", name), b, x)   # a branch may share a stream's name
                        out = out + F.linear(F.linear(x, down), up) * b[2]
                return out
            module.register_forward_hook(hook)
        for index, block in enumerate(dm.blocks):
            attn = block.self_attn
            if getattr(attn, "_ref_kv_state", "missing") != "missing":
                continue
            attn._ref_kv_state = None
            original = attn.forward

            def forward(x, context=None, rope_emb=None, transformer_options={}, _attn=attn, _i=index, _orig=original):
                state = _attn._ref_kv_state
                if state is None:
                    return _orig(x, context, rope_emb=rope_emb, transformer_options=transformer_options)
                q, k, v = _attn.compute_qkv(x, context, rope_emb=rope_emb, transformer_options=transformer_options)
                if "record" in state:
                    if _i >= state.get("record_from", 0):
                        state["record"][_i] = (k, v)
                elif state.get("rows") is not None:   # mixed batch: reference only for the rows in state["rows"]
                    out = _rows_attention(q, k, v, state["cache"][_i], state["sizes"], state["biases"], state["rows"],
                                          state.get("row_biases"), sel=state.get("rows_t"),
                                          row_biases_t=state.get("row_biases_t"))
                    if out is not None:
                        return _attn.output_dropout(_attn.output_proj(out))
                    out = _weighted_attention(q, k, v, state["cache"][_i], state["sizes"], state["biases"])   # no fused kernel
                    return _attn.output_dropout(_attn.output_proj(out))
                elif any(b != 0.0 for b in state.get("biases", ())):
                    out = _weighted_attention(q, k, v, state["cache"][_i], state["sizes"], state["biases"])
                    return _attn.output_dropout(_attn.output_proj(out))
                else:
                    k_r, v_r = state["cache"][_i]
                    k = torch.cat([k_r.expand(k.shape[0], *k_r.shape[1:]).to(k.dtype), k], dim=1)
                    v = torch.cat([v_r.expand(v.shape[0], *v_r.shape[1:]).to(v.dtype), v], dim=1)
                return _attn.compute_attention(q, k, v, transformer_options=transformer_options)
            attn.forward = forward
        self.hooked.add(dm)


def _set_attn_state(dm, state) -> None:
    for block in dm.blocks:
        block.self_attn._ref_kv_state = state


def _lse_attention(q, k, v):
    """Fused attention with its log-sum-exp. q, k, v [B, H, S, D] -> out [B, H, S, D] (float32), lse [B, H, S, 1]."""
    if not (q.is_cuda and q.dtype in (torch.float16, torch.bfloat16)):
        raise RuntimeError("no fused kernel")
    try:
        out, lse = torch.ops.aten._scaled_dot_product_flash_attention(q, k, v, 0.0, False, False)[:2]
    except (RuntimeError, AttributeError):
        out, lse = torch.ops.aten._scaled_dot_product_efficient_attention(q, k, v, None, True, 0.0, False)[:2]
    return out.float(), lse.float()[..., :q.shape[2], None]


def _lse_shared(q, kr, vr, lse_fn=None):
    """Run lse_fn(q, kr, vr) for q [n, H, S, D] against one shared reference K/V [1, H, R, D].
    Folds the n batch rows into the query length [1, H, n*S, D] so kr/vr are never expanded or copied per row."""
    if lse_fn is None:
        lse_fn = _lse_attention
    n, H, S, D = q.shape
    if n == 1:
        return lse_fn(q, kr, vr)
    o, l = lse_fn(q.transpose(0, 1).reshape(1, H, n * S, D), kr, vr)
    return o.reshape(H, n, S, D).transpose(0, 1), l.reshape(H, n, S, 1).transpose(0, 1)


def _weighted_attention(q, k_t, v_t, kv_ref, sizes, biases):
    """softmax over [K_ref_1 + b_1; ...; K_ref_n + b_n; K_t] without materialising a mask: the target keys plus the
    references with b = 0 form one group, every other reference its own group; each group goes through the fused
    kernel, then the groups are merged by their log-sum-exp. q, k_t, v_t [B, S, H, D]; kv_ref the concatenated
    reference (k, v) [1, sum(sizes), H, D]. Returns [B, S, H * D]."""
    k_r, v_r = kv_ref
    B, S, H, D = q.shape
    starts = [sum(sizes[:i]) for i in range(len(sizes))]
    zero = [i for i, b in enumerate(biases) if b == 0.0]
    if zero:
        k0 = torch.cat([k_r[:, starts[i]:starts[i] + sizes[i]].expand(B, -1, -1, -1).to(q.dtype) for i in zero] + [k_t], dim=1)
        v0 = torch.cat([v_r[:, starts[i]:starts[i] + sizes[i]].expand(B, -1, -1, -1).to(q.dtype) for i in zero] + [v_t], dim=1)
    else:
        k0, v0 = k_t, v_t
    qh = q.transpose(1, 2)
    try:
        parts = [(0.0, *_lse_attention(qh, k0.transpose(1, 2), v0.transpose(1, 2)))]
        for i, b in enumerate(biases):
            if b != 0.0:
                kr_i = k_r[:, starts[i]:starts[i] + sizes[i]].to(q.dtype).transpose(1, 2)
                vr_i = v_r[:, starts[i]:starts[i] + sizes[i]].to(q.dtype).transpose(1, 2)
                parts.append((b, *_lse_shared(qh, kr_i, vr_i)))
    except RuntimeError:   # CPU / fp32 / no fused kernel: one masked SDPA over all keys
        return _masked_attention(q, k_t, v_t, kv_ref, sizes, biases)
    m = torch.stack([lse + b for b, _, lse in parts]).amax(dim=0)
    num, den = 0.0, 0.0
    for b, out, lse in parts:
        w = torch.exp(lse + b - m)
        num = num + w * out
        den = den + w
    out = (num / den).to(q.dtype)
    return out.transpose(1, 2).reshape(B, S, H * D)


def _rows_attention(q, k_t, v_t, kv_ref, sizes, biases, rows, row_biases=None, sel=None, row_biases_t=None):
    """One call for a batch where only some rows read the reference (cond reads it, uncond does not): plain
    attention over the target keys for every row, plus the reference groups merged by log-sum-exp into the rows
    that read them. Rows without the reference get exactly the plain attention. row_biases: optional extra log bias
    per selected row, added to every reference group of that row (Fidelity: uncond rows at log(1 - f))."""
    B, S, H, D = q.shape
    qh, kt, vt = q.transpose(1, 2), k_t.transpose(1, 2), v_t.transpose(1, 2)
    try:
        out_t, lse_t = _lse_attention(qh, kt, vt)
    except RuntimeError:
        return _masked_attention(q, k_t, v_t, kv_ref, sizes, biases, rows, row_biases)
    if sel is None or sel.device != q.device:
        sel = torch.as_tensor(rows, dtype=torch.long, device=q.device)
    k_r, v_r = kv_ref
    starts = [sum(sizes[:i]) for i in range(len(sizes))]
    all_rows = len(rows) == B and list(rows) == list(range(B))
    qs = qh if all_rows else qh.index_select(0, sel)
    parts = [(0.0, out_t if all_rows else out_t.index_select(0, sel), lse_t if all_rows else lse_t.index_select(0, sel))]
    for i, b in enumerate(biases):
        kr = k_r[:, starts[i]:starts[i] + sizes[i]].to(q.dtype).transpose(1, 2)
        vr = v_r[:, starts[i]:starts[i] + sizes[i]].to(q.dtype).transpose(1, 2)
        parts.append((b, *_lse_shared(qs, kr, vr)))
    if row_biases is not None:
        extra = row_biases_t if (row_biases_t is not None and row_biases_t.device == q.device) else \
            torch.as_tensor(row_biases, device=q.device, dtype=torch.float32).view(-1, 1, 1, 1)
        parts = [parts[0]] + [(b + extra, o, lse) for b, o, lse in parts[1:]]   # target group stays at 0
    m = torch.stack([(lse + b).expand_as(parts[0][2]) for b, _, lse in parts]).amax(dim=0)
    num, den = 0.0, 0.0
    for b, o, lse in parts:
        w = torch.exp(lse + b - m)
        num, den = num + w * o, den + w
    if all_rows:
        out = num / den
    else:
        out = out_t.clone()
        out.index_copy_(0, sel, num / den)
    return out.to(q.dtype).transpose(1, 2).reshape(B, S, H * D)


def _masked_attention(q, k_t, v_t, kv_ref, sizes, biases, rows=None, row_biases=None):
    """Reference implementation (and fallback) of _weighted_attention: SDPA with an additive key mask.

    rows: only these batch rows read the reference; row_biases: extra log bias per row in rows.
    Off CUDA the mask holds no -inf: MPS returns NaN (a black image) for -inf in an additive mask, although no
    query row is ever fully masked here. So off CUDA the keys are not padded, and rows that do not read the
    reference run as a separate plain call over the target keys. On CUDA nothing changes: keys are padded to a
    multiple of 16 (aligned mask rows for the memory-efficient kernel) and masked with -inf."""
    B, S, H, D = q.shape
    if rows is not None and not q.is_cuda:
        rows = list(rows)
        others = [r for r in range(B) if r not in rows]
        if others:
            out = q.new_empty(B, S, H * D)
            if rows:
                sel = torch.as_tensor(rows, device=q.device)
                out[sel] = _masked_attention(q[sel], k_t[sel], v_t[sel], kv_ref, sizes, biases,
                                             list(range(len(rows))), row_biases)
            o = torch.as_tensor(others, device=q.device)
            plain = F.scaled_dot_product_attention(q[o].transpose(1, 2), k_t[o].transpose(1, 2), v_t[o].transpose(1, 2))
            out[o] = plain.transpose(1, 2).reshape(len(others), S, H * D)
            return out
    k_r, v_r = kv_ref
    k = torch.cat([k_r.expand(B, *k_r.shape[1:]).to(q.dtype), k_t], dim=1).transpose(1, 2)
    v = torch.cat([v_r.expand(B, *v_r.shape[1:]).to(q.dtype), v_t], dim=1).transpose(1, 2)
    n = k.shape[2]
    pad = (-n) % 16 if q.is_cuda else 0
    if pad:
        k, v = F.pad(k, (0, 0, 0, pad)), F.pad(v, (0, 0, 0, pad))
    mask = torch.zeros(B if rows is not None else 1, 1, 1, n + pad, device=q.device, dtype=q.dtype)
    start = 0
    for size, bias in zip(sizes, biases):
        mask[..., start:start + size] = bias
        start += size
    if rows is not None:
        selected = torch.zeros(B, device=q.device, dtype=torch.bool)
        selected[rows] = True
        mask[~selected, ..., :start] = float("-inf")
        if row_biases is not None:
            mask[rows, ..., :start] += torch.as_tensor(row_biases, device=q.device, dtype=q.dtype).view(-1, 1, 1, 1)
    if pad:
        mask[..., n:] = float("-inf")
    out = F.scaled_dot_product_attention(q.transpose(1, 2), k, v, attn_mask=mask.expand(B, H, S, n + pad))
    return out.transpose(1, 2).reshape(B, S, H * D)


def _rope(pe, t, h, w):
    """VideoRopePosition3DEmb for explicit per-token positions (train/anima_env.rope_from_positions)."""
    def rot(pos, freqs):
        angle = torch.outer(pos.float(), freqs)
        return torch.stack([angle.cos(), -angle.sin(), angle.sin(), angle.cos()], dim=-1)
    dev = t.device
    emb = torch.cat([rot(t, 1.0 / ((10000.0 * pe.t_ntk_factor) ** pe.dim_temporal_range.to(dev))),
                     rot(h, 1.0 / ((10000.0 * pe.h_ntk_factor) ** pe.dim_spatial_range.to(dev))),
                     rot(w, 1.0 / ((10000.0 * pe.w_ntk_factor) ** pe.dim_spatial_range.to(dev)))], dim=-2)
    return emb.reshape(*emb.shape[:-1], 2, 2).float()


@torch.no_grad()
def _encode_reference(adapter: _Adapter, dm, ref, context, target_hw, mode: str, record_from: int = 0):
    """train/asym.encode_reference: per-block (k, v) of the reference stream."""
    x_emb, _, _ = dm.prepare_embedded_sequence(ref, fps=None, padding_mask=None)
    _, _, hp, wp, _ = x_emb.shape
    h0 = round((target_hw[0] // 2) / 2 - hp / 2)
    w0 = round((target_hw[1] // 2) / 2 - wp / 2)
    hh, ww = torch.meshgrid(torch.arange(hp, device=ref.device) + h0, torch.arange(wp, device=ref.device) + w0, indexing="ij")
    rope = _rope(dm.pos_embedder, torch.full_like(hh, adapter.ref_t).flatten(), hh.flatten(), ww.flatten())
    t_emb, adaln = dm.t_embedder[1](dm.t_embedder[0](torch.zeros(ref.shape[0], 1, device=ref.device)).to(x_emb.dtype))
    t_emb = dm.t_embedding_norm(t_emb)
    row = adapter.row_mode(mode)
    if adapter.mode_embed is not None and row in adapter.modes:
        t_emb = t_emb + adapter.mode_embed[adapter.modes.index(row)].to(t_emb)[None, None, :]
    record = [None] * len(dm.blocks)
    _set_attn_state(dm, {"record": record, "record_from": record_from})
    _STATE.update(_IDLE, adapter=adapter, stream="ref", branches=adapter.branches_for(mode))   # () for cs / char
    try:
        # as MiniTrainDIT.forward: fp32 residual stream under fp16 compute (fp16 overflows -> NaN K/V -> black image)
        x = x_emb.float() if x_emb.dtype == torch.float16 else x_emb
        for block in dm.blocks:
            x = block(x, t_emb, context, rope_emb_L_1_1_D=rope.unsqueeze(1).unsqueeze(0), adaln_lora_B_T_3D=adaln,
                      extra_per_block_pos_emb=None, transformer_options={})
    finally:
        _set_attn_state(dm, None)
        _STATE.update(_IDLE)
    return record


def _concat_kv(records: list[list]) -> list:
    if len(records) == 1:
        return records[0]
    out = []
    for i in range(len(records[0])):
        active = [r[i] for r in records if r[i] is not None]
        if not active:
            out.append(None)
        elif len(active) == 1:
            out.append(active[0])
        else:
            out.append((torch.cat([a[0] for a in active], dim=1), torch.cat([a[1] for a in active], dim=1)))
        for r in records:   # free each block's parts once joined: peak is one block over the K/V, not twice the K/V
            r[i] = None
    return out


def _move_kv(entry, device):
    kv, sizes = entry
    first = next((item for item in kv if item is not None), None)
    if first is None or first[0].device == device:
        return entry
    nb = torch.device(device).type == "cuda"
    return [None if item is None else (item[0].to(device, non_blocking=nb), item[1].to(device, non_blocking=nb))
            for item in kv], sizes


def _model_token(dm) -> str:
    """Cache key for this model object (id() is reused after unload)."""
    token = getattr(dm, "_snapref_token", None)
    if token is None:
        token = uuid.uuid4().hex
        dm._snapref_token = token
    return token


def _ref_digest(ref_latents: list, ref_cond, mode: str) -> str:
    """Content key of a reference set: same pictures + caption + mode -> same K/V."""
    h = hashlib.sha1(mode.encode())
    for lat in ref_latents:
        t = lat.detach().float().cpu().contiguous()
        h.update(str(tuple(t.shape)).encode()); h.update(t.numpy().tobytes())
    cross = ref_cond[0].detach().float().cpu().contiguous()
    h.update(str(tuple(cross.shape)).encode()); h.update(cross.numpy().tobytes())
    return h.hexdigest()


def _make_wrapper(adapter: _Adapter, ref_latents: list, ref_cond, mode: str, in_uncond: bool, bias: float = 0.0,
                  weights: list | None = None, uncond_bias: float | None = None):
    """uncond_bias (Fidelity < 1): the negative branch also reads the reference with this extra log
    bias, in one call for the whole batch (fused kernels on CUDA fp16/bf16, the masked SDPA elsewhere)."""
    weights = list(weights or [1.0] * len(ref_latents))
    digest = _ref_digest(ref_latents, ref_cond, mode)
    branches = adapter.branches_for(mode)   # () for cs / char: no branch ever runs
    biases = [bias + math.log(w) for w in weights]   # weight-0 references were dropped before encoding
    def wrapper(executor, x, timesteps, context, fps=None, padding_mask=None, **kwargs):
        dm = executor.class_obj
        adapter.install(dm)
        options = kwargs.get("transformer_options", {})
        with _in_use():
            key = (digest, _model_token(dm), tuple(x.shape[-2:]), x.dtype, x.device)
            store = adapter.cache   # ~0.9 GB of K/V per 1 MP reference (bf16); only the set in use stays on the GPU
            for other in [k for k in store if k != key]:
                if other[1] != key[1]:   # a replaced model: its K/V are never read again
                    del store[other]
                else:
                    store[other] = _move_kv(store[other], torch.device("cpu"))
            if key in store:
                store[key] = _move_kv(store.pop(key), x.device)
            else:
                _make_room(dm, x.device, _estimate_kv_bytes(dm, ref_latents, x.dtype))
                cross, meta = ref_cond
                ids, tw = meta.get("t5xxl_ids"), meta.get("t5xxl_weights")
                ctx = dm.preprocess_text_embeds(cross.to(x.device, x.dtype),
                                                None if ids is None else ids.unsqueeze(0).to(x.device),
                                                None if tw is None else tw.unsqueeze(0).unsqueeze(-1).to(x.device, x.dtype))
                try:
                    with _reference_context(dm):
                        records = [_encode_reference(adapter, dm, lat.to(x.device, x.dtype), ctx, tuple(x.shape[-2:]), mode)
                                   for lat in ref_latents]
                finally:
                    if hasattr(adapter, "release_ref_cast"):
                        adapter.release_ref_cast()
                sizes = [r[0][0].shape[1] for r in records]
                store[key] = (_concat_kv(records), sizes)
                while len(store) > 2:
                    del store[next(iter(store))]
            cache, sizes = store[key]
            flags = options.get("cond_or_uncond") or [0]
            if options.get(NO_REF_KEY):   # the extra reference-free call of ref_guidance
                use = [False] * len(flags)
            else:
                use = [f == 0 or in_uncond for f in flags]   # 0 = positive, 1 = negative

            def run(xs, ts, cs, with_ref, kw, pm=padding_mask):
                # the "tgt" LoRA is on in every target forward, with or without the reference (as in training); the
                # mode's target branches only in a call that reads the reference
                _set_attn_state(dm, {"cache": cache, "sizes": sizes, "biases": biases} if with_ref else None)
                _STATE.update(_IDLE, adapter=adapter, stream="tgt", branches=branches if with_ref else (), reads_ref=with_ref)
                try:
                    return executor(xs, ts, cs, fps, pm, **kw)
                finally:
                    _set_attn_state(dm, None)
                    _STATE.update(_IDLE)
            n = x.shape[0] // len(flags)
            if uncond_bias is not None and not options.get(NO_REF_KEY) and any(f == 1 for f in flags):
                # Fidelity: every row reads the reference, the uncond rows weaker (one call). On every device: without
                # the fused kernels (MPS, CPU, fp32) _rows_attention falls back to the masked SDPA with the row biases.
                rows = list(range(x.shape[0]))
                row_biases = [uncond_bias if flags[r // n] == 1 else 0.0 for r in rows]
                rows_t = torch.as_tensor(rows, dtype=torch.long, device=x.device)
                row_biases_t = torch.as_tensor(row_biases, device=x.device, dtype=torch.float32).view(-1, 1, 1, 1)
                _set_attn_state(dm, {"cache": cache, "sizes": sizes, "biases": biases, "rows": rows,
                                     "row_biases": row_biases, "rows_t": rows_t, "row_biases_t": row_biases_t})
                _STATE.update(_IDLE, adapter=adapter, stream="tgt", branches=branches, reads_ref=True)   # every row reads it
                try:
                    return executor(x, timesteps, context, fps, padding_mask, **kwargs)
                finally:
                    _set_attn_state(dm, None)
                    _STATE.update(_IDLE)
            if all(use) or not any(use):
                return run(x, timesteps, context, use[0], kwargs)
            if getattr(getattr(dm, "t_embedding_norm", None), "_anima_mod_delta", None) is not None \
                    or getattr(dm, "_anima_mod_block_state", None) is not None:
                # Mod Guidance's ambient hooks own this full CFG batch; mask reference rows instead of splitting it.
                rows = [r for r in range(x.shape[0]) if use[r // n]]
                rows_t = torch.as_tensor(rows, dtype=torch.long, device=x.device)
                if rows and list(rows) != list(range(x.shape[0])):
                    _REF_ROWS_CACHE[(tuple(rows), x.device)] = rows_t
                _set_attn_state(dm, {"cache": cache, "sizes": sizes, "biases": biases, "rows": rows, "rows_t": rows_t})
                _STATE.update(_IDLE, adapter=adapter, stream="tgt", branches=branches, reads_ref=True, ref_rows=rows)
                try:
                    return executor(x, timesteps, context, fps, padding_mask, **kwargs)
                finally:
                    _set_attn_state(dm, None)
                    _STATE.update(_IDLE)
            # mixed cond/uncond batch (ComfyUI batches cond and uncond when their text lengths match, and Anima pads
            # every prompt to 512 tokens): run the two parts separately, each with its own share of the per-batch
            # extras (extra conds such as ppm NegPip's mask, cond_or_uncond / uuids / sigmas)
            outs = []
            for i, u in enumerate(use):
                sl = slice(i * n, (i + 1) * n)
                outs.append(run(x[sl], timesteps[sl], context[sl], u, _chunk_kwargs(kwargs, sl, x.shape[0], i, len(flags)),
                                _chunk_tensor(padding_mask, sl, x.shape[0])))
            return torch.cat(outs, dim=0)
    return wrapper


def _chunk_tensor(value, sl, batch):
    return value[sl] if torch.is_tensor(value) and value.ndim and value.shape[0] == batch else value


def _chunk_kwargs(kwargs: dict, sl: slice, batch: int, chunk: int, chunks: int) -> dict:
    """The diffusion-model kwargs of one cond/uncond chunk of a split call. Extra conds arrive with the full
    batch (e.g. ppm NegPip's c_ppm_negpip_mask, [B, 512, 1]); passing them unsliced makes the inner wrappers
    see two rows for a one-row call (KSampler error with older ppm, NegPip silently skipped with newer)."""
    out = {}
    for key, value in kwargs.items():
        if key == "transformer_options" and isinstance(value, dict):
            value = dict(value)
            for name in ("cond_or_uncond", "uuids"):
                seq = value.get(name)
                if isinstance(seq, (list, tuple)) and len(seq) == chunks:
                    value[name] = [seq[chunk]]
            if "sigmas" in value:
                value["sigmas"] = _chunk_tensor(value["sigmas"], sl, batch)
        elif isinstance(value, (list, tuple)) and value and all(torch.is_tensor(v) for v in value):
            value = type(value)(_chunk_tensor(v, sl, batch) for v in value)
        else:
            value = _chunk_tensor(value, sl, batch)
        out[key] = value
    return out


def _make_outer(adapter: _Adapter):
    """The reference cache lives across runs (content-keyed), so a second image with the same reference skips the
    reference encoding; between runs it waits on the CPU (_Adapter.release)."""
    def wrapper(executor, *args, **kwargs):
        try:
            return executor(*args, **kwargs)
        finally:
            _REF_ROWS_CACHE.clear()
            adapter.release()
    return wrapper


_FP64_ARITH: dict[str, bool] = {}   # device.type -> can this backend compute in float64


def _fp64_env_override():
    """SNAPREF_FP64=0 forces the float32 correction, =1 forces float64, unset probes the backend."""
    raw = os.environ.get("SNAPREF_FP64", "").strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    if raw in ("1", "true", "on", "yes"):
        return True
    return None


def _fp64_arith_ok(device) -> bool:
    """True only if the backend can actually compute in float64, not merely hold a float64 dtype.

    Intel XPU's PyTorch build accepts the cast and shape ops but has no float64 arithmetic:
    `f64 * 2.0 + 1.0` raises "Required aspect fp64 is not supported on the device" and
    `f64.sum()` raises "Kernel is incompatible with all devices in devs". A dtype cast alone
    is therefore not evidence of support, and the probe has to run both an elementwise op and
    a reduction. Backends are probed once each, on an 8-element tensor, and the answer is cached
    by device type; a backend that does support float64 keeps it.
    """
    override = _fp64_env_override()
    if override is not None:
        return override
    key = getattr(device, "type", None) or str(device)
    hit = _FP64_ARITH.get(key)
    if hit is not None:
        return hit
    try:
        probe = torch.ones(8, device=device, dtype=torch.float64)
        float((probe * 2.0 + 1.0).sum().item())
        ok = True
    except (RuntimeError, NotImplementedError, TypeError):
        ok = False
    _FP64_ARITH[key] = ok
    return ok


def _correction_dtype(t):
    """float64 where the backend can run it, float32 everywhere else.

    Downstream of _fp64_arith_ok: the correction only leaves float64 when a real arithmetic
    probe on that device has failed, so a backend we have never seen keeps float64 unless it
    cannot run it. float32 is safe here because APG only projects the update onto the
    per-sample direction of the conditional x0 prediction, with no cross-sample accumulation.
    """
    return torch.float64 if _fp64_arith_ok(t.device) else torch.float32


def _correct(guided, pos, correction, rescale_phi=0.5):
    """APG (drop the update's component parallel to the cond prediction) or CFG rescale, in x0 space
    (as ElectronGirl/ComfyUI-Anima-Ref-Adapter, Apache-2.0)."""
    dims = tuple(range(1, pos.ndim))
    if correction == "apg":
        cdt = _correction_dtype(pos)
        update = (guided - pos).to(cdt)
        unit = F.normalize(pos.to(cdt).flatten(1), dim=1).view_as(pos)
        return pos + (update - (update * unit).sum(dim=dims, keepdim=True) * unit).to(pos.dtype)
    if correction == "rescale":
        ratio = pos.std(dim=dims, keepdim=True) / guided.std(dim=dims, keepdim=True)
        return rescale_phi * guided * ratio + (1 - rescale_phi) * guided
    return guided


def _make_ref_guidance(ref_guidance: float, correction: str, ref_end: float):
    """Post-CFG: guided = base + rg * (uncond_ref - base) + cfg * (cond_ref - uncond_ref), base = uncond without
    the reference (one extra model call per step, until ref_end). KSampler's CFG already gives
    uncond_ref + cfg * (cond_ref - uncond_ref), so add (rg - 1) * (uncond_ref - base)."""
    warned = []

    def post_cfg(args):
        guided, pos = args["denoised"], args["cond_denoised"]
        ms = args["model"].model_sampling
        if ref_end >= 1.0 or float(args["sigma"].flatten()[0]) >= ms.percent_to_sigma(ref_end) - 1e-5:
            cond, ref = (args["uncond"], args["uncond_denoised"]) if args["uncond"] is not None else (args["cond"], pos)
            options = args["model_options"].copy()
            options["transformer_options"] = {**options.get("transformer_options", {}), NO_REF_KEY: True}
            if "model_function_wrapper" in options and not warned:
                # kept on purpose: Layer Replay also lives there, and the extra call needs it; Spectrum counts calls
                logging.warning("[SnapRef] ref_guidance_on with a model_function_wrapper (Spectrum, Layer Replay ...): "
                                "Spectrum-type forecasting breaks on the extra call; turn ref_guidance_on off with Spectrum")
                warned.append(True)
            (base,) = comfy.samplers.calc_cond_batch(args["model"], [cond], args["input"], args["sigma"], options)
            guided = guided + (ref_guidance - 1.0) * (ref - base)
        return _correct(guided, pos, correction)
    return post_cfg


def _reference_images(inputs: list, use_batch: bool, weights: list) -> tuple[list, list]:
    """IMAGE tensors [B, H, W, C] -> single images [1, H, W, C] (first of each batch unless use_batch) and the
    weight of each (a batch shares its input's weight). Images with weight 0 are dropped (no encoding cost)."""
    out, ws = [], []
    for img, w in zip(inputs, weights):
        if img is None or w <= 0:
            continue
        for i in range(img.shape[0] if use_batch else 1):
            out.append(img[i:i + 1])
            ws.append(float(w))
    if not out:
        raise ValueError("SnapRef: every reference has weight 0")
    return out, ws


def _stitch(refs: list) -> torch.Tensor:
    """Side by side at the first image's height on white (core Image Stitch, direction right, match size)."""
    h = refs[0].shape[1]
    parts = []
    for px in refs:
        c = px[..., :3].movedim(-1, 1)
        w = max(1, round(c.shape[-1] * h / c.shape[-2]))
        parts.append(comfy.utils.common_upscale(c, w, h, "lanczos", "disabled").movedim(1, -1))
    return torch.cat(parts, dim=2)


def _encode_image(model, vae, image, megapixels: float):
    """One reference image [1, H, W, C] -> model-space latent [1, 16, 1, h, w], shrunk (never enlarged) to
    megapixels with the aspect kept, sides multiples of 16."""
    pixels = image[:1].movedim(-1, 1)
    h, w = pixels.shape[-2:]
    s = min(1.0, (megapixels * 1024 * 1024 / (w * h)) ** 0.5)
    width, height = max(16, int(w * s) // 16 * 16), max(16, int(h * s) // 16 * 16)
    pixels = comfy.utils.common_upscale(pixels, width, height, "lanczos", "disabled").movedim(1, -1)
    latent = vae.encode(pixels[..., :3])
    if latent.ndim == 4:
        latent = latent.unsqueeze(2)
    return model.get_model_object("process_latent_in")(latent), (width, height)


def _adapter_files():
    names = folder_paths.get_filename_list("loras")
    return [n for n in names if "snapref" in n.lower() or "anima_ref_kv" in n] or names


TWO_CHARACTERS_TIP = ("on: every picture is a DIFFERENT character, two at most (off: every picture is the same "
                      "character). With one picture, the prompt describes the other character. Needs an adapter "
                      "with a 2-character branch (SnapRef v3 or later); does nothing in Style")


class SnapRef:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "model": ("MODEL",),
            "clip": ("CLIP", {"tooltip": "encodes ref_caption for the reference stream"}),
            "vae": ("VAE",),
            "image": ("IMAGE", {"tooltip": "the reference (first image of the batch)"}),
            "adapter": (_adapter_files(),),
            "mode": (["cs", "char", "style"], {"tooltip": "cs = character and style from the reference; "
                                                          "char = character only (put artist tags in the prompt); "
                                                          "style = only the art style of the picture (write the "
                                                          "character and the scene in the prompt; needs an adapter "
                                                          "with a style branch, e.g. snapref_v2s_pre)"}),
            "ref_in_uncond": ("BOOLEAN", {"default": False, "tooltip": "off (trained default): only the positive "
                                          "branch reads the reference, so CFG pushes toward it. on: weaker, closer to the prompt"}),
            "ref_megapixels": ("FLOAT", {"default": 1.0, "min": 0.25, "max": 2.0, "step": 0.05,
                                         "tooltip": "the reference is shrunk (never enlarged) to this area, aspect kept; trained at <= 1.0"}),
        }, "optional": {
            "strength": ("FLOAT", {"default": 0.0, "min": -3.0, "max": 3.0, "step": 0.1, "display_name": "strength (log)",
                                   "tooltip": "attention to every reference, LOG scale: 0 = as trained; +0.7 = about 2x, "
                                              "+1 = about 2.7x, -0.7 = about 0.5x. Not the scale of Strength on the simple "
                                              "SnapRef node, which is linear (1 = as trained): simple 2 = +0.7 here, "
                                              "simple 0.5 = -0.7"}),
            "ref_caption": ("STRING", {"multiline": True, "default": "",
                                       "tooltip": "optional appearance tags of the reference (gender, solo, hair, eyes, outfit); "
                                                  "no name or artist. Empty works."}),
            "ref_guidance_on": ("BOOLEAN", {"default": False, "tooltip": "separate reference guidance (one extra model call "
                                            "per step until ref_end). Puts the reference in both CFG branches and pushes "
                                            "from 'no reference' toward it by ref_guidance; ignores ref_in_uncond"}),
            "ref_guidance": ("FLOAT", {"default": 4.5, "min": 0.0, "max": 15.0, "step": 0.1,
                                       "tooltip": "reference strength, separate from cfg. Equal to cfg = the same strength as "
                                                  "with ref_guidance off (plus APG); above cfg = closer to the reference, "
                                                  "below = closer to the prompt; 1 = no push"}),
            "correction": (["apg", "rescale", "none"], {"tooltip": "keeps colors in check when ref_guidance is on"}),
            "ref_end": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.01,
                                  "tooltip": "last step with the extra call, as a fraction of the denoising; ~0.6 is faster"}),
            "image_2": ("IMAGE", {"tooltip": "another reference of the SAME character (e.g. full body when image is an "
                                             "upper-body shot). With two_characters on: the second character"}),
            "image_3": ("IMAGE", {"tooltip": "a third reference of the same character"}),
            "use_batch": ("BOOLEAN", {"default": False, "tooltip": "use every image of each IMAGE batch as a reference of "
                                      "the same character (off: only the first image of each input)"}),
            "multi_layout": (["separate", "stitch"], {"tooltip": "several references: separate = each at ref_megapixels, "
                             "encoded on its own (sharper, slower with more references); stitch = side by side in one "
                             "ref_megapixels image (as Image Stitch, same speed as one reference)"}),
            "weight_1": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05,
                                   "tooltip": "how much image (the first reference) counts, LINEAR: 1 = as trained, "
                                              "2 = twice, 0 = ignored (the scale of Strength on the simple SnapRef node). "
                                              "Multiplies with strength (log). Ignored with multi_layout stitch"}),
            "weight_2": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05,
                                   "tooltip": "how much image_2 counts (e.g. 0.4: mostly the first image, a little of this "
                                              "one); 0 = ignored"}),
            "weight_3": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 2.0, "step": 0.05, "tooltip": "how much image_3 counts"}),
            "fidelity": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0, "step": 0.05,
                                   "tooltip": "1 = keep every detail of the picture; lower = follow the prompt more freely. "
                                              "Ignored when ref_in_uncond or ref_guidance_on is on"}),
            # last on purpose: a new input before the others would shift the saved values of older workflows
            "two_characters": ("BOOLEAN", {"default": False, "tooltip": TWO_CHARACTERS_TIP}),
        }}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = "SnapRef"

    def apply(self, model, clip, vae, image, adapter, mode, ref_in_uncond, ref_megapixels, strength=0.0, ref_caption="",
              ref_guidance_on=False, ref_guidance=4.5, correction="apg", ref_end=1.0, image_2=None, image_3=None,
              use_batch=False, multi_layout="separate", weight_1=1.0, weight_2=1.0, weight_3=1.0, fidelity=1.0,
              two_characters=False):
        path = folder_paths.get_full_path_or_raise("loras", adapter)
        if path not in _adapters:
            _adapters[path] = _Adapter(path)
        ad = _adapters[path]
        asked = mode
        mode = duo_mode(mode, two_characters)   # style reads no character: the check does nothing there
        if mode in DUO_MODES:
            check_duo(0, asked)
        if mode in DUO_MODES and multi_layout == "stitch":
            raise ValueError("SnapRef: two_characters reads one picture per character; set multi_layout to separate")
        ad.check_mode(mode, adapter)   # style / two characters need their branch: say so before any encoding
        dm = model.get_model_object("diffusion_model")
        _adapter_block_map(ad.block_indices, dm)
        _require_comfyui(dm)
        refs, weights = _reference_images([image, image_2, image_3], use_batch, [weight_1, weight_2, weight_3])
        if mode in DUO_MODES:
            check_duo(len(refs))
        if len(refs) > 1 and multi_layout == "stitch":
            refs, weights = [_stitch(refs)], [1.0]
        latents, sizes = [], []
        for px in refs:
            lat, size = _encode_image(model, vae, px, ref_megapixels)
            latents.append(lat)
            sizes.append(size)
        width, height = sizes[0]
        cond = clip.encode_from_tokens_scheduled(clip.tokenize(ref_caption.strip()))[0]
        uncond_bias = None if fidelity >= 1.0 or ref_in_uncond or ref_guidance_on else math.log(max(1.0 - float(fidelity), 1e-6))
        m = model.clone()
        m.add_wrapper_with_key(comfy.patcher_extension.WrappersMP.DIFFUSION_MODEL, WRAPPER_KEY,
                               _make_wrapper(ad, latents, cond, mode, ref_in_uncond or ref_guidance_on, strength, weights, uncond_bias))
        # outermost: a wrapper that runs the blocks itself without calling executor (Anzhc Mod Guidance) would skip ours
        dm_wrappers = m.wrappers[comfy.patcher_extension.WrappersMP.DIFFUSION_MODEL]
        m.wrappers[comfy.patcher_extension.WrappersMP.DIFFUSION_MODEL] = {WRAPPER_KEY: dm_wrappers.pop(WRAPPER_KEY), **dm_wrappers}
        m.add_wrapper_with_key(comfy.patcher_extension.WrappersMP.OUTER_SAMPLE, WRAPPER_KEY, _make_outer(ad))
        if ref_guidance_on:
            m.set_model_sampler_post_cfg_function(_make_ref_guidance(ref_guidance, correction, ref_end))
        logging.info(f"[SnapRef] {adapter} step {ad.meta.get('step')}, "
                     f"reference {', '.join(f'{a}x{b} w{w:g}' for (a, b), w in zip(sizes, weights))}, mode {mode}"
                     f"{' (branches ' + ', '.join(ad.branches_for(mode)) + ')' if ad.branches_for(mode) else ''}, "
                     f"strength {strength}, fidelity {fidelity}, ref_guidance {ref_guidance if ref_guidance_on else 'off'}")
        return (m,)


try:   # package import inside ComfyUI; plain file import in tests
    from . import simple as _simple   # noqa: E402
    from . import adapter_info as _adapter_info   # noqa: E402
    from . import mix as _mix, mix_attention as _mix_attention, mix_rules as _mix_rules   # noqa: E402
except ImportError:
    import importlib.util as _ilu
    import os as _os

    def _load_sibling(name):
        spec = _ilu.spec_from_file_location(f"snapref_{name}", _os.path.join(_os.path.dirname(__file__), f"{name}.py"))
        module = _ilu.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    _simple, _adapter_info = _load_sibling("simple"), _load_sibling("adapter_info")
    _mix, _mix_attention, _mix_rules = _load_sibling("mix"), _load_sibling("mix_attention"), _load_sibling("mix_rules")

import types as _types   # noqa: E402

# Mix (mix.py): every picture in its own mode, read through one model forward. One engine for the socket node and
# for the Mix mode of the simple node; the single-mode paths above stay exactly as they are.
_mix_apply = _mix.make_engine(sys.modules[__name__], _mix_rules, _mix_attention)
SnapRefMixSockets = _mix.make_node(_adapter_files, _mix_apply)

# the simple node reaches the core through a namespace (works both as a package module and as a loose file)
SnapRefSimple = _simple.make_simple_node(_types.SimpleNamespace(
    _adapters=_adapters, _Adapter=_Adapter, _encode_image=_encode_image, _make_wrapper=_make_wrapper, _make_outer=_make_outer,
    _adapter_block_map=_adapter_block_map, _require_comfyui=_require_comfyui, WRAPPER_KEY=WRAPPER_KEY,
    mix_apply=_mix_apply, mix_rules=_mix_rules, duo_mode=duo_mode, check_duo=check_duo, DUO_MODES=DUO_MODES,
    TWO_CHARACTERS_TIP=TWO_CHARACTERS_TIP))


def _register_routes() -> None:
    """GET /snapref/adapters: {"adapters": {file: {"modes", "style", "duo"} or {"error"}}, "two_characters":
    [mode keys the two-characters check is offered in]} for the simple node's Style button and its check.
    Read-only (safetensors header metadata of the SnapRef files in models/loras); skipped outside ComfyUI."""
    try:
        from server import PromptServer
        from aiohttp import web
    except ImportError:
        return
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return

    @instance.routes.get("/snapref/adapters")
    async def snapref_adapters(request):
        return web.json_response({"adapters": _adapter_info.describe(
            _simple.snapref_files(), lambda name: folder_paths.get_full_path("loras", name)),
            "two_characters": list(TWO_CHARACTER_MODES)})


def _loaded_elsewhere() -> str | None:
    """Folder of another SnapRef node package already loaded in this process (e.g. custom_nodes/snapref copied
    from comfyui_nodes/ next to a clone of the whole repository), or None."""
    here = os.path.dirname(os.path.realpath(__file__))
    for mod in list(sys.modules.values()):
        try:   # plain __dict__ read: never triggers a lazily loaded module
            attrs = object.__getattribute__(mod, "__dict__")
        except (AttributeError, TypeError):
            continue
        mapping = attrs.get("NODE_CLASS_MAPPINGS")
        if attrs.get("WRAPPER_KEY") != WRAPPER_KEY or not isinstance(mapping, dict) \
                or not ("SnapRef" in mapping or "SnapRefSimple" in mapping) or not attrs.get("__file__"):
            continue
        there = os.path.dirname(os.path.realpath(attrs["__file__"]))
        if there != here:
            return there
    return None


_ELSEWHERE = _loaded_elsewhere()
if _ELSEWHERE is not None:
    # register nothing (no second set of node classes, no second copy of the web extension)
    logging.warning(f"[SnapRef] already loaded from {_ELSEWHERE}; skipping the copy in "
                    f"{os.path.dirname(os.path.realpath(__file__))}. Keep only one SnapRef in custom_nodes.")
    WEB_DIRECTORY = None
    NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS = {}, {}
else:
    WEB_DIRECTORY = "./web"
    _register_routes()   # once per process: a second copy registering the same route would stop the server
    # "SnapRef" keeps its class name so saved workflows still load; it is shown as SnapRef (Advanced)
    NODE_CLASS_MAPPINGS = {"SnapRefSimple": SnapRefSimple, "SnapRef": SnapRef, "SnapRefMixSockets": SnapRefMixSockets}
    NODE_DISPLAY_NAME_MAPPINGS = {"SnapRefSimple": "SnapRef", "SnapRef": "SnapRef (Advanced)",
                                  "SnapRefMixSockets": "SnapRef (Mix)"}
