from dataclasses import dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F

import comfy.ops
from comfy import sd1_clip
from comfy.text_encoders.llama import MLP, BaseGenerate, BaseLlama, Llama2_, moe_experts_forward

from .deepencoder import DeepEncoder

IMAGE_TOKEN = 128815
IMAGE_SIZE = 2048


@dataclass
class UnlimitedSVGConfig:
    vocab_size: int = 129280
    hidden_size: int = 1280
    intermediate_size: int = 6848
    moe_intermediate_size: int = 896
    num_hidden_layers: int = 12
    num_attention_heads: int = 10
    num_key_value_heads: int = 10
    num_experts: int = 64
    num_experts_per_tok: int = 6
    num_shared_experts: int = 2
    rms_norm_eps: float = 1e-6
    rope_theta: float = 10000.0
    transformer_type: str = "llama"
    head_dim = 128
    rms_norm_add = False
    mlp_activation = "silu"
    qkv_bias = False
    rope_dims = None
    q_norm = None
    k_norm = None
    rope_scale = None
    final_norm: bool = True
    lm_head: bool = True
    stop_tokens = [1]


class DeepseekExperts(nn.Module):
    def __init__(self, config, device=None, dtype=None, ops=None):
        super().__init__()
        self.num_experts = config.num_experts
        self.gate_up_proj = ops.MoEExperts(num_experts=config.num_experts, in_features=config.hidden_size, out_features=2 * config.moe_intermediate_size, bias=False, device=device, dtype=dtype)
        self.down_proj = ops.MoEExperts(num_experts=config.num_experts, in_features=config.moe_intermediate_size, out_features=config.hidden_size, bias=False, device=device, dtype=dtype)

    def forward(self, x, topk_idx, topk_weight):
        return moe_experts_forward(x, topk_idx, topk_weight, self.num_experts, self.gate_up_proj, self.down_proj, comfy.ops._swiglu_eager)


class DeepseekMoE(nn.Module):
    def __init__(self, config, device=None, dtype=None, ops=None):
        super().__init__()
        self.top_k = config.num_experts_per_tok
        self.gate = ops.Linear(config.hidden_size, config.num_experts, bias=False, device=device, dtype=dtype)
        self.experts = DeepseekExperts(config, device=device, dtype=dtype, ops=ops)
        self.shared_experts = MLP(config, device=device, dtype=dtype, ops=ops, intermediate_size=config.moe_intermediate_size * config.num_shared_experts)

    def forward(self, x):
        flat = x.reshape(-1, x.shape[-1])
        topk_weight, topk_idx = torch.topk(self.gate(flat.float()).softmax(dim=-1), k=self.top_k, dim=-1, sorted=False)
        return self.experts(flat, topk_idx, topk_weight.to(x.dtype)).view(x.shape) + self.shared_experts(x)


class DeepseekDecoder(Llama2_):
    def __init__(self, config, device=None, dtype=None, ops=None):
        super().__init__(config, device=device, dtype=dtype, ops=ops)
        for layer in self.layers[1:]:
            layer.mlp = DeepseekMoE(config, device=device, dtype=dtype, ops=ops)


def fit_box(height, width, size):
    if width > height:
        new_width, new_height = size, max(1, round(height / width * size))
    else:
        new_width, new_height = max(1, round(width / height * size)), size
    return round((size - new_width) * 0.5), round((size - new_height) * 0.5), new_width, new_height


def pad_image(image, size=IMAGE_SIZE):
    image = image[:, :, :, :3].movedim(-1, 1)
    x, y, width, height = fit_box(image.shape[2], image.shape[3], size)
    if image.shape[2:] != (height, width):
        image = F.interpolate(image, size=(height, width), mode="bicubic", antialias=True)
    image = torch.clip(255.0 * image, 0, 255).round() / 255.0
    canvas = torch.full((image.shape[0], 3, size, size), 127 / 255, device=image.device, dtype=image.dtype)
    canvas[:, :, y:y + height, x:x + width] = image
    return canvas * 2.0 - 1.0


class UnlimitedSVG(BaseLlama, BaseGenerate, torch.nn.Module):
    def __init__(self, config_dict, dtype, device, operations):
        super().__init__()
        config = UnlimitedSVGConfig(**config_dict)
        self.num_layers = config.num_hidden_layers
        self.model = DeepseekDecoder(config, device=device, dtype=dtype, ops=operations)
        self.vision = DeepEncoder(config.hidden_size, device=device, dtype=dtype, operations=operations)
        self.dtype = dtype

    def preprocess_embed(self, embed, device):
        if embed["type"] == "image":
            return self.vision(pad_image(embed["data"].to(device, dtype=torch.float32))), None
        return None, None

class UnlimitedSVGTokenizer_(sd1_clip.SDTokenizer):
    def __init__(self, embedding_directory=None, tokenizer_data={}):
        super().__init__(pad_with_end=False, embedding_directory=embedding_directory, embedding_size=1280, embedding_key="unlimited_svg", has_start_token=True, has_end_token=False, pad_to_max_length=False, max_length=99999999, min_length=1, pad_token=2, disable_weights=True, tokenizer_data=tokenizer_data)


class UnlimitedSVGTokenizer(sd1_clip.SD1Tokenizer):
    def __init__(self, embedding_directory=None, tokenizer_data={}):
        super().__init__(embedding_directory=embedding_directory, tokenizer_data=tokenizer_data, name="unlimited_svg", tokenizer=UnlimitedSVGTokenizer_)

    def tokenize_with_weights(self, text, return_word_ids=False, images=[], **kwargs):
        image = kwargs.get("image", None)
        if image is not None and len(images) == 0:
            images = [image[i:i + 1] for i in range(image.shape[0])]
        tokens = super().tokenize_with_weights("<image> " * len(images) + text, return_word_ids=return_word_ids, **kwargs)
        images = iter(images)
        for r in tokens["unlimited_svg"]:
            for i in range(len(r)):
                if r[i][0] == IMAGE_TOKEN:
                    r[i] = ({"type": "image", "data": next(images)},) + r[i][1:]
        return tokens


class UnlimitedSVGClipModel(sd1_clip.SDClipModel):
    def __init__(self, device="cpu", dtype=None, model_options={}):
        super().__init__(device=device, layer="last", layer_idx=None, textmodel_json_config={}, dtype=dtype, special_tokens={"pad": 2}, layer_norm_hidden_state=False, model_class=UnlimitedSVG, model_options=model_options)


class UnlimitedSVGTEModel(sd1_clip.SD1ClipModel):
    def __init__(self, device="cpu", dtype=None, model_options={}):
        super().__init__(device=device, dtype=dtype, name="unlimited_svg", clip_model=UnlimitedSVGClipModel, model_options=model_options)

    def memory_estimation_function(self, tokens, device=None):
        return 6 * 1024 ** 3


def te(dtype_llama):
    class UnlimitedSVGTEModel_(UnlimitedSVGTEModel):
        def __init__(self, device="cpu", dtype=None, model_options={}):
            model_options = model_options.copy()
            model_options["custom_operations"] = comfy.ops.mixed_precision_ops({}, dtype_llama, full_precision_mm=True)
            super().__init__(device=device, dtype=dtype_llama, model_options=model_options)
    return UnlimitedSVGTEModel_
