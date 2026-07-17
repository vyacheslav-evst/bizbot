"""
services/booking_service.py

Бизнес-логика записи на приём:
  - Модель данных BookingData
  - Форматирование для уведомлений в Telegram (admin + client)
  - Сохранение в Google Sheets
  - Отправка уведомления администратору с инлайн-кнопками
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import structlog
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config.settings import settings
from utils.google_sheets import sheets_client

logger = structlog.get_logger(__name__)


@dataclass
class BookingData:
    """Модель данных для записи клиента."""
    user_id: int
    username: Optional[str] = None      # Telegram @username (может отсутствовать)

    # Шаг 1: Услуга
    service: str = ""
    # Шаг 2: Дата и время (хранится строкой для гибкости)
    date_time: str = ""
    # Шаг 3: Имя клиента
    client_name: str = ""
    # Шаг 4: Телефон
    phone: str = ""
    # Шаг 5: Дополнительные пожелания (опционально)
    notes: str = ""

    # Служебные поля
    created_at: datetime = field(default_factory=datetime.utcnow)
    booking_id: str = ""  # Заполняется после сохранения в Sheets


class BookingService:
    """Сервис обработки и сохранения записей на приём."""

    async def save_booking(self, booking: BookingData) -> bool:
        """
        Сохраняет запись в Google Sheets.

        Returns:
            True если успешно, False при ошибке.
        """
        try:
            row_number = await sheets_client.append_booking(booking)
            booking.booking_id = f"BK-{row_number:04d}"
            logger.info("booking_saved", booking_id=booking.booking_id, user_id=booking.user_id)
            return True
        except Exception as e:
            logger.error("booking_save_error", user_id=booking.user_id, error=str(e))
            return False

    async def notify_admin(self, bot: Bot, booking: BookingData) -> bool:
        """
        Отправляет структурированное уведомление администратору
        с кнопками [✅ Подтвердить] [❌ Отменить] [🔄 Перенести].

        Returns:
            True если отправка успешна.
        """
        text = self._format_admin_message(booking)
        keyboard = self._build_admin_keyboard(booking)

        try:
            await bot.send_message(
                chat_id=settings.admin_chat_id,
                text=text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
            logger.info("admin_notified", booking_id=booking.booking_id)
            return True
        except Exception as e:
            logger.error("admin_notify_error", error=str(e))
            return False

    def format_client_confirmation(self, booking: BookingData) -> str:
        """Текст подтверждения записи для клиента."""
        return (
            f"✅ <b>Ваша заявка на запись принята!</b>\n\n"
            f"🌸 <b>Услуга:</b> {booking.service}\n"
            f"📅 <b>Дата и время:</b> {booking.date_time}\n"
            f"👤 <b>Имя:</b> {booking.client_name}\n"
            f"📞 <b>Телефон:</b> {booking.phone}\n"
            + (f"📝 <b>Пожелания:</b> {booking.notes}\n" if booking.notes else "")
            + f"\n⏳ Ожидайте подтверждения от администратора. "
            f"Мы свяжемся с вами в ближайшее время! 💆‍♀️"
        )

    # ─────────────────────────────────────────────────────────────────────────
    # Внутренние методы
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _format_admin_message(booking: BookingData) -> str:
        """Форматирует карточку записи для сообщения администратору."""
        tg_link = (
            f"@{booking.username}" if booking.username else f"ID: {booking.user_id}"
        )
        booking_id_str = booking.booking_id or "—"

        return (
            f"🔔 <b>Новая заявка на запись</b> [{booking_id_str}]\n"
            f"{'─' * 30}\n"
            f"🌸 <b>Услуга:</b> {booking.service}\n"
            f"📅 <b>Дата и время:</b> {booking.date_time}\n"
            f"👤 <b>Клиент:</b> {booking.client_name}\n"
            f"📞 <b>Телефон:</b> {booking.phone}\n"
            + (f"📝 <b>Пожелания:</b> {booking.notes}\n" if booking.notes else "")
            + f"💬 <b>Telegram:</b> {tg_link}\n"
            f"🕐 <b>Заявка создана:</b> {booking.created_at.strftime('%d.%m.%Y %H:%M')} UTC"
        )

    @staticmethod
    def _build_admin_keyboard(booking: BookingData) -> InlineKeyboardMarkup:
        """Инлайн-клавиатура управления записью для администратора."""
        uid = booking.user_id
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Подтвердить",
                        callback_data=f"booking:confirm:{uid}",
                    ),
                    InlineKeyboardButton(
                        text="❌ Отменить",
                        callback_data=f"booking:cancel:{uid}",
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text="🔄 Перенести",
                        callback_data=f"booking:reschedule:{uid}",
                    ),
                ],
            ]
        )


# Singleton
booking_service = BookingService()
