# SnapRef Moss v4 Stable for ComfyUI

Use one panel to guide a character, an art style or a group of two to four people in **MOSS-Image**.

[한국어](README.ko.md) · [Gallery and model links](../../README.md#snapref-moss) · [Starter workflow](workflows/snapref_moss_v4.json)

## Install

1. Copy this folder to `ComfyUI/custom_nodes/snapref_moss/`. Check that `__init__.py` is directly inside it. Remove duplicate Moss installations. The Anima node can stay.
2. Put **one** [v4 adapter](https://huggingface.co/0ppxnhximxr/SnapRef-Moss-v4/tree/main) in `ComfyUI/models/snapref_moss/`.

   | File | Download | When to choose it |
   |---|---|---|
   | `snapref_moss_v4.safetensors` | FP32 · 2.91 GB | Default in the workflow |
   | `snapref_moss_v4_fp8.safetensors` | FP8 · 740 MB | Smaller download. Choose it in the adapter menu. |

3. Use ComfyUI 0.43.0 or newer with the [MOSS-Image Base files](../../README.md#quick-start-for-snapref-moss). Restart ComfyUI and refresh the browser.

The node restores FP8 matrices to BF16 on load. At the same seed, details may differ. Use node **4.0.1** or newer for FP8 group references.

## First image

Open [Winter citrus](workflows/snapref_moss_v4.json), select your adapter and drop a portrait onto the first card. Queue with the default prompt. To try another scene, describe the action, setting and framing. The starter uses 28 steps, CFG 4, Euler / simple and skip-layer guidance on block 22.

| Mode | Reference cards | Prompt |
|---|---|---|
| **Character** | One person, one or more views | Pose, scene and any clothing changes |
| **Character & Style** | The same artwork guides identity and rendering | A new scene for the subject |
| **Style** | Artwork for the palette, lighting and linework | Describe the people and their clothing too |
| **Mix** | Assign **Char**, **Style** or **C&S** to each card | Describe how the people interact |

**SnapRef Moss** accepts up to eight cards. **SnapRef Moss (Advanced)** accepts four wired `IMAGE` inputs with optional `MASK` inputs. In Advanced Mix, enter roles in input order, for example `char,char,style,style`.

Start with each card's **Strength** and **Fidelity** at 1.0. Set a card's Strength to zero to ignore it.

**New in 4.1.0** · In Character & Style and Mix, **Character strength** and **Style strength** independently multiply each role's contribution. Start both at 1.0. Keep Character at 1.0 and try Style at 0.6 for a lighter touch. Each ranges from 0 (off) to 2. Changing style can still affect the face and composition.

Upgrade the node, restart ComfyUI and refresh the browser. Keep your v4 weights. The panel converts older blends on load. A Style share of 0.60 becomes Character 0.40 and Style 0.60 when both roles are active. In Advanced and API graphs, leave `style_share` at `-1` to use the two new controls. A value from 0 to 1 restores the old balance.

For PRE1 weights, use [the original workflow](workflows/snapref_moss.json) or [Advanced](workflows/snapref_moss_advanced.json) in Character mode. PRE1 supports one character.

## Working with references

**Change the outfit.** By default the outfit of the picture comes along. Describe the new outfit in the prompt and
lower Fidelity to between 0.5 and 0.75. Near 0 the character itself drifts (hair, ears and face stop matching).

**Use several pictures of one character.** A face close-up plus a full-body shot gives a better result than either
alone: the face comes from the close-up, the body and outfit from the full shot. Each picture is encoded on its own.

**Use separate characters.** Switch from **Same character** to **Separate characters**. Give each person one Char or C&S card. Style cards do not count toward the group. Describe the count and give each person a distinct action, for example “Two women on a sailboat. The woman on the left grips the tiller while the other pulls a rope with both hands.”

**Read only part of a picture.** In the Advanced node, connect Load Image's `MASK`: whatever you paint out in the
mask editor is not read.

**Use a LoRA.** Put it before or after the node. The reference is encoded with the model as it will sample, and it
is encoded again when the LoRA changes.

## Backgrounds

Background removal applies to character references. Style reads keep the background.

- A picture with a **transparent background** is used as it is. This is exact and needs nothing.
- For other pictures the node removes the background with isnetis
  ([skytnt/anime-seg](https://huggingface.co/skytnt/anime-seg), Apache-2.0), the model used in training, when
  **onnxruntime** is installed. The model file (about 170 MB) is downloaded once from Hugging Face, or put
  `isnetis.onnx` into `models/snapref_moss/` yourself.
- Without onnxruntime the node reads the whole picture and says so, in the panel and in the log. It still works;
  the background of the reference can leak into the result.

`SNAPREF_MOSS_NO_DOWNLOAD=1` forbids the download; `SNAPREF_MOSS_ISNETIS=/path/isnetis.onnx` names the file.

## Known limits

- **Full-body scenes**: when the face is small in the result, it matches the reference less well.
- **Text in the reference** (a signature, a watermark) can come along. Crop it away or mask it.
- **Outfits that resist change**: some outfits, uniforms on male characters in our checks, stay even at low Fidelity.
- A card does not lock a person to a position. Outfits and accessories can cross between people.
- The read cannot be combined with ComfyUI's own reference latents (edit-model conditioning) in the same sampler.
- Not tested: Apple MPS, Intel XPU, `torch.compile`. The code avoids float64 on the device and `-inf` in attention
  masks, the two things that broke the Anima node on those backends, but nobody has run it there yet.

## Messages

| Message | Meaning |
|---|---|
| `no adapter file` | Put the adapter into `models/snapref_moss` and press R. |
| `is a SnapRef adapter for Anima` | That file belongs to the Anima node. |
| `works with MOSS-Image models only` | The `MODEL` input is another model family. |
| `needs ComfyUI 0.43.0 or newer` | Your ComfyUI has MOSS-Image but is too old for reference support (0.42.x). Update ComfyUI. |
| `does not fit this ComfyUI's MOSS-Image code` | ComfyUI changed the code this node hooks into. Update the node. |
| `the VAE gave a latent of shape ...` | Connect the VAE that belongs to MOSS-Image. |
| `background 'remove' needs a foreground mask` | Install onnxruntime, connect a mask, or choose `auto` / `keep`. |
| `cannot read in a call that also carries ComfyUI's own reference latents` | Remove the edit / reference conditioning. |
| `the model already carried a SnapRef Moss node` | Two nodes were chained: the later one wins. Use one node. |

## For developers

```
python -m pytest tests            # CPU tests on a small MOSS-shaped model
python tests/mutation_check.py    # break the runtime in 14 ways; every one must be caught
python tools/convert_adapter.py in.safetensors out.safetensors                 # float32 export -> bf16 release file
python tools/convert_adapter.py in.safetensors out_fp8.safetensors --dtype fp8  # -> FP8 (per-row scale)
python tools/make_workflows.py    # regenerate the two PRE1 workflows
```

`core/` holds the read itself and imports ComfyUI only when it runs. `tests/test_parity_training_code.py` compares it
with the code the adapter was trained with, when that checkout is present.

## License

Apache-2.0, see [LICENSE](LICENSE). The adapter weights are released under the same license.
MOSS-Image and isnetis are Apache-2.0 too and are downloaded separately.
