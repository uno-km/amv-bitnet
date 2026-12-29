# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Command Line Interface for amv-bitnet (Strict Fail-Fast Protocol)."""

import os
import sys
import argparse
import time
from pathlib import Path

from amv_bitnet import __version__
from amv_bitnet.config import BitNetConfig
from amv_bitnet.engine import BitNetEngine
from amv_bitnet.hardware import print_hardware_summary, detect_hardware
from amv_bitnet.downloader import download_model, AVAILABLE_MODELS
from amv_bitnet._serverkit import ServerOptionError, ServerOptions, add_server_options
from amv_bitnet.server import run_server
from amv_bitnet.exceptions import RuntimeRequiredError


def print_catalog_help():
    print("\n[Available Official BitNet Models]", file=sys.stderr)
    print("  1. bitnet-2b    : Microsoft BitNet 2B-4T (1.13 GB, i2_s)", file=sys.stderr)
    print("     Command      : amv-bitnet download bitnet-2b", file=sys.stderr)
    print("\nThe official model of Microsoft: https://huggingface.co/microsoft/bitnet-b1.58-2B-4T-gguf", file=sys.stderr)


def validate_model_path_or_exit(model_path: str = None) -> str:
    if model_path and model_path.strip():
        expanded = os.path.abspath(os.path.expanduser(model_path))
        if os.path.isfile(expanded):
            return expanded
        print(f"[amv-bitnet ERROR] Model file not found at path: '{expanded}'", file=sys.stderr)
        print_catalog_help()
        sys.exit(10)

    # Auto-discover in cache directory
    cache_dir = Path.home() / ".cache" / "termux-bitnet" / "models"
    if cache_dir.exists():
        for preferred in [
            "bitnet-2b-ggml-model-i2_s.gguf",
            "bitnet-b1.58-2b-i1_s.gguf",
            "bitnet-b1.58-2b-i1_m.gguf",
        ]:
            p = cache_dir / preferred
            if p.exists() and p.is_file():
                return str(p)
        ggufs = list(cache_dir.glob("*.gguf"))
        if ggufs:
            ggufs.sort(key=lambda x: (0 if ("i2_s" in x.name or "i1_s" in x.name or "i1_m" in x.name) else 1, x.name))
            return str(ggufs[0])

    print("[amv-bitnet ERROR] No model file specified and no cached models found. Use -m or run: amv-bitnet download", file=sys.stderr)
    print_catalog_help()
    sys.exit(10)


def cmd_info(args):
    print_hardware_summary()


def cmd_doctor(args):
    """Run comprehensive pre-flight diagnostic checks."""
    from amv_bitnet.hardware import doctor
    rep = doctor()
    print("=========================================================")
    print(f"       amv-bitnet Pre-flight Doctor (v{__version__})   ")
    print("=========================================================")
    print(f"  Status:               {rep.get('status')}")
    print(f"  Recommended Backend:  {rep.get('recommended_backend')}")
    print(f"  Overall Success:      {'PASS' if rep.get('overall_success') else 'WARN'}")
    print(f"  Passed Stages:        {rep.get('passed_stages')}/7")
    if "arch" in rep:
        print(f"  CPU Architecture:     {rep.get('arch')}")
        print(f"  ARM NEON SIMD:        {'YES' if rep.get('has_neon') else 'NO'}")
        print(f"  ARM DotProd Accel:    {'YES' if rep.get('has_dotprod') else 'NO'}")
    if rep.get("doctor_report"):
        dr = rep["doctor_report"]
        print(f"  Vulkan Device:        {getattr(dr, 'device_name', 'Unknown')}")
        print(f"  Vendor ID:            {getattr(dr, 'vendor_id', 'Unknown')}")
    print("=========================================================")


