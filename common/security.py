import hashlib
import hmac
import os
import urllib.parse
from datetime import datetime, timezone
from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

# Фронтенд Джамаля будет передавать строку в заголовке Authorization: tma <initData>
X_TG_AUTH_HEADER = APIKeyHeader(name="Authorization", auto_error=False)

# Время жизни авторизации (например, 24 часа), чтобы старые данные не использовали повторно
VALID_DURATION_SECONDS = 86400

def verify_telegram_auth(token: str = Security(X_TG_AUTH_HEADER)) -> dict:
    """Проверка подлинности данных Telegram WebApp.
    
    Принимает заголовок формата 'tma <init_data_string>'.
    Возвращает словарь с данными пользователя, если проверка прошла.
    """
    if not token or not token.startswith("tma "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Отсутствует или неверен заголовок авторизации TMA",
        )
    
    # Отрезаем префикс "tma " и получаем чистую строку initData
    init_data = token[4:]
    
    try:
        parsed_data = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Некорректный формат initData",
        )
        
    if "hash" not in parsed_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="В данных отсутствует хэш подписи",
        )
        
    received_hash = parsed_data.pop("hash")
    
    # Шаг 1. Проверяем время (auth_date), чтобы запрос не был слишком старым
    if "auth_date" not in parsed_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="В данных отсутствует auth_date",
        )
        
    try:
        auth_date = int(parsed_data["auth_date"])
        now = datetime.now(timezone.utc).timestamp()
        if now - auth_date > VALID_DURATION_SECONDS:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Срок действия сессии Telegram истёк",
            )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неверный формат auth_date",
        )

    # Шаг 2. Математика Telegram (HMAC-SHA256)
    # Сортируем все ключи по алфавиту и собираем обратно в строку через \n
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed_data.items()))
    
    # Достаем наш секретный токен из .env
    bot_token = os.getenv("BOT_TOKEN", "")
    
    # Вычисляем секретный ключ: HMAC-SHA256("WebAppData", bot_token)
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    
    # Вычисляем финальный хэш от нашей data_check_string
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    
    # Шаг 3. Сравниваем хэши. Используем hmac.compare_digest для защиты от атак по времени
    if not hmac.compare_digest(calculated_hash, received_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ошибка валидации подписи: данные подделаны",
        )
        
    return parsed_data