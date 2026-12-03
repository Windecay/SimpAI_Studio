"""Anima Role Ref KV inference on native ComfyUI Anima components.

Shared engine for both nodes in this package:

  * ``Anima Role Ref KV`` (``nodes.py``) drives it with its own Euler loop via ``sample()``;
  * ``Anima Role Ref KV Apply`` (``apply.py``) lets the sampler drive it via ``velocity()``.

``validate()`` is device free, so a node can reject a wrong adapter before any sampling
starts; ``load()``/``to()`` keep only the weight copy the running dtype needs and build
the other one on first use (some pipelines run an fp32 residual stream on bf16 weights).
"""
import functools
import re

import torch
import torch.nn.functional as F

TARGETS = ("self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj",
           "self_attn.output_proj", "mlp.layer1", "mlp.layer2")

# v3.1 adapters were trained with the reference streams reading the empty prompt instead of the user's prompt.
# They carry that text context ("" through the Anima text encoder and LLM adapter, (1, L, 1024)) under this key;
# its presence switches both reference streams to it. v3.0 and older adapters do not have it.
EMPTY_CONTEXT = "anima_role_ref_kv.empty_context"


def empty_context(weights):
    """The stored empty-prompt context of a v3.1 adapter, or None (reference streams read the prompt)."""
    ctx = weights.get(EMPTY_CONTEXT)
    if ctx is None:
        return None
    if ctx.ndim != 3 or ctx.shape[0] != 1 or not torch.isfinite(ctx).all():
        raise ValueError(f"Malformed {EMPTY_CONTEXT} in the adapter: shape {tuple(ctx.shape)}")
    return ctx

# Gazingstars123/Anima-2.9B expand_manifest.json: the original layers are
# interleaved with twelve new layers, not followed by twelve appended layers.
INSERTED_29B = frozenset((2, 5, 8, 11, 14, 17, 21, 24, 27, 30, 33, 36))
BASE_TO_29B = tuple(i for i in range(40) if i not in INSERTED_29B)
_COMFY_BLOCK = re.compile(r"^diffusion_model\.blocks\.(\d+)\.")


def validate_model(net):
    if not hasattr(net, "llm_adapter") or len(getattr(net, "blocks", ())) not in (28, 40):
        raise ValueError("Expected Anima 2B (28 blocks) or Anima 2.9B (40 blocks)")


def inference_dtype(net):
    """Quantized storage dtype is not the dtype used for model activations."""
    dtype = getattr(net, "dtype", None)
    if dtype not in (torch.bfloat16, torch.float32):
        dtype = next(net.parameters()).dtype
    if dtype not in (torch.bfloat16, torch.float32):
        raise ValueError("Anima Role Ref KV needs BF16 or FP32 computation; "
                         "choose BF16/default in the model loader")
    return dtype


def adapt_block_layout(weights, block_count):
    """Return (weights, adapted blocks), without mutating the caller's state.

    The released 28-layer adapters are remapped in memory for 2.9B. Newly
    inserted layers keep their base projections, but still compute/read reference
    K/V. An already-remapped adapter is accepted unchanged (validation is called
    both before sampling and when the engine is built). Never repeat neighboring
    LoRAs or interpolate independently factorized low-rank matrices.
    """
    if block_count not in (28, 40):
        raise ValueError(f"Unsupported Anima depth: {block_count}; expected 28 or 40 blocks")
    blocks = {int(m.group(1)) for key in weights if (m := _COMFY_BLOCK.match(key))}
    if block_count == 28:
        if blocks - set(range(28)):
            raise ValueError("A 2.9B adapter cannot be used with an Anima 2B model")
        return weights, range(28)
    if blocks == set(range(28)):
        mapped = {}
        for key, value in weights.items():
            match = _COMFY_BLOCK.match(key)
            if match:
                key = f"diffusion_model.blocks.{BASE_TO_29B[int(match.group(1))]}." + key[match.end():]
            mapped[key] = value
        return mapped, BASE_TO_29B
    if blocks == set(BASE_TO_29B):
        return weights, BASE_TO_29B
    if blocks == set(range(40)):
        return weights, range(40)
    raise ValueError("Incomplete or unknown 2.9B adapter layout: expected all 28 source "
                     "layers, all 28 remapped layers, or a native 40-layer adapter")

