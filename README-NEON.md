# FinanceOS Pro — Deploy na Vercel + Neon PostgreSQL

## 1. Criar o banco no Neon

1. Acesse https://console.neon.tech e crie um projeto PostgreSQL gratuito.
2. Clique em **Connect** e copie a **connection string** com a opção **Pooled** ativada (`-pooler` no hostname e `sslmode=require`).
3. Nunca compartilhe nem faça commit dessa URL no GitHub.

## 2. Publicar na Vercel

1. Crie um **repositório privado** no GitHub e envie o conteúdo da pasta `FinanceOS_Pro` como raiz do repositório (sem `data/` e sem `.env`).
2. Na Vercel, clique em **Add New > Project > Import Git Repository**.
3. Selecione Framework **Other** e Root Directory `./`.
4. Em **Environment Variables**, configure:
   - `DATABASE_URL`: connection string pooled do Neon.
   - `FINANCEOS_SESSION_SECRET`: chave aleatória com 32+ caracteres. Gere localmente com:
     ```bash
     python3 -c "import secrets; print(secrets.token_urlsafe(48))"
     ```
5. Clique em **Deploy**. As tabelas do Neon serão criadas automaticamente na primeira inicialização.

## 3. Migrar dados do SQLite local para o Neon (opcional)

Execute no seu computador antes de criar usuários diretamente no Neon:

```bash
pip install -r requirements.txt
```

PowerShell (Windows):
```powershell
$env:DATABASE_URL = 'postgresql://USUARIO:SENHA@HOST-POOLER/DB?sslmode=require'
python migrar_sqlite_para_neon.py "data\financeos.db"
Remove-Item Env:DATABASE_URL
```

Linux / macOS:
```bash
DATABASE_URL='postgresql://USUARIO:SENHA@HOST-POOLER/DB?sslmode=require' \
  python3 migrar_sqlite_para_neon.py data/financeos.db
```

## 4. Diferenças entre modo Local e Nuvem

- Com `DATABASE_URL` definida, o sistema usa **Neon PostgreSQL** automaticamente; sem ela, usa **SQLite local** (`data/financeos.db`).
- Na Vercel, o download de backup `.db` fica oculto (pois o banco é PostgreSQL); utilize o backup JSON e os snapshots do próprio painel Neon.
- Em ambiente serverless, o bloqueio em memória de tentativas de login não é compartilhado entre todas as instâncias; recomenda-se proteção adicional de borda (WAF/Rate Limit) em uso de produção.
