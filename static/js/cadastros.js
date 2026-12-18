async function submitBankForm(e) {
    e.preventDefault();
    await runTask('add-bank', async () => {
        const input = document.getElementById('new-bank-input');
        const name = input.value.trim();
        if (!name) return;
        await apiRequest('banks', { name }, 'POST');
        input.value = '';
        await refreshWorkspace();
        toast(`Banco "${name.toUpperCase()}" cadastrado!`);
    });
}

async function removeBank(id, name) {
    if (!confirm(`Deseja remover o banco ${name.toUpperCase()} e todos os seus lançamentos?`)) return;
    await runTask('del-bank', async () => {
        await apiRequest(`banks/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast(`Banco ${name.toUpperCase()} removido.`);
    });
}

async function submitCategoryForm(e) {
    e.preventDefault();
    await runTask('add-cat', async () => {
        const input = document.getElementById('new-category-input');
        const name = input.value.trim();
        if (!name) return;
        await apiRequest('categories', { name }, 'POST');
        input.value = '';
        await refreshWorkspace();
        toast(`Categoria "${name}" criada!`);
    });
}

async function removeCategory(id) {
    await runTask('del-cat', async () => {
        await apiRequest(`categories/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Categoria removida.');
    });
}

async function submitRuleForm(e) {
    e.preventDefault();
    await runTask('add-rule', async () => {
        const kwInput = document.getElementById('new-rule-keyword');
        const catSelect = document.getElementById('new-rule-category');
        const keyword = kwInput.value.trim();
        const category = catSelect.value;
        if (!keyword || !category) return;
        await apiRequest('rules', { keyword, category }, 'POST');
        kwInput.value = '';
        await refreshWorkspace();
        toast(`Regra "${keyword}" → ${category} salva!`);
    });
}

async function removeRule(id) {
    await runTask('del-rule', async () => {
        await apiRequest(`rules/${id}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Regra removida.');
    });
}

function renderCadastrosLists() {
    const bList = document.getElementById('banks-list');
    bList.innerHTML = state.banks.length === 0
        ? `<p style="color:var(--text-muted); font-size:13px;">Nenhum banco cadastrado.</p>`
        : state.banks.map(b => `
            <li class="cadastro-list-item">
                <span class="item-info"><span class="item-icon"><i class="fa-solid fa-building-columns"></i></span> ${esc(b.name.toUpperCase())}</span>
                ${state.banks.length > 1 ? `<button class="action-btn delete" onclick="removeBank(${b.id}, '${esc(b.name)}')"><i class="fa-solid fa-trash"></i></button>` : ''}
            </li>`).join('');

    const cList = document.getElementById('categories-list');
    cList.innerHTML = state.categories.length === 0
        ? `<p style="color:var(--text-muted); font-size:13px;">Nenhuma categoria cadastrada.</p>`
        : state.categories.map(c => `
            <li class="cadastro-list-item">
                <span class="item-info"><span class="item-icon"><i class="fa-solid fa-tag"></i></span> ${esc(c.name)}</span>
                ${state.categories.length > 1 ? `<button class="action-btn delete" onclick="removeCategory(${c.id})"><i class="fa-solid fa-trash"></i></button>` : ''}
            </li>`).join('');

    const rList = document.getElementById('rules-list');
    if (rList) {
        rList.innerHTML = state.rules.length === 0
            ? `<p style="color:var(--text-muted); font-size:13px;">Nenhuma regra cadastrada.</p>`
            : state.rules.map(r => `
                <li class="cadastro-list-item">
                    <span class="item-info"><span class="item-icon"><i class="fa-solid fa-wand-magic-sparkles"></i></span><span><strong>${esc(r.keyword)}</strong> → ${esc(r.category)}</span></span>
                    <button class="action-btn delete" onclick="removeRule(${r.id})"><i class="fa-solid fa-trash"></i></button>
                </li>`).join('');
    }
}
