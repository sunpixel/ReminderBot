"""Offline integration tests through PTB's real Application dispatcher."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from telegram import InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.ext import ExtBot
from telegram.request import BaseRequest

from schedulebot.config import Settings
from schedulebot.i18n import t
from schedulebot.keyboards import cancel_keyboard, language_picker, main_menu, timezone_shortlist
from schedulebot.main import build_application
from schedulebot.models import User


class FakeRequest(BaseRequest):
    """Minimal Bot API transport: no requests ever leave the process."""

    def __init__(self):
        self.calls = []

    @property
    def read_timeout(self):
        return 5.0

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        data = request_data.parameters if request_data else {}
        self.calls.append((endpoint, data))
        if endpoint == "getMe":
            result = {"id": 999, "is_bot": True, "first_name": "Test", "username": "test_bot"}
        elif endpoint == "sendMessage":
            result = {
                "message_id": len(self.calls), "date": 1,
                "chat": {"id": data["chat_id"], "type": "private"},
                "text": data["text"],
            }
        elif endpoint == "answerCallbackQuery":
            result = True
        else:
            raise AssertionError(f"Unexpected API method: {endpoint}")
        return 200, json.dumps({"ok": True, "result": result}).encode()


class Harness:
    def __init__(self, app, request):
        self.app = app
        self.request = request
        self.seq = 0
        self.errors = []

    async def dispatch(self, *, text=None, callback=None, uid=42, inaccessible=False):
        self.seq += 1
        user = {"id": uid, "is_bot": False, "first_name": "Tester"}
        message = {
            "message_id": self.seq, "date": 1,
            "chat": {"id": uid, "type": "private"}, "from": user,
        }
        payload = {"update_id": self.seq}
        if callback is not None:
            callback_payload = {
                "id": str(self.seq), "from": user, "chat_instance": "test",
                "data": callback,
            }
            if not inaccessible:
                callback_payload["message"] = message
            payload["callback_query"] = callback_payload
        else:
            message["text"] = text
            if text.startswith("/"):
                message["entities"] = [{"type": "bot_command", "offset": 0,
                                        "length": len(text.split()[0])}]
            payload["message"] = message
        await self.app.process_update(Update.de_json(payload, self.app.bot))
        assert not self.errors, self.errors

    async def user(self, uid=42):
        async with self.app.bot_data["sessions"]() as session:
            return await session.get(User, uid)

    @property
    def messages(self):
        return [data for endpoint, data in self.request.calls if endpoint == "sendMessage"]

    @property
    def wizards(self):
        return self.app.bot_data["wizards"]


@pytest.fixture
async def bot(tmp_path):
    request = FakeRequest()
    ext_bot = ExtBot("123456:offline-test-token", request=request, get_updates_request=FakeRequest())
    app = build_application(Settings(bot_token="unused", db_path=str(tmp_path / "bot.sqlite3")), bot=ext_bot)
    harness = Harness(app, request)

    async def collect_error(update, context):
        harness.errors.append(context.error)

    app.add_error_handler(collect_error)
    try:
        await app.initialize()
        await app.post_init(app)
        yield harness
    finally:
        await app.shutdown()
        await app.post_shutdown(app)


@pytest.mark.parametrize("lang", ["en", "ru", "es"])
async def test_full_onboarding_and_restart(bot, lang):
    await bot.dispatch(text="/start")
    assert bot.messages[-1]["text"] == t("en", "pick_language")
    assert (await bot.user()).language is None
    await bot.dispatch(callback=f"lang:{lang}")
    assert (await bot.user()).language == lang
    assert bot.messages[-1]["text"] == t(lang, "pick_timezone")
    await bot.dispatch(callback="tz:Europe/Madrid")
    user = await bot.user()
    assert user.timezone == "Europe/Madrid"
    assert bot.messages[-1]["text"] == t(lang, "menu_main")
    bot.wizards.start(42, "other")
    await bot.dispatch(text="/start")
    assert bot.wizards.get(42) is None
    assert bot.messages[-1]["text"] == t(lang, "menu_main")
    await bot.dispatch(callback="lang:en")
    assert (await bot.user()).timezone == "Europe/Madrid"
    assert bot.messages[-1]["text"] == t("en", "menu_main")


async def test_city_input_and_retry_shortlist(bot):
    await bot.dispatch(text="/start")
    await bot.dispatch(callback="lang:ru")
    # /start for a user with a language but no timezone resumes the shortlist.
    await bot.dispatch(text="/start")
    assert bot.messages[-1]["text"] == t("ru", "pick_timezone")
    await bot.dispatch(callback="tz:pick")
    for _ in range(3):
        await bot.dispatch(text="Atlantis")
    assert bot.messages[-1]["text"] == t("ru", "pick_timezone")
    assert bot.wizards.get(42).data["fails"] == 0
    await bot.dispatch(text="Берлин")
    assert (await bot.user()).timezone == "Europe/Berlin"
    assert bot.wizards.get(42) is None


@pytest.mark.parametrize("cancel", ["/cancel", *(t(lang, "btn_cancel") for lang in ("en", "ru", "es"))])
async def test_cancel_has_priority_over_city_fallback(bot, cancel):
    await bot.dispatch(callback="tz:pick")
    await bot.dispatch(text=cancel)
    assert bot.wizards.get(42) is None
    assert (await bot.user()).timezone is None
    assert bot.messages[-1]["text"] == t("en", "menu_main")


async def test_settings_commands_and_buttons(bot):
    await bot.dispatch(text="/settings")
    assert bot.messages[-1]["text"] == t("en", "settings_title")
    await bot.dispatch(callback="open:lang")
    assert bot.messages[-1]["text"] == t("en", "pick_language")
    await bot.dispatch(callback="lang:es")
    await bot.dispatch(text=t("es", "menu_settings"))
    assert bot.messages[-1]["text"] == t("es", "settings_title")
    await bot.dispatch(callback="tz:pick")
    await bot.dispatch(callback="open:tz")
    assert bot.wizards.get(42) is None
    assert bot.messages[-1]["text"] == t("es", "pick_timezone")
    await bot.dispatch(callback="tz:pick")
    await bot.dispatch(text="/timezone")
    assert bot.wizards.get(42) is None


@pytest.mark.parametrize("data", ["lang:de", "lang:", "tz:", "open:", "open:bogus"])
async def test_malformed_callbacks_are_acknowledged(bot, data):
    await bot.dispatch(callback=data)
    assert bot.request.calls[-1][0] == "answerCallbackQuery"
    user = await bot.user()
    assert user is None or user.language is None


async def test_invalid_timezone_is_not_saved(bot):
    await bot.dispatch(callback="tz:not/a/timezone")
    assert (await bot.user()).timezone is None
    endpoint, data = bot.request.calls[-1]
    assert endpoint == "answerCallbackQuery"
    assert data["show_alert"] is True


@pytest.mark.parametrize("data", ["tz:Europe/Berlin", "tz:pick", "lang:en", "open:tz"])
async def test_inaccessible_callback_message_does_not_crash(bot, data):
    await bot.dispatch(callback=data, inaccessible=True)
    assert not bot.messages
    assert any(endpoint == "answerCallbackQuery" for endpoint, _ in bot.request.calls)


async def test_city_text_without_wizard_is_ignored(bot):
    await bot.dispatch(text="Berlin")
    assert not bot.messages
    assert await bot.user() is None


async def test_users_have_independent_sessions_and_wizards(bot):
    await bot.dispatch(callback="tz:pick", uid=42)
    await bot.dispatch(callback="tz:pick", uid=43)
    await bot.dispatch(text="Tokyo", uid=43)
    assert (await bot.user(43)).timezone == "Asia/Tokyo"
    assert (await bot.user(42)).timezone is None
    assert bot.wizards.get(42) is not None
    assert bot.wizards.get(43) is None


async def test_expired_wizard_cannot_consume_city_input(bot):
    await bot.dispatch(callback="tz:pick")
    bot.wizards.get(42).started_at = datetime.now(timezone.utc) - timedelta(hours=1)
    before = len(bot.messages)
    await bot.dispatch(text="Berlin")
    assert bot.wizards.get(42) is None
    assert (await bot.user()).timezone is None
    assert len(bot.messages) == before


def test_keyboards_are_native_ptb_objects():
    assert isinstance(language_picker(), InlineKeyboardMarkup)
    assert isinstance(timezone_shortlist(), InlineKeyboardMarkup)
    assert isinstance(main_menu("en"), ReplyKeyboardMarkup)
    assert [len(row) for row in main_menu("en").keyboard] == [2, 1]
    assert cancel_keyboard("es").keyboard[0][0].text == t("es", "btn_cancel")
