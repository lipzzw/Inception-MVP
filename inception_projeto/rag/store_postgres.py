"""PostgreSQL + pgvector. pip install "psycopg[binary]"

Mesmo contrato do SQLite; o MemoryManager não muda.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .interfaces import Memory, Vector, VectorStore

_CAMPOS = ("id", "user_id", "content", "category", "agent", "importance",
           "created_at", "updated_at", "expires_at", "content_hash",
           "embedding_model", "embedding_dim", "source_key")


def _literal(vector: Vector) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in vector.tolist()) + "]"


class PgVectorStore(VectorStore):
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        schema = Path(__file__).with_name("rag_schema_postgres.sql").read_text("utf-8")
        with self._open() as con:
            con.execute(schema)

    def _open(self) -> Any:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self._dsn, row_factory=dict_row)

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._open() as con:
            rows: list[dict[str, Any]] = con.execute(sql, params).fetchall()
            return rows

    @staticmethod
    def _memory(row: dict[str, Any]) -> Memory:
        return Memory(**{c: row[c] for c in _CAMPOS})

    def upsert(self, memory: Memory, vector: Vector) -> None:
        columns = (*_CAMPOS, "embedding")
        marks = ", ".join(["%s"] * len(_CAMPOS) + ["%s::vector"])
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns[1:])
        with self._open() as con:
            con.execute(
                f"INSERT INTO rag_memories ({', '.join(columns)}) VALUES ({marks}) "
                f"ON CONFLICT (id) DO UPDATE SET {updates}",
                [*(getattr(memory, c) for c in _CAMPOS), _literal(vector)])

    def search(self, user_id: str, vector: Vector, model: str, now: datetime,
               categories: Sequence[str] | None = None,
               agents: Sequence[str] | None = None,
               limit: int = 50) -> list[tuple[Memory, float]]:
        dim = int(len(vector))
        distance = f"(embedding::vector({dim})) <=> %s::vector({dim})"
        where = ["user_id = %s", "embedding_model = %s", "embedding_dim = %s",
                 "expires_at > %s"]
        params: list[Any] = [_literal(vector), user_id, model, dim, now]
        for column, options in (("category", categories), ("agent", agents)):
            if options:
                where.append(f"{column} = ANY(%s)")
                params.append(list(options))
        params += [_literal(vector), limit]
        rows = self._query(
            f"SELECT *, 1 - ({distance}) AS similarity FROM rag_memories "
            f"WHERE {' AND '.join(where)} ORDER BY {distance} LIMIT %s", params)
        return [(self._memory(r), float(r["similarity"])) for r in rows]

    def find(self, user_id: str, *, memory_id: str | None = None,
             content_hash: str | None = None,
             source_key: str | None = None) -> Memory | None:
        for column, value in (("id", memory_id), ("content_hash", content_hash),
                              ("source_key", source_key)):
            if value is not None:
                rows = self._query(
                    f"SELECT * FROM rag_memories WHERE user_id = %s AND {column} = %s",
                    (user_id, value))
                return self._memory(rows[0]) if rows else None
        raise ValueError("informe um critério de busca")

    def list_memories(self, user_id: str | None = None) -> list[Memory]:
        clause, params = ("WHERE user_id = %s", [user_id]) if user_id else ("", [])
        return [self._memory(r) for r in self._query(
            f"SELECT * FROM rag_memories {clause} ORDER BY updated_at DESC", params)]

    def delete(self, user_id: str, memory_id: str) -> bool:
        return bool(self._query(
            "DELETE FROM rag_memories WHERE user_id = %s AND id = %s RETURNING id",
            (user_id, memory_id)))

    def delete_expired(self, now: datetime) -> int:
        return len(self._query(
            "DELETE FROM rag_memories WHERE expires_at <= %s RETURNING id", (now,)))
