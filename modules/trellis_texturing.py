"""Studio GLB handoff and per-run TRELLIS.2 graph controls."""
import base64
import copy
import json
import hashlib
import io
import os
from pathlib import Path
import tempfile
import zipfile

from modules.direct3d_v3 import apply_view_inputs


def stage_glb(upload, directory, user_did):
    """Only accept a preprocessed Gradio File. Never take a workflow path from the browser."""
    if not upload or not user_did or Path(upload).suffix.lower() != ".glb":
        raise ValueError("请先选择 GLB 模型。")
    data = Path(upload).read_bytes()
    if data[:8] != b"glTF\x02\x00\x00\x00" or int.from_bytes(data[8:12], "little") != len(data):
        raise ValueError("请选择有效的 GLB 2.0 模型。")
    digest = hashlib.sha256(str(user_did).encode() + b"\0" + data).hexdigest()
    dest = Path(directory) / f"trellis_{digest}.glb"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
            temp = Path(f.name)
            f.write(data)
        try:
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
    return dest.name


def reference_path(library, media_id):
    # Never embed source photos in the GLB or publish them as gallery metadata.
    key = hashlib.sha256(media_id.encode()).hexdigest()
    return Path(library.gallery_root) / "mesh_views" / (key + ".zip")


def _digest(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest().encode()


def remember_views(task, path, media_id):
    from PIL import Image
    from modules.media_library import get_user_media_library

    if task.task_method not in ("scene_direct3d_v3", "scene_trellis2_texturing"):
        return
    if Path(path).suffix.lower() != ".glb" or not task.scene_canvas_image:
        return
    library = get_user_media_library(task.user_did)
    dest = reference_path(library, media_id)
    dest.parent.mkdir(exist_ok=True)
    views = [task.scene_canvas_image["image"]] + [
        getattr(task, f"scene_input_image{i}", None) for i in range(1, 6)]
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        with zipfile.ZipFile(temp, "w") as archive:
            archive.comment = _digest(path)
            for index, pixels in enumerate(views):
                if pixels is not None:
                    with io.BytesIO() as data:
                        Image.fromarray(pixels).save(data, format="WEBP", quality=95)
                        archive.writestr(f"{index}.webp", data.getvalue())
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def load_result(library, media_id, *, sketch_front=False):
    import numpy as np
    from PIL import Image

    path = library.media_path(media_id)
    if not path or Path(path).suffix.lower() != ".glb":
        raise ValueError("当前身份无法读取该 GLB，或模型已被移除。")
    dest = reference_path(library, media_id)
    views = [None] * 6
    if dest.is_file():
        with zipfile.ZipFile(dest) as archive:
            if archive.comment != _digest(path):
                return path, views
            for i in range(6):
                key = f"{i}.webp"
                if key in archive.namelist():
                    data = archive.read(key)
                    if i == 0 and sketch_front:
                        # The scene canvas is a JSON textbox, not a Gradio Image.
                        views[i] = json.dumps({
                            "image": "data:image/webp;base64," + base64.b64encode(data).decode("ascii"),
                            "mask": None,
                        })
                        continue
                    with Image.open(io.BytesIO(data)) as image:
                        views[i] = np.array(image.convert("RGBA"))
    return path, views


def configure(prompt, params):
    graph = copy.deepcopy(prompt)
    source = params.get("trellis_glb")
    if not source:
        raise ValueError("请先选择 GLB 模型。")
    def enabled(key):
        return str(params.get(key, "")).lower() in ("true", "1")

    graph["6"]["inputs"].update(source=source, resolution=512 if enabled("switch_option2") else 1024)
    steps = int(params.get("var_number2") or 12)
    graph["11"]["inputs"].update(steps=steps, end_at_step=steps, cfg=float(params.get("var_number3") or 1))
    size = 4096 if enabled("switch_option3") else 2048
    graph["14"]["inputs"]["resolution"] = size
    graph["15"]["inputs"]["texture_size"] = size
    if enabled("switch_option1"):
        graph = apply_view_inputs(graph, "SimpAITrellisReferenceViews")
    return graph
