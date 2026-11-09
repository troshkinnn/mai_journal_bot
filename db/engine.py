import logging

from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from config import config

logger = logging.getLogger(__name__)


# 1. Базовый класс моделей
class Base(DeclarativeBase):
    pass


# 2. Подключение к базе. Адрес берётся из .env (DB_URL):
#    рабочая база — PostgreSQL: postgresql+asyncpg://user:password@localhost:5432/mai_journal_db
#    для тестов и быстрых проверок можно SQLite: sqlite+aiosqlite:///mai.db
DB_URL = config.db_url


def engine_kwargs(url: str) -> dict:
    """Настройки пула под конкретную СУБД."""
    if make_url(url).get_backend_name() == "postgresql":
        return {
            "pool_size": 10,
            "max_overflow": 10,
            "pool_pre_ping": True,   # переживает перезапуск PostgreSQL без ошибок у пользователей
            "pool_recycle": 1800,
        }
    return {}


engine = create_async_engine(DB_URL, echo=False, **engine_kwargs(DB_URL))

# 3. Фабрика сессий
session_maker = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Колонки, добавленные после первого релиза: create_all не добавляет их в уже существующие
# таблицы, поэтому при старте дописываем недостающие через ALTER TABLE (SQLite и PostgreSQL).
# Формат: {таблица: {колонка: тип}}
MISSING_COLUMNS = {
    "help_requests": {
        "helper_id": "BIGINT",
        "helper_name": "VARCHAR(256)",
        "helper_username": "VARCHAR(64)",
        "taken_at": "TIMESTAMP",
        "followup_at": "TIMESTAMP",
        "author_hidden": "BOOLEAN NOT NULL DEFAULT FALSE",
    },
    "attachments": {"material_id": "INTEGER REFERENCES materials(id) ON DELETE CASCADE"},
}


def add_missing_columns(sync_conn) -> None:
    inspector = inspect(sync_conn)
    for table, columns in MISSING_COLUMNS.items():
        if not inspector.has_table(table):
            continue  # таблицы нет, её создаст create_all
        existing = {col["name"] for col in inspector.get_columns(table)}
        for column, ddl in columns.items():
            if column not in existing:
                sync_conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                logger.info("В таблицу %s добавлена колонка %s.", table, column)


def describe_db(url: str = DB_URL) -> str:
    """Адрес базы для логов без пароля."""
    return make_url(url).render_as_string(hide_password=True)


# 4. Создание таблиц при старте
async def create_db():
    """Создаёт недостающие таблицы и колонки.

    Импорт db.models внутри функции исключает циклический импорт при старте приложения.
    """
    import db.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(add_missing_columns)
    logger.info("База данных готова: %s", describe_db())
