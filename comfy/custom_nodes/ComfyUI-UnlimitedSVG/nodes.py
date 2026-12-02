import logging
import re
from io import BytesIO
from types import SimpleNamespace
from xml.etree import ElementTree

import torch
import torch.nn.functional as F

import comfy.sd
import comfy.utils
import folder_paths
from comfy_api.latest import io
from comfy_api.latest._util.image_types import SVG

from .unlimited_svg import IMAGE_SIZE, UnlimitedSVGTokenizer, fit_box, te

TAG = re.compile(r'''<(/?)([A-Za-z][\w:.-]*)(?:[^<>"']|"[^"]*"|'[^']*')*?(/?)>''')
SVG_START = re.compile(r"<svg(?=[\s>/])")
SVG_NS = "http://www.w3.org/2000/svg"


def load_clip(path):
    sd = comfy.utils.load_torch_file(path, safe_load=True)
    if not {"tokenizer_json", "vision.sam.pos_embed", "model.norm.weight"}.issubset(sd):
        raise ValueError("Select the converted Unlimited SVG weights (unlimited_svg.safetensors).")
    tokenizer_data = {"unlimited_svg_tokenizer_json": sd.pop("tokenizer_json").numpy().tobytes().decode("utf-8")}
    target = SimpleNamespace(params={}, clip=te(sd["model.norm.weight"].dtype), tokenizer=UnlimitedSVGTokenizer)
    return comfy.sd.CLIP(target, embedding_directory=folder_paths.get_folder_paths("embeddings"), tokenizer_data=tokenizer_data, parameters=comfy.utils.calculate_parameters(sd), state_dict=[sd])


def close_svg(text):
    start_tag = SVG_START.search(text)
    if start_tag is None:
        return "", 0
    start = start_tag.start()
    open_tags = []
    end = start
    for tag in TAG.finditer(text, start):
        end = tag.end()
        if tag[1]:
            if not open_tags or open_tags[-1] != tag[2]:
                raise RuntimeError("The model wrote invalid SVG tags. Try another temperature or seed.")
            open_tags.pop()
        elif not tag[3]:
            open_tags.append(tag[2])
        if not open_tags:
            break
    return text[start:end] + "".join(f"</{name}>" for name in reversed(open_tags)), len(open_tags)


def extract_svg(text):
    svg, open_tags = close_svg(text)
    if not svg:
        raise RuntimeError("The model did not write an SVG. Try another temperature or seed.")
    if open_tags:
        logging.warning("SVG stopped at max_length; closed %d open elements. Increase max_length for the full image.", open_tags)
    try:
        root = ElementTree.fromstring(svg)
    except ElementTree.ParseError as e:
        raise RuntimeError(f"The model wrote an invalid SVG ({e}). Try another temperature or seed.") from e
    if root.tag not in ("svg", f"{{{SVG_NS}}}svg"):
        raise RuntimeError("The model wrote an invalid SVG root element.")
    return svg


def crop_canvas(svg, height, width):
    x, y, w, h = (v * 1024 / IMAGE_SIZE for v in fit_box(height, width, IMAGE_SIZE))
    root = TAG.match(svg).group()
    ending = "/>" if root.endswith("/>") else ">"
    opening = root[:-len(ending)]
    attributes = {"xmlns": SVG_NS, "viewBox": f"{x:g} {y:g} {w:g} {h:g}", "width": width, "height": height}
    for name, value in attributes.items():
        replacement = f' {name}="{value}"'
        pattern = rf'''\s{re.escape(name)}\s*=\s*(?:"[^"]*"|'[^']*')'''
        opening, replaced = re.subn(pattern, replacement, opening, count=1)
        if not replaced:
            opening += replacement
    return opening + ending + svg[len(root):]


class UnlimitedSVGLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="UnlimitedSVGLoader",
            display_name="Load Unlimited SVG Model",
            category="loaders",
            inputs=[io.Combo.Input("model_name", options=folder_paths.get_filename_list("text_encoders"))],
            outputs=[io.Clip.Output()],
        )

    @classmethod
    def execute(cls, model_name) -> io.NodeOutput:
        return io.NodeOutput(load_clip(folder_paths.get_full_path_or_raise("text_encoders", model_name)))


class UnlimitedSVGImageToSVG(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="UnlimitedSVGImageToSVG",
            display_name="Image to SVG (Unlimited SVG)",
            category="image",
            search_aliases=["vectorize", "trace", "svg"],
            inputs=[
                io.Image.Input("image"),
                io.Clip.Input("clip"),
                io.Int.Input("max_length", default=30000, min=1, max=32768, tooltip="Maximum number of tokens in the SVG."),
                io.Float.Input("temperature", default=0.0, min=0.0, max=2.0, step=0.01, tooltip="0 is deterministic. Keep 0-0.3 for diagrams, charts and CAD; use 0.5-0.8 for photos and natural scenes."),
                io.Int.Input("seed", default=0, min=0, max=0xffffffffffffffff, control_after_generate=True, tooltip="Used when temperature is above 0."),
                io.Mask.Input("mask", optional=True, tooltip="Transparent areas of the image; they are filled with white before conversion. Connect the MASK output of Load Image."),
            ],
            outputs=[io.SVG.Output()],
        )

    @classmethod
    def execute(cls, image, clip, max_length, temperature, seed, mask=None) -> io.NodeOutput:
        if mask is not None:
            mask = F.interpolate(mask.reshape(-1, 1, mask.shape[-2], mask.shape[-1]), size=image.shape[1:3], mode="bilinear").movedim(1, -1)
            image = torch.lerp(image[..., :3], torch.ones_like(image[..., :3]), mask.to(image))
        svgs = []
        for i in range(image.shape[0]):
            tokens = clip.tokenize("SVG:", images=[image[i:i + 1]])
            text = clip.decode(clip.generate(
                tokens, do_sample=temperature > 0, max_length=max_length, temperature=temperature,
                top_k=0, top_p=1.0, min_p=0.0, repetition_penalty=1.0, seed=seed,
            ))
            svgs.append(BytesIO(crop_canvas(extract_svg(text), image.shape[1], image.shape[2]).encode("utf-8")))
        return io.NodeOutput(SVG(svgs))
