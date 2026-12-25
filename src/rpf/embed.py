"""Local text vectors from small, non-generative models that run on the processor.

sentence:       English only. Used for grouping, since statements are always in English, and for English material.
sentence-multi: about 50 languages. Used to order material in other languages.

The files are downloaded the first time they are needed. Version and checksums are fixed, so everyone gets the files
that were tested. They are compressed (8 bit) forms of the original models: four times as fast and as good here.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import httpx
import numpy as np

from rpf import paths

log = logging.getLogger("rpf")
Kind = Literal["sentence", "sentence-multi"]


@dataclass(frozen=True)
class Source:
    name: str  # the original model
    repo: str
    version: str
    model: str  # SHA-256 of the two files
    tokenizer: str
    first: bool  # the first vector stands for the whole text, otherwise the mean of all of them does
    size_mb: int


MODELS: dict[Kind, Source] = {
    "sentence": Source(
        "BAAI/bge-small-en-v1.5", "Xenova/bge-small-en-v1.5", "ea104dacec62c0de699686887e3f920caeb4f3e3",
        "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66", True, 35,
    ),
    "sentence-multi": Source(
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "Xenova/paraphrase-multilingual-MiniLM-L12-v2", "2c4055b12046f11709e9df2c122e59ffbdc2f900",
        "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc",
        "b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441", False, 135,
    ),
}  # fmt: skip
MAX_TOKENS = 256
# One text per core was three times as fast as one batch spread over all cores.
WORKERS = min(os.cpu_count() or 2, 8)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def unit(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.clip(norms, 1e-9, None)).astype(np.float32)


class ModelUnavailable(Exception):
    """The files could not be downloaded, or the model could not start on this computer."""

    def __init__(self, reason: Literal["download", "start"], name: str, error: Exception):
        super().__init__(f"{name}, {reason}: {type(error).__name__}: {error}")
        self.reason = reason


def _files(source: Source) -> dict[Path, tuple[str, str]]:
    """Where each file is kept -> where it comes from and its checksum."""
    folder = paths.home() / "models" / f"{source.name.split('/')[1]}-{source.version[:8]}"
    return {
        folder / "model.onnx": ("onnx/model_quantized.onnx", source.model),
        folder / "tokenizer.json": ("tokenizer.json", source.tokenizer),
    }


def _client() -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=30, transport=httpx.HTTPTransport(retries=2))


def _download(source: Source) -> None:
    with _client() as client:
        for target, (name, checksum) in _files(source).items():
            if target.exists():
                continue
            paths.private_dir(target.parent.parent)
            paths.private_dir(target.parent)
            part, digest = target.with_suffix(".part"), hashlib.sha256()
            url = f"https://huggingface.co/{source.repo}/resolve/{source.version}/{name}"
            with client.stream("GET", url) as reply, part.open("wb") as out:
                reply.raise_for_status()
                for piece in reply.iter_bytes():
                    digest.update(piece)
                    out.write(piece)
            if digest.hexdigest() != checksum:
                part.unlink()
                raise ValueError(f"{name} is not the expected file")
            part.replace(target)


class SentenceModel:
    """Vectors that are close when texts mean the same. Each one depends on its own text only."""

    def __init__(self, kind: Kind):
        source = MODELS[kind]
        self.name, self._first = source.name, source.first
        try:
            import onnxruntime
            from tokenizers import Tokenizer
        except ImportError as exc:
            # On Windows the Visual C++ runtime can be missing.
            raise ModelUnavailable("start", self.name, exc) from exc
        try:
            _download(source)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            raise ModelUnavailable("download", self.name, exc) from exc
        model, tokenizer = _files(source)
        try:
            onnxruntime.disable_telemetry_events()
            self._tokens = Tokenizer.from_file(str(tokenizer))
            self._tokens.no_padding()
            self._tokens.enable_truncation(MAX_TOKENS)
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 1
            self._session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        except Exception as exc:
            # A damaged file is fetched again next time.
            model.unlink(missing_ok=True)
            tokenizer.unlink(missing_ok=True)
            raise ModelUnavailable("start", self.name, exc) from exc

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        with ThreadPoolExecutor(min(WORKERS, len(texts))) as pool:
            return unit(np.array(list(pool.map(self._vector, texts))))

    def _vector(self, text: str) -> np.ndarray:
        ids = np.array([self._tokens.encode(text).ids], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
        states = self._session.run(None, feed)[0][0]
        return states[0] if self._first else states.mean(0)


class HashEmbedder:
    """Word overlap instead of meaning. The fallback when no model can be downloaded, and for tests."""

    name = "word-overlap"
    _SKIP = frozenset(
        re.findall(
            r"\w+",
            "the a an and or to of in on for with is are was be it that this as at by from not no do i we they you "
            "och att det en ett i på för med är som av den till inte har vi de",
        )
    )

    def __init__(self, size: int = 1024):
        self.size = size

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.size), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                if word in self._SKIP or len(word) < 2:
                    continue
                for piece in {word, word[:5]}:
                    digest = int.from_bytes(hashlib.blake2b(piece.encode(), digest_size=6).digest(), "big")
                    out[row, digest % self.size] += 1.0 if digest >> 40 & 1 else -1.0
        return unit(out)


_cache: dict[str, Embedder] = {}
_lock = threading.Lock()


def get_embedder(kind: Kind) -> Embedder:
    """The model for this use. Downloads it the first time. Raises ModelUnavailable."""
    with _lock:
        if kind not in _cache:
            _cache[kind] = SentenceModel(kind)
        return _cache[kind]


def is_downloaded(kind: Kind) -> bool:
    return all(path.exists() for path in _files(MODELS[kind]))
