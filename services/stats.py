"""Личная статистика студента: задания, продуктивность, помощь, сессия.
Общая для профиля мини-приложения (GET /api/me/stats) и команды бота /stats.
"""

from dataclasses import asdict, dataclass
from datetime import date
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import HelpRequest, Homework, HomeworkDone, Lesson, Student, Subject

EXAM_TYPES = ("ЭКЗАМЕН", "ЗАЧЕТ", "ДИФ. ЗАЧЕТ")
SESSION_TYPES = EXAM_TYPES + ("КОНСУЛЬТАЦИЯ",)


@dataclass
class Stats:
    homework_total: int = 0
    homework_done: int = 0
    homework_on_time: int = 0
    homework_late: int = 0
    homework_overdue: int = 0
    homework_active: int = 0
    productivity: Optional[int] = None  # % сданных в срок от тех, что уже нужно было сдать
    helped: int = 0
    asked: int = 0
    solved_for_me: int = 0
    exams_left: int = 0
    next_exam: Optional[Lesson] = None

    def as_dict(self) -> dict:
        data = asdict(self)
        data["next_exam"] = self.next_exam
        return data


async def user_group_id(session: AsyncSession, telegram_id: int) -> Optional[int]:
    return (
        await session.execute(select(Student.group_id).where(Student.telegram_id == telegram_id))
    ).scalar_one_or_none()


async def upcoming_session(session: AsyncSession, group_id: int, types=SESSION_TYPES) -> list[Lesson]:
    today = date.today().isoformat()
    return list(
        (
            await session.execute(
                select(Lesson)
                .where(Lesson.group_id == group_id, Lesson.date >= today, Lesson.lesson_type.in_(types))
                .order_by(Lesson.date, Lesson.time_start)
            )
        ).scalars().all()
    )


async def compute_stats(session: AsyncSession, telegram_id: int) -> Stats:
    stats = Stats()
    group_id = await user_group_id(session, telegram_id)
    today = date.today().isoformat()

    if group_id:
        rows = (
            await session.execute(
                select(Homework.deadline, HomeworkDone.created_at)
                .join(Subject, Homework.subject_id == Subject.id)
                .outerjoin(
                    HomeworkDone,
                    (HomeworkDone.homework_id == Homework.id) & (HomeworkDone.telegram_id == telegram_id),
                )
                .where(Subject.group_id == group_id)
            )
        ).all()
        stats.homework_total = len(rows)
        for deadline, done_at in rows:
            if done_at is not None:
                stats.homework_done += 1
                if deadline and done_at.date().isoformat() > deadline:
                    stats.homework_late += 1
                else:
                    stats.homework_on_time += 1
            elif deadline and deadline < today:
                stats.homework_overdue += 1
            else:
                stats.homework_active += 1
        due = stats.homework_done + stats.homework_overdue
        stats.productivity = round(100 * stats.homework_on_time / due) if due else None

        exams = await upcoming_session(session, group_id, EXAM_TYPES)
        stats.exams_left = len(exams)
        stats.next_exam = exams[0] if exams else None

    async def count(*conditions) -> int:
        return (await session.execute(select(func.count(HelpRequest.id)).where(*conditions))).scalar() or 0

    stats.helped = await count(HelpRequest.helper_id == telegram_id, HelpRequest.status == "closed")
    stats.asked = await count(HelpRequest.author_id == telegram_id)
    stats.solved_for_me = await count(HelpRequest.author_id == telegram_id, HelpRequest.status == "closed")
    return stats
