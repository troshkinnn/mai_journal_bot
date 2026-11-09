"""
Панель создателей бота. На старте проекта (одна группа) — самый простой
способ назначать представителей и вести справочники предметов.
Когда идея масштабируется на весь вуз, этот роутер стоит заменить на
полноценную админ-панель с формами регистрации групп.
Модерация заявок взаимопомощи — в handlers/help_request.py.
"""

import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select

from common.access import is_bot_owner
from db.engine import session_maker
from db.queries import (
    create_group,
    create_subject,
    get_group,
    get_group_by_name,
)
from db.models import Student
from services.deadline_reminders import send_deadline_reminders
from services.mai_parser import normalize_group_name
from services.roles import ROLE_LABELS, RoleError, assign_role, notify_role_assigned, parse_role

admin_router = Router()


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


@admin_router.message(Command("myid"))
async def my_id(message: Message):
    """/myid — любой пользователь узнаёт свой Telegram ID (чтобы передать его для назначения роли)."""
    await message.answer(
        f"Твой Telegram ID: <code>{message.from_user.id}</code>\n"
        "Отправь его основателю или старосте, чтобы тебе назначили роль."
    )


async def _resolve_group(session, token: str):
    """Группа по id или названию (М8О-108БВ-26)."""
    token = token.strip()
    if token.isdigit():
        return await get_group(session, int(token))
    return await get_group_by_name(session, normalize_group_name(token))


SET_ROLE_HELP = (
    "Формат: <code>/set_role telegram_id роль [группа]</code>\n"
    "Роли: староста, зам, куратор, студент.\n"
    "Группа — название (М8О-108БВ-26) или id. Если не указана, берётся группа пользователя "
    "(для старосты и куратора — их собственная группа).\n"
    "Пример: <code>/set_role 123456789 староста М8О-108БВ-26</code>\n"
    "Свой ID человек узнаёт командой /myid."
)


@admin_router.message(Command("set_role"))
async def set_role(message: Message, session):
    """/set_role telegram_id роль [группа]  (старый формат «id | group_id | role» тоже принимается)"""
    actor_id = message.from_user.id
    actor = (await session.execute(select(Student).where(Student.telegram_id == actor_id))).scalar_one_or_none()
    owner = is_bot_owner(actor_id)
    if not owner and not (actor and actor.role in ("starosta", "curator")):
        return  # остальным команда не отвечает

    try:
        raw = _payload(message)
    except IndexError:
        await message.answer(SET_ROLE_HELP)
        return

    if "|" in raw:
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) != 3:
            await message.answer(SET_ROLE_HELP)
            return
        target_raw, group_raw, role_raw = parts
    else:
        parts = raw.split()
        if len(parts) < 2:
            await message.answer(SET_ROLE_HELP)
            return
        target_raw, role_raw = parts[0], parts[1]
        group_raw = " ".join(parts[2:])

    target_raw = target_raw.lstrip("@")
    if not target_raw.isdigit():
        await message.answer("Укажи числовой Telegram ID (человек может узнать его командой /myid).\n\n" + SET_ROLE_HELP)
        return
    target_id = int(target_raw)

    role = parse_role(role_raw)
    if not role:
        await message.answer(f"Неизвестная роль «{html.escape(role_raw)}».\n\n" + SET_ROLE_HELP)
        return

    if group_raw:
        group = await _resolve_group(session, group_raw)
        if not group:
            await message.answer(f"Группа «{html.escape(group_raw)}» не найдена.")
            return
        group_id = group.id
    elif not owner:
        group_id = actor.group_id
    else:
        target = (await session.execute(select(Student).where(Student.telegram_id == target_id))).scalar_one_or_none()
        if not target or not target.group_id:
            await message.answer("Пользователь ещё не выбрал группу. Укажи группу последним словом.\n\n" + SET_ROLE_HELP)
            return
        group_id = target.group_id

    try:
        result = await assign_role(session, actor_id, target_id, group_id, role)
    except RoleError as e:
        await message.answer(f"⛔️ {html.escape(e.detail)}")
        return

    notified = await notify_role_assigned(message.bot, result)
    who = html.escape(result.full_name) if result.full_name else str(target_id)
    note = "" if notified else (
        "\n⚠️ Сообщение пользователю не доставлено: пусть один раз напишет боту /start. "
        "Права в приложении уже действуют."
    )
    await message.answer(
        f"✅ {who} — <b>{ROLE_LABELS[role]}</b> в группе <b>{html.escape(result.group_name)}</b>.{note}"
    )


@admin_router.message(Command("roles"))
async def list_roles(message: Message, session):
    """/roles [группа] — представители группы. Старосте и куратору — своей, основателям — любой."""
    actor_id = message.from_user.id
    actor = (await session.execute(select(Student).where(Student.telegram_id == actor_id))).scalar_one_or_none()
    owner = is_bot_owner(actor_id)
    if not owner and not (actor and actor.role in ("starosta", "curator", "zam_starosty")):
        return

    try:
        group_raw = _payload(message).strip()
    except IndexError:
        group_raw = ""
    if group_raw and owner:
        group = await _resolve_group(session, group_raw)
    else:
        group = await get_group(session, actor.group_id) if actor and actor.group_id else None
    if not group:
        await message.answer("Группа не найдена. Формат: /roles М8О-108БВ-26")
        return

    reps = (
        await session.execute(
            select(Student)
            .where(Student.group_id == group.id, Student.role.in_(("starosta", "curator", "zam_starosty")))
            .order_by(Student.role)
        )
    ).scalars().all()
    lines = [f"👥 <b>{html.escape(group.name)}</b> (id={group.id})"]
    if not reps:
        lines.append("Представителей пока нет.")
    for s in reps:
        name = html.escape(s.full_name if s.full_name and s.full_name != "—" else "без имени")
        uname = f" @{html.escape(s.username)}" if s.username else ""
        lines.append(f"• {ROLE_LABELS.get(s.role, s.role)}: {name}{uname} — <code>{s.telegram_id}</code>")
    await message.answer("\n".join(lines))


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
