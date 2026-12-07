from __future__ import annotations

from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import get_connection
from bot.keyboards import CATEGORY_TITLES, CategoryCB, main_menu_kb
from bot.states import LogStates

router = Router(name="logs")


@router.message(CommandStart())
@router.message(Command("menu"))
async def show_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Что добавляем?", reply_markup=main_menu_kb())


@router.callback_query(CategoryCB.filter())
async def start_log(
    callback: CallbackQuery, callback_data: CategoryCB, state: FSMContext
) -> None:
    await state.update_data(category=callback_data.category)
    await state.set_state(LogStates.waiting_for_note)
    title = CATEGORY_TITLES[callback_data.category]
    await callback.message.edit_text(f"{title}\n\nНапиши запись текстом:")
    await callback.answer()


@router.message(LogStates.waiting_for_note)
async def save_log(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пришли текстом, пожалуйста.")
        return

    data = await state.get_data()
    db = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "INSERT INTO logs (author_id, category, note, created_at) VALUES (?, ?, ?, ?)",
        (message.from_user.id, data["category"], message.text, now),
    )
    await db.commit()
    await state.clear()
    await message.answer("Записано ✅", reply_markup=main_menu_kb())
