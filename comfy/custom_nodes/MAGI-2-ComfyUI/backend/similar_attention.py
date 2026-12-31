"""Sparse attention over tokens that are alike, instead of tokens that are neighbours.

A sparse kernel reads whole blocks of 64 keys for whole blocks of 64 queries. That works best when the queries of a block
want the same keys and the keys of a block are wanted together. So queries and keys are each put in their own order, for
every head, in which similar ones are neighbours. Comfy Kitchen's kernel then reads the most important key blocks exactly
and every other block as one summary. Sound and text are exact, as keys and as queries.

This is close to Spark-Attn (arXiv 2611.24256), whose variant Spark-H3 dagger also groups queries and keys separately. We took
the sorting of both sides from Mamad-Attn by mamad8c. The kernels are Comfy Kitchen's."""

from __future__ import annotations

import torch
from torch import Tensor

BLOCK = 64


def paired(keys: Tensor, queries: Tensor) -> Tensor:
    """The kernel puts row ``keys[p]`` of everything at place ``p``. To find query ``queries[p]`` there, the caller has to
    hand over the queries in this order. Both: [.., N] permutations."""
    return torch.empty_like(queries).scatter_(-1, keys.long(), queries)


def attention(x: Tensor, keys: Tensor, values: Tensor, first: int, keep: float, kernels) -> Tensor:
    """``x``, ``keys``, ``values`` [H, N, D], the ``first`` rows exact (a multiple of 64) -> [H, N, D].
    ``keep``: the part of the key blocks that a query block reads exactly. ``kernels``: Comfy Kitchen's CUDA module."""
    q, k, v = (t.transpose(0, 1)[None].contiguous() for t in (x, keys, values))
    of_keys = kernels.sol_key_order(q, k, first)
    of_queries = kernels.sol_key_order(k, q, first)  # the same question with the roles exchanged
    order = paired(of_keys, of_queries)[0].long()[..., None].expand(-1, -1, x.shape[2])  # [H, N, D]
    q = x.gather(1, order).transpose(0, 1)[None].contiguous()
    blocks = [0, first // BLOCK]
    y = kernels.sol_attn(q, k, v, topk_ratio=keep, sink_blocks=blocks, sink_q=blocks, order=of_keys)
    return torch.empty_like(x).scatter_(1, order, y[0].transpose(0, 1))
