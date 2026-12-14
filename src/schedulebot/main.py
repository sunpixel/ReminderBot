"""Application entry point: build bot, wire routers, start long polling.

Scheduler wiring and recovery tasks are added in Task 8; this runs
onboarding handlers only for now.
"""

import asyncio
import logging

from aiogram import Bot, Dispatcher

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from .config import Settings, load_settings
from .db import init_db, make_engine, session_factory
from .handlers import settings_router, start_router, timezone_router
from .wizard import WizardStore

logger = logging.getLogger(__name__)


def build_dispatcher(
    sessions: async_sessionmaker, wizards: WizardStore
) -> Dispatcher:
    """Create the Dispatcher with DB session + wizard store injection."""
    dp = Dispatcher(wizards=wizards)

    @dp.update.outer_middleware()
    async def session_middleware(handler, event, data):
        async with sessions() as session:
            data["session"] = session
            return await handler(event, data)

    # Order matters: cancel + language callbacks first, then timezone,
    # then the catch-all free-text city handler (registered last via the
    # timezone router being included before settings).
    dp.include_router(start_router)
    dp.include_router(settings_router)
    dp.include_router(timezone_router)
    return dp


async def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings: Settings = load_settings()

    engine: AsyncEngine = make_engine(settings.db_path)
    await init_db(engine)
    sessions = session_factory(engine)
    wizards = WizardStore(timeout_seconds=settings.wizard_timeout_seconds)

    bot = Bot(settings.bot_token)
    dp = build_dispatcher(sessions, wizards)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await engine.dispose()


def main() -> None:
    try:
        asyncio.run(run())
    except RuntimeError as exc:
        # load_settings() raises RuntimeError when BOT_TOKEN is missing.
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()