"""Planejamento Financeiro e Consultor IA — compatível com SQLite local e Neon PostgreSQL."""
import json
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import date, datetime, timezone

from storage import (
    add_months,
    audit,
    cents,
    conn,
    fail,
    from_cents,
    insert,
    is_postgres,
    iso_date,
    now,
    one,
    rows,
    text,
)

STRATEGIES = ("balanced", "priority", "snowball", "custom")
TASK_CATEGORIES = ("Corte de Gastos", "Aporte", "Reserva", "Renda", "Meta", "Ação")
ESSENTIAL_KEYWORDS = (
    "moradia", "aluguel", "condominio", "luz", "energia", "agua", "internet",
    "saude", "farmacia", "medico", "plano", "mercado", "supermercado",
    "alimentacao", "transporte", "combustivel", "educacao", "escola", "faculdade",
)
MONTHS_PT_SHORT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

_ai_hits = {}


def _ai_throttle(user_id, kind, limit, window=3600):
    """Limita chamadas à IA externa por usuário (protege o custo da chave de API)."""
    key = (user_id, kind)
    t = time.monotonic()
    recent = [x for x in _ai_hits.get(key, []) if t - x < window]
    if len(recent) >= limit:
        _ai_hits[key] = recent
        fail("Você atingiu o limite de uso da IA por hora. Tente novamente mais tarde.", 429)
    recent.append(t)
    _ai_hits[key] = recent


def _norm(value):
    s = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.strip().lower())


def _fmt_brl(val):
    num = float(val or 0.0)
    sign = "-" if num < 0 else ""
    formatted = f"{abs(num):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}R$ {formatted}"


def _monthly_rate(annual_pct):
    pct = max(0.0, min(float(annual_pct or 0.0), 60.0))
    if pct <= 0:
        return 0.0
    return (1.0 + pct / 100.0) ** (1.0 / 12.0) - 1.0


def _months_to_target(current, target, monthly_deposit, annual_yield):
    cur = max(0.0, float(current or 0.0))
    tgt = max(0.0, float(target or 0.0))
    dep = max(0.0, float(monthly_deposit or 0.0))
    if cur >= tgt:
        return 0
    r = _monthly_rate(annual_yield)
    if dep <= 0 and (cur <= 0 or r <= 0):
        return None
    bal = cur
    for m in range(1, 361):
        bal = bal * (1.0 + r) + dep
        if bal + 0.01 >= tgt:
            return m
    return None


def _required_monthly(current, target, months, annual_yield):
    cur = max(0.0, float(current or 0.0))
    tgt = max(0.0, float(target or 0.0))
    if cur >= tgt:
        return 0.0
    n = int(months or 0)
    if n <= 0:
        return round(tgt - cur, 2)
    r = _monthly_rate(annual_yield)
    if r <= 0:
        return round((tgt - cur) / n, 2)
    fv_cur = cur * ((1.0 + r) ** n)
    rem = max(0.0, tgt - fv_cur)
    if rem <= 0:
        return 0.0
    factor = (((1.0 + r) ** n) - 1.0) / r
    return round(rem / factor, 2) if factor > 0 else round(rem / n, 2)


def _months_until_date(iso_str):
    if not iso_str:
        return None
    try:
        target_dt = date.fromisoformat(iso_str)
    except ValueError:
        return None
    today = date.today()
    diff = (target_dt.year - today.year) * 12 + (target_dt.month - today.month)
    if target_dt.day > today.day:
        diff += 1
    return max(0, diff)


def _future_month_label(months_ahead):
    if months_ahead is None:
        return "Sem previsão"
    if months_ahead <= 0:
        return "Concluída"
    today = date.today()
    total = (today.year * 12 + (today.month - 1)) + int(months_ahead)
    y = total // 12
    m = total % 12
    return f"{MONTHS_PT_SHORT[m]}/{y}"


def ai_provider_info():
    if os.environ.get("GEMINI_API_KEY"):
        return {"mode": "gemini", "label": "Gemini IA Conectada", "external": True}
    if os.environ.get("OPENAI_API_KEY"):
        return {"mode": "openai", "label": "OpenAI Conectada", "external": True}
    return {"mode": "local", "label": "IA Financeira Local", "external": False}


