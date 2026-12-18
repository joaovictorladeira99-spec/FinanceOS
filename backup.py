"""Backup consistente em JSON e restauração (compatível com o FinanceOS antigo e novo)."""
from localweb import HTTPException
from storage import (
    TX_TYPES,
    actor,
    audit,
    cents,
    clear_user_data,
    conn,
    fail,
    insert,
    iso_date,
    load_user_workspace,
    now,
)


def snapshot():
    uid = actor()["id"]
    ws = load_user_workspace(uid)
    planner = ws.get("planner") or {"settings": {}, "goalPlans": {}, "tasks": []}
    goal_plans = planner.get("goalPlans", {})
    return {
        "sistema": "FinanceOS Pro",
        "versao": 3,
        "geradoEm": now(),
        "geradoPor": ws["profile"]["name"],
        "banks": [b["name"] for b in ws["banks"]],
        "categories": [c["name"] for c in ws["categories"]],
        "rules": [{"keyword": r["keyword"], "category": r["category"]} for r in ws["rules"]],
        "budgets": ws["budgets"],
        "goals": [
            {
                "title": g["title"],
                "target": g["target"],
                "current": g["current"],
                "plan": {
                    k: v
                    for k, v in (goal_plans.get(str(g["id"])) or {}).items()
                    if k in ("targetDate", "priority", "monthlyAllocation")
                },
            }
            for g in ws["goals"]
        ],
        "planner": {
            "settings": {k: v for k, v in planner.get("settings", {}).items() if k != "updatedAt"},
            "tasks": [
                {
                    "title": t["title"],
                    "category": t["category"],
                    "impact": t["impact"],
                    "done": t["done"],
                    "source": t.get("source", "manual"),
                }
                for t in planner.get("tasks", [])
            ],
        },
        "transactions": [
            {
                "bank": t["bank"],
                "date": t["date"],
                "desc": t["desc"],
                "category": t["category"],
                "type": t["type"],
                "amount": t["amount"],
            }
            for t in ws["transactions"]
        ],
        "extratos": [
            {
                "period": e["period"],
                "bank": e["bank"],
                "name": e["name"],
                "date": e["date"],
                "dataUrl": e["dataUrl"],
            }
            for e in ws["extratos"]
        ],
    }


def _normalize_legacy_or_v2(payload):
    if not isinstance(payload, dict):
        fail("Arquivo JSON inválido.")

    banks_raw = payload.get("banks")
    if not isinstance(banks_raw, list) or not banks_raw:
        fail("Backup inválido: lista de bancos ausente.")

    banks = []
    seen_banks = set()
    for b in banks_raw:
        name = b.get("name") if isinstance(b, dict) else b
        if not isinstance(name, str) or not name.strip():
            continue
        clean = name.strip().lower()[:60]
        if clean not in seen_banks:
            seen_banks.add(clean)
            banks.append(clean)
    if not banks:
        fail("Backup sem bancos válidos.")

    categories_raw = payload.get("categories") or ["Outros"]
    categories = []
    seen_cats = set()
    for c in categories_raw:
        name = c.get("name") if isinstance(c, dict) else c
        if not isinstance(name, str) or not name.strip():
            continue
        clean = name.strip()[:80]
        if clean.lower() not in seen_cats:
            seen_cats.add(clean.lower())
            categories.append(clean)
    if not categories:
        categories = ["Outros"]

    rules = []
    seen_kw = set()
    for r in payload.get("rules") or []:
        if not isinstance(r, dict):
            continue
        kw = str(r.get("keyword", "")).strip().lower()[:80]
        cat = str(r.get("category", "")).strip()[:80]
        if kw and cat and kw not in seen_kw:
            seen_kw.add(kw)
            rules.append((kw, cat))

    budgets = []
    budgets_raw = payload.get("budgets") or {}
    if isinstance(budgets_raw, dict):
        seen_bcat = set()
        for cat, amt in budgets_raw.items():
            c_clean = str(cat).strip()[:80]
            if not c_clean or c_clean.lower() in seen_bcat:
                continue
            seen_bcat.add(c_clean.lower())
            budgets.append((c_clean, cents(amt, allow_zero=True)))

    goals = []
    for g in payload.get("goals") or []:
        if not isinstance(g, dict):
            continue
        title = str(g.get("title", "")).strip()[:120]
        if not title:
            continue
        goals.append((
            title,
            cents(g.get("target", 0), allow_zero=True),
            cents(g.get("current", 0), allow_zero=True),
            g.get("plan") if isinstance(g.get("plan"), dict) else None,
        ))

    transactions = []
    if isinstance(payload.get("transactions"), list):
        for t in payload["transactions"]:
            if not isinstance(t, dict):
                continue
            bank = str(t.get("bank", banks[0])).strip().lower()[:60]
            if bank not in seen_banks:
                seen_banks.add(bank)
                banks.append(bank)
            dt = iso_date(str(t.get("date", "")))
            desc = str(t.get("desc", "")).strip()[:200] or "Lançamento"
            cat = str(t.get("category", "Outros")).strip()[:80] or "Outros"
            tx_type = t.get("type", "Saída")
            if tx_type not in TX_TYPES:
                fail(f"Tipo de lançamento inválido no backup: {tx_type}")
            amt = cents(t.get("amount", 0), allow_zero=True)
            transactions.append((bank, dt, desc, cat, tx_type, amt))
    else:
        for bank in list(banks):
            items = payload.get(bank)
            if not isinstance(items, list):
                continue
            for t in items:
                if not isinstance(t, dict):
                    continue
                dt = iso_date(str(t.get("date", "")))
                desc = str(t.get("desc", "")).strip()[:200] or "Lançamento"
                cat = str(t.get("category", "Outros")).strip()[:80] or "Outros"
                tx_type = t.get("type", "Saída")
                if tx_type not in TX_TYPES:
                    fail(f"Tipo de lançamento inválido no backup legado: {tx_type}")
                amt = cents(t.get("amount", 0), allow_zero=True)
                transactions.append((bank, dt, desc, cat, tx_type, amt))

    extratos = []
    for e in payload.get("extratos") or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("name", "")).strip()[:200]
        if not name:
            continue
        extratos.append((
            str(e.get("period", "")).strip()[:60] or "-",
            str(e.get("bank", "Geral")).strip()[:60] or "Geral",
            name,
            str(e.get("date", "")).strip()[:40] or "",
            str(e.get("dataUrl", "")) if isinstance(e.get("dataUrl"), str) else "",
        ))

    if len(transactions) > 200000:
        fail("Backup acima do limite de 200.000 lançamentos.")

    return {
        "banks": banks,
        "categories": categories,
        "rules": rules,
        "budgets": budgets,
        "goals": goals,
        "transactions": transactions,
        "extratos": extratos,
        "planner": payload.get("planner") if isinstance(payload.get("planner"), dict) else None,
    }


