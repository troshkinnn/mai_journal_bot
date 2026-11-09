"""Роли по Telegram ID, рейтинг помощников, файлы к заявкам, цензура."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from common.censorship import find_profanity
from config import config
from db.models import HelpRequest, Student
from tests.conftest import OTHER_STAROSTA_ID, OWNER_ID, STAROSTA_ID, STUDENT_ID, auth

pytestmark = pytest.mark.anyio

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
REQ = {"course": 1, "subject_id": 1, "topic": "Интегралы", "description": "Не понимаю замену переменной"}


@pytest.fixture(autouse=True)
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "upload_dir", str(tmp_path / "uploads"))
    return tmp_path / "uploads"


async def _request(client, author=STUDENT_ID, **extra) -> int:
    r = await client.post("/api/help-requests", json={**REQ, **extra}, headers=auth(author, name="Автор"))
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------- цензура ----------

@pytest.mark.parametrize("word", [
    "хуй", "нахуй", "пиздец", "блядь", "бля", "заебал", "уебок", "ебаный", "мудак", "пидор",
    "сука", "xуй", "хууууй", "3аебал", "долбоёб", "шлюха", "гондон",
])
def test_profanity_detected(word):
    assert find_profanity(f"Помогите, тут {word} какой-то") == word


@pytest.mark.parametrize("text", [
    "Мне себе надо небо нарисовать", "Цена 100 рубля и хлеба", "употреблять оскорблять",
    "страховка застрахуйте хулиган хутор", "мудрый мандарин мандат сукно", "педагог учебник ребята",
    "ebay suka", "Подъезд, объем, съесть, разъезд, победа, дебаты", "Решить задачи 1–5 к пятнице",
])
def test_profanity_no_false_positives(text):
    assert find_profanity(text) is None


async def test_profanity_rejected_in_requests_and_homework(client):
    r = await client.post("/api/help-requests", json={**REQ, "topic": "Блять, интегралы"}, headers=auth(STUDENT_ID))
    assert r.status_code == 400 and "нецензур" in r.json()["detail"]
    r = await client.post(
        "/api/homework", json={"group_id": 1, "subject_id": 1, "text": "Сдать эту хуйню"}, headers=auth(STAROSTA_ID)
    )
    assert r.status_code == 400
    r = await client.post("/api/groups/find-or-create", json={"name": "ПИЗДА-1"}, headers=auth(STUDENT_ID))
    assert r.status_code == 400


# ---------- рейтинг помощников и данные помощника ----------

async def test_helper_rating_counts_solved_requests(client):
    first = await _request(client)
    second = await _request(client)
    third = await _request(client, author=STAROSTA_ID)

    helper = auth(OTHER_STAROSTA_ID, name="Помощник", username="helper")
    for req_id in (first, second):
        assert (await client.post(f"/api/help-requests/{req_id}/take", json={}, headers=helper)).status_code == 200
    assert (await client.post(f"/api/help-requests/{third}/take", json={}, headers=auth(STUDENT_ID, name="Студент"))).status_code == 200

    # автор видит, кто помогает, чтобы написать ему
    mine = (await client.get("/api/help-requests/my", headers=auth(STUDENT_ID))).json()
    assert {m["helper_username"] for m in mine} == {"helper"}
    # в общей ленте данных помощника нет
    assert all(r.get("helper_id") is None for r in (await client.get("/api/help-requests")).json())

    # решён: +1 помощнику; отмена и возврат в поиск рейтинг не дают
    await client.patch(f"/api/help-requests/{first}/status", json={"status": "closed"}, headers=auth(STUDENT_ID))
    await client.patch(f"/api/help-requests/{second}/status", json={"status": "cancelled"}, headers=auth(STUDENT_ID))
    await client.patch(f"/api/help-requests/{third}/status", json={"status": "closed"}, headers=auth(STAROSTA_ID))

    rating = (await client.get("/api/help/rating", headers=auth(STUDENT_ID))).json()
    assert [(i["name"], i["helped"]) for i in rating["top"]] == [("Помощник", 1), ("Студент", 1)]
    assert rating["me"]["is_me"] and rating["me"]["helped"] == 1

    nobody = (await client.get("/api/help/rating", headers=auth(555, name="Новичок"))).json()
    assert nobody["me"]["helped"] == 0 and nobody["me"]["place"] == 3
    assert (await client.get("/api/help/rating")).json()["me"] is None


async def test_reopen_resets_helper(client, maker):
    req_id = await _request(client)
    await client.post(f"/api/help-requests/{req_id}/take", json={"helper_username": "helper"}, headers=auth(STAROSTA_ID))
    await client.patch(f"/api/help-requests/{req_id}/status", json={"status": "open"}, headers=auth(STUDENT_ID))
    async with maker() as s:
        row = await s.get(HelpRequest, req_id)
        assert row.helper_id is None and row.helper_name is None and row.helper_username is None


# ---------- файлы к заявкам ----------

async def _upload_help(client, req_id, user, data=PNG, name="task.png"):
    return await client.post(
        f"/api/help-requests/{req_id}/attachments", files={"file": (name, data)}, headers=auth(user)
    )


async def test_help_attachments_author_only_and_listed(client, upload_dir):
    req_id = await _request(client)
    assert (await _upload_help(client, req_id, STAROSTA_ID)).status_code == 403
    r = await _upload_help(client, req_id, STUDENT_ID)
    assert r.status_code == 200
    att_id = r.json()["id"]

    feed = (await client.get("/api/help-requests")).json()
    assert feed[0]["attachments"][0]["id"] == att_id

    assert (await client.delete(f"/api/attachments/{att_id}", headers=auth(STAROSTA_ID))).status_code == 403
    assert (await client.delete(f"/api/attachments/{att_id}", headers=auth(STUDENT_ID))).status_code == 200
    assert list(upload_dir.iterdir()) == []


async def test_upload_limit_depends_on_role(client, monkeypatch):
    from services import attachments as att

    monkeypatch.setattr(att, "MAX_SIZE_REGULAR", 100)
    monkeypatch.setattr(att, "MAX_SIZE_PRIVILEGED", 1000)
    big = PNG + b"\x00" * 300

    student_req = await _request(client)
    r = await _upload_help(client, student_req, STUDENT_ID, big)
    assert r.status_code == 413

    starosta_req = await _request(client, author=STAROSTA_ID)
    assert (await _upload_help(client, starosta_req, STAROSTA_ID, big)).status_code == 200


async def test_more_file_formats(client):
    req_id = await _request(client)
    docx = b"PK\x03\x04" + b"\x00" * 64
    txt = "Условие задачи: найти предел".encode("utf-8")
    r = await _upload_help(client, req_id, STUDENT_ID, docx, "Методичка.docx")
    assert r.status_code == 200 and r.json()["content_type"].endswith("wordprocessingml.document")
    r_txt = await _upload_help(client, req_id, STUDENT_ID, txt, "условие.txt")
    assert r_txt.status_code == 200
    # docx и txt только скачиваются, не открываются в браузере
    download = await client.get(r.json()["url"])
    assert download.headers["content-disposition"].startswith("attachment")
    # docx-расширение с не-zip содержимым отклоняется
    assert (await _upload_help(client, req_id, STUDENT_ID, b"MZ\x90\x00", "virus.docx")).status_code == 415


# ---------- роли ----------

async def test_user_group_reports_role_permissions(client):
    starosta = (await client.get(f"/api/user/{STAROSTA_ID}/group", headers=auth(STAROSTA_ID))).json()
    student = (await client.get(f"/api/user/{STUDENT_ID}/group", headers=auth(STUDENT_ID))).json()
    assert starosta["assignable_roles"] == ["student", "zam_starosty"]
    assert starosta["max_upload_mb"] == 100
    assert student["assignable_roles"] == [] and student["max_upload_mb"] == 10


async def test_starosta_appoints_deputy_by_telegram_id(client, maker):
    new_user = 777  # ещё ни разу не открывал бота
    r = await client.post("/api/roles", json={"telegram_id": new_user, "group_id": 1, "role": "zam_starosty"},
                          headers=auth(STAROSTA_ID))
    assert r.status_code == 200 and r.json()["role"] == "zam_starosty"

    # у назначенного сразу появился интерфейс добавления ДЗ
    info = (await client.get(f"/api/user/{new_user}/group", headers=auth(new_user))).json()
    assert info["can_manage_homework"] is True and info["group_id"] == 1
    hw = await client.post("/api/homework", json={"group_id": 1, "subject_id": 1, "text": "ДЗ"}, headers=auth(new_user))
    assert hw.status_code == 200

    members = (await client.get("/api/groups/1/members", headers=auth(STAROSTA_ID))).json()
    assert [m["role"] for m in members][:1] == ["starosta"]
    assert any(m["telegram_id"] == new_user for m in members)


@pytest.mark.parametrize("actor, body, code", [
    (STUDENT_ID, {"telegram_id": 777, "group_id": 1, "role": "zam_starosty"}, 403),        # студент не назначает
    (STAROSTA_ID, {"telegram_id": 777, "group_id": 1, "role": "starosta"}, 403),           # староста не делает старост
    (STAROSTA_ID, {"telegram_id": 777, "group_id": 2, "role": "zam_starosty"}, 403),       # чужая группа
    (STAROSTA_ID, {"telegram_id": OTHER_STAROSTA_ID, "group_id": 1, "role": "student"}, 403),  # человек из другой группы
    (STAROSTA_ID, {"telegram_id": STAROSTA_ID, "group_id": 1, "role": "student"}, 400),    # себе
    (STAROSTA_ID, {"telegram_id": 777, "group_id": 1, "role": "boss"}, 400),
    (OWNER_ID, {"telegram_id": 777, "group_id": 99, "role": "starosta"}, 404),
])
async def test_role_rules(client, actor, body, code):
    assert (await client.post("/api/roles", json=body, headers=auth(actor))).status_code == code


async def test_owner_moves_user_between_groups(client):
    r = await client.post("/api/roles", json={"telegram_id": OTHER_STAROSTA_ID, "group_id": 1, "role": "curator"},
                          headers=auth(OWNER_ID))
    assert r.status_code == 200
    info = (await client.get(f"/api/user/{OTHER_STAROSTA_ID}/group", headers=auth(OTHER_STAROSTA_ID))).json()
    assert info["group_id"] == 1 and info["role"] == "curator"
    assert info["assignable_roles"] == ["student", "zam_starosty", "starosta"]


async def test_changing_group_drops_representative_role(client, maker):
    assert (await client.post("/api/user/select-group", json={"group_id": 2}, headers=auth(STAROSTA_ID))).status_code == 200
    info = (await client.get(f"/api/user/{STAROSTA_ID}/group", headers=auth(STAROSTA_ID))).json()
    assert info["role"] == "student" and info["can_manage_homework"] is False
    r = await client.post("/api/homework", json={"group_id": 2, "subject_id": 2, "text": "x"}, headers=auth(STAROSTA_ID))
    assert r.status_code == 403


async def test_members_list_requires_rights(client):
    assert (await client.get("/api/groups/1/members", headers=auth(STUDENT_ID))).status_code == 403
    assert (await client.get("/api/groups/1/members")).status_code == 401


# ---------- команды бота ----------

def _message(user_id: int, text: str):
    msg = MagicMock()
    msg.from_user.id = user_id
    msg.text = text
    msg.answer = AsyncMock()
    msg.bot = MagicMock()
    msg.bot.send_message = AsyncMock()
    return msg


async def test_bot_set_role_new_format(maker):
    from handlers import admin

    async with maker() as s:
        msg = _message(OWNER_ID, "/set_role 888 староста М8О-108БВ-26")
        await admin.set_role(msg, s)
        assert "староста" in msg.answer.call_args.args[0]
        msg.bot.send_message.assert_awaited()  # назначенному пришло уведомление
        st = (await s.execute(select(Student).where(Student.telegram_id == 888))).scalar_one()
        assert st.role == "starosta" and st.group_id == 1

        # староста назначает зама в своей группе без указания группы
        msg = _message(STAROSTA_ID, "/set_role 889 зам")
        await admin.set_role(msg, s)
        st = (await s.execute(select(Student).where(Student.telegram_id == 889))).scalar_one()
        assert st.role == "zam_starosty" and st.group_id == 1

        # старый формат тоже работает
        msg = _message(OWNER_ID, "/set_role 890 | 2 | curator")
        await admin.set_role(msg, s)
        st = (await s.execute(select(Student).where(Student.telegram_id == 890))).scalar_one()
        assert st.role == "curator" and st.group_id == 2


async def test_bot_set_role_errors_and_silence(maker):
    from handlers import admin

    async with maker() as s:
        silent = _message(STUDENT_ID, "/set_role 888 староста")
        await admin.set_role(silent, s)
        silent.answer.assert_not_awaited()  # обычному студенту команда не отвечает

        bad = _message(OWNER_ID, "/set_role @someone староста")
        await admin.set_role(bad, s)
        assert "/myid" in bad.answer.call_args.args[0]

        forbidden = _message(STAROSTA_ID, "/set_role 888 куратор")
        await admin.set_role(forbidden, s)
        assert "⛔" in forbidden.answer.call_args.args[0]


async def test_bot_myid(maker):
    from handlers import admin

    msg = _message(12345, "/myid")
    await admin.my_id(msg)
    assert "12345" in msg.answer.call_args.args[0]
