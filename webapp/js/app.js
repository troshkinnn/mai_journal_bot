// app.js: глобальное состояние, тема, даты, выбор группы, вкладки, инициализация.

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

// Ответ GET /api/user/{id}/group: роль, права, лимит загрузки (null вне Telegram)
let userInfo = null;

const ROLE_LABELS = {
  student: 'Студент',
  zam_starosty: 'Заместитель старосты',
  starosta: 'Староста',
  curator: 'Куратор',
};

// Пользователь Telegram (вне Telegram null: изменяющие запросы сервер всё равно отклонит)
function getTgUser() {
  return tg?.initDataUnsafe?.user || null;
}

function currentUserId() {
  return getTgUser()?.id || null;
}

// ===== Тема =====

function getTheme() {
  return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

function setTheme(theme) {
  theme = theme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  try { localStorage.setItem('theme', theme); } catch (e) {}
  syncThemeControls();
  haptic('light');
}

function toggleTheme() {
  setTheme(getTheme() === 'dark' ? 'light' : 'dark');
}

function syncThemeControls() {
  const theme = getTheme();
  document.querySelectorAll('[data-theme-option]').forEach(btn => {
    const active = btn.dataset.themeOption === theme;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-checked', String(active));
    btn.setAttribute('role', 'radio');
  });
  // Цвет шапки и фона Telegram под тему приложения
  const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  if (tg && bg && telegramVersionAtLeast('6.1')) {
    try {
      tg.setHeaderColor(bg);
      tg.setBackgroundColor(bg);
      if (telegramVersionAtLeast('7.10')) tg.setBottomBarColor(bg);
    } catch (e) {}
  }
}

// ===== Мелкие помощники =====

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

// Курс из названия группы МАИ: «М8О-108БВ-26» -> 1
function courseFromGroupName(name) {
  const match = /-(\d)/.exec(name || '');
  return match ? parseInt(match[1], 10) : null;
}

let toastTimer = null;
function showToast(text) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2400);
}

function maxUploadBytes() {
  return (userInfo?.max_upload_mb || 10) * 1024 * 1024;
}

// ===== Группы =====

async function loadAllGroupsCatalog() {
  const badge = document.getElementById('groupCountBadge');
  try {
    const res = await apiFetch('/api/groups');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    allGroups = await res.json();
    badge.textContent = `Групп в каталоге: ${allGroups.length}`;
    renderGroupsList(allGroups);
  } catch (err) {
    badge.textContent = 'Ошибка загрузки групп';
  }
}

async function syncCatalogFromMAI() {
  const badge = document.getElementById('groupCountBadge');
  badge.textContent = '⏳ Загрузка всех групп с сайта mai.ru...';
  try {
    const res = await apiFetch('/api/groups/sync-catalog', { method: 'POST' });
    if (!res.ok) {
      showMessage(await readError(res, 'Не удалось обновить каталог групп'));
    } else {
      haptic('success');
    }
  } catch (err) {
    showMessage('Не удалось синхронизировать каталог с mai.ru');
  }
  await loadAllGroupsCatalog();
}

function renderGroupsList(list) {
  const container = document.getElementById('groupsListContainer');
  if (!list || list.length === 0) {
    container.innerHTML = '<div class="group-list-empty">Ничего не найдено</div>';
    return;
  }

  // Список может содержать тысячи групп, показываем первые 200 (дальше помогает поиск)
  container.innerHTML = list.slice(0, 200).map(g => `
    <button type="button" class="group-item-btn ${g.id === currentGroupId ? 'selected' : ''}" data-group-id="${g.id}">
      <span>${escapeHtml(g.name)}</span>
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
      <div class="group-list-empty">
        <p>Группы «<b>${escapeHtml(query)}</b>» пока нет в каталоге</p>
        <button type="button" class="btn btn-primary btn-block" id="btnAddGroupFromSearch">
          Добавить «${escapeHtml(query)}» и загрузить пары
        </button>
      </div>
    `;
    document.getElementById('btnAddGroupFromSearch').onclick = () => addNewGroupFromInput(query);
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
    if (!res.ok) {
      showMessage(await readError(res, 'Не удалось добавить группу'));
      return;
    }
    const newGroup = await res.json();
    if (!allGroups.some(g => g.id === newGroup.id)) allGroups.push(newGroup);
    await selectGroupAndSave(newGroup.id, newGroup.name);
  } catch (err) {
    showMessage('Не удалось добавить группу');
  }
}

function openGroupSelectModal(canCancel = true) {
  document.getElementById('btnCloseGroupModal').style.display = canCancel ? '' : 'none';
  document.getElementById('btnSyncCatalog').hidden = !userInfo?.is_owner;
  document.getElementById('groupSearchInput').value = '';
  renderGroupsList(allGroups);
  document.getElementById('groupSelectModal').classList.add('active');
}

function closeGroupSelectModal() {
  if (currentGroupId) {
    document.getElementById('groupSelectModal').classList.remove('active');
  }
}

function rememberGroup(groupId, groupName) {
  currentGroupId = groupId;
  currentGroupName = groupName;
  localStorage.setItem('user_group_id', groupId);
  localStorage.setItem('user_group_name', groupName);
  document.getElementById('profGroupName').textContent = groupName;
  document.getElementById('headerGroup').textContent = groupName;
  document.getElementById('groupPill').textContent = groupName;
  const course = courseFromGroupName(groupName);
  if (course) document.getElementById('reqCourse').value = String(course);
}

