from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship, synonym

from db.engine import Base


def utcnow() -> datetime:
    """Текущее время UTC без часового пояса (как хранит SQLite), без устаревшего datetime.utcnow()."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(64), unique=True, nullable=False)

    lessons = relationship("Lesson", back_populates="group", cascade="all, delete-orphan")
    subjects = relationship("Subject", back_populates="group", cascade="all, delete-orphan")
    students = relationship("Student", back_populates="group")


class Student(Base):
    __tablename__ = "students"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, unique=True, nullable=False, index=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    username = Column(String(64), nullable=True)
    full_name = Column(String(256), nullable=False, default="Студент МАИ")
    role = Column(String(32), default="student")  # student, zam_starosty, starosta, curator

    # Синоним для совместимости со старыми запросами к User/GroupMember
    user_id = synonym("telegram_id")

    group = relationship("Group", back_populates="students")


class Subject(Base):
    __tablename__ = "subjects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    name = Column(String(300), nullable=False)
    teacher = Column(String(512), nullable=True)

    group = relationship("Group", back_populates="subjects")
    homeworks = relationship("Homework", back_populates="subject", cascade="all, delete-orphan")
    help_requests = relationship("HelpRequest", back_populates="subject")


class Lesson(Base):
    __tablename__ = "lessons"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)

    date = Column(String(10), nullable=False)        # "YYYY-MM-DD"
    day_of_week = Column(Integer, nullable=False)    # 0 (пн) .. 6 (вс)
    time_start = Column(String(5), nullable=False)   # "09:00"
    time_end = Column(String(5), nullable=False)     # "10:30"

    name = Column(String(300), nullable=False)
    lesson_type = Column(String(64), nullable=True)  # "ЛК", "ПЗ", "ЛР"
    room = Column(String(128), nullable=True)         # "314", "каф. 801"
    teacher_name = Column(String(512), nullable=True)

    # Синоним поля name для совместимости со старыми запросами
    title = synonym("name")

    group = relationship("Group", back_populates="lessons")


class Homework(Base):
    __tablename__ = "homeworks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=False)
    text = Column(Text, nullable=False)
    deadline = Column(String(20), nullable=True)

    subject = relationship("Subject", back_populates="homeworks")
    done_marks = relationship("HomeworkDone", back_populates="homework", cascade="all, delete-orphan")
    attachments = relationship(
        "Attachment",
        back_populates="homework",
        cascade="all, delete-orphan",
        order_by="Attachment.id",
    )


class HomeworkDone(Base):
    """Личная отметка «Выполнено»: студент скрывает задание у себя, у остальных оно остаётся."""
    __tablename__ = "homework_done"
    __table_args__ = (UniqueConstraint("homework_id", "telegram_id", name="uq_homework_done"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    homework_id = Column(Integer, ForeignKey("homeworks.id", ondelete="CASCADE"), nullable=False, index=True)
    telegram_id = Column(BigInteger, nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)

    homework = relationship("Homework", back_populates="done_marks")


class Attachment(Base):
    """Файл к заданию, заявке взаимопомощи или методичке. Сам файл лежит в config.upload_dir
    под именем stored_name. Заполнено ровно одно из полей homework_id / help_request_id / material_id.
    """
    __tablename__ = "attachments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    homework_id = Column(Integer, ForeignKey("homeworks.id", ondelete="CASCADE"), nullable=True, index=True)
    help_request_id = Column(Integer, ForeignKey("help_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"), nullable=True, index=True)
    # Случайное имя файла на диске, оно же часть ссылки на скачивание (не угадывается)
    stored_name = Column(String(64), unique=True, nullable=False)
    filename = Column(String(255), nullable=False)      # исходное имя для пользователя
    content_type = Column(String(128), nullable=False)
    size = Column(BigInteger, nullable=False)
    uploaded_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=utcnow)

    homework = relationship("Homework", back_populates="attachments")
    help_request = relationship("HelpRequest", back_populates="attachments")
    material = relationship("Material", back_populates="attachments")


class Material(Base):
    """Методический материал по предмету: название, описание и файлы (pdf, djvu, docx...)."""
    __tablename__ = "materials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_id = Column(Integer, ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    uploaded_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=utcnow)

    subject = relationship("Subject")
    attachments = relationship(
        "Attachment",
        back_populates="material",
        cascade="all, delete-orphan",
        order_by="Attachment.id",
    )


class HelpRequest(Base):
    __tablename__ = "help_requests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    author_id = Column(BigInteger, nullable=False)
    author_username = Column(String(64), nullable=True)
    author_name = Column(String(256), nullable=False)
    course = Column(Integer, nullable=False)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=False)
    topic = Column(String(200), nullable=False)
    description = Column(Text, nullable=False)
    # open, in_progress, closed (решён), cancelled (отменена автором), removed (скрыта модератором)
    status = Column(String(32), default="open")
    # Telegram ID помощника, взявшего заявку (заполняется в take, сбрасывается при возврате в поиск)
    helper_id = Column(BigInteger, nullable=True)
    # Имя и username помощника на момент отклика: для профиля автора и рейтинга помощников
    helper_name = Column(String(256), nullable=True)
    helper_username = Column(String(64), nullable=True)
    # Когда откликнулись и когда бот спросит автора «Помогли решить вопрос?» (None — не спрашивать)
    taken_at = Column(DateTime, nullable=True)
    followup_at = Column(DateTime, nullable=True, index=True)
    # Автор убрал заявку из своего списка (в рейтинге решённая заявка всё равно учитывается)
    author_hidden = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow)

    subject = relationship("Subject", back_populates="help_requests")
    attachments = relationship(
        "Attachment",
        back_populates="help_request",
        cascade="all, delete-orphan",
        order_by="Attachment.id",
    )


# ================= АЛИАСЫ ДЛЯ СОВМЕСТИМОСТИ =================
# Позволяют db/queries.py и хэндлерам бота работать со старыми именами:
User = Student
GroupMember = Student
StudyEvent = Lesson
HomeworkAttachment = Attachment