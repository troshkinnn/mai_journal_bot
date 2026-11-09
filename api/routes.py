import asyncio
import html
import logging
import re
import time
from datetime import datetime
from typing import Annotated, List, Optional
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.schemas import (
    AttachmentRead,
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
from common.security import TelegramUser, optional_telegram_auth, verify_telegram_auth
from db.engine import session_maker
from db.queries import HELP_STATUS_REMOVED
from db.models import (
    Group,
    HelpRequest,
    Homework,
    HomeworkAttachment,
    HomeworkDone,
    Lesson,
    Student,
    Subject,
)
from services import attachments as att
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
# То же для эндпоинтов чтения: None, если заголовка нет или подпись неверна
OptionalUser = Annotated[Optional[TelegramUser], Depends(optional_telegram_auth)]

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
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    # Группу и роль можно узнать только о себе (основатели видят всех)
    if telegram_id != user.id and not is_bot_owner(user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Можно узнать только свою группу")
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
async def get_homeworks(
    group_id: int,
    user: OptionalUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Задания группы. С заголовком авторизации у каждого задания есть личная отметка done."""
    stmt = (
        select(Homework, Subject.name.label("subject_name"))
        .join(Subject, Homework.subject_id == Subject.id)
        .options(selectinload(Homework.attachments))
        .where(Subject.group_id == group_id)
        .order_by(Homework.deadline.is_(None), Homework.deadline, Homework.id)
    )
    rows = (await session.execute(stmt)).all()

    done_ids: set[int] = set()
    if user and rows:
        done_ids = set(
            (
                await session.execute(
                    select(HomeworkDone.homework_id).where(
                        HomeworkDone.telegram_id == user.id,
                        HomeworkDone.homework_id.in_([hw.id for hw, _ in rows]),
                    )
                )
            ).scalars()
        )

    return [_homework_read(hw, subj_name, hw.id in done_ids) for hw, subj_name in rows]


def _attachment_read(a: HomeworkAttachment) -> AttachmentRead:
    return AttachmentRead(
        id=a.id,
        filename=a.filename,
        content_type=a.content_type,
        size=a.size,
        url=f"/api/attachments/{a.stored_name}",
    )


def _homework_read(hw: Homework, subject_name: Optional[str], done: bool = False) -> HomeworkRead:
    return HomeworkRead(
        id=hw.id,
        subject_id=hw.subject_id,
        subject_name=subject_name,
        text=hw.text,
        deadline=str(hw.deadline) if hw.deadline else None,
        done=done,
        attachments=[_attachment_read(a) for a in hw.attachments],
    )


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


async def _get_homework_with_group(session: AsyncSession, hw_id: int) -> tuple[Homework, int]:
    """Задание и id его группы или 404."""
    row = (
        await session.execute(
            select(Homework, Subject.group_id)
            .join(Subject, Homework.subject_id == Subject.id)
            .options(selectinload(Homework.attachments))
            .where(Homework.id == hw_id)
        )
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Задание не найдено")
    return row[0], row[1]


async def _require_representative(session: AsyncSession, user_id: int, group_id: int, action: str) -> None:
    if not await is_group_representative(session, user_id, group_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} могут только староста, заместитель и куратор группы",
        )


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
    await _require_representative(session, user.id, data.group_id, "Добавлять задания")

    subject_name = subject.name
    hw = Homework(subject_id=subject.id, text=text, deadline=deadline)
    session.add(hw)
    await session.commit()
    hw, _ = await _get_homework_with_group(session, hw.id)
    return _homework_read(hw, subject_name)


@router.delete("/homework/{hw_id}")
async def delete_homework(
    hw_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Удалить задание у всей группы (вместе с отметками и файлами). Только представители группы."""
    hw, group_id = await _get_homework_with_group(session, hw_id)
    await _require_representative(session, user.id, group_id, "Удалять задания")

    stored_names = [a.stored_name for a in hw.attachments]
    await session.execute(delete(HomeworkDone).where(HomeworkDone.homework_id == hw_id))
    await session.execute(delete(HomeworkAttachment).where(HomeworkAttachment.homework_id == hw_id))
    await session.execute(delete(Homework).where(Homework.id == hw_id))
    await session.commit()
    att.remove_files(stored_names)
    return {"status": "ok"}


# ---------- личная отметка «Выполнено» ----------

async def _require_group_member(session: AsyncSession, user_id: int, group_id: int) -> None:
    if is_bot_owner(user_id):
        return
    member_group = (
        await session.execute(select(Student.group_id).where(Student.telegram_id == user_id))
    ).scalar_one_or_none()
    if member_group != group_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Отмечать можно только задания своей группы",
        )


@router.post("/homework/{hw_id}/done")
async def mark_homework_done(
    hw_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Отметить задание выполненным только для себя. Повторная отметка не ошибка."""
    _, group_id = await _get_homework_with_group(session, hw_id)
    await _require_group_member(session, user.id, group_id)

    exists = (
        await session.execute(
            select(HomeworkDone.id).where(HomeworkDone.homework_id == hw_id, HomeworkDone.telegram_id == user.id)
        )
    ).first()
    if not exists:
        session.add(HomeworkDone(homework_id=hw_id, telegram_id=user.id))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()  # параллельный двойной тап: отметка уже есть
    return {"status": "ok", "done": True}


@router.delete("/homework/{hw_id}/done")
async def unmark_homework_done(
    hw_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Снять свою отметку «Выполнено»."""
    await _get_homework_with_group(session, hw_id)
    await session.execute(
        delete(HomeworkDone).where(HomeworkDone.homework_id == hw_id, HomeworkDone.telegram_id == user.id)
    )
    await session.commit()
    return {"status": "ok", "done": False}


# ---------- файлы к заданиям ----------

@router.post("/homework/{hw_id}/attachments", response_model=AttachmentRead)
async def upload_attachment(
    hw_id: int,
    user: CurrentUser,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
):
    """Прикрепить jpg, png или pdf до 5 МБ. Только представители группы, до 5 файлов на задание."""
    hw, group_id = await _get_homework_with_group(session, hw_id)
    await _require_representative(session, user.id, group_id, "Прикреплять файлы")

    if len(hw.attachments) >= att.MAX_ATTACHMENTS_PER_HOMEWORK:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"К заданию можно прикрепить не больше {att.MAX_ATTACHMENTS_PER_HOMEWORK} файлов",
        )

    # Читаем на байт больше лимита, чтобы не держать в памяти огромный файл целиком
    data = await file.read(att.MAX_ATTACHMENT_SIZE + 1)
    if len(data) > att.MAX_ATTACHMENT_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 5 МБ")
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Файл пустой")
    detected = att.detect_type(data)
    if not detected:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Поддерживаются только jpg, png и pdf",
        )
    mime, ext = detected

    stored_name = att.save_file(data, ext)
    attachment = HomeworkAttachment(
        homework_id=hw_id,
        stored_name=stored_name,
        filename=att.clean_filename(file.filename, ext),
        content_type=mime,
        size=len(data),
        uploaded_by=user.id,
    )
    session.add(attachment)
    try:
        await session.commit()
    except Exception:
        att.remove_files([stored_name])
        raise
    return _attachment_read(attachment)


@router.get("/attachments/{stored_name}")
async def download_attachment(stored_name: str, session: AsyncSession = Depends(get_db_session)):
    """Отдать файл. Ссылка содержит случайное имя, поэтому открывается без заголовка
    авторизации: картинка в теге img и PDF во внешнем браузере заголовок передать не могут."""
    a = (
        await session.execute(select(HomeworkAttachment).where(HomeworkAttachment.stored_name == stored_name))
    ).scalar_one_or_none()
    path = att.file_path(stored_name) if a else None
    if not a or not path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
    return FileResponse(
        path,
        media_type=a.content_type,
        filename=a.filename,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"},
    )


@router.delete("/attachments/{attachment_id}")
async def delete_attachment(
    attachment_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Открепить файл от задания. Только представители группы."""
    row = (
        await session.execute(
            select(HomeworkAttachment, Subject.group_id)
            .join(Homework, HomeworkAttachment.homework_id == Homework.id)
            .join(Subject, Homework.subject_id == Subject.id)
            .where(HomeworkAttachment.id == attachment_id)
        )
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
    attachment, group_id = row
    await _require_representative(session, user.id, group_id, "Удалять файлы")

    stored_name = attachment.stored_name
    await session.execute(delete(HomeworkAttachment).where(HomeworkAttachment.id == attachment_id))
    await session.commit()
    att.remove_files([stored_name])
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
    user: CurrentUser,
    user_id: Optional[int] = Query(None, description="Необязателен: берётся из подписи initData"),
    session: AsyncSession = Depends(get_db_session),
):
    if user_id is not None and user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Можно смотреть только свои заявки")
    stmt = (
        select(HelpRequest, Subject.name.label("subject_name"))
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .where(HelpRequest.author_id == user.id)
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
