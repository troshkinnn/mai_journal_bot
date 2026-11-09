# Контракт API — «Дневник МАИ»

HTTP API бэкенда (FastAPI), которым пользуется Mini App (`webapp/`).
Составлен по коду `api/routes.py`, `api/schemas.py`, `common/security.py`, `db/models.py`.
Дата актуализации: 09.11.2026. Всё описанное реализовано и покрыто тестами (`tests/`).

---

## 1. Общие правила

| Параметр | Значение |
|---|---|
| Базовый префикс | `/api` |
| Базовый URL | значение `WEBAPP_URL`. Фронтенд обращается по относительным путям `/api/...` |
| Формат | JSON, UTF-8. Исключение: загрузка файла (`multipart/form-data`) и скачивание файла |
| Дата | строка `YYYY-MM-DD` |
| Время занятия | строка `HH:MM` |
| Дата создания заявки | строка `YYYY-MM-DD HH:MM`, UTC |
| `day_of_week` | `0` — понедельник … `6` — воскресенье |
| Swagger | `/docs` (кнопка Authorize принимает строку `tma ...`) |
| Статика | `GET /` отдаёт `webapp/index.html`, файлы — `/webapp/...` |

Идентификаторы Telegram (`telegram_id`, `author_id`, `helper_id`) — целые числа (`BIGINT`).

---

## 2. Авторизация и права

### Заголовок

Каждый запрос, меняющий данные, и часть запросов чтения требуют заголовок:

```
Authorization: tma <Telegram.WebApp.initData>
```

Фронтенд добавляет его автоматически ко всем запросам `/api/` (`webapp/js/auth-fetch.js`).
Сервер проверяет подпись HMAC-SHA256 по `BOT_TOKEN` и срок `auth_date` (не старше 24 часов).
**Telegram ID пользователя берётся только из подписи.** Поля `telegram_id`, `author_id`,
`helper_id`, `user_id` в теле или query необязательны; если переданы и не совпадают с подписью — `403`.

Для ручной проверки: `python -m scripts.make_init_data <telegram_id>` печатает готовый заголовок.

| Обозначение в таблицах | Значение |
|---|---|
| 🔓 | заголовок не нужен |
| 🔑 | заголовок обязателен, без него `401` |
| 🔑? | заголовок необязателен: если подпись верна, ответ дополняется личными данными, иначе отдаётся общий ответ (без ошибки) |

### Роли

| Роль | Права |
|---|---|
| `student` | смотреть всё, отмечать задания выполненными у себя, заявки взаимопомощи |
| `starosta`, `zam_starosty`, `curator` | то же + создавать и удалять задания своей группы, прикреплять и удалять файлы |
| основатель (`OWNER_IDS`) | всё в любой группе + обновление каталога групп, модерация заявок (через бота) |

Роли назначают основатели командой бота `/set_role`. Новому студенту при выборе группы ставится `student`.

---

## 3. Ошибки

Тело ошибки: `{"detail": "текст для пользователя"}` (фронтенд показывает `detail` как есть).
Ошибка валидации `422` содержит массив `detail` от Pydantic — это ошибка разработки.

| Код | Когда |
|---|---|
| `400` | недопустимые данные: формат даты, пустой текст, предмет чужой группы, недопустимый статус, свой отклик, превышен лимит файлов, пустой файл |
| `401` | нет заголовка, неверная подпись или устаревший `auth_date` |
| `403` | нет прав: не та роль, чужая группа или заявка, подмена ID, заявка скрыта модератором |
| `404` | группа, предмет, задание, файл или заявка не найдены |
| `409` | конфликт состояния: заявка уже взята, недопустимый переход статуса, статус уже изменился |
| `413` | файл больше 5 МБ |
| `415` | файл не jpg, png или pdf (проверяется по содержимому, а не по расширению) |
| `429` | принудительная синхронизация расписания группы чаще раза в 60 секунд |

---

## 4. Модели ответов

### Group
`{ "id": 1, "name": "М8О-108БВ-26" }`

