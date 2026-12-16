"""Catálogo único de ferramentas, para tool calling e MCP. Somente leitura."""
from __future__ import annotations

import inspect
import types
from typing import Any, Union, get_args, get_origin, get_type_hints

from .analises import Analises

NOMES = (
    "resumo_periodo", "gastos_por_categoria", "buscar_lancamentos",
    "comparar_meses", "vencimentos", "detectar_anomalias", "baseline_categoria",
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


def _erro(codigo: str, mensagem: str) -> dict[str, Any]:
    return {"ok": False, "erro": {"codigo": codigo, "campo": None, "mensagem": mensagem}}


def executar(analises: Analises, nome: str, argumentos: dict[str, Any]) -> dict[str, Any]:
    """Despacha uma chamada do modelo. Todo erro volta como dado estruturado,
    sem traceback, caminho de arquivo ou detalhe interno."""
    if nome not in NOMES:
        return _erro("ferramenta_desconhecida", f"ferramenta inexistente: {nome[:40]}")
    if not isinstance(argumentos, dict):
        return _erro("argumentos_invalidos", "os argumentos devem ser um objeto")
    funcao = getattr(analises, nome)
    permitidos = set(inspect.signature(funcao).parameters)
    extras = sorted(set(argumentos) - permitidos)
    if extras:
        return _erro("argumentos_invalidos", f"parâmetros desconhecidos: {extras}")
    try:
        resultado: dict[str, Any] = funcao(**argumentos)
        return resultado
    except TypeError:  # parâmetro obrigatório ausente
        return _erro("argumentos_invalidos",
                     f"faltam parâmetros obrigatórios; use {sorted(permitidos)}")
    except Exception:  # sqlite3.Error etc.: nada interno vaza para o modelo
        return _erro("erro_interno", "falha ao consultar o banco; tente novamente")
