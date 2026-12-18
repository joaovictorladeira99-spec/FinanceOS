"""Restauração integral de backup SQLite local (.db). Execute com o servidor fechado."""
import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from maintenance import data_directory, database_lock


def validate(path):
    with (
        closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as c,
        closing(sqlite3.connect(":memory:")) as expected,
    ):
        expected.executescript((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup SQLite corrompido.")
        if c.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Versão de banco incompatível.")
        tables = {r[0] for r in expected.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        got = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables != got:
            raise ValueError("Tabelas incompatíveis com esta versão do FinanceOS Pro.")
        for t in tables:
            if expected.execute(f"PRAGMA table_info({t})").fetchall() != c.execute(f"PRAGMA table_info({t})").fetchall():
                raise ValueError(f"Estrutura incompatível na tabela {t}.")
        if c.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup contém chaves estrangeiras inválidas.")


def restore(path, directory):
    source = Path(path).resolve()
    directory = Path(directory).resolve()
    target = directory / "financeos.db"
    if source == target or not source.is_file():
        raise ValueError("Origem inválida ou igual ao destino.")
    validate(source)
    with database_lock(directory):
        previous = None
        if target.exists():
            previous = directory / f"antes-restauracao-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
            with closing(sqlite3.connect(target)) as old, closing(sqlite3.connect(previous)) as copy:
                old.backup(copy)
                old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        fd, temp = tempfile.mkstemp(suffix=".db", dir=directory)
        os.close(fd)
        try:
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(temp)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
            for suffix in ("-wal", "-shm"):
                Path(str(target) + suffix).unlink(missing_ok=True)
            os.replace(temp, target)
        finally:
            Path(temp).unlink(missing_ok=True)
    return previous


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("backup", type=Path, help="Caminho do arquivo .db de backup")
    a = p.parse_args()
    target_path = data_directory() / "financeos.db"
    print(
        f"Origem: {a.backup.resolve()}\n"
        f"Destino: {target_path}\n"
        f"As contas, lançamentos e metas voltarão ao estado do backup. O banco atual será salvo como cópia de segurança."
    )
    if input("Digite RESTAURAR para confirmar: ").strip() != "RESTAURAR":
        raise SystemExit("Cancelado.")
    try:
        previous = restore(a.backup, data_directory())
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as e:
        raise SystemExit(f"Falha na restauração: {e}")
    print("Restauração concluída com sucesso.")
    if previous:
        print(f"Cópia do banco anterior salva em: {previous}")
