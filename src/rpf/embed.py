"""Shared embedding utility (filter level 3 + clustering).

Local sentence-transformers = free (spec section 4). Embeddings for the
candidate set are cached on disk (npy + id parquet) so the clustering step
reuses what the semantic filter computed instead of re-embedding.

Deviation flagged per spec rule 2: seed similarity uses plain numpy cosine
instead of faiss — at V1 scale (<=200k candidates x ~20 seeds) a chunked
matrix product is faster than building a faiss index, and it removes a
Windows-fragile dependency. Swap in faiss if the seed set grows large.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl
import structlog

log = structlog.get_logger()


class Embedder:
    def __init__(self, model_name: str, batch_size: int = 256):
        self.model_name = model_name
        self.batch_size = batch_size
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as e:
                raise ImportError(
                    "sentence-transformers is required for the semantic filter and "
                    "clustering. Install with: pip install -e .[ml]"
                ) from e
            log.info("loading_embedding_model", model=self.model_name)
            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed(self, texts: list[str]) -> np.ndarray:
        """Return L2-normalized float32 embeddings, shape (n, dim)."""
        model = self._load()
        emb = model.encode(
            texts,
            batch_size=self.batch_size,
            show_progress_bar=len(texts) > 1000,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return np.asarray(emb, dtype=np.float32)


def save_embeddings(ids: list[str], emb: np.ndarray, npy_path: Path, ids_path: Path) -> None:
    npy_path.parent.mkdir(parents=True, exist_ok=True)
    np.save(npy_path, emb)
    pl.DataFrame({"id": ids}).write_parquet(ids_path)


def load_embeddings(npy_path: Path, ids_path: Path) -> tuple[list[str], np.ndarray] | None:
    if not (npy_path.exists() and ids_path.exists()):
        return None
    ids = pl.read_parquet(ids_path).get_column("id").to_list()
    emb = np.load(npy_path)
    if len(ids) != emb.shape[0]:
        return None
    return ids, emb


def max_cosine_vs_seeds(emb: np.ndarray, seed_emb: np.ndarray, chunk: int = 50_000) -> np.ndarray:
    """Max cosine similarity of each row vs the seed set (all inputs normalized)."""
    out = np.empty(emb.shape[0], dtype=np.float32)
    for start in range(0, emb.shape[0], chunk):
        block = emb[start : start + chunk]
        out[start : start + chunk] = (block @ seed_emb.T).max(axis=1)
    return out
