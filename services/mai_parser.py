import asyncio
import logging
import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set
from bs4 import BeautifulSoup, Tag
import httpx

logger = logging.getLogger(__name__)

MAI_BASE_URL = "https://mai.ru/education/studies/schedule/"
MAI_GROUPS_URL = "https://mai.ru/education/studies/schedule/groups.php"
MAI_SCHEDULE_URL = "https://mai.ru/education/studies/schedule/index.php"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
    "Referer": "https://mai.ru/education/studies/schedule/groups.php",
    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
}

CYRILLIC_MAP = str.maketrans({
    "M": "М", "m": "м",
    "O": "О", "o": "о",
    "B": "В", "b": "в",
    "C": "С", "c": "с",
    "T": "Т", "t": "т",
    "H": "Н", "h": "н",
    "P": "Р", "p": "р",
    "A": "А", "a": "а",
    "E": "Е", "e": "е",
    "X": "Х", "x": "х",
    "K": "К", "k": "к",
})

GROUP_REGEX = re.compile(
    r"\b([А-ЯA-Z][0-9]{1,2}[А-ЯA-Z0-9]{1,2}-[0-9]{3}[А-ЯA-Z0-9]{1,5}-[0-9]{2})\b",
    re.IGNORECASE
)

RUS_MONTHS = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5,
    "июн": 6, "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12
}

# Ключевые слова аудитории. После слова не должна идти буква, иначе «СК» совпадёт
# с началом фамилии «Скворцов», «каб» — с «Кабанов», «каф» — с «Кафтанов», «Берн» — с «Бернштейн».
_ROOM_KEYWORDS = r"(?:Орш|ГУК|Берн|каф|каб|ауд|СК|Спорткомплекс)"
# Номер аудитории: А-101, Б-637, 407, 12а.
_ROOM_CODE = r"(?:[А-ЯA-Z]-\d{1,4}[А-Яа-яA-Za-z]?|\d{1,4}[А-Яа-яA-Za-z]?)"

ROOM_REGEX = re.compile(
    rf"\b(?:"
    rf"{_ROOM_KEYWORDS}(?![А-Яа-яЁёA-Za-z])\.?(?:\s*{_ROOM_CODE}(?!\w))?"  # Орш. А-101, ГУК Б-339, каф. 919, СК
    rf"|[А-ЯA-Z]-\d{{1,4}}(?!\w)"  # А-101
    rf"|\d{{3,4}}[а-яА-Я]?(?!\w)"  # 407
    rf")",
    re.IGNORECASE,
)


def normalize_group_name(name: str) -> str:
    if not name:
        return ""
    unquoted = urllib.parse.unquote(name).strip()
    return unquoted.translate(CYRILLIC_MAP).upper()


