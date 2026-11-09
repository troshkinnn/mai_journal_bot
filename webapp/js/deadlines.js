// deadlines.js: задания группы, личная отметка «Выполнено», создание и удаление,
// файлы к заданиям, фильтр по предмету и шторка заданий из расписания.

const MAX_FILES = 5;
const MAX_FILE_SIZE = 5 * 1024 * 1024;
const ALLOWED_FILE_TYPES = ['image/jpeg', 'image/png', 'application/pdf'];
const SOON_DAYS = 3; // срок через столько дней и ближе выделяется жёлтым

let homeworkCache = [];
let homeworkLoadedFor = null;   // группа, для которой загружен homeworkCache
let canManageHomework = false;
let deadlineSubjectFilter = null; // название предмета из расписания или null
let showDoneHomework = false;
let sheetSubjectName = null;     // предмет открытой шторки
let pendingFiles = [];           // файлы, выбранные в окне «Новое задание»

// ===== Даты =====

function todayKey() {
    return toDateKey(new Date());
}

function isOverdue(deadline) {
    return !!deadline && deadline < todayKey();
}

function daysUntil(deadline) {
    const [y, m, d] = deadline.split('-').map(Number);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    return Math.round((new Date(y, m - 1, d) - today) / 86400000);
}

// YYYY-MM-DD -> ДД.ММ.ГГГГ
function formatDeadline(iso) {
    const [y, m, d] = iso.split('-');
    return `${d}.${m}.${y}`;
}

// Сортировка по сроку: ближайшие выше, без срока внизу
function sortHomeworks(list) {
    return [...list].sort((a, b) => {
        if (!a.deadline && !b.deadline) return a.id - b.id;
        if (!a.deadline) return 1;
        if (!b.deadline) return -1;
        return a.deadline.localeCompare(b.deadline) || a.id - b.id;
    });
}

// ===== Предметы: сравнение названий пары и предмета =====

function normalizeSubjectName(name) {
    return (name || '').trim().toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ');
}

function homeworkForSubject(subjectName) {
    const key = normalizeSubjectName(subjectName);
    return homeworkCache.filter(hw => normalizeSubjectName(hw.subject_name) === key);
}

function findSubjectByName(subjectName) {
    const key = normalizeSubjectName(subjectName);
    return cachedSubjects.find(s => normalizeSubjectName(s.name) === key) || null;
}

// Для значка «📝 N» на карточке пары: невыполненные задания по предмету
function activeHomeworkCount(subjectName) {
    return homeworkForSubject(subjectName).filter(hw => !hw.done).length;
}

// ===== Загрузка и отрисовка =====