async function selectGroupAndSave(groupId, groupName) {
  const changed = groupId !== currentGroupId;
  if (changed && userInfo?.can_manage_homework && !userInfo?.is_owner) {
    const ok = await askConfirm('При смене группы права представителя в текущей группе снимутся. Продолжить?');
    if (!ok) return;
  }

  rememberGroup(groupId, groupName);
  document.getElementById('groupSelectModal').classList.remove('active');
  haptic('success');

  const user = getTgUser();
  if (user) {
    const payload = {
      group_id: groupId,
      username: user.username || null,
      full_name: [user.first_name, user.last_name].filter(Boolean).join(' ') || null
    };
    try {
      const res = await apiFetch('/api/user/select-group', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) showMessage(await readError(res, 'Группа выбрана только на этом устройстве'));
    } catch (err) {
      console.error('Ошибка сохранения группы на сервере:', err);
    }
  }

  await loadGroupData();
}

// Всё, что зависит от группы: права, предметы, дедлайны, расписание
async function loadGroupData() {
  await refreshUserInfo();
  await fetchSubjectsForSelects();
  await loadDeadlines();
  await renderSchedule();
  loadMaterials();
}

// ===== Пользователь и права =====

// Группа и права пользователя с сервера (null вне Telegram или при ошибке)
async function fetchMyGroupInfo() {
  const userId = currentUserId();
  if (!userId) return null;
  try {
    const res = await apiFetch(`/api/user/${userId}/group`);
    return res.ok ? await res.json() : null;
  } catch (e) {
    return null;
  }
}

// Обновляет права во всём интерфейсе: кнопки ДЗ, раздел ролей, лимиты файлов
async function refreshUserInfo(info = undefined) {
  userInfo = info === undefined ? await fetchMyGroupInfo() : info;
  const role = userInfo?.has_group ? userInfo.role : null;
  const pill = document.getElementById('profRole');
  pill.hidden = !role && !userInfo?.is_owner;
  pill.textContent = userInfo?.is_owner ? 'Основатель' : (ROLE_LABELS[role] || '');
  refreshHomeworkPermissions();
  if (typeof refreshRolesSection === 'function') refreshRolesSection();
}

// --- Навигация между вкладками ---
function switchTab(screenId, element = null) {
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));

  document.getElementById('screen-' + screenId).classList.add('active');
  (element || document.querySelector(`.nav-item[data-screen="${screenId}"]`))?.classList.add('active');
  window.scrollTo({ top: 0, behavior: 'instant' });
  haptic('light');

  if (screenId === 'deadlines') { loadDeadlines(); if (studyTab === 'materials') loadMaterials(); }
  if (screenId === 'help') { loadHelpFeed(); loadRating(); }
  if (screenId === 'profile') { loadMyRequests(); loadProfile(); }
}

async function fetchSubjectsForSelects() {
  if (!currentGroupId) return;
  try {
    const res = await apiFetch(`/api/subjects/${currentGroupId}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    cachedSubjects = await res.json();

    const options = cachedSubjects.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
    document.getElementById('filterSubject').innerHTML = '<option value="">Все предметы</option>' + options;
    document.getElementById('reqSubject').innerHTML = options;
    fillMaterialSubjects();
  } catch (e) {
    console.error('Ошибка загрузки предметов:', e);
  }
}

// --- Инициализация приложения ---
async function initApp() {
  syncThemeControls();

  const user = getTgUser();
  if (user) {
    const name = [user.first_name, user.last_name].filter(Boolean).join(' ') || 'Студент МАИ';
    document.getElementById('profName').textContent = name;
    document.getElementById('profAvatar').textContent = name.trim().charAt(0).toUpperCase() || 'М';
    document.getElementById('profId').textContent = `ID: ${user.id} · скопировать`;
  }

  document.getElementById('groupsListContainer').addEventListener('click', e => {
    const btn = e.target.closest('.group-item-btn[data-group-id]');
    if (!btn) return;
    const group = allGroups.find(g => g.id === parseInt(btn.dataset.groupId, 10));
    if (group) selectGroupAndSave(group.id, group.name);
  });

  // Группа на сервере главнее сохранённой в браузере: её могли сменить на другом устройстве
  // или назначить вместе с ролью через бота
  const [, info] = await Promise.all([loadAllGroupsCatalog(), fetchMyGroupInfo()]);
  if (info?.has_group) rememberGroup(info.group_id, info.group_name);

  if (currentGroupId && currentGroupName) {
    rememberGroup(currentGroupId, currentGroupName);
    await refreshUserInfo(info);
    await fetchSubjectsForSelects();
    await loadDeadlines();
    await renderSchedule();
  } else {
    await refreshUserInfo(info);
    openGroupSelectModal(false);
  }
}

// Вернулись в приложение (например, после назначения роли в боте): обновляем права
document.addEventListener('visibilitychange', async () => {
  if (document.visibilityState !== 'visible' || !currentUserId()) return;
  const info = await fetchMyGroupInfo();
  if (info?.has_group && info.group_id !== currentGroupId) {
    rememberGroup(info.group_id, info.group_name);
    await refreshUserInfo(info);
    await fetchSubjectsForSelects();
    await loadDeadlines();
    await renderSchedule();
  } else {
    await refreshUserInfo(info);
    if (document.getElementById('screen-deadlines').classList.contains('active')) renderDeadlines();
  }
});

document.addEventListener('DOMContentLoaded', initApp);
