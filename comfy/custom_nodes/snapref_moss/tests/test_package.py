"""Files and pictures: the adapter file, the picture preparation, the optional background removal, the package as
ComfyUI loads it, and the two nodes with ComfyUI stubbed out."""
import importlib
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import types

import numpy as np
import pytest
import torch
from PIL import Image

from conftest import ROOT, load_package
from fake_moss import (FakeBase, FakeMOSS, FakePatcher, adapter_meta, adapter_state, inputs, write_adapter)

AD = importlib.import_module("srm.core.adapter")
IM = importlib.import_module("srm.core.imaging")
MT = importlib.import_module("srm.core.matting")
RT = importlib.import_module("srm.core.runtime")
CP = importlib.import_module("srm.core.compat")


# ------------------------------------------------------------------------------------------------------ adapter file

def test_adapter_loads_float32_and_bf16_alike(tmp_path):
    state = adapter_state(dtype=torch.float32)
    a = AD.load(write_adapter(tmp_path / "f32.safetensors", state))
    half = {k: (v.to(torch.bfloat16) if k.startswith(("read.", "draw.")) else v) for k, v in state.items()}
    b = AD.load(write_adapter(tmp_path / "bf16.safetensors", half))
    assert (tmp_path / "bf16.safetensors").stat().st_size < 0.6 * (tmp_path / "f32.safetensors").stat().st_size
    ra, da, _ = a.on(torch.device("cpu"), torch.bfloat16)        # the model computes in bf16: both files give the same
    rb, db, _ = b.on(torch.device("cpu"), torch.bfloat16)
    for i in range(a.layers):
        for t in ra.targets:
            assert torch.equal(ra.layer(i)[t].A, rb.layer(i)[t].A) and torch.equal(ra.layer(i)[t].B, rb.layer(i)[t].B)
    assert torch.equal(a.lam, b.lam) and a.lam.dtype == torch.float32 and a.role.dtype == torch.float32
    assert a.scale == 1.0 and (a.layers, a.heads, a.dim) == (3, 2, 32)


def test_adapter_is_shared_and_keeps_one_device_copy(tmp_path):
    path = write_adapter(tmp_path / "a.safetensors")
    a = AD.load(path)
    assert AD.load(path) is a
    r1, d1, role = a.on(torch.device("cpu"), torch.float64)
    assert a.on(torch.device("cpu"), torch.float64)[0] is r1 and a.device_bytes > 0
    r2 = a.on(torch.device("cpu"), torch.float32)[0]             # another dtype replaces the copy
    assert r2 is not r1 and r2.layer(0)["q"].A.dtype == torch.float32
    a.release()
    assert a.device_bytes == 0
    write_adapter(path, adapter_state(seed=9))                   # the file changed on disk: read again
    assert AD.load(path) is not a
    for i in range(AD.KEEP_ON_CPU + 1):
        AD.load(write_adapter(tmp_path / f"more{i}.safetensors"))
    assert len(AD._loaded) == AD.KEEP_ON_CPU


@pytest.mark.parametrize("meta, text", [
    (dict(format="anima_ref_kv/1"), "for Anima"),
    (dict(format="snapref-moss/9"), "newer version of this node"),
    (dict(wiring="T0"), "TA adapters only"),
])
def test_wrong_files_say_what_they_are(tmp_path, meta, text):
    with pytest.raises(AD.AdapterError, match=text):
        AD.load(write_adapter(tmp_path / "x.safetensors", meta=adapter_meta(**meta)))


def test_damaged_files_say_so(tmp_path):
    state = adapter_state()
    del state["read.layers.1.v.B"]
    with pytest.raises(AD.AdapterError, match="1 tensors missing"):
        AD.load(write_adapter(tmp_path / "missing.safetensors", state))
    with pytest.raises(AD.AdapterError, match="lam is"):
        AD.load(write_adapter(tmp_path / "lam.safetensors", meta=adapter_meta(heads=5)))
    from safetensors.torch import save_file
    save_file({"w": torch.zeros(2)}, str(tmp_path / "lora.safetensors"))
    with pytest.raises(AD.AdapterError, match="not a SnapRef Moss adapter"):
        AD.read_meta(str(tmp_path / "lora.safetensors"))
    whole = pathlib.Path(write_adapter(tmp_path / "cut.safetensors")).read_bytes()
    (tmp_path / "cut.safetensors").write_bytes(whole[:200])
    with pytest.raises(AD.AdapterError, match="incomplete"):
        AD.read_meta(str(tmp_path / "cut.safetensors"))


