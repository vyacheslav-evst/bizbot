"""
utils/rate_limiter.py

Middleware для защиты от спама.
Ограничивает количество сообщений от одного пользователя в час.
Администратор (ADMIN_CHAT_ID) не ограничивается.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Message

from config.settings import settings


class RateLimitMiddleware(BaseMiddleware):
    """
    Скользящее окно: считаем сообщения за последний час.
    Если превышен лимит — отвечаем предупреждением и не обрабатываем сообщение.
    """

    def __init__(self) -> None:
        # {user_id: deque of datetime}
        self._history: dict[int, deque] = defaultdict(lambda: deque())

    async def __call__(
        self,
        handler: Callable[[Message, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        # Пропускаем не-сообщения (callback_query и т.д.)
        if not isinstance(event, Message):
            return await handler(event, data)

        user_id = event.from_user.id if event.from_user else None
        if user_id is None:
            return await handler(event, data)

        # Администратор не ограничивается
        if user_id == settings.admin_chat_id:
            return await handler(event, data)

        now = datetime.utcnow()
        window_start = now - timedelta(hours=1)
        history = self._history[user_id]

        # Удаляем старые записи за пределами окна
        while history and history[0] < window_start:
            history.popleft()

        if len(history) >= settings.rate_limit_messages:
            await event.answer(
                f"⏳ Вы отправили слишком много сообщений. "
                f"Пожалуйста, подождите немного и попробуйте снова."
            )
            return  # Не передаём дальше

        history.append(now)
        return await handler(event, data)
