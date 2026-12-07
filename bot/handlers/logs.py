from __future__ import annotations

from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.claude_client import describe_photo, process_message
from bot.config import ALLOWED_USER_IDS
from bot.database import get_connection
from bot.handlers.evaluation import fetch_recent_logs
from bot.keyboards import CATEGORY_TITLES, CategoryCB, category_only_kb, main_menu_kb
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
    fix_log_id = data.get("fix_log_id")

    if fix_log_id is not None:
        # Сюда попадаем после "✏️ Не та категория" в автоопределении — запись уже
        # сохранена, просто меняем ей категорию, текст и дату не трогаем.
        await state.clear()
        db = get_connection()
        await db.execute(
            "UPDATE logs SET category = ? WHERE id = ?", (callback_data.category, fix_log_id)
        )
        await db.commit()
        await callback.answer()
        await callback.message.edit_text(
            f"Исправлено на «{CATEGORY_TITLES[callback_data.category]}» ✅"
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
    occurred_at: str | None = None,
    confirmation: str | None = None,
    reply_markup_factory=None,
) -> int:
    """Пишет запись в БД и шлёт подтверждение+уведомление. Возвращает id записи.

    author_id/author_name передаются явно (а не читаются из answer_target.from_user),
    потому что answer_target для коллбэков — это сообщение БОТА, а не пользователя.

    confirmation — текст подтверждения вместо дефолтного "Записано ✅" (используется
    автоопределением, чтобы показать настоящий ответ Клода, а не канцелярскую квитанцию).
    reply_markup_factory(log_id) — если задан, строит клавиатуру по id свежей записи
    (например, кнопку "исправить категорию"); иначе используется main_menu_kb()."""
    db = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    cursor = await db.execute(
        "INSERT INTO logs (author_id, category, note, weight_kg, height_cm, created_at, occurred_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (author_id, category, note, weight_kg, height_cm, now, occurred_at),
    )
    await db.commit()
    log_id = cursor.lastrowid
    markup = reply_markup_factory(log_id) if reply_markup_factory else main_menu_kb()
    await answer_target.answer(confirmation or "Записано ✅", reply_markup=markup)
    await _notify_other_parent(answer_target, author_id, author_name, category)
    return log_id


class FixCB(CallbackData, prefix="fix"):
    log_id: int


def _fix_kb(log_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✏️ Не та категория — исправить", callback_data=FixCB(log_id=log_id))
    kb.adjust(1)
    return kb.as_markup()


async def handle_claude_result(message: Message, result: dict, fallback_reply: str) -> None:
    """Общая логика для свободного ввода, что в автоопределении, что в ручном
    вводе после выбора категории кнопкой: если Клод не нашёл, что сохранять
    (чистый вопрос) — просто отвечаем его текстом; если нашёл — сохраняем с его
    же ответом как подтверждением и кнопкой лёгкой коррекции категории."""
    entry = result.get("entry")
    reply = result.get("reply") or fallback_reply
    if not entry:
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


@router.callback_query(FixCB.filter())
async def fix_category(callback: CallbackQuery, callback_data: FixCB, state: FSMContext) -> None:
    # log_id остаётся в state — start_log() подхватит его и обновит категорию
    # уже сохранённой записи, не создавая новую.
    await state.update_data(fix_log_id=callback_data.log_id)
    await callback.message.edit_text("Какая категория на самом деле?", reply_markup=category_only_kb())
    await callback.answer()


@router.message(LogStates.waiting_for_note)
async def save_log(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    category = data["category"]

    if category == "growth":
        # Рост/вес после явного выбора категории — намеренно оставлен строгим
        # парсером, без Клода: это самый частый ввод, незачем тратить вызов.
        parsed = parse_growth(message.text) if message.text else None
        if parsed is None:
            await message.answer(
                "Не понял формат. Пришли вес и рост через пробел — сначала вес в кг, "
                "потом рост в см, например: 7.2 65.\nИли отправь /menu, чтобы отменить."
            )
            return
        weight_kg, height_cm = parsed
        note = f"Вес {weight_kg:g} кг, рост {height_cm:g} см"
        await state.clear()
        await store_log(
            message, message.from_user.id, message.from_user.first_name,
            category, note, weight_kg, height_cm,
        )
        return

    if message.photo:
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
        await state.clear()
        await store_log(
            message, message.from_user.id, message.from_user.first_name,
            category, f"[Фото] {description}",
        )
        return

    if message.text:
        # Раньше тут текст сохранялся дословно, каким бы он ни был — в том числе
        # если это оказывался вопрос ("Что я писал про сон?"), а не новая запись.
        # Теперь — тот же путь через Клода, что и в автоопределении: он сам
        # отличит вопрос от новой информации и ответит по-человечески в обоих
        # случаях, а не молча запишет вопрос как заметку.
        await message.bot.send_chat_action(message.chat.id, "typing")
        try:
            history_text = await fetch_recent_logs()
            result = await process_message(text=message.text, history_text=history_text or None)
        except Exception as exc:
            await message.answer(
                f"Не получилось получить ответ от Клода: {type(exc).__name__}: {str(exc)[:300]}\n\n"
                "Проверь ANTHROPIC_API_KEY и баланс кредитов."
            )
            raise
        await state.clear()
        await handle_claude_result(message, result, fallback_reply=message.text)
        return

    await message.answer("Пришли текстом или фото.")
