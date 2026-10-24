import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.routes import router as api_router
from config import config
from db.engine import create_db, session_maker
from handlers.admin import admin_router
from handlers.start import start_router
from middlewares.db import DataBaseSession
from services.schedule_sync import sync_all_groups_nightly, sync_mai_groups_catalog

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
scheduler = AsyncIOScheduler(timezone="Europe/Moscow")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Создание таблиц БД
    await create_db()
    logger.info("База данных инициализирована.")

    # 2. Фоновое наполнение каталога групп МАИ
    asyncio.create_task(sync_mai_groups_catalog())

    # 3. Настройка Telegram-бота
    dp.update.middleware(DataBaseSession(session_pool=session_maker))
    dp.include_router(admin_router)
    dp.include_router(start_router)
    await bot.delete_webhook(drop_pending_updates=True)
    polling_task = asyncio.create_task(dp.start_polling(bot))

    # 4. Фоновый планировщик ночного обновления расписания (03:30 MSK)
    scheduler.add_job(
        sync_all_groups_nightly,
        trigger=CronTrigger(hour=3, minute=30),
        id="nightly_schedule_sync",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("🕒 Планировщик ночного обновления расписания запущен.")

    yield

    # Остановка сервисов
    scheduler.shutdown(wait=False)
    polling_task.cancel()
    try:
        await polling_task
    except asyncio.CancelledError:
        pass
    await bot.session.close()
    logger.info("Сервер и сервисы остановлены.")


# ВАЖНО: переменная app объявлена на самом верхнем уровне без отступов
app = FastAPI(title="Дневник МАИ API", lifespan=lifespan)
# Эндпоинты используют бота через request.app.state.bot (импорт main в routes дал бы циклическую зависимость)
app.state.bot = bot

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

webapp_dir = Path(__file__).resolve().parent / "webapp"
app.mount("/webapp", StaticFiles(directory=str(webapp_dir)), name="webapp")


@app.get("/")
async def root():
    return FileResponse(webapp_dir / "index.html")