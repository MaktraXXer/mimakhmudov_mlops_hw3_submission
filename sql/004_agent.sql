CREATE SCHEMA IF NOT EXISTS agent;

CREATE TABLE IF NOT EXISTS agent.dialogs (
    user_id text NOT NULL,
    dialog_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, dialog_id)
);

CREATE TABLE IF NOT EXISTS agent.requests (
    request_id text PRIMARY KEY,
    user_id text NOT NULL,
    dialog_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('chat', 'confirm')),
    mode text NOT NULL CHECK (mode IN ('baseline', 'candidate')),
    status text NOT NULL CHECK (status IN ('running','completed','error','timeout','cancelled')),
    trace jsonb NOT NULL DEFAULT '[]',
    config_version text NOT NULL,
    duration_ms double precision,
    ttft_ms double precision,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (user_id, dialog_id) REFERENCES agent.dialogs(user_id, dialog_id)
);

CREATE TABLE IF NOT EXISTS agent.messages (
    message_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id text NOT NULL,
    dialog_id text NOT NULL,
    request_id text NOT NULL REFERENCES agent.requests(request_id),
    role text NOT NULL CHECK (role IN ('user','assistant')),
    content text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (user_id, dialog_id) REFERENCES agent.dialogs(user_id, dialog_id)
);
CREATE INDEX IF NOT EXISTS messages_dialog_idx ON agent.messages(user_id, dialog_id, message_id);

CREATE TABLE IF NOT EXISTS agent.proposals (
    proposal_id text PRIMARY KEY,
    user_id text NOT NULL,
    dialog_id text NOT NULL,
    request_id text NOT NULL REFERENCES agent.requests(request_id),
    payload jsonb NOT NULL,
    content_hash text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','superseded','confirmed')),
    idempotency_key text,
    ticket_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (user_id, dialog_id) REFERENCES agent.dialogs(user_id, dialog_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS proposals_pending_idx ON agent.proposals(user_id, dialog_id) WHERE status = 'pending';
