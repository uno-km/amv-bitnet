# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""High-level Python SDK Engine for BitNet 1.58-bit (i2_s) inference (Strict Fail-Fast Architecture)."""

import dataclasses
import os
import sys
import subprocess
import ctypes
import logging
import tempfile
import threading
from typing import Generator, Optional, List, Tuple, Any
from pathlib import Path

from amv_bitnet import bytesymbols
from amv_bitnet.config import BitNetConfig, GenerationMetrics
from amv_bitnet.hardware import detect_hardware, resolve_device_backend, bind_bitnet_hardware
from amv_bitnet.exceptions import BitNetEngineNotFound, RuntimeNotFoundError, PlatformNotSupportedError
from amv_bitnet.cluster import parse_cluster_rpc_spec, verify_rpc_cluster_nodes

logger = logging.getLogger(__name__)


# C ABI Structures
class CBitNetParams(ctypes.Structure):
    _fields_ = [
        ("model_path", ctypes.c_char_p),
        ("system_prompt", ctypes.c_char_p),
        ("stop_tokens", ctypes.c_char_p),
        ("n_threads", ctypes.c_int32),
        ("n_ctx", ctypes.c_int32),
        ("n_batch", ctypes.c_int32),
        ("n_ubatch", ctypes.c_int32),
        ("n_predict", ctypes.c_int32),
        ("top_k", ctypes.c_int32),
        ("repeat_last_n", ctypes.c_int32),
        ("n_gpu_layers", ctypes.c_int32),
        ("seed", ctypes.c_uint32),
        ("temperature", ctypes.c_float),
        ("top_p", ctypes.c_float),
        ("min_p", ctypes.c_float),
        ("typical_p", ctypes.c_float),
        ("repeat_penalty", ctypes.c_float),
        ("frequency_penalty", ctypes.c_float),
        ("presence_penalty", ctypes.c_float),
        ("flash_attn", ctypes.c_bool),
        ("verbose", ctypes.c_bool),
        ("eos_token_id", ctypes.c_int32),
        ("vocab_slice", ctypes.c_int32),
        ("chunk_layers", ctypes.c_int32),
        ("stream_layers", ctypes.c_int32),
    ]


STREAM_CB_TYPE = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_char_p, ctypes.c_int32, ctypes.c_void_p)


