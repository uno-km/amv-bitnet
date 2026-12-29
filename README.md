# AMV-BitNet

> **마이그레이션 안내**: 이 패키지는 `termux-bitnet`에서 `amv-bitnet`로 이름이 바뀌었습니다. 기존 `termux-bitnet` 배포본(PyPI/npm)은 호환을 위해 당분간 유지되나 deprecated 상태이며 더 이상 갱신되지 않습니다. `pip install amv-bitnet` / `npm install amv-bitnet`로 전환하십시오.
>
> Android **Termux 환경** 또는 **안드로이드 Linux 커널(루팅 없이 Linux 환경이 구동되는 모든 디바이스)** 에서 동작합니다 — Termux 전용이 아닙니다.

> Python and command line front end for running 1.58-bit (BitNet) GGUF models on Android Termux, with an OpenAI-style local server.

<p align="center">
  <a href="https://pypi.org/project/amv-bitnet/"><img src="https://img.shields.io/pypi/v/amv-bitnet?color=3775A9&logo=pypi&logoColor=white&label=PyPI" alt="PyPI Version"></a>
  <a href="https://www.npmjs.com/package/amv-bitnet"><img src="https://img.shields.io/npm/v/amv-bitnet?color=CB3837&logo=npm&logoColor=white&label=npm" alt="npm Version"></a>
  <a href="https://github.com/uno-km/amv-bitnet/releases"><img src="https://img.shields.io/github/v/release/uno-km/amv-bitnet?color=0969da&logo=github&logoColor=white&label=Release" alt="GitHub Release"></a>
  <a href="https://ameva.pro/lib/bitnet/"><img src="https://img.shields.io/badge/Docs-Official%20Portal-004499.svg?logo=googlechrome&logoColor=white" alt="Documentation Portal"></a>
  <a href="https://opensource.org/licenses/Apache-2.0"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg?logo=apache&logoColor=white" alt="License"></a>
  <img src="https://img.shields.io/badge/Core-ARM64%20NEON%20%7C%20DotProd%20%7C%20Vulkan-brightgreen.svg?logo=cplusplus&logoColor=white" alt="Core Acceleration">
  <img src="https://img.shields.io/badge/Models-BitNet%20%7C%20Falcon--E%20%7C%20Falcon3--7B-purple.svg" alt="Supported Models">
</p>

---

## Installation and quick start

```bash
pkg install python
pip install amv-bitnet
amv-bitnet install                     # prebuilt engine library (libtermux_bitnet.so, CPU build)
amv-bitnet download bitnet-2b          # 1.19 GB, Microsoft BitNet b1.58 2B
amv-bitnet run -p "The capital of France is" -n 32
```

`run` prints the model path and the prompt, then `[Response]:` with the generated text, and at the end `Inference Speed: ... tokens/sec`.

The engine loads only GGUF files with 1.58-bit weights (`i2_s`). The catalog (`amv-bitnet models`) has one: `bitnet-2b`. The models `bitnet-large` and `bitnet-3b` of earlier versions are Q4_0 files, which the engine refuses. The model is trained mostly on English: it reads Korean, but its Korean answers are often wrong. Without `-m`, a model found in the cache is used.

```bash
amv-bitnet chat
amv-bitnet serve --host 127.0.0.1 --port 8080
amv-bitnet benchmark
amv-bitnet doctor
amv-bitnet info
```

`serve` answers `GET /health`, `GET /v1/models`, `POST /v1/chat/completions` and `POST /v1/completions`. It listens on this device only; `--network` opens it to other devices (see below). Requests are answered one after the other. The speed printed by `benchmark` is estimated from the number of words.

## Python

```python
from amv_bitnet import load

with load("bitnet-2b", device="cpu") as engine:
    for token in engine.generate_stream("The capital of France is", max_tokens=32):
        print(token, end="", flush=True)
    print()
    print(engine.get_last_metrics().tokens_per_second)
```

`load()` takes a catalog name or a GGUF path, `device`, `threads` and any `BitNetConfig` field (`n_gpu_layers`, `n_ctx`, `temperature`, `top_p`, ...). `generate()` returns the whole text as a string. The library API does not apply a chat template; the `--chat-template` option of `run` does.

## Node.js

The npm package only starts the Python command line, so `pip install amv-bitnet` is needed as well.

