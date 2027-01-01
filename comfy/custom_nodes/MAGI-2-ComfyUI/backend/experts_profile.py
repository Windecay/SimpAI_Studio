"""Experts profiles: which neurons of the experts work more in one style than in another, and by how much.

Nothing is removed from the model and nothing is converted. While a video is made, the neurons that work more in the
style get more strength and the others less, only for the picture (sound and text stay as they are).

A file keeps one of five levels per neuron, always in the order of the original MAGI-2. A model may keep its experts in
another order, or have fewer of them: ``expert_order`` finds out which is which.

A model format needs one thing: call ``rows`` of the profile with the hidden values, between the two matrices of an expert.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path

import torch
from torch import Tensor

FORMAT = "magi2_experts_profile_v1"
LEVELS = 5
STEP = 1.5  # between two levels, in the logarithm of (work in the style / work in the other one)
ROWS = 16384  # tokens at a time: little memory on the card
IDS_FILE = Path(__file__).resolve().parent / "native" / "expert_ids.safetensors"
ROUTER = "moe_mlp.router.weight"
ORIGINAL_EXPERTS = 256  # per head
COLUMNS = 8  # of the router, enough to know an expert


def _router_weights(model_path: str | Path):
    """{layer: a function that reads some columns of the router [heads * experts, columns]} of any MAGI-2 model."""
    from .pread_safetensors import PreadSafetensors

    path = Path(model_path)
    index = path / "model.safetensors.index.json"
    if path.is_file():
        files = [path]
    elif index.is_file():
        files = sorted({path / name for key, name in json.loads(index.read_text())["weight_map"].items() if key.endswith(ROUTER)})
    else:
        files = sorted(path.glob("*.safetensors"))
    found = {}
    for file in files:
        with PreadSafetensors(file, direct_io=False) as f:
            for key in f.keys():
                if key.endswith(ROUTER) and "layers." in key:
                    found[int(key.split("layers.")[1].split(".")[0])] = (file, key)

    def read(li: int) -> Tensor:
        file, key = found[li]
        with PreadSafetensors(file, direct_io=False) as f:
            # The reader releases its read-only mapping on exit, even for float32 routers.
            return f.read_tensor(key)[:, :COLUMNS].to(dtype=torch.float32, copy=True)

    return sorted(found), read


def expert_order(model_path: str | Path) -> dict[int, Tensor] | None:
    """{layer: [head, place in this model] -> place in the original model}, or None when every expert is where it was.

    Every expert has its own row in the router, and no quantization changes it much. The rows of the original model are
    in ``IDS_FILE``: the nearest one says which expert it is. So a model may keep its experts in any order."""
    from safetensors.torch import load_file

    ids = load_file(str(IDS_FILE))["ids"].float()  # [layer - 2, head, expert, columns]
    layers, read = _router_weights(model_path)
    if not layers:
        raise ValueError(f"Experts profiles do not work with {Path(model_path).name}: it has no router of MAGI-2.")

    def find(li: int) -> Tensor:
        known = ids[li - 2]
        rows = read(li).view(known.shape[0], -1, COLUMNS)
        if rows.shape[1] == known.shape[1] and torch.allclose(rows, known, rtol=2e-3, atol=1e-6):
            return torch.arange(known.shape[1]).expand(known.shape[0], -1)
        places = torch.cdist(rows, known).argmin(-1)
        if any(len(head.unique()) != len(head) for head in places):
            raise ValueError(f"Experts profiles do not work with {Path(model_path).name}: its experts are not those of MAGI-2.")
        return places

    def moved(places: Tensor) -> bool:
        return not torch.equal(places, torch.arange(ids.shape[2]).expand(ids.shape[1], -1))

    if not any(moved(find(li)) for li in {layers[0], layers[len(layers) // 2], layers[-1]}):
        return None
    return {li: find(li) for li in layers}


def pack_levels(levels: Tensor) -> Tensor:
    """uint8 levels 0..4 -> compressed bytes (three levels in one byte, then zlib)."""
    flat = levels.flatten().cpu()
    flat = torch.cat([flat, flat.new_zeros(-flat.numel() % 3)]).view(-1, 3)
    packed = flat[:, 0] + flat[:, 1] * LEVELS + flat[:, 2] * LEVELS**2
    return torch.frombuffer(bytearray(zlib.compress(packed.numpy().tobytes(), 6)), dtype=torch.uint8)


def unpack_levels(data: Tensor, shape: tuple[int, ...]) -> Tensor:
    packed = torch.frombuffer(bytearray(zlib.decompress(data.numpy().tobytes())), dtype=torch.uint8)
    flat = torch.stack([packed % LEVELS, packed // LEVELS % LEVELS, packed // LEVELS**2], 1).flatten()
    return flat[: torch.Size(shape).numel()].view(shape)


def compare(style: Tensor, base: Tensor) -> tuple[Tensor, Tensor]:
    """Work of every neuron of one head [experts, neurons] in both styles -> (levels, share of the work per level)."""
    style, base = (work.float() / work.float().sum().clamp_min(1e-30) for work in (style, base))
    even = 0.05 / style.numel()  # neurons that hardly work say nothing about the style
    levels = ((style + even) / (base + even)).log().div_(STEP).round_().clamp_(-2, 2).add_(2).to(torch.uint8)
    work = (style + base).flatten() / 2
    return levels, torch.zeros(LEVELS, device=work.device).index_add_(0, levels.flatten().long(), work)


def gains(strength: float, device=None) -> Tensor:
    """The strength of each level. Neurons that work the same in both looks keep theirs."""
    level = (torch.arange(LEVELS, device=device) - LEVELS // 2) * STEP
    return (level * strength * 0.5).exp().clamp(0.35, 2.5)


def experts_of(counts: list[int], device) -> Tensor:
    """The expert of every row, for rows that are sorted by expert."""
    return torch.repeat_interleave(torch.arange(len(counts), device=device), torch.tensor(counts, device=device))


class ExpertsProfile:
    """Gives the neurons of a profile more or less strength."""

    def __init__(self, path: str | Path, strength: float, first_step: int = 1, last_step: int = 0) -> None:
        from safetensors import safe_open

        self.path, self.strength = Path(path), float(strength)
        self.first_step, self.last_step = int(first_step), int(last_step)  # last 0 = to the end
        with safe_open(str(self.path), framework="pt") as f:
            meta = f.metadata() or {}
            if meta.get("format") != FORMAT:
                raise ValueError(f"{self.path.name} is not a MAGI-2 experts profile.")
            self.info = json.loads(meta["info"])
            self.data = {key: f.get_tensor(key) for key in f.keys()}
        self.label = f"{self.path.name}:{self.path.stat().st_mtime_ns}:{self.strength:g}:{self.first_step}-{self.last_step}"
        self.shape = tuple(self.info["shape"])  # heads, experts, neurons
        self._levels = self._gains = None
        self._energy: dict[tuple[int, int], Tensor] = {}  # (clip, head) -> before and after, for every token
        self._ready: dict[int, Tensor] = {}  # the levels of every layer, in the order of this model
        self._order = None

    def summary(self) -> str:
        """For the panel."""
        return f"{self.path.stem} ({self.strength:g})"

    @property
    def order(self) -> dict[int, Tensor] | None:
        """See ``expert_order``."""
        return self._order

    @order.setter
    def order(self, order: dict[int, Tensor] | None) -> None:
        self._order = order
        self._ready.clear()

    def works_in(self, step: int) -> bool:
        """``step`` counts from 0."""
        return self.first_step <= step + 1 and (not self.last_step or step + 1 <= self.last_step)

    def begin_layer(self, li: int, device, num_experts: int, d_expert: int) -> None:
        places = None if self.order is None else self.order[li]
        if (num_experts if places is None else self.shape[1], d_expert) != self.shape[1:]:
            raise ValueError(
                f"The profile {self.path.name} is for experts of {self.shape[2]} neurons, this model has {num_experts} experts of "
                f"{d_expert}. A model with neurons removed cannot use it."
            )
        if f"levels.{li}" not in self.data:
            raise ValueError(f"The profile {self.path.name} has nothing for layer {li} of this model.")
        if li not in self._ready:  # 300 MB of RAM for the whole model; unpacking again in every step costs more than using it
            levels = unpack_levels(self.data[f"levels.{li}"], self.shape)
            if places is not None:
                levels = torch.stack([one[at] for one, at in zip(levels, places)])
            self._ready[li] = levels
        self._levels = self._ready[li].to(device)
        self._gains = gains(self.strength, device)
        self._energy.clear()

    def end_layer(self) -> None:
        self._levels = self._gains = None
        self._energy.clear()

    def hidden(self, hid: Tensor, head: int, first: int, counts: list[int], tokens: Tensor, weights: Tensor, w_down: Tensor,
               pictures: int, total: int) -> None:
        """Changes ``hid`` [rows, neurons]. ``first`` is the first expert, rows are sorted by expert."""
        self.rows(hid, head, experts_of(counts, hid.device) + first, tokens, pictures, weights, total)

    def rows(self, hid: Tensor, head: int, experts: Tensor, tokens: Tensor, pictures: int, weights: Tensor, total: int,
             clip: int = 0, **_) -> None:
        """The same for rows in any order. ``experts``: the expert of every row. ``total``: how many tokens the clip has.

        ``finish`` must follow when all experts of the head are done."""
        table = self._gains[self._levels[head].long()]
        if (clip, head) not in self._energy:
            self._energy[clip, head] = torch.zeros(2, total, device=hid.device)
        before, after = self._energy[clip, head]
        for lo in range(0, hid.shape[0], ROWS):
            part = slice(lo, lo + ROWS)
            gain = table[experts[part]]
            gain.masked_fill_((tokens[part] >= pictures)[:, None], 1.0)
            old = hid[part].float()
            new = old * gain
            weight = weights[part].float()
            before.index_add_(0, tokens[part], (weight * old.norm(dim=1)).square())
            after.index_add_(0, tokens[part], (weight * new.norm(dim=1)).square())
            hid[part] = new.to(hid.dtype)

    def finish(self, out, head: int, clip: int = 0) -> None:
        """Gives every token of ``out`` [tokens, width], the sum of its experts, the energy it had without the profile.

        The experts of a token may share the work in another way, which carries about half of a style. Its total must not change:
        a token that gets more or less than its neighbours damages fine texture."""
        energy = self._energy.pop((clip, head), None)
        if energy is None:
            return
        before, after = energy
        scale = torch.where(after > 0, (before / after.clamp_min(1e-30)).sqrt(), torch.ones_like(after)).to(out.device)
        for lo in range(0, out.shape[0], ROWS):
            part = slice(lo, lo + ROWS)
            out[part] = (out[part].float() * scale[part, None]).to(out.dtype)


class ProfileRecorder:
    """Measures the work of every neuron in two groups of clips, for the picture only. Changes nothing."""

    order = None  # see ``expert_order``

    def summary(self) -> str:
        """For the panel."""
        return "making a profile"

    def works_in(self, step: int) -> bool:
        return True

    def __init__(self, groups: list[int]) -> None:
        self.groups = groups  # per clip: 1 = the style, 0 = the other one
        self.work: dict[int, Tensor] = {}
        self._card = None
        self.on_layer = None  # called with what was learned about a layer so far
        self.clean: list[Tensor] | None = None  # the finished latent of every clip, to learn from videos that exist

    def begin_layer(self, li: int, device, num_experts: int, d_expert: int, heads: int = 16) -> None:
        self._li, self._head = li, None
        if li not in self.work:
            self.work[li] = torch.zeros(heads, 2, num_experts, d_expert)
        self._card = torch.zeros(2 * num_experts, d_expert, device=device)

    def _put_away(self) -> None:
        if self._head is not None:
            self.work[self._li][self._head] += self._card.view(2, -1, self._card.shape[1]).cpu()
            self._card.zero_()

    def end_layer(self) -> None:
        self._put_away()
        if self._head is not None and self.on_layer is not None:
            self.on_layer({"layer": self._li, **self.learned(self._li, self._card.device)})
        self._head = self._card = None

    def learned(self, li: int, device) -> dict[str, float]:
        """The share of the work that neurons which prefer the style do in this layer, and those which prefer the other look."""
        work = torch.stack([compare(both[1].to(device), both[0].to(device))[1] for both in self.work[li]]).mean(0).tolist()
        return {"style": round(sum(work[LEVELS // 2 + 1 :]), 4), "other": round(sum(work[: LEVELS // 2]), 4)}

    def hidden(self, hid: Tensor, head: int, first: int, counts: list[int], tokens: Tensor, weights: Tensor, w_down: Tensor,
               pictures: int, total: int = 0, group: Tensor | None = None) -> None:
        self.rows(hid, head, experts_of(counts, hid.device) + first, tokens, pictures, weights=weights, group=group,
                  down=lambda: (range(first, first + len(counts)), w_down))

    def rows(self, hid: Tensor, head: int, experts: Tensor, tokens: Tensor, pictures: int, weights: Tensor, down,
             group: Tensor) -> None:
        """``down()``: some experts and their W_down [experts, d, neurons]. ``experts``: the expert of every row, one of those."""
        if head != self._head:
            self._put_away()
            self._head = head
        some, w_down = down()
        total = self._card.shape[0] // 2
        some = torch.tensor(list(some), device=hid.device)
        out = torch.zeros(total, hid.shape[1], device=hid.device)  # how much a neuron adds to the result
        for lo in range(0, len(some), 32):
            out[some[lo : lo + 32]] = w_down[lo : lo + 32].float().square().sum(1)
        work = torch.zeros(2 * total, hid.shape[1], device=hid.device)
        for lo in range(0, hid.shape[0], ROWS):
            part = slice(lo, lo + ROWS)
            at = (tokens[part] < pictures).nonzero().flatten()
            if at.numel():
                rows = group[tokens[part][at]] * total + experts[part][at]
                work.index_add_(0, rows, (hid[part][at].float() * weights[part][at, None]).square_())
        self._card += work * out.repeat(2, 1)

    def save(self, path: str | Path, info: dict) -> Path:
        from safetensors.torch import save_file

        device = "cuda" if torch.cuda.is_available() else "cpu"
        data, shape = {}, None
        for li, work in sorted(self.work.items()):
            if self.order is not None:  # back to the order of the original model
                full = work.new_zeros(work.shape[0], 2, ORIGINAL_EXPERTS, work.shape[3])
                for one, mine, places in zip(full, work, self.order[li]):
                    one[:, places] = mine
                work = full
            heads = [compare(both[1].to(device), both[0].to(device)) for both in work]
            data[f"levels.{li}"] = pack_levels(torch.stack([levels for levels, _ in heads]))
            data[f"work.{li}"] = torch.stack([share for _, share in heads]).cpu()
            shape = [work.shape[0], work.shape[2], work.shape[3]]
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        save_file(data, str(part), metadata={"format": FORMAT, "info": json.dumps({**info, "shape": shape})})
        part.replace(path)
        return path


def read_scenes(text: str, file: str = "") -> list[str]:
    """The scenes of the text field, or of a .txt file when there is one.

    Scenes are separated by a line with ---. Without such a line, every line is one scene."""
    file = file.strip().strip('"')
    if file:
        path = Path(file).expanduser()
        if path.suffix.lower() != ".txt":
            raise ValueError(f"scenes_file must be a .txt file: {path}")
        if not path.is_file():
            raise FileNotFoundError(f"scenes_file was not found: {path}")
        text = path.read_text(encoding="utf-8-sig")
    lines = [line.strip() for line in text.splitlines()]
    if "---" not in lines:
        return [line for line in lines if line]
    scenes = [[]]
    for line in lines:
        if line == "---":
            scenes.append([])
        elif line:
            scenes[-1].append(line)
    return [" ".join(scene) for scene in scenes if scene]


def picture_groups(sizes: list[int], rows: list[tuple[int, int, int]] | None, groups: list[int], device) -> Tensor:
    """The group of every picture token. ``rows``: (clip, first row, rows) of joined clips, sorted by kind, then clip."""
    if rows is None:
        return torch.full((sizes[0],), groups[0], device=device)
    out, at = torch.zeros(sizes[0], dtype=torch.long), 0
    for clip, _, n in rows:
        if at >= sizes[0]:
            break
        out[at : at + n] = groups[clip]
        at += n
    return out.to(device)
