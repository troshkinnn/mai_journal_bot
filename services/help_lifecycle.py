"""Жизненный цикл заявки взаимопомощи: общие правила для API (мини-приложение) и кнопок бота.

open ──отклик──> in_progress ──> closed      (вопрос решён: помощнику +1 в рейтинге)
  │                  │       └──> open        (вернуть в поиск, помощник сбрасывается)
  ├──> closed        │
  └──────────────────┴──────────> cancelled   (отменена автором)
любой статус ──модератор──> removed           (скрыта, дальше менять нельзя)

После отклика бот через config.help_followup_hours часов спрашивает автора «Помогли решить вопрос?»
(services/help_followup.py). Автор может убрать заявку из своего списка (hide_request): открытая или
взятая заявка при этом отменяется, решённая остаётся в рейтинге помощника.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from config import config
from db.models import Attachment, HelpRequest, utcnow
from services import attachments as att
from services.help_notifications import schedule_status_notification

OPEN = "open"
IN_PROGRESS = "in_progress"
CLOSED = "closed"
CANCELLED = "cancelled"
REMOVED = "removed"

ALLOWED_TRANSITIONS = {
    OPEN: {CLOSED, CANCELLED},
    IN_PROGRESS: {OPEN, CLOSED, CANCELLED},
}
AUTHOR_TARGET_STATUSES = {OPEN, CLOSED, CANCELLED}


class HelpError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class StatusChange:
    request_id: int
    old_status: str
    new_status: str
    helper_id: Optional[int]
    helper_name: Optional[str]
    topic: str


def followup_time():
    return utcnow() + timedelta(hours=config.help_followup_hours)


async def change_status(session: AsyncSession, request_id: int, actor_id: int, new_status: str, bot=None) -> StatusChange:
    """Автор меняет статус своей заявки. Бросает HelpError с HTTP-кодом и понятным текстом."""
    if new_status == REMOVED or new_status not in AUTHOR_TARGET_STATUSES:
        raise HelpError(400, "Недопустимый статус")

    prev = (
        await session.execute(
            select(
                HelpRequest.author_id, HelpRequest.status, HelpRequest.helper_id,
                HelpRequest.helper_name, HelpRequest.topic,
            ).where(HelpRequest.id == request_id)
        )
    ).first()
    if not prev:
        raise HelpError(404, "Заявка не найдена")
    if prev.author_id != actor_id:
        raise HelpError(403, "Менять статус может только автор заявки")
    if prev.status == REMOVED:
        raise HelpError(403, "Заявка скрыта модератором")
    if new_status not in ALLOWED_TRANSITIONS.get(prev.status, set()):
        raise HelpError(409, f"Нельзя перевести заявку из статуса «{prev.status}» в «{new_status}»")

    values = {"status": new_status, "followup_at": None}
    if new_status == OPEN:
        # заявка вернулась в поиск, помощник сбрасывается
        values.update(helper_id=None, helper_name=None, helper_username=None, taken_at=None)

    # Условие по текущему статусу: если заявку успели изменить параллельно, обновление не пройдёт
    res = await session.execute(
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.author_id == actor_id, HelpRequest.status == prev.status)
        .values(**values)
    )
    await session.commit()
    if res.rowcount == 0:
        raise HelpError(409, "Статус заявки уже изменился, обновите страницу")

    schedule_status_notification(
        bot, old_status=prev.status, new_status=new_status, helper_id=prev.helper_id, topic=prev.topic
    )
    return StatusChange(request_id, prev.status, new_status, prev.helper_id, prev.helper_name, prev.topic)


async def hide_request(session: AsyncSession, request_id: int, actor_id: int, bot=None) -> str:
    """Автор убирает заявку: открытая/взятая отменяется (помощник получает уведомление),
    заявка пропадает из «Моих заявок», файлы удаляются. Возвращает итоговый статус."""
    req = await session.get(HelpRequest, request_id)
    if not req or req.author_hidden:
        raise HelpError(404, "Заявка не найдена")
    if req.author_id != actor_id:
        raise HelpError(403, "Убрать заявку может только её автор")

    status = req.status
    if status in (OPEN, IN_PROGRESS):
        status = (await change_status(session, request_id, actor_id, CANCELLED, bot)).new_status

    stored = (
        await session.execute(select(Attachment.stored_name).where(Attachment.help_request_id == request_id))
    ).scalars().all()
    await session.execute(delete(Attachment).where(Attachment.help_request_id == request_id))
    await session.execute(
        update(HelpRequest).where(HelpRequest.id == request_id).values(author_hidden=True, followup_at=None)
    )
    await session.commit()
    att.remove_files(list(stored))
    return status


async def postpone_followup(session: AsyncSession, request_id: int, actor_id: int) -> bool:
    """«Ещё разбираемся»: спросить ещё раз позже. False, если заявка уже не в работе."""
    res = await session.execute(
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.author_id == actor_id, HelpRequest.status == IN_PROGRESS)
        .values(followup_at=followup_time())
    )
    await session.commit()
    return res.rowcount > 0
