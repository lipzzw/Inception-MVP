"""Escrita no banco em duas etapas.

Cada operação apenas VALIDA e devolve um `Plano`. Nada é gravado até alguém
chamar `gravar(plano)`, o que o chat só faz depois do "sim" do usuário.
"""
from __future__ import annotations

import calendar
import json
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from inception.conversores import converter_data, converter_valor, normalizar_texto
from inception.validacao import limpar

FORMAS = ("pix", "credito", "debito", "dinheiro", "boleto")
MAX_LOTE = 30
# tipo do item -> (campos aceitos, campos obrigatórios)
CAMPOS_LOTE: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "gasto": (frozenset({"descricao", "valor", "categoria", "forma_pagamento", "conta",
                         "data", "parcelas", "valor_e_da_parcela"}),
              frozenset({"descricao", "valor", "categoria", "forma_pagamento"})),
    "receita": (frozenset({"descricao", "valor", "forma_pagamento", "conta", "data"}),
                frozenset({"descricao", "valor"})),
}


@dataclass
class Plano:
    operacao: str
    argumentos: dict[str, Any]
    linhas: list[tuple[str, str]]            # resumo mostrado ao usuário
    aplicar: Callable[[sqlite3.Connection], str]  # devolve o retorno pós-gravação
    avisos: list[str] = field(default_factory=list)
    alto_impacto: bool = False  # exige digitar 'confirmar', mesmo em --auto-confirm
    itens: list[dict[str, Any]] = field(default_factory=list)  # prévia de lotes

    def resumo(self) -> str:
        texto = [f"  {rotulo}: {valor}" for rotulo, valor in self.linhas]
        texto += [f"  {i['n']:>2}. {i['tipo']} | {i['descricao']} | {i['valor']} | "
                  f"{i['categoria']} | {i['data']}" for i in self.itens]
        cabecalho = ["  ⚠ AÇÃO DE ALTO IMPACTO"] if self.alto_impacto else []
        return "\n".join(cabecalho + texto + [f"  ⚠ {a}" for a in self.avisos])


def reais(centavos: int) -> str:
    texto = f"{abs(centavos) / 100:,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{'-' if centavos < 0 else ''}R$ {texto}"


def centavos(bruto: object) -> int:
    """Aceita 22.5, '22,50', 'R$ 1.420,50' ou '22.50'. Só valores positivos."""
    ponto = isinstance(bruto, str) and re.fullmatch(r"\s*\d+\.\d{1,2}\s*", bruto)
    valor = converter_valor(bruto, "." if ponto else ",")
    if valor < 0:
        raise ValueError("o valor deve ser positivo")
    return int(valor * 100)


def somar_meses(base: date, meses: int, dia: int | None = None) -> date:
    """Soma meses mantendo o dia, limitado ao último dia do mês."""
    ano, indice = divmod(base.year * 12 + base.month - 1 + meses, 12)
    ultimo = calendar.monthrange(ano, indice + 1)[1]
    return date(ano, indice + 1, min(dia or base.day, ultimo))


def novo_id() -> str:
    """O prefixo 'man-' nunca colide com os hashes dos extratos importados."""
    return f"man-{uuid.uuid4().hex}"


def _inteiro(valor: object, nome: str, minimo: int, maximo: int) -> int:
    numero = int(str(valor).removesuffix(".0"))
    if not minimo <= numero <= maximo:
        raise ValueError(f"{nome} deve ficar entre {minimo} e {maximo}")
    return numero


def _texto(valor: object, nome: str, maximo: int = 200) -> str:
    """Texto livre do usuário/modelo: sem caracteres de controle e com limite."""
    texto = limpar(valor, None)
    if not texto:
        raise ValueError(f"informe: {nome}")
    if len(texto) > maximo:
        raise ValueError(f"{nome} passa de {maximo} caracteres")
    return texto


