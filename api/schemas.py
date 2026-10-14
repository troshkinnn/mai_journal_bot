from datetime import date
from typing import Optional
from pydantic import BaseModel, ConfigDict


class HomeworkRead(BaseModel):
    id: int
    subject_name: str
    teacher_name: Optional[str] = None
    text: str
    deadline: Optional[str] = None
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class HomeworkCreate(BaseModel):
    group_id: int
    subject_id: int
    text: str
    deadline: Optional[date] = None
    created_by: int


class SubjectRead(BaseModel):
    id: int
    name: str
    teacher_name: Optional[str] = None
    room: Optional[str] = None


class StudyEventRead(BaseModel):
    id: int
    subject_name: str
    title: str
    event_type: str
    date: str