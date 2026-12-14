"""Keyboard builders shared across handlers."""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup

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
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=f"lang:{code}")]
        for code, label in SUPPORTED_LANGUAGES.items()
    ])


def timezone_shortlist() -> InlineKeyboardMarkup:
    """Common IANA zones, two per row, followed by a city-search button."""
    buttons = [InlineKeyboardButton(zone, callback_data=f"tz:{zone}")
               for zone in TIMEZONE_SHORTLIST]
    buttons.append(InlineKeyboardButton("🔎", callback_data="tz:pick"))
    return InlineKeyboardMarkup([buttons[i:i + 2] for i in range(0, len(buttons), 2)])


def main_menu(lang: str) -> ReplyKeyboardMarkup:
    from .i18n import t

    return ReplyKeyboardMarkup([
        [t(lang, "menu_create_event"), t(lang, "menu_my_events")],
        [t(lang, "menu_settings")],
    ], resize_keyboard=True)


def cancel_keyboard(lang: str = "en") -> ReplyKeyboardMarkup:
    from .i18n import t

    return ReplyKeyboardMarkup([[t(lang, "btn_cancel")]], resize_keyboard=True)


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