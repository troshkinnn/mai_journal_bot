"""Модерация заявок взаимопомощи прямо в боте (только для основателей из OWNER_IDS).

- Новая заявка приходит основателям с кнопками «Скрыть» / «Оставить» (см. services/moderation.py).
- /requests показывает последние активные заявки с кнопкой «Скрыть».
Скрытая заявка получает статус "removed": пропадает из ленты, откликнуться на неё нельзя.
"""

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from common.access import is_bot_owner
from db.queries import HELP_STATUS_REMOVED, get_help_request, list_active_help_requests, remove_help_request
from services.help_notifications import schedule_status_notification
from services.moderation import (
    CB_HIDE,
    CB_KEEP,
    format_request_text,
    moderation_keyboard,
    notify_author_removed,
)

logger = logging.getLogger(__name__)

help_request_router = Router()


@help_request_router.message(Command("requests"))
async def list_requests(message: Message, session):
    """/requests — последние открытые и взятые в работу заявки."""
    if not is_bot_owner(message.from_user.id):
        return

    rows = await list_active_help_requests(session, limit=10)
    if not rows:
        await message.answer("Активных заявок нет.")
        return

    for req, subject_name in rows:
        await message.answer(
            format_request_text(
                request_id=req.id,
                author_id=req.author_id,
                author_name=req.author_name,
                author_username=req.author_username,
                course=req.course,
                subject_name=subject_name,
                topic=req.topic,
                description=req.description,
                status=req.status,
                title="📋 <b>Заявка</b>",
            ),
            reply_markup=moderation_keyboard(req.id, with_keep=False),
        )


async def _finish(callback: CallbackQuery, note: str) -> None:
    """Дописывает итог к сообщению и убирает кнопки."""
    msg = callback.message
    if isinstance(msg, Message):
        try:
            await msg.edit_text(f"{msg.html_text}\n\n{note}", reply_markup=None)
        except Exception as e:
            logger.warning("Не удалось обновить сообщение модерации: %r", e)


@help_request_router.callback_query(F.data.startswith(f"{CB_HIDE}:") | F.data.startswith(f"{CB_KEEP}:"))
async def moderate_request(callback: CallbackQuery, session):
    if not is_bot_owner(callback.from_user.id):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return

    action, _, raw_id = (callback.data or "").rpartition(":")
    try:
        request_id = int(raw_id)
    except ValueError:
        await callback.answer("Некорректные данные.", show_alert=True)
        return

    moderator = callback.from_user.full_name

    if action == CB_KEEP:
        await _finish(callback, f"✅ Оставлена ({moderator})")
        await callback.answer("Заявка оставлена.")
        return

    req = await get_help_request(session, request_id)
    if not req:
        await _finish(callback, "⚠️ Заявка не найдена (возможно, удалена).")
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    author_id, topic, helper_id, old_status = req.author_id, req.topic, req.helper_id, req.status
    if not await remove_help_request(session, request_id):
        await _finish(callback, "ℹ️ Уже скрыта.")
        await callback.answer("Заявка уже скрыта.")
        return

    await notify_author_removed(callback.bot, author_id, topic)
    schedule_status_notification(
        callback.bot,
        old_status=old_status,
        new_status=HELP_STATUS_REMOVED,
        helper_id=helper_id,
        topic=topic,
    )
    logger.info("Заявка #%s скрыта модератором %s (%s)", request_id, callback.from_user.id, HELP_STATUS_REMOVED)
    await _finish(callback, f"🚫 Скрыта ({moderator})")
    await callback.answer("Заявка скрыта.")


# ---------- «Помогли решить вопрос?» (services/help_followup.py) ----------

@help_request_router.callback_query(F.data.startswith("hf:"))
async def answer_followup(callback: CallbackQuery, session):
    """Ответ автора на вопрос бота после отклика: решён / вернуть в поиск / ещё разбираемся."""
    from services.help_followup import CB_LATER, CB_NO, CB_YES
    from services.help_lifecycle import CLOSED, OPEN, HelpError, change_status, postpone_followup

    data = callback.data or ""
    try:
        request_id = int(data.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректные данные.", show_alert=True)
        return

    req = await get_help_request(session, request_id)
    if not req or req.author_id != callback.from_user.id:
        await callback.answer("Это не ваша заявка.", show_alert=True)
        return

    if data.startswith(CB_LATER):
        if await postpone_followup(session, request_id, callback.from_user.id):
            from config import config
            hours = config.help_followup_hours
            hours_text = f"{hours:g} ч" if hours >= 1 else f"{round(hours * 60)} мин"
            await _finish(callback, f"⏳ Хорошо, спрошу ещё раз через {hours_text}.")
            await callback.answer("Спрошу позже")
        else:
            await _finish(callback, "ℹ️ Заявка уже не в работе.")
            await callback.answer()
        return

    target = CLOSED if data.startswith(CB_YES) else OPEN
    try:
        await change_status(session, request_id, callback.from_user.id, target, callback.bot)
    except HelpError as e:
        await _finish(callback, f"ℹ️ {e.detail}")
        await callback.answer(e.detail, show_alert=True)
        return

    if target == CLOSED:
        await _finish(callback, "✅ Отлично! Вопрос отмечен решённым, помощник получил +1 к рейтингу.")
        await callback.answer("Вопрос решён")
    else:
        await _finish(callback, "🔄 Заявка снова в общем поиске, кто-нибудь ещё откликнется.")
        await callback.answer("Вернули в поиск")
