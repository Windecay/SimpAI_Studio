"""Writes the example workflows (ComfyUI UI format, schema 0.4) into workflows/:

  snapref_moss.json            MOSS-Image + SnapRef Moss: pick the pictures in the node
  snapref_moss_advanced.json   MOSS-Image + SnapRef Moss (Advanced): two Load Image nodes, masks connected

Sampler settings are the ones the adapter was evaluated with (28 steps, CFG 4, euler / simple, skip-layer guidance on
block 22 for the negative pass, 1024 x 1024).

    python tools/make_workflows.py [--adapter NAME] [--picture FILE] [--picture2 FILE] [--out DIR]"""
import argparse
import json
import uuid
from pathlib import Path

NEG = "nsfw, worst quality, bad anatomy, watermark, jpeg artifact"
PROMPT = "rating:general, 1girl, solo, sitting on a bench in a park, autumn leaves, looking at viewer, smile, full body"

NOTE = """## SnapRef Moss
1. Put the adapter (`.safetensors`) into `ComfyUI/models/snapref_moss` and press **R**.
2. Drop a picture of your character on the node (or click a card, or paste). Up to four pictures of the SAME character,
   for example a face close-up and a full-body shot.
3. Write the **scene** in the prompt, not the character. Name an outfit only when you want to change it.

**Strength** 1 = as trained, 0 = off. **Fidelity** 1 = keep every detail; 0.5 to 0.75 lets the prompt change the
outfit while the character holds; near 0 the character drifts. **Weight** (per picture) only matters with two or
more pictures: it moves the read between them.

Backgrounds: a transparent PNG is used as it is. Other pictures have their background removed when `onnxruntime`
is installed in ComfyUI's Python (`pip install onnxruntime`); without it the whole picture is read and the node
says so.

Sampler: 28 steps, CFG 4, euler / simple, SkipLayerGuidanceDiTSimple on single layer 22."""

NOTE_ADV = """## SnapRef Moss (Advanced)
The same read with IMAGE / MASK inputs. Connect Load Image's MASK to `mask_n`: the transparent part of a PNG, or
whatever you paint out in the mask editor, is not read.

`background`: **auto** = the character only (mask or transparency, else isnetis; the whole picture when onnxruntime
is missing), **remove** = the same but an error when no mask can be made, **keep** = the whole picture."""


class W:
    def __init__(self):
        self.nodes, self.links, self.nid, self.lid = [], [], 0, 0

    def node(self, type_, pos, size, widgets=None, inputs=(), outputs=(), title=None, properties=None):
        self.nid += 1
        n = dict(id=self.nid, type=type_, pos=list(pos), size=list(size), flags={}, order=self.nid - 1, mode=0,
                 inputs=[dict(name=a, type=t, link=None) for a, t in inputs],
                 outputs=[dict(name=a, type=t, links=[], slot_index=i) for i, (a, t) in enumerate(outputs)],
                 properties={"Node name for S&R": type_, **(properties or {})}, widgets_values=list(widgets or []))
        if title:
            n["title"] = title
        self.nodes.append(n)
        return n

    def link(self, src, src_slot, dst, dst_name):
        self.lid += 1
        slot = next(i for i, x in enumerate(dst["inputs"]) if x["name"] == dst_name)
        dst["inputs"][slot]["link"] = self.lid
        src["outputs"][src_slot]["links"].append(self.lid)
        self.links.append([self.lid, src["id"], src_slot, dst["id"], slot, src["outputs"][src_slot]["type"]])

    def dump(self, path):
        for n in self.nodes:
            if not n["outputs"]:
                del n["outputs"]
        d = dict(id=str(uuid.uuid4()), revision=0, last_node_id=self.nid, last_link_id=self.lid, nodes=self.nodes,
                 links=self.links, groups=[], config={}, extra={"ds": {"scale": 0.7, "offset": [60, 60]}}, version=0.4)
        path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        print("wrote", path)


