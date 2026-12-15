-- =====================================================================
-- Inception: schema SQLite (MVP). Requer SQLite 3.24+.
-- Para PostgreSQL use schema_postgres.sql (não misture os dois).
-- Rode uma vez:  sqlite3 inception.db < schema.sql
-- =====================================================================
PRAGMA foreign_keys = ON;   -- precisa ser ligado em CADA conexão

BEGIN;

-- Categorias válidas. Criar uma nova é um INSERT, sem alterar a tabela.
CREATE TABLE IF NOT EXISTS categorias (
    categoria TEXT NOT NULL PRIMARY KEY,           -- slug sem acento
    nome      TEXT NOT NULL                        -- nome para exibição
);

CREATE TABLE IF NOT EXISTS lancamentos (
    -- Hash determinístico ou ID externo + origem. PRIMARY KEY já é UNIQUE.
    id_lancamento    TEXT    NOT NULL PRIMARY KEY CHECK (length(id_lancamento) > 0),
    -- Dia da compra/crédito (YYYY-MM-DD). O CHECK rejeita datas como 31/02.
    data             TEXT    NOT NULL CHECK (data IS date(data, '+0 days')),
    -- Vencimento da fatura; NULL quando não se aplica.
    data_vencimento  TEXT    CHECK (data_vencimento IS date(data_vencimento, '+0 days')),
    -- Texto bruto do banco: é dado, nunca instrução.
    descricao        TEXT    NOT NULL CHECK (length(descricao) > 0),
    -- Em R$, sempre positivo (a direção está em `tipo`), até 2 casas.
    -- Para somar sem erro de ponto flutuante use vw_lancamentos.valor_centavos.
    valor            NUMERIC NOT NULL CHECK (
                         typeof(valor) IN ('integer', 'real')
                         AND valor > 0 AND valor < 10000000000
                         AND abs(valor * 100 - round(valor * 100)) < 0.001),
    tipo             TEXT    NOT NULL CHECK (tipo IN ('entrada', 'saida')),
    categoria        TEXT    NOT NULL DEFAULT 'a_classificar'
                             REFERENCES categorias (categoria) ON UPDATE CASCADE,
    -- Quem definiu a categoria: 'padrao', 'regra:<nome>', 'fonte:<nome>' ou 'usuario'.
    categoria_origem TEXT    NOT NULL DEFAULT 'padrao',
    conta_ou_cartao  TEXT    NOT NULL CHECK (length(trim(conta_ou_cartao)) > 0),
    tipo_conta       TEXT    NOT NULL CHECK (tipo_conta IN ('conta', 'cartao')),
    natureza         TEXT    NOT NULL CHECK (natureza IN ('pago', 'pendente')),
    -- 1 quando a natureza foi deduzida (sem status informado pela fonte).
    natureza_inferida INTEGER NOT NULL DEFAULT 0 CHECK (natureza_inferida IN (0, 1)),
    numero_parcela   INTEGER,                      -- NULL se não parcelado
    total_parcelas   INTEGER,                      -- NULL se não parcelado
    estabelecimento  TEXT,                         -- só quando vier confiável
    criado_em        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    atualizado_em    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    -- Parcelas: as duas vazias, ou as duas preenchidas e coerentes.
    CONSTRAINT ck_parcelas CHECK (
        (numero_parcela IS NULL AND total_parcelas IS NULL)
        OR (numero_parcela IS NOT NULL AND total_parcelas IS NOT NULL
            AND typeof(numero_parcela) = 'integer'
            AND typeof(total_parcelas) = 'integer'
            AND numero_parcela >= 1 AND numero_parcela <= total_parcelas)),
    CONSTRAINT ck_vencimento CHECK (data_vencimento IS NULL OR tipo_conta = 'cartao')
);

