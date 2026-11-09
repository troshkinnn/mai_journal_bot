# Развёртывание в Docker

Сервер, бот и планировщик работают в одном контейнере. База SQLite и файлы к заданиям
хранятся в volume `mai-data` (папка `/data` внутри контейнера) и переживают пересборку.

## 1. Подготовка

```bash
cp .env.example .env
```

Заполни `BOT_TOKEN`, `OWNER_IDS`, `WEBAPP_URL`. `DB_URL` и `UPLOAD_DIR` в Docker задаются в
`docker-compose.yml` и указывают на volume, менять их не нужно.

## 2. Запуск на сервере с доменом

```bash
docker compose up -d --build
docker compose logs -f app
```

Приложение слушает порт `8000`. Перед ним нужен HTTPS (nginx, Caddy или Cloudflare Tunnel с доменом),
адрес которого записан в `WEBAPP_URL`. Telegram не открывает Mini App по `http://`.

Важно: контейнер запускается с одним воркером. Не масштабируй сервис (`--scale app=2`) и не добавляй
`--workers`: каждый процесс запустит свой polling бота, и Telegram вернёт ошибку конфликта.

## 3. Быстрая проверка на телефоне (временный туннель)

```bash
docker compose --profile tunnel up -d --build
docker compose logs tunnel | grep trycloudflare
```

Скопируй адрес `https://....trycloudflare.com` в `WEBAPP_URL` в `.env` и перезапусти приложение:

```bash
docker compose up -d app
```

Адрес бесплатного туннеля меняется при каждом перезапуске контейнера `tunnel`.

## 4. Обновление

```bash
git pull
docker compose up -d --build
```

Новые таблицы (`homework_done`, `attachments`) и колонки создаются автоматически при старте.

Файлы до 100 МБ: если перед приложением стоит nginx, поставь `client_max_body_size 110m;`. Бесплатный туннель Cloudflare пропускает запросы до 100 МБ.

## 5. Резервная копия

```bash
docker compose exec app python -c "import sqlite3; sqlite3.connect('/data/mai.db').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp app:/data/backup.db ./backup.db
docker compose cp app:/data/uploads ./uploads-backup
```

## 6. Перенос существующей базы в контейнер

```bash
docker compose up -d --build
docker compose cp ./mai.db app:/data/mai.db
docker compose restart app
```
