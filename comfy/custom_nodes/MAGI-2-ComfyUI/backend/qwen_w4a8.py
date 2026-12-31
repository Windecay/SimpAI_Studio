"""Low-VRAM W4A8 streaming Qwen3.5-27B text encoder for MAGI-2 (<= 4 GiB VRAM).

Loads ``qwen3.5_27b_w4a8_int.safetensors`` (created with LatentFlow) using ``PreadSafetensors``,
keeps the 1.27 GB ``int8_tensorwise`` embedding table on CPU, and streams the 64 decoder layers
one layer at a time through CUDA (~250 MB packed per layer) via ``comfy_kitchen.w4a8_int8_linear``.
Only tokenizer / config JSON files are needed from ``tokenizer_dir`` (not the 55 GB BF16 shards).
"""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Callable

import torch
from torch import Tensor

from .pread_safetensors import PreadSafetensors
from .w4a8_ops import _clear_module_to_meta, _set_module_param, dequant_w4a8


class _MetaLinearW4A8:
    """Binds a single quantized nn.Linear's forward to W4A8 or int8_tensorwise weights on device."""

    @staticmethod
    def bind_w4a8(
        mod: torch.nn.Module,
        q: Tensor,
        sr: Tensor,
        sc: Tensor,
        cb: Tensor | None,
        bias: Tensor | None,
        gs: int,
        rot: int,
        bits: int,
        use_cuda_ck: bool,
    ) -> Callable:
        orig_fwd = mod.forward
        if use_cuda_ck and bits == 4:
            from .kitchen import function as kitchen

            cb_f = cb.float() if cb is not None else None
            bias_dev = bias

            def _fwd(x: Tensor) -> Tensor:
                orig_shape = x.shape
                x2 = x.reshape(-1, orig_shape[-1])
                if x2.dtype != torch.bfloat16:
                    x2 = x2.to(torch.bfloat16)
                out = kitchen("w4a8_int8_linear", x.device)(
                    x2, q, sr, sc, codebook=cb_f, bias=bias_dev,
                    group_size=gs, convrot_groupsize=rot, out_dtype=x.dtype,
                )
                return out.reshape(*orig_shape[:-1], out.shape[-1])

            mod.forward = _fwd
        else:
            w = dequant_w4a8(q, sr, sc, cb, group_size=gs, convrot_groupsize=rot, bits=bits, out_dtype=torch.bfloat16)
            _set_module_param(mod, "weight", w)
            if bias is not None:
                _set_module_param(mod, "bias", bias)
        return orig_fwd

    @staticmethod
    def bind_int8_tensorwise(mod: torch.nn.Module, q: Tensor, scale: Tensor, bias: Tensor | None) -> Callable:
        orig_fwd = mod.forward
        w = (q.float() * scale.float()).to(torch.bfloat16)
        _set_module_param(mod, "weight", w)
        if bias is not None:
            _set_module_param(mod, "bias", bias)
        return orig_fwd


def _use_torch_gated_delta_rule() -> None:
    """On gfx10, FLA's Triton kernels abort the process. Put the pure PyTorch functions back.

    ``use_kernelized_func`` replaces the module globals at import, and the forward looks them
    up at call time, so this still wins after ``modeling_qwen3_5`` has been imported. No effect
    on NVIDIA, or on ROCm archs where Triton GEMM is left on.
    """
    from .rocm_guard import skip_triton_bf16_gemm

    if not skip_triton_bf16_gemm():
        return
    import inspect

    from transformers.models.qwen3_5 import modeling_qwen3_5 as qwen35

    for name in (
        "torch_chunk_gated_delta_rule",
        "torch_recurrent_gated_delta_rule",
    ):
        fn = getattr(qwen35, name, None)
        if fn is not None:
            setattr(qwen35, name, inspect.unwrap(fn))


