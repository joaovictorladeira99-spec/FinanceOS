function initPlannerBindings() {
    const settingsForm = document.getElementById('form-planner-settings');
    if (settingsForm) settingsForm.addEventListener('submit', submitPlannerSettings);

    const taskForm = document.getElementById('form-plan-task');
    if (taskForm) taskForm.addEventListener('submit', submitPlanTask);

    const chatForm = document.getElementById('form-planner-chat');
    if (chatForm) chatForm.addEventListener('submit', submitPlannerChat);
}

function setYieldPreset(val) {
    const input = document.getElementById('plan-yield-input');
    if (input) input.value = val;
}

function fillSuggestedSavings() {
    const analysis = state.planner && state.planner.analysis;
    if (!analysis) return;
    const surplus = Math.max(0, Number(analysis.metrics.avgSurplus) || 0);
    const input = document.getElementById('plan-savings-input');
    if (input) {
        input.value = surplus.toFixed(2);
        toast(surplus > 0
            ? `Aporte preenchido com sua sobra média (${formatCurrency(surplus)}). Clique em Salvar.`
            : 'Sua sobra média atual é R$ 0,00. Informe manualmente o valor que deseja poupar.', surplus > 0 ? 'success' : 'warn');
    }
}

function formatAiMessageHtml(rawText) {
    let safe = esc(rawText || '');
    safe = safe.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/\*(.+?)\*/g, '<em>$1</em>');
    safe = safe.replace(/\n/g, '<br>');
    return safe;
}

function renderPlanner() {
    const planner = state.planner;
    if (!planner || !planner.analysis) return;

    const { settings, tasks, analysis, aiProvider } = planner;
    const m = analysis.metrics;

    // 1. KPIs
    const scoreEl = document.getElementById('plan-kpi-score');
    if (!scoreEl) return;
    scoreEl.textContent = `${m.healthScore}/100`;

    const healthLabel = document.getElementById('plan-kpi-health-label');
    healthLabel.textContent = m.healthLabel;
    healthLabel.className = 'trend ' + (m.healthScore >= 60 ? 'up' : 'down');

    const healthIcon = document.getElementById('plan-kpi-health-icon');
    healthIcon.className = `card-icon bg-${m.healthTone || 'indigo'}`;

    document.getElementById('plan-kpi-savings').textContent = formatCurrency(m.plannedSavings);
    const rateEl = document.getElementById('plan-kpi-rate');
    rateEl.textContent = `${m.savingsRate}% da renda`;
    rateEl.className = 'trend ' + (m.savingsRate >= 15 ? 'up' : 'down');

    document.getElementById('plan-kpi-remaining').textContent = formatCurrency(m.totalRemaining);
    document.getElementById('plan-kpi-overall-pct').textContent = `${m.overallPct}% concluído`;

    const etaEl = document.getElementById('plan-kpi-eta');
    const boostEl = document.getElementById('plan-kpi-boost');
    if (m.totalTarget <= 0) {
        etaEl.textContent = 'Sem metas';
        boostEl.textContent = 'Crie uma meta';
        boostEl.className = 'trend up';
    } else if (m.totalRemaining <= 0) {
        etaEl.textContent = 'Concluído!';
        boostEl.textContent = '100% atingido';
        boostEl.className = 'trend up';
    } else if (m.baseTotalMonths !== null && m.baseTotalMonths !== undefined) {
        etaEl.textContent = `${m.baseTotalMonths} meses`;
        if (m.monthsSaved > 0) {
            boostEl.textContent = `IA economiza ${m.monthsSaved} ${m.monthsSaved === 1 ? 'mês' : 'meses'} (${m.boostedCompletionLabel})`;
            boostEl.className = 'trend up';
        } else {
            boostEl.textContent = `Previsto: ${m.baseCompletionLabel}`;
            boostEl.className = 'trend up';
        }
    } else {
        etaEl.textContent = 'Sem aporte';
        boostEl.textContent = 'Defina um aporte mensal';
        boostEl.className = 'trend down';
    }

    // 2. AI Banner
    const providerBadge = document.getElementById('plan-ai-provider-badge');
    const provider = aiProvider || analysis.aiProvider || { label: 'IA Financeira Local', external: false };
    providerBadge.innerHTML = `<i class="fa-solid ${provider.external ? 'fa-sparkles' : 'fa-microchip'}"></i> ${esc(provider.label)}`;
    document.getElementById('plan-ai-diagnosis').textContent = state.hideValues
        ? 'Diagnóstico oculto no modo privacidade. Clique no ícone do olho no topo para visualizar valores.'
        : analysis.diagnosis;

    // 3. Settings form values
    document.getElementById('plan-income-input').value = settings.monthlyIncome || 0;
    document.getElementById('plan-savings-input').value = settings.monthlySavingsTarget || 0;
    document.getElementById('plan-yield-input').value = settings.expectedAnnualYield ?? 10;
    document.getElementById('plan-strategy-input').value = settings.strategy || 'balanced';
    document.getElementById('plan-horizon-input').value = String(settings.horizonMonths || 24);

    // 4. Regra 50/30/20
    const r = m.rule503020 || { essentialPct: 0, lifestylePct: 0, savingsPct: 0 };
    const totalPct = Math.max(100, r.essentialPct + r.lifestylePct + r.savingsPct);
    document.getElementById('rule-bar-essential').style.width = `${Math.min(100, (r.essentialPct / totalPct) * 100)}%`;
    document.getElementById('rule-bar-lifestyle').style.width = `${Math.min(100, (r.lifestylePct / totalPct) * 100)}%`;
    document.getElementById('rule-bar-savings').style.width = `${Math.min(100, (r.savingsPct / totalPct) * 100)}%`;
    document.getElementById('rule-val-essential').textContent = `${r.essentialPct}%`;
    document.getElementById('rule-val-lifestyle').textContent = `${r.lifestylePct}%`;
    document.getElementById('rule-val-savings').textContent = `${r.savingsPct}%`;
    document.getElementById('plan-rule-summary').textContent = r.savingsPct >= 20
        ? 'Excelente equilíbrio!'
        : (m.effectiveIncome > 0 ? 'Busque 20%+ em poupança' : 'Sem renda cadastrada');

    // 5. Projection Chart & Goals Table & Tasks
    renderPlannerProjectionChart(analysis);
    renderPlannerGoals(analysis.goals || [], settings.strategy);
    renderPlanTasks(tasks || []);
    ensureInitialPlannerChat(analysis);
}

