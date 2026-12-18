function openGoalModal(goalId) {
    document.getElementById('goal-form').reset();
    document.getElementById('goal-edit-id').value = '';
    if (goalId !== undefined) {
        const g = state.goals.find(item => item.id === goalId);
        if (g) {
            document.getElementById('modal-goal-title').textContent = 'Editar Meta / Caixinha';
            document.getElementById('goal-edit-id').value = g.id;
            document.getElementById('goal-title').value = g.title;
            document.getElementById('goal-target').value = g.target;
            document.getElementById('goal-current').value = g.current;
        }
    } else {
        document.getElementById('modal-goal-title').textContent = 'Nova Meta / Caixinha';
    }
    document.getElementById('modal-goal').classList.add('active');
}

function closeGoalModal() { document.getElementById('modal-goal').classList.remove('active'); }

async function submitGoalForm(e) {
    e.preventDefault();
    await runTask('save-goal', async () => {
        const editId = document.getElementById('goal-edit-id').value;
        const payload = {
            title: document.getElementById('goal-title').value,
            target: document.getElementById('goal-target').value,
            current: document.getElementById('goal-current').value
        };
        if (editId) {
            await apiRequest(`goals/${editId}`, payload, 'PUT');
            toast('Meta atualizada!');
        } else {
            await apiRequest('goals', payload, 'POST');
            toast('Nova meta criada!');
        }
        closeGoalModal();
        await refreshWorkspace();
    });
}

async function updateGoalCurrent(goalId) {
    await runTask('update-goal-current', async () => {
        const newValue = parseFloat(document.getElementById(`goal-update-input-${goalId}`).value);
        if (Number.isNaN(newValue) || newValue < 0) throw new Error('Informe um valor válido.');
        await apiRequest(`goals/${goalId}`, { current: newValue }, 'PUT');
        await refreshWorkspace();
        toast('Progresso da caixinha atualizado!');
    });
}

async function deleteGoal(goalId) {
    if (!confirm('Deseja excluir esta caixinha/meta?')) return;
    await runTask('delete-goal', async () => {
        await apiRequest(`goals/${goalId}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Meta excluída.');
    });
}

function renderGoals() {
    const container = document.getElementById('goals-container');
    container.innerHTML = '';
    if (state.goals.length === 0) {
        container.innerHTML = `<p style="color:var(--text-muted);">Nenhuma caixinha cadastrada.</p>`;
        return;
    }
    state.goals.forEach(g => {
        const pct = g.target > 0 ? Math.min(Math.round((g.current / g.target) * 100), 100) : 0;
        const div = document.createElement('div');
        div.className = 'goal-card';
        div.innerHTML = `
            <div class="goal-header">
                <h4>${esc(g.title)}</h4>
                <div>
                    <button class="action-btn edit" title="Editar" onclick="openGoalModal(${g.id})"><i class="fa-solid fa-pen"></i></button>
                    <button class="action-btn delete" title="Excluir" onclick="deleteGoal(${g.id})"><i class="fa-solid fa-trash"></i></button>
                </div>
            </div>
            <div style="font-size: 20px; font-weight:800; color:var(--primary);">${esc(formatCurrency(g.current))} / ${esc(formatCurrency(g.target))}</div>
            <div>
                <div style="display:flex; justify-content:space-between; font-size:12px; font-weight:700; color:var(--text-muted);"><span>Progresso</span><span>${pct}%</span></div>
                <div class="progress-bar-bg"><div class="progress-bar-fill" style="width: ${pct}%;"></div></div>
            </div>
            <div class="goal-update-row">
                <label>Valor Atual</label>
                <input type="number" step="0.01" min="0" id="goal-update-input-${g.id}" value="${g.current}">
                <button type="button" title="Atualizar valor atual" onclick="updateGoalCurrent(${g.id})"><i class="fa-solid fa-check"></i></button>
            </div>
        `;
        container.appendChild(div);
    });
}