def ensure_planner_schema():
    """Cria tabelas do módulo de Planejamento Financeiro sem alterar dados existentes."""
    db = conn()
    if is_postgres():
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS financial_plans (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                monthly_income_centavos BIGINT NOT NULL DEFAULT 0,
                monthly_savings_target_centavos BIGINT NOT NULL DEFAULT 0,
                expected_annual_yield DOUBLE PRECISION NOT NULL DEFAULT 10.0,
                strategy TEXT NOT NULL DEFAULT 'balanced',
                horizon_months INTEGER NOT NULL DEFAULT 24,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS goal_plans (
                goal_id BIGINT PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                target_date TEXT,
                priority INTEGER NOT NULL DEFAULT 2,
                monthly_allocation_centavos BIGINT NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS plan_tasks (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Ação',
                impact_centavos BIGINT NOT NULL DEFAULT 0,
                done INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                criado_em TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP::text)
            )
            """
        )
        db.execute("ALTER TABLE plan_tasks ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'manual'")
        db.execute("CREATE INDEX IF NOT EXISTS idx_goal_plans_user ON goal_plans(user_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_plan_tasks_user ON plan_tasks(user_id)")
    else:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS financial_plans (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                monthly_income_centavos INTEGER NOT NULL DEFAULT 0,
                monthly_savings_target_centavos INTEGER NOT NULL DEFAULT 0,
                expected_annual_yield REAL NOT NULL DEFAULT 10.0,
                strategy TEXT NOT NULL DEFAULT 'balanced',
                horizon_months INTEGER NOT NULL DEFAULT 24,
                updated_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS goal_plans (
                goal_id INTEGER PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                target_date TEXT,
                priority INTEGER NOT NULL DEFAULT 2,
                monthly_allocation_centavos INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS plan_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Ação',
                impact_centavos INTEGER NOT NULL DEFAULT 0,
                done INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        if "source" not in {r["name"] for r in db.execute("PRAGMA table_info(plan_tasks)").fetchall()}:
            db.execute("ALTER TABLE plan_tasks ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
        db.execute("CREATE INDEX IF NOT EXISTS idx_goal_plans_user ON goal_plans(user_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_plan_tasks_user ON plan_tasks(user_id)")
        db.commit()


def load_planner_settings(user_id):
    plan = one("SELECT * FROM financial_plans WHERE user_id=?", (user_id,))
    goal_plan_rows = rows(
        "SELECT goal_id, target_date, priority, monthly_allocation_centavos FROM goal_plans WHERE user_id=?",
        (user_id,),
    )
    task_rows = rows(
        "SELECT id, title, category, impact_centavos, done, source, criado_em FROM plan_tasks WHERE user_id=? ORDER BY done ASC, id DESC",
        (user_id,),
    )

    settings = {
        "monthlyIncome": from_cents(plan["monthly_income_centavos"]) if plan else 0.0,
        "monthlySavingsTarget": from_cents(plan["monthly_savings_target_centavos"]) if plan else 0.0,
        "expectedAnnualYield": round(float(plan["expected_annual_yield"]), 2) if plan else 10.0,
        "strategy": plan["strategy"] if plan and plan["strategy"] in STRATEGIES else "balanced",
        "horizonMonths": int(plan["horizon_months"]) if plan else 24,
        "updatedAt": plan["updated_at"] if plan else None,
    }

    goal_plans = {
        str(r["goal_id"]): {
            "goalId": r["goal_id"],
            "targetDate": r["target_date"] or "",
            "priority": int(r["priority"] or 2),
            "monthlyAllocation": from_cents(r["monthly_allocation_centavos"]),
        }
        for r in goal_plan_rows
    }

    tasks = [
        {
            "id": t["id"],
            "title": t["title"],
            "category": t["category"],
            "impact": from_cents(t["impact_centavos"]),
            "done": bool(t["done"]),
            "source": t["source"],
            "createdAt": t["criado_em"],
        }
        for t in task_rows
    ]

    return {
        "settings": settings,
        "goalPlans": goal_plans,
        "tasks": tasks,
        "aiProvider": ai_provider_info(),
    }


def save_planner_settings(user_id, d):
    income_c = cents(d.get("monthlyIncome", 0), allow_zero=True)
    savings_c = cents(d.get("monthlySavingsTarget", 0), allow_zero=True)
    try:
        annual_yield = float(str(d.get("expectedAnnualYield", 10.0)).replace(",", "."))
    except (ValueError, TypeError):
        fail("Rendimento anual inválido.")
    if not 0.0 <= annual_yield <= 60.0:
        fail("Rendimento anual deve ficar entre 0% e 60%.")
    strategy = str(d.get("strategy", "balanced")).strip().lower()
    if strategy not in STRATEGIES:
        fail("Estratégia de planejamento inválida.")
    try:
        horizon = int(d.get("horizonMonths", 24))
    except (ValueError, TypeError):
        fail("Horizonte em meses inválido.")
    if not 3 <= horizon <= 120:
        fail("O horizonte deve ficar entre 3 e 120 meses.")

    ts = now()
    existing = one("SELECT user_id FROM financial_plans WHERE user_id=?", (user_id,))
    if existing:
        conn().execute(
            """
            UPDATE financial_plans
               SET monthly_income_centavos=?,
                   monthly_savings_target_centavos=?,
                   expected_annual_yield=?,
                   strategy=?,
                   horizon_months=?,
                   updated_at=?
             WHERE user_id=?
            """,
            (income_c, savings_c, round(annual_yield, 2), strategy, horizon, ts, user_id),
        )
    else:
        conn().execute(
            """
            INSERT INTO financial_plans
                (user_id, monthly_income_centavos, monthly_savings_target_centavos,
                 expected_annual_yield, strategy, horizon_months, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, income_c, savings_c, round(annual_yield, 2), strategy, horizon, ts),
        )
    audit("financial_plans", "UPSERT", user_id, {"strategy": strategy, "savings": savings_c})
    return load_planner_settings(user_id)


def save_goal_plan(user_id, goal_id, d):
    goal = one("SELECT id FROM goals WHERE id=? AND user_id=?", (goal_id, user_id))
    if not goal:
        fail("Meta não encontrada.", 404)

    raw_date = d.get("targetDate", "")
    target_date = iso_date(raw_date) if raw_date else None

    try:
        priority = int(d.get("priority", 2))
    except (ValueError, TypeError):
        fail("Prioridade inválida.")
    if priority not in (1, 2, 3):
        fail("Prioridade deve ser 1 (Alta), 2 (Média) ou 3 (Baixa).")

    alloc_c = cents(d.get("monthlyAllocation", 0), allow_zero=True)

    existing = one("SELECT goal_id FROM goal_plans WHERE goal_id=? AND user_id=?", (goal_id, user_id))
    if existing:
        conn().execute(
            """
            UPDATE goal_plans
               SET target_date=?, priority=?, monthly_allocation_centavos=?
             WHERE goal_id=? AND user_id=?
            """,
            (target_date, priority, alloc_c, goal_id, user_id),
        )
    else:
        conn().execute(
            """
            INSERT INTO goal_plans (goal_id, user_id, target_date, priority, monthly_allocation_centavos)
            VALUES (?, ?, ?, ?, ?)
            """,
            (goal_id, user_id, target_date, priority, alloc_c),
        )
    audit("goal_plans", "UPSERT", goal_id, {"priority": priority, "targetDate": target_date})
    return load_planner_settings(user_id)


def create_plan_task(user_id, d):
    title = text(d, "title", 200)
    category = str(d.get("category", "Ação")).strip()[:40] or "Ação"
    if category not in TASK_CATEGORIES:
        category = "Ação"
    impact_c = cents(d.get("impact", 0), allow_zero=True)
    tid = insert(
        "plan_tasks",
        {
            "user_id": user_id,
            "title": title,
            "category": category,
            "impact_centavos": impact_c,
            "done": 0,
            "criado_em": now(),
        },
    )
    audit("plan_tasks", "INSERT", tid, {"title": title})
    return tid


def update_plan_task(user_id, tid, d):
    old = one("SELECT * FROM plan_tasks WHERE id=? AND user_id=?", (tid, user_id))
    if not old:
        fail("Ação do plano não encontrada.", 404)
    title = text(d, "title", 200) if "title" in d else old["title"]
    done = int(bool(d["done"])) if "done" in d else int(old["done"])
    conn().execute(
        "UPDATE plan_tasks SET title=?, done=? WHERE id=? AND user_id=?",
        (title, done, tid, user_id),
    )
    audit("plan_tasks", "UPDATE", tid, {"done": done})


def delete_plan_task(user_id, tid):
    old = one("SELECT * FROM plan_tasks WHERE id=? AND user_id=?", (tid, user_id))
    if not old:
        fail("Ação do plano não encontrada.", 404)
    conn().execute("DELETE FROM plan_tasks WHERE id=? AND user_id=?", (tid, user_id))
    audit("plan_tasks", "DELETE", tid)


