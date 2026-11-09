"""Уведомления помощнику об изменении статуса заявки взаимопомощи.

Кому что приходит:
- автор отметил вопрос решённым (in_progress -> closed): помощнику «вопрос решён»;
- автор вернул заявку в поиск (in_progress -> open): помощнику «заявка возвращена в поиск»;
- автор отменил заявку, которую уже взяли (in_progress -> cancelled): помощнику «заявка отменена»;
- модератор скрыл взятую заявку (in_progress -> removed): помощнику «заявка скрыта».
Автору о скрытии модератором сообщает services/moderation.notify_author_removed.
Ошибки отправки только логируются и на ответ API не влияют.
"""

import asyncio
import html
import logging
from typing import Optional

logger = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_IN_PROGRESS = "in_progress"
STATUS_CLOSED = "closed"
STATUS_CANCELLED = "cancelled"
STATUS_REMOVED = "removed"

NOTIFY_TIMEOUT = 10

_HELPER_TEXTS = {
    "closed": (
        "✅ <b>Вопрос решён</b>",
        "Автор заявки отметил, что вопрос решён. Спасибо за помощь! +1 к твоему рейтингу помощника.",
    ),
    "reopened": (
        "↩️ <b>Заявка возвращена в поиск</b>",
        "Автор вернул заявку в общий поиск, ты больше не назначен помощником. "
        "Если хочешь, можешь откликнуться снова.",
    ),
    "cancelled": (
        "🚫 <b>Заявка отменена</b>",
        "Автор отменил заявку. Спасибо, что откликнулся!",
    ),
    "removed": (
        "🚫 <b>Заявка скрыта модератором</b>",
        "Заявка, на которую ты откликнулся, больше недоступна.",
    ),
}

# Ссылки на фоновые задачи, чтобы их не собрал сборщик мусора
_background_tasks: set[asyncio.Task] = set()


def describe_transition(old_status: Optional[str], new_status: str) -> Optional[str]:
    """Тип уведомления помощнику или None, если уведомлять не о чем."""
    if old_status != STATUS_IN_PROGRESS:
        return None  # помощник назначается только у взятых заявок
    return {
        STATUS_CLOSED: "closed",
        STATUS_OPEN: "reopened",
        STATUS_CANCELLED: "cancelled",
        STATUS_REMOVED: "removed",
    }.get(new_status)


async def notify_helper(bot, helper_id: int, topic: str, kind: str) -> bool:
    if bot is None:
        logger.warning("Уведомление помощнику %s не отправлено: бот не подключён.", helper_id)
        return False
    title, body = _HELPER_TEXTS[kind]
    text = f"{title}\n\n📌 <b>Тема:</b> {html.escape(topic)}\n\n{body}"
    try:
        await asyncio.wait_for(bot.send_message(chat_id=helper_id, text=text), timeout=NOTIFY_TIMEOUT)
        return True
    except Exception as e:
        logger.warning("Не удалось уведомить помощника %s: %r", helper_id, e)
        return False


def schedule_status_notification(
    bot,
    *,
    old_status: Optional[str],
    new_status: str,
    helper_id: Optional[int],
    topic: str,
) -> None:
    """Отправляет уведомление помощнику в фоне, не задерживая ответ API."""
    kind = describe_transition(old_status, new_status)
    if kind is None or not helper_id:
        return
    task = asyncio.create_task(notify_helper(bot, helper_id, topic, kind))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
