"""Camada de persistência, validação e regras de negócio do FinanceOS Pro."""
import calendar
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from localweb import HTTPException, current_app, g
from pgstorage import PGConnection

ACCOUNT_ROLES = ("Conta Premium", "Conta Gratuita", "Conta Empresarial")
TX_TYPES = ("Entrada", "Saída")

DEFAULT_BANKS = ["bradesco", "picpay", "santander"]
DEFAULT_CATEGORIES = ["Alimentação", "Salário", "Serviços", "Fatura", "Transporte", "Outros"]
DEFAULT_RULES = [
    ("uber", "Transporte"),
    ("99app", "Transporte"),
    ("ifood", "Alimentação"),
    ("market", "Alimentação"),
]
DEFAULT_BUDGETS = [("Alimentação", 80000)]
DEFAULT_GOALS = [
    ("Reserva de Emergência", 1500000, 500000),
    ("Viagem", 500000, 200000),
]
DEFAULT_TRANSACTIONS = [
    ("bradesco", "2026-09-10", "Compra Supermercado", "Alimentação", "Saída", 35000),
    ("bradesco", "2026-09-05", "Salário Mensal", "Salário", "Entrada", 550000),
    ("picpay", "2026-09-08", "Pix Recebido - Cliente", "Outros", "Entrada", 120000),
    ("picpay", "2026-09-02", "Assinatura Software", "Serviços", "Saída", 8990),
    ("santander", "2026-09-07", "Fatura Cartão Crédito", "Fatura", "Saída", 145000),
]


def now():
    return datetime.now(timezone.utc).isoformat()


def is_postgres():
    return bool(os.environ.get("DATABASE_URL"))


def conn():
    if "conn" not in g:
        if is_postgres():
            g.conn = PGConnection()
        else:
            g.conn = sqlite3.connect(current_app.config["DATABASE"], timeout=15)
            g.conn.row_factory = sqlite3.Row
            g.conn.execute("PRAGMA foreign_keys=ON")
            g.conn.execute("PRAGMA busy_timeout=15000")
    return g.conn


def rows(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args)]


def one(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


@contextmanager
def transaction():
    if is_postgres():
        with conn():
            yield
    else:
        with conn():
            conn().execute("BEGIN IMMEDIATE")
            yield


def fail(msg, code=400):
    raise HTTPException(code, msg)


def actor():
    return g.user


def text(d, key, maxlen=160, required=True):
    s = d.get(key, "")
    if s is None and not required:
        return ""
    if not isinstance(s, str):
        fail(f"{key}: informe texto válido.")
    s = s.strip()
    if (required and not s) or len(s) > maxlen:
        fail(f"{key}: campo inválido (máximo {maxlen} caracteres).")
    return s


def iso_date(v):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        fail("Data inválida. Utilize o formato AAAA-MM-DD.")
    try:
        d = date.fromisoformat(v)
    except ValueError:
        fail("Data inexistente.")
    if not 1900 <= d.year <= 2200:
        fail("Utilize datas entre 1900 e 2200.")
    return v


def add_months(date_str, months):
    d = date.fromisoformat(date_str)
    m = d.month - 1 + months
    year = d.year + m // 12
    month = m % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day).isoformat()


def cents(v, allow_zero=False):
    if isinstance(v, bool) or v is None or v == "":
        fail("Valor inválido.")
    raw = str(v).strip().replace(",", ".")
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        fail("Valor numérico inválido.")
    if not dec.is_finite():
        fail("Valor inválido.")
    n = int((dec * 100).quantize(Decimal("1")))
    if n < 0 or (not allow_zero and n == 0):
        fail("Informe um valor maior que zero." if not allow_zero else "Informe um valor igual ou maior que zero.")
    if n > 999999999999:
        fail("Valor acima do limite permitido.")
    return n


def from_cents(n):
    return round(int(n) / 100.0, 2)


def insert(table, d):
    keys = list(d)
    sql = f'INSERT INTO {table} ({",".join(keys)}) VALUES ({",".join("?" for _ in keys)})'
    if is_postgres() and table != "users":
        return conn().execute(sql + " RETURNING id", list(d.values())).fetchone()["id"]
    cur = conn().execute(sql, list(d.values()))
    return d["id"] if "id" in d else cur.lastrowid


def audit(table, op, registro="", detalhes=None):
    uid = actor()["id"] if actor() else None
    conn().execute(
        "INSERT INTO auditoria(ocorrido_em,usuario_id,tabela,operacao,registro,detalhes) VALUES(?,?,?,?,?,?)",
        (
            now(),
            uid,
            table,
            op,
            str(registro),
            json.dumps(detalhes, ensure_ascii=False) if detalhes is not None else None,
        ),
    )