def build(advanced: bool, adapter: str, picture: str, picture2: str) -> W:
    w = W()
    unet = w.node("UNETLoader", (0, 0), (330, 82), ["moss_image_base_bf16.safetensors", "default"], outputs=[("MODEL", "MODEL")])
    clip = w.node("CLIPLoader", (0, 130), (330, 106), ["qwen3.5_9b_bf16.safetensors", "moss_image", "default"], outputs=[("CLIP", "CLIP")])
    vae = w.node("VAELoader", (0, 290), (330, 58), ["flux2-vae_small.safetensors"], outputs=[("VAE", "VAE")])
    pos = w.node("CLIPTextEncode", (900, 0), (420, 160), [PROMPT], inputs=[("clip", "CLIP")], outputs=[("CONDITIONING", "CONDITIONING")],
                 title="Positive: the scene")
    neg = w.node("CLIPTextEncode", (900, 210), (420, 110), [NEG], inputs=[("clip", "CLIP")], outputs=[("CONDITIONING", "CONDITIONING")],
                 title="Negative")
    lat = w.node("EmptyFlux2LatentImage", (900, 370), (300, 106), [1024, 1024, 1], outputs=[("LATENT", "LATENT")])
    slg = w.node("SkipLayerGuidanceDiTSimple", (1370, 0), (300, 130), ["", "22", 0.0, 1.0], inputs=[("model", "MODEL")],
                 outputs=[("MODEL", "MODEL")])
    ks = w.node("KSampler", (1370, 180), (300, 262), [0, "randomize", 28, 4.0, "euler", "simple", 1.0],
                inputs=[("model", "MODEL"), ("positive", "CONDITIONING"), ("negative", "CONDITIONING"), ("latent_image", "LATENT")],
                outputs=[("LATENT", "LATENT")])
    dec = w.node("VAEDecode", (1720, 180), (200, 46), [], inputs=[("samples", "LATENT"), ("vae", "VAE")], outputs=[("IMAGE", "IMAGE")])
    save = w.node("SaveImage", (1720, 260), (460, 500), ["snapref_moss"], inputs=[("images", "IMAGE")])
    for src, dst, name in ((clip, pos, "clip"), (clip, neg, "clip"), (slg, ks, "model"), (pos, ks, "positive"), (neg, ks, "negative"),
                           (lat, ks, "latent_image"), (ks, dec, "samples"), (vae, dec, "vae"), (dec, save, "images")):
        w.link(src, 0, dst, name)
    if advanced:
        a = w.node("LoadImage", (0, 400), (330, 330), [picture, "image"], outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title="Picture 1")
        b = w.node("LoadImage", (0, 780), (330, 330), [picture2, "image"], outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], title="Picture 2")
        sr = w.node("SnapRefMossAdvanced", (400, 400), (400, 330), [adapter, 1.0, 1.0, "auto", 1.0, 1.0, 1.0, 1.0],
                    inputs=[("model", "MODEL"), ("vae", "VAE"), ("image_1", "IMAGE"), ("image_2", "IMAGE"), ("image_3", "IMAGE"),
                            ("image_4", "IMAGE"), ("mask_1", "MASK"), ("mask_2", "MASK"), ("mask_3", "MASK"), ("mask_4", "MASK")],
                    outputs=[("MODEL", "MODEL")])
        w.link(a, 0, sr, "image_1")
        w.link(a, 1, sr, "mask_1")
        w.link(b, 0, sr, "image_2")
        w.link(b, 1, sr, "mask_2")
        w.node("MarkdownNote", (400, 780), (400, 330), [NOTE_ADV], title="SnapRef Moss (Advanced)")
    else:
        # widgets in the frontend order: adapter, reference_1, strength, fidelity, weight_1, then reference_n / weight_n,
        # and last the upload button the frontend adds for reference_1 (checked in ComfyUI 0.43, frontend 1.57)
        sr = w.node("SnapRefMoss", (400, 0), (450, 640), [adapter, picture, 1.0, 1.0, 1.0, "none", 1.0, "none", 1.0, "none", 1.0, "image"],
                    inputs=[("model", "MODEL"), ("vae", "VAE")], outputs=[("MODEL", "MODEL")], properties={"snapref_moss_slots": 2})
        w.node("MarkdownNote", (0, 400), (330, 420), [NOTE], title="SnapRef Moss")
    w.link(unet, 0, sr, "model")
    w.link(vae, 0, sr, "vae")
    w.link(sr, 0, slg, "model")
    return w


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", default="snapref_moss_v1_pre1.safetensors")
    ap.add_argument("--picture", default="none")
    ap.add_argument("--picture2", default="none")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "workflows"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    build(False, a.adapter, a.picture, a.picture2).dump(out / "snapref_moss.json")
    build(True, a.adapter, a.picture if a.picture != "none" else "example.png",
          a.picture2 if a.picture2 != "none" else "example.png").dump(out / "snapref_moss_advanced.json")
