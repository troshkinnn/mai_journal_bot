"""Назначение ролей в группе: общие правила для бота (/set_role) и мини-приложения.

Кто кого может назначать:
  - основатели (OWNER_IDS): любую роль в любой группе;
  - куратор: старосту, заместителя, студента в своей группе;
  - староста: заместителя и студента в своей группе;
  - заместитель и студент: никого.
Менять роль можно только тому, кто ниже тебя по рангу (староста не разжалует куратора
или другого старосту). Пользователя из другой группы переводит только основатель.

Назначенный пользователь привязывается к группе. Если он ещё ни разу не открывал бота,
запись создаётся заранее: при первом входе в мини-приложение у него уже будут права.
"""

import asyncio
import html
import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.access import is_bot_owner
from config import config
from db.models import Group, Student

logger = logging.getLogger(__name__)

ROLE_RANK = {"student": 0, "zam_starosty": 1, "starosta": 2, "curator": 3}
ROLES = tuple(ROLE_RANK)
ROLE_LABELS = {
    "student": "студент",
    "zam_starosty": "заместитель старосты",
    "starosta": "староста",
    "curator": "куратор",
}
# Как роль можно написать в команде бота
ROLE_ALIASES = {
    "student": "student", "студент": "student",
    "zam_starosty": "zam_starosty", "zam": "zam_starosty", "зам": "zam_starosty",
    "заместитель": "zam_starosty", "замстаросты": "zam_starosty", "зам_старосты": "zam_starosty",
    "starosta": "starosta", "староста": "starosta",
    "curator": "curator", "куратор": "curator",
}


class RoleError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class RoleAssignment:
    telegram_id: int
    group_id: int
    group_name: str
    role: str
    previous_role: Optional[str]
    full_name: Optional[str]


def parse_role(value: str) -> Optional[str]:
    return ROLE_ALIASES.get((value or "").strip().lower().replace(" ", "_").replace("ё", "е"))


async def _student(session: AsyncSession, telegram_id: int) -> Optional[Student]:
    return (await session.execute(select(Student).where(Student.telegram_id == telegram_id))).scalar_one_or_none()


async def assignable_roles(session: AsyncSession, actor_id: int, group_id: int) -> list[str]:
    """Роли, которые actor может выдавать в группе (пустой список: управлять ролями нельзя)."""
    if is_bot_owner(actor_id):
        return list(ROLES)
    actor = await _student(session, actor_id)
    if not actor or actor.group_id != group_id:
        return []
    rank = ROLE_RANK.get(actor.role or "student", 0)
    if rank < ROLE_RANK["starosta"]:
        return []
    return [r for r, r_rank in ROLE_RANK.items() if r_rank < rank]


async def assign_role(
    session: AsyncSession,
    actor_id: int,
    target_id: int,
    group_id: int,
    role: str,
) -> RoleAssignment:
    """Назначает роль. Бросает RoleError с HTTP-кодом и понятным текстом."""
    if role not in ROLE_RANK:
        raise RoleError(400, "Неизвестная роль")
    group = await session.get(Group, group_id)
    if not group:
        raise RoleError(404, "Группа не найдена")

    owner = is_bot_owner(actor_id)
    allowed = await assignable_roles(session, actor_id, group_id)
    if not allowed:
        raise RoleError(403, "Назначать роли могут староста, куратор своей группы и основатели")
    if role not in allowed:
        raise RoleError(403, f"Вы не можете назначить роль «{ROLE_LABELS[role]}»")
    if target_id == actor_id and not owner:
        raise RoleError(400, "Нельзя менять роль самому себе")

    target = await _student(session, target_id)
    previous_role = target.role if target else None
    if target and not owner:
        if target.group_id not in (None, group_id):
            raise RoleError(
                403,
                "Пользователь состоит в другой группе. Пусть сначала выберет вашу группу в приложении",
            )
        actor = await _student(session, actor_id)
        if target.group_id == group_id and ROLE_RANK.get(target.role or "student", 0) >= ROLE_RANK.get(actor.role, 0):
            raise RoleError(403, "Нельзя менять роль тому, у кого роль не ниже вашей")

    if target:
        target.group_id = group_id
        target.role = role
    else:
        target = Student(telegram_id=target_id, group_id=group_id, role=role, full_name="—")
        session.add(target)
    await session.commit()

    return RoleAssignment(
        telegram_id=target_id,
        group_id=group_id,
        group_name=group.name,
        role=role,
        previous_role=previous_role,
        full_name=None if target.full_name == "—" else target.full_name,
    )


def role_notification_text(assignment: RoleAssignment) -> str:
    group = html.escape(assignment.group_name)
    if assignment.role == "student":
        return f"ℹ️ Твоя роль в группе <b>{group}</b> изменена: теперь ты <b>студент</b>."
    return (
        f"🎓 Тебе выдана роль <b>{ROLE_LABELS[assignment.role]}</b> в группе <b>{group}</b>.\n\n"
        "Открой «Дневник МАИ»: на вкладке «Дедлайны» появилась кнопка «Добавить задание», "
        "а ещё можно прикреплять файлы до 100 МБ."
    )


async def notify_role_assigned(bot, assignment: RoleAssignment) -> bool:
    """Сообщает пользователю о новой роли. Ошибки только логируются."""
    if bot is None:
        return False
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    from services.bot_commands import set_user_menu

    # /set_role и /roles в меню «/» — только тем, кто может назначать роли
    await set_user_menu(bot, assignment.telegram_id, assignment.role in ("starosta", "curator"))

    markup = None
    if config.webapp_url.startswith("https://"):
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть Дневник МАИ", web_app=WebAppInfo(url=config.webapp_url))
        ]])
    try:
        await asyncio.wait_for(
            bot.send_message(chat_id=assignment.telegram_id, text=role_notification_text(assignment), reply_markup=markup),
            timeout=10,
        )
        return True
    except Exception as e:
        logger.warning("Не удалось сообщить пользователю %s о новой роли: %r", assignment.telegram_id, e)
        return False
