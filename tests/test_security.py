import time

import pytest

from common.security import sign_init_data, validate_init_data
from tests.conftest import TEST_TOKEN, auth

USER = {"id": 42, "first_name": "Илья", "last_name": "Тестов", "username": "ilya"}


def test_valid_init_data():
    user = validate_init_data(sign_init_data(TEST_TOKEN, USER), TEST_TOKEN)
    assert user.id == 42
    assert user.username == "ilya"
    assert user.full_name == "Илья Тестов"


def test_wrong_token_rejected():
    with pytest.raises(ValueError, match="подпись"):
        validate_init_data(sign_init_data(TEST_TOKEN, USER), "999:OTHER")


def test_tampered_user_rejected():
    data = sign_init_data(TEST_TOKEN, USER)
    forged = data.replace("%22id%22%3A42", "%22id%22%3A1")  # подмена telegram_id
    assert forged != data
    with pytest.raises(ValueError, match="подпись"):
        validate_init_data(forged, TEST_TOKEN)


def test_missing_hash_rejected():
    data = sign_init_data(TEST_TOKEN, USER)
    no_hash = "&".join(p for p in data.split("&") if not p.startswith("hash="))
    with pytest.raises(ValueError, match="hash"):
        validate_init_data(no_hash, TEST_TOKEN)


def test_expired_rejected():
    old = int(time.time()) - 2 * 24 * 3600
    with pytest.raises(ValueError, match="устарели"):
        validate_init_data(sign_init_data(TEST_TOKEN, USER, auth_date=old), TEST_TOKEN)


def test_future_auth_date_rejected():
    future = int(time.time()) + 3600
    with pytest.raises(ValueError, match="будущем"):
        validate_init_data(sign_init_data(TEST_TOKEN, USER, auth_date=future), TEST_TOKEN)


def test_missing_user_rejected():
    from common.security import _signature
    from urllib.parse import urlencode

    pairs = {"auth_date": str(int(time.time()))}
    pairs["hash"] = _signature(pairs, TEST_TOKEN)
    with pytest.raises(ValueError, match="пользователя"):
        validate_init_data(urlencode(pairs), TEST_TOKEN)


pytestmark_async = pytest.mark.anyio


@pytest.mark.anyio
async def test_endpoint_requires_header(client):
    r = await client.post("/api/homework", json={"group_id": 1, "subject_id": 1, "text": "x"})
    assert r.status_code == 401


@pytest.mark.anyio
async def test_endpoint_rejects_wrong_scheme(client):
    r = await client.post(
        "/api/homework",
        json={"group_id": 1, "subject_id": 1, "text": "x"},
        headers={"Authorization": "Bearer abc"},
    )
    assert r.status_code == 401


@pytest.mark.anyio
async def test_endpoint_rejects_garbage_init_data(client):
    r = await client.post(
        "/api/homework",
        json={"group_id": 1, "subject_id": 1, "text": "x"},
        headers={"Authorization": "tma user=%7B%7D&auth_date=1"},
    )
    assert r.status_code == 401


@pytest.mark.anyio
async def test_endpoint_accepts_valid_header(client):
    h = auth(100)
    assert (await client.get("/api/user/100/group")).status_code == 401  # роль без подписи не отдаётся
    assert (await client.get("/api/user/100/group", headers=h)).status_code == 200
    r = await client.post("/api/homework", json={"group_id": 1, "subject_id": 1, "text": "ok"}, headers=h)
    assert r.status_code == 200
