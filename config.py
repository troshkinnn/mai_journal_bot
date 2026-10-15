import os

from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    db_url: str = os.getenv("DB_URL", "sqlite+aiosqlite:///mai_journal.db")
    webapp_url: str = os.getenv("WEBAPP_URL", "http://localhost:8000")
    owner_ids: tuple[int, ...] = tuple(
        int(x) for x in os.getenv("OWNER_IDS", "").split(",") if x.strip().isdigit()
    )


config = Config()