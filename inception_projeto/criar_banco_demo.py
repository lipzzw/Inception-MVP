"""Cria um inception.db com dados FICTÍCIOS: python criar_banco_demo.py"""
from __future__ import annotations

from datetime import date

from inception import RepositorioSQLite, processar_lancamentos


def main() -> None:
    hoje = date.today()
    brutos = []
    for atras in range(3, -1, -1):
        ano, indice = divmod(hoje.year * 12 + hoje.month - 1 - atras, 12)
        for dia, descricao, valor in (
            (1, "SALARIO FICTICIO", "2.000,00"), (2, "NETFLIX", "-40,00"),
            (3, "SUPERMERCADO EXEMPLO", f"-{300 + atras * 25},00"),
            (4, "UBER VIAGEM", f"-{30 + atras * 7},00"),
        ):
            brutos.append({
                "data": date(ano, indice + 1, dia), "descricao": descricao,
                "valor": valor, "conta_ou_cartao": "Conta Demo",
                "tipo_conta": "conta",
            })
    r = processar_lancamentos(brutos, RepositorioSQLite("inception.db"))
    print(f"novos: {r.novos}, existentes: {r.existentes}, erros: {r.erros}")


if __name__ == "__main__":
    main()
