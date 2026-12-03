"""Real-weight forward smoke test; no server, workflows, or user images are used.

python smoke_real_model.py --comfy-root ../.. --checkpoint PATH --adapter PATH
Uses small random latents/text to test execution, not reference image quality.
"""
import argparse
import importlib.util
from pathlib import Path
import sys
import types


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--comfy-root", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    options = parser.parse_args()
    sys.path.insert(0, str(options.comfy_root.resolve()))
    # Prevent ComfyUI from parsing this script's own arguments.
    from comfy.cli_args import args
    args.use_pytorch_cross_attention = True
    import torch
    import comfy.sd
    import comfy.model_management as mm
    from comfy.patcher_extension import WrapperExecutor, WrappersMP
    here = Path(__file__).resolve().parent
    package = types.ModuleType("anima_role_ref_kv")
    package.__path__ = [str(here)]
    sys.modules[package.__name__] = package
    from anima_role_ref_kv.native import NativeEngine, load_adapter, inference_dtype
    from anima_role_ref_kv.state import RefState, make_wrapper

    torch.set_num_threads(4)
    torch.manual_seed(137)
    print("Loading real checkpoint:", options.checkpoint.name, flush=True)
    model = comfy.sd.load_diffusion_model(str(options.checkpoint), model_options={"dtype": torch.bfloat16})
    mm.load_models_gpu([model], force_full_load=True)
    net = model.get_model_object("diffusion_model")
    device, dtype = mm.get_torch_device(), inference_dtype(net)
    weights = load_adapter(str(options.adapter), pose=True)
    engine = NativeEngine(net, weights, device=device)
    role = torch.randn(1, 16, 1, 8, 8, device=device, dtype=dtype)
    pose = torch.randn_like(role)
    target = torch.randn_like(role)
    context = torch.randn(1, 16, 1024, device=device, dtype=dtype)
    sigma = torch.tensor([0.5], device=device)
    print("Model loaded:", len(net.blocks), "blocks; computation", dtype, flush=True)
    with torch.no_grad(), torch.autocast(device.type, dtype=dtype):
        baseline = engine.velocity(target, sigma, context)
        assert torch.isfinite(baseline).all()
        for name, role_ref, pose_ref in (("role-only", role, None), ("pose-only", None, pose),
                                         ("role-and-pose", role, pose)):
            cache = engine.references(role_ref, pose_ref, context, (8, 8))
            output = engine.velocity(target, sigma, context, cache)
            assert len(cache) == 40
            assert output.shape == target.shape and torch.isfinite(output).all()
            difference = (output - baseline).abs().mean().item()
            assert difference > 0
            print(f"PASS {name}: 40 KV layers, finite output, reference delta={difference:.6f}", flush=True)
            del cache, output
        # Exercise ComfyUI's actual wrapper dispatch with CFG-batched input and
        # only a pose source, not just the engine's direct Python API.
        state = RefState(model, net, weights, None, {}, pose_latent=pose.cpu())
        state.engine = engine
        state.device = device
        wrapper = make_wrapper(state)
        executor = WrapperExecutor.new_class_executor(net._forward, net, [wrapper])
        batch = torch.cat((target, target))
        contexts = torch.cat((context, -context))
        output = executor.execute(batch, sigma * 1000, context=contexts,
                                  transformer_options={"cond_or_uncond": [0, 1]})
        assert output.shape == batch.shape and torch.isfinite(output).all()
        print("PASS actual ComfyUI wrapper dispatch: pose-only, batched CFG", flush=True)
        state.clear()
    print("REAL MODEL SMOKE PASSED (execution only; no image-quality assessment)", flush=True)


if __name__ == "__main__":
    main()
