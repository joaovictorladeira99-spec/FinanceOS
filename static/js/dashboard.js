function populateYearFilter() {
    const select = document.getElementById('filter-year');
    if (!select) return;
    const currentValue = select.value;
    const years = new Set([new Date().getFullYear()]);
    state.transactions.forEach(t => {
        const y = new Date(t.date + 'T00:00:00').getFullYear();
        if (!Number.isNaN(y)) years.add(y);
    });
    const sortedYears = Array.from(years).sort((a, b) => a - b);
    select.innerHTML = '<option value="all">Todos os Anos</option>' + sortedYears.map(y => `<option value="${y}">${y}</option>`).join('');
    if (!state.yearFilterInit) {
        state.yearFilterInit = true;
        select.value = new Date().getFullYear().toString();
    } else if (sortedYears.map(String).includes(currentValue) || currentValue === 'all') {
        select.value = currentValue;
    } else {
        select.value = new Date().getFullYear().toString();
    }
}

function getFilteredTransactions() {
    const selectedMonth = document.getElementById('filter-month').value;
    const selectedYear = document.getElementById('filter-year').value;
    return state.transactions.filter(t => {
        const dateObj = new Date(t.date + 'T00:00:00');
        const month = dateObj.getMonth().toString();
        const year = dateObj.getFullYear().toString();
        return (selectedMonth === 'all' || selectedMonth === month) && (selectedYear === 'all' || selectedYear === year);
    });
}

function updateDashboard() {
    const transactions = getFilteredTransactions();
    let totalEntradas = 0;
    let totalSaidas = 0;
    transactions.forEach(t => {
        const amt = Number(t.amount) || 0;
        if (t.type === 'Entrada') totalEntradas += amt;
        else totalSaidas += amt;
    });

    document.getElementById('card-saldo-total').textContent = formatCurrency(totalEntradas - totalSaidas);
    document.getElementById('card-entradas').textContent = formatCurrency(totalEntradas);
    document.getElementById('card-saidas').textContent = formatCurrency(totalSaidas);
    document.getElementById('card-bancos-count').textContent = `${state.banks.length} Banco(s)`;

    const sorted = [...transactions].sort((a, b) => new Date(b.date) - new Date(a.date));
    const tbody = document.getElementById('recent-table-body');
    tbody.innerHTML = '';

    if (sorted.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color: var(--text-muted);">Nenhuma movimentação encontrada para o período selecionado.</td></tr>`;
    } else {
        sorted.slice(0, 15).forEach(t => {
            const tr = document.createElement('tr');
            const isSaida = t.type === 'Saída';
            tr.innerHTML = `
                <td>${esc(formatDate(t.date))}</td>
                <td>${esc(t.desc)}</td>
                <td><span style="font-size:12px; font-weight:600; color:var(--text-muted);">${esc(t.category || 'Geral')}</span></td>
                <td><span class="badge-bank">${esc(t.bank.toUpperCase())}</span></td>
                <td>${esc(t.type)}</td>
                <td style="color: ${isSaida ? '#e11d48' : '#16a34a'}; font-weight: 700;">${isSaida ? '-' : '+'} ${esc(formatCurrency(t.amount))}</td>
            `;
            tbody.appendChild(tr);
        });
    }
    updateCircleChart();
    updateFlowChart();
}

function updateCircleChart() {
    if (typeof Chart === 'undefined') return;
    const transactions = getFilteredTransactions();
    const viewMode = document.getElementById('circle-view-mode').value;
    const chartType = document.getElementById('circle-chart-type').value;

    let labels = [], data = [], colors = [];
    if (viewMode === 'bank') {
        labels = state.banks.map(b => b.name.toUpperCase());
        colors = ['#6366f1', '#10b981', '#ef4444', '#f59e0b', '#8b5cf6', '#06b6d4', '#ec4899'];
        const totals = {};
        state.banks.forEach(b => { totals[b.name] = 0; });
        transactions.forEach(t => { if (totals[t.bank] !== undefined) totals[t.bank] += Number(t.amount); });
        data = state.banks.map(b => totals[b.name]);
    } else if (viewMode === 'type') {
        labels = ['Entradas', 'Saídas'];
        colors = ['#10b981', '#ef4444'];
        const totals = { Entrada: 0, Saída: 0 };
        transactions.forEach(t => { totals[t.type] = (totals[t.type] || 0) + Number(t.amount); });
        data = [totals.Entrada, totals.Saída];
    } else {
        const catTotals = {};
        transactions.forEach(t => {
            const cat = t.category || 'Outros';
            catTotals[cat] = (catTotals[cat] || 0) + Number(t.amount);
        });
        labels = Object.keys(catTotals);
        data = Object.values(catTotals);
        colors = ['#6366f1', '#10b981', '#f59e0b', '#ec4899', '#8b5cf6', '#64748b', '#06b6d4'];
    }

    if (state.circleChartInstance) state.circleChartInstance.destroy();
    const ctx = document.getElementById('circleChart').getContext('2d');
    state.circleChartInstance = new Chart(ctx, {
        type: chartType,
        data: { labels, datasets: [{ data, backgroundColor: colors, borderWidth: 2, borderColor: '#ffffff' }] },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, font: { family: 'Plus Jakarta Sans' } } } },
            cutout: chartType === 'doughnut' ? '70%' : 0
        }
    });
}

