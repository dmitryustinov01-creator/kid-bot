from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.claude_client import process_message
from bot.handlers.evaluation import fetch_recent_logs
from bot.handlers.logs import parse_growth, store_log
from bot.keyboards import CATEGORY_TITLES, category_only_kb, main_menu_kb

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


class FixCB(CallbackData, prefix="fix"):
    log_id: int


def _fix_kb(log_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✏️ Не та категория — исправить", callback_data=FixCB(log_id=log_id))
    kb.adjust(1)
    return kb.as_markup()


async def _handle_result(message: Message, result: dict, fallback_reply: str) -> None:
    entry = result.get("entry")
    reply = result.get("reply") or fallback_reply

    if not entry:
        # Либо чистый вопрос, либо Клод не нашёл, что сохранять — просто отвечаем.
        await message.answer(reply, reply_markup=main_menu_kb())
        return

    category = entry.get("category") or "behavior"
    if category not in CATEGORY_TITLES:
        category = "behavior"

    await store_log(
        message,
        message.from_user.id,
        message.from_user.first_name,
        category,
        entry.get("note") or fallback_reply,
        entry.get("weight_kg"),
        entry.get("height_cm"),
        entry.get("occurred_at"),
        confirmation=reply,
        reply_markup_factory=_fix_kb,
    )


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
            "Проверь ANTHROPIC_API_KEY и баланс кредитов — или открой /menu и добавь вручную.",
            reply_markup=main_menu_kb(),
        )
        raise

    await _handle_result(message, result, fallback_reply="Записал.")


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
            "Проверь ANTHROPIC_API_KEY и баланс кредитов, или опиши текстом.",
            reply_markup=main_menu_kb(),
        )
        raise

    await _handle_result(message, result, fallback_reply="[Фото]")


@router.callback_query(FixCB.filter())
async def fix_category(callback: CallbackQuery, callback_data: FixCB, state: FSMContext) -> None:
    # log_id остаётся в state — bot/handlers/logs.py::start_log подхватит его и
    # обновит категорию уже сохранённой записи, не создавая новую.
    await state.update_data(fix_log_id=callback_data.log_id)
    await callback.message.edit_text("Какая категория на самом деле?", reply_markup=category_only_kb())
    await callback.answer()
