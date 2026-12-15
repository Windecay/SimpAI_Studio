"""Small, data-only diagnostics shared by Studio and the standalone ComfyD process."""
import re


def memory_issue(event):
    if not isinstance(event, dict):
        return None
    kind = str(event.get("exception_type", ""))[:160].lower()
    text = str(event.get("exception_message", ""))[:2048].lower()
    if ("allocation on device" in text or "cuda_error_out_of_memory" in text or "显存不足" in text
            or ("out of memory" in text and re.search(r"cuda|gpu|vram|hip error", text))
            or kind.endswith("cuda.outofmemoryerror")):
        return "gpu_memory"
    if kind.endswith("memoryerror") or "out of memory" in text or "内存不足" in text:
        return "memory"
    return None


def execution_issue(event):
    """Do not forward exception text, tracebacks, file names or inputs to the model."""
    if not isinstance(event, dict):
        return None
    node = str(event.get("node_id", ""))
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", node):
        return None
    kind = str(event.get("exception_type", "")).rsplit(".", 1)[-1]
    text = str(event.get("exception_message", ""))[:2048].lower()
    if memory_issue(event):
        return None
    if any(word in text for word in ("shapes cannot be multiplied", "size mismatch", "shape mismatch",
                                     "size of tensor", "sizes of tensors", "invalid shape", "dimension out of range",
                                     "must match the size", "expected input", "invalid for input of size")):
        code = "shape_mismatch"
    elif any(word in text for word in ("must be divisible", "must be a multiple", "divisible by",
                                      "input and output sizes should be greater than 0", "height and width must be > 0")):
        code = "invalid_dimensions"
    else:
        code = {"ValueError": "node_value_error", "TypeError": "node_type_error",
                "IndexError": "node_index_error", "KeyError": "node_key_error",
                "ZeroDivisionError": "division_by_zero"}.get(kind)
    return {"node_id": node, "code": code} if code else None


def validation_issues(node_errors):
    if not isinstance(node_errors, dict):
        return []
    codes = {"required_input_missing": "missing_input", "return_type_mismatch": "link_type_mismatch",
             "bad_linked_input": "invalid_link", "value_smaller_than_min": "invalid_input_value",
             "value_bigger_than_max": "invalid_input_value", "invalid_input_type": "invalid_input_value",
             "value_not_in_list": "invalid_input_value", "custom_validation_failed": "invalid_input_value",
             "invalid_dynamic_input": "invalid_input_value", "dependency_cycle": "workflow_cycle"}
    result = []
    for node_id, entry in node_errors.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("errors"), list):
            return []
        for error in entry["errors"]:
            if not isinstance(error, dict) or not isinstance(error.get("extra_info", {}), dict):
                return []
            code = codes.get(str(error.get("type")))
            if not code:
                return []
            result.append({"node_id": str(node_id), "code": code,
                           "input": error.get("extra_info", {}).get("input_name") or ""})
    return result
