# SnapRef Moss for ComfyUI

Reference a character in **MOSS-Image** with one to four pictures of it, and write only the scene in the prompt.
No LoRA training, no caption for the picture.

한국어 안내: [README.ko.md](README.ko.md)

## Install

1. Put this folder into `ComfyUI/custom_nodes/` (clone it or copy it; **the folder itself is the node**).
2. Put the adapter file (`.safetensors`) into `ComfyUI/models/snapref_moss/`. The folder is created the first time
   ComfyUI starts with the node. `models/loras/` works too if the file name contains `snapref` and `moss`.
3. Restart ComfyUI.

Nothing else is required. Optional: `pip install onnxruntime` in ComfyUI's Python removes the background of
pictures that have no transparency (see [Backgrounds](#backgrounds)).

Needs ComfyUI 0.43.0 or newer (0.42.x has MOSS-Image but not the reference support this node uses). Tested with ComfyUI 0.43.0; `comfy/ldm/moss_image/model.py` is unchanged
up to 0.47.0.

## Quick start

Open `workflows/snapref_moss.json`, or add the node **SnapRef Moss** between your MOSS-Image model and the sampler:

1. Drop a picture of your character on the node (or click a card, or paste).
2. Write the **scene** in the prompt: pose, place, camera. Do not describe the character.
3. Queue.

The adapter was evaluated with 28 steps, CFG 4, euler / simple, 1024 x 1024, and skip-layer guidance on block 22
for the negative pass (`SkipLayerGuidanceDiTSimple`, `single_layers` = `22`). The example workflows use exactly this.

## The two nodes

| | SnapRef Moss | SnapRef Moss (Advanced) |
|---|---|---|
| Pictures | picked in the node: click, drop, paste | `IMAGE` inputs, with optional `MASK` |
| Strength, Fidelity, Weight | yes | yes |
| Background | automatic | `auto` / `remove` / `keep` |

Both do the same read and give the same picture for the same pixels. The simple node reads a file the way the
training did. ComfyUI's Load Image decodes JPEG and WebP slightly differently, so the same file through the Advanced
node gives a slightly different picture (not a worse one). PNG is the same either way.

| Input | Scale | What it does |
|---|---|---|
| **Strength** | linear, 0 to 2, **1 = as trained** | How strongly the pictures are read. 0 is exactly the model without the node. |
| **Fidelity** | 0 to 1, **1 = as trained** | 1 keeps every detail of the picture. Lower gives the prompt more room. |
| **Weight** (per picture) | linear, 0 to 2 | How much a picture counts against the *other* pictures. 0 = ignored. |

One scale everywhere: 1 is the trained behaviour and 0 is off, on both nodes.

**Weight is relative.** The pictures share one read, and the weights split it: `1 : 0.25` reads mostly the first
picture. The total stays what Strength says, so with a single picture Weight changes nothing. Use Strength there.

## How to

**Change the outfit.** By default the outfit of the picture comes along. Describe the new outfit in the prompt and
lower Fidelity to between 0.5 and 0.75. Near 0 the character itself drifts (hair, ears and face stop matching).

**Use several pictures of one character.** A face close-up plus a full-body shot gives a better result than either
alone: the face comes from the close-up, the body and outfit from the full shot. Each picture is encoded on its own.

**Two different characters** in one node are not supported: they blend into one person, also with a two-character
prompt. Make them in separate generations.

**Read only part of a picture.** In the Advanced node, connect Load Image's `MASK`: whatever you paint out in the
mask editor is not read.

**Use a LoRA.** Put it before or after the node. The reference is encoded with the model as it will sample, and it
is encoded again when the LoRA changes.

## Backgrounds

The adapter was trained to read the character and not the background of the reference picture.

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
- **Two characters** blend (see above).
- The read cannot be combined with ComfyUI's own reference latents (edit-model conditioning) in the same sampler.
- Not tested: Apple MPS, Intel XPU, `torch.compile`. The code avoids float64 on the device and `-inf` in attention
  masks, the two things that broke the Anima node on those backends, but nobody has run it there yet.

## Which file

| File | Size | Pictures |
|---|---|---|
| bf16 | about 363 MB | the reference: what the adapter was evaluated with |
| FP8 | about 190 MB | slightly different (every weight is rounded), the same character |

FP8 saves disk and download only. The node turns it back into bf16 when it loads the file, so memory during
sampling and speed are the same for both.

## Memory and speed

- The adapter takes about 0.36 GB on the GPU, once, however many nodes use it.
- The keys and values of the pictures take 0.3 to 1.0 GB per picture, depending on how much of it is character.
  One set is kept; the same pictures are not encoded again for the next image. Encoding takes a fraction of a second.
- Both are freed together with ComfyUI's own "unload models".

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
python tools/make_workflows.py    # rewrite workflows/
```

`core/` holds the read itself and imports ComfyUI only when it runs. `tests/test_parity_training_code.py` compares it
with the code the adapter was trained with, when that checkout is present.

## License

Apache-2.0, see [LICENSE](LICENSE). The adapter weights are released under the same license.
MOSS-Image and isnetis are Apache-2.0 too and are downloaded separately.