def build_financial_analysis(user_id, workspace=None):
    """Analisa o histórico financeiro real do usuário e calcula projeções de metas."""
    if workspace is None:
        from storage import load_user_workspace
        workspace = load_user_workspace(user_id)

    planner_data = workspace.get("planner") or load_planner_settings(user_id)
    settings = planner_data["settings"]
    goal_plans = planner_data["goalPlans"]
    txs = workspace.get("transactions") or []
    budgets = workspace.get("budgets") or {}
    goals = workspace.get("goals") or []

    # 1. Agrupar transações por mês (YYYY-MM)
    monthly_map = {}
    cat_expenses = {}
    for t in txs:
        ym = str(t.get("date", ""))[:7]
        if len(ym) != 7:
            continue
        bucket = monthly_map.setdefault(ym, {"income": 0.0, "expense": 0.0})
        amt = float(t.get("amount") or 0.0)
        if t.get("type") == "Entrada":
            bucket["income"] += amt
        else:
            bucket["expense"] += amt
            cat = t.get("category") or "Outros"
            cat_expenses[cat] = cat_expenses.get(cat, 0.0) + amt

    sorted_months = sorted(monthly_map.keys())
    recent_months = sorted_months[-6:] if sorted_months else []
    num_months = max(1, len(recent_months))

    recent_income = sum(monthly_map[m]["income"] for m in recent_months)
    recent_expense = sum(monthly_map[m]["expense"] for m in recent_months)
    avg_income_hist = round(recent_income / num_months, 2) if recent_months else 0.0
    avg_expense_hist = round(recent_expense / num_months, 2) if recent_months else 0.0
    avg_surplus_hist = round(avg_income_hist - avg_expense_hist, 2)

    # Categorias médias mensais nos meses recentes
    recent_set = set(recent_months)
    recent_cat_totals = {}
    for t in txs:
        if t.get("type") != "Saída":
            continue
        ym = str(t.get("date", ""))[:7]
        if recent_set and ym not in recent_set:
            continue
        cat = t.get("category") or "Outros"
        recent_cat_totals[cat] = recent_cat_totals.get(cat, 0.0) + float(t.get("amount") or 0.0)

    categories_breakdown = []
    total_recent_exp = sum(recent_cat_totals.values())
    essential_monthly = 0.0
    lifestyle_monthly = 0.0
    budget_overruns = []
    potential_savings = 0.0

    for cat, tot in sorted(recent_cat_totals.items(), key=lambda x: x[1], reverse=True):
        monthly_avg = round(tot / num_months, 2)
        share = round((tot / total_recent_exp) * 100.0, 1) if total_recent_exp > 0 else 0.0
        b_limit = float(budgets.get(cat, 0.0) or 0.0)
        over = round(max(0.0, monthly_avg - b_limit), 2) if b_limit > 0 else 0.0
        is_essential = any(kw in _norm(cat) for kw in ESSENTIAL_KEYWORDS)
        if is_essential:
            essential_monthly += monthly_avg
        else:
            lifestyle_monthly += monthly_avg

        if over > 0:
            budget_overruns.append({
                "category": cat,
                "spent": monthly_avg,
                "limit": b_limit,
                "excess": over,
            })
            potential_savings += over
        elif not is_essential and monthly_avg >= 100:
            potential_savings += round(monthly_avg * 0.15, 2)
        elif share >= 35 and monthly_avg >= 200:
            potential_savings += round(monthly_avg * 0.10, 2)

        categories_breakdown.append({
            "category": cat,
            "monthlyAvg": monthly_avg,
            "share": share,
            "budgetLimit": b_limit,
            "overrun": over,
            "isEssential": is_essential,
        })

    potential_savings = round(potential_savings, 2)

    # Renda e capacidade de aporte efetivos
    effective_income = settings["monthlyIncome"] if settings["monthlyIncome"] > 0 else avg_income_hist
    planned_savings = (
        settings["monthlySavingsTarget"]
        if settings["monthlySavingsTarget"] > 0
        else max(0.0, avg_surplus_hist)
    )
    annual_yield = settings["expectedAnnualYield"]
    strategy = settings["strategy"]

    savings_rate = round((planned_savings / effective_income) * 100.0, 1) if effective_income > 0 else 0.0
    essential_pct = round((essential_monthly / effective_income) * 100.0, 1) if effective_income > 0 else 0.0
    lifestyle_pct = round((lifestyle_monthly / effective_income) * 100.0, 1) if effective_income > 0 else 0.0

    # 2. Alocação por meta e projeção
    enriched_goals = []
    for g in goals:
        gp = goal_plans.get(str(g["id"]), {})
        target = float(g["target"] or 0.0)
        current = float(g["current"] or 0.0)
        remaining = round(max(0.0, target - current), 2)
        enriched_goals.append({
            "id": g["id"],
            "title": g["title"],
            "target": target,
            "current": current,
            "remaining": remaining,
            "pct": min(100, round((current / target) * 100)) if target > 0 else 0,
            "priority": int(gp.get("priority", 2)),
            "targetDate": gp.get("targetDate", ""),
            "customAllocation": float(gp.get("monthlyAllocation", 0.0)),
        })

    active_goals = [g for g in enriched_goals if g["remaining"] > 0]
    allocations = {g["id"]: 0.0 for g in enriched_goals}

    if active_goals and planned_savings > 0:
        if strategy == "custom":
            for g in active_goals:
                allocations[g["id"]] = round(g["customAllocation"], 2)
            # Se nenhuma alocação personalizada foi preenchida ainda, distribui igualmente
            if sum(allocations.values()) <= 0:
                share_val = round(planned_savings / len(active_goals), 2)
                for g in active_goals:
                    allocations[g["id"]] = share_val
        elif strategy == "priority":
            weights = {1: 5.0, 2: 2.5, 3: 1.0}
            total_w = sum(weights.get(g["priority"], 2.0) for g in active_goals)
            for g in active_goals:
                allocations[g["id"]] = round(planned_savings * (weights.get(g["priority"], 2.0) / total_w), 2)
        elif strategy == "snowball":
            # 70% na menor meta restante, 30% distribuído nas demais
            ordered = sorted(active_goals, key=lambda x: x["remaining"])
            if len(ordered) == 1:
                allocations[ordered[0]["id"]] = round(planned_savings, 2)
            else:
                lead = round(planned_savings * 0.70, 2)
                rest_each = round((planned_savings - lead) / (len(ordered) - 1), 2)
                allocations[ordered[0]["id"]] = lead
                for g in ordered[1:]:
                    allocations[g["id"]] = rest_each
        else:  # balanced
            total_rem = sum(g["remaining"] for g in active_goals)
            for g in active_goals:
                ratio = g["remaining"] / total_rem if total_rem > 0 else 1.0 / len(active_goals)
                allocations[g["id"]] = round(planned_savings * ratio, 2)

    for g in enriched_goals:
        alloc = allocations.get(g["id"], 0.0)
        g["monthlyAllocation"] = alloc
        est_months = _months_to_target(g["current"], g["target"], alloc, annual_yield)
        g["estimatedMonths"] = est_months
        g["estimatedDateLabel"] = _future_month_label(est_months)
        deadline_months = _months_until_date(g["targetDate"])
        g["deadlineMonths"] = deadline_months
        g["requiredMonthly"] = (
            _required_monthly(g["current"], g["target"], deadline_months, annual_yield)
            if deadline_months is not None
            else None
        )
        if g["remaining"] <= 0:
            g["status"] = "concluida"
            g["statusLabel"] = "Concluída"
        elif alloc <= 0:
            g["status"] = "sem_aporte"
            g["statusLabel"] = "Sem aporte"
        elif deadline_months is not None:
            if est_months is not None and est_months <= deadline_months:
                g["status"] = "no_prazo"
                g["statusLabel"] = "No prazo"
            elif est_months is not None and est_months <= deadline_months + 3:
                g["status"] = "atencao"
                g["statusLabel"] = "Ajustar aporte"
            else:
                g["status"] = "atrasada"
                g["statusLabel"] = "Fora do prazo"
        else:
            g["status"] = "em_curso"
            g["statusLabel"] = "Em andamento"

    # 3. Simulação agregada mês a mês (com efeito bola de neve / rollover)
    total_target = round(sum(g["target"] for g in enriched_goals), 2)
    total_current = round(sum(g["current"] for g in enriched_goals), 2)
    total_remaining = round(sum(g["remaining"] for g in enriched_goals), 2)
    overall_pct = min(100, round((total_current / total_target) * 100)) if total_target > 0 else 0

    base_total_months = _months_to_target(total_current, total_target, planned_savings, annual_yield) if total_target > 0 else 0
    boosted_savings = round(planned_savings + max(potential_savings, round(effective_income * 0.05, 2) if effective_income > 0 else 150.0), 2)
    boosted_total_months = _months_to_target(total_current, total_target, boosted_savings, annual_yield) if total_target > 0 else 0

    horizon = settings["horizonMonths"]
    if base_total_months and base_total_months <= 60:
        chart_months = max(12, min(60, max(horizon, base_total_months)))
    else:
        chart_months = max(12, min(48, horizon))

    r_m = _monthly_rate(annual_yield)
    labels = []
    cur_series = []
    opt_series = []
    target_series = []
    b_cur = total_current
    b_opt = total_current
    for m in range(0, chart_months + 1):
        labels.append("Hoje" if m == 0 else _future_month_label(m))
        cur_series.append(round(b_cur, 2))
        opt_series.append(round(b_opt, 2))
        target_series.append(round(total_target, 2))
        b_cur = b_cur * (1.0 + r_m) + planned_savings
        b_opt = b_opt * (1.0 + r_m) + boosted_savings

    # 4. Score de Saúde Financeira (0 a 100)
    score = 0
    # Taxa de poupança (até 35 pts)
    if savings_rate >= 25:
        score += 35
    elif savings_rate >= 20:
        score += 31
    elif savings_rate >= 10:
        score += 22
    elif savings_rate > 0:
        score += 12
    # Fluxo positivo (até 20 pts)
    if avg_surplus_hist > 0:
        score += 20
    elif avg_surplus_hist == 0 and planned_savings > 0:
        score += 10
    # Aderência a orçamentos (até 20 pts)
    if budgets:
        if not budget_overruns:
            score += 20
        elif len(budget_overruns) == 1:
            score += 10
        else:
            score += 4
    else:
        score += 10
    # Progresso em metas / reserva (até 25 pts)
    if enriched_goals:
        score += min(25, round(10 + (overall_pct * 0.15)))
    else:
        score += 5

    score = max(0, min(100, int(score)))
    has_data = effective_income > 0 or avg_expense_hist > 0
    if not has_data:
        score = None
        health_label, health_tone = "Sem dados", "indigo"
    elif score >= 80:
        health_label, health_tone = "Excelente", "green"
    elif score >= 60:
        health_label, health_tone = "Saudável", "indigo"
    elif score >= 40:
        health_label, health_tone = "Atenção", "amber"
    else:
        health_label, health_tone = "Crítico", "rose"

    emergency_recommended = round(avg_expense_hist * 6.0, 2) if avg_expense_hist > 0 else 0.0

    # Diagnóstico executivo automático
    diagnosis = _build_local_diagnosis(
        effective_income=effective_income,
        avg_expense=avg_expense_hist,
        avg_surplus=avg_surplus_hist,
        planned_savings=planned_savings,
        savings_rate=savings_rate,
        total_remaining=total_remaining,
        base_total_months=base_total_months,
        boosted_savings=boosted_savings,
        boosted_total_months=boosted_total_months,
        potential_savings=potential_savings,
        budget_overruns=budget_overruns,
        categories_breakdown=categories_breakdown,
        goals=enriched_goals,
        score=score,
        health_label=health_label,
    )

    return {
        "metrics": {
            "healthScore": score,
            "hasData": has_data,
            "annualYield": annual_yield,
            "healthLabel": health_label,
            "healthTone": health_tone,
            "avgIncome": avg_income_hist,
            "effectiveIncome": effective_income,
            "avgExpense": avg_expense_hist,
            "avgSurplus": avg_surplus_hist,
            "plannedSavings": planned_savings,
            "savingsRate": savings_rate,
            "potentialSavings": potential_savings,
            "boostedSavings": boosted_savings,
            "totalTarget": total_target,
            "totalCurrent": total_current,
            "totalRemaining": total_remaining,
            "overallPct": overall_pct,
            "baseTotalMonths": base_total_months,
            "baseCompletionLabel": _future_month_label(base_total_months),
            "boostedTotalMonths": boosted_total_months,
            "boostedCompletionLabel": _future_month_label(boosted_total_months),
            "monthsSaved": (base_total_months - boosted_total_months)
            if (base_total_months is not None and boosted_total_months is not None and base_total_months > boosted_total_months)
            else 0,
            "emergencyRecommended": emergency_recommended,
            "rule503020": {
                "essentialPct": essential_pct,
                "lifestylePct": lifestyle_pct,
                "savingsPct": savings_rate,
            },
            "monthsAnalyzed": len(recent_months),
        },
        "goals": enriched_goals,
        "categoriesBreakdown": categories_breakdown[:8],
        "budgetOverruns": budget_overruns,
        "projection": {
            "labels": labels,
            "currentPlan": cur_series,
            "optimizedPlan": opt_series,
            "targetLine": target_series,
        },
        "diagnosis": diagnosis,
        "aiProvider": ai_provider_info(),
    }


