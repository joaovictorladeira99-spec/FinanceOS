"""Adaptador PostgreSQL (Neon) compatível com a interface SQLite do projeto."""
import os
from pathlib import Path

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


class PGConnection:
    def __init__(self):
        if psycopg is None:
            raise RuntimeError("Instale psycopg[binary] para usar Neon PostgreSQL (pip install -r requirements.txt).")
        url = os.environ.get("DATABASE_URL", "")
        if not url:
            raise RuntimeError("DATABASE_URL do Neon não foi definida.")
        self.db = psycopg.connect(url, autocommit=True, row_factory=dict_row, connect_timeout=12)
        self.lastrowid = None

    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s").replace("COLLATE NOCASE", "")
        return self.db.execute(sql, params)

    def executemany(self, sql, params):
        sql = sql.replace("?", "%s").replace("COLLATE NOCASE", "")
        with self.db.cursor() as cur:
            cur.executemany(sql, params)

    def __enter__(self):
        self.db.execute("BEGIN")
        return self

    def __exit__(self, typ, ex, tb):
        self.db.execute("ROLLBACK" if typ else "COMMIT")
        return False

    def commit(self):
        self.db.execute("COMMIT")

    def rollback(self):
        self.db.execute("ROLLBACK")

    def close(self):
        self.db.close()


def initialize():
    """Cria as tabelas do PostgreSQL em transação única protegida por advisory lock."""
    if psycopg is None:
        raise RuntimeError("Instale psycopg[binary] para usar Neon PostgreSQL.")
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Configure DATABASE_URL do Neon.")
    with psycopg.connect(url, connect_timeout=12) as db:
        db.execute("SELECT pg_advisory_xact_lock(94827163)")
        ddl = (Path(__file__).parent / "schema_postgres.sql").read_text(encoding="utf-8")
        db.execute(ddl)
