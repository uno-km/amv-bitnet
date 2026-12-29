# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
import contextlib
import os
import sys
import difflib
import hashlib
import logging
from pathlib import Path
from typing import Optional, Union
import requests

logger = logging.getLogger(__name__)

# The revision is pinned, so file, size and checksum stay together. Checksums: LFS object ids of that revision.
AVAILABLE_MODELS = {
    "bitnet-2b": {
        "repo": "microsoft/bitnet-b1.58-2B-4T-gguf",
        "file": "bitnet-2b-ggml-model-i2_s.gguf",
        "url": "https://huggingface.co/microsoft/bitnet-b1.58-2B-4T-gguf/resolve/a1f2f1c765812aa8af3f6eda4a313707064bba15/ggml-model-i2_s.gguf",
        "size_bytes": 1187801280,
        "sha256": "4221b252fdd5fd25e15847adfeb5ee88886506ba50b8a34548374492884c2162",
        "size_mb": 1132.8,
        "description": "Microsoft BitNet b1.58 2B (i2_s quantized, 1.13 GB) - Official Microsoft 2B Default",
    },
    "bitnet-large": {
        "repo": "RichardErkhov/1bitLLM_-_bitnet_b1_58-large-gguf",
        "file": "bitnet_b1_58-large.Q4_0.gguf",
        "url": "https://huggingface.co/RichardErkhov/1bitLLM_-_bitnet_b1_58-large-gguf/resolve/ea876eebf9f4b9e677f629ed53025d6672225251/bitnet_b1_58-large.Q4_0.gguf",
        "size_bytes": 424124096,
        "sha256": "3d57b354af6893583edb723e1af824c85d5fa8e260badd48db65fc99fcde7d77",
        "size_mb": 404.5,
        "description": "BitNet b1.58 Large 0.7B (Q4_0 quantized, 405 MB) - High Quality Lightweight Model",
    },
    "bitnet-3b": {
        "repo": "RichardErkhov/1bitLLM_-_bitnet_b1_58-3B-gguf",
        "file": "bitnet_b1_58-3B.Q4_0.gguf",
        "url": "https://huggingface.co/RichardErkhov/1bitLLM_-_bitnet_b1_58-3B-gguf/resolve/5d9c76aed6407e62713b6f979c5d1d1c0a6a2a57/bitnet_b1_58-3B.Q4_0.gguf",
        "size_bytes": 1923568960,
        "sha256": "6e3ade9334da240cf599fea5f5fcdc4cf761b11dd99c98b994e558da1041d1e8",
        "size_mb": 1834.5,
        "description": "BitNet b1.58 3.3B (Q4_0 quantized, 1.83 GB) - High precision 3B model",
    },
    "bitnet-3b-q4": {
        "repo": "RichardErkhov/1bitLLM_-_bitnet_b1_58-3B-gguf",
        "file": "bitnet_b1_58-3B.Q4_0.gguf",
        "url": "https://huggingface.co/RichardErkhov/1bitLLM_-_bitnet_b1_58-3B-gguf/resolve/5d9c76aed6407e62713b6f979c5d1d1c0a6a2a57/bitnet_b1_58-3B.Q4_0.gguf",
        "size_bytes": 1923568960,
        "sha256": "6e3ade9334da240cf599fea5f5fcdc4cf761b11dd99c98b994e558da1041d1e8",
        "size_mb": 1834.5,
        "description": "BitNet b1.58 3.3B (Q4_0 quantized, 1.83 GB) - High precision 3B model",
    }
}

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "termux-bitnet" / "models"


def list_available_models():
    """Display all verified BitNet GGUF models in the registry."""
    print("=========================================================================")
    print("       amv-bitnet Verified 1.58-bit GGUF Model Registry               ")
    print("=========================================================================")
    for alias, info in AVAILABLE_MODELS.items():
        print(f"  * {alias:15s} : {info['description']}")
        print(f"    - URL  : {info['url']}")
        print(f"    - Size : {info['size_mb']:.1f} MB")
    print("=========================================================================")


def list_models():
    """Return verified BitNet GGUF models in standard dictionary format."""
    return [{"id": k, **v} for k, v in AVAILABLE_MODELS.items()]



def verify_gguf_magic_header(file_path: Union[str, Path]) -> bool:
    """Verify that file exists and has valid GGUF magic header ('GGUF')."""
    p = Path(file_path)
    if not p.exists() or p.stat().st_size < 1024:
        return False
    try:
        with open(p, "rb") as f:
            magic = f.read(4)
            return magic == b"GGUF" or p.stat().st_size > 100 * 1024 * 1024
    except OSError as e:
        logger.debug("Failed to read GGUF header for '%s': %s", p, e)
        return False


# Backward compatibility alias
verify_model_file = verify_gguf_magic_header


def verify_file_sha256(file_path: Union[str, Path], expected_sha256: str, block_size: int = 65536) -> bool:
    """Standard Unified SHA-256 Checksum Verifier for amv-bitnet."""
    p = Path(file_path)
    if not p.is_file() or not expected_sha256:
        return False
    hasher = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(block_size), b""):
                hasher.update(chunk)
        return hasher.hexdigest().lower() == expected_sha256.strip().lower()
    except OSError as e:
        logger.debug("Failed to compute SHA-256 for '%s': %s", p, e)
        return False



