import datetime
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import Group, GroupMember, HelpRequest, Homework, Lesson, Student, Subject, User

# Статус заявки, скрытой модератором (колонка status — обычная строка, миграция не нужна)
HELP_STATUS_REMOVED = "removed"

# ============ ПОЛЬЗОВАТЕЛИ И ГРУППЫ ============
# Модель: один Student = один Telegram-пользователь с одной группой и одной ролью.

async def get_or_create_user(session: AsyncSession, user_id: int, full_name: str, username: str | None = None) -> User:
    """user_id — это Telegram ID (поле telegram_id), а не внутренний id строки."""
    result = await session.execute(select(User).where(User.telegram_id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(telegram_id=user_id, full_name=full_name, username=username)
        session.add(user)
        await session.commit()
        return user

    changed = False
    if username and user.username != username:
        user.username = username
        changed = True
    # "—" — заглушка из /set_role, настоящее имя ею не затираем
    if full_name and full_name != "—" and user.full_name != full_name:
        user.full_name = full_name
        changed = True
    if changed:
        await session.commit()
    return user


async def get_user_groups(session: AsyncSession, user_id: int) -> list[GroupMember]:
    """Пустой список, если пользователь ещё не выбрал группу."""
    result = await session.execute(
        select(GroupMember)
        .options(selectinload(GroupMember.group))
        .where(GroupMember.telegram_id == user_id, GroupMember.group_id.is_not(None))
    )
    return list(result.scalars().all())


async def get_membership(session: AsyncSession, user_id: int, group_id: int) -> GroupMember | None:
    result = await session.execute(
        select(GroupMember).where(GroupMember.telegram_id == user_id, GroupMember.group_id == group_id)
    )
    return result.scalar_one_or_none()


async def create_group(session: AsyncSession, name: str) -> Group:
    group = Group(name=name)
    session.add(group)
    await session.commit()
    return group


async def get_group(session: AsyncSession, group_id: int) -> Group | None:
    result = await session.execute(select(Group).where(Group.id == group_id))
    return result.scalar_one_or_none()


async def get_group_by_name(session: AsyncSession, name: str) -> Group | None:
    result = await session.execute(select(Group).where(Group.name == name))
    return result.scalar_one_or_none()


async def set_member_role(session: AsyncSession, user_id: int, group_id: int, role: str) -> GroupMember:
    """Назначает роль и привязывает пользователя к группе (у студента одна группа)."""
    result = await session.execute(select(Student).where(Student.telegram_id == user_id))
    member = result.scalar_one_or_none()
    if not member:
        member = Student(telegram_id=user_id, group_id=group_id, role=role)
        session.add(member)
    else:
        member.group_id = group_id
        member.role = role
    await session.commit()
    return member


# ============ ПРЕДМЕТЫ ============

async def get_subjects(session: AsyncSession, group_id: int) -> list[Subject]:
    result = await session.execute(
        select(Subject).where(Subject.group_id == group_id).order_by(Subject.name)
    )
    return list(result.scalars().all())


async def create_subject(session: AsyncSession, group_id: int, name: str, teacher_name: str | None = None) -> Subject:
    subject = Subject(group_id=group_id, name=name, teacher=teacher_name)
    session.add(subject)
    await session.commit()
    return subject


# ============ ДОМАШНИЕ ЗАДАНИЯ ============

async def get_active_homeworks(session: AsyncSession, group_id: int) -> list[Homework]:
    result = await session.execute(
        select(Homework)
        .join(Subject, Homework.subject_id == Subject.id)
        .options(selectinload(Homework.subject))
        .where(Subject.group_id == group_id)
        .order_by(Homework.deadline.is_(None), Homework.deadline)
    )
    return list(result.scalars().all())


async def add_homework(session: AsyncSession, subject_id: int, text: str, deadline: str | None = None) -> Homework:
    """deadline — строка YYYY-MM-DD."""
    hw = Homework(subject_id=subject_id, text=text, deadline=deadline)
    session.add(hw)
    await session.commit()
    return hw


# ============ ЗАНЯТИЯ ============

async def get_upcoming_events(session: AsyncSession, group_id: int) -> list[Lesson]:
    today = datetime.date.today().isoformat()
    result = await session.execute(
        select(Lesson)
        .where(Lesson.group_id == group_id, Lesson.date >= today)
        .order_by(Lesson.date, Lesson.time_start)
    )
    return list(result.scalars().all())


# ============ ЗАЯВКИ ВЗАИМОПОМОЩИ (МОДЕРАЦИЯ) ============

async def get_help_request(session: AsyncSession, request_id: int) -> HelpRequest | None:
    result = await session.execute(select(HelpRequest).where(HelpRequest.id == request_id))
    return result.scalar_one_or_none()


async def list_active_help_requests(session: AsyncSession, limit: int = 10) -> list[tuple[HelpRequest, str | None]]:
    """Открытые и взятые в работу заявки (новые сверху) вместе с названием дисциплины."""
    result = await session.execute(
        select(HelpRequest, Subject.name)
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .where(HelpRequest.status.in_(("open", "in_progress")))
        .order_by(HelpRequest.created_at.desc())
        .limit(limit)
    )
    return [(req, name) for req, name in result.all()]


async def remove_help_request(session: AsyncSession, request_id: int) -> bool:
    """Скрывает заявку. False, если её нет или она уже скрыта."""
    result = await session.execute(
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.status != HELP_STATUS_REMOVED)
        .values(status=HELP_STATUS_REMOVED)
    )
    await session.commit()
    return result.rowcount > 0
