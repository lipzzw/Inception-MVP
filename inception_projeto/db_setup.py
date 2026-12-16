"""Migração idempotente. Pode rodar quantas vezes quiser.

Uso: python db_setup.py inception.db
"""
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

from inception import RepositorioSQLite

# Colunas novas em `lancamentos` (a tabela de transações do projeto).
COLUNAS_NOVAS = {
    "data_compra": "TEXT",      # data original de uma compra parcelada
    "forma_pagamento": "TEXT",  # pix, credito, debito, dinheiro, boleto
    "grupo_id": "TEXT",         # liga as parcelas de uma compra/empréstimo
    "recorrencia_id": "TEXT",   # liga o pagamento à assinatura/conta
    "estorno_de": "TEXT",       # id da compra original, quando for estorno
}

TABELAS = """
CREATE TABLE IF NOT EXISTS assinaturas_recorrentes (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    especie TEXT NOT NULL CHECK (especie IN ('assinatura', 'conta')),
    valor_centavos INTEGER NOT NULL CHECK (valor_centavos > 0),
    categoria TEXT NOT NULL REFERENCES categorias (categoria),
    periodicidade TEXT NOT NULL CHECK (periodicidade IN ('mensal', 'anual')),
    dia_vencimento INTEGER NOT NULL CHECK (dia_vencimento BETWEEN 1 AND 31),
    proximo_vencimento TEXT NOT NULL,
    conta_ou_cartao TEXT NOT NULL,
    forma_pagamento TEXT,
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    criada_em TEXT NOT NULL,
    cancelada_em TEXT
);
CREATE TABLE IF NOT EXISTS emprestimos (
    id TEXT PRIMARY KEY,             -- igual ao grupo_id das parcelas
    descricao TEXT NOT NULL,
    principal_centavos INTEGER NOT NULL CHECK (principal_centavos > 0),
    parcelas INTEGER NOT NULL CHECK (parcelas > 0),
    parcela_centavos INTEGER NOT NULL CHECK (parcela_centavos > 0),
    contratado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orcamentos (
    categoria TEXT PRIMARY KEY REFERENCES categorias (categoria),
    limite_centavos INTEGER NOT NULL CHECK (limite_centavos > 0)
);
CREATE TABLE IF NOT EXISTS metas (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
    alvo_centavos INTEGER NOT NULL CHECK (alvo_centavos > 0),
    prazo TEXT
);
CREATE TABLE IF NOT EXISTS movimentos_meta (
    id TEXT PRIMARY KEY,
    meta_id TEXT NOT NULL REFERENCES metas (id),
    valor_centavos INTEGER NOT NULL CHECK (valor_centavos > 0),
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contas (
    nome TEXT NOT NULL COLLATE NOCASE,
    tipo TEXT NOT NULL CHECK (tipo IN ('conta', 'cartao')),
    saldo_centavos INTEGER,          -- informado pelo usuário
    saldo_em TEXT,
    dia_fechamento INTEGER CHECK (dia_fechamento BETWEEN 1 AND 31),
    dia_vencimento INTEGER CHECK (dia_vencimento BETWEEN 1 AND 31),
    PRIMARY KEY (nome, tipo)
);
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY,
    quando TEXT NOT NULL DEFAULT (datetime('now')),
    operacao TEXT NOT NULL,
    detalhes TEXT NOT NULL           -- JSON dos argumentos e do que foi apagado
);
CREATE INDEX IF NOT EXISTS ix_lanc_grupo ON lancamentos (grupo_id);
CREATE INDEX IF NOT EXISTS ix_lanc_estorno ON lancamentos (estorno_de);
CREATE INDEX IF NOT EXISTS ix_lanc_recorrencia ON lancamentos (recorrencia_id, data);
CREATE INDEX IF NOT EXISTS ix_recorrentes_venc
    ON assinaturas_recorrentes (proximo_vencimento) WHERE ativa = 1;
"""

CATEGORIAS_NOVAS = (("compras", "Compras"), ("dividas", "Dívidas"), ("outros", "Outros"))


def _copiar(caminho: Path) -> Path:
    destino = caminho.with_name(f"{caminho.stem}.backup-{datetime.now():%Y%m%d-%H%M%S}.db")
    with closing(sqlite3.connect(caminho)) as origem, \
         closing(sqlite3.connect(destino)) as copia:
        origem.backup(copia)
    return destino


def migrar(caminho_db: str | Path) -> None:
    """Cria o que faltar. Faz backup antes da primeira migração."""
    caminho = Path(caminho_db).expanduser().resolve()
    if caminho.exists():
        with closing(sqlite3.connect(caminho)) as con:
            colunas = {c[1] for c in con.execute("PRAGMA table_info(lancamentos)")}
        if colunas and not set(COLUNAS_NOVAS) <= colunas:
            print(f"Backup criado: {_copiar(caminho)}")

    RepositorioSQLite(caminho)  # cria/valida o schema base
    with closing(sqlite3.connect(caminho)) as con, con:
        existentes = {c[1] for c in con.execute("PRAGMA table_info(lancamentos)")}
        for nome, tipo in COLUNAS_NOVAS.items():
            if nome not in existentes:
                con.execute(f"ALTER TABLE lancamentos ADD COLUMN {nome} {tipo}")
        con.executescript(TABELAS)
        con.executemany("INSERT INTO categorias (categoria, nome) VALUES (?, ?) "
                        "ON CONFLICT (categoria) DO NOTHING", CATEGORIAS_NOVAS)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    migrar(sys.argv[1])
    print("Banco atualizado.")
