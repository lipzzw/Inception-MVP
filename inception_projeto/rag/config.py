"""Monta o MemoryManager a partir do ambiente ou de um arquivo .env."""
from __future__ import annotations

import os
from pathlib import Path

from .embeddings import GeminiEmbeddingProvider, OpenAICompatibleEmbeddingProvider
from .interfaces import EmbeddingProvider, VectorStore
from .manager import MemoryManager, RagSettings
from .store_sqlite import SQLiteVectorStore


def load_env(path: str | Path = ".env") -> None:
    """Variáveis já definidas no sistema têm prioridade sobre o .env."""
    file = Path(path)
    if file.is_file():
        for line in file.read_text("utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def build_manager(db_path: str | Path) -> MemoryManager:
    env = os.environ.get
    embedder: EmbeddingProvider
    provider = env("RAG_EMBEDDINGS", "gemini")
    if provider == "gemini":
        embedder = GeminiEmbeddingProvider(
            env("RAG_EMBED_MODEL", "gemini-embedding-2"),
            int(env("RAG_EMBED_DIM", "768")))
    elif provider == "openai":
        embedder = OpenAICompatibleEmbeddingProvider(
            env("RAG_EMBED_BASE_URL", "http://localhost:11434/v1"),
            env("RAG_EMBED_MODEL", "nomic-embed-text"),
            int(env("RAG_EMBED_DIM", "768")), env("RAG_EMBED_API_KEY", ""),
            env("RAG_DOC_PREFIX", ""), env("RAG_QUERY_PREFIX", ""))
    else:
        raise ValueError(f"RAG_EMBEDDINGS desconhecido: {provider}")

    store: VectorStore
    if env("RAG_STORE", "sqlite") == "postgres":
        from .store_postgres import PgVectorStore
        store = PgVectorStore(os.environ["DATABASE_URL"])
    else:
        store = SQLiteVectorStore(db_path)

    settings = RagSettings(
        dedup_threshold=float(env("RAG_DEDUP_THRESHOLD", "0.88")),
        min_similarity=float(env("RAG_MIN_SIMILARITY", "0.30")))
    return MemoryManager(store, embedder, env("RAG_USER_ID", "local"), settings)