function updateFlowChart() {
    if (typeof Chart === 'undefined') return;
    const flowType = document.getElementById('flow-chart-type').value;
    const monthsNames = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
    const monthlyData = {};
    monthsNames.forEach((_, idx) => { monthlyData[idx] = { entrada: 0, saida: 0, saldo: 0 }; });

    const selectedYear = document.getElementById('filter-year').value;
    const targetYear = selectedYear === 'all' ? new Date().getFullYear().toString() : selectedYear;

    state.transactions.forEach(t => {
        const dateObj = new Date(t.date + 'T00:00:00');
        if (dateObj.getFullYear().toString() === targetYear) {
            const month = dateObj.getMonth();
            const amt = Number(t.amount);
            if (t.type === 'Entrada') monthlyData[month].entrada += amt;
            else monthlyData[month].saida += amt;
            monthlyData[month].saldo = monthlyData[month].entrada - monthlyData[month].saida;
        }
    });

    const entradasData = monthsNames.map((_, idx) => monthlyData[idx].entrada);
    const saidasData = monthsNames.map((_, idx) => monthlyData[idx].saida);
    const saldoData = monthsNames.map((_, idx) => monthlyData[idx].saldo);

    if (state.flowChartInstance) state.flowChartInstance.destroy();
    const ctx = document.getElementById('flowChart').getContext('2d');
    let datasets = [], chartTypeConfig = 'line';
    if (flowType === 'line-smooth') {
        datasets = [
            { label: 'Entradas (R$)', data: entradasData, borderColor: '#10b981', backgroundColor: 'transparent', tension: 0.4, borderWidth: 3 },
            { label: 'Saídas (R$)', data: saidasData, borderColor: '#ef4444', backgroundColor: 'transparent', tension: 0.4, borderWidth: 3 }
        ];
    } else if (flowType === 'bar') {
        chartTypeConfig = 'bar';
        datasets = [
            { label: 'Entradas (R$)', data: entradasData, backgroundColor: '#10b981', borderRadius: 6 },
            { label: 'Saídas (R$)', data: saidasData, backgroundColor: '#ef4444', borderRadius: 6 }
        ];
    } else {
        datasets = [{ label: 'Saldo Líquido (R$)', data: saldoData, borderColor: '#6366f1', backgroundColor: 'rgba(99, 102, 241, 0.2)', fill: true, tension: 0.4, borderWidth: 2 }];
    }

    state.flowChartInstance = new Chart(ctx, {
        type: chartTypeConfig,
        data: { labels: monthsNames, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { position: 'top', labels: { boxWidth: 12, font: { family: 'Plus Jakarta Sans' } } } },
            scales: {
                y: { grid: { color: 'rgba(148, 163, 184, 0.15)' }, ticks: { font: { family: 'Plus Jakarta Sans' } } },
                x: { grid: { display: false }, ticks: { font: { family: 'Plus Jakarta Sans' } } }
            }
        }
    });
}

function openPrintReport() {
    const monthEl = document.getElementById('filter-month');
    const yearEl = document.getElementById('filter-year');
    const payload = {
        user: state.profile.name,
        periodLabel: `${monthEl.options[monthEl.selectedIndex].text} / ${yearEl.options[yearEl.selectedIndex].text}`,
        generatedAt: new Date().toLocaleString('pt-BR'),
        transactions: getFilteredTransactions()
    };
    sessionStorage.setItem('financeos_print_payload', JSON.stringify(payload));
    window.open('/print', '_blank', 'noopener');
}

async function exportDashboardExcel() {
    await runTask('export-dashboard', async () => {
        const list = getFilteredTransactions();
        const rows = [['Data', 'Descrição', 'Categoria', 'Banco', 'Tipo', 'Valor (R$)']];
        list.forEach(t => rows.push([formatDate(t.date), t.desc, t.category || 'Outros', t.bank.toUpperCase(), t.type, Number(t.amount)]));
        await exportXlsxServer('FinanceOS_Movimentacoes.xlsx', [{
            name: 'Movimentacoes', rows, widths: [14, 34, 18, 16, 12, 16], moneyCols: [5], filter: true
        }]);
        toast('Planilha Excel gerada com sucesso!');
    });
}
