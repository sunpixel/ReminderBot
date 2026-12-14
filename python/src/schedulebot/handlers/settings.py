"""Settings menu: change language or timezone after onboarding."""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import t
from ..keyboards import decode_callback
from ..wizard import WizardStore
from . import ensure_user

router = Router(name="settings")


def settings_menu(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "settings_language"),
                                  callback_data="open:lang")],
            [InlineKeyboardButton(text=t(lang, "settings_timezone"),
                                  callback_data="open:tz")],
        ]
    )


@router.message(Command("settings"))
async def cmd_settings(
    message: Message, session: AsyncSession, wizards: WizardStore
):
    user = await ensure_user(session, message.from_user.id)
    lang = user.language or "en"
    await message.answer(t(lang, "settings_title"), reply_markup=settings_menu(lang))


@router.callback_query(F.data.startswith("open:"))
async def cb_open(
    callback: CallbackQuery, session: AsyncSession, wizards: WizardStore
):
    decoded = decode_callback(callback.data)
    if decoded is None or callback.message is None:
        await callback.answer()
        return
    _, what = decoded

    user = await ensure_user(session, callback.from_user.id)
    lang = user.language or "en"

    if what == "lang":
        from ..keyboards import language_picker

        await callback.answer()
        await callback.message.answer(t(lang, "pick_language"),
                                      reply_markup=language_picker())
    elif what == "tz":
        from .timezone import prompt_timezone

        await callback.answer()
        await prompt_timezone(callback, session, user)