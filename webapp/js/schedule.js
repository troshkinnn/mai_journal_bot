// schedule.js: расписание недели, навигация по неделям и календарь.
// Тап по паре открывает шторку с заданиями по предмету (openSubjectHomework из deadlines.js).

// Номер пары по времени начала (сетка МАИ); если время нестандартное — порядковый номер в дне
const PAIR_STARTS = ['09:00', '10:45', '13:00', '14:45', '16:30', '18:15', '20:00'];
const DAY_NAMES = ['ПН', 'ВТ', 'СР', 'ЧТ', 'ПТ', 'СБ', 'ВС'];
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
                    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

function pairNumber(lesson, indexInDay) {
  const i = PAIR_STARTS.indexOf(lesson.time_start);
  return i >= 0 ? i + 1 : indexInDay + 1;
}

const SESSION_TYPES = ['ЭКЗАМЕН', 'ЗАЧЕТ', 'ДИФ. ЗАЧЕТ', 'КОНСУЛЬТАЦИЯ'];

function isSessionLesson(lesson) {
  return SESSION_TYPES.includes((lesson.lesson_type || '').toUpperCase());
}

function lessonTypeLabel(type) {
  const map = {
    'ЛК': 'Лекция', 'ПЗ': 'Практика', 'ЛР': 'Лабораторная', 'СР': 'Сам. работа',
    'ЭКЗАМЕН': 'Экзамен', 'ЗАЧЕТ': 'Зачёт', 'ДИФ. ЗАЧЕТ': 'Диф. зачёт', 'КОНСУЛЬТАЦИЯ': 'Консультация',
  };
  if (!type) return 'Пара';
  return map[type] || type.charAt(0) + type.slice(1).toLowerCase();
}

// «9–15 ноября» или «28 окт.–3 нояб.»
function weekRangeLabel(monday, sunday) {
  if (monday.getMonth() === sunday.getMonth()) {
    return `${monday.getDate()}–${sunday.getDate()} ${MONTHS_GEN[sunday.getMonth()]}`;
  }
  return `${formatDate(monday)}–${formatDate(sunday)}`;
}

function minutesOf(hhmm) {
  const [h, m] = (hhmm || '0:0').split(':').map(Number);
  return h * 60 + m;
}

function shiftWeek(offset) {
  currentMonday.setDate(currentMonday.getDate() + offset * 7);
  haptic('light');
  renderSchedule();
}

function goToToday() {
  currentMonday = getMonday(new Date());
  renderSchedule(new Date());
}

// Один обработчик на контейнер: карточки пар перерисовываются при каждой смене недели
function bindLessonTaps() {
  const container = document.getElementById('scheduleDaysContainer');
  if (container.dataset.bound) return;
  container.dataset.bound = '1';

  const open = card => openSubjectHomework(card.dataset.subject);
  container.addEventListener('click', e => {
    const card = e.target.closest('.lesson-card[data-subject]');
    if (card) open(card);
  });
  container.addEventListener('keydown', e => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const card = e.target.closest('.lesson-card[data-subject]');
    if (card) {
      e.preventDefault();
      open(card);
    }
  });
}

function lessonBadgeHtml(subjectName) {
  const count = activeHomeworkCount(subjectName);
  return count > 0
    ? `<span class="lesson-hw-badge" title="Невыполненных заданий: ${count}">📝 ${count}</span>`
    : '';
}

// Обновить значки «📝 N» без перезагрузки расписания (после отметки или создания задания)
function updateLessonBadges() {
  document.querySelectorAll('.lesson-card[data-subject]').forEach(card => {
    const slot = card.querySelector('.lesson-badge-slot');
    if (slot) slot.innerHTML = lessonBadgeHtml(card.dataset.subject);
  });
}

