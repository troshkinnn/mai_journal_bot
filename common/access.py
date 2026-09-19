"""
Роли внутри группы:
    student       — обычный участник, только чтение
    zam_starosty  — зам. старосты, может вести ДЗ/материалы/КР
    starosta      — староста, полные права внутри своей группы
    curator       — куратор группы, полные права внутри своей группы

Назначение представителей (starosta/curator/zam_starosty) на старте проекта
выполняется вручную создателями бота (см. config.owner_ids) — самостоятельной
регистрации "я староста" пока нет.
"""

from config import config
from db.queries import get_membership

REPRESENTATIVE_ROLES = {"starosta", "curator", "zam_starosty"}


def is_bot_owner(user_id: int) -> bool:
    return user_id in config.owner_ids


async def is_group_representative(session, user_id: int, group_id: int) -> bool:
    """Может ли пользователь публиковать ДЗ/материалы/КР от имени группы."""
    if is_bot_owner(user_id):
        return True
    member = await get_membership(session, user_id, group_id)
    return bool(member and member.role in REPRESENTATIVE_ROLES)
