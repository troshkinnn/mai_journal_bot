"""Вопрос автору заявки «Помогли решить вопрос?» через некоторое время после отклика.

Планировщик (main.py) раз в FOLLOWUP_CHECK_MINUTES минут вызывает send_help_followups:
для взятых заявок с наступившим followup_at автору приходит сообщение с кнопками
«✅ Да, решён» / «🔄 Нет, вернуть в поиск» / «⏳ Ещё разбираемся» (обработка — handlers/help_request.py).
После отправки followup_at сбрасывается, «Ещё разбираемся» назначает новый вопрос.
"""

import asyncio
import html
import logging
from typing import Optional

from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select, update

from db.models import HelpRequest, utcnow

logger = logging.getLogger(__name__)

FOLLOWUP_CHECK_MINUTES = 10
CB_YES = "hf:yes:"
CB_NO = "hf:no:"
CB_LATER = "hf:later:"


def followup_keyboard(request_id: int, helper_username: Optional[str] = None) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="✅ Да, вопрос решён", callback_data=f"{CB_YES}{request_id}")],
        [InlineKeyboardButton(text="🔄 Нет, вернуть в поиск", callback_data=f"{CB_NO}{request_id}")],
        [InlineKeyboardButton(text="⏳ Ещё разбираемся", callback_data=f"{CB_LATER}{request_id}")],
    ]
    if helper_username:
        rows.append([InlineKeyboardButton(text="💬 Написать помощнику", url=f"https://t.me/{helper_username}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def followup_text(topic: str, helper_name: Optional[str]) -> str:
    helper = html.escape(helper_name or "Помощник")
    return (
        "🤝 <b>Удалось разобраться?</b>\n\n"
        f"По вопросу «{html.escape(topic)}» тебе помогает <b>{helper}</b>.\n"
        "Если вопрос решён, отметь это — помощник получит +1 к рейтингу."
    )


async def send_help_followups(bot, session_pool) -> int:
    """Рассылает вопросы по всем заявкам с наступившим временем. Возвращает число отправленных."""
    sent = 0
    try:
        async with session_pool() as session:
            rows = (
                await session.execute(
                    select(
                        HelpRequest.id, HelpRequest.author_id, HelpRequest.topic,
                        HelpRequest.helper_name, HelpRequest.helper_username,
                    ).where(
                        HelpRequest.status == "in_progress",
                        HelpRequest.followup_at.is_not(None),
                        HelpRequest.followup_at <= utcnow(),
                    )
                )
            ).all()
            for row in rows:
                # Сначала снимаем отметку: при сбое отправки вопрос не будет приходить каждые 10 минут
                await session.execute(update(HelpRequest).where(HelpRequest.id == row.id).values(followup_at=None))
                await session.commit()
                try:
                    await bot.send_message(
                        chat_id=row.author_id,
                        text=followup_text(row.topic, row.helper_name),
                        reply_markup=followup_keyboard(row.id, row.helper_username),
                    )
                    sent += 1
                except TelegramForbiddenError:
                    logger.info("Вопрос по заявке %s не доставлен: автор заблокировал бота.", row.id)
                except Exception as e:
                    logger.warning("Не удалось спросить автора заявки %s: %r", row.id, e)
                await asyncio.sleep(0.05)
    except Exception:
        logger.exception("Ошибка рассылки вопросов «Помогли решить вопрос?»")
    if sent:
        logger.info("Вопросов «Помогли?» отправлено: %s", sent)
    return sent
