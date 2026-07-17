"""
handlers/feedback_handler.py

Обработка inline-кнопок оценки ответов (👍/👎).
"""
from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.types import CallbackQuery

import structlog
from services.query_logger import query_logger

logger = structlog.get_logger(__name__)

router = Router(name="feedback")

# Паттерн callback_data: fb:good:123 или fb:bad:123
FEEDBACK_PATTERN = re.compile(r"^fb:(good|bad):(\d+)$")


@router.callback_query(F.data.regexp(FEEDBACK_PATTERN))
async def handle_feedback(callback: CallbackQuery) -> None:
    """Обрабатывает нажатие на кнопку 👍 или 👎."""
    match = FEEDBACK_PATTERN.match(callback.data)
    if not match:
        await callback.answer()
        return

    feedback_type = match.group(1)  # "good" or "bad"
    log_id = int(match.group(2))

    query_logger.set_feedback(log_id, feedback_type)

    if feedback_type == "good":
        await callback.answer("Спасибо за оценку! 👍")
        await callback.message.edit_reply_markup(reply_markup=None)  # type: ignore[union-attr]
    else:
        await callback.answer("Спасибо! Мы исправим этот ответ. 🙏")
        await callback.message.edit_reply_markup(reply_markup=None)  # type: ignore[union-attr]

        # Уведомляем админа о плохом ответе
        try:
            from config.settings import settings
            await callback.bot.send_message(
                chat_id=settings.admin_chat_id,
                text=(
                    f"👎 <b>Отрицательная оценка ответа</b>\n\n"
                    f"Log ID: <code>{log_id}</code>\n"
                    f"Пользователь: {callback.from_user.id}\n\n"
                    f"Используйте /suspicious для просмотра проблемных ответов."
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning("admin_feedback_notify_failed", error=str(e))
