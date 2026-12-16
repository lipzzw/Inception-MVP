"""Cálculos financeiros determinísticos. O LLM nunca soma: ele chama estas funções.

Contrato de TODA ferramenta pública (aplicado pelo decorador `@ferramenta`):
  sucesso:  {"ok": True, "ferramenta", "moeda": "BRL", "premissas": [...],
             "contagem": n, "vazio": bool (se n == 0), ...dados}
  falha:    {"ok": False, "erro": {"codigo", "campo", "mensagem"}}
Banco aberto SOMENTE para leitura; consultas sempre parametrizadas.
"""
from __future__ import annotations

import functools
import re
import sqlite3
import statistics
from collections import defaultdict
from collections.abc import Callable
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TypeVar

from . import validacao as V
from .conversores import normalizar_texto
from .dominio import (
    ANOMALIA_FATOR_PADRAO, ANOMALIA_JANELA_MESES, ANOMALIA_MIN_AMOSTRAS,
    ANOMALIA_Z_MINIMO, ASSINATURA_MIN_MESES, ASSINATURA_TOLERANCIA,
    ENTRADAS_QUE_NAO_ABATEM, FORA_DOS_TOTAIS, LIMITE_MAX_ITENS, PREMISSAS,
    TERMOS_EMPRESTIMO,
)
from .validacao import ErroEntrada, limpar

F = TypeVar("F", bound=Callable[..., dict[str, Any]])
_FORA_SQL = "categoria NOT IN (" + ", ".join(f"'{c}'" for c in FORA_DOS_TOTAIS) + ")"
_SEM_DADOS = "Não há lançamentos neste recorte. Informe isso; não estime valores."


