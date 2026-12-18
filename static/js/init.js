function renderAll() {
    applyProfile();
    populateYearFilter();
    populateCategoryFilter();
    populateModalOptions();
    renderDynamicBankTabs();
    renderCadastrosLists();
    renderBudgets();
    renderGoals();
    if (typeof renderPlanner === 'function') renderPlanner();
    renderExtratos();
    populateWelcomeScreen();
    updateDashboard();
    renderBankHistory();
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('transaction-form').addEventListener('submit', submitTransactionForm);
    document.getElementById('form-budget').addEventListener('submit', submitBudgetForm);
    document.getElementById('goal-form').addEventListener('submit', submitGoalForm);
    document.getElementById('form-add-bank').addEventListener('submit', submitBankForm);
    document.getElementById('form-add-category').addEventListener('submit', submitCategoryForm);
    document.getElementById('form-add-rule').addEventListener('submit', submitRuleForm);
    if (typeof initPlannerBindings === 'function') initPlannerBindings();
    document.getElementById('filter-month').value = String(new Date().getMonth());

    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') {
            closeModal();
            closeGoalModal();
            closeAccountModal();
            closeSidebar();
        }
    });
    boot();
});
