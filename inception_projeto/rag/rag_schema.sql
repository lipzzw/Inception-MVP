-- SQLite. Idempotente. Datas em UTC, formato fixo (comparáveis como texto).
CREATE TABLE IF NOT EXISTS rag_memories (
    id              TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL CHECK (length(user_id) > 0),
    content         TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 2000),
    category        TEXT NOT NULL CHECK (category IN ('preference',
                    'spending_rationale', 'goal_context', 'behavioral_pattern',
                    'weekly_summary')),
    agent           TEXT NOT NULL CHECK (agent IN ('planejador', 'habitos',
                    'diario', 'global')),
    importance      INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    source_key      TEXT,
    embedding       BLOB NOT NULL,               -- float32 little-endian
    embedding_model TEXT NOT NULL,
    embedding_dim   INTEGER NOT NULL CHECK (embedding_dim > 0),
    CHECK (length(embedding) = embedding_dim * 4),
    UNIQUE (user_id, content_hash),
    UNIQUE (user_id, source_key)                 -- NULLs não conflitam
);
CREATE INDEX IF NOT EXISTS ix_rag_search
    ON rag_memories (user_id, embedding_model, expires_at);
CREATE INDEX IF NOT EXISTS ix_rag_expires ON rag_memories (expires_at);