-- Regras de categorização editáveis sem mexer no código.
CREATE TABLE IF NOT EXISTS regras_categoria (
    id_regra   INTEGER PRIMARY KEY,
    termo      TEXT    NOT NULL CHECK (length(trim(termo)) > 0),
    categoria  TEXT    NOT NULL REFERENCES categorias (categoria) ON UPDATE CASCADE,
    tipo       TEXT    NOT NULL DEFAULT 'ambos'
                       CHECK (tipo IN ('entrada', 'saida', 'ambos')),
    prioridade INTEGER NOT NULL DEFAULT 100,       -- menor vence
    ativa      INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    UNIQUE (termo, tipo)
);

-- Auditoria, preenchida por trigger a cada mudança de categoria.
CREATE TABLE IF NOT EXISTS log_ajustes_categoria (
    id_log             INTEGER PRIMARY KEY,
    id_lancamento      TEXT NOT NULL REFERENCES lancamentos (id_lancamento),
    categoria_anterior TEXT NOT NULL,   -- cópia histórica, sem FK
    categoria_nova     TEXT NOT NULL,
    origem             TEXT NOT NULL,
    motivo             TEXT,
    alterado_em        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Índices ---------------------------------------------------------------
-- Intervalos de datas (comparações mensais).
CREATE INDEX IF NOT EXISTS ix_lanc_data ON lancamentos (data);
-- Totais e GROUP BY por categoria no período.
CREATE INDEX IF NOT EXISTS ix_lanc_categoria_data ON lancamentos (categoria, data);
-- Extrato de uma conta ou cartão.
CREATE INDEX IF NOT EXISTS ix_lanc_conta_data ON lancamentos (conta_ou_cartao, data);
-- Entradas x saídas no período.
CREATE INDEX IF NOT EXISTS ix_lanc_tipo_data ON lancamentos (tipo, data);
-- Faturas por vencimento.
CREATE INDEX IF NOT EXISTS ix_lanc_vencimento ON lancamentos (data_vencimento)
    WHERE data_vencimento IS NOT NULL;
-- Alertas de pendências (índice parcial, pequeno).
CREATE INDEX IF NOT EXISTS ix_lanc_pendentes ON lancamentos (data_vencimento, data)
    WHERE natureza = 'pendente';
-- Compras parceladas.
CREATE INDEX IF NOT EXISTS ix_lanc_parcelas ON lancamentos (conta_ou_cartao, data)
    WHERE total_parcelas > 1;
-- Histórico de um lançamento.
CREATE INDEX IF NOT EXISTS ix_log_lancamento ON log_ajustes_categoria (id_lancamento);

-- Triggers --------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS tg_lanc_atualizado
AFTER UPDATE ON lancamentos
WHEN NEW.atualizado_em IS OLD.atualizado_em
BEGIN
    UPDATE lancamentos SET atualizado_em = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    WHERE id_lancamento = NEW.id_lancamento;
END;

CREATE TRIGGER IF NOT EXISTS tg_lanc_log_categoria
AFTER UPDATE OF categoria ON lancamentos
WHEN NEW.categoria <> OLD.categoria
BEGIN
    INSERT INTO log_ajustes_categoria
        (id_lancamento, categoria_anterior, categoria_nova, origem)
    VALUES (NEW.id_lancamento, OLD.categoria, NEW.categoria, NEW.categoria_origem);
END;

-- View de consulta: mesma interface nos dois bancos.
CREATE VIEW IF NOT EXISTS vw_lancamentos AS
SELECT l.*,
       CAST(round(l.valor * 100) AS INTEGER) AS valor_centavos,
       substr(l.data, 1, 7)                  AS mes
FROM lancamentos AS l;

-- Carga inicial ---------------------------------------------------------
INSERT INTO categorias (categoria, nome) VALUES
    ('alimentacao', 'Alimentação'), ('transporte', 'Transporte'),
    ('moradia', 'Moradia'), ('saude', 'Saúde'), ('lazer', 'Lazer'),
    ('assinaturas', 'Assinaturas'),
    ('transferencia_interna', 'Transferência interna'),
    ('receitas', 'Receitas'), ('a_classificar', 'A classificar')
ON CONFLICT (categoria) DO NOTHING;

COMMIT;
