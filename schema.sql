PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    role TEXT NOT NULL DEFAULT 'Conta Premium' CHECK(role IN ('Conta Premium', 'Conta Gratuita', 'Conta Empresarial')),
    dark_mode INTEGER NOT NULL DEFAULT 0 CHECK(dark_mode IN (0, 1)),
    password_hash TEXT NOT NULL,
    auth_version INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS banks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    nome TEXT NOT NULL COLLATE NOCASE,
    UNIQUE(user_id, nome)
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    nome TEXT NOT NULL COLLATE NOCASE,
    UNIQUE(user_id, nome)
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL COLLATE NOCASE,
    category TEXT NOT NULL,
    UNIQUE(user_id, keyword)
);

CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL COLLATE NOCASE,
    amount_centavos INTEGER NOT NULL CHECK(amount_centavos >= 0),
    UNIQUE(user_id, category)
);

CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    target_centavos INTEGER NOT NULL CHECK(target_centavos >= 0),
    current_centavos INTEGER NOT NULL DEFAULT 0 CHECK(current_centavos >= 0)
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bank TEXT NOT NULL,
    date TEXT NOT NULL,
    desc_text TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Outros',
    type TEXT NOT NULL CHECK(type IN ('Entrada', 'Saída')),
    amount_centavos INTEGER NOT NULL CHECK(amount_centavos >= 0),
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS extratos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    period TEXT NOT NULL,
    bank TEXT NOT NULL,
    name TEXT NOT NULL,
    upload_date TEXT NOT NULL,
    data_url TEXT
);

CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ocorrido_em TEXT NOT NULL,
    usuario_id TEXT,
    tabela TEXT NOT NULL,
    operacao TEXT NOT NULL,
    registro TEXT,
    detalhes TEXT
);

CREATE TABLE IF NOT EXISTS financial_plans (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    monthly_income_centavos INTEGER NOT NULL DEFAULT 0,
    monthly_savings_target_centavos INTEGER NOT NULL DEFAULT 0,
    expected_annual_yield REAL NOT NULL DEFAULT 10.0,
    strategy TEXT NOT NULL DEFAULT 'balanced',
    horizon_months INTEGER NOT NULL DEFAULT 24,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS goal_plans (
    goal_id INTEGER PRIMARY KEY REFERENCES goals(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_date TEXT,
    priority INTEGER NOT NULL DEFAULT 2,
    monthly_allocation_centavos INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plan_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Ação',
    impact_centavos INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, date, id);
CREATE INDEX IF NOT EXISTS idx_tx_user_bank ON transactions(user_id, bank);
CREATE INDEX IF NOT EXISTS idx_banks_user ON banks(user_id);
CREATE INDEX IF NOT EXISTS idx_cats_user ON categories(user_id);
CREATE INDEX IF NOT EXISTS idx_goals_user ON goals(user_id);
CREATE INDEX IF NOT EXISTS idx_goal_plans_user ON goal_plans(user_id);
CREATE INDEX IF NOT EXISTS idx_plan_tasks_user ON plan_tasks(user_id);
CREATE INDEX IF NOT EXISTS idx_extratos_user ON extratos(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_data ON auditoria(ocorrido_em, id);

PRAGMA user_version=1;
