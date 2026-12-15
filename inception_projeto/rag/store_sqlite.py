"""SQLite + NumPy. Busca exata, adequada até dezenas de milhares por usuário."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .interfaces import Memory, Vector, VectorStore

_CAMPOS = ("id", "user_id", "content", "category", "agent", "importance",
           "created_at", "updated_at", "expires_at", "content_hash",
           "embedding_model", "embedding_dim", "source_key")
_DATAS = ("created_at", "updated_at", "expires_at")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _memory(row: sqlite3.Row) -> Memory:
    data = {c: row[c] for c in _CAMPOS}
    for c in _DATAS:
        data[c] = datetime.fromisoformat(data[c].replace("Z", "+00:00"))
    return Memory(**data)


class SQLiteVectorStore(VectorStore):
    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        schema = Path(__file__).with_name("rag_schema.sql").read_text("utf-8")
        with self._connect() as con:
            con.executescript(schema)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=10)) as con:
            con.row_factory = sqlite3.Row
            with con:
                yield con

    def upsert(self, memory: Memory, vector: Vector) -> None:
        values: list[Any] = [
            _iso(getattr(memory, c)) if c in _DATAS else getattr(memory, c)
            for c in _CAMPOS]
        columns = (*_CAMPOS, "embedding")
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns[1:])
        with self._connect() as con:
            con.execute(
                f"INSERT INTO rag_memories ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' * len(columns))}) "
                f"ON CONFLICT (id) DO UPDATE SET {updates}",
                [*values, vector.astype("<f4").tobytes()])

    def search(self, user_id: str, vector: Vector, model: str, now: datetime,
               categories: Sequence[str] | None = None,
               agents: Sequence[str] | None = None,
               limit: int = 50) -> list[tuple[Memory, float]]:
        where = ["user_id = ?", "embedding_model = ?", "embedding_dim = ?",
                 "expires_at > ?"]
        params: list[Any] = [user_id, model, len(vector), _iso(now)]
        for column, options in (("category", categories), ("agent", agents)):
            if options:
                where.append(f"{column} IN ({', '.join('?' * len(options))})")
                params.extend(options)
        with self._connect() as con:
            rows = con.execute(
                f"SELECT * FROM rag_memories WHERE {' AND '.join(where)}",
                params).fetchall()
        if not rows:
            return []
        matrix = np.frombuffer(b"".join(r["embedding"] for r in rows),
                               dtype="<f4").reshape(len(rows), len(vector))
        scores = matrix @ vector  # vetores normalizados: produto = cosseno
        best = np.argsort(-scores)[:limit]
        return [(_memory(rows[i]), float(scores[i])) for i in best]

    def find(self, user_id: str, *, memory_id: str | None = None,
             content_hash: str | None = None,
             source_key: str | None = None) -> Memory | None:
        for column, value in (("id", memory_id), ("content_hash", content_hash),
                              ("source_key", source_key)):
            if value is not None:
                with self._connect() as con:
                    row = con.execute(
                        f"SELECT * FROM rag_memories WHERE user_id = ? AND {column} = ?",
                        (user_id, value)).fetchone()
                return _memory(row) if row else None
        raise ValueError("informe um critério de busca")

    def list_memories(self, user_id: str | None = None) -> list[Memory]:
        clause, params = ("WHERE user_id = ?", (user_id,)) if user_id else ("", ())
        with self._connect() as con:
            return [_memory(r) for r in con.execute(
                f"SELECT * FROM rag_memories {clause} ORDER BY updated_at DESC", params)]

    def delete(self, user_id: str, memory_id: str) -> bool:
        with self._connect() as con:
            return con.execute("DELETE FROM rag_memories WHERE user_id = ? AND id = ?",
                               (user_id, memory_id)).rowcount == 1

    def delete_expired(self, now: datetime) -> int:
        with self._connect() as con:
            return con.execute("DELETE FROM rag_memories WHERE expires_at <= ?",
                               (_iso(now),)).rowcount
