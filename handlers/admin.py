"""
Панель создателей бота. На старте проекта (одна группа) — самый простой
способ назначать представителей и вести справочники предметов/кабинетов.
Когда идея масштабируется на весь вуз, этот роутер стоит заменить на
полноценную админ-панель с формами регистрации групп.
"""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from common.access import is_bot_owner
from db.queries import (
    create_group,
    create_subject,
    get_group_by_name,
    get_or_create_user,
    set_member_role,
)

admin_router = Router()


@admin_router.message(Command("new_group"))
async def new_group(message: Message, session):
    """/new_group Название группы | Факультет | Курс"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        payload = message.text.split(maxsplit=1)[1]
        name, faculty, course = [p.strip() for p in payload.split("|")]
    except (IndexError, ValueError):
        await message.answer("Формат: /new_group Название | Факультет | Курс")
        return

    group = await get_group_by_name(session, name)
    if group:
        await message.answer("Такая группа уже существует.")
        return

    group = await create_group(session, name=name, faculty=faculty, course=int(course))
    await message.answer(f"✅ Группа «{group.name}» создана (id={group.id}).")


@admin_router.message(Command("new_subject"))
async def new_subject(message: Message, session):
    """/new_subject group_id | Название предмета | ФИО препода | Кабинет"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        payload = message.text.split(maxsplit=1)[1]
        group_id, name, teacher, room = [p.strip() for p in payload.split("|")]
    except (IndexError, ValueError):
        await message.answer("Формат: /new_subject group_id | Название | ФИО препода | Кабинет")
        return

    subject = await create_subject(
        session, group_id=int(group_id), name=name, teacher_name=teacher, room=room
    )
    await message.answer(f"✅ Предмет «{subject.name}» добавлен.")


@admin_router.message(Command("set_role"))
async def set_role(message: Message, session):
    """/set_role user_id | group_id | starosta|curator|zam_starosty|student"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        payload = message.text.split(maxsplit=1)[1]
        user_id, group_id, role = [p.strip() for p in payload.split("|")]
    except (IndexError, ValueError):
        await message.answer("Формат: /set_role user_id | group_id | starosta|curator|zam_starosty|student")
        return

    if role not in {"starosta", "curator", "zam_starosty", "student"}:
        await message.answer("Неизвестная роль.")
        return

    # На случай если пользователь ещё не писал боту
    await get_or_create_user(session, user_id=int(user_id), full_name="—")
    await set_member_role(session, user_id=int(user_id), group_id=int(group_id), role=role)
    await message.answer(f"✅ Роль «{role}» назначена пользователю {user_id} в группе {group_id}.")
