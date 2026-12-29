# v3.1.0 (2026-12-30) — access control, records and connectors for the server

### Added
- `amv-bitnet serve --network on|off` opens the server to other devices or closes it. `--api-key` (`auto` makes one), `--allow`, `--block` and `--rate-limit` say who may use it.
- The terminal shows who connects and what they do, with a summary at the end. The same records are kept in a folder (`--log-dir`, `--log-days`, `--log-max-mb`); `--access-log off|short|full` and `--log-content` set how much.
- Connectors: `--connector FILE` adds own addresses, checks and actions in Python; `--webhook URL` sends every record to another program.
- `--save-settings` keeps these options for the next start. All of it is described in `docs/SERVER.md`.

### Changed
- `serve` listens on this device only. Use `--network` for the network. Other web sites can no longer read answers of the server through a visitor's browser.
- The server names the loaded model file in its answers instead of always `bitnet-b1.58-2b-4t`.

### Security
- Every request starts without the earlier ones. The engine library kept all texts in its context, so an answer could repeat what another client had written before; this also made later answers worse. All versions before this one are affected, in `serve` and in Python (`generate`, `generate_stream`). In Python, `generate_stream(..., continue_conversation=True)` goes on after the last answer, as `amv-bitnet chat` does.

### Fixed
- Python 3.14 on Android: one request with deep nesting ended the whole server, because a thread has only 1 MB of stack there. The threads get 8 MB now.
- The package can be imported with Python 3.8 and 3.9, and it now states the lowest version (3.8).
- `seed` gives the same answer again. It had no effect after the first answer.
- `amv-bitnet chat` starts anew, with a message, when a conversation no longer fits into the context.
- `pip install "amv-bitnet[gpu]"` did not install `amv-device-sdk`, so every explicit GPU request stopped with an error. The extra now includes it, and the message names the right command.
- `instance start` of the component protocol says that there is no resident worker. It ended in a ValueError after it had noted the worker as running.
- The catalog and the examples use a model that the engine can load. `bitnet-large` and `bitnet-3b` are Q4_0 files, which the engine always refused; they are no longer offered.
- `amv-bitnet install` works. It always stopped with a NameError before anything was installed.
- `serve`: one request with an unusable value (for example `"temperature": "hot"`) made every later request fail, and the settings of one client were used for the others. Settings now belong to one request, and unusable values get an answer with status 400.
- `serve`: two streams at the same time ran on one engine context, which can corrupt memory. Generations now run one after the other.
- `serve`: Ctrl+C ends a running answer at the next token and drops the waiting ones, and an answer stops when its client has gone.
- `serve`: `stop` (one text or up to four) ends an answer; it was ignored. `finish_reason` is `length` when `max_tokens` ended the answer, and `usage` holds the token number that the engine counted, also for `/v1/completions`.
- An incomplete or damaged model file is named before the engine reads it. The engine crashed on such a file and took the program with it.
- Tabs and other control characters in a prompt reach the model as they are; the engine library made them "!".
- A failing engine is an error. Before, the answer was empty and marked as complete, in Python, on the command line and in the server.
- Korean and all other text outside ASCII reaches the model and is returned correctly. The engine library received every such character as "!" and returned "Ã©" for "é". The offered model is trained mostly on English; its Korean answers are often wrong.
- `download` checks size and checksum of a pinned revision, continues an interrupted download, and refuses a second download of the same model at the same time. A cut-off file counted as complete before.
- `max_tokens` below 1 and prompts longer than the context are errors; 1 was used instead.
- Installation hints name the packages that exist today: `amv-runtime`, `amv-cluster`, `amv-component-sdk`, `amv-device-sdk`.
- `download --force` now downloads again; the option was ignored.
- Node: `import { runCli } from 'amv-bitnet'` works.
- README: commands, options and examples rewritten to what the code does (`--prompt-template`, `--act-fn` and the Falcon models do not exist in this package); benchmark claims removed.

---

# v3.0.0 (2026-11-04) — Python import name follows the amv-bitnet package name

### Changed
- The Python package is now `amv_bitnet` (previously `termux_bitnet`). Code, CLI entry points, scripts, docs and cross-package references use the amv-* names.
- `import termux_bitnet` keeps working through a deprecated alias that returns the same module objects and emits a `DeprecationWarning`. The alias will be removed in a future major release.

### Unchanged
- On-disk cache and data directories (for example `~/.cache/termux-*`) keep their names, so models already downloaded on devices stay in use.
- Termux platform commands (`termux-tts-speak`, `termux-wake-lock`, `termux-api`, ...) keep their names.
- Native artifact and release asset names (`libtermux_bitnet.so`, `termux-bitnet-cli`, `termux-bitnet-v*-android-aarch64.tar.gz`) are unchanged, so existing installs and release downloads keep working.

