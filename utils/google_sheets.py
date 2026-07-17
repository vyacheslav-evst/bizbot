"""
utils/google_sheets.py

Интеграция с Google Sheets через gspread.
Сохраняет записи клиентов (BookingData) в таблицу.

Требования для настройки (см. README):
  1. Создать проект в Google Cloud Console.
  2. Включить Google Sheets API + Google Drive API.
  3. Создать сервисный аккаунт → скачать JSON → положить в config/google_credentials.json.
  4. Поделиться таблицей с email сервисного аккаунта (Editor).
  5. Указать GOOGLE_SHEET_ID в .env.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Optional

import gspread
import structlog
from google.oauth2.service_account import Credentials

from config.settings import settings

if TYPE_CHECKING:
    from services.booking_service import BookingData

logger = structlog.get_logger(__name__)

# Минимальные OAuth-скоупы для работы с таблицами
SCOPES = [
    "https://spreadsheets.google.com/feeds",
    "https://www.googleapis.com/auth/drive",
]

# Заголовки столбцов таблицы — создаются автоматически при первом запуске
SHEET_HEADERS = [
    "ID записи",
    "Дата создания (UTC)",
    "Услуга",
    "Дата и время записи",
    "Имя клиента",
    "Телефон",
    "Пожелания",
    "Telegram ID",
    "Telegram Username",
    "Статус",
]


class GoogleSheetsClient:
    """
    Обёртка над gspread для асинхронного использования.
    Все синхронные вызовы gspread выполняются в executor.
    Реализует lazy-initialization: подключается при первом обращении.
    """

    def __init__(self) -> None:
        self._client: Optional[gspread.Client] = None
        self._worksheet: Optional[gspread.Worksheet] = None

    def _get_client(self) -> gspread.Client:
        """Инициализирует gspread-клиент (синхронно, вызывается из executor)."""
        if self._client is None:
            creds_path = settings.google_credentials_path
            if not creds_path.exists():
                raise FileNotFoundError(
                    f"Файл учётных данных Google не найден: {creds_path}\n"
                    "Следуйте инструкции в README для настройки сервисного аккаунта."
                )
            creds = Credentials.from_service_account_file(
                str(creds_path), scopes=SCOPES
            )
            self._client = gspread.authorize(creds)
        return self._client

    def _get_worksheet(self) -> gspread.Worksheet:
        """
        Получает лист таблицы. Если заголовков нет — создаёт их.
        (Синхронно, вызывается из executor.)
        """
        if self._worksheet is None:
            client = self._get_client()
            spreadsheet = client.open_by_key(settings.google_sheet_id)

            # Получаем или создаём лист с записями
            try:
                ws = spreadsheet.worksheet(settings.bookings_worksheet)
            except gspread.WorksheetNotFound:
                ws = spreadsheet.add_worksheet(
                    title=settings.bookings_worksheet, rows=1000, cols=len(SHEET_HEADERS)
                )
                logger.info("worksheet_created", name=settings.bookings_worksheet)

            # Проверяем наличие заголовков (первая строка)
            existing_headers = ws.row_values(1)
            if not existing_headers:
                ws.append_row(SHEET_HEADERS, value_input_option="RAW")
                logger.info("sheet_headers_created")

            self._worksheet = ws

        return self._worksheet

    async def append_booking(self, booking: "BookingData") -> int:
        """
        Добавляет запись клиента в таблицу.

        Returns:
            Номер строки, куда была добавлена запись (для формирования booking_id).

        Raises:
            Exception: при любой ошибке API Google Sheets.
        """
        loop = asyncio.get_event_loop()
        row_number = await loop.run_in_executor(
            None, self._append_booking_sync, booking
        )
        return row_number

    def _append_booking_sync(self, booking: "BookingData") -> int:
        """Синхронная запись в таблицу (выполняется в executor)."""
        ws = self._get_worksheet()

        row = [
            booking.booking_id or "—",
            booking.created_at.strftime("%d.%m.%Y %H:%M"),
            booking.service,
            booking.date_time,
            booking.client_name,
            booking.phone,
            booking.notes or "—",
            str(booking.user_id),
            f"@{booking.username}" if booking.username else "—",
            "Новая",  # Статус по умолчанию
        ]

        ws.append_row(row, value_input_option="USER_ENTERED")

        # Получаем номер последней заполненной строки
        all_values = ws.get_all_values()
        row_number = len(all_values)  # Строка с данными (включая заголовок)

        logger.info(
            "booking_appended_to_sheet",
            row=row_number,
            client=booking.client_name,
        )
        return row_number

    async def update_booking_status(
        self, booking_id: str, new_status: str
    ) -> bool:
        """
        Обновляет статус записи в таблице по booking_id.
        Ищет строку с совпадающим ID и обновляет столбец «Статус».
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, self._update_status_sync, booking_id, new_status
        )

    def _update_status_sync(self, booking_id: str, new_status: str) -> bool:
        """Синхронное обновление статуса (выполняется в executor)."""
        try:
            ws = self._get_worksheet()
            # Ищем ячейку с booking_id в первом столбце
            cell = ws.find(booking_id, in_column=1)
            if cell is None:
                logger.warning("booking_id_not_found_in_sheet", booking_id=booking_id)
                return False

            # Столбец «Статус» — последний (индекс len(SHEET_HEADERS))
            status_col = len(SHEET_HEADERS)
            ws.update_cell(cell.row, status_col, new_status)
            logger.info("booking_status_updated", booking_id=booking_id, status=new_status)
            return True
        except Exception as e:
            logger.error("update_status_error", booking_id=booking_id, error=str(e))
            return False


# Singleton — ленивая инициализация при первом обращении
sheets_client = GoogleSheetsClient()
