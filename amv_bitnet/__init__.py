# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""amv-bitnet: High-performance 1.58-bit BitNet Inference SDK for Android Termux & ARM64."""

from __future__ import annotations

__version__ = "3.1.0"

from amv_bitnet.config import BitNetConfig, GenerationMetrics
from amv_bitnet.engine import BitNetEngine
from amv_bitnet.hardware import (
    detect_hardware,
    print_hardware_summary,
    resolve_device_backend,
    resolve_device,
    HardwareProfile,
    bind_bitnet_hardware,
    doctor,
)
from amv_bitnet.downloader import download_model, list_models, resolve_model_path, AVAILABLE_MODELS
from amv_bitnet.exceptions import (
    AmevaTermuxError,
    PlatformNotSupportedError,
    BitNetEngineNotFound,
    ClusterConnectionError,
    ClusterConfigurationError,
)
from amv_bitnet import cluster
from amv_bitnet.cluster import (
    parse_cluster_rpc_spec,
    verify_rpc_cluster_nodes,
    verify_rpc_cluster_health,
)

__version__ = "3.1.0"
__author__ = "uno-km"

__all__ = [
    "BitNetConfig",
    "GenerationMetrics",
    "BitNetEngine",
    "detect_hardware",
    "print_hardware_summary",
    "resolve_device_backend",
    "resolve_device",
    "HardwareProfile",
    "bind_bitnet_hardware",
    "doctor",
    "download_model",
    "list_models",
    "resolve_model_path",
    "AVAILABLE_MODELS",
    "AmevaTermuxError",
    "PlatformNotSupportedError",
    "BitNetEngineNotFound",
    "ClusterConnectionError",
    "ClusterConfigurationError",
    "cluster",
    "parse_cluster_rpc_spec",
    "verify_rpc_cluster_nodes",
    "verify_rpc_cluster_health",
]



# Standard Unified Engine Factory
def load(model: str = "bitnet-2b", device: str = "auto", threads: int | None = None, **kwargs) -> BitNetEngine:
    """Standard Unified Engine Factory for amv-bitnet."""
    from amv_bitnet.config import BitNetConfig
    from amv_bitnet.downloader import resolve_model_path
    m_path = ""
    try:
        m_path = str(resolve_model_path(model))
    except Exception:
        pass
    cfg = BitNetConfig(model_path=m_path, device=device, n_threads=threads or 4, **kwargs)
    return BitNetEngine(cfg)