```bash
npm install amv-bitnet
```

```javascript
const { runCli } = require('amv-bitnet');   // `import { runCli } from 'amv-bitnet'` also works

runCli(['run', '-p', 'The capital of France is', '-n', '32'])
  .on('exit', (code) => process.exit(code));
```

It runs `python3 -m amv_bitnet`; set `PYTHON` to use another interpreter.

## GPU

The library that `amv-bitnet install` downloads is a CPU build: `--device gpu` (or `vulkan`) stops with an error with it. GPU use needs `amv-runtime` (`pip install "amv-bitnet[gpu]"`) and a Vulkan build of the engine library; this was not verified for this release.

## Access, records and connectors

`amv-bitnet serve` serves this device only. `--network --api-key auto` opens it to other devices with a key. The terminal and a folder record who connects and what they do, and `--connector my_file.py` or `--webhook URL` add your own functions. All options: `docs/SERVER.md` in the repository, or `amv-bitnet serve --help`.

## Options

Shared options of `run`, `chat`, `serve`, `benchmark`: `-m`, `--model`, `-d`, `--device` (auto/gpu/vulkan/opencl/cpu) [auto], `-c`, `--ctx-size` [2048], `-ngl`, `--n-gpu-layers`, `-fa`, `--flash-attn`, `--verbose`

| Command | Options [default] |
| :--- | :--- |
| `install` | `--force`, `-f`, `--dedicate` |
| `info` | - |
| `doctor` | - |
| `models` | - |
| `download` | `model_name` [bitnet-2b], `-o`, `--output-dir`, `--force` |
| `run` | shared, `-p`, `--prompt`, `-f`, `--file`, `--gpu`, `--cpu`, `-t`, `--threads` [8], `-b`, `--batch-size` [512], `-ub`, `--ubatch-size` [512], `-n`, `--n-predict` [128], `--temp` [0.7], `--top-p` [0.95], `--top-k` [40], `--min-p` [0.05], `--typical` [1.0], `--repeat-penalty` [1.15], `--repeat-last-n` [64], `--freq-penalty`, `--presence-penalty`, `-s`, `--seed`, `--system-prompt`, `-r`, `--stop`, `--chat-template` (none/chatml/llama3) [none], `--prompt-prefix` [], `--prompt-suffix` [], `--eos-token-id`, `--vocab-slice`, `--chunk-layers`, `--stream-layers`, `--rpc`, `-ts`, `--tensor-split`, `--cluster-rpc-servers`, `--cluster-split-mode`, `--cluster-tensor-split` |
| `chat` | shared, `-t`, `--threads` [8], `-b`, `--batch-size` [512], `-ub`, `--ubatch-size` [512], `-n`, `--n-predict` [256], `--temp` [0.7], `--top-p` [0.95], `--top-k` [40], `--min-p` [0.05], `--typical` [1.0], `--repeat-penalty` [1.15], `--repeat-last-n` [64], `--freq-penalty`, `--presence-penalty`, `-s`, `--seed`, `--system-prompt`, `-r`, `--stop`, `--chat-template` (none/chatml/llama3) [none], `--prompt-prefix` [], `--prompt-suffix` [], `--eos-token-id`, `--vocab-slice`, `--chunk-layers`, `--stream-layers` |
| `serve` | shared, `--host` [127.0.0.1], `--port` [8080], `-t`, `--threads` [4], `-b`, `--batch-size` [512], `-ub`, `--ubatch-size` [512] |
| `benchmark` | shared, `-t`, `--threads` [4] |

`component`, `model` and `instance` commands are added when `amv-component-sdk` is installed. `chat` and `serve` do not apply `--chat-template` or the other prompt options, and `chat` does not pass `--vocab-slice`, `--chunk-layers` or `--stream-layers` on. The `--rpc`, `--tensor-split` and `--cluster-*` values are for multi-device setups and were not verified.

---

## 🌐 Ecosystem Links & Documentation

* **Official Documentation Portal**: [https://ameva.pro/lib/bitnet/](https://ameva.pro/lib/bitnet/)
* **Foundation Research Lab**: [https://ameva.pro/labs/](https://ameva.pro/labs/)
* **License**: Apache-2.0
* **Governance**: AMEVA Open-Source Foundation (AOSF) & @uno-km
