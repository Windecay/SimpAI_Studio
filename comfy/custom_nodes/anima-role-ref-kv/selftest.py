"""Offline checks for both nodes, no ComfyUI needed.

    python anima_role_ref_kv/selftest.py [path/to/adapter.safetensors]

Covers: adapter key mapping, validation errors, the dtype aware weight loading, the
sigma conversion, the CFG branch helpers and the per sample forward. The forward pass
itself needs the real Anima weights, so that part is only exercised in ComfyUI.

It is imported as a stand alone package so this file never pulls in ComfyUI: only
``native`` and ``state`` are loaded, ``__init__`` / ``nodes`` / ``apply`` are skipped.
"""
import importlib.util
import pathlib
import sys
import types

import torch
import torch.nn as nn

HERE = pathlib.Path(__file__).parent
PKG = "anima_role_ref_kv"

pkg = types.ModuleType(PKG)
pkg.__path__ = [str(HERE)]
sys.modules[PKG] = pkg
for name in ("native", "state"):
    spec = importlib.util.spec_from_file_location(f"{PKG}.{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

from anima_role_ref_kv.native import (EMPTY_CONTEXT, NativeEngine, attention, empty_context,  # noqa: E402
                                      from_diffusers, _expand)
from anima_role_ref_kv.state import RefState, make_wrapper  # noqa: E402


def fake_net(blocks=28, width=2048, ff=8192, dtype=torch.bfloat16):
    class Blk(nn.Module):
        def __init__(self):
            super().__init__()
            self.self_attn = nn.Module()
            for p in ("q_proj", "k_proj", "v_proj", "output_proj"):
                setattr(self.self_attn, p, nn.Linear(width, width, bias=False, device="meta"))
            self.mlp = nn.Module()
            self.mlp.layer1 = nn.Linear(width, ff, bias=False, device="meta")
            self.mlp.layer2 = nn.Linear(ff, width, bias=False, device="meta")

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.blocks = nn.ModuleList([Blk() for _ in range(blocks)])
            self.dummy = nn.Parameter(torch.zeros(1, dtype=dtype))

    return Net()


def comfy_state(net, alpha=True, rank=128):
    """An adapter in the ComfyUI naming the engine wants."""
    out, allowed = {}, (torch.bfloat16, torch.float32)
    for b, block in enumerate(net.blocks):
        for t in ("self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj",
                  "self_attn.output_proj", "mlp.layer1", "mlp.layer2"):
            m = block
            for part in t.split("."):
                m = getattr(m, part)
            root = f"diffusion_model.blocks.{b}.{t}."
            out[root + "lora_down.weight"] = torch.zeros(rank, m.in_features, dtype=torch.bfloat16)
            out[root + "lora_up.weight"] = torch.zeros(m.out_features, rank, dtype=torch.bfloat16)
            if alpha:
                out[root + "alpha"] = torch.tensor(float(rank))
    assert allowed
    return out


def check(label, fn):
    try:
        fn()
    except AssertionError as exc:
        print(f"FAIL {label}: {exc}")
        return False
    except Exception as exc:                                    # noqa: BLE001
        print(f"FAIL {label}: {type(exc).__name__}: {exc}")
        return False
    print(f"ok   {label}")
    return True


def main():
    results = []

    # -- key mapping ----------------------------------------------------
    path = sys.argv[1] if len(sys.argv) > 1 else None
    if path:
        from safetensors.torch import load_file
        raw = load_file(path)
        conv = from_diffusers(raw) if any(k.startswith(("transformer.", "transformer_blocks.")) for k in raw) else raw
        expected = 336 + sum(k.endswith(".alpha") for k in raw) + (EMPTY_CONTEXT in raw)
        results.append(check("diffusers keys mapped", lambda: (
            _assert(len(raw) == expected, f"expected {expected} tensors, got {len(raw)}"),
            _assert(len(conv) == expected, f"expected {expected} mapped keys, got {len(conv)}"),
            _assert(all(k.startswith("diffusion_model.blocks.") for k in conv if k != EMPTY_CONTEXT), "bad prefix"),
            _assert((empty_context(conv) is None) == (EMPTY_CONTEXT not in raw), "empty context lost"),
            _assert(sum(k.endswith(".alpha") for k in conv) == sum(k.endswith(".alpha") for k in raw), "alpha count changed"))))
        results.append(check("real adapter validates", lambda: NativeEngine.validate(fake_net(), conv)))
        results.append(check("real adapter engine loads", lambda: _assert(
            NativeEngine(fake_net(), conv, device="cpu").device == torch.device("cpu"), "device")))

    # -- synthetic adapter ---------------------------------------------
    net = fake_net()
    good = comfy_state(net)
    results.append(check("comfy naming validates", lambda: NativeEngine.validate(net, good)))
    results.append(check("missing alpha tolerated", lambda: NativeEngine.validate(net, comfy_state(net, alpha=False))))

    def missing_one():
        broken = dict(good)
        for k in list(broken):
            if ".blocks.27.mlp.layer2." in k:
                del broken[k]
        try:
            NativeEngine.validate(net, broken)
        except ValueError as exc:
            _assert("missing 1/168" in str(exc), f"unhelpful message: {exc}")
            return
        raise AssertionError("a missing module was accepted")

    results.append(check("missing module reports the gap", missing_one))

    def wrong_shape():
        bad = dict(good)
        bad["diffusion_model.blocks.0.mlp.layer1.lora_up.weight"] = torch.zeros(2048, 128, dtype=torch.bfloat16)
        try:
            NativeEngine.validate(net, bad)
        except ValueError as exc:
            _assert("Shape mismatch" in str(exc), f"unhelpful message: {exc}")
            return
        raise AssertionError("a wrong shape was accepted")

    results.append(check("wrong shape rejected", wrong_shape))

    # -- dtype aware loading -------------------------------------------
    engine = NativeEngine(net, good, strength=0.5, device="cpu")
    results.append(check("bf16 engine keeps one copy", lambda: (
        _assert(engine.weights == {}, "fp32 copy should be skipped for a bf16 base"),
        _assert(len(engine._lora_bf16) == 336, f"bf16 tensors: {len(engine._lora_bf16)}"),
        _assert(engine._raw["diffusion_model.blocks.0.mlp.layer1.lora_down.weight"].shape == (128, 2048), "raw"),
        _assert(engine.strength == 0.5, "strength"))))
    fp32_net = fake_net(dtype=torch.float32)
    results.append(check("fp32 engine keeps the fp32 copy", lambda: _assert(
        len(NativeEngine(fp32_net, comfy_state(fp32_net), device="cpu").weights) == 504, "fp32 weights")))

    # regression: bf16 base, fp32 residual stream (acceleration LoRAs / cache nodes do this)
    def fp32_activation():
        e = NativeEngine(net, good, device="cpu")
        assert e.weights == {}, "bf16 base should start with only the bf16 table"
        mod = nn.Linear(2048, 2048, bias=False).to(torch.bfloat16)
        with torch.autocast("cpu", dtype=torch.bfloat16):   # what the wrapper does for a bf16 base
            out = e.linear(mod, torch.zeros(1, 8, 2048, dtype=torch.float32), 0, "self_attn.q_proj")
            _assert(out.shape == (1, 8, 2048) and out.dtype == torch.bfloat16, f"bad output {out.shape} {out.dtype}")
            _assert(len(e.weights) == 504, f"fp32 table not built: {len(e.weights)}")
            out = e.linear(mod, torch.zeros(1, 8, 2048, dtype=torch.bfloat16), 0, "self_attn.q_proj")
        _assert(out.dtype == torch.bfloat16, "bf16 path")
        _assert(len(e._lora_bf16) == 336, "bf16 table")

    results.append(check("fp32 activations on a bf16 base", fp32_activation))

    # -- sigma / branch helpers ----------------------------------------
    class Sampling:
        """ModelSamplingDiscreteFlow: timestep() only multiplies, sigma() also shifts."""

        def __init__(self, shift=1.0, multiplier=1000):
            self.shift, self.multiplier = shift, multiplier

        @staticmethod
        def _shift(alpha, t):
            return alpha * t / (1 + (alpha - 1) * t)

        def timestep(self, sigma):
            return sigma * self.multiplier

        def sigma(self, timestep):
            return self._shift(self.shift, timestep / self.multiplier)

    no_sampling = types.SimpleNamespace(model_sampling=None)
    state = RefState(no_sampling, net, good, torch.zeros(1, 16, 1, 4, 4), {})
    results.append(check("auto falls back to /1000", lambda: _assert(
        torch.allclose(state.sigma(torch.tensor([1000., 500.])), torch.tensor([1., .5])), "fallback")))

    shifted = Sampling(shift=3.0, multiplier=1000)
    state.model_sampling = shifted
    results.append(check("auto inverts timestep(), not sigma()", lambda: (
        # sampler sigma 0.5 -> model timestep 500 -> back to 0.5 (NOT time_snr_shift(3, .5)=0.75)
        _assert(torch.allclose(state.sigma(torch.tensor([500.])), torch.tensor([.5])),
                f"got {float(state.sigma(torch.tensor([500.])))}"),
        _assert(abs(float(shifted.sigma(torch.tensor([500.]))) - 0.75) < 1e-6, "model_sampling.sigma is shifted"),
        _assert(torch.allclose(Sampling(shift=1.0, multiplier=1000).timestep(torch.tensor([.5])),
                               torch.tensor([500.])), "timestep contract"))))

    state.sigma_mode = "model_sampling"
    state._logged = 0
    results.append(check("explicit model_sampling mode double shifts", lambda: _assert(
        torch.allclose(state.sigma(torch.tensor([500.])), torch.tensor([.75])),
        f"got {float(state.sigma(torch.tensor([500.])))}")))
    state.sigma_mode = "auto"

    multiplier_one = Sampling(shift=3.0, multiplier=1.0)
    state.model_sampling = multiplier_one
    results.append(check("auto follows a multiplier of 1", lambda: _assert(
        torch.allclose(state.sigma(torch.tensor([.5])), torch.tensor([.5])), "multiplier 1")))

    # the live model_sampling on the sampler wins over the one captured at node time
    class Sampler:
        def __init__(self, inner_model):
            self.inner_model = inner_model

    live = types.SimpleNamespace(model_sampling=Sampling(shift=3.0, multiplier=1000))
    state.model_sampling = None
    state.sampler = Sampler(live)
    results.append(check("live sampler sampling is preferred", lambda: _assert(
        torch.allclose(state.sigma(torch.tensor([250.])), torch.tensor([.25])), "live sampling")))
    state.sampler = None
    state.model_sampling = shifted

    def _sampling_roundtrip():
        class Inner:
            model_sampling = Sampling(shift=3.0, multiplier=1000)

        class SamplerObj:
            inner_model = Inner()

        sampler = SamplerObj()
        st = RefState(types.SimpleNamespace(model_sampling=None), net, good,
                      torch.zeros(1, 16, 1, 4, 4), {})
        st._kv["sentinel"] = 1                       # pretend a reference cache exists
        sigmas = torch.tensor([1.0, 0.75, 0.5, 0.25, 0.0])
        seen = {}

        class Executor:
            class_obj = sampler

            def __call__(self, noise, latent, s, sg, *a, **kw):
                seen["sigma"] = float(st.sigma(torch.tensor([500.])))
                seen["sigmas"] = tuple(round(float(v), 3) for v in st.sigmas)
                return "done"

        out = st.sample_wrapper()(Executor(), "noise", "latent", sampler, sigmas)
        _assert(out == "done", "wrapper return value")
        _assert(seen["sigmas"] == (1.0, 0.75, 0.5, 0.25, 0.0), f"sigmas {seen['sigmas']}")
        _assert(abs(seen["sigma"] - 0.5) < 1e-6, f"sigma during call {seen['sigma']}")
        _assert(st._kv == {}, "reference cache not cleared")
        _assert(st.sampler is None and st.sigmas is None, "state not reset after the run")

    results.append(check("sample_wrapper reads sigmas, clears kv", _sampling_roundtrip))

    results.append(check("branch and inject", lambda: (
        _assert(RefState.branch({}) == 0, "no flags means cond"),
        _assert(RefState.branch({"cond_or_uncond": [1]}) == 1, "uncond"),
        _assert(RefState.branch({"cond_or_uncond": [0, 1]}) == 0, "cond wins"),
        _assert(RefState(no_sampling, net, good, None, {}, "cond only").use_ref(1) is False, "cond only"),
        _assert(RefState(no_sampling, net, good, None, {}, "both").use_ref(1) is True, "both"),
        _assert(RefState(no_sampling, net, good, None, {}, "none").use_ref(0) is False, "none"))))

    def contexts_split():
        class PNet:
            def preprocess_text_embeds(self, emb, ids, weights):
                return (emb.shape[0], None if ids is None else ids.shape[0])

        st = RefState(no_sampling, net, good, None, {})
        st.device, st.dtype = torch.device("cpu"), torch.bfloat16
        out = st.sample_contexts(PNet(), torch.zeros(2, 4, 8),
                                 torch.zeros(2, 4, dtype=torch.long), None)
        _assert(len(out) == 2 and all(o == (1, 1) for o in out), f"not split per sample: {out}")
        _assert(st.sample_contexts(PNet(), None, None, None) is None, "no context in, none out")

    results.append(check("sampler context is split per sample", contexts_split))

    def per_sample_forward():
        calls = []
        options = {"cond_or_uncond": [0, 1], "optimized_attention_override": object()}

        class FakeEngine:
            def to(self, device):
                return self

            def velocity(self, x, sigma, ctx, cache=None, *, transformer_options):
                assert transformer_options is options
                calls.append((x.shape[0], cache is not None, round(float(sigma), 4)))
                return torch.zeros_like(x)

        st = RefState(no_sampling, net, good, None, {})
        st.model_sampling = Sampling()
        st.device, st.dtype = torch.device("cpu"), torch.bfloat16
        st.engine = FakeEngine()
        def kv(net_, hw, ctx=None, *, transformer_options):
            assert transformer_options is options
            return "cache"
        st.kv = kv
        st.sample_contexts = lambda *a, **k: [torch.zeros(1, 2), torch.zeros(1, 2)]

        class Executor:
            class_obj = net

        out = make_wrapper(st)(Executor(), torch.zeros(2, 16, 1, 8, 8), torch.tensor([1000., 800.]),
                               context=torch.zeros(2, 4, 8),
                               transformer_options=options)
        _assert(out.shape == (2, 16, 1, 8, 8), f"bad shape {tuple(out.shape)}")
        _assert(calls == [(1, True, 1.0), (1, False, 0.8)],
                f"ref should only reach the conditional sample, got {calls}")

    results.append(check("cfg batches run per sample, ref on cond only", per_sample_forward))

    results.append(check("reference k/v broadcast to a batch", lambda: (
        _assert(_expand(torch.zeros(1, 4, 8, 16), torch.zeros(3, 4, 8, 16)).shape[0] == 3, "expand"),
        _assert(_expand(torch.zeros(3, 4, 8, 16), torch.zeros(3, 4, 8, 16)).shape[0] == 3, "same batch"))))

    results.append(check("wrapper is callable", lambda: _assert(callable(make_wrapper(state)), "wrapper")))

    def dual_reference_cache():
        engine = NativeEngine(net, good, device="cpu")
        role = torch.tensor([[[[1.], [2.]]]])
        pose = torch.tensor([[[[3.], [4.], [5.]]]])
        calls = []

        def reference(latent, ctx, hw, *, pose=False, transformer_options=None):
            calls.append((pose, hw, transformer_options))
            return [(latent, latent + 10)]

        engine.reference = reference
        target = (32, 48)
        state = RefState(None, net, good, role, {}, pose_latent=pose)
        state.engine, state.device = engine, torch.device("cpu")
        ctx = torch.zeros(1, 1, 1)
        combined = state.kv(net, target, ctx)
        assert state.kv(net, target, ctx) is combined
        assert calls == [(False, target, None), (True, target, None)]
        assert torch.equal(combined[0][0], torch.cat((role, pose), dim=2))
        assert torch.equal(combined[0][1], combined[0][0] + 10)
        options = {"optimized_attention_override": object()}
        updated = state.kv(net, target, ctx, transformer_options=options)
        assert updated is not combined
        assert state.kv(net, target, ctx, transformer_options=dict(options)) is updated
        assert calls[2:] == [(False, target, options), (True, target, options)]
        state.clear()
        single = engine.references(role, None, ctx, target)
        assert torch.equal(single[0][0], role)
        assert calls[-1] == (False, target, None)

    def pose_rope():
        engine = NativeEngine(net, good, device="cpu")
        net.model_channels, net.num_heads = 24, 1
        net.pos_embedder = types.SimpleNamespace(
            dim_spatial_range=torch.arange(4) / 4, dim_temporal_range=torch.arange(4) / 4,
            h_ntk_factor=1.0, w_ntk_factor=1.0, t_ntk_factor=1.0,
        )
        _, sin = engine.rope(2, 3, (8, 6), pose=True)
        angles = torch.tensor([20.0, 1.5, 0.5])
        torch.testing.assert_close(sin[0, [0, 4, 8]], angles.sin())
        _, legacy = engine.rope(2, 3, (8, 6))
        torch.testing.assert_close(legacy[0, [0, 4, 8]], torch.tensor([10., 3., 2.]).sin())

    def empty_prompt_references():
        # v3.1: both reference streams read the stored empty-prompt context, not the prompt.
        engine = NativeEngine(net, good, device="cpu")
        seen = []

        def reference(latent, ctx, hw, *, pose=False, transformer_options=None):
            seen.append((pose, ctx))
            return [(latent, latent)]

        engine.reference = reference
        empty = torch.full((1, 1, 1), 7.)
        state = RefState(None, net, good, torch.zeros(1, 1, 1, 1), {}, pose_latent=torch.ones(1, 1, 1, 1),
                         empty_context=empty)
        state.engine, state.device = engine, torch.device("cpu")
        state.kv(net, (8, 8), torch.zeros(1, 1, 1))
        assert [p for p, _ in seen] == [False, True], seen
        assert all(torch.equal(c, empty.to(state.dtype)) for _, c in seen)
        weights = dict(good, **{EMPTY_CONTEXT: empty})
        assert torch.equal(empty_context(weights), empty) and empty_context(good) is None
        assert EMPTY_CONTEXT not in NativeEngine.validate(net, weights)
        assert EMPTY_CONTEXT in from_diffusers({EMPTY_CONTEXT: empty})

    results.append(check("single and dual reference caches", dual_reference_cache))
    results.append(check("v3.1 empty-prompt reference context", empty_prompt_references))
    results.append(check("pose RoPE frame and target coordinates", pose_rope))

    def attention_layout():
        q, k, v = torch.randn(2, 4, 5, 8), torch.randn(2, 4, 9, 8), torch.randn(2, 4, 9, 8)
        ref = torch.nn.functional.scaled_dot_product_attention(q, k, v).transpose(1, 2).flatten(2)
        torch.testing.assert_close(attention(q, k, v), ref)
        out = attention(q.bfloat16(), k.bfloat16(), v.bfloat16())
        assert out.dtype == torch.bfloat16 and out.shape == (2, 5, 32)

    results.append(check("attention: longer key prefix, (B, L, H*D) output, dtype kept", attention_layout))

    print(f"\n{sum(results)}/{len(results)} checks passed")
    return 0 if all(results) else 1


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)


if __name__ == "__main__":
    raise SystemExit(main())
