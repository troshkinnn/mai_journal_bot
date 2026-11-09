from aiogram import Router

from handlers.admin import admin_router
from handlers.help_request import help_request_router
from handlers.start import start_router
from handlers.user_commands import user_router

# Порядок важен: более специфичные роутеры выше.
# Новый роутер добавляется одной строкой сюда.
routers: list[Router] = [
    admin_router,
    help_request_router,
    start_router,
    user_router,
]
