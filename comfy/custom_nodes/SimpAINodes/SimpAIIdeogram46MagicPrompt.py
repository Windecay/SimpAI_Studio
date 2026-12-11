import json
import logging

from comfy_api.latest import io
from comfy_extras.nodes_ideogram4 import Ideogram46MagicPrompt


logger = logging.getLogger(__name__)
ADAPTER = "qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors"


class SimpAIIdeogram46MagicPrompt(Ideogram46MagicPrompt):
    @classmethod
    def define_schema(cls):
        schema = super().define_schema()
        schema.node_id = "SimpAIIdeogram46MagicPrompt"
        schema.has_intermediate_output = True
        return schema

    @classmethod
    def execute(cls, clip, prompt, seed, width=None, height=None, max_length=2048,
                temperature=0.7, top_k=20, top_p=0.8, images=None):
        try:
            caption = super().execute(
                clip, prompt, seed, width, height, max_length, temperature, top_k, top_p, images,
            )[0]
            data = json.loads(caption)
            if any(image is not None for image in (images or {}).values()):
                valid = isinstance(data.get("instruction_caption", {}).get("high_level_instruction"), str)
            else:
                valid = isinstance(data.get("high_level_description"), str)
            if not valid:
                raise ValueError("Missing Ideogram caption description")
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.warning("Ideogram Magic Prompt returned an invalid caption. Using the original prompt (seed=%s).", seed)
            caption, status = prompt, "invalid_output"
        else:
            status = "rewritten"
        record = {"model": ADAPTER, "prompt": caption, "status": status, "seed": seed}
        return io.NodeOutput(caption, ui={"simpai_pe": [record]})


NODE_CLASS_MAPPINGS = {"SimpAIIdeogram46MagicPrompt": SimpAIIdeogram46MagicPrompt}
