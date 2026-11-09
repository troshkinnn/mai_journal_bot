import logging

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonDefault, Message, WebAppInfo

from config import config
from common.texts import get_text
from db.queries import get_or_create_user, get_user_groups

logger = logging.getLogger(__name__)

start_router = Router()


@start_router.message(CommandStart())
async def start_handler(message: Message, session):
    await get_or_create_user(
        session,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
    )

    # Общая кнопка меню ставится при старте сервера (main.py). Здесь сбрасываем персональную
    # кнопку чата на общую, иначе после смены адреса туннеля останется старая ссылка.
    try:
        await message.bot.set_chat_menu_button(chat_id=message.chat.id, menu_button=MenuButtonDefault())
    except Exception as e:
        logger.warning("Не удалось сбросить кнопку меню чата: %s", e)

    markup = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="Открыть Дневник МАИ", web_app=WebAppInfo(url=config.webapp_url))
        ]]
    )

    memberships = await get_user_groups(session, message.from_user.id)
    if not memberships:
        text = get_text("welcome") + "\n\n" + get_text("no_group")
    else:
        text = get_text("welcome") + "\n\n" + get_text("quick_commands")

    try:
        await message.answer(text, reply_markup=markup)
    except Exception as e:
        # Telegram отклоняет WebAppInfo с http:// URL — отвечаем хотя бы текстом
        logger.warning("Не удалось отправить сообщение с кнопкой WebApp: %s", e)
        await message.answer(text)
