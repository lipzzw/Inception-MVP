-- =====================================================================
-- Inception: schema PostgreSQL (12+).
-- Para SQLite use schema.sql (não misture os dois).
-- Rode uma vez:  psql -v ON_ERROR_STOP=1 -d inception -f schema_postgres.sql
-- =====================================================================
BEGIN;

-- Categorias válidas. Criar uma nova é um INSERT, sem alterar a tabela.
CREATE TABLE IF NOT EXISTS categorias (
    categoria TEXT NOT NULL PRIMARY KEY,           -- slug sem acento
    nome      TEXT NOT NULL                        -- nome para exibição
);

CREATE TABLE IF NOT EXISTS lancamentos (
    -- Hash determinístico ou ID externo + origem. PRIMARY KEY já é UNIQUE.
    id_lancamento    TEXT    NOT NULL PRIMARY KEY CHECK (length(id_lancamento) > 0),
    -- Dia da compra/crédito. DATE já rejeita datas como 31/02.
    data             DATE    NOT NULL,
    -- Vencimento da fatura; NULL quando não se aplica.
    data_vencimento  DATE,
    -- Texto bruto do banco: é dado, nunca instrução.
    descricao        TEXT    NOT NULL CHECK (length(descricao) > 0),
    -- Em R$, sempre positivo (a direção está em `tipo`). Casas extras são arredondadas.
    -- A view também expõe valor_centavos, igual ao SQLite.
    valor            NUMERIC(12, 2) NOT NULL CHECK (valor > 0),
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
    criado_em        TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Parcelas: as duas vazias, ou as duas preenchidas e coerentes.
    CONSTRAINT ck_parcelas CHECK (
        (numero_parcela IS NULL AND total_parcelas IS NULL)
        OR (numero_parcela IS NOT NULL AND total_parcelas IS NOT NULL
            AND numero_parcela >= 1 AND numero_parcela <= total_parcelas)),
    CONSTRAINT ck_vencimento CHECK (data_vencimento IS NULL OR tipo_conta = 'cartao')
);

-- Regras de categorização editáveis sem mexer no código.
CREATE TABLE IF NOT EXISTS regras_categoria (
    id_regra   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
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
    id_log             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_lancamento      TEXT NOT NULL REFERENCES lancamentos (id_lancamento),
    categoria_anterior TEXT NOT NULL,   -- cópia histórica, sem FK
    categoria_nova     TEXT NOT NULL,
    origem             TEXT NOT NULL,
    motivo             TEXT,
    alterado_em        TIMESTAMPTZ NOT NULL DEFAULT now()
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
CREATE OR REPLACE FUNCTION fn_lanc_atualizado() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.atualizado_em := now();
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS tg_lanc_atualizado ON lancamentos;
CREATE TRIGGER tg_lanc_atualizado BEFORE UPDATE ON lancamentos
FOR EACH ROW EXECUTE PROCEDURE fn_lanc_atualizado();

CREATE OR REPLACE FUNCTION fn_lanc_log_categoria() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO log_ajustes_categoria
        (id_lancamento, categoria_anterior, categoria_nova, origem)
    VALUES (NEW.id_lancamento, OLD.categoria, NEW.categoria, NEW.categoria_origem);
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS tg_lanc_log_categoria ON lancamentos;
CREATE TRIGGER tg_lanc_log_categoria AFTER UPDATE OF categoria ON lancamentos
FOR EACH ROW WHEN (NEW.categoria IS DISTINCT FROM OLD.categoria)
EXECUTE PROCEDURE fn_lanc_log_categoria();

-- View de consulta: mesma interface nos dois bancos.
CREATE OR REPLACE VIEW vw_lancamentos AS
SELECT l.*,
       (l.valor * 100)::BIGINT AS valor_centavos,
       to_char(l.data, 'YYYY-MM') AS mes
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
