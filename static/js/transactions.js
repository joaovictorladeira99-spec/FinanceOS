function renderDynamicBankTabs() {
    const container = document.getElementById('dynamic-bank-tabs');
    container.innerHTML = '';
    if (!state.banks.some(b => b.name === state.activeBankTab)) {
        state.activeBankTab = state.banks[0] ? state.banks[0].name : '';
    }
    state.banks.forEach(bank => {
        const btn = document.createElement('button');
        btn.className = `bank-tab-btn ${bank.name === state.activeBankTab ? 'active' : ''}`;
        btn.textContent = bank.name.toUpperCase();
        btn.onclick = () => { state.activeBankTab = bank.name; renderDynamicBankTabs(); renderBankHistory(); };
        container.appendChild(btn);
    });
}

function populateCategoryFilter() {
    const select = document.getElementById('bf-category');
    if (!select) return;
    const currentValue = select.value;
    select.innerHTML = '<option value="all">Todas</option>' + state.categories.map(c => `<option value="${esc(c.name)}">${esc(c.name)}</option>`).join('');
    select.value = state.categories.some(c => c.name === currentValue) ? currentValue : 'all';
}

function populateModalOptions() {
    const bankSelect = document.getElementById('modal-bank');
    const catSelect = document.getElementById('modal-category');
    const budgetCatSelect = document.getElementById('budget-category-select');
    const ruleCatSelect = document.getElementById('new-rule-category');
    bankSelect.innerHTML = state.banks.map(b => `<option value="${esc(b.name)}">${esc(b.name.toUpperCase())}</option>`).join('');
    const catOptions = state.categories.map(c => `<option value="${esc(c.name)}">${esc(c.name)}</option>`).join('');
    catSelect.innerHTML = catOptions;
    if (budgetCatSelect) budgetCatSelect.innerHTML = catOptions;
    if (ruleCatSelect) ruleCatSelect.innerHTML = catOptions;
}

function clearBankFilters() {
    document.getElementById('bf-date-start').value = '';
    document.getElementById('bf-date-end').value = '';
    document.getElementById('bf-desc').value = '';
    document.getElementById('bf-category').value = 'all';
    document.getElementById('bf-type').value = 'all';
    document.getElementById('bf-value-min').value = '';
    document.getElementById('bf-value-max').value = '';
    renderBankHistory();
}

function getFilteredBankHistory() {
    const list = state.transactions.filter(t => t.bank === state.activeBankTab);
    const dateStart = document.getElementById('bf-date-start').value;
    const dateEnd = document.getElementById('bf-date-end').value;
    const descTerm = document.getElementById('bf-desc').value.toLowerCase();
    const category = document.getElementById('bf-category').value;
    const type = document.getElementById('bf-type').value;
    const valueMin = document.getElementById('bf-value-min').value;
    const valueMax = document.getElementById('bf-value-max').value;

    return list.filter(t => {
        if (dateStart && t.date < dateStart) return false;
        if (dateEnd && t.date > dateEnd) return false;
        if (descTerm && !t.desc.toLowerCase().includes(descTerm)) return false;
        if (category !== 'all' && (t.category || 'Geral') !== category) return false;
        if (type !== 'all' && t.type !== type) return false;
        const amt = Number(t.amount);
        if (valueMin !== '' && amt < parseFloat(valueMin)) return false;
        if (valueMax !== '' && amt > parseFloat(valueMax)) return false;
        return true;
    });
}