class W4A8JointTextEncoder:
    """Drop-in replacement for MAGI-2's ``JointTextEncoder`` running in < 4 GiB VRAM."""

    _BITS_BY_FORMAT = {"w3a8_int8": 3, "asym_w4a8_int8": 4, "w5a8_int8": 5, "w6a8_int8": 6}

    def __init__(
        self,
        qwen_w4a8_path: str | Path,
        tokenizer_dir: str | Path,
        device: torch.device | str,
        stream_layers: bool = True,
    ) -> None:
        import transformers
        from transformers import AutoConfig, AutoProcessor, Qwen3_5Model
        from transformers.models.qwen3_5.modeling_qwen3_5 import (
            Qwen3_5TextRotaryEmbedding,
            Qwen3_5VisionRotaryEmbedding,
        )
        from .native.text_encoder import (
            FEATURE_DIM,
            FEATURE_LAYER,
            JointTextEncoder,
            check_transformers,
            ensure_processor_chat_template,
        )

        check_transformers(transformers.__version__)
        _use_torch_gated_delta_rule()

        self.device = torch.device(device)
        self.stream_layers = bool(stream_layers)
        self.feature_layer = FEATURE_LAYER
        self.reader = PreadSafetensors(qwen_w4a8_path)
        self._JointTextEncoder = JointTextEncoder

        tok_dir = str(Path(tokenizer_dir).expanduser().resolve())
        self.processor = AutoProcessor.from_pretrained(tok_dir, local_files_only=True)
        ensure_processor_chat_template(self.processor, tok_dir)
        cfg = AutoConfig.from_pretrained(tok_dir, local_files_only=True)
        text_cfg = cfg.text_config
        if text_cfg.num_hidden_layers != 64 or text_cfg.hidden_size != FEATURE_DIM:
            raise ValueError("the text encoder must be Qwen3.5-27B: 64 decoder layers of width 5120")

        with torch.device("meta"):
            self.model = Qwen3_5Model(cfg)
        self.model = self.model.eval().requires_grad_(False)
        if hasattr(self.model.config, "_attn_implementation"):
            self.model.config._attn_implementation = "sdpa"
        if hasattr(self.model.config.text_config, "_attn_implementation"):
            self.model.config.text_config._attn_implementation = "sdpa"
        if hasattr(self.model.config.vision_config, "_attn_implementation"):
            self.model.config.vision_config._attn_implementation = "sdpa"

        # Recompute non-persistent rotary buffers directly on device (not stored in safetensors)
        self.model.language_model.rotary_emb = Qwen3_5TextRotaryEmbedding(cfg.text_config).to(self.device)
        # transformers renamed this module between 5.17 and 5.27
        rotary_name = "rotary_emb" if hasattr(self.model.visual, "rotary_emb") else "rotary_pos_emb"
        setattr(self.model.visual, rotary_name, Qwen3_5VisionRotaryEmbedding(cfg.vision_config).to(self.device))

        # Index keys by prefix: "model.language_model.layers.<i>.*", "model.visual.blocks.<i>.*", etc.
        self._all_keys = self.reader.keys()
        self._lang_layer_keys: dict[int, list[str]] = {}
        self._vis_block_keys: dict[int, list[str]] = {}
        self._vis_other_keys: list[str] = []
        self._lang_norm_keys: list[str] = []
        self._markers: dict[str, dict] = {}

        for key in self._all_keys:
            if key == "lm_head.weight":
                continue
            if key.endswith(".comfy_quant"):
                prefix = key.removesuffix(".comfy_quant")
                self._markers[prefix] = self.reader.read_quant_marker(prefix) or {}
            if key.startswith("model.language_model.layers."):
                li = int(key.split(".")[3])
                self._lang_layer_keys.setdefault(li, []).append(key)
            elif key.startswith("model.language_model.norm."):
                self._lang_norm_keys.append(key)
            elif key.startswith("model.visual.blocks."):
                bi = int(key.split(".")[3])
                self._vis_block_keys.setdefault(bi, []).append(key)
            elif key.startswith("model.visual."):
                self._vis_other_keys.append(key)

        # Keep int8_tensorwise embedding table on CPU -> zero VRAM overhead, ~1 MB transfer per prompt
        emb_w = self.reader.read_tensor("model.language_model.embed_tokens.weight", "cpu")
        emb_s = self.reader.read_tensor("model.language_model.embed_tokens.weight_scale", "cpu")
        self._emb_w = emb_w
        self._emb_s = emb_s
        self._orig_embed_forward = self.model.language_model.embed_tokens.forward
        dev = self.device

        def _cpu_int8_embed(input_ids: Tensor) -> Tensor:
            ids_cpu = input_ids.detach().to("cpu", non_blocking=False).long()
            rows = emb_w[ids_cpu].float() * emb_s[ids_cpu].float()
            return rows.to(device=dev, dtype=torch.bfloat16)

        self.model.language_model.embed_tokens.forward = _cpu_int8_embed

        # Load tiny final RMSNorm directly on device
        for key in self._lang_norm_keys:
            local = key.removeprefix("model.")
            _set_module_param(self.model, local, self.reader.read_tensor(key, self.device))

        self._saved_forwards: dict[int, dict[str, Callable]] = {}
        self._vis_saved_forwards: dict[str, Callable] = {}
        self._hooks: list = []

        if self.stream_layers:
            self._install_streaming_hooks()
        else:
            for li in range(len(self.model.language_model.layers)):
                self._load_submodule_keys(
                    self.model.language_model.layers[li],
                    f"model.language_model.layers.{li}.",
                    self._lang_layer_keys.get(li, []),
                    li,
                )

    def _load_submodule_keys(
        self,
        module: torch.nn.Module,
        prefix_strip: str,
        keys: list[str],
        bucket_id: int | str,
    ) -> dict[str, Callable]:
        key_set = set(keys)
        consumed: set[str] = set()
        saved: dict[str, Callable] = {}
        use_cuda_ck = self.device.type == "cuda"

        for key in keys:
            if not key.endswith(".comfy_quant"):
                continue
            prefix = key.removesuffix(".comfy_quant")
            marker = self._markers.get(prefix, {})
            fmt = marker.get("format", "")
            local = prefix.removeprefix(prefix_strip)
            mod = module.get_submodule(local) if local else module
            consumed.add(key)
            bias_key = f"{prefix}.bias"
            bias = self.reader.read_tensor(bias_key, self.device) if bias_key in key_set else None
            if bias is not None:
                consumed.add(bias_key)

            if fmt == "int8_tensorwise":
                wk, sk = f"{prefix}.weight", f"{prefix}.weight_scale"
                consumed.update((wk, sk))
                q = self.reader.read_tensor(wk, self.device)
                sc = self.reader.read_tensor(sk, self.device)
                saved[local] = _MetaLinearW4A8.bind_int8_tensorwise(mod, q, sc, bias)
                del q, sc
            else:
                bits = self._BITS_BY_FORMAT.get(fmt)
                if bits is None:
                    raise RuntimeError(f"Unsupported Qwen3.5 quant format '{fmt}' at {prefix}")
                wk, srk, sck, cbk = (
                    f"{prefix}.weight",
                    f"{prefix}.weight_s_rel",
                    f"{prefix}.weight_s_channel",
                    f"{prefix}.weight_codebook",
                )
                consumed.update((wk, srk, sck))
                q = self.reader.read_tensor(wk, self.device)
                sr = self.reader.read_tensor(srk, self.device)
                sc = self.reader.read_tensor(sck, self.device)
                cb = None
                if cbk in key_set:
                    consumed.add(cbk)
                    cb = self.reader.read_tensor(cbk, self.device)
                gs = int(marker.get("group_size", 16))
                rot = int(marker.get("convrot_groupsize", 256))
                saved[local] = _MetaLinearW4A8.bind_w4a8(mod, q, sr, sc, cb, bias, gs, rot, bits, use_cuda_ck)

        for key in keys:
            if key in consumed:
                continue
            local = key.removeprefix(prefix_strip)
            t = self.reader.read_tensor(key, self.device)
            _set_module_param(module, local, t)

        return saved

    @staticmethod
    def _restore_and_clear(module: torch.nn.Module, saved: dict[str, Callable]) -> None:
        for local, orig_fwd in saved.items():
            sub = module.get_submodule(local) if local else module
            sub.forward = orig_fwd
        _clear_module_to_meta(module)

    def _install_streaming_hooks(self) -> None:
        for li, layer in enumerate(self.model.language_model.layers):
            prefix_strip = f"model.language_model.layers.{li}."
            keys = self._lang_layer_keys.get(li, [])

            def _make_pre(idx: int, pstrip: str, ks: list[str]):
                def _pre(mod, args):
                    self._saved_forwards[idx] = self._load_submodule_keys(mod, pstrip, ks, idx)
                return _pre

            def _make_post(idx: int):
                def _post(mod, args, out):
                    saved = self._saved_forwards.pop(idx, {})
                    self._restore_and_clear(mod, saved)
                return _post

            self._hooks.append(layer.register_forward_pre_hook(_make_pre(li, prefix_strip, keys)))
            self._hooks.append(layer.register_forward_hook(_make_post(li)))

    def _load_visual_for_call(self) -> None:
        if self._vis_other_keys:
            self._vis_saved_forwards = self._load_submodule_keys(
                self.model.visual, "model.visual.", self._vis_other_keys, "vis_other"
            )
        for bi, blk in enumerate(self.model.visual.blocks):
            pstrip = f"model.visual.blocks.{bi}."
            ks = self._vis_block_keys.get(bi, [])

            def _make_vpre(idx: int, ps: str, klist: list[str]):
                def _pre(mod, args):
                    self._saved_forwards[1000 + idx] = self._load_submodule_keys(mod, ps, klist, 1000 + idx)
                return _pre

            def _make_vpost(idx: int):
                def _post(mod, args, out):
                    saved = self._saved_forwards.pop(1000 + idx, {})
                    self._restore_and_clear(mod, saved)
                return _post

            blk._w4a8_vhooks = (
                blk.register_forward_pre_hook(_make_vpre(bi, pstrip, ks)),
                blk.register_forward_hook(_make_vpost(bi)),
            )

    def _unload_visual_after_call(self) -> None:
        for blk in self.model.visual.blocks:
            hooks = getattr(blk, "_w4a8_vhooks", None)
            if hooks is not None:
                for h in hooks:
                    h.remove()
                del blk._w4a8_vhooks
            _clear_module_to_meta(blk)
        self._restore_and_clear(self.model.visual, self._vis_saved_forwards)
        self._vis_saved_forwards = {}
        if self.device.type == "cuda":
            torch.cuda.empty_cache()

    def close(self) -> None:
        for h in self._hooks:
            h.remove()
        self._hooks.clear()
        self._saved_forwards.clear()
        self._emb_w = None
        self._emb_s = None
        self.reader.close()
        gc.collect()
        if self.device.type == "cuda":
            torch.cuda.empty_cache()

    @torch.inference_mode()
    def encode_plain(self, prompt: str) -> Tensor:
        """The bare prompt without a chat template and with CJK characters split off, as the refiner was trained."""
        import re

        cjk = "[\u1100-\u11ff\u2e80-\ua4cf\ua840-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff65-\uffdc\U00020000-\U0002ffff]"
        tokenizer = self.processor.tokenizer
        ids = [i for part in re.split(f"({cjk})", prompt) if part
               for i in tokenizer(part, add_special_tokens=False)["input_ids"]]
        if not ids:
            raise ValueError("The prompt is empty")
        ids = torch.tensor([ids], device=self.device)
        result = self.model(
            inputs_embeds=self.model.language_model.embed_tokens(ids),
            position_ids=torch.arange(ids.shape[1], device=self.device).expand(3, 1, -1),
            attention_mask=torch.ones_like(ids),
            use_cache=False,
            output_hidden_states=True,
        )
        return result.hidden_states[-3][0].to(device="cpu", dtype=torch.bfloat16)

    @torch.inference_mode()
    def encode(self, prompt: str, groups: list[dict]) -> Tensor:
        """Encode prompt (+ optional reference media) -> ``[L, 5120]`` bf16 features on CPU."""
        helper = object.__new__(self._JointTextEncoder)
        helper.processor = self.processor
        helper.model = self.model
        helper.device = self.device
        helper.offload = False

        inputs, prompt_start = self._JointTextEncoder._inputs(helper, prompt, groups)
        inputs = {
            k: v if k.startswith("pixel_values") else v.to(self.device)
            for k, v in inputs.items()
            if isinstance(v, torch.Tensor)
        }
        has_visual = "pixel_values" in inputs or "pixel_values_videos" in inputs
        if has_visual:
            self._load_visual_for_call()
        try:
            embeds, positions = self._JointTextEncoder._embed(helper, inputs)
        finally:
            if has_visual:
                self._unload_visual_after_call()

        result = self.model(
            inputs_embeds=embeds,
            position_ids=positions,
            attention_mask=inputs["attention_mask"],
            use_cache=False,
            output_hidden_states=True,
        )
        feature = result.hidden_states[-3][0, prompt_start:].to(device="cpu", dtype=torch.bfloat16)
        if not torch.isfinite(feature).all():
            raise ValueError("the W4A8 text encoder returned nonfinite features")
        return feature
