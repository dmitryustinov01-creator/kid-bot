from __future__ import annotations

import io
from datetime import datetime

import matplotlib

matplotlib.use("Agg")  # без этого matplotlib пытается открыть окно — в контейнере нет дисплея
import matplotlib.pyplot as plt

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

from bot.database import get_connection
from bot.keyboards import EvalCB, main_menu_kb

router = Router(name="growth")


async def _fetch_growth_points() -> list:
    db = get_connection()
    async with db.execute(
        "SELECT weight_kg, height_cm, created_at, occurred_at FROM logs "
        "WHERE category = 'growth' AND weight_kg IS NOT NULL AND height_cm IS NOT NULL "
        "ORDER BY COALESCE(occurred_at, created_at)",
    ) as cursor:
        return await cursor.fetchall()


def _point_date(row) -> datetime:
    """occurred_at (дата, названная родителем, например «20 ноября») важнее
    created_at (момент, когда сообщение реально пришло боту) — если она есть,
    график должен показывать событие на правильном месте оси X, а не на дне
    отправки сообщения."""
    raw = row["occurred_at"] or row["created_at"]
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        # occurred_at — просто "YYYY-MM-DD" без времени; на старых Python
        # fromisoformat такое не ест, разбираем вручную на всякий случай.
        return datetime.strptime(raw[:10], "%Y-%m-%d")


def _render_chart(dates: list[datetime], weights: list[float], heights: list[float]) -> bytes:
    fig, (ax_weight, ax_height) = plt.subplots(2, 1, figsize=(7, 6), sharex=True)

    ax_weight.plot(dates, weights, marker="o", color="#2e7d32")
    ax_weight.set_ylabel("Вес, кг")
    ax_weight.grid(True, alpha=0.3)

    ax_height.plot(dates, heights, marker="o", color="#1565c0")
    ax_height.set_ylabel("Рост, см")
    ax_height.grid(True, alpha=0.3)

    fig.autofmt_xdate()
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


# Это сознательно НЕ вызывает Claude: дельты и график — чистая арифметика по
# сохранённым числам, а не то, что стоит доверять LLM (см. claude_client.py —
# там та же логика про перцентили).
@router.callback_query(EvalCB.filter(F.action == "growth_chart"))
async def growth_chart(callback: CallbackQuery) -> None:
    await callback.answer()
    rows = await _fetch_growth_points()

    if len(rows) < 2:
        have = "нет ни одного замера" if not rows else "есть только 1 замер"
        await callback.message.answer(
            f"Пока мало данных для графика — {have}, нужно минимум 2. "
            "Добавь через «📏 Рост и вес».",
            reply_markup=main_menu_kb(),
        )
        return

    dates = [_point_date(r) for r in rows]
    weights = [r["weight_kg"] for r in rows]
    heights = [r["height_cm"] for r in rows]

    png_bytes = _render_chart(dates, weights, heights)

    delta_w = weights[-1] - weights[0]
    delta_h = heights[-1] - heights[0]
    caption = (
        f"Замеров: {len(rows)}.\n"
        f"Вес: {weights[0]:g} → {weights[-1]:g} кг ({delta_w:+.1f})\n"
        f"Рост: {heights[0]:g} → {heights[-1]:g} см ({delta_h:+.1f})"
    )

    await callback.message.answer_photo(
        BufferedInputFile(png_bytes, filename="growth.png"),
        caption=caption,
        reply_markup=main_menu_kb(),
    )
