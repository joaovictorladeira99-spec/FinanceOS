const MONTHS_PT = [
    'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
    'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'
];

const state = {
    csrf: '',
    mode: 'sqlite',
    profile: { id: null, name: 'Usuário', role: 'Conta Premium', email: '', darkMode: false },
    banks: [],
    categories: [],
    rules: [],
    budgets: {},
    budgetsList: [],
    goals: [],
    planner: null,
    transactions: [],
    extratos: [],
    activeBankTab: '',
    hideValues: false,
    authMode: 'login',
    circleChartInstance: null,
    flowChartInstance: null,
    plannerChartInstance: null,
    plannerChatInitialized: false
};