def cmd_models(args):
    """List available model catalog and locally cached weights."""
    from amv_bitnet.downloader import list_available_models, DEFAULT_CACHE_DIR
    list_available_models()
    print("\n--- [Locally Cached Models] ---")
    if DEFAULT_CACHE_DIR.exists():
        cached_files = list(DEFAULT_CACHE_DIR.glob("*.gguf"))
        if cached_files:
            for cf in cached_files:
                sz_mb = cf.stat().st_size / (1024 * 1024)
                print(f"  - {cf.name:35s} [{sz_mb:.1f} MB] -> {cf}")
        else:
            print("  (No cached models found. Run 'amv-bitnet download bitnet-2b')")
    else:
        print("  (Cache directory does not exist yet.)")
    print()


def cmd_download(args):
    try:
        download_model(args.model_name, output_dir=args.output_dir, force=args.force)
    except (ValueError, RuntimeError, OSError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)


def cmd_run(args):
    # 1. Validate Prompt
    prompt_text = args.prompt
    if args.file:
        file_path = os.path.abspath(os.path.expanduser(args.file))
        if not os.path.isfile(file_path):
            print(f"[amv-bitnet ERROR] Prompt file not found: '{file_path}'", file=sys.stderr)
            sys.exit(2)
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                prompt_text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            print(f"[amv-bitnet ERROR] Cannot read the prompt file (UTF-8 text is needed): {e}", file=sys.stderr)
            sys.exit(2)

    if not prompt_text or not prompt_text.strip():
        print("[amv-bitnet ERROR] No input prompt specified. Use -p / --prompt \"<text>\" or -f / --file <path>.", file=sys.stderr)
        print("Example:\n  amv-bitnet run -m ~/.cache/termux-bitnet/models/bitnet-2b.gguf -p \"Explain 1-bit LLM:\"", file=sys.stderr)
        sys.exit(2)

    # Apply user-specified prompt wrapping / templates
    chat_template = getattr(args, "chat_template", "none") or "none"
    if chat_template == "chatml":
        prompt_text = f"<|im_start|>user\n{prompt_text}<|im_end|>\n<|im_start|>assistant\n"
        extra_stops = ["<|im_end|>", "<|end_of_text|>"]
        current_stops = [s.strip() for s in (args.stop or "").split(",") if s.strip()]
        for es in extra_stops:
            if es not in current_stops:
                current_stops.append(es)
        args.stop = ",".join(current_stops)
    elif chat_template == "llama3":
        prompt_text = f"<|begin_of_text|><|start_header_id|>user<|end_header_id|>\n\n{prompt_text}<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n"
        extra_stops = ["<|eot_id|>", "<|end_of_text|>"]
        current_stops = [s.strip() for s in (args.stop or "").split(",") if s.strip()]
        for es in extra_stops:
            if es not in current_stops:
                current_stops.append(es)
        args.stop = ",".join(current_stops)

    if getattr(args, "prompt_prefix", None):
        prompt_text = args.prompt_prefix + prompt_text
    if getattr(args, "prompt_suffix", None):
        prompt_text = prompt_text + args.prompt_suffix

    # 2. Validate Model
    resolved_model = validate_model_path_or_exit(args.model)

    config = BitNetConfig(
        model_path=resolved_model,
        system_prompt=args.system_prompt or "",
        stop_tokens=args.stop or "",
        device=getattr(args, "device", "auto"),
        n_threads=args.threads,
        n_ctx=args.ctx_size,
        n_batch=args.batch_size,
        n_ubatch=args.ubatch_size,
        n_predict=args.n_predict,
        top_k=args.top_k,
        repeat_last_n=args.repeat_last_n,
        n_gpu_layers=args.n_gpu_layers,
        seed=args.seed,
        temperature=args.temp,
        top_p=args.top_p,
        min_p=args.min_p,
        typical_p=args.typical,
        repeat_penalty=args.repeat_penalty,
        frequency_penalty=args.freq_penalty,
        presence_penalty=args.presence_penalty,
        flash_attn=args.flash_attn,
        verbose=args.verbose,
        eos_token_id=getattr(args, "eos_token_id", None),
        chat_template=chat_template,
        prompt_prefix=getattr(args, "prompt_prefix", None),
        prompt_suffix=getattr(args, "prompt_suffix", None),
        vocab_slice=getattr(args, "vocab_slice", 0) or 0,
        chunk_layers=getattr(args, "chunk_layers", 0) or 0,
        stream_layers=getattr(args, "stream_layers", 0) or 0,
        rpc=getattr(args, "rpc", None),
        tensor_split=getattr(args, "tensor_split", None),
        cluster_rpc_servers=getattr(args, "cluster_rpc_servers", None),
        cluster_split_mode=getattr(args, "cluster_split_mode", None),
        cluster_tensor_split=getattr(args, "cluster_tensor_split", None),
    )

    print("=========================================================")
    print(f"  amv-bitnet CLI (v{__version__})")
    print(f"  Model:  {resolved_model}")
    print(f"  Prompt: {prompt_text[:80]}...")
    print("=========================================================")
    print("[Response]: ", end="", flush=True)

    try:
        with BitNetEngine(config) as engine:
            t0 = time.time()
            for token in engine.generate_stream(prompt_text, max_tokens=args.n_predict):
                sys.stdout.write(token)
                sys.stdout.flush()
            t1 = time.time()

            metrics = engine.get_last_metrics()
            print("\n\n---------------------------------------------------------")
            print(f"  Inference Speed: {metrics.tokens_per_second:.2f} tokens/sec")
            print(f"  Total Duration:  {(t1 - t0)*1000:.1f} ms")
            print("---------------------------------------------------------")
    except RuntimeRequiredError:
        raise
    except Exception as e:
        print(f"\n[amv-bitnet ERROR] Execution failed: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_chat(args):
    resolved_model = validate_model_path_or_exit(args.model)

    config = BitNetConfig(
        model_path=resolved_model,
        system_prompt=args.system_prompt or "",
        stop_tokens=args.stop or "",
        device=getattr(args, "device", "auto"),
        n_threads=args.threads,
        n_ctx=args.ctx_size,
        n_batch=getattr(args, "batch_size", 512),
        n_ubatch=getattr(args, "ubatch_size", 512),
        n_predict=args.n_predict,
        top_k=args.top_k,
        repeat_last_n=getattr(args, "repeat_last_n", 64),
        n_gpu_layers=getattr(args, "n_gpu_layers", 0),
        seed=getattr(args, "seed", 0),
        temperature=args.temp,
        top_p=args.top_p,
        min_p=getattr(args, "min_p", 0.05),
        typical_p=getattr(args, "typical", 1.0),
        repeat_penalty=args.repeat_penalty,
        frequency_penalty=getattr(args, "freq_penalty", 0.0),
        presence_penalty=getattr(args, "presence_penalty", 0.0),
        flash_attn=getattr(args, "flash_attn", False),
        verbose=getattr(args, "verbose", False),
    )

    print("=========================================================")
    print(f"  amv-bitnet Interactive Chat (v{__version__})")
    print(f"  Model:  {resolved_model}")
    print(f"  Device: {config.device} (layers: {config.n_gpu_layers})")
    print("  Type 'exit' or 'quit' to end session.")
    print("=========================================================")

    try:
        with BitNetEngine(config) as engine:
            while True:
                try:
                    user_input = input("\nUser > ").strip()
                    if not user_input:
                        continue
                    if user_input.lower() in ("exit", "quit", "q"):
                        print("Exiting chat session.")
                        break

                    print("Assistant > ", end="", flush=True)
                    for chunk in engine.generate_stream(user_input, max_tokens=args.n_predict, continue_conversation=True):
                        sys.stdout.write(chunk)
                        sys.stdout.flush()
                    print()
                except KeyboardInterrupt:
                    print("\nSession interrupted.")
                    break
    except RuntimeRequiredError:
        raise
    except Exception as e:
        print(f"[amv-bitnet ERROR] Chat initialization failed: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_serve(args):
    try:
        options = ServerOptions.from_args("amv-bitnet", args)
    except ServerOptionError as e:
        print(f"[amv-bitnet ERROR] {e}", file=sys.stderr)
        sys.exit(2)
    resolved_model = validate_model_path_or_exit(args.model)
    try:
        run_server(
            options=options,
            host=options.host(args.host),
            port=args.port,
            model_path=resolved_model,
            device=getattr(args, "device", "auto"),
            n_threads=getattr(args, "threads", 4),
            n_ctx=getattr(args, "ctx_size", 2048),
            n_batch=getattr(args, "batch_size", 512),
            n_ubatch=getattr(args, "ubatch_size", 512),
            n_gpu_layers=getattr(args, "n_gpu_layers", 0),
            flash_attn=getattr(args, "flash_attn", False),
            verbose=getattr(args, "verbose", False),
        )
    except ServerOptionError as e:
        print(f"[amv-bitnet ERROR] {e}", file=sys.stderr)
        sys.exit(2)
    except (OSError, OverflowError) as e:
        print(f"[amv-bitnet ERROR] Cannot start the server on {args.host}:{args.port}: {e}", file=sys.stderr)
        sys.exit(1)

def cmd_benchmark(args):
    resolved_model = validate_model_path_or_exit(args.model)

    print("=========================================================")
    print("        amv-bitnet Comprehensive Benchmark            ")
    print(f"  Model:  {resolved_model}")
    print(f"  Device: {getattr(args, 'device', 'auto')} (layers: {getattr(args, 'n_gpu_layers', 0)})")
    print("=========================================================")
    print_hardware_summary()

    prompts = [
        ("Coding (Palindrome)", "Write a Python function to check if a string is palindrome ignoring spaces."),
        ("Logic (Harmonic Mean)", "A train goes City A to B at 60 mph, returns at 40 mph. What is average speed?"),
        ("Psychology (CBT Analysis)", "Analyze: 'I made a mistake, so I am a total failure and will lose my job.'"),
    ]

    config = BitNetConfig(
        model_path=resolved_model,
        device=getattr(args, "device", "auto"),
        n_threads=args.threads,
        n_ctx=getattr(args, "ctx_size", 2048),
        n_gpu_layers=getattr(args, "n_gpu_layers", 0),
        flash_attn=getattr(args, "flash_attn", False),
        verbose=getattr(args, "verbose", False),
    )
    try:
        with BitNetEngine(config) as engine:
            for title, p in prompts:
                print(f"\n[Running Benchmark: {title}]")
                t0 = time.time()
                resp = engine.generate(p, max_tokens=100)
                t1 = time.time()
                dur = t1 - t0
                tps = len(resp.split()) / max(dur, 0.001)
                print(f"  Result Length: {len(resp)} chars")
                print(f"  Elapsed Time:  {dur:.2f} sec")
                print(f"  Estimated TPS: {tps:.2f} tokens/sec")
        print("\nBenchmark successfully completed.")
    except RuntimeRequiredError:
        raise
    except Exception as e:
        print(f"[amv-bitnet ERROR] Benchmark failed: {e}", file=sys.stderr)
        sys.exit(1)


def main():
    """CLI entry point.

    A GPU request without a usable amv-runtime ends here with the shared explanation on stderr
    and exit status 69, whichever sub-command raised it.
    """
    from amv_bitnet.exceptions import RuntimeRequiredError
    try:
        return _main_impl()
    except KeyboardInterrupt:
        print("\n[amv-bitnet] Interrupted.", file=sys.stderr)
        sys.exit(130)
    except RuntimeRequiredError as err:
        sys.stderr.write(str(err))
        sys.stderr.flush()
        return 69


def _main_impl():
    parser = argparse.ArgumentParser(
        prog="amv-bitnet",
        description="High-performance 1.58-bit BitNet Inference SDK & CLI for Android Termux / ARM64."
    )
    parser.add_argument("-v", "--version", action="version", version=f"amv-bitnet {__version__}")
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # install
    p_inst = subparsers.add_parser("install", help="1-Click installer and prebuilt engine dispatcher")
    p_inst.add_argument("--force", "-f", action="store_true", help="Force clean re-download and installation")
    p_inst.add_argument("--dedicate", action="store_true", help="Preserve AMEVA runtime symlinks")
    p_inst.set_defaults(func=lambda args: sys.exit(0 if __import__("amv_bitnet.installer", fromlist=["install_prebuilt_library"]).install_prebuilt_library(force=getattr(args, "force", False), dedicate=getattr(args, "dedicate", False)) else 1))

    # info
    p_info = subparsers.add_parser("info", help="Inspect local CPU SIMD/DotProd capabilities")
    p_info.set_defaults(func=cmd_info)

    # doctor
    p_doc = subparsers.add_parser("doctor", help="Run 7-tier pre-flight diagnostic checks")
    p_doc.set_defaults(func=cmd_doctor)

    # models
    p_models = subparsers.add_parser("models", help="List verified model catalog and locally cached weights")
    p_models.set_defaults(func=cmd_models)

    # download
    p_dl = subparsers.add_parser("download", help="Download 1.58-bit GGUF model")
    p_dl.add_argument("model_name", default="bitnet-2b", nargs="?", help=f"Name in the catalog: {', '.join(AVAILABLE_MODELS)}")
    p_dl.add_argument("-o", "--output-dir", default=None, help="Target download directory")
    p_dl.add_argument("--force", action="store_true", help="Force re-download even if cached")
    p_dl.set_defaults(func=cmd_download)

    # run
    p_run = subparsers.add_parser("run", help="Run single prompt inference (Strict Validation)")
    p_run.add_argument("-m", "--model", default=None, help="Path to GGUF model binary (default: auto-discover cached model)")
    p_run.add_argument("-p", "--prompt", default=None, help="Input prompt text")
    p_run.add_argument("-f", "--file", help="Path to prompt text file")
    p_run.add_argument("-d", "--device", default="auto", choices=["auto", "gpu", "vulkan", "opencl", "cpu"], help="Hardware acceleration backend (default: auto)")
    p_run.add_argument("--gpu", action="store_const", const="gpu", dest="device", help="Force GPU Vulkan acceleration")
    p_run.add_argument("--cpu", action="store_const", const="cpu", dest="device", help="Force pure CPU execution")
    p_run.add_argument("-t", "--threads", type=int, default=8, help="Worker threads (default: 8)")
    p_run.add_argument("-c", "--ctx-size", type=int, default=2048, help="Context size (default: 2048)")
    p_run.add_argument("-b", "--batch-size", type=int, default=512, help="Batch size (default: 512)")
    p_run.add_argument("-ub", "--ubatch-size", type=int, default=512, help="Micro-batch size (default: 512)")
    p_run.add_argument("-n", "--n-predict", type=int, default=128, help="Max tokens to generate")
    p_run.add_argument("--temp", type=float, default=0.7, help="Softmax temperature (default: 0.7)")
    p_run.add_argument("--top-p", type=float, default=0.95, help="Top-P threshold (default: 0.95)")
    p_run.add_argument("--top-k", type=int, default=40, help="Top-K cutoff (default: 40)")
    p_run.add_argument("--min-p", type=float, default=0.05, help="Min-P cutoff (default: 0.05)")
    p_run.add_argument("--typical", type=float, default=1.0, help="Locally typical sampling (default: 1.0)")
    p_run.add_argument("--repeat-penalty", type=float, default=1.15, help="Repetition penalty (default: 1.15)")
    p_run.add_argument("--repeat-last-n", type=int, default=64, help="Repetition penalty window (default: 64)")
    p_run.add_argument("--freq-penalty", type=float, default=0.0, help="Frequency penalty (default: 0.0)")
    p_run.add_argument("--presence-penalty", type=float, default=0.0, help="Presence penalty (default: 0.0)")
    p_run.add_argument("-s", "--seed", type=int, default=0, help="RNG seed (0 for random)")
    p_run.add_argument("-ngl", "--n-gpu-layers", type=int, default=0, help="GPU/NPU offload layers (default: 0)")
    p_run.add_argument("-fa", "--flash-attn", action="store_true", help="Enable Flash Attention")
    p_run.add_argument("--system-prompt", help="System prompt prefix")
    p_run.add_argument("-r", "--stop", help="Comma-separated stop tokens")
    p_run.add_argument("--chat-template", choices=["none", "chatml", "llama3"], default="none", help="Chat template format (none, chatml, llama3)")
    p_run.add_argument("--prompt-prefix", default="", help="Custom prompt prefix string")
    p_run.add_argument("--prompt-suffix", default="", help="Custom prompt suffix string")
    p_run.add_argument("--eos-token-id", type=int, default=None, help="Custom EOS token ID override")
    p_run.add_argument("--vocab-slice", type=int, default=0, help="Slice LM Head to top N vocabulary rows (0 = disabled/full)")
    p_run.add_argument("--chunk-layers", type=int, default=0, help="Submit GPU layers in chunks of N to prevent watchdog timeout (0 = disabled)")
    p_run.add_argument("--stream-layers", type=int, default=0, help="Streaming layer ping-pong buffer size (0 = disabled)")
    p_run.add_argument("--rpc", type=str, default=None, help="Distributed RPC server addresses (e.g. '192.168.0.220:50052,192.168.0.253:50052')")
    p_run.add_argument("-ts", "--tensor-split", type=str, default=None, help="Fraction of the model to offload across devices (e.g. '50,50' or '60,40')")
    p_run.add_argument("--cluster-rpc-servers", type=str, default=None, help="AMEVA cluster RPC server endpoints (comma-separated host:port)")
    p_run.add_argument("--cluster-split-mode", type=str, default=None, help="AMEVA cluster split mode")
    p_run.add_argument("--cluster-tensor-split", type=str, default=None, help="AMEVA cluster tensor split ratios")
    p_run.add_argument("--verbose", action="store_true", help="Enable verbose logs")
    p_run.set_defaults(func=cmd_run)

    # chat
    p_chat = subparsers.add_parser("chat", help="Start interactive chat REPL")
    p_chat.add_argument("-m", "--model", default=None, help="Path to GGUF model binary (default: auto-discover cached model)")
    p_chat.add_argument("-d", "--device", default="auto", choices=["auto", "gpu", "vulkan", "opencl", "cpu"], help="Hardware acceleration backend (default: auto)")
    p_chat.add_argument("-t", "--threads", type=int, default=8, help="Worker threads (default: 8)")
    p_chat.add_argument("-c", "--ctx-size", type=int, default=2048, help="Context size (default: 2048)")
    p_chat.add_argument("-b", "--batch-size", type=int, default=512, help="Batch size (default: 512)")
    p_chat.add_argument("-ub", "--ubatch-size", type=int, default=512, help="Micro-batch size (default: 512)")
    p_chat.add_argument("-n", "--n-predict", type=int, default=256, help="Max tokens per turn (default: 256)")
    p_chat.add_argument("--temp", type=float, default=0.7, help="Softmax temperature (default: 0.7)")
    p_chat.add_argument("--top-p", type=float, default=0.95, help="Top-P threshold (default: 0.95)")
    p_chat.add_argument("--top-k", type=int, default=40, help="Top-K cutoff (default: 40)")
    p_chat.add_argument("--min-p", type=float, default=0.05, help="Min-P cutoff (default: 0.05)")
    p_chat.add_argument("--typical", type=float, default=1.0, help="Locally typical sampling (default: 1.0)")
    p_chat.add_argument("--repeat-penalty", type=float, default=1.15, help="Repetition penalty (default: 1.15)")
    p_chat.add_argument("--repeat-last-n", type=int, default=64, help="Repetition penalty window (default: 64)")
    p_chat.add_argument("--freq-penalty", type=float, default=0.0, help="Frequency penalty (default: 0.0)")
    p_chat.add_argument("--presence-penalty", type=float, default=0.0, help="Presence penalty (default: 0.0)")
    p_chat.add_argument("-s", "--seed", type=int, default=0, help="RNG seed (0 for random)")
    p_chat.add_argument("-ngl", "--n-gpu-layers", type=int, default=0, help="GPU/NPU offload layers (default: 0)")
    p_chat.add_argument("-fa", "--flash-attn", action="store_true", help="Enable Flash Attention")
    p_chat.add_argument("--system-prompt", help="System prompt prefix")
    p_chat.add_argument("-r", "--stop", help="Comma-separated stop tokens")
    p_chat.add_argument("--chat-template", choices=["none", "chatml", "llama3"], default="none", help="Chat template format (none, chatml, llama3)")
    p_chat.add_argument("--prompt-prefix", default="", help="Custom prompt prefix string")
    p_chat.add_argument("--prompt-suffix", default="", help="Custom prompt suffix string")
    p_chat.add_argument("--eos-token-id", type=int, default=None, help="Custom EOS token ID override")
    p_chat.add_argument("--vocab-slice", type=int, default=0, help="Slice LM Head to top N vocabulary rows (0 = disabled/full)")
    p_chat.add_argument("--chunk-layers", type=int, default=0, help="Submit GPU layers in chunks of N to prevent watchdog timeout (0 = disabled)")
    p_chat.add_argument("--stream-layers", type=int, default=0, help="Streaming layer ping-pong buffer size (0 = disabled)")
    p_chat.add_argument("--verbose", action="store_true", help="Enable verbose logs")
    p_chat.set_defaults(func=cmd_chat)

    # serve
    p_serve = subparsers.add_parser("serve", help="Run OpenAI-compatible local API server")
    p_serve.add_argument("-m", "--model", default=None, help="Path to GGUF model binary (default: auto-discover cached model)")
    p_serve.add_argument("--host", default="127.0.0.1", help="Address to listen on (default: this device only; see --network)")
    p_serve.add_argument("--port", type=int, default=8080, help="Port number")
    p_serve.add_argument("-d", "--device", default="auto", choices=["auto", "gpu", "vulkan", "opencl", "cpu"], help="Hardware acceleration backend (default: auto)")
    p_serve.add_argument("-t", "--threads", type=int, default=4, help="Worker threads (default: 4)")
    p_serve.add_argument("-c", "--ctx-size", type=int, default=2048, help="Context size (default: 2048)")
    p_serve.add_argument("-b", "--batch-size", type=int, default=512, help="Batch size (default: 512)")
    p_serve.add_argument("-ub", "--ubatch-size", type=int, default=512, help="Micro-batch size (default: 512)")
    p_serve.add_argument("-ngl", "--n-gpu-layers", type=int, default=0, help="GPU/NPU offload layers (default: 0)")
    p_serve.add_argument("-fa", "--flash-attn", action="store_true", help="Enable Flash Attention")
    p_serve.add_argument("--verbose", action="store_true", help="Enable verbose logs")
    add_server_options(p_serve)
    p_serve.set_defaults(func=cmd_serve)

    # benchmark
    p_bench = subparsers.add_parser("benchmark", help="Run inference performance benchmark")
    p_bench.add_argument("-m", "--model", default=None, help="Path to GGUF model binary (default: auto-discover cached model)")
    p_bench.add_argument("-d", "--device", default="auto", choices=["auto", "gpu", "vulkan", "opencl", "cpu"], help="Hardware acceleration backend (default: auto)")
    p_bench.add_argument("-t", "--threads", type=int, default=4, help="Worker threads (default: 4)")
    p_bench.add_argument("-c", "--ctx-size", type=int, default=2048, help="Context size (default: 2048)")
    p_bench.add_argument("-ngl", "--n-gpu-layers", type=int, default=0, help="GPU/NPU offload layers (default: 0)")
    p_bench.add_argument("-fa", "--flash-attn", action="store_true", help="Enable Flash Attention")
    p_bench.add_argument("--verbose", action="store_true", help="Enable verbose logs")
    p_bench.set_defaults(func=cmd_benchmark)

    # ── AMEVA Component Protocol v1 ─────────────────────────────────────────
    try:
        from ameva_component.cli_support import build_protocol_subcommands
        build_protocol_subcommands(subparsers)
        _protocol_available = True
    except ImportError:
        _protocol_available = False
    # ────────────────────────────────────────────────────────────────────────

    args = parser.parse_args()
    if hasattr(args, "func"):
        args.func(args)
    elif args.command in ("component", "model", "instance") and _protocol_available:
        from ameva_component.cli_support import dispatch_protocol
        from amv_bitnet.control import BitNetControl
        dispatch_protocol(args, BitNetControl())
    elif args.command in ("component", "model", "instance"):
        print("[ERROR] amv-component-sdk not installed.", file=sys.stderr)
        sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

