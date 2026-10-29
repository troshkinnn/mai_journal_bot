// deadlines.js: список домашних заданий и переход из расписания к ДЗ по предмету.

// --- 5. Дедлайны ---
async function loadDeadlines() {
  if (!currentGroupId) return;
  const container = document.getElementById('deadlinesList');
  try {
    const res = await apiFetch(`/api/homework/${currentGroupId}`);
    const homeworks = await res.json();

    if (homeworks.length === 0) {
      container.innerHTML = '<div class="status-box">Все дедлайны закрыты 🎉</div>';
      return;
    }

    container.innerHTML = homeworks.map(hw => `
      <div class="deadline-card ${hw.deadline ? 'urgent' : ''}">
        <div style="display:flex; justify-content:space-between; font-weight:600; font-size:14px;">
          <span>${hw.subject_name}</span>
          <span style="color: var(--danger-color); font-size: 12px;">${hw.deadline ? 'до ' + hw.deadline : 'Без срока'}</span>
        </div>
        <p style="font-size: 13px; margin-top: 6px;">${hw.text}</p>
      </div>
    `).join('');
  } catch (err) {
    container.innerHTML = '<div class="status-box">Ошибка загрузки дедлайнов</div>';
  }
}

// Нормализация названия предмета для сравнения (пробелы, регистр, ё/е).
function normalizeSubjectName(name) {
    return (name || '').trim().toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ');
}

// Заглушка для идеи «тап по паре -> домашка по предмету». Реализация: этап 1 (Ани).
function openSubjectHomework(subjectName) {
    console.warn('openSubjectHomework пока не реализовано:', subjectName);
}
