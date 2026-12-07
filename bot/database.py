from __future__ import annotations

import aiosqlite

from bot.config import DB_PATH

_connection: aiosqlite.Connection | None = None


async def _ensure_column(
    conn: aiosqlite.Connection, table: str, column: str, col_type: str
) -> None:
    """Докатывает колонку в уже существующую таблицу, если её там ещё нет.

    Нужно потому, что эта БД уже развёрнута на Railway со старой схемой —
    CREATE TABLE IF NOT EXISTS её не тронет."""
    async with conn.execute(f"PRAGMA table_info({table})") as cursor:
        existing = {row["name"] for row in await cursor.fetchall()}
    if column not in existing:
        await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


async def init_db() -> aiosqlite.Connection:
    """Открывает соединение с БД, создаёт таблицы и докатывает недостающие колонки."""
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
            weight_kg REAL,
            height_cm REAL,
            created_at TEXT NOT NULL,
            occurred_at TEXT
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
    # Апгрейд уже существующей (развёрнутой) БД, в которой этих колонок нет.
    await _ensure_column(_connection, "logs", "weight_kg", "REAL")
    await _ensure_column(_connection, "logs", "height_cm", "REAL")
    # occurred_at — дата события, если родитель назвал другую дату, чем сегодня
    # (например, "20 ноября"); NULL означает "смотреть на created_at".
    await _ensure_column(_connection, "logs", "occurred_at", "TEXT")
    await _connection.commit()
    return _connection


def get_connection() -> aiosqlite.Connection:
    if _connection is None:
        raise RuntimeError("БД ещё не инициализирована — вызови init_db() в main.py")
    return _connection


async def close_db() -> None:
    if _connection is not None:
        await _connection.close()
