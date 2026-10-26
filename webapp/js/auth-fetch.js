/*
 * Добавляет заголовок Authorization: tma <initData> ко всем запросам к /api/ нашего сервера.
 * Подключается одной строкой в <head> index.html, ДО остальных скриптов:
 *     <script src="/webapp/js/auth-fetch.js"></script>
 * Если заголовок уже задан вручную (например, в api.js), он не перезаписывается.
 * Вне Telegram (обычный браузер) initData пуст, и заголовок не добавляется.
 */
(function () {
  var originalFetch = window.fetch.bind(window);

  function isApiUrl(url) {
    try {
      var u = new URL(url, window.location.href);
      return u.origin === window.location.origin && u.pathname.indexOf('/api/') === 0;
    } catch (e) {
      return false;
    }
  }

  window.fetch = function (input, init) {
    try {
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var tg = window.Telegram && window.Telegram.WebApp;
      if (tg && tg.initData && isApiUrl(url)) {
        init = init || {};
        var source = init.headers || (typeof input !== 'string' && input && input.headers) || undefined;
        var headers = new Headers(source);
        if (!headers.has('Authorization')) {
          headers.set('Authorization', 'tma ' + tg.initData);
        }
        init.headers = headers;
      }
    } catch (e) {
      /* при любой ошибке отправляем запрос как есть */
    }
    return originalFetch(input, init);
  };
})();
