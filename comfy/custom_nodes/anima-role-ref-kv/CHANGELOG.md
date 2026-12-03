# Changelog

## 3.1.0 — 2026-11-28

### Added

- Support for the v3.1 adapter. v3.1 was trained with both reference streams (character and pose) reading the empty
  prompt instead of the user's prompt. The adapter file stores that empty-prompt context as
  `anima_role_ref_kv.empty_context`; when the key is present, both nodes feed it to the reference streams.
  No new inputs and no workflow changes; v3.0 and older adapters behave exactly as before.

### Notes

- Older node versions load the v3.1 file without complaint but give the reference streams the prompt, which is not
  how v3.1 was trained. Update the node before using v3.1.

## 3.0.0 — 2026-11-15

### Added

- Optional `pose_image` input on both nodes, for the v3.0 adapter (metadata `pose_reference = "true"`). The pose image
  is encoded as a second reference stream (RoPE frame 20, each token at its centre on the output canvas) and joined
  with the character reference's keys/values. Older adapters reject a pose image with a clear error.

### Changed

- Attention runs through ComfyUI's `optimized_attention`, so the backend selected in ComfyUI (xFormers,
  SageAttention, FlashAttention, PyTorch) is used, as in the stock Anima forward. Suggested by a Civitai user, who
  measured about 7 min → 30 s per 1216×832 image with a Turbo LoRA on a GTX 1070.
- BF16 attention runs in FP32 on CUDA GPUs before Ampere (no native BF16 matmul).
- The main workflow is now Apply + KSampler (`workflows/anima-role-ref-kv-v3.0.json`); the built-in Euler node
  workflow is `anima-role-ref-kv-v3.0-builtin.json`.

## 2.1.0 — 2026-11-03

Adds a second, independent node (`Anima Role Ref KV Apply`) that patches the MODEL instead
of owning the sampling loop, and fixes four defects found while running it.

### Added

- **`Anima Role Ref KV Apply`** (`AnimaRoleRefKVApply`, `apply.py`): MODEL + VAE + reference
  IMAGE -> MODEL. The reference keys/values are injected through
  `WrappersMP.DIFFUSION_MODEL`, so KSampler / SamplerCustomAdvanced / any sampler decides the
  sampler, scheduler, steps, cfg, denoise, batch and hires pass. The reference cache is
  dropped by a `WrappersMP.OUTER_SAMPLE` wrapper when a run ends.
- Node inputs: `inject` (`cond only` / `both`), `strength`, `ref_megapixels`, `sigma`
  (`auto` / `timestep` / `model_sampling`), and optional `positive` / `negative` fallbacks.
- Text context is taken from the sampler's own model call (`context` + `t5xxl_ids` +
  `t5xxl_weights`, preprocessed exactly like `Anima.forward`), so text-conditioning patches
  from other custom nodes stay effective.
- INFO logging of the timestep -> sigma conversion and of the reference target size.
- `selftest.py`: 21 offline checks (adapter mapping, validation messages, dtype-aware weight
  loading, sigma conversion, CFG branching, per-sample forward, cache lifetime).
- `README.md`, `CHANGELOG.md`.

### Fixed

- **Diffusers/PEFT adapter keys rejected** (`Incomplete Anima Role Ref KV ComfyUI adapter`).
  Released v2.0 adapters ship 336 tensors named
  `transformer.transformer_blocks.N.attn1.to_q.lora_A.weight` with no `alpha`;
  `from_diffusers()` maps them onto `diffusion_model.blocks.N.self_attn.q_proj.lora_down.weight`
  (modules this engine does not patch, e.g. `attn2`, are dropped). Validation now requires
  every patched module to be present, treats `alpha` as optional (defaults to the rank, i.e.
  scale 1.0) and ignores unrelated keys, instead of demanding an exact 504-key set.
- **`KeyError: ... .lora_down.weight` on patched pipelines.** The engine built only the weight
  table for the base dtype; an fp32 residual stream on bf16 weights (acceleration LoRA,
  TEA-cache, spectrum, tiled samplers) then indexed an empty table. The fp32 and bf16 tables
  are now built lazily on first use and cached.
- **Sampling produced pure noise and never denoised.** `BaseModel._apply_model` feeds the
  diffusion model `t = model_sampling.timestep(sigma)`, and for `ModelSamplingDiscreteFlow`
  `timestep()` is only `sigma * multiplier`, so the inverse is `t / multiplier`.
  `model_sampling.sigma(t)` is *not* its inverse: it is `time_snr_shift(shift, t/multiplier)`
  and applies the schedule shift a second time (with shift 3.0, mid-schedule 0.40 -> 0.67),
  which makes every step overshoot. `auto` now divides by the live sampler's `multiplier`.
- **Messy composition with the reference image.** Reference RoPE positions were passed in
  pixels (`x.shape[-2:] * 8`); the original sampler passes latent units
  (`height // 8, width // 8`, i.e. `x.shape[-2:]`), so reference tokens sat ~8x too far away.
- **cfg > 1 cross-talk.** ComfyUI batches the conditional and unconditional branch into one
  call (`cond_or_uncond = [0, 1]`); the wrapper fed the conditional text context (and the
  reference keys/values) to both. It now runs one sample at a time and injects the reference
  only into the conditional sample.

### Changed

- `native.py` is now the shared engine for both nodes: `validate()` is a device-free static
  method (a node can reject a wrong adapter before sampling starts), `to()` re-homes the
  weights, and `_expand()` broadcasts a batch-1 reference cache to batch N. The hand-written
  Euler loop (`sample()`) is unchanged and still used by `Anima Role Ref KV`.
- `Anima Role Ref KV` (`nodes.py`) now passes Diffusers/PEFT-named adapter files through
  `from_diffusers()`, so it accepts the same v2.0 release as the Apply node.
- `__init__.py` merges the two node registries; the node keys (`AnimaRoleRefKV`,
  `AnimaRoleRefKVApply`) do not collide, so both nodes can be installed and used side by side.

### Compatibility

- Adapter format is unchanged; no new adapter release is needed.
- `Anima Role Ref KV` keeps its inputs, outputs and behaviour, including the rejection of
  patched MODELs.
- Workflows that wired `positive` / `negative` into `Anima Role Ref KV Apply` keep working;
  those inputs are now optional.

### Verification

- `python anima_role_ref_kv/selftest.py <adapter.safetensors>` -> 21/21, using the v2.0
  adapter (336 tensors -> 336 mapped keys).
- End-to-end in ComfyUI: `Anima Role Ref KV Apply` with an acceleration LoRA at cfg 1 and
  `euler_ancestral`, reference identity reproduced, no noise; `Anima Role Ref KV` unchanged.
