"""FinanceOS Pro — Dashboard de Controle Financeiro (SQLite local / Neon PostgreSQL na Vercel)."""
import sys

if sys.version_info < (3, 10):
    raise SystemExit("Instale Python 3.10 ou superior.")

import io
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import time
import uuid
from datetime import timedelta
from pathlib import Path

from localweb import (
    HTTPException,
    LocalApp,
    check_password_hash,
    g,
    generate_password_hash,
    jsonify,
    make_server,
    render_template,
    request,
    send_file,
    session,
)
from billing import (
    admin_manual_access,
    admin_overview,
    cancel_subscription,
    create_checkout,
    ensure_billing_schema,
    get_plan_settings,
    has_active_access,
    is_owner,
    owner_emails,
    process_mp_webhook,
    start_trial,
    sync_owner_flag,
    sync_user_subscription,
    trial_days,
    update_plan_settings,
)
from accounts import (
    TERMS_VERSION,
    company_name,
    consume_reset_token,
    delete_account,
    ensure_account_schema,
    prepare_password_reset,
    send_mail,
    support_email,
)
from maintenance import data_directory, database_lock
from pgstorage import initialize as init_postgres
from planner import (
    answer_planner_chat,
    build_financial_analysis,
    create_plan_task,
    delete_plan_task,
    ensure_planner_schema,
    generate_ai_plan,
    load_planner_settings,
    save_goal_plan,
    save_planner_settings,
    update_plan_task,
)
from storage import (
    ACCOUNT_ROLES,
    TX_TYPES,
    add_months,
    audit,
    cents,
    clear_user_data,
    conn,
    fail,
    insert,
    is_postgres,
    iso_date,
    load_user_workspace,
    now,
    one,
    safe_user,
    seed_default_user_data,
    text,
    transaction,
)

try:
    import psycopg
    PG_INTEGRITY_ERROR = psycopg.IntegrityError
except ImportError:
    PG_INTEGRITY_ERROR = sqlite3.IntegrityError


