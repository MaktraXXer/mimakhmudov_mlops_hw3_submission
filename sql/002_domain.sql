CREATE SCHEMA IF NOT EXISTS domain;

CREATE TABLE IF NOT EXISTS domain.accounts (
    tenant_id text PRIMARY KEY,
    name text NOT NULL,
    plan text NOT NULL,
    region text NOT NULL,
    storage_used_gib numeric NOT NULL CHECK (storage_used_gib >= 0),
    storage_limit_gib numeric NOT NULL CHECK (storage_limit_gib > 0)
);

CREATE TABLE IF NOT EXISTS domain.identities (
    user_id text PRIMARY KEY,
    tenant_id text NOT NULL REFERENCES domain.accounts(tenant_id),
    role text NOT NULL CHECK (role IN ('user', 'operator')),
    UNIQUE (user_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS domain.service_statuses (
    service_id text NOT NULL CHECK (service_id IN ('upload', 'auth', 'search')),
    region text NOT NULL,
    status text NOT NULL CHECK (status IN ('operational', 'degraded', 'outage')),
    incident_id text,
    description text NOT NULL,
    PRIMARY KEY (service_id, region)
);

CREATE TABLE IF NOT EXISTS domain.tickets (
    ticket_id text PRIMARY KEY,
    user_id text NOT NULL,
    tenant_id text NOT NULL,
    service_id text NOT NULL CHECK (service_id IN ('upload', 'auth', 'search')),
    subject text NOT NULL,
    description text NOT NULL,
    priority text NOT NULL CHECK (priority IN ('P1', 'P2', 'P3')),
    status text NOT NULL DEFAULT 'open',
    proposal_id text,
    idempotency_key text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (user_id, tenant_id) REFERENCES domain.identities(user_id, tenant_id),
    UNIQUE (user_id, proposal_id),
    UNIQUE (user_id, idempotency_key),
    CHECK ((proposal_id IS NULL) = (idempotency_key IS NULL))
);