def _tool():
    spec = importlib.util.spec_from_file_location("srm_convert_tool", ROOT / "tools" / "convert_adapter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bf16_conversion_changes_nothing_the_node_uses(tmp_path):
    T = _tool()
    src = write_adapter(tmp_path / "f32.safetensors", adapter_state(dtype=torch.float32))
    meta = T.convert(src, str(tmp_path / "bf16.safetensors"), "bf16", {"name": "candidate"})
    assert meta["format"] == "snapref-moss/1" and meta["dtype"] == "bfloat16" and meta["name"] == "candidate"
    r = T.check(src, str(tmp_path / "bf16.safetensors"))
    assert r["ok"] and r["differ"] == 0 and r["tensors"] == len(adapter_state())
    assert AD.load(str(tmp_path / "bf16.safetensors")).stored == {"bfloat16"}


def test_fp8_file_is_read_back_into_bf16(tmp_path):
    """float8_e4m3fn values with a float32 scale per row: a quarter of the size, every value rounded a little"""
    from test_runtime import gap, reader, run, stock
    T = _tool()
    src = write_adapter(tmp_path / "f32.safetensors", adapter_state(dtype=torch.float32))
    dst = str(tmp_path / "fp8.safetensors")
    meta = T.convert(src, dst, "fp8")
    assert meta["dtype"].startswith("float8_e4m3fn") and meta["format"] == "snapref-moss/1"
    raw, _ = T.read(dst)
    assert raw["read.layers.0.q.A"].dtype == torch.float8_e4m3fn and raw["read.layers.0.q.A_scale"].shape == (4, 1)
    assert raw["draw.layers.2.o.B_scale"].dtype == torch.float32 and raw["lam"].dtype == torch.float32
    assert float(raw["read.layers.0.q.A"].float().abs().amax(dim=1).min()) == 448.0      # every row uses the full range
    a, b = AD.load(src), AD.load(dst)
    assert a.stored == {"float32"} and b.stored == {"float8_e4m3fn"}
    assert torch.equal(a.lam, b.lam) and torch.equal(a.role, b.role)                     # lam and role are not rounded
    assert not any(k.endswith("_scale") for k in list(b.read) + list(b.draw))
    cpu = torch.device("cpu")
    (ra, da, _), (rb, db, _) = a.on(cpu, torch.bfloat16), b.on(cpu, torch.bfloat16)
    want = T.matrices(raw)                                                               # the tool and the node agree
    assert torch.equal(rb.layer(0)["q"].A, want["read.layers.0.q.A"]) and torch.equal(db.layer(2)["o"].B, want["draw.layers.2.o.B"])
    errs = [float((x.float() - y.float()).norm() / x.float().norm())
            for bank_a, bank_b in ((ra, rb), (da, db)) for i in range(a.layers) for t in bank_a.targets
            for x, y in ((bank_a.layer(i)[t].A, bank_b.layer(i)[t].A), (bank_a.layer(i)[t].B, bank_b.layer(i)[t].B))]
    assert 0.0 < max(errs) < 0.05
    r = T.check(src, dst)
    assert r["ok"] and r["differ"] > 0 and 0.0 < r["worst_rel_err"] < 0.05
    with pytest.raises(SystemExit, match="already an FP8 file"):
        T.convert(dst, str(tmp_path / "again.safetensors"), "fp8")
    # and the read it gives is the float32 file's read, a little off: far closer to it than to no reference at all
    dm = FakeMOSS()
    x, t, ctx = inputs()
    with torch.no_grad():
        base, full, small = stock(dm, x, t, ctx), run(dm, reader(a), x, t, ctx), run(dm, reader(b), x, t, ctx)
    assert 0.0 < gap(small, full) < 0.1 * gap(full, base)


def test_v4_fp8_preserves_branch_gates_and_decodes_multi_matrices(tmp_path):
    tool = _tool()
    tensors = adapter_state(dtype=torch.float32)
    tensors["character.lam"] = tensors["lam"].clone()
    group = adapter_state(seed=7, dtype=torch.float32)
    tensors.update({"multi." + key: value for key, value in group.items()})
    meta = adapter_meta(character_rank=adapter_meta()["rank"] // 2, multi=adapter_meta())
    src = write_adapter(tmp_path / "v4.safetensors", tensors, meta)
    dst = str(tmp_path / "v4_fp8.safetensors")
    tool.convert(src, dst, "fp8")
    raw, _ = tool.read(dst)
    adapter = AD.load(dst)
    for name in ("character.lam", "multi.lam", "multi.role"):
        assert raw[name].dtype == torch.float32 and torch.equal(raw[name], tensors[name])
    expected = tool.matrices(raw)
    for bank in ("read", "draw"):
        for key, matrix in getattr(adapter.multi, bank).items():
            full = f"multi.{bank}.{key}"
            assert raw[full].dtype == torch.float8_e4m3fn
            assert matrix.dtype == torch.bfloat16 and torch.equal(matrix, expected[full])
    assert tool.check(src, dst)["ok"]


def test_read_meta_reads_the_header_only(tmp_path):
    path = write_adapter(tmp_path / "a.safetensors", meta=adapter_meta(step=17000))
    assert AD.read_meta(path)["step"] == 17000


# ---------------------------------------------------------------------------------------------------------- pictures

@pytest.mark.parametrize("size", [(1200, 1800), (1024, 1024), (640, 480), (333, 517), (4000, 500), (20, 30)])
def test_fit_ref_is_at_most_half_a_megapixel_on_the_token_grid(size):
    img = Image.new("RGB", size, (10, 200, 30))
    ref, geom = IM.fit_ref(img)
    w, h = ref.size
    assert w % 16 == 0 and h % 16 == 0 and w * h <= IM.REF_MAX_PIXELS
    assert w <= max(16, size[0]) and h <= max(16, size[1])                       # never enlarged (beyond one token)
    assert (geom[4] - geom[2], geom[5] - geom[3]) == (w, h)
    assert IM.grid(w, h) == (h // 16, w // 16)


def test_transparency_goes_on_white_and_becomes_the_mask():
    rgba = np.zeros((64, 64, 4), dtype=np.uint8)
    rgba[:, :32] = (200, 20, 20, 255)                                            # left half: opaque red
    rgba[:, 32:] = (0, 0, 0, 0)                                                  # right half: transparent, black underneath
    rgb, alpha = IM.to_rgb(Image.fromarray(rgba, "RGBA"))
    a = np.asarray(rgb)
    assert (a[:, :32] == (200, 20, 20)).all() and (a[:, 32:] == 255).all()
    assert alpha is not None and alpha[:, :32].min() == 255 and alpha[:, 32:].max() == 0
    assert IM.to_rgb(Image.fromarray(np.full((8, 8, 4), 255, dtype=np.uint8), "RGBA"))[1] is None    # opaque: no mask
    ref, geom = IM.fit_ref(rgb)
    fg = IM.token_mask_from_pixels(IM.fit_mask(alpha, (geom[0], geom[1]), tuple(geom[2:])))
    assert fg.reshape(4, 4).tolist() == [[True, True, False, False]] * 4


def test_load_image_mask_convention_and_whitening():
    rgb = Image.fromarray(np.full((32, 48, 3), 7, dtype=np.uint8), "RGB")
    mask = np.zeros((32, 48), dtype=np.float32)
    mask[:, 24:] = 1.0                                                           # Load Image: 1 = transparent
    mask[0, 0] = 0.5                                                             # a soft edge pixel
    alpha, note = IM.alpha_from_mask(mask, rgb.size)
    assert note == "" and alpha[5, 5] == 255 and alpha[5, 30] == 0
    white = np.asarray(IM.whiten_transparent(rgb, alpha))
    assert (white[:, 24:] == 255).all() and (white[1:, :24] == 7).all() and white[0, 0, 0] == 7     # only alpha 0 is painted
    assert IM.alpha_from_mask(np.zeros((64, 64), dtype=np.float32), rgb.size) == (None, "")          # Load Image's blank mask
    assert IM.alpha_from_mask(np.zeros((32, 48), dtype=np.float32), rgb.size) == (None, "")          # nothing masked
    assert "does not match" in IM.alpha_from_mask(np.ones((10, 10), dtype=np.float32), rgb.size)[1]
    assert IM.alpha_from_mask(None, rgb.size) == (None, "")
    assert IM.image_to_pil(np.asarray(rgb, dtype=np.float32) / 255.0).tobytes() == rgb.tobytes()


def test_open_picture_applies_exif_orientation(tmp_path):
    img = Image.new("RGB", (40, 20), (1, 2, 3))
    exif = Image.Exif()
    exif[0x0112] = 6                                                             # rotate 90 degrees to display
    img.save(tmp_path / "phone.jpg", exif=exif)
    rgb, alpha = IM.open_picture(tmp_path / "phone.jpg")
    assert rgb.size == (20, 40) and alpha is None


def test_same_preparation_as_the_training_code():
    train = pathlib.Path(os.environ.get("SNAPREF_MOSS_TRAIN_OPT") or ROOT.parent / "experiments" / "train-opt")
    train = train / "mosstrain" / "imaging.py"
    if not train.is_file():
        pytest.skip(f"no training-side checkout at {train.parent}")
    spec = importlib.util.spec_from_file_location("train_imaging", train)
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)
    g = np.random.default_rng(0)
    for size in ((900, 1300), (512, 512), (1920, 1080), (300, 700)):
        rgba = g.integers(0, 256, (size[1], size[0], 4), dtype=np.uint8)
        rgba[: size[1] // 3, :, 3] = 0
        img = Image.fromarray(rgba, "RGBA")
        (a_rgb, a_alpha), (b_rgb, b_alpha) = IM.to_rgb(img), T.to_rgb(img)
        assert a_rgb.tobytes() == b_rgb.tobytes() and np.array_equal(a_alpha, b_alpha)
        (a_ref, a_geom), (b_ref, b_geom) = IM.fit_ref(a_rgb), T.fit_ref(b_rgb)
        assert a_ref.tobytes() == b_ref.tobytes() and a_geom == b_geom
        ma, mb = IM.fit_mask(a_alpha, a_geom[:2], a_geom[2:]), T.fit_mask(b_alpha, b_geom[:2], b_geom[2:])
        assert np.array_equal(ma, mb)
        assert np.array_equal(IM.token_mask_from_pixels(ma), T.token_mask_from_pixels(mb, 0.5))
        assert np.array_equal(IM.pixels(a_ref), T.pixels(b_ref))


# ------------------------------------------------------------------------------------------------ background removal

def test_matting_without_its_dependency_says_how_to_get_it(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)                        # import onnxruntime -> ImportError
    monkeypatch.setattr(MT, "_session", None)
    monkeypatch.setattr(MT, "search_dirs", [str(tmp_path)])
    st = MT.status()
    assert st["onnxruntime"] is False and st["ready"] is False and "pip install onnxruntime" in st["reason"]
    with pytest.raises(MT.Unavailable, match="pip install onnxruntime"):
        MT.isnetis_mask(Image.new("RGB", (64, 64)))


def test_matting_finds_a_model_file_in_the_model_folders(monkeypatch, tmp_path):
    monkeypatch.delenv("SNAPREF_MOSS_ISNETIS", raising=False)
    monkeypatch.setattr(MT, "search_dirs", [str(tmp_path / "a"), str(tmp_path / "b")])
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / MT.FILENAME).write_bytes(b"x")
    assert MT.find_model(download=False) == str(tmp_path / "b" / MT.FILENAME)
    monkeypatch.setenv("SNAPREF_MOSS_ISNETIS", str(tmp_path / "nope.onnx"))
    with pytest.raises(MT.Unavailable, match="not a file"):
        MT.find_model(download=False)


def test_matting_resize_matches_bilinear_half_pixel():
    a = np.random.default_rng(1).random((37, 53, 3), dtype=np.float32)
    out = MT._resize(a, 64, 29)
    assert out.shape == (29, 64, 3) and out.dtype == np.float32
    t = torch.nn.functional.interpolate(torch.from_numpy(a).permute(2, 0, 1)[None], size=(29, 64), mode="bilinear", align_corners=False)
    assert np.abs(out - t[0].permute(1, 2, 0).numpy()).max() < 1e-4              # OpenCV (when installed) and torch agree
    assert MT._resize(a[:, :, :1], 10, 10).shape == (10, 10, 1)


# ------------------------------------------------------------------------------------------- the package in ComfyUI

def test_the_folder_is_the_custom_node():
    for name in ("__init__.py", "nodes.py", "web/snapref_moss.js", "core/runtime.py", "pyproject.toml"):
        assert (ROOT / name).is_file(), name
    pkg = load_package()
    assert pkg.NODE_CLASS_MAPPINGS == {} and pkg.WEB_DIRECTORY is None           # no ComfyUI here: nothing registered
    assert "comfy" not in sys.modules or isinstance(sys.modules["comfy"], types.ModuleType)
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.comfy]" in text and "dependencies = []" in text                 # nothing to install besides ComfyUI


@pytest.fixture
def comfy(tmp_path, monkeypatch):
    """a ComfyUI just big enough to import nodes.py: folder_paths and comfy.model_management"""
    models, inputs_dir = tmp_path / "models", tmp_path / "input"
    (models / "loras").mkdir(parents=True)
    inputs_dir.mkdir()
    fp = types.ModuleType("folder_paths")
    fp.models_dir = str(models)
    fp.folder_names_and_paths = {"loras": ([str(models / "loras")], {".safetensors"})}

    def get_filename_list(kind):
        out = []
        for d in fp.folder_names_and_paths[kind][0]:
            if pathlib.Path(d).is_dir():
                out += sorted(p.name for p in pathlib.Path(d).iterdir() if p.suffix == ".safetensors")
        return out

    def get_full_path(kind, name):
        for d in fp.folder_names_and_paths[kind][0]:
            if (pathlib.Path(d) / name).is_file():
                return str(pathlib.Path(d) / name)
        return None

    fp.get_filename_list, fp.get_full_path = get_filename_list, get_full_path
    fp.get_input_directory = lambda: str(inputs_dir)
    fp.get_annotated_filepath = lambda name: str(inputs_dir / name)
    fp.exists_annotated_filepath = lambda name: (inputs_dir / name).is_file()
    cm, mm = types.ModuleType("comfy"), types.ModuleType("comfy.model_management")
    mm.unload_all_models = lambda *a, **k: None
    mm.soft_empty_cache = lambda force=False: None
    cm.model_management = mm
    for name, mod in (("folder_paths", fp), ("comfy", cm), ("comfy.model_management", mm)):
        monkeypatch.setitem(sys.modules, name, mod)
    for name in [n for n in sys.modules if n == "srm_node" or n.startswith("srm_node.")]:
        monkeypatch.delitem(sys.modules, name)
    pkg = load_package("srm_node")
    monkeypatch.setitem(sys.modules, "srm_node", pkg)
    yield types.SimpleNamespace(pkg=pkg, nodes=sys.modules["srm_node.nodes"], models=models, inputs=inputs_dir, fp=fp, tmp=tmp_path)
    for name in [n for n in sys.modules if n == "srm_node" or n.startswith(("srm_node.", "srm_copy"))]:
        sys.modules.pop(name, None)


def test_nodes_register_once(comfy, tmp_path, caplog):
    pkg = comfy.pkg
    assert set(pkg.NODE_CLASS_MAPPINGS) == {"SnapRefMoss", "SnapRefMossAdvanced"} and pkg.WEB_DIRECTORY == "./web"
    assert pkg.NODE_DISPLAY_NAME_MAPPINGS == {"SnapRefMoss": "SnapRef Moss", "SnapRefMossAdvanced": "SnapRef Moss (Advanced)"}
    assert (comfy.models / "snapref_moss").is_dir() and "snapref_moss" in comfy.fp.folder_names_and_paths
    copy = tmp_path / "another-folder-name"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))
    with caplog.at_level("WARNING", logger="snapref_moss"):
        second = load_package("srm_copy", copy)
    assert second.NODE_CLASS_MAPPINGS == {} and second.WEB_DIRECTORY is None
    assert "Keep only one SnapRef Moss" in caplog.text