async function fetchHomework() {
    if (!currentGroupId) return false;
    const res = await apiFetch(`/api/homework/${currentGroupId}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    homeworkCache = await res.json();
    homeworkLoadedFor = currentGroupId;
    return true;
}

async function loadDeadlines() {
    if (!currentGroupId) return;
    const container = document.getElementById('deadlinesList');
    try {
        await fetchHomework();
        renderDeadlines();
        if (typeof updateLessonBadges === 'function') updateLessonBadges();
    } catch (err) {
        console.error('Ошибка загрузки дедлайнов:', err);
        container.innerHTML = '<div class="status-box">Ошибка загрузки дедлайнов</div>';
    }
}

function deadlineBadge(hw) {
    if (!hw.deadline) return { cardClass: '', badgeClass: '', text: 'Без срока' };
    const date = formatDeadline(hw.deadline);
    if (isOverdue(hw.deadline)) {
        return { cardClass: 'overdue', badgeClass: 'badge-overdue', text: `Просрочено · ${date}` };
    }
    const days = daysUntil(hw.deadline);
    if (days <= SOON_DAYS) {
        const when = days === 0 ? 'Сегодня' : days === 1 ? 'Завтра' : `до ${date}`;
        return { cardClass: 'soon', badgeClass: 'badge-soon', text: days <= 1 ? `${when} · ${date}` : when };
    }
    return { cardClass: '', badgeClass: '', text: `до ${date}` };
}

function formatFileSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
    return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
}

function attachmentsHtml(hw) {
    if (!hw.attachments || hw.attachments.length === 0) return '';
    const items = hw.attachments.map(a => {
        const isImage = a.content_type.startsWith('image/');
        const preview = isImage
            ? `<img class="hw-file-thumb" src="${escapeHtml(a.url)}" alt="" loading="lazy">`
            : '<span class="hw-file-icon">📄</span>';
        const remove = canManageHomework
            ? `<button type="button" class="hw-file-remove" data-action="remove-file" data-file-id="${a.id}" aria-label="Удалить файл">✕</button>`
            : '';
        return `
          <div class="hw-file">
            <button type="button" class="hw-file-open" data-action="open-file" data-url="${escapeHtml(a.url)}">
              ${preview}
              <span class="hw-file-name">${escapeHtml(a.filename)}</span>
              <span class="hw-file-size">${formatFileSize(a.size)}</span>
            </button>
            ${remove}
          </div>`;
    }).join('');
    return `<div class="hw-files">${items}</div>`;
}

function homeworkCardHtml(hw, { showSubject = true } = {}) {
    const badge = deadlineBadge(hw);
    const cardClass = hw.done ? 'done' : badge.cardClass;

    const actions = [];
    if (currentUserId()) {
        actions.push(hw.done
            ? `<button class="btn-control btn-cancel" data-action="undone" data-hw-id="${hw.id}">↩️ Не выполнено</button>`
            : `<button class="btn-control btn-resolve" data-action="done" data-hw-id="${hw.id}">Выполнено ✓</button>`);
    }
    if (canManageHomework) {
        actions.push(`<button class="btn-control btn-danger" data-action="delete" data-hw-id="${hw.id}">🗑 Удалить у всех</button>`);
    }

    return `
      <div class="deadline-card ${cardClass}">
        <div class="deadline-top">
          ${showSubject ? `<span class="deadline-subject">${escapeHtml(hw.subject_name)}</span>` : ''}
          <span class="deadline-badge ${hw.done ? '' : badge.badgeClass}">${hw.done ? '✓ Выполнено' : escapeHtml(badge.text)}</span>
        </div>
        <p class="deadline-text">${escapeHtml(hw.text)}</p>
        ${attachmentsHtml(hw)}
        ${actions.length ? `<div class="deadline-actions">${actions.join('')}</div>` : ''}
      </div>`;
}

function renderFilterChip() {
    const chip = document.getElementById('deadlineFilterChip');
    if (!deadlineSubjectFilter) {
        chip.innerHTML = '';
        return;
    }
    chip.innerHTML = `
      <button type="button" class="filter-chip" onclick="clearDeadlineFilter()" aria-label="Сбросить фильтр">
        Предмет: ${escapeHtml(deadlineSubjectFilter)} <span class="filter-chip-x">✕</span>
      </button>`;
}

function renderDeadlines() {
    const container = document.getElementById('deadlinesList');
    renderFilterChip();

    const list = deadlineSubjectFilter ? homeworkForSubject(deadlineSubjectFilter) : homeworkCache;
    const active = sortHomeworks(list.filter(hw => !hw.done));
    const done = sortHomeworks(list.filter(hw => hw.done));

    let html = '';
    if (active.length === 0) {
        const title = deadlineSubjectFilter ? 'По этому предмету заданий нет'
            : done.length ? 'Всё выполнено' : 'Все дедлайны закрыты';
        const hint = canManageHomework ? 'Новое задание можно добавить кнопкой выше' : 'Задания добавляет староста группы';
        html = `
          <div class="deadline-empty">
            <div class="empty-icon">🎉</div>
            <div class="empty-title">${title}</div>
            <div>${hint}</div>
          </div>`;
    } else {
        html = active.map(hw => homeworkCardHtml(hw, { showSubject: !deadlineSubjectFilter })).join('');
    }

    if (done.length) {
        html += `
          <button type="button" class="done-toggle" onclick="toggleDoneSection()">
            ${showDoneHomework ? '▾' : '▸'} Выполненные (${done.length})
          </button>`;
        if (showDoneHomework) {
            html += done.map(hw => homeworkCardHtml(hw, { showSubject: !deadlineSubjectFilter })).join('');
        }
    }
    container.innerHTML = html;
}

function toggleDoneSection() {
    showDoneHomework = !showDoneHomework;
    renderDeadlines();
}

function setDeadlineFilter(subjectName) {
    deadlineSubjectFilter = subjectName || null;
    renderDeadlines();
}

function clearDeadlineFilter() {
    setDeadlineFilter(null);
}

// Всё, что показывает задания, после изменения данных
function refreshHomeworkViews() {
    renderDeadlines();
    if (sheetSubjectName) renderSubjectSheet();
    if (typeof updateLessonBadges === 'function') updateLessonBadges();
}

// ===== Действия на карточке (делегирование: карточки есть и на экране, и в шторке) =====

async function handleHomeworkAction(e) {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const hwId = parseInt(btn.dataset.hwId, 10);
    const action = btn.dataset.action;

    if (action === 'done' || action === 'undone') await setHomeworkDone(hwId, action === 'done');
    else if (action === 'delete') await deleteHomework(hwId);
    else if (action === 'open-file') openAttachment(btn.dataset.url);
    else if (action === 'remove-file') await deleteAttachment(parseInt(btn.dataset.fileId, 10));
}

async function setHomeworkDone(hwId, done) {
    const hw = homeworkCache.find(h => h.id === hwId);
    if (!hw) return;

    // Сразу меняем на экране, при ошибке возвращаем
    hw.done = done;
    refreshHomeworkViews();
    haptic('light');

    try {
        const res = await apiFetch(`/api/homework/${hwId}/done`, { method: done ? 'POST' : 'DELETE' });
        if (!res.ok) {
            hw.done = !done;
            refreshHomeworkViews();
            showMessage(await readError(res, 'Не удалось сохранить отметку'));
        }
    } catch (err) {
        hw.done = !done;
        refreshHomeworkViews();
        showMessage('Сетевая ошибка');
    }
}

async function deleteHomework(hwId) {
    if (!await askConfirm('Удалить задание у всей группы? Отменить это нельзя.')) return;
    try {
        const res = await apiFetch(`/api/homework/${hwId}`, { method: 'DELETE' });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось удалить задание'));
            return;
        }
        haptic('success');
        homeworkCache = homeworkCache.filter(hw => hw.id !== hwId);
        refreshHomeworkViews();
    } catch (err) {
        showMessage('Сетевая ошибка');
    }
}

function openAttachment(url) {
    const absolute = new URL(url, window.location.href).href;
    if (tg?.openLink) tg.openLink(absolute);
    else window.open(absolute, '_blank', 'noopener');
}

async function deleteAttachment(fileId) {
    if (!await askConfirm('Удалить файл из задания?')) return;
    try {
        const res = await apiFetch(`/api/attachments/${fileId}`, { method: 'DELETE' });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось удалить файл'));
            return;
        }
        homeworkCache.forEach(hw => {
            hw.attachments = (hw.attachments || []).filter(a => a.id !== fileId);
        });
        refreshHomeworkViews();
    } catch (err) {
        showMessage('Сетевая ошибка');
    }
}

// ===== Права на управление заданиями =====

async function refreshHomeworkPermissions(groupInfo = null) {
    const info = groupInfo || await fetchMyGroupInfo();
    canManageHomework = !!(info && info.can_manage_homework && info.group_id === currentGroupId);

    const btn = document.getElementById('btnAddHomework');
    if (btn) btn.style.display = canManageHomework ? '' : 'none';
}

// ===== Создание задания =====

function openCreateHomeworkModal(subjectId = null) {
    if (cachedSubjects.length === 0) {
        showMessage('Список предметов пуст. Сначала загрузите расписание группы.');
        return;
    }
    const select = document.getElementById('hwSubject');
    select.innerHTML = cachedSubjects
        .map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`)
        .join('');
    if (subjectId) select.value = String(subjectId);
    document.getElementById('hwText').value = '';
    document.getElementById('hwFiles').value = '';
    pendingFiles = [];
    renderPendingFiles();
    setHwDeadline('');
    document.getElementById('modalCreateHomework').classList.add('active');
}

