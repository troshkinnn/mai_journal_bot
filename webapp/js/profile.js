// profile.js: профиль — свой ID, рейтинг помощи, назначение ролей в группе.

async function loadProfile() {
    if (!ratingCache) await loadRating();
    else renderProfileRating(ratingCache.me);
    refreshRolesSection();
    loadStats();
}

// ===== Статистика и продуктивность =====

async function loadStats() {
    const card = document.getElementById('statsCard');
    if (!currentUserId()) {
        card.hidden = true;
        return;
    }
    let s;
    try {
        const res = await apiFetch('/api/me/stats');
        if (!res.ok) throw new Error();
        s = await res.json();
    } catch (e) {
        card.hidden = true;
        return;
    }
    card.hidden = false;
    const p = s.productivity;
    const ringColor = p === null ? 'var(--muted)' : p >= 80 ? 'var(--success)' : p >= 50 ? 'var(--warning)' : 'var(--danger)';
    const verdict = p === null ? 'Пока нечего считать'
        : p >= 90 ? 'Отлично, так держать!'
        : p >= 70 ? 'Хороший темп'
        : p >= 50 ? 'Есть что подтянуть'
        : 'Пора нагонять';
    let exam = '';
    if (s.next_exam) {
        const [y, m, d] = s.next_exam.date.split('-').map(Number);
        const days = Math.round((new Date(y, m - 1, d) - new Date(new Date().toDateString())) / 86400000);
        exam = `
          <button type="button" class="stats-exam" onclick="jumpToDate('${s.next_exam.date}')">
            🎓 <span><b>${escapeHtml(s.next_exam.name)}</b><br>
            <small>${d} ${MONTHS_GEN[m - 1]} · через ${days} дн. · экзаменов впереди: ${s.exams_left}</small></span>
          </button>`;
    }
    card.innerHTML = `
      <div class="stats-head">
        <div class="stats-ring" style="--p: ${p ?? 0}; --ring: ${ringColor}">
          <span>${p === null ? '—' : p + '%'}</span>
        </div>
        <div>
          <div class="card-title" style="margin: 0;">Продуктивность</div>
          <div class="card-hint" style="margin: 2px 0 0;">${verdict}<br>заданий сдано в срок</div>
        </div>
      </div>
      <div class="stats-grid">
        <div class="stat"><b>${s.homework_done}</b><span>выполнено из ${s.homework_total}</span></div>
        <div class="stat"><b class="ok">${s.homework_on_time}</b><span>в срок</span></div>
        <div class="stat"><b class="${s.homework_overdue ? 'bad' : ''}">${s.homework_overdue}</b><span>просрочено</span></div>
        <div class="stat"><b>${s.homework_active}</b><span>в работе</span></div>
        <div class="stat"><b>${s.helped}</b><span>помог другим</span></div>
        <div class="stat"><b>${s.solved_for_me}/${s.asked}</b><span>мне помогли</span></div>
      </div>
      ${exam}`;
}

function renderProfileRating(me) {
    const el = document.getElementById('profRating');
    if (!el) return;  // счётчик помощи теперь в блоке статистики
    if (!me) {
        el.textContent = '—';
        return;
    }
    el.textContent = me.helped ? `${me.helped} ${helpedWord(me.helped)} · ${me.place} место` : 'Пока 0';
}

async function copyMyId() {
    const id = currentUserId();
    if (!id) {
        showMessage('Откройте приложение из Telegram');
        return;
    }
    try {
        await navigator.clipboard.writeText(String(id));
        showToast('ID скопирован');
    } catch (e) {
        showMessage(`Ваш Telegram ID: ${id}`);
    }
}

// ===== Роли =====

function refreshRolesSection() {
    const section = document.getElementById('rolesSection');
    const roles = userInfo?.assignable_roles || [];
    const visible = roles.length > 0 && !!currentGroupId;
    section.hidden = !visible;
    if (!visible) return;

    const select = document.getElementById('roleSelect');
    const current = select.value;
    // Сначала самые «сильные» роли, которые можно выдать
    select.innerHTML = [...roles].reverse()
        .map(r => `<option value="${r}">${escapeHtml(ROLE_LABELS[r] || r)}</option>`)
        .join('');
    if (roles.includes(current)) select.value = current;
    if (document.getElementById('screen-profile').classList.contains('active')) loadMembers();
}

async function loadMembers() {
    const box = document.getElementById('membersList');
    try {
        const res = await apiFetch(`/api/groups/${currentGroupId}/members`);
        if (!res.ok) throw new Error(await readError(res, 'Ошибка'));
        const members = await res.json();
        if (!members.length) {
            box.innerHTML = '';
            return;
        }
        box.innerHTML = members.map(m => {
            const name = m.full_name || 'Без имени';
            const sub = [m.username ? '@' + m.username : null, m.telegram_id].filter(Boolean).join(' · ');
            return `
              <button type="button" class="member-row" data-tg-id="${m.telegram_id}" title="Подставить ID в форму">
                <span class="member-name">${escapeHtml(name)}<small>${escapeHtml(sub)}</small></span>
                <span class="role-pill ${m.role === 'student' ? 'is-student' : ''}">${escapeHtml(ROLE_LABELS[m.role] || m.role)}</span>
              </button>`;
        }).join('');
    } catch (e) {
        box.innerHTML = '';
    }
}

async function submitRole(e) {
    e.preventDefault();
    const input = document.getElementById('roleTgId');
    const telegramId = parseInt(input.value.trim(), 10);
    const role = document.getElementById('roleSelect').value;
    if (!telegramId) {
        showMessage('Введите числовой Telegram ID');
        return;
    }
    const label = ROLE_LABELS[role] || role;
    if (!await askConfirm(`Назначить пользователя ${telegramId} — ${label.toLowerCase()} в группе ${currentGroupName}?`)) return;

    try {
        const res = await apiFetch('/api/roles', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ telegram_id: telegramId, group_id: currentGroupId, role })
        });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось назначить роль'));
            return;
        }
        const member = await res.json();
        haptic('success');
        showToast(`${member.full_name || telegramId}: ${label.toLowerCase()}`);
        input.value = '';
        loadMembers();
        if (telegramId === currentUserId()) await refreshUserInfo();
    } catch (err) {
        showMessage('Сетевая ошибка');
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('membersList').addEventListener('click', e => {
        const row = e.target.closest('.member-row[data-tg-id]');
        if (!row) return;
        const input = document.getElementById('roleTgId');
        input.value = row.dataset.tgId;
        input.focus();
    });
});