### Subject
`{ "id": 3, "group_id": 1, "name": "Математический анализ", "teacher": "Иванов И. И." }`

### Lesson
| Поле | Тип | Описание |
|---|---|---|
| `id` | integer | |
| `date` | string | `YYYY-MM-DD` |
| `day_of_week` | integer | `0`…`6` |
| `time_start`, `time_end` | string | `HH:MM` |
| `name` | string | название дисциплины; совпадает с `Subject.name` (предметы создаются из расписания) |
| `lesson_type` | string \| null | `ЛК`, `ПЗ`, `ЛР`, … |
| `room` | string \| null | `Орш. А-101`, `ГУК Б-339`, `каф. 919` |
| `teacher_name` | string \| null | |

### Homework
| Поле | Тип | Описание |
|---|---|---|
| `id` | integer | |
| `subject_id` | integer | |
| `subject_name` | string \| null | |
| `text` | string | до 2000 символов |
| `deadline` | string \| null | `YYYY-MM-DD` |
| `done` | boolean | личная отметка «Выполнено» текущего пользователя; `false` без заголовка |
| `attachments` | Attachment[] | файлы к заданию |

### Attachment
| Поле | Тип | Описание |
|---|---|---|
| `id` | integer | для удаления |
| `filename` | string | имя для показа (очищено, расширение по реальному типу) |
| `content_type` | string | `image/jpeg`, `image/png`, `application/pdf` |
| `size` | integer | байты |
| `url` | string | `/api/attachments/<случайное имя>`, открывается без заголовка |

### HelpRequest
| Поле | Тип | Описание |
|---|---|---|
| `id` | integer | |
| `author_id` | integer | Telegram ID автора |
| `author_username` | string \| null | без `@` |
| `author_name` | string | |
| `course` | integer | |
| `subject_id`, `subject_name` | | |
| `topic` | string | до 200 символов |
| `description` | string | |
| `status` | string | раздел 6 |
| `created_at` | string \| null | `YYYY-MM-DD HH:MM`, UTC |

---

## 5. Эндпоинты

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| GET | `/api/groups?query=` | 🔓 | каталог групп (поиск по подстроке) |
| POST | `/api/groups/sync-catalog` | 🔑 основатели | загрузить каталог групп с mai.ru |
| POST | `/api/groups/find-or-create` | 🔑 | найти группу по названию или создать и скачать расписание |
| POST | `/api/user/select-group` | 🔑 | выбрать свою группу |
| GET | `/api/user/{telegram_id}/group` | 🔑 только о себе (основатели — о любом) | группа, роль и права |
| GET | `/api/schedule/{group_id}?date_from=&date_to=` | 🔓 | занятия за период |
| POST | `/api/schedule/sync/{group_id}` | 🔑 | принудительно обновить расписание (не чаще раза в 60 с) |
| GET | `/api/subjects/{group_id}` | 🔓 | предметы группы |
| GET | `/api/homework/{group_id}` | 🔑? | задания группы с личными отметками и файлами |
| POST | `/api/homework` | 🔑 представители | создать задание |
| DELETE | `/api/homework/{hw_id}` | 🔑 представители | удалить задание у всей группы (с отметками и файлами) |
| POST | `/api/homework/{hw_id}/done` | 🔑 студенты группы | отметить выполненным у себя |
| DELETE | `/api/homework/{hw_id}/done` | 🔑 | снять свою отметку |
| POST | `/api/homework/{hw_id}/attachments` | 🔑 представители | прикрепить файл |
| GET | `/api/attachments/{stored_name}` | 🔓 по ссылке | скачать или открыть файл |
| DELETE | `/api/attachments/{attachment_id}` | 🔑 представители | открепить файл |
| GET | `/api/help-requests?course=&subject_id=` | 🔓 | лента открытых заявок |
| POST | `/api/help-requests` | 🔑 | создать заявку |
| GET | `/api/help-requests/my` | 🔑 | мои заявки, включая закрытые и скрытые |
| POST | `/api/help-requests/{id}/take` | 🔑 | откликнуться (автору уходит сообщение от бота) |
| PATCH | `/api/help-requests/{id}/status` | 🔑 автор | сменить статус своей заявки |

