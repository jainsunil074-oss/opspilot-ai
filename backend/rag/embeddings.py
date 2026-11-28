"""Embedding providers.

`OpenAIEmbedder` uses any OpenAI-compatible endpoint (OpenAI, OpenRouter...). `HashingEmbedder` is
an offline lexical fallback (feature hashing of word uni/bi-grams) so RAG keeps working with no
API key. Vectors from different models are never compared: each chunk records its model.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from typing import Protocol

from backend.core.config import Settings
from database.models import EMBEDDING_DIM

_TOKEN = re.compile(r"[a-z0-9][a-z0-9_.-]{1,40}")
_STOP = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "with",
        "by",
        "at",
        "from",
        "this",
        "that",
        "it",
        "as",
        "if",
        "then",
        "than",
        "into",
        "via",
        "not",
        "no",
    }
)


class Embedder(Protocol):
    model_name: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedder:
    model_name = "hashing-v1"

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim

    def _vector(self, text: str) -> list[float]:
        tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
        features = tokens + [f"{a} {b}" for a, b in itertools.pairwise(tokens)]
        vec = [0.0] * self.dim
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[bucket] += sign * (1.0 + math.log1p(len(feature) / 8))
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class OpenAIEmbedder:
    def __init__(self, settings: Settings) -> None:
        from langchain_openai import OpenAIEmbeddings
        from pydantic import SecretStr

        self.model_name = settings.embedding_model
        self._client = OpenAIEmbeddings(
            model=settings.embedding_model,
            openai_api_key=SecretStr(settings.openai_api_key or ""),
            openai_api_base=settings.openai_base_url,
            # Send raw strings (not tiktoken ids): required by gateways such as OpenRouter.
            check_embedding_ctx_length=False,
            request_timeout=settings.llm_timeout_seconds,
            max_retries=2,
        )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = self._client.embed_documents(texts)
        _check_dim(vectors)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        vector = self._client.embed_query(text)
        _check_dim([vector])
        return vector


def _check_dim(vectors: list[list[float]]) -> None:
    if vectors and len(vectors[0]) != EMBEDDING_DIM:
        raise ValueError(
            f"Embedding model returned {len(vectors[0])} dims; the database expects {EMBEDDING_DIM}"
        )


def get_embedder(settings: Settings) -> Embedder:
    return OpenAIEmbedder(settings) if settings.llm_enabled else HashingEmbedder()
