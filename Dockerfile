# Дневник МАИ: FastAPI + Telegram-бот в одном процессе.
# База SQLite и файлы к заданиям лежат в /data (подключается как volume, см. docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Europe/Moscow \
    DB_URL=sqlite+aiosqlite:////data/mai.db \
    UPLOAD_DIR=/data/uploads

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Непривилегированный пользователь; /data принадлежит ему, чтобы volume был доступен на запись
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/uploads \
    && chown -R app:app /data
USER app

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/groups?query=__health__', timeout=4)"

# Один воркер: бот (polling) и планировщик живут внутри процесса и не должны запускаться дважды
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