def get_current_academic_week() -> int:
    now = datetime.now()
    if now.month >= 9:
        start_date = datetime(now.year, 9, 1)
    elif now.month == 1:
        start_date = datetime(now.year - 1, 9, 1)
    else:
        start_date = datetime(now.year, 2, 9)

    start_monday = start_date - timedelta(days=start_date.weekday())
    now_monday = now - timedelta(days=now.weekday())
    week_num = ((now_monday - start_monday).days // 7) + 1
    return max(1, min(week_num, 18))


def parse_flexible_date(date_text: str) -> Optional[tuple[str, int]]:
    """Извлекает дату YYYY-MM-DD и день недели из текста заголовка дня."""
    clean_text = " ".join(date_text.strip().lower().split())
    now = datetime.now()
    current_year = now.year
    current_month = now.month

    # 1. Формат с русским месяцем ("05 октября", "6 окт")
    for m_name, m_num in RUS_MONTHS.items():
        if m_name in clean_text:
            day_match = re.search(r"\b(\d{1,2})\b", clean_text)
            if day_match:
                day = int(day_match.group(1))
                if 1 <= day <= 31:
                    year = current_year
                    if m_num < 8 and current_month >= 8:
                        year = current_year + 1
                    elif m_num >= 8 and current_month < 8:
                        year = current_year - 1
                    try:
                        dt = datetime(year, m_num, day)
                        return dt.strftime("%Y-%m-%d"), dt.weekday()
                    except ValueError:
                        pass

    # 2. Числовой формат: ДД.ММ или ДД.ММ.ГГГГ
    match_num = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b", clean_text)
    if match_num:
        day = int(match_num.group(1))
        month = int(match_num.group(2))
        year_str = match_num.group(3)

        if 1 <= day <= 31 and 1 <= month <= 12:
            if year_str:
                year = int(year_str)
                if year < 100:
                    year += 2000
            else:
                if month < 8 and current_month >= 8:
                    year = current_year + 1
                elif month >= 8 and current_month < 8:
                    year = current_year - 1
                else:
                    year = current_year

            try:
                dt = datetime(year, month, day)
                return dt.strftime("%Y-%m-%d"), dt.weekday()
            except ValueError:
                pass

    return None


def parse_after_time(after_time: str) -> tuple[Optional[str], Optional[str]]:
    """Разделяет строку после времени занятия на (преподаватель, аудитория).

    Примеры: «Иванов И.И. Орш. А-101», «ВАСЯГИНА ТАТЬЯНА ГУК Б-339», «Скворцов А.А. каф. 919».
    Ключевые слова аудитории (Орш, ГУК, каф, СК и т. д.) распознаются только как целые слова,
    поэтому фамилии «Скворцов», «Кабанов», «Кафтанов», «Бернштейн» аудиторией не считаются.
    """
    clean_after = " ".join(after_time.strip(" ,-–—\t\r\n").split())
    if not clean_after:
        return None, None

    room_match = ROOM_REGEX.search(clean_after)

    room = None
    teacher = None

    if room_match:
        room = room_match.group(0).strip(" ,-–—\t\r\n")
        teacher_candidate = clean_after[:room_match.start()] + " " + clean_after[room_match.end():]
        teacher_candidate = " ".join(teacher_candidate.strip(" ,-–—\t\r\n").split())
        if teacher_candidate:
            teacher = teacher_candidate
    else:
        # Если явного паттерна аудитории нет, проверяем, похоже ли на имя человека (слова без цифр)
        words = clean_after.split()
        if 2 <= len(words) <= 4 and all(re.match(r"^[А-Яа-яЁё.-]+$", w) for w in words) and not any(re.search(r"\d", w) for w in words):
            teacher = clean_after
        else:
            room = clean_after

    # Форматируем ФИО, если оно было написано капсом (ВАСЯГИНА ТАТЬЯНА -> Васягина Татьяна)
    if teacher and teacher.isupper():
        teacher = teacher.title()

    return teacher, room


def parse_lesson_text(text: str, iso_date: str, day_of_week: int) -> Optional[Dict]:
    """Разбирает единую строку занятия в структурированный словарь."""
    clean_text = " ".join(text.split())

    # 1. Поиск времени
    time_match = re.search(r"\b(\d{1,2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2})\b", clean_text)
    if not time_match:
        return None

    t_start, t_end = time_match.group(1), time_match.group(2)
    before_time = clean_text[:time_match.start()].strip()
    after_time = clean_text[time_match.end():].strip()

    # 2. Тип занятия (ЛК, ПЗ, ЛР и т.д.)
    type_match = re.search(
        r"\b(ЛК|ПЗ|ЛР|СР|Консультация|Экзамен|Зачет|Семинар|Лекция|Лабораторная)\b",
        before_time,
        re.IGNORECASE
    )
    if type_match:
        l_type = type_match.group(0).upper()
        raw_name = before_time[:type_match.start()] + " " + before_time[type_match.end():]
        name = " ".join(raw_name.strip(" ,.-–—•").split())
    else:
        l_type = "ПЗ"
        name = " ".join(before_time.strip(" ,.-–—•").split())

    if not name or len(name) < 2:
        return None

    # 3. Преподаватель и Аудитория
    teacher, room = parse_after_time(after_time)

    return {
        "date": iso_date,
        "day_of_week": day_of_week,
        "time_start": t_start,
        "time_end": t_end,
        "name": name,
        "lesson_type": l_type,
        "room": room,
        "teacher_name": teacher,
    }


def parse_mai_schedule(html: str) -> List[Dict]:
    """Разбирает страницу расписания МАИ в структуре step-item / step-title."""
    soup = BeautifulSoup(html, "html.parser")
    lessons = []

    # 1. Поиск дней через структуру step-item
    step_items = soup.find_all(class_=re.compile(r"step-item"))
    if step_items:
        for si in step_items:
            title_el = si.find(class_=re.compile(r"step-title"))
            date_text = title_el.get_text(" ", strip=True) if title_el else si.get_text(" ", strip=True)
            date_data = parse_flexible_date(date_text)
            if not date_data:
                continue

            iso_date, day_of_week = date_data

            cards = si.find_all(class_=re.compile(r"card|mb-4"))
            if not cards:
                cards = si.find_all(
                    lambda t: t.name in ["div", "li", "p"]
                    and re.search(r"\b\d{1,2}:\d{2}\s*[-–—]\s*\d{1,2}:\d{2}\b", t.get_text())
                )

            for card in cards:
                if card.find(class_=re.compile(r"card|mb-4")):
                    continue

                txt = card.get_text(" ", strip=True)
                item = parse_lesson_text(txt, iso_date, day_of_week)
                if item:
                    lessons.append(item)

        if lessons:
            return lessons

    # 2. Резервный обход
    date_headers = soup.find_all(
        lambda t: (any("step-title" in c for c in t.get("class", [])) or t.name in ["span", "h3", "h4", "h5", "div"])
        and parse_flexible_date(t.get_text(strip=True)) is not None
        and len(" ".join(t.get_text().split())) < 40
    )

    for dh in date_headers:
        date_data = parse_flexible_date(dh.get_text(strip=True))
        if not date_data:
            continue
        iso_date, day_of_week = date_data

        parent_container = dh.find_parent(class_=re.compile(r"step-item|card|col")) or dh.parent
        if parent_container:
            candidate_blocks = parent_container.find_all(
                lambda t: t.name in ["div", "li", "p"]
                and re.search(r"\b\d{1,2}:\d{2}\s*[-–—]\s*\d{1,2}:\d{2}\b", t.get_text())
            )
            for block in candidate_blocks:
                if block.find(lambda t: t.name in ["div", "li", "p"] and re.search(r"\b\d{1,2}:\d{2}\s*[-–—]\s*\d{1,2}:\d{2}\b", t.get_text())):
                    continue
                txt = block.get_text(" ", strip=True)
                item = parse_lesson_text(txt, iso_date, day_of_week)
                if item:
                    lessons.append(item)

    return lessons


@dataclass
class SemesterFetch:
    """Результат загрузки расписания семестра.

    status:
      "ok"               — группа найдена, недели обработаны (проверьте failed_weeks);
      "group_not_found"  — сайт ответил, но такой группы в расписании нет;
      "site_unavailable" — не удалось получить ни одной страницы (сеть, таймаут, не-200).
    failed_weeks — недели, которые скачать не удалось. Расписание считается полным
    только при status == "ok" и пустом failed_weeks.
    """
    lessons: List[Dict]
    failed_weeks: List[int] = field(default_factory=list)
    status: str = "ok"


async def fetch_schedule_for_week(
    client: httpx.AsyncClient,
    group_name: str,
    week: int,
    sem: asyncio.Semaphore,
) -> Optional[List[Dict]]:
    """Скачивает одну неделю.

    Возвращает None, если неделю скачать не удалось (ошибка сети, таймаут, статус не 200,
    ошибка разбора). Пустой список означает, что неделя загружена, но занятий на ней нет.
    """
    params = {"group": group_name, "week": str(week)}
    async with sem:
        try:
            await asyncio.sleep(0.04)
            res = await client.get(MAI_SCHEDULE_URL, params=params)
            if res.status_code != 200:
                logger.warning(f"Неделя {week} для {group_name}: статус ответа {res.status_code}")
                return None
            if "groups.php" in str(res.url):
                return []
            return parse_mai_schedule(res.text)
        except Exception as e:
            logger.warning(f"Ошибка недели {week} для {group_name}: {e!r}")
            return None


async def fetch_semester_schedule(group_name: str) -> SemesterFetch:
    """Скачивает расписание на все недели семестра и сообщает, какие недели не скачались."""
    clean_group = normalize_group_name(group_name)
    logger.info(f"Запрос расписания для группы {clean_group} через {MAI_SCHEDULE_URL}...")

    semaphore = asyncio.Semaphore(4)
    all_lessons: List[Dict] = []
    failed_weeks: List[int] = []

    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers=HEADERS,
        verify=False,
    ) as client:
        try:
            await client.get(MAI_GROUPS_URL)
        except Exception:
            pass

        current_week = get_current_academic_week()
        probe_weeks = list(dict.fromkeys([current_week, 6, 1, 2]))
        main_html = None
        probe_week = None
        probe_errors = 0

        for pw in probe_weeks:
            try:
                res = await client.get(MAI_SCHEDULE_URL, params={"group": clean_group, "week": str(pw)})
            except Exception:
                probe_errors += 1
                continue
            if res.status_code != 200:
                probe_errors += 1
                continue
            if "groups.php" in str(res.url):
                continue
            main_html = res.text
            probe_week = pw
            break

        if not main_html:
            if probe_errors:
                logger.warning(f"Сайт МАИ недоступен при запросе расписания группы {clean_group}.")
                return SemesterFetch([], status="site_unavailable")
            logger.warning(f"Группа {clean_group} отсутствует в расписании МАИ.")
            return SemesterFetch([], status="group_not_found")

        first_week_lessons = parse_mai_schedule(main_html)
        logger.info(f"На проверенной неделе успешно найдено занятий: {len(first_week_lessons)}")
        all_lessons.extend(first_week_lessons)

        available_weeks = set()
        for match in re.finditer(r"[?&]week=(\d+)", main_html):
            available_weeks.add(int(match.group(1)))

        if not available_weeks:
            available_weeks = set(range(1, 19))

        # Неделю, по которой уже получена страница, повторно не запрашиваем.
        weeks_to_fetch = sorted(available_weeks - {probe_week})

        logger.info(f"Найдено {len(available_weeks)} учебных недель для {clean_group}. Скачивание...")
        tasks = [
            fetch_schedule_for_week(client, clean_group, w, semaphore)
            for w in weeks_to_fetch
        ]
        week_results = await asyncio.gather(*tasks)
        for week, lessons_batch in zip(weeks_to_fetch, week_results):
            if lessons_batch is None:
                failed_weeks.append(week)
            else:
                all_lessons.extend(lessons_batch)

    unique_lessons = []
    seen = set()
    for l in all_lessons:
        key = (l["date"], l["time_start"], l["name"], l.get("room"), l.get("teacher_name"))
        if key not in seen:
            seen.add(key)
            unique_lessons.append(l)

    if failed_weeks:
        logger.warning(
            f"Для группы {clean_group} не скачаны недели {failed_weeks}; "
            f"собрано {len(unique_lessons)} пар (расписание неполное)."
        )
    else:
        logger.info(f"✅ Для группы {clean_group} успешно собрано {len(unique_lessons)} пар на семестр.")
    return SemesterFetch(unique_lessons, failed_weeks)


