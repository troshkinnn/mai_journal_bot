"""Файлы к заданиям и заявкам взаимопомощи: проверка, сохранение на диск, удаление.

Лимиты размера зависят от роли (см. max_upload_size):
  - староста, заместитель, куратор, основатели — до 100 МБ (большие методички);
  - остальные студенты — до 10 МБ.

Формат проверяется по расширению И по первым байтам файла (сигнатуре): переименованный
html или exe под видом картинки не пройдёт. Картинки и PDF открываются в браузере (inline),
остальные форматы отдаются только на скачивание. Файл сохраняется под случайным именем,
исходное имя хранится только в базе.
"""

import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import config

logger = logging.getLogger(__name__)

MB = 1024 * 1024
MAX_SIZE_PRIVILEGED = 100 * MB
MAX_SIZE_REGULAR = 10 * MB
MAX_ATTACHMENTS_PER_ITEM = 10
MAX_FILENAME = 120
CHUNK = 1 * MB

_ZIP = (b"PK\x03\x04",)
_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)


@dataclass(frozen=True)
class FileKind:
    mime: str
    inline: bool                      # открывать в браузере (картинки, pdf) или только скачивать
    signatures: tuple[bytes, ...]     # пустой кортеж: проверка содержимого отдельной функцией


# расширение -> описание формата
FILE_KINDS: dict[str, FileKind] = {
    ".jpg": FileKind("image/jpeg", True, (b"\xff\xd8\xff",)),
    ".jpeg": FileKind("image/jpeg", True, (b"\xff\xd8\xff",)),
    ".png": FileKind("image/png", True, (b"\x89PNG\r\n\x1a\n",)),
    ".gif": FileKind("image/gif", True, (b"GIF87a", b"GIF89a")),
    ".webp": FileKind("image/webp", True, ()),  # RIFF....WEBP, проверяется в _matches
    ".pdf": FileKind("application/pdf", True, (b"%PDF-",)),
    ".djvu": FileKind("image/vnd.djvu", False, (b"AT&TFORM",)),
    ".docx": FileKind("application/vnd.openxmlformats-officedocument.wordprocessingml.document", False, _ZIP),
    ".xlsx": FileKind("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", False, _ZIP),
    ".pptx": FileKind("application/vnd.openxmlformats-officedocument.presentationml.presentation", False, _ZIP),
    ".doc": FileKind("application/msword", False, _OLE),
    ".xls": FileKind("application/vnd.ms-excel", False, _OLE),
    ".ppt": FileKind("application/vnd.ms-powerpoint", False, _OLE),
    ".zip": FileKind("application/zip", False, _ZIP),
    ".rar": FileKind("application/vnd.rar", False, (b"Rar!\x1a\x07",)),
    ".7z": FileKind("application/x-7z-compressed", False, (b"7z\xbc\xaf\x27\x1c",)),
    ".txt": FileKind("text/plain; charset=utf-8", False, ()),  # проверяется в _matches
}
ALLOWED_EXTENSIONS = tuple(sorted(FILE_KINDS))


class UploadError(Exception):
    """Ошибка загрузки с HTTP-кодом для ответа."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class SavedFile:
    stored_name: str
    filename: str
    content_type: str
    size: int


def max_upload_size(privileged: bool) -> int:
    return MAX_SIZE_PRIVILEGED if privileged else MAX_SIZE_REGULAR


def human_size(size: int) -> str:
    return f"{size // MB} МБ" if size >= MB else f"{max(1, size // 1024)} КБ"


def upload_root() -> Path:
    """Папка для файлов. Относительный путь считается от текущего каталога (корня проекта)."""
    root = Path(config.upload_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def extension_of(name: Optional[str]) -> str:
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return ("." + name.rsplit(".", 1)[1].lower()) if "." in name else ""


def _matches(ext: str, kind: FileKind, head: bytes) -> bool:
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".txt":
        if b"\x00" in head:
            return False
        try:
            head.decode("utf-8")
        except UnicodeDecodeError as e:
            # Начало файла могло оборвать многобайтовый символ на границе чтения
            return e.start >= len(head) - 3
        return True
    return any(head.startswith(sig) for sig in kind.signatures)


def detect_kind(filename: Optional[str], head: bytes) -> Optional[tuple[str, FileKind]]:
    """(расширение, формат), если расширение разрешено и содержимое ему соответствует."""
    ext = extension_of(filename)
    kind = FILE_KINDS.get(ext)
    if not kind or not _matches(ext, kind, head):
        return None
    return (".jpg" if ext == ".jpeg" else ext), kind


def clean_filename(name: Optional[str], ext: str) -> str:
    """Имя для показа пользователю: без пути и управляющих символов, с правильным расширением."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = stem[: MAX_FILENAME - len(ext)] or "file"
    return stem + ext


async def save_upload(upload, max_size: int) -> SavedFile:
    """Проверяет и потоково сохраняет UploadFile. Бросает UploadError.

    Файл пишется на диск кусками по CHUNK байт: даже 100 МБ не держатся в памяти целиком.
    При превышении лимита или ошибке недописанный файл удаляется.
    """
    head = await upload.read(4096)
    if not head:
        raise UploadError(400, "Файл пустой")
    detected = detect_kind(upload.filename, head)
    if not detected:
        allowed = ", ".join(e.lstrip(".") for e in ALLOWED_EXTENSIONS if e != ".jpeg")
        raise UploadError(415, f"Формат не поддерживается или файл повреждён. Можно: {allowed}")
    ext, kind = detected

    stored_name = secrets.token_urlsafe(24) + ext
    path = upload_root() / stored_name
    size = 0
    try:
        with open(path, "wb") as out:
            chunk = head
            while chunk:
                size += len(chunk)
                if size > max_size:
                    raise UploadError(413, f"Файл больше {human_size(max_size)}")
                out.write(chunk)
                chunk = await upload.read(CHUNK)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    return SavedFile(
        stored_name=stored_name,
        filename=clean_filename(upload.filename, ext),
        content_type=kind.mime,
        size=size,
    )


def is_inline(stored_name: str) -> bool:
    kind = FILE_KINDS.get(extension_of(stored_name))
    return bool(kind and kind.inline)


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
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning("Не удалось удалить файл вложения %s: %s", name, e)