def test_node_inputs_use_one_linear_scale(comfy):
    N = comfy.nodes
    simple, adv = N.SnapRefMoss.INPUT_TYPES(), N.SnapRefMossAdvanced.INPUT_TYPES()
    for spec in (simple, adv):
        for group in spec.values():
            for name, (kind, *opt) in group.items():
                if kind == "FLOAT":
                    o = opt[0]
                    if name == "style_share":
                        assert (o["min"],o["default"],o["max"]) == (-1,-1,1)
                        continue
                    assert o["min"] == 0.0 and o["default"] == 1.0 and "LINEAR" in o["tooltip"] or name == "fidelity", name
    assert simple["required"]["reference_1"][0][0] == "none" and simple["required"]["reference_1"][1]["image_upload"] is True
    assert [k for k in simple["optional"] if k.startswith("reference_")] == [f"reference_{i}" for i in range(2,9)]
    assert adv["required"]["background"][0] == ["auto", "remove", "keep"]
    assert simple["required"]["adapter"][0] == [N.NO_ADAPTER]                    # no file yet: the node still loads


def test_adapter_files_are_found_in_both_folders(comfy):
    N = comfy.nodes
    write_adapter(comfy.models / "snapref_moss" / "snapref_moss_v1.safetensors")
    write_adapter(comfy.models / "loras" / "SnapRef_Moss_v1_bf16.safetensors")
    write_adapter(comfy.models / "loras" / "some_other_lora.safetensors")
    names = N.adapter_files()
    assert names == ["snapref_moss_v1.safetensors", "loras/SnapRef_Moss_v1_bf16.safetensors"]
    assert pathlib.Path(N.adapter_path(names[0])).parent.name == "snapref_moss"
    assert pathlib.Path(N.adapter_path(names[1])).parent.name == "loras"
    with pytest.raises(RuntimeError, match="no adapter file"):
        N.adapter_path(N.NO_ADAPTER)
    with pytest.raises(RuntimeError, match="was not found"):
        N.adapter_path("gone.safetensors")


