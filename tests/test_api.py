import pytest
from fastapi import status
from common.security import verify_telegram_auth
from fastapi.exceptions import HTTPException

def test_verify_telegram_auth_missing_header():
    """Тест 1: Проверяем, что без заголовка выдаётся 401 ошибка."""
    with pytest.raises(HTTPException) as exc_info:
        verify_telegram_auth(token=None)
    assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert "Отсутствует или неверен заголовок" in exc_info.value.detail

def test_verify_telegram_auth_wrong_prefix():
    """Тест 2: Проверяем, что заголовок без префикса 'tma ' отклоняется."""
    with pytest.raises(HTTPException) as exc_info:
        verify_telegram_auth(token="bearer dangerous_token_123")
    assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED

def test_verify_telegram_auth_missing_hash():
    """Тест 3: Проверяем, что если в строке нет хэша, запрос отклоняется."""
    # Передаём строку без параметра &hash=
    bad_init_data = "tma user=%7B%22id%22%3A123%7D&auth_date=1792946400"
    with pytest.raises(HTTPException) as exc_info:
        verify_telegram_auth(token=bad_init_data)
    assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert "отсутствует хэш" in exc_info.value.detail.lower()

def test_verify_telegram_auth_expired_session():
    """Тест 4: Проверяем защиту от старых запросов (auth_date из прошлого)."""
    # auth_date = 1000000000 (это давным-давно прошлый век)
    expired_init_data = "tma user=%7B%22id%22%3A123%7D&auth_date=1000000000&hash=fakehash"
    with pytest.raises(HTTPException) as exc_info:
        verify_telegram_auth(token=expired_init_data)
    assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert "истёк" in exc_info.value.detail.lower()
