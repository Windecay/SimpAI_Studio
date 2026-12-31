"""ComfyUI custom node for running unified W4A8 MAGI-2 (.safetensors) via low-VRAM NVMe streaming."""

from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

try:
    from .backend.advisor import register_routes as _register_advisor_routes

    _register_advisor_routes()

    from .backend.times import register_routes as _register_times_routes

    _register_times_routes()
except Exception:
    pass

WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