# Released adapters ship in Diffusers/PEFT naming
# (transformer.transformer_blocks.N.attn1.to_q.lora_A.weight, no alpha).
# from_diffusers() maps them onto the ComfyUI module names this engine patches.
_DIFFUSERS_MODULES = {
    "attn1.to_q": "self_attn.q_proj",
    "attn1.to_k": "self_attn.k_proj",
    "attn1.to_v": "self_attn.v_proj",
    "attn1.to_out.0": "self_attn.output_proj",
    "ff.net.0.proj": "mlp.layer1",
    "ff.net.2": "mlp.layer2",
}
_DIFFUSERS_KEY = re.compile(
    r"^(?:transformer\.)?transformer_blocks\.(\d+)\.(.+)\.(lora_A|lora_B)\.weight$")


@functools.lru_cache(maxsize=None)
def _bf16_native(device):
    """CUDA GPUs before Ampere (GTX 10xx, RTX 20xx) have no native BF16 matmul: BF16 attention there is emulated
    and slow, so it runs in FP32 instead."""
    return torch.device(device).type != "cuda" or torch.cuda.get_device_capability(device)[0] >= 8


def attention(q, k, v, transformer_options=None):
    """Use the model's ComfyUI attention backend for (B, H, L, D) inputs and return (B, Lq, H*D)."""
    dtype = q.dtype
    if dtype == torch.bfloat16 and not _bf16_native(q.device):
        q, k, v = q.float(), k.float(), v.float()
    try:
        from comfy.ldm.modules.attention import optimized_attention
    except ImportError:  # outside ComfyUI (selftest)
        out = F.scaled_dot_product_attention(q, k, v).transpose(1, 2).flatten(2)
    else:
        out = optimized_attention(q, k, v, heads=q.shape[1], skip_reshape=True,
                                  transformer_options=transformer_options)
    return out.to(dtype)


def load_adapter(path, *, pose=False):
    import comfy.utils

    if pose:
        from safetensors import safe_open

        with safe_open(str(path), framework="pt") as adapter:
            if (adapter.metadata() or {}).get("pose_reference") != "true":
                raise ValueError("Pose reference requires the v3.0 or v3.1 adapter.")
    state = comfy.utils.load_torch_file(path, safe_load=True)
    if any(k.startswith(("transformer.", "transformer_blocks.")) for k in state):
        state = from_diffusers(state)
    return state


def from_diffusers(state):
    """Diffusers/PEFT adapter keys -> ComfyUI ``diffusion_model.blocks.*`` keys.

    Modules this node does not patch (e.g. ``attn2`` cross attention) are dropped.
    These releases store no ``alpha``; NativeEngine then falls back to
    ``alpha == rank``, i.e. a scale of 1.0, which matches this engine's math.
    """
    out = {}
    if EMPTY_CONTEXT in state:
        out[EMPTY_CONTEXT] = state[EMPTY_CONTEXT]
    for k, v in state.items():
        m = _DIFFUSERS_KEY.match(k)
        if m is None:
            continue
        module = _DIFFUSERS_MODULES.get(m.group(2))
        if module is None:
            continue
        side = "lora_down.weight" if m.group(3) == "lora_A" else "lora_up.weight"
        out[f"diffusion_model.blocks.{int(m.group(1))}.{module}.{side}"] = v
    return out


