"""Файлы к домашним заданиям: проверка, сохранение на диск, удаление.

Разрешены jpg, png и pdf до MAX_ATTACHMENT_SIZE байт. Тип определяется по первым байтам
файла (сигнатуре), а не по расширению или заголовку Content-Type от клиента: их легко подделать.
Файл сохраняется под случайным именем, исходное имя хранится только в базе.
"""

import logging
import secrets
from pathlib import Path
from typing import Optional

from config import config

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_SIZE = 5 * 1024 * 1024   # 5 МБ
MAX_ATTACHMENTS_PER_HOMEWORK = 5
MAX_FILENAME = 120

# сигнатура -> (MIME-тип, расширение на диске)
_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"%PDF-", "application/pdf", ".pdf"),
)


def upload_root() -> Path:
    """Папка для файлов. Относительный путь считается от текущего каталога (корня проекта)."""
    root = Path(config.upload_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def detect_type(data: bytes) -> Optional[tuple[str, str]]:
    """(MIME-тип, расширение) по сигнатуре файла или None, если формат не поддерживается."""
    for magic, mime, ext in _SIGNATURES:
        if data.startswith(magic):
            return mime, ext
    return None


def clean_filename(name: Optional[str], ext: str) -> str:
    """Имя для показа пользователю: без пути и управляющих символов, с правильным расширением."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = stem[: MAX_FILENAME - len(ext)] or "file"
    return stem + ext


def save_file(data: bytes, ext: str) -> str:
    """Сохраняет файл под случайным именем и возвращает это имя."""
    stored_name = secrets.token_urlsafe(24) + ext
    (upload_root() / stored_name).write_bytes(data)
    return stored_name


def file_path(stored_name: str) -> Optional[Path]:
    """Путь к сохранённому файлу или None, если имя некорректно или файла нет."""
    root = upload_root()
    path = (root / stored_name).resolve()
    if path.parent != root or not path.is_file():
        return None
    return path


def remove_files(stored_names: list[str]) -> None:
    """Удаляет файлы с диска. Ошибки только логируются: запись в базе уже удалена."""
    root = upload_root()
    for name in stored_names:
        path = (root / name).resolve()
        if path.parent != root:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Не удалось удалить файл вложения %s: %s", name, e)
