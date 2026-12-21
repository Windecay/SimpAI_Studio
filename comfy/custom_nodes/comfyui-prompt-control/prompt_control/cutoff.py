import torch
import copy
import re

import numpy as np
import logging

log = logging.getLogger("comfyui-prompt-control")


def content_tokens(tokenizer, prompt, emb_lookup):
    tokens = []
    positions = []
    special = (tokenizer.start_token, tokenizer.end_token, tokenizer.pad_token)
    for i, token in enumerate(t for row in prompt for t in row):
        value = token[0]
        if torch.is_tensor(value):
            for n, embedding in enumerate(emb_lookup):
                if torch.equal(value, embedding):
                    break
            else:
                n = len(emb_lookup)
                emb_lookup.append(value)
            value = -1 - n
        elif (token[2] == 0 if len(token) > 2 else value in special):
            continue
        tokens.append(value)
        positions.append(i)
    return tokens, positions


def mask_token_id(tokenizer, text):
    return tokenizer.tokenizer(text)["input_ids"][tokenizer.tokens_start]


def get_sublists(super_list, sub_list):
    if not sub_list:
        return []
    positions = []
    for candidate_ind in (i for i, e in enumerate(super_list) if e == sub_list[0]):
        if super_list[candidate_ind : candidate_ind + len(sub_list)] == sub_list:
            positions.append(candidate_ind)
    return positions


def cutoff_add_region(
    clip_regions, tokenizer, region_text, target_text, weight, strict_mask, start_from_masked, mask_token
):
    """Adds a cut region to the clip_regions dictionary. It is modified in place"""
    base_tokens = clip_regions["base_tokens"]
    region_outputs = []
    target_outputs = []
    if strict_mask is not None:
        clip_regions["strict_mask"] = float(strict_mask)
    if start_from_masked is not None:
        clip_regions["start_from_masked"] = float(start_from_masked)
    if mask_token is not None:
        clip_regions["mask_token"] = mask_token_id(tokenizer, mask_token)
    if weight is None:
        weight = 1.0
    else:
        weight = float(weight)

    region_text = region_text.strip()
    target_text = target_text.strip()

    strict_mask = clip_regions["strict_mask"]
    start_from_masked = clip_regions["start_from_masked"]
    mask_token = clip_regions["mask_token"]
    log.info(f"CUT region {region_text=} {target_text=} {weight=} {strict_mask=} {start_from_masked=} {mask_token=}")

    emb_lookup = []
    prompt_tokens, positions = content_tokens(tokenizer, base_tokens, emb_lookup)
    mask_length = sum(map(len, base_tokens))

    def tokenize(text):
        weighted = tokenizer.tokenize_with_weights(text, return_word_ids=True)
        return content_tokens(tokenizer, weighted, emb_lookup)[0]

    for rt in region_text.split("\n"):
        region_tokens = tokenize(rt)
        regions = get_sublists(prompt_tokens, region_tokens)

        region_mask = np.zeros((1, mask_length))
        for r in regions:
            region_mask[0, positions[r : r + len(region_tokens)]] = 1
        region_outputs.append(region_mask)

        # calc target mask
        targets = []
        for target in target_text.split(" "):
            # deal with underscores
            target = re.sub(r"(?<!\\)_", " ", target)
            target = re.sub(r"\\_", "_", target)

            target_tokens = tokenize(target)

            targets.extend([(x, len(target_tokens)) for x in get_sublists(region_tokens, target_tokens)])
        targets = [(t_start + r, t_start + t_end + r) for r in regions for t_start, t_end in targets]

        targets_mask = np.zeros((1, mask_length))
        for t_start, t_end in targets:
            targets_mask[0, positions[t_start:t_end]] = 1
        target_outputs.append(targets_mask)

    # prepare output
    region_mask_list = clip_regions["regions"].copy()
    region_mask_list.extend(region_outputs)
    target_mask_list = clip_regions["targets"].copy()
    target_mask_list.extend(target_outputs)
    weight_list = clip_regions["weights"].copy()
    weight_list.extend([weight] * len(region_outputs))

    clip_regions["regions"] = region_mask_list
    clip_regions["targets"] = target_mask_list
    clip_regions["weights"] = weight_list


