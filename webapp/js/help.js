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

        container.innerHTML = feedCache.map(req => `
          <div class="request-card" onclick="openRespondModal(${req.id})">
            <div class="request-badges">
              <span class="badge-course">${escapeHtml(req.course)} курс</span>
              <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
            </div>
            <div class="request-topic">${escapeHtml(req.topic)}</div>
            <div class="request-desc">${escapeHtml(req.description)}</div>
            <div class="request-footer">
              <span>Автор: ${escapeHtml(req.author_name)}</span>
              <span class="help-action-hint">Помочь →</span>
            </div>
          </div>
        `).join('');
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
        `Вы готовы помочь <b>${escapeHtml(req.author_name)}</b> по предмету <b>${escapeHtml(req.subject_name)}</b> с темой: <i>"${escapeHtml(req.topic)}"</i>?`;
    document.getElementById('modalRespondHelp').classList.add('active');
    if (tg?.HapticFeedback) tg.HapticFeedback.impactOccurred('medium');
}

function closeRespondModal() {
    document.getElementById('modalRespondHelp').classList.remove('active');
    selectedRequest = null;
}

async function confirmHelpOffer() {
    if (!selectedRequest) return;
    const req = selectedRequest;

    const msg = `Привет! Готов помочь по "${req.topic}" (${req.subject_name})`;
    try {
        await navigator.clipboard.writeText(msg);
    } catch (e) {}

    try {
        await apiFetch(`/api/help-requests/${req.id}/take`, { method: 'POST' });
    } catch (e) {}

    closeRespondModal();
    if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');

    if (req.author_username) {
        tg ? tg.openTelegramLink(`https://t.me/${req.author_username}`) : window.open(`https://t.me/${req.author_username}`);
    } else {
        tg ? tg.openTelegramLink(`tg://user?id=${req.author_id}`) : window.open(`tg://user?id=${req.author_id}`);
    }

    loadHelpFeed();
}

// --- Создание заявки ---

function openCreateHelpModal() {
    document.getElementById('modalCreateHelp').classList.add('active');
}

function closeCreateHelpModal() {
    document.getElementById('modalCreateHelp').classList.remove('active');
}

async function submitNewHelpRequest(e) {
    e.preventDefault();
    const user = tg?.initDataUnsafe?.user;

    const payload = {
        author_id: user?.id || 1235060630,
        author_username: user?.username || null,
        author_name: user?.first_name || "Студент",
        course: parseInt(document.getElementById('reqCourse').value),
        subject_id: parseInt(document.getElementById('reqSubject').value),
        topic: document.getElementById('reqTopic').value,
        description: document.getElementById('reqDesc').value
    };

    try {
        const res = await apiFetch('/api/help-requests', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
            closeCreateHelpModal();
            document.getElementById('reqTopic').value = '';
            document.getElementById('reqDesc').value = '';
            loadHelpFeed();
        } else {
            alert(res.status === 401 ? 'Откройте приложение из Telegram' : 'Не удалось опубликовать запрос');
        }
    } catch (err) {
        alert('Ошибка публикации запроса');
    }
}

// --- Профиль: мои заявки ---

async function loadMyRequests() {
    const container = document.getElementById('myRequestsContainer');
    const userId = tg?.initDataUnsafe?.user?.id || 1235060630;

    try {
        const res = await apiFetch(`/api/help-requests/my?user_id=${userId}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const requests = await res.json();

        if (requests.length === 0) {
            container.innerHTML = '<div class="status-box">У вас пока нет созданных запросов</div>';
            return;
        }

        container.innerHTML = requests.map(req => {
            let statusLabel = '';
            let statusClass = '';
            let controlsHtml = '';

            if (req.status === 'open') {
                statusLabel = '🔍 В поиске';
                statusClass = 'status-open';
                controlsHtml = `
                  <div class="my-request-controls">
                    <button class="btn-control btn-cancel" onclick="changeRequestStatus(${req.id}, 'closed')">Отменить запрос</button>
                  </div>`;
            } else if (req.status === 'in_progress') {
                statusLabel = '⏳ В процессе';
                statusClass = 'status-in_progress';
                controlsHtml = `
                  <div class="my-request-controls">
                    <button class="btn-control btn-reopen" onclick="changeRequestStatus(${req.id}, 'open')">↩️ Вернуть в поиск</button>
                    <button class="btn-control btn-resolve" onclick="changeRequestStatus(${req.id}, 'closed')">✅ Вопрос решён</button>
                  </div>`;
            } else if (req.status === 'closed') {
                statusLabel = '✔️ Закрыт';
                statusClass = 'status-closed';
                controlsHtml = `
                  <div class="my-request-controls">
                    <button class="btn-control btn-cancel" onclick="changeRequestStatus(${req.id}, 'open')">Открыть заново</button>
                  </div>`;
            } else if (req.status === 'removed') {
                statusLabel = '🚫 Скрыта модератором';
                statusClass = 'status-closed';
            }

            return `
              <div class="request-card" style="cursor: default;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                  <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
                  <span class="status-pill ${statusClass}">${statusLabel}</span>
                </div>
                <div class="request-topic">${escapeHtml(req.topic)}</div>
                <div class="request-desc" style="-webkit-line-clamp: unset;">${escapeHtml(req.description)}</div>
                ${controlsHtml}
              </div>`;
        }).join('');
    } catch (err) {
        console.error('Ошибка моих заявок:', err);
        container.innerHTML = '<div class="status-box">Не удалось загрузить ваши запросы</div>';
    }
}

async function changeRequestStatus(requestId, newStatus) {
    const userId = tg?.initDataUnsafe?.user?.id || 1235060630;
    try {
        const res = await apiFetch(`/api/help-requests/${requestId}/status`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: userId, status: newStatus })
        });
        if (res.ok) {
            if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
            loadMyRequests();
        } else {
            alert('Не удалось изменить статус');
        }
    } catch (e) {
        alert('Сетевая ошибка');
    }
}