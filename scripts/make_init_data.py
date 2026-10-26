"""Генерирует заголовок Authorization для проверки защищённых эндпоинтов вручную.

Запуск из корня проекта:
    python -m scripts.make_init_data 1235060630 --username ilya --name Илья

Скопируй строку целиком в Swagger (кнопка Authorize) или в curl:
    curl -H "Authorization: tma ..." http://localhost:8000/api/...
BOT_TOKEN берётся из .env.
"""

import argparse

from common.security import sign_init_data
from config import config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("user_id", type=int, help="Telegram ID пользователя")
    parser.add_argument("--username", default=None)
    parser.add_argument("--name", default="Тест", help="имя пользователя")
    args = parser.parse_args()

    if not config.bot_token:
        raise SystemExit("BOT_TOKEN не задан в .env")

    user = {"id": args.user_id, "first_name": args.name}
    if args.username:
        user["username"] = args.username
    print("tma " + sign_init_data(config.bot_token, user))


if __name__ == "__main__":
    main()
