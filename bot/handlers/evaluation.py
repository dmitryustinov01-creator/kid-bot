from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.claude_client import evaluate
from bot.config import EVALUATION_WINDOW_DAYS
from bot.database import get_connection
from bot.keyboards import CATEGORY_TITLES, EvalCB, main_menu_kb
from bot.states import EvaluationStates

router = Router(name="evaluation")

MAX_MESSAGE_LENGTH = 4000


async def _fetch_recent_logs() -> str:
    db = get_connection()
    since = (datetime.now(timezone.utc) - timedelta(days=EVALUATION_WINDOW_DAYS)).isoformat()
    async with db.execute(
        "SELECT category, note, created_at FROM logs WHERE created_at >= ? ORDER BY created_at",
        (since,),
    ) as cursor:
        rows = await cursor.fetchall()

    if not rows:
        return ""

    lines = []
    for row in rows:
        date_str = row["created_at"][:10]
        title = CATEGORY_TITLES.get(row["category"], row["category"])
        lines.append(f"[{date_str}] {title}: {row['note']}")
    return "\n".join(lines)


async def _run_evaluation(answer_target: Message, user_id: int, question: str | None) -> None:
    logs_text = await _fetch_recent_logs()
    if not logs_text:
        await answer_target.answer(
            f"За последние {EVALUATION_WINDOW_DAYS} дней записей ещё нет — нечего оценивать.",
            reply_markup=main_menu_kb(),
        )
        return

    await answer_target.bot.send_chat_action(answer_target.chat.id, "typing")
    try:
        response_text = await evaluate(logs_text, question=question)
    except Exception as exc:
        await answer_target.answer(
            f"Не получилось получить оценку от Клода: {type(exc).__name__}: {str(exc)[:300]}\n\n"
            "Проверь ANTHROPIC_API_KEY и баланс кредитов на console.anthropic.com.",
            reply_markup=main_menu_kb(),
        )
        raise

    db = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    await db.execute(
        "INSERT INTO evaluations (requested_by, question, response, created_at) VALUES (?, ?, ?, ?)",
        (user_id, question, response_text, now),
    )
    await db.commit()

    for i in range(0, len(response_text), MAX_MESSAGE_LENGTH):
        await answer_target.answer(response_text[i : i + MAX_MESSAGE_LENGTH])
    await answer_target.answer("Готово.", reply_markup=main_menu_kb())


@router.callback_query(EvalCB.filter(F.action == "quick"))
async def quick_evaluation(callback: CallbackQuery) -> None:
    await callback.answer("Думаю над оценкой…")
    await _run_evaluation(callback.message, callback.from_user.id, question=None)


@router.callback_query(EvalCB.filter(F.action == "ask"))
async def ask_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(EvaluationStates.waiting_for_question)
    await callback.message.edit_text("Какой вопрос по истории записей задать Клоду?")
    await callback.answer()


@router.message(EvaluationStates.waiting_for_question)
async def ask_with_question(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пришли вопрос текстом.")
        return
    await state.clear()
    await _run_evaluation(message, message.from_user.id, question=message.text)
