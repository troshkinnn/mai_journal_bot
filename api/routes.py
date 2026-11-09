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
    GroupMemberRead,
    GroupRead,
    HelperRating,
    HelperRatingItem,
    HelpRequestCreate,
    HelpRequestRead,
    HelpTakePayload,
    HomeworkCreate,
    HomeworkRead,
    LessonRead,
    MaterialCreate,
    MaterialRead,
    MyStats,
    RoleAssign,
    StatusUpdate,
    SubjectRead,
    UserGroupSelect,
)
from common.access import REPRESENTATIVE_ROLES, is_bot_owner, is_group_representative
from common.censorship import contains_profanity
from common.security import TelegramUser, optional_telegram_auth, verify_telegram_auth
from db.engine import session_maker
from db.queries import HELP_STATUS_REMOVED
from db.models import (
    Attachment,
    Group,
    HelpRequest,
    Homework,
    HomeworkDone,
    Lesson,
    Material,
    Student,
    Subject,
    utcnow,
)
from services import attachments as att
from services import help_lifecycle
from services import stats as stats_service
from services.mai_parser import normalize_group_name
from services.roles import ROLE_RANK, RoleError, assign_role, assignable_roles, notify_role_assigned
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
MAX_HELP_TOPIC = 200
MAX_HELP_DESCRIPTION = 3000

# Пауза между принудительными синхронизациями расписания одной группы (защита mai.ru от лишних запросов)
SYNC_COOLDOWN = 60
_last_sync: dict[int, float] = {}

# Статусы и переходы заявки — services/help_lifecycle.py
HELP_STATUS_OPEN = help_lifecycle.OPEN
HELP_STATUS_IN_PROGRESS = help_lifecycle.IN_PROGRESS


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
    if not clean_name or len(clean_name) > 32:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректное название группы")
    _check_text(clean_name)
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

    # Длина ограничена колонками базы (PostgreSQL, в отличие от SQLite, длинное значение не примет)
    username = (payload.username or user.username or "")[:64] or None
    full_name = (payload.full_name or user.full_name or "").strip()[:256] or None

    stmt = select(Student).where(Student.telegram_id == telegram_id)
    student = (await session.execute(stmt)).scalar_one_or_none()

    if student:
        if student.group_id != payload.group_id:
            student.role = "student"  # права представителя действуют только в своей группе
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
        return {
            "has_group": False, "group_id": None, "group_name": None, "role": None,
            "can_manage_homework": False, "assignable_roles": [], "is_owner": is_bot_owner(telegram_id),
            "max_upload_mb": att.max_upload_size(is_bot_owner(telegram_id)) // att.MB,
        }

    can_manage = await is_group_representative(session, telegram_id, row[0])
    return {
        "has_group": True,
        "group_id": row[0],
        "group_name": row[1],
        "role": row[2],
        # Фронт показывает «Добавить задание», «Удалить у всех» и удаление файлов только если true
        "can_manage_homework": can_manage,
        # Какие роли пользователь может выдавать в своей группе (пусто: раздел «Роли» скрыт)
        "assignable_roles": await assignable_roles(session, telegram_id, row[0]),
        "is_owner": is_bot_owner(telegram_id),
        "max_upload_mb": att.max_upload_size(can_manage) // att.MB,
    }


