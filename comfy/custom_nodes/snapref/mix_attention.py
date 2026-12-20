"""Mix: the target's read of the cached reference K/V, in one model forward for the whole batch.

The single-mode nodes run a mixed cond / uncond batch as two forwards of half the batch; here the batch stays whole
and the rows are told apart inside the attention. torch only, the kernels are passed in:
  plain(q, k, v)   the model's own attention with its output projection (Attention.compute_attention)
  project(x)       that output projection alone, for a result computed here
  lse(q, k, v)     the fused kernel that also returns its log-sum-exp (_lse_attention); RuntimeError where absent
  masked(...)      _masked_attention, the additive-mask form for devices without that kernel

Each row class (rows that read the same pictures with the same biases) is computed once:
  nothing to read            -> plain attention over the target keys
  only keys without a bias   -> plain attention over [those keys; target keys], one kernel call
  keys with a bias           -> the unbiased keys and the target as one group, each biased picture as its own,
                                merged by log-sum-exp, which equals one softmax over every key with its bias
A picture before its first block is not part of the call.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field

import torch


@dataclass
class Group:
    """One picture's keys in the concatenated K/V ([a, b)), read with `bias` from block `first` on."""
    index: int
    a: int
    b: int
    bias: float
    first: int


@dataclass
class RowClass:
    rows: torch.Tensor | None          # batch rows of this class; None = every row
    groups: list = field(default_factory=list)


def make_classes(planned, spans, firsts, batch: int, device) -> list:
    """mix_rules.row_classes output -> RowClass list. spans: key span of every picture; firsts: its first block."""
    return [RowClass(None if len(rows) == batch else torch.as_tensor(rows, device=device),
                     [Group(i, spans[i][0], spans[i][1], float(bias), firsts[i]) for i, bias in groups])
            for rows, groups in planned]


def read(q, k_t, v_t, kv_ref, classes, block: int, *, plain, project, lse, masked, scope=None):
    """q, k_t, v_t [B, S, H, D]; kv_ref = (k, v) [1, N, H, D] of every picture -> the block's attention output.

    scope(reading) -> context manager, entered around every class that is computed on its own rows only: plain and
    project then see a part of the batch, all of whose rows read the pictures (reading) or none. The caller uses
    it to switch the row-dependent state (the target branches of the LoRA hooks) to that part."""
    out = None
    for c in classes:
        if c.rows is None:
            return _read_rows(q, k_t, v_t, kv_ref, [g for g in c.groups if block >= g.first], plain, project, lse, masked)
        qs, ks, vs = (t.index_select(0, c.rows) for t in (q, k_t, v_t))
        with (scope(bool(c.groups)) if scope is not None else nullcontext()):
            res = _read_rows(qs, ks, vs, kv_ref, [g for g in c.groups if block >= g.first], plain, project, lse, masked)
        if out is None:
            out = res.new_empty(q.shape[0], *res.shape[1:])
        out.index_copy_(0, c.rows, res)
    return out


def _lse_shared(q, kr, vr, lse):
    """Run lse(q, kr, vr) for q [n, H, S, D] against one shared reference K/V [1, H, R, D].
    Folds the n batch rows into the query length [1, H, n*S, D] so kr/vr are never expanded per row."""
    n, H, S, D = q.shape
    if n == 1:
        return lse(q, kr, vr)
    o, l = lse(q.transpose(0, 1).reshape(1, H, n * S, D), kr, vr)
    return o.reshape(H, n, S, D).transpose(0, 1), l.reshape(H, n, S, 1).transpose(0, 1)


def _read_rows(q, k_t, v_t, kv_ref, groups, plain, project, lse, masked):
    if not groups:
        return plain(q, k_t, v_t)
    n, S = q.shape[:2]
    k_r, v_r = kv_ref

    def span(t, g):
        return t[:, g.a:g.b].expand(n, -1, -1, -1).to(q.dtype)

    biased = [g for g in groups if g.bias != 0.0]
    joined = [g for g in groups if g.bias == 0.0]   # read together with the target keys
    k0 = torch.cat([span(k_r, g) for g in joined] + [k_t], dim=1) if joined else k_t
    v0 = torch.cat([span(v_r, g) for g in joined] + [v_t], dim=1) if joined else v_t
    if not biased:
        return plain(q, k0, v0)
    qh = q.transpose(1, 2)
    try:
        out, total = lse(qh, k0.transpose(1, 2), v0.transpose(1, 2))
        for g in biased:
            kr_g = k_r[:, g.a:g.b].to(q.dtype).transpose(1, 2)
            vr_g = v_r[:, g.a:g.b].to(q.dtype).transpose(1, 2)
            o, l = _lse_shared(qh, kr_g, vr_g, lse)
            l = l + g.bias
            new = torch.logaddexp(total, l)
            out = out * torch.exp(total - new) + o * torch.exp(l - new)
            total = new
    except RuntimeError:   # no fused kernel (CPU, MPS, fp32): one additive mask over the keys that are read
        keys = torch.cat([k_r[:, g.a:g.b] for g in groups], dim=1), torch.cat([v_r[:, g.a:g.b] for g in groups], dim=1)
        return project(masked(q, k_t, v_t, keys, [g.b - g.a for g in groups], [g.bias for g in groups]))
    return project(out.to(q.dtype).transpose(1, 2).reshape(n, S, -1))
