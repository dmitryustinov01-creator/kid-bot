from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.claude_client import process_message
from bot.handlers.evaluation import fetch_recent_logs
from bot.handlers.logs import handle_claude_result, parse_growth, store_log

router = Router(name="autodetect")

# "7.2 65" / "7,2 65" — однозначно похоже на вес+рост без даты или контекста:
# не тратим вызов Клода на самый частый и самый однозначный случай.
_NUMERIC_PATTERN = re.compile(r"^\s*\d+(?:[.,]\d+)?\s+\d+(?:[.,]\d+)?\s*$")

# Грубый, заведомо неполный список — чтобы не тратить вызов API на простые
# реплики, которые явно не запись в дневник и не вопрос.
_FILLER_PHRASES = {
    "привет", "здравствуй", "здравствуйте", "добрый день", "доброе утро",
    "добрый вечер", "спасибо", "пожалуйста", "ок", "окей", "хорошо", "ладно",
    "да", "нет", "пока", "ага", "угу", "понял", "поняла",
}


# StateFilter(None) — важно: это должно срабатывать ТОЛЬКО когда пользователь
# ничего конкретного не ждёт (не в середине LogStates/EvaluationStates). Раньше
# в этом месте (и только в этом) всё ловил безусловный fallback.router.
@router.message(StateFilter(None), F.text)
async def auto_detect(message: Message, state: FSMContext) -> None:
    text = message.text

    if text.strip().lower() in _FILLER_PHRASES:
        await message.answer("Не понял. Открыть меню — /menu")
        return

    if _NUMERIC_PATTERN.match(text):
        # Голый "вес рост" без даты/контекста — Клод тут не нужен вообще.
        weight_kg, height_cm = parse_growth(text)  # по паттерну всегда распарсится
        note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
        await store_log(
            message, message.from_user.id, message.from_user.first_name,
            "growth", note, weight_kg, height_cm,
        )
        return

    await message.bot.send_chat_action(message.chat.id, "typing")
    try:
        history_text = await fetch_recent_logs()
        result = await process_message(text=text, history_text=history_text or None)
    except Exception as exc:
        await message.answer(
            f"Не получилось получить ответ от Клода: {type(exc).__name__}: {str(exc)[:300]}\n\n"
            "Проверь ANTHROPIC_API_KEY и баланс кредитов — или открой /menu и добавь вручную."
        )
        raise

    await handle_claude_result(message, result, fallback_reply="Записал.")


@router.message(StateFilter(None), F.photo)
async def auto_detect_photo(message: Message) -> None:
    photo = message.photo[-1]
    image_buf = await message.bot.download(photo.file_id)

    await message.bot.send_chat_action(message.chat.id, "typing")
    try:
        history_text = await fetch_recent_logs()
        result = await process_message(
            image_bytes=image_buf.read(),
            caption=message.caption,
            history_text=history_text or None,
        )
    except Exception as exc:
        await message.answer(
            f"Не получилось обработать фото: {type(exc).__name__}: {str(exc)[:300]}\n\n"
            "Проверь ANTHROPIC_API_KEY и баланс кредитов, или опиши текстом."
        )
        raise

    await handle_claude_result(message, result, fallback_reply="[Фото]")
