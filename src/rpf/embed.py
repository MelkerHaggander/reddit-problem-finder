"""Local text vectors. Small non-generative models from fastembed that run on the processor.

sentence:       English only. Used for grouping, since statements are always in English, and for English material.
sentence-multi: about 50 languages. Used to order material in other languages.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from typing import Literal, Protocol

import numpy as np

from rpf import paths

log = logging.getLogger("rpf")
Kind = Literal["sentence", "sentence-multi"]

MODELS: dict[Kind, tuple[str, int]] = {  # kind -> (model, download size in MB)
    "sentence": ("BAAI/bge-small-en-v1.5", 67),
    "sentence-multi": ("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", 220),
}
# Larger batches and more parallel callers were slower on four cores.
BATCH = 32


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


def unit(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.clip(norms, 1e-9, None)).astype(np.float32)


class ModelUnavailable(Exception):
    """The model files could not be downloaded or opened."""


class FastEmbedder:
    def __init__(self, kind: Kind, download: bool = True):
        self.name = MODELS[kind][0]
        try:
            from fastembed import TextEmbedding
            from loguru import logger

            # It writes its own lines about downloads to the terminal. Failures are reported below instead.
            logger.disable("fastembed")
            folder = str(paths.private_dir(paths.home() / "models"))
            self._model = TextEmbedding(self.name, cache_dir=folder, local_files_only=not download)
        except Exception as exc:
            raise ModelUnavailable(f"{self.name}: {type(exc).__name__}: {exc}") from exc

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        # Empty strings make some tokenizers fail.
        return unit(np.array(list(self._model.embed([t or " " for t in texts], batch_size=BATCH))))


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
            _cache[kind] = FastEmbedder(kind)
        return _cache[kind]


def is_downloaded(kind: Kind) -> bool:
    """Whether the model can be opened without the internet."""
    try:
        embedder = FastEmbedder(kind, download=False)
    except ModelUnavailable:
        return False
    with _lock:
        _cache.setdefault(kind, embedder)
    return True
