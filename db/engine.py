import logging
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

logger = logging.getLogger(__name__)

# 1. Объявляем базовый класс моделей в самом начале файла
class Base(DeclarativeBase):
    pass


# 2. Подключение к SQLite через асинхронный драйвер aiosqlite
DB_URL = "sqlite+aiosqlite:///./mai.db"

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


# 4. Функция инициализации таблиц
async def create_db():
    """Создаёт все таблицы в базе данных SQLite.
    
    Импорт db.models находится внутри функции, что полностью
    исключает циклический импорт при старте приложения.
    """
    import db.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Таблицы базы данных успешно созданы или проверены.")