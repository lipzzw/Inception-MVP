"""Demonstração das análises e agentes: python exemplo_ferramentas.py"""
from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path

from inception import RepositorioSQLite, processar_lancamentos
from inception.agentes import DIARIO, HABITOS, PLANEJADOR
from inception.analises import Analises
from inception.ferramentas import NOMES, definicoes, executar


def _conta(data: str, descricao: str, valor: str) -> dict[str, str]:
    return {"data": data, "descricao": descricao, "valor": valor,
            "conta_ou_cartao": "Conta A", "tipo_conta": "conta"}


PADARIA = {"09": "-32,00", "10": "-15,00", "11": "-26,00", "12": "-20,00"}


def main() -> None:
    brutos = []
    for mes in ("09", "10", "11", "12"):
        brutos += [
            _conta(f"01/{mes}/2026", "SALARIO", "2.000,00"),
            _conta(f"05/{mes}/2026", f"NETFLIX {mes}99", "-40,00"),
            _conta(f"08/{mes}/2026", "PADARIA", PADARIA[mes]),
        ]
    brutos += [
        _conta("10/12/2026", "RESTAURANTE CARO", "-300,00"),
        _conta("11/12/2026", "PARCELA EMPRESTIMO PARC 03/10", "-150,00"),
        _conta("20/12/2026", "ALUGUEL", "-800,00"),
    ]
    with tempfile.TemporaryDirectory() as pasta:
        caminho = Path(pasta) / "inception.db"
        r = processar_lancamentos(brutos, RepositorioSQLite(caminho),
                                  data_referencia=date(2026, 12, 13))
        assert not r.erros
        a = Analises(caminho)

        assert a.calcular_sobra("2026-12")["sobra_realizada"] == 1490.0
        assert a.calcular_sobra("2026-12")["sobra_prevista"] == 690.0
        assert [s["nome"] for s in a.detectar_assinaturas("2026-12")] == ["netflix"]
        assert a.vencimentos("2026-12-13")["total_liquido"] == 800.0
        assert a.parcelas_em_aberto()["total_estimado"] == 1050.0
        assert len(a.detectar_emprestimos()) == 1
        anomalias = a.detectar_anomalias("2026-12")["acima_do_usual"]
        assert "RESTAURANTE CARO" in [x["descricao"] for x in anomalias]
        sim = a.simular_orcamento("2026-12", 6, {"alimentacao": 50}, meta=3000)
        assert sim["sobra_simulada"] == 850.0 and sim["meses_para_meta"] == 4

        assert len(definicoes()) == len(NOMES)
        assert "erro" in DIARIO.executar(a, "simular_orcamento", {})
        assert "erro" in executar(a, "resumo_periodo", {"inicio": "x", "fim": "y"})

        for agente, nome, args in (
            (DIARIO, "vencimentos", {"hoje": "2026-12-13"}),
            (HABITOS, "comparar_meses", {"mes_base": "2026-11", "mes_atual": "2026-12"}),
            (PLANEJADOR, "calcular_sobra", {"mes": "2026-12"}),
        ):
            print(agente.nome, "->", nome)
            print(json.dumps(agente.executar(a, nome, args), ensure_ascii=False))
    print("\nTodos os cenários passaram.")


if __name__ == "__main__":
    main()
