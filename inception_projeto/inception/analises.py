"""Cálculos financeiros. O LLM nunca soma: ele chama estas funções.

Todas abrem o banco em modo somente leitura e calculam em centavos.
Os resultados em R$ são arredondados a 2 casas. Visão por competência
(data da compra); transferências internas ficam fora dos totais.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from .conversores import normalizar_texto

_FORA = "categoria <> 'transferencia_interna'"
_TERMOS_EMPRESTIMO = ("emprestimo", "financiamento", "consignado", "crediario")


def _reais(centavos: float) -> float:
    return round(centavos / 100, 2)


def _intervalo(mes: str) -> tuple[str, str]:
    """'2026-12' -> ('2026-12-01', '2026-12-31')."""
    inicio = date.fromisoformat(f"{mes}-01")
    proximo = (inicio + timedelta(days=32)).replace(day=1)
    return inicio.isoformat(), (proximo - timedelta(days=1)).isoformat()


def _somar_meses(mes: str, delta: int) -> str:
    ano, numero = map(int, mes.split("-"))
    ano, indice = divmod(ano * 12 + numero - 1 + delta, 12)
    return f"{ano:04d}-{indice + 1:02d}"


def _chave_comerciante(descricao: str, estabelecimento: str | None) -> str:
    """Agrupa variações como 'NETFLIX 1234' e 'NETFLIX 9876'."""
    texto = normalizar_texto(estabelecimento or descricao)
    texto = re.sub(r"\bparc(ela)?\b.*$|[\d/*#.-]+", " ", texto)
    return " ".join(texto.split())


class Analises:
    def __init__(self, caminho_db: str | Path) -> None:
        self._caminho = Path(caminho_db).expanduser().resolve()
        if not self._caminho.is_file():
            raise FileNotFoundError(f"banco não encontrado: {self._caminho}")

    def _sql(self, sql: str, parametros: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._caminho, timeout=10)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only = ON")  # somente leitura
            return [dict(l) for l in con.execute(sql, parametros)]

    def _periodo(self, inicio: str, fim: str) -> list[dict[str, Any]]:
        if date.fromisoformat(inicio) > date.fromisoformat(fim):
            raise ValueError("início depois do fim")
        return self._sql(
            f"SELECT * FROM vw_lancamentos WHERE data BETWEEN ? AND ? AND {_FORA} "
            "ORDER BY data, id_lancamento", (inicio, fim))

    def _tem_tabela(self, nome: str) -> bool:
        return bool(self._sql("SELECT 1 FROM sqlite_master WHERE name = ?", (nome,)))

    def _recorrencias(self) -> list[dict[str, Any]]:
        if not self._tem_tabela("assinaturas_recorrentes"):
            return []
        return self._sql("SELECT * FROM assinaturas_recorrentes WHERE ativa = 1")

    def _previstas(self, mes: str) -> int:
        """Centavos de recorrências do mês que ainda não viraram lançamento."""
        lancados = self._periodo(*_intervalo(mes))
        total = 0
        for r in self._recorrencias():
            proximo = r["proximo_vencimento"][:7]
            if mes < proximo or (r["periodicidade"] == "anual" and mes[5:] != proximo[5:]):
                continue
            nome = normalizar_texto(r["nome"])
            if not any(l.get("recorrencia_id") == r["id"] or (
                    l["tipo"] == "saida" and nome in normalizar_texto(l["descricao"]))
                    for l in lancados):
                total += r["valor_centavos"]
        return total

    def panorama(self) -> dict[str, Any]:
        """Contas e saldos, orçamentos, metas, recorrências e empréstimos."""
        if not self._tem_tabela("contas"):
            return {}
        mes = date.today().isoformat()[:7]
        gastos = self._categorias(*_intervalo(mes))
        return {
            "contas": [{"nome": c["nome"], "tipo": c["tipo"], "saldo": None
                        if c["saldo_centavos"] is None else _reais(c["saldo_centavos"])}
                       for c in self._sql("SELECT * FROM contas")],
            "orcamentos": [{"categoria": o["categoria"],
                            "limite": _reais(o["limite_centavos"]),
                            "gasto_no_mes": _reais(gastos.get(o["categoria"], 0))}
                           for o in self._sql("SELECT * FROM orcamentos")],
            "metas": [{"nome": m["nome"], "alvo": _reais(m["alvo_centavos"]),
                       "guardado": _reais(m["soma"]), "prazo": m["prazo"]}
                      for m in self._sql(
                          "SELECT m.*, COALESCE(SUM(v.valor_centavos), 0) AS soma "
                          "FROM metas m LEFT JOIN movimentos_meta v ON v.meta_id = m.id "
                          "GROUP BY m.id")],
            "recorrencias": [{"nome": r["nome"], "especie": r["especie"],
                              "valor": _reais(r["valor_centavos"]),
                              "proximo_vencimento": r["proximo_vencimento"]}
                             for r in self._recorrencias()],
            "emprestimos": [{"descricao": e["descricao"], "parcelas": e["parcelas"],
                             "valor_parcela": _reais(e["parcela_centavos"])}
                            for e in self._sql("SELECT * FROM emprestimos")],
        }

    def resumo_periodo(self, inicio: str, fim: str) -> dict[str, Any]:
        """Entradas, saídas, saldo e pendências entre duas datas (YYYY-MM-DD)."""
        totais: dict[tuple[str, str], int] = defaultdict(int)
        for l in self._periodo(inicio, fim):
            totais[l["tipo"], l["natureza"]] += l["valor_centavos"]
        entradas = totais["entrada", "pago"] + totais["entrada", "pendente"]
        saidas = totais["saida", "pago"] + totais["saida", "pendente"]
        return {
            "entradas": _reais(entradas), "saidas": _reais(saidas),
            "saidas_pendentes": _reais(totais["saida", "pendente"]),
            "entradas_pendentes": _reais(totais["entrada", "pendente"]),
            "saldo": _reais(entradas - saidas),
        }

    def _categorias(self, inicio: str, fim: str) -> dict[str, int]:
        """Gasto líquido por categoria: estornos abatem as saídas."""
        total: dict[str, int] = defaultdict(int)
        for l in self._periodo(inicio, fim):
            if l["tipo"] == "saida":
                total[l["categoria"]] += l["valor_centavos"]
            elif l["categoria"] not in ("receitas", "a_classificar"):
                total[l["categoria"]] -= l["valor_centavos"]
        return total

    def gastos_por_categoria(self, inicio: str, fim: str) -> dict[str, float]:
        """Gasto líquido por categoria, do maior para o menor."""
        itens = sorted(self._categorias(inicio, fim).items(), key=lambda i: -i[1])
        return {c: _reais(v) for c, v in itens}

    def buscar_lancamentos(
        self, inicio: str, fim: str, categoria: str | None = None,
        conta_ou_cartao: str | None = None, natureza: str | None = None,
        texto: str | None = None, limite: int = 50,
    ) -> dict[str, Any]:
        """Filtra lançamentos (inclui transferências). `texto` busca na descrição."""
        clausulas, params = ["data BETWEEN ? AND ?"], [inicio, fim]
        for coluna, valor in (("categoria", categoria),
                              ("conta_ou_cartao", conta_ou_cartao),
                              ("natureza", natureza)):
            if valor is not None:
                clausulas.append(f"{coluna} = ?")
                params.append(valor)
        if texto is not None:
            clausulas.append("instr(lower(descricao), lower(?)) > 0")
            params.append(texto)
        limite = max(1, min(limite, 200))
        linhas = self._sql(
            "SELECT id_lancamento, data, descricao, valor, tipo, categoria, "
            "conta_ou_cartao, natureza FROM lancamentos WHERE "
            f"{' AND '.join(clausulas)} ORDER BY data DESC LIMIT ?",
            (*params, limite + 1))
        return {"itens": linhas[:limite], "truncado": len(linhas) > limite}

    def comparar_meses(self, mes_base: str, mes_atual: str) -> list[dict[str, Any]]:
        """Compara gastos por categoria entre dois meses (YYYY-MM)."""
        antes = self._categorias(*_intervalo(mes_base))
        depois = self._categorias(*_intervalo(mes_atual))
        linhas = []
        for c in sorted(set(antes) | set(depois)):
            a, d = antes.get(c, 0), depois.get(c, 0)
            linhas.append({
                "categoria": c, "base": _reais(a), "atual": _reais(d),
                "diferenca": _reais(d - a),
                "variacao_pct": round((d - a) / a * 100, 1) if a > 0 else None,
            })
        return sorted(linhas, key=lambda l: -abs(l["diferenca"]))

    def vencimentos(self, hoje: str, dias: int = 15) -> dict[str, Any]:
        """Pendências atrasadas ou que vencem nos próximos `dias`."""
        limite = (date.fromisoformat(hoje) + timedelta(days=dias)).isoformat()
        linhas = self._sql(
            "SELECT COALESCE(data_vencimento, data) AS vence_em, descricao, "
            "conta_ou_cartao, tipo, valor_centavos FROM vw_lancamentos "
            f"WHERE natureza = 'pendente' AND {_FORA} "
            "AND COALESCE(data_vencimento, data) <= ? "
            "AND (tipo = 'saida' OR tipo_conta = 'cartao') ORDER BY vence_em", (limite,))
        total = 0
        for l in linhas:
            sinal = 1 if l["tipo"] == "saida" else -1  # estorno abate a fatura
            centavos = l.pop("valor_centavos")
            total += sinal * centavos
            l["valor"] = _reais(centavos)
            l["atrasado"] = l["vence_em"] < hoje
        for r in self._recorrencias():
            if r["proximo_vencimento"] <= limite:
                total += r["valor_centavos"]
                linhas.append({
                    "vence_em": r["proximo_vencimento"], "descricao": r["nome"],
                    "conta_ou_cartao": r["conta_ou_cartao"], "tipo": "saida",
                    "valor": _reais(r["valor_centavos"]),
                    "atrasado": r["proximo_vencimento"] < hoje})
        linhas.sort(key=lambda l: l["vence_em"])
        return {"itens": linhas, "total_liquido": _reais(total)}

    def detectar_anomalias(self, mes: str, fator: float = 3.0) -> dict[str, Any]:
        """Possíveis duplicatas e gastos muito acima do usual na categoria."""
        inicio, fim = _intervalo(mes)
        atuais = [l for l in self._periodo(inicio, fim) if l["tipo"] == "saida"]
        historico: dict[str, list[int]] = defaultdict(list)
        anterior = _intervalo(_somar_meses(mes, -6))[0]
        ultimo = _intervalo(_somar_meses(mes, -1))[1]
        for l in self._periodo(anterior, ultimo):
            if l["tipo"] == "saida":
                historico[l["categoria"]].append(l["valor_centavos"])
        altos = [
            {"data": l["data"], "descricao": l["descricao"], "valor": l["valor"],
             "mediana_categoria": _reais(median(historico[l["categoria"]]))}
            for l in atuais
            if len(historico[l["categoria"]]) >= 3
            and l["valor_centavos"] > fator * median(historico[l["categoria"]])
        ]
        grupos: dict[tuple[Any, ...], int] = defaultdict(int)
        for l in atuais:
            grupos[l["data"], l["descricao"], l["valor_centavos"],
                   l["conta_ou_cartao"]] += 1
        duplicatas = [
            {"data": k[0], "descricao": k[1], "valor": _reais(k[2]), "vezes": n}
            for k, n in grupos.items() if n > 1
        ]
        return {"acima_do_usual": altos, "possiveis_duplicatas": duplicatas}

    def detectar_assinaturas(self, mes_final: str) -> list[dict[str, Any]]:
        """Candidatas: 1 cobrança por mês, valor estável, 3+ meses seguidos."""
        inicio = _intervalo(_somar_meses(mes_final, -5))[0]
        grupos: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for l in self._periodo(inicio, _intervalo(mes_final)[1]):
            if l["tipo"] == "saida" and l["total_parcelas"] is None:
                chave = _chave_comerciante(l["descricao"], l["estabelecimento"])
                if chave:
                    grupos[chave, l["conta_ou_cartao"]].append(l)
        achadas = []
        for (nome, conta), itens in grupos.items():
            meses = sorted({l["mes"] for l in itens})
            tipico = median(l["valor_centavos"] for l in itens)
            seguidos = len(meses) >= 3 and all(
                _somar_meses(a, 1) == b for a, b in zip(meses, meses[1:]))
            ativa = bool(meses) and meses[-1] >= _somar_meses(mes_final, -1)
            estavel = all(abs(l["valor_centavos"] - tipico) <= tipico * 0.1
                          for l in itens)
            if seguidos and ativa and estavel and len(itens) == len(meses):
                achadas.append({
                    "nome": nome, "conta_ou_cartao": conta, "meses": len(meses),
                    "valor_mensal": _reais(tipico),
                    "custo_anual_estimado": _reais(tipico * 12),
                })
        cadastradas = [
            {"nome": r["nome"], "conta_ou_cartao": r["conta_ou_cartao"],
             "valor_mensal": _reais(r["valor_centavos"] /
                                    (12 if r["periodicidade"] == "anual" else 1)),
             "origem": "cadastrada"}
            for r in self._recorrencias() if r["especie"] == "assinatura"]
        nomes = {normalizar_texto(c["nome"]) for c in cadastradas}
        achadas = [a for a in achadas if a["nome"] not in nomes]
        return sorted(cadastradas + achadas, key=lambda a: -a["valor_mensal"])

    def parcelas_em_aberto(self) -> dict[str, Any]:
        """Estimativa das parcelas ainda não lançadas, pela maior já vista.

        Duas compras idênticas (mesma loja, valor e prazo) aparecem como uma.
        """
        grupos: dict[tuple[Any, ...], int] = {}
        lancadas: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for l in self._sql("SELECT * FROM vw_lancamentos WHERE total_parcelas > 1 "
                           "AND tipo = 'saida'"):
            if l.get("grupo_id"):  # registradas no chat: todas já existem
                lancadas[l["grupo_id"]].append(l)
                continue
            chave = (_chave_comerciante(l["descricao"], l["estabelecimento"]),
                     l["conta_ou_cartao"], l["valor_centavos"], l["total_parcelas"])
            grupos[chave] = max(grupos.get(chave, 0), l["numero_parcela"])
        itens, total = [], 0
        for (nome, conta, valor, parcelas), ultima in grupos.items():
            faltam = parcelas - ultima
            if faltam:
                total += faltam * valor
                itens.append({"nome": nome, "conta_ou_cartao": conta,
                              "valor_parcela": _reais(valor), "ultima": ultima,
                              "total_parcelas": parcelas, "faltam": faltam})
        for parcelas_do_grupo in lancadas.values():
            abertas = [l for l in parcelas_do_grupo if l["natureza"] == "pendente"]
            if abertas:
                valor = sum(l["valor_centavos"] for l in abertas)
                total += valor
                itens.append({"nome": abertas[0]["descricao"],
                              "conta_ou_cartao": abertas[0]["conta_ou_cartao"],
                              "valor_restante": _reais(valor),
                              "total_parcelas": abertas[0]["total_parcelas"],
                              "faltam": len(abertas)})
        return {"itens": itens, "total_estimado": _reais(total)}

    def detectar_emprestimos(self) -> list[dict[str, Any]]:
        """Candidatos a empréstimo/financiamento por palavra na descrição."""
        return [
            {k: l[k] for k in ("data", "descricao", "valor", "tipo",
                               "numero_parcela", "total_parcelas")}
            for l in self._sql("SELECT * FROM lancamentos ORDER BY data DESC")
            if any(t in normalizar_texto(l["descricao"]) for t in _TERMOS_EMPRESTIMO)
        ]

    def calcular_sobra(self, mes: str) -> dict[str, Any]:
        """Realizado e previsto do mês, só com o que já está registrado."""
        r = self.resumo_periodo(*_intervalo(mes))
        realizado = (r["entradas"] - r["entradas_pendentes"]
                     - (r["saidas"] - r["saidas_pendentes"]))
        previstas = self._previstas(mes)
        return {"mes": mes, "sobra_realizada": round(realizado, 2),
                "sobra_prevista": round(r["saldo"] - _reais(previstas), 2),
                "recorrencias_nao_lancadas": _reais(previstas), **r}

    def simular_orcamento(
        self, mes_base: str, meses: int = 12,
        cortes_pct: dict[str, float] | None = None,
        parcela_extra: float = 0.0, meta: float | None = None,
    ) -> dict[str, Any]:
        """Repete o mês base com cortes (%) e nova parcela. Não considera juros."""
        if not 1 <= meses <= 120 or parcela_extra < 0:
            raise ValueError("meses deve ser 1..120 e parcela_extra >= 0")
        gastos = self._categorias(*_intervalo(mes_base))
        economia = 0.0
        for categoria, pct in (cortes_pct or {}).items():
            if not 0 <= pct <= 100 or categoria not in gastos:
                raise ValueError(f"corte inválido: {categoria}={pct}")
            economia += max(gastos[categoria], 0) * pct / 100
        base = self.calcular_sobra(mes_base)["sobra_prevista"]
        sobra = round(base + economia / 100 - parcela_extra, 2)
        falta = None
        if meta is not None and sobra > 0:
            c, s = round(meta * 100), round(sobra * 100)
            falta = -(-c // s)
        return {"sobra_base": base, "economia_mensal": _reais(economia),
                "sobra_simulada": sobra, "acumulado": round(sobra * meses, 2),
                "meses": meses, "meses_para_meta": falta}
