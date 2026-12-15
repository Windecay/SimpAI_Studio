"""Pinned files shared by the Studio catalog and the standalone model checker."""
import os
from urllib.parse import urlsplit


DIRECTORY = "Qwen4-35B-A3B-Unbound-GGUF"
PACKAGE_ID = 63
VERSION = "Qwen4-35B-A3B-Unbound-RCO-IQ3_XXS"
LABEL = "Qwen4 35B A3B Unbound RCO-IQ3_XXS"
REPO = f"nokeepai/{DIRECTORY}"
REVISION = "5602bf05badf05ff423cefbda65ce652deeab713"
MODELSCOPE_REPO = "windecay/SimpAI_dev"
MODELSCOPE_REVISION = "master"
MODELSCOPE_DIRECTORY = "SimpleModels/LLM/Qwen4-35B-A3B-Converted-GGUF"
FIRST = f"{VERSION}-00001-of-00002.gguf"
SECOND = f"{VERSION}-00002-of-00002.gguf"
PROJECTOR = "mmproj-Q8_0.gguf"
MODELSCOPE_NAMES = {
    FIRST: FIRST.replace("Unbound", "Converted"),
    SECOND: SECOND.replace("Unbound", "Converted"),
    PROJECTOR: PROJECTOR,
}
FILES = {
    FIRST: (15537913984, "dbfa12307ca2a0ce80e933ec33da40b6f69b51a774454390b19954326014ca6d"),
    SECOND: (11520258240, "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"),
    PROJECTOR: (614194752, "e06be4b4d600cbb7a5f6cea9aabe17727d7db755ec6e7dc7c19dd4c25028acd6"),
}
ALIASES = [f"llamacpp:LLM:{DIRECTORY}/{name}" for name in (FIRST, SECOND)]


def remote_path(name):
    subdir = "" if name == PROJECTOR else "RCO-IQ3_XXS/"
    return f"/{REPO}/resolve/{REVISION}/{subdir}{name}"


def modelscope_path(name):
    return (
        f"/models/{MODELSCOPE_REPO}/resolve/{MODELSCOPE_REVISION}/"
        f"{MODELSCOPE_DIRECTORY}/{MODELSCOPE_NAMES[name]}"
    )


def urls(name):
    return (
        "https://modelscope.cn" + modelscope_path(name),
        "https://huggingface.co" + remote_path(name),
    )


def checksum(url):
    path = urlsplit(url).path
    for name in FILES:
        if path in {remote_path(name), modelscope_path(name)}:
            return FILES[name][1]
    return None


def package_dirs(roots, relative):
    """Keep both shards and their projector together across multiple LLM search roots."""
    folder, _, file = relative.replace("\\", "/").rpartition("/")
    if folder != DIRECTORY or file not in FILES:
        return roots
    for name in FILES:
        for root in roots:
            if os.path.isfile(os.path.join(root, DIRECTORY, name)):
                return [root]
    return roots


def vlm_config():
    overseas = os.getenv("SIMPLEAI_DOWNLOAD_SOURCE", "").strip().lower() == "huggingface"
    return {
        "label": LABEL, "model": DIRECTORY, "gguf_file": FIRST, "model_file": f"{DIRECTORY}/{FIRST}",
        "mmproj_file": PROJECTOR, "chat_handler": "Qwen4", "architecture": "Qwen4",
        "n_ctx": 8192, "model_sizes": {name: data[0] for name, data in FILES.items()},
        "model_urls": {name: ",".join(reversed(urls(name)) if overseas else urls(name)) for name in FILES},
        "is_llamacpp": True, "backend": "llamacpp", "source_catalog": "LLM",
        "capabilities": ["text", "image"], "recommended": True, "strata_recommended": True,
        "aliases": list(ALIASES),
    }


def package_files():
    return [f"LLM,{DIRECTORY}/{name},{size},{sha},{','.join(urls(name))}"
            for name, (size, sha) in FILES.items()]
