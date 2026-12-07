from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.config import BOT_TOKEN
from bot.database import close_db, init_db
from bot.handlers import autodetect, evaluation, fallback, growth, logs
from bot.middlewares import AccessMiddleware

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def main() -> None:
    await init_db()

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    dp.include_router(logs.router)
    dp.include_router(growth.router)
    dp.include_router(evaluation.router)
    # autodetect должен стоять перед fallback: он ловит свободный текст без
    # активного состояния (StateFilter(None)), а fallback — это безусловный
    # catch-all, который иначе перехватит всё раньше.
    dp.include_router(autodetect.router)
    dp.include_router(fallback.router)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Бот запущен, начинаю polling")
        await dp.start_polling(bot)
    finally:
        await close_db()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
