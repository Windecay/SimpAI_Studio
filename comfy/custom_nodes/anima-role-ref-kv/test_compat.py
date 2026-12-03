"""Regression checks for the 2.9B and pose-only support. Run with ComfyUI's Python, from this directory.

python test_compat.py --comfy-root ../.. [--adapter path] [--checkpoint path]
All numerical tests use small CPU tensors; checkpoint checks read shapes only.
"""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest

import torch

torch.set_num_threads(2)
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("refkv_selftest", HERE / "selftest.py")
upstream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstream)
from anima_role_ref_kv.native import (BASE_TO_29B, INSERTED_29B, TARGETS, NativeEngine,
                                     adapt_block_layout, inference_dtype, validate_model)
from anima_role_ref_kv.state import RefState


class CompatibilityTests(unittest.TestCase):
    def test_manifest_and_nonmutating_idempotent_remap(self):
        manifest = json.loads((HERE / "anima29_expansion.json").read_text())
        self.assertEqual(set(manifest["insertion_positions"]), INSERTED_29B)
        net = upstream.fake_net(width=24, ff=48)
        raw = upstream.comfy_state(net)
        original_keys = set(raw)
        mapped, blocks = adapt_block_layout(raw, 40)
        self.assertEqual(tuple(blocks), BASE_TO_29B)
        self.assertEqual(set(raw), original_keys)
        self.assertEqual(len(mapped), len(raw))
        for key, value in raw.items():
            parts = key.split(".")
            parts[2] = str(BASE_TO_29B[int(parts[2])])
            self.assertIs(mapped[".".join(parts)], value)
        self.assertIs(adapt_block_layout(mapped, 40)[0], mapped)
        self.assertIs(adapt_block_layout(raw, 28)[0], raw)

    def test_validation_rejects_gaps_and_wrong_models(self):
        net = upstream.fake_net(blocks=40, width=24, ff=48)
        raw = upstream.comfy_state(upstream.fake_net(width=24, ff=48))
        good = NativeEngine.validate(net, raw)
        self.assertEqual(len(good), 504)
        broken = dict(good)
        del broken["diffusion_model.blocks.39.mlp.layer2.lora_up.weight"]
        with self.assertRaises(ValueError):
            NativeEngine.validate(net, broken)
        broken = dict(raw)
        broken["diffusion_model.blocks.27.mlp.layer2.lora_up.weight"] = torch.zeros(48, 128)
        with self.assertRaisesRegex(ValueError, "Shape mismatch"):
            NativeEngine.validate(net, broken)
        with self.assertRaises(ValueError):
            adapt_block_layout(raw, 52)
        with self.assertRaises(ValueError):
            adapt_block_layout(good, 28)
        net.llm_adapter = torch.nn.Identity()
        validate_model(net)

    def test_inserted_layers_use_base_and_original_layers_get_delta(self):
        for dtype in (torch.float32, torch.bfloat16):
            net = upstream.fake_net(blocks=40, width=24, ff=48, dtype=dtype)
            raw = upstream.comfy_state(upstream.fake_net(width=24, ff=48))
            for key, weight in raw.items():
                if key.endswith(".weight"):
                    weight.fill_(0.01)
            engine = NativeEngine(net, raw, device="cpu")
            linear = torch.nn.Linear(24, 24, bias=False, dtype=dtype)
            x = torch.ones(1, 2, 24, dtype=dtype)
            base = linear(x)
            for i in INSERTED_29B:
                torch.testing.assert_close(engine.linear(linear, x, i, "self_attn.q_proj"), base,
                                           rtol=0, atol=0)
            self.assertFalse(torch.equal(engine.linear(linear, x, 39, "self_attn.q_proj"), base))

    def test_quantized_storage_uses_computation_dtype(self):
        net = torch.nn.Module()
        net.weight = torch.nn.Parameter(torch.zeros(1, dtype=torch.int8), requires_grad=False)
        net.dtype = torch.bfloat16
        self.assertEqual(inference_dtype(net), torch.bfloat16)
        net.dtype = torch.int8
        with self.assertRaises(ValueError):
            inference_dtype(net)

    def test_pose_only_cache_passes_none_role_and_caches(self):
        net = upstream.fake_net(width=24, ff=48)
        state = RefState(None, net, {}, None, {}, pose_latent=torch.ones(1, 16, 1, 4, 4))
        calls = []
        cache = [(torch.zeros(1), torch.zeros(1))]
        def references(role, pose, ctx, hw, *, empty=None, transformer_options=None):
            calls.append((role, pose.shape, hw))
            return cache
        state.engine = types.SimpleNamespace(references=references)
        state.device = torch.device("cpu")
        self.assertIs(state.kv(net, (4, 4), torch.zeros(1)), cache)
        self.assertIs(state.kv(net, (4, 4), torch.zeros(1)), cache)
        self.assertEqual(calls, [(None, torch.Size([1, 16, 1, 4, 4]), (4, 4))])


