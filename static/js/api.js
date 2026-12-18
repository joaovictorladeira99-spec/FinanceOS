const operationLocks = new Set();

async function apiRequest(path, data = null, method = 'GET') {
    const headers = { 'X-CSRF-Token': state.csrf || '' };
    const options = { method, headers, credentials: 'same-origin' };
    if (method !== 'GET' && data !== null) {
        headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(data);
    }

    const response = await fetch('/api/' + path, options);
    let json = {};
    try { json = await response.json(); } catch (_) { json = {}; }

    if (json.csrf) state.csrf = json.csrf;

    if (!response.ok) {
        if (response.status === 401 && !['login', 'signup', 'session'].includes(path)) {
            showAuthScreen();
        }
        throw new Error(json.error || 'Não foi possível concluir a operação.');
    }
    return json;
}

async function runTask(key, fn) {
    if (operationLocks.has(key)) return;
    operationLocks.add(key);
    document.body.classList.add('is-busy');
    try {
        return await fn();
    } catch (err) {
        toast(err.message || 'Erro ao executar operação.', 'error');
        console.error('[FinanceOS]', key, err);
    } finally {
        operationLocks.delete(key);
        if (!operationLocks.size) document.body.classList.remove('is-busy');
    }
}

async function refreshWorkspace() {
    const ws = await apiRequest('state', null, 'GET');
    state.profile = ws.profile;
    state.banks = ws.banks || [];
    state.categories = ws.categories || [];
    state.rules = ws.rules || [];
    state.budgets = ws.budgets || {};
    state.budgetsList = ws.budgetsList || [];
    state.goals = ws.goals || [];
    state.planner = ws.planner || null;
    state.transactions = ws.transactions || [];
    state.extratos = ws.extratos || [];

    if (!state.activeBankTab || !state.banks.some(b => b.name === state.activeBankTab)) {
        state.activeBankTab = state.banks[0] ? state.banks[0].name : '';
    }
    renderAll();
}

async function exportXlsxServer(filename, sheets) {
    const response = await fetch('/api/export/xlsx', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': state.csrf || ''
        },
        body: JSON.stringify({ filename, sheets })
    });

    if (!response.ok) {
        let msg = 'Não foi possível gerar a planilha Excel.';
        try {
            const err = await response.json();
            if (err.error) msg = err.error;
        } catch (_) {}
        throw new Error(msg);
    }

    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename.endsWith('.xlsx') ? filename : `${filename}.xlsx`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}
