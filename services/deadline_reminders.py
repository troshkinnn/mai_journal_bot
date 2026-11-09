"""Напоминания о дедлайнах ДЗ: в личку каждому студенту группы за день до срока.

Запускается планировщиком из main.py раз в сутки (REMINDER_HOUR по Москве).
Напоминание уходит по заданиям группы с дедлайном завтра, кроме тех,
которые студент уже отметил у себя выполненными (таблица homework_done).
"""

import asyncio
import html
import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from sqlalchemy import select

from config import config
from db.models import Homework, HomeworkDone, Student, Subject

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Moscow")
REMINDER_HOUR = 18      # во сколько отправлять (МСК)
SEND_DELAY = 0.05       # пауза между сообщениями, лимит Telegram ~30 сообщений в секунду
MAX_TEXT = 150          # символов текста задания в напоминании
MAX_ITEMS = 10          # заданий в одном сообщении


def tomorrow_key(now: Optional[datetime] = None) -> str:
    """Завтрашняя дата по Москве в формате YYYY-MM-DD (как хранится Homework.deadline)."""
    now = now or datetime.now(TZ)
    return (now.astimezone(TZ).date() + timedelta(days=1)).isoformat()


def format_reminder(items: list[tuple[str, str]]) -> str:
    """items: список (название предмета, текст задания)."""
    lines = ["⏰ <b>Завтра дедлайн</b>", ""]
    for subject, text in items[:MAX_ITEMS]:
        text = " ".join(text.split())
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT].rstrip() + "…"
        lines.append(f"• <b>{html.escape(subject)}</b>: {html.escape(text)}")
    if len(items) > MAX_ITEMS:
        lines.append(f"…и ещё {len(items) - MAX_ITEMS}")
    return "\n".join(lines)


def _markup() -> Optional[InlineKeyboardMarkup]:
    # Telegram отклоняет WebApp-кнопки с не-HTTPS адресом, тогда шлём без кнопки
    if not config.webapp_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="Открыть Дневник МАИ", web_app=WebAppInfo(url=config.webapp_url))
        ]]
    )


async def _send_one(bot, chat_id: int, text: str, markup) -> bool:
    for attempt in (1, 2):
        try:
            await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
            return True
        except TelegramForbiddenError:
            logger.info("Напоминание не доставлено: пользователь %s заблокировал бота.", chat_id)
            return False
        except TelegramRetryAfter as e:
            if attempt == 2:
                return False
            await asyncio.sleep(e.retry_after)
        except Exception as e:
            logger.warning("Не удалось отправить напоминание пользователю %s: %r", chat_id, e)
            return False
    return False


async def send_deadline_reminders(
    bot,
    session_pool,
    only_user_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> int:
    """Отправляет напоминания о заданиях с дедлайном завтра. Возвращает число доставленных.

    only_user_id: слать только одному пользователю (для проверки командой /remind_test).
    Функция не выбрасывает исключений: ошибки логируются.
    """
    try:
        day = tomorrow_key(now)
        async with session_pool() as session:
            rows = (
                await session.execute(
                    select(Homework.id, Subject.group_id, Subject.name, Homework.text)
                    .join(Subject, Homework.subject_id == Subject.id)
                    .where(Homework.deadline == day)
                    .order_by(Subject.name)
                )
            ).all()
            if not rows:
                logger.info("Напоминания: заданий с дедлайном %s нет.", day)
                return 0

            by_group: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
            for hw_id, group_id, subject_name, text in rows:
                by_group[group_id].append((hw_id, subject_name, text))

            stmt = select(Student.telegram_id, Student.group_id).where(Student.group_id.in_(list(by_group)))
            if only_user_id is not None:
                stmt = stmt.where(Student.telegram_id == only_user_id)
            students = (await session.execute(stmt)).all()

            done = set(
                (
                    await session.execute(
                        select(HomeworkDone.telegram_id, HomeworkDone.homework_id).where(
                            HomeworkDone.homework_id.in_([r[0] for r in rows])
                        )
                    )
                ).all()
            )

        markup = _markup()
        sent = 0
        for telegram_id, group_id in students:
            items = [(subj, text) for hw_id, subj, text in by_group[group_id] if (telegram_id, hw_id) not in done]
            if not items:
                continue  # всё, что завтра сдавать, студент уже сделал
            if await _send_one(bot, telegram_id, format_reminder(items), markup):
                sent += 1
            await asyncio.sleep(SEND_DELAY)

        logger.info("Напоминания о дедлайне %s: доставлено %s из %s.", day, sent, len(students))
        return sent
    except Exception:
        logger.exception("Ошибка при рассылке напоминаний о дедлайнах.")
        return 0
