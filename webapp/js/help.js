// help.js: лента взаимопомощи, отклик с переходом в личку, создание заявки с файлами,
// мои заявки (помощник, «Вопрос решён»), рейтинг помощников.

// Кэш последней загруженной ленты: по id достаём данные заявки при клике
let feedCache = [];

function safeUsername(value) {
    const name = (value || '').replace(/^@/, '');
    return /^[A-Za-z0-9_]{1,32}$/.test(name) ? name : '';
}

// Открыть личный чат с пользователем Telegram по username
function openChat(username) {
    const name = safeUsername(username);
    if (!name) return false;
    const link = `https://t.me/${name}`;
    if (tg?.openTelegramLink) tg.openTelegramLink(link);
    else window.open(link, '_blank', 'noopener');
    return true;
}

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
            container.innerHTML = '<div class="status-box">Открытых запросов пока нет. Можно попросить помощь первым 🙌</div>';
            return;
        }

        const myId = currentUserId();
        container.innerHTML = feedCache.map(req => {
            const isMine = myId && req.author_id === myId;
            return `
              <article class="request-card ${isMine ? 'is-mine' : 'is-clickable'}" data-request-id="${req.id}">
                <div class="request-badges">
                  <span class="badge-course">${escapeHtml(req.course)} курс</span>
                  <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
                </div>
                <div class="request-topic">${escapeHtml(req.topic)}</div>
                <div class="request-desc">${escapeHtml(req.description)}</div>
                ${attachmentsHtml(req.attachments)}
                <div class="request-footer">
                  <span>${escapeHtml(req.author_name)}</span>
                  <span class="help-action-hint">${isMine ? 'Ваш запрос' : 'Помочь →'}</span>
                </div>
              </article>`;
        }).join('');
    } catch (err) {
        console.error('Ошибка ленты помощи:', err);
        container.innerHTML = '<div class="status-box">Не удалось загрузить ленту</div>';
    }
}

// --- Отклик ---

function openRespondModal(requestId) {
    const req = feedCache.find(r => r.id === requestId);
    if (!req) return;

    selectedRequest = req;
    document.getElementById('respondModalText').innerHTML =
        `<b>${escapeHtml(req.author_name)}</b> просит помочь по предмету <b>${escapeHtml(req.subject_name)}</b>: «${escapeHtml(req.topic)}».`;
    document.getElementById('btnConfirmHelp').textContent = safeUsername(req.author_username) ? 'Помочь и написать' : 'Помочь';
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
    const btn = document.getElementById('btnConfirmHelp');
    btn.disabled = true;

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
    } finally {
        btn.disabled = false;
    }

    closeRespondModal();
    haptic('success');

    // Текст для первого сообщения автору, вставляется из буфера
    try {
        await navigator.clipboard.writeText(`Привет! Готов помочь по «${req.topic}» (${req.subject_name})`);
    } catch (e) {}

    if (!openChat(data.author_username || req.author_username)) {
        showMessage('У автора нет username в Telegram. Он получил сообщение от бота с вашими контактами и напишет вам сам.');
    } else {
        showToast('Текст приветствия скопирован');
    }
    loadHelpFeed();
}

// --- Создание заявки ---

function openCreateHelpModal() {
    if (cachedSubjects.length === 0) {
        showMessage('Список предметов пуст. Сначала выберите группу и загрузите расписание.');
        return;
    }
    reqPicker.reset();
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
    const submitBtn = document.getElementById('reqSubmitBtn');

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

    submitBtn.disabled = true;
    submitBtn.textContent = 'Публикуем…';
    try {
        const res = await apiFetch('/api/help-requests', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось опубликовать запрос'));
            return;
        }

        const created = await res.json();
        const failed = reqPicker.files.length
            ? await uploadFiles(`/api/help-requests/${created.id}/attachments`, reqPicker.files,
                (i, n) => { submitBtn.textContent = `Файл ${i} из ${n}…`; })
            : [];

        haptic('success');
        showToast('Запрос опубликован');
        closeCreateHelpModal();
        document.getElementById('reqTopic').value = '';
        document.getElementById('reqDesc').value = '';
        loadHelpFeed();
        if (failed.length) showMessage('Запрос опубликован, но часть файлов не загрузилась:\n' + failed.join('\n'));
    } catch (err) {
        showMessage('Ошибка публикации запроса');
    } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Опубликовать';
    }
}

// --- Профиль: мои заявки ---

const REQUEST_STATUS_VIEW = {
    open: { label: 'В поиске', cls: 'status-open' },
    in_progress: { label: 'Вам помогают', cls: 'status-in_progress' },
    closed: { label: 'Решён', cls: 'status-closed' },
    cancelled: { label: 'Отменена', cls: 'status-muted' },
    removed: { label: 'Скрыта модератором', cls: 'status-muted' },
};

function helperBoxHtml(req) {
    if (req.status !== 'in_progress' || !req.helper_id) return '';
    const name = escapeHtml(req.helper_name || 'Студент МАИ');
    const username = safeUsername(req.helper_username);
    const chat = username
        ? `<button type="button" class="btn-control btn-chat" style="flex: 0 0 auto;" onclick="openChat('${username}')">💬 Написать</button>`
        : '';
    const hint = username ? `@${escapeHtml(username)}` : 'напишет вам сам';
    return `
      <div class="helper-box">
        <div class="helper-text">Помогает <b>${name}</b><br><small>${hint}</small></div>
        ${chat}
      </div>`;
}

