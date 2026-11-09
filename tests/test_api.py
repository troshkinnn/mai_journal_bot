import pytest
from sqlalchemy import select

from db.models import HelpRequest, Homework, Student
from tests.conftest import OTHER_STAROSTA_ID, OWNER_ID, STAROSTA_ID, STUDENT_ID, auth

pytestmark = pytest.mark.anyio

HW = {"group_id": 1, "subject_id": 1, "text": "Решить №1-5", "deadline": "2026-11-01"}


# ---------- домашние задания ----------

async def test_starosta_creates_homework(client):
    r = await client.post("/api/homework", json=HW, headers=auth(STAROSTA_ID))
    assert r.status_code == 200
    body = r.json()
    assert body["subject_name"] == "Математика"
    assert body["deadline"] == "2026-11-01"
    assert body["text"] == "Решить №1-5"

    listed = (await client.get("/api/homework/1")).json()
    assert [h["id"] for h in listed] == [body["id"]]


async def test_student_cannot_create_homework(client):
    r = await client.post("/api/homework", json=HW, headers=auth(STUDENT_ID))
    assert r.status_code == 403


async def test_foreign_starosta_cannot_create_homework(client):
    r = await client.post("/api/homework", json=HW, headers=auth(OTHER_STAROSTA_ID))
    assert r.status_code == 403


async def test_owner_can_create_homework_in_any_group(client):
    r = await client.post("/api/homework", json=HW, headers=auth(OWNER_ID))
    assert r.status_code == 200


@pytest.mark.parametrize(
    "patch, code",
    [
        ({"deadline": "01.11.2026"}, 400),
        ({"deadline": "2026-13-45"}, 400),
        ({"text": "   "}, 400),
        ({"text": "x" * 2001}, 400),
        ({"subject_id": 999}, 404),
        ({"subject_id": 2}, 400),  # предмет чужой группы
    ],
)
async def test_homework_validation(client, patch, code):
    r = await client.post("/api/homework", json={**HW, **patch}, headers=auth(STAROSTA_ID))
    assert r.status_code == code


async def test_homework_without_deadline(client):
    r = await client.post("/api/homework", json={**HW, "deadline": None}, headers=auth(STAROSTA_ID))
    assert r.status_code == 200
    assert r.json()["deadline"] is None


async def test_delete_homework_permissions(client):
    hw_id = (await client.post("/api/homework", json=HW, headers=auth(STAROSTA_ID))).json()["id"]

    assert (await client.delete(f"/api/homework/{hw_id}")).status_code == 401
    assert (await client.delete(f"/api/homework/{hw_id}", headers=auth(STUDENT_ID))).status_code == 403
    assert (await client.delete(f"/api/homework/{hw_id}", headers=auth(OTHER_STAROSTA_ID))).status_code == 403
    assert (await client.delete(f"/api/homework/{hw_id}", headers=auth(STAROSTA_ID))).status_code == 200
    assert (await client.delete(f"/api/homework/{hw_id}", headers=auth(STAROSTA_ID))).status_code == 404
    assert (await client.get("/api/homework/1")).json() == []


# ---------- группа и роль пользователя ----------

async def test_user_group_exposes_role(client):
    starosta = (await client.get(f"/api/user/{STAROSTA_ID}/group", headers=auth(STAROSTA_ID))).json()
    student = (await client.get(f"/api/user/{STUDENT_ID}/group", headers=auth(STUDENT_ID))).json()
    nobody = (await client.get("/api/user/555/group", headers=auth(555))).json()
    assert starosta["can_manage_homework"] is True and starosta["role"] == "starosta"
    assert student["can_manage_homework"] is False
    assert nobody["has_group"] is False and nobody["can_manage_homework"] is False


async def test_user_group_requires_own_signature(client):
    assert (await client.get(f"/api/user/{STAROSTA_ID}/group")).status_code == 401
    assert (await client.get(f"/api/user/{STAROSTA_ID}/group", headers=auth(STUDENT_ID))).status_code == 403
    # основатель может посмотреть любого
    r = await client.get(f"/api/user/{STAROSTA_ID}/group", headers=auth(OWNER_ID))
    assert r.status_code == 200 and r.json()["role"] == "starosta"


async def test_select_group_uses_signed_id(client, maker):
    h = auth(777, name="Новичок", username="new")
    r = await client.post("/api/user/select-group", json={"group_id": 1}, headers=h)
    assert r.status_code == 200
    async with maker() as s:
        st = (await s.execute(select(Student).where(Student.telegram_id == 777))).scalar_one()
        assert st.group_id == 1 and st.username == "new"


async def test_select_group_cannot_spoof_telegram_id(client):
    r = await client.post(
        "/api/user/select-group",
        json={"telegram_id": STAROSTA_ID, "group_id": 2},
        headers=auth(777),
    )
    assert r.status_code == 403


async def test_select_group_requires_auth(client):
    r = await client.post("/api/user/select-group", json={"telegram_id": 1, "group_id": 1})
    assert r.status_code == 401


# ---------- заявки взаимопомощи ----------

REQ = {"course": 1, "subject_id": 1, "topic": "Интегралы", "description": "Не понимаю замену переменной"}


async def _create_request(client, user_id=STUDENT_ID, **extra):
    r = await client.post("/api/help-requests", json={**REQ, **extra}, headers=auth(user_id, name="Автор"))
    assert r.status_code == 200, r.text
    return r.json()


async def test_create_request_uses_signed_author(client):
    body = await _create_request(client)
    assert body["author_id"] == STUDENT_ID
    assert body["author_name"] == "Автор"
    assert body["status"] == "open"


