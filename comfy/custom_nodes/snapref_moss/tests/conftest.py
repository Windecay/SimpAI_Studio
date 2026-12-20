"""The package is loaded the way ComfyUI loads a custom node (by path, under a name of the loader's choosing), without
ComfyUI: the root __init__ then registers no nodes and the runtime in core/ is plain torch."""
import importlib
import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


def load_package(name: str = "srm", root: pathlib.Path = ROOT):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, root / "__init__.py", submodule_search_locations=[str(root)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


load_package()


@pytest.fixture(autouse=True)
def _fresh_store():
    """every test starts with empty caches (the store is process-wide by design)"""
    RT = importlib.import_module("srm.core.runtime")
    AD = importlib.import_module("srm.core.adapter")
    RT.STORE.clear()
    RT.STORE.encodes = 0
    AD._loaded.clear()
    import torch
    with torch.no_grad():        # as in ComfyUI's sampling: the read works in place
        yield
    RT.STORE.clear()
    AD._loaded.clear()