function renderBankHistory() {
    const tbody = document.getElementById('bank-history-body');
    tbody.innerHTML = '';
    const list = getFilteredBankHistory();
    document.getElementById('bank-table-title').textContent = `Lançamentos - ${(state.activeBankTab || '').toUpperCase()}`;
    const countEl = document.getElementById('bf-results-count');
    if (countEl) countEl.textContent = `${list.length} resultado(s)`;

    if (list.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color: var(--text-muted);">Nenhum lançamento encontrado para os filtros aplicados.</td></tr>`;
        return;
    }

    list.forEach(t => {
        const tr = document.createElement('tr');
        const isSaida = t.type === 'Saída';
        tr.innerHTML = `
            <td>${esc(formatDate(t.date))}</td>
            <td>${esc(t.desc)}</td>
            <td><span style="font-size:12px; font-weight:600; color:var(--text-muted);">${esc(t.category || 'Geral')}</span></td>
            <td>${esc(t.type)}</td>
            <td style="color: ${isSaida ? '#e11d48' : '#16a34a'}; font-weight: 700;">${isSaida ? '-' : '+'} ${esc(formatCurrency(t.amount))}</td>
            <td>
                <button class="action-btn edit" title="Editar" onclick="editTransaction(${t.id})"><i class="fa-solid fa-pen"></i></button>
                <button class="action-btn delete" title="Excluir" onclick="deleteTransaction(${t.id})"><i class="fa-solid fa-trash"></i></button>
            </td>
        `;
        tbody.appendChild(tr);
    });
}

function openModal() {
    document.getElementById('modal-edit-id').value = '';
    document.getElementById('modal-transaction-title').textContent = 'Novo Lançamento';
    document.getElementById('transaction-form').reset();
    if (state.activeBankTab) document.getElementById('modal-bank').value = state.activeBankTab;
    document.getElementById('modal-date').valueAsDate = new Date();
    document.getElementById('modal-recurrence-box').style.display = 'block';
    document.getElementById('modal-recurrence-type').value = 'single';
    toggleRecurrenceFields();
    document.getElementById('modal-transaction').classList.add('active');
}

function closeModal() { document.getElementById('modal-transaction').classList.remove('active'); }

function toggleRecurrenceFields() {
    const type = document.getElementById('modal-recurrence-type').value;
    document.getElementById('recurrence-installment-group').style.display = type === 'installment' ? 'flex' : 'none';
    document.getElementById('recurrence-fixed-group').style.display = type === 'fixed' ? 'flex' : 'none';
}

function editTransaction(id) {
    const item = state.transactions.find(t => t.id === id);
    if (!item) return;
    document.getElementById('modal-edit-id').value = item.id;
    document.getElementById('modal-bank').value = item.bank;
    document.getElementById('modal-desc').value = item.desc;
    document.getElementById('modal-category').value = item.category || (state.categories[0] ? state.categories[0].name : 'Outros');
    document.getElementById('modal-value').value = item.amount;
    document.getElementById('modal-type').value = item.type;
    document.getElementById('modal-date').value = item.date;
    document.getElementById('modal-recurrence-box').style.display = 'none';
    document.getElementById('modal-transaction-title').textContent = 'Editar Lançamento';
    document.getElementById('modal-transaction').classList.add('active');
}

async function deleteTransaction(id) {
    if (!confirm('Deseja excluir este lançamento?')) return;
    await runTask('delete-tx', async () => {
        await apiRequest(`transactions/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Lançamento excluído.');
    });
}

async function submitTransactionForm(e) {
    e.preventDefault();
    await runTask('save-tx', async () => {
        const editId = document.getElementById('modal-edit-id').value;
        const payload = {
            bank: document.getElementById('modal-bank').value,
            desc: document.getElementById('modal-desc').value,
            category: document.getElementById('modal-category').value,
            amount: document.getElementById('modal-value').value,
            type: document.getElementById('modal-type').value,
            date: document.getElementById('modal-date').value,
            recurrenceType: document.getElementById('modal-recurrence-type').value,
            installmentsCount: parseInt(document.getElementById('modal-installments-count').value, 10) || 2,
            fixedMonths: parseInt(document.getElementById('modal-fixed-months').value, 10) || 12
        };
        if (editId) {
            await apiRequest(`transactions/${editId}`, payload, 'PUT');
            toast('Lançamento atualizado!');
        } else {
            await apiRequest('transactions', payload, 'POST');
            toast('Lançamento salvo com sucesso!');
        }
        closeModal();
        await refreshWorkspace();
    });
}