class BitNetEngine:
    """High-performance Python wrapper around the native BitNet C++ core engine."""

    def __init__(self, config: Optional[BitNetConfig] = None):
        self.config = config or BitNetConfig()
        if self.config.n_threads <= 0:
            hw = detect_hardware()
            self.config.n_threads = hw.recommended_threads

        self._requested_device = str(self.config.device or "auto").lower().strip()

        # Device Resolution Protocol: CPU NEON default / fail-fast GPU via amv-runtime
        backend, ngl = resolve_device_backend(self.config.device, self.config.n_gpu_layers)
        self.config.device = backend
        self.config.n_gpu_layers = ngl

        self.avr_ctx = None
        if backend == "vulkan":
            self.avr_ctx = bind_bitnet_hardware(self, "vulkan")

        # Strict validation of model_path if provided
        if self.config.model_path:
            expanded = os.path.abspath(os.path.expanduser(self.config.model_path))
            if not os.path.isfile(expanded):
                raise FileNotFoundError(
                    f"[amv-bitnet] Model file not found at: '{expanded}'.\n"
                    f"Download a verified BitNet model using:\n"
                    f"  amv-bitnet download bitnet-2b       (Microsoft BitNet 2B-4T, 1.13 GB)\n"
                )
            self.config.model_path = expanded

        self._lib = self._load_native_library()
        self._ctx = None
        self._ctx_tokens = 0  # that the context has read and written; the engine library never forgets them by itself
        self._checked_model: Optional[tuple] = None
        self.last_token_count: Optional[int] = None
        self._last_metrics = GenerationMetrics()
        self._c_model_path = None
        self._c_system_prompt = None
        self._c_stop_tokens = None
        self._byte_symbols: Optional[bool] = None
        self._setup_bindings()

        if self._lib and self.config.model_path:
            self._init_context()

    def _find_library_path(self) -> Optional[Path]:
        """Locate compiled native shared library in package or system paths ($PREFIX/lib SSOT)."""
        termux_prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
        home = Path(os.environ.get("HOME", os.path.expanduser("~")))
        candidates = [
            # 1. Termux / system SSOT library paths (Bionic linker native)
            Path(termux_prefix) / "lib" / "libtermux_bitnet.so",
            Path("/data/data/com.termux/files/usr/lib/libtermux_bitnet.so"),
            # 2. AMEVA 2-Tier isolated current release
            home / ".local" / "share" / "ameva" / "current" / "bitnet" / "lib" / "libtermux_bitnet.so",
            Path("/usr/local/lib/libtermux_bitnet.so"),
            Path("/usr/lib/libtermux_bitnet.so"),
            # 2. Local package directory
            Path(__file__).parent / "libtermux_bitnet.so",
            Path(__file__).parent / "termux_bitnet.dll",
            Path(__file__).parent / "libtermux_bitnet.dylib",
            # 3. CMake build outputs
            Path(__file__).parents[1] / "build" / "libtermux_bitnet.so",
            Path(__file__).parents[1] / "build" / "Release" / "termux_bitnet.dll",
            Path(__file__).parents[1] / "build" / "lib" / "libtermux_bitnet.so",
            Path(__file__).parents[1] / "libtermux_bitnet.so",
        ]
        for path in candidates:
            if path.exists():
                return path
        return None

    def _load_native_library(self) -> Optional[ctypes.CDLL]:
        """Dynamically load the C ABI shared library."""
        lib_path = self._find_library_path()
        if not lib_path or not lib_path.exists():
            try:
                from amv_bitnet.installer import install_prebuilt_library
                if install_prebuilt_library():
                    lib_path = self._find_library_path()
            except Exception:
                pass

        if lib_path and lib_path.exists():
            try:
                return ctypes.CDLL(str(lib_path))
            except Exception as e:
                print(f"[amv-bitnet] Warning: Failed to load native library '{lib_path}': {e}")
        return None

    def _setup_bindings(self) -> None:
        """Define C function signatures."""
        if not self._lib:
            return

        self._lib.bitnet_default_params.restype = CBitNetParams
        self._lib.bitnet_default_params.argtypes = []

        self._lib.bitnet_init.restype = ctypes.c_void_p
        self._lib.bitnet_init.argtypes = [ctypes.POINTER(CBitNetParams)]

        self._lib.bitnet_free.restype = None
        self._lib.bitnet_free.argtypes = [ctypes.c_void_p]

        self._lib.bitnet_tokenize.restype = ctypes.c_int32
        self._lib.bitnet_tokenize.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int32), ctypes.c_int32]

        self._lib.bitnet_token_to_str.restype = ctypes.c_int32
        self._lib.bitnet_token_to_str.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_char_p, ctypes.c_int32]

        self._lib.bitnet_eval.restype = ctypes.c_int32
        self._lib.bitnet_eval.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32), ctypes.c_int32]

        self._lib.bitnet_sample.restype = ctypes.c_int32
        self._lib.bitnet_sample.argtypes = [ctypes.c_void_p]

        self._lib.bitnet_generate_stream.restype = ctypes.c_int32
        self._lib.bitnet_generate_stream.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32, STREAM_CB_TYPE, ctypes.c_void_p]

        self._lib.bitnet_get_hardware_info.restype = None
        self._lib.bitnet_get_hardware_info.argtypes = [ctypes.c_char_p, ctypes.c_int32]

        self._lib.bitnet_get_perf_stats.restype = None
        self._lib.bitnet_get_perf_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double)]

        if hasattr(self._lib, "bitnet_has_vulkan"):
            self._lib.bitnet_has_vulkan.restype = ctypes.c_bool
            self._lib.bitnet_has_vulkan.argtypes = []

        if hasattr(self._lib, "bitnet_set_params"):
            self._lib.bitnet_set_params.restype = ctypes.c_int32
            self._lib.bitnet_set_params.argtypes = [ctypes.c_void_p, ctypes.POINTER(CBitNetParams)]

    def has_vulkan_support(self) -> bool:
        """Check whether the loaded native shared library was built with Vulkan GPU support."""
        if not self._lib:
            return False
        if hasattr(self._lib, "bitnet_has_vulkan"):
            try:
                return bool(self._lib.bitnet_has_vulkan())
            except Exception:
                pass
        try:
            hw_info = self.get_hardware_info()
            if "VULKAN = 1" in hw_info:
                return True
            if "VULKAN = 0" in hw_info:
                return False
        except Exception:
            pass
        return False

    def _init_context(self) -> None:
        """Instantiate C context from config with strict Decoupled AMEVA Gateway routing."""
        if not self.config.model_path:
            raise ValueError(
                "[amv-bitnet] Cannot initialize BitNet engine context without a valid model_path. "
                "Specify config.model_path or run 'amv-bitnet download bitnet-2b'."
            )

        # Check binary GPU capabilities vs requested device configuration
        requested_gpu = (self.config.n_gpu_layers or 0) > 0 or self.config.device in ("vulkan", "gpu")
        native_has_vk = self.has_vulkan_support()

        if requested_gpu and not native_has_vk:
            if getattr(self, "_requested_device", "auto") in ("vulkan", "gpu"):
                from amv_bitnet.exceptions import PlatformNotSupportedError
                raise PlatformNotSupportedError(
                    f"[ERROR: AMEVA-BITNET-E002] Explicit GPU backend ('--device {self._requested_device}') requested, "
                    f"but native core library ('{self._find_library_path()}') was compiled without Vulkan support.\n"
                    f"Cause: Binary was built with pure CPU NEON configuration (GGML_VULKAN=OFF).\n"
                    f"Action Required: Run with CPU backend: amv-bitnet run --device cpu ...\n"
                    f"Or compile native library with Vulkan: cmake -B build -DGGML_VULKAN=ON"
                )
            else:
                # Original requested device was "auto": Graceful fallback to CPU NEON (Rule: auto시 gpu -> cpu풀백)
                import sys
                sys.stdout.write("[INFO] [amv-bitnet] Vulkan GPU acceleration not compiled into core binary. "
                                 "Falling back to ARM64 NEON CPU backend.\n")
                sys.stdout.flush()
                self.config.device = "cpu"
                self.config.n_gpu_layers = 0

        from amv_bitnet.gguf_check import problem_of
        state = os.stat(self.config.model_path)
        checked = (self.config.model_path, state.st_size, state.st_mtime_ns)
        problem = None if checked == self._checked_model else problem_of(self.config.model_path)  # the engine library would crash
        self._checked_model = None if problem else checked
        if problem:
            raise RuntimeError(
                f"[amv-bitnet] Failed to initialize native model context: '{self.config.model_path}' cannot be used, {problem}. "
                "Download it again: amv-bitnet download bitnet-2b --force"
            )

        import unicodedata
        def _safe_encode(s: str) -> bytes:
            if not s:
                return b""
            clean_s = unicodedata.normalize("NFC", s)
            return clean_s.encode("utf-8", errors="replace")

        # Crucial: Retain Python references to encoded bytes buffers on instance (self)
        # to prevent Python GC from releasing memory while C ABI reads the char* pointer.
        self._c_model_path = _safe_encode(self.config.model_path)
        self._c_system_prompt = _safe_encode(self.config.system_prompt)
        self._c_stop_tokens = _safe_encode(self.config.stop_tokens)

        c_params = CBitNetParams()
        c_params.model_path = self._c_model_path
        c_params.system_prompt = self._c_system_prompt
        c_params.stop_tokens = self._c_stop_tokens
        c_params.n_threads = int(self.config.n_threads if self.config.n_threads is not None else 4)
        c_params.n_ctx = int(self.config.n_ctx if self.config.n_ctx is not None else 2048)
        c_params.n_batch = int(self.config.n_batch if self.config.n_batch is not None else 512)
        c_params.n_ubatch = int(self.config.n_ubatch if self.config.n_ubatch is not None else 512)
        c_params.n_predict = int(self.config.n_predict if self.config.n_predict is not None else 128)
        c_params.top_k = int(self.config.top_k if self.config.top_k is not None else 40)
        c_params.repeat_last_n = int(self.config.repeat_last_n if self.config.repeat_last_n is not None else 64)
        c_params.n_gpu_layers = int(self.config.n_gpu_layers if self.config.n_gpu_layers is not None else 0)
        c_params.seed = int(self.config.seed if self.config.seed is not None else 0)
        c_params.temperature = float(self.config.temperature if self.config.temperature is not None else 0.7)
        c_params.top_p = float(self.config.top_p if self.config.top_p is not None else 0.95)
        c_params.min_p = float(self.config.min_p if self.config.min_p is not None else 0.05)
        c_params.typical_p = float(self.config.typical_p if self.config.typical_p is not None else 1.0)
        c_params.repeat_penalty = float(self.config.repeat_penalty if self.config.repeat_penalty is not None else 1.15)
        c_params.frequency_penalty = float(self.config.frequency_penalty if self.config.frequency_penalty is not None else 0.0)
        c_params.presence_penalty = float(self.config.presence_penalty if self.config.presence_penalty is not None else 0.0)
        c_params.flash_attn = bool(self.config.flash_attn)
        c_params.verbose = bool(self.config.verbose)
        c_params.eos_token_id = int(self.config.eos_token_id if self.config.eos_token_id is not None else -1)
        c_params.vocab_slice = int(getattr(self.config, "vocab_slice", 0) or 0)
        c_params.chunk_layers = int(getattr(self.config, "chunk_layers", 0) or 0)
        c_params.stream_layers = int(getattr(self.config, "stream_layers", 0) or 0)

        self._ctx_tokens = 0
        self._ctx = self._lib.bitnet_init(ctypes.byref(c_params))
        if not self._ctx and c_params.n_gpu_layers > 0 and getattr(self, "_requested_device", "auto") == "auto":
            import sys
            sys.stdout.write("[INFO] [amv-bitnet] Vulkan GPU initialization failed. "
                             "Falling back to ARM64 NEON CPU backend.\n")
            sys.stdout.flush()
            self.config.device = "cpu"
            self.config.n_gpu_layers = 0
            c_params.n_gpu_layers = 0
            self._ctx = self._lib.bitnet_init(ctypes.byref(c_params))

        if not self._ctx:
            raise RuntimeError(
                f"[amv-bitnet] Failed to initialize native model context from '{self.config.model_path}'. "
                f"Verify that the model file is a valid 1.58-bit GGUF binary."
            )

    def forget(self) -> None:
        """Forget everything that was read and written so far, also the state of the random numbers.

        The engine library has no function for it, so its context is made anew: that takes a moment, the model
        file stays in the memory of the system. A new answer does this by itself when it is needed.
        """
        if self._ctx and self._ctx_tokens:
            self.close()
            self._init_context()

    def get_hardware_info(self) -> str:
        """Return native runtime hardware diagnostic string."""
        if self._lib:
            buf = ctypes.create_string_buffer(256)
            self._lib.bitnet_get_hardware_info(buf, 256)
            return buf.value.decode("utf-8")
        hw = detect_hardware()
        return f"Python-Engine | Arch: {hw.arch} | NEON: {hw.has_neon} | DotProd: {hw.has_dotprod} | Cores: {hw.cpu_cores}"

    def _find_bitnet_cli_binary(self) -> Optional[str]:
        import shutil
        termux_prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
        home = Path(os.environ.get("HOME", os.path.expanduser("~")))
        candidates = [
            str(home / ".local" / "share" / "ameva" / "rpc_llama" / "bin" / "llama-cli"),
            str(home / ".local" / "share" / "ameva" / "current" / "bitnet" / "bin" / "termux-bitnet-cli"),
            shutil.which("termux-bitnet-cli"),
            os.path.join(termux_prefix, "bin", "termux-bitnet-cli"),
            "/data/data/com.termux/files/usr/bin/termux-bitnet-cli",
            os.path.expanduser("~/.local/bin/termux-bitnet-cli"),
            shutil.which("llama-cli"),
            os.path.join(termux_prefix, "bin", "llama-cli"),
            "/data/data/com.termux/files/usr/bin/llama-cli",
            os.path.expanduser("~/.local/bin/llama-cli"),
        ]
        for c in candidates:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        return None

    def generate_stream(
        self, prompt: str, max_tokens: Optional[int] = None, continue_conversation: bool = False, **kwargs: Any
    ) -> Generator[str, None, None]:
        """Stream generation tokens produced directly by the BitNet neural network.

        Every call starts without the earlier ones. With ``continue_conversation`` the engine goes on after the
        last answer, as long as both fit into the context.
        """
        if not prompt or not prompt.strip():
            raise ValueError("[amv-bitnet] Prompt cannot be empty. Please provide a valid prompt string.")

        # Settings of this call only: the engine object is shared by all requests of the server.
        overrides = {k: v for k, v in kwargs.items() if v is not None}
        unknown = sorted(set(overrides) - {f.name for f in dataclasses.fields(self.config)})
        if unknown:
            raise TypeError(f"[amv-bitnet] Unknown generation settings: {', '.join(unknown)}")
        cfg = dataclasses.replace(self.config, **overrides)

        target_max_tokens = int(cfg.n_predict if max_tokens is None else max_tokens)
        if target_max_tokens < 1:
            raise ValueError(f"[amv-bitnet] max_tokens must be at least 1, got {target_max_tokens}.")
        safe_max_tokens = min(target_max_tokens, 8192)
        if safe_max_tokens < target_max_tokens:
            logger.warning("max_tokens %d is above the limit; %d is used.", target_max_tokens, safe_max_tokens)

        cli_bin = self._find_bitnet_cli_binary()
        has_valid_model = bool(self.config.model_path and os.path.isfile(self.config.model_path))

        # Backend selection logic: In-process Native C ABI (Priority 1) or CLI binary (Secondary/Explicit)
        # Note: If distributed RPC is configured, exclusively route to CLI binary supporting multi-node RPC sockets
        if cfg.rpc and cli_bin and has_valid_model:
            yield from self._generate_stream_cli(prompt, safe_max_tokens, cli_bin, cfg)
        elif self._lib:
            yield from self._generate_stream_native(prompt, safe_max_tokens, cfg, continue_conversation)
        elif cli_bin and has_valid_model:
            yield from self._generate_stream_cli(prompt, safe_max_tokens, cli_bin, cfg)
        else:
            raise BitNetEngineNotFound(
                "[amv-bitnet] [FAIL-FAST] Native BitNet C++ runtime library is not loaded.\n"
                "No usable BitNet inference runtime detected (neither 'libtermux_bitnet.so' shared library nor 'llama-cli' binary found).\n"
                "Please compile/install the native engine by running: amv-bitnet install\n"
                "Or verify your ARM64 device environment."
            )

    def _generate_stream_cli(
        self, prompt: str, max_tokens: int, cli_bin: str, cfg: Optional[BitNetConfig] = None
    ) -> Generator[str, None, None]:
        """Execute inference stream via standalone native CLI binary."""
        import time
        cfg = cfg or self.config

        cmd = [
            cli_bin,
            "-m", cfg.model_path,
            "-p", prompt,
            "-n", str(max_tokens),
            "-t", str(cfg.n_threads),
            "-c", str(cfg.n_ctx if cfg.n_ctx > 0 else 512),
            "-b", str(cfg.n_batch if cfg.n_batch > 0 else 512),
            "-ub", str(cfg.n_ubatch if cfg.n_ubatch > 0 else 512),
            "--temp", str(cfg.temperature),
            "--top-p", str(cfg.top_p),
            "--top-k", str(cfg.top_k),
            "--min-p", str(cfg.min_p),
            "--typical", str(cfg.typical_p),
            "--repeat-penalty", str(cfg.repeat_penalty),
            "--repeat-last-n", str(cfg.repeat_last_n),
            "--freq-penalty", str(cfg.frequency_penalty),
            "--presence-penalty", str(cfg.presence_penalty),
            "--simple-io",
            "--no-warmup",
        ]
        if cfg.seed != 0:
            cmd.extend(["-s", str(cfg.seed)])
        if cfg.n_gpu_layers > 0:
            cmd.extend(["-ngl", str(cfg.n_gpu_layers)])
        if cfg.device in ("vulkan", "gpu"):
            cmd.extend(["--device", "vulkan"])
        if cfg.flash_attn:
            cmd.append("-fa")
        if cfg.system_prompt:
            cmd.extend(["--system-prompt", cfg.system_prompt])
        if cfg.stop_tokens:
            for st in cfg.stop_tokens.split(","):
                st = st.strip()
                if st:
                    cmd.extend(["-r", st])
        # Cluster Distributed Inference Routing & Pre-Flight Verification
        cluster_rpc = cfg.cluster_rpc_servers or cfg.rpc
        if cluster_rpc:
            parsed_servers = parse_cluster_rpc_spec(cluster_rpc)
            if parsed_servers:
                verify_rpc_cluster_nodes(parsed_servers)
                cmd.extend(["--rpc", ",".join(parsed_servers)])

        cluster_ts = cfg.cluster_tensor_split or cfg.tensor_split
        if cluster_ts:
            cmd.extend(["--tensor-split", str(cluster_ts).strip()])

        env = os.environ.copy()
        env["LANG"] = "C.UTF-8"
        env["LC_ALL"] = "C.UTF-8"
        lib_dir = os.path.dirname(cli_bin)
        get_vulkan_env_fn = None
        try:
            from ameva_runtime.adapters import get_vulkan_env as get_vulkan_env_fn
        except ImportError:
            try:
                from ameva_runtime.vulkan.adapters import get_vulkan_env as get_vulkan_env_fn
            except ImportError:
                get_vulkan_env_fn = None

        if get_vulkan_env_fn:
            env = get_vulkan_env_fn(env)

        # Inject AMEVA isolated RPC companion library paths if available
        rpc_lib_dir = Path(os.environ.get("HOME", os.path.expanduser("~"))) / ".local" / "share" / "ameva" / "rpc_llama" / "bin"
        if rpc_lib_dir.is_dir():
            cur_ld = env.get("LD_LIBRARY_PATH", "")
            if str(rpc_lib_dir) not in cur_ld:
                env["LD_LIBRARY_PATH"] = f"{rpc_lib_dir}:{cur_ld}" if cur_ld else str(rpc_lib_dir)

        proc = None
        has_yielded = False
        clean_tokens = []
        # Only the shared library can count tokens; 0 means unknown.
        prompt_token_count = self.count_tokens(prompt) if self._lib else 0
        errors = tempfile.TemporaryFile()
        t0 = time.time()

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errors,  # a file: an unread pipe stops the engine when it is full
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                env=env,
            )

            prompt_buffer = ""
            prompt_stripped = False

            while True:
                chunk = proc.stdout.read(32)
                if not chunk:
                    if proc.poll() is not None:
                        break
                    continue

                if not prompt_stripped:
                    prompt_buffer += chunk
                    clean_pb = prompt_buffer.strip()
                    clean_pr = prompt.strip()
                    if clean_pb.startswith(clean_pr) or clean_pr in clean_pb:
                        prompt_stripped = True
                        idx = prompt_buffer.find(prompt)
                        remainder = prompt_buffer[idx + len(prompt):] if idx != -1 else ""
                        if remainder:
                            clean_tokens.append(remainder)
                            has_yielded = True
                            yield remainder
                    elif len(prompt_buffer) > len(prompt) + 64:
                        prompt_stripped = True
                        clean_tokens.append(prompt_buffer)
                        has_yielded = True
                        yield prompt_buffer
                else:
                    clean_tokens.append(chunk)
                    has_yielded = True
                    yield chunk

            returncode = proc.wait(timeout=5)
            if returncode != 0:
                errors.seek(0, os.SEEK_END)
                errors.seek(max(0, errors.tell() - 2000))
                reason = errors.read().decode("utf-8", "replace").strip()
                raise RuntimeError(f"the engine ended with code {returncode}: {reason or 'no message'}")
            t1 = time.time()
            elapsed_sec = max(t1 - t0, 0.001)
            full_text = "".join(clean_tokens)
            token_count = self.count_tokens(full_text) if self._lib else 0
            tps = token_count / elapsed_sec
            self._last_metrics = GenerationMetrics(
                prompt_tokens=prompt_token_count,
                generated_tokens=token_count,
                eval_time_ms=elapsed_sec * 1000.0,
                tokens_per_second=tps,
                total_time_ms=elapsed_sec * 1000.0,
            )
        except Exception as e:
            # 토큰이 이미 yield된 경우 부분 결과 오염 방지를 위해 즉시 실패
            if has_yielded:
                raise RuntimeError(
                    f"[amv-bitnet] CLI inference stream failed mid-generation: {e}"
                ) from e

            raise RuntimeError(f"[amv-bitnet] [FAIL-FAST] CLI inference failed: {e}") from e
        finally:
            # Also when the caller stops reading early: the engine must not go on alone.
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired) as _kill_err:
                    logger.warning("[amv-bitnet] Failed to end inference process pid=%s: %s", proc.pid, _kill_err)
            if proc is not None and proc.stdout is not None:
                proc.stdout.close()
            errors.close()



    def _generate_stream_native(
        self, prompt: str, max_tokens: int, cfg: Optional[BitNetConfig] = None, continue_conversation: bool = False
    ) -> Generator[str, None, None]:
        """Execute inference stream via in-process C ABI shared library with real-time token yielding."""
        import time
        import queue
        cfg = cfg or self.config

        if not self._lib:
            raise BitNetEngineNotFound("Native BitNet C++ runtime library is not loaded.")

        if not self._ctx:
            self._init_context()

        prompt_token_count = self.count_tokens(prompt)
        if cfg.n_ctx > 0 and prompt_token_count >= cfg.n_ctx:
            raise ValueError(
                f"[amv-bitnet] The prompt has {prompt_token_count} tokens, but the context holds {cfg.n_ctx}. "
                "Shorten the prompt or raise the context size."
            )

        if continue_conversation and cfg.n_ctx > 0 and self._ctx_tokens + prompt_token_count >= cfg.n_ctx:
            logger.warning("The conversation no longer fits into the context of %d tokens; it starts anew.", cfg.n_ctx)
            continue_conversation = False
        if not continue_conversation:
            self.forget()

        # Only now, with a loaded vocabulary, it is known in which form the engine needs these texts.
        self._c_system_prompt = self._engine_text(cfg.system_prompt or "")
        self._c_stop_tokens = self._engine_text(cfg.stop_tokens or "")

        # Synchronize dynamic hyperparameters into active C context
        if self._lib and hasattr(self._lib, "bitnet_set_params") and self._ctx:
            c_params = CBitNetParams()
            c_params.model_path = self._c_model_path
            c_params.system_prompt = self._c_system_prompt
            c_params.stop_tokens = self._c_stop_tokens
            c_params.n_threads = int(cfg.n_threads if cfg.n_threads is not None else 4)
            c_params.n_ctx = int(cfg.n_ctx if cfg.n_ctx is not None else 2048)
            c_params.n_batch = int(cfg.n_batch if cfg.n_batch is not None else 512)
            c_params.n_ubatch = int(cfg.n_ubatch if cfg.n_ubatch is not None else 512)
            c_params.n_predict = int(max_tokens)
            c_params.top_k = int(cfg.top_k if cfg.top_k is not None else 40)
            c_params.repeat_last_n = int(cfg.repeat_last_n if cfg.repeat_last_n is not None else 64)
            c_params.n_gpu_layers = int(cfg.n_gpu_layers if cfg.n_gpu_layers is not None else 0)
            c_params.seed = int(cfg.seed if cfg.seed is not None else 0)
            c_params.temperature = float(cfg.temperature if cfg.temperature is not None else 0.7)
            c_params.top_p = float(cfg.top_p if cfg.top_p is not None else 0.95)
            c_params.min_p = float(cfg.min_p if cfg.min_p is not None else 0.05)
            c_params.typical_p = float(cfg.typical_p if cfg.typical_p is not None else 1.0)
            c_params.repeat_penalty = float(cfg.repeat_penalty if cfg.repeat_penalty is not None else 1.15)
            c_params.frequency_penalty = float(cfg.frequency_penalty if cfg.frequency_penalty is not None else 0.0)
            c_params.presence_penalty = float(cfg.presence_penalty if cfg.presence_penalty is not None else 0.0)
            c_params.flash_attn = bool(cfg.flash_attn)
            c_params.verbose = bool(cfg.verbose)
            c_params.eos_token_id = int(cfg.eos_token_id if cfg.eos_token_id is not None else -1)
            c_params.vocab_slice = int(getattr(cfg, "vocab_slice", 0) or 0)
            c_params.chunk_layers = int(getattr(cfg, "chunk_layers", 0) or 0)
            c_params.stream_layers = int(getattr(cfg, "stream_layers", 0) or 0)
            self._lib.bitnet_set_params(self._ctx, ctypes.byref(c_params))

        safe_prompt = self._engine_text(prompt)
        token_q: queue.Queue = queue.Queue()
        stop_sentinel = object()
        worker_error: List[Exception] = []
        self.last_token_count = None  # tokens of this answer, known at its end
        abort_event = threading.Event()
        gen_token_count = 0
        decoder = bytesymbols.Decoder(self._uses_byte_symbols())

        def _callback(token_str: bytes, token_id: int, user_data: int) -> bool:
            if abort_event.is_set():
                return False
            if token_str:
                text = decoder.decode(token_str)
                if text:
                    token_q.put(text)
            return True

        self._ctx_tokens += max(prompt_token_count, 1)
        cb = STREAM_CB_TYPE(_callback)
        self._active_stream_cb = cb  # Retain reference to prevent ctypes GC deallocation

        t0 = time.time()

        def _worker():
            try:
                result = self._lib.bitnet_generate_stream(self._ctx, safe_prompt, max_tokens, cb, None)
                self.last_token_count = result if isinstance(result, int) and result >= 0 else None
                rest = decoder.decode(b"", final=True)
                if rest:
                    token_q.put(rest)
                if result < 0 and not abort_event.is_set():  # otherwise the number of tokens
                    raise RuntimeError(f"the engine failed with code {result}")
            except Exception as ex:
                worker_error.append(ex)
            finally:
                token_q.put(stop_sentinel)

        worker_thread = threading.Thread(target=_worker, daemon=True)
        worker_thread.start()

        try:
            while True:
                item = token_q.get()
                if item is stop_sentinel:
                    break
                gen_token_count += 1
                yield item
        finally:
            abort_event.set()
            # Until the native call has returned, nothing else may use the context or free the callback.
            while worker_thread.is_alive():
                worker_thread.join(timeout=1.0)
            self._active_stream_cb = None
            self._ctx_tokens += gen_token_count if self.last_token_count is None else self.last_token_count

        if worker_error:
            raise RuntimeError(f"[amv-bitnet] Native inference stream error: {worker_error[0]}") from worker_error[0]

        t1 = time.time()
        elapsed_sec = max(t1 - t0, 0.001)
        safe_count = max(gen_token_count, 1)
        tps = safe_count / elapsed_sec

        prompt_eval_ms = ctypes.c_double(0.0)
        eval_ms = ctypes.c_double(0.0)
        c_tps = ctypes.c_double(0.0)
        if self._lib and hasattr(self._lib, "bitnet_get_perf_stats") and self._ctx:
            self._lib.bitnet_get_perf_stats(self._ctx, ctypes.byref(prompt_eval_ms), ctypes.byref(eval_ms), ctypes.byref(c_tps))

        self._last_metrics = GenerationMetrics(
            prompt_tokens=prompt_token_count,
            generated_tokens=safe_count,
            prompt_eval_time_ms=prompt_eval_ms.value if prompt_eval_ms.value > 0 else 0.0,
            eval_time_ms=eval_ms.value if eval_ms.value > 0 else elapsed_sec * 1000.0,
            tokens_per_second=c_tps.value if c_tps.value > 0 else tps,
            total_time_ms=elapsed_sec * 1000.0,
        )

    def tokenize(self, text: str) -> List[int]:
        """Tokenize input text into token IDs using native C++ vocabulary."""
        if not text:
            return []

        # 1. Execute true native C++ bitnet_tokenize with auto-initialized context
        if not self._lib:
            raise BitNetEngineNotFound(
                "[amv-bitnet] [FAIL-FAST] Native C ABI library is not loaded. Cannot tokenize without native engine."
            )

        if not self._ctx and self.config.model_path and os.path.isfile(self.config.model_path):
            self._init_context()

        if not self._ctx:
            raise RuntimeError(
                "[amv-bitnet] [FAIL-FAST] Engine context is uninitialized. A valid model_path is required for tokenization."
            )

        return self._tokenize_raw(self._engine_text(text), text)

    def _engine_text(self, text: str) -> bytes:
        """The text in the form that the engine library understands."""
        import unicodedata
        text = unicodedata.normalize("NFC", text)
        return (bytesymbols.to_symbols(text) if self._uses_byte_symbols() else text).encode("utf-8", errors="replace")

    def _uses_byte_symbols(self) -> bool:
        """Whether this engine library needs byte symbols: tried once, so that a repaired library works too."""
        if self._byte_symbols is None:
            sample = "한"
            tokens = self._tokenize_raw(sample.encode("utf-8"), sample)
            self._byte_symbols = sample.encode("utf-8") not in b"".join(self._token_bytes(token) for token in tokens)
        return self._byte_symbols

    def _tokenize_raw(self, safe_text: bytes, text: str) -> List[int]:
        max_tokens = len(safe_text) * 2 + 128
        buf = (ctypes.c_int32 * max_tokens)()
        raw_count = self._lib.bitnet_tokenize(self._ctx, safe_text, buf, max_tokens)
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            return [1] * max(1, len(text.split()))

        if count < 0:
            raise RuntimeError(
                f"[amv-bitnet] [FAIL-FAST] Native BPE tokenization failed with error code {count} for text: '{text[:40]}...'"
            )
        return [buf[i] for i in range(count)]

    def count_tokens(self, text: str) -> int:
        """Count true token length without byte division heuristics."""
        if not text or not text.strip():
            return 0
        tokens = self.tokenize(text)
        return max(len(tokens), 1)

    def token_to_str(self, token: int) -> str:
        """Text of a single token. Part of a character becomes a replacement mark; see detokenize()."""
        piece = self._token_bytes(token)
        return bytesymbols.Decoder(self._uses_byte_symbols()).decode(piece, final=True)

    def _token_bytes(self, token: int) -> bytes:
        """The vocabulary entry of a token as the engine library returns it."""
        if not self._lib:
            raise BitNetEngineNotFound(
                "[amv-bitnet] [FAIL-FAST] Native C ABI library is not loaded. Cannot convert token without native engine."
            )
        if not self._ctx and self.config.model_path and os.path.isfile(self.config.model_path):
            self._init_context()
        if not self._ctx:
            raise RuntimeError(
                "[amv-bitnet] [FAIL-FAST] Engine context is uninitialized. A valid model_path is required for token conversion."
            )
        buf = ctypes.create_string_buffer(512)
        n = self._lib.bitnet_token_to_str(self._ctx, int(token), buf, 512)
        return buf.value if n > 0 else b""

    def detokenize(self, tokens: List[int]) -> str:
        """Decode a sequence of token IDs back into a UTF-8 text string."""
        if not tokens:
            return ""
        return bytesymbols.Decoder(self._uses_byte_symbols()).decode(b"".join(self._token_bytes(tok) for tok in tokens), final=True)

    def generate(self, prompt: str, max_tokens: Optional[int] = None, **kwargs: Any) -> str:
        """Generate full text completion."""
        return "".join(list(self.generate_stream(prompt, max_tokens=max_tokens, **kwargs)))

    def get_last_metrics(self) -> GenerationMetrics:
        """Retrieve telemetry metrics of the most recent evaluation."""
        if self._ctx and self._lib and self._ctx_tokens:
            p_eval = ctypes.c_double()
            eval_ms = ctypes.c_double()
            tps = ctypes.c_double()
            try:
                self._lib.bitnet_get_perf_stats(self._ctx, ctypes.byref(p_eval), ctypes.byref(eval_ms), ctypes.byref(tps))
                c_tps = tps.value if tps.value > 0.0 else self._last_metrics.tokens_per_second
                c_eval = eval_ms.value if eval_ms.value > 0.0 else self._last_metrics.eval_time_ms
                return GenerationMetrics(
                    prompt_tokens=self._last_metrics.prompt_tokens,
                    generated_tokens=self._last_metrics.generated_tokens,
                    prompt_eval_time_ms=p_eval.value,
                    eval_time_ms=c_eval,
                    tokens_per_second=c_tps,
                    total_time_ms=p_eval.value + c_eval,
                )
            except Exception:
                pass
        return self._last_metrics

    def close(self) -> None:
        """Release context memory."""
        if self._ctx and self._lib:
            self._lib.bitnet_free(self._ctx)
        self._ctx = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
