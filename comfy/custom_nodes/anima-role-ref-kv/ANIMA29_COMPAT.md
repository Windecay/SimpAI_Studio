# Anima 2.9B and pose-only ComfyUI reference

This contribution extends the existing nodes; no adapter training or converted weight file is required.

- Anima 2B (28 blocks) keeps its existing adapter routing.
- Anima 2.9B (40 blocks) maps the original adapter layers around the twelve inserted blocks listed in Gazingstars123/Anima-2.9B's expand_manifest.json. New layers keep their base projections and participate in reference K/V encoding and reading. Mapping is non-mutating and idempotent.
- Apply accepts a character image, a pose_image, or both. Pose-only use requires the v3 adapter. Neither input gives a readable error before encoding.
- INT8 storage with BF16 computation is supported through ComfyUI's native loader; storage dtype is not used as activation dtype.

For pose-only use: leave image disconnected, connect pose_image, select the v3 adapter, and send the MODEL output to a standard sampler. Existing node IDs and function argument order are preserved. The built-in Euler node still requires a character reference.

Validation: 24 upstream checks and 7 new regression tests pass. Real v2/v3 adapter shapes match a local 2.9B INT8 checkpoint after remapping. v2 rejects pose input and v3 accepts it. A CUDA smoke test on a real 40-block 2.9B INT8 model passes for role-only, pose-only, combined references, and the ComfyUI wrapper's batched CFG path. The smoke uses small random latents/text, not an image-quality evaluation. Separately, the user has confirmed successful actual image generation with Anima 2.9B and with pose-only reference. No images are included.

Run from comfyui/ using the ComfyUI Python environment:

```text
python selftest.py PATH_TO_V3_ADAPTER
python test_compat.py --comfy-root PATH_TO_COMFYUI --adapter PATH_TO_V2 --adapter PATH_TO_V3 --checkpoint PATH_TO_29B
python smoke_real_model.py --comfy-root PATH_TO_COMFYUI --checkpoint PATH_TO_29B --adapter PATH_TO_V3
```

This transfers an adapter trained on Anima 2B; it does not establish identical quality on every 2.9B finetune. A pose reference may also influence body shape and appearance; it is not a skeleton-only constraint.
