// help.js: лента взаимопомощи, создание и отклик на заявки, профиль с моими заявками.

// Кэш последней загруженной ленты: по id достаём данные заявки при клике
let feedCache = [];

// --- Лента ---

async function loadHelpFeed() {
    const container = document.getElementById('helpRequestsFeed');
    const course = document.getElementById('filterCourse').value;
    const subjId = document.getElementById('filterSubject').value;

    const params = new URLSearchParams();
    if (course) params.append('course', course);
    if (subjId) params.append('subject_id', subjId);

    try {
        const res = await apiFetch(`/api/help-requests?${params.toString()}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        feedCache = await res.json();

        if (feedCache.length === 0) {
            container.innerHTML = '<div class="status-box">Открытых запросов пока нет. Создайте первый! 🙌</div>';
            return;
        }

        const myId = currentUserId();
        container.innerHTML = feedCache.map(req => {
            const isMine = myId && req.author_id === myId;
            return `
              <div class="request-card ${isMine ? 'is-mine' : ''}" ${isMine ? '' : `onclick="openRespondModal(${req.id})"`}>
                <div class="request-badges">
                  <span class="badge-course">${escapeHtml(req.course)} курс</span>
                  <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
                </div>
                <div class="request-topic">${escapeHtml(req.topic)}</div>
                <div class="request-desc">${escapeHtml(req.description)}</div>
                <div class="request-footer">
                  <span>Автор: ${escapeHtml(req.author_name)}</span>
                  <span class="help-action-hint">${isMine ? 'Ваш запрос' : 'Помочь →'}</span>
                </div>
              </div>`;
        }).join('');
    } catch (err) {
        console.error('Ошибка ленты помощи:', err);
        container.innerHTML = '<div class="status-box">Не удалось загрузить ленту</div>';
    }
}

// --- Модалка отклика ---

function openRespondModal(requestId) {
    const req = feedCache.find(r => r.id === requestId);
    if (!req) return;

    selectedRequest = req;
    document.getElementById('respondModalText').innerHTML =
        `Вы готовы помочь <b>${escapeHtml(req.author_name)}</b> по предмету <b>${escapeHtml(req.subject_name)}</b> с темой: <i>«${escapeHtml(req.topic)}»</i>?`;
    document.getElementById('modalRespondHelp').classList.add('active');
    haptic('medium');
}

function closeRespondModal() {
    document.getElementById('modalRespondHelp').classList.remove('active');
    selectedRequest = null;
}

async function confirmHelpOffer() {
    if (!selectedRequest) return;
    const req = selectedRequest;
    const user = getTgUser();

    let data;
    try {
        // Личность помощника сервер берёт из подписи initData, имя и username нужны для уведомления автору
        const res = await apiFetch(`/api/help-requests/${req.id}/take`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                helper_name: user ? [user.first_name, user.last_name].filter(Boolean).join(' ') : null,
                helper_username: user?.username || null
            })
        });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось отправить отклик. Попробуйте ещё раз.'));
            closeRespondModal();
            loadHelpFeed();
            return;
        }
        data = await res.json();
    } catch (e) {
        showMessage('Сетевая ошибка, отклик не отправлен');
        return;
    }

    closeRespondModal();
    haptic('success');

    // Текст для первого сообщения автору, вставляется из буфера
    try {
        await navigator.clipboard.writeText(`Привет! Готов помочь по «${req.topic}» (${req.subject_name})`);
    } catch (e) {}

    const username = (data.author_username || req.author_username || '').replace(/^@/, '');
    if (/^[A-Za-z0-9_]{1,32}$/.test(username)) {
        const link = `https://t.me/${username}`;
        tg?.openTelegramLink ? tg.openTelegramLink(link) : window.open(link, '_blank', 'noopener');
    } else {
        showMessage('Автор получил уведомление в боте с вашими контактами и напишет вам сам.');
    }

    loadHelpFeed();
}

// --- Создание заявки ---

function openCreateHelpModal() {
    if (cachedSubjects.length === 0) {
        showMessage('Список предметов пуст. Сначала выберите группу и загрузите расписание.');
        return;
    }
    document.getElementById('modalCreateHelp').classList.add('active');
}

function closeCreateHelpModal() {
    document.getElementById('modalCreateHelp').classList.remove('active');
}

async function submitNewHelpRequest(e) {
    e.preventDefault();
    const user = getTgUser();
    const subjectId = parseInt(document.getElementById('reqSubject').value, 10);
    const topic = document.getElementById('reqTopic').value.trim();
    const description = document.getElementById('reqDesc').value.trim();

    if (!subjectId || !topic || !description) {
        showMessage('Выберите предмет и заполните тему и описание');
        return;
    }

    // author_id не передаём: сервер берёт его из подписи initData
    const payload = {
        author_username: user?.username || null,
        author_name: user ? [user.first_name, user.last_name].filter(Boolean).join(' ') : null,
        course: parseInt(document.getElementById('reqCourse').value, 10),
        subject_id: subjectId,
        topic,
        description
    };

    try {
        const res = await apiFetch('/api/help-requests', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            haptic('success');
            closeCreateHelpModal();
            document.getElementById('reqTopic').value = '';
            document.getElementById('reqDesc').value = '';
            loadHelpFeed();
        } else {
            showMessage(await readError(res, 'Не удалось опубликовать запрос'));
        }
    } catch (err) {
        showMessage('Ошибка публикации запроса');
    }
}

// --- Профиль: мои заявки ---

const REQUEST_STATUS_VIEW = {
    open: { label: '🔍 В поиске', cls: 'status-open' },
    in_progress: { label: '⏳ В процессе', cls: 'status-in_progress' },
    closed: { label: '✔️ Решён', cls: 'status-closed' },
    cancelled: { label: '❌ Отменена', cls: 'status-closed' },
    removed: { label: '🚫 Скрыта модератором', cls: 'status-closed' },
};

function requestControlsHtml(req) {
    const resolve = `<button class="btn-control btn-resolve" onclick="changeRequestStatus(${req.id}, 'closed')">✅ Вопрос решён</button>`;
    const cancel = `<button class="btn-control btn-cancel" onclick="changeRequestStatus(${req.id}, 'cancelled')">Отменить</button>`;
    const reopen = `<button class="btn-control btn-reopen" onclick="changeRequestStatus(${req.id}, 'open')">↩️ Вернуть в поиск</button>`;

    // Переходы как на сервере: open -> closed/cancelled, in_progress -> open/closed/cancelled
    if (req.status === 'open') return `<div class="my-request-controls">${resolve}${cancel}</div>`;
    if (req.status === 'in_progress') return `<div class="my-request-controls">${reopen}${resolve}${cancel}</div>`;
    return '';
}

async function loadMyRequests() {
    const container = document.getElementById('myRequestsContainer');
    if (!currentUserId()) {
        container.innerHTML = '<div class="status-box">Откройте приложение из Telegram, чтобы увидеть свои запросы</div>';
        return;
    }

    try {
        const res = await apiFetch('/api/help-requests/my');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const requests = await res.json();

        if (requests.length === 0) {
            container.innerHTML = '<div class="status-box">У вас пока нет созданных запросов</div>';
            return;
        }

        container.innerHTML = requests.map(req => {
            const view = REQUEST_STATUS_VIEW[req.status] || { label: req.status, cls: 'status-closed' };
            return `
              <div class="request-card is-static">
                <div class="my-request-head">
                  <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
                  <span class="status-pill ${view.cls}">${escapeHtml(view.label)}</span>
                </div>
                <div class="request-topic">${escapeHtml(req.topic)}</div>
                <div class="request-desc request-desc-full">${escapeHtml(req.description)}</div>
                ${requestControlsHtml(req)}
              </div>`;
        }).join('');
    } catch (err) {
        console.error('Ошибка моих заявок:', err);
        container.innerHTML = '<div class="status-box">Не удалось загрузить ваши запросы</div>';
    }
}

async function changeRequestStatus(requestId, newStatus) {
    if (newStatus === 'cancelled' && !await askConfirm('Отменить запрос? Вернуть его будет нельзя.')) return;

    try {
        const res = await apiFetch(`/api/help-requests/${requestId}/status`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: newStatus })
        });
        if (res.ok) {
            haptic('success');
        } else {
            showMessage(await readError(res, 'Не удалось изменить статус'));
        }
    } catch (e) {
        showMessage('Сетевая ошибка');
    }
    loadMyRequests();
}
