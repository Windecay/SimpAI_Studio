"""Anima Role Ref KV — two independent nodes, one adapter engine.

``Anima Role Ref KV``        (``nodes.py``)  sampler: owns the whole Euler loop, returns LATENT.
``Anima Role Ref KV Apply``  (``apply.py``)  patch: returns a MODEL for any sampler.
"""
from .apply import NODE_CLASS_MAPPINGS as _APPLY_CLASSES
from .apply import NODE_DISPLAY_NAME_MAPPINGS as _APPLY_NAMES
from .nodes import NODE_CLASS_MAPPINGS as _SAMPLER_CLASSES
from .nodes import NODE_DISPLAY_NAME_MAPPINGS as _SAMPLER_NAMES

__version__ = "3.1.0"

NODE_CLASS_MAPPINGS = {**_SAMPLER_CLASSES, **_APPLY_CLASSES}
NODE_DISPLAY_NAME_MAPPINGS = {**_SAMPLER_NAMES, **_APPLY_NAMES}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