function closeCreateHomeworkModal() {
    document.getElementById('modalCreateHomework').classList.remove('active');
}

function onHomeworkFilesPicked(input) {
    const errors = [];
    for (const file of Array.from(input.files || [])) {
        if (pendingFiles.length >= MAX_FILES) {
            errors.push(`Можно прикрепить не больше ${MAX_FILES} файлов`);
            break;
        }
        if (!ALLOWED_FILE_TYPES.includes(file.type) && !/\.(jpe?g|png|pdf)$/i.test(file.name)) {
            errors.push(`${file.name}: поддерживаются только jpg, png и pdf`);
        } else if (file.size > MAX_FILE_SIZE) {
            errors.push(`${file.name}: файл больше 5 МБ`);
        } else {
            pendingFiles.push(file);
        }
    }
    input.value = ''; // чтобы можно было выбрать тот же файл ещё раз
    renderPendingFiles();
    if (errors.length) showMessage(errors.join('\n'));
}

function removePendingFile(index) {
    pendingFiles.splice(index, 1);
    renderPendingFiles();
}

function renderPendingFiles() {
    const box = document.getElementById('hwFilesList');
    box.innerHTML = pendingFiles.map((f, i) => `
      <div class="pending-file">
        <span class="hw-file-name">${escapeHtml(f.name)}</span>
        <span class="hw-file-size">${formatFileSize(f.size)}</span>
        <button type="button" class="hw-file-remove" onclick="removePendingFile(${i})" aria-label="Убрать файл">✕</button>
      </div>`).join('');
    document.getElementById('hwFilesBtn').textContent =
        pendingFiles.length ? `📎 Добавить ещё (${pendingFiles.length}/${MAX_FILES})` : '📎 Прикрепить фото или PDF';
}

