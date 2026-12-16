"""Build the inline schedule interface and run Telegram/reminder polling."""

import asyncio
import logging
from contextlib import suppress

from telegram import Bot, Update
from telegram.ext import (
    Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters,
)

from .config import Settings, load_settings
from .google_calendar import CalendarIntegration
from .calendar_sync import calendar_loop
from .db import init_db, make_engine, session_factory
from .delivery import delivery_loop
from .interface import handle_update
from .wizard import WizardStore

logger = logging.getLogger(__name__)


async def _post_init(application: Application) -> None:
    await init_db(application.bot_data["engine"])
    calendars = application.bot_data["calendars"]
    await calendars.start()
    if calendars.enabled:
        application.bot_data["calendar_task"] = asyncio.create_task(calendar_loop(application))
    application.bot_data["delivery_task"] = asyncio.create_task(delivery_loop(application))


async def _post_stop(application: Application) -> None:
    for name in ("delivery_task", "calendar_task"):
        task = application.bot_data.pop(name, None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    await application.bot_data["calendars"].stop()


async def _post_shutdown(application: Application) -> None:
    await _post_stop(application)
    await application.bot_data["engine"].dispose()


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Do not log update payloads: they can contain private message text.
    logger.error("Update handler failed", exc_info=context.error)


def build_application(settings: Settings, *, bot: Bot | None = None) -> Application:
    """Build without network I/O; initialize the database at polling startup.

    Updates run sequentially so wizard transitions and user creation cannot
    race. Each handler opens and closes its own database session.
    A bot may be injected for offline integration tests.
    """
    engine = make_engine(settings.db_path)
    builder = (Application.builder().concurrent_updates(False)
               .post_init(_post_init).post_stop(_post_stop).post_shutdown(_post_shutdown))
    builder = builder.bot(bot) if bot is not None else builder.token(settings.bot_token)
    application = builder.build()
    application.bot_data.update(
        settings=settings,
        ui_locks={},
        engine=engine,
        sessions=session_factory(engine),
        wizards=WizardStore(timeout_seconds=settings.wizard_timeout_seconds),
    )

    application.bot_data["calendars"] = CalendarIntegration(settings, application.bot_data["sessions"])
    application.add_handler(CallbackQueryHandler(handle_update))
    application.add_handler(MessageHandler(filters.TEXT, handle_update))
    application.add_error_handler(_on_error)
    return application


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # HTTP request URLs contain the bot token; do not emit them at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = load_settings()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc

    # Python 3.14 no longer creates an implicit main-thread event loop.
    # PTB's synchronous run_polling() owns startup/shutdown on this loop.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    application = None
    try:
        application = build_application(settings)
        application.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
            stop_signals=None,  # Windows does not support add_signal_handler.
            close_loop=False,
        )
    finally:
        # Also release the engine if Telegram initialization or polling fails
        # before PTB reaches its normal post_shutdown hook.
        if application is not None:
            loop.run_until_complete(application.bot_data["engine"].dispose())
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
        asyncio.set_event_loop(None)


if __name__ == "__main__":
    main()