async def fetch_full_semester_schedule(group_name: str) -> List[Dict]:
    """Совместимая обёртка: возвращает только занятия, без признака неполной загрузки.

    Для проверки полноты используйте fetch_semester_schedule().
    """
    return (await fetch_semester_schedule(group_name)).lessons


def extract_groups_from_html(html: str) -> Set[str]:
    found: Set[str] = set()
    soup = BeautifulSoup(html, "html.parser")

    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "group=" in href:
            parsed = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
            for raw_val in parsed.get("group", []):
                norm = normalize_group_name(raw_val)
                if GROUP_REGEX.search(norm):
                    found.add(norm)

            text_norm = normalize_group_name(a.get_text(strip=True))
            if GROUP_REGEX.search(text_norm):
                found.add(text_norm)

    norm_html = normalize_group_name(html)
    for match in GROUP_REGEX.finditer(norm_html):
        found.add(match.group(1).upper())

    return found


async def fetch_department_course_groups(
    client: httpx.AsyncClient,
    dept: str,
    course: int,
    sem: asyncio.Semaphore,
) -> Set[str]:
    params = {"department": dept, "course": str(course)}
    async with sem:
        try:
            await asyncio.sleep(0.04)
            res = await client.get(MAI_GROUPS_URL, params=params)
            if res.status_code == 200:
                return extract_groups_from_html(res.text)
        except Exception:
            pass
        return set()


async def fetch_all_groups_from_mai() -> List[str]:
    collected_groups: Set[str] = set()
    semaphore = asyncio.Semaphore(4)
    institutes = [f"Институт №{i}" for i in range(1, 13)]

    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers=HEADERS,
        verify=False,
    ) as client:
        tasks = [
            fetch_department_course_groups(client, dept, course, semaphore)
            for dept in institutes
            for course in range(1, 7)
        ]
        results = await asyncio.gather(*tasks)
        for group_set in results:
            collected_groups.update(group_set)

    return sorted(list(collected_groups))