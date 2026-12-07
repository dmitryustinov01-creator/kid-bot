from __future__ import annotations

import os
from datetime import date
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
if not BOT_TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN. Токен от @BotFather — в .env локально или в Railway Variables."
    )

# Ключ с console.anthropic.com. Это ОТДЕЛЬНЫЙ аккаунт и отдельная оплата —
# не Claude.ai подписка, биллинг по токенам за каждый вызов.
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
if not ANTHROPIC_API_KEY:
    raise RuntimeError(
        "Не задан ANTHROPIC_API_KEY. Получи ключ на console.anthropic.com "
        "(привязана карта, биллинг по токенам) и впиши в .env."
    )

ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")

# Отдельная (дешёвая/быстрая) модель для автоопределения категории свободного
# текста — задача тривиальная, Sonnet для нее избыточен.
CLASSIFIER_MODEL: str = os.getenv("CLASSIFIER_MODEL", "claude-haiku-5-5")

# user_id обоих родителей через запятую. Свой id можно узнать у @userinfobot.
_raw_ids = os.getenv("ALLOWED_USER_IDS", "")
ALLOWED_USER_IDS: set[int] = {int(x) for x in _raw_ids.split(",") if x.strip()}
if not ALLOWED_USER_IDS:
    raise RuntimeError(
        "Не задан ALLOWED_USER_IDS. Узнай свой Telegram user_id у @userinfobot и впиши "
        "оба id через запятую: ALLOWED_USER_IDS=111111111,222222222"
    )

CHILD_NAME: str = os.getenv("CHILD_NAME", "ребёнок")

_birth_raw = os.getenv("CHILD_BIRTH_DATE", "")
CHILD_BIRTH_DATE: date | None = date.fromisoformat(_birth_raw) if _birth_raw else None

DB_PATH: str = os.getenv("DB_PATH", "kid_bot.db")

TIMEZONE_NAME: str = os.getenv("TIMEZONE", "Europe/Moscow")
TIMEZONE = ZoneInfo(TIMEZONE_NAME)

# Сколько последних дней логов отдавать Клоду при запросе оценки.
EVALUATION_WINDOW_DAYS: int = int(os.getenv("EVALUATION_WINDOW_DAYS", "30"))
