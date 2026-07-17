"""
utils/formatters.py

Вспомогательные функции форматирования сообщений.
"""
from __future__ import annotations

import re


def escape_html(text: str) -> str:
    """Экранирует спецсимволы HTML для Telegram parse_mode='HTML'."""
    return (
        text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
    )


def normalize_phone(phone: str) -> str:
    """
    Нормализует номер телефона к формату +7XXXXXXXXXX.
    Принимает форматы: 8XXXXXXXXXX, +7XXXXXXXXXX, 7XXXXXXXXXX, XXXXXXXXXX.
    """
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits.startswith("7"):
        return f"+{digits}"
    return phone  # Возвращаем как есть, если не распознали


def is_valid_phone(phone: str) -> bool:
    """Проверяет, что строка похожа на российский номер телефона."""
    normalized = normalize_phone(phone)
    return bool(re.match(r"^\+7\d{10}$", normalized))


def truncate(text: str, max_len: int = 200) -> str:
    """Обрезает текст до max_len символов, добавляя '...' при обрезке."""
    if len(text) <= max_len:
        return text
    return text[:max_len - 3] + "..."
