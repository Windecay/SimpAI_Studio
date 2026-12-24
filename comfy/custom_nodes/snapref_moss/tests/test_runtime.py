"""The read on a fake MOSS (float64, CPU): when it runs, which rows it touches, what the knobs do, and the caches."""
import importlib
import math

import pytest
import torch

from fake_moss import (FakeBase, FakeMOSS, FakePatcher, adapter_state, inputs, ref_latents, write_adapter)

RT = importlib.import_module("srm.core.runtime")
AD = importlib.import_module("srm.core.adapter")
A = importlib.import_module("srm.core.attn")

CLOSE = dict(atol=1e-10, rtol=0)


def adapter(tmp_path, name="a.safetensors", **kw):
    return AD.load(write_adapter(tmp_path / name, adapter_state(**kw)))


def reader(ad, refs=None, keeps=None, weights=None, **kw):
    lats = ref_latents() if refs is None else refs
    rs = [RT.Reference(lat, None if keeps is None else keeps[j], 1.0 if weights is None else weights[j]) for j, lat in enumerate(lats)]
    return RT.Reader(ad, rs, ops=RT.TorchOps(), **kw)


def stock(dm, x, t, ctx, cu=(0,), extra=None, **kw):
    to = dict(extra or {})
    to["cond_or_uncond"] = list(cu)
    return dm(x, t, ctx, transformer_options=to, **kw)


def run(dm, r, x, t, ctx, cu=(0,), extra=None, **kw):
    return dm(x, t, ctx, transformer_options=r.direct_options(cu, extra), **kw)


def twice(x, t, ctx):
    return torch.cat([x, x]), torch.cat([t, t]), torch.cat([ctx, ctx])


def gap(a, b):
    return float((a - b).abs().max())


# ------------------------------------------------------------------------------------------------------- when it runs

@pytest.mark.parametrize("fused", [False, True])
def test_no_picture_or_strength_zero_is_the_stock_model(tmp_path, fused):
    dm = FakeMOSS(fused_qkv=fused)
    x, t, ctx = inputs()
    base = stock(dm, x, t, ctx)
    ad = adapter(tmp_path)
    for r in (reader(ad, refs=[]), reader(ad, strength=0.0), reader(ad, weights=[0.0])):
        assert not r.active
        assert torch.equal(run(dm, r, x, t, ctx), base)
        assert r.stats["encodes"] == 0 and r.stats["stock"] == 1
    assert RT.STORE.encodes == 0 and ad.device_bytes == 0          # nothing was put on the device either


@pytest.mark.parametrize("fused", [False, True])
def test_lam_zero_is_the_stock_model_value_for_value(tmp_path, fused):
    dm = FakeMOSS(fused_qkv=fused)
    x, t, ctx = inputs()
    r = reader(adapter(tmp_path, lam=0.0))
    assert torch.equal(run(dm, r, x, t, ctx), stock(dm, x, t, ctx))
    assert r.stats["read"] == 1 and r.stats["encodes"] == 1          # it did read: the read is exactly zero


@pytest.mark.parametrize("fused", [False, True])
def test_the_read_changes_the_picture(tmp_path, fused):
    dm = FakeMOSS(fused_qkv=fused)
    x, t, ctx = inputs()
    r = reader(adapter(tmp_path))
    assert gap(run(dm, r, x, t, ctx), stock(dm, x, t, ctx)) > 1e-4