def _restore_planner(uid, planner, goal_ids):
    """Restaura o planejamento (tolerante: dados inválidos do plano são ignorados, nunca derrubam o backup)."""
    from planner import TASK_CATEGORIES, save_goal_plan, save_planner_settings

    for goal_id, plan in goal_ids:
        if isinstance(plan, dict):
            try:
                save_goal_plan(uid, goal_id, plan)
            except HTTPException:
                pass
    if not planner:
        return 0
    settings = planner.get("settings")
    if isinstance(settings, dict) and settings:
        try:
            save_planner_settings(uid, settings)
        except HTTPException:
            pass
    restored = 0
    for t in (planner.get("tasks") or [])[:200]:
        if not isinstance(t, dict) or not str(t.get("title", "")).strip():
            continue
        category = str(t.get("category", "Ação"))
        try:
            impact = cents(t.get("impact", 0) or 0, allow_zero=True)
        except HTTPException:
            impact = 0
        insert(
            "plan_tasks",
            {
                "user_id": uid,
                "title": str(t["title"]).strip()[:200],
                "category": category if category in TASK_CATEGORIES else "Ação",
                "impact_centavos": impact,
                "done": int(bool(t.get("done"))),
                "source": "ai" if t.get("source") == "ai" else "manual",
                "criado_em": now(),
            },
        )
        restored += 1
    return restored


def restore_json(payload):
    uid = actor()["id"]
    normalized = _normalize_legacy_or_v2(payload)
    clear_user_data(uid)

    for b in normalized["banks"]:
        insert("banks", {"user_id": uid, "nome": b})
    for c in normalized["categories"]:
        insert("categories", {"user_id": uid, "nome": c})
    for kw, cat in normalized["rules"]:
        insert("rules", {"user_id": uid, "keyword": kw, "category": cat})
    for cat, amt in normalized["budgets"]:
        insert("budgets", {"user_id": uid, "category": cat, "amount_centavos": amt})
    goal_ids = []
    for title, target, current, plan in normalized["goals"]:
        gid = insert(
            "goals",
            {"user_id": uid, "title": title, "target_centavos": target, "current_centavos": current},
        )
        goal_ids.append((gid, plan))
    ts = now()
    for bank, dt, desc, cat, tx_type, amt in normalized["transactions"]:
        insert(
            "transactions",
            {
                "user_id": uid,
                "bank": bank,
                "date": dt,
                "desc_text": desc,
                "category": cat,
                "type": tx_type,
                "amount_centavos": amt,
                "criado_em": ts,
            },
        )
    for period, bank, name, upload_date, data_url in normalized["extratos"]:
        insert(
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

    tasks_restored = _restore_planner(uid, normalized["planner"], goal_ids)

    counts = {
        "banks": len(normalized["banks"]),
        "categories": len(normalized["categories"]),
        "transactions": len(normalized["transactions"]),
        "goals": len(normalized["goals"]),
        "extratos": len(normalized["extratos"]),
        "planTasks": tasks_restored,
    }
    audit("backup", "RESTORE_JSON", uid, counts)
    return counts
