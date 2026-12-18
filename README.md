# FinanceOS Pro — Local (SQLite) & Nuvem (Vercel + Neon)

Aplicação completa de controle financeiro pessoal e empresarial estruturada em arquitetura modular Python + HTML/CSS/JS, sem frameworks pesados e com suporte transparente a **SQLite local** e **Neon PostgreSQL na Vercel**.

## Funcionalidades

- **Autenticação segura**: cadastro e login por e-mail/senha com hash `scrypt`, sessões isoladas, proteção CSRF (`X-CSRF-Token`) e troca de senha no painel.
- **Boas-Vindas**: visão rápida do saldo do mês atual, quantidade de contas ativas, metas em andamento e atalhos para todas as áreas.
- **Dashboard Geral**: filtro por mês/ano, cartões de KPI (Saldo Geral, Entradas, Saídas, Bancos Ativos), gráficos interativos (Rosca, Pizza, Polar, Linhas, Barras e Área), impressão/PDF (`/print`) e exportação nativa para Excel (`.xlsx`).
- **Movimentações por Banco**: abas dinâmicas por instituição, filtros avançados por intervalo de datas, descrição, categoria, tipo e faixa de valor, além de lançamentos únicos, parcelados (`1/N`) e fixos mensais (`[Fixa]`).
- **Orçamentos**: definição de limites máximos por categoria com barras de progresso em tempo real e destaque de estouro.
- **Caixinhas / Metas**: criação, edição e atualização rápida do valor acumulado em cada objetivo.
- **Extratos Anexados**: armazenamento de PDF/OFX/CSV, leitura de extratos PDF via PDF.js com aplicação automática de regras inteligentes e conversão para Excel (`.xlsx`).
- **Cadastros Dinâmicos**: gerenciamento completo de Bancos, Categorias e Regras Inteligentes de autocategorização.
- **Backup e Restauração**: exportação/importação JSON (retrocompatível com o backup do `index.html` original) e backup integral do banco `.db` no modo local.

## Estrutura do Projeto

```text
FinanceOS_Pro/
├── app.py                      # Servidor principal e API REST
├── localweb.py                 # Servidor HTTP leve, sessões, scrypt e CSRF
├── storage.py                  # Camada de persistência (SQLite / Postgres)
├── pgstorage.py                # Adaptador Neon PostgreSQL
├── backup.py                   # Snapshot JSON e importação (v2 + legado)
├── spreadsheets.py             # Gerador nativo de planilhas .xlsx
├── maintenance.py              # Lock multiplataforma para manutenção segura
├── schema.sql                  # Esquema SQLite
├── schema_postgres.sql         # Esquema PostgreSQL (Neon)
├── reset_password.py           # Redefinição offline de senha (SQLite)
├── restore_db.py               # Restauração validada de backup .db
├── migrar_sqlite_para_neon.py  # Migração SQLite local -> Neon vazio
├── iniciar_windows.bat         # Inicializador Windows
├── iniciar.sh                  # Inicializador Linux/macOS
├── vercel.json                 # Roteamento Vercel
├── requirements.txt            # psycopg[binary] para Neon/Vercel
├── api/
│   └── index.py                # Handler serverless Vercel
├── templates/
│   ├── index.html              # Aplicação principal
│   └── print.html              # Relatório para impressão / PDF
└── static/
    ├── css/
    │   ├── base.css
    │   ├── components.css
    │   └── print.css
    └── js/
        ├── state.js
        ├── format.js
        ├── api.js
        ├── auth.js
        ├── navigation.js
        ├── dashboard.js
        ├── transactions.js
        ├── budgets.js
        ├── goals.js
        ├── extratos.js
        ├── cadastros.js
        ├── account.js
        ├── print.js
        └── init.js
```

## Execução Local (SQLite)

Requisito: **Python 3.10 ou superior** (sem `pip install` obrigatório).

```bash
python3 app.py
```

No Windows, basta dar clique duplo em `iniciar_windows.bat`. Depois acesse `http://127.0.0.1:5080`.

Variáveis de ambiente opcionais no modo local:
- `FINANCEOS_PORT`: altera a porta padrão (`5080`).
- `FINANCEOS_DATA_DIR`: altera a pasta onde `financeos.db` é salvo (padrão: `./data`).

## Ferramentas de Manutenção Offline (SQLite)

Encerre o servidor (`Ctrl+C`) antes de executar:

- **Restaurar backup `.db`**:
  ```bash
  python3 restore_db.py caminho/para/financeos_backup.db
  ```
- **Redefinir senha esquecida**:
  ```bash
  python3 reset_password.py
  ```
