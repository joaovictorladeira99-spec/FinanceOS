const TAB_META = {
    'boas-vindas': ['Boas-Vindas', 'Resumo de recursos e visão inicial do sistema.'],
    'dashboard': ['Dashboard Geral', 'Visão consolidada de saldos, gráficos e fluxo mensal.'],
    'bancos': ['Lançamentos Por Banco', 'Histórico detalhado com filtros por conta bancária.'],
    'orcamentos': ['Orçamentos por Categoria', 'Defina limites mensais e acompanhe seus gastos.'],
    'caixinhas': ['Caixinhas e Metas', 'Acompanhe o progresso dos seus objetivos financeiros.'],
    'planejamento': ['Planejamento Financeiro', 'Trace planos inteligentes com IA e simule cenários para atingir seus objetivos.'],
    'extratos': ['Anexos e Extratos', 'Armazene comprovantes e converta PDFs para Excel.'],
    'config-cadastros': ['Cadastros e Regras', 'Personalize bancos, categorias e regras inteligentes.']
};

function toggleSidebar() {
    document.getElementById('sidebar').classList.toggle('open');
    document.getElementById('sidebar-overlay').classList.toggle('active');
}

function closeSidebar() {
    document.getElementById('sidebar').classList.remove('open');
    document.getElementById('sidebar-overlay').classList.remove('active');
}

function switchTab(tabId, element) {
    document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.nav-link').forEach(el => el.classList.remove('active'));
    const section = document.getElementById('tab-' + tabId);
    if (section) section.classList.add('active');
    if (element) element.classList.add('active');
    closeSidebar();
    const meta = TAB_META[tabId] || ['FinanceOS Pro', ''];
    document.getElementById('page-title').textContent = meta[0];
    document.getElementById('page-subtitle').textContent = meta[1];
    if (tabId === 'planejamento' && typeof renderPlanner === 'function') {
        renderPlanner();
    }
}

function switchTabById(tabId) {
    const link = document.querySelector(`.nav-link[data-tab="${tabId}"]`);
    switchTab(tabId, link);
}

function toggleHideValues() {
    state.hideValues = !state.hideValues;
    document.getElementById('toggle-eye-icon').className = state.hideValues ? 'fa-solid fa-eye-slash' : 'fa-solid fa-eye';
    populateWelcomeScreen();
    updateDashboard();
    renderBankHistory();
    renderBudgets();
    renderGoals();
    if (typeof renderPlanner === 'function') renderPlanner();
}

function filterGlobalSearch() {
    const term = document.getElementById('global-search').value.toLowerCase();
    document.querySelectorAll('tbody tr').forEach(row => {
        row.style.display = row.innerText.toLowerCase().includes(term) ? '' : 'none';
    });
}

function populateWelcomeScreen() {
    const firstName = (state.profile.name || 'Usuário').trim().split(/\s+/)[0];
    document.getElementById('welcome-greeting').textContent = `Bem-vindo de volta, ${firstName}!`;
    const now = new Date();
    const dateFormatted = now.toLocaleDateString('pt-BR', { weekday: 'long', day: 'numeric', month: 'long' });
    document.getElementById('welcome-date').textContent = dateFormatted.charAt(0).toUpperCase() + dateFormatted.slice(1);

    const currentMonth = now.getMonth().toString();
    const currentYear = now.getFullYear().toString();
    let saldoMes = 0;
    state.transactions.forEach(t => {
        const d = new Date(t.date + 'T00:00:00');
        if (d.getMonth().toString() === currentMonth && d.getFullYear().toString() === currentYear) {
            saldoMes += (t.type === 'Entrada' ? 1 : -1) * Number(t.amount);
        }
    });

    document.getElementById('welcome-stat-saldo').textContent = formatCurrency(saldoMes);
    document.getElementById('welcome-stat-bancos').textContent = `${state.banks.length} Banco(s)`;
    document.getElementById('welcome-stat-metas').textContent = `${state.goals.length} Meta(s)`;

    const onboarding = document.getElementById('onboarding-card');
    if (onboarding) {
        const empty = state.transactions.length === 0 && state.goals.length === 0;
        onboarding.style.display = empty ? '' : 'none';
        const mark = (id, done) => { const el = document.getElementById(id); if (el) el.classList.toggle('done', done); };
        mark('onb-step-tx', state.transactions.length > 0);
        mark('onb-step-goal', state.goals.length > 0);
        mark('onb-step-plan', false);
    }
}
