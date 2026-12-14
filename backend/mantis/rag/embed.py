"""Text embeddings, computed locally (no API key, no per-call cost).

BAAI/bge-small-en-v1.5 turns text into 384 numbers that capture meaning, so
"scan of my knee" lands near "MRI LOWER EXT JOINT WO CONT". The model (~130 MB)
downloads on first use, or is baked into the Docker image at build time.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384


class Embedder(Protocol):
    def passages(self, texts: list[str]) -> list[list[float]]: ...
    def query(self, text: str) -> list[float]: ...


class FastEmbedder:
    def __init__(self, model_name: str = MODEL_NAME):
        from fastembed import TextEmbedding  # imported lazily: slow to load

        self._model = TextEmbedding(model_name=model_name)

    def passages(self, texts: list[str], batch_size: int = 256) -> list[list[float]]:
        return [v.tolist() for v in self._model.passage_embed(texts, batch_size=batch_size)]

    def query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed([text]))).tolist()


_default: Embedder | None = None


def default_embedder() -> Embedder:
    global _default
    if _default is None:
        _default = FastEmbedder()
    return _default


def to_pgvector(values: Iterable[float]) -> str:
    """pgvector's text format: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"
