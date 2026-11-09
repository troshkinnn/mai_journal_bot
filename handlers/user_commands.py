"""Команды бота для студентов: /help, /today, /tomorrow, /deadlines, /exams, /stats.

Данные те же, что в мини-приложении (расписание из базы, личные отметки «Выполнено»).
"""

import html
from datetime import date, timedelta
from typing import Optional

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from sqlalchemy import select

from common.access import REPRESENTATIVE_ROLES, is_bot_owner
from config import config
from db.models import Group, Homework, HomeworkDone, Lesson, Student, Subject
from services import stats as stats_service
from services.bot_commands import help_text

user_router = Router()

WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря"]
PAIR_STARTS = ["09:00", "10:45", "13:00", "14:45", "16:30", "18:15", "20:00"]
NUMBERS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣"]
TYPE_LABELS = {"ЛК": "лекция", "ПЗ": "практика", "ЛР": "лабораторная"}
EXAM_TYPES = {"ЭКЗАМЕН", "ЗАЧЕТ", "ДИФ. ЗАЧЕТ", "КОНСУЛЬТАЦИЯ"}


def app_markup(text: str = "Открыть Дневник МАИ") -> Optional[InlineKeyboardMarkup]:
    if not config.webapp_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, web_app=WebAppInfo(url=config.webapp_url))]])


def human_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}"


def short_teacher(name: Optional[str]) -> str:
    """«Ибрагимов Данис Наилевич» -> «Ибрагимов Д. Н.» (несколько преподавателей — через запятую)."""
    if not name:
        return ""
    result = []
    for person in name.split(","):
        parts = person.split()
        result.append(parts[0] + "".join(f" {p[0]}." for p in parts[1:3]) if len(parts) > 1 else person.strip())
    return ", ".join(result)


async def _student(session, telegram_id: int) -> Optional[Student]:
    return (await session.execute(select(Student).where(Student.telegram_id == telegram_id))).scalar_one_or_none()


async def _group_or_hint(message: Message, session) -> Optional[Group]:
    student = await _student(session, message.from_user.id)
    group = await session.get(Group, student.group_id) if student and student.group_id else None
    if not group:
        await message.answer(
            "Сначала выбери группу: открой приложение кнопкой ниже.",
            reply_markup=app_markup("Выбрать группу"),
        )
    return group


def format_day(d: date, lessons: list[Lesson], group_name: str) -> str:
    lines = [f"📅 <b>{human_date(d)}</b> · {html.escape(group_name)}", ""]
    if not lessons:
        lines.append("Пар нет 🎉")
        return "\n".join(lines)
    for i, lesson in enumerate(lessons):
        n = PAIR_STARTS.index(lesson.time_start) if lesson.time_start in PAIR_STARTS else i
        mark = "🔥 " if (lesson.lesson_type or "") in EXAM_TYPES else ""
        kind = TYPE_LABELS.get(lesson.lesson_type or "", (lesson.lesson_type or "").lower())
        lines.append(
            f"{NUMBERS[n] if n < len(NUMBERS) else '▫️'} {lesson.time_start}–{lesson.time_end} · "
            f"{mark}<b>{html.escape(lesson.name)}</b>{f' ({html.escape(kind)})' if kind else ''}"
        )
        details = " · ".join(x for x in (short_teacher(lesson.teacher_name), lesson.room) if x)
        if details:
            lines.append(f"      {html.escape(details)}")
    return "\n".join(lines)


async def _send_day(message: Message, session, offset: int) -> None:
    group = await _group_or_hint(message, session)
    if not group:
        return
    d = date.today() + timedelta(days=offset)
    lessons = (
        await session.execute(
            select(Lesson).where(Lesson.group_id == group.id, Lesson.date == d.isoformat()).order_by(Lesson.time_start)
        )
    ).scalars().all()
    await message.answer(format_day(d, list(lessons), group.name), reply_markup=app_markup("Всё расписание"))


@user_router.message(Command("help"))
async def cmd_help(message: Message, session):
    student = await _student(session, message.from_user.id)
    await message.answer(
        help_text(
            is_representative=bool(student and student.role in REPRESENTATIVE_ROLES),
            is_owner=is_bot_owner(message.from_user.id),
        ),
        reply_markup=app_markup(),
    )


@user_router.message(Command("today"))
async def cmd_today(message: Message, session):
    await _send_day(message, session, 0)


