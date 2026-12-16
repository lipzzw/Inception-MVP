"""Demonstração das análises: python exemplo_ferramentas.py (detalhes em test_evals.py)."""
from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path

from inception import RepositorioSQLite, processar_lancamentos
from inception.agentes import DIARIO, HABITOS, PLANEJADOR
from inception.analises import Analises
from inception.ferramentas import NOMES, definicoes, executar

PADARIA = {"09": "-32,00", "10": "-15,00", "11": "-26,00", "12": "-20,00"}


def _conta(data: str, descricao: str, valor: str) -> dict[str, str]:
    return {"data": data, "descricao": descricao, "valor": valor,
            "conta_ou_cartao": "Conta A", "tipo_conta": "conta"}


def main() -> None:
    brutos = []
    for mes in ("09", "10", "11", "12"):
        brutos += [_conta(f"01/{mes}/2026", "SALARIO", "2.000,00"),
                   _conta(f"05/{mes}/2026", f"NETFLIX {mes}99", "-40,00"),
                   _conta(f"08/{mes}/2026", "PADARIA", PADARIA[mes])]
    brutos.append(_conta("20/12/2026", "ALUGUEL", "-800,00"))
    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "inception.db"
        r = processar_lancamentos(brutos, RepositorioSQLite(caminho),
                                  data_referencia=date(2026, 12, 13))
        assert not r.erros
        a = Analises(caminho, date(2026, 12, 13))
        assert len(definicoes()) == len(NOMES)
        for agente, nome, args in (
            (DIARIO, "vencimentos", {"hoje": "2026-12-13"}),
            (HABITOS, "comparar_meses", {"mes_base": "2026-11", "mes_atual": "2026-12"}),
            (PLANEJADOR, "calcular_sobra", {"mes": "2026-12"}),
        ):
            saida = agente.executar(a, nome, args)
            assert saida["ok"] and saida["premissas"], saida
            print(agente.nome, "->", nome)
            print(json.dumps(saida, ensure_ascii=False)[:400])
        assert not executar(a, "resumo_periodo", {"inicio": "x", "fim": "y"})["ok"]
    print("\nTodos os cenários passaram.")


if __name__ == "__main__":
    main()
