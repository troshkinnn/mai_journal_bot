// deadlines.js: список домашних заданий, создание, отметка выполненных.

// true: удаление только в интерфейсе, пока нет DELETE /api/homework/{id}.
// Когда Артём сделает эндпоинт, поставьте false.
const USE_MOCK_DELETE = true;

let homeworkCache = [];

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
        homeworkCache = await res.json();
        renderDeadlines();
    } catch (err) {
        console.error('Ошибка загрузки дедлайнов:', err);
        container.innerHTML = '<div class="status-box">Ошибка загрузки дедлайнов</div>';
    }
}

// Дата YYYY-MM-DD -> DD.MM для отображения
function formatDeadline(iso) {
    const [, m, d] = iso.split('-');
    return `${d}.${m}`;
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
    document.getElementById('hwDeadline').value = '';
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