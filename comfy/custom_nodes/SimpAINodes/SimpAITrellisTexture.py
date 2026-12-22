"""Encode an existing Y-up GLB for native Comfy TRELLIS.2 texture sampling."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import struct

import torch
from torch import nn
import torch.nn.functional as F

import folder_paths
import comfy.model_management as mm
from comfy.ldm.trellis2 import vae
from comfy_extras import nodes_trellis2 as trellis


def _dual_grid():
    # Only load the compiled converter. Importing the full package initializes
    # optional renderers and their runtime compilation toolchains.
    spec = importlib.util.find_spec("o_voxel")
    if spec is None:
        raise RuntimeError("TRELLIS.2 requires the o-voxel extension for this Python/CUDA runtime.")
    from importlib.machinery import PathFinder
    native = PathFinder.find_spec("o_voxel._C", spec.submodule_search_locations)
    if not native:
        raise RuntimeError("Missing o_voxel._C extension")
    module = importlib.util.module_from_spec(native)
    native.loader.exec_module(module)
    return module.mesh_to_flexible_dual_grid_cpu


class Downsample(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.norm1 = nn.LayerNorm(channels, eps=1e-6)
        self.conv1 = vae.SparseConv3d(channels, channels // 4, 3)
        self.conv2 = vae.SparseConv3d(channels * 2, channels * 2, 3)
        self.updown = vae.SparseSpatial2Channel()

    def forward(self, x):
        h = self.updown(self.conv1(x.replace(F.silu(self.norm1(x.feats)))))
        skip = self.updown(x).feats
        norm = F.layer_norm(h.feats, h.feats.shape[-1:], eps=1e-6)
        h = self.conv2(h.replace(F.silu(norm)))
        return h.replace(h.feats + skip.reshape(len(skip), -1, 4).mean(-1))


def _encode(points, faces, resolution, checkpoint):
    from safetensors.torch import load_file
    device = mm.get_torch_device()
    mm.free_memory(5 * 1024**3, device)
    indices, vertices, flags = _dual_grid()(
        points, faces, torch.full((3,), 1 / resolution),
        torch.tensor([[0]*3, [resolution]*3], dtype=torch.int), 1., .2, .01, False)
    if not len(indices):
        raise ValueError("No surface in GLB")
    net = nn.Module()
    net.input_layer = nn.Linear(6, 64)
    net.to_latent = nn.Linear(1024, 64)
    net.blocks = nn.ModuleList()
    for channels, count in zip((64, 128, 256, 512, 1024), (0, 4, 8, 16, 4)):
        blocks = [vae.SparseConvNeXtBlock3d(channels) for _ in range(count)]
        if channels < 1024:
            blocks.append(Downsample(channels))
        net.blocks.append(nn.Sequential(*blocks))
    net.load_state_dict(load_file(checkpoint))
    net.blocks.half()
    net.to(device).eval()
    feats = torch.cat([vertices * resolution - indices, flags.float()], 1) - .5
    x = vae.SparseTensor(feats=net.input_layer(feats.to(device)).half(),
                         coords=F.pad(indices, (1, 0)).to(device))
    layers = []
    for block in net.blocks:
        mm.throw_exception_if_processing_interrupted()
        layers.append(x.coords.cpu())
        x = block(x)
    mean = net.to_latent(F.layer_norm(x.feats.float(), (1024,)))[:, :32]
    return layers, trellis.shape_slat_format.process_in(mean).cpu()


def _subdivisions(layers, resolution):
    # Guide the texture decoder with the exact input surface. Each level
    # expects its children in parent-major Morton order, not coordinate order.
    def key(coords):
        return (coords[:, 1] * resolution + coords[:, 2]) * resolution + coords[:, 3]

    cur = layers[-1].long()
    subs = []
    for layer in layers[-2::-1]:
        child = layer.long()
        keys, order = key(cur).sort()
        rank = order[torch.searchsorted(keys, key(child // 2))]
        index = rank * 8 + ((child[:, 1:] % 2) * torch.tensor([1, 2, 4])).sum(1)
        mask = torch.zeros(len(cur) * 8, dtype=torch.bool)
        mask[index] = True
        subs.append(trellis.SparseTensor(feats=mask.reshape(-1, 8), coords=cur.int()))
        cur = child[index.argsort()]
    return subs


class EncodeGLB:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"source": ("STRING",), "encoder": (folder_paths.get_filename_list("vae"),),
                             "resolution": ([512, 1024],)}}

    RETURN_TYPES = ("MESH", "LATENT", "SHAPE_SUBDIVIDES", "TRELLIS_TRANSFORM")
    FUNCTION = "encode"
    CATEGORY = "SimpAI/3D"

    def encode(self, source, encoder, resolution):
        import trimesh
        if not re.fullmatch(r"trellis_[0-9a-f]{64}\.glb", source):
            raise ValueError("Select a GLB model first")
        root = Path(folder_paths.get_input_directory()).resolve()
        path = (root / source).resolve()
        if path.parent != root:
            raise ValueError("Invalid GLB input")
        data = path.read_bytes()
        magic, version, total, size, kind = struct.unpack_from("<4sIII4s", data)
        if (magic, version, total, kind) != (b"glTF", 2, len(data), b"JSON"):
            raise ValueError("Expected a GLB 2.0 model")
        header = json.loads(data[20:20+size])
        if any("uri" in item for field in ("buffers", "images") for item in header.get(field, [])):
            raise ValueError("Please embed all resources in the GLB")
        model = trimesh.load(io.BytesIO(data), file_type="glb", force="mesh", process=False, skip_materials=True)
        if model.is_empty or not len(model.faces) or not max(model.extents) > 0:
            raise ValueError("GLB has no triangle surface")
        center = torch.tensor(model.bounds.mean(0), dtype=torch.float)
        scale = float(max(model.extents)) / .94
        xyz = (torch.tensor(model.vertices, dtype=torch.float) - center) / scale
        faces = torch.tensor(model.faces, dtype=torch.int)
        if not torch.isfinite(xyz).all() or faces.min() < 0 or faces.max() >= len(xyz):
            raise ValueError("Invalid mesh coordinates or triangles")
        x, y, z = xyz.T
        points = torch.stack([x, -z, y], 1) + .5
        layers, features = _encode(points, faces, resolution, folder_paths.get_full_path_or_raise("vae", encoder))
        latent = dict(samples=features.T[None, :, :, None].contiguous(), coords=layers[-1],
                      coord_resolution=resolution // 16, model_frame="z_up", type="trellis2")
        mesh = trellis.Types.MESH(vertices=xyz[None], faces=faces[None])
        return mesh, latent, _subdivisions(layers, resolution), (center, scale)


class RestoreGLB:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"mesh": ("MESH",), "transform": ("TRELLIS_TRANSFORM",)}}

    RETURN_TYPES = ("MESH",)
    FUNCTION = "restore"
    CATEGORY = "SimpAI/3D"

    def restore(self, mesh, transform):
        result = copy.copy(mesh)
        center, scale = transform
        result.vertices = mesh.vertices * scale + center.to(mesh.vertices)
        return (result,)


class ReferenceViews:
    @classmethod
    def INPUT_TYPES(cls):
        optional = {}
        for side in ("left", "right", "back", "top", "bottom"):
            optional[side + "_image"] = ("IMAGE",)
            optional[side + "_mask"] = ("MASK",)
        return {"required": {"clip_vision": ("CLIP_VISION",), "front_image": ("IMAGE",),
                             "front_mask": ("MASK",)}, "optional": optional}

    RETURN_TYPES = ("CONDITIONING", "CONDITIONING")
    FUNCTION = "encode"
    CATEGORY = "SimpAI/3D"

    def encode(self, clip_vision, **views):
        encoded = []
        for side in ("front", "left", "right", "back", "top", "bottom"):
            if side + "_image" not in views:
                continue
            image = views[side + "_image"][0, :, :, :3]
            mask = views[side + "_mask"][0].to(image)
            y, x = torch.where(mask > .5)
            if not len(y):
                raise ValueError(f"No foreground detected: {side}")
            cx, cy = int(x.min()+x.max()) // 2, int(y.min()+y.max()) // 2
            radius = max(1, int(max(x.max()-x.min(), y.max()-y.min()) * .55))
            padded = F.pad((image * mask[..., None]).permute(2, 0, 1), (radius,) * 4)
            crop = padded[:, cy:cy+2*radius, cx:cx+2*radius]
            rgb = F.interpolate(crop[None], (1024, 1024), mode="bilinear").permute(0, 2, 3, 1)
            encoded.append(trellis.Trellis2Conditioning.execute(clip_vision, rgb))

        def combine(index):
            rows = [pair[index][0] for pair in encoded]
            return [[torch.cat([row[0] for row in rows], 1),
                     {"embeds": torch.cat([row[1]["embeds"] for row in rows], 1)}]]
        return combine(0), combine(1)


NODE_CLASS_MAPPINGS = {
    "SimpAITrellisEncodeGLB": EncodeGLB,
    "SimpAITrellisReferenceViews": ReferenceViews,
    "SimpAITrellisRestoreGLB": RestoreGLB,
}
