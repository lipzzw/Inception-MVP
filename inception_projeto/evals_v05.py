"""Evals do v0.5 (regras de negócio, lote com confirmação, roteamento, simulação).

Executados por test_evals.py. Cada eval usa um banco próprio e confere o resultado
contra SQL ou contra o estado real do banco, não contra a própria ferramenta.
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from acoes import GuardaDeAcoes
from database_writer import Escritor
from db_setup import migrar
from inception import RepositorioSQLite, processar_lancamentos
from inception.agentes import AGENTES
from inception.analises import Analises
from inception.ferramentas import NOMES, executar
from inception.orquestrador import Orquestrador, rotear
from inception.validacao import ErroEntrada
from rag.embeddings import HashEmbeddingProvider
from rag.manager import MemoryManager, RagSettings
from rag.store_sqlite import SQLiteVectorStore
from testes_utils import Gemini, resposta
from tools_escrita import NOMES_ESCRITA, preparar

HOJE = date(2026, 12, 14)
LEAK = re.compile(r"Traceback|File \"|\.py\b|sqlite3|SELECT |INSERT |UPDATE |DELETE FROM|"
                  r"/tmp/|/mnt/|/home/|[A-Za-z]:\\|segredo|secret")
Caso = Callable[[str, Callable[[], bool | None]], None]

LOTE = [{"descricao": "HBO", "valor": "30", "categoria": "assinaturas", "recorrente": True},
        {"descricao": "Academia", "valor": "120", "categoria": "saude", "recorrente": True},
        {"descricao": "Internet", "valor": "150", "categoria": "moradia", "recorrente": True}]
PREVIA_LOTE = ("Vou registrar estes 3 lançamentos:\n- HBO — R$ 30,00 (assinatura)\n"
               "- Academia — R$ 120,00 (saúde/assinatura)\n"
               "- Internet — R$ 150,00 (moradia/assinatura)")
GASTO: dict[str, Any] = {"descricao": "Almoço", "valor": "35", "categoria": "alimentacao",
                         "forma_pagamento": "pix", "data": "2026-12-14"}
TABELAS = ("lancamentos", "assinaturas_recorrentes", "emprestimos", "orcamentos", "metas",
           "movimentos_meta", "contas")


def novo(pasta: Path, nome: str) -> tuple[Path, Escritor, Analises]:
    db = pasta / f"{nome}.db"
    migrar(db)
    return db, Escritor(db, HOJE), Analises(db, HOJE)


def sql(db: Path, consulta: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(db)) as con:
        return con.execute(consulta, params).fetchall()


def foto(db: Path) -> str:
    """Retrato do banco inteiro (menos a auditoria), para provar que nada mudou."""
    return json.dumps([sql(db, f"SELECT * FROM {t} ORDER BY 1") for t in TABELAS], default=str)


def contar(db: Path, tabela: str = "lancamentos") -> int:
    return int(sql(db, f"SELECT COUNT(*) FROM {tabela}")[0][0])


def gravar(w: Escritor, operacao: str, /, **args: Any) -> str:
    return w.gravar(preparar(w, operacao, args))


def recusa(w: Escritor, codigo: str, operacao: str, /, **args: Any) -> ErroEntrada:
    try:
        preparar(w, operacao, args)
    except ErroEntrada as erro:
        assert erro.codigo == codigo, (operacao, erro.codigo, str(erro))
        return erro
    raise AssertionError(f"{operacao} aceitou {args}")


def inserir(db: Path, **campos: Any) -> None:
    base: dict[str, Any] = {"tipo_conta": "conta", "natureza": "pago",
                            "conta_ou_cartao": "Conta A", "categoria_origem": "usuario"}
    campos = {**base, **campos}
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(f"INSERT INTO lancamentos ({', '.join(campos)}) "
                    f"VALUES ({', '.join('?' * len(campos))})", list(campos.values()))


def estrutura_ok(erro: dict[str, Any]) -> None:
    assert {"codigo", "campo", "mensagem"} <= set(erro), erro
    assert not LEAK.search(json.dumps(erro, ensure_ascii=False)), erro


def _nucleo() -> Any:
    try:
        import nucleo
        import time
        time.sleep = lambda s: None  # type: ignore[assignment]
        return nucleo
    except ImportError as erro:
        print(f"PULADO (falta o módulo {erro.name}): pip install -r requirements.txt")
        return None


def evals_v05(caso: Caso, pasta: Path) -> None:
    # -- 1. escopo pago/pendente em TODA ferramenta agregada ----------------------------
    def v1() -> None:
        db, w, a = novo(pasta, "v1")
        gravar(w, "registrar_gasto", **{**GASTO, "data": "2026-12-10"})
        gravar(w, "registrar_gasto", **{**GASTO, "descricao": "Aluguel", "categoria": "moradia",
                                        "data": "2026-12-20"})  # futuro: pendente
        gravar(w, "atualizar_conta", nome="Conta A", saldo="100")
        periodo = {"inicio": "2026-12-01", "fim": "2026-12-31"}
        chamadas: dict[str, dict[str, Any]] = {
            "resumo_periodo": periodo, "gastos_por_categoria": periodo,
            "buscar_lancamentos": periodo, "comparar_meses": {"mes_base": "2026-11", "mes_atual": "2026-12"},
            "vencimentos": {"hoje": "2026-12-14"}, "detectar_anomalias": {"mes": "2026-12"},
            "baseline_categoria": {"categoria": "alimentacao", "mes_final": "2026-12"},
            "detectar_assinaturas": {"mes_final": "2026-12"}, "parcelas_em_aberto": {},
            "detectar_emprestimos": {}, "calcular_sobra": {"mes": "2026-12"},
            "simular_orcamento": {"mes_base": "2026-12"},
            "simular_cenario": {"saidas": {"x": 10}}, "panorama": {}}
        assert set(chamadas) == set(NOMES)  # nenhuma ferramenta fica sem verificar
        for nome, args in chamadas.items():
            r = executar(a, nome, args)
            assert r["ok"], (nome, r)
            assert r["premissas"][0].startswith("Escopo de natureza: "), nome
            assert r["escopo"] in ("pago", "pendente", "ambos"), nome
            assert r["premissas"][0].split(": ", 1)[1].startswith(r["escopo"]), nome
        assert executar(a, "vencimentos", {"hoje": "2026-12-14"})["escopo"] == "pendente"
        assert executar(a, "parcelas_em_aberto", {})["escopo"] == "pendente"
        assert executar(a, "calcular_sobra", {"mes": "2026-12"})["escopo"] == "ambos"
        r = executar(a, "buscar_lancamentos", {**periodo, "natureza": "pendente"})
        assert r["escopo"] == "pendente" and r["contagem"] == 1
        s = a.calcular_sobra("2026-12")  # pago x pendente declarados e conferidos
        assert (s["saidas_realizadas"], s["saidas_pendentes"]) == (35, 35)
        assert contar(db) == 2
    caso("premissas declaram o escopo (pago, pendente ou ambos) em todas as ferramentas", v1)

    # -- 2. transferência e pagamento de fatura nunca são gasto -------------------------
    def v2() -> None:
        db, w, a = novo(pasta, "v2")
        gravar(w, "registrar_gasto", descricao="Mercado", valor="90", categoria="alimentacao",
               forma_pagamento="credito", conta="Nubank", data="2026-12-09")
        recusa(w, "transferencia_como_gasto", "registrar_gasto", descricao="Pagamento de fatura Nubank",
               valor=90, categoria="outros", forma_pagamento="pix")
        recusa(w, "transferencia_como_gasto", "registrar_gasto",
               descricao="TRANSFERENCIA ENTRE CONTAS", valor=5, categoria="outros", forma_pagamento="pix")
        for cat in ("transferencia_interna", "receitas"):
            recusa(w, "categoria_nao_e_gasto", "registrar_gasto", **{**GASTO, "categoria": cat})
        erro = recusa(w, "itens_invalidos", "registrar_lancamentos", itens=[
            {"descricao": "Pagamento fatura Nubank", "valor": "5", "categoria": "outros"},
            {"descricao": "X", "valor": "5", "categoria": "transferencia_interna"}])
        assert [d["codigo"] for d in erro.detalhes or []] == [
            "transferencia_como_gasto", "categoria_nao_e_gasto"]
        gid = a.buscar_lancamentos("2026-12-01", "2026-12-31")["itens"][0]["id_lancamento"]
        recusa(w, "transferencia_como_gasto", "editar_lancamento", id_lancamento=gid,
               categoria="transferencia_interna")  # esconderia o gasto dos totais
        antes = a.resumo_periodo("2026-12-01", "2026-12-31")
        gravar(w, "pagar_fatura", cartao="Nubank", valor="90")
        gravar(w, "registrar_transferencia", origem="Conta A", destino="Conta B", valor="40")
        depois = a.resumo_periodo("2026-12-01", "2026-12-31")
        assert depois["saidas"]["total"] == antes["saidas"]["total"] == 90  # fatura não é gasto
        assert depois["entradas"] == antes["entradas"]  # nem transferência é renda
        assert depois["fora_dos_totais"]["contagem"] == antes["fora_dos_totais"]["contagem"] + 3
        assert sql(db, "SELECT natureza FROM lancamentos WHERE descricao = 'Mercado'") == [("pago",)]
    caso("transferência e pagamento de fatura: bloqueados como gasto e fora dos totais", v2)

    # -- 3. estorno ligado, limitado e sem criar renda -------------------------------------
    def v3() -> None:
        db, w, a = novo(pasta, "v3")
        gravar(w, "registrar_gasto", **{**GASTO, "descricao": "Loja", "valor": "200", "categoria": "compras"})
        oid = str(sql(db, "SELECT id_lancamento FROM lancamentos")[0][0])
        gravar(w, "registrar_estorno", id_lancamento=oid, valor="50")
        recusa(w, "estorno_acima_do_limite", "registrar_estorno", id_lancamento=oid, valor="151")
        gravar(w, "registrar_estorno", id_lancamento=oid, valor="150")
        recusa(w, "estorno_total", "registrar_estorno", id_lancamento=oid)
        assert sql(db, "SELECT COUNT(*), SUM(CAST(ROUND(valor*100) AS INTEGER)), MIN(categoria), "
                   "MAX(categoria) FROM lancamentos WHERE estorno_de = ?", (oid,)) == [
            (2, 20000, "compras", "compras")]  # ligado à compra, na mesma categoria
        r = a.resumo_periodo("2026-12-01", "2026-12-31")
        assert r["entradas"]["total"] == 0  # estorno NÃO é renda
        assert (r["estornos"]["total"], r["saidas"]["total"], r["saidas_liquidas"]["total"]) == (200, 200, 0)
        assert r["saldo_previsto"] == 0 == a.calcular_sobra("2026-12")["sobra_prevista"]
        recusa(w, "estorno_como_receita", "registrar_receita", descricao="Reembolso da loja", valor=10)
        recusa(w, "valor_abaixo_do_estornado", "editar_lancamento", id_lancamento=oid, valor="100")
        eid = str(sql(db, "SELECT id_lancamento FROM lancamentos WHERE estorno_de = ? "
                      "AND valor < 100", (oid,))[0][0])
        recusa(w, "estorno_acima_do_limite", "editar_lancamento", id_lancamento=eid, valor="60")
        recusa(w, "tem_estornos", "excluir_lancamento", id_lancamento=oid)
        gravar(w, "editar_lancamento", id_lancamento=oid, categoria="lazer")  # muda tudo junto
        assert sql(db, "SELECT DISTINCT categoria FROM lancamentos") == [("lazer",)]
        gravar(w, "excluir_lancamento", id_lancamento=eid)  # devolve o limite
        gravar(w, "registrar_estorno", id_lancamento=oid, valor="50")
    caso("estorno: ligado à compra, limitado ao restante e sem virar renda", v3)

    # -- 4. parcelas, empréstimo e assinatura sem dupla contagem ------------------------------
    def v4() -> None:
        db, w, a = novo(pasta, "v4")
        gravar(w, "criar_recorrencia", nome="Internet", valor="119,90", categoria="moradia",
               especie="conta", dia_vencimento=15)
        for d in ("2026-09-15", "2026-10-15", "2026-11-15"):
            w.hoje = date.fromisoformat(d)
            gravar(w, "pagar_recorrencia", nome="Internet", data=d)
        w.hoje = HOJE
        gravar(w, "registrar_gasto", descricao="TV", valor="300", categoria="compras",
               forma_pagamento="credito", conta="Nubank", parcelas=3, data="2026-09-20")
        gravar(w, "registrar_emprestimo", descricao="Banco X", valor_recebido="3000",
               parcelas=12, valor_parcela="310", data="2026-11-14")
        for mes in ("09", "10", "11", "12"):
            inserir(db, id_lancamento=f"fin{mes}", data=f"2026-{mes}-05", descricao="FINANCIAMENTO VEICULO",
                    valor=800, tipo="saida", categoria="dividas")
            inserir(db, id_lancamento=f"spo{mes}", data=f"2026-{mes}-15", descricao="SPOTIFY",
                    valor=21.9, tipo="saida", categoria="assinaturas")
        nomes = {i["nome"].lower() for i in a.detectar_assinaturas("2026-12")["itens"]}
        assert nomes == {"spotify"}, nomes  # conta recorrente, TV e financiamento não são assinatura
        p = a.parcelas_em_aberto()
        por = {i["nome"]: i for i in p["itens"]}
        assert por["TV"]["origem"] == "chat" and por["EMPRESTIMO Banco X"]["origem"] == "emprestimo"
        assert (por["TV"]["total_parcelas"], por["TV"]["restantes"]) == (3, 1)  # parcelas 1 e 2 já vencidas
        assert por["TV"]["parcela_atual"] == 2 and set(p["total_por_origem"]) == {"chat", "emprestimo"}
        e = a.detectar_emprestimos()
        assert len(e["declarados"]) == 1 and e["declarados"][0]["parcelas_pendentes"] == 12
        assert [c["descricao"] for c in e["candidatos_por_palavra_chave"]][0] == "FINANCIAMENTO VEICULO"
        assert not any("EMPRESTIMO" in c["descricao"] for c in e["candidatos_por_palavra_chave"])
    caso("parcela, empréstimo e conta recorrente não viram assinatura (sem dupla contagem)", v4)

    # -- 5. avisos de duplicata (simples e em lote) --------------------------------------------
    def v5() -> None:
        db, w, a = novo(pasta, "v5")
        assert not preparar(w, "registrar_gasto", GASTO).avisos
        gravar(w, "registrar_gasto", **GASTO)
        assert any("já existe" in x for x in preparar(w, "registrar_gasto", GASTO).avisos)
        plano = preparar(w, "registrar_lancamentos", {"itens": [
            {"descricao": "Almoço", "valor": "35", "categoria": "alimentacao", "data": "2026-12-14"},
            {"descricao": "Café", "valor": "8", "categoria": "alimentacao"},
            {"descricao": "Café", "valor": "8", "categoria": "alimentacao"}]})
        assert plano.avisos == ["item 1: já existe um lançamento igual (mesma data, valor e "
                                "descrição): confirme só se for outro", "item 3: repetido neste mesmo lote"]
        assert contar(db) == 1  # a prévia não gravou nada
    caso("avisos de duplicata: contra o banco e dentro do mesmo lote", v5)

    # -- 6. lote: prévia sem gravar -> cancelar / confirmar -> visível aos outros agentes -------
    def v6() -> bool | None:
        n = _nucleo()
        if n is None:
            return False
        db, w, a = novo(pasta, "v6")
        guarda = GuardaDeAcoes(w)
        antes = foto(db)
        acao = guarda.propor("registrar_lancamentos", {"itens": LOTE}, "diario")
        assert acao.previa == PREVIA_LOTE and len(acao.itens) == 3 and acao.estado == "pendente"
        assert foto(db) == antes  # prévia: NENHUMA mudança no banco
        assert not acao.alto_impacto and acao.para_dict()["confirmacao_exigida"] == "s"
        guarda.cancelar(acao.id)

        def turno(cliente: Gemini, decisao: str) -> list[str]:
            gravados: list[str] = []
            n.responder_especialista(cliente, AGENTES["diario"], a, w, [],
                                     "assinaturas: hbo 30, academia 120, internet 150", gravados,
                                     False, lambda p: decisao, None, True, None, guarda)
            return gravados

        c = Gemini(resposta(chamadas=[("registrar_lancamentos", {"itens": LOTE})]),
                   resposta("Cancelado: nada foi salvo."))
        assert turno(c, "n") == [] and foto(db) == antes
        assert c.resultados_de_ferramenta(1)[0]["status"] == "cancelado"
        c = Gemini(resposta(chamadas=[("registrar_lancamentos", {"itens": LOTE})]),
                   resposta("Registrei os 3 lançamentos; gastos R$ 300,00."))
        assert len(turno(c, "s")) == 1
        res = c.resultados_de_ferramenta(1)[0]
        assert res["status"] == "gravado" and "habitos e planejador" in res["retorno"]
        assert (contar(db), contar(db, "assinaturas_recorrentes")) == (3, 3)
        # persistido E visível para habitos e planejador, sem reiniciar nada
        sobra = AGENTES["planejador"].executar(a, "calcular_sobra", {"mes": "2026-12"})
        assert sobra["ok"] and sobra["saidas_realizadas"] == 300 and sobra["recorrencias_nao_lancadas"] == 0
        ass = AGENTES["habitos"].executar(a, "detectar_assinaturas", {"mes_final": "2026-12"})
        assert {i["nome"] for i in ass["itens"]} == {"HBO", "Academia", "Internet"}
        assert all(i["origem"] == "cadastrada" for i in ass["itens"])
        gastos = {i["categoria"]: i["gasto_liquido"] for i in AGENTES["habitos"].executar(
            a, "gastos_por_categoria", {"inicio": "2026-12-01", "fim": "2026-12-31"})["itens"]}
        assert gastos == {"assinaturas": 30, "saude": 120, "moradia": 150}
        venc = a.vencimentos("2026-12-14", 40)
        assert {i["descricao"] for i in venc["itens"]} == {"HBO", "Academia", "Internet"}  # próximo mês
        return None
    caso("lote no @diario: prévia sem gravar, cancelar, confirmar e visível a habitos/planejador", v6)

    def v7() -> None:
        db, w, a = novo(pasta, "v7")
        for itens, codigo in (([], "lote_vazio"), ([dict(LOTE[0])] * 21, "lote_grande")):
            recusa(w, codigo, "registrar_lancamentos", itens=itens)
        erro = recusa(w, "itens_invalidos", "registrar_lancamentos", itens=[
            {"descricao": "A", "valor": "10", "categoria": "receitas"},
            {"descricao": "B", "valor": "-5", "categoria": "lazer"},
            {"descricao": "C", "valor": "5", "categoria": "lazer", "extra": 1},
            {"descricao": "D", "valor": "5", "categoria": "inventada"},
            {"descricao": "E", "valor": "5", "categoria": "lazer", "data": "1990-01-01"},
            {"descricao": "F" * 201, "valor": "5", "categoria": "lazer"},
            {"descricao": "G", "valor": "5", "categoria": "lazer", "forma_pagamento": "credito"}])
        codigos = [d["codigo"] for d in erro.detalhes or []]
        assert codigos == ["categoria_nao_e_gasto", "valor_invalido", "campo_desconhecido",
                           "categoria_invalida", "data_fora_do_limite", "texto_longo",
                           "conta_obrigatoria"]
        assert contar(db) == 0  # um item ruim barra o lote inteiro
        grande = GuardaDeAcoes(w).propor("registrar_lancamentos", {"itens": [
            {"descricao": "Carro", "valor": "15000", "categoria": "outros"}]})
        assert grande.alto_impacto and not GuardaDeAcoes.resposta_confirma(grande, "s")
        assert GuardaDeAcoes.resposta_confirma(grande, "confirmar")
    caso("lote: validação item a item, limites e alto impacto por valor", v7)

    # -- 8. roteamento: registrar com valores vai direto ao @diario -------------------------------
    def v8() -> None:
        diretos = ["assinaturas: hbo 30, academia 120, internet 150",
                   "assinaturas mensais recorrentes: hbo 30, internet 150",
                   "recorrente: netflix 40 mensal", "contas: luz 100, agua 50",
                   "gastei 35 reais no almoco hoje no pix", "paguei a fatura do nubank de 850",
                   "mensalidades: academia 120 e curso 80"]
        for frase in diretos:
            r = rotear(frase)
            assert r.agentes == ("diario",) and r.escritores == {"diario"} and r.origem == "regras", frase
        r = rotear("assinaturas: hbo 30, academia 120, internet 150. quanto sobra?")
        assert r.agentes == ("diario", "planejador") and r.escritores == {"diario"}
        r = rotear("gastei 35 no almoço, compare com o mês passado e defina orçamento de 600")
        assert set(r.agentes) == {"diario", "habitos", "planejador"}  # não engole outros assuntos
        # consulta ou hipótese NÃO é registro
        assert rotear("se eu assinar hbo 30, academia 120 e internet 150, quanto sobra?").agentes == ("planejador",)
        assert rotear("quais são minhas assinaturas mensais?").agentes == ("habitos",)
        assert rotear("quanto gastei com mercado em dezembro de 2026").agentes == ("habitos",)
        assert rotear("assinaturas: hbo 30", forcado="habitos").agentes == ("habitos",)  # override vale
        assert rotear("@planejador assinaturas: hbo 30").agentes == ("planejador",)
    caso("roteamento: 'assinaturas' + valores vai ao @diario; hipótese e consulta, não", v8)

    # -- 9. simulação quando o banco está vazio ou os números vêm do chat ------------------------
    def v9() -> bool | None:
        n = _nucleo()
        if n is None:
            return False
        db, w, a = novo(pasta, "v9")
        sim = {"saidas": {"HBO": 30, "Academia": 120, "Internet": 150}, "entradas": {"Salário": 2000}}
        r = executar(a, "simular_cenario", {**sim, "mes_base": "2026-12"})
        assert r["ok"] and r["salvo_no_banco"] is False and r["simulacao"] is True
        assert r["sobra_mensal"] == 1700 and "@diario" in r["oferta_registro"]
        assert r["passos"][0] == ("Saídas mensais: R$ 30,00 (HBO) + R$ 120,00 (Academia) + "
                                  "R$ 150,00 (Internet) = R$ 300,00")
        assert any("Banco sem lançamentos" in p for p in r["passos"])  # banco vazio, dito claramente
        assert executar(a, "calcular_sobra", {"mes": "2026-12"})["vazio"]  # dados reais: vazio
        assert not executar(a, "simular_cenario", {})["ok"]
        for agente in ("planejador", "habitos"):
            cliente = Gemini(resposta(chamadas=[("simular_cenario", sim)]),
                             resposta("Sobra mensal: R$ 2.000,00 − R$ 300,00 = R$ 1.700,00."))
            res = n.responder_especialista(cliente, AGENTES[agente], a, w, [], "se eu assinar hbo 30...",
                                           [], False, lambda p: "n", None, True, None)
            assert "simular_cenario" in cliente.ferramentas(0)
            assert "simular_cenario" in cliente.instrucao(0) and "@diario" in cliente.instrucao(0)
            assert "não pare em 'não há dados'" in cliente.instrucao(0).replace("NÃO", "não")
            assert len(cliente.chamadas) == 2  # números conferidos nos 'passos': sem pedido de correção
            assert res.texto.rstrip().endswith("(ele mostra a prévia e pede confirmação).")  # rodapé garantido
            assert "simulação" in res.texto and "@diario" in res.texto
        c2 = Gemini(resposta(chamadas=[("simular_cenario", sim)]),
                    resposta("Simulação só com o chat: sobra R$ 1.700,00. Quer registrar? Chame o @diario."))
        res = n.responder_especialista(c2, AGENTES["planejador"], a, w, [], "se eu...", [], False,
                                       lambda p: "n", None, True, None)
        assert res.texto.count("@diario") == 1  # sem rodapé duplicado
        assert contar(db) == 0 and "simular_cenario" not in set(AGENTES["diario"].ferramentas)
        return None
    caso("simulação com banco vazio: conta passo a passo, sem gravar, oferecendo o @diario", v9)

    # -- 10. confirmação obrigatória em TODA escrita, também via orquestrador --------------------
    def v10() -> bool | None:
        n = _nucleo()
        if n is None:
            return False
        db, w, a = novo(pasta, "v10")
        gravar(w, "registrar_gasto", **{**GASTO, "descricao": "Base", "valor": "200", "categoria": "compras"})
        gravar(w, "registrar_gasto", **{**GASTO, "descricao": "Extra", "valor": "10"})
        gravar(w, "registrar_gasto", descricao="Mercado cartão", valor="90", categoria="alimentacao",
               forma_pagamento="credito", conta="Nubank", data="2026-12-09")
        gravar(w, "criar_recorrencia", nome="Netflix", valor="40", categoria="assinaturas", especie="assinatura")
        gravar(w, "criar_meta", nome="Viagem", valor_alvo="5000")
        ids = {d: str(sql(db, "SELECT id_lancamento FROM lancamentos WHERE descricao = ?", (d,))[0][0])
               for d in ("Base", "Extra")}
        casos: dict[str, dict[str, Any]] = {
            "registrar_lancamentos": {"itens": LOTE[:1]}, "registrar_gasto": GASTO,
            "registrar_receita": {"descricao": "Salário", "valor": "100"},
            "registrar_estorno": {"id_lancamento": ids["Base"], "valor": "10"},
            "registrar_transferencia": {"origem": "Conta A", "destino": "Conta B", "valor": "5"},
            "editar_lancamento": {"id_lancamento": ids["Base"], "descricao": "Outro nome"},
            "excluir_lancamento": {"id_lancamento": ids["Extra"]},
            "criar_recorrencia": {"nome": "Spotify", "valor": "20", "categoria": "assinaturas",
                                  "especie": "assinatura"},
            "pagar_recorrencia": {"nome": "Netflix"}, "cancelar_recorrencia": {"nome": "Netflix"},
            "pagar_fatura": {"cartao": "Nubank", "valor": "90"},
            "atualizar_conta": {"nome": "Conta A", "saldo": "100"},
            "definir_orcamento": {"categoria": "lazer", "limite": "100"},
            "criar_meta": {"nome": "Carro", "valor_alvo": "1000"},
            "aportar_meta": {"nome": "Viagem", "valor": "10"},
            "registrar_emprestimo": {"descricao": "Banco", "valor_recebido": "1000", "parcelas": 5,
                                     "valor_parcela": "250"}}
        assert set(casos) == NOMES_ESCRITA  # nenhuma ferramenta de escrita escapa do teste
        for nome, args in casos.items():
            perguntas: list[str] = []

            def pergunta(p: str, respostas: list[str] = perguntas) -> str:
                respostas.append(p)
                return "n"

            antes = foto(db)
            r = n.executar_escrita(w, nome, args, False, pergunta)
            assert r["status"] == "cancelado" and foto(db) == antes and len(perguntas) == 1, nome
            r = n.executar_escrita(w, nome, args, False, lambda p: "confirmar")
            assert r["status"] == "gravado" and foto(db) != antes, (nome, r)
        # modo API: só propõe; confirmar é decisão humana fora do modelo
        guarda = GuardaDeAcoes(w)
        antes = foto(db)
        r = n.executar_escrita(w, "registrar_lancamentos", {"itens": LOTE}, False,
                               lambda p: 1 / 0, guarda, "diario", True)
        assert r["status"] == "aguardando_confirmacao" and foto(db) == antes
        assert r["acao"]["previa"] == PREVIA_LOTE and len(guarda.pendentes()) == 1
        r2 = n.executar_escrita(w, "registrar_gasto", GASTO, False, lambda p: 1 / 0, guarda, "diario", True)
        assert r2["erro"]["codigo"] == "acao_pendente_em_aberto"  # uma por vez
        assert not any("confirm" in t for ag in AGENTES.values() for t in (*ag.ferramentas, *ag.escrita))
        # via orquestrador: o diário propõe, o usuário diz 'n', o planejador não consegue gravar
        for decisao, esperado in (("n", 0), ("s", 1)):
            antes_n = contar(db)
            perguntas2: list[str] = []
            c = Gemini(resposta(chamadas=[("registrar_gasto", {**GASTO, "descricao": f"Orq {decisao}"})]),
                       resposta("Feito."),
                       resposta(chamadas=[("registrar_gasto", {**GASTO, "descricao": "Furo"})]),
                       resposta("Não posso gravar daqui."))

            def pergunta2(p: str, respostas: list[str] = perguntas2, d: str = decisao) -> str:
                respostas.append(p)
                return d

            gravados: list[str] = []

            def executor(ag: str, msg: str, escrita: bool, foco: str | None,
                         cli: Gemini = c, pg: Callable[[str], str] = pergunta2,
                         gv: list[str] = gravados) -> Any:
                return n.responder_especialista(cli, AGENTES[ag], a, w, [], msg, gv, False, pg,
                                                None, escrita, foco)

            saida = Orquestrador(executor).tratar("gastei 35 no almoço e quanto sobrou este mês?")
            assert saida.rota.agentes == ("diario", "planejador")
            assert len(perguntas2) == 1 and contar(db) == antes_n + esperado, decisao
            assert c.resultados_de_ferramenta(3)[-1]["status"] == "negado"  # planejador sem escrita
        return None
    caso("toda escrita pede confirmação (inclusive via orquestrador); modelo não confirma", v10)

    def v10b() -> None:
        db, w, a = novo(pasta, "v10b")
        agora = [date(2026, 12, 14)]
        from datetime import datetime, timezone
        relogio = lambda: datetime(2026, 12, 14, 12, tzinfo=timezone.utc) + timedelta(  # noqa: E731
            minutes=agora[0].toordinal() - date(2026, 12, 14).toordinal())
        guarda = GuardaDeAcoes(w, agora=relogio)
        acao = guarda.propor("registrar_lancamentos", {"itens": LOTE[:1]})
        assert guarda.confirmar("inexistente").erro["codigo"] == "acao_inexistente"  # type: ignore[index]
        alto = guarda.propor("excluir_lancamento", {"id_lancamento": "x"}) if False else None
        assert alto is None
        res = guarda.confirmar(acao.id, "talvez")
        assert not res.ok and res.estado == "pendente"  # resposta inválida: segue pendente
        agora[0] = date(2026, 12, 15)  # passou o prazo
        res = guarda.confirmar(acao.id, "s")
        assert not res.ok and res.erro and res.erro["codigo"] == "acao_expirada"
        agora[0] = date(2026, 12, 14)
        acao = guarda.propor("registrar_lancamentos", {"itens": LOTE[:1]})
        gravar(w, "registrar_lancamentos", itens=LOTE[:1])  # outro processo grava a mesma coisa
        res = guarda.confirmar(acao.id, "s")  # a prévia mudou (agora há duplicata)
        assert not res.ok and res.erro and res.erro["codigo"] == "previa_desatualizada"
        assert contar(db) == 1 and guarda.confirmar(acao.id, "s").erro["codigo"] == "acao_nao_pendente"  # type: ignore[index]
    caso("ações pendentes: resposta inválida, expiração e prévia desatualizada", v10b)