class ComfyIntegrationTests(unittest.TestCase):
    def test_apply_pose_only_and_no_images_error(self):
        from anima_role_ref_kv import apply as module
        from unittest.mock import patch
        net = upstream.fake_net(blocks=40, width=24, ff=48)
        net.llm_adapter = torch.nn.Identity()
        model = types.SimpleNamespace(get_model_object=lambda name: net)
        calls = []
        patched = types.SimpleNamespace(add_wrapper_with_key=lambda *args: calls.append(args))
        model.clone = lambda: patched
        raw = upstream.comfy_state(upstream.fake_net(width=24, ff=48))
        pose = torch.zeros(1, 16, 16, 3)
        with patch.object(module.folder_paths, "get_full_path_or_raise", return_value="adapter"), \
             patch.object(module, "load_adapter", return_value=raw) as load, \
             patch.object(module.AnimaRoleRefKVApply, "_reference_latent",
                          return_value=torch.zeros(1, 16, 1, 2, 2)) as encode:
            result = module.AnimaRoleRefKVApply().apply(model, object(), adapter="adapter", pose_image=pose)
            self.assertIs(result[0], patched)
            self.assertEqual(len(calls), 2)
            load.assert_called_once_with("adapter", pose=True)
            self.assertEqual(encode.call_count, 1)
            self.assertTrue(encode.call_args.kwargs["pose"])
            with self.assertRaisesRegex(ValueError, "Connect a character"):
                module.AnimaRoleRefKVApply().apply(model, object(), adapter="adapter")
        schema = module.AnimaRoleRefKVApply.INPUT_TYPES()
        self.assertIn("image", schema["optional"])
        self.assertIn("pose_image", schema["optional"])

    def test_actual_comfy_blocks_40_layer_reference_and_velocity(self):
        from comfy.ldm.cosmos.predict2 import MiniTrainDIT
        torch.manual_seed(71)
        # Same block implementation as Anima, without its unrelated large text adapter.
        base = MiniTrainDIT(max_img_h=16, max_img_w=16, max_frames=2,
                            in_channels=16, out_channels=16, patch_spatial=2,
                            patch_temporal=1, model_channels=24, num_blocks=28,
                            num_heads=1, mlp_ratio=2, crossattn_emb_channels=16,
                            pos_emb_cls="rope3d", use_adaln_lora=True,
                            adaln_lora_dim=8, rope_enable_fps_modulation=False,
                            device="cpu", dtype=torch.float32, operations=torch.nn)
        expanded = copy.deepcopy(base)
        source = iter(range(28))
        blocks = []
        for i in range(40):
            if i in INSERTED_29B:
                block = copy.deepcopy(blocks[-1])
                for projection in (block.self_attn.output_proj, block.cross_attn.output_proj,
                                   block.mlp.layer2):
                    torch.nn.init.zeros_(projection.weight)
                    if projection.bias is not None:
                        torch.nn.init.zeros_(projection.bias)
            else:
                block = copy.deepcopy(base.blocks[next(source)])
            blocks.append(block)
        expanded.blocks = torch.nn.ModuleList(blocks)
        raw = upstream.comfy_state(base)
        for key, value in raw.items():
            if key.endswith(".weight"):
                value.normal_(0, 0.01)
        a, b = NativeEngine(base, raw, device="cpu"), NativeEngine(expanded, raw, device="cpu")
        x, role, pose, ctx = (torch.randn(1, 16, 1, 4, 4), torch.randn(1, 16, 1, 4, 4),
                              torch.randn(1, 16, 1, 4, 4), torch.randn(1, 3, 16))
        attention_calls = 0

        def count_attention(original, *args, **kwargs):
            nonlocal attention_calls
            attention_calls += 1
            return original(*args, **kwargs)

        options = {"transformer_options": {"optimized_attention_override": count_attention}}
        with torch.no_grad():
            for role_ref, pose_ref in ((role, None), (None, pose), (role, pose)):
                attention_calls = 0
                ka = a.references(role_ref, pose_ref, ctx, (4, 4), **options)
                kb = b.references(role_ref, pose_ref, ctx, (4, 4))
                n_refs = int(role_ref is not None) + int(pose_ref is not None)
                self.assertEqual(attention_calls, 2 * (len(base.blocks) - 1) * n_refs)
                self.assertEqual(len(kb), 40)
                for i, target in enumerate(BASE_TO_29B):
                    torch.testing.assert_close(ka[i][0], kb[target][0])
                    torch.testing.assert_close(ka[i][1], kb[target][1])
                attention_calls = 0
                ya = a.velocity(x, torch.tensor([0.6]), ctx, ka, **options)
                yb = b.velocity(x, torch.tensor([0.6]), ctx, kb)
                self.assertEqual(attention_calls, 2 * len(base.blocks))
                self.assertTrue(torch.isfinite(yb).all())
                torch.testing.assert_close(ya, yb)
                self.assertFalse(torch.allclose(yb, b.velocity(x, torch.tensor([0.6]), ctx)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--comfy-root", type=Path)
    parser.add_argument("--adapter", type=Path, action="append", default=[])
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CompatibilityTests)
    if args.comfy_root:
        sys.path.insert(0, str(args.comfy_root.resolve()))
        from comfy.cli_args import args as comfy_args
        comfy_args.cpu = True
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(ComfyIntegrationTests))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    if args.adapter:
        from safetensors.torch import load_file
        from safetensors import safe_open
        from anima_role_ref_kv.native import load_adapter
        net = upstream.fake_net(blocks=40)
        for path in args.adapter:
            raw = load_file(str(path))
            weights = NativeEngine.validate(net, raw)
            assert len(weights) in (336, 504)
            if args.checkpoint:
                with safe_open(str(args.checkpoint), framework="pt") as checkpoint:
                    for key, value in weights.items():
                        if key.endswith("lora_down.weight"):
                            module = key.removeprefix("diffusion_model.").removesuffix(".lora_down.weight")
                            shape = checkpoint.get_slice("net." + module + ".weight").get_shape()
                            assert value.shape[1] == shape[1], (key, shape)
                            up = weights[key.replace("lora_down", "lora_up")]
                            assert up.shape[0] == shape[0], (key, shape)
            print(f"REAL WEIGHTS OK: {path.name}: {len(weights)} tensors, 28 -> 40 blocks", flush=True)
            if args.comfy_root:
                with safe_open(str(path), framework="pt") as handle:
                    supports_pose = (handle.metadata() or {}).get("pose_reference") == "true"
                if supports_pose:
                    load_adapter(str(path), pose=True)
                else:
                    try:
                        load_adapter(str(path), pose=True)
                    except ValueError as error:
                        assert "v3.0" in str(error)
                    else:
                        raise AssertionError("A character-only adapter accepted a pose input")
                print(f"POSE METADATA GUARD OK: {path.name}: supports_pose={supports_pose}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