async def test_create_request_cannot_spoof_author(client):
    r = await client.post(
        "/api/help-requests", json={**REQ, "author_id": STAROSTA_ID}, headers=auth(STUDENT_ID)
    )
    assert r.status_code == 403


async def test_create_request_requires_auth_and_subject(client):
    assert (await client.post("/api/help-requests", json=REQ)).status_code == 401
    r = await client.post("/api/help-requests", json={**REQ, "subject_id": 999}, headers=auth(STUDENT_ID))
    assert r.status_code == 404


async def test_take_request_flow(client, maker):
    req = await _create_request(client)

    own = await client.post(f"/api/help-requests/{req['id']}/take", json={}, headers=auth(STUDENT_ID))
    assert own.status_code == 400  # на свою заявку откликнуться нельзя

    spoof = await client.post(
        f"/api/help-requests/{req['id']}/take", json={"helper_id": 1}, headers=auth(STAROSTA_ID)
    )
    assert spoof.status_code == 403

    ok = await client.post(f"/api/help-requests/{req['id']}/take", json={}, headers=auth(STAROSTA_ID))
    assert ok.status_code == 200
    assert ok.json()["author_id"] == STUDENT_ID

    async with maker() as s:
        row = (await s.execute(select(HelpRequest))).scalar_one()
        assert row.status == "in_progress" and row.helper_id == STAROSTA_ID

    again = await client.post(f"/api/help-requests/{req['id']}/take", json={}, headers=auth(OWNER_ID))
    assert again.status_code == 409  # заявка уже взята

    assert (await client.get("/api/help-requests")).json() == []  # из ленты пропала


async def test_status_only_author(client):
    req = await _create_request(client)
    url = f"/api/help-requests/{req['id']}/status"
    assert (await client.patch(url, json={"status": "closed"})).status_code == 401
    assert (await client.patch(url, json={"status": "closed"}, headers=auth(STAROSTA_ID))).status_code == 403
    assert (await client.patch(url, json={"status": "closed", "user_id": 1}, headers=auth(STUDENT_ID))).status_code == 403
    ok = await client.patch(url, json={"status": "closed"}, headers=auth(STUDENT_ID))
    assert ok.status_code == 200 and ok.json()["new_status"] == "closed"


async def test_status_transitions(client, maker):
    req = await _create_request(client)
    url = f"/api/help-requests/{req['id']}/status"
    author = auth(STUDENT_ID)

    # open -> open не разрешено
    assert (await client.patch(url, json={"status": "open"}, headers=author)).status_code == 409

    # in_progress -> open: возврат в поиск, помощник сбрасывается
    await client.post(f"/api/help-requests/{req['id']}/take", json={}, headers=auth(STAROSTA_ID))
    back = await client.patch(url, json={"status": "open"}, headers=author)
    assert back.status_code == 200
    async with maker() as s:
        row = (await s.execute(select(HelpRequest))).scalar_one()
        assert row.status == "open" and row.helper_id is None
    assert len((await client.get("/api/help-requests")).json()) == 1

    # open -> cancelled, дальше менять нельзя
    assert (await client.patch(url, json={"status": "cancelled"}, headers=author)).status_code == 200
    assert (await client.patch(url, json={"status": "open"}, headers=author)).status_code == 409
    assert (await client.patch(url, json={"status": "closed"}, headers=author)).status_code == 409


async def test_status_invalid_values_and_missing(client):
    req = await _create_request(client)
    url = f"/api/help-requests/{req['id']}/status"
    assert (await client.patch(url, json={"status": "removed"}, headers=auth(STUDENT_ID))).status_code == 400
    assert (await client.patch(url, json={"status": "in_progress"}, headers=auth(STUDENT_ID))).status_code == 400
    assert (await client.patch(url, json={"status": "bogus"}, headers=auth(STUDENT_ID))).status_code == 400
    assert (await client.patch("/api/help-requests/999/status", json={"status": "closed"}, headers=auth(STUDENT_ID))).status_code == 404


async def test_removed_request_is_frozen(client, maker):
    req = await _create_request(client)
    async with maker() as s:
        row = (await s.execute(select(HelpRequest))).scalar_one()
        row.status = "removed"  # как будто скрыл модератор
        await s.commit()

    url = f"/api/help-requests/{req['id']}/status"
    assert (await client.patch(url, json={"status": "open"}, headers=auth(STUDENT_ID))).status_code == 403
    take = await client.post(f"/api/help-requests/{req['id']}/take", json={}, headers=auth(STAROSTA_ID))
    assert take.status_code == 409
    assert (await client.get("/api/help-requests")).json() == []


# ---------- служебные эндпоинты ----------

async def test_sync_catalog_owner_only(client, monkeypatch):
    from api import routes

    async def fake_catalog():
        return 5

    monkeypatch.setattr(routes, "sync_mai_groups_catalog", fake_catalog)
    assert (await client.post("/api/groups/sync-catalog")).status_code == 401
    assert (await client.post("/api/groups/sync-catalog", headers=auth(STUDENT_ID))).status_code == 403
    ok = await client.post("/api/groups/sync-catalog", headers=auth(OWNER_ID))
    assert ok.status_code == 200 and ok.json()["total_found"] == 5


async def test_schedule_sync_cooldown(client):
    from api import routes

    routes._last_sync.clear()
    assert (await client.post("/api/schedule/sync/1")).status_code == 401
    assert (await client.post("/api/schedule/sync/1", headers=auth(STUDENT_ID))).status_code == 200
    assert (await client.post("/api/schedule/sync/1", headers=auth(STUDENT_ID))).status_code == 429
    assert (await client.post("/api/schedule/sync/2", headers=auth(STUDENT_ID))).status_code == 200
