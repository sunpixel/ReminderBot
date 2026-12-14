"""i18n: message templates in EN/RU/ES. No runtime fallbacks — every key
must exist in every language (enforced by tests/test_i18n.py)."""

from . import en, es, ru

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "🇬🇧 English",
    "ru": "🇷🇺 Русский",
    "es": "🇪🇸 Español",
}

_TRANSLATIONS = {"en": en.STRINGS, "ru": ru.STRINGS, "es": es.STRINGS}


def t(lang: str, key: str, **kwargs) -> str:
    """Return the formatted template for `key` in `lang`.

    Raises KeyError for unknown language or unknown key.
    """
    try:
        strings = _TRANSLATIONS[lang]
    except KeyError:
        raise KeyError(f"unknown language: {lang!r}") from None
    try:
        template = strings[key]
    except KeyError:
        raise KeyError(f"unknown i18n key: {key!r}") from None
    return template.format(**kwargs)