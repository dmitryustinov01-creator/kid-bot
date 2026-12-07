from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class LogStates(StatesGroup):
    waiting_for_note = State()


class EvaluationStates(StatesGroup):
    waiting_for_question = State()


class PendingLogStates(StatesGroup):
    """Ожидание подтверждения категории, которую бот определил сам (без кнопки)."""

    waiting_for_confirmation = State()
