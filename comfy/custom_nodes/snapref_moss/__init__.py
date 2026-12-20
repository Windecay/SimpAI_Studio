"""SnapRef Moss for ComfyUI. This folder is the custom node: put it (or clone it) into ComfyUI/custom_nodes.

Nothing besides ComfyUI is required. onnxruntime is optional (background removal for pictures without transparency).

A second copy of this package in custom_nodes registers nothing, so the nodes, the web panel and the server route
exist once whichever folder name each copy has."""
import logging
import os
import sys

__version__ = "0.1.0"
MARK = "snapref_moss_node"      # how a loaded copy of this package is recognised

try:
    from . import nodes as _nodes
except ModuleNotFoundError as exc:      # imported outside ComfyUI (tests, tools): no nodes, the runtime still loads
    if (exc.name or "").split(".")[0] not in ("comfy", "folder_paths"):
        raise
    _nodes = None


def _loaded_elsewhere():
    """Folder of another copy of this package already loaded in this process, or None."""
    here = os.path.dirname(os.path.realpath(__file__))
    for mod in list(sys.modules.values()):
        try:    # plain __dict__ read: never triggers a lazily loaded module
            attrs = object.__getattribute__(mod, "__dict__")
        except (AttributeError, TypeError):
            continue
        if attrs.get("SNAPREF_MOSS_MARK") != MARK or not attrs.get("__file__"):
            continue
        there = os.path.dirname(os.path.realpath(attrs["__file__"]))
        if there != here:
            return there
    return None


_ELSEWHERE = _loaded_elsewhere() if _nodes is not None else None
if _nodes is None:
    NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS, WEB_DIRECTORY = {}, {}, None
elif _ELSEWHERE is not None:
    logging.getLogger("snapref_moss").warning(
        "[SnapRef Moss] already loaded from %s; skipping the copy in %s. Keep only one SnapRef Moss in custom_nodes.",
        _ELSEWHERE, os.path.dirname(os.path.realpath(__file__)))
    NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS, WEB_DIRECTORY = {}, {}, None
else:
    SNAPREF_MOSS_MARK = MARK
    NODE_CLASS_MAPPINGS = _nodes.NODE_CLASS_MAPPINGS
    NODE_DISPLAY_NAME_MAPPINGS = _nodes.NODE_DISPLAY_NAME_MAPPINGS
    WEB_DIRECTORY = "./web"
    _nodes.register_routes()        # once per process: a second copy registering the same route would stop the server

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
