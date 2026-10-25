import asyncio
import html
import logging
import re
from typing import Annotated, List, Optional
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from common.security import verify_telegram_auth


from api.schemas import (
    GroupCreate,
    GroupRead,
    HelpRequestCreate,
    HelpRequestRead,
    HelpTakePayload,
    HomeworkCreate,
    HomeworkRead,
    LessonRead,
    StatusUpdate,
    SubjectRead,
    UserGroupSelect,
)
from db.engine import session_maker
from db.queries import HELP_STATUS_REMOVED
from db.models import Group, HelpRequest, Homework, Lesson, Student, Subject
from services.mai_parser import normalize_group_name
from services.moderation import schedule_owner_notification
from services.schedule_sync import (
    ensure_group_schedule_cached,
    sync_group_schedule,
    sync_mai_groups_catalog,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["API Дневника МАИ"])

# Сколько секунд ждём ответа Telegram при отправке уведомления автору заявки.
HELP_NOTIFY_TIMEOUT = 10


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


@router.post("/homework", response_model=HomeworkRead)
async def create_homework(
    payload: HomeworkCreate,
    session: AsyncSession = Depends(get_db_session),
    tg_data: dict = Depends(verify_telegram_auth),
):
    # 1. Проверяем, существует ли вообще такой предмет (некий edge-case)
    stmt_subj = select(Subject.name).where(Subject.id == payload.subject_id)
    subj_name = (await session.execute(stmt_subj)).scalar_one_or_none()
    if not subj_name:
        raise HTTPException(status_code=404, detail="Предмет не найден")

    # 2. Создаем объект домашнего задания для базы данных
    new_hw = Homework(
        subject_id=payload.subject_id,
        text=payload.text,
        deadline=payload.deadline, # База примет строку или дату
    )
    
    session.add(new_hw)
    await session.commit()      # Сохраняем в файл mai.db
    await session.refresh(new_hw) # Получаем сгенерированный базой id

    # 3. Возвращаем фронтенду красивый ответ в формате HomeworkRead
    return HomeworkRead(
        id=new_hw.id,
        subject_id=new_hw.subject_id,
        subject_name=subj_name,
        text=new_hw.text,
        deadline=str(new_hw.deadline) if new_hw.deadline else None,
    )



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
    

@router.delete("/homework/{hw_id}")
async def delete_homework(hw_id: int, session: AsyncSession = Depends(get_db_session)):
    hw = await session.get(Homework, hw_id)
    if not hw:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Задание не найдено",
        )
    await session.delete(hw)
    await session.commit()
    return {"status": "ok"}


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
    request: Request,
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

    # Новая заявка уходит основателям на модерацию (в фоне, ошибки только логируются)
    schedule_owner_notification(
        getattr(request.app.state, "bot", None),
        request_id=new_req.id,
        author_id=new_req.author_id,
        author_name=new_req.author_name,
        author_username=new_req.author_username,
        course=new_req.course,
        subject_name=subj_name,
        topic=new_req.topic,
        description=new_req.description,
    )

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


async def _notify_author_about_help(
    bot,
    author_id: int,
    topic: str,
    helper_name: str,
    helper_username: Optional[str],
) -> bool:
    """Отправляет автору заявки личное уведомление об отклике.

    Возвращает True, если сообщение отправлено. Любая ошибка (бот не запущен, автор не
    начинал диалог с ботом, Telegram недоступен, таймаут) только логируется и не
    прерывает обработку запроса.
    """
    if bot is None:
        logger.warning("Уведомление об отклике не отправлено: бот не подключён к приложению.")
        return False

    # username попадает в ссылку и в текст, поэтому пропускаем только допустимые символы
    username = (helper_username or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", username):
        username = ""

    helper_line = html.escape(helper_name.strip() or "Студент")
    if username:
        helper_line += f" (@{username})"
        footer = "Напишите помощнику для обсуждения решения."
    else:
        footer = "У помощника нет username в Telegram, он напишет вам сам."

    text = (
        "🔔 <b>На твою заявку о помощи откликнулись!</b>\n\n"
        f"📌 <b>Тема:</b> {html.escape(topic)}\n"
        f"👤 <b>Помощник:</b> {helper_line}\n\n"
        f"{footer}"
    )

    reply_markup = None
    if username:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💬 Написать помощнику", url=f"https://t.me/{username}")]
            ]
        )

    try:
        await asyncio.wait_for(
            bot.send_message(chat_id=author_id, text=text, reply_markup=reply_markup),
            timeout=HELP_NOTIFY_TIMEOUT,
        )
        return True
    except Exception as e:
        logger.warning(f"Не удалось отправить уведомление автору {author_id}: {e!r}")
        return False


@router.post("/help-requests/{request_id}/take")
async def take_help_request(
    request_id: int,
    payload: HelpTakePayload,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    req = (
        await session.execute(select(HelpRequest).where(HelpRequest.id == request_id))
    ).scalar_one_or_none()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    if req.author_id == payload.helper_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нельзя откликнуться на свою заявку",
        )

    # После commit объекты ORM устаревают, поэтому нужные поля сохраняем заранее
    author_id = req.author_id
    author_username = req.author_username
    author_name = req.author_name
    topic = req.topic

    # Атомарный переход open -> in_progress: из двух одновременных откликов успешным будет один
    res = await session.execute(
        update(HelpRequest)
        .where(HelpRequest.id == request_id, HelpRequest.status == "open")
        .values(status="in_progress")
    )
    taken = res.rowcount
    await session.commit()
    if taken == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Заявка уже взята или закрыта",
        )

    notified = await _notify_author_about_help(
        getattr(request.app.state, "bot", None),
        author_id,
        topic,
        payload.helper_name,
        payload.helper_username,
    )

    return {
        "status": "ok",
        "author_id": author_id,
        "author_username": author_username,
        "author_name": author_name,
        "notified": notified,
    }


@router.patch("/help-requests/{request_id}/status")
async def update_request_status(
    request_id: int,
    body: StatusUpdate,
    session: AsyncSession = Depends(get_db_session),
    tg_data: dict = Depends(verify_telegram_auth),
):
    # Правило 1: Пользователь не может вручную выставить статус "removed" (это только для админов)
    if body.status == HELP_STATUS_REMOVED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Недопустимый статус",
        )
        
    # Сначала достаем саму заявку, чтобы проверить её текущее состояние
    stmt = select(HelpRequest).where(HelpRequest.id == request_id)
    req = (await session.execute(stmt)).scalar_one_or_none()
    
    if not req:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
        
    # Правило 2: Если заявка уже скрыта модератором (removed), её состояние заморожено
    if req.status == HELP_STATUS_REMOVED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Заявка скрыта модератором и недоступна для изменения",
        )
        
    # Правило 3: Изменять статус может ТОЛЬКО её автор ( body.user_id )
    if req.author_id != body.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Вы не являетесь автором этой заявки",
        )

    # Смена статусов (валидируем переходы)
    # Допустимые статусы от фронтенда: "open" (вернуть в поиск), "closed" (решено)
    if body.status not in ["open", "closed"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Неизвестный статус: {body.status}",
        )

    # Если проверки прошлись — обновляем статус в базе данных
    req.status = body.status
    await session.commit()
    
    return {"status": "ok", "new_status": body.status}


routes = router
