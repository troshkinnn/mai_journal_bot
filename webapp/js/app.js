// app.js: глобальное состояние, даты, выбор группы, вкладки, инициализация.

const tg = window.Telegram?.WebApp;
if (tg) {
  tg.ready();
  tg.expand();
}

let allGroups = [];
let currentGroupId = parseInt(localStorage.getItem('user_group_id')) || null;
let currentGroupName = localStorage.getItem('user_group_name') || '';

let cachedSubjects = [];
let selectedRequest = null;
let currentMonday = getMonday(new Date());
let calendarDate = new Date();

// Форматирование даты в локальный YYYY-MM-DD без сдвига в UTC
function toDateKey(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function getMonday(d) {
  const date = new Date(d);
  const day = date.getDay(); // 0 - вс, 1 - пн
  const diff = day === 0 ? -6 : 1 - day;
  date.setDate(date.getDate() + diff);
  date.setHours(0, 0, 0, 0);
  return date;
}

function formatDate(d) {
  return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
}

function escapeHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// --- 2. Логика групп ---
async function loadAllGroupsCatalog() {
  const badge = document.getElementById('groupCountBadge');
  try {
    const res = await apiFetch('/api/groups');
    if (res.ok) {
      allGroups = await res.json();
      badge.textContent = `Доступно групп с сайта МАИ: ${allGroups.length}`;
      renderGroupsList(allGroups);
    }
  } catch (err) {
    badge.textContent = 'Ошибка загрузки групп';
  }
}

async function syncCatalogFromMAI() {
  const badge = document.getElementById('groupCountBadge');
  badge.textContent = '⏳ Загрузка всех групп с сайта mai.ru...';
  try {
    const res = await apiFetch('/api/groups/sync-catalog', { method: 'POST' });
    if (res.ok) {
      await loadAllGroupsCatalog();
      if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
    }
  } catch (err) {
    alert('Не удалось синхронизировать каталог с mai.ru');
    await loadAllGroupsCatalog();
  }
}

function renderGroupsList(list) {
  const container = document.getElementById('groupsListContainer');
  if (!list || list.length === 0) {
    container.innerHTML = '<div style="text-align:center; color:var(--hint-color); padding:16px;">Ничего не найдено</div>';
    return;
  }

  container.innerHTML = list.map(g => `
    <button
      type="button"
      class="group-item-btn ${g.id === currentGroupId ? 'selected' : ''}"
      onclick="selectGroupAndSave(${g.id}, '${g.name}')"
    >
      <span>${g.name}</span>
      ${g.id === currentGroupId ? '<span>✓</span>' : ''}
    </button>
  `).join('');
}

function filterGroupsList(searchText) {
  const query = searchText.trim().toUpperCase();
  const filtered = allGroups.filter(g => g.name.toUpperCase().includes(query));

  if (filtered.length === 0 && query.length >= 3) {
    const container = document.getElementById('groupsListContainer');
    container.innerHTML = `
      <div style="text-align: center; padding: 14px 6px;">
        <p style="font-size: 13px; color: var(--hint-color); margin-bottom: 12px;">
          Группы "<b>${query}</b>" пока нет в каталоге
        </p>
        <button type="button" class="btn-submit" style="padding: 10px; font-size: 13px;" onclick="addNewGroupFromInput('${query}')">
          ➕ Добавить "${query}" и загрузить пары
        </button>
      </div>
    `;
    return;
  }

  renderGroupsList(filtered);
}

async function addNewGroupFromInput(groupName) {
  try {
    const res = await apiFetch('/api/groups/find-or-create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: groupName })
    });
    if (res.ok) {
      const newGroup = await res.json();
      allGroups.push(newGroup);
      await selectGroupAndSave(newGroup.id, newGroup.name);
    }
  } catch (err) {
    alert('Не удалось добавить группу');
  }
}

function openGroupSelectModal(canCancel = true) {
  document.getElementById('btnCloseGroupModal').style.display = canCancel ? 'block' : 'none';
  document.getElementById('groupSearchInput').value = '';
  renderGroupsList(allGroups);
  document.getElementById('groupSelectModal').classList.add('active');
}

function closeGroupSelectModal() {
  if (currentGroupId) {
    document.getElementById('groupSelectModal').classList.remove('active');
  }
}

async function selectGroupAndSave(groupId, groupName) {
  currentGroupId = groupId;
  currentGroupName = groupName;
  localStorage.setItem('user_group_id', groupId);
  localStorage.setItem('user_group_name', groupName);

  document.getElementById('profGroupName').textContent = groupName;
  document.getElementById('groupSelectModal').classList.remove('active');

  if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');

  const user = tg?.initDataUnsafe?.user;
  const payload = {
    telegram_id: user?.id || 1235060630,
    group_id: groupId,
    username: user?.username || null,
    full_name: user?.first_name ? `${user.first_name} ${user.last_name || ''}`.trim() : 'Студент МАИ'
  };

  try {
    await apiFetch('/api/user/select-group', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
  } catch (err) {
    console.error('Ошибка сохранения на сервере:', err);
  }

  await fetchSubjectsForSelects();
  await refreshHomeworkPermissions();
  await renderSchedule();
  await loadDeadlines();
}

// --- 3. Навигация между табами ---
function switchTab(screenId, element) {
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));

  document.getElementById('screen-' + screenId).classList.add('active');
  element.classList.add('active');
  window.scrollTo({ top: 0, behavior: 'instant' });

  if (screenId === 'deadlines') loadDeadlines();
  if (screenId === 'help') loadHelpFeed();
  if (screenId === 'profile') loadMyRequests();
}

async function fetchSubjectsForSelects() {
  if (!currentGroupId) return;
  try {
    const res = await apiFetch(`/api/subjects/${currentGroupId}`);
    cachedSubjects = await res.json();

    const filterSelect = document.getElementById('filterSubject');
    const modalSelect = document.getElementById('reqSubject');

      filterSelect.innerHTML = '<option value="">Все предметы</option>' +
        cachedSubjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');

        modalSelect.innerHTML = cachedSubjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
  } catch (e) {
    console.error('Ошибка загрузки предметов:', e);
  }
}

// --- 8. Инициализация приложения ---
async function initApp() {
  const user = tg?.initDataUnsafe?.user;
  const userId = user?.id || 1235060630;

  if (user) {
    const name = user.first_name + (user.last_name ? ` ${user.last_name}` : '');
    document.getElementById('profName').textContent = name;
    document.getElementById('profId').textContent = `ID: ${user.id}`;
  }

  await loadAllGroupsCatalog();

  if (!currentGroupId) {
    try {
      const res = await apiFetch(`/api/user/${userId}/group`);
      if (res.ok) {
        const data = await res.json();
        if (data.has_group) {
          currentGroupId = data.group_id;
          currentGroupName = data.group_name;
          localStorage.setItem('user_group_id', currentGroupId);
          localStorage.setItem('user_group_name', currentGroupName);
        }
      }
    } catch (e) {}
  }

  if (currentGroupId && currentGroupName) {
    document.getElementById('profGroupName').textContent = currentGroupName;
    await fetchSubjectsForSelects();
    await refreshHomeworkPermissions();
    await renderSchedule();
  } else {
    openGroupSelectModal(false);
  }
}

document.addEventListener("DOMContentLoaded", initApp);