async function uploadHomeworkFiles(hwId, files) {
    const failed = [];
    for (const file of files) {
        const form = new FormData();
        form.append('file', file, file.name);
        try {
            const res = await apiFetch(`/api/homework/${hwId}/attachments`, { method: 'POST', body: form });
            if (!res.ok) failed.push(`${file.name}: ${await readError(res, 'ошибка загрузки')}`);
        } catch (e) {
            failed.push(`${file.name}: сетевая ошибка`);
        }
    }
    return failed;
}

async function submitHomework(e) {
    e.preventDefault();

    const subjectId = parseInt(document.getElementById('hwSubject').value, 10);
    const text = document.getElementById('hwText').value.trim();
    const deadline = document.getElementById('hwDeadline').value || null;
    const submitBtn = document.getElementById('hwSubmitBtn');

    if (!subjectId || !text) {
        showMessage('Выберите предмет и заполните текст задания');
        return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Сохраняем...';
    try {
        const res = await apiFetch('/api/homework', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ group_id: currentGroupId, subject_id: subjectId, text, deadline })
        });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось сохранить задание'));
            return;
        }

        const created = await res.json();
        const failed = pendingFiles.length ? await uploadHomeworkFiles(created.id, pendingFiles) : [];

        haptic('success');
        closeCreateHomeworkModal();
        await loadDeadlines();
        if (sheetSubjectName) renderSubjectSheet();
        if (failed.length) showMessage('Задание сохранено, но часть файлов не загрузилась:\n' + failed.join('\n'));
    } catch (err) {
        showMessage('Сетевая ошибка');
    } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Сохранить';
    }
}

// ===== Выбор даты через календарь =====

const HW_MONTH_NAMES = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                        'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
let hwCalDate = new Date();

function setHwDeadline(iso) {
    document.getElementById('hwDeadline').value = iso || '';
    const btn = document.getElementById('hwDeadlineBtn');
    btn.textContent = iso ? formatDeadline(iso) : 'Выбрать дату';
    btn.classList.toggle('has-value', !!iso);
}

function openHwCalendar() {
    const current = document.getElementById('hwDeadline').value;
    hwCalDate = current ? new Date(current + 'T00:00:00') : new Date();
    hwCalDate.setDate(1);
    renderHwCalendar();
    document.getElementById('modalHwCalendar').classList.add('active');
}

function closeHwCalendar() {
    document.getElementById('modalHwCalendar').classList.remove('active');
}

function shiftHwMonth(offset) {
    hwCalDate.setDate(1);
    hwCalDate.setMonth(hwCalDate.getMonth() + offset);
    renderHwCalendar();
}

function renderHwCalendar() {
    const year = hwCalDate.getFullYear();
    const month = hwCalDate.getMonth();
    document.getElementById('hwCalMonthTitle').textContent = `${HW_MONTH_NAMES[month]} ${year}`;

    const grid = document.getElementById('hwCalGrid');
    grid.innerHTML = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
        .map(h => `<div class="cal-head">${h}</div>`).join('');

    const firstDay = new Date(year, month, 1).getDay();
    const totalDays = new Date(year, month + 1, 0).getDate();
    const shift = firstDay === 0 ? 6 : firstDay - 1;

    for (let i = 0; i < shift; i++) {
        grid.insertAdjacentHTML('beforeend', '<div class="cal-cell empty"></div>');
    }

    const todayStr = toDateKey(new Date());
    const selectedStr = document.getElementById('hwDeadline').value;

    for (let day = 1; day <= totalDays; day++) {
        const iso = toDateKey(new Date(year, month, day));
        const cell = document.createElement('div');
        cell.className = 'cal-cell';
        if (iso === todayStr) cell.classList.add('today');
        if (iso === selectedStr) cell.classList.add('selected');
        cell.textContent = day;
        cell.onclick = () => pickHwDate(iso);
        grid.appendChild(cell);
    }
}

