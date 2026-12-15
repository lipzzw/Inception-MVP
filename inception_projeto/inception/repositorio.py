"""Persistência. Implemente o protocolo `Repositorio` para trocar de banco."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from .config import CONFIG_PADRAO, Configuracao
from .modelos import (
    ORIGEM_USUARIO, AlteracaoCategoria, Lancamento, Natureza, TipoConta,
    TipoLancamento,
)

_SCHEMA = Path(__file__).with_name("schema.sql")
_COLUNAS = (
    "id_lancamento", "data", "data_vencimento", "descricao", "valor", "tipo",
    "categoria", "categoria_origem", "conta_ou_cartao", "tipo_conta",
    "natureza", "natureza_inferida", "numero_parcela", "total_parcelas",
    "estabelecimento",
)


class Repositorio(Protocol):
    def obter(self, id_lancamento: str) -> Lancamento | None: ...
    def salvar(self, lancamentos: Iterable[Lancamento]) -> None:
        """Insere ou substitui pelo id_lancamento."""
        ...
    def listar(self) -> list[Lancamento]: ...


class RepositorioMemoria:
    def __init__(self) -> None:
        self._itens: dict[str, Lancamento] = {}

    def obter(self, id_lancamento: str) -> Lancamento | None:
        return self._itens.get(id_lancamento)

    def salvar(self, lancamentos: Iterable[Lancamento]) -> None:
        self._itens.update({i.id_lancamento: i for i in lancamentos})

    def listar(self) -> list[Lancamento]:
        return list(self._itens.values())


class RepositorioJSON(RepositorioMemoria):
    """Arquivo JSON para uso local com um único processo."""

    def __init__(self, caminho: str | Path) -> None:
        super().__init__()
        self._caminho = Path(caminho)
        if self._caminho.exists():
            dados = json.loads(self._caminho.read_text(encoding="utf-8"))
            super().salvar(Lancamento.de_dict(d) for d in dados)

    def salvar(self, lancamentos: Iterable[Lancamento]) -> None:
        super().salvar(lancamentos)
        temporario = self._caminho.with_name(self._caminho.name + ".tmp")
        temporario.write_text(
            json.dumps([i.para_dict() for i in self.listar()],
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
        os.replace(temporario, self._caminho)  # troca atômica


class RepositorioSQLite:
    """Grava no schema oficial (`schema.sql`).

    O histórico de ajustes vive em `log_ajustes_categoria`. Todas as consultas
    são parametrizadas, então a descrição nunca vira SQL.
    """

    def __init__(self, caminho: str | Path,
                 config: Configuracao = CONFIG_PADRAO) -> None:
        self._caminho = str(caminho)
        with self._conexao() as con:
            colunas = {c[1] for c in con.execute("PRAGMA table_info(lancamentos)")}
            if colunas and not set(_COLUNAS) <= colunas:
                raise RuntimeError(
                    "o arquivo tem uma tabela 'lancamentos' antiga; use um .db novo")
            con.executescript(_SCHEMA.read_text(encoding="utf-8"))
            # Categorias adicionadas na configuração passam a existir no banco.
            con.executemany(
                "INSERT INTO categorias (categoria, nome) VALUES (?, ?) "
                "ON CONFLICT (categoria) DO NOTHING",
                [(c, c) for c in sorted(config.categorias_validas)])

    @contextmanager
    def _conexao(self) -> Iterator[sqlite3.Connection]:
        """Uma transação por bloco, com chaves estrangeiras ligadas."""
        with closing(sqlite3.connect(self._caminho)) as con:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            with con:
                yield con

    def salvar(self, lancamentos: Iterable[Lancamento]) -> None:
        atualizacoes = ", ".join(f"{c} = excluded.{c}" for c in _COLUNAS[1:])
        sql = (f"INSERT INTO lancamentos ({', '.join(_COLUNAS)}) "
               f"VALUES ({', '.join('?' * len(_COLUNAS))}) "
               f"ON CONFLICT (id_lancamento) DO UPDATE SET {atualizacoes}")
        with self._conexao() as con:
            for item in lancamentos:
                dados = item.para_dict()
                dados["valor"] = float(item.valor)  # o CHECK garante 2 casas
                con.execute(sql, [dados[c] for c in _COLUNAS])
                for ajuste in item.historico_categoria:
                    self._registrar_ajuste(con, item.id_lancamento, ajuste)

    @staticmethod
    def _registrar_ajuste(con: sqlite3.Connection, id_lancamento: str,
                          ajuste: AlteracaoCategoria) -> None:
        """Completa a linha criada pelo trigger, ou a insere, sem duplicar."""
        chave = (id_lancamento, ajuste.de, ajuste.para)
        quando = ajuste.quando.isoformat()
        filtro = ("id_lancamento = ? AND categoria_anterior = ? "
                  "AND categoria_nova = ? AND origem = ?")
        if con.execute(
                f"SELECT 1 FROM log_ajustes_categoria WHERE {filtro} "
                "AND alterado_em = ?", (*chave, ORIGEM_USUARIO, quando)).fetchone():
            return
        cursor = con.execute(
            "UPDATE log_ajustes_categoria SET motivo = ?, alterado_em = ? "
            "WHERE id_log = (SELECT max(id_log) FROM log_ajustes_categoria "
            f"WHERE {filtro} AND motivo IS NULL)",
            (ajuste.motivo, quando, *chave, ORIGEM_USUARIO))
        if cursor.rowcount == 0:
            con.execute(
                "INSERT INTO log_ajustes_categoria (id_lancamento, "
                "categoria_anterior, categoria_nova, origem, motivo, alterado_em) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (*chave, ORIGEM_USUARIO, ajuste.motivo, quando))

    def obter(self, id_lancamento: str) -> Lancamento | None:
        itens = self._consultar("WHERE id_lancamento = ?", (id_lancamento,))
        return itens[0] if itens else None

    def listar(self) -> list[Lancamento]:
        return self._consultar("ORDER BY data, id_lancamento", ())

    def _consultar(self, clausula: str,
                   parametros: tuple[str, ...]) -> list[Lancamento]:
        with self._conexao() as con:
            return [
                self._montar(con, linha) for linha in con.execute(
                    f"SELECT * FROM vw_lancamentos {clausula}", parametros)
            ]

    @staticmethod
    def _montar(con: sqlite3.Connection, linha: sqlite3.Row) -> Lancamento:
        historico = tuple(
            AlteracaoCategoria(
                h["categoria_anterior"], h["categoria_nova"],
                datetime.fromisoformat(h["alterado_em"].replace("Z", "+00:00")),
                h["motivo"] or "",
            )
            for h in con.execute(
                "SELECT * FROM log_ajustes_categoria "
                "WHERE id_lancamento = ? AND origem = ? ORDER BY id_log",
                (linha["id_lancamento"], ORIGEM_USUARIO))
        )
        vencimento = linha["data_vencimento"]
        return Lancamento(
            id_lancamento=linha["id_lancamento"],
            data=date.fromisoformat(linha["data"]),
            data_vencimento=date.fromisoformat(vencimento) if vencimento else None,
            descricao=linha["descricao"],
            valor=Decimal(linha["valor_centavos"]).scaleb(-2),
            tipo=TipoLancamento(linha["tipo"]),
            categoria=linha["categoria"],
            categoria_origem=linha["categoria_origem"],
            conta_ou_cartao=linha["conta_ou_cartao"],
            tipo_conta=TipoConta(linha["tipo_conta"]),
            natureza=Natureza(linha["natureza"]),
            natureza_inferida=bool(linha["natureza_inferida"]),
            numero_parcela=linha["numero_parcela"],
            total_parcelas=linha["total_parcelas"],
            estabelecimento=linha["estabelecimento"],
            historico_categoria=historico,
        )
