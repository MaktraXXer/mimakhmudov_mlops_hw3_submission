from .config import ROOT


def connect():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(connect_timeout=5, row_factory=dict_row, autocommit=True)


def initialize():
    with connect() as conn:
        with conn.transaction():
            conn.execute((ROOT / "sql/003_knowledge.sql").read_text(encoding="utf-8"))
            conn.execute((ROOT / "sql/004_agent.sql").read_text(encoding="utf-8"))
            conn.execute((ROOT / "sql/005_memory.sql").read_text(encoding="utf-8"))
