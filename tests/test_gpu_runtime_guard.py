# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""
GPU requests must stop with the shared AMU_ERR_RUNTIME_REQUIRED explanation when
amv-runtime (AMUDA) is missing or too old. The CPU is never a silent fallback.
The runtime is simulated; no GPU and no real amv-runtime are needed.
"""
import sys
from unittest.mock import patch

import pytest

import amv_bitnet.cli as cli_main_module
from amv_bitnet import hardware
from amv_bitnet.exceptions import PlatformNotSupportedError, RuntimeRequiredError


def _runtime(version):
    return patch("ameva_device.runtime_guard.installed_runtime_version", return_value=version)


@pytest.mark.parametrize("device", ["gpu", "vulkan"])
def test_explicit_gpu_without_runtime_stops(device):
    with _runtime(None):
        with pytest.raises(RuntimeRequiredError) as info:
            hardware.resolve_device_backend(device)
    text = str(info.value)
    assert isinstance(info.value, PlatformNotSupportedError)
    assert "[AMU_ERR_RUNTIME_REQUIRED] amv-bitnet:" in text
    assert "not installed" in text
    assert "no CPU fallback was used" in text
    assert "AMUDA" in text
    assert 'pip install "amv-runtime>=2.0.0"' in text
    assert "npm install -g amv-runtime" in text
    assert "https://github.com/uno-km/amv-runtime-releases" in text
    assert "--device cpu" in text


def test_old_runtime_is_rejected():
    with _runtime("1.9.0"):
        with pytest.raises(RuntimeRequiredError) as info:
            hardware.resolve_device_backend("gpu")
    assert "1.9.0 is installed, but >= 2.0.0 is required" in str(info.value)


def test_cpu_never_touches_the_guard():
    with patch.object(hardware, "_require_gpu_runtime", side_effect=AssertionError("guard called")):
        result = hardware.resolve_device_backend("cpu")
    assert result[0] == "cpu"


def test_missing_sdk_is_an_explicit_error_not_a_fallback():
    with patch.dict(sys.modules, {"ameva_device": None}):
        with pytest.raises(RuntimeRequiredError) as info:
            hardware.resolve_device_backend("gpu")
    assert "amv-device-sdk" in str(info.value)
    assert 'pip install "amv-bitnet[gpu]"' in str(info.value)
    assert "no CPU fallback was used" in str(info.value)


def test_cli_exits_69_with_explanation_on_stderr(capsys):
    err = RuntimeRequiredError("[AMU_ERR_RUNTIME_REQUIRED] amv-bitnet: test")
    with patch.object(cli_main_module, "_main_impl", side_effect=err):
        code = cli_main_module.main()
    captured = capsys.readouterr()
    assert code == 69
    assert captured.out == ""
    assert "AMU_ERR_RUNTIME_REQUIRED" in captured.err


def test_cli_passes_normal_results_through():
    with patch.object(cli_main_module, "_main_impl", return_value=0):
        assert cli_main_module.main() == 0


def test_gpu_extra_brings_the_check_library():
    """The module that every GPU request imports has to come with the extra."""
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    for part in text.split("amv-runtime>=")[1:]:
        assert "amv-device-sdk>=" in part.split("]")[0]
