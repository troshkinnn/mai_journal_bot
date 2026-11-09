// schedule.js: расписание недели, навигация по неделям и календарь.
// Тап по паре открывает шторку с заданиями по предмету (openSubjectHomework из deadlines.js).

function shiftWeek(offset) {
  currentMonday.setDate(currentMonday.getDate() + offset * 7);
  renderSchedule();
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
    ? `<span class="lesson-hw-badge" title="Актуальных заданий: ${count}">📝 ${count}</span>`
    : '';
}

// Обновить значки «📝 N» без перезагрузки расписания (после отметки или создания задания)
function updateLessonBadges() {
  document.querySelectorAll('.lesson-card[data-subject]').forEach(card => {
    const slot = card.querySelector('.lesson-badge-slot');
    if (slot) slot.innerHTML = lessonBadgeHtml(card.dataset.subject);
  });
}

// --- 1. Отображение расписания ---
async function renderSchedule(targetDate = null) {
  if (!currentGroupId) return;
  bindLessonTaps();

  const endOfWeek = new Date(currentMonday);
  endOfWeek.setDate(endOfWeek.getDate() + 6); // по воскресенье включительно

  const fromIso = toDateKey(currentMonday);
  const toIso = toDateKey(endOfWeek);

  document.getElementById('weekRangeTitle').textContent =
    `${formatDate(currentMonday)} — ${formatDate(endOfWeek)}`;

  const container = document.getElementById('scheduleDaysContainer');
  container.innerHTML = '<div class="status-box">Загрузка расписания с mai.ru...</div>';

  let lessons = [];
  try {
    const res = await apiFetch(`/api/schedule/${currentGroupId}?date_from=${fromIso}&date_to=${toIso}`);
    if (res.ok) {
      lessons = await res.json();
    }
  } catch (err) {
    console.error('Ошибка загрузки пар:', err);
  }

  container.innerHTML = '';
  const dayNames = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'];
  const todayStr = new Date().toDateString();

  for (let i = 0; i < 7; i++) {
    const loopDate = new Date(currentMonday);
    loopDate.setDate(loopDate.getDate() + i);
    const dateKey = toDateKey(loopDate);
    const dayLessons = lessons.filter(l => l.date === dateKey);

    // Воскресенье показываем, только если в этот день есть занятия
    if (i === 6 && dayLessons.length === 0) continue;

    const isTarget = targetDate && targetDate.toDateString() === loopDate.toDateString();
    const isToday = loopDate.toDateString() === todayStr;

    const dayEl = document.createElement('div');
    dayEl.className = `day-container ${isTarget || isToday ? 'highlight' : ''}`;
    dayEl.id = `day-${dateKey}`;

    let lessonsHtml = '';
    if (dayLessons.length === 0) {
      lessonsHtml = '<div class="day-empty">Занятий нет 🎉</div>';
    } else {
      lessonsHtml = dayLessons.map(lesson => `
        <div class="lesson-card is-tappable" data-subject="${escapeHtml(lesson.name)}" role="button" tabindex="0"
             aria-label="Задания по предмету ${escapeHtml(lesson.name)}">
          <div class="lesson-meta">
            <span>${escapeHtml(lesson.time_start)} - ${escapeHtml(lesson.time_end)} • ${escapeHtml(lesson.lesson_type || 'Пара')}</span>
            <span>${escapeHtml(lesson.room || '—')}</span>
          </div>
          <div class="lesson-title-row">
            <div class="lesson-title">${escapeHtml(lesson.name)}</div>
            <span class="lesson-badge-slot">${lessonBadgeHtml(lesson.name)}</span>
          </div>
          <div class="lesson-teacher">👨‍🏫 ${escapeHtml(lesson.teacher_name || 'Преподаватель не указан')}</div>
        </div>
      `).join('');
    }

    dayEl.innerHTML = `
      <div class="day-header">
        <span class="day-name">${dayNames[i]}</span>
        <span class="day-date">${formatDate(loopDate)}</span>
      </div>
      ${lessonsHtml}
    `;
    container.appendChild(dayEl);
  }

  if (lessons.length === 0) {
    const noticeEl = document.createElement('div');
    noticeEl.className = 'status-box';
    noticeEl.style.marginTop = '12px';
    noticeEl.innerHTML = `
      <p style="margin-bottom: 8px;">На эту неделю пары не найдены</p>
      <button class="btn-secondary" onclick="forceRefreshCurrentSchedule()">🔄 Принудительно обновить с mai.ru</button>
    `;
    container.appendChild(noticeEl);
  }

  if (targetDate) {
    const targetKey = toDateKey(targetDate);
    setTimeout(() => {
      const el = document.getElementById(`day-${targetKey}`);
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 120);
  }
}

async function forceRefreshCurrentSchedule() {
  if (!currentGroupId) return;
  const container = document.getElementById('scheduleDaysContainer');
  container.innerHTML = '<div class="status-box">Скачиваем расписание с сайта МАИ...</div>';
  try {
    const res = await apiFetch(`/api/schedule/sync/${currentGroupId}`, { method: 'POST' });
    if (!res.ok) showMessage(await readError(res, 'Не удалось обновить расписание'));
  } catch (e) {
    showMessage('Ошибка при обновлении расписания');
  }
  await fetchSubjectsForSelects();
  await renderSchedule();
}

// --- 4. Календарь ---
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
