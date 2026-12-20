"""Testa o GuardaDeAcoes e o registro em lote, sem internet: python test_acoes.py"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import tools_escrita
from acoes import GuardaDeAcoes
from database_writer import MAX_LOTE, Escritor
from db_setup import migrar
from inception.agentes import AGENTES

HOJE = date(2026, 12, 14)


class Relogio:
    def __init__(self) -> None:
        self.agora = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.agora


def contar(banco: Path, where: str = "1") -> int:
    with closing(sqlite3.connect(banco)) as con:
        return int(con.execute(f"SELECT count(*) FROM lancamentos WHERE {where}").fetchone()[0])


def gasto(descricao: str = "Almoço", valor: str = "35,00") -> dict[str, Any]:
    return {"descricao": descricao, "valor": valor, "categoria": "alimentacao",
            "forma_pagamento": "pix"}


def principal(banco: Path) -> None:
    relogio = Relogio()
    w = Escritor(banco, HOJE)
    g = GuardaDeAcoes(w, agora=relogio, ttl=timedelta(minutes=10))

    # propor não grava; a prévia é JSON puro para a API/PWA
    a = g.propor("registrar_gasto", gasto(), origem="diario")
    assert contar(banco) == 0 and a.estado == "pendente" and not a.alto_impacto
    d = a.para_dict()
    assert json.loads(json.dumps(d))["confirmacao_exigida"] == "s"
    assert d["origem"] == "diario" and any(x["campo"] == "Valor total" for x in d["linhas"])

    # confirmação inválida não grava nem consome a ação
    r = g.confirmar(a.id, "talvez")
    assert not r.ok and r.erro and r.erro["codigo"] == "confirmacao_invalida"
    assert contar(banco) == 0 and g.obter(a.id).estado == "pendente"  # type: ignore[union-attr]
    r = g.confirmar(a.id, "s")
    assert r.ok and r.estado == "confirmada" and contar(banco) == 1
    # a mesma ação não grava duas vezes
    r = g.confirmar(a.id, "s")
    assert not r.ok and r.erro and r.erro["codigo"] == "acao_nao_pendente"
    assert contar(banco) == 1

    # cancelar
    b = g.propor("registrar_gasto", gasto("Cinema", "50"))
    assert g.cancelar(b.id).ok and not g.confirmar(b.id, "s").ok and contar(banco) == 1
    assert not g.cancelar("nao-existe").ok
    assert g.confirmar("nao-existe", "s").erro["codigo"] == "acao_inexistente"  # type: ignore[index]

    # expira
    c = g.propor("registrar_gasto", gasto("Lanche", "12"))
    relogio.agora += timedelta(minutes=11)
    r = g.confirmar(c.id, "s")
    assert not r.ok and r.estado == "expirada" and r.erro["codigo"] == "acao_expirada"  # type: ignore[index]
    assert contar(banco) == 1 and not g.pendentes()

    # prévia desatualizada: surgiu uma duplicata entre propor e confirmar
    d1 = g.propor("registrar_gasto", gasto("Pizza", "80"))
    w.gravar(tools_escrita.preparar(w, "registrar_gasto", gasto("Pizza", "80")))
    r = g.confirmar(d1.id, "s")
    assert not r.ok and r.erro["codigo"] == "previa_desatualizada"  # type: ignore[index]
    assert contar(banco, "descricao = 'Pizza'") == 1

    # alto impacto: só a palavra 'confirmar' vale ('s' e 'sim' não)
    idl = w._consultar("SELECT id_lancamento FROM lancamentos LIMIT 1")[0][0]
    e = g.propor("excluir_lancamento", {"id_lancamento": idl})
    assert e.alto_impacto and e.para_dict()["confirmacao_exigida"] == "confirmar"
    for fraco in ("s", "sim", "ok", ""):
        r = g.confirmar(e.id, fraco)
        assert not r.ok and r.erro["codigo"] == "confirmacao_invalida"  # type: ignore[index]
    antes = contar(banco)
    assert g.confirmar(e.id, "CONFIRMAR").ok and contar(banco) == antes - 1
    # valor a partir de R$ 10.000 também é alto impacto
    assert g.propor("registrar_receita", {"descricao": "Bônus", "valor": "10000"}).alto_impacto

    # proposta inválida levanta erro e não deixa ação pendente
    pendentes = len(g.pendentes())
    for nome, args in (("registrar_gasto", {"descricao": "x"}),
                       ("registrar_gasto", {**gasto(), "valor": "-5"}),
                       ("ferramenta_inexistente", {})):
        try:
            g.propor(nome, args)
            raise AssertionError(f"deveria falhar: {nome}")
        except (ValueError, TypeError):
            pass
    assert len(g.pendentes()) == pendentes


def lote(banco: Path) -> None:
    w = Escritor(banco, HOJE)
    g = GuardaDeAcoes(w)
    itens = [
        {"tipo": "gasto", **gasto("Almoço", "35,00")},
        {"tipo": "gasto", "descricao": "Uber", "valor": "18,90",
         "categoria": "transporte", "forma_pagamento": "pix"},
        {"tipo": "receita", "descricao": "Freela", "valor": "500"},
    ]
    a = g.propor("registrar_lote", {"itens": itens})
    assert contar(banco) == 0 and len(a.itens) == 3 and not a.alto_impacto
    assert [i["n"] for i in a.itens] == [1, 2, 3]
    assert "R$ 53,90" in a.previa and "R$ 500,00" in a.previa and "Uber" in a.previa
    r = g.confirmar(a.id, "s")
    assert r.ok and "3 lançamento(s)" in (r.retorno or "") and contar(banco) == 3
    with closing(sqlite3.connect(banco)) as con:
        aud = con.execute("SELECT operacao, detalhes FROM auditoria "
                          "WHERE operacao = 'registrar_lote'").fetchall()
    assert len(aud) == 1 and json.loads(aud[0][1])["quantidade"] == 3

    # tudo ou nada na preparação: um item ruim derruba o lote inteiro, com o número do item
    ruim = [{"tipo": "gasto", **gasto("Ok")}, {"tipo": "gasto", "descricao": "Sem valor",
            "categoria": "lazer", "forma_pagamento": "pix"}]
    for lista, trecho in ((ruim, "item 2"),
                          ([{"tipo": "gasto", **gasto(), "valor": "-3"}], "item 1"),
                          ([{"tipo": "outro", "descricao": "x", "valor": "1"}], "tipo"),
                          ([{"tipo": "gasto", **gasto(), "extra": 1}], "desconhecidos"),
                          ([{"tipo": "gasto", **gasto(), "categoria": "receitas"}], "item 1"),
                          (["texto"], "objeto"), ([], "pelo menos 1"),
                          ([{"tipo": "receita", "descricao": "x", "valor": "1"}] * (MAX_LOTE + 1),
                           "no máximo")):
        try:
            g.propor("registrar_lote", {"itens": lista})
            raise AssertionError(f"deveria falhar: {trecho}")
        except ValueError as erro:
            assert trecho in str(erro), (trecho, erro)
    assert contar(banco) == 3
    # exatamente no limite funciona
    cheio = [{"tipo": "receita", "descricao": f"R{i}", "valor": "1"} for i in range(MAX_LOTE)]
    assert len(g.propor("registrar_lote", {"itens": cheio}).itens) == MAX_LOTE

    # um erro durante a gravação desfaz o lote inteiro (uma transação)
    plano = w.registrar_lote([{"tipo": "gasto", **gasto("A1", "1")},
                              {"tipo": "gasto", **gasto("A2", "2")}])
    original = w._inserir
    chamadas = {"n": 0}

    def falha(con: sqlite3.Connection, **campos: Any) -> str:
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise sqlite3.IntegrityError("simulado")
        return original(con, **campos)

    w._inserir = falha  # type: ignore[method-assign]
    try:
        w.gravar(plano)
        raise AssertionError("deveria falhar")
    except sqlite3.IntegrityError:
        pass
    w._inserir = original  # type: ignore[method-assign]
    assert contar(banco, "descricao IN ('A1', 'A2')") == 0

    # lote com duplicata interna avisa; total alto exige 'confirmar'
    dup = g.propor("registrar_lote", {"itens": [{"tipo": "gasto", **gasto("Café", "9")}] * 2})
    assert any("igual a outro item" in x for x in dup.avisos)
    alto = g.propor("registrar_lote", {"itens": [
        {"tipo": "receita", "descricao": "Venda A", "valor": "6000"},
        {"tipo": "gasto", "descricao": "Compra B", "valor": "10000",
         "categoria": "compras", "forma_pagamento": "pix"}]})
    assert alto.alto_impacto and not g.confirmar(alto.id, "s").ok and contar(banco) == 3

    # texto malicioso na descrição é só dado
    mal = g.propor("registrar_lote", {"itens": [
        {"tipo": "gasto", **gasto("x'); DROP TABLE lancamentos;--", "1")}]})
    assert g.confirmar(mal.id, "s").ok and contar(banco) == 4

    # permissões: só o agente diário tem o lote
    assert "registrar_lote" in tools_escrita.NOMES_ESCRITA
    quem = [n for n, ag in AGENTES.items() if "registrar_lote" in ag.escrita]
    assert quem == ["diario"], quem
    esquema = next(d for d in tools_escrita.DEFINICOES if d["name"] == "registrar_lote")
    assert esquema["input_schema"]["properties"]["itens"]["maxItems"] == MAX_LOTE


def pelo_chat(banco: Path) -> None:
    """O terminal usa a mesma trava: lote com 'sim', cancelado e alto impacto."""
    try:
        import chat
    except ImportError as erro:
        print(f"PULADO o teste do chat (falta {erro.name})")
        return
    w = Escritor(banco, HOJE)
    g = GuardaDeAcoes(w)
    itens = [{"tipo": "gasto", **gasto("Padaria", "12")},
             {"tipo": "receita", "descricao": "Freela", "valor": "500"}]

    def nao_pergunta(_: str) -> str:
        raise AssertionError("não deveria perguntar")

    s = chat.executar_escrita(w, "registrar_lote", {"itens": itens}, False,
                              lambda _: "não", g, "diario")
    assert s["status"] == "cancelado" and contar(banco) == 0 and not g.pendentes()
    s = chat.executar_escrita(w, "registrar_lote", {"itens": itens}, False,
                              lambda _: "sim", g, "diario")
    assert s["status"] == "gravado" and contar(banco) == 2 and "2 lançamento(s)" in s["retorno"]
    s = chat.executar_escrita(w, "registrar_lote", {"itens": itens[:1]}, True, nao_pergunta, g)
    assert s["status"] == "gravado" and contar(banco) == 3
    s = chat.executar_escrita(w, "registrar_lote", {"itens": [{"tipo": "gasto"}]}, True,
                              nao_pergunta, g)
    assert s["status"] == "falta_informacao" and "item 1" in s["detalhe"]
    grande = [{"tipo": "receita", "descricao": "Venda", "valor": "20000"}]
    s = chat.executar_escrita(w, "registrar_lote", {"itens": grande}, True, lambda _: "sim", g)
    assert s["status"] == "cancelado" and contar(banco) == 3  # --auto-confirm não basta
    s = chat.executar_escrita(w, "registrar_lote", {"itens": grande}, True,
                              lambda _: "confirmar", g)
    assert s["status"] == "gravado" and contar(banco) == 4


def main() -> None:
    with tempfile.TemporaryDirectory() as pasta:
        for teste in (principal, lote, pelo_chat):
            banco = Path(pasta) / f"{teste.__name__}.db"
            migrar(banco)
            teste(banco)
    print("Todos os cenários do guarda de ações e do lote passaram.")


if __name__ == "__main__":
    main()
