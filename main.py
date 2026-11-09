import asyncio
from contextlib import asynccontextmanager
import hashlib
import logging
import re
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from api.routes import router as api_router
from config import config
from db.engine import create_db, session_maker
from handlers import routers as bot_routers
from middlewares.db import DataBaseSession
from services.bot_commands import setup_bot_commands
from services.deadline_reminders import REMINDER_HOUR, send_deadline_reminders
from services.help_followup import FOLLOWUP_CHECK_MINUTES, send_help_followups
from services.schedule_sync import sync_all_groups_nightly, sync_mai_groups_catalog

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_RETRY_DELAY = 30  # секунд между попытками подключиться к Telegram

bot = Bot(token=config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
scheduler = AsyncIOScheduler(timezone="Europe/Moscow")

# Регистрация роутеров и middleware не требует сети, поэтому делается
# при импорте модуля, а не в lifespan (иначе повторный запуск lifespan
# упадёт с "Router is already attached").
dp.update.middleware(DataBaseSession(session_pool=session_maker))
for _router in bot_routers:
    dp.include_router(_router)


async def setup_menu_button() -> None:
    """Общая кнопка меню для всех пользователей бота (вместо ручного /setmenubutton в BotFather)."""
    if not config.webapp_url.startswith("https://"):
        logger.warning("Кнопка меню не установлена: WEBAPP_URL (%s) не HTTPS.", config.webapp_url)
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Дневник МАИ", web_app=WebAppInfo(url=config.webapp_url))
        )
        logger.info("Кнопка меню бота установлена: %s", config.webapp_url)
    except Exception as e:
        logger.warning("Не удалось установить кнопку меню: %r", e)


async def run_bot() -> None:
    """Запуск бота, не блокирующий HTTP-сервер.

    При недоступности api.telegram.org логирует предупреждение и повторяет
    попытку через BOT_RETRY_DELAY секунд; веб-интерфейс при этом работает.
    """
    while True:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            await setup_menu_button()
            await setup_bot_commands(bot)
            logger.info("Telegram-бот запущен (polling).")
            # handle_signals=False: сигналы остаются за uvicorn
            await dp.start_polling(bot, handle_signals=False, close_bot_session=False)
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(
                "Telegram API недоступен (%s: %s). Веб-сервер продолжает работу, повтор через %s с.",
                type(e).__name__, e, BOT_RETRY_DELAY,
            )
            await asyncio.sleep(BOT_RETRY_DELAY)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Создание таблиц БД
    await create_db()
    logger.info("База данных инициализирована.")

    if not config.owner_ids:
        logger.warning("OWNER_IDS пуст: админ-команды бота (/new_group и др.) будут игнорироваться.")
    if not config.webapp_url.startswith("https://"):
        logger.warning(
            "WEBAPP_URL (%s) не HTTPS: Telegram не откроет Mini App. Используй ngrok/Cloudflare Tunnel.",
            config.webapp_url,
        )

    # 2. Фоновое наполнение каталога групп МАИ (ссылку храним, чтобы задачу не собрал GC)
    catalog_task = asyncio.create_task(sync_mai_groups_catalog())

    # 3. Telegram-бот в фоне
    polling_task = asyncio.create_task(run_bot())

    # 4. Фоновый планировщик ночного обновления расписания (03:30 MSK)
    scheduler.add_job(
        sync_all_groups_nightly,
        trigger=CronTrigger(hour=3, minute=30),
        id="nightly_schedule_sync",
        replace_existing=True,
    )
    # Напоминания о дедлайнах за день до срока (REMINDER_HOUR:00 MSK)
    scheduler.add_job(
        send_deadline_reminders,
        trigger=CronTrigger(hour=REMINDER_HOUR, minute=0),
        args=[bot, session_maker],
        id="deadline_reminders",
        replace_existing=True,
    )
    # Вопрос автору заявки «Помогли решить вопрос?» через HELP_FOLLOWUP_HOURS после отклика
    scheduler.add_job(
        send_help_followups,
        trigger=IntervalTrigger(minutes=FOLLOWUP_CHECK_MINUTES),
        args=[bot, session_maker],
        id="help_followups",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("🕒 Планировщик запущен: расписание ночью, напоминания о дедлайнах, вопросы по заявкам.")

    yield

    # Остановка сервисов
    try:
        scheduler.shutdown(wait=False)
    except Exception as e:
        logger.warning("Ошибка остановки планировщика: %s", e)

    for task in (polling_task, catalog_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning("Фоновая задача завершилась с ошибкой: %s", e)

    try:
        await bot.session.close()
    except Exception as e:
        logger.warning("Не удалось корректно закрыть сессию бота: %s", e)
    logger.info("Сервер и сервисы остановлены.")


# ВАЖНО: переменная app объявлена на самом верхнем уровне без отступов
app = FastAPI(title="Дневник МАИ API", lifespan=lifespan)
# Эндпоинты используют бота через request.app.state.bot (импорт main в routes дал бы циклическую зависимость)
app.state.bot = bot

# Авторизация идёт через заголовок Authorization (tma <initData>), а не куки,
# поэтому allow_credentials не нужен (и несовместим с allow_origins=["*"]).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

webapp_dir = Path(__file__).resolve().parent / "webapp"
app.mount("/webapp", StaticFiles(directory=str(webapp_dir)), name="webapp")

# Кэш статики. Без Cache-Control браузер, WebView Telegram и Cloudflare (туннель) кэшируют
# css/js «на глаз» и после обновления отдают старые стили к новой разметке — страница
# выглядит без стилей. Поэтому: ссылки на css/js в index.html получают версию по хэшу
# содержимого (?v=...), а сама страница и статика отдаются с no-cache (проверка ETag).
_ASSET_REF = re.compile(r'(/webapp/(?:css|js)/[\w.-]+\.(?:css|js))\?v=[\w-]+')
_asset_cache: dict = {"key": None, "version": ""}


def asset_version() -> str:
    """Короткий хэш содержимого css/js. Пересчитывается, только если файлы изменились."""
    files = sorted(p for p in webapp_dir.rglob("*") if p.suffix in (".css", ".js", ".html"))
    key = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    if key != _asset_cache["key"]:
        digest = hashlib.sha256()
        for p in files:
            digest.update(p.read_bytes())
        _asset_cache.update(key=key, version=digest.hexdigest()[:10])
    return _asset_cache["version"]


def render_index() -> str:
    html = (webapp_dir / "index.html").read_text(encoding="utf-8")
    return _ASSET_REF.sub(lambda m: f"{m.group(1)}?v={asset_version()}", html)


@app.middleware("http")
async def no_stale_static(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/webapp/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# HEAD нужен сервисам проверки доступности (мониторинг, туннели), иначе они видят 405
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def root():
    return HTMLResponse(render_index())


# Браузеры запрашивают /favicon.ico сами, даже при <link rel="icon">
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(webapp_dir / "favicon.svg", media_type="image/svg+xml")
