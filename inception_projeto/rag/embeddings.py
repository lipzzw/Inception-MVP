"""Adaptadores de embeddings. Trocar de modelo = trocar de classe na config."""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

import numpy as np

from .interfaces import EmbeddingProvider, Vector

T = TypeVar("T")


def normalize(values: Sequence[float], dim: int) -> Vector:
    vector = np.asarray(values, dtype=np.float32)
    if vector.shape != (dim,):
        raise ValueError(f"esperava {dim} dimensões e recebi {vector.shape}")
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("embedding inválido")
    return vector / norm


def _retry(call: Callable[[], T], attempts: int = 3) -> T:
    for attempt in range(attempts):
        try:
            return call()
        except Exception as error:
            code = getattr(error, "code", None)
            transient = code in (429, 500, 502, 503, 504) or isinstance(
                error, (TimeoutError, ConnectionError))
            if not transient or attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("inalcançável")


class GeminiEmbeddingProvider(EmbeddingProvider):
    """gemini-embedding-2: a tarefa vai no texto (não existe task_type)."""

    def __init__(self, model: str = "gemini-embedding-2", dim: int = 768,
                 client: Any = None) -> None:
        if client is None:
            from google import genai
            client = genai.Client()  # lê GEMINI_API_KEY
        self.model, self.dim, self._client = model, dim, client

    def _embed(self, text: str) -> Vector:
        # Um texto por chamada: uma lista poderia virar um único vetor agregado.
        result = _retry(lambda: self._client.models.embed_content(
            model=self.model, contents=text,
            config={"output_dimensionality": self.dim}))
        return normalize(result.embeddings[0].values, self.dim)

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]:
        return [self._embed(f"title: none | text: {t}") for t in texts]

    def embed_query(self, text: str) -> Vector:
        return self._embed(f"task: search result | query: {text}")


class OpenAICompatibleEmbeddingProvider(EmbeddingProvider):
    """Ollama, vLLM ou outro servidor com POST {base_url}/embeddings.

    nomic-embed-text: prefixos "search_document: " e "search_query: ".
    BAAI/bge-m3: sem prefixos, dim=1024.
    """

    def __init__(self, base_url: str, model: str, dim: int, api_key: str = "",
                 document_prefix: str = "", query_prefix: str = "") -> None:
        self.model, self.dim = model, dim
        self._url = base_url.rstrip("/") + "/embeddings"
        self._key = api_key
        self._doc, self._query = document_prefix, query_prefix

    def _post(self, texts: list[str]) -> list[Vector]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        request = urllib.request.Request(
            self._url, json.dumps({"model": self.model, "input": texts}).encode(),
            headers)

        def call() -> Any:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)

        data = sorted(_retry(call)["data"], key=lambda item: item["index"])
        return [normalize(item["embedding"], self.dim) for item in data]

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]:
        return self._post([self._doc + t for t in texts]) if texts else []

    def embed_query(self, text: str) -> Vector:
        return self._post([self._query + text])[0]


class HashEmbeddingProvider(EmbeddingProvider):
    """SÓ PARA TESTES: saco de palavras, offline e determinístico."""

    def __init__(self, dim: int = 256, model: str = "hash-test") -> None:
        self.model, self.dim = model, dim

    def _embed(self, text: str) -> Vector:
        plain = unicodedata.normalize("NFKD", text.casefold())
        plain = "".join(c for c in plain if not unicodedata.combining(c))
        values = [0.0] * self.dim
        for word in re.findall(r"\w+", plain):
            digest = hashlib.sha256(word.encode()).digest()
            values[int.from_bytes(digest[:4], "big") % self.dim] += 1.0
        return normalize(values, self.dim)

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> Vector:
        return self._embed(text)