def _build_local_diagnosis(**k):
    parts = []
    if k["effective_income"] <= 0 and k["avg_expense"] <= 0:
        return (
            "Ainda há poucas movimentações registradas para traçar uma média mensal. "
            "Informe sua renda e aporte mensal acima ou cadastre lançamentos para que a IA calcule seu plano com precisão."
        )

    parts.append(
        f"Sua saúde financeira está em {k['score']}/100 ({k['health_label']}), com renda de referência de "
        f"{_fmt_brl(k['effective_income'])}/mês, gastos médios de {_fmt_brl(k['avg_expense'])}/mês e "
        f"capacidade de aporte planejada de {_fmt_brl(k['planned_savings'])}/mês ({k['savings_rate']}% da renda)."
    )

    if k["budget_overruns"]:
        top_over = k["budget_overruns"][0]
        parts.append(
            f"Ponto de atenção imediato: a categoria {top_over['category']} ultrapassou o teto em "
            f"{_fmt_brl(top_over['excess'])}/mês."
        )
    elif k["categories_breakdown"]:
        top_cat = k["categories_breakdown"][0]
        parts.append(
            f"Seu maior peso no orçamento atual é {top_cat['category']} "
            f"({_fmt_brl(top_cat['monthlyAvg'])}/mês, {top_cat['share']}% das saídas)."
        )

    if k["total_remaining"] > 0:
        if k["base_total_months"] is not None:
            saved_txt = ""
            if k["boosted_total_months"] is not None and k["base_total_months"] > k["boosted_total_months"]:
                diff = k["base_total_months"] - k["boosted_total_months"]
                saved_txt = (
                    f" Se otimizar gastos para aportar {_fmt_brl(k['boosted_savings'])}/mês, "
                    f"você antecipa seus objetivos em {diff} {'mês' if diff == 1 else 'meses'}."
                )
            parts.append(
                f"Faltam {_fmt_brl(k['total_remaining'])} para concluir todas as metas — "
                f"no ritmo atual você chega lá em {k['base_total_months']} meses "
                f"({_future_month_label(k['base_total_months'])}).{saved_txt}"
            )
        else:
            parts.append(
                f"Faltam {_fmt_brl(k['total_remaining'])} para suas metas, mas ainda não há aporte mensal definido. "
                "Defina um valor de aporte ou corte despesas não essenciais para iniciar a trajetória."
            )
    elif k["goals"]:
        parts.append("Parabéns! Todas as suas metas cadastradas já foram atingidas — hora de criar novos objetivos.")
    else:
        parts.append("Cadastre ao menos uma meta na aba Caixinhas / Metas (ou aqui mesmo) para traçarmos prazos exatos.")

    return " ".join(parts)


