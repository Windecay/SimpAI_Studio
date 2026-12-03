import argparse
import ast
import logging
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "main_comfyd.py"


@pytest.fixture
def normalize():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_comfyd_compiler_args")
    namespace = {"argparse": argparse}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace["_comfyd_compiler_args"]


@pytest.mark.parametrize("argv,expected", [
    ([], []),
    (["--disable-comfy-compiler"], ["--disable-comfy-compiler"]),
    (["--enable-comfy-compiler"], []),
    (["--port", "8187", "--reserve-vram", "1", "--use-sage-attention"],
     ["--port", "8187", "--reserve-vram", "1", "--use-sage-attention"]),
    (["--port", "8187", "--disable-comfy-compiler"],
     ["--port", "8187", "--disable-comfy-compiler"]),
    (["--enable-comfy-compiler", "--disable-cuda-graphs"], ["--disable-cuda-graphs"]),
])
def test_compiler_args_preserve_explicit_policy(normalize, argv, expected):
    original = argv.copy()
    assert normalize(argv) == expected
    assert argv == original


def test_conflicting_compiler_args_are_rejected(normalize):
    with pytest.raises(SystemExit):
        normalize(["--enable-comfy-compiler", "--disable-comfy-compiler"])


def test_compiler_args_are_normalized_before_comfy_parses():
    source = SOURCE.read_text(encoding="utf-8")
    assert source.index("sys.argv[1:] = _comfyd_compiler_args(sys.argv[1:])") < source.index("import comfy.options")


@pytest.mark.parametrize("argv,disabled", [([], False), (["--enable-comfy-compiler"], False), (["--disable-comfy-compiler"], True)])
def test_core_parser_preserves_dynamic_vram(normalize, argv, disabled):
    code = """
import sys
sys.path.insert(0, sys.argv[1])
del sys.argv[1]
import comfy.options
comfy.options.enable_args_parsing()
from comfy.cli_args import args
assert args.disable_comfy_compiler == DISABLED
assert args.disable_cuda_graphs == DISABLED
assert not args.disable_dynamic_vram
"""
    subprocess.run(
        [sys.executable, "-c", code.replace("DISABLED", repr(disabled)), str(ROOT), *normalize(argv)],
        check=True, timeout=30,
    )


@pytest.mark.parametrize("system,nvidia,flags,expected_mib", [
    ("nt", True, [], [512, 1024, 1536, 2048, 2048]),
    ("nt", True, ["--disable-cuda-graphs"], [512, 1024, 1536, 2048, 2048]),
    ("nt", True, ["--vram-headroom=0"], [0] * 5),
    ("nt", True, ["--vram-headroom", "0.25", "--reserve-vram", "3"], [256] * 5),
    ("nt", True, ["--reserve-vram", "0"], [0] * 5),
    ("nt", True, ["--reserve-vram", "3"], [0] * 5),
    ("nt", True, ["--disable-comfy-compiler"], [0] * 5),
    ("nt", True, ["--disable-comfy-compiler", "--vram-headroom", "3"], [3072] * 5),
    ("nt", True, ["--disable-dynamic-vram"], None),
    ("nt", True, ["--cpu"], None),
    ("nt", False, [], [0] * 5),
    ("posix", True, [], [0] * 5),
])
def test_compiler_device_headroom(monkeypatch, normalize, system, nvidia, flags, expected_mib):
    monkeypatch.syspath_prepend(str(ROOT))
    import comfy.options

    monkeypatch.setattr(comfy.options, "args_parsing", True)
    monkeypatch.setattr(sys, "argv", ["comfyd", *normalize(flags)])
    cli = runpy.run_path(str(ROOT / "comfy/cli_args.py"))
    assert isinstance(cli["args"].vram_headroom, (float, int))
    capacities = {4: 8, 1: 16, 3: 24, 0: 32, 2: 48}
    devices = [SimpleNamespace(index=index) for index in capacities]
    memory = SimpleNamespace(is_nvidia=lambda: nvidia, is_amd=lambda: not nvidia, rocm_version=(7, 14),
                             torch_version_numeric=(2, 12), get_all_torch_devices=lambda: devices,
                             get_total_memory=Mock(side_effect=lambda device: capacities[device.index] * 1024 ** 3))
    control = Mock()
    runtime = SimpleNamespace(model_management=memory, memory_management=SimpleNamespace(aimdo_enabled=False),
                              model_patcher=SimpleNamespace(ModelPatcherDynamic=object()))
    namespace = dict(cli, comfy=runtime, comfy_aimdo=SimpleNamespace(control=control),
                     os=SimpleNamespace(name=system), console_log_level="INFO", logging=logging)
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body if (
        isinstance(node, ast.FunctionDef) and node.name in {"dynamic_vram_supported", "_comfyd_aimdo_devices"}
        or isinstance(node, ast.If) and "dynamic_vram_supported()" in ast.unparse(node.test)
    )]
    exec(compile(tree, str(SOURCE), "exec"), namespace)
    if expected_mib is None:
        control.init_devices.assert_not_called()
        assert not runtime.memory_management.aimdo_enabled
    else:
        control.init_devices.assert_called_once_with([(device.index, mib * 1024 ** 2)
                                                      for device, mib in zip(devices, expected_mib)])
        assert runtime.memory_management.aimdo_enabled
    if expected_mib is None or len(set(expected_mib)) == 1:
        memory.get_total_memory.assert_not_called()