function renderPlannerProjectionChart(analysis) {
    if (typeof Chart === 'undefined') return;
    const canvas = document.getElementById('plannerProjectionChart');
    if (!canvas) return;
    const proj = analysis.projection;
    const m = analysis.metrics;

    const caption = document.getElementById('plan-projection-caption');
    if (caption) {
        if (m.monthsSaved > 0) {
            caption.textContent = `Ritmo atual (${formatCurrency(m.plannedSavings)}/mês) vs Cenário IA (${formatCurrency(m.boostedSavings)}/mês — ${m.monthsSaved} meses mais rápido).`;
        } else {
            caption.textContent = `Evolução acumulada com aporte de ${formatCurrency(m.plannedSavings)}/mês e juros compostos.`;
        }
    }

    if (state.plannerChartInstance) state.plannerChartInstance.destroy();
    const ctx = canvas.getContext('2d');
    const isDark = document.body.classList.contains('dark-mode');
    const textColor = isDark ? '#94a3b8' : '#64748b';

    state.plannerChartInstance = new Chart(ctx, {
        type: 'line',
        data: {
            labels: proj.labels,
            datasets: [
                {
                    label: 'Plano Atual (R$)',
                    data: proj.currentPlan,
                    borderColor: '#6366f1',
                    backgroundColor: 'rgba(99, 102, 241, 0.14)',
                    fill: true,
                    tension: 0.35,
                    borderWidth: 3,
                    pointRadius: 0,
                    pointHoverRadius: 5
                },
                {
                    label: 'Cenário Otimizado IA (R$)',
                    data: proj.optimizedPlan,
                    borderColor: '#10b981',
                    backgroundColor: 'transparent',
                    borderDash: [6, 4],
                    tension: 0.35,
                    borderWidth: 2.5,
                    pointRadius: 0,
                    pointHoverRadius: 5
                },
                {
                    label: 'Total das Metas (R$)',
                    data: proj.targetLine,
                    borderColor: '#f59e0b',
                    backgroundColor: 'transparent',
                    borderDash: [3, 3],
                    borderWidth: 2,
                    pointRadius: 0
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: {
                    position: 'top',
                    labels: { boxWidth: 12, color: textColor, font: { family: 'Plus Jakarta Sans', size: 12 } }
                },
                tooltip: {
                    callbacks: {
                        label: (item) => `${item.dataset.label}: ${formatCurrency(item.parsed.y)}`
                    }
                }
            },
            scales: {
                y: {
                    grid: { color: 'rgba(148, 163, 184, 0.15)' },
                    ticks: {
                        color: textColor,
                        font: { family: 'Plus Jakarta Sans', size: 11 },
                        callback: (val) => state.hideValues ? 'R$ **' : `R$ ${Number(val).toLocaleString('pt-BR')}`
                    }
                },
                x: {
                    grid: { display: false },
                    ticks: { color: textColor, maxTicksLimit: 8, font: { family: 'Plus Jakarta Sans', size: 11 } }
                }
            }
        }
    });
}

function renderPlannerGoals(goals, strategy) {
    const tbody = document.getElementById('planner-goals-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (!goals.length) {
        tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:var(--text-muted); padding:28px;">
            Nenhuma meta cadastrada ainda. Clique em <strong>+ Nova Meta</strong> acima para começar seu planejamento.
        </td></tr>`;
        return;
    }

    const isCustom = strategy === 'custom';
    goals.forEach(g => {
        const tr = document.createElement('tr');
        const allocCell = isCustom
            ? `<input type="number" step="0.01" min="0" class="filter-input planner-inline-num" value="${Number(g.customAllocation || g.monthlyAllocation || 0).toFixed(2)}" onchange="updatePlannerGoal(${g.id}, { monthlyAllocation: this.value })">`
            : `<strong>${esc(formatCurrency(g.monthlyAllocation))}</strong>`
              + (g.requiredMonthly && g.requiredMonthly > g.monthlyAllocation + 1
                    ? `<div class="planner-req-hint">Necessário: ${esc(formatCurrency(g.requiredMonthly))}/mês</div>`
                    : '');

        const etaText = g.remaining <= 0
            ? '<strong>Atingida!</strong>'
            : (g.estimatedMonths !== null
                ? `<strong>${esc(g.estimatedDateLabel)}</strong><div class="planner-req-hint">${g.estimatedMonths} ${g.estimatedMonths === 1 ? 'mês' : 'meses'}</div>`
                : '<span style="color:var(--text-muted);">Sem previsão</span>');

        tr.innerHTML = `
            <td>
                <div style="font-weight:700; color:var(--text-main);">${esc(g.title)}</div>
                <div class="planner-req-hint">${esc(formatCurrency(g.current))} de ${esc(formatCurrency(g.target))}</div>
            </td>
            <td style="min-width:130px;">
                <div style="display:flex; justify-content:space-between; font-size:12px; font-weight:700;">
                    <span>${g.pct}%</span>
                    <span style="color:var(--text-muted);">falta ${esc(formatCurrency(g.remaining))}</span>
                </div>
                <div class="progress-bar-bg"><div class="progress-bar-fill" style="width:${g.pct}%;"></div></div>
            </td>
            <td>
                <select class="select-sm" onchange="updatePlannerGoal(${g.id}, { priority: this.value })">
                    <option value="1" ${g.priority === 1 ? 'selected' : ''}>Alta</option>
                    <option value="2" ${g.priority === 2 ? 'selected' : ''}>Média</option>
                    <option value="3" ${g.priority === 3 ? 'selected' : ''}>Baixa</option>
                </select>
            </td>
            <td>
                <input type="date" class="filter-input planner-inline-date" value="${esc(g.targetDate || '')}" onchange="updatePlannerGoal(${g.id}, { targetDate: this.value })">
            </td>
            <td>${allocCell}</td>
            <td>${etaText}</td>
            <td><span class="plan-status-badge status-${esc(g.status)}">${esc(g.statusLabel)}</span></td>
        `;
        tbody.appendChild(tr);
    });
}

function renderPlanTasks(tasks) {
    const list = document.getElementById('plan-tasks-list');
    const counter = document.getElementById('plan-tasks-counter');
    if (!list) return;

    const doneCount = tasks.filter(t => t.done).length;
    if (counter) counter.textContent = `${doneCount} de ${tasks.length} ações concluídas`;

    list.innerHTML = '';
    if (!tasks.length) {
        list.innerHTML = `<li class="plan-task-empty">
            Nenhuma ação no plano ainda. Clique em <strong>Gerar com IA</strong> para criar recomendações sob medida ou adicione manualmente acima.
        </li>`;
        return;
    }

    tasks.forEach(t => {
        const li = document.createElement('li');
        li.className = 'plan-task-item' + (t.done ? ' done' : '');
        li.innerHTML = `
            <label class="plan-task-check">
                <input type="checkbox" ${t.done ? 'checked' : ''} onchange="togglePlanTask(${t.id}, this.checked)">
                <span class="plan-task-title">${esc(t.title)}</span>
            </label>
            <div class="plan-task-meta">
                <span class="plan-task-cat">${esc(t.category)}</span>
                ${t.impact > 0 ? `<span class="plan-task-impact">+${esc(formatCurrency(t.impact))}/mês</span>` : ''}
                <button type="button" class="action-btn delete" title="Excluir ação" onclick="deletePlanTask(${t.id})" style="margin-right:0;">
                    <i class="fa-solid fa-trash"></i>
                </button>
            </div>
        `;
        list.appendChild(li);
    });
}

async function submitPlannerSettings(e) {
    e.preventDefault();
    await runTask('save-planner-settings', async () => {
        const payload = {
            monthlyIncome: document.getElementById('plan-income-input').value || 0,
            monthlySavingsTarget: document.getElementById('plan-savings-input').value || 0,
            expectedAnnualYield: document.getElementById('plan-yield-input').value || 0,
            strategy: document.getElementById('plan-strategy-input').value,
            horizonMonths: parseInt(document.getElementById('plan-horizon-input').value, 10) || 24
        };
        const res = await apiRequest('planner/settings', payload, 'PUT');
        if (res.planner) state.planner = res.planner;
        renderPlanner();
        toast('Estratégia salva e projeções atualizadas!');
    });
}

async function updatePlannerGoal(goalId, patch) {
    await runTask(`save-planner-goal-${goalId}`, async () => {
        const current = (state.planner && state.planner.goalPlans && state.planner.goalPlans[String(goalId)]) || {};
        const payload = {
            priority: patch.priority !== undefined ? parseInt(patch.priority, 10) : (current.priority || 2),
            targetDate: patch.targetDate !== undefined ? patch.targetDate : (current.targetDate || ''),
            monthlyAllocation: patch.monthlyAllocation !== undefined ? patch.monthlyAllocation : (current.monthlyAllocation || 0)
        };
        const res = await apiRequest(`planner/goals/${goalId}`, payload, 'PUT');
        if (res.planner) state.planner = res.planner;
        renderPlanner();
        toast('Meta atualizada no planejamento!');
    });
}

async function submitPlanTask(e) {
    e.preventDefault();
    await runTask('create-plan-task', async () => {
        const titleEl = document.getElementById('plan-task-title');
        const catEl = document.getElementById('plan-task-category');
        const impEl = document.getElementById('plan-task-impact');
        await apiRequest('planner/tasks', {
            title: titleEl.value,
            category: catEl.value,
            impact: impEl.value || 0
        }, 'POST');
        titleEl.value = '';
        impEl.value = '';
        await refreshWorkspace();
        toast('Ação adicionada ao plano!');
    });
}

async function togglePlanTask(taskId, done) {
    await runTask(`toggle-plan-task-${taskId}`, async () => {
        await apiRequest(`planner/tasks/${taskId}`, { done }, 'PUT');
        await refreshWorkspace();
    });
}

async function deletePlanTask(taskId) {
    await runTask(`delete-plan-task-${taskId}`, async () => {
        await apiRequest(`planner/tasks/${taskId}`, null, 'DELETE');
        await refreshWorkspace();
        toast('Ação removida.');
    });
}

async function generateAIPlan() {
    await runTask('generate-ai-plan', async () => {
        const btn = document.getElementById('btn-generate-ai-plan');
        const originalHtml = btn ? btn.innerHTML : '';
        if (btn) {
            btn.disabled = true;
            btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Analisando...';
        }
        try {
            const res = await apiRequest('planner/ai/generate', { replacePending: true }, 'POST');
            if (res.planner) state.planner = res.planner;
            renderPlanner();
            if (res.result && res.result.summary) {
                const diagEl = document.getElementById('plan-ai-diagnosis');
                if (diagEl && !state.hideValues) diagEl.textContent = res.result.summary;
                appendPlannerChatMessage('ai', `✨ **Novo Plano de Ação Gerado!**\n\n${res.result.summary}\n\nAdicionei **${res.result.generatedCount} ações práticas** ao seu checklist ao lado.`);
            }
            toast('Plano financeiro gerado pela IA com sucesso!');
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.innerHTML = originalHtml;
            }
        }
    });
}

function ensureInitialPlannerChat(analysis) {
    const box = document.getElementById('planner-chat-messages');
    if (!box || state.plannerChatInitialized) return;
    state.plannerChatInitialized = true;
    const m = analysis.metrics;
    const firstName = (state.profile.name || 'você').trim().split(/\s+/)[0];
    const intro = `Olá, **${firstName}**! Sou seu Consultor Financeiro IA.\n\n` +
        `Já analisei seus dados: sua saúde financeira está em **${m.healthScore}/100 (${m.healthLabel})**` +
        (m.totalRemaining > 0
            ? ` e faltam **${formatCurrency(m.totalRemaining)}** para concluir todas as suas metas.`
            : '.') +
        `\n\nClique em uma sugestão acima ou digite sua dúvida!`;
    appendPlannerChatMessage('ai', intro);
}

function appendPlannerChatMessage(sender, text, isLoading = false) {
    const box = document.getElementById('planner-chat-messages');
    if (!box) return null;
    const msg = document.createElement('div');
    msg.className = `planner-msg ${sender}` + (isLoading ? ' loading' : '');
    msg.innerHTML = isLoading
        ? '<i class="fa-solid fa-sparkles"></i> Analisando seus números...'
        : formatAiMessageHtml(text);
    box.appendChild(msg);
    box.scrollTop = box.scrollHeight;
    return msg;
}

function askPlannerQuick(question) {
    const input = document.getElementById('planner-chat-input');
    if (!input) return;
    input.value = question;
    submitPlannerChat(new Event('submit'));
}

async function submitPlannerChat(e) {
    if (e && e.preventDefault) e.preventDefault();
    const input = document.getElementById('planner-chat-input');
    const sendBtn = document.getElementById('planner-chat-send');
    if (!input) return;
    const message = input.value.trim();
    if (!message) return;

    input.value = '';
    appendPlannerChatMessage('user', message);
    const loadingEl = appendPlannerChatMessage('ai', '', true);
    if (sendBtn) sendBtn.disabled = true;

    try {
        const res = await apiRequest('planner/ai/chat', { message }, 'POST');
        if (loadingEl) loadingEl.remove();
        appendPlannerChatMessage('ai', res.reply || 'Não consegui gerar uma resposta agora.');
    } catch (err) {
        if (loadingEl) loadingEl.remove();
        appendPlannerChatMessage('ai', `⚠️ ${err.message || 'Erro ao consultar a IA.'}`);
    } finally {
        if (sendBtn) sendBtn.disabled = false;
        input.focus();
    }
}
