"""Calendar settings dispatched through the offline Telegram harness."""
from datetime import datetime, timedelta

from sqlalchemy import select

from test_ptb_integration import bot
from schedulebot.google_calendar import CalendarInfo, CalendarSnapshot, GoogleEvent, CalendarError
from schedulebot.models import Event, GoogleCredential


class FakeCalendars:
    enabled = True

    def __init__(self):
        self.selected = False
        self.disconnected = False
        self.fail = False
        self.title = "Calendar appointment"

    async def connect_url(self, uid):
        return "http://localhost:8080/test-authorization"

    async def calendars(self, uid):
        return [CalendarInfo("private-calendar-id", "Personal", "UTC", self.selected)]

    async def select_calendar(self, uid, calendar_id, selected=True):
        assert calendar_id == "private-calendar-id"
        self.selected = selected

    async def snapshot(self, uid):
        if self.fail:
            raise CalendarError("Offline test failure")
        now = datetime(2035, 12, 16, 12)
        item = GoogleEvent("gcal:test", "private-calendar-id", "external-instance", self.title,
                           "First line\nSecond line", now, now + timedelta(hours=1), "UTC", False, False)
        return CalendarSnapshot([item] if self.selected else [],
            ("private-calendar-id",) if self.selected else (), now - timedelta(days=1), now + timedelta(days=90))

    async def disconnect(self, uid):
        self.disconnected = True

    async def stop(self):
        pass


async def connected(bot):
    await bot.onboard()
    fake = FakeCalendars()
    bot.app.bot_data["calendars"] = fake
    async with bot.app.bot_data["sessions"]() as session:
        session.add(GoogleCredential(user_id=42, generation="test", refresh_token="offline-fake"))
        await session.commit()
    return fake


async def test_calendar_disabled_and_local_connection_link(bot):
    await bot.onboard()
    await bot.dispatch(callback="calendars")
    assert "not configured" in bot.screen()["text"]
    bot.app.bot_data["calendars"] = FakeCalendars()
    await bot.dispatch(callback="google:connect")
    assert "computer" in bot.screen()["text"]
    assert "http://localhost:8080/test-authorization" in str(bot.screen()["reply_markup"])
    await bot.dispatch(callback="home")


async def test_select_sync_update_and_disconnect_confirmation(bot):
    fake = await connected(bot)
    await bot.dispatch(callback="calendars")
    await bot.dispatch(callback="google:toggle:0")
    assert fake.selected
    await bot.dispatch(callback="google:sync")
    async with bot.app.bot_data["sessions"]() as session:
        event = (await session.scalars(select(Event))).one()
        assert event.source == "google"
        ident = event.id
    fake.title = "Updated from Google"
    await bot.dispatch(callback="google:sync")
    async with bot.app.bot_data["sessions"]() as session:
        event = (await session.scalars(select(Event))).one()
        assert event.id == ident
        assert event.title == fake.title
    await bot.dispatch(callback=f"edit:{ident}")
    assert "Google manages" in bot.screen()["text"]
    await bot.dispatch(callback=f"field:{ident}:title")
    assert "Google manages" in bot.screen()["text"]
    await bot.dispatch(callback="google:disconnect")
    assert not fake.disconnected
    await bot.dispatch(callback="home")
    assert not fake.disconnected
    await bot.dispatch(callback="google:confirm_disconnect")
    assert fake.disconnected
    async with bot.app.bot_data["sessions"]() as session:
        assert await session.get(Event, ident)


async def test_failed_sync_keeps_imports(bot):
    fake = await connected(bot)
    fake.selected = True
    await bot.dispatch(callback="google:sync")
    fake.fail = True
    await bot.dispatch(callback="google:sync")
    assert "failed" in bot.screen()["text"]
    async with bot.app.bot_data["sessions"]() as session:
        assert len(list(await session.scalars(select(Event)))) == 1
