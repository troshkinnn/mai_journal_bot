"""Меню команд бота (кнопка «/» в Telegram) и текст /help.

Обычные пользователи видят студенческие команды, основатели (OWNER_IDS) — ещё и админские.
Меню основателей ставится на их личный чат; если основатель ещё не писал боту, Telegram
вернёт ошибку — она только логируется, команды всё равно работают.
"""

import logging

from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from config import config

logger = logging.getLogger(__name__)

USER_COMMANDS = [
    ("today", "Пары на сегодня"),
    ("tomorrow", "Пары на завтра"),
    ("deadlines", "Мои невыполненные задания"),
    ("exams", "Экзамены и зачёты сессии"),
    ("stats", "Моя статистика и продуктивность"),
    ("help", "Все команды и подсказки"),
    ("myid", "Мой Telegram ID"),
    ("start", "Открыть Дневник МАИ"),
]
REPRESENTATIVE_COMMANDS = [
    ("set_role", "Назначить роль: /set_role ID роль"),
    ("roles", "Представители группы"),
]
OWNER_COMMANDS = [
    ("requests", "Активные заявки взаимопомощи"),
    ("new_group", "Создать группу"),
    ("new_subject", "Добавить предмет"),
    ("remind_test", "Проверить напоминание о дедлайнах"),
]


def help_text(is_representative: bool = False, is_owner: bool = False) -> str:
    lines = [
        "📖 <b>Дневник МАИ — что умеет бот</b>",
        "",
        "<b>Приложение</b> (кнопка «Дневник МАИ» внизу слева):",
        "• расписание с экзаменами; тап по паре — задания по предмету",
        "• дедлайны: «Выполнено ✓» убирает задание только у тебя",
        "• методички по предметам (pdf, djvu, docx…)",
        "• взаимопомощь: попроси помощь или помоги другим, лучшие попадают в рейтинг",
        "• профиль: статистика и продуктивность, тема оформления",
        "",
        "<b>Команды</b>",
    ]
    lines += [f"/{cmd} — {desc}" for cmd, desc in USER_COMMANDS]
    if is_representative or is_owner:
        lines += ["", "<b>Для старосты и куратора</b>"]
        lines += [f"/{cmd} — {desc}" for cmd, desc in REPRESENTATIVE_COMMANDS]
    if is_owner:
        lines += ["", "<b>Для основателей</b>"]
        lines += [f"/{cmd} — {desc}" for cmd, desc in OWNER_COMMANDS]
    lines += [
        "",
        "🔔 Бот сам напомнит о дедлайне за день до срока, а после отклика на твою заявку спросит, помогли ли тебе.",
    ]
    return "\n".join(lines)


def _commands(pairs) -> list[BotCommand]:
    return [BotCommand(command=c, description=d) for c, d in pairs]


async def setup_bot_commands(bot) -> None:
    try:
        await bot.set_my_commands(_commands(USER_COMMANDS), scope=BotCommandScopeDefault())
    except Exception as e:
        logger.warning("Не удалось установить меню команд: %r", e)
        return
    owner_menu = _commands(USER_COMMANDS + REPRESENTATIVE_COMMANDS + OWNER_COMMANDS)
    for owner_id in config.owner_ids:
        try:
            await bot.set_my_commands(owner_menu, scope=BotCommandScopeChat(chat_id=owner_id))
        except Exception as e:
            logger.info("Меню основателя %s не установлено (не писал боту?): %r", owner_id, e)
    logger.info("Меню команд бота установлено.")


async def set_user_menu(bot, telegram_id: int, representative: bool) -> None:
    """Личное меню команд: старосте и куратору — с /set_role и /roles, остальным — общее."""
    if bot is None or telegram_id in config.owner_ids:
        return
    try:
        if representative:
            await bot.set_my_commands(
                _commands(USER_COMMANDS + REPRESENTATIVE_COMMANDS), scope=BotCommandScopeChat(chat_id=telegram_id)
            )
        else:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=telegram_id))
    except Exception as e:
        logger.info("Меню команд пользователя %s не обновлено: %r", telegram_id, e)