function lessonCardHtml(lesson, index, { isToday, nowMinutes }) {
  let state = '';
  if (isToday) {
    const start = minutesOf(lesson.time_start);
    const end = minutesOf(lesson.time_end);
    if (nowMinutes >= start && nowMinutes < end) state = 'is-now';
    else if (nowMinutes >= end) state = 'is-past';
  }
  const session = isSessionLesson(lesson) ? `is-session ${lesson.lesson_type === 'КОНСУЛЬТАЦИЯ' ? 'is-consult' : ''}` : '';
  return `
    <div class="lesson-card is-tappable ${state} ${session}" data-subject="${escapeHtml(lesson.name)}" role="button" tabindex="0"
         aria-label="${escapeHtml(lesson.name)}: задания по предмету">
      <span class="lesson-num">${pairNumber(lesson, index)}</span>
      <div class="lesson-title-row">
        <div class="lesson-title">${escapeHtml(lesson.name)}</div>
        <span class="lesson-badge-slot">${lessonBadgeHtml(lesson.name)}</span>
      </div>
      <div class="lesson-teacher">${escapeHtml(lesson.teacher_name || 'Преподаватель не указан')}</div>
      <div class="lesson-meta">
        <span>${escapeHtml(lesson.time_start)}–${escapeHtml(lesson.time_end)}</span>
        <span class="lesson-room">${escapeHtml(lesson.room || '—')}</span>
        <span class="lesson-type">${escapeHtml(lessonTypeLabel(lesson.lesson_type))}</span>
      </div>
    </div>`;
}

// --- Сессия: баннер с ближайшим экзаменом над расписанием ---
let examsCache = [];

async function loadSessionBanner() {
  const box = document.getElementById('sessionBanner');
  try {
    const res = await apiFetch(`/api/exams/${currentGroupId}`);
    examsCache = res.ok ? await res.json() : [];
  } catch (e) {
    examsCache = [];
  }
  const exams = examsCache.filter(e => e.lesson_type !== 'КОНСУЛЬТАЦИЯ');
  if (!exams.length) {
    box.innerHTML = '';
    return;
  }
  const next = exams[0];
  const [y, m, d] = next.date.split('-').map(Number);
  const examDate = new Date(y, m - 1, d);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((examDate - today) / 86400000);
  const when = days === 0 ? 'сегодня' : days === 1 ? 'завтра' : `через ${days} дн.`;
  box.innerHTML = `
    <button type="button" class="session-banner" onclick="jumpToDate('${next.date}')">
      <span class="session-icon">🎓</span>
      <span class="session-text">
        <span class="session-title">${escapeHtml(lessonTypeLabel(next.lesson_type))}: ${escapeHtml(next.name)}</span>
        <span class="session-sub">${d} ${MONTHS_GEN[m - 1]}, ${escapeHtml(next.time_start)} · ${when}${exams.length > 1 ? ` · всего ${exams.length}` : ''}</span>
      </span>
      <span class="session-arrow">›</span>
    </button>`;
}

function jumpToDate(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  const target = new Date(y, m - 1, d);
  currentMonday = getMonday(target);
  switchTab('schedule');
  renderSchedule(target);
}

