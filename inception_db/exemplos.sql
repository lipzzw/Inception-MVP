-- Funciona em SQLite e PostgreSQL. Rode depois do schema.
-- Literais aqui são só demonstração: na aplicação use parâmetros
-- (? no sqlite3, %s no psycopg), nunca concatene texto do extrato.

-- INSERT ----------------------------------------------------------------
INSERT INTO lancamentos
    (id_lancamento, data, data_vencimento, descricao, valor, tipo, categoria,
     conta_ou_cartao, tipo_conta, natureza, numero_parcela, total_parcelas,
     estabelecimento)
VALUES
    -- compra à vista paga
    ('ex-001', '2026-12-01', NULL, 'PADARIA CENTRAL', 18.50, 'saida', 'alimentacao',
     'Conta corrente A', 'conta', 'pago', NULL, NULL, NULL),
    -- fatura de cartão com vencimento
    ('ex-002', '2026-12-05', '2027-01-10', 'PG *IFD 8821', 54.30, 'saida', 'alimentacao',
     'Cartão B', 'cartao', 'pendente', NULL, NULL, 'iFood'),
    -- lançamento futuro pendente
    ('ex-003', '2026-12-20', NULL, 'ALUGUEL AGENDADO', 900.00, 'saida', 'moradia',
     'Conta corrente A', 'conta', 'pendente', NULL, NULL, NULL),
    -- parcela 02/06
    ('ex-004', '2026-12-03', '2027-01-10', 'LOJA X PARC 02/06', 199.90, 'saida',
     'a_classificar', 'Cartão B', 'cartao', 'pendente', 2, 6, NULL),
    -- entrada
    ('ex-005', '2026-12-05', NULL, 'CREDITO DE SALARIO', 1500.00, 'entrada', 'receitas',
     'Conta corrente A', 'conta', 'pago', NULL, NULL, NULL);

-- Reimportação segura: não duplica, não desfaz ajuste do usuário e não
-- volta um item pago para pendente. Não use INSERT OR REPLACE.
INSERT INTO lancamentos
    (id_lancamento, data, descricao, valor, tipo, categoria, categoria_origem,
     conta_ou_cartao, tipo_conta, natureza)
VALUES
    ('ex-001', '2026-12-01', 'PADARIA CENTRAL', 18.50, 'saida', 'alimentacao',
     'regra:alimentacao', 'Conta corrente A', 'conta', 'pago')
ON CONFLICT (id_lancamento) DO UPDATE SET
    categoria = CASE WHEN lancamentos.categoria_origem = 'usuario'
                     THEN lancamentos.categoria ELSE excluded.categoria END,
    categoria_origem = CASE WHEN lancamentos.categoria_origem = 'usuario'
                     THEN 'usuario' ELSE excluded.categoria_origem END,
    natureza = CASE WHEN lancamentos.natureza = 'pago'
                    THEN 'pago' ELSE excluded.natureza END;

-- UPDATE: ajuste de categoria pedido pelo usuário (o trigger gera o log).
UPDATE lancamentos
SET categoria = 'lazer', categoria_origem = 'usuario'
WHERE id_lancamento = 'ex-001';

-- SELECT ----------------------------------------------------------------
-- 1. Gastos por categoria no mês, separando pago de pendente.
--    Transferências internas ficam de fora para não contar em dobro.
SELECT categoria, natureza, SUM(valor_centavos) / 100.0 AS total
FROM vw_lancamentos
WHERE tipo = 'saida' AND categoria <> 'transferencia_interna'
  AND data >= '2026-12-01' AND data < '2027-01-01'
GROUP BY categoria, natureza
ORDER BY total DESC;

-- 2. Comparação mensal: entradas, saídas e saldo do período.
SELECT mes,
       SUM(CASE WHEN tipo = 'entrada' THEN valor_centavos ELSE 0 END) / 100.0 AS entradas,
       SUM(CASE WHEN tipo = 'saida'   THEN valor_centavos ELSE 0 END) / 100.0 AS saidas,
       SUM(CASE WHEN tipo = 'entrada' THEN valor_centavos
                ELSE -valor_centavos END) / 100.0 AS saldo
FROM vw_lancamentos
WHERE categoria <> 'transferencia_interna'
  AND data >= '2026-11-01' AND data < '2027-01-01'
GROUP BY mes
ORDER BY mes;

-- 3. Fatura por cartão e vencimento (estornos abatem).
SELECT conta_ou_cartao, data_vencimento,
       SUM(CASE WHEN tipo = 'saida' THEN valor_centavos
                ELSE -valor_centavos END) / 100.0 AS total_fatura
FROM vw_lancamentos
WHERE tipo_conta = 'cartao' AND natureza = 'pendente'
  AND categoria <> 'transferencia_interna'
GROUP BY conta_ou_cartao, data_vencimento
ORDER BY data_vencimento;

-- 4. Contas a pagar até uma data (alertas).
SELECT COALESCE(data_vencimento, data) AS vence_em, descricao,
       conta_ou_cartao, valor
FROM lancamentos
WHERE natureza = 'pendente' AND tipo = 'saida'
  AND COALESCE(data_vencimento, data) <= '2027-01-15'
ORDER BY vence_em;

-- 5. Parcelas registradas. "restantes" vale para a linha; não some entre
--    parcelas da mesma compra, pois o schema não agrupa a compra original.
SELECT descricao, conta_ou_cartao, numero_parcela, total_parcelas,
       total_parcelas - numero_parcela AS restantes, valor, data_vencimento
FROM lancamentos
WHERE total_parcelas > 1
ORDER BY data_vencimento, descricao;

-- 6. Histórico de ajustes.
SELECT id_lancamento, categoria_anterior, categoria_nova, origem, alterado_em
FROM log_ajustes_categoria
ORDER BY id_log;