def create_masked_prompt(weighted_tokens, mask, mask_token):
    new_prompt = copy.deepcopy(weighted_tokens)
    offset = 0
    for row in new_prompt:
        for i in np.flatnonzero(mask[0, offset : offset + len(row)]):
            row[i] = (mask_token,) + row[i][1:]
        offset += len(row)
    return new_prompt


def process_cuts(encode, extra, tokens):
    if not extra.get("cuts"):
        return encode(tokens)

    base = {
        "base_tokens": tokens,
        "regions": [],
        "targets": [],
        "weights": [],
        "strict_mask": 1.0,
        "start_from_masked": 1.0,
        "mask_token": mask_token_id(extra["tokenizer"], "+"),
    }

    for cut in extra["cuts"]:
        cutoff_add_region(base, extra["tokenizer"], *cut)

    return encode_regions(base, encode, extra["tokenizer"])


def debug_tokens(label, prompt, tokenizer):
    log.debug("Tokens for %s", label)
    for tokens in prompt:
        tokens = (t for t in tokens if not torch.is_tensor(t[0]))
        log.debug(" ".join(f"{x[0][0]} {x[1]}" for x in tokenizer.untokenize(tokens) if x[0][0] != tokenizer.end_token))


def encode_regions(clip_regions, encode, tokenizer):
    base_weighted_tokens = clip_regions["base_tokens"]
    start_from_masked = clip_regions["start_from_masked"]
    mask_token = clip_regions["mask_token"]
    strict_mask = clip_regions["strict_mask"]

    # calc base embedding
    base_embedding_full, pool, *extra = encode(base_weighted_tokens)

    # Avoid numpy value error and passthrough base embeddings if no regions are set.

    # calc global target mask
    global_target_mask = np.any(np.stack(clip_regions["targets"]), axis=0).astype(int)

    # calc global region mask
    global_region_mask = np.any(np.stack(clip_regions["regions"]), axis=0).astype(float)
    regions_sum = np.sum(np.stack(clip_regions["regions"]), axis=0)
    regions_normalized = np.divide(1, regions_sum, out=np.zeros_like(regions_sum), where=regions_sum != 0)

    # mask base embeddings
    base_masked_prompt = create_masked_prompt(base_weighted_tokens, global_target_mask, mask_token)
    debug_tokens("base_masked", base_masked_prompt, tokenizer)
    base_embedding_masked = encode(base_masked_prompt)[0]
    base_embedding_start = base_embedding_full * (1 - start_from_masked) + base_embedding_masked * start_from_masked
    base_embedding_outer = base_embedding_full * (1 - strict_mask) + base_embedding_masked * strict_mask

    region_embeddings = []
    for region, target, weight in zip(clip_regions["regions"], clip_regions["targets"], clip_regions["weights"]):
        region_masking = torch.tensor(
            regions_normalized * region * weight, dtype=base_embedding_full.dtype, device=base_embedding_full.device
        ).unsqueeze(-1)

        region_prompt = create_masked_prompt(base_weighted_tokens, global_target_mask - target, mask_token)
        debug_tokens("region", region_prompt, tokenizer)
        region_emb = encode(region_prompt)[0]
        region_emb -= base_embedding_start
        # NegPiP support:
        if region_emb.shape[1] == 2 * region_masking.shape[1]:
            region_masking = torch.repeat_interleave(region_masking, 2, dim=1)
        region_emb *= region_masking

        region_embeddings.append(region_emb)
    region_embeddings = torch.stack(region_embeddings).sum(axis=0)

    embeddings_final_mask = torch.tensor(
        global_region_mask, dtype=base_embedding_full.dtype, device=base_embedding_full.device
    ).unsqueeze(-1)
    # NegPiP support:
    if region_embeddings.shape[1] == 2 * embeddings_final_mask.shape[1]:
        embeddings_final_mask = torch.repeat_interleave(embeddings_final_mask, 2, dim=1)

    embeddings_final = base_embedding_start * embeddings_final_mask + base_embedding_outer * (1 - embeddings_final_mask)
    embeddings_final += region_embeddings
    return (embeddings_final, pool) + tuple(extra)
