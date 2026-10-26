import asyncio
import html
import logging
import re
import time
from datetime import datetime
from typing import Annotated, List, Optional
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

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
from common.access import is_bot_owner, is_group_representative
from common.security import TelegramUser, verify_telegram_auth
from db.engine import session_maker
from db.queries import HELP_STATUS_REMOVED
from db.models import Group, HelpRequest, Homework, Lesson, Student, Subject
from services.mai_parser import normalize_group_name
from services.help_notifications import schedule_status_notification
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

# Проверенный пользователь Telegram из заголовка Authorization: tma <initData>
CurrentUser = Annotated[TelegramUser, Depends(verify_telegram_auth)]

MAX_HOMEWORK_TEXT = 2000

# Пауза между принудительными синхронизациями расписания одной группы (защита mai.ru от лишних запросов)
SYNC_COOLDOWN = 60
_last_sync: dict[int, float] = {}

# Статусы заявки: open -> in_progress (отклик), дальше автор может перевести заявку
# в open (вернуть в поиск), closed (решён) или cancelled (отменена). removed ставит только модератор.
HELP_STATUS_OPEN = "open"
HELP_STATUS_IN_PROGRESS = "in_progress"
ALLOWED_TRANSITIONS = {
    "open": {"closed", "cancelled"},
    "in_progress": {"open", "closed", "cancelled"},
}
AUTHOR_TARGET_STATUSES = {"open", "closed", "cancelled"}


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
async def trigger_sync_catalog(user: CurrentUser):
    # Каталог тянется десятками запросов к mai.ru, поэтому запуск только для основателей
    if not is_bot_owner(user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только для создателей бота")
    count = await sync_mai_groups_catalog()
    return {
        "status": "ok",
        "message": f"Каталог синхронизирован с сайта МАИ. Найдено групп: {count}",
        "total_found": count,
    }


@router.post("/groups/find-or-create", response_model=GroupRead)
async def find_or_create_group(
    group_in: GroupCreate,
    user: CurrentUser,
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
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    # Группу можно менять только себе, telegram_id берём из подписанных данных
    if payload.telegram_id is not None and payload.telegram_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя менять группу другого пользователя")
    telegram_id = user.id

    group = (
        await session.execute(select(Group).where(Group.id == payload.group_id))
    ).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Группа не найдена")

    username = payload.username or user.username
    full_name = payload.full_name or user.full_name

    stmt = select(Student).where(Student.telegram_id == telegram_id)
    student = (await session.execute(stmt)).scalar_one_or_none()

    if student:
        student.group_id = payload.group_id
        if username:
            student.username = username
        if full_name:
            student.full_name = full_name
    else:
        student = Student(
            telegram_id=telegram_id,
            group_id=payload.group_id,
            username=username,
            full_name=full_name or "Студент МАИ",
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
        select(Group.id, Group.name, Student.role)
        .join(Student, Student.group_id == Group.id)
        .where(Student.telegram_id == telegram_id)
    )
    row = (await session.execute(stmt)).first()
    if not row:
        return {"has_group": False, "group_id": None, "group_name": None, "role": None, "can_manage_homework": False}

    can_manage = await is_group_representative(session, telegram_id, row[0])
    return {
        "has_group": True,
        "group_id": row[0],
        "group_name": row[1],
        "role": row[2],
        # Фронт показывает кнопки «Добавить задание» и «Выполнено» только если true
        "can_manage_homework": can_manage,
    }


# ================= РАСПИСАНИЕ =================

@router.post("/schedule/sync/{group_id}")
async def force_sync_schedule(group_id: int, user: CurrentUser):
    now = time.monotonic()
    last = _last_sync.get(group_id)
    if last is not None and now - last < SYNC_COOLDOWN:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Расписание только что обновлялось, повторите через {int(SYNC_COOLDOWN - (now - last)) + 1} с",
        )
    _last_sync[group_id] = now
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


def _parse_deadline(value: Optional[str]) -> Optional[str]:
    """Пустое значение -> None, иначе строка строго формата YYYY-MM-DD."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Дедлайн должен быть в формате YYYY-MM-DD",
        )
    return value


@router.post("/homework", response_model=HomeworkRead)
async def create_homework(
    data: HomeworkCreate,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Создать задание. Доступно старосте, заместителю, куратору группы и основателям."""
    text = data.text.strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Текст задания не может быть пустым")
    if len(text) > MAX_HOMEWORK_TEXT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Текст задания длиннее {MAX_HOMEWORK_TEXT} символов",
        )
    deadline = _parse_deadline(data.deadline)

    subject = await session.get(Subject, data.subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дисциплина не найдена")
    if subject.group_id != data.group_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Дисциплина не относится к этой группе",
        )
    if not await is_group_representative(session, user.id, data.group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Добавлять задания могут только староста, заместитель и куратор группы",
        )

    subject_name = subject.name
    hw = Homework(subject_id=subject.id, text=text, deadline=deadline)
    session.add(hw)
    await session.commit()
    await session.refresh(hw)

    return HomeworkRead(
        id=hw.id,
        subject_id=hw.subject_id,
        subject_name=subject_name,
        text=hw.text,
        deadline=str(hw.deadline) if hw.deadline else None,
    )


