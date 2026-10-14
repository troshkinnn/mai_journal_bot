from typing import List
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from db.engine import session_maker
from db.queries import get_active_homeworks, add_homework, get_subjects, get_upcoming_events
from api.schemas import HomeworkRead, HomeworkCreate, SubjectRead, StudyEventRead

router = APIRouter(prefix="/api", tags=["Mini App"])


async def get_db_session():
    async with session_maker() as session:
        yield session


@router.get("/homework/{group_id}", response_model=List[HomeworkRead])
async def get_homework(group_id: int, session: AsyncSession = Depends(get_db_session)):
    homeworks = await get_active_homeworks(session, group_id)
    return [
        HomeworkRead(
            id=hw.id,
            subject_name=hw.subject.name if hw.subject else "Общее",
            teacher_name=hw.subject.teacher_name if hw.subject else None,
            text=hw.text,
            deadline=hw.deadline.strftime("%d.%m") if hw.deadline else None,
            is_active=hw.is_active
        )
        for hw in homeworks
    ]


@router.post("/homework", status_code=status.HTTP_201_CREATED)
async def create_homework(data: HomeworkCreate, session: AsyncSession = Depends(get_db_session)):
    hw = await add_homework(
        session,
        group_id=data.group_id,
        subject_id=data.subject_id,
        text=data.text,
        created_by=data.created_by,
        deadline=data.deadline
    )
    return {"status": "success", "homework_id": hw.id}


@router.get("/subjects/{group_id}", response_model=List[SubjectRead])
async def get_group_subjects(group_id: int, session: AsyncSession = Depends(get_db_session)):
    return await get_subjects(session, group_id)


@router.get("/events/{group_id}", response_model=List[StudyEventRead])
async def get_events(group_id: int, session: AsyncSession = Depends(get_db_session)):
    events = await get_upcoming_events(session, group_id)
    return [
        StudyEventRead(
            id=e.id,
            subject_name=e.subject.name if e.subject else "Общее",
            title=e.title,
            event_type=e.event_type,
            date=e.date.strftime("%d.%m")
        )
        for e in events
    ]