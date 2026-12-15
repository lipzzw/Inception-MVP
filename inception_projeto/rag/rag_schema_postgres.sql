-- PostgreSQL + pgvector. Idempotente.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS rag_memories (
    id              TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL CHECK (length(user_id) > 0),
    content         TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 2000),
    category        TEXT NOT NULL CHECK (category IN ('preference',
                    'spending_rationale', 'goal_context', 'behavioral_pattern',
                    'weekly_summary')),
    agent           TEXT NOT NULL CHECK (agent IN ('planejador', 'habitos',
                    'diario', 'global')),
    importance      SMALLINT NOT NULL CHECK (importance BETWEEN 1 AND 5),
    created_at      TIMESTAMPTZ NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,
    content_hash    TEXT NOT NULL,
    source_key      TEXT,
    embedding       vector NOT NULL,   -- sem dimensão fixa: permite migrar
    embedding_model TEXT NOT NULL,
    embedding_dim   INTEGER NOT NULL,
    CHECK (vector_dims(embedding) = embedding_dim),
    UNIQUE (user_id, content_hash),
    UNIQUE (user_id, source_key)
);
CREATE INDEX IF NOT EXISTS ix_rag_search
    ON rag_memories (user_id, embedding_model, expires_at);
CREATE INDEX IF NOT EXISTS ix_rag_expires ON rag_memories (expires_at);

-- Índices HNSW: um por modelo (expressão + índice parcial).
CREATE INDEX IF NOT EXISTS ix_rag_hnsw_gemini ON rag_memories
    USING hnsw ((embedding::vector(768)) vector_cosine_ops)
    WHERE embedding_model = 'gemini-embedding-2' AND embedding_dim = 768;
CREATE INDEX IF NOT EXISTS ix_rag_hnsw_bge ON rag_memories
    USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
    WHERE embedding_model = 'bge-m3' AND embedding_dim = 1024;
