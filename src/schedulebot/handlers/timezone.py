"""Timezone onboarding: shortlist buttons, typed city input, /timezone."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import t
from ..keyboards import decode_callback, timezone_shortlist
from ..timezone import resolve_city
from ..wizard import WizardStore
from . import ensure_user

router = Router(name="timezone")

WIZARD_KIND = "timezone"
MAX_INVALID_TRIES = 3


def _reply_target(callback: CallbackQuery) -> Message:
    """CallbackQuery and Message both support .answer; return the message
    we should attach keyboards to."""
    assert callback.message is not None
    return callback.message


async def prompt_timezone(target, session: AsyncSession, user) -> None:
    """Show the timezone shortlist; start the awaiting-city wizard step."""
    lang = user.language or "en"
    msg = _reply_target(target) if isinstance(target, CallbackQuery) else target
    await msg.answer(t(lang, "pick_timezone"), reply_markup=timezone_shortlist())


@router.callback_query(F.data.startswith("tz:"))
async def cb_timezone(
    callback: CallbackQuery, session: AsyncSession, wizards: WizardStore
):
    decoded = decode_callback(callback.data)
    if decoded is None:
        await callback.answer()
        return
    _, value = decoded

    user = await ensure_user(session, callback.from_user.id)
    lang = user.language or "en"

    if value == "pick":
        # "type your city" button: ask for free text.
        wizards.start(callback.from_user.id, WIZARD_KIND, {"fails": 0})
        wizards.update(callback.from_user.id, step="awaiting_city")
        await callback.answer()
        if callback.message is not None:
            await callback.message.answer(t(lang, "type_city_prompt"))
        return

    # A concrete IANA zone was tapped.
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        await callback.answer(t(lang, "timezone_invalid"), show_alert=True)
        return

    user.timezone = value
    await session.commit()
    wizards.cancel(callback.from_user.id)
    await callback.answer()

    await callback.message.answer(t(lang, "timezone_saved", timezone=value))
    from .start import finish_onboarding

    await finish_onboarding(callback, session, user)


@router.message(Command("timezone"))
async def cmd_timezone(
    message: Message, session: AsyncSession, wizards: WizardStore
):
    user = await ensure_user(session, message.from_user.id)
    wizards.cancel(message.from_user.id)
    await prompt_timezone(message, session, user)


@router.message(F.text & ~F.text.startswith("/"))
async def msg_city(
    message: Message, session: AsyncSession, wizards: WizardStore
):
    """Free-text city input while the timezone wizard is active."""
    st = wizards.get(message.from_user.id)
    if st is None or st.kind != WIZARD_KIND or st.step != "awaiting_city":
        return  # not our flow — let later routers handle it

    user = await ensure_user(session, message.from_user.id)
    lang = user.language or "en"

    zone = resolve_city(message.text or "")
    if zone is None:
        fails = int(st.data.get("fails", 0)) + 1
        if fails >= MAX_INVALID_TRIES:
            wizards.update(message.from_user.id, fails=0)
            await message.answer(t(lang, "timezone_invalid"))
            await message.answer(
                t(lang, "pick_timezone"), reply_markup=timezone_shortlist()
            )
        else:
            wizards.update(message.from_user.id, fails=fails)
            await message.answer(t(lang, "timezone_invalid"))
        return

    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        await message.answer(t(lang, "timezone_invalid"))
        return

    user.timezone = zone
    await session.commit()
    wizards.cancel(message.from_user.id)
    await message.answer(t(lang, "timezone_saved", timezone=zone))
    from .start import finish_onboarding

    await finish_onboarding(message, session, user)