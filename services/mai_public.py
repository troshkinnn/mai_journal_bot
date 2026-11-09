"""Расписание из официальной JSON-выгрузки МАИ (public.mai.ru).

Источник тот же, что у других ботов расписания МАИ:
  https://public.mai.ru/schedule/data/<md5(название группы)>.json — весь семестр одним файлом,
      включая сессию (экзамены, зачёты, консультации), которой нет на странице mai.ru;
  https://public.mai.ru/schedule/data/groups.json — все группы с институтом, уровнем и курсом.

Формат результата совпадает с парсером страниц (services/mai_parser.py), поэтому
синхронизация (services/schedule_sync.py) работает с любым источником. Если JSON недоступен,
синхронизация откатывается на разбор страниц mai.ru.

Сертификат public.mai.ru выпущен российским УЦ, которого нет в стандартном хранилище Python,
поэтому, как и парсер страниц, запросы идут с verify=False (данные публичные, только чтение).
"""

import hashlib
import logging
from datetime import datetime
from typing import Dict, List, Optional

import httpx

from services.mai_parser import HEADERS, SemesterFetch, normalize_group_name

logger = logging.getLogger(__name__)

PUBLIC_BASE = "https://public.mai.ru/schedule/data"
TIMEOUT = 20.0

# Типы занятий из выгрузки -> как храним (как у парсера страниц: короткие ЛК/ПЗ/ЛР, остальное заглавными)
_TYPE_MAP = {
    "ЛК": "ЛК", "ПЗ": "ПЗ", "ЛР": "ЛР",
    "ЭКЗАМЕН": "ЭКЗАМЕН", "ЗАЧЕТ": "ЗАЧЕТ", "ЗАЧЁТ": "ЗАЧЕТ",
    "КОНСУЛЬТАЦИЯ": "КОНСУЛЬТАЦИЯ", "ДИФ. ЗАЧЕТ": "ДИФ. ЗАЧЕТ", "ДИФФЕРЕНЦИРОВАННЫЙ ЗАЧЕТ": "ДИФ. ЗАЧЕТ",
}
# Занятия сессии: соседние пары одного предмета объединяются в одно событие (экзамен 13:00–16:15)
SESSION_TYPES = {"ЭКЗАМЕН", "ЗАЧЕТ", "ДИФ. ЗАЧЕТ", "КОНСУЛЬТАЦИЯ"}


def group_url(official_name: str) -> str:
    """Адрес файла группы. Хэш считается от ТОЧНОГО официального названия (с регистром: «М1О-103Ап-26»)."""
    digest = hashlib.md5(official_name.strip().encode("utf-8")).hexdigest()
    return f"{PUBLIC_BASE}/{digest}.json"


# Наше название (заглавными, см. normalize_group_name) -> официальное написание из groups.json
_official_names: Dict[str, str] = {}


async def _load_groups_json(client: httpx.AsyncClient) -> List[dict]:
    res = await client.get(f"{PUBLIC_BASE}/groups.json")
    if res.status_code != 200:
        return []
    groups = [g for g in res.json() if isinstance(g, dict) and g.get("name")]
    _official_names.update({normalize_group_name(g["name"]): g["name"].strip() for g in groups})
    return groups


async def _candidate_names(client: httpx.AsyncClient, group_name: str) -> List[str]:
    """Варианты написания для запроса: официальное (если известно), затем как в базе."""
    key = normalize_group_name(group_name)
    if key not in _official_names:
        try:
            await _load_groups_json(client)
        except Exception as e:
            logger.info("groups.json недоступен, пробуем название как есть: %r", e)
    return list(dict.fromkeys(n for n in (_official_names.get(key), group_name.strip(), key) if n))


def _hhmm(value: str) -> str:
    """'9:00:00' -> '09:00'."""
    parts = (value or "").split(":")
    try:
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
    except (ValueError, IndexError):
        return value or ""


def _join(values) -> Optional[str]:
    """Значения словаря {uuid: текст} через запятую, без пустых и дублей."""
    if not isinstance(values, dict):
        return None
    items = []
    for v in values.values():
        v = " ".join(str(v or "").split()).lstrip("-").strip()
        if v and v not in items:
            items.append(v)
    return ", ".join(items) or None


def _lesson_type(types) -> Optional[str]:
    if not isinstance(types, dict) or not types:
        return None
    raw = str(next(iter(types))).strip().upper()
    return _TYPE_MAP.get(raw, raw)


def _merge_session_blocks(lessons: List[Dict]) -> List[Dict]:
    """Экзамен на две пары подряд превращается в одно событие с общим временем."""
    merged: List[Dict] = []
    for lesson in lessons:
        prev = merged[-1] if merged else None
        if (
            prev
            and lesson["lesson_type"] in SESSION_TYPES
            and prev["date"] == lesson["date"]
            and prev["name"] == lesson["name"]
            and prev["lesson_type"] == lesson["lesson_type"]
            and prev["room"] == lesson["room"]
        ):
            prev["time_end"] = max(prev["time_end"], lesson["time_end"])
            continue
        merged.append(dict(lesson))
    return merged


def parse_public_schedule(data: dict) -> List[Dict]:
    lessons: List[Dict] = []
    for day_key, day in (data or {}).items():
        if not isinstance(day, dict) or "pairs" not in day:
            continue
        try:
            date = datetime.strptime(day_key, "%d.%m.%Y").date()
        except ValueError:
            continue
        for _, pair in (day.get("pairs") or {}).items():
            for name, info in (pair or {}).items():
                if not isinstance(info, dict):
                    continue
                lessons.append({
                    "date": date.isoformat(),
                    "day_of_week": date.weekday(),
                    "time_start": _hhmm(info.get("time_start")),
                    "time_end": _hhmm(info.get("time_end")),
                    "name": " ".join(str(name).split()),
                    "lesson_type": _lesson_type(info.get("type")),
                    "room": _join(info.get("room")),
                    "teacher_name": _join(info.get("lector")),
                })
    lessons.sort(key=lambda l: (l["date"], l["time_start"], l["name"]))
    return _merge_session_blocks(lessons)


async def fetch_public_schedule(group_name: str) -> SemesterFetch:
    """Весь семестр группы одним запросом. Статусы как у парсера страниц."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, verify=False, follow_redirects=True) as client:
            res = None
            for name in await _candidate_names(client, group_name):
                res = await client.get(group_url(name))
                if res.status_code != 404:
                    break
    except Exception as e:
        logger.warning("public.mai.ru недоступен для %s: %r", group_name, e)
        return SemesterFetch([], status="site_unavailable")

    if res is None or res.status_code == 404:
        return SemesterFetch([], status="group_not_found")
    if res.status_code != 200:
        logger.warning("public.mai.ru ответил %s для %s", res.status_code, group_name)
        return SemesterFetch([], status="site_unavailable")
    try:
        lessons = parse_public_schedule(res.json())
    except Exception as e:
        logger.warning("Не удалось разобрать JSON расписания %s: %r", group_name, e)
        return SemesterFetch([], status="site_unavailable")
    logger.info("public.mai.ru: %s — %s занятий", group_name, len(lessons))
    return SemesterFetch(lessons)


async def fetch_public_groups() -> List[str]:
    """Названия всех групп из groups.json (пустой список при ошибке)."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, verify=False, follow_redirects=True) as client:
            groups = await _load_groups_json(client)
        return sorted({normalize_group_name(g["name"]) for g in groups} - {""})
    except Exception as e:
        logger.warning("Не удалось загрузить groups.json: %r", e)
        return []
