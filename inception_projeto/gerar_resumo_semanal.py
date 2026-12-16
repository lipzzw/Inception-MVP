"""Resumo dos últimos 7 dias como memória. Uso: python gerar_resumo_semanal.py inception.db

Os números vêm do SQL; a memória guarda só a tendência, sem valores.
Rodar de novo na mesma semana atualiza o resumo, sem duplicar.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta

from inception.analises import Analises
from rag.config import build_manager, load_env
from rag.manager import MemoryManager


def montar_resumo(analises: Analises, memoria: MemoryManager, hoje: date) -> str | None:
    inicio = hoje - timedelta(days=6)
    def gastos(d1: date, d2: date) -> dict[str, float]:
        r = analises.gastos_por_categoria(d1.isoformat(), d2.isoformat())
        return {i["categoria"]: i["gasto_liquido"] for i in r.get("itens", [])
                if i["gasto_liquido"] > 0}

    atual = gastos(inicio, hoje)
    if not atual:
        return None
    antes = gastos(inicio - timedelta(days=7), inicio - timedelta(days=1))
    partes = [f"Semana de {inicio:%d/%m} a {hoje:%d/%m/%Y}: maiores gastos em "
              f"{', '.join(list(atual)[:3])}."]
    for categoria, valor in list(atual.items())[:3]:
        base = antes.get(categoria, 0)
        if base <= 0:
            partes.append(f"{categoria} não teve gasto na semana anterior.")
        elif valor > base * 1.2:
            partes.append(f"{categoria} subiu em relação à semana anterior.")
        elif valor < base * 0.8:
            partes.append(f"{categoria} caiu em relação à semana anterior.")
    motivos = [m.content for m in memoria.list_memories()
               if m.category == "spending_rationale" and m.updated_at.date() >= inicio]
    if motivos:
        partes.append("Justificativas registradas: " + " | ".join(motivos[:3]))
    return " ".join(partes)


def gerar(analises: Analises, memoria: MemoryManager, hoje: date) -> str:
    texto = montar_resumo(analises, memoria, hoje)
    if not texto:
        return "sem gastos na semana: nada a resumir"
    ano, semana, _ = hoje.isocalendar()
    status, _ = memoria.capture(texto, "weekly_summary", importance=2,
                                source_key=f"weekly:{ano}-W{semana:02d}")
    return f"{status}: {texto}"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    load_env()
    manager = build_manager(sys.argv[1])
    manager.cleanup()
    print(gerar(Analises(sys.argv[1]), manager, date.today()))
