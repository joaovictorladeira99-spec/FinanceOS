function applyProfile() {
    document.getElementById('sidebar-username').textContent = state.profile.name || 'Usuário';
    document.getElementById('sidebar-userrole').textContent = state.profile.role || 'Conta Premium';
    document.getElementById('sidebar-avatar').textContent = getInitials(state.profile.name);
    document.body.classList.toggle('dark-mode', !!state.profile.darkMode);
    renderTrialNotice();
    renderSubscriptionPanel();
}

function fmtDateIso(iso) {
    if (!iso) return '-';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '-' : d.toLocaleDateString('pt-BR');
}

function renderTrialNotice() {
    const el = document.getElementById('trial-notice');
    if (!el) return;
    const p = state.profile || {};
    if (p.isOwner) { el.style.display = 'none'; return; }
    if (p.subscriptionStatus === 'trial' && p.hasAccess) {
        const d = p.accessDaysLeft;
        el.innerHTML = `<strong><i class="fa-solid fa-gift"></i> Teste grátis</strong><span>${d} ${d === 1 ? 'dia restante' : 'dias restantes'}</span><a href="/assinatura">Assinar agora</a>`;
        el.style.display = 'flex';
    } else if (p.subscriptionStatus === 'canceled' && p.hasAccess) {
        el.innerHTML = `<strong><i class="fa-solid fa-circle-info"></i> Assinatura cancelada</strong><span>Acesso até ${esc(fmtDateIso(p.subscriptionExpiresAt))}</span><a href="/assinatura">Reativar</a>`;
        el.style.display = 'flex';
    } else {
        el.style.display = 'none';
    }
}

function renderSubscriptionPanel() {
    const box = document.getElementById('subscription-box');
    const actions = document.getElementById('subscription-actions');
    if (!box || !actions) return;
    const p = state.profile || {};
    const until = esc(fmtDateIso(p.subscriptionExpiresAt));
    let html = '';
    let btns = '';
    if (p.isOwner) {
        html = '<span class="sub-badge ok">Conta do dono</span><p>Acesso vitalício ao sistema e ao Painel do Dono.</p>';
        btns = '<a class="btn-secondary" href="/admin" style="justify-content:center; text-decoration:none;">Abrir Painel do Dono</a>';
    } else if (p.subscriptionStatus === 'trial' && p.hasAccess) {
        html = `<span class="sub-badge warn">Teste grátis</span><p>Restam <strong>${p.accessDaysLeft}</strong> dia(s). O teste termina em <strong>${until}</strong>. Não há cobrança automática.</p>`;
        btns = '<a class="btn-primary" href="/assinatura" style="justify-content:center; text-decoration:none;">Assinar agora</a>';
    } else if (p.subscriptionStatus === 'active' && p.hasAccess) {
        html = `<span class="sub-badge ok">Assinatura ativa</span><p>Acesso garantido até <strong>${until}</strong> (renovação automática mensal).</p>`;
        btns = '<button type="button" class="btn-secondary" style="justify-content:center;" onclick="cancelMySubscription()">Cancelar renovação</button>';
    } else if (p.subscriptionStatus === 'canceled' && p.hasAccess) {
        html = `<span class="sub-badge warn">Cancelada</span><p>Você não será mais cobrado. O acesso continua até <strong>${until}</strong>.</p>`;
        btns = '<a class="btn-primary" href="/assinatura" style="justify-content:center; text-decoration:none;">Reativar assinatura</a>';
    } else if (p.hasAccess) {
        html = '<span class="sub-badge ok">Acesso liberado</span><p>Seu acesso está ativo.</p>';
    } else {
        html = '<span class="sub-badge bad">Sem assinatura ativa</span><p>Assine para continuar usando o sistema.</p>';
        btns = '<a class="btn-primary" href="/assinatura" style="justify-content:center; text-decoration:none;">Assinar agora</a>';
    }
    box.innerHTML = html;
    actions.innerHTML = btns;
}

async function cancelMySubscription() {
    if (!confirm('Cancelar a renovação automática? Você continua com acesso até o fim do período já pago.')) return;
    await runTask('cancel-subscription', async () => {
        await apiRequest('billing/cancel', {}, 'POST');
        await refreshWorkspace();
        toast('Renovação cancelada. Seu acesso segue até o fim do período pago.', 'warn');
    });
}

function toggleDeleteAccountBox() {
    const box = document.getElementById('delete-account-box');
    box.style.display = box.style.display === 'none' ? 'flex' : 'none';
    const input = document.getElementById('delete-account-password');
    if (input) input.value = '';
}

