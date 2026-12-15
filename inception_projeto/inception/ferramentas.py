"""Catálogo único de ferramentas, para tool calling e MCP. Somente leitura."""
from __future__ import annotations

import inspect
import types
from typing import Any, Union, get_args, get_origin, get_type_hints

from .analises import Analises

NOMES = (
    "resumo_periodo", "gastos_por_categoria", "buscar_lancamentos",
    "comparar_meses", "vencimentos", "detectar_anomalias",
    "detectar_assinaturas", "parcelas_em_aberto", "detectar_emprestimos",
    "calcular_sobra", "simular_orcamento", "panorama",
)

_TIPOS = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _schema_tipo(tipo: Any) -> dict[str, Any]:
    if get_origin(tipo) in (Union, types.UnionType):  # "X | None"
        tipo = next(a for a in get_args(tipo) if a is not type(None))
    if get_origin(tipo) is dict:
        return {"type": "object",
                "additionalProperties": _schema_tipo(get_args(tipo)[1])}
    return {"type": _TIPOS[tipo]}


def definicoes(nomes: tuple[str, ...] = NOMES) -> list[dict[str, Any]]:
    """Gera os schemas a partir das assinaturas, sem duplicar manualmente."""
    saida = []
    for nome in nomes:
        funcao = getattr(Analises, nome)
        dicas = get_type_hints(funcao)
        parametros = list(inspect.signature(funcao).parameters.values())[1:]
        saida.append({
            "name": nome,
            "description": inspect.getdoc(funcao),
            "input_schema": {
                "type": "object",
                "properties": {p.name: _schema_tipo(dicas[p.name]) for p in parametros},
                "required": [p.name for p in parametros if p.default is p.empty],
                "additionalProperties": False,
            },
        })
    return saida


def executar(analises: Analises, nome: str, argumentos: dict[str, Any]) -> Any:
    """Despacha uma chamada do modelo. Erros voltam como dado, para ele corrigir."""
    if nome not in NOMES:
        return {"erro": f"ferramenta desconhecida: {nome}"}
    try:
        return getattr(analises, nome)(**argumentos)
    except (TypeError, ValueError) as erro:
        return {"erro": str(erro)}
