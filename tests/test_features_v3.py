"""Экзамены из public.mai.ru, удаление своей заявки, вопрос «Помогли?», методички, статистика, команды бота."""

from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select, update

from config import config
from db.models import HelpRequest, Homework, HomeworkDone, Lesson, utcnow
from services.mai_public import group_url, parse_public_schedule
from tests.conftest import OTHER_STAROSTA_ID, STAROSTA_ID, STUDENT_ID, auth

pytestmark = pytest.mark.anyio

PDF = b"%PDF-1.7\n" + b"0" * 64
REQ = {"course": 1, "subject_id": 1, "topic": "Интегралы", "description": "Замена переменной"}


@pytest.fixture(autouse=True)
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "upload_dir", str(tmp_path / "uploads"))
    return tmp_path / "uploads"


def make_bot():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    return bot


# ---------- JSON-расписание МАИ ----------

PUBLIC_SAMPLE = {
    "group": "М8О-108БВ-26",
    "09.11.2026": {"day": "Пн", "pairs": {
        "9:00:00": {"История России": {
            "time_start": "9:00:00", "time_end": "10:30:00",
            "lector": {"a": "Озадовский Владислав Евгеньевич"}, "type": {"ПЗ": 1},
            "room": {"r": "Орш. В-407"},
        }},
        "10:45:00": {"Физика": {
            "time_start": "10:45:00", "time_end": "12:15:00",
            "lector": {"a": "Иванов И. И.", "b": "Петров П. П.", "c": ""}, "type": {"ЛР": 1},
            "room": {"r1": "--каф. 919", "r2": "ГУК Б-339"},
        }},
    }},
    "12.01.2027": {"day": "Вт", "pairs": {
        "13:00:00": {"Математический анализ": {
            "time_start": "13:00:00", "time_end": "14:30:00", "lector": {"x": "Ибрагимов Данис Наилевич"},
            "type": {"Экзамен": 1}, "room": {"r": "ГУК Б-450"},
        }},
        "14:45:00": {"Математический анализ": {
            "time_start": "14:45:00", "time_end": "16:15:00", "lector": {"x": "Ибрагимов Данис Наилевич"},
            "type": {"Экзамен": 1}, "room": {"r": "ГУК Б-450"},
        }},
    }},
}


def test_parse_public_schedule_and_merge_exam():
    lessons = parse_public_schedule(PUBLIC_SAMPLE)
    assert len(lessons) == 3
    first, lab, exam = lessons
    assert first == {
        "date": "2026-11-09", "day_of_week": 0, "time_start": "09:00", "time_end": "10:30",
        "name": "История России", "lesson_type": "ПЗ", "room": "Орш. В-407",
        "teacher_name": "Озадовский Владислав Евгеньевич",
    }
    assert lab["teacher_name"] == "Иванов И. И., Петров П. П."
    assert lab["room"] == "каф. 919, ГУК Б-339"
    # сдвоенный экзамен — одно событие 13:00–16:15
    assert (exam["lesson_type"], exam["time_start"], exam["time_end"]) == ("ЭКЗАМЕН", "13:00", "16:15")


def test_group_url_uses_exact_name():
    # хэш от точного написания: регистр важен
    assert group_url("М1О-103Ап-26") != group_url("М1О-103АП-26")
    assert group_url("М8О-108БВ-26").endswith("15674d03f554a5b8a39e9c763b3483e3.json")


async def test_sync_prefers_public_json(maker, monkeypatch):
    import services.schedule_sync as sync
    from services.mai_parser import SemesterFetch

    async def public(name):
        return SemesterFetch(parse_public_schedule(PUBLIC_SAMPLE))

    async def html(name):
        raise AssertionError("страницы mai.ru не должны запрашиваться, если JSON доступен")

    monkeypatch.setattr(sync, "session_maker", maker)
    monkeypatch.setattr(sync, "fetch_public_schedule", public)
    monkeypatch.setattr(sync, "fetch_semester_schedule", html)
    result = await sync.sync_group_schedule(1)
    assert result.status == "updated" and result.lessons_count == 3


