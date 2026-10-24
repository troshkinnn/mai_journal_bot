import logging
from sqlalchemy import delete, func, select
from db.engine import session_maker
from db.models import Group, Lesson, Subject
from services.mai_parser import (
    fetch_all_groups_from_mai,
    fetch_full_semester_schedule,
)

logger = logging.getLogger(__name__)


async def sync_mai_groups_catalog() -> int:
    """Безопасно сохраняет каталог всех групп МАИ в базу."""
    groups_list = await fetch_all_groups_from_mai()
    if not groups_list:
        return 0

    async with session_maker() as session:
        existing_names = (await session.execute(select(Group.name))).scalars().all()
        existing_set = set(existing_names)

        new_groups = [Group(name=name) for name in groups_list if name not in existing_set]
        if new_groups:
            session.add_all(new_groups)
            await session.commit()
            total = len(existing_set) + len(new_groups)
            logger.info(f"✅ В базу добавлено {len(new_groups)} новых групп МАИ. Всего в базе: {total}.")
        else:
            logger.info(f"Каталог групп актуален (всего: {len(existing_set)}).")

    return len(groups_list)


async def sync_group_schedule(group_id: int):
    """Синхронизирует и сохраняет полное расписание группы на все недели семестра."""
    async with session_maker() as session:
        group = (await session.execute(select(Group).where(Group.id == group_id))).scalar_one_or_none()
        if not group:
            return

        logger.info(f"Запуск синхронизации семестра для группы {group.name}...")

        try:
            parsed_lessons = await fetch_full_semester_schedule(group.name)
        except Exception as e:
            logger.error(f"Не удалось получить расписание для {group.name}: {e}")
            return

        if not parsed_lessons:
            logger.info(f"Для группы {group.name} занятий на сайте МАИ не обнаружено.")
            return

        # Перезаписываем расписание группы свежими данными
        await session.execute(delete(Lesson).where(Lesson.group_id == group.id))

        for item in parsed_lessons:
            lesson = Lesson(
                group_id=group.id,
                date=item["date"],
                day_of_week=item["day_of_week"],
                time_start=item["time_start"],
                time_end=item["time_end"],
                name=item["name"],
                lesson_type=item["lesson_type"],
                room=item["room"],
                teacher_name=item["teacher_name"],
            )
            session.add(lesson)

            subj_check = (
                await session.execute(
                    select(Subject).where(Subject.group_id == group.id, Subject.name == item["name"])
                )
            ).scalar_one_or_none()

            if not subj_check:
                new_subj = Subject(
                    group_id=group.id,
                    name=item["name"],
                    teacher=item["teacher_name"]
                )
                session.add(new_subj)

        await session.commit()
        logger.info(f"✅ Расписание для {group.name} сохранено в базу ({len(parsed_lessons)} занятий).")


async def ensure_group_schedule_cached(group_id: int):
    """Проверяет наличие расписания в базе, при отсутствии — скачивает."""
    async with session_maker() as session:
        count = (
            await session.execute(
                select(func.count(Lesson.id)).where(Lesson.group_id == group_id)
            )
        ).scalar() or 0

    if count == 0:
        await sync_group_schedule(group_id)


async def sync_all_groups_nightly():
    """Ночное фоновое обновление."""
    async with session_maker() as session:
        group_ids = (await session.execute(select(Group.id))).scalars().all()

    for g_id in group_ids:
        await sync_group_schedule(g_id)