"""Тесты бота: запросы к БД, модерация, уведомления, напоминания, миграция колонки."""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

import handlers.help_request as hr
import services.deadline_reminders as dr
import services.help_notifications as hn
import services.moderation as mod
from db import queries as q
from db.engine import add_missing_columns
from db.models import HelpRequest, Homework, Student, Subject
from tests.conftest import OWNER_ID, STAROSTA_ID, STUDENT_ID

pytestmark = pytest.mark.anyio


def make_bot():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    return bot


# ---------- запросы к БД ----------

async def test_user_and_group_queries(maker):
    async with maker() as s:
        u = await q.get_or_create_user(s, 5, "Иван", "iv")
        assert u.telegram_id == 5
        assert await q.get_user_groups(s, 5) == []  # группа не выбрана

        g = await q.create_group(s, "Тест-1")
        await q.get_or_create_user(s, 5, "—")  # заглушка имя не затирает
        await q.set_member_role(s, 5, g.id, "starosta")

        memberships = await q.get_user_groups(s, 5)
        assert len(memberships) == 1 and memberships[0].group.name == "Тест-1"
        assert memberships[0].full_name == "Иван" and memberships[0].role == "starosta"
        assert (await q.get_membership(s, 5, g.id)).role == "starosta"

        subject = await q.create_subject(s, g.id, "Матан", "Петров")
        assert subject.teacher == "Петров"
        await q.add_homework(s, subject.id, "задача", "2026-11-01")
        assert len(await q.get_active_homeworks(s, g.id)) == 1
        assert await q.get_upcoming_events(s, g.id) == []


async def test_remove_help_request_query(maker):
    async with maker() as s:
        s.add(HelpRequest(author_id=7, author_name="A", course=1, subject_id=1, topic="t", description="d"))
        await s.commit()
        rows = await q.list_active_help_requests(s)
        assert rows[0][1] == "Математика"
        req_id = rows[0][0].id
        assert await q.remove_help_request(s, req_id) is True
        assert await q.remove_help_request(s, req_id) is False  # повторно нельзя
        assert await q.list_active_help_requests(s) == []


# ---------- миграция колонки ----------

async def test_migration_adds_helper_id():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.execute(text("CREATE TABLE help_requests (id INTEGER PRIMARY KEY, status VARCHAR(32))"))
        await c.run_sync(add_missing_columns)
        await c.run_sync(add_missing_columns)  # повторный запуск безопасен
        cols = [r[1] for r in (await c.execute(text("PRAGMA table_info(help_requests)"))).all()]
        assert "helper_id" in cols
    await engine.dispose()


# ---------- уведомления помощнику ----------

def test_transitions():
    d = hn.describe_transition
    assert d("in_progress", "closed") == "closed"
    assert d("in_progress", "open") == "reopened"
    assert d("in_progress", "cancelled") == "cancelled"
    assert d("in_progress", "removed") == "removed"
    assert d("open", "cancelled") is None
    assert d("open", "closed") is None
    assert d(None, "closed") is None


async def test_helper_notification_is_background_and_safe():
    bot = make_bot()
    hn.schedule_status_notification(bot, old_status="in_progress", new_status="closed", helper_id=9, topic="<i>т</i>")
    await asyncio.sleep(0.05)
    kw = bot.send_message.call_args.kwargs
    assert kw["chat_id"] == 9 and "&lt;i&gt;" in kw["text"] and "решён" in kw["text"]

    bot.send_message.reset_mock()
    hn.schedule_status_notification(bot, old_status="in_progress", new_status="closed", helper_id=None, topic="t")
    hn.schedule_status_notification(bot, old_status="open", new_status="closed", helper_id=9, topic="t")
    await asyncio.sleep(0.05)
    bot.send_message.assert_not_awaited()

    bot.send_message = AsyncMock(side_effect=RuntimeError("telegram down"))
    assert await hn.notify_helper(bot, 9, "t", "closed") is False  # ошибка не пробрасывается


# ---------- модерация ----------

def _callback(user_id, data, bot):
    cb = MagicMock(spec=CallbackQuery)
    cb.data = data
    cb.from_user = MagicMock(id=user_id, full_name="Модератор")
    cb.answer = AsyncMock()
    cb.bot = bot
    msg = MagicMock(spec=Message)
    msg.html_text = "заявка"
    msg.edit_text = AsyncMock()
    cb.message = msg
    return cb


async def _taken_request(maker):
    async with maker() as s:
        r = HelpRequest(
            author_id=STUDENT_ID, author_name="A", course=1, subject_id=1, topic="t",
            description="d" * 900, status="in_progress", helper_id=STAROSTA_ID,
        )
        s.add(r)
        await s.commit()
        return r.id


