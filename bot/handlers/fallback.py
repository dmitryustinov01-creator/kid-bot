from __future__ import annotations

from aiogram import Router
from aiogram.types import Message

router = Router(name="fallback")


@router.message()
async def unknown_message(message: Message) -> None:
    await message.answer("Не понял. Открыть меню — /menu")