def _generate_local_action_items(analysis):
    """Cria de 4 a 6 ações concretas e mensuráveis baseadas nos dados reais do usuário."""
    m = analysis["metrics"]
    goals = analysis["goals"]
    cats = analysis["categoriesBreakdown"]
    overruns = analysis["budgetOverruns"]
    items = []

    # 1. Estouro de orçamento
    for ov in overruns[:2]:
        items.append({
            "title": f"Reduzir gastos em {ov['category']} para voltar ao teto de {_fmt_brl(ov['limit'])}/mês",
            "category": "Corte de Gastos",
            "impact": ov["excess"],
        })

    # 2. Maior categoria de despesa não-essencial
    for c in cats:
        if not c["isEssential"] and c["monthlyAvg"] >= 100 and not any(ov["category"] == c["category"] for ov in overruns):
            cut = round(c["monthlyAvg"] * 0.15, 2)
            items.append({
                "title": f"Aplicar corte de 15% em {c['category']} (de {_fmt_brl(c['monthlyAvg'])} para {_fmt_brl(c['monthlyAvg'] - cut)}/mês)",
                "category": "Corte de Gastos",
                "impact": cut,
            })
            break

    # 3. Reserva de emergência
    has_emergency = any("emergencia" in _norm(g["title"]) or "reserva" in _norm(g["title"]) for g in goals)
    if not has_emergency and m["emergencyRecommended"] > 0:
        monthly_em = round(max(100.0, m["plannedSavings"] * 0.4), 2)
        items.append({
            "title": f"Criar caixinha de Reserva de Emergência (meta sugerida: {_fmt_brl(m['emergencyRecommended'])}, 6 meses de gastos)",
            "category": "Reserva",
            "impact": monthly_em,
        })
    elif has_emergency:
        em_goal = next((g for g in goals if "emergencia" in _norm(g["title"]) or "reserva" in _norm(g["title"])), None)
        if em_goal and em_goal["remaining"] > 0:
            items.append({
                "title": f"Automatizar aporte mensal de {_fmt_brl(max(em_goal['monthlyAllocation'], 200))} na {em_goal['title']} no dia do pagamento",
                "category": "Reserva",
                "impact": max(em_goal["monthlyAllocation"], 200.0),
            })

    # 4. Meta fora do prazo ou principal meta ativa
    delayed = [g for g in goals if g["status"] in ("atrasada", "atencao") and g["requiredMonthly"]]
    if delayed:
        g = delayed[0]
        extra = round(max(0.0, g["requiredMonthly"] - g["monthlyAllocation"]), 2)
        items.append({
            "title": f"Reforçar meta '{g['title']}' em +{_fmt_brl(extra)}/mês para cumprir o prazo {g['targetDate']}",
            "category": "Meta",
            "impact": extra,
        })
    else:
        active = [g for g in goals if g["remaining"] > 0]
        if active:
            g = sorted(active, key=lambda x: (x["priority"], x["remaining"]))[0]
            items.append({
                "title": f"Manter aporte recorrente de {_fmt_brl(max(g['monthlyAllocation'], 150))} na meta prioritária '{g['title']}'",
                "category": "Aporte",
                "impact": max(g["monthlyAllocation"], 150.0),
            })

    # 5. Taxa de poupança abaixo de 20%
    if m["effectiveIncome"] > 0 and m["savingsRate"] < 20:
        gap = round(max(50.0, (m["effectiveIncome"] * 0.20) - m["plannedSavings"]), 2)
        items.append({
            "title": f"Elevar taxa de poupança de {m['savingsRate']}% para 20% da renda (+{_fmt_brl(gap)}/mês em cortes ou renda extra)",
            "category": "Renda",
            "impact": gap,
        })

    # 6. Revisão de assinaturas / juros compostos
    if len(items) < 4:
        items.append({
            "title": "Revisar assinaturas e serviços recorrentes e direcionar o valor economizado para renda fixa (CDI)",
            "category": "Aporte",
            "impact": round(max(80.0, m["potentialSavings"] * 0.3), 2),
        })

    return items[:6]


