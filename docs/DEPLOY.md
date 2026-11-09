# Развёртывание в Docker

Сервер, бот и планировщик работают в контейнере `app`, база — в контейнере `db` (PostgreSQL 18).
Данные PostgreSQL хранятся в volume `pg-data`, файлы к заданиям — в volume `mai-data` (`/data` в `app`);
оба переживают пересборку.

## 1. Подготовка

```bash
cp .env.example .env
```

Заполни `BOT_TOKEN`, `OWNER_IDS`, `WEBAPP_URL` и добавь пароль базы:

```env
POSTGRES_PASSWORD=надёжный_пароль
```

`DB_URL` и `UPLOAD_DIR` в Docker собираются в `docker-compose.yml` (база — контейнер `db`), менять их не нужно.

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
docker compose exec db pg_dump -U mai_journal -Fc mai_journal_db > backup.dump
docker compose cp app:/data/uploads ./uploads-backup
```

Восстановление: `docker compose exec -T db pg_restore -U mai_journal -d mai_journal_db --clean < backup.dump`.

## 6. Перенос данных в контейнер

Из старой базы SQLite:

```bash
docker compose up -d --build
docker compose cp ./mai_journal.db app:/tmp/old.db
docker compose exec app python -m scripts.migrate_sqlite_to_pg --sqlite /tmp/old.db
```

Из локального PostgreSQL: `pg_dump` на старой машине и `pg_restore` в контейнер, как в разделе 5.
