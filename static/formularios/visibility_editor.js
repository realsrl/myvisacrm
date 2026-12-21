document.addEventListener('DOMContentLoaded', () => {
    const sourceOptions = Array.from(document.getElementById('visibility-source-options').content.querySelectorAll('option'));
    const rowTemplate = document.getElementById('visibility-condition-row');

    document.querySelectorAll('[data-visibility-condition]').forEach(form => {
        const editor = form.querySelector('[data-visibility-editor]');
        const rows = editor.querySelector('[data-visibility-rows]');
        const settings = editor.querySelector('[data-visibility-settings]');
        const empty = editor.querySelector('[data-visibility-empty]');
        const noSources = editor.querySelector('[data-no-visibility-sources]');
        const add = editor.querySelector('[data-add-visibility]');
        const orderInput = form.elements.orden;
        const originalOrder = orderInput?.value;
        const questionId = Number(form.elements.pregunta_id?.value);
        const saved = JSON.parse(editor.dataset.savedConditions);
        let available = [];
        let initialized = false;

        function updateOptions(select, selected) {
            select.options.length = 1;
            for (const option of available) select.append(option.cloneNode(true));
            if (selected && !available.some(option => option.value === selected)) {
                const option = new Option('Pregunta vinculada actualmente', selected);
                if (!orderInput || orderInput.value !== originalOrder || !saved.some(row => row.source === selected)) {
                    option.dataset.invalid = 'true';
                }
                select.add(option);
            }
            select.value = selected;
            validateSource(select);
        }

        function validateSource(select) {
            select.setCustomValidity(select.selectedOptions[0]?.dataset.invalid ? 'Elige una pregunta anterior.' : '');
        }

        function updateSummary() {
            settings.hidden = rows.childElementCount === 0;
            empty.hidden = !settings.hidden;
            noSources.hidden = available.length > 0;
            add.disabled = available.length === 0;
        }

        function refreshSources() {
            const position = Number(form.dataset.sectionPosition);
            const order = Number(orderInput?.value);
            available = sourceOptions.filter(option => {
                const sourcePosition = Number(option.dataset.sectionPosition);
                const sourceOrder = Number(option.dataset.order);
                const sourceId = Number(option.value);
                const earlierQuestion = sourceOrder < order || (sourceOrder === order && (!questionId || sourceId < questionId));
                return sourcePosition < position || (orderInput && sourcePosition === position && earlierQuestion && sourceId !== questionId);
            });
            for (const select of rows.querySelectorAll('[name="visibility_source"]')) updateOptions(select, select.value);
            updateSummary();
        }

        function addRow({ source = '', operator = 'contains', text = '' } = {}) {
            const row = rowTemplate.content.firstElementChild.cloneNode(true);
            const select = row.querySelector('[name="visibility_source"]');
            updateOptions(select, source);
            row.querySelector('[name="visibility_operator"]').value = operator;
            row.querySelector('[name="visibility_value"]').value = text;
            rows.append(row);
            updateSummary();
            return row;
        }

        form.closest('.modal').addEventListener('show.bs.modal', event => {
            if (form.elements.action.value === 'add_pregunta') {
                const { sectionId, sectionPosition } = event.relatedTarget.dataset;
                if (form.elements.seccion_id.value !== sectionId) {
                    form.reset();
                    rows.replaceChildren();
                    form.elements.seccion_id.value = sectionId;
                    form.dataset.sectionPosition = sectionPosition;
                }
            }
            refreshSources();
            if (!initialized) {
                saved.forEach(addRow);
                initialized = true;
            }
        });

        add.addEventListener('click', () => {
            const previous = rows.lastElementChild?.querySelector('[name="visibility_source"]').value;
            const source = available.some(option => option.value === previous) ? previous : '';
            const row = addRow({ source });
            row.querySelector(source ? '[name="visibility_value"]' : '[name="visibility_source"]').focus();
        });
        rows.addEventListener('click', event => {
            const remove = event.target.closest('[data-remove-visibility]');
            if (!remove) return;
            remove.closest('[data-visibility-row]').remove();
            updateSummary();
            add.focus();
        });
        rows.addEventListener('change', event => {
            if (event.target.name === 'visibility_source') validateSource(event.target);
            if (event.target.name === 'visibility_value') event.target.value = event.target.value.trim();
        });
        orderInput?.addEventListener('input', refreshSources);
    });
});
