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
    data = await state.get_data()
    pending_text = data.get("pending_text")

    if pending_text is not None:
        # Сюда попадаем после "🔄 Другая категория" в автоопределении — текст
        # уже есть, спрашивать его снова не нужно, просто сохраняем с новой
        # категорией. callback.from_user — это человек, который жмёт кнопку
        # сейчас (не обязательно автор исходного сообщения, если вдруг жмёт
        # второй родитель) — именно его и пишем автором.
        await state.clear()
        category = callback_data.category
        weight_kg = height_cm = None
        if category == "growth":
            parsed = parse_growth(pending_text)
            if parsed is None:
                await callback.answer()
                await callback.message.edit_text(
                    "Это не похоже на «вес рост» (два числа) — открой /menu и добавь "
                    "через «📏 Рост и вес» обычным способом."
                )
                return
            weight_kg, height_cm = parsed
            note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
        else:
            note = pending_text
        await callback.answer()
        await store_log(
            callback.message,
            callback.from_user.id,
            callback.from_user.first_name,
            category,
            note,
            weight_kg,
            height_cm,
        )
        return

    await state.update_data(category=callback_data.category)
    await state.set_state(LogStates.waiting_for_note)
    title = CATEGORY_TITLES[callback_data.category]
    if callback_data.category == "growth":
        prompt = f"{title}\n\nПришли вес (кг) и рост (см) через пробел.\nНапример: 7.2 65"
    else:
        prompt = f"{title}\n\nНапиши запись текстом или пришли фото (можно с подписью):"
    await callback.message.edit_text(prompt)
    await callback.answer()


def parse_growth(text: str) -> tuple[float, float] | None:
    """Пытается разобрать 'вес рост' из свободного текста. None — не похоже."""
    parts = text.replace(",", ".").split()
    if len(parts) != 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None


async def _notify_other_parent(
    answer_target: Message, author_id: int, author_name: str | None, category: str
) -> None:
    """Короткое уведомление второму родителю, что в дневник добавили запись.

    Не блокирует сохранение: если второй пользователь ещё не писал боту
    (send_message на незнакомый chat_id упадёт), просто молча пропускаем."""
    other_ids = [uid for uid in ALLOWED_USER_IDS if uid != author_id]
    if not other_ids:
        return
    author = author_name or "Партнёр"
    title = CATEGORY_TITLES[category]
    for uid in other_ids:
        try:
            await answer_target.bot.send_message(uid, f"👤 {author} добавил(а) запись: {title}")
        except Exception:
            pass


async def store_log(
    answer_target: Message,
    author_id: int,
    author_name: str | None,
    category: str,
    note: str,
    weight_kg: float | None = None,
    height_cm: float | None = None,
) -> None:
    """Пишет запись в БД и шлёт подтверждение+уведомление.

    author_id/author_name передаются явно (а не читаются из answer_target.from_user),
    потому что answer_target для коллбэков — это сообщение БОТА, а не пользователя."""
    db = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "INSERT INTO logs (author_id, category, note, weight_kg, height_cm, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (author_id, category, note, weight_kg, height_cm, now),
    )
    await db.commit()
    await answer_target.answer("Записано ✅", reply_markup=main_menu_kb())
    await _notify_other_parent(answer_target, author_id, author_name, category)


@router.message(LogStates.waiting_for_note)
async def save_log(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    category = data["category"]
    weight_kg: float | None = None
    height_cm: float | None = None

    if category == "growth":
        parsed = parse_growth(message.text) if message.text else None
        if parsed is None:
            await message.answer(
                "Не понял формат. Пришли вес и рост через пробел — сначала вес в кг, "
                "потом рост в см, например: 7.2 65.\nИли отправь /menu, чтобы отменить."
            )
            return
        weight_kg, height_cm = parsed
        note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
    elif message.photo:
        photo = message.photo[-1]
        image_buf = await message.bot.download(photo.file_id)
        await message.bot.send_chat_action(message.chat.id, "typing")
        try:
            description = await describe_photo(image_buf.read(), caption=message.caption)
        except Exception as exc:
            await message.answer(
                f"Не получилось обработать фото: {type(exc).__name__}: {str(exc)[:300]}\n\n"
                "Проверь ANTHROPIC_API_KEY и баланс кредитов, или опиши текстом."
            )
            raise
        note = f"[Фото] {description}"
    elif message.text:
        note = message.text
    else:
        await message.answer("Пришли текстом или фото.")
        return

    await state.clear()
    await store_log(
        message, message.from_user.id, message.from_user.first_name, category, note, weight_kg, height_cm
    )
