document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('dynamic-form');
    if (!form) return;

    function updateVisibility() {
        const questionsById = new Map();
        const visibility = new Map();
        const visiting = new Set();
        for (const question of form.querySelectorAll('[data-question-id]')) {
            const id = question.dataset.questionId;
            if (!questionsById.has(id)) questionsById.set(id, []);
            questionsById.get(id).push(question);
        }

        function isVisible(fieldset) {
            if (visibility.has(fieldset)) return visibility.get(fieldset);
            if (visiting.has(fieldset)) return false;

            visiting.add(fieldset);
            const section = fieldset.parentElement.closest('[data-form-section]');
            const visible = (!section || isVisible(section)) && matchesCondition(fieldset);
            visiting.delete(fieldset);
            visibility.set(fieldset, visible);
            return visible;
        }

        function matchesCondition(fieldset) {
            if (!fieldset.dataset.visibilityConditions) return true;

            const instance = fieldset.closest('.instance');
            const results = JSON.parse(fieldset.dataset.visibilityConditions).map(condition => {
                const local = instance?.querySelector(`[data-question-id="${condition.source}"]`);
                const sources = local ? [local] : questionsById.get(condition.source) || [];
                const activeSources = sources.filter(isVisible);
                if (!activeSources.length) return null;

                const expected = condition.text.trim().toUpperCase();
                return activeSources.some(source => {
                    const answer = source.querySelector('input, select, textarea')?.value;
                    if (answer === undefined) return false;
                    const value = answer.trim().toUpperCase();
                    return condition.operator === 'equals' ? value === expected : value.includes(expected);
                });
            });

            if (results.every(result => result === null)) return false;
            const matches = fieldset.hasAttribute('data-match-all')
                ? results.every(result => result === true)
                : results.some(result => result === true);
            return fieldset.hasAttribute('data-hide-on-match') ? !matches : matches;
        }

        for (const fieldset of form.querySelectorAll('[data-visibility-conditions]')) {
            const visible = isVisible(fieldset);
            fieldset.hidden = !visible;
            fieldset.disabled = !visible;
        }
    }

    form.addEventListener('input', updateVisibility, true);
    form.addEventListener('change', updateVisibility, true);
    new MutationObserver(updateVisibility).observe(form, { childList: true, subtree: true });
    updateVisibility();
});