def test_installed_patch_is_inert_without_a_reader(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    base = stock(dm, x, t, ctx)
    seen = []
    orig = dm.layers[1].forward
    dm.layers[1].forward = lambda *a, **k: (seen.append(1), orig(*a, **k))[1]      # someone else's instance-level patch
    assert RT.install(dm) == len(dm.layers) and RT.install(dm) == 0
    assert torch.equal(stock(dm, x, t, ctx), base) and seen == [1]                 # chained, not lost
    assert RT.uninstall(dm) == len(dm.layers)
    assert "forward" not in dm.layers[0].__dict__ and dm.layers[1].__dict__["forward"] is not None
    assert torch.equal(stock(dm, x, t, ctx), base)


# ------------------------------------------------------------------------------------------------- which rows it touches

@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_only_the_positive_rows_read(tmp_path, order):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    cond = run(dm, reader(ad), x, t, ctx, cu=(0,))
    base = stock(dm, x, t, ctx, cu=(1,))
    out = run(dm, reader(ad), *twice(x, t, ctx), cu=order)
    pos, neg = order.index(0), order.index(1)
    assert torch.allclose(out[pos], cond[0], **CLOSE) and torch.allclose(out[neg], base[0], **CLOSE)


def test_a_negative_only_call_is_stock_and_encodes_nothing(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    r = reader(adapter(tmp_path))
    assert torch.equal(run(dm, r, x, t, ctx, cu=(1,)), stock(dm, x, t, ctx, cu=(1,)))
    assert r.stats == {"calls": 1, "stock": 1, "read": 0, "encodes": 0, "encode_s": 0.0}


def test_batch_of_several_pictures(tmp_path):
    dm = FakeMOSS()
    ad = adapter(tmp_path)
    xa, ta, ca = inputs(seed=0)
    xb, tb, cb = inputs(seed=1)
    one_a, one_b = run(dm, reader(ad), xa, ta, ca), run(dm, reader(ad), xb, tb, cb)
    out = run(dm, reader(ad), torch.cat([xa, xb]), torch.cat([ta, tb]), torch.cat([ca, cb]), cu=(0,))
    assert torch.allclose(out[0], one_a[0], **CLOSE) and torch.allclose(out[1], one_b[0], **CLOSE)


def test_a_wrapper_further_in_may_split_the_batch(tmp_path):
    """the reading rows come from the batch each block receives, not from what the outer wrapper saw"""
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    whole = run(dm, reader(ad), *twice(x, t, ctx), cu=(0, 1))

    def splitter(executor, x, timestep, context, transformer_options={}, **kw):
        cu = transformer_options["cond_or_uncond"]
        n = x.shape[0] // len(cu)
        outs = []
        for j, c in enumerate(cu):
            to = dict(transformer_options)
            to["cond_or_uncond"] = [c]
            outs.append(executor(x[j * n:(j + 1) * n], timestep[j * n:(j + 1) * n], context[j * n:(j + 1) * n], to, **kw))
        return torch.cat(outs)

    r = reader(ad)
    to = r.direct_options((0, 1))
    to["wrappers"]["diffusion_model"]["zz_splitter"] = [splitter]
    out = dm(*twice(x, t, ctx), transformer_options=to)
    assert torch.allclose(out, whole, **CLOSE)


def test_a_batch_that_does_not_split_says_so(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs(B=3)
    with pytest.raises(RuntimeError, match="does not split"):
        run(dm, reader(adapter(tmp_path)), x, t, ctx, cu=(0, 1))


def test_comfyui_reference_latents_in_the_same_call_are_refused(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    kv = dm.preprocess_refs(ref_latents())
    with pytest.raises(RuntimeError, match="own reference latents"):
        run(dm, reader(adapter(tmp_path)), x, t, ctx, ref_kv=kv)
    with pytest.raises(RuntimeError, match="own reference latents"):
        run(dm, reader(adapter(tmp_path)), x, t, ctx, ref_latents=ref_latents())


def test_text_key_bias_goes_to_the_blocks_own_attention(tmp_path):
    """context_attention_bias (a conditioning weight node) arrives at the blocks as an additive mask: the read must
    pass it on to the base attention, and the negative row must still be the stock model with that mask"""
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    zero = torch.zeros(1, ctx.shape[1], dtype=x.dtype)
    bias = torch.linspace(-1.5, 0.5, ctx.shape[1], dtype=x.dtype)[None]
    plain = run(dm, reader(ad), x, t, ctx)
    assert torch.allclose(run(dm, reader(ad), x, t, ctx, context_attention_bias=zero), plain, **CLOSE)
    biased = run(dm, reader(ad), x, t, ctx, context_attention_bias=bias)
    assert gap(biased, plain) > 1e-6
    x2, t2, c2 = twice(x, t, ctx)
    out = run(dm, reader(ad), x2, t2, c2, cu=(0, 1), context_attention_bias=torch.cat([bias, bias]))
    assert torch.allclose(out[0], biased[0], **CLOSE)
    assert torch.allclose(out[1], stock(dm, x, t, ctx, cu=(1,), context_attention_bias=bias)[0], **CLOSE)


def test_skip_layer_guidance_style_replacement_still_works(tmp_path):
    """a "dit" block replacement that skips a block for the negative rows: its original_block lands in the patch"""
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)

    def skip(args, extra):
        cu = args["transformer_options"]["cond_or_uncond"]
        return {"img": args["img"]} if all(c == 1 for c in cu) else extra["original_block"](args)

    extra = {"patches_replace": {"dit": {("single_block", 1): skip}}}
    assert torch.allclose(run(dm, reader(ad), x, t, ctx, cu=(0,), extra=extra), run(dm, reader(ad), x, t, ctx, cu=(0,)), **CLOSE)
    assert torch.equal(run(dm, reader(ad), x, t, ctx, cu=(1,), extra=extra), stock(dm, x, t, ctx, cu=(1,), extra=extra))


def test_what_the_reference_stream_is_given(tmp_path):
    """the reference is encoded with this node's encode key and without the sampled image's batch layout, this
    node's run context or block replacements; everything else (e.g. rope_options) is passed on"""
    dm = FakeMOSS()
    x, t, ctx = inputs()
    seen = {}
    orig = dm.preprocess_refs

    def spy(refs, transformer_options={}):
        seen.update(transformer_options)
        return orig(refs, transformer_options)

    dm.preprocess_refs = spy
    extra = {"patches_replace": {"dit": {}}, "rope_options": {"scale_x": 1.0}, "optimized_attention_override": None}
    run(dm, reader(adapter(tmp_path)), x, t, ctx, cu=(0,), extra=extra)
    assert RT.ENC_KEY in seen and "rope_options" in seen and "wrappers" in seen
    for gone in (RT.RUN_KEY, "cond_or_uncond", "patches_replace", "optimized_attention_override"):
        assert gone not in seen, gone


# ------------------------------------------------------------------------------------------------------- what is read

def test_kept_keys(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    lat = ref_latents()                                      # one 2 x 3 reference: 6 tokens
    full = run(dm, reader(ad, lat), x, t, ctx)
    assert torch.allclose(run(dm, reader(ad, lat, keeps=[torch.arange(6)]), x, t, ctx), full, **CLOSE)
    part = run(dm, reader(ad, lat, keeps=[torch.tensor([0, 4])]), x, t, ctx)
    assert gap(part, full) > 1e-6 and gap(part, stock(dm, x, t, ctx)) > 1e-6
    r = reader(ad, lat, keeps=[torch.zeros(0, dtype=torch.long)])        # nothing kept: nothing to read
    assert torch.equal(run(dm, r, x, t, ctx), stock(dm, x, t, ctx)) and r.stats["stock"] == 1
    with pytest.raises(ValueError, match="outside"):
        reader(ad, lat, keeps=[torch.tensor([6])])


def test_weights_move_the_read_between_pictures_not_its_total(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    refs = ref_latents(2)
    both = run(dm, reader(ad, refs), x, t, ctx)
    only0, only1 = run(dm, reader(ad, refs[:1]), x, t, ctx), run(dm, reader(ad, refs[1:]), x, t, ctx)
    # equal weights, whatever their value, are the trained read (the softmax runs over the references only)
    assert torch.allclose(run(dm, reader(ad, refs, weights=[0.5, 0.5]), x, t, ctx), both, **CLOSE)
    # weight 0: the picture is dropped before it is encoded
    r = reader(ad, refs, weights=[1.0, 0.0])
    assert torch.allclose(run(dm, r, x, t, ctx), only0, **CLOSE) and len(r.refs) == 1
    prev = gap(both, only0)
    for w in (0.5, 0.1, 0.001):                              # picture 2 fades: toward "only picture 1"
        out = run(dm, reader(ad, refs, weights=[1.0, w]), x, t, ctx)
        assert gap(out, only0) < prev
        prev = gap(out, only0)
    assert prev < 1e-2 * gap(both, only0)
    tilt = run(dm, reader(ad, refs, weights=[0.001, 1.0]), x, t, ctx)
    assert gap(tilt, only1) < 1e-2 * gap(both, only1)


def test_weights_are_finite_log_biases(tmp_path):
    """no -inf ever reaches the attention mask (MPS returns NaN for it): a weight-0 picture is dropped instead"""
    ad = adapter(tmp_path)
    r = reader(ad, ref_latents(3), weights=[1.0, 0.25, 0.0])
    cache = r.encode(FakeMOSS(), torch.device("cpu"), torch.float64)
    bias = r._bias(cache)
    assert cache.sizes == [6, 6] and bias.shape == (12,) and torch.isfinite(bias).all()
    assert torch.allclose(bias[6:], torch.full((6,), math.log(0.25)))
    assert reader(ad, ref_latents(2))._bias(cache) is None


def test_strength_scales_lam(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    base = stock(dm, x, t, ctx)
    g = [gap(run(dm, reader(ad, strength=s), x, t, ctx), base) for s in (0.25, 0.5, 1.0, 2.0)]
    assert g == sorted(g) and g[0] > 1e-6
    r = reader(ad, strength=0.5)
    assert torch.equal(r._lam_on(torch.device("cpu")), ad.lam * 0.5)
    assert reader(ad)._lam_on(torch.device("cpu")) is not None and torch.equal(reader(ad)._lam_on(torch.device("cpu")), ad.lam)


def test_fidelity_lets_the_negative_rows_read_a_share(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    cond = run(dm, reader(ad), x, t, ctx, cu=(0,))
    base = stock(dm, x, t, ctx, cu=(1,))
    x2, t2, c2 = twice(x, t, ctx)
    # uncond_scale 1 (fidelity 0): both branches read alike, in a mixed call and in a negative-only call
    r = reader(ad, uncond_scale=1.0)
    out = run(dm, r, x2, t2, c2, cu=(0, 1))
    assert torch.allclose(out[0], cond[0], **CLOSE) and torch.allclose(out[1], cond[0], **CLOSE)
    assert torch.allclose(run(dm, reader(ad, uncond_scale=1.0), x, t, ctx, cu=(1,)), cond, **CLOSE)
    prev = 0.0
    for us in (0.25, 0.5, 0.75):                             # graded on every device: the read is multiplied
        out = run(dm, reader(ad, uncond_scale=us), x2, t2, c2, cu=(1, 0))
        assert torch.allclose(out[1], cond[0], **CLOSE)       # the positive row: untouched
        g = gap(out[0], base[0])
        assert prev < g < gap(cond[0], base[0])
        prev = g
    assert reader(ad, uncond_scale=7.0).uncond_scale == 1.0 and reader(ad, uncond_scale=-1.0).uncond_scale == 0.0


# --------------------------------------------------------------------------------------------- the keys' rotation

def _full_rotation(k, shift, heads, axes):
    """the plain formula: every pair of every head rotated in float32, from the keys given"""
    D = k.shape[-1] // heads
    P = D // 2
    omega, axis = A.pair_frequencies(axes)
    ang = torch.tensor([0.0, float(shift), 0.0, 0.0], dtype=torch.float64)[axis] * omega
    c, s = torch.cos(ang).float(), torch.sin(ang).float()
    x = k.float().reshape(*k.shape[:-1], heads, D)
    a, b = x[..., :P], x[..., P:]
    return torch.cat([a * c - b * s, a * s + b * c], dim=-1).reshape(k.shape).to(k.dtype)


def test_rotation_starts_from_f0_every_time():
    """a positive and a negative prompt of different lengths alternate at every step when fidelity is below 1, and a
    session changes prompts many times: the keys must stay what ONE rotation from f = 0 gives"""
    g = torch.Generator().manual_seed(0)
    heads, axes = 2, [4, 4, 4, 4]                             # head dim 16, 8 pairs, the f axis is pairs 2..3
    kv = torch.randn(1, 3, 2, 7, heads * 16, generator=g).to(torch.bfloat16)
    a, b = RT.RefCache(kv.clone(), [7], heads, axes), RT.RefCache(kv.clone(), [7], heads, axes)
    for f in [5, 9, 5, 9, 12, 3] * 10:
        a.rotate_to(f)
    a.rotate_to(7)
    b.rotate_to(7)
    assert torch.equal(a.kv, b.kv)
    assert torch.equal(a.kv[:, :, 0], _full_rotation(kv[:, :, 0], 7, heads, axes))
    assert torch.equal(a.kv[:, :, 1], kv[:, :, 1])            # values are never rotated
    a.rotate_to(0.0)
    assert torch.equal(a.kv, kv)                              # and back: the original keys, bit for bit
    # what the fix replaces: rotating the stored keys in place by each difference lets bf16 rounding pile up
    naive, f_now = kv[:, :, 0].clone(), 0.0
    for f in [5, 9, 5, 9, 12, 3] * 10 + [7]:
        naive, f_now = _full_rotation(naive, f - f_now, heads, axes), float(f)
    assert not torch.equal(naive, b.kv[:, :, 0])


def test_changing_text_length_between_calls(tmp_path):
    dm = FakeMOSS()
    ad = adapter(tmp_path)
    xa, ta, ca = inputs(L=5)
    xb, tb, cb = inputs(L=9)
    fresh_b = run(dm, reader(ad), xb, tb, cb)
    RT.STORE.clear()
    r = reader(ad)
    for _ in range(4):
        run(dm, r, xa, ta, ca)
        out_b = run(dm, r, xb, tb, cb)
    assert torch.allclose(out_b, fresh_b, **CLOSE) and r.stats["encodes"] == 1


# --------------------------------------------------------------------------------------------------------- the caches

def test_the_store_keeps_one_reference_set(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    refs = ref_latents(2)
    first = run(dm, reader(ad, refs), x, t, ctx)
    assert RT.STORE.encodes == 1
    # the same pictures again, other knobs: no new encoding, nothing new on the device
    kv = RT.STORE.cache.kv
    for kw in (dict(), dict(strength=0.5), dict(uncond_scale=0.5), dict(weights=[1.0, 0.3])):
        run(dm, reader(ad, refs, **kw), x, t, ctx)
    assert RT.STORE.encodes == 1 and RT.STORE.cache.kv is kv
    assert torch.allclose(run(dm, reader(ad, refs), x, t, ctx), first, **CLOSE)
    # other pictures, other kept keys, another model object, another adapter: each replaces the one entry
    run(dm, reader(ad, refs[:1]), x, t, ctx)
    run(dm, reader(ad, refs[:1], keeps=[torch.tensor([0, 1])]), x, t, ctx)
    run(FakeMOSS(), reader(ad, refs[:1], keeps=[torch.tensor([0, 1])]), x, t, ctx)
    assert RT.STORE.encodes == 4
    other = adapter(tmp_path, name="b.safetensors", seed=7)
    run(dm, reader(other, refs[:1]), x, t, ctx)
    assert RT.STORE.encodes == 5 and ad.device_bytes == 0 and other.device_bytes > 0     # one adapter on the device


def test_a_lora_added_after_the_node_changes_the_cache_key(tmp_path):
    """ComfyUI gives the weight patches loaded into the base model an id; the reference was encoded by that model"""
    dm = FakeMOSS()
    base = FakeBase(dm)
    x, t, ctx = inputs()
    r = reader(adapter(tmp_path), base_model=base)
    run(dm, r, x, t, ctx)
    run(dm, r, x, t, ctx)
    assert RT.STORE.encodes == 1
    base.current_weight_patches_uuid = "a lora was patched in"
    run(dm, r, x, t, ctx)
    assert RT.STORE.encodes == 2


def test_release_empties_everything_and_the_next_call_recovers(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    r = reader(ad)
    first = run(dm, r, x, t, ctx)
    assert RT.STORE.cache is not None and ad.device_bytes > 0
    RT.STORE.release()
    assert RT.STORE.cache is None and ad.device_bytes == 0
    assert torch.allclose(run(dm, r, x, t, ctx), first, **CLOSE) and r.stats["encodes"] == 2


def test_memory_hook_follows_comfyui_unload(tmp_path, monkeypatch):
    import sys
    import types
    comfy, mm = types.ModuleType("comfy"), types.ModuleType("comfy.model_management")
    calls = []
    mm.unload_all_models = lambda *a, **k: calls.append("unload")
    mm.soft_empty_cache = lambda force=False: calls.append(("empty", force))
    comfy.model_management = mm
    monkeypatch.setitem(sys.modules, "comfy", comfy)
    monkeypatch.setitem(sys.modules, "comfy.model_management", mm)
    assert RT.hook_memory_release() and RT.hook_memory_release()          # idempotent
    dm = FakeMOSS()
    x, t, ctx = inputs()
    r = reader(adapter(tmp_path))
    run(dm, r, x, t, ctx)
    mm.soft_empty_cache()                                                 # the routine one: nothing is dropped
    assert RT.STORE.cache is not None
    mm.soft_empty_cache(force=True)
    assert RT.STORE.cache is None
    run(dm, r, x, t, ctx)
    mm.unload_all_models()
    assert RT.STORE.cache is None and calls == [("empty", False), ("empty", True), "unload"]


def test_a_reader_does_not_pin_its_adapter_in_ram(tmp_path):
    """ComfyUI keeps node outputs (readers) around. The adapter is looked up by path, read again when it was dropped,
    and the K/V made with it stay valid because its identity is the file, not the object."""
    import gc
    import weakref
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    token, alive = ad.token, weakref.ref(ad)
    r = reader(ad)
    first = run(dm, r, x, t, ctx)
    del ad
    for i in range(AD.KEEP_ON_CPU):
        AD.load(write_adapter(tmp_path / f"other{i}.safetensors", adapter_state(seed=20 + i)))
    gc.collect()
    assert alive() is None                                    # the reader did not keep it
    assert torch.allclose(run(dm, r, x, t, ctx), first, **CLOSE)
    assert r.adapter.token == token and r.stats["encodes"] == 1 and RT.STORE.encodes == 1


def test_model_token_is_not_id():
    a, b = FakeMOSS(), FakeMOSS()
    assert RT.model_token(a) == RT.model_token(a) != RT.model_token(b)


# ------------------------------------------------------------------------------------------------------- on a patcher

def test_patch_clones_installs_and_goes_outermost(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    other = lambda executor, *a, **k: executor(*a, **k)   # noqa: E731
    p0 = FakePatcher(FakeBase(dm), {"diffusion_model": {"someone": [other]}})
    r = reader(adapter(tmp_path))
    p1 = r.patch(p0)
    assert p1 is not p0 and "snapref_moss" not in p0.wrappers["diffusion_model"]
    assert list(p1.wrappers["diffusion_model"]) == ["snapref_moss", "someone"]
    assert dm.layers[0].__dict__.get("_srm_installed")
    out = dm(x, t, ctx, transformer_options=p1.options())
    assert gap(out, dm(x, t, ctx, transformer_options=p0.options())) > 1e-6


def test_a_second_node_replaces_the_first(tmp_path):
    dm = FakeMOSS()
    x, t, ctx = inputs()
    ad = adapter(tmp_path)
    refs = ref_latents(2)
    p = FakePatcher(FakeBase(dm))
    first, second = reader(ad, refs[:1]), reader(ad, refs[1:])
    chained = second.patch(first.patch(p))
    assert chained.wrappers["diffusion_model"]["snapref_moss"] == [second.wrapper]
    out = dm(x, t, ctx, transformer_options=chained.options())
    assert torch.allclose(out, run(dm, reader(ad, refs[1:]), x, t, ctx), **CLOSE) and first.stats["calls"] == 0