// --- Отображение расписания ---
async function renderSchedule(targetDate = null) {
  if (!currentGroupId) return;
  bindLessonTaps();
  if (!document.getElementById('sessionBanner').dataset.loadedFor ||
      document.getElementById('sessionBanner').dataset.loadedFor !== String(currentGroupId)) {
    document.getElementById('sessionBanner').dataset.loadedFor = String(currentGroupId);
    loadSessionBanner();
  }

  const endOfWeek = new Date(currentMonday);
  endOfWeek.setDate(endOfWeek.getDate() + 6); // по воскресенье включительно

  const fromIso = toDateKey(currentMonday);
  const toIso = toDateKey(endOfWeek);

  document.getElementById('weekRangeTitle').textContent = weekRangeLabel(currentMonday, endOfWeek);

  const container = document.getElementById('scheduleDaysContainer');
  container.innerHTML = '<div class="status-box">Загружаем расписание…</div>';

  let lessons = [];
  let failed = false;
  try {
    const res = await apiFetch(`/api/schedule/${currentGroupId}?date_from=${fromIso}&date_to=${toIso}`);
    if (res.ok) lessons = await res.json();
    else failed = true;
  } catch (err) {
    failed = true;
    console.error('Ошибка загрузки пар:', err);
  }

  const now = new Date();
  const todayKey = toDateKey(now);
  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  let html = '';

  for (let i = 0; i < 7; i++) {
    const loopDate = new Date(currentMonday);
    loopDate.setDate(loopDate.getDate() + i);
    const dateKey = toDateKey(loopDate);
    const dayLessons = lessons.filter(l => l.date === dateKey);

    // Воскресенье показываем, только если в этот день есть занятия
    if (i === 6 && dayLessons.length === 0) continue;

    const isToday = dateKey === todayKey;
    const isTarget = targetDate && toDateKey(targetDate) === dateKey;
    const body = dayLessons.length
      ? dayLessons.map((l, idx) => lessonCardHtml(l, idx, { isToday, nowMinutes })).join('')
      : '<div class="day-empty">Пар нет</div>';

    html += `
      <section class="day-block ${isToday ? 'is-today' : ''} ${isTarget ? 'is-target' : ''}" id="day-${dateKey}">
        <div class="day-header">
          <span class="day-name">${DAY_NAMES[i]}</span>
          <span class="day-today">${isToday ? 'Сегодня' : ''}</span>
          <span class="day-date">${formatDate(loopDate)}</span>
        </div>
        ${body}
      </section>`;
  }

  if (lessons.length === 0) {
    html += `
      <div class="status-box">
        ${failed ? 'Не удалось загрузить расписание' : 'На эту неделю пары не найдены'}
        <div><button type="button" class="btn btn-ghost" onclick="forceRefreshCurrentSchedule()">Обновить с mai.ru</button></div>
      </div>`;
  }
  container.innerHTML = html;

  // Прокрутка к выбранному дню или к сегодняшнему
  const scrollKey = targetDate ? toDateKey(targetDate) : null;
  if (scrollKey) {
    setTimeout(() => {
      document.getElementById(`day-${scrollKey}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 80);
  }
}

async function forceRefreshCurrentSchedule() {
  if (!currentGroupId) return;
  const container = document.getElementById('scheduleDaysContainer');
  container.innerHTML = '<div class="status-box">Скачиваем расписание с сайта МАИ…</div>';
  try {
    const res = await apiFetch(`/api/schedule/sync/${currentGroupId}`, { method: 'POST' });
    if (!res.ok) showMessage(await readError(res, 'Не удалось обновить расписание'));
  } catch (e) {
    showMessage('Ошибка при обновлении расписания');
  }
  document.getElementById('sessionBanner').dataset.loadedFor = '';  // экзамены могли появиться
  await fetchSubjectsForSelects();
  await renderSchedule();
}

// --- Календарь ---
function openCalendar() {
  calendarDate = new Date(currentMonday);
  calendarDate.setDate(1);
  renderCalendar();
  document.getElementById('calendarModal').classList.add('active');
}

function closeCalendar() {
  document.getElementById('calendarModal').classList.remove('active');
}

function shiftMonth(offset) {
  calendarDate.setDate(1); // иначе 31 января + 1 месяц = 3 марта
  calendarDate.setMonth(calendarDate.getMonth() + offset);
  renderCalendar();
}

function renderCalendar() {
  const year = calendarDate.getFullYear();
  const month = calendarDate.getMonth();
  const monthNames = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
  document.getElementById('calMonthTitle').textContent = `${monthNames[month]} ${year}`;

  const grid = document.getElementById('calGrid');
  grid.innerHTML = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map(h => `<div class="cal-head">${h}</div>`).join('');

  const firstDay = new Date(year, month, 1).getDay();
  const totalDays = new Date(year, month + 1, 0).getDate();
  const shift = firstDay === 0 ? 6 : firstDay - 1;

  for (let i = 0; i < shift; i++) {
    grid.insertAdjacentHTML('beforeend', '<div class="cal-cell empty"></div>');
  }

  const today = new Date();
  for (let day = 1; day <= totalDays; day++) {
    const cellDate = new Date(year, month, day);
    const isToday = cellDate.toDateString() === today.toDateString();

    const cell = document.createElement('div');
    cell.className = `cal-cell ${isToday ? 'today' : ''}`;
    cell.textContent = day;
    cell.onclick = () => {
      closeCalendar();
      currentMonday = getMonday(new Date(year, month, day));
      renderSchedule(new Date(year, month, day));
    };
    grid.appendChild(cell);
  }
}
