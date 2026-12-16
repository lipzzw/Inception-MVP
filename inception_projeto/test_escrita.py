"""Testa a escrita sem internet: python test_escrita.py"""
from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import tools_escrita
from database_writer import Escritor
from db_setup import migrar
from inception.analises import Analises

HOJE = date(2026, 12, 14)


def main() -> None:
    with tempfile.TemporaryDirectory() as pasta:
        banco = Path(pasta) / "teste.db"
        migrar(banco)
        migrar(banco)  # idempotente
        w, a = Escritor(banco, HOJE), Analises(banco, HOJE)

        def gravar(operacao: str, /, **args: Any) -> str:
            return w.gravar(tools_escrita.preparar(w, operacao, args))

        gravar("atualizar_conta", nome="nubank", tipo="cartao",
               dia_fechamento=3, dia_vencimento=10)
        gravar("registrar_gasto", descricao="Fone bluetooth", valor="149,90",
               categoria="compras", forma_pagamento="credito", conta="nubank", parcelas=3)
        assert a.parcelas_em_aberto()["total_estimado"] == 149.9
        itens = a.gastos_por_categoria("2026-12-01", "2026-12-31")["itens"]
        assert [(i["categoria"], i["gasto_liquido"]) for i in itens] == [("compras", 49.97)]

        gravar("definir_orcamento", categoria="alimentacao", limite=600)
        retorno = gravar("registrar_gasto", descricao="Almoço", valor=35,
                         categoria="alimentacao", forma_pagamento="pix")
        assert "565,00" in retorno
        gravar("registrar_receita", descricao="Salário", valor="2500")
        gravar("criar_recorrencia", nome="Disney Plus", valor="22,50",
               categoria="assinaturas", especie="assinatura")
        gravar("criar_recorrencia", nome="Internet", valor="119,90",
               categoria="moradia", especie="conta", dia_vencimento=15)
        sobra = a.calcular_sobra("2026-12")
        assert sobra["recorrencias_nao_lancadas"] == 142.4, sobra
        assert any(i["descricao"] == "Internet"
                   for i in a.vencimentos(HOJE.isoformat())["itens"])
        gravar("pagar_recorrencia", nome="internet")
        assert a.calcular_sobra("2026-12")["recorrencias_nao_lancadas"] == 22.5
        gravar("cancelar_recorrencia", nome="disney")
        assert a.calcular_sobra("2026-12")["recorrencias_nao_lancadas"] == 0

        w.hoje = date(2027, 1, 5)
        assert "Itens quitados: 1" in gravar("pagar_fatura", cartao="nubank", valor="49,97")
        assert a.parcelas_em_aberto()["total_estimado"] == 99.93
        w.hoje = HOJE

        gravar("registrar_emprestimo", descricao="Banco X", valor_recebido=3000,
               parcelas=12, valor_parcela=310)
        gravar("criar_meta", nome="Viagem", valor_alvo=5000, prazo="2027-12-31")
        assert "4%" in gravar("aportar_meta", nome="viagem", valor=200)
        gravar("atualizar_conta", nome="Nubank", saldo="1420,50")
        pano = a.panorama()
        assert pano["metas"][0]["guardado"] == 200 and len(pano["emprestimos"]) == 1

        alvo = a.buscar_lancamentos("2026-12-01", "2026-12-31",
                                    texto="Almo")["itens"][0]["id_lancamento"]
        assert alvo.startswith("man-")
        gravar("editar_lancamento", id_lancamento=alvo, valor="40,00")
        gravar("excluir_lancamento", id_lancamento=alvo)

        for nome, args in (
            ("registrar_gasto", {"descricao": "x", "valor": "10", "categoria": "lazer",
                                 "forma_pagamento": "credito"}),  # falta o cartão
            ("registrar_receita", {"descricao": "x", "valor": "-5"}),
            ("aportar_meta", {"nome": "carro", "valor": 1}),
        ):
            try:
                tools_escrita.preparar(w, nome, args)
                raise AssertionError(f"deveria falhar: {nome}")
            except ValueError:
                pass
    print("Todos os cenários de escrita passaram.")


if __name__ == "__main__":
    main()
