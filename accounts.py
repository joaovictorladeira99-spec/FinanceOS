"""Ciclo de vida da conta: recuperação de senha por e-mail e exclusão de conta (LGPD)."""
import hashlib
import logging
import os
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from billing import _mp_request, is_owner
from localweb import check_password_hash
from storage import audit, conn, fail, is_postgres, now, one

log = logging.getLogger("financeos")

RESET_TTL_MINUTES = 60
TERMS_VERSION = "2026-12"


def company_name():
    return os.environ.get("FINANCEOS_COMPANY_NAME", "FinanceOS Pro").strip() or "FinanceOS Pro"


def support_email():
    return os.environ.get("FINANCEOS_SUPPORT_EMAIL", "").strip()


def public_url(host_url):
    """URL pública usada em links de e-mail. Em produção exige FINANCEOS_PUBLIC_URL (evita Host spoofing)."""
    env = os.environ.get("FINANCEOS_PUBLIC_URL", "").strip().rstrip("/")
    if env:
        return env
    if os.environ.get("FINANCEOS_VERCEL") == "1":
        return ""
    return host_url.rstrip("/")


def ensure_account_schema():
    db = conn()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS password_resets (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_password_resets_user ON password_resets(user_id)")
    if not is_postgres():
        db.commit()


# ---------------------------------------------------------------- e-mail
def smtp_configured():
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_FROM"))


def send_mail(to_addr, subject, body):
    """Envia e-mail por SMTP (stdlib). Retorna True/False sem nunca derrubar a requisição."""
    if not smtp_configured():
        log.warning("SMTP não configurado (SMTP_HOST/SMTP_FROM): e-mail para %s não enviado.", to_addr)
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ["SMTP_FROM"]
    msg["To"] = to_addr
    msg.set_content(body)
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASSWORD", "")
    try:
        ctx = ssl.create_default_context()
        if os.environ.get("SMTP_SSL") == "1" or port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=12, context=ctx)
        else:
            server = smtplib.SMTP(host, port, timeout=12)
            server.starttls(context=ctx)
        with server:
            if user:
                server.login(user, password)
            server.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException) as err:
        log.error("Falha ao enviar e-mail para %s: %s", to_addr, err)
        return False


# ------------------------------------------------------- recuperação de senha
def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_reset_token(user_id):
    conn().execute("DELETE FROM password_resets WHERE user_id=?", (user_id,))
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=RESET_TTL_MINUTES)).isoformat()
    conn().execute(
        "INSERT INTO password_resets (token_hash, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
        (_hash_token(token), user_id, expires),
    )
    return token


def prepare_password_reset(user, host_url):
    """Gera o token (dentro da transação) e devolve (destino, assunto, corpo); o envio ocorre depois."""
    base = public_url(host_url)
    if not base:
        log.error("Defina FINANCEOS_PUBLIC_URL para enviar links de recuperação de senha em produção.")
        return None
    token = create_reset_token(user["id"])
    link = f"{base}/?reset={token}"
    body = (
        f"Olá, {user['nome']}!\n\n"
        f"Recebemos um pedido para redefinir a senha da sua conta no {company_name()}.\n"
        f"Use o link abaixo (válido por {RESET_TTL_MINUTES} minutos):\n\n{link}\n\n"
        "Se você não fez essa solicitação, ignore este e-mail: sua senha continua a mesma.\n"
    )
    audit("users", "PASSWORD_RESET_REQUESTED", user["id"])
    return user["email"], f"Redefinição de senha — {company_name()}", body


def consume_reset_token(token):
    if not isinstance(token, str) or not 20 <= len(token) <= 200:
        fail("Link de recuperação inválido ou expirado.", 400)
    row = one("SELECT * FROM password_resets WHERE token_hash=?", (_hash_token(token),))
    if not row or int(row["used"]):
        fail("Link de recuperação inválido ou expirado.", 400)
    try:
        exp = datetime.fromisoformat(row["expires_at"])
    except ValueError:
        exp = datetime.now(timezone.utc) - timedelta(seconds=1)
    if exp < datetime.now(timezone.utc):
        conn().execute("DELETE FROM password_resets WHERE token_hash=?", (row["token_hash"],))
        fail("Link de recuperação inválido ou expirado.", 400)
    conn().execute("DELETE FROM password_resets WHERE user_id=?", (row["user_id"],))
    return row["user_id"]


# ------------------------------------------------------------ exclusão (LGPD)
def delete_account(user, password):
    if is_owner(user):
        fail("A conta do dono não pode ser excluída por aqui.", 403)
    if not isinstance(password, str) or not check_password_hash(user["password_hash"], password):
        fail("Senha incorreta. A exclusão não foi realizada.", 401)
    pid = user.get("mp_preapproval_id")
    if (user.get("subscription_status") == "active") and pid and os.environ.get("MP_ACCESS_TOKEN"):
        # Sem cancelar a cobrança recorrente o cliente continuaria pagando: se falhar, aborta.
        _mp_request("PUT", f"/preapproval/{pid}", {"status": "cancelled"})
    audit("users", "ACCOUNT_DELETED", user["id"], {"at": now(), "terms": TERMS_VERSION})
    conn().execute("DELETE FROM users WHERE id=?", (user["id"],))