### Группа и пользователь

**`POST /api/user/select-group`** — тело `{ "group_id": 1, "username": "ilya", "full_name": "Илья" }`
(`username`, `full_name` необязательны, по умолчанию из подписи). Ответ `{ "status": "ok", "group_id": 1, "group_name": "..." }`. `404` если группы нет.

**`GET /api/user/{telegram_id}/group`** — ответ:

```json
{ "has_group": true, "group_id": 1, "group_name": "М8О-108БВ-26",
  "role": "starosta", "can_manage_homework": true }
```

Без группы: `has_group: false`, остальные поля `null`/`false`. Фронтенд показывает «Добавить задание»,
«Удалить у всех» и удаление файлов только при `can_manage_homework: true` (права всё равно проверяет сервер).

### Задания

**`POST /api/homework`** — тело `{ "group_id": 1, "subject_id": 3, "text": "...", "deadline": "2026-11-20" | null }`.
Ответ — `Homework`. Предмет должен принадлежать группе (`400`), текст 1–2000 символов.

**`POST /api/homework/{hw_id}/done`** — отметка только для себя: у остальных студентов задание остаётся.
Повторная отметка не ошибка. Отмечать можно задания своей группы (`403` для чужой). Ответ `{ "status": "ok", "done": true }`.
Напоминание о дедлайне за день до срока не приходит по заданиям, которые студент уже отметил.

**`POST /api/homework/{hw_id}/attachments`** — `multipart/form-data`, поле `file`.
Разрешены jpg, png, pdf до 5 МБ, не больше 5 файлов на задание. Тип определяется по первым байтам файла.
Ответ — `Attachment`.

**`GET /api/attachments/{stored_name}`** — файл с `Content-Disposition: inline` и `X-Content-Type-Options: nosniff`.
Ссылка содержит случайное имя из 32 символов, поэтому её можно открыть в `<img>` и во внешнем браузере
(`Telegram.WebApp.openLink`) без заголовка авторизации. Файлы лежат в папке `UPLOAD_DIR`.

### Взаимопомощь

**`POST /api/help-requests`** — тело `{ "course": 1, "subject_id": 3, "topic": "...", "description": "...", "author_username": null, "author_name": null }`.
Автор берётся из подписи. Новая заявка уходит основателям на модерацию (в фоне).

**`POST /api/help-requests/{id}/take`** — тело `{ "helper_name": "Илья", "helper_username": "ilya" }` (оба необязательны, тело `{}` допустимо).
Ответ `{ "status": "ok", "author_id": ..., "author_username": ..., "author_name": ..., "notified": true }`.
`400` на свою заявку, `409` если заявка уже не `open`.

**`PATCH /api/help-requests/{id}/status`** — тело `{ "status": "closed" | "open" | "cancelled" }`. Ответ `{ "status": "ok", "new_status": "..." }`.

---

## 6. Жизненный цикл заявки

```
open ──отклик──> in_progress ──> closed      (вопрос решён)
  │                  │       └──> open        (вернуть в поиск, помощник сбрасывается)
  ├──> closed        │
  └──────────────────┴──────────> cancelled   (отменена автором)
любой статус ──модератор──> removed           (скрыта, дальше менять нельзя)
```

| Переход (делает автор) | Ответ |
|---|---|
| `open` → `closed`, `cancelled` | `200` |
| `in_progress` → `open`, `closed`, `cancelled` | `200` |
| из `closed` или `cancelled` (конечные статусы) | `409` |
| в `removed` / из `removed` | `400` / `403` |

Помощник получает уведомление в Telegram при решении, возврате в поиск, отмене и скрытии заявки.
Повторное открытие решённой заявки намеренно не поддерживается: автор создаёт новую.
