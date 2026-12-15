import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]


def connect():
    # libpq uses PGHOST, PGPORT, PGDATABASE, PGUSER and PGPASSWORD.
    return psycopg.connect(connect_timeout=5, row_factory=dict_row)


def seed():
    """Create missing tables and insert missing fixture rows. Never erase tickets."""
    state = json.loads((ROOT / "data/service_state.json").read_text(encoding="utf-8"))
    with connect() as conn:
        conn.execute((ROOT / "sql/002_domain.sql").read_text(encoding="utf-8"))
        statements = {
            "accounts": """INSERT INTO domain.accounts
                (tenant_id, name, plan, region, storage_used_gib, storage_limit_gib)
                VALUES (%(tenant_id)s, %(name)s, %(plan)s, %(region)s,
                        %(storage_used_gib)s, %(storage_limit_gib)s)
                ON CONFLICT (tenant_id) DO NOTHING""",
            "identities": """INSERT INTO domain.identities (user_id, tenant_id, role)
                VALUES (%(user_id)s, %(tenant_id)s, %(role)s)
                ON CONFLICT (user_id) DO NOTHING""",
            "service_statuses": """INSERT INTO domain.service_statuses
                (service_id, region, status, incident_id, description)
                VALUES (%(service_id)s, %(region)s, %(status)s, %(incident_id)s, %(description)s)
                ON CONFLICT (service_id, region) DO NOTHING""",
            "tickets": """INSERT INTO domain.tickets
                (ticket_id, user_id, tenant_id, service_id, subject, description, priority, status)
                VALUES (%(ticket_id)s, %(user_id)s, %(tenant_id)s, %(service_id)s,
                        %(subject)s, %(description)s, %(priority)s, %(status)s)
                ON CONFLICT (ticket_id) DO NOTHING""",
        }
        for table, statement in statements.items():
            for row in state[table]:
                conn.execute(statement, row)
    print("Domain tables and fixtures initialized (existing rows preserved).", flush=True)


if __name__ == "__main__":
    seed()
