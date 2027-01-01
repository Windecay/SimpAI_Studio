"""The MAGI-2 Preview refiner: takes a finished latent, larger and with twice the frames, and redraws its detail.

A dense transformer (30 layers, width 4096) whose video tokens only look at the blocks around them, so its cost grows
with the length of the clip and not with its square:

- tokens are kept in blocks of 8 x 4 x 4; a block reads the 5 x 5 x 5 blocks around it, and all the text
- four query heads share one key head, so they are run as extra rows of that head and the keys are never repeated
- when the whole clip fits on the GPU, tokens and KV stay on CUDA in FP32/BF16 for full speed
- when VRAM is tight (e.g. 1440p, 4K, long clips, or 8-16 GB GPUs), tokens and/or KV automatically offload to host RAM
  and stream by block-row, and clips can split into overlapping temporal chunks (``seconds_at_once``) and spatial tiles
  (``picture_parts``) with seamless feathered blending and automatic OOM recovery

Memory offloading, row-streamed KV, and overlapping temporal/spatial tiling design inspired by
``ComfyUI-MAGI2-Mamad`` (``engine/refiner.py`` by mamad8c).
"""
from __future__ import annotations

import gc
import math
import os
import sys
from collections import defaultdict

import torch
import torch.nn.functional as F

WIDTH, HEADS, KEY_HEADS, DIM = 4096, 32, 8, 128
LAYERS, MIXED = 30, (0, 1, 28, 29)          # these layers have weights of their own for video, sound and text
BLOCK, RADIUS = (8, 4, 4), (2, 2, 2)
VIDEO, TEXT = 0, 2

# Tiling and memory-planning defaults
LONG_FRAMES, MIN_FRAMES, TIME_OVERLAP = 128, 40, 16       # max/min latent frames per temporal chunk and overlap
LEARNED_PLANE = 1920 * 1088 // 256                        # latent pixels up to 1088p stay whole unless OOM / requested
SIDE_OVERLAP, SIDE_EDGE = 16, 4                           # spatial tile overlap (256 px) and zero-weighted inner margin
LAYER_BYTES, NEAR_BYTES, SPARE_BYTES = 2.4e9, 1.2e9, 0.8e9

BOX_SIZES = {
    "2560 x 1440": (2560, 1440),
    "3840 x 2160": (3840, 2160),
}
SIZE_CHOICES = [
    "Trained size (about 2.1x)",
    "Exactly 2x",
    "Same size (2x FPS only)",
    *BOX_SIZES,
]


class RefinerMemoryError(RuntimeError):
    """Raised when a tile does not fit even in the leanest memory mode."""


def start_noise(level: int = 220) -> tuple[float, float]:
    """How much of the enlarged latent is kept, and how much noise is added (zero-SNR DDPM schedule)."""
    betas = torch.linspace(0.00085 ** 0.5, 0.012 ** 0.5, 1000, dtype=torch.float64) ** 2
    keep = torch.cumprod(1 - betas, 0).sqrt()
    keep = (keep - keep[-1]) * keep[0] / (keep[0] - keep[-1])
    return float(keep[level]), float((1 - keep[level] ** 2) ** 0.5)


def enlarge(latent, height: int, width: int, generator=None, level: int = 220):
    """[1, 48, T, H, W] to [1, 48, 2T - 1, height, width], with the noise the refiner starts from."""
    big = F.interpolate(latent.float(), size=(latent.shape[2] * 2 - 1, height, width), mode="trilinear",
                        align_corners=True)
    keep, noise = start_noise(level)
    return big * keep + torch.randn(big.shape, generator=generator, device=big.device, dtype=big.dtype) * noise


def trained_size(width: int, height: int) -> tuple[int, int]:
    """The refiner was trained with sides 15/7 and 17/8 larger (896 x 512 to 1920 x 1088). Other sides get the nearest."""
    def side(n, longer):
        for up, down, multiple in ((15, 7, 112), (17, 8, 128)) if longer else ((17, 8, 128), (15, 7, 112)):
            if n % multiple == 0:
                return n * up // down
        return round(n * 17 / 8 / 16) * 16
    return side(width, width > height), side(height, height > width)


def fit_box(width: int, height: int, box: tuple[int, int]) -> tuple[int, int]:
    """Fit (width, height) inside ``box`` preserving orientation; snap sides within 3% to the box edge."""
    long_side, short_side = max(width, height), min(width, height)
    box_long, box_short = max(box), min(box)
    scale = min(box_long / long_side, box_short / short_side)
    a, b = (
        most if n * scale > 0.97 * most else max(1, round(n * scale / 16)) * 16
        for n, most in ((long_side, box_long), (short_side, box_short))
    )
    return (a, b) if width >= height else (b, a)


def resolve_size(width: int, height: int, choice: str) -> tuple[int, int]:
    """Resolve a ``MAGI2Refiner`` size preset into target ``(width, height)`` pixels."""
    if choice == "Exactly 2x":
        return width * 2, height * 2
    if choice == "Same size (2x FPS only)":
        return width, height
    if choice in BOX_SIZES:
        return fit_box(width, height, BOX_SIZES[choice])
    return trained_size(width, height)


# --- reference flat-block implementation (kept for unit-test & direct predict compatibility) ---