function pickHwDate(iso) {
    setHwDeadline(iso);
    closeHwCalendar();
}

function clearHwDeadline() {
    setHwDeadline('');
    closeHwCalendar();
}

// ===== Шторка «Задания по предмету» (тап по паре в расписании) =====

async function openSubjectHomework(subjectName) {
    if (!subjectName) return;
    sheetSubjectName = subjectName;
    document.getElementById('subjectSheetTitle').textContent = subjectName;
    document.getElementById('subjectSheetBody').innerHTML = '<div class="status-box">Загрузка заданий...</div>';
    document.getElementById('subjectSheetOverlay').classList.add('active');
    document.body.classList.add('sheet-open');
    haptic('light');

    if (tg?.BackButton && telegramVersionAtLeast('6.1')) {
        tg.BackButton.onClick(closeSubjectSheet);
        tg.BackButton.show();
    }

    if (homeworkLoadedFor !== currentGroupId) {
        try {
            await fetchHomework();
        } catch (err) {
            document.getElementById('subjectSheetBody').innerHTML =
                '<div class="status-box">Не удалось загрузить задания</div>';
            return;
        }
    }
    if (sheetSubjectName === subjectName) renderSubjectSheet();
}

function renderSubjectSheet() {
    const list = homeworkForSubject(sheetSubjectName);
    const active = sortHomeworks(list.filter(hw => !hw.done));
    const done = sortHomeworks(list.filter(hw => hw.done));
    const body = document.getElementById('subjectSheetBody');

    let html = active.length
        ? active.map(hw => homeworkCardHtml(hw, { showSubject: false })).join('')
        : `<div class="deadline-empty">
             <div class="empty-icon">📭</div>
             <div class="empty-title">${done.length ? 'Всё выполнено' : 'По этому предмету заданий нет'}</div>
           </div>`;
    if (done.length) {
        html += `<div class="sheet-subtitle">Выполненные (${done.length})</div>`;
        html += done.map(hw => homeworkCardHtml(hw, { showSubject: false })).join('');
    }
    body.innerHTML = html;

    const subject = findSubjectByName(sheetSubjectName);
    const addBtn = document.getElementById('subjectSheetAdd');
    addBtn.style.display = canManageHomework && subject ? '' : 'none';
    addBtn.onclick = () => openCreateHomeworkModal(subject.id);
}

function closeSubjectSheet() {
    const sheet = document.querySelector('#subjectSheetOverlay .bottom-sheet');
    sheet.style.transform = '';
    document.getElementById('subjectSheetOverlay').classList.remove('active');
    document.body.classList.remove('sheet-open');
    sheetSubjectName = null;
    if (tg?.BackButton && telegramVersionAtLeast('6.1')) {
        tg.BackButton.offClick(closeSubjectSheet);
        tg.BackButton.hide();
    }
}

function openAllDeadlinesForSheet() {
    const subjectName = sheetSubjectName;
    closeSubjectSheet();
    deadlineSubjectFilter = subjectName;
    renderDeadlines(); // сразу с фильтром, не дожидаясь перезагрузки списка
    switchTab('deadlines');
}

// Закрытие шторки свайпом вниз за шапку
function bindSheetSwipe() {
    const sheet = document.querySelector('#subjectSheetOverlay .bottom-sheet');
    const handle = sheet.querySelector('.sheet-drag-area');
    let startY = null;
    let delta = 0;

    handle.addEventListener('touchstart', e => {
        startY = e.touches[0].clientY;
        delta = 0;
        sheet.style.transition = 'none';
    }, { passive: true });

    handle.addEventListener('touchmove', e => {
        if (startY === null) return;
        delta = Math.max(0, e.touches[0].clientY - startY);
        sheet.style.transform = `translateY(${delta}px)`;
    }, { passive: true });

    handle.addEventListener('touchend', () => {
        sheet.style.transition = '';
        if (delta > 80) closeSubjectSheet();
        else sheet.style.transform = '';
        startY = null;
    });
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('deadlinesList').addEventListener('click', handleHomeworkAction);
    document.getElementById('subjectSheetBody').addEventListener('click', handleHomeworkAction);
    bindSheetSwipe();
});