def _call_external_llm(system_prompt, user_prompt, max_tokens=650):
    """Chama Gemini ou OpenAI via urllib (stdlib) caso chave de API esteja configurada."""
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if gemini_key:
        model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": max_tokens},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=14) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                parts = data["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts).strip()
        except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError):
            return None

    openai_key = os.environ.get("OPENAI_API_KEY")
    if openai_key:
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions")
        body = {
            "model": model,
            "temperature": 0.4,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {openai_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=14) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError):
            return None

    return None


def _compact_context_for_llm(analysis):
    m = analysis["metrics"]
    goals_txt = [
        f"- {g['title']}: atual {_fmt_brl(g['current'])} / meta {_fmt_brl(g['target'])} "
        f"(falta {_fmt_brl(g['remaining'])}, prioridade {g['priority']}, aporte {_fmt_brl(g['monthlyAllocation'])}/mês, "
        f"previsão {g['estimatedDateLabel']}, prazo {g['targetDate'] or 'sem prazo'})"
        for g in analysis["goals"]
    ]
    cats_txt = [
        f"- {c['category']}: {_fmt_brl(c['monthlyAvg'])}/mês ({c['share']}%)"
        + (f" [teto {_fmt_brl(c['budgetLimit'])}, excesso {_fmt_brl(c['overrun'])}]" if c["overrun"] > 0 else "")
        for c in analysis["categoriesBreakdown"]
    ]
    return (
        f"RESUMO FINANCEIRO DO USUÁRIO:\n"
        f"Score de Saúde: {m['healthScore']}/100 ({m['healthLabel']})\n"
        f"Renda mensal ref.: {_fmt_brl(m['effectiveIncome'])}\n"
        f"Gastos médios/mês: {_fmt_brl(m['avgExpense'])}\n"
        f"Sobra média/mês: {_fmt_brl(m['avgSurplus'])}\n"
        f"Aporte mensal planejado: {_fmt_brl(m['plannedSavings'])} ({m['savingsRate']}% da renda)\n"
        f"Economia potencial identificada: {_fmt_brl(m['potentialSavings'])}/mês\n"
        f"Regra 50/30/20 atual: Essenciais {m['rule503020']['essentialPct']}%, Estilo de vida {m['rule503020']['lifestylePct']}%, Poupança {m['rule503020']['savingsPct']}%\n"
        f"Total restante nas metas: {_fmt_brl(m['totalRemaining'])} | Previsão atual: {m['baseCompletionLabel']}\n"
        f"Reserva de emergência recomendada (6 meses): {_fmt_brl(m['emergencyRecommended'])}\n"
        f"METAS:\n" + ("\n".join(goals_txt) if goals_txt else "- Nenhuma meta cadastrada") + "\n"
        f"PRINCIPAIS CATEGORIAS DE DESPESA:\n" + ("\n".join(cats_txt) if cats_txt else "- Sem despesas registradas")
    )


def generate_ai_plan(user_id, replace_pending=True):
    """Gera plano de ação personalizado (com LLM se configurada, ou IA local)."""
    analysis = build_financial_analysis(user_id)
    local_items = _generate_local_action_items(analysis)
    summary = analysis["diagnosis"]
    used_external = False

    provider = ai_provider_info()
    if provider["external"]:
        _ai_throttle(user_id, "generate", 10)
        sys_prompt = (
            "Você é um planejador financeiro pessoal brasileiro (CFP) integrado ao FinanceOS Pro. "
            "Responda APENAS em JSON válido com as chaves: "
            '{"summary": "parágrafo objetivo em português (máx 450 caracteres)", '
            '"tasks": [{"title": "ação concreta (máx 150 chars)", "category": "Corte de Gastos|Aporte|Reserva|Renda|Meta", "impact": 250.0}]}. '
            "Crie de 4 a 6 tarefas realistas usando os números reais do usuário."
        )
        raw = _call_external_llm(sys_prompt, _compact_context_for_llm(analysis), max_tokens=700)
        if raw:
            try:
                match = re.search(r"\{.*\}", raw, re.DOTALL)
                parsed = json.loads(match.group(0) if match else raw)
                if isinstance(parsed.get("summary"), str) and parsed["summary"].strip():
                    summary = parsed["summary"].strip()[:600]
                if isinstance(parsed.get("tasks"), list) and parsed["tasks"]:
                    clean_tasks = []
                    for item in parsed["tasks"][:6]:
                        if not isinstance(item, dict) or not item.get("title"):
                            continue
                        cat = str(item.get("category", "Ação")).strip()
                        if cat not in TASK_CATEGORIES:
                            cat = "Ação"
                        try:
                            imp = max(0.0, float(item.get("impact", 0) or 0))
                        except (ValueError, TypeError):
                            imp = 0.0
                        clean_tasks.append({
                            "title": str(item["title"]).strip()[:190],
                            "category": cat,
                            "impact": round(imp, 2),
                        })
                    if clean_tasks:
                        local_items = clean_tasks
                        used_external = True
            except (ValueError, TypeError, AttributeError):
                pass

    if replace_pending:
        # Só substitui sugestões anteriores da IA ainda não concluídas; ações manuais são preservadas.
        conn().execute("DELETE FROM plan_tasks WHERE user_id=? AND done=0 AND source='ai'", (user_id,))

    ts = now()
    for item in local_items:
        insert(
            "plan_tasks",
            {
                "user_id": user_id,
                "title": item["title"][:200],
                "category": item["category"],
                "impact_centavos": int(round(max(0.0, float(item["impact"])) * 100)),
                "done": 0,
                "source": "ai",
                "criado_em": ts,
            },
        )
    audit("plan_tasks", "AI_GENERATE", user_id, {"count": len(local_items), "external": used_external})
    return {
        "summary": summary,
        "generatedCount": len(local_items),
        "usedExternalAI": used_external,
        "provider": provider,
    }


