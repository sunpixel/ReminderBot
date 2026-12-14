"""Onboarding: /start, language picker, and cancellation."""

from telegram import Update
from telegram.ext import ContextTypes
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import SUPPORTED_LANGUAGES, t
from ..keyboards import decode_callback, language_picker, main_menu
from ..models import User
from ..wizard import WizardStore
from . import ensure_user, with_session
from .timezone import prompt_timezone

_CANCEL_TEXTS = frozenset(t(lang, "btn_cancel") for lang in SUPPORTED_LANGUAGES)


async def finish_onboarding(update: Update, user: User) -> None:
    lang = user.language or "en"
    if update.effective_message is not None:
        await update.effective_message.reply_text(
            t(lang, "menu_main"), reply_markup=main_menu(lang)
        )


@with_session
async def cmd_start(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    user = await ensure_user(session, update.effective_user.id)
    wizards.cancel(user.telegram_id)
    if user.language is None:
        await update.effective_message.reply_text(
            t("en", "pick_language"), reply_markup=language_picker()
        )
    elif user.timezone is None:
        await prompt_timezone(update, user)
    else:
        await finish_onboarding(update, user)


@with_session
async def cb_language(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    callback = update.callback_query
    decoded = decode_callback(callback.data)
    if decoded is None or decoded[1] not in SUPPORTED_LANGUAGES:
        await callback.answer()
        return
    user = await ensure_user(session, update.effective_user.id)
    user.language = decoded[1]
    await session.commit()
    await callback.answer()
    if user.timezone is None:
        await prompt_timezone(update, user)
    else:
        await finish_onboarding(update, user)


@with_session
async def msg_cancel(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    session: AsyncSession, wizards: WizardStore,
) -> None:
    wizards.cancel(update.effective_user.id)
    user = await ensure_user(session, update.effective_user.id)
    await finish_onboarding(update, user)