def safe_user(u):
    from billing import access_days_left, has_active_access, is_owner

    return {
        "id": u["id"],
        "name": u["nome"],
        "email": u["email"],
        "role": u["role"],
        "darkMode": bool(u["dark_mode"]),
        "isOwner": is_owner(u),
        "hasAccess": has_active_access(u),
        "subscriptionStatus": u.get("subscription_status", "free") if isinstance(u, dict) else "free",
        "subscriptionExpiresAt": u.get("subscription_expires_at") if isinstance(u, dict) else None,
        "accessDaysLeft": access_days_left(u) if isinstance(u, dict) else None,
    }


def seed_default_user_data(user_id, with_samples=True):
    for b in DEFAULT_BANKS:
        insert("banks", {"user_id": user_id, "nome": b})
    for c in DEFAULT_CATEGORIES:
        insert("categories", {"user_id": user_id, "nome": c})
    for kw, cat in DEFAULT_RULES:
        insert("rules", {"user_id": user_id, "keyword": kw, "category": cat})
    if with_samples:
        for cat, amt in DEFAULT_BUDGETS:
            insert("budgets", {"user_id": user_id, "category": cat, "amount_centavos": amt})
        for title, target, current in DEFAULT_GOALS:
            insert(
                "goals",
                {"user_id": user_id, "title": title, "target_centavos": target, "current_centavos": current},
            )
        for bank, dt, desc_text, cat, tx_type, amt in DEFAULT_TRANSACTIONS:
            insert(
                "transactions",
                {
                    "user_id": user_id,
                    "bank": bank,
                    "date": dt,
                    "desc_text": desc_text,
                    "category": cat,
                    "type": tx_type,
                    "amount_centavos": amt,
                    "criado_em": now(),
                },
            )


def clear_user_data(user_id):
    for table in ("plan_tasks", "goal_plans", "financial_plans", "transactions", "budgets", "goals", "extratos", "rules", "categories", "banks"):
        conn().execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


def load_user_workspace(user_id):
    user = one("SELECT * FROM users WHERE id=?", (user_id,))
    if not user:
        fail("Usuário não encontrado.", 404)

    banks_rows = rows("SELECT id, nome FROM banks WHERE user_id=? ORDER BY id ASC", (user_id,))
    cats_rows = rows("SELECT id, nome FROM categories WHERE user_id=? ORDER BY id ASC", (user_id,))
    rules_rows = rows("SELECT id, keyword, category FROM rules WHERE user_id=? ORDER BY id ASC", (user_id,))
    budgets_rows = rows("SELECT id, category, amount_centavos FROM budgets WHERE user_id=? ORDER BY id ASC", (user_id,))
    goals_rows = rows("SELECT id, title, target_centavos, current_centavos FROM goals WHERE user_id=? ORDER BY id ASC", (user_id,))
    tx_rows = rows(
        "SELECT id, bank, date, desc_text, category, type, amount_centavos FROM transactions WHERE user_id=? ORDER BY date DESC, id DESC",
        (user_id,),
    )
    ext_rows = rows(
        "SELECT id, period, bank, name, upload_date, data_url FROM extratos WHERE user_id=? ORDER BY id DESC",
        (user_id,),
    )

    budgets_map = {}
    budgets_list = []
    for b in budgets_rows:
        amt = from_cents(b["amount_centavos"])
        budgets_map[b["category"]] = amt
        budgets_list.append({"id": b["id"], "category": b["category"], "amount": amt})

    workspace = {
        "profile": safe_user(user),
        "banks": [{"id": r["id"], "name": r["nome"]} for r in banks_rows],
        "categories": [{"id": r["id"], "name": r["nome"]} for r in cats_rows],
        "rules": [{"id": r["id"], "keyword": r["keyword"], "category": r["category"]} for r in rules_rows],
        "budgets": budgets_map,
        "budgetsList": budgets_list,
        "goals": [
            {
                "id": g_row["id"],
                "title": g_row["title"],
                "target": from_cents(g_row["target_centavos"]),
                "current": from_cents(g_row["current_centavos"]),
            }
            for g_row in goals_rows
        ],
        "transactions": [
            {
                "id": t["id"],
                "bank": t["bank"],
                "date": t["date"],
                "desc": t["desc_text"],
                "category": t["category"],
                "type": t["type"],
                "amount": from_cents(t["amount_centavos"]),
            }
            for t in tx_rows
        ],
        "extratos": [
            {
                "id": e["id"],
                "period": e["period"],
                "bank": e["bank"],
                "name": e["name"],
                "date": e["upload_date"],
                "dataUrl": e["data_url"] or "",
            }
            for e in ext_rows
        ],
    }

    from planner import build_financial_analysis, load_planner_settings

    planner_state = load_planner_settings(user_id)
    workspace["planner"] = planner_state
    planner_state["analysis"] = build_financial_analysis(user_id, workspace=workspace)
    return workspace
