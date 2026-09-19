from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder


def main_menu_kbds(*, sizes: tuple[int, ...] = (2, 2, 1)):
    keyboard = InlineKeyboardBuilder()
    keyboard.add(InlineKeyboardButton(text="📝 Домашние задания", callback_data="menu:homework"))
    keyboard.add(InlineKeyboardButton(text="📚 Материалы", callback_data="menu:materials"))
    keyboard.add(InlineKeyboardButton(text="🗓 Контрольные точки", callback_data="menu:events"))
    keyboard.add(InlineKeyboardButton(text="👨‍🏫 Преподаватели / кабинеты", callback_data="menu:subjects"))
    keyboard.add(InlineKeyboardButton(text="🆘 Попросить помощь", callback_data="menu:help_request"))
    return keyboard.adjust(*sizes).as_markup()


def subjects_list_kbds(subjects: list, *, prefix: str, sizes: tuple[int, ...] = (1,)):
    """subjects: list[Subject] — клавиатура выбора предмета для любого раздела."""
    keyboard = InlineKeyboardBuilder()
    for subject in subjects:
        keyboard.add(InlineKeyboardButton(text=subject.name, callback_data=f"{prefix}:{subject.id}"))
    keyboard.add(InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:main"))
    return keyboard.adjust(*sizes).as_markup()


def back_to_main_kbds(*, sizes: tuple[int, ...] = (1,)):
    keyboard = InlineKeyboardBuilder()
    keyboard.add(InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:main"))
    return keyboard.adjust(*sizes).as_markup()


def representative_add_menu_kbds(*, sizes: tuple[int, ...] = (2, 2, 1)):
    """Меню действий для представителя группы (добавить ДЗ/материал/событие)."""
    keyboard = InlineKeyboardBuilder()
    keyboard.add(InlineKeyboardButton(text="➕ Добавить ДЗ", callback_data="add:homework"))
    keyboard.add(InlineKeyboardButton(text="➕ Добавить материал", callback_data="add:material"))
    keyboard.add(InlineKeyboardButton(text="➕ Добавить событие", callback_data="add:event"))
    keyboard.add(InlineKeyboardButton(text="✏️ Обновить инфо о предмете", callback_data="add:subject_info"))
    keyboard.add(InlineKeyboardButton(text="⬅️ Назад", callback_data="menu:main"))
    return keyboard.adjust(*sizes).as_markup()


def get_inline_btns(*, btns: dict[str, str], sizes: tuple[int, ...] = (2,)):
    """Универсальный билдер: если значение похоже на url — делаем url-кнопку."""
    keyboard = InlineKeyboardBuilder()
    for text, value in btns.items():
        if "://" in value:
            keyboard.add(InlineKeyboardButton(text=text, url=value))
        else:
            keyboard.add(InlineKeyboardButton(text=text, callback_data=value))
    return keyboard.adjust(*sizes).as_markup()
