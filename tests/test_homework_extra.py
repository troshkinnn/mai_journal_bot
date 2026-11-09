"""Личные отметки «Выполнено», файлы к заданиям и закрытые эндпоинты чтения."""

import pytest
from sqlalchemy import select

from config import config
from db.models import HomeworkAttachment, HomeworkDone
from tests.conftest import OTHER_STAROSTA_ID, OWNER_ID, STAROSTA_ID, STUDENT_ID, auth

pytestmark = pytest.mark.anyio

HW = {"group_id": 1, "subject_id": 1, "text": "Решить №1-5", "deadline": "2026-11-20"}

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"0" * 64


@pytest.fixture(autouse=True)
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "upload_dir", str(tmp_path / "uploads"))
    return tmp_path / "uploads"


async def _hw(client) -> int:
    r = await client.post("/api/homework", json=HW, headers=auth(STAROSTA_ID))
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def _upload(client, hw_id, data=PNG, name="photo.png", user=STAROSTA_ID):
    return await client.post(
        f"/api/homework/{hw_id}/attachments",
        files={"file": (name, data, "application/octet-stream")},
        headers=auth(user),
    )


# ---------- личная отметка «Выполнено» ----------

async def test_done_is_personal(client):
    hw_id = await _hw(client)

    r = await client.post(f"/api/homework/{hw_id}/done", headers=auth(STUDENT_ID))
    assert r.status_code == 200 and r.json()["done"] is True
    # повторная отметка не ошибка и не создаёт дубль
    assert (await client.post(f"/api/homework/{hw_id}/done", headers=auth(STUDENT_ID))).status_code == 200

    mine = (await client.get("/api/homework/1", headers=auth(STUDENT_ID))).json()
    others = (await client.get("/api/homework/1", headers=auth(STAROSTA_ID))).json()
    anonymous = (await client.get("/api/homework/1")).json()
    assert mine[0]["done"] is True
    assert others[0]["done"] is False  # у старосты задание осталось
    assert anonymous[0]["done"] is False

    r = await client.delete(f"/api/homework/{hw_id}/done", headers=auth(STUDENT_ID))
    assert r.status_code == 200 and r.json()["done"] is False
    assert (await client.get("/api/homework/1", headers=auth(STUDENT_ID))).json()[0]["done"] is False


async def test_done_requires_auth_and_own_group(client):
    hw_id = await _hw(client)
    assert (await client.post(f"/api/homework/{hw_id}/done")).status_code == 401
    assert (await client.post(f"/api/homework/{hw_id}/done", headers=auth(OTHER_STAROSTA_ID))).status_code == 403
    assert (await client.post(f"/api/homework/{hw_id}/done", headers=auth(555))).status_code == 403
    assert (await client.post(f"/api/homework/{hw_id}/done", headers=auth(OWNER_ID))).status_code == 200
    assert (await client.post("/api/homework/999/done", headers=auth(STUDENT_ID))).status_code == 404


async def test_expired_signature_on_read_is_ignored(client):
    hw_id = await _hw(client)
    await client.post(f"/api/homework/{hw_id}/done", headers=auth(STUDENT_ID))
    r = await client.get("/api/homework/1", headers=auth(STUDENT_ID, auth_date=1))
    assert r.status_code == 200 and r.json()[0]["done"] is False


async def test_delete_homework_removes_marks_and_files(client, maker, upload_dir):
    hw_id = await _hw(client)
    await client.post(f"/api/homework/{hw_id}/done", headers=auth(STUDENT_ID))
    assert (await _upload(client, hw_id)).status_code == 200
    assert len(list(upload_dir.iterdir())) == 1

    assert (await client.delete(f"/api/homework/{hw_id}", headers=auth(STAROSTA_ID))).status_code == 200
    assert list(upload_dir.iterdir()) == []
    async with maker() as s:
        assert (await s.execute(select(HomeworkDone))).first() is None
        assert (await s.execute(select(HomeworkAttachment))).first() is None


# ---------- файлы ----------

