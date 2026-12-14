"""Task 5 tests: resolve_city, callback encode/decode, language mapping,
onboarding DB behavior."""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from schedulebot.db import init_db, make_engine, session_factory
from schedulebot.handlers import ensure_user
from schedulebot.keyboards import (
    decode_callback,
    encode_callback,
    language_from_telegram,
    language_picker,
    timezone_shortlist,
)
from schedulebot.timezone import resolve_city


class TestResolveCity:
    @pytest.mark.parametrize(
        "query,expected",
        [
            ("berlin", "Europe/Berlin"),
            ("Berlin", "Europe/Berlin"),
            ("BERLIN", "Europe/Berlin"),
            ("Берлин", "Europe/Berlin"),
            ("madrid", "Europe/Madrid"),
            ("Madrid", "Europe/Madrid"),
            ("мадрид", "Europe/Madrid"),
            ("moscow", "Europe/Moscow"),
            ("Москва", "Europe/Moscow"),
            ("moscú", "Europe/Moscow"),
            ("new york", "America/New_York"),
            ("NYC", "America/New_York"),
            ("нью-йорк", "America/New_York"),
            ("tokyo", "Asia/Tokyo"),
            ("Токио", "Asia/Tokyo"),
            ("london", "Europe/London"),
            ("лондон", "Europe/London"),
            ("dubai", "Asia/Dubai"),
            ("шанхай", "Asia/Shanghai"),
        ],
    )
    def test_known_cities(self, query, expected):
        assert resolve_city(query) == expected

    def test_iana_name_exact(self):
        assert resolve_city("Europe/Berlin") == "Europe/Berlin"
        assert resolve_city("America/Los_Angeles") == "America/Los_Angeles"

    def test_iana_name_case_insensitive(self):
        assert resolve_city("europe/berlin") == "Europe/Berlin"

    def test_unknown_returns_none(self):
        assert resolve_city("Atlantis") is None
        assert resolve_city("xyzzy plugh") is None

    def test_empty_returns_none(self):
        assert resolve_city("") is None
        assert resolve_city("   ") is None


class TestCallbackData:
    @pytest.mark.parametrize(
        "kind,value",
        [
            ("lang", "ru"),
            ("lang", "en"),
            ("tz", "Europe/Berlin"),
            ("tz", "pick"),
            ("open", "lang"),
        ],
    )
    def test_roundtrip(self, kind, value):
        data = encode_callback(kind, value)
        assert decode_callback(data) == (kind, value)

    def test_malformed_returns_none(self):
        assert decode_callback("nocolon") is None
        assert decode_callback("lang:") is None
        assert decode_callback(":en") is None
        assert decode_callback("bogus:en") is None
        assert decode_callback(None) is None
        assert decode_callback("") is None

    def test_encode_unknown_kind_raises(self):
        with pytest.raises(ValueError):
            encode_callback("nope", "x")

    def test_all_callbacks_fit_telegram_limit(self):
        # Telegram caps callback_data at 64 bytes.
        candidates = ["lang:en", "lang:ru", "lang:es", "tz:pick"]
        candidates += [b.callback_data
                       for row in timezone_shortlist().inline_keyboard
                       for b in row]
        for data in candidates:
            assert len(data.encode("utf-8")) <= 64

    def test_language_picker_covers_supported_languages(self):
        datas = sorted(
            b.callback_data
            for row in language_picker().inline_keyboard
            for b in row
        )
        assert datas == ["lang:en", "lang:es", "lang:ru"]
        for d in datas:
            assert decode_callback(d)[0] == "lang"

    def test_timezone_shortlist_has_pick_button(self):
        datas = [
            b.callback_data
            for row in timezone_shortlist().inline_keyboard
            for b in row
        ]
        assert "tz:pick" in datas
        assert any(d.startswith("tz:Europe/") for d in datas)
        for d in datas:
            assert decode_callback(d) is not None


class TestLanguageFromTelegram:
    @pytest.mark.parametrize(
        "code,expected",
        [
            ("ru", "ru"),
            ("en", "en"),
            ("es", "es"),
            ("en-US", "en"),
            ("es-MX", "es"),
            ("ru_RU", "ru"),
            ("fr", None),
            ("de-DE", None),
            (None, None),
            ("", None),
        ],
    )
    def test_mapping(self, code, expected):
        assert language_from_telegram(code) == expected


class TestEnsureUser:
    async def test_new_user_has_null_language_and_timezone(self, tmp_path):
        engine: AsyncEngine = make_engine(str(tmp_path / "t.sqlite3"))
        await init_db(engine)
        sessions = session_factory(engine)
        async with sessions() as session:
            user = await ensure_user(session, 42)
            assert user.telegram_id == 42
            assert user.language is None
            assert user.timezone is None

            again = await ensure_user(session, 42)
            assert again.telegram_id == user.telegram_id
