"""Проверка подписи Telegram WebApp initData (задача 5.1).

Клиент передаёт initData в заголовке `Authorization: tma <initData>`.
Алгоритм (документация Telegram, «Validating data received via the Mini App»):
  1. из строки параметров убираем `hash`, остальные сортируем по ключу и склеиваем
     в строки `key=value` через перевод строки (data-check-string);
  2. secret = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN);
  3. hash = HMAC_SHA256(key=secret, msg=data-check-string) в hex, сравниваем безопасно;
  4. `auth_date` не старше AUTH_MAX_AGE секунд (защита от повторной отправки старых данных).
"""

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qsl, urlencode

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader

from config import config

logger = logging.getLogger(__name__)

AUTH_MAX_AGE = 24 * 60 * 60   # 24 часа
CLOCK_SKEW = 60               # допустимое расхождение часов, секунд

# auto_error=False: ошибки формируем сами (401 вместо 403), а в Swagger появляется кнопка Authorize
_auth_header = APIKeyHeader(
    name="Authorization",
    auto_error=False,
    description="Формат: tma <Telegram.WebApp.initData>",
)


@dataclass(frozen=True)
class TelegramUser:
    id: int
    username: Optional[str] = None
    first_name: str = ""
    last_name: Optional[str] = None

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p).strip() or "Студент МАИ"


def _secret_key(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()


def _signature(pairs: dict[str, str], bot_token: str) -> str:
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    return hmac.new(_secret_key(bot_token), data_check_string.encode(), hashlib.sha256).hexdigest()


def validate_init_data(
    init_data: str,
    bot_token: str,
    max_age: int = AUTH_MAX_AGE,
    now: Optional[float] = None,
) -> TelegramUser:
    """Возвращает пользователя из initData или бросает ValueError с причиной."""
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise ValueError("в initData нет hash")

    if not hmac.compare_digest(_signature(pairs, bot_token), received_hash):
        raise ValueError("подпись не совпадает")

    try:
        auth_date = int(pairs["auth_date"])
    except (KeyError, ValueError):
        raise ValueError("в initData нет корректного auth_date")
    current = time.time() if now is None else now
    if current - auth_date > max_age:
        raise ValueError("данные авторизации устарели")
    if auth_date - current > CLOCK_SKEW:
        raise ValueError("auth_date в будущем")

    try:
        user = json.loads(pairs["user"])
        return TelegramUser(
            id=int(user["id"]),
            username=user.get("username"),
            first_name=user.get("first_name") or "",
            last_name=user.get("last_name"),
        )
    except (KeyError, TypeError, ValueError):
        raise ValueError("в initData нет данных пользователя")


async def verify_telegram_auth(authorization: Optional[str] = Depends(_auth_header)) -> TelegramUser:
    """Зависимость FastAPI: возвращает проверенного пользователя Telegram или 401."""

    def unauthorized(detail: str) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "tma"},
        )

    if not authorization:
        raise unauthorized("Требуется авторизация Telegram (заголовок Authorization: tma <initData>)")

    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "tma" or not value.strip():
        raise unauthorized("Неверный формат заголовка Authorization, ожидается: tma <initData>")

    if not config.bot_token:
        logger.error("BOT_TOKEN не задан, проверить подпись initData невозможно.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Сервер не настроен для проверки авторизации",
        )

    try:
        return validate_init_data(value.strip(), config.bot_token)
    except ValueError as e:
        logger.info("Отклонён initData: %s", e)
        raise unauthorized(f"Недействительные данные авторизации: {e}")


async def optional_telegram_auth(
    authorization: Optional[str] = Depends(_auth_header),
) -> Optional[TelegramUser]:
    """Для эндпоинтов чтения: пользователь, если заголовок есть и подпись верна, иначе None.

    Ошибку не бросает: список заданий должен открываться и без авторизации,
    просто без личных отметок «Выполнено».
    """
    if not authorization or not config.bot_token:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "tma" or not value.strip():
        return None
    try:
        return validate_init_data(value.strip(), config.bot_token)
    except ValueError:
        return None


def sign_init_data(
    bot_token: str,
    user: dict,
    auth_date: Optional[int] = None,
    extra: Optional[dict] = None,
) -> str:
    """Собирает корректно подписанную строку initData (для тестов и ручной отладки через Swagger).

    Пример user: {"id": 123, "first_name": "Илья", "username": "ilya"}.
    """
    pairs = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
        **(extra or {}),
    }
    pairs["hash"] = _signature(pairs, bot_token)
    return urlencode(pairs)
