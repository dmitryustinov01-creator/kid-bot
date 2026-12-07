from __future__ import annotations

import aiosqlite

from bot.config import DB_PATH

_connection: aiosqlite.Connection | None = None


async def init_db() -> aiosqlite.Connection:
    """Открывает соединение с БД и создаёт таблицы, если их нет."""
    global _connection
    _connection = await aiosqlite.connect(DB_PATH)
    _connection.row_factory = aiosqlite.Row
    await _connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            author_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_logs_category_date
            ON logs (category, created_at);

        CREATE TABLE IF NOT EXISTS evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requested_by INTEGER NOT NULL,
            question TEXT,
            response TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    await _connection.commit()
    return _connection


def get_connection() -> aiosqlite.Connection:
    if _connection is None:
        raise RuntimeError("БД ещё не инициализирована — вызови init_db() в main.py")
    return _connection


async def close_db() -> None:
    if _connection is not None:
        await _connection.close()