class Escritor:
    def __init__(self, caminho_db: str | Path, hoje: date | None = None) -> None:
        self.caminho = Path(caminho_db).expanduser().resolve()
        if not self.caminho.is_file():
            raise FileNotFoundError(f"banco não encontrado: {self.caminho.name}")
        self.hoje = hoje or date.today()

    @contextmanager
    def _conexao(self) -> Iterator[sqlite3.Connection]:
        """Uma transação: commit no fim, rollback se algo falhar."""
        with closing(sqlite3.connect(self.caminho, timeout=10)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            with con:
                yield con

    def _consultar(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._conexao() as con:
            return con.execute(sql, params).fetchall()

    def gravar(self, plano: Plano) -> str:
        try:
            with self._conexao() as con:
                retorno = plano.aplicar(con)
                con.execute(
                    "INSERT INTO auditoria (operacao, detalhes) VALUES (?, ?)",
                    (plano.operacao,
                     json.dumps(plano.argumentos, ensure_ascii=False, default=str)))
            return retorno
        except sqlite3.OperationalError as erro:
            raise RuntimeError(
                f"não foi possível gravar ({erro}). Feche outros programas que "
                "estejam usando o banco e tente de novo.") from erro

    # -- auxiliares -------------------------------------------------------
    def _limite_data(self, dia: date) -> date:
        if not 2000 <= dia.year <= self.hoje.year + 10:
            raise ValueError(f"data fora do intervalo aceito: {dia:%d/%m/%Y}")
        return dia

    def _data(self, valor: object) -> date:
        return self._limite_data(converter_data(valor)) if valor else self.hoje

    def _duplicata(self, data: date, descricao: str, centavos_: int, conta: str,
                   tipo: str) -> list[str]:
        """Aviso (não bloqueio): a mesma linha já existe."""
        igual = self._consultar(
            "SELECT 1 FROM lancamentos WHERE data = ? AND lower(descricao) = lower(?) "
            "AND CAST(ROUND(valor * 100) AS INTEGER) = ? AND lower(conta_ou_cartao) = "
            "lower(?) AND tipo = ?", (data.isoformat(), descricao, centavos_, conta, tipo))
        return ["já existe um lançamento igual (mesma data, valor e descrição): "
                "confirme só se for outro"] if igual else []

    def _categoria(self, slug: object) -> str:
        nome = _texto(slug, "categoria")
        if not self._consultar("SELECT 1 FROM categorias WHERE categoria = ?", (nome,)):
            validas = [l[0] for l in self._consultar("SELECT categoria FROM categorias")]
            raise ValueError(f"categoria inválida; use uma de {validas}")
        return nome

    def _conta(self, nome: object, forma: str) -> tuple[str, str]:
        """Resolve (nome canônico, 'conta'|'cartao')."""
        tipo = "cartao" if forma == "credito" else "conta"
        if not nome:
            if tipo == "cartao":
                raise ValueError("pergunte em qual cartão de crédito foi a compra")
            nome = "Carteira" if forma == "dinheiro" else "Conta principal"
        achada = self._consultar(
            "SELECT nome FROM contas WHERE nome = ? AND tipo = ?", (str(nome).strip(), tipo))
        return (achada[0]["nome"] if achada else str(nome).strip().title()), tipo

    def _vencimento_cartao(self, cartao: str, compra: date) -> date | None:
        """Vencimento da primeira fatura, se o cartão estiver configurado."""
        linha = self._consultar(
            "SELECT dia_fechamento, dia_vencimento FROM contas "
            "WHERE nome = ? AND tipo = 'cartao'", (cartao,))
        if not linha or not linha[0]["dia_vencimento"]:
            return None
        dia_venc, fechamento = linha[0]["dia_vencimento"], linha[0]["dia_fechamento"]
        fecha = None
        if fechamento:
            fecha = somar_meses(compra, 0, fechamento)
            if compra > fecha:
                fecha = somar_meses(compra, 1, fechamento)
        base = fecha or compra
        vence = somar_meses(base, 0, dia_venc)
        return vence if vence > base else somar_meses(base, 1, dia_venc)

    @staticmethod
    def _inserir(con: sqlite3.Connection, **campos: Any) -> str:
        campos = {"id_lancamento": novo_id(), "categoria_origem": "usuario", **campos}
        con.execute(
            f"INSERT INTO lancamentos ({', '.join(campos)}) "
            f"VALUES ({', '.join('?' * len(campos))})", tuple(campos.values()))
        return str(campos["id_lancamento"])

    def _situacao_categoria(self, con: sqlite3.Connection, categoria: str,
                            mes: str) -> str:
        gasto = con.execute(
            "SELECT COALESCE(SUM(CASE WHEN tipo = 'saida' THEN valor_centavos "
            "ELSE -valor_centavos END), 0) FROM vw_lancamentos "
            "WHERE categoria = ? AND mes = ?", (categoria, mes)).fetchone()[0]
        texto = f"Gasto em {categoria} em {mes}: {reais(gasto)}."
        limite = con.execute("SELECT limite_centavos FROM orcamentos "
                             "WHERE categoria = ?", (categoria,)).fetchone()
        if limite:
            resto = limite[0] - gasto
            texto += (f" Restam {reais(resto)} do orçamento." if resto >= 0
                      else f" Orçamento estourado em {reais(-resto)}.")
        return texto

    def _achar(self, tabela: str, coluna: str, nome: str,
               filtro: str = "1") -> sqlite3.Row:
        """Busca por nome ignorando acentos; exige resultado único.

        `tabela`, `coluna` e `filtro` são sempre constantes deste módulo.
        """
        alvo = normalizar_texto(_texto(nome, "nome"))
        linhas = self._consultar(f"SELECT * FROM {tabela} WHERE {filtro}")
        achadas = [l for l in linhas if normalizar_texto(l[coluna]) == alvo] or [
            l for l in linhas if alvo in normalizar_texto(l[coluna])]
        if len(achadas) != 1:
            opcoes = [l[coluna] for l in (achadas or linhas)]
            raise ValueError(f"não identifiquei '{nome}'. Opções: {opcoes}")
        return achadas[0]

    # -- gastos e receitas ------------------------------------------------
    def registrar_gasto(
        self, descricao: str, valor: Any, categoria: str, forma_pagamento: str,
        conta: str | None = None, data: str | None = None, parcelas: int = 1,
        valor_e_da_parcela: bool = False,
    ) -> Plano:
        descricao, categoria = _texto(descricao, "descrição"), self._categoria(categoria)
        if categoria in ("receitas", "transferencia_interna"):
            raise ValueError(
                "gasto não pode usar 'receitas' nem 'transferencia_interna': para "
                "dinheiro entre contas use registrar_transferencia, para devolução "
                "use registrar_estorno")
        if forma_pagamento not in FORMAS:
            raise ValueError(f"pergunte a forma de pagamento: {FORMAS}")
        n = _inteiro(parcelas or 1, "parcelas", 1, 72)
        informado = centavos(valor)
        total = informado * n if valor_e_da_parcela else informado
        if total < n:
            raise ValueError("valor pequeno demais para tantas parcelas")
        valores = [total // n + (1 if i < total % n else 0) for i in range(n)]
        compra = self._data(data)
        nome, tipo_conta = self._conta(conta, forma_pagamento)
        primeiro_venc = (self._vencimento_cartao(nome, compra)
                         if tipo_conta == "cartao" else None)
        grupo = novo_id() if n > 1 else None

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("INSERT INTO contas (nome, tipo) VALUES (?, ?) "
                        "ON CONFLICT (nome, tipo) DO NOTHING", (nome, tipo_conta))
            for i, parte in enumerate(valores):
                quando = somar_meses(compra, i)
                venc = (somar_meses(primeiro_venc, i).isoformat()
                        if primeiro_venc else None)
                pendente = tipo_conta == "cartao" or quando > self.hoje or (
                    i > 0 and forma_pagamento == "boleto")
                self._inserir(
                    con, data=quando.isoformat(), data_vencimento=venc,
                    descricao=descricao, valor=parte / 100, tipo="saida",
                    categoria=categoria, conta_ou_cartao=nome,
                    tipo_conta=tipo_conta,
                    natureza="pendente" if pendente else "pago",
                    numero_parcela=i + 1 if n > 1 else None,
                    total_parcelas=n if n > 1 else None,
                    data_compra=compra.isoformat(),
                    forma_pagamento=forma_pagamento, grupo_id=grupo)
            return self._situacao_categoria(con, categoria, compra.isoformat()[:7])

        parcelamento = "à vista"
        if n > 1:
            partes = " + ".join(reais(v) for v in sorted(set(valores), reverse=True))
            parcelamento = (f"{n}x ({partes}), uma por mês até "
                            f"{somar_meses(compra, n - 1):%m/%Y}")
        avisos = []
        if n == 1:
            avisos += self._duplicata(compra, descricao, total, nome, "saida")
        if tipo_conta == "cartao" and not primeiro_venc:
            avisos.append("cartão sem dia de vencimento cadastrado: fica sem vencimento")
        return Plano("registrar_gasto", {
            "descricao": descricao, "total_centavos": total, "parcelas": n,
            "conta": nome, "data": compra}, [
            ("Tipo", "Gasto"), ("Descrição", descricao), ("Valor total", reais(total)),
            ("Categoria", categoria), ("Forma/Conta", f"{forma_pagamento} / {nome}"),
            ("Data", f"{compra:%d/%m/%Y}"), ("Parcelas", parcelamento),
        ], aplicar, avisos)

    def registrar_receita(
        self, descricao: str, valor: Any, forma_pagamento: str | None = None,
        conta: str | None = None, data: str | None = None,
    ) -> Plano:
        descricao, total = _texto(descricao, "descrição"), centavos(valor)
        if forma_pagamento not in (None, "pix", "debito", "dinheiro", "boleto"):
            raise ValueError("receita: forma deve ser pix, debito, dinheiro ou boleto")
        forma = forma_pagamento
        nome, _ = self._conta(conta, forma or "pix")
        quando = self._data(data)

        def aplicar(con: sqlite3.Connection) -> str:
            self._inserir(
                con, data=quando.isoformat(), descricao=descricao, valor=total / 100,
                tipo="entrada", categoria="receitas", conta_ou_cartao=nome,
                tipo_conta="conta", forma_pagamento=forma,
                natureza="pendente" if quando > self.hoje else "pago")
            soma = con.execute(
                "SELECT SUM(valor_centavos) FROM vw_lancamentos WHERE "
                "categoria = 'receitas' AND mes = ?", (quando.isoformat()[:7],)
            ).fetchone()[0]
            return f"Receitas em {quando:%m/%Y}: {reais(soma)}."

        return Plano("registrar_receita",
                     {"descricao": descricao, "centavos": total, "data": quando}, [
                         ("Tipo", "Receita"), ("Descrição", descricao),
                         ("Valor", reais(total)), ("Conta", nome),
                         ("Data", f"{quando:%d/%m/%Y}")], aplicar,
                     self._duplicata(quando, descricao, total, nome, "entrada"))

    # -- lote -------------------------------------------------------------
    def registrar_lote(self, itens: list[dict[str, Any]]) -> Plano:
        """Vários gastos/receitas de uma vez: uma prévia, uma confirmação, uma
        transação. Tudo ou nada: se um item for inválido, nada é preparado."""
        if not isinstance(itens, list) or not itens:
            raise ValueError("informe uma lista com pelo menos 1 lançamento")
        if len(itens) > MAX_LOTE:
            raise ValueError(f"no máximo {MAX_LOTE} lançamentos por lote")
        subplanos: list[Plano] = []
        compactos: list[dict[str, Any]] = []
        vistos: set[tuple[Any, ...]] = set()
        avisos: list[str] = []
        gastos = receitas = maior = 0
        for n, bruto in enumerate(itens, start=1):
            if not isinstance(bruto, dict):
                raise ValueError(f"item {n}: deve ser um objeto")
            campos = dict(bruto)
            tipo = campos.pop("tipo", None)
            if tipo not in CAMPOS_LOTE:
                raise ValueError(f"item {n}: 'tipo' deve ser 'gasto' ou 'receita'")
            permitidos, obrigatorios = CAMPOS_LOTE[tipo]
            if extras := sorted(set(campos) - permitidos):
                raise ValueError(f"item {n}: campos desconhecidos {extras}")
            if faltam := sorted(obrigatorios - set(campos)):
                raise ValueError(f"item {n}: faltam campos obrigatórios {faltam}")
            try:
                sub = (self.registrar_gasto(**campos) if tipo == "gasto"
                       else self.registrar_receita(**campos))
            except (ValueError, TypeError) as erro:
                raise ValueError(f"item {n}: {erro}") from erro
            subplanos.append(sub)
            linhas = dict(sub.linhas)
            valor_txt = linhas.get("Valor total") or linhas.get("Valor", "")
            compactos.append({
                "n": n, "tipo": linhas["Tipo"],
                "descricao": linhas["Descrição"], "valor": valor_txt,
                "categoria": linhas.get("Categoria", "receitas"),
                "data": linhas["Data"]})
            valor_c = int(sub.argumentos.get("total_centavos")
                          or sub.argumentos.get("centavos") or 0)
            maior = max(maior, valor_c)
            if tipo == "gasto":
                gastos += valor_c
            else:
                receitas += valor_c
            chave = (tipo, str(sub.argumentos.get("data")), linhas["Descrição"].lower(),
                     valor_c, str(sub.argumentos.get("conta") or linhas.get("Conta")))
            if chave in vistos:
                avisos.append(f"item {n}: igual a outro item do lote")
            vistos.add(chave)
            avisos += [f"item {n}: {a}" for a in sub.avisos]

        def aplicar(con: sqlite3.Connection) -> str:
            for sub in subplanos:  # mesma conexão: erro em um desfaz todos
                sub.aplicar(con)
            return (f"Lote gravado: {len(subplanos)} lançamento(s); gastos "
                    f"{reais(gastos)}, receitas {reais(receitas)}.")

        return Plano("registrar_lote", {
            "quantidade": len(subplanos), "total_centavos": gastos,
            "receitas_centavos": receitas, "maior_item_centavos": maior,
            "lancamentos": compactos}, [
            ("Operação", f"Lote de {len(subplanos)} lançamento(s)"),
            ("Total de gastos", reais(gastos)),
            ("Total de receitas", reais(receitas))], aplicar, avisos,
            itens=compactos)

    def editar_lancamento(
        self, id_lancamento: str, valor: Any = None, descricao: str | None = None,
        categoria: str | None = None, data: str | None = None,
        natureza: str | None = None,
    ) -> Plano:
        atual = self._consultar("SELECT * FROM lancamentos WHERE id_lancamento = ?",
                                (id_lancamento,))
        if not atual:
            raise ValueError("lançamento não encontrado; use buscar_lancamentos")
        mudancas: dict[str, Any] = {}
        if valor is not None:
            mudancas["valor"] = centavos(valor) / 100
        if descricao:
            mudancas["descricao"] = descricao.strip()
        if categoria:
            mudancas.update(categoria=self._categoria(categoria),
                            categoria_origem="usuario")
        if data:
            mudancas["data"] = self._limite_data(converter_data(data)).isoformat()
        if natureza:
            if natureza not in ("pago", "pendente"):
                raise ValueError("natureza deve ser pago ou pendente")
            mudancas.update(natureza=natureza, natureza_inferida=0)
        if not mudancas:
            raise ValueError("pergunte o que deve ser alterado")

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute(
                f"UPDATE lancamentos SET {', '.join(f'{c} = ?' for c in mudancas)} "
                "WHERE id_lancamento = ?", (*mudancas.values(), id_lancamento))
            return "Lançamento atualizado."

        linhas = [("Tipo", "Edição"), ("Lançamento",
                  f"{atual[0]['data']} {atual[0]['descricao']}")]
        linhas += [(c, f"{atual[0][c]} → {v}") for c, v in mudancas.items()
                   if c not in ("categoria_origem", "natureza_inferida")]
        avisos = ["este lançamento faz parte de um parcelamento: só esta parcela muda"
                  ] if atual[0]["total_parcelas"] else []
        return Plano("editar_lancamento", {"id": id_lancamento, **mudancas},
                     linhas, aplicar, avisos)

    def excluir_lancamento(self, id_lancamento: str) -> Plano:
        atual = self._consultar("SELECT * FROM lancamentos WHERE id_lancamento = ?",
                                (id_lancamento,))
        if not atual:
            raise ValueError("lançamento não encontrado; use buscar_lancamentos")
        copia = dict(atual[0])

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("DELETE FROM log_ajustes_categoria WHERE id_lancamento = ?",
                        (id_lancamento,))
            con.execute("DELETE FROM lancamentos WHERE id_lancamento = ?",
                        (id_lancamento,))
            return "Excluído (uma cópia ficou na tabela auditoria)."

        return Plano("excluir_lancamento", {"apagado": copia}, [
            ("Tipo", "EXCLUSÃO"), ("Lançamento", copia["descricao"]),
            ("Data", copia["data"]), ("Valor", reais(round(copia["valor"] * 100)))],
            aplicar, ["apenas esta linha; outras parcelas ou a outra ponta de uma "
                      "transferência continuam"])

    # -- assinaturas e contas recorrentes ---------------------------------
    def criar_recorrencia(
        self, nome: str, valor: Any, categoria: str, especie: str,
        periodicidade: str = "mensal", dia_vencimento: int | None = None,
        forma_pagamento: str | None = None, conta: str | None = None,
    ) -> Plano:
        nome, total = _texto(nome, "nome"), centavos(valor)
        categoria = self._categoria(categoria)
        if especie not in ("assinatura", "conta") or periodicidade not in ("mensal", "anual"):
            raise ValueError("especie ou periodicidade inválida")
        dia = _inteiro(dia_vencimento or self.hoje.day, "dia", 1, 31)
        proximo = somar_meses(self.hoje, 0, dia)
        if proximo < self.hoje:
            proximo = somar_meses(self.hoje, 1, dia)
        alvo, _ = self._conta(conta, forma_pagamento or "pix") if (
            conta or forma_pagamento != "credito") else self._conta(None, "credito")
        repetida = self._consultar(
            "SELECT 1 FROM assinaturas_recorrentes WHERE ativa = 1 "
            "AND lower(nome) = lower(?)", (nome,))
        if repetida:
            raise ValueError(f"já existe uma recorrência ativa chamada {nome}")

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute(
                "INSERT INTO assinaturas_recorrentes (id, nome, especie, "
                "valor_centavos, categoria, periodicidade, dia_vencimento, "
                "proximo_vencimento, conta_ou_cartao, forma_pagamento, criada_em) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (novo_id(), nome, especie, total, categoria, periodicidade, dia,
                 proximo.isoformat(), alvo, forma_pagamento, self.hoje.isoformat()))
            mensal = con.execute(
                "SELECT SUM(CASE periodicidade WHEN 'anual' THEN valor_centavos / 12 "
                "ELSE valor_centavos END) FROM assinaturas_recorrentes "
                "WHERE ativa = 1").fetchone()[0]
            return f"Compromissos recorrentes ativos: cerca de {reais(mensal)} por mês."

        avisos = [] if dia_vencimento else [f"sem dia informado: usei o dia {dia}"]
        return Plano("criar_recorrencia",
                     {"nome": nome, "centavos": total, "dia": dia}, [
                         ("Tipo", especie.title() + " recorrente"), ("Nome", nome),
                         ("Valor", f"{reais(total)} ({periodicidade})"),
                         ("Categoria", categoria), ("Conta", alvo),
                         ("Próximo vencimento", f"{proximo:%d/%m/%Y}")],
                     aplicar, avisos)

    def _recorrencia(self, nome: str) -> sqlite3.Row:
        return self._achar("assinaturas_recorrentes", "nome", nome, "ativa = 1")

    def pagar_recorrencia(self, nome: str, valor: Any = None,
                          data: str | None = None) -> Plano:
        rec, quando = self._recorrencia(nome), self._data(data)
        total = centavos(valor) if valor is not None else rec["valor_centavos"]
        vencia = date.fromisoformat(rec["proximo_vencimento"])
        passo = 12 if rec["periodicidade"] == "anual" else 1
        proximo = somar_meses(vencia, passo, rec["dia_vencimento"])
        tipo_conta = "cartao" if rec["forma_pagamento"] == "credito" else "conta"

        def aplicar(con: sqlite3.Connection) -> str:
            self._inserir(
                con, data=quando.isoformat(), descricao=rec["nome"],
                valor=total / 100, tipo="saida", categoria=rec["categoria"],
                conta_ou_cartao=rec["conta_ou_cartao"], tipo_conta=tipo_conta,
                natureza="pendente" if tipo_conta == "cartao" else "pago",
                forma_pagamento=rec["forma_pagamento"], recorrencia_id=rec["id"])
            con.execute("UPDATE assinaturas_recorrentes SET proximo_vencimento = ? "
                        "WHERE id = ?", (proximo.isoformat(), rec["id"]))
            return (f"Próximo vencimento: {proximo:%d/%m/%Y}. " + self._situacao_categoria(
                con, rec["categoria"], quando.isoformat()[:7]))

        return Plano("pagar_recorrencia",
                     {"nome": rec["nome"], "centavos": total, "data": quando}, [
                         ("Tipo", "Pagamento de recorrência"), ("Nome", rec["nome"]),
                         ("Valor", reais(total)), ("Data", f"{quando:%d/%m/%Y}"),
                         ("Quita o vencimento", f"{vencia:%d/%m/%Y}")], aplicar)

    def cancelar_recorrencia(self, nome: str) -> Plano:
        rec = self._recorrencia(nome)

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("UPDATE assinaturas_recorrentes SET ativa = 0, "
                        "cancelada_em = ? WHERE id = ?",
                        (self.hoje.isoformat(), rec["id"]))
            return f"Economia estimada: {reais(rec['valor_centavos'])} por cobrança."

        return Plano("cancelar_recorrencia", {"nome": rec["nome"]}, [
            ("Tipo", "Cancelamento"), ("Nome", rec["nome"]),
            ("Valor", reais(rec["valor_centavos"]))], aplicar,
            ["isto só atualiza o Inception; cancele também no fornecedor"])

    # -- fatura, empréstimo -----------------------------------------------
    def pagar_fatura(self, cartao: str, valor: Any,
                     conta_origem: str | None = None, data: str | None = None) -> Plano:
        nome, _ = self._conta(_texto(cartao, "cartão"), "credito")
        origem, _ = self._conta(conta_origem, "pix")
        total, quando = centavos(valor), self._data(data)
        itens = self._consultar(
            "SELECT id_lancamento, tipo, valor_centavos FROM vw_lancamentos "
            "WHERE lower(conta_ou_cartao) = lower(?) AND tipo_conta = 'cartao' "
            "AND natureza = 'pendente' "
            "AND substr(COALESCE(data_vencimento, data), 1, 7) <= ?",
            (nome, quando.isoformat()[:7]))
        devido = sum(i["valor_centavos"] * (1 if i["tipo"] == "saida" else -1)
                     for i in itens)
        quita = bool(itens) and total >= devido
        avisos = []
        if not itens:
            avisos.append("não há itens pendentes nesta fatura: só registro o pagamento")
        elif total != devido:
            avisos.append(f"o registrado é {reais(devido)}; " + (
                "os itens serão marcados como pagos" if quita
                else "pagamento parcial: os itens continuam pendentes"))

        def aplicar(con: sqlite3.Connection) -> str:
            # Transferência interna: os gastos já foram contados na compra.
            self._inserir(
                con, data=quando.isoformat(), descricao=f"PAGAMENTO DE FATURA {nome}",
                valor=total / 100, tipo="saida", categoria="transferencia_interna",
                conta_ou_cartao=origem, tipo_conta="conta", natureza="pago")
            if quita:
                con.executemany(
                    "UPDATE lancamentos SET natureza = 'pago', natureza_inferida = 0 "
                    "WHERE id_lancamento = ?", [(i["id_lancamento"],) for i in itens])
            return f"Itens quitados: {len(itens) if quita else 0}."

        return Plano("pagar_fatura", {"cartao": nome, "centavos": total}, [
            ("Tipo", "Pagamento de fatura"), ("Cartão", nome), ("Valor", reais(total)),
            ("Saiu de", origem), ("Data", f"{quando:%d/%m/%Y}")], aplicar, avisos)

    def registrar_emprestimo(
        self, descricao: str, valor_recebido: Any, parcelas: int,
        valor_parcela: Any, data: str | None = None,
        dia_vencimento: int | None = None, conta: str | None = None,
    ) -> Plano:
        descricao = _texto(descricao, "descrição")
        principal, parcela = centavos(valor_recebido), centavos(valor_parcela)
        n = _inteiro(parcelas, "parcelas", 1, 420)
        quando, (nome, _) = self._data(data), self._conta(conta, "pix")
        dia = _inteiro(dia_vencimento or quando.day, "dia", 1, 31)
        grupo = novo_id()
        custo = n * parcela - principal

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("INSERT INTO emprestimos VALUES (?,?,?,?,?,?)",
                        (grupo, descricao, principal, n, parcela, quando.isoformat()))
            comum: dict[str, Any] = {
                "conta_ou_cartao": nome, "tipo_conta": "conta", "grupo_id": grupo}
            # O dinheiro recebido não é renda: fica fora das receitas.
            self._inserir(con, data=quando.isoformat(),
                          descricao=f"EMPRESTIMO RECEBIDO {descricao}",
                          valor=principal / 100, tipo="entrada",
                          categoria="transferencia_interna", natureza="pago", **comum)
            for i in range(1, n + 1):
                self._inserir(
                    con, data=somar_meses(quando, i, dia).isoformat(),
                    descricao=f"EMPRESTIMO {descricao}", valor=parcela / 100,
                    tipo="saida", categoria="dividas", natureza="pendente",
                    numero_parcela=i, total_parcelas=n, **comum)
            return f"Total a pagar: {reais(n * parcela)} até {somar_meses(quando, n):%m/%Y}."

        return Plano("registrar_emprestimo",
                     {"descricao": descricao, "principal": principal, "n": n}, [
                         ("Tipo", "Empréstimo"), ("Descrição", descricao),
                         ("Recebido", reais(principal)),
                         ("Parcelas", f"{n}x de {reais(parcela)}"),
                         ("Custo dos juros/taxas", reais(custo)),
                         ("Primeira parcela", f"{somar_meses(quando, 1, dia):%d/%m/%Y}")],
                     aplicar, ["parcelas menores que o valor: confira"] if custo < 0 else [])

    # -- estorno e transferência entre contas -----------------------------
    def registrar_estorno(self, id_lancamento: str, valor: Any = None,
                          data: str | None = None) -> Plano:
        """Devolução de uma compra: entrada na mesma conta e categoria."""
        linha = self._consultar("SELECT * FROM lancamentos WHERE id_lancamento = ?",
                                (id_lancamento,))
        if not linha:
            raise ValueError("lançamento não encontrado; use buscar_lancamentos")
        original = linha[0]
        if original["tipo"] != "saida" or original["categoria"] == "transferencia_interna":
            raise ValueError("só é possível estornar uma compra ou gasto")
        ja = self._consultar(
            "SELECT COALESCE(SUM(CAST(ROUND(valor * 100) AS INTEGER)), 0) AS c "
            "FROM lancamentos WHERE estorno_de = ?", (id_lancamento,))[0]["c"]
        disponivel = round(original["valor"] * 100) - ja
        if disponivel <= 0:
            raise ValueError("esta compra já foi totalmente estornada")
        total = centavos(valor) if valor is not None else disponivel
        if total > disponivel:
            raise ValueError(f"o estorno máximo possível é {reais(disponivel)}")
        quando = self._data(data)
        cartao = original["tipo_conta"] == "cartao"

        def aplicar(con: sqlite3.Connection) -> str:
            self._inserir(
                con, data=quando.isoformat(), descricao=f"ESTORNO {original['descricao']}"[:200],
                valor=total / 100, tipo="entrada", categoria=original["categoria"],
                conta_ou_cartao=original["conta_ou_cartao"],
                tipo_conta=original["tipo_conta"], forma_pagamento=original["forma_pagamento"],
                natureza="pendente" if cartao or quando > self.hoje else "pago",
                estorno_de=id_lancamento)
            return self._situacao_categoria(con, original["categoria"],
                                            quando.isoformat()[:7])

        avisos = ["no cartão, o estorno abate a fatura (fica pendente)"] if cartao else []
        if original["total_parcelas"]:
            avisos.append("compra parcelada: o estorno é lançado uma vez, não por parcela")
        return Plano("registrar_estorno", {"id": id_lancamento, "centavos": total}, [
            ("Tipo", "Estorno"), ("Compra", original["descricao"]),
            ("Valor", reais(total)), ("Conta", original["conta_ou_cartao"]),
            ("Categoria", original["categoria"]), ("Data", f"{quando:%d/%m/%Y}")],
            aplicar, avisos)

    def registrar_transferencia(self, origem: str, destino: str, valor: Any,
                                data: str | None = None) -> Plano:
        """Dinheiro entre contas próprias. Fica fora dos totais (não é gasto)."""
        de, _ = self._conta(_texto(origem, "origem"), "pix")
        para, _ = self._conta(_texto(destino, "destino"), "pix")
        if de.casefold() == para.casefold():
            raise ValueError("origem e destino são a mesma conta")
        total, quando = centavos(valor), self._data(data)
        grupo = novo_id()

        def aplicar(con: sqlite3.Connection) -> str:
            for nome in (de, para):
                con.execute("INSERT INTO contas (nome, tipo) VALUES (?, 'conta') "
                            "ON CONFLICT (nome, tipo) DO NOTHING", (nome,))
            comuns: dict[str, Any] = {
                "data": quando.isoformat(), "valor": total / 100,
                "categoria": "transferencia_interna", "tipo_conta": "conta",
                "natureza": "pendente" if quando > self.hoje else "pago",
                "grupo_id": grupo, "forma_pagamento": "pix"}
            self._inserir(con, descricao=f"TRANSFERENCIA PARA {para}", tipo="saida",
                          conta_ou_cartao=de, **comuns)
            self._inserir(con, descricao=f"TRANSFERENCIA DE {de}", tipo="entrada",
                          conta_ou_cartao=para, **comuns)
            return "Duas linhas criadas; ficam fora dos totais de gasto e receita."

        return Plano("registrar_transferencia", {"de": de, "para": para, "centavos": total}, [
            ("Tipo", "Transferência entre contas"), ("De", de), ("Para", para),
            ("Valor", reais(total)), ("Data", f"{quando:%d/%m/%Y}")], aplicar)

    # -- orçamento, metas, contas -----------------------------------------
    def definir_orcamento(self, categoria: str, limite: Any) -> Plano:
        categoria, total = self._categoria(categoria), centavos(limite)
        if categoria in ("receitas", "transferencia_interna"):
            raise ValueError("orçamento só vale para categorias de gasto")

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("INSERT INTO orcamentos VALUES (?, ?) ON CONFLICT (categoria) "
                        "DO UPDATE SET limite_centavos = excluded.limite_centavos",
                        (categoria, total))
            return self._situacao_categoria(con, categoria, self.hoje.isoformat()[:7])

        return Plano("definir_orcamento", {"categoria": categoria, "centavos": total}, [
            ("Tipo", "Orçamento mensal"), ("Categoria", categoria),
            ("Limite", reais(total))], aplicar)

    def criar_meta(self, nome: str, valor_alvo: Any, prazo: str | None = None) -> Plano:
        nome, alvo = _texto(nome, "nome da meta"), centavos(valor_alvo)
        limite = self._limite_data(converter_data(prazo, "prazo")) if prazo else None
        if limite and limite < self.hoje:
            raise ValueError("o prazo já passou; pergunte a data correta")

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute(
                "INSERT INTO metas VALUES (?,?,?,?) ON CONFLICT (nome) DO UPDATE SET "
                "alvo_centavos = excluded.alvo_centavos, prazo = excluded.prazo",
                (novo_id(), nome, alvo, limite.isoformat() if limite else None))
            if not limite:
                return "Meta salva."
            meses = max(1, (limite.year - self.hoje.year) * 12
                        + limite.month - self.hoje.month)
            return f"Guardando cerca de {reais(alvo // meses)} por mês você chega lá."

        existe = self._consultar("SELECT 1 FROM metas WHERE nome = ?", (nome,))
        return Plano("criar_meta", {"nome": nome, "centavos": alvo, "prazo": limite}, [
            ("Tipo", "Meta"), ("Nome", nome), ("Alvo", reais(alvo)),
            ("Prazo", f"{limite:%d/%m/%Y}" if limite else "sem prazo")], aplicar,
            ["a meta já existe: alvo e prazo serão substituídos"] if existe else [])

    def aportar_meta(self, nome: str, valor: Any) -> Plano:
        meta, total = self._achar("metas", "nome", nome), centavos(valor)

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute("INSERT INTO movimentos_meta VALUES (?,?,?,?)",
                        (novo_id(), meta["id"], total, self.hoje.isoformat()))
            soma = con.execute("SELECT SUM(valor_centavos) FROM movimentos_meta "
                               "WHERE meta_id = ?", (meta["id"],)).fetchone()[0]
            return (f"{meta['nome']}: {reais(soma)} de {reais(meta['alvo_centavos'])} "
                    f"({soma * 100 // meta['alvo_centavos']}%).")

        return Plano("aportar_meta", {"meta": meta["nome"], "centavos": total}, [
            ("Tipo", "Aporte em meta"), ("Meta", meta["nome"]),
            ("Valor", reais(total))], aplicar)

    def atualizar_conta(
        self, nome: str, tipo: str = "conta", saldo: Any = None,
        dia_fechamento: int | None = None, dia_vencimento: int | None = None,
    ) -> Plano:
        if tipo not in ("conta", "cartao"):
            raise ValueError("tipo deve ser conta ou cartao")
        canonico, _ = self._conta(_texto(nome, "nome"),
                                  "credito" if tipo == "cartao" else "pix")
        saldo_c = None
        if saldo is not None:  # saldo pode ser zero ou negativo
            texto = str(saldo).strip()
            negativo = texto.startswith("-")
            zero = not re.sub(r"[R$\s0.,-]", "", texto)
            saldo_c = 0 if zero else centavos(texto.lstrip("-")) * (-1 if negativo else 1)
        fecha = _inteiro(dia_fechamento, "fechamento", 1, 31) if dia_fechamento else None
        vence = _inteiro(dia_vencimento, "vencimento", 1, 31) if dia_vencimento else None
        if saldo_c is None and fecha is None and vence is None:
            raise ValueError("pergunte o saldo ou os dias do cartão")

        def aplicar(con: sqlite3.Connection) -> str:
            con.execute(
                "INSERT INTO contas VALUES (?,?,?,?,?,?) ON CONFLICT (nome, tipo) DO "
                "UPDATE SET saldo_centavos = COALESCE(excluded.saldo_centavos, saldo_centavos), "
                "saldo_em = COALESCE(excluded.saldo_em, saldo_em), "
                "dia_fechamento = COALESCE(excluded.dia_fechamento, dia_fechamento), "
                "dia_vencimento = COALESCE(excluded.dia_vencimento, dia_vencimento)",
                (canonico, tipo, saldo_c,
                 datetime.now().isoformat(timespec="seconds") if saldo_c is not None else None,
                 fecha, vence))
            soma = con.execute("SELECT COALESCE(SUM(saldo_centavos), 0) FROM contas "
                               "WHERE tipo = 'conta'").fetchone()[0]
            return f"Saldo somado das contas informadas: {reais(soma)}."

        linhas = [("Tipo", "Conta/cartão"), ("Nome", canonico)]
        if saldo_c is not None:
            linhas.append(("Novo saldo", reais(saldo_c)))
        if fecha or vence:
            linhas.append(("Fechamento / vencimento", f"{fecha or '-'} / {vence or '-'}"))
        return Plano("atualizar_conta", {"nome": canonico, "saldo": saldo_c},
                     linhas, aplicar)
