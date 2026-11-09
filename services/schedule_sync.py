import logging
from dataclasses import dataclass
from sqlalchemy import delete, func, select
from db.engine import session_maker
from db.models import Group, Lesson, Student, Subject
from services.mai_parser import (
    SemesterFetch,
    fetch_all_groups_from_mai,
    fetch_semester_schedule,
)
from services.mai_public import fetch_public_groups, fetch_public_schedule

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncResult:
    """Итог синхронизации расписания группы.

    status:
      "updated"          — расписание полностью загружено и заменено;
      "partial"          — часть недель не скачалась, синхронизация отменена, старое расписание сохранено;
      "no_lessons"       — на сайте занятий нет, старое расписание не тронуто;
      "group_not_found"  — группы нет ни в базе, ни в расписании МАИ;
      "site_unavailable" — сайт МАИ недоступен, старое расписание не тронуто;
      "error"            — непредвиденная ошибка, старое расписание не тронуто.
    lessons_count — число занятий группы в базе после операции.
    failed_weeks  — недели, которые не удалось скачать (для status == "partial").
    """
    status: str
    lessons_count: int = 0
    failed_weeks: tuple[int, ...] = ()

    @property
    def updated(self) -> bool:
        return self.status == "updated"

    @property
    def partial(self) -> bool:
        return self.status == "partial"


async def sync_mai_groups_catalog() -> int:
    """Безопасно сохраняет каталог всех групп МАИ в базу."""
    # Основной источник — groups.json (один запрос), запасной — страницы mai.ru (десятки запросов)
    groups_list = await fetch_public_groups() or await fetch_all_groups_from_mai()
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


async def fetch_group_schedule(group_name: str) -> SemesterFetch:
    """Расписание группы: сначала JSON-выгрузка public.mai.ru (весь семестр и сессия одним
    запросом), при недоступности — разбор страниц mai.ru по неделям (без сессии)."""
    fetched = await fetch_public_schedule(group_name)
    if fetched.status == "ok" and fetched.lessons:
        return fetched
    logger.info("JSON-расписание для %s: %s, пробую страницы mai.ru.", group_name, fetched.status)
    return await fetch_semester_schedule(group_name)


async def _count_lessons(session, group_id: int) -> int:
    return (
        await session.execute(select(func.count(Lesson.id)).where(Lesson.group_id == group_id))
    ).scalar() or 0


async def sync_group_schedule(group_id: int) -> SyncResult:
    """Синхронизирует и сохраняет полное расписание группы на все недели семестра.

    Расписание в базе заменяется только если скачаны все недели. При сбое хотя бы одной недели
    синхронизация отменяется, прежнее расписание остаётся без изменений.
    """
    async with session_maker() as session:
        group = (await session.execute(select(Group).where(Group.id == group_id))).scalar_one_or_none()
        if not group:
            return SyncResult("group_not_found")

        logger.info(f"Запуск синхронизации семестра для группы {group.name}...")

        try:
            fetched = await fetch_group_schedule(group.name)
        except Exception as e:
            logger.error(f"Не удалось получить расписание для {group.name}: {e}")
            return SyncResult("error", await _count_lessons(session, group.id))

        current_count = await _count_lessons(session, group.id)

        if fetched.status != "ok":
            logger.warning(f"Синхронизация {group.name} пропущена: {fetched.status}. В базе занятий: {current_count}.")
            return SyncResult(fetched.status, current_count)

        if fetched.failed_weeks:
            logger.warning(
                f"Синхронизация {group.name} отменена: не скачаны недели {fetched.failed_weeks}. "
                f"Прежнее расписание сохранено ({current_count} занятий)."
            )
            return SyncResult("partial", current_count, tuple(fetched.failed_weeks))

        parsed_lessons = fetched.lessons
        if not parsed_lessons:
            logger.info(f"Для группы {group.name} занятий на сайте МАИ не обнаружено.")
            return SyncResult("no_lessons", current_count)

        # Перезаписываем расписание группы свежими данными (все недели скачаны успешно)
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
        return SyncResult("updated", len(parsed_lessons))


async def ensure_group_schedule_cached(group_id: int):
    """Проверяет наличие расписания в базе, при отсутствии — скачивает."""
    async with session_maker() as session:
        count = await _count_lessons(session, group_id)

    if count == 0:
        await sync_group_schedule(group_id)


async def sync_all_groups_nightly():
    """Ночное обновление расписания групп, которыми пользуются: есть студенты или уже
    загруженное расписание. Весь каталог (~900 групп) не трогаем, чтобы не нагружать mai.ru."""
    async with session_maker() as session:
        with_students = select(Student.group_id).where(Student.group_id.is_not(None))
        with_lessons = select(Lesson.group_id)
        group_ids = (
            await session.execute(select(Group.id).where(Group.id.in_(with_students.union(with_lessons))))
        ).scalars().all()
    logger.info("Ночное обновление расписания: %s групп.", len(group_ids))

    for g_id in group_ids:
        await sync_group_schedule(g_id)