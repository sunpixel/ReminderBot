"""Settings menu: change language or timezone after onboarding."""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import t
from ..keyboards import decode_callback, language_picker
from ..wizard import WizardStore
from . import ensure_user, with_session
from .timezone import prompt_timezone


def settings_menu(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(lang, "settings_language"), callback_data="open:lang")],
        [InlineKeyboardButton(t(lang, "settings_timezone"), callback_data="open:tz")],
    ])


@with_session
async def cmd_settings(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    user = await ensure_user(session, update.effective_user.id)
    lang = user.language or "en"
    await update.effective_message.reply_text(
        t(lang, "settings_title"), reply_markup=settings_menu(lang)
    )


@with_session
async def cb_open(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    callback = update.callback_query
    decoded = decode_callback(callback.data)
    await callback.answer()
    if decoded is None or update.effective_message is None:
        return
    user = await ensure_user(session, update.effective_user.id)
    lang = user.language or "en"
    if decoded[1] == "lang":
        wizards.cancel(user.telegram_id)
        await update.effective_message.reply_text(
            t(lang, "pick_language"), reply_markup=language_picker()
        )
    elif decoded[1] == "tz":
        wizards.cancel(user.telegram_id)
        await prompt_timezone(update, user)
