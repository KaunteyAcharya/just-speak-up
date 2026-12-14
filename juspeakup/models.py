"""Model registry and one-time downloads from Hugging Face.

Every model is pinned to an exact repository commit. After download each large
file's SHA-256 is checked against the hash Hugging Face publishes for it (LFS
metadata), so a corrupted or tampered file is never loaded. Weights live in the
user cache directory and are never part of the repository.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from juspeakup.paths import models_dir


@dataclass(frozen=True)
class ModelSpec:
    """A downloadable model: a Hugging Face repo pinned to one commit."""

    name: str
    repo: str
    revision: str
    files: tuple[str, ...]
    license: str
    attribution: str
    upstream: str
    size_mb: int
    extra: dict = field(default_factory=dict)


MODELS: dict[str, ModelSpec] = {
    "parakeet-v2": ModelSpec(
        name="parakeet-v2",
        repo="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8",
        revision="84b478d541cdbf0c296a7ab5f1e20a6f8f998114",
        files=("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"),
        license="CC-BY-4.0",
        attribution="NVIDIA Parakeet TDT 0.6B v2 (ONNX int8 export by the k2-fsa/sherpa-onnx project)",
        upstream="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2",
        size_mb=661,
    ),
    "parakeet-v3": ModelSpec(
        name="parakeet-v3",
        repo="csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        revision="ed5d745623472f97cfc2e6c2916ee248798fc5a8",
        files=("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"),
        license="CC-BY-4.0",
        attribution="NVIDIA Parakeet TDT 0.6B v3 (ONNX int8 export by the k2-fsa/sherpa-onnx project)",
        upstream="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
        size_mb=670,
    ),
    "qwen3-asr-0.6b": ModelSpec(
        name="qwen3-asr-0.6b",
        repo="csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25",
        revision="68818b2313fe77bd06f6a7c5068ff3ef59d02b8a",
        files=(
            "conv_frontend.onnx",
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "tokenizer/merges.txt",
            "tokenizer/tokenizer_config.json",
            "tokenizer/vocab.json",
        ),
        license="Apache-2.0",
        attribution="Alibaba Qwen3-ASR 0.6B (ONNX int8 export by the k2-fsa/sherpa-onnx project)",
        upstream="https://huggingface.co/Qwen/Qwen3-ASR-0.6B",
        size_mb=984,
    ),
    "whisper-turbo": ModelSpec(
        name="whisper-turbo",
        repo="dropbox-dash/faster-whisper-large-v3-turbo",
        revision="0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        files=(
            "config.json",
            "model.bin",
            "preprocessor_config.json",
            "tokenizer.json",
            "vocabulary.json",
        ),
        license="MIT",
        attribution="OpenAI Whisper large-v3-turbo (CTranslate2 conversion)",
        upstream="https://huggingface.co/openai/whisper-large-v3-turbo",
        size_mb=1622,
    ),
    "silero-vad": ModelSpec(
        name="silero-vad",
        repo="deepghs/silero-vad-onnx",
        revision="193243f7d961b15e6de789d3f90cb0ee867e7b62",
        files=("silero_vad.onnx",),
        license="MIT",
        attribution="Silero VAD by Silero Team",
        upstream="https://github.com/snakers4/silero-vad",
        size_mb=2,
    ),
}


def model_path(name: str) -> Path:
    """Folder where a model's files live (may not exist yet)."""
    return models_dir() / name


def is_downloaded(name: str) -> bool:
    """True if the model was downloaded and verified before."""
    return (model_path(name) / ".verified").exists()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _expected_hashes(spec: ModelSpec) -> dict[str, str]:
    from huggingface_hub import HfApi

    info = HfApi().model_info(spec.repo, revision=spec.revision, files_metadata=True)
    out: dict[str, str] = {}
    for s in info.siblings or []:
        if s.rfilename in spec.files and s.lfs is not None:
            out[s.rfilename] = s.lfs.sha256
    return out


def ensure_model(name: str) -> Path:
    """Download (once) and verify a model, returning its local folder.

    Raises KeyError for an unknown model and RuntimeError on a checksum mismatch.
    """
    spec = MODELS[name]
    target = model_path(name)
    if is_downloaded(name):
        return target

    from huggingface_hub import hf_hub_download

    target.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {spec.name} ({spec.size_mb} MB, {spec.license}) from {spec.repo} ...")
    for fname in spec.files:
        hf_hub_download(spec.repo, fname, revision=spec.revision, local_dir=target)

    expected = _expected_hashes(spec)
    for fname, sha in expected.items():
        actual = _sha256(target / fname)
        if actual != sha:
            (target / fname).unlink(missing_ok=True)
            raise RuntimeError(
                f"Checksum mismatch for {name}/{fname}: expected {sha}, got {actual}. "
                "The file was deleted; run the command again to re-download."
            )
    (target / ".verified").write_text(
        json.dumps({"repo": spec.repo, "revision": spec.revision, "sha256": expected}, indent=2)
    )
    return target


def download_progress() -> dict | None:
    """The model download under way, if any: {'name', 'done_mb', 'total_mb'} (for the welcome screen)."""
    for name, spec in MODELS.items():
        folder = model_path(name)
        if not folder.exists() or is_downloaded(name):
            continue
        done = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
        if done:
            return {"name": spec.name, "done_mb": round(done / 2**20), "total_mb": spec.size_mb}
    return None
