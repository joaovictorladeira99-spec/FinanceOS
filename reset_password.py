"""Redefine senha de um usuário local no SQLite (execute com o servidor fechado)."""
import getpass
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from localweb import generate_password_hash
from maintenance import data_directory, database_lock

if __name__ == "__main__":
    path = data_directory() / "financeos.db"
    if not path.is_file():
        raise SystemExit("Banco financeos.db não encontrado.")
    email = input("E-mail do usuário: ").strip().lower()
    if input("Digite REDEFINIR para continuar: ").strip() != "REDEFINIR":
        raise SystemExit("Cancelado.")
    pw = getpass.getpass("Nova senha (6 a 200 caracteres): ")
    if not 6 <= len(pw) <= 200 or pw != getpass.getpass("Confirme a nova senha: "):
        raise SystemExit("Senha inválida ou confirmação diferente.")
    try:
        with database_lock(data_directory()), closing(sqlite3.connect(path)) as c:
            with c:
                u = c.execute("SELECT id FROM users WHERE LOWER(email)=LOWER(?)", (email,)).fetchone()
                if not u:
                    raise ValueError("Usuário não encontrado.")
                c.execute(
                    "UPDATE users SET password_hash=?, auth_version=auth_version+1 WHERE id=?",
                    (generate_password_hash(pw), u[0]),
                )
                c.execute(
                    "INSERT INTO auditoria(ocorrido_em,usuario_id,tabela,operacao,registro,detalhes) VALUES(?,?,?,?,?,?)",
                    (
                        datetime.now(timezone.utc).isoformat(),
                        u[0],
                        "users",
                        "PASSWORD_CLI",
                        u[0],
                        "Recuperação por acesso local aos arquivos",
                    ),
                )
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
        raise SystemExit(str(e))
    print("Senha redefinida com sucesso.")
