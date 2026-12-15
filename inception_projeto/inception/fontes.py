"""Adaptadores: traduzem cada fonte para os nomes de campo canônicos."""
from __future__ import annotations

import csv
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .conversores import ErroValidacao

CAMPOS_CANONICOS = (
    "data", "descricao", "valor", "conta_ou_cartao", "tipo_conta", "tipo",
    "natureza", "data_vencimento", "numero_parcela", "total_parcelas",
    "estabelecimento", "categoria", "id_externo",
)


@dataclass(frozen=True)
class PerfilFonte:
    """Descreve como uma fonte nomeia e formata os dados.

    mapa:   campo canônico -> nome da coluna/chave na fonte.
    fixos:  valores constantes da fonte (ex.: nome do cartão).
    """

    nome: str
    mapa: Mapping[str, str] = field(default_factory=dict)
    fixos: Mapping[str, Any] = field(default_factory=dict)
    separador_decimal: str = ","

    def adaptar(self, bruto: Mapping[str, Any]) -> dict[str, Any]:
        """Devolve o registro com chaves canônicas; texto vazio vira None."""
        if not isinstance(bruto, Mapping):
            raise ErroValidacao("lançamento bruto deve ser um objeto/dicionário")
        saida: dict[str, Any] = {}
        for campo in CAMPOS_CANONICOS:
            valor = bruto.get(self.mapa.get(campo, campo), self.fixos.get(campo))
            vazio = isinstance(valor, str) and not valor.strip()
            saida[campo] = None if vazio else valor
        return saida


DICIONARIO_PADRAO = PerfilFonte("dicionario")
CSV_BR = PerfilFonte("csv_br")


def ler_csv(caminho: str | Path, delimitador: str = ";",
            codificacao: str = "utf-8-sig") -> list[dict[str, str]]:
    """Lê um CSV como lista de dicionários, pronta para o processador."""
    with open(caminho, encoding=codificacao, newline="") as arquivo:
        return list(csv.DictReader(arquivo, delimiter=delimitador))
