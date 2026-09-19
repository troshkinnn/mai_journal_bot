from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from common.texts import get_text
from db.queries import get_or_create_user, get_user_groups
from kbds.inline_kbds import main_menu_kbds

start_router = Router()


@start_router.message(CommandStart())
async def start_handler(message: Message, session):
    await get_or_create_user(
        session,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
    )

    memberships = await get_user_groups(session, message.from_user.id)

    if not memberships:
        await message.answer(get_text("welcome") + "\n\n" + get_text("no_group"))
        return

    # MVP: пока у пользователя одна группа — берём первую
    await message.answer(get_text("welcome"), reply_markup=main_menu_kbds())


@start_router.callback_query(F.data == "menu:main")
async def show_main_menu(callback: CallbackQuery, session):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.message.edit_text(get_text("no_group"))
        await callback.answer()
        return

    await callback.message.edit_text(
        get_text("main_menu_title", group_name=memberships[0].group.name if hasattr(memberships[0], "group") else ""),
        reply_markup=main_menu_kbds(),
    )
    await callback.answer()
