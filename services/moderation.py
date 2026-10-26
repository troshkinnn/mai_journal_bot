"""Модерация заявок взаимопомощи: уведомления основателям и вспомогательные тексты.

Используется и эндпоинтами (api/routes.py), и роутером бота (handlers/help_request.py).
Модераторы — только основатели из config.owner_ids.
"""

import asyncio
import html
import logging
import re
from typing import Optional

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import config

logger = logging.getLogger(__name__)

CB_HIDE = "mod:hide"
CB_KEEP = "mod:keep"

NOTIFY_TIMEOUT = 10      # секунд на отправку одного сообщения
MAX_DESCRIPTION = 700    # символов описания в сообщении модератору

# Ссылки на фоновые задачи, чтобы их не собрал сборщик мусора
_background_tasks: set[asyncio.Task] = set()


def moderation_keyboard(request_id: int, with_keep: bool = True) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text="🚫 Скрыть", callback_data=f"{CB_HIDE}:{request_id}")]
    if with_keep:
        row.append(InlineKeyboardButton(text="✅ Оставить", callback_data=f"{CB_KEEP}:{request_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def format_request_text(
    *,
    request_id: int,
    author_id: int,
    author_name: str,
    author_username: Optional[str],
    course: int,
    subject_name: Optional[str],
    topic: str,
    description: str,
    status: Optional[str] = None,
    title: str = "🆕 <b>Новая заявка о помощи</b>",
) -> str:
    username = (author_username or "").strip().lstrip("@")
    author = html.escape(author_name.strip() or "Студент")
    if re.fullmatch(r"[A-Za-z0-9_]{1,32}", username):
        author += f" (@{username})"

    desc = description.strip()
    if len(desc) > MAX_DESCRIPTION:
        desc = desc[:MAX_DESCRIPTION].rstrip() + "…"

    lines = [
        f"{title} #{request_id}",
        "",
        f"📚 <b>Дисциплина:</b> {html.escape(subject_name or '—')} ({course} курс)",
        f"📌 <b>Тема:</b> {html.escape(topic)}",
        f"📝 {html.escape(desc)}",
        f"👤 <b>Автор:</b> {author}, id <code>{author_id}</code>",
    ]
    if status:
        lines.append(f"📊 <b>Статус:</b> {html.escape(status)}")
    return "\n".join(lines)


async def _send_to_owners(bot, text: str, request_id: int) -> None:
    for owner_id in config.owner_ids:
        try:
            await asyncio.wait_for(
                bot.send_message(
                    chat_id=owner_id,
                    text=text,
                    reply_markup=moderation_keyboard(request_id),
                ),
                timeout=NOTIFY_TIMEOUT,
            )
        except Exception as e:
            # Основатель мог не начинать диалог с ботом или Telegram недоступен
            logger.warning("Не удалось отправить заявку #%s основателю %s: %r", request_id, owner_id, e)


def schedule_owner_notification(
    bot,
    *,
    request_id: int,
    author_id: int,
    author_name: str,
    author_username: Optional[str],
    course: int,
    subject_name: Optional[str],
    topic: str,
    description: str,
) -> None:
    """Отправляет новую заявку основателям в фоне, не задерживая ответ API."""
    if bot is None:
        logger.warning("Заявка #%s не отправлена на модерацию: бот не подключён.", request_id)
        return
    if not config.owner_ids:
        logger.warning("Заявка #%s не отправлена на модерацию: OWNER_IDS пуст.", request_id)
        return

    text = format_request_text(
        request_id=request_id,
        author_id=author_id,
        author_name=author_name,
        author_username=author_username,
        course=course,
        subject_name=subject_name,
        topic=topic,
        description=description,
    )
    task = asyncio.create_task(_send_to_owners(bot, text, request_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def notify_author_removed(bot, author_id: int, topic: str) -> bool:
    """Сообщает автору, что заявка скрыта модератором. Ошибки только логируются."""
    if bot is None:
        return False
    text = (
        "🚫 <b>Твоя заявка о помощи скрыта модератором.</b>\n\n"
        f"📌 <b>Тема:</b> {html.escape(topic)}\n\n"
        "Если считаешь, что это ошибка, напиши создателям бота."
    )
    try:
        await asyncio.wait_for(bot.send_message(chat_id=author_id, text=text), timeout=NOTIFY_TIMEOUT)
        return True
    except Exception as e:
        logger.warning("Не удалось уведомить автора %s о скрытии заявки: %r", author_id, e)
        return False