@router.delete("/homework/{hw_id}")
async def delete_homework(
    hw_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    row = (
        await session.execute(
            select(Homework, Subject.group_id)
            .join(Subject, Homework.subject_id == Subject.id)
            .where(Homework.id == hw_id)
        )
    ).first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Задание не найдено",
        )
    hw, group_id = row
    if not await is_group_representative(session, user.id, group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Удалять задания могут только староста, заместитель и куратор группы",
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
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    if data.author_id is not None and data.author_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя создавать заявки от имени другого пользователя")
    if not await session.get(Subject, data.subject_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дисциплина не найдена")

    new_req = HelpRequest(
        author_id=user.id,
        author_username=data.author_username or user.username,
        author_name=data.author_name or user.full_name,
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
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    if payload.helper_id is not None and payload.helper_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя откликаться от имени другого пользователя")
    helper_name = payload.helper_name or user.full_name
    helper_username = payload.helper_username or user.username

    req = (
        await session.execute(select(HelpRequest).where(HelpRequest.id == request_id))
    ).scalar_one_or_none()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    if req.author_id == user.id:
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
        .values(status="in_progress", helper_id=user.id)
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
        helper_name,
        helper_username,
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
    request: Request,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Автор переводит свою заявку: «решён» (closed), «вернуть в поиск» (open), «отменить» (cancelled)."""
    if body.user_id is not None and body.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя менять заявку от имени другого пользователя")

    # Скрывать заявки могут только модераторы (через бота)
    if body.status == HELP_STATUS_REMOVED or body.status not in AUTHOR_TARGET_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый статус")

    prev = (
        await session.execute(
            select(HelpRequest.author_id, HelpRequest.status, HelpRequest.helper_id, HelpRequest.topic).where(
                HelpRequest.id == request_id
            )
        )
    ).first()
    if not prev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    if prev.author_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Менять статус может только автор заявки")
    if prev.status == HELP_STATUS_REMOVED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Заявка скрыта модератором")
    if body.status not in ALLOWED_TRANSITIONS.get(prev.status, set()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Нельзя перевести заявку из статуса «{prev.status}» в «{body.status}»",
        )

    new_values = {"status": body.status}
    if body.status == HELP_STATUS_OPEN:
        new_values["helper_id"] = None  # заявка вернулась в поиск, помощник сбрасывается

    # Условие по текущему статусу: если заявку успели изменить параллельно, обновление не пройдёт
    res = await session.execute(
        update(HelpRequest)
        .where(
            HelpRequest.id == request_id,
            HelpRequest.author_id == user.id,
            HelpRequest.status == prev.status,
        )
        .values(**new_values)
    )
    await session.commit()
    if res.rowcount == 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Статус заявки уже изменился, обновите страницу")

    schedule_status_notification(
        getattr(request.app.state, "bot", None),
        old_status=prev.status,
        new_status=body.status,
        helper_id=prev.helper_id,
        topic=prev.topic,
    )
    return {"status": "ok", "new_status": body.status}


routes = router
