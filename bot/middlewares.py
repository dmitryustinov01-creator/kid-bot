from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User

from bot.config import ALLOWED_USER_IDS


class AccessMiddleware(BaseMiddleware):
    """Пускает только двух родителей из ALLOWED_USER_IDS, остальных отсекает молча."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None or user.id not in ALLOWED_USER_IDS:
            if hasattr(event, "answer"):
                await event.answer("Этот бот приватный.")
            return None
        return await handler(event, data)