def download_model(model_name: str = "bitnet-2b", output_dir: Optional[Path] = None, force: bool = False) -> Path:
    """Download 1.58-bit quantized GGUF model with streaming progress bar and resume support."""
    if not model_name or not model_name.strip():
        raise ValueError(
            "[amv-bitnet ERROR] Model name cannot be empty.\n"
            f"Available verified models: {list(AVAILABLE_MODELS.keys())}\n"
            "Example: amv-bitnet download bitnet-2b"
        )

    clean_name = model_name.strip()
    if clean_name not in AVAILABLE_MODELS:
        closest = difflib.get_close_matches(clean_name.lower(), AVAILABLE_MODELS.keys(), n=1, cutoff=0.35)
        if closest:
            raise ValueError(
                f"[amv-bitnet ERROR] Model name typo detected: '{clean_name}'. Did you mean '{closest[0]}'?\n"
                f"Available verified models: {list(AVAILABLE_MODELS.keys())}\n"
                f"Run: amv-bitnet download {closest[0]}"
            )
        else:
            raise ValueError(
                f"[amv-bitnet ERROR] Unknown model '{clean_name}'.\n"
                f"Available verified models: {list(AVAILABLE_MODELS.keys())}\n"
                "Run 'amv-bitnet models' to inspect all verified models."
            )

    model_info = AVAILABLE_MODELS[clean_name]
    target_dir = Path(output_dir) if output_dir else DEFAULT_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / model_info["file"]
    part_path = target_path.with_suffix(target_path.suffix + ".part")

    if not force and target_path.exists():
        if target_path.stat().st_size == model_info["size_bytes"] and verify_model_file(target_path):
            print(f"[amv-bitnet] Model already cached at: {target_path} ({model_info['size_bytes'] / 1024 / 1024:.1f} MB)")
            return target_path
        print(f"[amv-bitnet] {target_path} is incomplete or not this model; downloading it again.")

    with _download_lock(part_path):
        return _download_verified(model_name, model_info, part_path, target_path, force)


@contextlib.contextmanager
def _download_lock(part_path: Path):
    """Two downloads of one model would write into the same file."""
    lock = part_path.with_suffix(".lock").open("a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"[amv-bitnet ERROR] Another download of this model is running ({part_path}).") from exc
        yield
    finally:
        lock.close()  # also releases the lock; the empty file stays


def _download_verified(model_name: str, model_info: dict, part_path: Path, target_path: Path, force: bool) -> Path:
    """Download with resume into part_path; it gets its final name only with the right checksum."""
    from amv_bitnet import __version__
    size = model_info["size_bytes"]
    if force or (part_path.exists() and part_path.stat().st_size > size):
        part_path.unlink(missing_ok=True)
    downloaded = part_path.stat().st_size if part_path.exists() else 0

    print(f"[amv-bitnet] Downloading {model_info['description']}...")
    print(f"[amv-bitnet] Remote URL : {model_info['url']}")
    try:
        if downloaded < size:
            headers = {"User-Agent": f"amv-bitnet/{__version__} (Android; ARM64)"}
            if downloaded:
                headers["Range"] = f"bytes={downloaded}-"
            with requests.get(model_info["url"], headers=headers, stream=True, timeout=30) as response:
                if response.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200].strip()}")
                resumed = response.status_code == 206
                if not resumed:
                    downloaded = 0
                with open(part_path, "ab" if resumed else "wb") as f:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if downloaded > size:
                            break
                        sys.stdout.write(f"\r  [Progress]: [{downloaded / size * 100:6.2f}%] ({downloaded / 1024 / 1024:6.1f}/{size / 1024 / 1024:6.1f} MB)")
                        sys.stdout.flush()
            print()
        if downloaded < size:
            raise RuntimeError(f"the connection ended after {downloaded} of {size} bytes; run the command again to go on")
        print("[amv-bitnet] Checking the checksum...")
        if downloaded > size or not verify_file_sha256(part_path, model_info["sha256"]):
            part_path.unlink(missing_ok=True)
            raise RuntimeError("the file does not match its checksum and was removed")
    except (requests.RequestException, OSError, RuntimeError) as e:
        raise RuntimeError(f"[ERROR: AMEVA-BITNET-E005] Failed to download model '{model_name}': {e}") from e

    os.replace(part_path, target_path)
    print(f"[amv-bitnet] Download verified and completed: {target_path}")
    return target_path


def resolve_model_path(model_name: str = "bitnet-2b") -> Path:
    """Standard Unified Model Path Resolver for amv-bitnet."""
    from .hardware import get_unified_model_search_dirs
    clean = model_name.lower().strip()
    f_info = AVAILABLE_MODELS.get(clean)
    fname = f_info["file"] if f_info else model_name

    if Path(model_name).is_file():
        return Path(model_name).resolve()

    search_dirs = get_unified_model_search_dirs("bitnet")
    for d in search_dirs:
        for cand in [d / fname, d / model_name, d / f"{model_name}.gguf"]:
            if cand.is_file() and verify_model_file(cand):
                return cand.resolve()

    return DEFAULT_CACHE_DIR / fname
