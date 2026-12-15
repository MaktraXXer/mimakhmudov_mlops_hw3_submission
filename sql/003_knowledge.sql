CREATE SCHEMA IF NOT EXISTS agent;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS agent.knowledge_chunks (
    chunk_id text PRIMARY KEY,
    document_id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    title text NOT NULL,
    text text NOT NULL,
    scope text NOT NULL CHECK (scope = 'public'),
    status text NOT NULL CHECK (status = 'current'),
    source_kind text NOT NULL,
    source_path text NOT NULL,
    source_line integer NOT NULL CHECK (source_line > 0),
    char_start integer NOT NULL CHECK (char_start >= 0),
    char_end integer NOT NULL CHECK (char_end > char_start),
    embedding_model text NOT NULL,
    corpus_sha256 text NOT NULL,
    embedding vector(1024) NOT NULL,
    UNIQUE (document_id, version, char_start)
);
