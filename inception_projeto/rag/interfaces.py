"""Contratos. O MemoryManager só conhece o que está neste arquivo."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from numpy.typing import NDArray

Vector = NDArray[np.float32]

CATEGORIAS = ("preference", "spending_rationale", "goal_context",
              "behavioral_pattern", "weekly_summary")
AGENTES = ("planejador", "habitos", "diario", "global")


@dataclass
class Memory:
    id: str
    user_id: str
    content: str
    category: str
    agent: str
    importance: int            # 1 a 5
    created_at: datetime       # sempre em UTC
    updated_at: datetime
    expires_at: datetime
    content_hash: str
    embedding_model: str
    embedding_dim: int
    source_key: str | None = None  # chave idempotente (ex.: "weekly:2026-W50")


class EmbeddingProvider(ABC):
    """Gera vetores normalizados (norma 1)."""

    model: str
    dim: int

    @abstractmethod
    def embed_documents(self, texts: Sequence[str]) -> list[Vector]: ...

    @abstractmethod
    def embed_query(self, text: str) -> Vector: ...


class VectorStore(ABC):
    """Armazenamento e busca por cosseno. Toda operação é isolada por usuário."""

    @abstractmethod
    def upsert(self, memory: Memory, vector: Vector) -> None:
        """Insere ou substitui pelo id."""

    @abstractmethod
    def search(self, user_id: str, vector: Vector, model: str, now: datetime,
               categories: Sequence[str] | None = None,
               agents: Sequence[str] | None = None,
               limit: int = 50) -> list[tuple[Memory, float]]:
        """Memórias NÃO expiradas do mesmo modelo, por similaridade."""

    @abstractmethod
    def find(self, user_id: str, *, memory_id: str | None = None,
             content_hash: str | None = None,
             source_key: str | None = None) -> Memory | None: ...

    @abstractmethod
    def list_memories(self, user_id: str | None = None) -> list[Memory]:
        """Sem user_id, lista todos (só para manutenção/reindexação)."""

    @abstractmethod
    def delete(self, user_id: str, memory_id: str) -> bool: ...

    @abstractmethod
    def delete_expired(self, now: datetime) -> int: ...
