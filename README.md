# Дневник МАИ: Telegram Mini App

Расписание группы, дедлайны по домашним заданиям и взаимопомощь студентов внутри Telegram.

- **Backend:** FastAPI (Python 3.12, Uvicorn)
- **Бот:** aiogram 3.x (polling)
- **БД:** SQLite через SQLAlchemy (async) и aiosqlite, рабочий файл `mai.db`
- **Frontend:** Vanilla HTML/CSS/JS и Telegram WebApp SDK (`webapp/`)
- **Парсер:** httpx и BeautifulSoup4, расписание берётся с mai.ru

## Быстрый старт

```bash
# 1. Окружение
python -m venv venv
source venv/Scripts/activate        # Git Bash. В PowerShell: .\venv\Scripts\Activate.ps1
pip install fastapi uvicorn sqlalchemy aiosqlite aiogram httpx beautifulsoup4 apscheduler python-dotenv pytest

# 2. Настройки
cp .env.example .env                # затем заполни значения (таблица ниже)

# 3. Запуск сервера и бота (одной командой)
python -m uvicorn main:app --reload
```

Сайт откроется на http://localhost:8000, документация API на http://localhost:8000/docs.

Если на Windows не ставятся `pydantic-core`, `aiohttp` или `greenlet`, поставь готовые сборки:
`pip install --only-binary :all: pydantic pydantic-core aiohttp greenlet`.

## Переменные `.env`

| Переменная | Назначение |
|---|---|
| `BOT_TOKEN` | токен бота от @BotFather, нужен для запуска бота и проверки подписи Mini App. Никому не показывать |
| `DB_URL` | адрес базы, по умолчанию `sqlite+aiosqlite:///mai.db` |
| `OWNER_IDS` | Telegram ID основателей через запятую (роли, модерация, управление заданиями любой группы) |
| `WEBAPP_URL` | публичный HTTPS-адрес приложения. Telegram не открывает Mini App по `http://` |

`.env` и `*.db` в репозиторий не попадают (см. `.gitignore`).

## HTTPS-туннель для разработки

Telegram открывает Mini App только по HTTPS, поэтому локальный сервер нужно «вывести наружу»:

```bash
cloudflared tunnel --url http://localhost:8000
```

Скопируй адрес вида `https://что-то-там.trycloudflare.com` в `WEBAPP_URL`, перезапусти сервер и отправь боту `/start`.
Адрес бесплатного туннеля меняется при каждом запуске. Подробности и решение частых проблем: [docs/RUN.md](docs/RUN.md).

## Авторизация API

Запросы, меняющие данные, подписываются данными Telegram. Клиент передаёт заголовок:

```
Authorization: tma <Telegram.WebApp.initData>
```

Сервер проверяет подпись HMAC-SHA256 по `BOT_TOKEN` и срок `auth_date` (не старше 24 часов). Telegram ID берётся из подписанных данных, поле `telegram_id` в теле запроса не нужно и подделать его нельзя.

Чтобы проверить защищённые эндпоинты вручную (Swagger, curl), сгенерируй заголовок:

```bash
python -m scripts.make_init_data 123456789 --username myname --name Илья
```

Строку `tma ...` вставь в Swagger (кнопка Authorize) или в `curl -H "Authorization: ..."`.

## Роли и права

| Действие | Кто может |
|---|---|
| смотреть расписание, задания, ленту помощи | все |
| создавать и удалять задания | староста, заместитель, куратор своей группы и основатели |
| создавать заявки, откликаться, менять статус своей заявки | любой авторизованный студент |
| скрывать заявки, обновлять каталог групп | основатели (`OWNER_IDS`) |

Роли назначаются основателями командой бота `/set_role`.

## Команды бота (только основатели)

| Команда | Что делает |
|---|---|
| `/new_group Название` | создаёт группу |
| `/new_subject group_id \| Название \| ФИО препода` | добавляет предмет |
| `/set_role telegram_id \| group_id \| starosta\|curator\|zam_starosty\|student` | назначает роль и привязывает к группе |
| `/requests` | список активных заявок взаимопомощи с кнопкой «Скрыть» |
| `/remind_test` | присылает себе напоминание о заданиях с дедлайном завтра |

Каждый основатель должен один раз написать боту `/start`, иначе уведомления ему не придут.

## Жизненный цикл заявки взаимопомощи

```
open ──отклик──> in_progress ──> closed      (вопрос решён)
  │                  │       └──> open        (вернуть в поиск, помощник сбрасывается)
  └──────────────────┴──────────> cancelled   (отменена автором)
любой статус ──модератор──> removed           (скрыта, дальше менять нельзя)
```

Помощник получает уведомление в Telegram при решении, возврате в поиск и отмене.
Напоминания о дедлайнах приходят студентам группы каждый день в 18:00 по Москве за день до срока.

## Тесты

```bash
python -m pytest
```

Тесты используют базу в памяти и не обращаются к mai.ru и Telegram.

## Структура проекта

```
main.py                 запуск FastAPI, бота и планировщика
config.py               настройки из .env
api/                    эндпоинты (routes.py) и схемы (schemas.py)
common/                 права доступа (access.py), проверка initData (security.py), тексты
db/                     модели, подключение, запросы
handlers/               роутеры бота: admin, start, help_request
services/               парсер mai.ru, синхронизация, модерация, уведомления, напоминания
webapp/                 интерфейс Mini App
scripts/                вспомогательные скрипты
tests/                  pytest
docs/                   инструкции и статусы работ
```
