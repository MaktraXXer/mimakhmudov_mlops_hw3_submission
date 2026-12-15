CREATE TABLE IF NOT EXISTS agent.memory_facts (
    user_id text NOT NULL,
    memory_key text NOT NULL,
    value text,
    revision bigint NOT NULL CHECK (revision > 0),
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, memory_key),
    CHECK ((active AND value IS NOT NULL AND length(value) > 0)
        OR (NOT active AND value IS NULL))
);

CREATE TABLE IF NOT EXISTS agent.memory_vectors (
    user_id text NOT NULL,
    memory_key text NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    embedding_model text NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (user_id, memory_key, revision),
    FOREIGN KEY (user_id, memory_key)
        REFERENCES agent.memory_facts(user_id, memory_key) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS memory_facts_active_idx
    ON agent.memory_facts(user_id) WHERE active;
