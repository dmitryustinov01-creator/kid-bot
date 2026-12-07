from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


class CategoryCB(CallbackData, prefix="cat"):
    category: str


class EvalCB(CallbackData, prefix="eval"):
    action: str  # quick | ask


CATEGORY_TITLES = {
    "growth": "📏 Рост и вес",
    "health": "🤒 Здоровье и симптомы",
    "milestone": "⭐ Развитие и вехи",
    "behavior": "🧸 Поведение и заметки",
    "sleep": "😴 Сон",
}


def category_only_kb() -> InlineKeyboardMarkup:
    """Только категории, без кнопок оценки — используется при ручной коррекции
    категории, которую бот определил сам, чтобы не терять текст заметки."""
    kb = InlineKeyboardBuilder()
    for key, title in CATEGORY_TITLES.items():
        kb.button(text=title, callback_data=CategoryCB(category=key))
    kb.adjust(1)
    return kb.as_markup()


def main_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for key, title in CATEGORY_TITLES.items():
        kb.button(text=title, callback_data=CategoryCB(category=key))
    kb.button(text="📈 Динамика роста", callback_data=EvalCB(action="growth_chart"))
    kb.button(text="📊 Оценка за период", callback_data=EvalCB(action="quick"))
    kb.button(text="❓ Спросить Клода", callback_data=EvalCB(action="ask"))
    kb.adjust(1)
    return kb.as_markup()
