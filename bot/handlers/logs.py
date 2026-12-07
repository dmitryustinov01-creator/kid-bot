from __future__ import annotations

from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.claude_client import describe_photo
from bot.config import ALLOWED_USER_IDS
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
    if callback_data.category == "growth":
        prompt = f"{title}\n\nПришли вес (кг) и рост (см) через пробел.\nНапример: 7.2 65"
    else:
        prompt = f"{title}\n\nНапиши запись текстом или пришли фото (можно с подписью):"
    await callback.message.edit_text(prompt)
    await callback.answer()


async def _notify_other_parent(message: Message, category: str) -> None:
    """Короткое уведомление второму родителю, что в дневник добавили запись.

    Не блокирует сохранение: если второй пользователь ещё не писал боту
    (send_message на незнакомый chat_id упадёт), просто молча пропускаем."""
    other_ids = [uid for uid in ALLOWED_USER_IDS if uid != message.from_user.id]
    if not other_ids:
        return
    author = message.from_user.first_name or "Партнёр"
    title = CATEGORY_TITLES[category]
    for uid in other_ids:
        try:
            await message.bot.send_message(uid, f"👤 {author} добавил(а) запись: {title}")
        except Exception:
            pass


@router.message(LogStates.waiting_for_note)
async def save_log(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    category = data["category"]
    weight_kg: float | None = None
    height_cm: float | None = None

    if category == "growth":
        if not message.text:
            await message.answer("Пришли вес и рост текстом, например: 7.2 65")
            return
        parts = message.text.replace(",", ".").split()
        if len(parts) != 2:
            await message.answer(
                "Не понял формат. Пришли вес и рост через пробел, например: 7.2 65"
            )
            return
        try:
            weight_kg, height_cm = float(parts[0]), float(parts[1])
        except ValueError:
            await message.answer("Не похоже на два числа. Пример: 7.2 65")
            return
        note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
    elif message.photo:
        photo = message.photo[-1]
        image_buf = await message.bot.download(photo.file_id)
        await message.bot.send_chat_action(message.chat.id, "typing")
        try:
            description = await describe_photo(image_buf.read(), caption=message.caption)
        except Exception:
            await message.answer(
                "Не получилось обработать фото — проверь ANTHROPIC_API_KEY и попробуй ещё раз, "
                "или опиши текстом."
            )
            raise
        note = f"[Фото] {description}"
    elif message.text:
        note = message.text
    else:
        await message.answer("Пришли текстом или фото.")
        return

    db = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "INSERT INTO logs (author_id, category, note, weight_kg, height_cm, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (message.from_user.id, category, note, weight_kg, height_cm, now),
    )
    await db.commit()
    await state.clear()
    await message.answer("Записано ✅", reply_markup=main_menu_kb())
    await _notify_other_parent(message, category)
