// schedule.js: расписание недели, навигация по неделям и календарь.

function shiftWeek(offset) {
  currentMonday.setDate(currentMonday.getDate() + offset * 7);
  renderSchedule();
}

// --- 1. Отображение расписания ---
async function renderSchedule(targetDate = null) {
  if (!currentGroupId) return;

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
  const dayNames = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  const todayStr = new Date().toDateString();

  for (let i = 0; i < 6; i++) {
    const loopDate = new Date(currentMonday);
    loopDate.setDate(loopDate.getDate() + i);
    const dateKey = toDateKey(loopDate);
    const isTarget = targetDate && targetDate.toDateString() === loopDate.toDateString();
    const isToday = loopDate.toDateString() === todayStr;

    const dayLessons = lessons.filter(l => l.date === dateKey);

    const dayEl = document.createElement('div');
    dayEl.className = `day-container ${isTarget || isToday ? 'highlight' : ''}`;
    dayEl.id = `day-${dateKey}`;

    let lessonsHtml = '';
    if (dayLessons.length === 0) {
      lessonsHtml = '<div style="font-size: 13px; color: var(--hint-color); padding: 4px 0;">Занятий нет 🎉</div>';
    } else {
      lessonsHtml = dayLessons.map(lesson => `
        <div class="lesson-card">
          <div class="lesson-meta">
            <span>${lesson.time_start} - ${lesson.time_end} • ${lesson.lesson_type || 'Пара'}</span>
            <span>${lesson.room || '—'}</span>
          </div>
          <div class="lesson-title">${lesson.name}</div>
          <div class="lesson-teacher">👨‍🏫 ${lesson.teacher_name || 'Преподаватель не указан'}</div>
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
    await apiFetch(`/api/schedule/sync/${currentGroupId}`, { method: 'POST' });
    await fetchSubjectsForSelects();
    await renderSchedule();
  } catch (e) {
    alert('Ошибка при обновлении расписания');
  }
}

// --- 4. Календарь ---
function openCalendar() {
  calendarDate = new Date(currentMonday);
  renderCalendar();
  document.getElementById('calendarModal').classList.add('active');
}

function closeCalendar() {
  document.getElementById('calendarModal').classList.remove('active');
}

function shiftMonth(offset) {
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
    grid.innerHTML += `<div class="cal-cell empty"></div>`;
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
