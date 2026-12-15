"""Geração de IDs determinísticos para evitar duplicidade."""
from __future__ import annotations

import hashlib
import json


def gerar_id(*partes: object) -> str:
    """Mesmas partes geram sempre o mesmo ID (SHA-256 truncado)."""
    base = json.dumps([str(p) for p in partes], ensure_ascii=False)
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]
