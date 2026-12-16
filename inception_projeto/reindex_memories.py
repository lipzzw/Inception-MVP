"""Recalcula os embeddings após trocar de modelo (configure o .env antes).

Uso: python reindex_memories.py inception.db [--sim]
"""
from __future__ import annotations

import sys

from rag.config import build_manager, load_env

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    load_env()
    manager = build_manager(sys.argv[1])
    pendentes = len(manager.outdated(all_users=True))
    print(f"{pendentes} memória(s) para {manager.embedder.model} "
          f"({manager.embedder.dim} dimensões).")
    if pendentes and ("--sim" in sys.argv or input("Reindexar? (sim/não): ") == "sim"):
        print(f"Reindexadas: {manager.reindex()}")
