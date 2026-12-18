async function submitBudgetForm(e) {
    e.preventDefault();
    await runTask('save-budget', async () => {
        const category = document.getElementById('budget-category-select').value;
        const amount = document.getElementById('budget-amount-input').value;
        await apiRequest('budgets', { category, amount }, 'PUT');
        document.getElementById('budget-amount-input').value = '';
        await refreshWorkspace();
        toast(`Orçamento de ${category} atualizado!`);
    });
}

async function deleteBudget(id) {
    await runTask('delete-budget', async () => {
        await apiRequest(`budgets/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Teto removido.');
    });
}

function renderBudgets() {
    const tbody = document.getElementById('budgets-table-body');
    tbody.innerHTML = '';
    const transactions = getFilteredTransactions();
    const budgetByCat = {};
    state.budgetsList.forEach(b => { budgetByCat[b.category] = b; });

    state.categories.forEach(c => {
        const cat = c.name;
        const budgetObj = budgetByCat[cat];
        const limit = budgetObj ? Number(budgetObj.amount) : 0;
        let spent = 0;
        transactions.forEach(t => { if (t.category === cat && t.type === 'Saída') spent += Number(t.amount); });
        const pct = limit > 0 ? Math.min(Math.round((spent / limit) * 100), 100) : 0;
        const isOver = limit > 0 && spent > limit;

        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td><strong>${esc(cat)}</strong></td>
            <td>${limit > 0 ? esc(formatCurrency(limit)) : '<em>Não definido</em>'}</td>
            <td style="color:${isOver ? '#ef4444' : 'inherit'}; font-weight:700;">${esc(formatCurrency(spent))}</td>
            <td style="width:240px;">
                <div style="display:flex; justify-content:space-between; font-size:12px; font-weight:700;">
                    <span>${pct}%</span><span style="color:#ef4444;">${isOver ? 'Excedido!' : ''}</span>
                </div>
                <div class="progress-bar-bg"><div class="progress-bar-fill ${isOver ? 'danger' : ''}" style="width: ${pct}%;"></div></div>
            </td>
            <td>${budgetObj ? `<button class="action-btn delete" title="Remover limite" onclick="deleteBudget(${budgetObj.id})"><i class="fa-solid fa-trash"></i></button>` : '-'}</td>
        `;
        tbody.appendChild(tr);
    });
}
