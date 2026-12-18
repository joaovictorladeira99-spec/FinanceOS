"""Migra o banco SQLite local (financeos.db) para um banco Neon PostgreSQL VAZIO.
Nunca altera o SQLite de origem.

Uso (com DATABASE_URL definida no terminal):
    python migrar_sqlite_para_neon.py data/financeos.db
"""
import os
import sqlite3
import sys
from pathlib import Path

import psycopg

from pgstorage import initialize

TABLES = [
    "users",
    "banks",
    "categories",
    "rules",
    "budgets",
    "goals",
    "transactions",
    "extratos",
    "auditoria",
    "billing_settings",
    "payments",
    "financial_plans",
    "goal_plans",
    "plan_tasks",
]
IDENTITIES = (
    "banks", "categories", "rules", "budgets", "goals", "transactions",
    "extratos", "auditoria", "payments", "plan_tasks",
)


def ensure_pg_billing_tables(db):
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_owner INTEGER NOT NULL DEFAULT 0")
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_status TEXT NOT NULL DEFAULT 'free'")
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS subscription_expires_at TEXT")
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS mp_preapproval_id TEXT")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS billing_settings (
            id INTEGER PRIMARY KEY,
            plan_name TEXT NOT NULL,
            price_centavos INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS payments (
            id BIGSERIAL PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            gateway TEXT NOT NULL,
            gateway_payment_id TEXT NOT NULL UNIQUE,
            plan_name TEXT NOT NULL,
            amount_centavos INTEGER NOT NULL,
            status TEXT NOT NULL,
            paid_at TEXT NOT NULL
        )
        """
    )


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        raise SystemExit("Uso: python migrar_sqlite_para_neon.py CAMINHO_DO_ARQUIVO.db")
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("Defina DATABASE_URL com a string de conexão do Neon.")

    source = sqlite3.connect(f"file:{Path(sys.argv[1]).resolve().as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise SystemExit("SQLite inválido. Migração interrompida.")
    if source.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise SystemExit("Versão inesperada de SQLite. Migração interrompida.")

    source_tables = {
        r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }

    initialize()
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute("SELECT pg_advisory_xact_lock(94827163)")
        ensure_pg_billing_tables(db)

        for table in TABLES:
            if db.execute(f"SELECT EXISTS(SELECT 1 FROM {table} LIMIT 1)").fetchone()[0]:
                raise SystemExit(
                    f"O Neon já contém registros em {table}. Use um banco VAZIO para evitar sobrescrever dados."
                )
        counts = {}
        for table in TABLES:
            if table not in source_tables:
                counts[table] = 0
                continue
            records = [dict(r) for r in source.execute(f"SELECT * FROM {table}")]
            if not records:
                counts[table] = 0
                continue
            cols = list(records[0])
            sql = f'INSERT INTO {table} ({",".join(cols)}) VALUES ({",".join("%s" for _ in cols)})'
            with db.cursor() as cur:
                cur.executemany(sql, [tuple(r[c] for c in cols) for r in records])
            counts[table] = len(records)

        for table in IDENTITIES:
            db.execute(
                "SELECT setval(pg_get_serial_sequence(%s, %s), "
                "GREATEST((SELECT COALESCE(MAX(id), 0) FROM " + table + "), 1), "
                "(SELECT COUNT(*) > 0 FROM " + table + "))",
                (table, "id"),
            )
    print("Migração concluída com sucesso:", counts)
    source.close()


if __name__ == "__main__":
    main()
