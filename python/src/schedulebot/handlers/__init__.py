"""Shared database helpers and per-update dependency scope."""

from datetime import datetime, timezone as utc_timezone
from functools import wraps

from sqlalchemy.ext.asyncio import AsyncSession
from telegram import Update
from telegram.ext import ContextTypes

from ..models import User


async def get_user(session: AsyncSession, telegram_id: int) -> User | None:
    return await session.get(User, telegram_id)


async def ensure_user(session: AsyncSession, telegram_id: int) -> User:
    """Return the user row, creating it (language/timezone unset) if new."""
    user = await session.get(User, telegram_id)
    if user is None:
        user = User(telegram_id=telegram_id, language=None, timezone=None)
        session.add(user)
        await session.commit()
    return user


def with_session(handler):
    """Open an isolated session for a native PTB update callback.

    Sessions are closed (and uncommitted work rolled back) even when a
    handler fails. Never store a live session in shared application data.
    """
    @wraps(handler)
    async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user is None:
            return
        wizards = context.bot_data["wizards"]
        wizards.expire_stale(datetime.now(utc_timezone.utc))
        async with context.bot_data["sessions"]() as session:
            return await handler(update, context, session, wizards)

    return callback
