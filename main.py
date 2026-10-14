import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from config import config
from db.engine import create_db, session_maker
from middlewares.db import DataBaseSession
from handlers.start import start_router
from handlers.admin import admin_router
from api.routes import router as api_router

bot = Bot(token=config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

dp.update.middleware(DataBaseSession(session_pool=session_maker))
dp.include_router(admin_router)
dp.include_router(start_router)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_db()
    await bot.delete_webhook(drop_pending_updates=True)
    bot_task = asyncio.create_task(dp.start_polling(bot))
    print("FastAPI и Telegram Bot успешно запущены параллельно.")
    yield
    bot_task.cancel()
    await bot.session.close()


app = FastAPI(title="MAI Journal Core API", lifespan=lifespan)
app.include_router(api_router)


@app.get("/")
async def serve_index():
    return FileResponse("webapp/index.html")


app.mount("/static", StaticFiles(directory="webapp"), name="static")