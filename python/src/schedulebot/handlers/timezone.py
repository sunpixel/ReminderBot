"""Timezone onboarding: shortlist buttons, typed city input, /timezone."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import Update
from telegram.ext import ContextTypes
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import t
from ..keyboards import decode_callback, timezone_shortlist
from ..models import User
from ..timezone import resolve_city
from ..wizard import WizardStore
from . import ensure_user, with_session

WIZARD_KIND = "timezone"
MAX_INVALID_TRIES = 3


async def prompt_timezone(update: Update, user: User) -> None:
    """Show the shortlist; the search button starts the city-input step."""
    if update.effective_message is not None:
        await update.effective_message.reply_text(
            t(user.language or "en", "pick_timezone"),
            reply_markup=timezone_shortlist(),
        )


@with_session
async def cb_timezone(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    callback = update.callback_query
    decoded = decode_callback(callback.data)
    if decoded is None or update.effective_message is None:
        await callback.answer()
        return
    value = decoded[1]
    user = await ensure_user(session, update.effective_user.id)
    lang = user.language or "en"
    if value == "pick":
        wizards.start(user.telegram_id, WIZARD_KIND, {"fails": 0})
        wizards.update(user.telegram_id, step="awaiting_city")
        await callback.answer()
        await update.effective_message.reply_text(t(lang, "type_city_prompt"))
        return
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        await callback.answer(t(lang, "timezone_invalid"), show_alert=True)
        return
    user.timezone = value
    await session.commit()
    wizards.cancel(user.telegram_id)
    await callback.answer()
    await update.effective_message.reply_text(t(lang, "timezone_saved", timezone=value))
    from .start import finish_onboarding

    await finish_onboarding(update, user)


@with_session
async def cmd_timezone(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    user = await ensure_user(session, update.effective_user.id)
    wizards.cancel(user.telegram_id)
    await prompt_timezone(update, user)


@with_session
async def msg_city(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    st = wizards.get(update.effective_user.id)
    if st is None or st.kind != WIZARD_KIND or st.step != "awaiting_city":
        return
    user = await ensure_user(session, update.effective_user.id)
    lang = user.language or "en"
    message = update.effective_message
    zone = resolve_city(message.text or "")
    if zone is None:
        fails = int(st.data.get("fails", 0)) + 1
        wizards.update(user.telegram_id, fails=0 if fails >= MAX_INVALID_TRIES else fails)
        await message.reply_text(t(lang, "timezone_invalid"))
        if fails >= MAX_INVALID_TRIES:
            await prompt_timezone(update, user)
        return
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        await message.reply_text(t(lang, "timezone_invalid"))
        return
    user.timezone = zone
    await session.commit()
    wizards.cancel(user.telegram_id)
    await message.reply_text(t(lang, "timezone_saved", timezone=zone))
    from .start import finish_onboarding

    await finish_onboarding(update, user)