class NativeEngine:
    def __init__(self, net, weights, strength=1., device=None):
        self.net, self.strength = net, strength
        self.dtype = inference_dtype(net)
        self._raw = self.validate(net, weights)
        self.device = None
        self.weights = {}
        self._lora_bf16 = {}
        self.load(next(net.parameters()).device if device is None else device)

    @staticmethod
    def validate(net, weights):
        """Check an adapter against ``net`` without touching a device.

        Returns the weights this engine actually uses, so unrelated keys in the file
        are ignored instead of failing the run.
        """
        weights, adapter_blocks = adapt_block_layout(weights, len(net.blocks))

        def _module(k):
            for s in (".lora_down.weight", ".lora_up.weight", ".alpha"):
                if k.endswith(s):
                    return k[:-len(s)]
            return None

        required = {f"diffusion_model.blocks.{b}.{t}" for b in adapter_blocks
                    for t in TARGETS}
        found = {r for r in map(_module, weights) if r is not None}
        missing = sorted(required - found)
        if missing:
            extra = sorted(found - required)
            raise ValueError(
                f"Incomplete Anima Role Ref KV adapter: missing {len(missing)}/"
                f"{len(required)} modules, e.g. {missing[:3]}; {len(extra)} unexpected "
                f"modules ignored, e.g. {extra[:3]}")
        used = []
        for b in adapter_blocks:
            for t in TARGETS:
                root = f"diffusion_model.blocks.{b}.{t}."
                if root + "lora_down.weight" not in weights or root + "lora_up.weight" not in weights:
                    raise ValueError(f"Incomplete adapter down/up pair: {root}")
                a, z = weights[root + "lora_down.weight"], weights[root + "lora_up.weight"]
                used += [root + "lora_down.weight", root + "lora_up.weight"]
                m = net.blocks[b]
                for part in t.split("."):
                    m = getattr(m, part)
                if a.shape != (128, m.in_features) or z.shape != (m.out_features, 128):
                    raise ValueError(f"Shape mismatch: {root}")
                alpha = weights.get(root + "alpha")
                allowed = (torch.bfloat16, torch.float32)
                if alpha is not None:
                    used.append(root + "alpha")
                    if alpha.numel() != 1 or alpha.dtype not in allowed or float(alpha) != 128:
                        raise ValueError(f"Unsupported rank/alpha/dtype: {root}")
                if a.dtype not in allowed or z.dtype not in allowed:
                    raise ValueError(f"Unsupported rank/alpha/dtype: {root}")
                if not torch.isfinite(a).all() or not torch.isfinite(z).all():
                    raise ValueError(f"Non-finite adapter: {root}")
        return {k: weights[k] for k in used}

    def load(self, device):
        """Move the validated weights to ``device`` and build the copy the base dtype runs.

        The other copy is built on first use (see ``_fp32_table``/``_bf16_table``): some
        pipelines run the residual stream in fp32 while the base weights are bf16, and a
        missing table then used to be a KeyError in the middle of a block.
        """
        self.device = torch.device(device)
        self.weights = {}
        self._lora_bf16 = {}
        if self.dtype == torch.bfloat16:
            self._bf16_table()
        else:
            self._fp32_table()
        return self

    def _fp32_table(self):
        if not self.weights:
            self.weights = {k: v.to(device=self.device, dtype=torch.float32)
                            for k, v in self._raw.items()}
        return self.weights

    def _bf16_table(self):
        if not self._lora_bf16:
            self._lora_bf16 = {
                k: v.to(device=self.device, dtype=torch.bfloat16).t().contiguous()
                for k, v in self._raw.items() if k.endswith(".weight")
            }
        return self._lora_bf16

    def to(self, device):
        device = torch.device(device)
        if self.device != device:
            self.load(device)
        return self

    @staticmethod
    def rms(module, x, eps=None):
        eps = module.eps if eps is None else eps
        if x.dtype == torch.bfloat16:
            w = module.weight
            if w.device != x.device or w.dtype != x.dtype:
                w = w.to(device=x.device, dtype=x.dtype)
            return F.rms_norm(x, (x.shape[-1],), w, eps)
        variance = x.float().pow(2).mean(-1, keepdim=True)
        h = x * torch.rsqrt(variance + eps)
        weight = module.weight.to(x.device)
        return h.to(weight.dtype) * weight

    def linear(self, module, x, block, name):
        y = module(x)
        if self.strength == 0:
            return y
        root = f"diffusion_model.blocks.{block}.{name}."
        if root + "lora_down.weight" not in self._raw:
            # Validated 2.9B insertion: no learned delta exists for this layer.
            return y
        if x.dtype == torch.bfloat16:
            table = self._bf16_table()
            a, b = table[root + "lora_down.weight"], table[root + "lora_up.weight"]
            return y + self.strength * ((x @ a) @ b).to(y.dtype)
        table = self._fp32_table()
        a, b = table[root + "lora_down.weight"], table[root + "lora_up.weight"]
        delta = (x.to(a.dtype) @ a.t()) @ b.t()
        return y + self.strength * delta.to(y.dtype)

    def rope(self, height, width, target_hw=None, device=None, dtype=None, *, pose=False):
        r = self.net.pos_embedder
        device = next(self.net.parameters()).device if device is None else device
        hs, ws = torch.arange(height, device=device), torch.arange(width, device=device)
        if pose:
            hs = (hs.float() + 0.5) * (target_hw[0] / height) - 0.5
            ws = (ws.float() + 0.5) * (target_hw[1] / width) - 0.5
        elif target_hw is not None:
            hs = hs + target_hw[0] // 2 - height // 2
            ws = ws + target_hw[1] // 2 - width // 2
        spatial = r.dim_spatial_range.to(device)
        temporal = r.dim_temporal_range.to(device)
        if target_hw is not None:
            # Reference positions in the Diffusers runtime construct these ranges
            # on the execution device. CPU-precomputed fractions differ by one
            # FP32 ULP on CUDA and can compound through a BF16 reference stream.
            dim_h = self.net.model_channels // self.net.num_heads // 6 * 2
            dim_t = self.net.model_channels // self.net.num_heads - 2 * dim_h
            spatial = torch.arange(0, dim_h, 2, device=device, dtype=torch.float32)[:dim_h // 2] / dim_h
            temporal = torch.arange(0, dim_t, 2, device=device, dtype=torch.float32)[:dim_t // 2] / dim_t
        frame = 20. if pose else (0. if target_hw is None else 10.)
        ts = torch.tensor([frame], device=device)
        ft = torch.outer(ts, 1.0 / (10000 * r.t_ntk_factor) ** temporal)[:, None, None].expand(1, height, width, -1)
        fh = torch.outer(hs.float(), 1.0 / (10000 * r.h_ntk_factor) ** spatial)[None, :, None].expand(1, height, width, -1)
        fw = torch.outer(ws.float(), 1.0 / (10000 * r.w_ntk_factor) ** spatial)[None, None].expand(1, height, width, -1)
        angle = torch.cat([ft, fh, fw] * 2, -1).flatten(0, 2)
        cos, sin = angle.cos(), angle.sin()
        return (cos.to(dtype), sin.to(dtype)) if dtype is not None else (cos, sin)

    @staticmethod
    def rotate(x, rope):
        a, b = x.reshape(*x.shape[:-1], 2, -1).unbind(-2)
        rotated = torch.cat([-b, a], dim=-1)
        if x.dtype == torch.bfloat16 and rope[0].dtype == torch.bfloat16:
            return x * rope[0][None, None] + rotated * rope[1][None, None]
        return (x.float() * rope[0][None, None] + rotated.float() * rope[1][None, None]).to(x.dtype)

    def tokens(self, x):
        return self.net.x_embedder(torch.cat([x, torch.zeros_like(x[:, :1])], 1)).flatten(1, 3)

    def time(self, sigma, dtype):
        e, t = self.net.t_embedder[1](self.net.t_embedder[0](sigma[:, None]).to(dtype))
        return self.rms(self.net.t_embedding_norm, e), t

    @staticmethod
    def norm(block, h, e, t, name):
        shift, scale, gate = (getattr(block, "adaln_modulation_" + name)(e) + t).chunk(3, -1)
        n = getattr(block, "layer_norm_" + name)(h)
        return n * (1 + scale) + shift, gate

    def qkv(self, attn, x, i, rope):
        q, k, v = [self.linear(getattr(attn, p + "_proj"), x, i, "self_attn." + p + "_proj")
                   .unflatten(-1, (attn.n_heads, -1)).transpose(1, 2) for p in ("q", "k", "v")]
        # The supported Diffusers Cosmos Attention uses eps=1e-5;
        # ComfyUI's Anima defaults to 1e-6. Use the same value in both runtimes.
        return self.rotate(self.rms(attn.q_norm, q, 1e-5), rope), self.rotate(self.rms(attn.k_norm, k, 1e-5), rope), v

    def block(self, block, h, ctx, e, t, rope, i, ref=None, cache_only=False, *, transformer_options=None):
        n, gate = self.norm(block, h, e, t, "self_attn")
        q, k, v = self.qkv(block.self_attn, n, i, rope)
        own = (k, v)
        if cache_only:
            return h, own
        if ref is not None:
            k, v = torch.cat([_expand(ref[0], k), k], 2), torch.cat([_expand(ref[1], v), v], 2)
        o = attention(q, k, v, transformer_options)
        h = h + gate * self.linear(block.self_attn.output_proj, o, i, "self_attn.output_proj")
        n, gate = self.norm(block, h, e, t, "cross_attn")
        a = block.cross_attn
        q = self.rms(a.q_norm, a.q_proj(n).unflatten(-1, (a.n_heads, -1)).transpose(1, 2), 1e-5)
        k = self.rms(a.k_norm, a.k_proj(ctx).unflatten(-1, (a.n_heads, -1)).transpose(1, 2), 1e-5)
        v = a.v_proj(ctx).unflatten(-1, (a.n_heads, -1)).transpose(1, 2)
        h = h + gate * a.output_proj(attention(q, k, v, transformer_options))
        n, gate = self.norm(block, h, e, t, "mlp")
        o = block.mlp.activation(self.linear(block.mlp.layer1, n, i, "mlp.layer1"))
        return h + gate * self.linear(block.mlp.layer2, o, i, "mlp.layer2"), own

    def reference(self, ref, ctx, target_hw, *, pose=False, transformer_options=None):
        h = self.tokens(ref)
        e, t = self.time(torch.zeros(1, device=ref.device), h.dtype)
        rope = self.rope(ref.shape[-2] // 2, ref.shape[-1] // 2,
                         (target_hw[0] // 2, target_hw[1] // 2), device=ref.device,
                         dtype=h.dtype if h.dtype == torch.bfloat16 else None, pose=pose)
        cache = []
        for i, block in enumerate(self.net.blocks):
            h, kv = self.block(block, h, ctx, e, t, rope, i, cache_only=i == len(self.net.blocks) - 1,
                               transformer_options=transformer_options)
            cache.append(kv)
        return cache

    def references(self, role, pose, ctx, target_hw, *, empty=None, transformer_options=None):
        """``empty`` (v3.1): both reference streams read this empty-prompt context instead of ``ctx``."""
        ref_ctx = ctx if empty is None else empty
        role_kv = (self.reference(role, ref_ctx, target_hw, transformer_options=transformer_options)
                   if role is not None else None)
        if pose is None:
            return role_kv
        pose_kv = self.reference(pose, ref_ctx, target_hw, pose=True, transformer_options=transformer_options)
        if role_kv is None:
            return pose_kv
        return [(torch.cat((rk, pk), dim=2), torch.cat((rv, pv), dim=2))
                for (rk, rv), (pk, pv) in zip(role_kv, pose_kv, strict=True)]

    def velocity(self, x, sigma, ctx, cache=None, rope=None, *, transformer_options=None):
        h = self.tokens(x)
        e, t = self.time(sigma, h.dtype)
        hp, wp = x.shape[-2] // 2, x.shape[-1] // 2
        if rope is None:
            rope = self.rope(hp, wp, device=x.device, dtype=h.dtype if h.dtype == torch.bfloat16 else None)
        for i, block in enumerate(self.net.blocks):
            h, _ = self.block(block, h, ctx, e, t, rope, i, None if cache is None else cache[i],
                              transformer_options=transformer_options)
        h = self.net.final_layer(h.reshape(x.shape[0], 1, hp, wp, -1), e, t)
        return self.net.unpatchify(h).float()

    @torch.no_grad()
    def sample(self, positive, negative, reference, seed=0, width=832, height=1216, steps=28, cfg=4., shift=3., *,
               pose=None, empty=None):
        """Original hand written Euler loop, kept for A/B against a sampler driven MODEL."""
        if min(width, height, steps) <= 0 or width % 16 or height % 16:
            raise ValueError("Dimensions must be multiples of 16 and steps positive")
        dtype, device = positive.dtype, positive.device
        with torch.autocast(device.type, dtype=torch.bfloat16, enabled=dtype == torch.bfloat16):
            role = reference.to(dtype) if reference is not None else None
            pose = pose.to(dtype) if pose is not None else None
            empty = empty.to(device, dtype) if empty is not None else None
            cache = self.references(role, pose, positive, (height // 8, width // 8), empty=empty)
            rope = self.rope(height // 16, width // 16, device=device,
                             dtype=dtype if dtype == torch.bfloat16 else None)
            x = torch.randn(1, 16, 1, height // 8, width // 8, generator=torch.Generator().manual_seed(seed)).to(device)
            s = torch.linspace(1, 0, steps + 1, device=device)
            s = shift * s / (1 + (shift - 1) * s)
            for a, b in zip(s[:-1], s[1:]):
                un = self.velocity(x.to(dtype), a[None], negative, rope=rope)
                cond = self.velocity(x.to(dtype), a[None], positive, cache, rope=rope)
                x = x + (b - a) * (un + cfg * (cond - un))
        return x


def _expand(ref, like):
    """Broadcast a cached reference k/v to the target batch (1 -> N)."""
    if ref.shape[0] == like.shape[0]:
        return ref
    return ref.expand(like.shape[0], *ref.shape[1:])
