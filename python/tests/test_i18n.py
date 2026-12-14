"""i18n contract tests: key parity, formatting, error behavior."""

import pytest

from schedulebot.i18n import SUPPORTED_LANGUAGES, t
from schedulebot.i18n import en, ru, es

ALL_MODULES = {"en": en, "ru": ru, "es": es}


def test_supported_languages():
    assert SUPPORTED_LANGUAGES == {
        "en": "🇬🇧 English",
        "ru": "🇷🇺 Русский",
        "es": "🇪🇸 Español",
    }


def test_key_parity_across_languages():
    base = set(en.STRINGS)
    for lang, mod in ALL_MODULES.items():
        missing = base - set(mod.STRINGS)
        extra = set(mod.STRINGS) - base
        assert not missing, f"{lang} missing keys: {missing}"
        assert not extra, f"{lang} has unknown keys: {extra}"
        # every value is a non-empty string
        for key, value in mod.STRINGS.items():
            assert isinstance(value, str) and value.strip(), f"{lang}.{key} empty"


def test_t_formats_kwargs():
    result = t("en", "reminder_fired_before", offset="30", title="Dentist")
    assert "{offset}" not in result
    assert "30" in result
    assert "Dentist" in result


def test_t_unknown_key_raises():
    with pytest.raises(KeyError):
        t("en", "definitely_not_a_key")


def test_t_unknown_language_raises():
    with pytest.raises(KeyError):
        t("fr", "welcome")


def test_all_values_have_balanced_placeholders():
    """Template placeholders must match across languages (e.g. {offset})."""
    import re

    pattern = re.compile(r"\{(\w+)\}")
    for key in en.STRINGS:
        expected = set(pattern.findall(en.STRINGS[key]))
        for lang, mod in ALL_MODULES.items():
            actual = set(pattern.findall(mod.STRINGS[key]))
            assert actual == expected, f"{lang}.{key}: {actual} != {expected}"