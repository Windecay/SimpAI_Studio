"""Weight-only INT8 ConvRot for the MAGI-2 Preview refiner."""

import torch
import torch.nn.functional as F

FORMAT = "magi2_refiner_int8_convrot_v1"
SCALE = ".convrot_scale"
ROT = 256
GROUP = 64
ROWS = 4096


def _rotate(x):
    # The existing normalized H4 Kronecker transform is symmetric and self-inverse.
    from .w4a8_ops import rotate_groups
    return rotate_groups(x, ROT)


@torch.no_grad()
def pack(w, device):
    """Pad each row independently so rotations never mix output channels."""
    if w.ndim != 2 or w.dtype != torch.bfloat16:
        raise ValueError("Expected a 2D BF16 projection")
    pad = -w.shape[1] % ROT
    pieces, scales = [], []
    for rows in w.split(ROWS):
        x = _rotate(F.pad(rows.to(device, torch.float32), (0, pad))).reshape(len(rows), -1, GROUP)
        s = (x.abs().amax(-1) / 127).clamp_min(2**-24).half()
        if not torch.isfinite(s).all():
            raise ValueError("Non-finite INT8 scale")
        q = (x / s.float().unsqueeze(-1)).round().clamp_(-127, 127)
        pieces.append(q.flatten(1).to(torch.int8).cpu())
        scales.append(s.cpu())
    return torch.cat(pieces), torch.cat(scales)


class PackedWeight:
    """Hold only quantized weights, scales and optional LoRA factors between layers."""

    def __init__(self, q, scale, width, factors=None):
        if (q.dtype != torch.int8 or q.ndim != 2 or q.shape[1] % ROT
                or not 0 < width <= q.shape[1] or q.shape[1] - width >= ROT
                or scale.dtype != torch.float16 or scale.shape != (len(q), q.shape[1] // GROUP)):
            raise ValueError("Malformed INT8 ConvRot refiner weight or scale")
        self.q, self.scale, self.width, self.factors = q, scale, width, factors

    @torch.no_grad()
    def to(self, device, non_blocking=False):
        result = torch.empty((len(self.q), self.width), device=device, dtype=torch.bfloat16)
        q = self.q.to(device, non_blocking=non_blocking)
        scale = self.scale.to(device, non_blocking=non_blocking)
        for start in range(0, len(q), ROWS):
            rows = q[start:start + ROWS]
            x = rows.view(len(rows), -1, GROUP).float() * scale[start:start + ROWS, :, None].float()
            result[start:start + ROWS].copy_(_rotate(x.flatten(1))[:, :self.width])
        if self.factors is not None:
            a, b = self.factors
            delta = b.to(device).float() @ a.to(device).float()
            result.add_(delta.reshape_as(result))
        return result
