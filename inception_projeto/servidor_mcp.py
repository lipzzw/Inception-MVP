"""Servidor MCP (stdio). Instale: pip install "mcp<2"

Uso: python servidor_mcp.py inception.db [diario|habitos|planejador]
"""
from __future__ import annotations

import sys

from mcp.server.fastmcp import FastMCP

from inception.agentes import AGENTES
from inception.analises import Analises
from inception.ferramentas import NOMES


def criar_servidor(caminho_db: str, agente: str | None = None) -> FastMCP:
    servidor = FastMCP("inception")
    analises = Analises(caminho_db)
    for nome in AGENTES[agente].ferramentas if agente else NOMES:
        servidor.add_tool(getattr(analises, nome))
    return servidor


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    criar_servidor(*sys.argv[1:3]).run()
