// api.js: единая точка для запросов к бэкенду.
// Сейчас это обычный fetch. Заголовок Authorization: tma <initData> добавит Джамаль (feat/client-initdata-header).

function apiFetch(url, options = {}) {
  return fetch(url, options);
}