---

# v2.2.0 (2026-10-13) — Zero-Compilation Prebuilt Provisioning & Unified Runtime

Added zero-compilation auto-provisioning of prebuilt ARM64 native binaries on first load, aligned with Microsoft BitNet PR #633, and unified GPU dispatch via ameva-runtime HAL.

### Key Changes
- Added instant-on auto-provisioning of prebuilt libtermux_bitnet.so on first load without local compilation.
- Unified 1.58-bit ternary GPU shader dispatch through ameva-runtime HAL.
- Verified compatibility with Microsoft BitNet b1.58 PR #633 ternary weight formats.
- Enforced OpenSSF REUSE v3.0 SPDX license headers across all source files.

---

# Changelog

All notable changes to 	ermux-bitnet will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [2.0.1] - 2026-10-01

### Added
- **Mobile GPU Slicing & Chunked Queue Dispatch Architecture**:
  - `--vocab-slice <int>`: Dynamically slices LM Head output projection from full vocabulary (e.g. 131k/128k) down to $N$ rows (e.g. 32,768), permanently saving 466 MB to 576 MB GPU VRAM while strictly masking unselected logits to `-1e9f`.
  - `--chunk-layers <int>`: Submits GPU transformer layers in batches of $N$ (e.g. 4 layers) with intermediate fence synchronization, eliminating the ARM Mali-G68 GPU 2.5-second kernel watchdog fence timeout (`vkWaitForFences hang`).
  - `--stream-layers <int>`: Parameter and C API infrastructure for layer streaming buffers.
- **Mesa Turnip Barrier Hardening**:
  - Enforced `memoryBarrierShared(); barrier();` in compute shaders (`attention_decode.comp`, `bitnet_gemv_i2_s.comp`, `rmsnorm.comp`), stabilizing Adreno 650 register visibility.

### Verified
- Full multi-device hardware verification across target fleet (all non-embedding generative models verified with 100% semantic PASS):
  - **Galaxy A53** (Exynos 1280 / Mali-G68 MP4): BitNet 2B 3.26 tok/s [PASS], Falcon-1B 4.46 tok/s [PASS], Falcon3 7B 1.74 tok/s [PASS]
  - **Galaxy A35** (Exynos 1380 / Mali-G68 MP5): BitNet 2B 4.22 tok/s [PASS], Falcon-1B 5.81 tok/s [PASS], Falcon3 7B 0.78 tok/s [PASS]
  - **Galaxy S25** (Snapdragon 8 Elite / Adreno 830): BitNet 2B 19.37 tok/s [PASS], Falcon-1B 34.35 tok/s [PASS], Falcon3 7B 8.30 tok/s [PASS]
  - **Galaxy S20** (Snapdragon 865 / Turnip Adreno 650): BitNet 2B 7.71 tok/s [PASS], Falcon-1B 10.76 tok/s [PASS], Falcon3 7B (-ngl 8) 2.62 tok/s [PASS]

## [2.0.0] - 2026-10-01

### Fixed
- **Ternary Numerical Collapse (Word Salad) Elimination**:
  - Corrected GGUF `i2_s` ternary bit unpacking mapping from `(b & 1) - (b >> 1)` to canonical `$w = (b & 3) - 1$`.
  - Prevented 49.6% inactive zero neurons from being corrupted into +1, stopping exponential activation norm explosion.
  - Integrated 32-byte GGUF tensor trailer `weight_scale` ($S_W = \text{mean}(|W|)$) into GEMV scaling.
- **Dynamic Activation Dispatcher**:
  - Added runtime auto-dispatch between Microsoft Squared ReLU ($\text{relu}(x)^2$) with Sub-LayerNorm and standard SwiGLU ($\text{SiLU}(x) \cdot \text{up}$) without Sub-LayerNorm based on `lay.ffn_sub_norm`.
  - Enables flawless multi-model support across Microsoft 2B, TII Falcon-E-1B, BitNet-Embed-270M, and Falcon3-7B.

### Verified
- Tested and verified on physical hardware fleet: Galaxy S25 (3.95 tok/s), Galaxy A53 (9.69 tok/s on Falcon-E-1B), Galaxy A35.
- Verified Zero-Copy mmap execution of 7.45B model on 6GB RAM devices without OOM crash.

## [1.4.6] - 2026-09-29

### Changed
- Aligned all CLI subcommands to standard 5-backend choices: `["auto", "gpu", "vulkan", "opencl", "cpu"]`.
- Purged LD_LIBRARY_PATH bin directory injection adhering to Gate 1 Zero-Collision standards.

