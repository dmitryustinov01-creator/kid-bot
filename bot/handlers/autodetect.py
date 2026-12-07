from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.claude_client import classify_category
from bot.handlers.evaluation import run_evaluation
from bot.handlers.logs import parse_growth, store_log
from bot.keyboards import CATEGORY_TITLES, category_only_kb, main_menu_kb
from bot.states import PendingLogStates

router = Router(name="autodetect")

# "7.2 65" / "7,2 65" — однозначно похоже на вес+рост, классификатор не нужен.
_NUMERIC_PATTERN = re.compile(r"^\s*\d+(?:[.,]\d+)?\s+\d+(?:[.,]\d+)?\s*$")

# Грубый, заведомо неполный список — чтобы не тратить вызов API и не спрашивать
# подтверждение на простые реплики, которые явно не запись в дневник.
_FILLER_PHRASES = {
    "привет", "здравствуй", "здравствуйте", "добрый день", "доброе утро",
    "добрый вечер", "спасибо", "пожалуйста", "ок", "окей", "хорошо", "ладно",
    "да", "нет", "пока", "ага", "угу", "понял", "поняла",
}


class ConfirmCB(CallbackData, prefix="confirm"):
    action: str  # save | pick


def _confirm_kb(category: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=f"✅ Сохранить как {CATEGORY_TITLES[category]}",
        callback_data=ConfirmCB(action="save"),
    )
    kb.button(text="🔄 Другая категория", callback_data=ConfirmCB(action="pick"))
    kb.adjust(1)
    return kb.as_markup()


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
        weight_kg, height_cm = parse_growth(text)  # по паттерну всегда распарсится
        note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
        await store_log(
            message, message.from_user.id, message.from_user.first_name,
            "growth", note, weight_kg, height_cm,
        )
        return

    if text.rstrip().endswith("?"):
        # Вопрос, а не запись для дневника — тот же путь, что и кнопка
        # "❓ Спросить Клода", только без необходимости сначала её нажимать.
        await run_evaluation(message, message.from_user.id, question=text)
        return

    await message.bot.send_chat_action(message.chat.id, "typing")
    try:
        category = await classify_category(text)
    except Exception as exc:
        await message.answer(
            f"Не получилось определить категорию: {type(exc).__name__}: {str(exc)[:300]}\n\n"
            "Проверь ANTHROPIC_API_KEY и баланс кредитов — выбери категорию вручную:",
            reply_markup=main_menu_kb(),
        )
        raise

    # И текст, и угаданную категорию держим в FSM, а не в callback_data: Telegram
    # ограничивает размер payload кнопки, свободный текст там не поместится.
    await state.update_data(pending_text=text, pending_category=category)
    await state.set_state(PendingLogStates.waiting_for_confirmation)
    await message.answer(
        f"Похоже на «{CATEGORY_TITLES[category]}». Сохранить сюда?",
        reply_markup=_confirm_kb(category),
    )


@router.callback_query(
    PendingLogStates.waiting_for_confirmation, ConfirmCB.filter(F.action == "save")
)
async def confirm_save(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    await callback.answer()
    await store_log(
        callback.message,
        callback.from_user.id,
        callback.from_user.first_name,
        data["pending_category"],
        data["pending_text"],
    )


@router.callback_query(
    PendingLogStates.waiting_for_confirmation, ConfirmCB.filter(F.action == "pick")
)
async def confirm_pick(callback: CallbackQuery, state: FSMContext) -> None:
    # pending_text остаётся в state — bot/handlers/logs.py::start_log проверяет
    # его и сохранит сразу с выбранной категорией, не спрашивая текст повторно.
    await callback.message.edit_text("Выбери категорию:", reply_markup=category_only_kb())
    await callback.answer()
