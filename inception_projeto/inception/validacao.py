"""Validação de entradas e limpeza de texto externo.

Toda ferramenta valida ANTES de consultar o banco. O erro volta como dado
estruturado (código, campo, mensagem), nunca como exceção crua.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection
from datetime import date, timedelta
from typing import Any

from .dominio import ANO_MAXIMO, ANO_MINIMO, MAX_DIAS_PERIODO


class ErroEntrada(ValueError):
    """Entrada inválida. `codigo` é estável e pode ser usado pelo agente."""

    def __init__(self, codigo: str, mensagem: str, campo: str | None = None) -> None:
        super().__init__(mensagem)
        self.codigo, self.mensagem, self.campo = codigo, mensagem, campo

    def como_dict(self) -> dict[str, Any]:
        return {"codigo": self.codigo, "campo": self.campo, "mensagem": self.mensagem}


def erro_generico(erro: ValueError) -> dict[str, Any]:
    """Erro de validação como dado estruturado, com a mensagem já limpa."""
    if isinstance(erro, ErroEntrada):
        return erro.como_dict()
    return {"codigo": "entrada_invalida", "campo": None,
            "mensagem": limpar(str(erro), 200)}


def data_iso(valor: object, campo: str) -> date:
    """Só aceita YYYY-MM-DD, entre os anos permitidos."""
    if not isinstance(valor, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor.strip()):
        raise ErroEntrada("data_invalida", f"use o formato AAAA-MM-DD ({valor!r})", campo)
    try:
        dia = date.fromisoformat(valor.strip())
    except ValueError:
        raise ErroEntrada("data_invalida", f"data inexistente: {valor}", campo) from None
    if not ANO_MINIMO <= dia.year <= ANO_MAXIMO:
        raise ErroEntrada("data_fora_do_limite",
                          f"o ano deve ficar entre {ANO_MINIMO} e {ANO_MAXIMO}", campo)
    return dia


def mes_aaaa_mm(valor: object, campo: str) -> str:
    if not isinstance(valor, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", valor.strip()):
        raise ErroEntrada("mes_invalido", f"use o formato AAAA-MM ({valor!r})", campo)
    data_iso(f"{valor.strip()}-01", campo)  # confere os limites de ano
    return valor.strip()


def periodo(inicio: object, fim: object) -> tuple[date, date]:
    d1, d2 = data_iso(inicio, "inicio"), data_iso(fim, "fim")
    if d1 > d2:
        raise ErroEntrada("periodo_invalido", "inicio depois do fim", "inicio")
    if (d2 - d1) > timedelta(days=MAX_DIAS_PERIODO):
        raise ErroEntrada("periodo_longo_demais",
                          f"máximo de {MAX_DIAS_PERIODO} dias por consulta", "fim")
    return d1, d2


def inteiro(valor: object, campo: str, minimo: int, maximo: int) -> int:
    ok = isinstance(valor, int) and not isinstance(valor, bool)
    if isinstance(valor, float) and valor.is_integer():  # LLMs enviam 15.0
        valor, ok = int(valor), True
    if not ok:
        raise ErroEntrada("numero_invalido", f"{campo} deve ser inteiro", campo)
    assert isinstance(valor, int)
    if not minimo <= valor <= maximo:
        raise ErroEntrada("fora_do_intervalo",
                          f"{campo} deve ficar entre {minimo} e {maximo}", campo)
    return valor


def numero(valor: object, campo: str, minimo: float, maximo: float) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ErroEntrada("numero_invalido", f"{campo} deve ser um número", campo)
    if not minimo <= valor <= maximo:
        raise ErroEntrada("fora_do_intervalo",
                          f"{campo} deve ficar entre {minimo} e {maximo}", campo)
    return float(valor)


def escolha(valor: object, campo: str, validos: Collection[str]) -> str:
    if not isinstance(valor, str) or valor not in validos:
        raise ErroEntrada("valor_nao_permitido",
                          f"{campo} deve ser um de {sorted(validos)}", campo)
    return valor


def texto_busca(valor: object, campo: str) -> str:
    if not isinstance(valor, str) or not 2 <= len(valor.strip()) <= 50:
        raise ErroEntrada("texto_invalido", f"{campo} deve ter de 2 a 50 caracteres", campo)
    return limpar(valor, 50)


def limpar(texto: object, limite: int | None = 120) -> str:
    """Neutraliza texto externo: sem caracteres de controle, sem quebras de linha
    e sem sinais que imitem marcação. Descrições de extrato são DADOS."""
    bruto = unicodedata.normalize("NFKC", str(texto or ""))
    bruto = "".join(" " if c in "\n\r\t" else c for c in bruto
                    if unicodedata.category(c) not in ("Cc", "Cf", "Cs") or c in "\n\r\t")
    bruto = " ".join(bruto.replace("<", "‹").replace(">", "›").split())
    if limite is not None and len(bruto) > limite:
        bruto = bruto[: limite - 1] + "…"
    return bruto
