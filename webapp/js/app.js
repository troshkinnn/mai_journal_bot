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

// Пользователь Telegram (вне Telegram null: изменяющие запросы сервер всё равно отклонит)
function getTgUser() {
  return tg?.initDataUnsafe?.user || null;
}

function currentUserId() {
  return getTgUser()?.id || null;
}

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

// --- 2. Логика групп ---
async function loadAllGroupsCatalog() {
  const badge = document.getElementById('groupCountBadge');
  try {
    const res = await apiFetch('/api/groups');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    allGroups = await res.json();
    badge.textContent = `Доступно групп с сайта МАИ: ${allGroups.length}`;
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
        <button type="button" class="btn-submit" id="btnAddGroupFromSearch">
          ➕ Добавить «${escapeHtml(query)}» и загрузить пары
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

function rememberGroup(groupId, groupName) {
  currentGroupId = groupId;
  currentGroupName = groupName;
  localStorage.setItem('user_group_id', groupId);
  localStorage.setItem('user_group_name', groupName);
  document.getElementById('profGroupName').textContent = groupName;
  const course = courseFromGroupName(groupName);
  if (course) document.getElementById('reqCourse').value = String(course);
}

async function selectGroupAndSave(groupId, groupName) {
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

// Всё, что зависит от группы: предметы, права, расписание, дедлайны
async function loadGroupData(groupInfo = null) {
  await fetchSubjectsForSelects();
  await refreshHomeworkPermissions(groupInfo);
  await loadDeadlines();
  await renderSchedule();
}

// --- 3. Навигация между табами ---
function switchTab(screenId, element = null) {
  document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));

  document.getElementById('screen-' + screenId).classList.add('active');
  (element || document.querySelector(`.nav-item[data-screen="${screenId}"]`))?.classList.add('active');
  window.scrollTo({ top: 0, behavior: 'instant' });

  if (screenId === 'deadlines') loadDeadlines();
  if (screenId === 'help') loadHelpFeed();
  if (screenId === 'profile') loadMyRequests();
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
  } catch (e) {
    console.error('Ошибка загрузки предметов:', e);
  }
}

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

// --- 8. Инициализация приложения ---
async function initApp() {
  const user = getTgUser();
  if (user) {
    const name = [user.first_name, user.last_name].filter(Boolean).join(' ');
    document.getElementById('profName').textContent = name || 'Студент МАИ';
    document.getElementById('profId').textContent = `ID: ${user.id}`;
  }

  document.getElementById('groupsListContainer').addEventListener('click', e => {
    const btn = e.target.closest('.group-item-btn[data-group-id]');
    if (!btn) return;
    const group = allGroups.find(g => g.id === parseInt(btn.dataset.groupId, 10));
    if (group) selectGroupAndSave(group.id, group.name);
  });

  await loadAllGroupsCatalog();

  // Группа на сервере главнее сохранённой в браузере: её могли сменить на другом устройстве
  const info = await fetchMyGroupInfo();
  if (info?.has_group) rememberGroup(info.group_id, info.group_name);

  if (currentGroupId && currentGroupName) {
    rememberGroup(currentGroupId, currentGroupName);
    await loadGroupData(info);
  } else {
    openGroupSelectModal(false);
  }
}

document.addEventListener('DOMContentLoaded', initApp);
