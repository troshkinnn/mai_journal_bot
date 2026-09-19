import datetime

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy import BigInteger, String, Integer, Date, DateTime, ForeignKey, Boolean, Text


class Base(DeclarativeBase):
    pass


class User(Base):
    """Любой пользователь бота (студент, представитель группы, создатель)."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Telegram ID
    username: Mapped[str | None] = mapped_column(String, nullable=True)
    full_name: Mapped[str] = mapped_column(String)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)  # создатель бота
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    memberships: Mapped[list["GroupMember"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Group(Base):
    """Учебная группа (в будущем — сущность масштабируется на весь вуз)."""
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True)  # напр. "М3О-119Б-24"
    faculty: Mapped[str | None] = mapped_column(String, nullable=True)
    course: Mapped[int | None] = mapped_column(Integer, nullable=True)
    invite_code: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    members: Mapped[list["GroupMember"]] = relationship(back_populates="group", cascade="all, delete-orphan")
    subjects: Mapped[list["Subject"]] = relationship(back_populates="group", cascade="all, delete-orphan")


class GroupMember(Base):
    """Связь пользователь <-> группа + роль внутри группы."""
    __tablename__ = "group_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    # 'student' | 'zam_starosty' | 'starosta' | 'curator'
    role: Mapped[str] = mapped_column(String, default="student")
    joined_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    user: Mapped["User"] = relationship(back_populates="memberships")
    group: Mapped["Group"] = relationship(back_populates="members")


class Subject(Base):
    """Предмет внутри группы: актуальные ФИО преподавателя, кабинет и т.д."""
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String)
    teacher_name: Mapped[str | None] = mapped_column(String, nullable=True)
    room: Mapped[str | None] = mapped_column(String, nullable=True)
    teacher_contact: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    group: Mapped["Group"] = relationship(back_populates="subjects")
    homeworks: Mapped[list["Homework"]] = relationship(back_populates="subject", cascade="all, delete-orphan")
    materials: Mapped[list["Material"]] = relationship(back_populates="subject", cascade="all, delete-orphan")
    events: Mapped[list["StudyEvent"]] = relationship(back_populates="subject", cascade="all, delete-orphan")


class Homework(Base):
    """Домашнее задание по предмету."""
    __tablename__ = "homeworks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    subject_id: Mapped[int] = mapped_column(Integer, ForeignKey("subjects.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    deadline: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    subject: Mapped["Subject"] = relationship(back_populates="homeworks")


class Material(Base):
    """Методический материал: лекция, методичка, ссылка на файл/облако и т.д."""
    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    subject_id: Mapped[int] = mapped_column(Integer, ForeignKey("subjects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 'lecture' | 'seminar' | 'methodichka' | 'other'
    material_type: Mapped[str] = mapped_column(String, default="other")
    file_id: Mapped[str | None] = mapped_column(String, nullable=True)  # telegram file_id
    url: Mapped[str | None] = mapped_column(String, nullable=True)      # внешняя ссылка
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    subject: Mapped["Subject"] = relationship(back_populates="materials")


class StudyEvent(Base):
    """Контрольные точки: экзамен, зачёт, КР, РГР и т.д."""
    __tablename__ = "study_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    subject_id: Mapped[int] = mapped_column(Integer, ForeignKey("subjects.id", ondelete="CASCADE"))
    # 'exam' | 'test' | 'kr' | 'rgr' | 'other'
    event_type: Mapped[str] = mapped_column(String, default="other")
    title: Mapped[str] = mapped_column(String)
    date: Mapped[datetime.date] = mapped_column(Date)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)

    subject: Mapped["Subject"] = relationship(back_populates="events")


class HelpRequest(Base):
    """Запрос помощи по теме/ДЗ от одногруппника (социальная функция)."""
    __tablename__ = "help_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("groups.id", ondelete="CASCADE"))
    subject_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("subjects.id"), nullable=True)
    homework_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("homeworks.id"), nullable=True)
    author_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    question: Mapped[str] = mapped_column(Text)
    # 'open' | 'answered' | 'closed'
    status: Mapped[str] = mapped_column(String, default="open")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=datetime.datetime.utcnow)