class _VAE:
    """a 16x VAE stand-in: 6 channels, each token the mean of its pixel block"""

    def encode(self, pixels):
        b, h, w, _ = pixels.shape
        p = pixels.to(torch.float64).reshape(b, h // 16, 16, w // 16, 16, 3).mean((2, 4))
        return torch.cat([p, 1.0 - p], dim=-1).permute(0, 3, 1, 2).contiguous()


def _patcher():
    dm = FakeMOSS()
    base = FakeBase(dm)
    base.process_latent_in = lambda latent: latent * 0.5
    p = FakePatcher(base)
    p.get_model_object = lambda name: getattr(base, name)
    return dm, p


def _png(path, size=(96, 64), transparent_right=False):
    a = np.random.default_rng(3).integers(0, 256, (size[1], size[0], 4), dtype=np.uint8)
    a[:, :, 3] = 255
    if transparent_right:
        a[:, size[0] // 2:, 3] = 0
    Image.fromarray(a, "RGBA").save(path)
    return path


def test_style_mixed_and_shared_reads(comfy, monkeypatch):
    import hashlib
    N = comfy.nodes
    monkeypatch.setattr(N.RT, "_comfy_ops", lambda: N.RT.TorchOps())
    monkeypatch.setattr(N.compat, "check_model", lambda dm, token=None: None)
    root = comfy.models / "snapref_moss"
    write_adapter(root / "base.safetensors")
    base = hashlib.sha256((root / "base.safetensors").read_bytes()).hexdigest()
    write_adapter(root / "style.safetensors", adapter_state(seed=9),
                  adapter_meta(arm="v4_style", branch=dict(base_sha256=base)))
    _png(comfy.inputs / "a.png", transparent_right=True)
    _png(comfy.inputs / "b.png", size=(112,64), transparent_right=True)
    dm,p = _patcher()
    node=N.SnapRefMoss()
    def reader(mode, share=.5, name="style.safetensors", a="a.png", b="none", **kw):
        (m,) = node.apply(p,_VAE(),name,1.,1.,mode=mode,style_share=share,reference_1=a,reference_2=b,**kw)
        return m.wrappers["diffusion_model"]["snapref_moss"][0].__self__
    x,t,ctx = inputs()
    def forward(r):
        return dm(x,t,ctx,transformer_options=r.direct_options())
    assert reader("Auto").refs[0].keep is None
    assert reader("image", name="base.safetensors").refs[0].keep is not None
    with pytest.raises(ValueError,match="style adapter"):
        reader("Style", name="base.safetensors")
    char = forward(reader("Character",name="base.safetensors"))
    style = forward(reader("Style",a="b.png"))
    assert torch.equal(forward(reader("Mix",0,b="b.png")),char)
    assert torch.equal(forward(reader("Mix",1,b="b.png")),style)
    dual = reader("Mix",b="b.png")
    mix = forward(dual)
    assert dual.refs[0].keep is not None and dual.style_reader.refs[0].keep is None
    assert torch.equal(forward(dual),mix)
    assert not torch.equal(mix,char) and not torch.equal(mix,style)
    def independent(c, s):
        return reader("Mix", -1, b="b.png", character_strength=c, style_strength=s)
    assert torch.equal(forward(independent(.5,.5)),mix)
    assert torch.equal(forward(independent(1,0)),char)
    assert torch.equal(forward(independent(0,1)),style)
    for s in (.5, 1, 1.5):
        r = independent(1, s)
        assert r.strength == 1 and r.style_reader.strength == s
    assert node.apply(p,_VAE(),"style.safetensors",1.,1.,mode="Character & Style",
                      reference_1="a.png",character_strength=0,style_strength=0)[0] is p
    assert reader("Mix",-1,character_strength=.8,style_strength=2).strength == .8
    assert reader("Mix",.6).strength == 1
    with pytest.raises(ValueError, match="strengths"):
        independent(1, float("nan"))
    assert torch.equal(forward(reader("Character & Style")),forward(reader("Mix",b="a.png")))
    (m,) = node.apply(p,_VAE(),"style.safetensors",1.,1.,mode="Mix",mix_roles="style,char,char,char,char,char,char,char",
                      reference_1="b.png",reference_8="a.png")
    swapped = m.wrappers["diffusion_model"]["snapref_moss"][0].__self__
    assert torch.equal(mix, forward(swapped))


def test_unified_adapter_character_and_style_without_base(tmp_path):
    import hashlib
    spec = importlib.util.spec_from_file_location("bundle", ROOT/"tools/bundle_v4.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    a = adapter_state()
    b = adapter_state(seed=7)
    base = tmp_path/"base.safetensors"
    write_adapter(base,a)
    merged = {k: torch.cat([v,b[k]],dim=0 if k.endswith(".A") else 1)
              if k.endswith((".A",".B")) else v for k,v in a.items()}
    merged["lam"] = a["lam"] + b["lam"]
    meta=adapter_meta(rank=2*adapter_meta()["rank"],arm="v4_style",
                      branch={"base_sha256":hashlib.sha256(base.read_bytes()).hexdigest()})
    style=write_adapter(tmp_path/"style.safetensors",merged,meta)
    output=tmp_path/"combined.safetensors"
    tool.bundle(base,style,output)
    base.unlink()
    ad=AD.load(str(output))
    assert torch.equal(ad.character.lam,a["lam"]) and torch.equal(ad.lam,merged["lam"])
    assert ad.token != ad.character.token
    assert all(torch.equal(t,a["read."+k]) for k,t in ad.character.read.items())
    r=RT.Reader(ad.character, [])
    assert r.adapter is ad.character


def test_simple_node_end_to_end(comfy, monkeypatch):
    N = comfy.nodes
    N._warned.clear()
    monkeypatch.setitem(sys.modules, "onnxruntime", None)                        # no background removal on this machine
    monkeypatch.setattr(N.matting, "_session", None)
    monkeypatch.setattr(N.RT, "_comfy_ops", lambda: N.RT.TorchOps())
    monkeypatch.setattr(N.compat, "check_model", lambda dm, token=None: None)
    write_adapter(comfy.models / "snapref_moss" / "a.safetensors")
    _png(comfy.inputs / "cut.png", transparent_right=True)
    _png(comfy.inputs / "flat.png")
    dm, p = _patcher()
    node = N.SnapRefMoss()
    kw = dict(model=p, vae=_VAE(), adapter="a.safetensors", strength=1.0, fidelity=1.0)
    assert node.apply(**kw, reference_1="none")[0] is p                          # no picture: passed through
    assert node.apply(**dict(kw, strength=0.0), reference_1="cut.png")[0] is p   # strength 0: passed through
    assert node.apply(**kw, reference_1="cut.png", weight_1=0.0)[0] is p         # weight 0: the picture is ignored
    (m,) = node.apply(**kw, reference_1="cut.png", reference_2="flat.png", weight_2=0.5)
    reader = m.wrappers["diffusion_model"]["snapref_moss"][0].__self__
    cut, flat = reader.refs
    assert tuple(cut.latent.shape) == (1, 6, 4, 6) and cut.keep.tolist() == [0, 1, 2, 6, 7, 8, 12, 13, 14, 18, 19, 20]
    assert "alpha" in cut.note and flat.keep is None and "no background removal" in flat.note and flat.weight == 0.5
    assert any("background not removed" in w for w in N._warned)
    x, t, ctx = inputs()
    with torch.no_grad():
        out = dm(x, t, ctx, transformer_options=m.options())
        assert float((out - dm(x, t, ctx, transformer_options=p.options())).abs().max()) > 1e-6
    assert N.SnapRefMoss.VALIDATE_INPUTS(reference_1="cut.png", reference_2="none") is True
    assert "Invalid image file" in N.SnapRefMoss.VALIDATE_INPUTS(reference_1="gone.png")
    assert N.SnapRefMoss.IS_CHANGED(reference_1="cut.png") != N.SnapRefMoss.IS_CHANGED(reference_1="flat.png")


def test_advanced_node_end_to_end(comfy, monkeypatch):
    N = comfy.nodes
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    monkeypatch.setattr(N.matting, "_session", None)
    monkeypatch.setattr(N.RT, "_comfy_ops", lambda: N.RT.TorchOps())
    monkeypatch.setattr(N.compat, "check_model", lambda dm, token=None: None)
    write_adapter(comfy.models / "snapref_moss" / "a.safetensors")
    dm, p = _patcher()
    image = torch.rand(2, 64, 96, 3)                                             # a batch: the first picture is used
    mask = torch.zeros(1, 64, 96)
    mask[:, :, 48:] = 1.0
    node = N.SnapRefMossAdvanced()
    kw = dict(model=p, vae=_VAE(), adapter="a.safetensors", image_1=image, strength=0.8, fidelity=0.5)
    (m,) = node.apply(**kw, background="auto", mask_1=mask)
    reader = m.wrappers["diffusion_model"]["snapref_moss"][0].__self__
    assert reader.refs[0].keep.numel() == 12 and reader.strength == 0.8 and reader.uncond_scale == 0.5
    (m,) = node.apply(**kw, background="keep", mask_1=mask)
    assert m.wrappers["diffusion_model"]["snapref_moss"][0].__self__.refs[0].keep is None
    with pytest.raises(RuntimeError, match="needs a foreground mask"):
        node.apply(**kw, background="remove")                                    # no mask and no onnxruntime
    (m,) = node.apply(**kw, background="auto", image_2=image[1:], weight_2=0.25)
    assert [r.weight for r in m.wrappers["diffusion_model"]["snapref_moss"][0].__self__.refs] == [1.0, 0.25]
    # ComfyUI keeps a node's output while its inputs are unchanged: a MODEL made without background removal must not
    # be reused once background removal becomes available
    before = (N.SnapRefMossAdvanced.IS_CHANGED(background="auto"), N.SnapRefMoss.IS_CHANGED(reference_1="none"))
    monkeypatch.setattr(N.matting, "status", lambda: {"ready": True})
    after = (N.SnapRefMossAdvanced.IS_CHANGED(background="auto"), N.SnapRefMoss.IS_CHANGED(reference_1="none"))
    assert before == ("|bg:0", "|bg:0") and after == ("|bg:1", "|bg:1")
    assert N.SnapRefMossAdvanced.IS_CHANGED(background="keep") == "|bg:keep"


def test_wrong_model_adapter_or_vae_fail_at_the_node(comfy, monkeypatch):
    N = comfy.nodes
    monkeypatch.setattr(N.RT, "_comfy_ops", lambda: N.RT.TorchOps())
    write_adapter(comfy.models / "snapref_moss" / "a.safetensors")
    write_adapter(comfy.models / "snapref_moss" / "big.safetensors", adapter_state(layers=5), adapter_meta(layers=5))
    image = torch.rand(1, 64, 96, 3)
    node = N.SnapRefMossAdvanced()
    dm, p = _patcher()
    kw = dict(vae=_VAE(), image_1=image, strength=1.0, fidelity=1.0, background="keep")
    with pytest.raises(RuntimeError, match="MOSS-Image models only"):
        node.apply(model=FakePatcher(FakeBase(torch.nn.Linear(2, 2))), adapter="a.safetensors", **kw)
    monkeypatch.setattr(N.compat, "check_model", lambda dm, token=None: None)
    with pytest.raises(RuntimeError, match="5 layers"):
        node.apply(model=p, adapter="big.safetensors", **kw)

    class Wrong:
        def encode(self, pixels):
            return torch.zeros(1, 4, pixels.shape[1] // 8, pixels.shape[2] // 8)

    with pytest.raises(RuntimeError, match="VAE that belongs to MOSS-Image"):
        node.apply(model=p, adapter="a.safetensors", **dict(kw, vae=Wrong()))
    json.dumps(N.SnapRefMossAdvanced.INPUT_TYPES())                              # the node definition is plain JSON


def test_compat_check_names_what_is_missing():
    dm = FakeMOSS()
    del dm.layers[0].comfy_attention
    with pytest.raises(RuntimeError, match=r"Block\.comfy_attention"):
        CP.check_model(dm)


def _bare_model(name, module, **attrs):
    cls = type(name, (), {"__module__": module})
    dm = cls()
    for k, v in attrs.items():
        setattr(dm, k, v)
    return dm


def test_compat_check_says_update_comfyui_for_an_older_moss():
    # ComfyUI 0.42.x: MOSSImage has layers and time_embedding but not yet preprocess_refs
    old = _bare_model("MOSSImage", "comfy.ldm.moss_image.model", layers=[object()], time_embedding=object())
    with pytest.raises(RuntimeError, match=r"needs ComfyUI 0\.43\.0 or newer.*Update ComfyUI"):
        CP.check_model(old)


def test_compat_check_keeps_models_only_for_other_families():
    # ERNIE-Image also has layers and time_embedding: it is not a MOSS-Image model, and updating would not help
    ernie = _bare_model("ErnieImageModel", "comfy.ldm.ernie.model", layers=[object()], time_embedding=object())
    with pytest.raises(RuntimeError, match="MOSS-Image models only; the connected model is ErnieImageModel"):
        CP.check_model(ernie)
    with pytest.raises(RuntimeError, match="MOSS-Image models only"):
        CP.check_model(_bare_model("Anima", "comfy.ldm.cosmos.predict2"))
