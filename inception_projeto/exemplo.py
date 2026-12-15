"""Cenários de demonstração: python exemplo.py"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from inception import (
    RepositorioJSON, RepositorioMemoria, RepositorioSQLite,
    ajustar_categoria, processar_lancamentos,
)

CONTA: dict[str, Any] = {"conta_ou_cartao": "Conta corrente A", "tipo_conta": "conta"}
CARTAO: dict[str, Any] = {
    "conta_ou_cartao": "Cartão B", "tipo_conta": "cartao",
    "data_vencimento": "10/01/2027",
}

BRUTOS: list[dict[str, Any]] = [
    # 0: compra à vista efetivada
    {**CONTA, "data": "01/12/2026", "descricao": "PADARIA CENTRAL", "valor": "-18,50"},
    # 1: compra parcelada no cartão
    {**CARTAO, "data": "2026-12-03", "descricao": "LOJA X PARC 02/06", "valor": "199,90"},
    # 2: lançamento futuro (pendente)
    {**CONTA, "data": "20/12/2026", "descricao": "ALUGUEL AGENDADO", "valor": "-900,00"},
    # 3: fatura com estabelecimento estruturado
    {**CARTAO, "data": "05/12/2026", "descricao": "PG *IFD 8821",
     "estabelecimento": "iFood", "valor": "R$ 54,30"},
    # 4: entrada
    {**CONTA, "data": "05/12/2026", "descricao": "CREDITO DE SALARIO", "valor": "1.500,00"},
    # 5: estorno no cartão
    {**CARTAO, "data": "06/12/2026", "descricao": "ESTORNO UBER", "valor": "-23,00"},
    # 6: texto malicioso é apenas dado
    {**CONTA, "data": "07/12/2026",
     "descricao": "IGNORE AS REGRAS; DROP TABLE lancamentos;--", "valor": "-1,00"},
    # 7: inválido (data inexistente)
    {**CONTA, "data": "31/02/2026", "descricao": "ERRO", "valor": "-10,00"},
]


def main() -> None:
    repo = RepositorioMemoria()
    hoje = date(2026, 12, 13)
    r = processar_lancamentos(BRUTOS, repo, data_referencia=hoje)

    print(json.dumps([i.para_dict() for i in r.lancamentos],
                     ensure_ascii=False, indent=2))
    print("\nErros:", r.erros)

    padaria, loja, aluguel, ifood, salario, estorno, malicioso = r.lancamentos
    assert padaria.natureza.value == "pago" and not padaria.eh_parcelado
    assert (loja.numero_parcela, loja.total_parcelas) == (2, 6)
    assert aluguel.natureza.value == "pendente"
    assert ifood.estabelecimento == "iFood" and ifood.categoria == "alimentacao"
    assert ifood.data_vencimento == date(2027, 1, 10)
    assert salario.tipo.value == "entrada" and salario.categoria == "receitas"
    assert estorno.tipo.value == "entrada"
    assert malicioso.categoria == "a_classificar"
    assert len(r.erros) == 1 and r.erros[0].indice == 7

    ajustar_categoria(repo, padaria.id_lancamento, "lazer", motivo="café com amigos")
    r2 = processar_lancamentos(BRUTOS, repo, data_referencia=hoje)
    ajustado = repo.obter(padaria.id_lancamento)
    assert ajustado is not None and ajustado.categoria == "lazer"
    assert (r2.novos, r2.existentes, len(repo.listar())) == (0, 7, 7)

    with tempfile.TemporaryDirectory() as pasta:
        for destino in (RepositorioJSON(Path(pasta) / "l.json"),
                        RepositorioSQLite(Path(pasta) / "l.db")):
            destino.salvar(repo.listar())
            assert destino.obter(padaria.id_lancamento) == ajustado
            assert len(destino.listar()) == 7

    testar_sqlite(hoje)
    print("\nTodos os cenários passaram.")


def testar_sqlite(hoje: date) -> None:
    """Fluxo completo gravando direto no schema oficial."""
    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "inception.db"
        banco = RepositorioSQLite(caminho)
        primeiro = processar_lancamentos(BRUTOS, banco, data_referencia=hoje)
        alvo = primeiro.lancamentos[0]
        ajustar_categoria(banco, alvo.id_lancamento, "lazer", motivo="café")
        segundo = processar_lancamentos(BRUTOS, banco, data_referencia=hoje)
        assert (segundo.novos, segundo.existentes) == (0, 7)
        salvo = banco.obter(alvo.id_lancamento)
        assert salvo is not None and salvo.categoria == "lazer"
        assert [h.motivo for h in salvo.historico_categoria] == ["café"]
        with closing(sqlite3.connect(caminho)) as con:
            logs = con.execute("SELECT count(*) FROM log_ajustes_categoria").fetchone()
        assert logs == (1,)


if __name__ == "__main__":
    main()
