"""Handler routers + shared DB helpers."""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User

__all__ = ["ensure_user", "get_user", "start_router", "timezone_router", "settings_router"]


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


def _lazy_routers():
    from .settings import router as settings_router
    from .start import router as start_router
    from .timezone import router as timezone_router

    return start_router, timezone_router, settings_router


start_router, timezone_router, settings_router = _lazy_routers()