@router.get("/groups/{group_id}/members", response_model=List[GroupMemberRead])
async def get_group_members(
    group_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Участники группы с ролями (представители сверху). Для тех, кто может назначать роли."""
    if not await assignable_roles(session, user.id, group_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Список участников доступен старосте, куратору и основателям")
    members = (await session.execute(select(Student).where(Student.group_id == group_id))).scalars().all()
    members = sorted(members, key=lambda m: (-ROLE_RANK.get(m.role or "student", 0), (m.full_name or "").lower()))
    return [
        GroupMemberRead(
            telegram_id=m.telegram_id,
            full_name=None if m.full_name == "—" else m.full_name,
            username=m.username,
            role=m.role or "student",
        )
        for m in members
    ]


@router.post("/roles", response_model=GroupMemberRead)
async def set_member_role_api(
    data: RoleAssign,
    request: Request,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Назначить роль по Telegram ID (правила в services/roles.py). Пользователю приходит сообщение от бота."""
    try:
        result = await assign_role(session, user.id, data.telegram_id, data.group_id, data.role)
    except RoleError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    asyncio.create_task(notify_role_assigned(getattr(request.app.state, "bot", None), result))
    student = (await session.execute(select(Student).where(Student.telegram_id == data.telegram_id))).scalar_one()
    return GroupMemberRead(
        telegram_id=student.telegram_id,
        full_name=None if student.full_name == "—" else student.full_name,
        username=student.username,
        role=student.role,
    )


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


def _attachment_read(a: Attachment) -> AttachmentRead:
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
    _check_text(text)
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
    await session.execute(delete(Attachment).where(Attachment.homework_id == hw_id))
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


# ---------- файлы к заданиям и заявкам ----------

def _check_text(*values: Optional[str]) -> None:
    """400, если в тексте нецензурная лексика (её увидят другие студенты)."""
    for value in values:
        if contains_profanity(value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Текст содержит нецензурные выражения. Пожалуйста, переформулируйте",
            )


async def _upload_limit(session: AsyncSession, user_id: int, group_id: Optional[int]) -> int:
    """Представители группы и основатели загружают до 100 МБ, остальные до 10 МБ."""
    privileged = is_bot_owner(user_id) or (
        group_id is not None and await is_group_representative(session, user_id, group_id)
    )
    if not privileged and group_id is None:
        member_group = (
            await session.execute(select(Student.group_id, Student.role).where(Student.telegram_id == user_id))
        ).first()
        privileged = bool(member_group and member_group.role in REPRESENTATIVE_ROLES)
    return att.max_upload_size(privileged)


async def _store_attachment(
    session: AsyncSession,
    file: UploadFile,
    user_id: int,
    max_size: int,
    existing: int,
    **owner_fields,
) -> AttachmentRead:
    if existing >= att.MAX_ATTACHMENTS_PER_ITEM:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Можно прикрепить не больше {att.MAX_ATTACHMENTS_PER_ITEM} файлов",
        )
    _check_text(file.filename)
    try:
        saved = await att.save_upload(file, max_size)
    except att.UploadError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    attachment = Attachment(
        stored_name=saved.stored_name,
        filename=saved.filename,
        content_type=saved.content_type,
        size=saved.size,
        uploaded_by=user_id,
        **owner_fields,
    )
    session.add(attachment)
    try:
        await session.commit()
    except Exception:
        att.remove_files([saved.stored_name])
        raise
    return _attachment_read(attachment)


@router.post("/homework/{hw_id}/attachments", response_model=AttachmentRead)
async def upload_homework_attachment(
    hw_id: int,
    user: CurrentUser,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
):
    """Прикрепить файл к заданию. Только представители группы, до 100 МБ."""
    hw, group_id = await _get_homework_with_group(session, hw_id)
    await _require_representative(session, user.id, group_id, "Прикреплять файлы")
    return await _store_attachment(
        session, file, user.id, att.MAX_SIZE_PRIVILEGED, len(hw.attachments), homework_id=hw_id
    )


@router.post("/help-requests/{request_id}/attachments", response_model=AttachmentRead)
async def upload_help_attachment(
    request_id: int,
    user: CurrentUser,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
):
    """Прикрепить файл к своей заявке (фото задачи и т.п.): студенты до 10 МБ, представители до 100 МБ."""
    req = (
        await session.execute(
            select(HelpRequest).options(selectinload(HelpRequest.attachments)).where(HelpRequest.id == request_id)
        )
    ).scalar_one_or_none()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    if req.author_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Прикреплять файлы может только автор заявки")
    if req.status not in (HELP_STATUS_OPEN, HELP_STATUS_IN_PROGRESS):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Заявка уже закрыта")
    limit = await _upload_limit(session, user.id, None)
    return await _store_attachment(session, file, user.id, limit, len(req.attachments), help_request_id=request_id)


