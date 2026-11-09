# Запуск проекта «Дневник МАИ» (сервер + бот + туннель)

Сервер и бот запускаются одной командой: бот стартует внутри `lifespan` FastAPI. Туннель нужен, чтобы Telegram мог открыть Mini App по HTTPS.

Всё запускается в **двух окнах PowerShell**. Сначала туннель, потому что его адрес нужен в `.env` до старта сервера.

---

## 1. Окно 1: туннель

```powershell
cd C:\mai_journal_bot
cloudflared tunnel --url http://localhost:8000
```

Если PowerShell не находит `cloudflared` (программа установлена, но PATH в окне старый), сначала обнови PATH:

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
cloudflared tunnel --url http://localhost:8000
```

В выводе найди адрес вида `https://что-то-там.trycloudflare.com` и скопируй его. **Окно не закрывай**: пока оно открыто, туннель работает.

---

## 2. База данных PostgreSQL

Нужен установленный PostgreSQL (на Windows — служба `postgresql-x64-18`). Один раз создать пользователя и базу
(в psql или pgAdmin от имени postgres):

```sql
CREATE USER mai_journal WITH PASSWORD 'придумай_пароль';
CREATE DATABASE mai_journal_db OWNER mai_journal;
```

Таблицы приложение создаёт само при старте. Перенести старые данные из SQLite:

```powershell
python -m scripts.migrate_sqlite_to_pg --sqlite mai_journal.db
```

## 3. Файл `.env`

Лежит в корне проекта. Вставь скопированный адрес туннеля в `WEBAPP_URL`:

```env
BOT_TOKEN=токен_от_BotFather
DB_URL=postgresql+asyncpg://mai_journal:пароль@localhost:5432/mai_journal_db
OWNER_IDS=1235060630
WEBAPP_URL=https://что-то-там.trycloudflare.com
```

| Переменная | Что это |
|---|---|
| `BOT_TOKEN` | токен бота от @BotFather (никому не показывать и не коммитить) |
| `DB_URL` | адрес PostgreSQL: пользователь, пароль, хост, порт, база |
| `OWNER_IDS` | Telegram ID основателей через запятую, нужны для админ-команд и модерации |
| `WEBAPP_URL` | HTTPS-адрес туннеля или сервера |

---

## 4. Окно 2: сервер и бот

```powershell
cd C:\mai_journal_bot
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt   # один раз и после обновления проекта
python -m uvicorn main:app --reload
```

Если PowerShell ругается на политику выполнения:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

**Что должно быть в логе:**

- `База данных инициализирована.`
- `Telegram-бот запущен (polling).` и `Run polling for bot @mai_journal_bot`
- нет предупреждения про `WEBAPP_URL` и `OWNER_IDS`

Если вместо запуска бота в логе `warning` про недоступность Telegram, сайт всё равно работает, а бот повторяет попытку каждые 30 секунд.

---

## 4. Проверка

Сервер локально и через туннель (подставь свой адрес):

```powershell
curl http://localhost:8000/api/groups
curl https://что-то-там.trycloudflare.com/api/groups
```

Адреса в браузере:

| Что | Адрес |
|---|---|
| Mini App | `http://localhost:8000` |
| Swagger | `http://localhost:8000/docs` |

В Telegram:

1. Отправь боту `/start`: кнопка меню и inline-кнопка обновятся на новый адрес.
2. Открой Mini App с телефона.
3. С аккаунта из `OWNER_IDS` проверь админ-команды и модерацию:

```
/new_group М8О-108БВ-26
/set_role ТВОЙ_TELEGRAM_ID | ID_ГРУППЫ | starosta
/requests
```

---

## 5. Остановка

`Ctrl+C` в каждом окне.

---

## 6. Если адрес туннеля сменился

Адрес бесплатного туннеля меняется при каждом запуске `cloudflared`. Тогда по порядку:

1. Скопируй новый адрес из окна 1.
2. Замени `WEBAPP_URL` в `.env`.
3. Останови сервер (`Ctrl+C`) и запусти заново командой из раздела 3.
4. Отправь боту `/start`.

---

## 7. Частые проблемы

| Симптом | Что делать |
|---|---|
| `cloudflared` не распознан | Обнови PATH командой из раздела 1 или открой новое окно PowerShell |
| `Conflict: terminated by other getUpdates request` | Запущено два экземпляра с одним токеном. Оставь один |
| Mini App не открывается в Telegram | Проверь, что `WEBAPP_URL` начинается с `https://` и окно с туннелем открыто, затем снова `/start` |
| Админ-команды и модерация молчат | Твой Telegram ID не указан в `OWNER_IDS`. После правки `.env` перезапусти сервер |
| Изменения в `.env` не видны | Запускай сервер из папки `C:\mai_journal_bot`, `.env` читается относительно места запуска |
| Каталог групп долго грузится при старте | Идёт синхронизация с mai.ru, это нормально для первого запуска |

---

## 8. Альтернатива: ngrok

Если Cloudflare не подходит:

```powershell
winget install --id Ngrok.Ngrok
ngrok config add-authtoken ТВОЙ_ТОКЕН
ngrok http 8000
```

Authtoken берётся на ngrok.com в разделе Your Authtoken. Дальше всё так же: адрес в `WEBAPP_URL`, перезапуск сервера, `/start` боту.
