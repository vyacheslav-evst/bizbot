"""
main.py

Точка входа BizBot.
  - Инициализирует aiogram Bot + Dispatcher
  - Подключает все роутеры
  - Настраивает APScheduler для ежедневной переиндексации
  - Запускает polling
"""
from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config.settings import settings
from handlers import admin_handlers, booking_handlers, feedback_handler, start_handler, upload_handler
from services.document_manager import document_manager
from services.rag_service import rag_service
from utils.rate_limiter import RateLimitMiddleware

# ─────────────────────────────────────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────────────────────────────────────

# Ensure logs/ directory exists
Path("logs").mkdir(exist_ok=True)

_log_level = getattr(logging, settings.log_level.upper(), logging.INFO)
_formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

# Console handler
_console_handler = logging.StreamHandler()
_console_handler.setFormatter(_formatter)

# Rotating file handler: max 5 MB per file, keep last 5 files
_file_handler = RotatingFileHandler(
    "logs/bot.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=5,
    encoding="utf-8",
)
_file_handler.setFormatter(_formatter)

logging.basicConfig(
    level=_log_level,
    handlers=[_console_handler, _file_handler],
)
structlog.configure(
    wrapper_class=structlog.make_filtering_bound_logger(_log_level)
)
logger = structlog.get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Scheduler: ежедневная переиндексация
# ─────────────────────────────────────────────────────────────────────────────

async def scheduled_reindex() -> None:
    """Запускается раз в сутки (cron) для актуализации индекса."""
    logger.info("scheduled_reindex_started")
    result = await document_manager.full_reindex_from_disk()
    logger.info(
        "scheduled_reindex_done",
        files=result["files_processed"],
        chunks=result["total_chunks"],
    )


async def scheduled_daily_report(bot: Bot) -> None:
    """Отправляет ежедневный отчёт админу."""
    logger.info("daily_report_started")
    from services.query_logger import query_logger
    report = query_logger.build_daily_report(hours=24)
    try:
        await bot.send_message(
            chat_id=settings.admin_chat_id,
            text=report,
            parse_mode="HTML",
        )
        logger.info("daily_report_sent")
    except Exception as e:
        logger.warning("daily_report_failed", error=str(e))


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle хуки
# ─────────────────────────────────────────────────────────────────────────────

async def on_startup(bot: Bot) -> None:
    logger.info("bot_starting", model=settings.openai_model)
    # Уведомляем администратора о старте
    try:
        await bot.send_message(
            chat_id=settings.admin_chat_id,
            text=(
                "🤖 <b>BizBot запущен!</b>\n\n"
                "Доступные команды администратора:\n"
                "• /upload — загрузить документ\n"
                "• /reindex — переиндексировать все документы\n"
                "• /stats — статистика базы знаний\n"
                "• /suspicious — подозрительные ответы\n"
                "• /corrections — список коррекций\n"
                "• /fix — добавить коррекцию"
            ),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning("admin_startup_notify_failed", error=str(e))


async def on_shutdown(bot: Bot) -> None:
    logger.info("bot_stopping")
    try:
        await bot.send_message(
            chat_id=settings.admin_chat_id,
            text="⚠️ BizBot остановлен.",
        )
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Основная функция
# ─────────────────────────────────────────────────────────────────────────────

async def main() -> None:
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    # Передаём bot-инстанс в RAGService для уведомлений
    rag_service.set_bot(bot)

    # MemoryStorage хранит FSM-состояния в оперативной памяти.
    # Для production рассмотрите RedisStorage для персистентности между рестартами.
    dp = Dispatcher(storage=MemoryStorage())

    # ── Rate limiting middleware ───────────────────────────────────────────────
    dp.message.middleware(RateLimitMiddleware())

    # ── Регистрация роутеров (порядок важен!) ─────────────────────────────────
    # upload_handler должен идти до start_handler,
    # чтобы документы не перехватывались обработчиком текста
    dp.include_router(upload_handler.router)
    dp.include_router(booking_handlers.router)
    dp.include_router(feedback_handler.router)
    dp.include_router(admin_handlers.router)
    dp.include_router(start_handler.router)  # Последним — catch-all для текста

    # ── Lifecycle хуки ────────────────────────────────────────────────────────
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    # ── APScheduler: переиндексация в 03:00 UTC каждый день ──────────────────
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        scheduled_reindex,
        trigger="cron",
        hour=3,
        minute=0,
        id="daily_reindex",
    )
    scheduler.add_job(
        scheduled_daily_report,
        trigger="cron",
        hour=9,
        minute=0,
        id="daily_report",
        kwargs={"bot": bot},
    )
    scheduler.start()

    logger.info("starting_polling")
    try:
        # drop_pending_updates=True — игнорируем сообщения, накопленные пока бот был офлайн
        await dp.start_polling(bot, drop_pending_updates=True)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
