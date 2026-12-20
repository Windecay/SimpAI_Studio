"""This package's read against the code the adapter was trained and evaluated with (snapref_moss.moss_patch of the
P0 checkout, wiring TA), on that checkout's own fake MOSS: the same weights, the same inputs, the same output.

Needs the training-side checkout; skipped without it. Point SNAPREF_MOSS_P0 at it, or keep it at
../experiments/moss-p0-ta next to this package."""
import importlib
import importlib.util
import math
import os
import pathlib
import sys

import pytest
import torch

from fake_moss import DIM, FFN, HEADS, LAYERS, RANK, adapter_state, write_adapter

HERE = pathlib.Path(__file__).resolve()
P0 = pathlib.Path(os.environ.get("SNAPREF_MOSS_P0") or HERE.parents[2] / "experiments" / "moss-p0-ta")
pytestmark = pytest.mark.skipif(not (P0 / "snapref_moss" / "moss_patch.py").is_file(), reason=f"no training-side checkout at {P0}")

RT = importlib.import_module("srm.core.runtime")
AD = importlib.import_module("srm.core.adapter")
D64 = torch.float64
TIGHT = dict(atol=1e-12, rtol=0)


@pytest.fixture(scope="module")
def p0():
    sys.path.insert(0, str(P0))
    try:
        P = importlib.import_module("snapref_moss.moss_patch")
        L = importlib.import_module("snapref_moss.lora")
        spec = importlib.util.spec_from_file_location("p0_fake_moss", P0 / "tests" / "cpu" / "fake_moss.py")
        F = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(F)
        yield P, L, F
    finally:
        sys.path.remove(str(P0))


def _theirs(p0, state, refs, keeps=None, weights=None, strength=1.0, uncond_scale=0.0):
    P, L, _F = p0
    rb = L.read_bank(LAYERS, DIM, FFN, rank=RANK, alpha=RANK, dtype=D64)
    rb.load_state_dict({k[5:]: v for k, v in state.items() if k.startswith("read.")}, strict=True)
    db = L.draw_bank("TA", LAYERS, DIM, rank=RANK, alpha=RANK, dtype=D64)
    db.load_state_dict({k[5:]: v for k, v in state.items() if k.startswith("draw.")}, strict=True)
    lam = L.ta_lambda(LAYERS, HEADS)
    with torch.no_grad():
        lam.copy_(state["lam"])
        if strength != 1.0:
            lam.mul_(float(strength))                       # as the experimental node did
    betas = 0.0
    if weights is not None and any(w != weights[0] for w in weights):
        betas = [math.log(w) for w in weights]
    s = P.SnapRef(P.SnapRefConfig(wiring="TA", betas=betas), list(refs), rb, db, lam, ops=P.TorchOps(), role=state["role"],
                  keep=keeps)
    s.uncond_scale = uncond_scale
    return s


def _ours(tmp_path, state, refs, keeps=None, weights=None, strength=1.0, uncond_scale=0.0):
    ad = AD.load(write_adapter(tmp_path / "parity.safetensors", state))
    rs = [RT.Reference(lat, None if keeps is None else keeps[j], 1.0 if weights is None else weights[j]) for j, lat in enumerate(refs)]
    return RT.Reader(ad, rs, strength=strength, uncond_scale=uncond_scale, ops=RT.TorchOps())


CASES = {
    "one picture": dict(n=1),
    "kept keys": dict(n=1, keeps=[torch.tensor([0, 2, 5])]),
    "two pictures": dict(n=2),
    "three pictures": dict(n=3),
    "weights": dict(n=2, weights=[1.0, 0.25]),
    "weights and kept keys": dict(n=3, keeps=[None, torch.tensor([1, 4]), torch.tensor([0, 3, 5])], weights=[1.0, 2.0, 0.5]),
    "a picture with nothing kept": dict(n=3, keeps=[None, torch.zeros(0, dtype=torch.long), torch.tensor([2])], weights=[1.0, 1.0, 0.4]),
    "strength": dict(n=1, strength=0.6),
    "fidelity": dict(n=2, uncond_scale=0.5),
    "fidelity 0": dict(n=1, uncond_scale=1.0, strength=1.3),
}


@pytest.mark.parametrize("fused", [False, True])
@pytest.mark.parametrize("case", list(CASES))
def test_same_output_as_the_training_code(p0, tmp_path, case, fused):
    P, _L, F = p0
    kw = dict(CASES[case])
    refs = F.ref_latents(kw.pop("n"))
    state = adapter_state()
    with torch.no_grad():
        for cu, B in (((0,), 1), ((0, 1), 2), ((1, 0), 2), ((1,), 1), ((0,), 2)):
            a, b = F.FakeMOSS(dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS, fused_qkv=fused), \
                F.FakeMOSS(dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS, fused_qkv=fused)
            P.install(a)
            x, t, ctx = F.inputs(B=B)
            RT.STORE.clear()
            theirs = _theirs(p0, state, refs, **kw)
            ours = _ours(tmp_path, state, refs, **kw)
            want = a(x, t, ctx, transformer_options=theirs.direct_options(cu))
            got = b(x, t, ctx, transformer_options=ours.direct_options(cu))
            assert torch.allclose(got, want, **TIGHT), (case, cu, float((got - want).abs().max()))
            base = F.FakeMOSS(dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS, fused_qkv=fused)(
                x, t, ctx, transformer_options={"cond_or_uncond": list(cu)})
            reads = 0 in cu or kw.get("uncond_scale", 0.0) > 0.0
            assert (float((want - base).abs().max()) > 1e-6) == reads        # the case really exercises the read


def test_same_output_when_the_text_length_changes(p0, tmp_path):
    P, _L, F = p0
    refs = F.ref_latents(2)
    state = adapter_state()
    with torch.no_grad():
        a, b = F.FakeMOSS(dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS), F.FakeMOSS(dim=DIM, ffn_dim=FFN, heads=HEADS, layers=LAYERS)
        P.install(a)
        theirs, ours = _theirs(p0, state, refs, uncond_scale=0.5), _ours(tmp_path, state, refs, uncond_scale=0.5)
        for L, cu in ((5, (0,)), (9, (1,)), (5, (0,)), (9, (1,)), (7, (0, 1))):
            x, t, ctx = F.inputs(B=len(cu), L=L)
            want = a(x, t, ctx, transformer_options=theirs.direct_options(cu))
            got = b(x, t, ctx, transformer_options=ours.direct_options(cu))
            assert torch.allclose(got, want, atol=1e-10, rtol=0), (L, cu)
        assert ours.stats["encodes"] == 1 and theirs.stats["encodes"] == 1
