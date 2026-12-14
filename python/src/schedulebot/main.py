"""Build a python-telegram-bot Application and run long polling.

Only the existing onboarding/settings flows are wired here. Event creation
and reminder delivery have not been implemented yet.
"""

import asyncio
import logging
import re

from telegram import Bot, Update
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)

from .config import Settings, load_settings
from .db import init_db, make_engine, session_factory
from .handlers.settings import cmd_settings, cb_open
from .handlers.start import _CANCEL_TEXTS, cmd_start, cb_language, msg_cancel
from .handlers.timezone import cmd_timezone, cb_timezone, msg_city
from .i18n import SUPPORTED_LANGUAGES, t
from .wizard import WizardStore

logger = logging.getLogger(__name__)


async def _post_init(application: Application) -> None:
    await init_db(application.bot_data["engine"])


async def _post_shutdown(application: Application) -> None:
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
               .post_init(_post_init).post_shutdown(_post_shutdown))
    builder = builder.bot(bot) if bot is not None else builder.token(settings.bot_token)
    application = builder.build()
    application.bot_data.update(
        engine=engine,
        sessions=session_factory(engine),
        wizards=WizardStore(timeout_seconds=settings.wizard_timeout_seconds),
    )

    # PTB runs the first matching handler in a group. Keep commands, menu
    # buttons and callbacks ahead of the free-text city fallback.
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("cancel", msg_cancel))
    application.add_handler(CommandHandler("settings", cmd_settings))
    application.add_handler(CommandHandler("timezone", cmd_timezone))
    application.add_handler(CallbackQueryHandler(cb_language, pattern=r"^lang:"))
    application.add_handler(CallbackQueryHandler(cb_open, pattern=r"^open:"))
    application.add_handler(CallbackQueryHandler(cb_timezone, pattern=r"^tz:"))
    cancel_pattern = "^(?:" + "|".join(re.escape(s) for s in _CANCEL_TEXTS) + ")$"
    application.add_handler(MessageHandler(filters.TEXT & filters.Regex(cancel_pattern), msg_cancel))
    settings_texts = [t(lang, "menu_settings") for lang in SUPPORTED_LANGUAGES]
    settings_pattern = "^(?:" + "|".join(re.escape(s) for s in settings_texts) + ")$"
    application.add_handler(MessageHandler(filters.TEXT & filters.Regex(settings_pattern), cmd_settings))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, msg_city))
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
