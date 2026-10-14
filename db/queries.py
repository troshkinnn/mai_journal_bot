import datetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import Group, GroupMember, Homework, StudyEvent, Subject, User

# ============ ПОЛЬЗОВАТЕЛИ И ГРУППЫ ============

async def get_or_create_user(session: AsyncSession, user_id: int, full_name: str, username: str | None = None) -> User:
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id, full_name=full_name, username=username)
        session.add(user)
        await session.commit()
    return user


async def get_user_groups(session: AsyncSession, user_id: int) -> list[GroupMember]:
    result = await session.execute(
        select(GroupMember)
        .options(selectinload(GroupMember.group))
        .where(GroupMember.user_id == user_id)
    )
    return list(result.scalars().all())


async def get_membership(session: AsyncSession, user_id: int, group_id: int) -> GroupMember | None:
    result = await session.execute(
        select(GroupMember).where(GroupMember.user_id == user_id, GroupMember.group_id == group_id)
    )
    return result.scalar_one_or_none()


async def create_group(session: AsyncSession, name: str, faculty: str | None = None, course: int | None = None) -> Group:
    group = Group(name=name, faculty=faculty, course=course)
    session.add(group)
    await session.commit()
    return group


async def get_group_by_name(session: AsyncSession, name: str) -> Group | None:
    result = await session.execute(select(Group).where(Group.name == name))
    return result.scalar_one_or_none()


async def set_member_role(session: AsyncSession, user_id: int, group_id: int, role: str) -> GroupMember:
    member = await get_membership(session, user_id, group_id)
    if member:
        member.role = role
    else:
        member = GroupMember(user_id=user_id, group_id=group_id, role=role)
        session.add(member)
    await session.commit()
    return member


# ============ ПРЕДМЕТЫ ============

async def get_subjects(session: AsyncSession, group_id: int) -> list[Subject]:
    result = await session.execute(
        select(Subject).where(Subject.group_id == group_id).order_by(Subject.name)
    )
    return list(result.scalars().all())


async def create_subject(session: AsyncSession, group_id: int, name: str, teacher_name: str | None = None, room: str | None = None) -> Subject:
    subject = Subject(group_id=group_id, name=name, teacher_name=teacher_name, room=room)
    session.add(subject)
    await session.commit()
    return subject


# ============ ДОМАШНИЕ ЗАДАНИЯ ============

async def get_active_homeworks(session: AsyncSession, group_id: int) -> list[Homework]:
    result = await session.execute(
        select(Homework)
        .options(selectinload(Homework.subject))
        .where(Homework.group_id == group_id, Homework.is_active == True)
        .order_by(Homework.deadline.is_(None), Homework.deadline)
    )
    return list(result.scalars().all())


async def add_homework(session: AsyncSession, group_id: int, subject_id: int, text: str, created_by: int, deadline: datetime.date | None = None) -> Homework:
    hw = Homework(group_id=group_id, subject_id=subject_id, text=text, created_by=created_by, deadline=deadline)
    session.add(hw)
    await session.commit()
    return hw


# ============ КОНТРОЛЬНЫЕ ТОЧКИ ============

async def get_upcoming_events(session: AsyncSession, group_id: int) -> list[StudyEvent]:
    today = datetime.date.today()
    result = await session.execute(
        select(StudyEvent)
        .options(selectinload(StudyEvent.subject))
        .where(StudyEvent.group_id == group_id, StudyEvent.date >= today)
        .order_by(StudyEvent.date)
    )
    return list(result.scalars().all())