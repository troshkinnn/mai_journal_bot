import os

from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    db_url: str = os.getenv("DB_URL", "sqlite+aiosqlite:///mai.db")
    webapp_url: str = os.getenv("WEBAPP_URL", "http://localhost:8000")
    # Папка для файлов к заданиям (в Docker монтируется как volume)
    upload_dir: str = os.getenv("UPLOAD_DIR", "uploads")
    owner_ids: tuple[int, ...] = tuple(
        int(x) for x in os.getenv("OWNER_IDS", "").split(",") if x.strip().isdigit()
    )


config = Config()