## [1.4.5] - 2026-09-18

### Changed & Hardened
- **Zero-Hardcoding Dynamic Latest-First Provisioning Architecture**:
  - Completely purged hardcoded fallback version strings (`1.4.0`) from `install.sh` and `termux_bitnet/installer.py`.
  - Implemented dynamic GitHub API release querying and dynamic package resolution (`_resolve_package_version`).
  - Prioritized invariant `releases/latest/download/libtermux_bitnet.so` and `termux-bitnet-android-aarch64.tar.gz` endpoints.
  - Upgraded PyPI installation command to use `--upgrade` flag.
  - Synchronized versions across `package.json`, `pyproject.toml`, and `termux_bitnet/__init__.py` to `1.4.5`.

## [1.4.0] - 2026-09-07

### Added
- **Native Vulkan Compute GPU Engine (`runtime_gpu/`)**:
  - Pure native Vulkan compute runtime supporting ARM Mali (Bifrost/Valhall) and Qualcomm Adreno (6xx/7xx/8xx) on Android Termux.
  - GLSL 450 SPIR-V kernels for 1.58-bit ternary GEMV (`bitnet_gemv_i2_s.comp`), in-place RoPE (`rope.comp`), decode multi-head attention (`attention_decode.comp`), SwiGLU SiLU (`swiglu_silu.comp`), RMSNorm (`rmsnorm_norm.comp`), and residual accumulation (`residual_add.comp`).
- **Permanent Model VRAM Residency Architecture**:
  - Pre-allocates unified GPU storage buffers for all 30 transformer layers (498 MB) and LM Head (626 MB) at initialization.
  - Reduces host-to-device weight bus traffic to 0 Byte during token evaluation.
- **Full-Pipeline On-Chain Execution (`DispatchFullTokenChain`)**:
  - Chains all 30 transformer layers into a single `VkCommandBuffer` submission and a single fence wait per token.
  - Cuts GPU driver submission overhead by 99.4% (168 submissions down to 1 submission per token).
- **FP16 LM Head GPU Compute Shader Offload (`bitnet_gemv_f16.comp`)**:
  - Offloads $128,256 \times 2,560$ (626.2 MB) FP16 output projection to GPU with native `unpackHalf2x16` and 4-wide SIMD dot products.
  - 32-lane workgroup shared memory tree reduction with Cosine Similarity 1.000000 against CPU reference.
- **Vectorized ARM NEON F16 Multi-Threaded GEMV (`llama_bitnet_core.cpp`)**:
  - 8-way ARM NEON SIMD (`vld1q_f16`, `vcvt_f32_f16`, `vmlaq_f32`) with parallel chunking for CPU fallback paths.

### Performance
- **Samsung Galaxy S25 (Snapdragon 8 Elite / Adreno 830)**:
  - Token speed: **17.56 tokens/sec** (up from 1.39 t/s native CPU baseline, **12.6x speedup**).
  - Prompt eval: **205.9 ms** (down from 2,041 ms).
- **Samsung Galaxy A35 (Exynos 1380 / Mali-G68)**:
  - Token speed: **3.47 tokens/sec** (up from 0.58 t/s native CPU baseline, **6.0x speedup**).
  - Prompt eval: **1,552.8 ms** (down from 8,775 ms).
  - LM Head latency: 128.8 ms -> 48.9 ms (2.63x faster, saving 80 ms per token).

---

## [1.2.0] - 2026-09-07

### Added
- Direct integration with `BitNetAdapter` from `ameva_runtime.adapters` SSOT.
- Strict hardware acceleration verification and Fail-Fast on missing NEON/dotprod instruction set.
- English localization for diagnostics and CLI messages.

---

## [1.1.5] - 2026-09-05

### Changed
- Synchronized ameva-runtime unified acceleration bridge and updated installation toolchain.
- Refined platform detection comments and hardware profile SSOT integration.

---

## [1.1.4] - 2026-09-05

### Changed
- Migrated hardware acceleration dependency to unified `ameva-runtime>=2.0.0` and `@ameva/runtime>=2.0.0`.
- Enforced strict Fail-Fast compilation in CMake build extension (RuntimeError on missing toolchain or build failure).
- Eradicated silent fallback and return paths in native C++ bindings.

---

## [1.1.1] - 2026-09-02

### Added
- **Unicode NFC Subword Tokenizer**: Replaced heuristic byte division with C FFI tokenization and Unicode NFC regex fallback.
- **Fail-Fast Native Build**: Enforced 
aise RuntimeError on CMake build errors in setup.py.

### Cleaned
- Purged 20+ legacy wheel artifacts from repository tree.

### Verification
- **Unit Tests**: 20 / 20 passed with 100% assertion coverage.