class Blocks:
    """The order of the video tokens, and which blocks each block reads."""

    def __init__(self, t: int, h: int, w: int, device="cpu"):
        grid = [-(-n // b) for n, b in zip((t, h, w), BLOCK)]
        at = torch.arange(t * h * w).view(t, h, w)
        parts = [at[a * 8:a * 8 + 8, b * 4:b * 4 + 4, c * 4:c * 4 + 4].reshape(-1)
                 for a in range(grid[0]) for b in range(grid[1]) for c in range(grid[2])]
        self.order = torch.cat(parts).to(device)
        self.back = torch.empty_like(self.order)
        self.back[self.order] = torch.arange(len(self.order), device=device)
        sizes = [len(p) for p in parts]
        starts = [0]
        for n in sizes:
            starts.append(starts[-1] + n)
        groups = {}
        for i, size in enumerate(sizes):
            a, b, c = i // (grid[1] * grid[2]), i // grid[2] % grid[1], i % grid[2]
            near = [x * grid[1] * grid[2] + y * grid[2] + z
                    for x in range(max(0, a - RADIUS[0]), min(grid[0], a + RADIUS[0] + 1))
                    for y in range(max(0, b - RADIUS[1]), min(grid[1], b + RADIUS[1] + 1))
                    for z in range(max(0, c - RADIUS[2]), min(grid[2], c + RADIUS[2] + 1))]
            groups.setdefault((size, sum(sizes[j] for j in near)), []).append((starts[i], near))
        # blocks with the same number of rows and keys can run together
        self.groups = []
        for (rows, keys), members in groups.items():
            q = torch.tensor([s for s, _ in members])[:, None] + torch.arange(rows)
            k = torch.stack([torch.cat([torch.arange(starts[j], starts[j + 1]) for j in near]) for _, near in members])
            self.groups.append((q.to(device), k.int().to(device)))


def positions(t: int, h: int, w: int, blocks: Blocks, text: int, device="cpu"):
    """cos and sin for every token, [tokens, 48]. Rows and columns count from the middle; text has no position."""
    bands = 1.0 / 10000.0 ** (torch.arange(16, dtype=torch.float32, device=device) / 16)
    axes = [torch.arange(t, device=device).float(), torch.arange(h, device=device) - (h - 1) / 2,
            torch.arange(w, device=device) - (w - 1) / 2]
    at = torch.stack(torch.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)[blocks.order]
    at = torch.cat([at, at.new_zeros(text, 3)])
    angle = (at[:, :, None] * bands).flatten(1)
    return angle.cos(), angle.sin()


def _turn(x, cos, sin):
    """x [..., heads, 128]: the first 96 numbers turn, the last 32 stay."""
    a, b, rest = x[..., :48].float(), x[..., 48:96].float(), x[..., 96:]
    cos, sin = cos[..., None, :], sin[..., None, :]
    return torch.cat([(a * cos - b * sin).to(x.dtype), (a * sin + b * cos).to(x.dtype), rest], -1)


class Layer:
    """One layer's weights, by the names of the official file."""

    def __init__(self, weights: dict, index: int):
        self.w, self.kinds = weights, 3 if index in MIXED else 1

    def norm(self, name, x, kind):
        w = self.w[name + ".weight"].float()
        if self.kinds > 1:
            w = w.view(3, -1)[kind]
        y = x.float()
        return y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + 1e-6) * (w + 1)

    def part(self, name, kind):
        w = self.w[name + ".weight"]
        return w.reshape(3, -1, w.shape[-1])[kind] if self.kinds > 1 else w

    def attention(self, x, video: int, cos, sin, blocks: Blocks, budget: int):
        """Adds the attention to ``x``."""
        spans = ((slice(0, video), VIDEO), (slice(video, len(x)), TEXT))
        k = x.new_empty(len(x), KEY_HEADS, DIM, dtype=torch.bfloat16)
        v = torch.empty_like(k)
        ready = {}
        for span, kind in spans:
            weight = self.part("attention.linear_qkv", kind)
            for s in range(span.start, span.stop, 65536):
                e = min(s + 65536, span.stop)
                h = self.norm("attention.pre_norm", x[s:e], kind).bfloat16()
                keys, values = F.linear(h, weight[WIDTH:]).view(-1, 2, KEY_HEADS, DIM).unbind(1)
                k[s:e] = _turn(self.norm("attention.k_norm", keys, kind), cos[s:e], sin[s:e]).bfloat16()
                v[s:e] = values
            ready[kind] = weight[:WIDTH], self.part("attention.linear_g", kind), self.part("attention.linear_proj", kind)

        def rows(at, kind, keys, values):
            """at [batch, rows]; keys [batch, 8, n, 128]. Adds to the rows of x."""
            batch, many = at.shape
            flat = at.reshape(-1)
            to_q, to_gate, to_out = ready[kind]
            h = self.norm("attention.pre_norm", x[flat], kind).bfloat16()
            q = self.norm("attention.q_norm", F.linear(h, to_q).view(-1, HEADS, DIM), kind)
            q = _turn(q, cos[flat], sin[flat]).bfloat16()
            q = q.view(batch, many, KEY_HEADS, 4, DIM).transpose(1, 2).reshape(batch, KEY_HEADS, many * 4, DIM)
            y = F.scaled_dot_product_attention(q, keys, values)
            y = y.view(batch, KEY_HEADS, many, 4, DIM).transpose(1, 2).reshape(-1, HEADS, DIM)
            y = y.float() * torch.sigmoid(F.linear(h, to_gate).float())[..., None]
            x[flat] += F.linear(y.view(-1, WIDTH).bfloat16(), to_out).to(x.dtype)

        text = torch.arange(video, len(x), device=x.device)
        for q_at, k_at in blocks.groups:
            step = max(1, budget // (k_at.shape[1] + len(text)))
            for s in range(0, len(q_at), step):
                near = k_at[s:s + step].long()
                near = torch.cat([near, text.expand(len(near), -1)], 1)
                rows(q_at[s:s + step], VIDEO, k[near].transpose(1, 2), v[near].transpose(1, 2))
        if len(text):
            rows(text[None], TEXT, k[None].transpose(1, 2), v[None].transpose(1, 2))
        return x

    def feed(self, x, video: int):
        """Adds the feed-forward part to ``x``."""
        for start, stop, kind in ((0, video, VIDEO), (video, len(x), TEXT)):
            up, down = self.part("mlp.up_gate_proj", kind), self.part("mlp.down_proj", kind)
            for s in range(start, stop, 16384):
                e = min(s + 16384, stop)
                h = F.linear(self.norm("mlp.pre_norm", x[s:e], kind).bfloat16(), up).float()
                gate, line = h[..., ::2].clamp(max=7.0), h[..., 1::2].clamp(-7.0, 7.0)
                x[s:e] += F.linear((gate * torch.sigmoid(1.702 * gate) * (line + 1)).bfloat16(), down).to(x.dtype)
        return x

    def __call__(self, x, video, cos, sin, blocks, budget=1 << 18):
        return self.feed(self.attention(x, video, cos, sin, blocks, budget), video)


# --- grid-structured, RAM-offloadable, tiled execution engine ---------------------------------


def _windows(size: int, block: int, radius: int) -> list[tuple[int, int, int, int]]:
    """[(q_start, q_end, kv_start, kv_end)] for each block along one axis."""
    return [
        (a, min(size, a + block), max(0, a - radius * block), min(size, a + (radius + 1) * block))
        for a in range(0, size, block)
    ]


def _free_vram_bytes(device) -> float:
    dev = torch.device(device)
    if dev.type != "cuda":
        return float("inf")
    free, _ = torch.cuda.mem_get_info(dev)
    held = torch.cuda.memory_reserved(dev) - torch.cuda.memory_allocated(dev)
    return float(free + held)


def _free_ram_bytes() -> float:
    """Best-effort available host RAM in bytes."""
    try:
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return float(int(line.split()[1]) * 1024)
    except OSError:
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MemStatus(dwLength=ctypes.sizeof(_MemStatus))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return float(st.ullAvailPhys)
        except Exception:
            pass
    try:
        import psutil
        return float(psutil.virtual_memory().available)
    except Exception:
        return float("inf")


def _alloc_buffer(shape: tuple[int, ...], dtype: torch.dtype, where: str, device) -> torch.Tensor:
    dev = torch.device(device)
    if where != "cpu" or dev.type != "cuda":
        return torch.empty(shape, dtype=dtype, device=dev if where != "cpu" else "cpu")
    need = math.prod(shape) * dtype.itemsize
    # Pin only when host RAM comfortably accommodates locked pages; otherwise fall back to regular RAM.
    if need < 0.5 * _free_ram_bytes():
        try:
            return torch.empty(shape, dtype=dtype, pin_memory=True)
        except (RuntimeError, MemoryError, OSError):
            pass
    return torch.empty(shape, dtype=dtype)


def _fetch(buf: torch.Tensor, t_slice: slice, h_slice: slice, device) -> torch.Tensor:
    dev = torch.device(device)
    if buf.device.type == dev.type:
        return buf[t_slice, h_slice]
    view = buf[t_slice, h_slice]
    out = torch.empty(view.shape, dtype=buf.dtype, device=dev)
    for i, t_idx in enumerate(range(*t_slice.indices(len(buf)))):
        out[i].copy_(buf[t_idx, h_slice], non_blocking=True)
    return out


def _store(buf: torch.Tensor, t_slice: slice, h_slice: slice, val: torch.Tensor) -> None:
    if buf.device.type == val.device.type:
        buf[t_slice, h_slice] = val
        return
    for i, t_idx in enumerate(range(*t_slice.indices(len(buf)))):
        buf[t_idx, h_slice].copy_(val[i], non_blocking=True)


def _memory_sizes(tokens: int, plane: int) -> tuple[float, float, float]:
    """(video_tokens_fp32_bytes, kv_bf16_bytes, one_temporal_window_kv_bytes)."""
    x_bytes = tokens * WIDTH * 4
    kv_bytes = tokens * KEY_HEADS * DIM * 4            # k + v, both BF16 (2 bytes each -> * 4)
    near_t = min(tokens, plane * BLOCK[0] * (2 * RADIUS[0] + 1))
    near_bytes = near_t * KEY_HEADS * DIM * 4
    return float(x_bytes), float(kv_bytes), float(near_bytes)


def execution_ways(tokens: int, plane: int, free_vram: float, row_width: int = 0) -> list[tuple[str, str, int, int]]:
    """Ordered list of ``(tokens_loc, kv_loc, col_batch, token_piece)`` from fastest that fits to leanest."""
    x_b, kv_b, near_b = _memory_sizes(tokens, plane)
    candidates: list[tuple[float, str, str]] = [
        (x_b + kv_b + near_b, "card", "card"),
        (kv_b + near_b, "cpu", "card"),
        (near_b, "cpu", "cpu"),
    ]
    if row_width > 0 and plane > LEARNED_PLANE:
        row_plane = min(plane, row_width * BLOCK[1] * (2 * RADIUS[1] + 1))
        row_near = _memory_sizes(tokens, row_plane)[2]
        candidates.append((2.0 * row_near + 0.3e9, "cpu", "rows"))
    fit = []
    for need, tok_loc, kv_loc in candidates:
        room = free_vram - LAYER_BYTES - NEAR_BYTES - SPARE_BYTES - need
        if room >= 0:
            col_batch, piece = (32, 16384) if room > 5e9 else (8, 4096)
            fit.append((tok_loc, kv_loc, col_batch, piece))
    # Always append an ultra-lean fallback so small GPUs still run instead of refusing.
    fallback_kv = "rows" if (row_width > 0 and plane > LEARNED_PLANE) else "cpu"
    if not fit or fit[-1][:2] != ("cpu", fallback_kv):
        fit.append(("cpu", fallback_kv, 2, 2048))
    return fit


def _ram_need(tokens: int, plane: int, free_vram: float, row_width: int = 0) -> float:
    tok_loc, kv_loc, _, _ = execution_ways(tokens, plane, free_vram, row_width)[0]
    if tok_loc == "card":
        return 0.0
    need = tokens * WIDTH * 4
    if kv_loc != "card":
        need += tokens * KEY_HEADS * DIM * 4
    return float(need)


def _split_time(length: int, plane: int, free_vram: float, free_ram: float,
                max_frames: int = 0, row_width: int = 0) -> list[tuple[int, int]]:
    """Split ``length`` latent frames into overlapping chunks aligned to ``BLOCK[0]``."""
    ram_cap = 0.75 * free_ram if (row_width and plane > LEARNED_PLANE) else 0.6 * free_ram

    def fits(n: int) -> bool:
        way = execution_ways(n * plane, plane, free_vram, row_width)[0]
        return way[0] == "card" or (n <= LONG_FRAMES and _ram_need(n * plane, plane, free_vram, row_width) < ram_cap)

    if max_frames <= 0 and fits(length):
        return [(0, length)]

    if max_frames > 0:
        size = max(MIN_FRAMES, -(-max_frames // BLOCK[0]) * BLOCK[0])
    else:
        steps = range(LONG_FRAMES, MIN_FRAMES - 1, -BLOCK[0])
        size = (
            next((n for n in steps if execution_ways(n * plane, plane, free_vram, row_width)[0][0] == "card"), None)
            or next((n for n in steps if fits(n)), MIN_FRAMES)
        )
    if size >= length:
        return [(0, length)]
    count = -(-(length - TIME_OVERLAP) // (size - TIME_OVERLAP))
    size = -(-(length + (count - 1) * TIME_OVERLAP) // (count * BLOCK[0])) * BLOCK[0]
    return [(a, min(length, a + size)) for a in range(0, length - TIME_OVERLAP, size - TIME_OVERLAP)]


def split_side(size: int, count: int, block: int = BLOCK[1], overlap: int | None = None) -> list[tuple[int, int]]:
    """Split one spatial axis into up to ``count`` block-aligned spans sharing ``overlap`` tokens."""
    ov = SIDE_OVERLAP if overlap is None else overlap
    if count <= 1 or size <= 2 * ov:
        return [(0, size)]
    span = max(2 * ov, -(-(size + (count - 1) * ov) // (count * block)) * block)
    return [(a, min(size, a + span)) for a in range(0, size - ov, span - ov)]


def blend_shares(spans: list[tuple[int, int]], edge: int = 0) -> list[torch.Tensor]:
    """Per-span 1D blending weights that sum to 1.0 everywhere, with ``edge`` outer overlap tokens zeroed."""
    out = []
    for i, (a, b) in enumerate(spans):
        w = torch.ones(b - a, dtype=torch.float32)
        if i > 0:
            n = spans[i - 1][1] - a
            if n > 0:
                eff = min(edge, max(0, (n - 1) // 2))
                w[:n] = ((torch.arange(n, dtype=torch.float32) + 0.5 - eff) / max(1, n - 2 * eff)).clamp(0.0, 1.0)
        if i + 1 < len(spans):
            n = b - spans[i + 1][0]
            if n > 0:
                eff = min(edge, max(0, (n - 1) // 2))
                fade = ((torch.arange(n, dtype=torch.float32) + 0.5 - eff) / max(1, n - 2 * eff)).clamp(0.0, 1.0)
                w[-n:] = 1.0 - fade
        out.append(w)
    return out


def plan_cuts(length: int, h: int, w: int, free_vram: float, free_ram: float,
              max_frames: int = 0, picture_parts: int = 0,
              overlap: int | None = None) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]]:
    """Plan ``(time_spans, row_spans, col_spans)`` for a ``(length, h, w)`` latent volume."""
    ov = SIDE_OVERLAP if overlap is None else overlap
    if picture_parts == 1:
        return _split_time(length, h * w, free_vram, free_ram, max_frames, w), [(0, h)], [(0, w)]

    layout = (1, 1)
    while True:
        rows = split_side(h, layout[0], BLOCK[1], ov)
        cols = split_side(w, layout[1], BLOCK[2], ov)
        tile_h, tile_w = rows[0][1], cols[0][1]
        plane = tile_h * tile_w
        time_spans = _split_time(length, plane, free_vram, free_ram, max_frames, tile_w)
        if picture_parts > 1:
            if len(rows) * len(cols) >= picture_parts or max(tile_h, tile_w) <= 2 * ov:
                return time_spans, rows, cols
        else:
            max_t = max(b - a for a, b in time_spans)
            tokens = plane * max_t
            ram_cap = 0.75 * free_ram if plane > LEARNED_PLANE else 0.6 * free_ram
            fits = (
                _ram_need(tokens, plane, free_vram, tile_w) < ram_cap
                and len(execution_ways(tokens, plane, free_vram, tile_w)) > 1
            )
            if h * w <= LEARNED_PLANE or fits or max(tile_h, tile_w) <= 2 * ov:
                return time_spans, rows, cols
        layout = (layout[0], layout[1] + 1) if tile_w >= tile_h else (layout[0] + 1, layout[1])


class _Work:
    """Grid-structured refiner state for one clip or tile, supporting GPU or RAM token/KV storage."""

    def __init__(
        self,
        latent: torch.Tensor,
        text: torch.Tensor,
        ends: dict,
        device,
        way: tuple[str, str, int, int],
        place: tuple[int, int, int, int] | None = None,
    ):
        tok_loc, kv_loc, col_batch, piece = way
        self.device = torch.device(device)
        self.col_batch = col_batch
        self.piece = piece
        self.by_rows = kv_loc == "rows"
        _, c, t, h, w = latent.shape
        self.size = (t, h, w)
        self.c = c

        vid_w = ends["pre_adapter.video_embedder.weight"].to(self.device).float()
        vid_b = ends["pre_adapter.video_embedder.bias"].to(self.device).float()
        txt_w = ends["pre_adapter.text_embedder.weight"].to(self.device).float()
        txt_b = ends["pre_adapter.text_embedder.bias"].to(self.device).float()

        self.video = _alloc_buffer((t, h, w, WIDTH), torch.float32, tok_loc, self.device)
        for i in range(t):
            frame = latent[0, :, i].movedim(0, -1).to(self.device).float()
            _store(self.video, slice(i, i + 1), slice(None), F.linear(frame, vid_w, vid_b)[None])
        self.text = F.linear(text.to(self.device).float(), txt_w, txt_b)

        kv_where = "card" if kv_loc == "card" else "cpu"
        self.k = _alloc_buffer((t, h, w, KEY_HEADS, DIM), torch.bfloat16, kv_where, self.device)
        self.v = _alloc_buffer((t, h, w, KEY_HEADS, DIM), torch.bfloat16, kv_where, self.device)

        bands = ends.get("pre_adapter.rope.bands")
        if bands is None:
            bands = 1.0 / 10000.0 ** (torch.arange(16, dtype=torch.float32, device=self.device) / 16)
        else:
            bands = bands.to(self.device).float()

        top, left, full_h, full_w = place or (0, 0, h, w)
        ax_t = torch.arange(t, device=self.device, dtype=torch.float32)
        ax_h = torch.arange(h, device=self.device, dtype=torch.float32) + top - (full_h - 1) / 2.0
        ax_w = torch.arange(w, device=self.device, dtype=torch.float32) + left - (full_w - 1) / 2.0
        self.angles = [ax[:, None] * bands for ax in (ax_t, ax_h, ax_w)]

        self.blocks = [_windows(n, b, r) for n, b, r in zip(self.size, BLOCK, RADIUS)]
        alike: dict[tuple[int, int], list[tuple[int, int, int, int]]] = defaultdict(list)
        for col in self.blocks[2]:
            alike[(col[1] - col[0], col[3] - col[2])].append(col)
        self.col_groups = [
            group[i:i + col_batch]
            for group in alike.values()
            for i in range(0, len(group), col_batch)
        ]

    def _cos_sin(self, t_slice: slice, h_slice: slice) -> tuple[torch.Tensor, torch.Tensor]:
        a, b, c = self.angles[0][t_slice], self.angles[1][h_slice], self.angles[2]
        shape = (len(a), len(b), len(c), -1)
        angle = torch.cat(
            (a[:, None, None].expand(shape), b[None, :, None].expand(shape), c[None, None].expand(shape)),
            dim=-1,
        )
        return angle.cos(), angle.sin()

    def run_layer(self, layer: Layer) -> None:
        t, h, w = self.size

        def make_kv(x: torch.Tensor, kind: int, cos=None, sin=None):
            h_in = layer.norm("attention.pre_norm", x, kind).bfloat16()
            kv_w = layer.part("attention.linear_qkv", kind)[WIDTH:]
            k, v = F.linear(h_in, kv_w).unflatten(-1, (2, KEY_HEADS, DIM)).unbind(-3)
            k = layer.norm("attention.k_norm", k, kind)
            if cos is not None:
                k = _turn(k, cos, sin)
            return k.bfloat16(), v

        def make_q_gate(x: torch.Tensor, kind: int, cos=None, sin=None):
            h_in = layer.norm("attention.pre_norm", x, kind).bfloat16()
            q_w = layer.part("attention.linear_qkv", kind)[:WIDTH]
            q = layer.norm("attention.q_norm", F.linear(h_in, q_w).unflatten(-1, (HEADS, DIM)), kind)
            if cos is not None:
                q = _turn(q, cos, sin)
            gate = torch.sigmoid(F.linear(h_in, layer.part("attention.linear_g", kind)).float())
            return q.bfloat16(), gate

        def proj_out(y: torch.Tensor, gate: torch.Tensor, kind: int) -> torch.Tensor:
            w_out = layer.part("attention.linear_proj", kind)
            return F.linear((y.float() * gate[..., None]).flatten(-2).bfloat16(), w_out).float()

        def feed(x: torch.Tensor, kind: int) -> torch.Tensor:
            up = layer.part("mlp.up_gate_proj", kind)
            down = layer.part("mlp.down_proj", kind)
            flat = x.reshape(-1, WIDTH)
            for s in range(0, len(flat), self.piece):
                e = min(s + self.piece, len(flat))
                h_mlp = F.linear(layer.norm("mlp.pre_norm", flat[s:e], kind).bfloat16(), up).float()
                gate, line = h_mlp[..., ::2].clamp(max=7.0), h_mlp[..., 1::2].clamp(-7.0, 7.0)
                flat[s:e] += F.linear((gate * torch.sigmoid(1.702 * gate) * (line + 1.0)).bfloat16(), down).float()
            return x

        # 1. Pre-compute all keys and values for this layer
        row_step = max(1, self.piece // max(1, w))
        for i in range(t):
            for j in range(0, h, row_step):
                at = (slice(i, i + 1), slice(j, min(h, j + row_step)))
                cos, sin = self._cos_sin(*at)
                k_blk, v_blk = make_kv(_fetch(self.video, *at, self.device), VIDEO, cos, sin)
                _store(self.k, *at, k_blk)
                _store(self.v, *at, v_blk)

        has_text = len(self.text) > 0
        if has_text:
            text_k, text_v = make_kv(self.text, TEXT)
        else:
            text_k = text_v = None

        # 2. Local 5x5x5 block attention + MLP for video blocks
        for t0, t1, kv_t0, kv_t1 in self.blocks[0]:
            near = None if self.by_rows else (
                self.k[kv_t0:kv_t1].to(self.device),
                self.v[kv_t0:kv_t1].to(self.device),
            )
            held: dict[int, tuple[torch.Tensor, torch.Tensor]] = {}
            for h0, h1, kv_h0, kv_h1 in self.blocks[1]:
                if self.by_rows:
                    near = None
                    held = {
                        r: held.get(r) or (
                            _fetch(self.k, slice(kv_t0, kv_t1), slice(r, min(r + BLOCK[1], kv_h1)), self.device),
                            _fetch(self.v, slice(kv_t0, kv_t1), slice(r, min(r + BLOCK[1], kv_h1)), self.device),
                        )
                        for r in range(kv_h0, kv_h1, BLOCK[1])
                    }
                    near = (
                        torch.cat([pair[0] for pair in held.values()], dim=1),
                        torch.cat([pair[1] for pair in held.values()], dim=1),
                    )
                    row_lo, row_hi = 0, kv_h1 - kv_h0
                else:
                    row_lo, row_hi = kv_h0, kv_h1

                at = (slice(t0, t1), slice(h0, h1))
                x_blk = _fetch(self.video, *at, self.device)
                cos, sin = self._cos_sin(*at)
                q_blk, gate_blk = make_q_gate(x_blk, VIDEO, cos, sin)
                y_blk = torch.empty_like(q_blk)

                for cols in self.col_groups:
                    q_stack = torch.stack([q_blk[:, :, c0:c1].flatten(0, 2) for c0, c1, _, _ in cols])
                    n_grp, m_tok = q_stack.shape[:2]
                    q_sdpa = q_stack.view(n_grp, m_tok, KEY_HEADS, 4, DIM).transpose(1, 2).flatten(2, 3)

                    k_list, v_list = [], []
                    for _, _, kv_c0, kv_c1 in cols:
                        k_loc = near[0][:, row_lo:row_hi, kv_c0:kv_c1].flatten(0, 2)
                        v_loc = near[1][:, row_lo:row_hi, kv_c0:kv_c1].flatten(0, 2)
                        if has_text:
                            k_loc = torch.cat((k_loc, text_k), dim=0)
                            v_loc = torch.cat((v_loc, text_v), dim=0)
                        k_list.append(k_loc)
                        v_list.append(v_loc)
                    k_sdpa = torch.stack(k_list).transpose(1, 2)
                    v_sdpa = torch.stack(v_list).transpose(1, 2)

                    got = F.scaled_dot_product_attention(q_sdpa, k_sdpa, v_sdpa)
                    got = got.view(n_grp, KEY_HEADS, m_tok, 4, DIM).transpose(1, 2).flatten(2, 3)
                    for (c0, c1, _, _), one in zip(cols, got):
                        y_blk[:, :, c0:c1] = one.view(t1 - t0, h1 - h0, c1 - c0, HEADS, DIM)
                    del q_stack, q_sdpa, k_list, v_list, k_sdpa, v_sdpa, got

                x_blk = x_blk + proj_out(y_blk, gate_blk, VIDEO)
                _store(self.video, *at, feed(x_blk, VIDEO))
                del x_blk, q_blk, gate_blk, y_blk
            del near, held

        # 3. Text attends to all video tokens + text (streamed per KV head to minimize VRAM)
        if has_text:
            if self.k.device.type == "cpu" and self.device.type == "cuda":
                torch.cuda.synchronize(self.device)
            q_txt, gate_txt = make_q_gate(self.text, TEXT)
            q_txt = q_txt.view(len(self.text), KEY_HEADS, 4, DIM)
            y_parts = []
            for s in range(KEY_HEADS):
                k_h = torch.cat((self.k[..., s, :].flatten(0, 2).to(self.device), text_k[:, s]), dim=0)
                v_h = torch.cat((self.v[..., s, :].flatten(0, 2).to(self.device), text_v[:, s]), dim=0)
                q_h = q_txt[:, s].flatten(0, 1)[None, None]
                y_h = F.scaled_dot_product_attention(q_h, k_h[None, None], v_h[None, None]).view(len(self.text), 4, DIM)
                y_parts.append(y_h)
            y_txt = torch.cat(y_parts, dim=1)
            self.text = feed(self.text + proj_out(y_txt, gate_txt, TEXT), TEXT)

    def finalize(self, ends: dict) -> torch.Tensor:
        if self.video.device.type == "cpu" and self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
        norm_w = ends["post_adapter.final_norm_video.weight"].to(self.device).float() + 1.0
        last_w = ends["post_adapter.final_linear_video.weight"].to(self.device).float()
        t, h, w = self.size
        out = torch.empty((1, self.c, t, h, w), dtype=torch.float32, device="cpu")
        for i in range(t):
            y = self.video[i].to(self.device).float()
            y = y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + 1e-6) * norm_w
            out[0, :, i] = F.linear(y, last_w).movedim(-1, 0).cpu()
        return out


@torch.inference_mode()
def predict_tile(
    latent: torch.Tensor,
    text: torch.Tensor,
    ends: dict,
    layer,
    device="cuda",
    way: tuple[str, str, int, int] | None = None,
    tick=None,
    place: tuple[int, int, int, int] | None = None,
) -> torch.Tensor:
    """Predict refiner residual for one ``[1, 48, T, H, W]`` tile using the specified memory ``way``."""
    dev = torch.device(device)
    _, _, t, h, w = latent.shape
    if way is None:
        way = execution_ways(t * h * w, h * w, _free_vram_bytes(dev), w)[0]
    work = _Work(latent, text, ends, dev, way, place=place)
    for i in range(LAYERS):
        lw = layer(i)
        work.run_layer(Layer(lw, i))
        del lw
        if tick is not None:
            tick(i)
    out = work.finalize(ends)
    del work
    return out


@torch.inference_mode()
def predict(latent, text, ends: dict, layer, budget: int = 1 << 18, tick=None, dtype=None):
    """The refiner's direction for one latent [1, 48, T, H, W]. ``layer(i)`` gives the weights of layer i.

    The running sum is kept in float32 as in the official code, or in bfloat16 when the clip would not fit otherwise."""
    _, c, t, h, w = latent.shape
    blocks = Blocks(t, h, w, latent.device)
    video = t * h * w
    words = F.linear(text.float(), ends["pre_adapter.text_embedder.weight"].float(),
                     ends["pre_adapter.text_embedder.bias"].float())
    if dtype is None:
        dtype = torch.float32
        if latent.is_cuda:
            held = torch.cuda.memory_reserved(latent.device) - torch.cuda.memory_allocated(latent.device)
            free = torch.cuda.mem_get_info(latent.device)[0] + held
            # the sum, one layer's keys and values, and 3.5 GB for a layer's weights and the work itself
            if (video + len(words)) * (WIDTH * 4 + KEY_HEADS * DIM * 4) + 3.5e9 > free:
                dtype = torch.bfloat16
    x = torch.empty(video + len(words), WIDTH, device=latent.device, dtype=dtype)
    x[video:] = words.to(dtype)
    flat = latent[0].reshape(c, -1).T
    into, bias = ends["pre_adapter.video_embedder.weight"].float(), ends["pre_adapter.video_embedder.bias"].float()
    for s in range(0, video, 65536):
        x[s:min(s + 65536, video)] = F.linear(flat[blocks.order[s:s + 65536]].float(), into, bias).to(dtype)
    cos, sin = positions(t, h, w, blocks, len(words), latent.device)
    for i in range(LAYERS):
        x = Layer(layer(i), i)(x, video, cos, sin, blocks, budget)
        if tick:
            tick(i)
    norm, last = ends["post_adapter.final_norm_video.weight"].float() + 1, ends["post_adapter.final_linear_video.weight"].float()
    out = torch.empty(video, c, device=x.device)
    for s in range(0, video, 65536):
        y = x[s:min(s + 65536, video)].float()
        out[s:s + len(y)] = F.linear(y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + 1e-6) * norm, last)
    return out[blocks.back].T.reshape(1, c, t, h, w)


# --- the files, and the whole stage -----------------------------------------------------------


def _files(path: str):
    from pathlib import Path

    p = Path(path)
    index = p / "model.safetensors.index.json"
    if p.is_dir() and index.exists():   # only the shards, when a single file lies next to them
        import json
        found = [p / name for name in sorted(set(json.loads(index.read_text())["weight_map"].values()))]
    else:
        found = sorted(p.glob("*.safetensors")) if p.is_dir() else [p]
    if not found:
        raise FileNotFoundError(f"No .safetensors file of the MAGI-2 refiner in {p}")
    return found


def load(path: str, adapter: str = "", device="cuda"):
    """Keep INT8 projections packed in host memory until their layer runs."""
    import json
    from . import refiner_quant as quant
    from safetensors import safe_open

    low = {}
    if adapter:
        if str(adapter).endswith(".safetensors"):
            from safetensors.torch import load_file
            low = load_file(str(adapter))
        else:
            low = torch.load(str(adapter), map_location="cpu", weights_only=True, mmap=True)
    layers, ends, used = [{} for _ in range(LAYERS)], {}, 0
    is_cuda = torch.device(device).type == "cuda"
    can_pin = is_cuda and _free_ram_bytes() > 20e9

    def host(t):
        if can_pin:
            try:
                return t.pin_memory()
            except (RuntimeError, MemoryError, OSError):
                pass
        return t.clone()

    for file in _files(path):
        with safe_open(str(file), "pt") as f:
            meta = f.metadata() or {}
            fmt = meta.get("magi2_refiner")
            if fmt and fmt != quant.FORMAT:
                raise ValueError(f"Unknown refiner format: {fmt}")
            widths = json.loads(meta["original_widths"]) if fmt else {}
            keys = set(f.keys())
            if fmt and (not widths or any(k not in keys or k + quant.SCALE not in keys for k in widths)):
                raise ValueError("Incomplete INT8 ConvRot refiner")
            for name in f.keys():
                if name.endswith(quant.SCALE):
                    if name.removesuffix(quant.SCALE) not in widths:
                        raise ValueError(f"Unexpected ConvRot scale: {name}")
                    continue
                x = f.get_tensor(name)
                a = low.get(name.removesuffix(".weight") + ".lora_A.student_low")
                factors = None
                if a is not None:
                    b = low[name.removesuffix(".weight") + ".lora_B.student_low"]
                    factors = (a, b)
                    used += 1
                if name in widths:
                    if not name.startswith("block.layers."):
                        raise ValueError(f"Unexpected quantized tensor: {name}")
                    x = quant.PackedWeight(host(x), host(f.get_tensor(name + quant.SCALE)), widths[name], factors)
                elif x.dtype == torch.int8:
                    raise ValueError(f"Missing ConvRot metadata for {name}")
                elif factors is not None:
                    y = x.to(device).float()
                    y += (b.to(device).float() @ a.to(device).float()).reshape(y.shape)
                    x = y.to(x.dtype).cpu()
                if name.startswith("block.layers."):
                    i, rest = name[len("block.layers."):].split(".", 1)
                    if rest in layers[int(i)]:
                        raise ValueError("Multiple refiner checkpoints in one folder. Select a single file.")
                    layers[int(i)][rest] = x if name in widths else host(x)
                else:
                    ends[name] = x.to(device)
    if low and used != len(low) // 2:
        raise ValueError(f"The LoRA does not fit this refiner: {used} of {len(low) // 2} parts were used")
    if not all(layers) or "post_adapter.final_linear_video.weight" not in ends:
        raise ValueError("These are not the weights of the MAGI-2 refiner")
    return layers, ends


def _run_tile_with_fallback(
    tile: torch.Tensor,
    words: torch.Tensor,
    ends: dict,
    get_layer,
    device,
    free_vram: float,
    tick=None,
    place: tuple[int, int, int, int] | None = None,
    say=None,
) -> torch.Tensor:
    dev = torch.device(device)
    _, _, t, h, w = tile.shape
    ways = execution_ways(t * h * w, h * w, free_vram, w)
    for idx, way in enumerate(ways):
        try:
            return predict_tile(tile, words, ends, get_layer, dev, way=way, tick=tick, place=place)
        except (torch.OutOfMemoryError, MemoryError):
            if idx + 1 == len(ways):
                raise RefinerMemoryError(
                    "Not enough GPU or host memory for this refiner tile. "
                    "Increase picture_parts or lower seconds_at_once."
                ) from None
        gc.collect()
        if dev.type == "cuda":
            torch.cuda.empty_cache()
        if say:
            say(f"[MAGI2-Refiner] Retrying tile with leaner memory mode ({ways[idx + 1][0]}/{ways[idx + 1][1]})...")
    raise RefinerMemoryError("Exhausted all refiner memory modes.")


def refine(
    samples: dict,
    text,
    weights,
    width: int,
    height: int,
    seed: int,
    device="cuda",
    tick=None,
    noise: int = 220,
    seconds_at_once: float = 0.0,
    picture_parts: int = 0,
    free_vram: float | None = None,
    free_ram: float | None = None,
    progress=None,
    say=None,
) -> dict:
    """One step: a finished clip becomes larger and/or doubles FPS (e.g. 12.5 -> 25 fps). Sound is kept as-is."""
    layers, ends = weights
    dev = torch.device(device)
    out_fps = float(samples["fps"]) * 2.0
    max_frames = max(0, int(round(float(seconds_at_once) * out_fps / 4.0))) if seconds_at_once and seconds_at_once > 0 else 0
    avail_vram = _free_vram_bytes(dev) if free_vram is None else float(free_vram)
    avail_ram = _free_ram_bytes() if free_ram is None else float(free_ram)

    get = lambda i: {k: v.to(dev, non_blocking=True) for k, v in layers[i].items()}
    out = []
    for n, clip in enumerate(samples.get("video_lats") or [samples["video_lat"]]):
        # Generate full-frame noise on CPU once so overlapping tiles share identical noise in overlap zones.
        gen = torch.Generator("cpu").manual_seed((int(seed) + n) % (2**63))
        x = enlarge(clip.reshape(1, *clip.shape[-4:]).cpu(), height // 16, width // 16, gen, noise)
        _, _, t, h, w = x.shape
        words = text[min(n, len(text) - 1)].reshape(-1, text[min(n, len(text) - 1)].shape[-1])

        t_spans, h_spans, w_spans = plan_cuts(t, h, w, avail_vram, avail_ram, max_frames, int(picture_parts))
        while True:
            t_shares = blend_shares(t_spans, edge=0)
            h_shares = blend_shares(h_spans, edge=SIDE_EDGE)
            w_shares = blend_shares(w_spans, edge=SIDE_EDGE)
            todo = [
                (ts, tw, hs, hw, ws, ww)
                for ts, tw in zip(t_spans, t_shares)
                for hs, hw in zip(h_spans, h_shares)
                for ws, ww in zip(w_spans, w_shares)
            ]
            if say and (len(t_spans) > 1 or len(h_spans) * len(w_spans) > 1):
                say(
                    f"[MAGI2-Refiner] Tiled pass: {len(t_spans)} time chunk(s) x "
                    f"{len(h_spans)}x{len(w_spans)} spatial tile(s) ({len(todo)} total)"
                )
            acc = x.clone()
            total_steps = LAYERS * len(todo)
            try:
                for idx, ((t0, t1), wt, (h0, h1), wh, (w0, w1), ww) in enumerate(todo):
                    def _step_tick(layer_i, tile_i=idx):
                        if progress is not None:
                            progress(tile_i * LAYERS + layer_i + 1, total_steps)
                        elif tick is not None:
                            tick(layer_i)

                    tile = x[:, :, t0:t1, h0:h1, w0:w1]
                    pred = _run_tile_with_fallback(
                        tile, words, ends, get, dev, avail_vram,
                        tick=_step_tick, place=(h0, w0, h, w), say=say,
                    )
                    weight_3d = wt[None, None, :, None, None] * wh[None, None, None, :, None] * ww[None, None, None, None, :]
                    acc[:, :, t0:t1, h0:h1, w0:w1] -= pred * weight_3d
                break
            except RefinerMemoryError:
                cur_parts = len(h_spans) * len(w_spans)
                next_plan = plan_cuts(t, h, w, avail_vram, avail_ram, max_frames, cur_parts + 1)
                if len(next_plan[1]) * len(next_plan[2]) <= cur_parts:
                    raise
                t_spans, h_spans, w_spans = next_plan
                if say:
                    say(f"[MAGI2-Refiner] Splitting into {len(h_spans) * len(w_spans)} spatial tiles after OOM...")

        if not acc.isfinite().all():
            raise RuntimeError("MAGI-2 Refiner produced non-finite values. Check that the refiner weights and LoRA match.")
        out.append(acc.reshape(*clip.shape[:-4], *acc.shape[1:]).float().cpu())

    return {
        **samples,
        "video_lat": out[0],
        "video_lats": out,
        "fps": out_fps,
        "width": width,
        "height": height,
    }


# --- finding the files ------------------------------------------------------------------------

DEFAULT_MODEL, DEFAULT_ADAPTER = "magi2_refiner", "magi2_refiner_distill_1step_lora.safetensors"


def _found(kinds: tuple = ("diffusion_models", "magi2", "loras")) -> dict:
    from .paths import _folder_roots

    found = {}
    for root in _folder_roots(kinds):
        for p in sorted(root.glob("*refiner*")) + sorted(root.glob("*/*refiner*")) + sorted(root.glob("adapters.pt")):
            if p.is_dir() and not any(p.glob("*.safetensors")):
                for q in p.glob("*.pt"):
                    found.setdefault(q.relative_to(root).as_posix(), q)
            elif p.is_dir() and any(p.glob("*refiner*.safetensors")):
                # A download folder may hold both single files, and the original shards next to them.
                for q in sorted(p.glob("*refiner*.safetensors")):
                    found.setdefault(q.relative_to(root).as_posix(), q)
                if (p / "model.safetensors.index.json").exists():
                    found.setdefault(p.relative_to(root).as_posix(), p)
            elif p.is_dir() or p.suffix in (".safetensors", ".pt"):
                found.setdefault(p.relative_to(root).as_posix(), p)
    return found


def _is_adapter(name: str) -> bool:
    return name.endswith(".pt") or "adapter" in name or "1step" in name


def choices(adapter: bool) -> list[str]:
    # the loras folder may hold refiner LoRAs of other models: those are not the refiner itself
    found = _found() if adapter else _found(("diffusion_models", "magi2"))
    names = [n for n in found if _is_adapter(n) == adapter]
    return names or [DEFAULT_ADAPTER if adapter else DEFAULT_MODEL]


def where(name: str) -> str:
    p = _found().get(name)
    if p is None:
        raise FileNotFoundError(
            f"{name} was not found. Download magi2_refiner_int8_convrot.safetensors (7 GB) or magi2_refiner_bf16.safetensors "
            "(13.5 GB) from https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI/tree/main/magi2_refiner into "
            f"models/diffusion_models/{DEFAULT_MODEL}. Its one-step LoRA is loras/{DEFAULT_ADAPTER} in the same repository, "
            "to put in models/loras.")
    return str(p)
