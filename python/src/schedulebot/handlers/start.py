"""Onboarding: /start, language picker, cancel button."""

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import t
from ..keyboards import (
    decode_callback,
    language_picker,
    main_menu,
)
from ..wizard import WizardStore
from . import ensure_user
from .timezone import prompt_timezone

router = Router(name="start")


async def finish_onboarding(target, session: AsyncSession, user) -> None:
    """Show the main menu after onboarding (accepts Message or CallbackQuery)."""
    lang = user.language or "en"
    if isinstance(target, CallbackQuery):
        if target.message is not None:
            await target.message.answer(
                t(lang, "menu_main"), reply_markup=main_menu(lang)
            )
    else:
        await target.answer(t(lang, "menu_main"), reply_markup=main_menu(lang))

# All localized variants of the Cancel button text (message filters need
# the values at import time).
_CANCEL_TEXTS = frozenset(t(lang, "btn_cancel") for lang in ("en", "ru", "es"))


@router.message(CommandStart())
async def cmd_start(message: Message, session: AsyncSession, wizards: WizardStore):
    user = await ensure_user(session, message.from_user.id)
    wizards.cancel(message.from_user.id)

    if user.language is None:
        await message.answer(
            t("en", "pick_language"), reply_markup=language_picker()
        )
        return

    if user.timezone is None:
        await prompt_timezone(message, session, user)
        return

    lang = user.language
    await message.answer(t(lang, "menu_main"), reply_markup=main_menu(lang))


@router.callback_query(F.data.startswith("lang:"))
async def cb_language(
    callback: CallbackQuery, session: AsyncSession, wizards: WizardStore
):
    decoded = decode_callback(callback.data)
    if decoded is None:
        await callback.answer()
        return
    _, lang = decoded

    user = await ensure_user(session, callback.from_user.id)
    user.language = lang
    await session.commit()
    await callback.answer()

    if user.timezone is None:
        # Continue onboarding with the timezone step.
        await prompt_timezone(callback, session, user)
    else:
        lang = user.language or "en"
        if callback.message is not None:
            await callback.message.answer(
                t(lang, "menu_main"), reply_markup=main_menu(lang)
            )


@router.message(F.text.in_(_CANCEL_TEXTS))
async def msg_cancel(
    message: Message, session: AsyncSession, wizards: WizardStore
):
    """Cancel button / typed cancel: drop any active wizard, show main menu."""
    wizards.cancel(message.from_user.id)
    user = await ensure_user(session, message.from_user.id)
    lang = user.language or "en"
    await message.answer(t(lang, "menu_main"), reply_markup=main_menu(lang))