async def test_sync_falls_back_to_pages(maker, monkeypatch):
    import services.schedule_sync as sync
    from services.mai_parser import SemesterFetch

    async def public(name):
        return SemesterFetch([], status="site_unavailable")

    async def html(name):
        return SemesterFetch(parse_public_schedule(PUBLIC_SAMPLE)[:1])

    monkeypatch.setattr(sync, "session_maker", maker)
    monkeypatch.setattr(sync, "fetch_public_schedule", public)
    monkeypatch.setattr(sync, "fetch_semester_schedule", html)
    assert (await sync.sync_group_schedule(1)).lessons_count == 1


async def _add_exam(maker, days_ahead=10, lesson_type="ЭКЗАМЕН"):
    async with maker() as s:
        d = (date.today() + timedelta(days=days_ahead)).isoformat()
        s.add(Lesson(group_id=1, date=d, day_of_week=0, time_start="13:00", time_end="16:15",
                     name="Математика", lesson_type=lesson_type, room="ГУК Б-450", teacher_name="Ибрагимов Д. Н."))
        await s.commit()


async def test_exams_endpoint(client, maker):
    await _add_exam(maker, 10)
    await _add_exam(maker, -3)  # прошедший не показывается
    await _add_exam(maker, 5, "ПЗ")  # обычная пара не показывается
    exams = (await client.get("/api/exams/1")).json()
    assert [e["lesson_type"] for e in exams] == ["ЭКЗАМЕН"]


# ---------- удаление своей заявки ----------

async def _request(client, author=STUDENT_ID) -> int:
    r = await client.post("/api/help-requests", json=REQ, headers=auth(author, name="Автор"))
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_author_hides_open_request(client, maker, upload_dir):
    req_id = await _request(client)
    await client.post(f"/api/help-requests/{req_id}/attachments", files={"file": ("a.pdf", PDF)}, headers=auth(STUDENT_ID))

    assert (await client.delete(f"/api/help-requests/{req_id}", headers=auth(STAROSTA_ID))).status_code == 403
    r = await client.delete(f"/api/help-requests/{req_id}", headers=auth(STUDENT_ID))
    assert r.status_code == 200 and r.json()["final_status"] == "cancelled"

    assert (await client.get("/api/help-requests/my", headers=auth(STUDENT_ID))).json() == []
    assert (await client.get("/api/help-requests")).json() == []
    assert list(upload_dir.iterdir()) == []
    assert (await client.delete(f"/api/help-requests/{req_id}", headers=auth(STUDENT_ID))).status_code == 404


async def test_hidden_solved_request_keeps_rating(client):
    req_id = await _request(client)
    await client.post(f"/api/help-requests/{req_id}/take", json={"helper_name": "Помощник"}, headers=auth(STAROSTA_ID))
    await client.patch(f"/api/help-requests/{req_id}/status", json={"status": "closed"}, headers=auth(STUDENT_ID))
    r = await client.delete(f"/api/help-requests/{req_id}", headers=auth(STUDENT_ID))
    assert r.json()["final_status"] == "closed"
    rating = (await client.get("/api/help/rating")).json()
    assert rating["top"][0]["helped"] == 1


# ---------- вопрос «Помогли решить вопрос?» ----------

async def test_take_schedules_followup_and_bot_asks(client, maker, monkeypatch):
    from services import help_followup

    monkeypatch.setattr(config, "help_followup_hours", 6)
    req_id = await _request(client)
    await client.post(f"/api/help-requests/{req_id}/take", json={"helper_username": "helper"}, headers=auth(STAROSTA_ID))

    async with maker() as s:
        req = await s.get(HelpRequest, req_id)
        assert req.taken_at is not None
        assert timedelta(hours=5) < req.followup_at - utcnow() <= timedelta(hours=6)

    bot = make_bot()
    assert await help_followup.send_help_followups(bot, maker) == 0  # время ещё не пришло

    async with maker() as s:
        await s.execute(update(HelpRequest).values(followup_at=utcnow() - timedelta(minutes=1)))
        await s.commit()
    assert await help_followup.send_help_followups(bot, maker) == 1
    call = bot.send_message.call_args.kwargs
    assert call["chat_id"] == STUDENT_ID and "Удалось разобраться" in call["text"]
    buttons = [b.callback_data for row in call["reply_markup"].inline_keyboard for b in row if b.callback_data]
    assert buttons == [f"hf:yes:{req_id}", f"hf:no:{req_id}", f"hf:later:{req_id}"]
    # повторно не спрашивает
    assert await help_followup.send_help_followups(bot, maker) == 0


