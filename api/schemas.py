from typing import Optional
from pydantic import BaseModel


class GroupBase(BaseModel):
    name: str


class GroupCreate(GroupBase):
    pass


class GroupRead(GroupBase):
    id: int

    class Config:
        from_attributes = True


class UserGroupSelect(BaseModel):
    telegram_id: int
    group_id: int
    username: Optional[str] = None
    full_name: Optional[str] = None


class SubjectRead(BaseModel):
    id: int
    group_id: int
    name: str
    teacher: Optional[str] = None

    class Config:
        from_attributes = True


class HomeworkRead(BaseModel):
    id: int
    subject_id: int
    subject_name: Optional[str] = None
    text: str
    deadline: Optional[str] = None

    class Config:
        from_attributes = True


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

    class Config:
        from_attributes = True


class HelpRequestCreate(BaseModel):
    author_id: int
    author_username: Optional[str] = None
    author_name: str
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

    class Config:
        from_attributes = True


class StatusUpdate(BaseModel):
    user_id: int
    status: str


class HelpTakePayload(BaseModel):
    helper_id: int
    helper_username: Optional[str] = None
    helper_name: str


class HomeworkCreate(BaseModel):
    group_id: int
    subject_id: int
    text: str
    deadline: Optional[str] = None  # Формат: YYYY-MM-DD

class HomeworkRead(BaseModel):
    id: int
    subject_id: int
    subject_name: Optional[str] = None
    text: str
    deadline: Optional[str] = None

    class Config:
        from_attributes = True