async function confirmDeleteAccount() {
    const password = document.getElementById('delete-account-password').value;
    if (!password) { toast('Digite sua senha para confirmar.', 'warn'); return; }
    if (!confirm('ATENÇÃO: sua conta e todos os seus dados serão apagados para sempre. Deseja continuar?')) return;
    await runTask('delete-account', async () => {
        await apiRequest('account/delete', { password }, 'POST');
        closeAccountModal();
        state.planner = null;
        state.plannerChatInitialized = false;
        setAuthMode('login');
        showAuthScreen();
        toast('Conta excluída definitivamente.', 'warn');
    });
}

function openAccountModal(tab) {
    document.getElementById('profile-name-input').value = state.profile.name || '';
    document.getElementById('profile-role-input').value = state.profile.role || 'Conta Premium';
    document.getElementById('profile-email-input').value = state.profile.email || '';
    document.getElementById('config-dark-mode').checked = !!state.profile.darkMode;
    document.getElementById('account-avatar-preview').textContent = getInitials(state.profile.name);
    document.getElementById('profile-current-password').value = '';
    document.getElementById('profile-new-password').value = '';
    switchAccountTab(tab || 'perfil');
    document.getElementById('modal-account').classList.add('active');
}

function closeAccountModal() { document.getElementById('modal-account').classList.remove('active'); }

function switchAccountTab(tab) {
    document.querySelectorAll('.account-panel').forEach(p => p.classList.remove('active'));
    document.querySelectorAll('.account-tab-btn').forEach(b => b.classList.remove('active'));
    document.getElementById('account-panel-' + tab).classList.add('active');
    document.getElementById('account-tab-btn-' + tab).classList.add('active');
}

async function saveProfile() {
    await runTask('save-profile', async () => {
        const res = await apiRequest('profile', {
            name: document.getElementById('profile-name-input').value.trim(),
            role: document.getElementById('profile-role-input').value,
            email: document.getElementById('profile-email-input').value.trim(),
            darkMode: document.getElementById('config-dark-mode').checked
        }, 'PUT');
        state.profile = res.profile;
        applyProfile();
        populateWelcomeScreen();
        document.getElementById('account-avatar-preview').textContent = getInitials(state.profile.name);
        toast('Perfil salvo com sucesso!');
    });
}

async function changePassword() {
    await runTask('change-password', async () => {
        const currentPassword = document.getElementById('profile-current-password').value;
        const newPassword = document.getElementById('profile-new-password').value;
        await apiRequest('password', { currentPassword, newPassword }, 'POST');
        document.getElementById('profile-current-password').value = '';
        document.getElementById('profile-new-password').value = '';
        toast('Senha atualizada com sucesso!');
    });
}

async function toggleDarkMode(checked) {
    state.profile.darkMode = checked;
    applyProfile();
    if (typeof renderPlanner === 'function') renderPlanner();
    await runTask('toggle-dark', async () => {
        const res = await apiRequest('profile', { darkMode: checked }, 'PUT');
        state.profile = res.profile;
        applyProfile();
        if (typeof renderPlanner === 'function') renderPlanner();
    });
}

async function exportBackupJSON() {
    await runTask('export-json', async () => {
        const data = await apiRequest('backup/json', null, 'GET');
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `FinanceOS_Backup_${new Date().toISOString().split('T')[0]}.json`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast('Backup JSON exportado!');
    });
}

function importBackupJSON(input) {
    if (!input.files || !input.files[0]) return;
    const reader = new FileReader();
    reader.onload = async function (e) {
        await runTask('import-json', async () => {
            let parsed;
            try { parsed = JSON.parse(e.target.result); } catch (_) { throw new Error('Arquivo JSON inválido.'); }
            if (!confirm('A restauração substituirá seus bancos, categorias, metas e lançamentos atuais pelos dados do backup. Continuar?')) return;
            const res = await apiRequest('backup/restore', { backup: parsed }, 'POST');
            await refreshWorkspace();
            toast(`Backup restaurado! (${res.counts.transactions} lançamentos importados)`);
        });
        input.value = '';
    };
    reader.readAsText(input.files[0]);
}

function downloadSqliteBackup() { window.location.href = '/api/backup.db'; }

async function resetAllData() {
    if (!confirm('ATENÇÃO: isso apaga TODOS os seus lançamentos, metas, orçamentos e planejamento e carrega dados de exemplo no lugar. Deseja continuar?')) return;
    await runTask('reset-data', async () => {
        await apiRequest('reset', {}, 'POST');
        await refreshWorkspace();
        closeAccountModal();
        toast('Dados substituídos pelo exemplo de demonstração.', 'warn');
    });
}
