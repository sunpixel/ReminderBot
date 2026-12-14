"""Keyboard builders shared across handlers."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from .i18n import SUPPORTED_LANGUAGES

TIMEZONE_SHORTLIST = [
    "Europe/London",
    "Europe/Berlin",
    "Europe/Madrid",
    "Europe/Moscow",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Sao_Paulo",
    "Asia/Dubai",
    "Asia/Tokyo",
    "Asia/Shanghai",
]


def language_picker() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for code, label in SUPPORTED_LANGUAGES.items():
        builder.button(text=label, callback_data=f"lang:{code}")
    builder.adjust(1)
    return builder.as_markup()


def timezone_shortlist() -> InlineKeyboardMarkup:
    """~12 common IANA zones, 2 per row, plus a 'type city' hint button."""
    builder = InlineKeyboardBuilder()
    for zone in TIMEZONE_SHORTLIST:
        builder.button(text=zone, callback_data=f"tz:{zone}")
    builder.button(text="🔎", callback_data="tz:pick")
    builder.adjust(2)
    return builder.as_markup()


def main_menu(lang: str) -> ReplyKeyboardMarkup:
    from .i18n import t

    builder = ReplyKeyboardBuilder()
    builder.button(text=t(lang, "menu_create_event"))
    builder.button(text=t(lang, "menu_my_events"))
    builder.button(text=t(lang, "menu_settings"))
    builder.adjust(2, 1)
    return builder.as_markup(resize_keyboard=True)


def cancel_keyboard() -> ReplyKeyboardMarkup:
    from .i18n import t

    builder = ReplyKeyboardBuilder()
    builder.button(text=t("en", "btn_cancel"))
    return builder.as_markup(resize_keyboard=True)


# --- callback-data encode/decode -------------------------------------------

CALLBACK_KINDS = ("lang", "tz", "open")


def encode_callback(kind: str, value: str) -> str:
    """Build callback_data for one of the known kinds (e.g. 'lang:ru')."""
    if kind not in CALLBACK_KINDS:
        raise ValueError(f"unknown callback kind: {kind!r}")
    return f"{kind}:{value}"


def decode_callback(data: str | None) -> tuple[str, str] | None:
    """Parse callback_data into (kind, value); None if malformed/unknown."""
    if not data:
        return None
    kind, sep, value = data.partition(":")
    if not sep or not value or kind not in CALLBACK_KINDS:
        return None
    return kind, value


def language_from_telegram(code: str | None) -> str | None:
    """Map Telegram's reported language_code to a supported lang, or None.

    'ru' -> 'ru'; 'en-US' -> 'en'; 'es-MX' -> 'es'; 'fr' -> None.
    """
    if not code:
        return None
    base = code.split("-")[0].split("_")[0].lower()
    return base if base in SUPPORTED_LANGUAGES else None