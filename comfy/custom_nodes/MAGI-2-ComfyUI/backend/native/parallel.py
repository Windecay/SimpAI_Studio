# Copyright (c) 2026 SandAI. All Rights Reserved.
#
# Use of this source code is governed by the license in the LICENSE file at the root of this repository.
#
# Modified for MAGI-2-ComfyUI: bundled in backend/native with package-relative imports.

"""The one process group MAGI-2 runs on.

Every rank of the world is at once a context-parallel rank (it holds an even, contiguous share of the sequence rows
and attends a share of the heads, Ulysses style) and an expert-parallel rank (it holds a share of the MoE heads'
experts). Dense weights are replicated.
"""

from __future__ import annotations

import os
from typing import Any

import torch
import torch.distributed as dist


def init_distributed() -> torch.device:
    """Join the torchrun world (if any) and pick this rank's GPU."""
    if "WORLD_SIZE" in os.environ and not dist.is_initialized():
        dist.init_process_group(backend="nccl")
    local_rank = int(os.environ.get("LOCAL_RANK", "0"))
    torch.cuda.set_device(local_rank)
    return torch.device("cuda", local_rank)


def world_size() -> int:
    return dist.get_world_size() if dist.is_initialized() else 1


def rank() -> int:
    return dist.get_rank() if dist.is_initialized() else 0


def is_main() -> bool:
    return rank() == 0


def barrier() -> None:
    if world_size() > 1:
        dist.barrier()


def broadcast_object(obj: Any) -> Any:
    """``obj`` of rank 0 on every rank."""
    if world_size() == 1:
        return obj
    box = [obj]
    dist.broadcast_object_list(box, src=0)
    return box[0]


# ---------------------------------------------------------------------------
# Sequence rows
# ---------------------------------------------------------------------------


def row_range(num_rows: int) -> tuple[int, int]:
    """[start, end) of this rank's contiguous share of ``num_rows`` rows, which must divide by the world size."""
    ws = world_size()
    if num_rows % ws:
        raise ValueError(f"{num_rows} rows do not split evenly over {ws} ranks")
    share = num_rows // ws
    return rank() * share, (rank() + 1) * share


def gather_rows(x: torch.Tensor) -> torch.Tensor:
    """Every rank's rows (its :func:`row_range` share), in rank order."""
    ws = world_size()
    if ws == 1:
        return x
    out = x.new_empty(ws * x.shape[0], *x.shape[1:])
    dist.all_gather_into_tensor(out, x.contiguous())
    return out


def seq_to_head(x: torch.Tensor) -> torch.Tensor:
    """[s, H, ...] (this rank's rows, every head) -> [ws * s, H / ws, ...] (every row, this rank's heads)."""
    ws = world_size()
    if ws == 1:
        return x
    s, h = x.shape[0], x.shape[1] // ws
    send = x.reshape(s, ws, h, *x.shape[2:]).transpose(0, 1).contiguous()
    recv = torch.empty_like(send)
    dist.all_to_all_single(recv, send)
    return recv.reshape(ws * s, h, *x.shape[2:])


def head_to_seq(x: torch.Tensor) -> torch.Tensor:
    """Inverse of :func:`seq_to_head`: [ws * s, h, ...] -> [s, ws * h, ...]."""
    ws = world_size()
    if ws == 1:
        return x
    s = x.shape[0] // ws
    send = x.reshape(ws, s, *x.shape[1:]).contiguous()
    recv = torch.empty_like(send)
    dist.all_to_all_single(recv, send)
    return recv.transpose(0, 1).reshape(s, ws * x.shape[1], *x.shape[2:])