def _extract_number_br(message):
    """Extrai o primeiro valor monetário/numérico relevante de uma mensagem em português."""
    # Procura padrões como R$ 500, 1.500,00, 300,50, +400
    m = re.search(r"(?:r\$\s*|\+\s*)?(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)", message, re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1)
    if "." in raw and "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    elif raw.count(".") == 1 and len(raw.split(".")[1]) == 3:
        raw = raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _local_chat_reply(message, analysis):
    """Motor de IA Financeira Local com compreensão de intenções e simulações em tempo real."""
    q = _norm(message)
    m = analysis["metrics"]
    goals = analysis["goals"]
    cats = analysis["categoriesBreakdown"]
    overruns = analysis["budgetOverruns"]

    # 1. Detectar menção a alguma meta específica do usuário
    matched_goal = None
    for g in goals:
        gn = _norm(g["title"])
        tokens = [w for w in gn.split() if len(w) >= 4]
        if gn in q or any(tok in q for tok in tokens):
            matched_goal = g
            break

    # 2. Simulação "e se eu guardar / aportar X a mais"
    if any(k in q for k in ("simule", "simular", "e se", "a mais", "extra", "aumentar aporte", "guardar mais")):
        extra = _extract_number_br(message)
        if extra is None or extra <= 0:
            extra = max(200.0, m["potentialSavings"])
        new_savings = round(m["plannedSavings"] + extra, 2)
        annual_yield = m["annualYield"]
        cur_m = m["baseTotalMonths"]
        new_m = _months_to_target(m["totalCurrent"], m["totalTarget"], new_savings, annual_yield) if m["totalTarget"] > 0 else 0

        if m["totalRemaining"] <= 0:
            return (
                f"Com +{_fmt_brl(extra)}/mês (total de {_fmt_brl(new_savings)}/mês), em 12 meses rendendo 10% a.a. "
                f"você acumularia cerca de {_fmt_brl(_future_value(0, new_savings, 12, m["annualYield"]))}, e em 24 meses "
                f"{_fmt_brl(_future_value(0, new_savings, 24, m["annualYield"]))} para novos objetivos!"
            )

        diff_txt = ""
        if cur_m is not None and new_m is not None and cur_m > new_m:
            diff_txt = f" — isso antecipa a conclusão em **{cur_m - new_m} {'mês' if cur_m - new_m == 1 else 'meses'}**!"
        return (
            f"Simulando **+{_fmt_brl(extra)}/mês** (elevando seu aporte para **{_fmt_brl(new_savings)}/mês**):\n\n"
            f"• Ritmo atual: **{cur_m if cur_m is not None else 'indefinido'} meses** ({m['baseCompletionLabel']})\n"
            f"• Novo ritmo simulado: **{new_m if new_m is not None else 'indefinido'} meses** ({_future_month_label(new_m)}){diff_txt}\n\n"
            f"Dica: se quiser aplicar esse aporte, ajuste o campo *Aporte Mensal Planejado* e clique em **Salvar Plano**."
        )

    # 3. Reserva de emergência (prioridade quando o usuário pergunta sobre reserva/emergência)
    if any(k in q for k in ("emergencia", "reserva", "imprevisto", "seguranca")):
        rec6 = m["emergencyRecommended"]
        rec3 = round(rec6 / 2.0, 2)
        em_goal = next((g for g in goals if "emergencia" in _norm(g["title"]) or "reserva" in _norm(g["title"])), None)
        if em_goal:
            return (
                f"Com base no seu custo de vida médio ({_fmt_brl(m['avgExpense'])}/mês), o ideal para **Reserva de Emergência** é:\n"
                f"• Mínimo (3 meses): **{_fmt_brl(rec3)}**\n"
                f"• Ideal (6 meses): **{_fmt_brl(rec6)}**\n\n"
                f"Sua caixinha **{em_goal['title']}** está em **{_fmt_brl(em_goal['current'])}** ({em_goal['pct']}% da meta de {_fmt_brl(em_goal['target'])}). "
                f"Com aporte de {_fmt_brl(em_goal['monthlyAllocation'])}/mês, previsão de conclusão em **{em_goal['estimatedDateLabel']}**. "
                "Mantenha esse valor em liquidez diária (CDB 100% CDI ou Tesouro Selic)."
            )
        return (
            f"Pelo seu gasto médio de {_fmt_brl(m['avgExpense'])}/mês, sua **Reserva de Emergência** ideal (6 meses) é **{_fmt_brl(rec6)}** "
            f"(ou **{_fmt_brl(rec3)}** como primeiro marco de 3 meses).\n"
            "Recomendo criar uma caixinha dedicada com prioridade **Alta** antes de metas de longo prazo."
        )

    # 4. Pergunta específica sobre uma meta encontrada
    if matched_goal:
        g = matched_goal
        if g["remaining"] <= 0:
            return f"A meta **{g['title']}** já está 100% concluída ({_fmt_brl(g['current'])} acumulados)! Você já pode redirecionar esse aporte para outro objetivo."
        p6 = _required_monthly(g["current"], g["target"], 6, m["annualYield"])
        p12 = _required_monthly(g["current"], g["target"], 12, m["annualYield"])
        p24 = _required_monthly(g["current"], g["target"], 24, m["annualYield"])
        return (
            f"Análise da meta **{g['title']}** (falta **{_fmt_brl(g['remaining'])}** de {_fmt_brl(g['target'])}):\n\n"
            f"• No plano atual ({_fmt_brl(g['monthlyAllocation'])}/mês): previsão em **{g['estimatedDateLabel']}**"
            + (f" ({g['estimatedMonths']} meses)." if g["estimatedMonths"] is not None else ".") + "\n"
            f"• Para concluir em **6 meses**: aporte de **{_fmt_brl(p6)}/mês**\n"
            f"• Para concluir em **12 meses**: aporte de **{_fmt_brl(p12)}/mês**\n"
            f"• Para concluir em **24 meses**: aporte de **{_fmt_brl(p24)}/mês**\n\n"
            f"*(Simulação considerando rendimento de {m['annualYield']:g}% a.a., conforme sua estratégia. Valores educativos, não são recomendação de investimento.)*"
        )

    # 5. Onde economizar / gastos / cortar
    if any(k in q for k in ("economizar", "cortar", "gastando", "gasto", "despesa", "orcamento", "estour")):
        if not cats:
            return "Ainda não há despesas lançadas suficientes para identificar onde cortar. Registre suas saídas na aba Movimentações para eu mapear suas maiores oportunidades de economia."
        lines = [f"Analisei seus gastos médios ({_fmt_brl(m['avgExpense'])}/mês) e encontrei os principais pontos:"]
        for idx, c in enumerate(cats[:4], 1):
            extra_tag = f" ⚠️ *acima do teto em {_fmt_brl(c['overrun'])}*" if c["overrun"] > 0 else ""
            lines.append(f"{idx}. **{c['category']}**: {_fmt_brl(c['monthlyAvg'])}/mês ({c['share']}% das saídas){extra_tag}")
        if m["potentialSavings"] > 0:
            lines.append(
                f"\n💡 **Economia potencial estimada:** **{_fmt_brl(m['potentialSavings'])}/mês** "
                f"(equivalente a **{_fmt_brl(m['potentialSavings'] * 12)}/ano** extras para suas metas!)."
            )
        if overruns:
            lines.append(f"Comece trazendo **{overruns[0]['category']}** de volta para o limite de {_fmt_brl(overruns[0]['limit'])}.")
        return "\n".join(lines)

    # 6. Regra 50/30/20 ou saúde financeira
    if any(k in q for k in ("50/30/20", "50 30 20", "saude", "diagnostico", "nota", "score", "como estou")):
        r = m["rule503020"]
        ideal_50 = round(m["effectiveIncome"] * 0.50, 2)
        ideal_30 = round(m["effectiveIncome"] * 0.30, 2)
        ideal_20 = round(m["effectiveIncome"] * 0.20, 2)
        return (
            f"Seu **Score de Saúde Financeira** está em **{m['healthScore']}/100 ({m['healthLabel']})**.\n\n"
            f"Comparativo com a **Regra 50/30/20** (base {_fmt_brl(m['effectiveIncome'])}/mês):\n"
            f"• **Essenciais (ideal até 50% / {_fmt_brl(ideal_50)}):** você está em **{r['essentialPct']}%**\n"
            f"• **Estilo de vida / Lazer (ideal até 30% / {_fmt_brl(ideal_30)}):** você está em **{r['lifestylePct']}%**\n"
            f"• **Metas & Investimentos (ideal 20%+ / {_fmt_brl(ideal_20)}):** você está em **{r['savingsPct']}%**\n\n"
            + (
                "Excelente! Você já está poupando dentro ou acima da faixa ideal de 20%."
                if r["savingsPct"] >= 20
                else f"Para alcançar os 20% ideais, busque reforçar seus aportes em mais **{_fmt_brl(max(0, ideal_20 - m['plannedSavings']))}/mês**."
            )
        )

    # 7. Atingir metas mais rápido / quanto guardar / plano passo a passo
    if any(k in q for k in ("rapido", "acelerar", "meta", "objetivo", "quanto guardar", "quanto preciso", "plano", "passo", "primeiro")):
        if not goals:
            return "Você ainda não tem metas cadastradas. Clique em **+ Nova Meta** para definir seu primeiro objetivo e eu traço o cronograma completo."
        lines = [
            f"Para atingir suas metas (**{_fmt_brl(m['totalRemaining'])}** restantes) mais rápido:"
        ]
        if m["monthsSaved"] > 0:
            lines.append(
                f"1. **Aumente o aporte para {_fmt_brl(m['boostedSavings'])}/mês** usando os {_fmt_brl(m['potentialSavings'])}/mês de economia potencial — "
                f"isso reduz o prazo total em **{m['monthsSaved']} {'mês' if m['monthsSaved'] == 1 else 'meses'}** (de {m['baseCompletionLabel']} para {m['boostedCompletionLabel']})."
            )
        else:
            lines.append(
                f"1. **Mantenha disciplina no aporte de {_fmt_brl(m['plannedSavings'])}/mês** logo que a receita cair na conta."
            )
        active = sorted([g for g in goals if g["remaining"] > 0], key=lambda x: (x["priority"], x["remaining"]))
        if active:
            lines.append(
                f"2. **Priorize '{active[0]['title']}'** (falta {_fmt_brl(active[0]['remaining'])}): usar a estratégia *Bola de Neve* ou *Por Prioridade* gera vitórias rápidas e libera aporte para as próximas."
            )
        lines.append(
            "3. **Faça o dinheiro trabalhar por você**: aplicar em renda fixa segura (~10% a.a.) reduz meses de esforço graças aos juros compostos."
        )
        lines.append("\nClique em **Gerar Plano com IA** para transformar essas recomendações em tarefas no seu checklist!")
        return "\n".join(lines)

    # 8. Investimentos / onde investir / rendimento
    if any(k in q for k in ("investir", "investimento", "cdi", "tesouro", "selic", "rendimento", "juros")):
        fv12 = _future_value(m["totalCurrent"], m["plannedSavings"], 12, m["annualYield"])
        fv24 = _future_value(m["totalCurrent"], m["plannedSavings"], 24, m["annualYield"])
        return (
            f"Para objetivos de curto e médio prazo (até 2 anos), priorize segurança e liquidez:\n"
            f"• **Reserva / curto prazo (< 1 ano):** CDB com liquidez diária (100%+ CDI) ou Tesouro Selic.\n"
            f"• **Médio prazo (1 a 3 anos):** CDB prefixado/IPCA+ ou LCI/LCA isenta de IR com vencimento próximo à data da meta.\n\n"
            f"Com seu patrimônio atual em metas ({_fmt_brl(m['totalCurrent'])}) + aporte de {_fmt_brl(m['plannedSavings'])}/mês a **10,5% a.a.**:\n"
            f"• Em **12 meses**: ~**{_fmt_brl(fv12)}**\n"
            f"• Em **24 meses**: ~**{_fmt_brl(fv24)}**"
        )

    # Resposta padrão inteligente com resumo personalizado
    return (
        f"Aqui está um retrato rápido do seu planejamento agora:\n"
        f"• **Saúde Financeira:** {m['healthScore']}/100 ({m['healthLabel']})\n"
        f"• **Aporte planejado:** {_fmt_brl(m['plannedSavings'])}/mês ({m['savingsRate']}% da renda)\n"
        f"• **Metas restantes:** {_fmt_brl(m['totalRemaining'])} — previsão em **{m['baseCompletionLabel']}**\n\n"
        "Você pode me perguntar coisas como:\n"
        "• *\"Onde posso economizar?\"*\n"
        "• *\"Simule guardar R$ 400 a mais por mês\"*\n"
        "• *\"Avalie minha regra 50/30/20\"*\n"
        "• *\"Como atingir minha meta mais rápido?\"*"
    )


