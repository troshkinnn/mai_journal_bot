from typing import List, Optional
from pydantic import BaseModel, ConfigDict


class GroupBase(BaseModel):
    name: str


class GroupCreate(GroupBase):
    pass


class GroupRead(GroupBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class UserGroupSelect(BaseModel):
    telegram_id: Optional[int] = None  # необязателен: берётся из подписи initData
    group_id: int
    username: Optional[str] = None
    full_name: Optional[str] = None


class SubjectRead(BaseModel):
    id: int
    group_id: int
    name: str
    teacher: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class HomeworkCreate(BaseModel):
    group_id: int
    subject_id: int
    text: str
    deadline: Optional[str] = None  # Формат: YYYY-MM-DD


class AttachmentRead(BaseModel):
    id: int
    filename: str
    content_type: str
    size: int
    url: str  # ссылка на скачивание, открывается без заголовка авторизации


class HomeworkRead(BaseModel):
    id: int
    subject_id: int
    subject_name: Optional[str] = None
    text: str
    deadline: Optional[str] = None
    # Личная отметка «Выполнено» текущего пользователя (false, если запрос без авторизации)
    done: bool = False
    attachments: List[AttachmentRead] = []

    model_config = ConfigDict(from_attributes=True)


class LessonRead(BaseModel):
    id: int
    date: str
    day_of_week: int
    time_start: str
    time_end: str
    name: str
    lesson_type: Optional[str] = None
    room: Optional[str] = None
    teacher_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class HelpRequestCreate(BaseModel):
    author_id: Optional[int] = None  # необязателен: берётся из подписи initData
    author_username: Optional[str] = None
    author_name: Optional[str] = None
    course: int
    subject_id: int
    topic: str
    description: str


class HelpRequestRead(BaseModel):
    id: int
    author_id: int
    author_username: Optional[str] = None
    author_name: str
    course: int
    subject_id: int
    subject_name: Optional[str] = None
    topic: str
    description: str
    status: str
    created_at: Optional[str] = None
    attachments: List["AttachmentRead"] = []
    # Помощник: заполняется только в «моих заявках» (автору нужно знать, кому писать)
    helper_id: Optional[int] = None
    helper_name: Optional[str] = None
    helper_username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class StatusUpdate(BaseModel):
    user_id: Optional[int] = None  # необязателен: берётся из подписи initData
    status: str  # open | closed | cancelled


class HelpTakePayload(BaseModel):
    helper_id: Optional[int] = None  # необязателен: берётся из подписи initData
    helper_username: Optional[str] = None
    helper_name: Optional[str] = None


class HelperRatingItem(BaseModel):
    place: int
    name: str
    username: Optional[str] = None
    helped: int  # сколько заявок с этим помощником авторы отметили «вопрос решён»
    is_me: bool = False


class HelperRating(BaseModel):
    top: List[HelperRatingItem]
    me: Optional[HelperRatingItem] = None


class RoleAssign(BaseModel):
    telegram_id: int
    group_id: int
    role: str  # student | zam_starosty | starosta | curator


class GroupMemberRead(BaseModel):
    telegram_id: int
    full_name: Optional[str] = None
    username: Optional[str] = None
    role: str


class MaterialCreate(BaseModel):
    group_id: int
    subject_id: int
    title: str
    description: Optional[str] = None


class MaterialRead(BaseModel):
    id: int
    subject_id: int
    subject_name: Optional[str] = None
    title: str
    description: Optional[str] = None
    created_at: Optional[str] = None
    attachments: List[AttachmentRead] = []


class MyStats(BaseModel):
    homework_total: int          # заданий в группе
    homework_done: int           # отмечено выполненными
    homework_on_time: int        # из них в срок (или без срока)
    homework_late: int           # отмечены после дедлайна
    homework_overdue: int        # срок прошёл, не выполнено
    homework_active: int         # срок не наступил, не выполнено
    productivity: Optional[int]  # % заданий, сданных в срок, от тех, что уже нужно было сдать
    helped: int                  # помог решить вопросов
    asked: int                   # создано заявок
    solved_for_me: int           # моих вопросов решено
    exams_left: int
    next_exam: Optional[LessonRead] = None
