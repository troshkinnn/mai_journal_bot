// deadlines.js: список домашних заданий, создание, отметка выполненных.

// true: удаление только в интерфейсе, пока нет DELETE /api/homework/{id}.
// Когда Артём сделает эндпоинт, поставьте false.
const USE_MOCK_DELETE = true;

let homeworkCache = [];

// ID заданий, которые отмечены выполненными в моке (пока нет DELETE на сервере)
const hiddenHomeworkIds = new Set();

function todayKey() {
    return toDateKey(new Date());
}

function isOverdue(deadline) {
    // Даты в формате YYYY-MM-DD сравниваются как строки корректно
    return !!deadline && deadline < todayKey();
}

// Сортировка по сроку: ближайшие выше, без срока внизу
function sortHomeworks(list) {
    return [...list].sort((a, b) => {
        if (!a.deadline && !b.deadline) return 0;
        if (!a.deadline) return 1;
        if (!b.deadline) return -1;
        return a.deadline.localeCompare(b.deadline);
    });
}

// --- Загрузка и отрисовка ---

async function loadDeadlines() {
    if (!currentGroupId) return;
    const container = document.getElementById('deadlinesList');
    try {
        const res = await apiFetch(`/api/homework/${currentGroupId}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const all = await res.json();
        // Убираем задания, которые пользователь уже отметил выполненными
        homeworkCache = all.filter(hw => !hiddenHomeworkIds.has(hw.id));
        renderDeadlines();
    } catch (err) {
        console.error('Ошибка загрузки дедлайнов:', err);
        container.innerHTML = '<div class="status-box">Ошибка загрузки дедлайнов</div>';
    }
}

// YYYY-MM-DD -> ДД.ММ.ГГГГ
function formatDeadline(iso) {
    const [y, m, d] = iso.split('-');
    return `${d}.${m}.${y}`;
}


function renderDeadlines() {
    const container = document.getElementById('deadlinesList');

    if (homeworkCache.length === 0) {
        container.innerHTML = `
          <div class="deadline-empty">
            <div class="empty-icon">🎉</div>
            <div class="empty-title">Все дедлайны закрыты</div>
            <div>Новое задание можно добавить кнопкой выше</div>
          </div>`;
        return;
    }

    container.innerHTML = sortHomeworks(homeworkCache).map(hw => {
        let cardClass = '';
        let badgeClass = '';
        let badgeText = 'Без срока';

        if (hw.deadline) {
            if (isOverdue(hw.deadline)) {
                cardClass = 'overdue';
                badgeClass = 'badge-overdue';
                badgeText = `Просрочено · ${formatDeadline(hw.deadline)}`;
            } else {
                cardClass = 'soon';
                badgeClass = 'badge-soon';
                badgeText = `до ${formatDeadline(hw.deadline)}`;
            }
        }

        return `
          <div class="deadline-card ${cardClass}">
            <div class="deadline-top">
              <span class="deadline-subject">${escapeHtml(hw.subject_name)}</span>
              <span class="deadline-badge ${badgeClass}">${escapeHtml(badgeText)}</span>
            </div>
            <p class="deadline-text">${escapeHtml(hw.text)}</p>
            <button class="btn-control btn-resolve deadline-done" onclick="deleteHomework(${hw.id})">
              Выполнено ✓
            </button>
          </div>`;
    }).join('');
}
// --- Создание задания ---

function openCreateHomeworkModal() {
    if (cachedSubjects.length === 0) {
        alert('Список предметов пуст. Сначала загрузите расписание.');
        return;
    }
    document.getElementById('hwSubject').innerHTML = cachedSubjects
        .map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`)
        .join('');
    document.getElementById('hwText').value = '';
    setHwDeadline('');
    document.getElementById('modalCreateHomework').classList.add('active');
}
function closeCreateHomeworkModal() {
    document.getElementById('modalCreateHomework').classList.remove('active');
}

async function submitHomework(e) {
    e.preventDefault();

    const subjectId = parseInt(document.getElementById('hwSubject').value, 10);
    const text = document.getElementById('hwText').value.trim();
    const deadline = document.getElementById('hwDeadline').value || null;

    if (!subjectId || !text) {
        alert('Выберите предмет и заполните текст задания');
        return;
    }

    const payload = {
        group_id: currentGroupId,
        subject_id: subjectId,
        text: text,
        deadline: deadline
    };

    try {
        const res = await apiFetch('/api/homework', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        if (!res.ok) {
            alert(res.status === 401
                ? 'Откройте приложение из Telegram'
                : 'Не удалось сохранить задание');
            return;
        }

        if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
        closeCreateHomeworkModal();
        await loadDeadlines();
    } catch (err) {
        alert('Сетевая ошибка');
    }
}

// --- Отметка выполненного ---

async function deleteHomework(hwId) {
    if (!confirm('Отметить задание выполненным и убрать его из списка?')) return;

    if (USE_MOCK_DELETE) {
        hiddenHomeworkIds.add(hwId);
        homeworkCache = homeworkCache.filter(hw => hw.id !== hwId);
        renderDeadlines();
        if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
        return;
    }

    try {
        const res = await apiFetch(`/api/homework/${hwId}`, { method: 'DELETE' });
        if (!res.ok) {
            alert('Не удалось удалить задание');
            return;
        }
        await loadDeadlines();
    } catch (err) {
        alert('Сетевая ошибка');
    }
}

// --- Заглушка для перехода из расписания к ДЗ (этап 1, задача Ани) ---

// Нормализация названия предмета для сравнения: пробелы, регистр, ё/е
function normalizeSubjectName(name) {
    return (name || '').trim().toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ');
}

function openSubjectHomework(subjectName) {
    console.warn('openSubjectHomework пока не реализовано:', subjectName);
}

// --- Выбор даты срока через календарь ---

const HW_MONTH_NAMES = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                        'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
let hwCalDate = new Date();

// Записывает значение в скрытое поле и показывает его на кнопке
function setHwDeadline(iso) {
    document.getElementById('hwDeadline').value = iso || '';
    const btn = document.getElementById('hwDeadlineBtn');
    btn.textContent = iso ? formatDeadline(iso) : 'Выбрать дату';
    btn.classList.toggle('has-value', !!iso);
}

function openHwCalendar() {
    const current = document.getElementById('hwDeadline').value;
    // Добавляем T00:00:00, иначе дата разбирается как UTC и сдвигается на день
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
    const shift = firstDay === 0 ? 6 : firstDay - 1; // неделя начинается с понедельника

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