def _future_value(current, monthly_deposit, months, annual_yield):
    r = _monthly_rate(annual_yield)
    bal = float(current or 0.0)
    dep = float(monthly_deposit or 0.0)
    for _ in range(int(months)):
        bal = bal * (1.0 + r) + dep
    return round(bal, 2)


def answer_planner_chat(user_id, message):
    msg = str(message or "").strip()
    if not msg:
        fail("Digite uma pergunta para o consultor IA.")
    if len(msg) > 800:
        fail("Pergunta muito longa (máximo 800 caracteres).")

    analysis = build_financial_analysis(user_id)
    provider = ai_provider_info()
    used_external = False
    reply = None

    if provider["external"]:
        _ai_throttle(user_id, "chat", 40)
        sys_prompt = (
            "Você é o Consultor Financeiro IA integrado ao sistema FinanceOS Pro. "
            "Responda em português do Brasil de forma clara, prática, empática e direta (máximo 180 palavras), "
            "usando os números reais fornecidos no contexto. Use listas curtas com • e negrito **assim** para valores."
        )
        prompt = f"{_compact_context_for_llm(analysis)}\n\nPERGUNTA DO USUÁRIO:\n{msg}"
        reply = _call_external_llm(sys_prompt, prompt, max_tokens=500)
        if reply:
            used_external = True

    if not reply:
        reply = _local_chat_reply(msg, analysis)

    return {
        "reply": reply,
        "usedExternalAI": used_external,
        "provider": provider,
    }
