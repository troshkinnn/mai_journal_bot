import logging
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from config import config

logger = logging.getLogger(__name__)

# 1. Объявляем базовый класс моделей в самом начале файла
class Base(DeclarativeBase):
    pass


# 2. Подключение к SQLite через асинхронный драйвер aiosqlite.
# Адрес берётся из .env (DB_URL), по умолчанию sqlite+aiosqlite:///mai.db (см. config.py).
DB_URL = config.db_url

engine = create_async_engine(
    DB_URL,
    echo=False,
    future=True,
)

# 3. Фабрика сессий
session_maker = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# Колонки, добавленные после первого релиза: create_all их в существующие таблицы
# SQLite не добавляет, поэтому при старте дописываем недостающие через ALTER TABLE.
# Формат: {таблица: {колонка: тип}}
MISSING_COLUMNS = {
    "help_requests": {
        "helper_id": "BIGINT",
        "helper_name": "VARCHAR(128)",
        "helper_username": "VARCHAR(64)",
    },
}


def add_missing_columns(sync_conn) -> None:
    for table, columns in MISSING_COLUMNS.items():
        existing = {row[1] for row in sync_conn.exec_driver_sql(f"PRAGMA table_info({table})")}
        if not existing:
            continue  # таблицы нет, её создаст create_all
        for column, ddl in columns.items():
            if column not in existing:
                sync_conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                logger.info("В таблицу %s добавлена колонка %s.", table, column)


# 4. Функция инициализации таблиц
async def create_db():
    """Создаёт все таблицы в базе данных SQLite.
    
    Импорт db.models находится внутри функции, что полностью
    исключает циклический импорт при старте приложения.
    """
    import db.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(add_missing_columns)
    logger.info("Таблицы базы данных успешно созданы или проверены.")