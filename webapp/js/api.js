// api.js: единая точка для запросов к бэкенду и общие помощники для ошибок и диалогов.
// Заголовок Authorization: tma <initData> ко всем запросам /api/ добавляет auth-fetch.js.

function apiFetch(url, options = {}) {
  return fetch(url, options);
}

// Текст ошибки из ответа сервера ({"detail": "..."}), иначе запасной текст
async function readError(res, fallback) {
  if (res.status === 401) return 'Откройте приложение из Telegram, чтобы выполнить это действие';
  try {
    const data = await res.json();
    if (typeof data.detail === 'string' && data.detail) return data.detail;
  } catch (e) {}
  return fallback;
}

function telegramVersionAtLeast(version) {
  const app = window.Telegram?.WebApp;
  return !!(app && app.isVersionAtLeast && app.isVersionAtLeast(version));
}

// Сообщение пользователю: нативное окно Telegram, вне Telegram обычный alert
function showMessage(text) {
  const app = window.Telegram?.WebApp;
  if (app?.showAlert && telegramVersionAtLeast('6.2')) {
    app.showAlert(text);
  } else {
    alert(text);
  }
}

// Подтверждение действия, возвращает Promise<boolean>
function askConfirm(text) {
  const app = window.Telegram?.WebApp;
  if (app?.showConfirm && telegramVersionAtLeast('6.2')) {
    return new Promise(resolve => app.showConfirm(text, ok => resolve(!!ok)));
  }
  return Promise.resolve(confirm(text));
}

function haptic(type = 'success') {
  const feedback = window.Telegram?.WebApp?.HapticFeedback;
  if (!feedback) return;
  if (type === 'light' || type === 'medium') feedback.impactOccurred(type);
  else feedback.notificationOccurred(type);
}
