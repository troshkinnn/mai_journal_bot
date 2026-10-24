import asyncio
from typing import Annotated, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas import (
    GroupCreate,
    GroupRead,
    HelpRequestCreate,
    HelpRequestRead,
    HomeworkRead,
    LessonRead,
    StatusUpdate,
    SubjectRead,
    UserGroupSelect,
)
from db.engine import session_maker
from db.models import Group, HelpRequest, Homework, Lesson, Student, Subject
from services.mai_parser import normalize_group_name
from services.schedule_sync import (
    ensure_group_schedule_cached,
    sync_group_schedule,
    sync_mai_groups_catalog,
)

router = APIRouter(prefix="/api", tags=["API Дневника МАИ"])


async def get_db_session():
    async with session_maker() as session:
        yield session


# ================= ГРУППЫ И ВЫБОР СТУДЕНТА =================

@router.get("/groups", response_model=List[GroupRead])
async def get_groups(
    query: Optional[str] = None,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = select(Group)
    if query:
        stmt = stmt.where(Group.name.ilike(f"%{query.strip()}%"))
    stmt = stmt.order_by(Group.name.asc())
    result = await session.execute(stmt)
    return result.scalars().all()


@router.post("/groups/sync-catalog")
async def trigger_sync_catalog():
    count = await sync_mai_groups_catalog()
    return {
        "status": "ok",
        "message": f"Каталог синхронизирован с сайта МАИ. Найдено групп: {count}",
        "total_found": count,
    }


@router.post("/groups/find-or-create", response_model=GroupRead)
async def find_or_create_group(
    group_in: GroupCreate,
    session: AsyncSession = Depends(get_db_session),
):
    clean_name = normalize_group_name(group_in.name)
    stmt = select(Group).where(Group.name.ilike(clean_name))
    group = (await session.execute(stmt)).scalar_one_or_none()

    if not group:
        group = Group(name=clean_name)
        session.add(group)
        await session.commit()
        await session.refresh(group)
        await sync_group_schedule(group.id)

    return group


@router.post("/user/select-group")
async def select_user_group(
    payload: UserGroupSelect,
    session: AsyncSession = Depends(get_db_session),
):
    group = (
        await session.execute(select(Group).where(Group.id == payload.group_id))
    ).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Группа не найдена")

    stmt = select(Student).where(Student.telegram_id == payload.telegram_id)
    student = (await session.execute(stmt)).scalar_one_or_none()

    if student:
        student.group_id = payload.group_id
        if payload.username:
            student.username = payload.username
        if payload.full_name:
            student.full_name = payload.full_name
    else:
        student = Student(
            telegram_id=payload.telegram_id,
            group_id=payload.group_id,
            username=payload.username,
            full_name=payload.full_name or "Студент МАИ",
            role="student",
        )
        session.add(student)

    await session.commit()
    await ensure_group_schedule_cached(payload.group_id)

    return {
        "status": "ok",
        "group_id": group.id,
        "group_name": group.name,
    }


@router.get("/user/{telegram_id}/group")
async def get_user_group(
    telegram_id: int,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        select(Group.id, Group.name)
        .join(Student, Student.group_id == Group.id)
        .where(Student.telegram_id == telegram_id)
    )
    row = (await session.execute(stmt)).first()
    if not row:
        return {"has_group": False, "group_id": None, "group_name": None}

    return {"has_group": True, "group_id": row[0], "group_name": row[1]}


# ================= РАСПИСАНИЕ =================

@router.post("/schedule/sync/{group_id}")
async def force_sync_schedule(group_id: int):
    await sync_group_schedule(group_id)
    return {"status": "ok", "detail": f"Синхронизация для группы {group_id} завершена"}


@router.get("/schedule/{group_id}", response_model=List[LessonRead])
async def get_cached_schedule(
    group_id: int,
    date_from: Annotated[str, Query(description="Начало недели: YYYY-MM-DD")],
    date_to: Annotated[str, Query(description="Конец недели: YYYY-MM-DD")],
    session: AsyncSession = Depends(get_db_session),
):
    count = (
        await session.execute(
            select(func.count(Lesson.id)).where(Lesson.group_id == group_id)
        )
    ).scalar() or 0

    if count == 0:
        await sync_group_schedule(group_id)
        session.expire_all()

    stmt = (
        select(Lesson)
        .where(
            Lesson.group_id == group_id,
            Lesson.date >= date_from,
            Lesson.date <= date_to,
        )
        .order_by(Lesson.date.asc(), Lesson.time_start.asc())
    )
    result = await session.execute(stmt)
    return result.scalars().all()


# ================= ПРЕДМЕТЫ И ДЕДЛАЙНЫ =================

@router.get("/subjects/{group_id}", response_model=List[SubjectRead])
async def get_subjects(group_id: int, session: AsyncSession = Depends(get_db_session)):
    stmt = select(Subject).where(Subject.group_id == group_id).order_by(Subject.name.asc())
    result = await session.execute(stmt)
    return result.scalars().all()


@router.get("/homework/{group_id}", response_model=List[HomeworkRead])
async def get_homeworks(group_id: int, session: AsyncSession = Depends(get_db_session)):
    stmt = (
        select(Homework, Subject.name.label("subject_name"))
        .join(Subject, Homework.subject_id == Subject.id)
        .where(Subject.group_id == group_id)
    )
    rows = (await session.execute(stmt)).all()

    homework_list = []
    for hw, subj_name in rows:
        homework_list.append(
            HomeworkRead(
                id=hw.id,
                subject_id=hw.subject_id,
                subject_name=subj_name,
                text=hw.text,
                deadline=str(hw.deadline) if hw.deadline else None,
            )
        )
    return homework_list


# ================= ВЗАИМОПОМОЩЬ (P2P HELP) =================

@router.get("/help-requests", response_model=List[HelpRequestRead])
async def get_help_feed(
    course: Optional[int] = None,
    subject_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        select(HelpRequest, Subject.name.label("subject_name"))
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .where(HelpRequest.status == "open")
    )
    if course:
        stmt = stmt.where(HelpRequest.course == course)
    if subject_id:
        stmt = stmt.where(HelpRequest.subject_id == subject_id)

    stmt = stmt.order_by(HelpRequest.created_at.desc())
    rows = (await session.execute(stmt)).all()

    feed = []
    for req, subj_name in rows:
        feed.append(
            HelpRequestRead(
                id=req.id,
                author_id=req.author_id,
                author_username=req.author_username,
                author_name=req.author_name,
                course=req.course,
                subject_id=req.subject_id,
                subject_name=subj_name or "Дисциплина",
                topic=req.topic,
                description=req.description,
                status=req.status,
                created_at=req.created_at.strftime("%Y-%m-%d %H:%M") if req.created_at else None,
            )
        )
    return feed


@router.post("/help-requests", response_model=HelpRequestRead)
async def create_help_request(
    data: HelpRequestCreate,
    session: AsyncSession = Depends(get_db_session),
):
    new_req = HelpRequest(
        author_id=data.author_id,
        author_username=data.author_username,
        author_name=data.author_name,
        course=data.course,
        subject_id=data.subject_id,
        topic=data.topic,
        description=data.description,
        status="open",
    )
    session.add(new_req)
    await session.commit()
    await session.refresh(new_req)

    stmt = select(Subject.name).where(Subject.id == new_req.subject_id)
    subj_name = (await session.execute(stmt)).scalar_one_or_none()

    return HelpRequestRead(
        id=new_req.id,
        author_id=new_req.author_id,
        author_username=new_req.author_username,
        author_name=new_req.author_name,
        course=new_req.course,
        subject_id=new_req.subject_id,
        subject_name=subj_name or "Дисциплина",
        topic=new_req.topic,
        description=new_req.description,
        status=new_req.status,
        created_at=new_req.created_at.strftime("%Y-%m-%d %H:%M") if new_req.created_at else None,
    )


@router.get("/help-requests/my", response_model=List[HelpRequestRead])
async def get_my_help_requests(
    user_id: int = Query(...),
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        select(HelpRequest, Subject.name.label("subject_name"))
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .where(HelpRequest.author_id == user_id)
        .order_by(HelpRequest.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()

    my_list = []
    for req, subj_name in rows:
        my_list.append(
            HelpRequestRead(
                id=req.id,
                author_id=req.author_id,
                author_username=req.author_username,
                author_name=req.author_name,
                course=req.course,
                subject_id=req.subject_id,
                subject_name=subj_name or "Дисциплина",
                topic=req.topic,
                description=req.description,
                status=req.status,
                created_at=req.created_at.strftime("%Y-%m-%d %H:%M") if req.created_at else None,
            )
        )
    return my_list


@router.post("/help-requests/{request_id}/take")
async def take_help_request(
    request_id: int,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.status == "open")
        .values(status="in_progress")
    )
    await session.execute(stmt)
    await session.commit()
    return {"status": "ok"}


@router.patch("/help-requests/{request_id}/status")
async def update_request_status(
    request_id: int,
    body: StatusUpdate,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.author_id == body.user_id)
        .values(status=body.status)
    )
    res = await session.execute(stmt)
    await session.commit()
    if res.rowcount == 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Заявка не найдена или принадлежит другому пользователю",
        )
    return {"status": "ok", "new_status": body.status}


routes = router