def create_app(config=None):
    app = LocalApp(__name__)
    directory = data_directory() if not config else Path(config["DATABASE"]).parent
    directory.mkdir(parents=True, exist_ok=True)
    app.config.update(
        DATABASE=str(directory / "financeos.db"),
        SESSION_COOKIE_NAME="financeos_session",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        MAX_CONTENT_LENGTH=32 * 1024 * 1024,
    )
    if config:
        app.config.update(config)

    if is_postgres():
        init_postgres()
    else:
        with app.app_context():
            version = conn().execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError("Versão do banco incompatível; nenhum dado foi alterado.")
            conn().execute("PRAGMA journal_mode=WAL")
            conn().executescript((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))
            conn().commit()
            conn().close()
            g.pop("conn", None)

    with app.app_context():
        ensure_billing_schema()
        ensure_account_schema()
        ensure_planner_schema()
        c = g.pop("conn", None)
        if c:
            c.close()

    hits = {}

    def client_ip():
        fwd = request.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[0].strip() or "local"

    def rate_limit(key, limit, window, message, record=True):
        """Limitador em memória por chave (e-mail/IP). Em serverless vale por instância."""
        t = time.monotonic()
        if len(hits) > 5000:
            for k in [k for k, v in hits.items() if not v or t - v[-1] > 3600]:
                hits.pop(k, None)
        recent = [x for x in hits.get(key, []) if t - x < window]
        if len(recent) >= limit:
            hits[key] = recent
            fail(message, 429)
        if record:
            recent.append(t)
        hits[key] = recent

    @app.teardown_appcontext
    def close_db(error=None):
        c = g.pop("conn", None)
        if c:
            c.close()

    def payload():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            fail("Envie um objeto JSON válido.")
        return d

    def parse_email(d):
        s = text(d, "email", 254).lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", s):
            fail("E-mail inválido.")
        return s

    def parse_password(d, key="password"):
        v = d.get(key)
        if not isinstance(v, str) or not 8 <= len(v) <= 200:
            fail("A senha deve ter entre 8 e 200 caracteres.")
        return v

    def login_user(u):
        session.clear()
        session.update(
            user_id=u["id"],
            auth_version=u["auth_version"],
            csrf=secrets.token_hex(32),
        )
        return jsonify(
            ok=True,
            csrf=session["csrf"],
            user=safe_user(u),
            mode="neon" if is_postgres() else "sqlite",
        )

    @app.before_request
    def security():
        g.user = None
        if not request.path.startswith("/api/"):
            return
        if request.path == "/api/webhooks/mercadopago":
            return
        if request.method != "GET":
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                fail("Origem não autorizada.", 403)
            csrf = request.headers.get("X-CSRF-Token", "")
            if not csrf or not secrets.compare_digest(csrf, session.get("csrf", "")):
                fail("Sessão inválida. Atualize a página.", 403)
        uid = session.get("user_id")
        if uid:
            u = one("SELECT * FROM users WHERE id=?", (uid,))
            if u and u["auth_version"] == session.get("auth_version"):
                g.user = u
            else:
                session.clear()
        public = (
            "/api/session",
            "/api/login",
            "/api/signup",
            "/api/billing/plan",
            "/api/password/forgot",
            "/api/password/reset",
        )
        if request.path not in public and not g.user:
            fail("Entre na sua conta para continuar.", 401)
        if request.path.startswith("/api/admin/") and not is_owner(g.user):
            fail("Acesso restrito ao dono do sistema.", 403)

        billing_open = (
            "/api/session",
            "/api/login",
            "/api/signup",
            "/api/logout",
            "/api/billing/plan",
            "/api/billing/status",
            "/api/billing/checkout",
            "/api/billing/sync",
            "/api/billing/cancel",
            "/api/account/delete",
            "/api/password/forgot",
            "/api/password/reset",
        )
        if (
            g.user
            and request.path not in billing_open
            and not request.path.startswith("/api/admin/")
            and not has_active_access(g.user)
        ):
            fail("Assinatura mensal necessária para usar o FinanceOS Pro.", 402)

    @app.after_request
    def security_headers(r):
        r.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
                "Content-Security-Policy": (
                    "default-src 'self'; "
                    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
                    "worker-src 'self' blob: https://cdnjs.cloudflare.com; "
                    "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
                    "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com data:; "
                    "img-src 'self' data: blob:; "
                    "connect-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
                    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
                ),
            }
        )
        if os.environ.get("FINANCEOS_VERCEL") == "1":
            r.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.path.startswith("/api/"):
            r.headers["Cache-Control"] = "no-store"
        return r

    @app.errorhandler(Exception)
    def handle_errors(e):
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        if isinstance(e, (sqlite3.IntegrityError, PG_INTEGRITY_ERROR)):
            return jsonify(error="Registro duplicado ou referência inválida."), 409
        app.logger.exception("Falha na rota %s %s", request.method, request.path)
        return jsonify(error="Falha interna. Tente novamente em instantes."), 500

    def legal_page(name):
        html = render_template(name)
        contact = support_email() or "o canal de suporte informado no site"
        for key, val in (
            ("{{COMPANY}}", company_name()),
            ("{{SUPPORT_EMAIL}}", contact),
            ("{{TERMS_VERSION}}", TERMS_VERSION),
            ("{{TRIAL_DAYS}}", str(trial_days())),
        ):
            html = html.replace(key, val)
        return html

    @app.get("/healthz")
    def healthz():
        return jsonify(ok=True, service="financeos")

    @app.get("/termos")
    def terms_page():
        return legal_page("termos.html")

    @app.get("/privacidade")
    def privacy_page():
        return legal_page("privacidade.html")

    @app.get("/")
    def index():
        html = render_template("index.html")
        if "initFinanceOSBilling" not in html:
            snippet = (
                "<script>"
                "(function initFinanceOSBilling(){"
                "function applyUser(u){"
                "const ex=document.getElementById('financeos-owner-btn');"
                "if(!u){if(ex)ex.remove();return;}"
                "if(u.isOwner){if(!ex){const a=document.createElement('a');"
                "a.id='financeos-owner-btn';a.href='/admin';a.textContent='Painel do Dono';"
                "a.style.cssText='position:fixed;bottom:16px;right:16px;z-index:9999;background:#1e3a8a;color:#fff;padding:10px 14px;border-radius:10px;text-decoration:none;font-weight:700;font-family:system-ui,sans-serif;box-shadow:0 6px 18px rgba(0,0,0,.35);';"
                "document.body.appendChild(a);}}"
                "else if(!u.hasAccess){window.location.href='/assinatura';}}"
                "const origFetch=window.fetch.bind(window);"
                "async function checkSess(){try{const r=await origFetch('/api/session',{credentials:'same-origin'});const s=await r.json();applyUser(s.user);}catch(_){}}"
                "window.fetch=async function(...args){const res=await origFetch(...args);"
                "try{const url=typeof args[0]==='string'?args[0]:(args[0]&&args[0].url)||'';"
                "if(res.status===402&&url.includes('/api/')){window.location.href='/assinatura';}"
                "else if(res.ok&&(url.includes('/api/login')||url.includes('/api/signup')||url.includes('/api/logout'))){setTimeout(checkSess,120);}}"
                "catch(_){}return res;};"
                "checkSess();})();"
                "</script>"
            )
            if "</body>" in html:
                html = html.replace("</body>", snippet + "\n</body>", 1)
            else:
                html += snippet
        return html

    @app.get("/print")
    def print_page():
        return render_template("print.html")

    @app.get("/api/session")
    def session_info():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(32)
        return jsonify(
            user=safe_user(g.user) if g.user else None,
            csrf=session["csrf"],
            mode="neon" if is_postgres() else "sqlite",
        )

    @app.post("/api/signup")
    def signup():
        d = payload()
        email = parse_email(d)
        pw = parse_password(d)
        if d.get("acceptTerms") is not True:
            fail("Para criar a conta, aceite os Termos de Uso e a Política de Privacidade.")
        rate_limit(
            f"signup:{client_ip()}", 10, 3600,
            "Muitos cadastros a partir desta rede. Tente novamente mais tarde.",
        )
        if email in owner_emails():
            fail("Este e-mail está reservado. Utilize outro e-mail.", 409)
        raw_name = d.get("name") or d.get("nome") or email.split("@")[0].replace(".", " ").title()
        nome = str(raw_name).strip()[:120] or "Usuário"

        with transaction():
            if one("SELECT id FROM users WHERE LOWER(email)=LOWER(?)", (email,)):
                fail("Este e-mail já está cadastrado.", 409)
            uid = str(uuid.uuid4())
            insert(
                "users",
                {
                    "id": uid,
                    "nome": nome,
                    "email": email,
                    "role": "Conta Premium",
                    "dark_mode": 0,
                    "password_hash": generate_password_hash(pw),
                    "auth_version": 1,
                    "criado_em": now(),
                },
            )
            seed_default_user_data(uid, with_samples=False)
            start_trial(uid)
            u = one("SELECT * FROM users WHERE id=?", (uid,))
            audit("users", "SIGNUP", uid, {"email": email, "terms": TERMS_VERSION})
        return login_user(u)

    @app.post("/api/login")
    def login():
        d = payload()
        email = parse_email(d)
        pw = d.get("password", "")
        if not isinstance(pw, str) or len(pw) > 200:
            fail("Senha inválida.")
        msg = "Muitas tentativas de acesso. Aguarde 5 minutos."
        rate_limit(f"login:{email}", 8, 300, msg, record=False)
        rate_limit(f"login-ip:{client_ip()}", 40, 300, msg, record=False)
        u = one("SELECT * FROM users WHERE LOWER(email)=LOWER(?)", (email,))
        if not u or not check_password_hash(u["password_hash"], pw):
            rate_limit(f"login:{email}", 8, 300, msg)
            rate_limit(f"login-ip:{client_ip()}", 40, 300, msg)
            fail("E-mail ou senha incorretos.", 401)
        hits.pop(f"login:{email}", None)
        with transaction():
            sync_owner_flag(u["id"], u["email"])
        u = one("SELECT * FROM users WHERE id=?", (u["id"],))
        return login_user(u)

    @app.post("/api/password/forgot")
    def password_forgot():
        d = payload()
        email = parse_email(d)
        rate_limit(f"forgot:{email}", 3, 900, "Aguarde alguns minutos antes de pedir um novo link.")
        rate_limit(f"forgot-ip:{client_ip()}", 10, 900, "Muitas solicitações. Tente novamente mais tarde.")
        u = one("SELECT * FROM users WHERE LOWER(email)=LOWER(?)", (email,))
        if u:
            with transaction():
                mail = prepare_password_reset(u, request.host_url)
            if mail:
                send_mail(*mail)
        # Resposta idêntica exista ou não a conta (evita enumeração de usuários).
        return jsonify(ok=True, message="Se o e-mail estiver cadastrado, enviamos um link para redefinir a senha.")

    @app.post("/api/password/reset")
    def password_reset():
        d = payload()
        new_pw = parse_password(d, "newPassword")
        rate_limit(f"reset-ip:{client_ip()}", 15, 900, "Muitas tentativas. Tente novamente mais tarde.")
        with transaction():
            uid = consume_reset_token(d.get("token"))
            conn().execute(
                "UPDATE users SET password_hash=?, auth_version=auth_version+1 WHERE id=?",
                (generate_password_hash(new_pw), uid),
            )
            audit("users", "PASSWORD_RESET_DONE", uid)
        return jsonify(ok=True, message="Senha redefinida! Entre com a nova senha.")

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/state")
    def get_state():
        return jsonify(load_user_workspace(g.user["id"]))

    @app.put("/api/profile")
    def update_profile():
        d = payload()
        uid = g.user["id"]
        nome = text(d, "name", 120) if "name" in d else g.user["nome"]
        role = d.get("role", g.user["role"])
        if role not in ACCOUNT_ROLES:
            fail("Tipo de conta inválido.")
        email = parse_email(d) if d.get("email") else g.user["email"]
        dark_mode = int(bool(d["darkMode"])) if "darkMode" in d else g.user["dark_mode"]

        with transaction():
            if email.lower() != g.user["email"].lower():
                existing = one("SELECT id FROM users WHERE LOWER(email)=LOWER(?) AND id<>?", (email, uid))
                if existing:
                    fail("Outro usuário já utiliza este e-mail.", 409)
            conn().execute(
                "UPDATE users SET nome=?, role=?, email=?, dark_mode=? WHERE id=?",
                (nome, role, email, dark_mode, uid),
            )
            audit("users", "UPDATE_PROFILE", uid)
            u = one("SELECT * FROM users WHERE id=?", (uid,))
        return jsonify(profile=safe_user(u))

    @app.post("/api/password")
    def change_password():
        d = payload()
        current_pw = d.get("currentPassword", "")
        new_pw = parse_password(d, "newPassword")
        if not isinstance(current_pw, str) or not check_password_hash(g.user["password_hash"], current_pw):
            fail("Senha atual incorreta.", 401)
        uid = g.user["id"]
        with transaction():
            conn().execute(
                "UPDATE users SET password_hash=?, auth_version=auth_version+1 WHERE id=?",
                (generate_password_hash(new_pw), uid),
            )
            audit("users", "CHANGE_PASSWORD", uid)
            u = one("SELECT * FROM users WHERE id=?", (uid,))
        return login_user(u)

    @app.post("/api/banks")
    def create_bank():
        d = payload()
        name = text(d, "name", 60).lower()
        uid = g.user["id"]
        with transaction():
            if one("SELECT id FROM banks WHERE user_id=? AND LOWER(nome)=LOWER(?)", (uid, name)):
                fail("Este banco já está cadastrado.", 409)
            bid = insert("banks", {"user_id": uid, "nome": name})
            audit("banks", "INSERT", bid, {"nome": name})
        return jsonify(id=bid, name=name), 201

    @app.delete("/api/banks/<int:bid>")
    def delete_bank(bid):
        uid = g.user["id"]
        with transaction():
            bank = one("SELECT * FROM banks WHERE id=? AND user_id=?", (bid, uid))
            if not bank:
                fail("Banco não encontrado.", 404)
            total = one("SELECT COUNT(*) AS n FROM banks WHERE user_id=?", (uid,))["n"]
            if total <= 1:
                fail("Mantenha ao menos um banco cadastrado.", 409)
            conn().execute("DELETE FROM transactions WHERE user_id=? AND LOWER(bank)=LOWER(?)", (uid, bank["nome"]))
            conn().execute("DELETE FROM banks WHERE id=? AND user_id=?", (bid, uid))
            audit("banks", "DELETE", bid, {"nome": bank["nome"]})
        return jsonify(ok=True)

    @app.post("/api/categories")
    def create_category():
        d = payload()
        name = text(d, "name", 80)
        uid = g.user["id"]
        with transaction():
            if one("SELECT id FROM categories WHERE user_id=? AND LOWER(nome)=LOWER(?)", (uid, name)):
                fail("Esta categoria já existe.", 409)
            cid = insert("categories", {"user_id": uid, "nome": name})
            audit("categories", "INSERT", cid, {"nome": name})
        return jsonify(id=cid, name=name), 201

    @app.delete("/api/categories/<int:cid>")
    def delete_category(cid):
        uid = g.user["id"]
        with transaction():
            cat = one("SELECT * FROM categories WHERE id=? AND user_id=?", (cid, uid))
            if not cat:
                fail("Categoria não encontrada.", 404)
            total = one("SELECT COUNT(*) AS n FROM categories WHERE user_id=?", (uid,))["n"]
            if total <= 1:
                fail("Mantenha ao menos uma categoria cadastrada.", 409)
            conn().execute("DELETE FROM budgets WHERE user_id=? AND LOWER(category)=LOWER(?)", (uid, cat["nome"]))
            conn().execute("DELETE FROM categories WHERE id=? AND user_id=?", (cid, uid))
            audit("categories", "DELETE", cid, {"nome": cat["nome"]})
        return jsonify(ok=True)

    @app.post("/api/rules")
    def create_rule():
        d = payload()
        keyword = text(d, "keyword", 80).lower()
        category = text(d, "category", 80)
        uid = g.user["id"]
        with transaction():
            if one("SELECT id FROM rules WHERE user_id=? AND LOWER(keyword)=LOWER(?)", (uid, keyword)):
                fail("Já existe uma regra para esta palavra-chave.", 409)
            rid = insert("rules", {"user_id": uid, "keyword": keyword, "category": category})
            audit("rules", "INSERT", rid, {"keyword": keyword, "category": category})
        return jsonify(id=rid, keyword=keyword, category=category), 201

    @app.delete("/api/rules/<int:rid>")
    def delete_rule(rid):
        uid = g.user["id"]
        with transaction():
            rule = one("SELECT * FROM rules WHERE id=? AND user_id=?", (rid, uid))
            if not rule:
                fail("Regra não encontrada.", 404)
            conn().execute("DELETE FROM rules WHERE id=? AND user_id=?", (rid, uid))
            audit("rules", "DELETE", rid, {"keyword": rule["keyword"]})
        return jsonify(ok=True)

    @app.post("/api/transactions")
    def create_transaction():
        d = payload()
        uid = g.user["id"]
        bank = text(d, "bank", 60).lower()
        desc = text(d, "desc", 200)
        category = text(d, "category", 80)
        tx_type = d.get("type")
        if tx_type not in TX_TYPES:
            fail("Tipo de movimentação inválido.")
        dt = iso_date(d.get("date"))
        amt = cents(d.get("amount"))
        rec_type = d.get("recurrenceType", "single")
        if rec_type not in ("single", "installment", "fixed"):
            fail("Tipo de recorrência inválido.")

        created_ids = []
        with transaction():
            if not one("SELECT id FROM banks WHERE user_id=? AND LOWER(nome)=LOWER(?)", (uid, bank)):
                fail("Banco selecionado não existe no seu cadastro.", 404)
            ts = now()
            if rec_type == "installment":
                count = int(d.get("installmentsCount", 2))
                if not 2 <= count <= 72:
                    fail("Número de parcelas deve ficar entre 2 e 72.")
                for i in range(count):
                    tid = insert(
                        "transactions",
                        {
                            "user_id": uid,
                            "bank": bank,
                            "date": add_months(dt, i),
                            "desc_text": f"{desc} ({i + 1}/{count})",
                            "category": category,
                            "type": tx_type,
                            "amount_centavos": amt,
                            "criado_em": ts,
                        },
                    )
                    created_ids.append(tid)
            elif rec_type == "fixed":
                count = int(d.get("fixedMonths", 12))
                if not 2 <= count <= 60:
                    fail("Quantidade de meses deve ficar entre 2 e 60.")
                for i in range(count):
                    tid = insert(
                        "transactions",
                        {
                            "user_id": uid,
                            "bank": bank,
                            "date": add_months(dt, i),
                            "desc_text": f"{desc} [Fixa]",
                            "category": category,
                            "type": tx_type,
                            "amount_centavos": amt,
                            "criado_em": ts,
                        },
                    )
                    created_ids.append(tid)
            else:
                tid = insert(
                    "transactions",
                    {
                        "user_id": uid,
                        "bank": bank,
                        "date": dt,
                        "desc_text": desc,
                        "category": category,
                        "type": tx_type,
                        "amount_centavos": amt,
                        "criado_em": ts,
                    },
                )
                created_ids.append(tid)
            audit("transactions", "INSERT", created_ids[0], {"count": len(created_ids), "bank": bank})
        return jsonify(ids=created_ids), 201

    @app.put("/api/transactions/<int:tid>")
    def update_transaction(tid):
        d = payload()
        uid = g.user["id"]
        bank = text(d, "bank", 60).lower()
        desc = text(d, "desc", 200)
        category = text(d, "category", 80)
        tx_type = d.get("type")
        if tx_type not in TX_TYPES:
            fail("Tipo de movimentação inválido.")
        dt = iso_date(d.get("date"))
        amt = cents(d.get("amount"))

        with transaction():
            old = one("SELECT * FROM transactions WHERE id=? AND user_id=?", (tid, uid))
            if not old:
                fail("Lançamento não encontrado.", 404)
            if not one("SELECT id FROM banks WHERE user_id=? AND LOWER(nome)=LOWER(?)", (uid, bank)):
                fail("Banco selecionado não existe no seu cadastro.", 404)
            conn().execute(
                "UPDATE transactions SET bank=?, date=?, desc_text=?, category=?, type=?, amount_centavos=? WHERE id=? AND user_id=?",
                (bank, dt, desc, category, tx_type, amt, tid, uid),
            )
            audit("transactions", "UPDATE", tid)
        return jsonify(ok=True)

    @app.delete("/api/transactions/<int:tid>")
    def delete_transaction(tid):
        uid = g.user["id"]
        with transaction():
            old = one("SELECT * FROM transactions WHERE id=? AND user_id=?", (tid, uid))
            if not old:
                fail("Lançamento não encontrado.", 404)
            conn().execute("DELETE FROM transactions WHERE id=? AND user_id=?", (tid, uid))
            audit("transactions", "DELETE", tid)
        return jsonify(ok=True)

    @app.put("/api/budgets")
    def upsert_budget():
        d = payload()
        uid = g.user["id"]
        category = text(d, "category", 80)
        amt = cents(d.get("amount"))
        with transaction():
            existing = one(
                "SELECT id FROM budgets WHERE user_id=? AND LOWER(category)=LOWER(?)",
                (uid, category),
            )
            if existing:
                conn().execute(
                    "UPDATE budgets SET category=?, amount_centavos=? WHERE id=? AND user_id=?",
                    (category, amt, existing["id"], uid),
                )
                bid = existing["id"]
            else:
                bid = insert("budgets", {"user_id": uid, "category": category, "amount_centavos": amt})
            audit("budgets", "UPSERT", bid, {"category": category})
        return jsonify(id=bid, ok=True)

    @app.delete("/api/budgets/<int:bid>")
    def delete_budget(bid):
        uid = g.user["id"]
        with transaction():
            old = one("SELECT * FROM budgets WHERE id=? AND user_id=?", (bid, uid))
            if not old:
                fail("Orçamento não encontrado.", 404)
            conn().execute("DELETE FROM budgets WHERE id=? AND user_id=?", (bid, uid))
            audit("budgets", "DELETE", bid)
        return jsonify(ok=True)

    @app.post("/api/goals")
    def create_goal():
        d = payload()
        uid = g.user["id"]
        title = text(d, "title", 120)
        target = cents(d.get("target"))
        current = cents(d.get("current", 0), allow_zero=True)
        with transaction():
            gid = insert(
                "goals",
                {"user_id": uid, "title": title, "target_centavos": target, "current_centavos": current},
            )
            audit("goals", "INSERT", gid, {"title": title})
        return jsonify(id=gid), 201

    @app.put("/api/goals/<int:gid>")
    def update_goal(gid):
        d = payload()
        uid = g.user["id"]
        with transaction():
            old = one("SELECT * FROM goals WHERE id=? AND user_id=?", (gid, uid))
            if not old:
                fail("Meta não encontrada.", 404)
            title = text(d, "title", 120) if "title" in d else old["title"]
            target = cents(d["target"]) if "target" in d else old["target_centavos"]
            current = cents(d["current"], allow_zero=True) if "current" in d else old["current_centavos"]
            conn().execute(
                "UPDATE goals SET title=?, target_centavos=?, current_centavos=? WHERE id=? AND user_id=?",
                (title, target, current, gid, uid),
            )
            audit("goals", "UPDATE", gid)
        return jsonify(ok=True)

    @app.delete("/api/goals/<int:gid>")
    def delete_goal(gid):
        uid = g.user["id"]
        with transaction():
            old = one("SELECT * FROM goals WHERE id=? AND user_id=?", (gid, uid))
            if not old:
                fail("Meta não encontrada.", 404)
            conn().execute("DELETE FROM goals WHERE id=? AND user_id=?", (gid, uid))
            audit("goals", "DELETE", gid)
        return jsonify(ok=True)

    @app.get("/api/planner")
    def get_planner():
        uid = g.user["id"]
        data = load_planner_settings(uid)
        data["analysis"] = build_financial_analysis(uid)
        return jsonify(data)

    @app.put("/api/planner/settings")
    def put_planner_settings():
        d = payload()
        uid = g.user["id"]
        with transaction():
            save_planner_settings(uid, d)
        data = load_planner_settings(uid)
        data["analysis"] = build_financial_analysis(uid)
        return jsonify(ok=True, planner=data)

    @app.put("/api/planner/goals/<int:gid>")
    def put_planner_goal(gid):
        d = payload()
        uid = g.user["id"]
        with transaction():
            save_goal_plan(uid, gid, d)
        data = load_planner_settings(uid)
        data["analysis"] = build_financial_analysis(uid)
        return jsonify(ok=True, planner=data)

    @app.post("/api/planner/tasks")
    def post_planner_task():
        d = payload()
        uid = g.user["id"]
        with transaction():
            tid = create_plan_task(uid, d)
        return jsonify(id=tid, ok=True), 201

    @app.put("/api/planner/tasks/<int:tid>")
    def put_planner_task(tid):
        d = payload()
        uid = g.user["id"]
        with transaction():
            update_plan_task(uid, tid, d)
        return jsonify(ok=True)

    @app.delete("/api/planner/tasks/<int:tid>")
    def del_planner_task(tid):
        uid = g.user["id"]
        with transaction():
            delete_plan_task(uid, tid)
        return jsonify(ok=True)

    @app.post("/api/planner/ai/generate")
    def post_planner_ai_generate():
        d = request.get_json(silent=True) or {}
        uid = g.user["id"]
        replace_pending = bool(d.get("replacePending", True))
        with transaction():
            result = generate_ai_plan(uid, replace_pending=replace_pending)
        data = load_planner_settings(uid)
        data["analysis"] = build_financial_analysis(uid)
        return jsonify(ok=True, result=result, planner=data)

    @app.post("/api/planner/ai/chat")
    def post_planner_ai_chat():
        d = payload()
        uid = g.user["id"]
        result = answer_planner_chat(uid, d.get("message", ""))
        return jsonify(ok=True, **result)

    @app.post("/api/extratos")
    def create_extrato():
        d = payload()
        uid = g.user["id"]
        period = text(d, "period", 60)
        bank = text(d, "bank", 60)
        name = text(d, "name", 200)
        upload_date = text(d, "date", 40)
        data_url = d.get("dataUrl", "")
        if not isinstance(data_url, str) or len(data_url) > 15 * 1024 * 1024:
            fail("Arquivo do extrato excede o limite permitido (15 MB).")
        with transaction():
            eid = insert(
                "extratos",
                {
                    "user_id": uid,
                    "period": period,
                    "bank": bank,
                    "name": name,
                    "upload_date": upload_date,
                    "data_url": data_url,
                },
            )
            audit("extratos", "INSERT", eid, {"name": name})
        return jsonify(id=eid), 201

    @app.delete("/api/extratos/<int:eid>")
    def delete_extrato(eid):
        uid = g.user["id"]
        with transaction():
            old = one("SELECT * FROM extratos WHERE id=? AND user_id=?", (eid, uid))
            if not old:
                fail("Extrato não encontrado.", 404)
            conn().execute("DELETE FROM extratos WHERE id=? AND user_id=?", (eid, uid))
            audit("extratos", "DELETE", eid)
        return jsonify(ok=True)

    @app.get("/api/backup/json")
    def backup_json():
        from backup import snapshot
        return jsonify(snapshot())

    @app.post("/api/backup/restore")
    def backup_restore():
        from backup import restore_json
        d = payload()
        backup_obj = d.get("backup", d)
        with transaction():
            counts = restore_json(backup_obj)
        return jsonify(ok=True, counts=counts)

    @app.get("/api/backup.db")
    def backup_db():
        if is_postgres():
            fail("Backup SQLite (.db) não disponível no Neon. Utilize o backup JSON.", 501)
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            target = sqlite3.connect(path)
            try:
                conn().backup(target)
            finally:
                target.close()
            content = Path(path).read_bytes()
        finally:
            Path(path).unlink(missing_ok=True)
        return send_file(
            io.BytesIO(content),
            mimetype="application/octet-stream",
            as_attachment=True,
            download_name="financeos_backup.db",
        )

    @app.post("/api/reset")
    def reset_user_data():
        uid = g.user["id"]
        with transaction():
            clear_user_data(uid)
            seed_default_user_data(uid, with_samples=True)
            audit("users", "RESET_DATA", uid)
        return jsonify(ok=True)

    @app.post("/api/export/xlsx")
    def export_xlsx():
        from spreadsheets import make_xlsx
        d = payload()
        filename = str(d.get("filename", "FinanceOS_Relatorio.xlsx"))
        if not filename.lower().endswith(".xlsx"):
            filename += ".xlsx"
        return send_file(
            io.BytesIO(make_xlsx(d)),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename,
        )

    @app.get("/assinatura")
    def assinatura_page():
        return render_template("assinatura.html")

    @app.get("/admin")
    def admin_page():
        return render_template("admin.html")

    @app.get("/api/billing/plan")
    def billing_plan():
        return jsonify(get_plan_settings())

    @app.get("/api/billing/status")
    def billing_status():
        return jsonify(
            plan=get_plan_settings(),
            user=safe_user(g.user),
            mpConfigured=bool(os.environ.get("MP_ACCESS_TOKEN")),
        )

    @app.post("/api/billing/checkout")
    def billing_checkout():
        with transaction():
            result = create_checkout(g.user, request.host_url)
        return jsonify(result)

    @app.post("/api/billing/sync")
    def billing_sync():
        with transaction():
            result = sync_user_subscription(g.user)
        return jsonify(result)

    @app.post("/api/billing/cancel")
    def billing_cancel():
        with transaction():
            result = cancel_subscription(g.user)
        return jsonify(ok=True, **result)

    @app.post("/api/account/delete")
    def account_delete():
        d = payload()
        with transaction():
            delete_account(g.user, d.get("password"))
        session.clear()
        return jsonify(ok=True)

    @app.post("/api/webhooks/mercadopago")
    def webhook_mercadopago():
        d = request.get_json(silent=True) or {}
        with transaction():
            result = process_mp_webhook(request, d)
        return jsonify(ok=True, **result)

    @app.get("/api/admin/overview")
    def get_admin_overview():
        return jsonify(admin_overview())

    @app.put("/api/admin/settings")
    def put_admin_settings():
        d = payload()
        with transaction():
            updated = update_plan_settings(d.get("planName"), d.get("price"))
        return jsonify(ok=True, plan=updated)

    @app.put("/api/admin/users/<uid>/access")
    def put_admin_user_access(uid):
        d = payload()
        with transaction():
            admin_manual_access(
                uid,
                action=d.get("action"),
                days=d.get("days", 30),
                record_sale=bool(d.get("recordSale", False)),
            )
        return jsonify(ok=True)

    return app


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        with database_lock(data_directory()):
            app = create_app()
            port = int(os.environ.get("FINANCEOS_PORT", "5080"))
            with make_server(app, port) as server:
                db_label = "Neon PostgreSQL (DATABASE_URL)" if is_postgres() else app.config["DATABASE"]
                print(
                    f"\nFinanceOS Pro — Servidor Local\n"
                    f"Abra: http://127.0.0.1:{port}\n"
                    f"Banco: {db_label}\n"
                    f"Para encerrar: Ctrl+C\n",
                    flush=True,
                )
                server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nEncerrado. Dados salvos com segurança.")
    except (OSError, RuntimeError, ValueError) as e:
        raise SystemExit(f"Falha ao iniciar: {e}")
