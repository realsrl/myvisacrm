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
            const sourceId = fieldset.dataset.dependsOn;
            if (!sourceId) return true;
            if (!questionsById.has(sourceId)) return false;

            const sameInstance = fieldset.closest('.instance')?.querySelector(`[data-question-id="${sourceId}"]`);
            const sources = sameInstance ? [sameInstance] : questionsById.get(sourceId);
            const expected = fieldset.dataset.visibilityText.trim().toUpperCase();
            const activeSources = sources.filter(isVisible);

            if (!activeSources.length) return false;
            const matches = activeSources.some(source =>
                source.querySelector('input, select, textarea')?.value.toUpperCase().includes(expected)
            );
            return fieldset.hasAttribute('data-hide-on-match') ? !matches : matches;
        }

        for (const fieldset of form.querySelectorAll('[data-depends-on]')) {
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
