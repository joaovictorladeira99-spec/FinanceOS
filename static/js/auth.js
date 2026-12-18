const AUTH_MODES = {
    login:  { title: 'Entrar na sua conta', submit: 'Entrar', toggleText: 'Ainda não tem conta?', toggleLink: 'Criar conta' },
    signup: { title: 'Criar sua conta', submit: 'Criar conta', toggleText: 'Já tem conta?', toggleLink: 'Entrar' },
    forgot: { title: 'Recuperar senha', submit: 'Enviar link de recuperação', toggleText: 'Lembrou a senha?', toggleLink: 'Voltar ao login' },
    reset:  { title: 'Definir nova senha', submit: 'Salvar nova senha', toggleText: '', toggleLink: 'Voltar ao login' }
};

let pendingResetToken = '';

function setAuthMode(mode) {
    state.authMode = mode;
    const cfg = AUTH_MODES[mode];
    const show = (id, on) => { const el = document.getElementById(id); if (el) el.style.display = on ? '' : 'none'; };
    document.getElementById('auth-title').textContent = cfg.title;
    document.getElementById('auth-submit-btn').textContent = cfg.submit;
    document.getElementById('auth-toggle-text').textContent = cfg.toggleText;
    document.getElementById('auth-toggle-link').textContent = cfg.toggleLink;
    document.getElementById('auth-password-label').textContent = mode === 'reset' ? 'Nova senha' : 'Senha';
    document.getElementById('auth-password').autocomplete = mode === 'login' ? 'current-password' : 'new-password';
    document.getElementById('auth-subtitle').textContent = mode === 'forgot'
        ? 'Informe seu e-mail e enviaremos um link para criar uma nova senha.'
        : mode === 'reset'
            ? 'Escolha uma nova senha com no mínimo 8 caracteres.'
            : 'Controle financeiro completo com planejamento inteligente para alcançar seus objetivos.';
    show('auth-name-wrap', mode === 'signup');
    show('auth-email-wrap', mode !== 'reset');
    show('auth-password-wrap', mode !== 'forgot');
    show('auth-terms-wrap', mode === 'signup');
    show('auth-forgot-wrap', mode === 'login');
    clearAuthMessages();
}

function toggleAuthMode() {
    setAuthMode(state.authMode === 'login' ? 'signup' : 'login');
}

function clearAuthMessages() {
    document.getElementById('auth-error').style.display = 'none';
    document.getElementById('auth-info').style.display = 'none';
}

function showAuthError(message) {
    const info = document.getElementById('auth-info');
    if (info) info.style.display = 'none';
    const el = document.getElementById('auth-error');
    el.textContent = message;
    el.style.display = 'block';
}

function showAuthInfo(message) {
    document.getElementById('auth-error').style.display = 'none';
    const el = document.getElementById('auth-info');
    el.textContent = message;
    el.style.display = 'block';
}

function showAuthScreen() {
    document.getElementById('app-shell').style.display = 'none';
    document.getElementById('auth-screen').style.display = 'flex';
}

function showAppShell() {
    document.getElementById('auth-screen').style.display = 'none';
    document.getElementById('app-shell').style.display = 'flex';
    updateModeBadge();
}

function updateModeBadge() {
    const badge = document.getElementById('sync-mode-badge');
    const sqliteWrap = document.getElementById('sqlite-backup-wrap');
    if (badge) {
        badge.innerHTML = state.mode === 'neon'
            ? '<i class="fa-solid fa-cloud"></i> Nuvem segura'
            : '<i class="fa-solid fa-database"></i> Dados locais';
    }
    if (sqliteWrap) {
        sqliteWrap.style.display = state.mode === 'neon' ? 'none' : 'flex';
    }
}

async function handleAuthSubmit() {
    const mode = state.authMode;
    const email = document.getElementById('auth-email').value.trim();
    const password = document.getElementById('auth-password').value;
    const name = document.getElementById('auth-name').value.trim();
    const cfg = AUTH_MODES[mode];

    if (mode === 'forgot') {
        if (!email) { showAuthError('Informe o e-mail da sua conta.'); return; }
    } else if (mode === 'reset') {
        if (password.length < 8) { showAuthError('A nova senha deve ter ao menos 8 caracteres.'); return; }
    } else if (!email || !password) {
        showAuthError('Preencha e-mail e senha.');
        return;
    }
    if (mode === 'signup') {
        if (password.length < 8) { showAuthError('A senha deve ter ao menos 8 caracteres.'); return; }
        if (!document.getElementById('auth-terms').checked) {
            showAuthError('Para criar a conta, aceite os Termos de Uso e a Política de Privacidade.');
            return;
        }
    }

    const btn = document.getElementById('auth-submit-btn');
    btn.disabled = true;
    btn.textContent = 'Aguarde...';
    clearAuthMessages();

    try {
        if (mode === 'forgot') {
            const res = await apiRequest('password/forgot', { email }, 'POST');
            showAuthInfo(res.message || 'Se o e-mail estiver cadastrado, enviamos um link de recuperação.');
        } else if (mode === 'reset') {
            const res = await apiRequest('password/reset', { token: pendingResetToken, newPassword: password }, 'POST');
            pendingResetToken = '';
            document.getElementById('auth-password').value = '';
            setAuthMode('login');
            showAuthInfo(res.message || 'Senha redefinida! Entre com a nova senha.');
        } else {
            const payload = mode === 'signup'
                ? { name, email, password, acceptTerms: true }
                : { email, password };
            const res = await apiRequest(mode, payload, 'POST');
            state.mode = res.mode || state.mode;
            state.plannerChatInitialized = false;
            await refreshWorkspace();
            showAppShell();
            toast(mode === 'signup' ? 'Conta criada! Aproveite seu período de teste.' : 'Login realizado com sucesso!');
        }
    } catch (err) {
        showAuthError(err.message || 'Não foi possível continuar.');
    } finally {
        btn.disabled = false;
        btn.textContent = AUTH_MODES[state.authMode].submit;
    }
}

async function handleLogout() {
    await runTask('logout', async () => {
        await apiRequest('logout', {}, 'POST');
        state.plannerChatInitialized = false;
        state.planner = null;
        const chatBox = document.getElementById('planner-chat-messages');
        if (chatBox) chatBox.innerHTML = '';
        closeAccountModal();
        setAuthMode('login');
        showAuthScreen();
        toast('Você saiu da sua conta.', 'warn');
    });
}

async function boot() {
    setAuthMode('login');
    const params = new URLSearchParams(window.location.search);
    const resetToken = params.get('reset');
    if (resetToken) {
        pendingResetToken = resetToken;
        window.history.replaceState({}, document.title, window.location.pathname);
    }
    try {
        const info = await apiRequest('session', null, 'GET');
        state.mode = info.mode || 'sqlite';
        updateModeBadge();
        if (resetToken) {
            setAuthMode('reset');
            showAuthScreen();
        } else if (info.user) {
            await refreshWorkspace();
            showAppShell();
        } else {
            showAuthScreen();
        }
    } catch (err) {
        showAuthScreen();
        showAuthError(err.message || 'Falha ao conectar com o servidor.');
    }
}
