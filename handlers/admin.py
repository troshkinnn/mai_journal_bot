"""
Панель создателей бота. На старте проекта (одна группа) — самый простой
способ назначать представителей и вести справочники предметов.
Когда идея масштабируется на весь вуз, этот роутер стоит заменить на
полноценную админ-панель с формами регистрации групп.
Модерация заявок взаимопомощи — в handlers/help_request.py.
"""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from common.access import is_bot_owner
from db.engine import session_maker
from db.queries import (
    create_group,
    create_subject,
    get_group,
    get_group_by_name,
    get_or_create_user,
    set_member_role,
)
from services.deadline_reminders import send_deadline_reminders
from services.mai_parser import normalize_group_name

admin_router = Router()

ROLES = {"starosta", "curator", "zam_starosty", "student"}


def _payload(message: Message) -> str:
    """Текст после команды или IndexError, если его нет."""
    return (message.text or "").split(maxsplit=1)[1]


@admin_router.message(Command("new_group"))
async def new_group(message: Message, session):
    """/new_group Название группы"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        name = normalize_group_name(_payload(message).strip())
    except IndexError:
        name = ""
    if not name:
        await message.answer("Формат: /new_group Название группы")
        return

    group = await get_group_by_name(session, name)
    if group:
        await message.answer(f"Такая группа уже существует (id={group.id}).")
        return

    group = await create_group(session, name=name)
    await message.answer(f"✅ Группа «{group.name}» создана (id={group.id}).")


@admin_router.message(Command("new_subject"))
async def new_subject(message: Message, session):
    """/new_subject group_id | Название предмета | ФИО препода"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        group_id, name, teacher = [p.strip() for p in _payload(message).split("|")]
        group_id = int(group_id)
    except (IndexError, ValueError):
        await message.answer("Формат: /new_subject group_id | Название | ФИО препода (group_id — число)")
        return

    if not await get_group(session, group_id):
        await message.answer(f"Группа с id={group_id} не найдена.")
        return

    subject = await create_subject(session, group_id=group_id, name=name, teacher_name=teacher or None)
    await message.answer(f"✅ Предмет «{subject.name}» добавлен в группу {group_id}.")


@admin_router.message(Command("set_role"))
async def set_role(message: Message, session):
    """/set_role telegram_id | group_id | starosta|curator|zam_starosty|student"""
    if not is_bot_owner(message.from_user.id):
        return

    try:
        user_id, group_id, role = [p.strip() for p in _payload(message).split("|")]
        user_id, group_id = int(user_id), int(group_id)
    except (IndexError, ValueError):
        await message.answer(
            "Формат: /set_role telegram_id | group_id | starosta|curator|zam_starosty|student "
            "(telegram_id и group_id — числа)"
        )
        return

    if role not in ROLES:
        await message.answer("Неизвестная роль.")
        return

    if not await get_group(session, group_id):
        await message.answer(f"Группа с id={group_id} не найдена.")
        return

    # На случай если пользователь ещё не писал боту
    await get_or_create_user(session, user_id=user_id, full_name="—")
    await set_member_role(session, user_id=user_id, group_id=group_id, role=role)
    await message.answer(
        f"✅ Роль «{role}» назначена пользователю {user_id}, группа: {group_id}. "
        "У студента одна группа, прежняя привязка заменена."
    )


@admin_router.message(Command("remind_test"))
async def remind_test(message: Message):
    """/remind_test — прислать себе напоминание о заданиях с дедлайном завтра (проверка рассылки)."""
    if not is_bot_owner(message.from_user.id):
        return

    sent = await send_deadline_reminders(message.bot, session_maker, only_user_id=message.from_user.id)
    if not sent:
        await message.answer(
            "Напоминание не отправлено: в твоей группе нет заданий с дедлайном завтра "
            "или ты не привязан к группе."
        )