@user_router.message(Command("tomorrow"))
async def cmd_tomorrow(message: Message, session):
    await _send_day(message, session, 1)


@user_router.message(Command("deadlines"))
async def cmd_deadlines(message: Message, session):
    group = await _group_or_hint(message, session)
    if not group:
        return
    done_ids = select(HomeworkDone.homework_id).where(HomeworkDone.telegram_id == message.from_user.id)
    rows = (
        await session.execute(
            select(Homework, Subject.name)
            .join(Subject, Homework.subject_id == Subject.id)
            .where(Subject.group_id == group.id, Homework.id.not_in(done_ids))
            .order_by(Homework.deadline.is_(None), Homework.deadline)
        )
    ).all()
    if not rows:
        await message.answer("🎉 Невыполненных заданий нет.", reply_markup=app_markup("Открыть дедлайны"))
        return

    today = date.today()
    lines = [f"⏳ <b>Невыполненные задания</b> · {len(rows)}", ""]
    for hw, subject_name in rows[:15]:
        if hw.deadline:
            d = date.fromisoformat(hw.deadline)
            days = (d - today).days
            when = (
                f"🔴 просрочено ({d:%d.%m})" if days < 0
                else "🟠 сегодня" if days == 0
                else "🟡 завтра" if days == 1
                else f"до {d:%d.%m}"
            )
        else:
            when = "без срока"
        text = " ".join(hw.text.split())
        text = text[:120] + "…" if len(text) > 120 else text
        lines.append(f"• <b>{html.escape(subject_name)}</b> — {when}\n  {html.escape(text)}")
    if len(rows) > 15:
        lines.append(f"\n…и ещё {len(rows) - 15}")
    lines.append("\nОтметить выполненным можно в приложении.")
    await message.answer("\n".join(lines), reply_markup=app_markup("Открыть дедлайны"))


@user_router.message(Command("exams"))
async def cmd_exams(message: Message, session):
    group = await _group_or_hint(message, session)
    if not group:
        return
    events = await stats_service.upcoming_session(session, group.id)
    if not events:
        await message.answer(
            "📚 В расписании пока нет экзаменов и зачётов. Они появятся, когда МАИ опубликует сессию."
        )
        return
    today = date.today()
    lines = [f"🎓 <b>Сессия</b> · {html.escape(group.name)}", ""]
    for e in events:
        d = date.fromisoformat(e.date)
        days = (d - today).days
        left = "сегодня" if days == 0 else "завтра" if days == 1 else f"через {days} дн."
        kind = (e.lesson_type or "").capitalize()
        lines.append(f"• <b>{d.day} {MONTHS[d.month - 1]}</b> ({left}) · {kind}")
        lines.append(f"  <b>{html.escape(e.name)}</b>, {e.time_start}–{e.time_end}")
        details = " · ".join(x for x in (short_teacher(e.teacher_name), e.room) if x)
        if details:
            lines.append(f"  {html.escape(details)}")
    await message.answer("\n".join(lines))


@user_router.message(Command("stats"))
async def cmd_stats(message: Message, session):
    s = await stats_service.compute_stats(session, message.from_user.id)
    lines = ["📊 <b>Моя статистика</b>", ""]
    if s.homework_total:
        prod = f"{s.productivity}%" if s.productivity is not None else "—"
        lines += [
            f"Продуктивность: <b>{prod}</b> заданий сдано в срок",
            f"✅ Выполнено: {s.homework_done} из {s.homework_total} (в срок {s.homework_on_time}, с опозданием {s.homework_late})",
            f"🔴 Просрочено: {s.homework_overdue}",
            f"⏳ В работе: {s.homework_active}",
        ]
    else:
        lines.append("Заданий в группе пока нет.")
    lines += [
        "",
        f"🤝 Помог решить вопросов: {s.helped}",
        f"🙋 Моих вопросов решено: {s.solved_for_me} из {s.asked}",
    ]
    if s.next_exam:
        d = date.fromisoformat(s.next_exam.date)
        lines += ["", f"🎓 Ближайший экзамен: <b>{html.escape(s.next_exam.name)}</b>, {d.day} {MONTHS[d.month - 1]} "
                      f"(через {(d - date.today()).days} дн.). Всего впереди: {s.exams_left}"]
    await message.answer("\n".join(lines), reply_markup=app_markup("Открыть профиль"))
