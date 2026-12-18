"""Assinatura mensal (Mercado Pago) e Painel do Dono — compatível com SQLite e Neon PostgreSQL."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from localweb import check_password_hash, generate_password_hash
from storage import (
    audit,
    cents,
    conn,
    fail,
    from_cents,
    insert,
    is_postgres,
    now,
    one,
    rows,
    seed_default_user_data,
)

log = logging.getLogger("financeos")

DEFAULT_PLAN_NAME = "Plano Mensal"
DEFAULT_PRICE_CENTAVOS = 999  # R$ 9,99
GRACE_DAYS = 2  # Margem de 2 dias para processamento da renovação mensal
ACCESS_STATUSES = ("active", "trial", "canceled")  # 'canceled' mantém acesso até o fim do período pago

# Credenciais antigas (inseguras) que vinham embutidas em versões anteriores.
# Mantidas APENAS para detectar e neutralizar bancos que ainda as usam.
LEGACY_OWNER_PASSWORD = "123456"


def owner_list():
    raw = os.environ.get("FINANCEOS_OWNER_EMAIL", "")
    return [e.strip().lower() for e in raw.split(",") if e.strip()]


def owner_emails():
    return set(owner_list())


def trial_days():
    try:
        return max(0, min(int(os.environ.get("FINANCEOS_TRIAL_DAYS", "7")), 90))
    except ValueError:
        return 7


def open_access():
    """Modo licença própria / uso local: libera o sistema sem exigir assinatura."""
    return os.environ.get("FINANCEOS_OPEN_ACCESS") == "1"


def is_owner(user):
    if not user:
        return False
    if int(user.get("is_owner") or 0) == 1:
        return True
    return str(user.get("email") or "").strip().lower() in owner_emails()


def sync_owner_flag(user_id, email):
    if email.strip().lower() in owner_emails():
        conn().execute("UPDATE users SET is_owner=1 WHERE id=?", (user_id,))


def _parse_dt(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def has_active_access(user):
    if not user:
        return False
    if open_access() or is_owner(user):
        return True
    if (user.get("subscription_status") or "free") not in ACCESS_STATUSES:
        return False
    exp = _parse_dt(user.get("subscription_expires_at")) if user.get("subscription_expires_at") else None
    return bool(exp and exp > datetime.now(timezone.utc))


def access_days_left(user):
    """Dias restantes de acesso (arredondado p/ cima) ou None se não aplicável."""
    if not user or is_owner(user):
        return None
    exp = _parse_dt(user.get("subscription_expires_at")) if user.get("subscription_expires_at") else None
    if not exp:
        return None
    secs = (exp - datetime.now(timezone.utc)).total_seconds()
    return max(0, int(-(-secs // 86400)))


def start_trial(user_id):
    days = trial_days()
    if days <= 0:
        return
    expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    conn().execute(
        "UPDATE users SET subscription_status='trial', subscription_expires_at=? WHERE id=?",
        (expires, user_id),
    )


def ensure_billing_schema():
    """Cria tabelas de pagamento/configuração e colunas novas em users sem apagar dados."""
    db = conn()
    if is_postgres():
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
    else:
        existing = {r["name"] for r in db.execute("PRAGMA table_info(users)").fetchall()}
        additions = [
            ("is_owner", "INTEGER NOT NULL DEFAULT 0"),
            ("subscription_status", "TEXT NOT NULL DEFAULT 'free'"),
            ("subscription_expires_at", "TEXT"),
            ("mp_preapproval_id", "TEXT"),
        ]
        for col, definition in additions:
            if col not in existing:
                db.execute(f"ALTER TABLE users ADD COLUMN {col} {definition}")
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
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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

    if not one("SELECT id FROM billing_settings WHERE id=1"):
        db.execute(
            "INSERT INTO billing_settings (id, plan_name, price_centavos, updated_at) VALUES (1, ?, ?, ?)",
            (DEFAULT_PLAN_NAME, DEFAULT_PRICE_CENTAVOS, now()),
        )

    bootstrap_owner()

    for email in owner_emails():
        db.execute("UPDATE users SET is_owner=1 WHERE LOWER(email)=LOWER(?)", (email,))

    if not is_postgres():
        db.commit()


def bootstrap_owner():
    """Cria/ajusta a conta do dono SOMENTE via variáveis de ambiente (nunca com senha embutida)."""
    emails = owner_list()
    password = os.environ.get("FINANCEOS_OWNER_PASSWORD", "")
    if emails and password:
        if len(password) < 8:
            log.error("FINANCEOS_OWNER_PASSWORD precisa ter ao menos 8 caracteres; conta do dono não criada.")
        else:
            email = emails[0]
            u = one("SELECT id, password_hash FROM users WHERE LOWER(email)=LOWER(?)", (email,))
            if not u:
                uid = str(uuid.uuid4())
                insert(
                    "users",
                    {
                        "id": uid,
                        "nome": "Dono",
                        "email": email,
                        "role": "Conta Premium",
                        "dark_mode": 0,
                        "password_hash": generate_password_hash(password),
                        "auth_version": 1,
                        "criado_em": now(),
                        "is_owner": 1,
                        "subscription_status": "active",
                    },
                )
                seed_default_user_data(uid, with_samples=False)
                log.info("Conta do dono criada para %s.", email)
            elif check_password_hash(u["password_hash"], LEGACY_OWNER_PASSWORD):
                conn().execute(
                    "UPDATE users SET password_hash=?, auth_version=auth_version+1 WHERE id=?",
                    (generate_password_hash(password), u["id"]),
                )
                log.warning("Senha padrão antiga do dono substituída por FINANCEOS_OWNER_PASSWORD.")
    elif emails and not password:
        if not one("SELECT id FROM users WHERE LOWER(email)=LOWER(?)", (emails[0],)):
            log.warning(
                "FINANCEOS_OWNER_EMAIL definido, mas a conta não existe. Defina FINANCEOS_OWNER_PASSWORD "
                "(8+ caracteres) para criá-la no próximo início."
            )
    _neutralize_legacy_owner()


def _neutralize_legacy_owner():
    """Detecta donos que ainda usam a senha padrão antiga (123456) e bloqueia em produção."""
    candidates = rows("SELECT id, email, password_hash FROM users WHERE COALESCE(is_owner, 0)=1")
    for email in owner_emails():
        extra = one("SELECT id, email, password_hash FROM users WHERE LOWER(email)=LOWER(?)", (email,))
        if extra and all(extra["id"] != c["id"] for c in candidates):
            candidates.append(extra)
    for u in candidates:
        if not check_password_hash(u["password_hash"], LEGACY_OWNER_PASSWORD):
            continue
        locked = os.environ.get("FINANCEOS_VERCEL") == "1" or os.environ.get("FINANCEOS_LOCK_DEFAULT_OWNER") == "1"
        if locked:
            conn().execute(
                "UPDATE users SET password_hash=?, auth_version=auth_version+1 WHERE id=?",
                (generate_password_hash(secrets.token_urlsafe(24)), u["id"]),
            )
            log.error(
                "SEGURANÇA: a conta de dono %s usava a senha padrão '123456' e foi BLOQUEADA. "
                "Defina FINANCEOS_OWNER_EMAIL e FINANCEOS_OWNER_PASSWORD para recuperar o acesso.",
                u["email"],
            )
        else:
            log.warning(
                "SEGURANÇA: a conta de dono %s ainda usa a senha padrão '123456'. Troque-a em Minha Conta "
                "antes de publicar o sistema.",
                u["email"],
            )


def get_plan_settings():
    row = one("SELECT plan_name, price_centavos, updated_at FROM billing_settings WHERE id=1")
    if not row:
        return {
            "planName": DEFAULT_PLAN_NAME,
            "priceCentavos": DEFAULT_PRICE_CENTAVOS,
            "price": from_cents(DEFAULT_PRICE_CENTAVOS),
            "updatedAt": now(),
        }
    return {
        "planName": row["plan_name"],
        "priceCentavos": int(row["price_centavos"]),
        "price": from_cents(row["price_centavos"]),
        "updatedAt": row["updated_at"],
    }


def _normalize_price_input(price_value):
    if isinstance(price_value, str):
        s = price_value.replace("R$", "").strip()
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        return s
    return price_value


def update_plan_settings(plan_name, price_value):
    clean_name = str(plan_name or "").strip()[:80]
    if not clean_name:
        fail("Informe um nome válido para o plano.")
    price_centavos = cents(_normalize_price_input(price_value))
    ts = now()
    conn().execute(
        "UPDATE billing_settings SET plan_name=?, price_centavos=?, updated_at=? WHERE id=1",
        (clean_name, price_centavos, ts),
    )
    audit("billing_settings", "UPDATE_PRICE", "1", {"plan": clean_name, "price_centavos": price_centavos})
    return get_plan_settings()


def _mp_request(method, path, body=None):
    token = os.environ.get("MP_ACCESS_TOKEN", "").strip()
    if not token:
        fail("Mercado Pago não configurado. Defina a variável de ambiente MP_ACCESS_TOKEN.", 503)
    url = f"https://api.mercadopago.com{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "FinanceOSPro/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="ignore")
        fail(f"Mercado Pago recusou a requisição ({err.code}): {detail[:240]}", 502)
    except urllib.error.URLError as err:
        fail(f"Erro de conexão com o Mercado Pago: {err.reason}", 502)


def create_checkout(user, host_url):
    if (user.get("subscription_status") == "active") and has_active_access(user):
        fail("Você já possui uma assinatura ativa.", 409)
    plan = get_plan_settings()
    public_url = os.environ.get("FINANCEOS_PUBLIC_URL", "").strip().rstrip("/") or host_url.rstrip("/")
    payload = {
        "reason": f"FinanceOS Pro - {plan['planName']}",
        "external_reference": user["id"],
        "payer_email": user["email"],
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": round(plan["priceCentavos"] / 100.0, 2),
            "currency_id": "BRL",
        },
        "back_url": f"{public_url}/assinatura?retorno=1",
        "status": "pending",
    }
    resp = _mp_request("POST", "/preapproval", payload)
    preapproval_id = resp.get("id")
    checkout_url = resp.get("init_point")
    if not preapproval_id or not checkout_url:
        fail("Mercado Pago não retornou link de pagamento.", 502)

    conn().execute(
        "UPDATE users SET mp_preapproval_id=? WHERE id=?",
        (preapproval_id, user["id"]),
    )
    audit("users", "CHECKOUT_CREATED", user["id"], {"preapproval_id": preapproval_id, "price": plan["price"]})
    return {"checkoutUrl": checkout_url, "preapprovalId": preapproval_id, "plan": plan}


def _next_expiry(base_iso=None, days=30 + GRACE_DAYS):
    now_dt = datetime.now(timezone.utc)
    base_dt = now_dt
    if base_iso:
        try:
            parsed = datetime.fromisoformat(base_iso.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed > now_dt:
                base_dt = parsed
        except ValueError:
            pass
    return (base_dt + timedelta(days=days)).isoformat()


def record_payment(user_id, gateway, gateway_payment_id, plan_name, amount_centavos, status="approved", paid_at=None):
    if one("SELECT id FROM payments WHERE gateway_payment_id=?", (gateway_payment_id,)):
        return False
    insert(
        "payments",
        {
            "user_id": user_id,
            "gateway": gateway,
            "gateway_payment_id": gateway_payment_id,
            "plan_name": plan_name,
            "amount_centavos": int(amount_centavos),
            "status": status,
            "paid_at": paid_at or now(),
        },
    )
    return True


def activate_user_subscription(user_id, days=30 + GRACE_DAYS, preapproval_id=None, exact_expiry=None):
    u = one(
        "SELECT subscription_status, subscription_expires_at, mp_preapproval_id FROM users WHERE id=?",
        (user_id,),
    )
    if not u:
        return
    base = None if u.get("subscription_status") == "trial" else u.get("subscription_expires_at")
    expires = exact_expiry or _next_expiry(base, days=days)
    pid = preapproval_id or u.get("mp_preapproval_id")
    conn().execute(
        "UPDATE users SET subscription_status='active', subscription_expires_at=?, mp_preapproval_id=? WHERE id=?",
        (expires, pid, user_id),
    )


def verify_mp_signature(req, body_json):
    secret = os.environ.get("MP_WEBHOOK_SECRET", "").strip()
    if not secret:
        if os.environ.get("FINANCEOS_ALLOW_UNSIGNED_WEBHOOK") == "1":
            return True
        fail("MP_WEBHOOK_SECRET não configurada no servidor.", 403)

    sig_header = req.headers.get("x-signature", "")
    request_id = req.headers.get("x-request-id", "")
    parts = {}
    for item in sig_header.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip()] = v.strip()
    ts = parts.get("ts")
    v1 = parts.get("v1")
    if not ts or not v1:
        fail("Assinatura do webhook ausente.", 403)

    data_id = req.args.get("data.id") or (body_json.get("data") or {}).get("id") or ""
    manifest_parts = []
    if data_id:
        manifest_parts.append(f"id:{str(data_id).lower()};")
    if request_id:
        manifest_parts.append(f"request-id:{request_id};")
    manifest_parts.append(f"ts:{ts};")
    manifest = "".join(manifest_parts)

    expected = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, v1):
        fail("Assinatura do webhook inválida.", 403)
    return True


def _apply_preapproval_data(preapproval):
    user_id = preapproval.get("external_reference")
    if not user_id:
        return False
    u = one("SELECT * FROM users WHERE id=?", (user_id,))
    if not u:
        return False

    status = preapproval.get("status", "")
    preapproval_id = preapproval.get("id")
    plan_name = (preapproval.get("reason") or get_plan_settings()["planName"]).replace("FinanceOS Pro - ", "")[:80]
    auto_rec = preapproval.get("auto_recurring") or {}
    amount_float = auto_rec.get("transaction_amount")

    if status == "authorized":
        exact_exp = None
        if preapproval.get("next_payment_date"):
            exact_exp = _next_expiry(preapproval["next_payment_date"], days=GRACE_DAYS)
        activate_user_subscription(user_id, preapproval_id=preapproval_id, exact_expiry=exact_exp)
        summarized = preapproval.get("summarized") or {}
        charged_qty = int(summarized.get("charged_quantity") or 0)
        if charged_qty >= 1 and amount_float:
            amt_centavos = cents(amount_float)
            record_payment(
                user_id=user_id,
                gateway="mercadopago",
                gateway_payment_id=f"mp_preapproval_{preapproval_id}_c{charged_qty}",
                plan_name=plan_name,
                amount_centavos=amt_centavos,
                status="approved",
                paid_at=summarized.get("last_charged_date") or now(),
            )
    elif status in ("paused", "cancelled"):
        conn().execute(
            "UPDATE users SET subscription_status='canceled' WHERE id=?",
            (user_id,),
        )
    return True


def process_mp_webhook(req, payload):
    verify_mp_signature(req, payload)
    event_type = payload.get("type") or req.args.get("type") or ""
    data_id = (payload.get("data") or {}).get("id") or req.args.get("data.id")
    if not data_id:
        return {"ignored": True}

    if event_type == "subscription_preapproval":
        pre = _mp_request("GET", f"/preapproval/{data_id}")
        _apply_preapproval_data(pre)
        return {"processed": "subscription_preapproval", "id": str(data_id)}

    if event_type == "subscription_authorized_payment":
        ap = _mp_request("GET", f"/authorized_payments/{data_id}")
        pre_id = ap.get("preapproval_id")
        if pre_id:
            pre = _mp_request("GET", f"/preapproval/{pre_id}")
            user_id = pre.get("external_reference")
            if user_id and ap.get("status") in ("processed", "approved"):
                plan_name = (pre.get("reason") or get_plan_settings()["planName"]).replace("FinanceOS Pro - ", "")[:80]
                amt_centavos = cents(ap.get("transaction_amount") or 0, allow_zero=True)
                if amt_centavos > 0:
                    record_payment(
                        user_id=user_id,
                        gateway="mercadopago",
                        gateway_payment_id=f"mp_authpay_{data_id}",
                        plan_name=plan_name,
                        amount_centavos=amt_centavos,
                        status="approved",
                        paid_at=ap.get("date_created") or now(),
                    )
                activate_user_subscription(user_id, preapproval_id=pre_id)
        return {"processed": "subscription_authorized_payment", "id": str(data_id)}

    if event_type == "payment":
        pay = _mp_request("GET", f"/v1/payments/{data_id}")
        user_id = pay.get("external_reference")
        if user_id and pay.get("status") == "approved":
            amt_centavos = cents(pay.get("transaction_amount") or 0, allow_zero=True)
            if amt_centavos > 0:
                record_payment(
                    user_id=user_id,
                    gateway="mercadopago",
                    gateway_payment_id=f"mp_pay_{data_id}",
                    plan_name=get_plan_settings()["planName"],
                    amount_centavos=amt_centavos,
                    status="approved",
                    paid_at=pay.get("date_approved") or now(),
                )
            activate_user_subscription(user_id)
        return {"processed": "payment", "id": str(data_id)}

    return {"ignored": True, "type": event_type}


def sync_user_subscription(user):
    pid = user.get("mp_preapproval_id")
    if pid and os.environ.get("MP_ACCESS_TOKEN"):
        pre = _mp_request("GET", f"/preapproval/{pid}")
        _apply_preapproval_data(pre)
    updated = one("SELECT * FROM users WHERE id=?", (user["id"],))
    return {
        "hasAccess": has_active_access(updated),
        "status": updated.get("subscription_status") or "free",
        "expiresAt": updated.get("subscription_expires_at"),
    }


def cancel_subscription(user):
    """Cancela a renovação. O cliente mantém o acesso até o fim do período já pago."""
    if is_owner(user):
        fail("A conta do dono não possui assinatura.")
    status = user.get("subscription_status") or "free"
    if status == "trial":
        fail("Você está no teste grátis: não há cobrança para cancelar.")
    if status != "active":
        fail("Não há assinatura ativa para cancelar.")
    pid = user.get("mp_preapproval_id")
    if pid and os.environ.get("MP_ACCESS_TOKEN"):
        _mp_request("PUT", f"/preapproval/{pid}", {"status": "cancelled"})
    conn().execute("UPDATE users SET subscription_status='canceled' WHERE id=?", (user["id"],))
    audit("users", "SUBSCRIPTION_CANCELED", user["id"])
    updated = one("SELECT * FROM users WHERE id=?", (user["id"],))
    return {
        "status": "canceled",
        "accessUntil": updated.get("subscription_expires_at"),
        "hasAccess": has_active_access(updated),
    }


def admin_manual_access(target_user_id, action, days=30, record_sale=False):
    u = one("SELECT * FROM users WHERE id=?", (target_user_id,))
    if not u:
        fail("Usuário não encontrado.", 404)

    if action == "activate":
        days = max(1, min(int(days or 30), 3650))
        activate_user_subscription(target_user_id, days=days)
        if record_sale:
            plan = get_plan_settings()
            record_payment(
                user_id=target_user_id,
                gateway="manual",
                gateway_payment_id=f"manual_{uuid.uuid4().hex}",
                plan_name=plan["planName"],
                amount_centavos=plan["priceCentavos"],
                status="approved",
            )
        audit("users", "ADMIN_ACTIVATE", target_user_id, {"days": days, "record_sale": bool(record_sale)})
    elif action == "block":
        conn().execute(
            "UPDATE users SET subscription_status='canceled', subscription_expires_at=NULL WHERE id=?",
            (target_user_id,),
        )
        audit("users", "ADMIN_BLOCK", target_user_id)
    else:
        fail("Ação inválida. Use 'activate' ou 'block'.")


def admin_overview():
    plan = get_plan_settings()
    totals = one(
        """
        SELECT COUNT(*) AS vendas, COALESCE(SUM(amount_centavos), 0) AS total_centavos
        FROM payments
        WHERE status = 'approved'
        """
    ) or {"vendas": 0, "total_centavos": 0}

    month_prefix = datetime.now(timezone.utc).strftime("%Y-%m")
    month_totals = one(
        """
        SELECT COUNT(*) AS vendas, COALESCE(SUM(amount_centavos), 0) AS total_centavos
        FROM payments
        WHERE status = 'approved' AND paid_at LIKE ?
        """,
        (month_prefix + "%",),
    ) or {"vendas": 0, "total_centavos": 0}

    by_plan_rows = rows(
        """
        SELECT plan_name,
               COUNT(*) AS vendas,
               COALESCE(SUM(amount_centavos), 0) AS total_centavos
        FROM payments
        WHERE status = 'approved'
        GROUP BY plan_name
        ORDER BY total_centavos DESC
        """
    )

    user_rows = rows(
        """
        SELECT u.id, u.nome, u.email, u.role, u.criado_em,
               COALESCE(u.is_owner, 0) AS is_owner,
               COALESCE(u.subscription_status, 'free') AS subscription_status,
               u.subscription_expires_at,
               COALESCE(SUM(CASE WHEN p.status = 'approved' THEN p.amount_centavos ELSE 0 END), 0) AS total_pago_centavos,
               COUNT(CASE WHEN p.status = 'approved' THEN 1 END) AS qtd_pagamentos
        FROM users u
        LEFT JOIN payments p ON p.user_id = u.id
        GROUP BY u.id, u.nome, u.email, u.role, u.criado_em, u.is_owner, u.subscription_status, u.subscription_expires_at
        ORDER BY u.criado_em DESC
        """
    )

    users_formatted = []
    active_subscribers = 0
    trial_users = 0
    for u in user_rows:
        owner_flag = is_owner(u)
        active_flag = has_active_access(u)
        if active_flag and not owner_flag:
            if (u["subscription_status"] or "free") == "trial":
                trial_users += 1
            else:
                active_subscribers += 1
        users_formatted.append(
            {
                "id": u["id"],
                "name": u["nome"],
                "email": u["email"],
                "createdAt": u["criado_em"],
                "isOwner": owner_flag,
                "hasAccess": active_flag,
                "status": "owner" if owner_flag else (u["subscription_status"] or "free"),
                "expiresAt": u["subscription_expires_at"],
                "totalPaid": from_cents(u["total_pago_centavos"]),
                "paymentsCount": int(u["qtd_pagamentos"]),
            }
        )

    return {
        "plan": plan,
        "metrics": {
            "totalUsers": len(users_formatted),
            "activeSubscribers": active_subscribers,
            "trialUsers": trial_users,
            "totalSalesCount": int(totals["vendas"]),
            "totalRevenue": from_cents(totals["total_centavos"]),
            "monthSalesCount": int(month_totals["vendas"]),
            "monthRevenue": from_cents(month_totals["total_centavos"]),
            "mpConfigured": bool(os.environ.get("MP_ACCESS_TOKEN")),
        },
        "byPlan": [
            {
                "planName": r["plan_name"],
                "salesCount": int(r["vendas"]),
                "revenue": from_cents(r["total_centavos"]),
            }
            for r in by_plan_rows
        ],
        "users": users_formatted,
    }
