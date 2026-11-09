import os

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import db.models  # noqa: F401  (регистрирует таблицы в Base.metadata)
from api import routes
from common.security import sign_init_data
from config import config
from db.engine import Base
from db.models import Group, Student, Subject

TEST_TOKEN = "123456:TEST-TOKEN"

STAROSTA_ID = 100      # староста группы 1
STUDENT_ID = 101       # обычный студент группы 1
OTHER_STAROSTA_ID = 200  # староста другой группы
OWNER_ID = 999         # основатель


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def bot_token(monkeypatch):
    monkeypatch.setattr(config, "bot_token", TEST_TOKEN)
    monkeypatch.setattr(config, "owner_ids", (OWNER_ID,))


# По умолчанию тесты идут на SQLite в памяти. Чтобы прогнать их на PostgreSQL:
#   TEST_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/db python -m pytest
# Таблицы создаются в отдельной схеме pytest_suite и удаляются после каждого теста,
# рабочие таблицы в схеме public не затрагиваются.
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")
TEST_SCHEMA = "pytest_suite"


def _make_test_engine():
    if TEST_DATABASE_URL.startswith("postgresql"):
        return create_async_engine(
            TEST_DATABASE_URL,
            connect_args={"server_settings": {"search_path": TEST_SCHEMA}},
        )
    return create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)


@pytest.fixture
async def maker():
    engine = _make_test_engine()
    is_pg = engine.dialect.name == "postgresql"
    async with engine.begin() as conn:
        if is_pg:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {TEST_SCHEMA}"))
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async with session_maker() as s:
        g1, g2 = Group(name="М8О-108БВ-26"), Group(name="М8О-109БВ-26")
        s.add_all([g1, g2])
        await s.flush()
        s.add_all([
            Subject(group_id=g1.id, name="Математика"),
            Subject(group_id=g2.id, name="Физика"),
            Student(telegram_id=STAROSTA_ID, group_id=g1.id, role="starosta", full_name="Староста"),
            Student(telegram_id=STUDENT_ID, group_id=g1.id, role="student", full_name="Студент"),
            Student(telegram_id=OTHER_STAROSTA_ID, group_id=g2.id, role="starosta", full_name="Чужой староста"),
        ])
        await s.commit()

    yield session_maker
    if is_pg:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE"))
    await engine.dispose()


@pytest.fixture
async def client(maker, monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    # Тесты не должны ходить на mai.ru
    monkeypatch.setattr(routes, "ensure_group_schedule_cached", _noop)
    monkeypatch.setattr(routes, "sync_group_schedule", _noop)

    app = FastAPI()
    app.include_router(routes.router)
    app.state.bot = None

    async def _session():
        async with maker() as session:
            yield session

    app.dependency_overrides[routes.get_db_session] = _session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(user_id: int, **kwargs) -> dict:
    """Заголовок Authorization для пользователя с данным Telegram ID."""
    user = {"id": user_id, "first_name": kwargs.pop("name", "Тест")}
    if "username" in kwargs:
        user["username"] = kwargs.pop("username")
    return {"Authorization": "tma " + sign_init_data(TEST_TOKEN, user, **kwargs)}
