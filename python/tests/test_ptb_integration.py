"""Offline flows through PTB's real dispatcher; no Telegram connection."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from telegram import Update
from telegram.ext import ExtBot
from telegram.request import BaseRequest

from schedulebot import service
from schedulebot.config import Settings
from schedulebot.delivery import delivery_tick
from schedulebot.i18n import t
from schedulebot.main import build_application
from schedulebot.models import ChatState, Event, Notification, User

UTC = timezone.utc


class FakeRequest(BaseRequest):
    def __init__(self):
        self.calls = []
        self.visible = {}
        self.seq = 10000
        self.fail_next_send = False
        self.fail_next_edit = False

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
        elif endpoint in ("sendMessage", "editMessageText"):
            if endpoint == "sendMessage" and self.fail_next_send:
                self.fail_next_send = False
                return 400, json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: test send failure"}).encode()
            if endpoint == "editMessageText" and self.fail_next_edit:
                self.fail_next_edit = False
                return 400, json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: message to edit not found"}).encode()
            self.seq += 1
            mid = self.seq if endpoint == "sendMessage" else data["message_id"]
            self.visible[(data["chat_id"], mid)] = data
            result = {"message_id": mid, "date": 1, "chat": {"id": data["chat_id"], "type": "private"}, "text": data["text"]}
        elif endpoint == "deleteMessage":
            self.visible.pop((data["chat_id"], data["message_id"]), None)
            result = True
        elif endpoint == "answerCallbackQuery":
            result = True
        else:
            raise AssertionError(f"Unexpected API method: {endpoint}")
        return 200, json.dumps({"ok": True, "result": result}).encode()


class Harness:
    def __init__(self, app, request):
        self.app, self.request, self.seq, self.errors = app, request, 0, []

    async def dispatch(self, *, text=None, callback=None, uid=42, inaccessible=False):
        self.seq += 1
        user = {"id": uid, "is_bot": False, "first_name": "Tester <&>"}
        payload = {"update_id": self.seq}
        message = {"message_id": self.seq, "date": int(datetime.now(UTC).timestamp()),
                   "chat": {"id": uid, "type": "private"}, "from": user}
        if callback is not None:
            payload["callback_query"] = {"id": str(self.seq), "from": user, "chat_instance": "test", "data": callback}
            if not inaccessible:
                payload["callback_query"]["message"] = message
        else:
            message["text"] = text
            if text.startswith("/"):
                message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
            payload["message"] = message
        await self.app.process_update(Update.de_json(payload, self.app.bot))
        assert not self.errors, self.errors

    async def user(self, uid=42):
        async with self.app.bot_data["sessions"]() as session:
            return await session.get(User, uid)

    async def state(self, uid=42):
        async with self.app.bot_data["sessions"]() as session:
            return await session.get(ChatState, uid)

    async def onboard(self, uid=42, lang="en"):
        await self.dispatch(text="/start", uid=uid)
        await self.dispatch(callback=f"lang:{lang}", uid=uid)
        await self.dispatch(callback="tz:UTC", uid=uid)
        await self.dispatch(callback="home", uid=uid)

    def screen(self, uid=42):
        return list(data for (chat, _), data in self.request.visible.items() if chat == uid)[0]

    async def create(self, title="Dentist", recurrence="none", minutes=10, notes=None):
        await self.dispatch(callback="create")
        await self.dispatch(callback="mode:guided")
        await self.dispatch(text=title)
        await self.dispatch(**({"callback": "notes:skip"} if notes is None else {"text": notes}))
        await self.dispatch(callback=f"quick:{minutes}")
        await self.dispatch(callback=f"rec:{recurrence}")
        await self.dispatch(callback="lead:0")
        await self.dispatch(callback="save")
        async with self.app.bot_data["sessions"]() as session:
            return (await session.scalars(select(Event).order_by(Event.id.desc()))).first()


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
        await app.post_stop(app)  # advance reminder ticks explicitly in tests
        yield harness
    finally:
        await app.shutdown()
        await app.post_shutdown(app)


def assert_home_button(screen, lang="en"):
    from schedulebot.ui_strings import ui
    buttons = [button for row in screen["reply_markup"]["inline_keyboard"] for button in row]
    home = [button for button in buttons if button.get("callback_data") == "home"]
    assert len(home) == 1
    assert home[0]["text"] == ui(lang, "home")


@pytest.mark.parametrize("actions", [
    ["settings"], ["open:lang"], ["open:tz"], ["tz:pick"], ["events:0"], ["create"],
    ["mode:text"], ["mode:guided"],
    ["mode:guided", "text:Dentist"],
    ["mode:guided", "text:Dentist", "notes:skip"],
    ["mode:guided", "text:Dentist", "notes:skip", "quick:10"],
    ["mode:guided", "text:Dentist", "notes:skip", "quick:10", "rec:none"],
    ["mode:guided", "text:Dentist", "notes:skip", "quick:10", "rec:none", "lead:0"],
    ["mode:guided", "text:Dentist", "notes:skip", "text:2000-01-01 12:00"],
])
async def test_home_cancels_from_every_screen(bot, actions):
    await bot.onboard()
    original_id = (await bot.state()).main_message_id
    for action in actions:
        await bot.dispatch(**({"text": action[5:]} if action.startswith("text:") else {"callback": action}))
        assert_home_button(bot.screen())
    await bot.dispatch(callback="home")
    assert bot.app.bot_data["wizards"].get(42) is None
    assert bot.screen()["text"] == t("en", "menu_main")
    assert (await bot.state()).main_message_id == original_id
    async with bot.app.bot_data["sessions"]() as session:
        assert list(await session.scalars(select(Event))) == []
    # A queued old save callback cannot save the discarded draft.
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        assert list(await session.scalars(select(Event))) == []


async def test_home_during_onboarding_and_cancel_command(bot):
    await bot.dispatch(text="/start")
    assert_home_button(bot.screen())
    await bot.dispatch(callback="home")
    assert bot.screen()["text"] == t("en", "menu_main")
    await bot.dispatch(callback="create")
    assert bot.screen()["text"] == t("en", "pick_language")
    await bot.dispatch(callback="lang:en")
    assert_home_button(bot.screen())
    await bot.dispatch(callback="tz:pick")
    await bot.dispatch(text="/cancel")
    assert bot.app.bot_data["wizards"].get(42) is None
    assert bot.screen()["text"] == t("en", "menu_main")
    assert (await bot.user()).timezone is None


async def test_home_from_edit_delete_and_notifications_preserves_saved_data(bot):
    await bot.onboard()
    event = await bot.create()
    for action in (f"event:{event.id}", f"delete:{event.id}", f"edit:{event.id}"):
        await bot.dispatch(callback=action)
        assert_home_button(bot.screen())
        await bot.dispatch(callback="home")
        assert bot.app.bot_data["wizards"].get(42) is None
    await due_event(bot, "Pending reminder")
    await fire(bot)
    state = await bot.state()
    digest = bot.request.visible[(42, state.notification_message_id)]
    assert_home_button(digest)
    await bot.dispatch(callback="mode:guided")
    await bot.dispatch(callback="home")  # same callback when pressed in the digest
    assert bot.screen()["text"] == t("en", "menu_main")
    assert (await bot.state()).notification_message_id == state.notification_message_id
    async with bot.app.bot_data["sessions"]() as session:
        assert await session.get(Event, event.id) is not None
        assert await service.list_pending(session, 42, datetime.now(UTC))


@pytest.mark.parametrize("lang", ["en", "ru", "es"])
async def test_onboarding_settings_single_message_and_deleted_inputs(bot, lang):
    await bot.onboard(lang=lang)
    state = await bot.state()
    assert len(bot.request.visible) == 1
    assert "inline_keyboard" in bot.screen()["reply_markup"]
    assert (await bot.user()).timezone == "UTC"
    assert (await bot.user()).language == lang
    await bot.dispatch(callback="settings")
    assert t(lang, "settings_title") in bot.screen()["text"]
    await bot.dispatch(callback="open:tz")
    await bot.dispatch(callback="tz:pick")
    await bot.dispatch(text="Berlin")
    assert (await bot.user()).timezone == "Europe/Berlin"
    assert (await bot.state()).main_message_id == state.main_message_id
    assert len(bot.request.visible) == 1
    assert any(method == "deleteMessage" and data["message_id"] == bot.seq for method, data in bot.request.calls)
    await bot.dispatch(callback="open:lang")
    await bot.dispatch(callback="lang:es")
    assert (await bot.user()).language == "es"


async def test_guided_create_confirm_save_and_delete(bot):
    await bot.onboard()
    event = await bot.create("Dentist", "weekly")
    assert event.title == "Dentist"
    assert event.recurrence == "weekly"
    assert "Dentist" in bot.screen()["text"]
    assert len(bot.request.visible) == 1
    await bot.dispatch(callback=f"delete:{event.id}")
    async with bot.app.bot_data["sessions"]() as session:
        assert await session.get(Event, event.id) is not None
    await bot.dispatch(callback=f"destroy:{event.id}")
    async with bot.app.bot_data["sessions"]() as session:
        assert await session.get(Event, event.id) is None


async def test_natural_language_and_edit(bot):
    await bot.onboard()
    await bot.dispatch(text="Dentist tomorrow at 15:00")
    await bot.dispatch(callback="rec:none")
    await bot.dispatch(callback="lead:30")
    # Confirmation must not save yet.
    async with bot.app.bot_data["sessions"]() as session:
        assert list(await session.scalars(select(Event))) == []
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        event = (await session.scalars(select(Event))).one()
        ident = event.id
    await bot.dispatch(callback=f"edit:{ident}")
    for field, action in [("title", {"text": "New dentist"}),
                          ("when", {"text": "2035-12-25 18:30"}),
                          ("recurrence", {"callback": "rec:monthly"}),
                          ("reminder", {"callback": "lead:10"})]:
        await bot.dispatch(callback=f"field:{ident}:{field}")
        await bot.dispatch(**action)
        await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        event = await session.get(Event, ident)
        assert event.title == "New dentist"
        assert event.recurrence == "monthly"


async def test_past_dates_and_missing_time_are_not_saved(bot):
    await bot.onboard()
    await bot.dispatch(text="Dentist")
    assert bot.app.bot_data["wizards"].get(42).step == "when"
    await bot.dispatch(text="2000-01-01 12:00")
    assert bot.app.bot_data["wizards"].get(42).step == "when"
    await bot.dispatch(callback="home")
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        assert list(await session.scalars(select(Event))) == []


async def test_event_pagination_and_owner_scope(bot):
    await bot.onboard()
    await bot.onboard(uid=43)
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    async with bot.app.bot_data["sessions"]() as session:
        for i in range(14):
            await service.create_event(session, 42, title=f"Item {i:02}", local_datetime=now + timedelta(days=14-i), timezone="UTC")
        await session.commit()
        events = await service.list_events(session, 42, limit=20)
        event_id = events[0].id
    await bot.dispatch(callback="events:0")
    rows = bot.screen()["reply_markup"]["inline_keyboard"]
    assert len([row for row in rows if row[0]["callback_data"].startswith("event:")]) == 12
    assert "Item 13" in rows[0][0]["text"]
    await bot.dispatch(callback="events:1")
    rows = bot.screen()["reply_markup"]["inline_keyboard"]
    assert len([row for row in rows if row[0]["callback_data"].startswith("event:")]) == 2
    await bot.dispatch(callback=f"destroy:{event_id}", uid=43)
    async with bot.app.bot_data["sessions"]() as session:
        assert await session.get(Event, event_id) is not None


async def due_event(bot, title, delta=0):
    now = datetime.now(UTC).replace(tzinfo=None, second=0, microsecond=0)
    async with bot.app.bot_data["sessions"]() as session:
        item = await service.create_event(session, 42, title=title,
                                          local_datetime=now - timedelta(minutes=1 + delta), timezone="UTC")
        await session.commit()
    return item


async def fire(bot):
    # collect_due accepts injected now; digest visibility uses real current time.
    async with bot.app.bot_data["sessions"]() as session:
        await service.collect_due(session, datetime.now(UTC) + timedelta(seconds=10))
        await session.commit()
    await delivery_tick(bot.app, now=datetime.now(UTC) + timedelta(seconds=10))


async def test_combined_notifications_ack_and_snooze(bot):
    await bot.onboard()
    main_id = (await bot.state()).main_message_id
    await due_event(bot, "First <event>")
    await fire(bot)
    state = await bot.state()
    assert state.notification_message_id
    old_notice = state.notification_message_id
    await due_event(bot, "Second")
    await fire(bot)
    state = await bot.state()
    assert state.main_message_id == main_id
    assert state.notification_message_id != old_notice
    assert len(bot.request.visible) == 2
    digest = bot.request.visible[(42, state.notification_message_id)]
    assert digest["text"].index("Second") < digest["text"].index("First")
    assert "Tester &lt;&amp;&gt;" in digest["text"]
    assert "?start=event_" in digest["text"]
    assert digest["disable_notification"] is False
    async with bot.app.bot_data["sessions"]() as session:
        items = await service.list_pending(session, 42, datetime.now(UTC) + timedelta(seconds=10))
    await bot.dispatch(callback=f"ack:{items[0].id}")
    assert len(bot.request.visible) == 2
    await bot.dispatch(callback=f"snooze:{items[1].id}")
    assert len(bot.request.visible) == 2
    async with bot.app.bot_data["sessions"]() as session:
        remaining = await service.list_pending(session, 42, datetime.now(UTC))
        assert len(remaining) == 2
        assert {entry.id for entry in remaining}.isdisjoint({items[0].id, items[1].id})
        notification = await session.get(Notification, items[1].id)
        assert notification.snoozed_until > datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=9)
    await delivery_tick(bot.app, now=datetime.now(UTC) + timedelta(minutes=11))
    state = await bot.state()
    assert state.main_message_id == main_id
    assert len(bot.request.visible) == 2
    assert state.notification_message_id
    assert bot.request.visible[(42, state.notification_message_id)]["disable_notification"] is False


async def test_message_ids_survive_application_restart(bot):
    await bot.onboard()
    original = (await bot.state()).main_message_id
    request = bot.request
    ext_bot = ExtBot("123456:offline-test-token", request=request, get_updates_request=FakeRequest())
    app = build_application(bot.app.bot_data["settings"], bot=ext_bot)
    restarted = Harness(app, request)

    async def collect_error(update, context):
        restarted.errors.append(context.error)

    app.add_error_handler(collect_error)
    try:
        await app.initialize()
        await app.post_init(app)
        await app.post_stop(app)
        await restarted.dispatch(callback="settings")
        assert (await restarted.state()).main_message_id == original
        assert len(request.visible) == 1
    finally:
        await app.shutdown()
        await app.post_shutdown(app)


async def test_relative_input_saves_at_minute_precision(bot):
    await bot.onboard()
    await bot.dispatch(text="Take pills in 10 minutes")
    await bot.dispatch(callback="rec:none")
    await bot.dispatch(callback="lead:0")
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        item = (await session.scalars(select(Event))).one()
        assert item.title == "Take pills"
        assert item.first_fire_utc.second == 0


async def test_missing_main_message_is_replaced(bot):
    await bot.onboard()
    old_id = (await bot.state()).main_message_id
    bot.request.visible.pop((42, old_id))
    bot.request.fail_next_edit = True
    await bot.dispatch(callback="settings")
    assert (await bot.state()).main_message_id != old_id
    assert len(bot.request.visible) == 1


@pytest.mark.parametrize("data", ["lang:de", "event:bad", "events:bad", "rec:evil", "lead:evil", "unknown"])
async def test_malformed_callbacks_do_not_crash(bot, data):
    await bot.onboard()
    await bot.dispatch(callback=data)
    assert len(bot.request.visible) == 1


async def test_inaccessible_callback_is_acknowledged(bot):
    await bot.dispatch(callback="settings", inaccessible=True)
    assert not bot.request.visible
    assert bot.request.calls[-1][0] == "answerCallbackQuery"


async def test_expired_wizard_does_not_save(bot):
    await bot.onboard()
    await bot.dispatch(callback="mode:guided")
    bot.app.bot_data["wizards"].get(42).started_at -= timedelta(hours=1)
    await bot.dispatch(callback="save")
    assert "expired" in bot.screen()["text"]


async def test_notification_send_failure_retries_without_extra_interface(bot):
    await bot.onboard()
    await due_event(bot, "Retry me")
    bot.request.fail_next_send = True
    await fire(bot)
    assert len(bot.request.visible) == 1
    await fire(bot)
    assert len(bot.request.visible) == 2


async def test_notification_pagination_and_event_open_keeps_digest(bot):
    await bot.onboard()
    for i in range(13):
        await due_event(bot, f"Event {i:02}")
    await fire(bot)
    state = await bot.state()
    digest_id = state.notification_message_id
    digest = bot.request.visible[(42, digest_id)]
    assert "1/3" in digest["text"]
    assert len([r for r in digest["reply_markup"]["inline_keyboard"] if r[0]["callback_data"].startswith("event:")]) == 12
    await bot.dispatch(callback="notices:1")
    digest = bot.request.visible[(42, digest_id)]
    assert "2/3" in digest["text"]
    event_action = digest["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    await bot.dispatch(callback=event_action)
    assert (await bot.state()).notification_message_id == digest_id
    assert len(bot.request.visible) == 2


@pytest.mark.parametrize("lang", ["en", "ru", "es"])
async def test_guided_notes_and_day_month_date(bot, lang):
    await bot.onboard(lang=lang)
    await bot.dispatch(callback="mode:guided")
    await bot.dispatch(text="Appointment <&>")
    assert bot.app.bot_data["wizards"].get(42).step == "notes"
    notes = "First line <&>\nSecond line\n" + "x" * 600
    await bot.dispatch(text=notes)
    assert bot.app.bot_data["wizards"].get(42).step == "when"
    await bot.dispatch(text="25-12-2035 18:30")
    await bot.dispatch(callback="rec:weekly")
    await bot.dispatch(callback="lead:0")
    async with bot.app.bot_data["sessions"]() as session:
        assert list(await session.scalars(select(Event))) == []
    assert notes in bot.screen()["text"]
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        event = (await session.scalars(select(Event))).one()
        detail = await service.get_event(session, 42, event.id)
        assert detail.detail == notes
        assert detail.local_datetime == datetime(2035, 12, 25, 18, 30)
        assert detail.reminder_offsets == (-10, 0)


@pytest.mark.parametrize("field,actions,changes", [
    ("title", [{"text": "Renamed"}], {"title": "Renamed"}),
    ("notes", [{"text": "New notes\nAnother line"}], {"detail": "New notes\nAnother line"}),
    ("notes", [{"callback": "notes:skip"}], {"detail": ""}),
    ("when", [{"text": "24-12-2035 19:45"}], {"local_datetime": datetime(2035, 12, 24, 19, 45)}),
    ("zone", [{"text": "Asia/Tokyo"}], {"timezone": "Asia/Tokyo"}),
    ("recurrence", [{"callback": "rec:monthly"}], {"recurrence": "monthly"}),
    ("reminder", [{"callback": "lead:30"}], {"reminder_offsets": (-30, 0)}),
    ("reminder", [{"callback": "lead:custom"}, {"text": "5, 30, 60"}],
     {"reminder_offsets": (-60, -30, -5, 0)}),
])
async def test_editor_changes_only_selected_field_after_save(bot, field, actions, changes):
    await bot.onboard()
    event = await bot.create(notes="Original notes\nSecond line", minutes=60)
    keys = ("title", "detail", "local_datetime", "timezone", "recurrence", "reminder_offsets")
    async with bot.app.bot_data["sessions"]() as session:
        await service.patch_event(session, 42, event.id, local_datetime=datetime(2035, 12, 25, 18, 30))
        await session.commit()
        before = await service.get_event(session, 42, event.id)
    await bot.dispatch(callback=f"edit:{event.id}")
    callbacks = {button["callback_data"] for row in bot.screen()["reply_markup"]["inline_keyboard"] for button in row}
    assert {f"field:{event.id}:{name}" for name in ("title", "notes", "when", "zone", "recurrence", "reminder")} <= callbacks
    await bot.dispatch(callback=f"field:{event.id}:{field}")
    assert bot.app.bot_data["wizards"].get(42).step == field
    for action in actions:
        await bot.dispatch(**action)
    assert bot.app.bot_data["wizards"].get(42).step == "confirm"
    async with bot.app.bot_data["sessions"]() as session:
        unsaved = await service.get_event(session, 42, event.id)
        assert all(getattr(unsaved, key) == getattr(before, key) for key in keys)
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        saved = await service.get_event(session, 42, event.id)
        for key in keys:
            assert getattr(saved, key) == changes.get(key, getattr(before, key))
    assert bot.app.bot_data["wizards"].get(42) is None


async def test_notes_limit_rejects_long_input_without_advancing(bot):
    await bot.onboard()
    await bot.dispatch(callback="mode:guided")
    await bot.dispatch(text="Notes limit")
    await bot.dispatch(text="x" * 2501)
    assert bot.app.bot_data["wizards"].get(42).step == "notes"
    await bot.dispatch(text="x" * 2500)
    assert bot.app.bot_data["wizards"].get(42).step == "when"
    await bot.dispatch(callback="quick:60")
    await bot.dispatch(callback="rec:none")
    await bot.dispatch(callback="lead:10")
    await bot.dispatch(callback="save")
    async with bot.app.bot_data["sessions"]() as session:
        assert len((await session.scalars(select(Event))).one().detail) == 2500
