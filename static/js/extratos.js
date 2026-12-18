function autoCategorize(desc) {
    const lower = String(desc || '').toLowerCase();
    for (const rule of state.rules) {
        if (lower.includes(rule.keyword.toLowerCase())) return rule.category;
    }
    return 'Outros';
}

function handleFileUpload(input) {
    if (!input.files || !input.files[0]) return;
    const file = input.files[0];
    const reader = new FileReader();
    reader.onload = async function (e) {
        await runTask('upload-extrato', async () => {
            const now = new Date();
            await apiRequest('extratos', {
                period: `${MONTHS_PT[now.getMonth()]} / ${now.getFullYear()}`,
                bank: state.activeBankTab || 'geral',
                name: file.name,
                date: now.toLocaleDateString('pt-BR'),
                dataUrl: e.target.result
            }, 'POST');
            await refreshWorkspace();
            toast(`Extrato "${file.name}" armazenado!`);
            if (file.name.toLowerCase().endsWith('.pdf')) await processarPDFparaExcel(file);
        });
        input.value = '';
    };
    reader.readAsDataURL(file);
}

async function processarPDFparaExcel(file) {
    if (!window.pdfjsLib) return;
    try {
        const arrayBuffer = await file.arrayBuffer();
        const pdf = await pdfjsLib.getDocument({ data: arrayBuffer }).promise;
        let textoCompleto = '';
        for (let i = 1; i <= pdf.numPages; i++) {
            const page = await pdf.getPage(i);
            const textContent = await page.getTextContent();
            textoCompleto += textContent.items.map(item => item.str).join(' ') + '\n';
        }
        const regexLinha = /(\d{2}\/\d{2}\/\d{4})\s+(.+?)\s+R?\$?\s*([\d\.,]+)\s*([DC\+\-])?/gi;
        let match;
        const rows = [['Data', 'Descrição', 'Categoria Auto', 'Tipo', 'Valor (R$)']];
        while ((match = regexLinha.exec(textoCompleto)) !== null) {
            const valorNum = parseFloat(match[3].replace(/\./g, '').replace(',', '.'));
            if (Number.isNaN(valorNum)) continue;
            const tipo = (match[4] === 'C' || match[4] === '+') ? 'Entrada' : 'Saída';
            rows.push([match[1], match[2].trim(), autoCategorize(match[2].trim()), tipo, valorNum]);
        }
        if (rows.length > 1) {
            const nomeExcel = file.name.replace(/\.[^/.]+$/, '') + '_convertido.xlsx';
            await exportXlsxServer(nomeExcel, [{
                name: 'Extrato PDF', rows, widths: [14, 38, 20, 12, 16], moneyCols: [4], filter: true
            }]);
            toast(`PDF convertido para "${nomeExcel}" com categorização inteligente!`);
        }
    } catch (err) {
        console.warn('Extrato enviado não possui camada de texto pesquisável.', err);
    }
}

function renderExtratos() {
    const tbody = document.getElementById('extratos-table-body');
    tbody.innerHTML = '';
    if (state.extratos.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; color: var(--text-muted);">Nenhum extrato anexado ainda.</td></tr>`;
        return;
    }
    state.extratos.forEach(e => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td>${esc(e.period)}</td>
            <td><span class="badge-bank">${esc(e.bank.toUpperCase())}</span></td>
            <td><i class="fa-solid fa-file-pdf" style="color: #ef4444; margin-right: 6px;"></i> ${esc(e.name)}</td>
            <td>${esc(e.date)}</td>
            <td>
                <a href="${esc(e.dataUrl || '#')}" download="${esc(e.name)}" style="color: var(--primary); font-weight:700; text-decoration:none; margin-right:12px;"><i class="fa-solid fa-download"></i> Baixar</a>
                <a href="#" onclick="exportExtratoExcel(${e.id}); return false;" style="color:#16a34a; font-weight:700; text-decoration:none; margin-right:12px;"><i class="fa-solid fa-file-excel"></i> Excel</a>
                <button class="action-btn delete" title="Excluir extrato" onclick="deleteExtrato(${e.id})"><i class="fa-solid fa-trash"></i></button>
            </td>
        `;
        tbody.appendChild(tr);
    });
}

async function deleteExtrato(id) {
    if (!confirm('Deseja remover este extrato armazenado?')) return;
    await runTask('delete-extrato', async () => {
        await apiRequest(`extratos/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Extrato removido.');
    });
}

async function exportExtratoExcel(id) {
    await runTask('export-extrato', async () => {
        const extrato = state.extratos.find(item => item.id === id);
        if (!extrato) return;
        const parts = extrato.period.split('/').map(s => s.trim());
        const monthIndex = MONTHS_PT.indexOf(parts[0]);
        const yearStr = parts[1] || '';
        const rows = [['Data', 'Descrição', 'Categoria', 'Banco', 'Tipo', 'Valor (R$)']];
        state.transactions.forEach(t => {
            const d = new Date(t.date + 'T00:00:00');
            const sameBank = !extrato.bank || extrato.bank.toLowerCase() === 'geral' || t.bank === extrato.bank.toLowerCase();
            if (sameBank && monthIndex >= 0 && d.getMonth() === monthIndex && d.getFullYear().toString() === yearStr) {
                rows.push([formatDate(t.date), t.desc, t.category || 'Geral', t.bank.toUpperCase(), t.type, Number(t.amount)]);
            }
        });
        if (rows.length === 1) rows.push([`Nenhuma movimentação encontrada para ${extrato.period}.`, '', '', '', '', '']);
        await exportXlsxServer(`${extrato.name.replace(/\.[^/.]+$/, '')}.xlsx`, [{
            name: 'Extrato', rows, widths: [14, 34, 18, 16, 12, 16], moneyCols: [5], filter: true
        }]);
        toast('Planilha do extrato exportada!');
    });
}

async function exportAllExtratosExcel() {
    await runTask('export-all-extratos', async () => {
        const rows = [['Mês / Ano', 'Banco', 'Nome do Arquivo', 'Data de Envio']];
        state.extratos.forEach(e => rows.push([e.period, e.bank.toUpperCase(), e.name, e.date]));
        if (rows.length === 1) rows.push(['Nenhum extrato anexado.', '', '', '']);
        await exportXlsxServer('Lista_de_Extratos.xlsx', [{ name: 'Extratos', rows, widths: [20, 18, 36, 18], filter: true }]);
        toast('Lista de extratos exportada em Excel!');
    });
}
