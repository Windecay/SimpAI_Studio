# Vendored from https://github.com/jtydhr88/ComfyUI-UnlimitedSVG at 57784b1a1717bb9ed30959dd6fbf716a60faa065.
# See LICENSE for the original notices.
from typing_extensions import override

from comfy_api.latest import ComfyExtension, io

from .nodes import UnlimitedSVGImageToSVG, UnlimitedSVGLoader


class UnlimitedSVGExtension(ComfyExtension):
    @override
    async def get_node_list(self) -> list[type[io.ComfyNode]]:
        return [UnlimitedSVGLoader, UnlimitedSVGImageToSVG]


async def comfy_entrypoint() -> UnlimitedSVGExtension:
    return UnlimitedSVGExtension()