def _callback(user_id: int, data: str):
    from aiogram.types import CallbackQuery, Message

    cb = MagicMock(spec=CallbackQuery)
    cb.from_user = MagicMock(id=user_id, full_name="Тест")
    cb.data = data
    cb.answer = AsyncMock()
    cb.bot = make_bot()
    cb.message = MagicMock(spec=Message)
    cb.message.html_text = "вопрос"
    cb.message.edit_text = AsyncMock()
    return cb


@pytest.mark.parametrize("answer, status", [("yes", "closed"), ("no", "open"), ("later", "in_progress")])
async def test_followup_buttons(client, maker, answer, status):
    import handlers.help_request as hr

    req_id = await _request(client)
    await client.post(f"/api/help-requests/{req_id}/take", json={}, headers=auth(STAROSTA_ID))
    async with maker() as s:
        stranger = _callback(OTHER_STAROSTA_ID, f"hf:{answer}:{req_id}")
        await hr.answer_followup(stranger, s)
        assert stranger.answer.call_args.kwargs.get("show_alert")

        cb = _callback(STUDENT_ID, f"hf:{answer}:{req_id}")
        await hr.answer_followup(cb, s)
        cb.message.edit_text.assert_awaited()

    async with maker() as s:
        req = await s.get(HelpRequest, req_id)
        assert req.status == status
        if answer == "no":
            assert req.helper_id is None
        if answer == "later":
            assert req.followup_at > utcnow()
    if answer == "yes":
        assert (await client.get("/api/help/rating")).json()["top"][0]["helped"] == 1


# ---------- методички ----------

async def test_materials_flow(client, upload_dir):
    body = {"group_id": 1, "subject_id": 1, "title": "Методичка по матанализу", "description": "Главы 1–3"}
    assert (await client.post("/api/materials", json=body, headers=auth(STUDENT_ID))).status_code == 403
    assert (await client.post("/api/materials", json={**body, "subject_id": 2}, headers=auth(STAROSTA_ID))).status_code == 400
    assert (await client.post("/api/materials", json={**body, "title": "Херня какая-то пиздец"}, headers=auth(STAROSTA_ID))).status_code == 400

    m = (await client.post("/api/materials", json=body, headers=auth(STAROSTA_ID))).json()
    djvu = b"AT&TFORM" + b"\x00" * 64
    up = await client.post(f"/api/materials/{m['id']}/attachments", files={"file": ("Демидович.djvu", djvu)}, headers=auth(STAROSTA_ID))
    assert up.status_code == 200
    assert (await client.post(f"/api/materials/{m['id']}/attachments", files={"file": ("x.pdf", PDF)},
                              headers=auth(STUDENT_ID))).status_code == 403

    listed = (await client.get("/api/materials/1")).json()
    assert listed[0]["title"] == "Методичка по матанализу" and listed[0]["subject_name"] == "Математика"
    assert listed[0]["attachments"][0]["filename"] == "Демидович.djvu"
    assert (await client.get("/api/materials/1?subject_id=99")).json() == []

    assert (await client.delete(f"/api/materials/{m['id']}", headers=auth(STUDENT_ID))).status_code == 403
    assert (await client.delete(f"/api/materials/{m['id']}", headers=auth(STAROSTA_ID))).status_code == 200
    assert (await client.get("/api/materials/1")).json() == []
    assert list(upload_dir.iterdir()) == []


# ---------- статистика ----------