@router.get("/attachments/{stored_name}")
async def download_attachment(stored_name: str, session: AsyncSession = Depends(get_db_session)):
    """Отдать файл. Ссылка содержит случайное имя, поэтому открывается без заголовка
    авторизации: картинка в теге img и файл во внешнем браузере заголовок передать не могут.
    Картинки и PDF открываются в браузере, остальные форматы только скачиваются."""
    a = (
        await session.execute(select(Attachment).where(Attachment.stored_name == stored_name))
    ).scalar_one_or_none()
    path = att.file_path(stored_name) if a else None
    if not a or not path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
    return FileResponse(
        path,
        media_type=a.content_type,
        filename=a.filename,
        content_disposition_type="inline" if att.is_inline(stored_name) else "attachment",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.delete("/attachments/{attachment_id}")
async def delete_attachment(
    attachment_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Открепить файл: у задания — представители группы, у заявки — автор или основатели."""
    a = await session.get(Attachment, attachment_id)
    if not a:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")

    if a.homework_id is not None:
        _, group_id = await _get_homework_with_group(session, a.homework_id)
        await _require_representative(session, user.id, group_id, "Удалять файлы")
    elif a.material_id is not None:
        material = await session.get(Material, a.material_id)
        await _require_representative(session, user.id, material.group_id, "Удалять файлы")
    else:
        req = await session.get(HelpRequest, a.help_request_id)
        if not (is_bot_owner(user.id) or (req and req.author_id == user.id)):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Удалять файл может только автор заявки")

    stored_name = a.stored_name
    await session.execute(delete(Attachment).where(Attachment.id == attachment_id))
    await session.commit()
    att.remove_files([stored_name])
    return {"status": "ok"}


# ================= ВЗАИМОПОМОЩЬ (P2P HELP) =================

def _help_read(req: HelpRequest, subject_name: Optional[str], with_helper: bool = False) -> HelpRequestRead:
    return HelpRequestRead(
        id=req.id,
        author_id=req.author_id,
        author_username=req.author_username,
        author_name=req.author_name,
        course=req.course,
        subject_id=req.subject_id,
        subject_name=subject_name or "Дисциплина",
        topic=req.topic,
        description=req.description,
        status=req.status,
        created_at=req.created_at.strftime("%Y-%m-%d %H:%M") if req.created_at else None,
        attachments=[_attachment_read(a) for a in req.attachments],
        helper_id=req.helper_id if with_helper else None,
        helper_name=req.helper_name if with_helper else None,
        helper_username=req.helper_username if with_helper else None,
    )


@router.get("/help-requests", response_model=List[HelpRequestRead])
async def get_help_feed(
    course: Optional[int] = None,
    subject_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db_session),
):
    stmt = (
        select(HelpRequest, Subject.name.label("subject_name"))
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .options(selectinload(HelpRequest.attachments))
        .where(HelpRequest.status == HELP_STATUS_OPEN)
    )
    if course:
        stmt = stmt.where(HelpRequest.course == course)
    if subject_id:
        stmt = stmt.where(HelpRequest.subject_id == subject_id)

    stmt = stmt.order_by(HelpRequest.created_at.desc())
    rows = (await session.execute(stmt)).all()
    return [_help_read(req, subj_name) for req, subj_name in rows]


@router.post("/help-requests", response_model=HelpRequestRead)
async def create_help_request(
    data: HelpRequestCreate,
    request: Request,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    if data.author_id is not None and data.author_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя создавать заявки от имени другого пользователя")
    topic = (data.topic or "").strip()
    description = (data.description or "").strip()
    if not topic or not description:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Заполните тему и описание")
    if len(topic) > MAX_HELP_TOPIC or len(description) > MAX_HELP_DESCRIPTION:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Тема до {MAX_HELP_TOPIC} символов, описание до {MAX_HELP_DESCRIPTION}",
        )
    _check_text(topic, description, data.author_name)
    if not await session.get(Subject, data.subject_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дисциплина не найдена")

    new_req = HelpRequest(
        author_id=user.id,
        author_username=(data.author_username or user.username or "")[:64] or None,
        author_name=((data.author_name or user.full_name or "").strip() or "Студент МАИ")[:256],
        course=data.course,
        subject_id=data.subject_id,
        topic=topic,
        description=description,
        status=HELP_STATUS_OPEN,
    )
    session.add(new_req)
    await session.commit()
    req_id = new_req.id

    row = (
        await session.execute(
            select(HelpRequest, Subject.name)
            .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
            .options(selectinload(HelpRequest.attachments))
            .where(HelpRequest.id == req_id)
        )
    ).first()
    new_req, subj_name = row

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
    return _help_read(new_req, subj_name)


@router.get("/help-requests/my", response_model=List[HelpRequestRead])
async def get_my_help_requests(
    user: CurrentUser,
    user_id: Optional[int] = Query(None, description="Необязателен: берётся из подписи initData"),
    session: AsyncSession = Depends(get_db_session),
):
    """Мои заявки со всеми статусами и данными помощника (чтобы написать ему в личку)."""
    if user_id is not None and user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Можно смотреть только свои заявки")
    stmt = (
        select(HelpRequest, Subject.name.label("subject_name"))
        .outerjoin(Subject, HelpRequest.subject_id == Subject.id)
        .options(selectinload(HelpRequest.attachments))
        .where(HelpRequest.author_id == user.id, HelpRequest.author_hidden.is_(False))
        .order_by(HelpRequest.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    return [_help_read(req, subj_name, with_helper=True) for req, subj_name in rows]


@router.get("/help/rating", response_model=HelperRating)
async def get_helper_rating(
    user: OptionalUser,
    limit: int = Query(10, ge=1, le=50),
    session: AsyncSession = Depends(get_db_session),
):
    """Рейтинг помощников: сколько их заявок авторы отметили «вопрос решён»."""
    helped = func.count(HelpRequest.id).label("helped")
    rows = (
        await session.execute(
            select(
                HelpRequest.helper_id,
                helped,
                func.max(HelpRequest.helper_name).label("name"),
                func.max(HelpRequest.helper_username).label("username"),
            )
            .where(HelpRequest.status == "closed", HelpRequest.helper_id.is_not(None))
            .group_by(HelpRequest.helper_id)
            .order_by(helped.desc(), func.min(HelpRequest.created_at))
        )
    ).all()

    me_id = user.id if user else None
    items = [
        HelperRatingItem(
            place=i + 1,
            name=row.name or "Студент МАИ",
            username=row.username,
            helped=row.helped,
            is_me=row.helper_id == me_id,
        )
        for i, row in enumerate(rows)
    ]
    me = next((item for item in items if item.is_me), None)
    if me_id and not me:
        me = HelperRatingItem(place=len(items) + 1, name=user.full_name, username=user.username, helped=0, is_me=True)
    return HelperRating(top=items[:limit], me=me)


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

    username = _safe_username(helper_username)
    helper_line = html.escape(helper_name.strip() or "Студент")
    if username:
        helper_line += f" (@{username})"
        footer = "Напиши помощнику, чтобы обсудить решение. Когда вопрос решится, нажми «Вопрос решён» в профиле приложения."
    else:
        footer = "У помощника нет username в Telegram, он напишет тебе сам."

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


def _safe_username(value: Optional[str]) -> str:
    """username попадает в ссылку и в текст, поэтому пропускаем только допустимые символы."""
    username = (value or "").strip().lstrip("@")
    return username if re.fullmatch(r"[A-Za-z0-9_]{1,32}", username) else ""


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
    helper_name = (payload.helper_name or user.full_name or "").strip()[:256] or "Студент МАИ"
    helper_username = _safe_username(payload.helper_username or user.username) or None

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
        .where(HelpRequest.id == request_id, HelpRequest.status == HELP_STATUS_OPEN)
        .values(
            status=HELP_STATUS_IN_PROGRESS,
            taken_at=utcnow(),
            followup_at=help_lifecycle.followup_time(),
            helper_id=user.id,
            helper_name=helper_name,
            helper_username=helper_username,
        )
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
    """Автор переводит свою заявку: «решён» (closed), «вернуть в поиск» (open), «отменить» (cancelled).

    «Вопрос решён» у взятой заявки даёт помощнику +1 в рейтинге (GET /api/help/rating).
    Правила переходов — services/help_lifecycle.py (те же, что у кнопок бота).
    """
    if body.user_id is not None and body.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нельзя менять заявку от имени другого пользователя")
    try:
        change = await help_lifecycle.change_status(
            session, request_id, user.id, body.status, getattr(request.app.state, "bot", None)
        )
    except help_lifecycle.HelpError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    return {"status": "ok", "new_status": change.new_status}


@router.delete("/help-requests/{request_id}")
async def hide_help_request(
    request_id: int,
    request: Request,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Автор убирает свою заявку: открытая или взятая отменяется (помощнику приходит уведомление),
    заявка пропадает из «Моих заявок», файлы удаляются. Решённая остаётся в рейтинге помощника."""
    try:
        final_status = await help_lifecycle.hide_request(
            session, request_id, user.id, getattr(request.app.state, "bot", None)
        )
    except help_lifecycle.HelpError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    return {"status": "ok", "final_status": final_status}


# ================= МЕТОДИЧЕСКИЕ МАТЕРИАЛЫ =================

def _material_read(m: Material, subject_name: Optional[str]) -> MaterialRead:
    return MaterialRead(
        id=m.id,
        subject_id=m.subject_id,
        subject_name=subject_name,
        title=m.title,
        description=m.description,
        created_at=m.created_at.strftime("%Y-%m-%d") if m.created_at else None,
        attachments=[_attachment_read(a) for a in m.attachments],
    )


async def _get_material(session: AsyncSession, material_id: int) -> Material:
    m = (
        await session.execute(
            select(Material).options(selectinload(Material.attachments)).where(Material.id == material_id)
        )
    ).scalar_one_or_none()
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Материал не найден")
    return m


@router.get("/materials/{group_id}", response_model=List[MaterialRead])
async def get_materials(
    group_id: int,
    subject_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db_session),
):
    """Методички группы (новые сверху), можно отфильтровать по предмету."""
    stmt = (
        select(Material, Subject.name)
        .join(Subject, Material.subject_id == Subject.id)
        .options(selectinload(Material.attachments))
        .where(Material.group_id == group_id)
        .order_by(Subject.name, Material.created_at.desc(), Material.id.desc())
    )
    if subject_id:
        stmt = stmt.where(Material.subject_id == subject_id)
    return [_material_read(m, name) for m, name in (await session.execute(stmt)).all()]


@router.post("/materials", response_model=MaterialRead)
async def create_material(
    data: MaterialCreate,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    """Добавить материал (файлы — отдельными запросами). Староста, заместитель, куратор, основатели."""
    title = (data.title or "").strip()
    description = (data.description or "").strip() or None
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите название материала")
    if len(title) > 200 or (description and len(description) > 2000):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Название до 200 символов, описание до 2000")
    _check_text(title, description)
    subject = await session.get(Subject, data.subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Дисциплина не найдена")
    if subject.group_id != data.group_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Дисциплина не относится к этой группе")
    await _require_representative(session, user.id, data.group_id, "Добавлять материалы")

    m = Material(group_id=data.group_id, subject_id=subject.id, title=title, description=description, uploaded_by=user.id)
    session.add(m)
    await session.commit()
    subject_name = subject.name
    return _material_read(await _get_material(session, m.id), subject_name)


@router.post("/materials/{material_id}/attachments", response_model=AttachmentRead)
async def upload_material_attachment(
    material_id: int,
    user: CurrentUser,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
):
    m = await _get_material(session, material_id)
    await _require_representative(session, user.id, m.group_id, "Добавлять материалы")
    return await _store_attachment(
        session, file, user.id, att.MAX_SIZE_PRIVILEGED, len(m.attachments), material_id=material_id
    )


@router.delete("/materials/{material_id}")
async def delete_material(
    material_id: int,
    user: CurrentUser,
    session: AsyncSession = Depends(get_db_session),
):
    m = await _get_material(session, material_id)
    await _require_representative(session, user.id, m.group_id, "Удалять материалы")
    stored = [a.stored_name for a in m.attachments]
    await session.execute(delete(Attachment).where(Attachment.material_id == material_id))
    await session.execute(delete(Material).where(Material.id == material_id))
    await session.commit()
    att.remove_files(stored)
    return {"status": "ok"}


# ================= ЭКЗАМЕНЫ И СТАТИСТИКА =================

@router.get("/exams/{group_id}", response_model=List[LessonRead])
async def get_upcoming_exams(group_id: int, session: AsyncSession = Depends(get_db_session)):
    """Ближайшие экзамены, зачёты и консультации группы (с сегодняшнего дня)."""
    return await stats_service.upcoming_session(session, group_id)


@router.get("/me/stats", response_model=MyStats)
async def get_my_stats(user: CurrentUser, session: AsyncSession = Depends(get_db_session)):
    """Личная статистика: задания группы (выполнено, в срок, просрочено), помощь, ближайший экзамен."""
    data = (await stats_service.compute_stats(session, user.id)).as_dict()
    exam = data.pop("next_exam")
    return MyStats(**data, next_exam=LessonRead.model_validate(exam) if exam else None)


routes = router
