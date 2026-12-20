"""A small MOSS-shaped model in float64 on the CPU, written to behave like comfy/ldm/moss_image/model.py (ComfyUI
0.43.0) in the parts SnapRef Moss depends on: the Block.forward signature and its in-place residual, separate (bf16
file) or fused (int8 file) q/k/v, preprocess_refs with kv_out, the additive text-key mask of context_attention_bias,
patches_replace["dit"][("single_block", i)] with an original_block, and DIFFUSION_MODEL wrappers run through an
executor that exposes class_obj. It is a stand-in for the real model, not a copy of it.

Also here: a random adapter file in the real format, and a stand-in for ComfyUI's ModelPatcher."""
import json
import math

import torch
from torch import nn

D64 = torch.float64
LAYERS, DIM, FFN, HEADS, RANK = 3, 32, 40, 2, 4
READ_TARGETS = ("q", "k", "v", "o", "ffn_up_gate", "ffn_down")
DRAW_TARGETS = ("q", "o")


def rope_pe(ids, axes_dim, theta=10000.0):
    """rotation matrices [[cos, -sin], [sin, cos]] for positions ids (B, N, 4): (B, N, 1, P, 2, 2), split-half layout"""
    omegas, axis = [], []
    for a, d in enumerate(axes_dim):
        i = torch.arange(d // 2, dtype=D64)
        omegas.append(float(theta) ** (-2.0 * i / d))
        axis.append(torch.full((d // 2,), a, dtype=torch.long))
    omega, axis = torch.cat(omegas), torch.cat(axis)
    ang = ids.to(D64)[..., axis] * omega
    c, s = torch.cos(ang), torch.sin(ang)
    return torch.stack([torch.stack([c, -s], dim=-1), torch.stack([s, c], dim=-1)], dim=-2).unsqueeze(2)


def rope_apply(x, pe):
    P = x.shape[-1] // 2
    a, b = x[..., :P], x[..., P:]
    return torch.cat([pe[..., 0, 0] * a + pe[..., 0, 1] * b, pe[..., 1, 0] * a + pe[..., 1, 1] * b], dim=-1)


class RMSNorm(nn.Module):
    def __init__(self, dim, eps=1e-6, gen=None):
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(1.0 + 0.1 * torch.randn(dim, generator=gen, dtype=D64))

    def forward(self, x):
        return x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + self.eps) * self.weight


def _linear(i, o, gen, scale=1.0):
    lin = nn.Linear(i, o, bias=False, dtype=D64)
    with torch.no_grad():
        lin.weight.copy_(torch.randn(o, i, generator=gen, dtype=D64) * (scale / math.sqrt(i)))
    return lin


def situ(y):
    hidden, gate = y.chunk(2, dim=-1)
    return (4.0 * torch.tanh(gate / 4.0) * torch.sigmoid(gate)) * (25.0 * torch.tanh(hidden / 25.0))


class FakeBlock(nn.Module):
    def __init__(self, dim, ffn_dim, heads, fused_qkv, gen):
        super().__init__()
        self.num_heads, self.fused_qkv, self.comfy_attention = heads, fused_qkv, None
        self.norm1, self.norm2 = RMSNorm(dim, gen=gen), RMSNorm(dim, gen=gen)
        self.q_norm, self.k_norm = RMSNorm(dim // heads, gen=gen), RMSNorm(dim // heads, gen=gen)
        names = ("qkv", "o") if fused_qkv else ("q", "k", "v", "o")
        self.proj = nn.ModuleDict({n: _linear(dim, 3 * dim if n == "qkv" else dim, gen, 2.0 if n != "o" else 1.0) for n in names})
        self.proj["ffn_up_gate"] = _linear(dim, 2 * ffn_dim, gen, 2.0)
        self.proj["ffn_down"] = _linear(ffn_dim, dim, gen)
        self.stock_calls = 0

    def forward(self, x, mod, pe, transformer_options={}, ref=None, ref_kv=None, kv_out=None, mask=None):
        assert ref is None
        self.stock_calls += 1
        y = self.norm1(x) * (1 + mod[1]) + mod[0]
        if self.fused_qkv:
            q, k, v = self.proj["qkv"](y).chunk(3, dim=-1)
        else:
            q, k, v = self.proj["q"](y), self.proj["k"](y), self.proj["v"](y)
        B, N, _ = q.shape
        H = self.num_heads
        q = rope_apply(self.q_norm(q.view(B, N, H, -1)), pe).flatten(2)
        k = rope_apply(self.k_norm(k.view(B, N, H, -1)), pe).flatten(2)
        if kv_out is not None:
            kv_out[:, 0].copy_(k)
            kv_out[:, 1].copy_(v)
        if ref_kv is not None:
            k, v = torch.cat((k, ref_kv[:, 0]), dim=1), torch.cat((v, ref_kv[:, 1]), dim=1)
        sp = lambda t: t.view(B, t.shape[1], H, -1).transpose(1, 2)   # noqa: E731
        out = torch.nn.functional.scaled_dot_product_attention(sp(q), sp(k), sp(v), attn_mask=mask)
        out = out.transpose(1, 2).reshape(B, N, -1)
        x = x.addcmul_(self.proj["o"](out), mod[2])
        y = self.norm2(x) * (1 + mod[4]) + mod[3]
        return x.addcmul_(self.proj["ffn_down"](situ(self.proj["ffn_up_gate"](y))), mod[5])


class Executor:
    """Calls the wrappers in order, then the function; wrappers get the executor (with class_obj) first."""

    def __init__(self, fn, class_obj, wrappers, idx=0):
        self.fn, self.class_obj, self.wrappers, self.idx = fn, class_obj, list(wrappers), idx

    def __call__(self, *a, **k):
        return Executor(self.fn, self.class_obj, self.wrappers, self.idx + 1).execute(*a, **k)

    def execute(self, *a, **k):
        if self.idx == len(self.wrappers):
            return self.fn(*a, **k)
        return self.wrappers[self.idx](self, *a, **k)


class FakeMOSS(nn.Module):
    def __init__(self, dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS, text_dim=12, channels=6, fused_qkv=False, seed=0):
        super().__init__()
        g = torch.Generator().manual_seed(seed)
        self.latent_channels, self.text_dim = channels, text_dim
        self.rope_axes_dim = [dim // heads // 4] * 4
        self.video_embedder = _linear(channels, dim, g)
        self.text_proj = _linear(text_dim, dim, g)
        self.time_proj = _linear(8, dim, g)
        self.time_embedding = nn.Sequential(self.time_proj, nn.SiLU())     # emb -> vec, as the real model's module
        self.shared_block_modulation = _linear(dim, 6 * dim, g, 0.3)
        self.layers = nn.ModuleList([FakeBlock(dim, ffn_dim, heads, fused_qkv, g) for _ in range(layers)])
        self.head = _linear(dim, channels, g)

    def rope(self, h, w, text_len, ref_shapes=(), f_offset=0):
        n = h * w + text_len
        ids = torch.zeros(1, n + sum(rh * rw for rh, rw in ref_shapes), 4, dtype=D64)
        ids[0, :h * w, 1] = text_len + f_offset
        ids[0, :h * w, 2] = (torch.arange(h, dtype=D64) - (h - 1) / 2).repeat_interleave(w)
        ids[0, :h * w, 3] = (torch.arange(w, dtype=D64) - (w - 1) / 2).repeat(h)
        ids[0, h * w:n, 1] = torch.arange(text_len, dtype=D64) + f_offset
        for i, (rh, rw) in enumerate(ref_shapes):
            r = ids[0, n:n + rh * rw]
            r[:, 0] = i + 1
            r[:, 2] = (torch.arange(rh, dtype=D64) - (rh - 1) / 2).repeat_interleave(rw)
            r[:, 3] = (torch.arange(rw, dtype=D64) - (rw - 1) / 2).repeat(rh)
            n += rh * rw
        return rope_pe(ids, self.rope_axes_dim)

    def modulation(self, t):
        f = torch.arange(4, dtype=D64)
        emb = torch.cat([torch.sin(t[:, None] * (f + 1)), torch.cos(t[:, None] * (f + 1))], dim=-1)
        vec = self.time_embedding(emb)
        return self.shared_block_modulation(vec).unflatten(-1, (6, -1)).unsqueeze(2).unbind(1)

    def preprocess_refs(self, refs, transformer_options={}):
        batch = max(r.shape[0] for r in refs)
        x = torch.cat([self.video_embedder(r.expand(batch, -1, -1, -1).flatten(2).transpose(1, 2)) for r in refs], dim=1)
        pe = self.rope(0, 0, 0, [tuple(r.shape[-2:]) for r in refs])
        mod = self.modulation(torch.zeros(1, dtype=D64))
        kv = x.new_empty((x.shape[0], len(self.layers), 2) + x.shape[1:])
        for i, block in enumerate(self.layers):
            x = block(x, mod, pe, transformer_options, kv_out=kv[:, i])
        return kv

    def forward(self, x, timestep, context, transformer_options={}, **kwargs):
        ws = [w for lst in transformer_options.get("wrappers", {}).get("diffusion_model", {}).values() for w in lst]
        return Executor(self._forward, self, ws).execute(x, timestep, context, transformer_options, **kwargs)

    def _forward(self, x, timestep, context, transformer_options={}, ref_kv=None, ref_latents=(), context_attention_bias=None, **kwargs):
        B, _, H, W = x.shape
        to = dict(transformer_options)
        L = context.shape[1]
        if ref_kv is not None and ref_kv.shape[0] == 1:
            ref_kv = ref_kv.expand(B, -1, -1, -1, -1)
        pe = self.rope(H, W, L, (), -L if ref_kv is not None else 0)
        mod = self.modulation(timestep)
        mask = None
        if context_attention_bias is not None:     # additive bias on the text keys, image keys unbiased
            mask = torch.nn.functional.pad(context_attention_bias, (H * W, 0 if ref_kv is None else ref_kv.shape[3]))[:, None, None]
        tok = torch.cat([self.video_embedder(x.flatten(2).transpose(1, 2)), self.text_proj(context)], dim=1)
        replace = to.get("patches_replace", {}).get("dit", {})
        for i, block in enumerate(self.layers):
            to["block_index"] = i
            rkv = None if ref_kv is None else ref_kv[:, i]
            if ("single_block", i) in replace:
                def block_wrap(args, block=block, rkv=rkv):
                    return {"img": block(args["img"], args["mod"], args["pe"], args["transformer_options"], None, rkv, mask=mask)}
                tok = replace[("single_block", i)]({"img": tok, "mod": mod, "pe": pe, "transformer_options": to},
                                                  {"original_block": block_wrap})["img"]
            else:
                tok = block(tok, mod, pe, to, None, rkv, mask=mask)
        out = self.head(tok[:, :H * W])
        return out.transpose(1, 2).reshape(B, self.latent_channels, H, W)


def inputs(B=1, H=3, W=4, L=5, seed=0, channels=6, text_dim=12):
    g = torch.Generator().manual_seed(100 + seed)
    x = torch.randn(B, channels, H, W, generator=g, dtype=D64)
    t = torch.rand(B, generator=g, dtype=D64)
    ctx = torch.randn(B, L, text_dim, generator=g, dtype=D64)
    return x, t, ctx


def ref_latents(n=1, shapes=((2, 3), (3, 2)), seed=0, channels=6):
    g = torch.Generator().manual_seed(200 + seed)
    return [torch.randn(1, channels, *shapes[i % len(shapes)], generator=g, dtype=D64) for i in range(n)]


# ---------------------------------------------------------------------------------------------------------------------
# A random adapter in the real file format

def adapter_state(seed=1, lam=0.3, std=0.05, role=0.2, layers=LAYERS, dim=DIM, ffn=FFN, heads=HEADS, rank=RANK, dtype=D64):
    """{file key: tensor}: read.* / draw.* matrices (A uniform, B normal: every increment is alive), lam, role"""
    g = torch.Generator().manual_seed(seed)
    sizes = {"q": (dim, dim), "k": (dim, dim), "v": (dim, dim), "o": (dim, dim), "ffn_up_gate": (dim, 2 * ffn), "ffn_down": (ffn, dim)}
    out = {}
    for side, targets in (("read", READ_TARGETS), ("draw", DRAW_TARGETS)):
        for i in range(layers):
            for t in targets:
                fin, fout = sizes[t]
                out[f"{side}.layers.{i}.{t}.A"] = ((torch.rand(rank, fin, generator=g, dtype=D64) - 0.5) * 2 / math.sqrt(fin)).to(dtype)
                out[f"{side}.layers.{i}.{t}.B"] = (torch.randn(fout, rank, generator=g, dtype=D64) * std).to(dtype)
    out["lam"] = torch.full((layers, heads), float(lam), dtype=torch.float32) \
        + 0.05 * torch.randn(layers, heads, generator=g, dtype=torch.float32) * (1.0 if lam else 0.0)
    out["role"] = (torch.randn(dim, generator=g, dtype=torch.float32) * role)
    return out


def adapter_meta(layers=LAYERS, dim=DIM, ffn=FFN, heads=HEADS, rank=RANK, alpha=None, **extra):
    meta = dict(format="snapref-moss-train/1", wiring="TA", layers=layers, rank=rank, alpha=float(rank if alpha is None else alpha),
                dim=dim, ffn_dim=ffn, heads=heads, read_targets=list(READ_TARGETS), draw_targets=list(DRAW_TARGETS),
                role_nonzero=True)
    meta.update(extra)
    return meta


def write_adapter(path, state=None, meta=None):
    from safetensors.torch import save_file
    state = adapter_state() if state is None else state
    save_file({k: v.contiguous() for k, v in state.items()}, str(path), metadata={"snapref": json.dumps(meta or adapter_meta())})
    return str(path)


# ---------------------------------------------------------------------------------------------------------------------
# ComfyUI's ModelPatcher, as far as Reader.patch uses it

class FakeBase:
    """BaseModel: holds the diffusion model and the id of the weight patches loaded into it"""

    def __init__(self, dm):
        self.diffusion_model = dm
        self.current_weight_patches_uuid = None


class FakePatcher:
    def __init__(self, base, wrappers=None):
        self.model = base
        self.wrappers = {k: {kk: list(vv) for kk, vv in v.items()} for k, v in (wrappers or {}).items()}

    def clone(self):
        return FakePatcher(self.model, self.wrappers)

    def add_wrapper_with_key(self, wrapper_type, key, wrapper):
        self.wrappers.setdefault(wrapper_type, {}).setdefault(key, []).append(wrapper)

    def remove_wrappers_with_key(self, wrapper_type, key):
        self.wrappers.get(wrapper_type, {}).pop(key, None)

    def options(self, cond_or_uncond=(0,), extra=None):
        to = dict(extra or {})
        to["wrappers"] = {k: {kk: list(vv) for kk, vv in v.items()} for k, v in self.wrappers.items()}
        to["cond_or_uncond"] = list(cond_or_uncond)
        return to
