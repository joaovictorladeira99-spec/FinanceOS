(function () {
    const raw = sessionStorage.getItem('financeos_print_payload');
    if (!raw) {
        document.getElementById('print-period-label').textContent = 'Nenhum dado selecionado. Abra este relatório a partir do Dashboard.';
        return;
    }
    const data = JSON.parse(raw);
    const fmt = v => `R$ ${(Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const fmtDate = s => (s && s.includes('-')) ? s.split('-').reverse().join('/') : (s || '');

    document.getElementById('print-period-label').textContent = `Período: ${data.periodLabel}`;
    document.getElementById('print-meta').innerHTML = `<div>${data.user || ''}</div><div>Gerado em ${data.generatedAt || ''}</div>`;

    let entradas = 0, saidas = 0;
    const tbody = document.getElementById('print-table-body');
    const sorted = [...(data.transactions || [])].sort((a, b) => new Date(b.date) - new Date(a.date));

    if (!sorted.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:#64748b;">Nenhuma movimentação no período.</td></tr>';
    } else {
        sorted.forEach(t => {
            const amt = Number(t.amount) || 0;
            const isSaida = t.type === 'Saída';
            if (isSaida) saidas += amt; else entradas += amt;
            const tr = document.createElement('tr');
            [fmtDate(t.date), t.desc || '', t.category || 'Outros', (t.bank || '').toUpperCase(), t.type || ''].forEach(val => {
                const td = document.createElement('td'); td.textContent = val; tr.appendChild(td);
            });
            const valTd = document.createElement('td');
            valTd.className = `num ${isSaida ? 'neg' : 'pos'}`;
            valTd.textContent = `${isSaida ? '-' : '+'} ${fmt(amt)}`;
            tr.appendChild(valTd);
            tbody.appendChild(tr);
        });
    }
    document.getElementById('p-entradas').textContent = fmt(entradas);
    document.getElementById('p-saidas').textContent = fmt(saidas);
    document.getElementById('p-saldo').textContent = fmt(entradas - saidas);
})();
