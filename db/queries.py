import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Group, GroupMember, Homework, Material, StudyEvent, Subject, User

# ============ ПОЛЬЗОВАТЕЛИ ============

async def get_user(session: AsyncSession, user_id: int) -> User | None:
    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def get_or_create_user(session: AsyncSession, user_id: int, full_name: str,
                              username: str | None = None) -> User:
    user = await get_user(session, user_id)
    if user:
        return user
    user = User(id=user_id, full_name=full_name, username=username)
    session.add(user)
    await session.commit()
    return user


# ============ ГРУППЫ И РОЛИ ============

async def get_group_by_name(session: AsyncSession, name: str) -> Group | None:
    result = await session.execute(select(Group).where(Group.name == name))
    return result.scalar_one_or_none()


async def create_group(session: AsyncSession, name: str, faculty: str | None = None,
                        course: int | None = None) -> Group:
    group = Group(name=name, faculty=faculty, course=course)
    session.add(group)
    await session.commit()
    return group


async def get_membership(session: AsyncSession, user_id: int, group_id: int) -> GroupMember | None:
    result = await session.execute(
        select(GroupMember).where(GroupMember.user_id == user_id, GroupMember.group_id == group_id)
    )
    return result.scalar_one_or_none()


async def set_member_role(session: AsyncSession, user_id: int, group_id: int, role: str) -> GroupMember:
    """Назначить/обновить роль участника (starosta / curator / zam_starosty / student)."""
    member = await get_membership(session, user_id, group_id)
    if member:
        member.role = role
    else:
        member = GroupMember(user_id=user_id, group_id=group_id, role=role)
        session.add(member)
    await session.commit()
    return member


async def get_user_groups(session: AsyncSession, user_id: int) -> list[GroupMember]:
    result = await session.execute(select(GroupMember).where(GroupMember.user_id == user_id))
    return result.scalars().all()


# ============ ПРЕДМЕТЫ ============

async def get_subjects(session: AsyncSession, group_id: int) -> list[Subject]:
    result = await session.execute(select(Subject).where(Subject.group_id == group_id).order_by(Subject.name))
    return result.scalars().all()


async def get_subject(session: AsyncSession, subject_id: int) -> Subject | None:
    result = await session.execute(select(Subject).where(Subject.id == subject_id))
    return result.scalar_one_or_none()


async def create_subject(session: AsyncSession, group_id: int, name: str, teacher_name: str | None = None,
                          room: str | None = None, teacher_contact: str | None = None) -> Subject:
    subject = Subject(group_id=group_id, name=name, teacher_name=teacher_name,
                       room=room, teacher_contact=teacher_contact)
    session.add(subject)
    await session.commit()
    return subject


async def update_subject_info(session: AsyncSession, subject_id: int, **kwargs) -> None:
    subject = await get_subject(session, subject_id)
    if subject:
        for key, value in kwargs.items():
            setattr(subject, key, value)
        subject.updated_at = datetime.datetime.utcnow()
        await session.commit()


# ============ ДОМАШНИЕ ЗАДАНИЯ ============

async def get_active_homeworks(session: AsyncSession, group_id: int) -> list[Homework]:
    result = await session.execute(
        select(Homework)
        .where(Homework.group_id == group_id, Homework.is_active == True)
        .order_by(Homework.deadline.is_(None), Homework.deadline)
    )
    return result.scalars().all()


async def add_homework(session: AsyncSession, group_id: int, subject_id: int, text: str,
                        created_by: int, deadline: datetime.date | None = None) -> Homework:
    hw = Homework(group_id=group_id, subject_id=subject_id, text=text,
                   created_by=created_by, deadline=deadline)
    session.add(hw)
    await session.commit()
    return hw


async def close_homework(session: AsyncSession, homework_id: int) -> None:
    result = await session.execute(select(Homework).where(Homework.id == homework_id))
    hw = result.scalar_one_or_none()
    if hw:
        hw.is_active = False
        await session.commit()


# ============ МЕТОДИЧЕСКИЕ МАТЕРИАЛЫ ============

async def get_materials(session: AsyncSession, subject_id: int) -> list[Material]:
    result = await session.execute(
        select(Material).where(Material.subject_id == subject_id).order_by(Material.created_at.desc())
    )
    return result.scalars().all()


async def add_material(session: AsyncSession, group_id: int, subject_id: int, title: str, created_by: int,
                        material_type: str = "other", description: str | None = None,
                        file_id: str | None = None, url: str | None = None) -> Material:
    material = Material(group_id=group_id, subject_id=subject_id, title=title, created_by=created_by,
                         material_type=material_type, description=description, file_id=file_id, url=url)
    session.add(material)
    await session.commit()
    return material


# ============ КОНТРОЛЬНЫЕ ТОЧКИ (ЭКЗАМЕНЫ/КР) ============

async def get_upcoming_events(session: AsyncSession, group_id: int) -> list[StudyEvent]:
    today = datetime.date.today()
    result = await session.execute(
        select(StudyEvent)
        .where(StudyEvent.group_id == group_id, StudyEvent.date >= today)
        .order_by(StudyEvent.date)
    )
    return result.scalars().all()


async def add_study_event(session: AsyncSession, group_id: int, subject_id: int, title: str,
                           date: datetime.date, created_by: int, event_type: str = "other",
                           description: str | None = None) -> StudyEvent:
    event = StudyEvent(group_id=group_id, subject_id=subject_id, title=title, date=date,
                        created_by=created_by, event_type=event_type, description=description)
    session.add(event)
    await session.commit()
    return event
