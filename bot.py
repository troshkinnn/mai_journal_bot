import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from commands import cmd_list
from config import config
from db.engine import create_db, session_maker
from handlers.admin import admin_router
from handlers.events import events_router
from handlers.help_request import help_router
from handlers.homework import homework_router
from handlers.materials import materials_router
from handlers.start import start_router
from handlers.subjects import subjects_router
from middlewares.db import DataBaseSession

logging.basicConfig(level=logging.INFO)


async def main():
    bot = Bot(token=config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())

    dp.update.middleware(DataBaseSession(session_pool=session_maker))

    # Порядок важен: admin — команды-заглушки только для owner'ов,
    # остальные — основные пользовательские сценарии
    dp.include_router(admin_router)
    dp.include_router(start_router)
    dp.include_router(homework_router)
    dp.include_router(materials_router)
    dp.include_router(events_router)
    dp.include_router(subjects_router)
    dp.include_router(help_router)

    await create_db()
    await bot.set_my_commands(cmd_list)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