async def test_my_stats(client, maker):
    today = date.today()
    async with maker() as s:
        hws = [
            Homework(subject_id=1, text="в срок", deadline=(today + timedelta(days=3)).isoformat()),
            Homework(subject_id=1, text="поздно", deadline=(today - timedelta(days=5)).isoformat()),
            Homework(subject_id=1, text="просрочено", deadline=(today - timedelta(days=1)).isoformat()),
            Homework(subject_id=1, text="активно", deadline=(today + timedelta(days=7)).isoformat()),
            Homework(subject_id=1, text="без срока"),
        ]
        s.add_all(hws)
        await s.flush()
        s.add(HomeworkDone(homework_id=hws[0].id, telegram_id=STUDENT_ID))
        s.add(HomeworkDone(homework_id=hws[1].id, telegram_id=STUDENT_ID))  # отмечено сегодня, срок был 5 дней назад
        await s.commit()
    await _add_exam(maker, 20)

    stats = (await client.get("/api/me/stats", headers=auth(STUDENT_ID))).json()
    assert stats["homework_total"] == 5
    assert (stats["homework_done"], stats["homework_on_time"], stats["homework_late"]) == (2, 1, 1)
    assert (stats["homework_overdue"], stats["homework_active"]) == (1, 2)
    assert stats["productivity"] == 33  # 1 в срок из 3 (2 выполнено + 1 просрочено)
    assert stats["exams_left"] == 1 and stats["next_exam"]["name"] == "Математика"
    assert (await client.get("/api/me/stats")).status_code == 401


# ---------- команды бота ----------

def _message(user_id: int, text: str):
    msg = MagicMock()
    msg.from_user = MagicMock(id=user_id)
    msg.text = text
    msg.answer = AsyncMock()
    return msg


async def test_bot_today_and_tomorrow(maker):
    import handlers.user_commands as uc

    async with maker() as s:
        s.add(Lesson(group_id=1, date=date.today().isoformat(), day_of_week=0, time_start="10:45", time_end="12:15",
                     name="Математика", lesson_type="ЛК", room="ГУК Б-450", teacher_name="Ибрагимов Данис Наилевич"))
        await s.commit()
        msg = _message(STUDENT_ID, "/today")
        await uc.cmd_today(msg, s)
        text = msg.answer.call_args.args[0]
        assert "2️⃣ 10:45–12:15" in text and "Математика" in text and "Ибрагимов Д. Н." in text and "лекция" in text

        msg = _message(STUDENT_ID, "/tomorrow")
        await uc.cmd_tomorrow(msg, s)
        assert "Пар нет" in msg.answer.call_args.args[0]

        nogroup = _message(555, "/today")
        await uc.cmd_today(nogroup, s)
        assert "выбери группу" in nogroup.answer.call_args.args[0]


async def test_bot_deadlines_skip_done(maker):
    import handlers.user_commands as uc

    async with maker() as s:
        a = Homework(subject_id=1, text="Сделать №1", deadline=(date.today() + timedelta(days=1)).isoformat())
        b = Homework(subject_id=1, text="Уже сделано", deadline=None)
        s.add_all([a, b])
        await s.flush()
        s.add(HomeworkDone(homework_id=b.id, telegram_id=STUDENT_ID))
        await s.commit()
        msg = _message(STUDENT_ID, "/deadlines")
        await uc.cmd_deadlines(msg, s)
        text = msg.answer.call_args.args[0]
        assert "Сделать №1" in text and "завтра" in text and "Уже сделано" not in text


async def test_bot_exams_stats_help(maker):
    import handlers.user_commands as uc

    await _add_exam(maker, 10)
    async with maker() as s:
        msg = _message(STUDENT_ID, "/exams")
        await uc.cmd_exams(msg, s)
        assert "Математика" in msg.answer.call_args.args[0] and "через 10 дн." in msg.answer.call_args.args[0]

        msg = _message(STUDENT_ID, "/stats")
        await uc.cmd_stats(msg, s)
        assert "Ближайший экзамен" in msg.answer.call_args.args[0]

        student_help = _message(STUDENT_ID, "/help")
        await uc.cmd_help(student_help, s)
        assert "/today" in student_help.answer.call_args.args[0]
        assert "/set_role" not in student_help.answer.call_args.args[0]

        starosta_help = _message(STAROSTA_ID, "/help")
        await uc.cmd_help(starosta_help, s)
        assert "/set_role" in starosta_help.answer.call_args.args[0]