function requestControlsHtml(req) {
    const resolve = `<button class="btn-control btn-success" onclick="changeRequestStatus(${req.id}, 'closed')">✓ Вопрос решён</button>`;
    const cancel = `<button class="btn-control btn-cancel" onclick="changeRequestStatus(${req.id}, 'cancelled')">Отменить</button>`;
    const reopen = `<button class="btn-control btn-reopen" onclick="changeRequestStatus(${req.id}, 'open')">↩ Вернуть в поиск</button>`;

    // Переходы как на сервере: open -> closed/cancelled, in_progress -> open/closed/cancelled
    if (req.status === 'open') return `<div class="my-request-controls">${resolve}${cancel}</div>`;
    if (req.status === 'in_progress') return `<div class="my-request-controls">${resolve}${reopen}${cancel}</div>`;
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
            container.innerHTML = '<div class="status-box">У вас пока нет запросов о помощи</div>';
            return;
        }

        container.innerHTML = requests.map(req => {
            const view = REQUEST_STATUS_VIEW[req.status] || { label: req.status, cls: 'status-muted' };
            const active = req.status === 'open' || req.status === 'in_progress';
            return `
              <article class="request-card">
                <div class="my-request-head">
                  <span class="badge-subj">${escapeHtml(req.subject_name)}</span>
                  <span class="my-request-tools">
                    <span class="status-pill ${view.cls}">${escapeHtml(view.label)}</span>
                    <button type="button" class="icon-btn icon-btn-xs" title="Убрать запрос" aria-label="Убрать запрос"
                            onclick="hideMyRequest(${req.id}, '${req.status}')">✕</button>
                  </span>
                </div>
                <div class="request-topic">${escapeHtml(req.topic)}</div>
                <div class="request-desc request-desc-full">${escapeHtml(req.description)}</div>
                ${attachmentsHtml(req.attachments, { canRemove: active })}
                ${helperBoxHtml(req)}
                ${requestControlsHtml(req)}
              </article>`;
        }).join('');
    } catch (err) {
        console.error('Ошибка моих заявок:', err);
        container.innerHTML = '<div class="status-box">Не удалось загрузить ваши запросы</div>';
    }
}

// Убрать свой запрос: открытый или взятый отменяется (помощнику придёт уведомление), запрос пропадает из списка
async function hideMyRequest(requestId, status) {
    const active = status === 'open' || status === 'in_progress';
    const text = active
        ? (status === 'in_progress'
            ? 'Убрать запрос? Он будет отменён, помощник получит уведомление.'
            : 'Убрать запрос? Он пропадёт из общей ленты.')
        : 'Убрать запрос из списка?';
    if (!await askConfirm(text)) return;
    try {
        const res = await apiFetch(`/api/help-requests/${requestId}`, { method: 'DELETE' });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось убрать запрос'));
            return;
        }
        haptic('success');
        showToast('Запрос убран');
    } catch (e) {
        showMessage('Сетевая ошибка');
    }
    loadMyRequests();
    loadHelpFeed();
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
            if (newStatus === 'closed') showToast('Отлично! Помощник получил +1 к рейтингу');
        } else {
            showMessage(await readError(res, 'Не удалось изменить статус'));
        }
    } catch (e) {
        showMessage('Сетевая ошибка');
    }
    loadMyRequests();
}

// --- Рейтинг помощников ---

let ratingCache = null;

function ratingRowsHtml(items) {
    return items.map(item => `
      <div class="rating-row ${item.is_me ? 'is-me' : ''}">
        <span class="rating-place">${item.place}</span>
        <span class="rating-name">${escapeHtml(item.name)}${item.is_me ? ' (вы)' : ''}</span>
        <span class="rating-score">${item.helped}</span>
      </div>`).join('');
}

function helpedWord(n) {
    const mod10 = n % 10, mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'вопрос';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'вопроса';
    return 'вопросов';
}

async function loadRating() {
    const card = document.getElementById('ratingCard');
    try {
        const res = await apiFetch('/api/help/rating?limit=50');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        ratingCache = await res.json();
    } catch (e) {
        card.hidden = true;
        return;
    }

    const { top, me } = ratingCache;
    card.hidden = false;
    const meLine = me
        ? `<div class="rating-me">Вы помогли решить <b>${me.helped} ${helpedWord(me.helped)}</b>${me.helped ? ` · ${me.place} место` : '. Откликнитесь на запрос ниже!'}</div>`
        : '';
    card.innerHTML = `
      <div class="rating-head">
        <span class="rating-title">🏆 Лучшие помощники</span>
        ${top.length > 3 ? '<button type="button" class="link-btn" onclick="openRatingModal()">Весь рейтинг</button>' : ''}
      </div>
      ${top.length
        ? `<div class="rating-list">${ratingRowsHtml(top.slice(0, 3))}</div>`
        : '<div class="card-hint" style="margin: 0;">Пока никто не помог. Станьте первым!</div>'}
      ${meLine}`;
    if (typeof renderProfileRating === 'function') renderProfileRating(me);
}

function openRatingModal() {
    if (!ratingCache) return;
    document.getElementById('ratingFull').innerHTML =
        `<div class="rating-list" style="margin-bottom: 14px;">${ratingRowsHtml(ratingCache.top)}</div>`;
    document.getElementById('modalRating').classList.add('active');
}

function closeRatingModal() {
    document.getElementById('modalRating').classList.remove('active');
}

// --- Обработчики кликов ---

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('helpRequestsFeed').addEventListener('click', e => {
        if (e.target.closest('[data-action]')) return; // тап по файлу не открывает отклик
        const card = e.target.closest('.request-card.is-clickable');
        if (card) openRespondModal(parseInt(card.dataset.requestId, 10));
    });
    document.getElementById('myRequestsContainer').addEventListener('click', async e => {
        const btn = e.target.closest('[data-action="remove-file"]');
        if (btn && await deleteAttachmentById(parseInt(btn.dataset.fileId, 10))) loadMyRequests();
    });
});