async def test_owner_notification_format(maker):
    bot = make_bot()
    mod.schedule_owner_notification(
        bot, request_id=1, author_id=7, author_name="<b>A</b>", author_username="x_y",
        course=1, subject_name="Математика", topic="t", description="d" * 900,
    )
    await asyncio.sleep(0.05)
    kw = bot.send_message.call_args.kwargs
    assert kw["chat_id"] == OWNER_ID and "&lt;b&gt;" in kw["text"] and "@x_y" in kw["text"] and "…" in kw["text"]
    assert kw["reply_markup"] is not None


async def test_non_owner_cannot_moderate(maker):
    req_id = await _taken_request(maker)
    async with maker() as s:
        cb = _callback(555, f"mod:hide:{req_id}", make_bot())
        await hr.moderate_request(cb, s)
        assert cb.answer.call_args.kwargs.get("show_alert")
        assert (await s.get(HelpRequest, req_id)).status == "in_progress"


async def test_owner_hides_request_and_notifies_author_and_helper(maker):
    req_id = await _taken_request(maker)
    bot = make_bot()
    async with maker() as s:
        cb = _callback(OWNER_ID, f"mod:hide:{req_id}", bot)
        await hr.moderate_request(cb, s)
        await asyncio.sleep(0.05)
        assert (await s.get(HelpRequest, req_id)).status == "removed"
        assert sorted(c.kwargs["chat_id"] for c in bot.send_message.call_args_list) == [STAROSTA_ID, STUDENT_ID]
        cb.message.edit_text.assert_awaited()

        again = _callback(OWNER_ID, f"mod:hide:{req_id}", bot)
        await hr.moderate_request(again, s)
        assert "уже" in again.answer.call_args.args[0].lower()


# ---------- напоминания о дедлайнах ----------

NOW = datetime(2026, 10, 25, 18, 0, tzinfo=dr.TZ)


async def _seed_homework(maker):
    async with maker() as s:
        s.add_all([
            Homework(subject_id=1, text="Решить №1-5 " + "x" * 300, deadline="2026-10-26"),
            Homework(subject_id=1, text="Позже", deadline="2026-10-27"),
            Homework(subject_id=2, text="Лаба", deadline="2026-10-26"),
            Student(telegram_id=300, group_id=None),
        ])
        await s.commit()


def test_tomorrow_key():
    assert dr.tomorrow_key(NOW) == "2026-10-26"
    assert dr.tomorrow_key(datetime(2026, 12, 31, 23, 0, tzinfo=dr.TZ)) == "2027-01-01"


async def test_reminders_sent_per_group(maker, monkeypatch):
    monkeypatch.setattr(dr, "SEND_DELAY", 0)
    await _seed_homework(maker)
    bot = make_bot()
    assert await dr.send_deadline_reminders(bot, maker, now=NOW) == 3

    by_chat = {c.kwargs["chat_id"]: c.kwargs["text"] for c in bot.send_message.call_args_list}
    assert set(by_chat) == {STAROSTA_ID, STUDENT_ID, 200}  # студент без группы (300) не получает
    assert "Математика" in by_chat[STUDENT_ID] and "Позже" not in by_chat[STUDENT_ID] and "…" in by_chat[STUDENT_ID]
    assert "Физика" in by_chat[200] and "Математика" not in by_chat[200]


async def test_reminders_only_user_and_blocked_bot(maker, monkeypatch):
    monkeypatch.setattr(dr, "SEND_DELAY", 0)
    await _seed_homework(maker)

    blocked = make_bot()
    blocked.send_message = AsyncMock(side_effect=TelegramForbiddenError(method=MagicMock(), message="blocked"))
    assert await dr.send_deadline_reminders(blocked, maker, only_user_id=STUDENT_ID, now=NOW) == 0
    assert blocked.send_message.await_count == 1

    bot = make_bot()
    assert await dr.send_deadline_reminders(bot, maker, only_user_id=300, now=NOW) == 0
    bot.send_message.assert_not_awaited()


async def test_reminders_no_homework(maker):
    bot = make_bot()
    assert await dr.send_deadline_reminders(bot, maker, now=datetime(2026, 1, 1, tzinfo=dr.TZ)) == 0


async def test_reminders_skip_homework_marked_done(maker, monkeypatch):
    from db.models import HomeworkDone

    monkeypatch.setattr(dr, "SEND_DELAY", 0)
    await _seed_homework(maker)
    async with maker() as s:
        s.add(HomeworkDone(homework_id=1, telegram_id=STUDENT_ID))  # студент уже сделал матанализ
        await s.commit()

    bot = make_bot()
    assert await dr.send_deadline_reminders(bot, maker, now=NOW) == 2
    chats = {c.kwargs["chat_id"] for c in bot.send_message.call_args_list}
    assert chats == {STAROSTA_ID, 200}  # остальным напоминание по-прежнему приходит
