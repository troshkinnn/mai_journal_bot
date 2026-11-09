// materials.js: методические материалы по предметам (вкладка «Учёба» → «Методички»).
// Смотрят все студенты группы, добавляют и удаляют староста, заместитель, куратор, основатели.

let materialsCache = [];
let materialsLoadedFor = null;
let studyTab = 'homework';
const matPicker = new FilePicker('mat');

function materialsForSubject(subjectName) {
    const key = normalizeSubjectName(subjectName);
    return materialsCache.filter(m => normalizeSubjectName(m.subject_name) === key);
}

async function loadMaterials() {
    if (!currentGroupId) return;
    try {
        const res = await apiFetch(`/api/materials/${currentGroupId}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        materialsCache = await res.json();
        materialsLoadedFor = currentGroupId;
        renderMaterials();
    } catch (e) {
        document.getElementById('materialsList').innerHTML = '<div class="status-box">Не удалось загрузить методички</div>';
    }
}

function materialCardHtml(m, { showSubject = true } = {}) {
    const remove = canManageHomework
        ? `<div class="deadline-actions"><button class="btn-control btn-danger" data-action="delete-material" data-material-id="${m.id}">Удалить материал</button></div>`
        : '';
    const date = m.created_at ? m.created_at.split('-').reverse().join('.') : '';
    return `
      <article class="deadline-card material-card">
        <div class="deadline-top">
          ${showSubject ? `<span class="deadline-subject">${escapeHtml(m.subject_name)}</span>` : ''}
          <span class="deadline-badge">${m.attachments.length} ${filesWord(m.attachments.length)}${date ? ' · ' + date : ''}</span>
        </div>
        <div class="material-title">${escapeHtml(m.title)}</div>
        ${m.description ? `<p class="deadline-text">${escapeHtml(m.description)}</p>` : ''}
        ${attachmentsHtml(m.attachments, { canRemove: canManageHomework })}
        ${remove}
      </article>`;
}

function filesWord(n) {
    const mod10 = n % 10, mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'файл';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'файла';
    return 'файлов';
}

function renderMaterials() {
    const box = document.getElementById('materialsList');
    const subjectId = parseInt(document.getElementById('materialsSubject').value, 10) || null;
    const list = subjectId ? materialsCache.filter(m => m.subject_id === subjectId) : materialsCache;
    if (!list.length) {
        box.innerHTML = `
          <div class="deadline-empty">
            <div class="empty-icon">📚</div>
            <div class="empty-title">${subjectId ? 'По этому предмету материалов нет' : 'Методичек пока нет'}</div>
            <div>${canManageHomework ? 'Добавьте первую кнопкой «+ Материал»' : 'Их добавляет староста группы'}</div>
          </div>`;
        return;
    }
    box.innerHTML = list.map(m => materialCardHtml(m, { showSubject: !subjectId })).join('');
}

function switchStudyTab(tab) {
    studyTab = tab;
    document.querySelectorAll('[data-study-tab]').forEach(b => {
        const active = b.dataset.studyTab === tab;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', String(active));
    });
    document.getElementById('studyHomework').hidden = tab !== 'homework';
    document.getElementById('studyMaterials').hidden = tab !== 'materials';
    updateStudyButtons();
    if (tab === 'materials') loadMaterials();
    haptic('light');
}

// Кнопка «+ Задание» или «+ Материал» в шапке — по открытому разделу и правам
function updateStudyButtons() {
    document.getElementById('btnAddHomework').style.display = canManageHomework && studyTab === 'homework' ? '' : 'none';
    document.getElementById('btnAddMaterial').style.display = canManageHomework && studyTab === 'materials' ? '' : 'none';
}

function fillMaterialSubjects() {
    const options = cachedSubjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
    const filter = document.getElementById('materialsSubject');
    const current = filter.value;
    filter.innerHTML = '<option value="">Все предметы</option>' + options;
    filter.value = current;
}

// --- Создание ---

function openCreateMaterialModal(subjectId = null) {
    if (cachedSubjects.length === 0) {
        showMessage('Список предметов пуст. Сначала загрузите расписание группы.');
        return;
    }
    const select = document.getElementById('matSubject');
    select.innerHTML = cachedSubjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
    const filtered = document.getElementById('materialsSubject').value;
    if (subjectId || filtered) select.value = String(subjectId || filtered);
    document.getElementById('matTitle').value = '';
    document.getElementById('matDesc').value = '';
    matPicker.reset();
    document.getElementById('modalCreateMaterial').classList.add('active');
}

function closeCreateMaterialModal() {
    document.getElementById('modalCreateMaterial').classList.remove('active');
}

async function submitMaterial(e) {
    e.preventDefault();
    const subjectId = parseInt(document.getElementById('matSubject').value, 10);
    const title = document.getElementById('matTitle').value.trim();
    const description = document.getElementById('matDesc').value.trim();
    const btn = document.getElementById('matSubmitBtn');
    if (!subjectId || !title) {
        showMessage('Выберите предмет и укажите название');
        return;
    }
    if (!matPicker.files.length && !await askConfirm('Файлы не выбраны. Сохранить материал без файлов?')) return;

    btn.disabled = true;
    btn.textContent = 'Сохраняем…';
    try {
        const res = await apiFetch('/api/materials', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ group_id: currentGroupId, subject_id: subjectId, title, description: description || null })
        });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось сохранить материал'));
            return;
        }
        const created = await res.json();
        const failed = matPicker.files.length
            ? await uploadFiles(`/api/materials/${created.id}/attachments`, matPicker.files,
                (i, n) => { btn.textContent = `Файл ${i} из ${n}…`; })
            : [];
        haptic('success');
        showToast('Материал добавлен');
        closeCreateMaterialModal();
        await loadMaterials();
        if (sheetSubjectName) renderSubjectSheet();
        if (failed.length) showMessage('Материал сохранён, но часть файлов не загрузилась:\n' + failed.join('\n'));
    } catch (err) {
        showMessage('Сетевая ошибка');
    } finally {
        btn.disabled = false;
        btn.textContent = 'Сохранить';
    }
}

// --- Удаление ---

async function handleMaterialAction(e) {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    if (btn.dataset.action === 'delete-material') {
        if (!await askConfirm('Удалить материал вместе с файлами?')) return;
        try {
            const res = await apiFetch(`/api/materials/${btn.dataset.materialId}`, { method: 'DELETE' });
            if (!res.ok) {
                showMessage(await readError(res, 'Не удалось удалить материал'));
                return;
            }
            showToast('Материал удалён');
            await loadMaterials();
            if (sheetSubjectName) renderSubjectSheet();
        } catch (err) {
            showMessage('Сетевая ошибка');
        }
    } else if (btn.dataset.action === 'remove-file') {
        if (await deleteAttachmentById(parseInt(btn.dataset.fileId, 10))) {
            await loadMaterials();
            if (sheetSubjectName) renderSubjectSheet();
        }
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('materialsList').addEventListener('click', handleMaterialAction);
});