def ferramenta(funcao: F) -> F:
    """Padroniza o envelope e converte ErroEntrada em resposta estruturada."""

    @functools.wraps(funcao)
    def interna(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            dados = funcao(self, *args, **kwargs)
        except ErroEntrada as erro:
            return {"ok": False, "ferramenta": funcao.__name__, "erro": erro.como_dict()}
        saida: dict[str, Any] = {"ok": True, "ferramenta": funcao.__name__,
                                 "moeda": "BRL", **dados}
        if saida.get("contagem") == 0:
            saida.update(vazio=True, mensagem=_SEM_DADOS)
        saida["premissas"] = PREMISSAS[funcao.__name__]
        return saida

    return interna  # type: ignore[return-value]


def _reais(centavos: float) -> float:
    return round(centavos / 100, 2)


def _intervalo(mes: str) -> tuple[date, date]:
    inicio = date.fromisoformat(f"{mes}-01")
    return inicio, (inicio + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _somar_meses(mes: str, delta: int) -> str:
    ano, numero = map(int, mes.split("-"))
    ano, indice = divmod(ano * 12 + numero - 1 + delta, 12)
    return f"{ano:04d}-{indice + 1:02d}"


def _periodo(d1: date, d2: date) -> dict[str, str]:
    return {"inicio": d1.isoformat(), "fim": d2.isoformat()}


def _par(pagas: int, pendentes: int) -> dict[str, float]:
    return {"pagas": _reais(pagas), "pendentes": _reais(pendentes),
            "total": _reais(pagas + pendentes)}


def _chave_comerciante(descricao: str, estabelecimento: str | None) -> str:
    """Agrupa variações como 'NETFLIX 1234' e 'NETFLIX 9876'."""
    texto = normalizar_texto(estabelecimento or descricao)
    texto = re.sub(r"\bparc(ela)?\b.*$|[\d/*#.-]+", " ", texto)
    return " ".join(texto.split())


class Analises:
    def __init__(self, caminho_db: str | Path, hoje: date | None = None) -> None:
        self._caminho = Path(caminho_db).expanduser().resolve()
        if not self._caminho.is_file():  # sem o caminho completo na mensagem
            raise FileNotFoundError(f"banco não encontrado: {self._caminho.name}")
        self._hoje = hoje

    @property
    def hoje(self) -> date:
        return self._hoje or date.today()

    @hoje.setter
    def hoje(self, valor: date | None) -> None:
        self._hoje = valor

    # -- acesso ao banco (somente leitura) ---------------------------------
    def _sql(self, sql: str, parametros: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._caminho, timeout=10)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only = ON")
            return [dict(l) for l in con.execute(sql, parametros)]

    def _tem_tabela(self, nome: str) -> bool:
        return bool(self._sql("SELECT 1 FROM sqlite_master WHERE name = ?", (nome,)))

    def _linhas(self, d1: date, d2: date, com_transferencias: bool = False
                ) -> list[dict[str, Any]]:
        filtro = "" if com_transferencias else f"AND {_FORA_SQL}"
        return self._sql(
            "SELECT * FROM vw_lancamentos WHERE data BETWEEN ? AND ? "
            f"{filtro} ORDER BY data, id_lancamento", (d1.isoformat(), d2.isoformat()))

    def _categorias_validas(self) -> set[str]:
        return {l["categoria"] for l in self._sql("SELECT categoria FROM categorias")}

    def _contas_conhecidas(self) -> dict[str, str]:
        nomes = {l["conta_ou_cartao"] for l in self._sql(
            "SELECT DISTINCT conta_ou_cartao FROM lancamentos")}
        if self._tem_tabela("contas"):
            nomes |= {l["nome"] for l in self._sql("SELECT nome FROM contas")}
        return {n.casefold(): n for n in nomes}

    def _categoria(self, valor: object, campo: str = "categoria") -> str:
        return V.escolha(valor, campo, self._categorias_validas())

    # -- blocos de cálculo (centavos, sem envelope) -------------------------
    def _totais(self, d1: date, d2: date) -> dict[tuple[str, str], int]:
        soma: dict[tuple[str, str], int] = defaultdict(int)
        for l in self._linhas(d1, d2):
            soma[l["tipo"], l["natureza"]] += l["valor_centavos"]
        return soma

    def _gastos(self, d1: date, d2: date) -> dict[str, dict[str, int]]:
        """Por categoria: saídas e estornos (entradas que abatem o gasto)."""
        saida: dict[str, dict[str, int]] = defaultdict(lambda: {"saidas": 0, "estornos": 0})
        for l in self._linhas(d1, d2):
            if l["tipo"] == "saida":
                saida[l["categoria"]]["saidas"] += l["valor_centavos"]
            elif l["categoria"] not in ENTRADAS_QUE_NAO_ABATEM:
                saida[l["categoria"]]["estornos"] += l["valor_centavos"]
        return saida

    def _liquido(self, d1: date, d2: date) -> dict[str, int]:
        return {c: v["saidas"] - v["estornos"] for c, v in self._gastos(d1, d2).items()}

    def _recorrencias(self) -> list[dict[str, Any]]:
        if not self._tem_tabela("assinaturas_recorrentes"):
            return []
        return self._sql("SELECT * FROM assinaturas_recorrentes WHERE ativa = 1")

    @staticmethod
    def _ja_lancada(rec: dict[str, Any], lancados: list[dict[str, Any]]) -> bool:
        """Evita dupla contagem: a cobrança já existe (pelo chat ou importada)."""
        nome = normalizar_texto(rec["nome"])
        return any(l.get("recorrencia_id") == rec["id"] or (
            l["tipo"] == "saida" and nome in normalizar_texto(l["descricao"]))
            for l in lancados)

    def _previstas(self, mes: str) -> list[dict[str, Any]]:
        """Recorrências do mês ainda não lançadas."""
        d1, d2 = _intervalo(mes)
        lancados = self._linhas(d1, d2)
        achadas = []
        for r in self._recorrencias():
            proximo = r["proximo_vencimento"][:7]
            if mes < proximo or (r["periodicidade"] == "anual" and mes[5:] != proximo[5:]):
                continue
            if not self._ja_lancada(r, lancados):
                achadas.append(r)
        return achadas

    # -- ferramentas ----------------------------------------------------------
    @ferramenta
    def resumo_periodo(self, inicio: str, fim: str) -> dict[str, Any]:
        """Entradas, saídas e saldo de um período (AAAA-MM-DD), separando pago de pendente."""
        d1, d2 = V.periodo(inicio, fim)
        s = self._totais(d1, d2)
        e_p, e_n = s["entrada", "pago"], s["entrada", "pendente"]
        s_p, s_n = s["saida", "pago"], s["saida", "pendente"]
        todas = self._linhas(d1, d2, com_transferencias=True)
        return {
            "periodo": _periodo(d1, d2),
            "contagem": sum(1 for l in todas if l["categoria"] not in FORA_DOS_TOTAIS),
            "entradas": _par(e_p, e_n), "saidas": _par(s_p, s_n),
            "saldo_realizado": _reais(e_p - s_p),
            "saldo_previsto": _reais(e_p + e_n - s_p - s_n),
            "fora_dos_totais": {"contagem": sum(
                1 for l in todas if l["categoria"] in FORA_DOS_TOTAIS)},
        }

    @ferramenta
    def gastos_por_categoria(self, inicio: str, fim: str) -> dict[str, Any]:
        """Gasto líquido por categoria (saídas menos estornos) em um período."""
        d1, d2 = V.periodo(inicio, fim)
        itens: list[dict[str, Any]] = [{"categoria": c, "saidas": _reais(v["saidas"]),
                  "estornos": _reais(v["estornos"]),
                  "gasto_liquido": _reais(v["saidas"] - v["estornos"])}
                 for c, v in self._gastos(d1, d2).items()]
        itens.sort(key=lambda i: -i["gasto_liquido"])
        return {"periodo": _periodo(d1, d2), "contagem": len(itens), "itens": itens,
                "total_liquido": round(sum(i["gasto_liquido"] for i in itens), 2)}

    @ferramenta
    def buscar_lancamentos(
        self, inicio: str, fim: str, categoria: str | None = None,
        conta_ou_cartao: str | None = None, natureza: str | None = None,
        texto: str | None = None, limite: int = 50,
    ) -> dict[str, Any]:
        """Lista lançamentos com filtros opcionais. Devolve o id para editar/excluir."""
        d1, d2 = V.periodo(inicio, fim)
        clausulas, params = ["data BETWEEN ? AND ?"], [d1.isoformat(), d2.isoformat()]
        if categoria is not None:
            clausulas.append("categoria = ?")
            params.append(self._categoria(categoria))
        if conta_ou_cartao is not None:
            conhecidas = self._contas_conhecidas()
            achada = conhecidas.get(str(conta_ou_cartao).strip().casefold())
            if achada is None:
                raise ErroEntrada("conta_desconhecida",
                                  f"conta/cartão não encontrado; opções: {sorted(conhecidas.values())}",
                                  "conta_ou_cartao")
            clausulas.append("conta_ou_cartao = ?")
            params.append(achada)
        if natureza is not None:
            clausulas.append("natureza = ?")
            params.append(V.escolha(natureza, "natureza", ("pago", "pendente")))
        if texto is not None:
            clausulas.append("instr(lower(descricao), lower(?)) > 0")
            params.append(V.texto_busca(texto, "texto"))
        limite = V.inteiro(limite, "limite", 1, LIMITE_MAX_ITENS)
        onde = " AND ".join(clausulas)
        total = self._sql(f"SELECT COUNT(*) AS n FROM lancamentos WHERE {onde}",
                          tuple(params))[0]["n"]
        linhas = self._sql(
            "SELECT id_lancamento, data, descricao, valor, tipo, categoria, "
            "conta_ou_cartao, natureza, numero_parcela, total_parcelas "
            f"FROM lancamentos WHERE {onde} ORDER BY data DESC, id_lancamento LIMIT ?",
            (*params, limite))
        itens = [{
            "id_lancamento": l["id_lancamento"], "data": l["data"],
            "descricao": limpar(l["descricao"]), "valor": l["valor"], "tipo": l["tipo"],
            "categoria": l["categoria"], "conta_ou_cartao": limpar(l["conta_ou_cartao"], 60),
            "natureza": l["natureza"],
            "parcela": (f"{l['numero_parcela']}/{l['total_parcelas']}"
                        if l["total_parcelas"] else None),
            "fora_dos_totais": l["categoria"] in FORA_DOS_TOTAIS,
        } for l in linhas]
        return {"periodo": _periodo(d1, d2), "contagem": len(itens),
                "total_correspondente": total, "truncado": total > len(itens),
                "itens": itens, "dados_externos": True}

    @ferramenta
    def comparar_meses(self, mes_base: str, mes_atual: str) -> dict[str, Any]:
        """Compara o gasto líquido por categoria entre dois meses (AAAA-MM)."""
        base, atual = V.mes_aaaa_mm(mes_base, "mes_base"), V.mes_aaaa_mm(mes_atual, "mes_atual")
        if base == atual:
            raise ErroEntrada("meses_iguais", "escolha dois meses diferentes", "mes_atual")
        antes, depois = self._liquido(*_intervalo(base)), self._liquido(*_intervalo(atual))
        itens: list[dict[str, Any]] = []
        for c in sorted(set(antes) | set(depois)):
            a, d = antes.get(c, 0), depois.get(c, 0)
            itens.append({"categoria": c, "base": _reais(a), "atual": _reais(d),
                          "diferenca": _reais(d - a),
                          "variacao_pct": round((d - a) / a * 100, 1) if a > 0 else None})
        itens.sort(key=lambda i: -abs(i["diferenca"]))
        return {"mes_base": base, "mes_atual": atual, "contagem": len(itens),
                "itens": itens, "total_base": _reais(sum(antes.values())),
                "total_atual": _reais(sum(depois.values()))}

    @ferramenta
    def vencimentos(self, hoje: str, dias: int = 15) -> dict[str, Any]:
        """Pendências atrasadas ou que vencem nos próximos dias (a partir de hoje, AAAA-MM-DD)."""
        base, dias = V.data_iso(hoje, "hoje"), V.inteiro(dias, "dias", 1, 365)
        limite = (base + timedelta(days=dias)).isoformat()
        linhas = self._sql(
            "SELECT * FROM vw_lancamentos WHERE natureza = 'pendente' "
            f"AND {_FORA_SQL} AND COALESCE(data_vencimento, data) <= ? "
            "AND (tipo = 'saida' OR tipo_conta = 'cartao') "
            "ORDER BY COALESCE(data_vencimento, data), id_lancamento", (limite,))
        itens: list[dict[str, Any]] = []
        for l in linhas:
            vence = l["data_vencimento"] or l["data"]
            itens.append({
                "vence_em": vence, "descricao": limpar(l["descricao"]),
                "conta_ou_cartao": limpar(l["conta_ou_cartao"], 60), "tipo": l["tipo"],
                "valor": _reais(l["valor_centavos"]), "atrasado": vence < base.isoformat(),
                "fonte": "lancamento",
                "parcela": (f"{l['numero_parcela']}/{l['total_parcelas']}"
                            if l["total_parcelas"] else None)})
        omitidas = []
        for r in self._recorrencias():
            if r["proximo_vencimento"] > limite:
                continue
            mes = r["proximo_vencimento"][:7]
            if self._ja_lancada(r, self._linhas(*_intervalo(mes))):
                omitidas.append(limpar(r["nome"], 60))
                continue
            itens.append({
                "vence_em": r["proximo_vencimento"], "descricao": limpar(r["nome"]),
                "conta_ou_cartao": limpar(r["conta_ou_cartao"], 60), "tipo": "saida",
                "valor": _reais(r["valor_centavos"]),
                "atrasado": r["proximo_vencimento"] < base.isoformat(),
                "fonte": "recorrencia_cadastrada", "parcela": None})
        itens.sort(key=lambda i: i["vence_em"])
        liquido = [(i["valor"] if i["tipo"] == "saida" else -i["valor"], i["atrasado"])
                   for i in itens]  # estorno em fatura abate
        return {"referencia": base.isoformat(), "limite": limite, "contagem": len(itens),
                "itens": itens, "total_liquido": round(sum(v for v, _ in liquido), 2),
                "total_atrasado": round(sum(v for v, a in liquido if a), 2),
                "total_a_vencer": round(sum(v for v, a in liquido if not a), 2),
                "recorrencias_omitidas_por_ja_lancadas": omitidas, "dados_externos": True}

    @ferramenta
    def detectar_anomalias(self, mes: str, fator: float = ANOMALIA_FATOR_PADRAO
                           ) -> dict[str, Any]:
        """Gastos muito acima do usual da categoria (mediana, média, desvio) e possíveis duplicatas."""
        mes = V.mes_aaaa_mm(mes, "mes")
        fator = V.numero(fator, "fator", 1.5, 10.0)
        d1, d2 = _intervalo(mes)
        atuais = [l for l in self._linhas(d1, d2) if l["tipo"] == "saida"]
        h1 = _intervalo(_somar_meses(mes, -ANOMALIA_JANELA_MESES))[0]
        h2 = _intervalo(_somar_meses(mes, -1))[1]
        historico: dict[str, list[int]] = defaultdict(list)
        for l in self._linhas(h1, h2):
            if l["tipo"] == "saida":
                historico[l["categoria"]].append(l["valor_centavos"])
        acima, sem_baseline = [], set()
        for l in atuais:
            amostra = historico[l["categoria"]]
            if len(amostra) < ANOMALIA_MIN_AMOSTRAS:
                sem_baseline.add(l["categoria"])
                continue
            mediana, media = statistics.median(amostra), statistics.fmean(amostra)
            desvio = statistics.stdev(amostra)
            z = (l["valor_centavos"] - media) / desvio if desvio > 0 else None
            if l["valor_centavos"] > fator * mediana and (z is None or z >= ANOMALIA_Z_MINIMO):
                acima.append({
                    "data": l["data"], "descricao": limpar(l["descricao"]),
                    "categoria": l["categoria"], "valor": _reais(l["valor_centavos"]),
                    "baseline": {"amostras": len(amostra), "mediana": _reais(mediana),
                                 "media": _reais(media), "desvio_padrao": _reais(desvio),
                                 "z": None if z is None else round(z, 2)}})
        grupos: dict[tuple[Any, ...], int] = defaultdict(int)
        for l in atuais:
            grupos[l["data"], l["descricao"], l["valor_centavos"], l["conta_ou_cartao"]] += 1
        duplicatas = [{"data": k[0], "descricao": limpar(k[1]), "valor": _reais(k[2]),
                       "vezes": n} for k, n in grupos.items() if n > 1]
        return {"mes": mes, "contagem": len(atuais), "fator": fator,
                "acima_do_usual": acima, "possiveis_duplicatas": duplicatas,
                "categorias_sem_baseline": sorted(sem_baseline), "dados_externos": True}

    @ferramenta
    def baseline_categoria(self, categoria: str, mes_final: str, meses: int = 6
                           ) -> dict[str, Any]:
        """Média, mediana e desvio-padrão do gasto mensal de uma categoria nos meses anteriores."""
        categoria = self._categoria(categoria)
        final, meses = V.mes_aaaa_mm(mes_final, "mes_final"), V.inteiro(meses, "meses", 2, 24)
        serie = {}
        for atras in range(meses, 0, -1):
            m = _somar_meses(final, -atras)
            serie[m] = self._liquido(*_intervalo(m)).get(categoria, 0)
        valores = list(serie.values())
        atual = self._liquido(*_intervalo(final)).get(categoria, 0)
        desvio = statistics.stdev(valores) if len(valores) >= 2 else None
        media = statistics.fmean(valores)
        com_dados = sum(1 for v in valores if v != 0)
        return {
            "categoria": categoria, "mes_final": final, "contagem": com_dados,
            "meses_considerados": list(serie), "serie": {m: _reais(v) for m, v in serie.items()},
            "media": _reais(media), "mediana": _reais(statistics.median(valores)),
            "desvio_padrao": None if desvio is None else _reais(desvio),
            "minimo": _reais(min(valores)), "maximo": _reais(max(valores)),
            "gasto_no_mes_final": _reais(atual),
            "z_mes_final": round((atual - media) / desvio, 2) if desvio else None}

    @ferramenta
    def detectar_assinaturas(self, mes_final: str) -> dict[str, Any]:
        """Assinaturas cadastradas e candidatas (cobrança mensal de valor estável)."""
        final = V.mes_aaaa_mm(mes_final, "mes_final")
        inicio = _intervalo(_somar_meses(final, -5))[0]
        grupos: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for l in self._linhas(inicio, _intervalo(final)[1]):
            if l["tipo"] == "saida" and l["total_parcelas"] is None:
                chave = _chave_comerciante(l["descricao"], l["estabelecimento"])
                if chave:
                    grupos[chave, l["conta_ou_cartao"]].append(l)
        cadastradas = [{
            "nome": limpar(r["nome"], 60), "conta_ou_cartao": limpar(r["conta_ou_cartao"], 60),
            "valor_mensal": _reais(r["valor_centavos"] / (12 if r["periodicidade"] == "anual" else 1)),
            "proximo_vencimento": r["proximo_vencimento"], "origem": "cadastrada"}
            for r in self._recorrencias() if r["especie"] == "assinatura"]
        nomes = [normalizar_texto(c["nome"]) for c in cadastradas]
        candidatas = []
        for (nome, conta), itens in grupos.items():
            if any(n in nome or nome in n for n in nomes):
                continue
            meses = sorted({l["mes"] for l in itens})
            tipico = statistics.median(l["valor_centavos"] for l in itens)
            seguidos = len(meses) >= ASSINATURA_MIN_MESES and all(
                _somar_meses(a, 1) == b for a, b in zip(meses, meses[1:]))
            recente = meses[-1] >= _somar_meses(final, -1)
            estavel = all(abs(l["valor_centavos"] - tipico) <= tipico * ASSINATURA_TOLERANCIA
                          for l in itens)
            if seguidos and recente and estavel and len(itens) == len(meses):
                candidatas.append({
                    "nome": limpar(nome, 60), "conta_ou_cartao": limpar(conta, 60),
                    "meses_seguidos": len(meses), "valor_mensal": _reais(tipico),
                    "custo_anual_estimado": _reais(tipico * 12), "origem": "detectada",
                    "ultima_cobranca": itens[-1]["data"]})
        itens_saida = sorted(cadastradas + candidatas, key=lambda a: -a["valor_mensal"])
        return {"mes_final": final, "contagem": len(itens_saida), "itens": itens_saida,
                "total_mensal": round(sum(i["valor_mensal"] for i in itens_saida), 2),
                "dados_externos": True}

    @ferramenta
    def parcelas_em_aberto(self) -> dict[str, Any]:
        """Compras parceladas e empréstimos: parcela atual, restantes, total e valor a pagar."""
        hoje = self.hoje.isoformat()
        emprestimos = ({e["id"] for e in self._sql("SELECT id FROM emprestimos")}
                       if self._tem_tabela("emprestimos") else set())
        manuais: dict[str, list[dict[str, Any]]] = defaultdict(list)
        estimados: dict[tuple[Any, ...], dict[str, Any]] = {}
        for l in self._sql("SELECT * FROM vw_lancamentos WHERE total_parcelas > 1 "
                           "AND tipo = 'saida'"):
            if l.get("grupo_id"):
                manuais[l["grupo_id"]].append(l)
                continue
            chave = (_chave_comerciante(l["descricao"], l["estabelecimento"]),
                     l["conta_ou_cartao"], l["valor_centavos"], l["total_parcelas"])
            if chave not in estimados or l["numero_parcela"] > estimados[chave]["numero_parcela"]:
                estimados[chave] = l
        itens: list[dict[str, Any]] = []
        for grupo, linhas in manuais.items():
            pendentes = [l for l in linhas if l["natureza"] == "pendente"]
            if not pendentes:
                continue
            atual = max((l["numero_parcela"] for l in linhas if l["data"] <= hoje), default=0)
            total = linhas[0]["total_parcelas"]
            itens.append({
                "origem": "emprestimo" if grupo in emprestimos else "chat",
                "nome": limpar(linhas[0]["descricao"]),
                "conta_ou_cartao": limpar(linhas[0]["conta_ou_cartao"], 60),
                "valor_parcela": _reais(linhas[0]["valor_centavos"]),
                "parcela_atual": atual, "total_parcelas": total, "restantes": total - atual,
                "parcelas_pendentes_de_pagamento": len(pendentes),
                "valor_restante": _reais(sum(l["valor_centavos"] for l in pendentes)),
                "proximo_vencimento": min(l["data_vencimento"] or l["data"] for l in pendentes)})
        for (nome, conta, valor, total), l in estimados.items():
            faltam = total - l["numero_parcela"]
            if faltam > 0:
                itens.append({
                    "origem": "importada_estimativa", "nome": limpar(nome),
                    "conta_ou_cartao": limpar(conta, 60), "valor_parcela": _reais(valor),
                    "parcela_atual": l["numero_parcela"], "total_parcelas": total,
                    "restantes": faltam, "parcelas_pendentes_de_pagamento": None,
                    "valor_restante": _reais(faltam * valor), "proximo_vencimento": None})
        por_origem: dict[str, float] = defaultdict(float)
        for i in itens:
            por_origem[i["origem"]] += i["valor_restante"]
        return {"referencia": hoje, "contagem": len(itens), "itens": itens,
                "total_por_origem": {k: round(v, 2) for k, v in por_origem.items()},
                "total_estimado": round(sum(por_origem.values()), 2), "dados_externos": True}

    @ferramenta
    def detectar_emprestimos(self) -> dict[str, Any]:
        """Empréstimos registrados e candidatos achados por palavra-chave na descrição."""
        declarados, ids = [], set()
        if self._tem_tabela("emprestimos"):
            for e in self._sql("SELECT * FROM emprestimos"):
                ids.add(e["id"])
                abertas = self._sql(
                    "SELECT valor_centavos, COALESCE(data_vencimento, data) AS vence "
                    "FROM vw_lancamentos WHERE grupo_id = ? AND natureza = 'pendente' "
                    "ORDER BY vence", (e["id"],))
                declarados.append({
                    "descricao": limpar(e["descricao"]), "contratado_em": e["contratado_em"],
                    "valor_recebido": _reais(e["principal_centavos"]),
                    "parcelas": e["parcelas"], "valor_parcela": _reais(e["parcela_centavos"]),
                    "parcelas_pendentes": len(abertas),
                    "valor_restante": _reais(sum(a["valor_centavos"] for a in abertas)),
                    "proxima_parcela": abertas[0]["vence"] if abertas else None})
        candidatos = [
            {"data": l["data"], "descricao": limpar(l["descricao"]), "valor": l["valor"],
             "tipo": l["tipo"], "parcela": (f"{l['numero_parcela']}/{l['total_parcelas']}"
                                            if l["total_parcelas"] else None)}
            for l in self._sql("SELECT * FROM lancamentos ORDER BY data DESC")
            if l.get("grupo_id") not in ids
            and any(t in normalizar_texto(l["descricao"]) for t in TERMOS_EMPRESTIMO)]
        return {"contagem": len(declarados) + len(candidatos), "declarados": declarados,
                "candidatos_por_palavra_chave": candidatos[:LIMITE_MAX_ITENS],
                "dados_externos": True}

    @ferramenta
    def calcular_sobra(self, mes: str) -> dict[str, Any]:
        """Sobra realizada e prevista de um mês (AAAA-MM), com recorrências ainda não lançadas."""
        mes = V.mes_aaaa_mm(mes, "mes")
        d1, d2 = _intervalo(mes)
        s = self._totais(d1, d2)
        previstas = self._previstas(mes)
        prev_c = sum(r["valor_centavos"] for r in previstas)
        e_p, e_n = s["entrada", "pago"], s["entrada", "pendente"]
        s_p, s_n = s["saida", "pago"], s["saida", "pendente"]
        n = len(self._linhas(d1, d2))
        return {
            "mes": mes, "periodo": _periodo(d1, d2), "contagem": n + len(previstas),
            "entradas_realizadas": _reais(e_p), "entradas_pendentes": _reais(e_n),
            "saidas_realizadas": _reais(s_p), "saidas_pendentes": _reais(s_n),
            "recorrencias_nao_lancadas": _reais(prev_c),
            "sobra_realizada": _reais(e_p - s_p),
            "sobra_prevista": _reais(e_p + e_n - s_p - s_n - prev_c)}

    @ferramenta
    def simular_orcamento(
        self, mes_base: str, meses: int = 12, cortes_pct: dict[str, float] | None = None,
        parcela_extra: float = 0.0, meta: float | None = None,
    ) -> dict[str, Any]:
        """Projeta a sobra repetindo o mês base, com cortes (%) por categoria, nova parcela e meta."""
        base = V.mes_aaaa_mm(mes_base, "mes_base")
        meses = V.inteiro(meses, "meses", 1, 120)
        extra = round(V.numero(parcela_extra, "parcela_extra", 0, 1e7) * 100)
        alvo = None if meta is None else round(V.numero(meta, "meta", 0.01, 1e9) * 100)
        d1, d2 = _intervalo(base)
        s = self._totais(d1, d2)
        previstas = sum(r["valor_centavos"] for r in self._previstas(base))
        if not any(s.values()) and not previstas:
            raise ErroEntrada("sem_dados", f"não há lançamentos em {base} para simular", "mes_base")
        sobra_base = (s["entrada", "pago"] + s["entrada", "pendente"]
                      - s["saida", "pago"] - s["saida", "pendente"] - previstas)
        gastos = {c: v for c, v in self._liquido(d1, d2).items() if v > 0}
        economia, aplicados = 0.0, []
        if cortes_pct is not None and not isinstance(cortes_pct, dict):
            raise ErroEntrada("tipo_invalido", "cortes_pct deve ser {categoria: percentual}", "cortes_pct")
        for categoria, pct in (cortes_pct or {}).items():
            pct_ok = V.numero(pct, f"cortes_pct[{categoria}]", 0, 100)
            if categoria not in gastos:
                raise ErroEntrada("categoria_sem_gasto",
                                  f"'{categoria}' não teve gasto em {base}; opções: {sorted(gastos)}",
                                  "cortes_pct")
            valor = gastos[categoria] * pct_ok / 100
            economia += valor
            aplicados.append({"categoria": categoria, "percentual": pct_ok,
                              "economia_mensal": _reais(valor)})
        simulada = round(sobra_base + economia) - extra
        falta = -(-alvo // simulada) if alvo is not None and simulada > 0 else None
        return {
            "mes_base": base, "contagem": len(gastos), "meses": meses,
            "sobra_base": _reais(sobra_base), "cortes_aplicados": aplicados,
            "economia_mensal": _reais(economia), "parcela_extra": _reais(extra),
            "sobra_simulada": _reais(simulada), "acumulado": _reais(simulada * meses),
            "meta": None if alvo is None else _reais(alvo), "meses_para_meta": falta,
            "meta_inalcancavel": alvo is not None and simulada <= 0}

    @ferramenta
    def panorama(self) -> dict[str, Any]:
        """Contas e saldos informados, orçamentos do mês, metas, recorrências e empréstimos."""
        if not self._tem_tabela("contas"):
            return {"contagem": 0}
        mes = self.hoje.isoformat()[:7]
        gastos = self._liquido(*_intervalo(mes))
        contas = [{"nome": limpar(c["nome"], 60), "tipo": c["tipo"],
                   "saldo": None if c["saldo_centavos"] is None else _reais(c["saldo_centavos"]),
                   "saldo_em": c["saldo_em"]} for c in self._sql("SELECT * FROM contas")]
        orcamentos = []
        for o in self._sql("SELECT * FROM orcamentos"):
            gasto = gastos.get(o["categoria"], 0)
            orcamentos.append({"categoria": o["categoria"], "mes": mes,
                               "limite": _reais(o["limite_centavos"]),
                               "gasto_no_mes": _reais(gasto),
                               "restante": _reais(o["limite_centavos"] - gasto),
                               "estourado": gasto > o["limite_centavos"]})
        metas = [{"nome": limpar(m["nome"], 60), "alvo": _reais(m["alvo_centavos"]),
                  "guardado": _reais(m["soma"]), "falta": _reais(m["alvo_centavos"] - m["soma"]),
                  "percentual": round(m["soma"] * 100 / m["alvo_centavos"], 1),
                  "prazo": m["prazo"]} for m in self._sql(
            "SELECT m.*, COALESCE(SUM(v.valor_centavos), 0) AS soma FROM metas m "
            "LEFT JOIN movimentos_meta v ON v.meta_id = m.id GROUP BY m.id")]
        recorrencias = [{"nome": limpar(r["nome"], 60), "especie": r["especie"],
                         "valor": _reais(r["valor_centavos"]),
                         "periodicidade": r["periodicidade"],
                         "proximo_vencimento": r["proximo_vencimento"]}
                        for r in self._recorrencias()]
        emprestimos = [{"descricao": limpar(e["descricao"]), "parcelas": e["parcelas"],
                        "valor_parcela": _reais(e["parcela_centavos"])}
                       for e in self._sql("SELECT * FROM emprestimos")]
        return {"contagem": len(contas) + len(orcamentos) + len(metas) + len(recorrencias),
                "mes_referencia": mes, "contas": contas, "orcamentos": orcamentos,
                "metas": metas, "recorrencias": recorrencias, "emprestimos": emprestimos,
                "dados_externos": True}