@pytest.mark.parametrize("data, name, mime", [
    (PNG, "photo.png", "image/png"),
    (JPG, "scan.jpeg", "image/jpeg"),
    (PDF, "Методичка.pdf", "application/pdf"),
])
async def test_upload_and_download(client, data, name, mime):
    hw_id = await _hw(client)
    r = await _upload(client, hw_id, data, name)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["content_type"] == mime and body["size"] == len(data)

    listed = (await client.get("/api/homework/1")).json()[0]["attachments"]
    assert [a["id"] for a in listed] == [body["id"]]

    file = await client.get(body["url"])  # без заголовка авторизации
    assert file.status_code == 200
    assert file.content == data
    assert file.headers["content-type"].startswith(mime)
    assert file.headers["x-content-type-options"] == "nosniff"
    assert file.headers["content-disposition"].startswith("inline")


async def test_upload_type_is_detected_by_content(client):
    hw_id = await _hw(client)
    # html под видом картинки отклоняется
    r = await _upload(client, hw_id, b"<html><script>alert(1)</script>", "evil.png")
    assert r.status_code == 415
    # неразрешённое расширение отклоняется, даже если внутри картинка
    r = await _upload(client, hw_id, PNG, "photo.exe")
    assert r.status_code == 415
    # путь в имени файла отбрасывается
    r = await _upload(client, hw_id, PNG, "../../etc/passwd.png")
    assert r.status_code == 200 and r.json()["filename"] == "passwd.png"


async def test_upload_limits(client, monkeypatch):
    from services import attachments as att

    hw_id = await _hw(client)
    assert (await _upload(client, hw_id, b"")).status_code == 400

    monkeypatch.setattr(att, "MAX_SIZE_PRIVILEGED", 100)
    monkeypatch.setattr(att, "CHUNK", 16)  # проверяем, что лимит работает и при потоковой записи
    assert (await _upload(client, hw_id, PNG + b"\x00" * 100)).status_code == 413

    monkeypatch.setattr(att, "MAX_ATTACHMENTS_PER_ITEM", 2)
    assert (await _upload(client, hw_id)).status_code == 200
    assert (await _upload(client, hw_id)).status_code == 200
    assert (await _upload(client, hw_id)).status_code == 400


async def test_upload_and_delete_permissions(client, upload_dir):
    hw_id = await _hw(client)
    assert (await client.post(f"/api/homework/{hw_id}/attachments", files={"file": ("a.png", PNG)})).status_code == 401
    assert (await _upload(client, hw_id, user=STUDENT_ID)).status_code == 403
    assert (await _upload(client, hw_id, user=OTHER_STAROSTA_ID)).status_code == 403
    assert (await _upload(client, 999)).status_code == 404

    att_id = (await _upload(client, hw_id)).json()["id"]
    assert (await client.delete(f"/api/attachments/{att_id}", headers=auth(STUDENT_ID))).status_code == 403
    assert (await client.delete(f"/api/attachments/{att_id}", headers=auth(STAROSTA_ID))).status_code == 200
    assert (await client.delete(f"/api/attachments/{att_id}", headers=auth(STAROSTA_ID))).status_code == 404
    assert list(upload_dir.iterdir()) == []


async def test_download_unknown_or_traversal(client):
    assert (await client.get("/api/attachments/nope.png")).status_code == 404
    assert (await client.get("/api/attachments/..%2F..%2Fconfig.py")).status_code == 404


# ---------- мои заявки ----------

async def test_my_requests_require_signature(client):
    req = {"course": 1, "subject_id": 1, "topic": "Т", "description": "О"}
    await client.post("/api/help-requests", json=req, headers=auth(STUDENT_ID))

    assert (await client.get("/api/help-requests/my")).status_code == 401
    assert (await client.get(f"/api/help-requests/my?user_id={STUDENT_ID}", headers=auth(STAROSTA_ID))).status_code == 403
    mine = await client.get("/api/help-requests/my", headers=auth(STUDENT_ID))
    assert mine.status_code == 200 and len(mine.json()) == 1
    assert (await client.get("/api/help-requests/my", headers=auth(STAROSTA_ID))).json() == []
