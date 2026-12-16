"""Offline service integration tests with the real SQLite/recurrence engine."""

import datetime as dt

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import create_async_engine

from schedulebot import service
from schedulebot.db import init_db, session_factory
from schedulebot.models import (
    ChatState, Event, EventSchedule, Notification, Occurrence,
    OccurrenceReminder, Reminder, User,
)

NOW = dt.datetime(2026, 12, 15, 9)


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'service.sqlite3'}")
    await init_db(engine)
    factory = session_factory(engine)
    async with factory() as session:
        session.add_all([
            User(telegram_id=1, timezone="Europe/Berlin"),
            User(telegram_id=2, timezone="UTC"),
        ])
        await session.commit()
    yield factory
    await engine.dispose()


async def create(session, *, user_id=1, at=NOW, **kwargs):
    values = dict(title="Dentist", local_datetime=at, timezone="UTC")
    values.update(kwargs)
    return await service.create_event(session, user_id, **values)


async def count(session, model):
    return await session.scalar(select(func.count()).select_from(model))


async def test_create_roundtrip_timezone_and_owner_scoped_crud(factory):
    async with factory() as session:
        event = await create(session, title="  Appointment  ", timezone="Europe/Berlin",
                             recurrence="weekly", reminder_minutes=30, detail="Room 4")
        event_id = event.id
        await session.commit()
    async with factory() as session:
        detail = await service.get_event(session, 1, event_id, now=NOW - dt.timedelta(hours=2))
        assert detail.title == "Appointment"
        assert detail.local_datetime == NOW
        assert detail.next_fire_utc == NOW - dt.timedelta(hours=1)
        assert detail.timezone == "Europe/Berlin"
        assert detail.reminder_minutes == 30
        row = await session.get(Event, event_id)
        assert row.detail_weekday == NOW.weekday()
        assert row.detail_day is None
        assert await service.get_event(session, 2, event_id) is None
        assert await service.update_event(session, 2, event_id, title="No", local_datetime=NOW,
                                          timezone="UTC") is None
        assert not await service.delete_event(session, 2, event_id)
        updated = await service.update_event(
            session, 1, event_id, title="New", local_datetime=NOW + dt.timedelta(days=1),
            timezone="Asia/Tokyo", recurrence="monthly", reminder_minutes=10,
        )
        assert updated.title == "New"
        assert updated.recurrence == "monthly"
        assert updated.reminder_minutes == 10
        await session.commit()
    async with factory() as session:
        assert (await service.get_event(session, 1, event_id)).title == "New"
        assert await service.delete_event(session, 1, event_id)
        await session.commit()
        assert await service.get_event(session, 1, event_id) is None


async def test_lists_event_time_not_reminder_time_with_pagination(factory):
    async with factory() as session:
        for hours in reversed(range(1, 16)):
            await create(session, at=NOW + dt.timedelta(hours=hours), title=str(hours),
                         reminder_minutes=120 if hours % 2 else 0)
        await create(session, at=NOW - dt.timedelta(days=1), title="Expired")
        await create(session, user_id=2, title="Other owner")
        first = await service.list_events(session, 1, now=NOW, limit=100)
        assert [item.title for item in first] == [str(i) for i in range(1, 13)]
        assert [item.title for item in await service.list_events(
            session, 1, now=NOW, offset=12
        )] == ["13", "14", "15"]
        assert await service.count_events(session, 1, NOW) == 15
        assert await service.count_events(session, 2, NOW) == 1
        assert await service.list_events(session, 1, now=NOW, limit=0) == []
        assert await service.list_events(session, 1, now=NOW, offset=100) == []
        with pytest.raises(ValueError):
            await service.list_events(session, 1, offset=-1)


async def test_due_before_event_and_exact_boundary_retry_safe(factory):
    due = NOW - dt.timedelta(minutes=30)
    async with factory() as session:
        event = await create(session, reminder_minutes=30)
        assert await service.collect_due(session, due - dt.timedelta(seconds=1)) == []
        ready = await service.collect_due(session, due)
        assert len(ready) == 1
        assert ready[0].fire_utc == NOW
        assert ready[0].due_at == due
        assert ready[0].arrived_at == due
        assert ready[0].event_id == event.id
        await session.commit()
        notification_id = ready[0].id
    async with factory() as session:
        ready = await service.collect_due(session, NOW)
        assert len(ready) == 2
        assert notification_id in {item.id for item in ready}
        assert await count(session, Occurrence) == 1
        assert await count(session, Notification) == 2
        for item in ready:
            assert await service.mark_delivered(session, 1, item.id,
                                                version=item.delivery_version)
        await session.commit()
    async with factory() as session:
        assert await service.collect_due(session, NOW + dt.timedelta(days=1)) == []
        pending = await service.list_pending(session, 1, NOW + dt.timedelta(days=1))
        assert len(pending) == 2
        assert all(item.delivered for item in pending)
        assert await service.list_pending(session, 2, NOW) == []
        assert not await service.mark_delivered(session, 2, notification_id, version=0)


async def test_downtime_catches_every_occurrence_newest_first(factory):
    async with factory() as session:
        await create(session, recurrence="daily", reminder_minutes=60)
        await session.commit()
    poll = NOW + dt.timedelta(days=3)
    async with factory() as session:
        ready = await service.collect_due(session, poll)
        assert [item.fire_utc for item in ready] == [
            NOW + dt.timedelta(days=i) for i in reversed(range(4)) for _ in range(2)
        ]
        assert [item.arrived_at for item in ready] == [
            NOW + dt.timedelta(days=i, minutes=offset)
            for i in reversed(range(4)) for offset in (0, -60)
        ]
        ids = [item.id for item in ready]
        await session.commit()
    async with factory() as session:
        assert [item.id for item in await service.collect_due(session, poll)] == ids
        assert await count(session, Occurrence) == 4
        assert await count(session, Notification) == 8


@pytest.mark.parametrize("recurrence,first,poll,expected", [
    ("daily", dt.datetime(2026, 12, 1, 9), dt.datetime(2026, 12, 3, 9),
     [dt.datetime(2026, 12, day, 9) for day in [1, 2, 3]]),
    ("weekly", dt.datetime(2026, 12, 1, 9), dt.datetime(2026, 12, 16, 9),
     [dt.datetime(2026, 12, day, 9) for day in [1, 8, 15]]),
    ("monthly", dt.datetime(2026, 1, 31, 9), dt.datetime(2026, 4, 30, 9),
     [dt.datetime(2026, month, day, 9) for month, day in [(1, 31), (2, 28), (3, 31), (4, 30)]]),
])
async def test_recurring_uses_existing_engine(factory, recurrence, first, poll, expected):
    async with factory() as session:
        await create(session, at=first, recurrence=recurrence)
        ready = await service.collect_due(session, poll)
        assert sorted(item.fire_utc for item in ready) == sorted(expected * 2)
        assert len(await service.collect_due(session, poll)) == 2 * len(expected)


@pytest.mark.parametrize("first,poll,expected", [
    (dt.datetime(2026, 3, 28, 9), dt.datetime(2026, 3, 30, 9),
     [dt.datetime(2026, 3, 28, 8), dt.datetime(2026, 3, 29, 7), dt.datetime(2026, 3, 30, 7)]),
    (dt.datetime(2026, 10, 24, 2, 30), dt.datetime(2026, 10, 26, 9),
     [dt.datetime(2026, 10, 24, 0, 30), dt.datetime(2026, 10, 25, 0, 30),
      dt.datetime(2026, 10, 26, 1, 30)]),
])
async def test_service_dst_wall_time_and_ambiguous_hour(factory, first, poll, expected):
    async with factory() as session:
        await create(session, at=first, timezone="Europe/Berlin", recurrence="daily")
        ready = await service.collect_due(session, poll)
        assert sorted(item.fire_utc for item in ready) == sorted(expected * 2)


async def test_acknowledges_only_one_notification(factory):
    async with factory() as session:
        event = await create(session, recurrence="daily", reminder_minutes=30)
        ready = await service.collect_due(session, NOW + dt.timedelta(days=1))
        assert len(ready) == 4
        selected = ready[0]
        assert not await service.acknowledge(session, 2, selected.id)
        assert await service.acknowledge(session, 1, selected.id)
        assert await service.acknowledge(session, 1, selected.id)  # idempotent
        await session.commit()
    async with factory() as session:
        pending = await service.list_pending(session, 1, NOW + dt.timedelta(days=1))
        assert len(pending) == 3
        assert selected.id not in {item.id for item in pending}
        assert any(item.occurrence_id == selected.occurrence_id for item in pending)
        ready = await service.collect_due(session, NOW + dt.timedelta(days=2))
        assert len(ready) == 5  # three unacknowledged + next day's two
        assert selected.id not in {item.id for item in ready}
        assert not await service.snooze(session, 1, selected.id, NOW)


async def test_snooze_persists_hides_only_selected_and_stale_send_cannot_consume(factory):
    async with factory() as session:
        event = await create(session, reminder_minutes=1)
        ready = await service.collect_due(session, NOW)
        assert len(ready) == 2
        selected, sibling = ready
        assert await service.mark_delivered(session, 1, selected.id, version=0)
        assert not await service.snooze(session, 2, selected.id, NOW)
        assert await service.snooze(session, 1, selected.id, NOW)
        assert not await service.mark_delivered(session, 1, selected.id, version=0)
        assert [item.id for item in await service.list_pending(session, 1, NOW)] == [sibling.id]
        assert await service.mark_delivered(session, 1, sibling.id, version=0)
        await session.commit()
    async with factory() as session:
        assert await service.collect_due(session, NOW + dt.timedelta(minutes=9, seconds=59)) == []
        expiry = NOW + dt.timedelta(minutes=10)
        ready = await service.collect_due(session, expiry)
        assert len(ready) == 1
        assert ready[0].id == selected.id
        assert all(item.delivery_version == 1 and not item.delivered for item in ready)
        assert all(item.arrived_at == expiry and item.snoozed_until is None for item in ready)
        assert all(item.due_at <= NOW for item in ready)
        assert not await service.mark_delivered(session, 1, selected.id, version=0)
        assert await service.mark_delivered(session, 1, selected.id, version=1)
        await session.commit()
    async with factory() as session:
        ready = await service.collect_due(session, NOW + dt.timedelta(minutes=11))
        assert ready == []
        assert len(await service.list_pending(session, 1, NOW + dt.timedelta(minutes=11))) == 2


@pytest.mark.parametrize("action", ["acknowledge", "snooze"])
async def test_advance_action_does_not_suppress_at_time(factory, action):
    before = NOW - dt.timedelta(minutes=5)
    async with factory() as session:
        await create(session, reminder_minutes=5)
        advance = (await service.collect_due(session, before))[0]
        if action == "acknowledge":
            assert await service.acknowledge(session, 1, advance.id)
        else:
            assert await service.snooze(session, 1, advance.id, before)
        await session.commit()
    async with factory() as session:
        ready = await service.collect_due(session, NOW)
        assert len(ready) == 1
        assert ready[0].id != advance.id
        assert ready[0].occurrence_id == advance.occurrence_id
        assert ready[0].due_at == ready[0].arrived_at == NOW
        assert [item.id for item in await service.list_pending(session, 1, NOW)] == [ready[0].id]
        if action == "snooze":
            ready = await service.collect_due(session, NOW + dt.timedelta(minutes=5))
            assert len(ready) == 2
            assert next(item for item in ready if item.id == advance.id).delivery_version == 1


async def test_cosmetic_edit_preserves_snooze_and_schedule_edit_removes_stale(factory):
    async with factory() as session:
        event = await create(session, recurrence="daily", reminder_minutes=30)
        item = (await service.collect_due(session, NOW))[0]
        assert await service.snooze(session, 1, item.id, NOW)
        await service.update_event(session, 1, event.id, title="Renamed", local_datetime=NOW,
                                   timezone="UTC", recurrence="daily", reminder_minutes=30)
        assert len(await service.collect_due(session, NOW)) == 1
        assert (await session.get(Notification, item.id)).snoozed_until == NOW + dt.timedelta(minutes=10)
        ready = await service.collect_due(session, NOW + dt.timedelta(minutes=10))
        assert ready[0].title == "Renamed"
        # Changing the lead regenerates pending occurrences with fresh offsets.
        await service.update_event(session, 1, event.id, title="Changed", local_datetime=NOW,
                                   timezone="UTC", recurrence="daily", reminder_minutes=60)
        regenerated = await service.collect_due(session, NOW)
        assert {entry.due_at for entry in regenerated} == {NOW, NOW - dt.timedelta(hours=1)}
        ready = await service.collect_due(session, NOW + dt.timedelta(days=1))
        assert len(ready) == 4
        assert {entry.due_at for entry in ready} == {NOW, NOW - dt.timedelta(hours=1),
            NOW + dt.timedelta(days=1), NOW + dt.timedelta(days=1, hours=-1)}
        # Moving a series drops its stale pending reminders.
        await service.update_event(session, 1, event.id, title="Moved",
                                   local_datetime=NOW + dt.timedelta(days=2), timezone="UTC")
        assert await service.list_pending(session, 1, NOW + dt.timedelta(days=1)) == []
        assert await service.collect_due(session, NOW + dt.timedelta(days=1)) == []


async def test_delete_cascades_new_and_existing_service_data(factory):
    async with factory() as session:
        event = await create(session)
        await service.collect_due(session, NOW)
        assert await service.delete_event(session, 1, event.id)
        for model in [Event, Reminder, Occurrence, Notification, EventSchedule]:
            assert await count(session, model) == 0
        assert not await service.delete_event(session, 1, event.id)
        await service.save_chat_state(session, 1, chat_id=42, display_name="A")
        await session.execute(delete(User).where(User.telegram_id == 1))
        assert await count(session, ChatState) == 0


async def test_chat_state_survives_sessions_and_allows_direct_mutation(factory):
    async with factory() as session:
        assert await service.get_chat_state(session, 1) is None
        state = await service.save_chat_state(
            session, 1, chat_id=-1234567890123, display_name="Name",
            main_message_id=77, notification_message_id=88,
        )
        assert state.user_id == 1
        await session.commit()
    async with factory() as session:
        state = await service.get_chat_state(session, 1)
        assert (state.chat_id, state.main_message_id, state.notification_message_id) == (-1234567890123, 77, 88)
        state.notification_message_id = None
        await session.commit()
    async with factory() as session:
        assert (await service.get_chat_state(session, 1)).notification_message_id is None
        assert await service.get_chat_state(session, 2) is None


async def test_helpers_do_not_commit_caller_transaction(factory):
    async with factory() as session:
        await create(session)
        await service.collect_due(session, NOW)
        await service.save_chat_state(session, 1, chat_id=1, display_name="Name")
        await session.rollback()
    async with factory() as session:
        for model in [Event, EventSchedule, Reminder, Occurrence, Notification, ChatState]:
            assert await count(session, model) == 0


@pytest.mark.parametrize("kwargs", [
    {"title": " "}, {"title": "x" * 201}, {"detail": "x" * 2501},
    {"recurrence": "yearly"}, {"reminder_minutes": -1}, {"reminder_minutes": True},
    {"reminder_minutes": 0.5}, {"reminder_minutes": 525601}, {"timezone": "Bogus/Zone"},
    {"local_datetime": NOW.replace(tzinfo=dt.timezone.utc)},
    {"local_datetime": NOW.replace(second=1)},
    {"local_datetime": dt.datetime(2026, 3, 29, 2, 30), "timezone": "Europe/Berlin"},
])
async def test_invalid_input_does_not_insert(factory, kwargs):
    async with factory() as session:
        with pytest.raises(ValueError):
            await create(session, **kwargs)
        assert await count(session, Event) == 0


async def test_unknown_owner_rejected(factory):
    async with factory() as session:
        with pytest.raises(ValueError, match="owner"):
            await create(session, user_id=999)
        assert not await service.acknowledge(session, 1, 999)
        assert not await service.snooze(session, 1, 999, NOW)
        assert not await service.mark_delivered(session, 1, 999, version=0)


async def test_aware_now_normalizes_to_utc(factory):
    async with factory() as session:
        await create(session)
        now = NOW.replace(hour=12, tzinfo=dt.timezone(dt.timedelta(hours=3)))
        assert len(await service.collect_due(session, now)) == 2
        assert len(await service.list_pending(session, 1, now)) == 2


async def test_additive_bootstrap_preserves_legacy_schema_data_and_sent_links(tmp_path):
    path = tmp_path / "old.sqlite3"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    old_tables = [User.__table__, Event.__table__, Reminder.__table__,
                  Occurrence.__table__, OccurrenceReminder.__table__]
    async with engine.begin() as conn:
        for table in old_tables:
            await conn.run_sync(table.create)
        before = {}
        for table in old_tables:
            before[table.name] = (await conn.exec_driver_sql(
                f"PRAGMA table_info({table.name})"
            )).all()
    factory = session_factory(engine)
    async with factory() as session:
        session.add(User(telegram_id=1, timezone="Europe/Berlin"))
        await session.flush()
        event = Event(user_id=1, title="Legacy", time_of_day="10:00", recurrence="daily",
                      first_fire_utc=NOW)
        session.add(event)
        await session.flush()
        reminder = Reminder(event_id=event.id, offset_minutes=-30)
        session.add(reminder)
        occurrence = Occurrence(event_id=event.id, fire_utc=NOW)
        session.add(occurrence)
        await session.flush()
        session.add(OccurrenceReminder(occurrence_id=occurrence.id, reminder_id=reminder.id,
                                       sent_at=NOW - dt.timedelta(minutes=30)))
        await session.commit()
    await engine.dispose()
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    await init_db(engine)
    async with engine.connect() as conn:
        for table in old_tables:
            assert (await conn.exec_driver_sql(f"PRAGMA table_info({table.name})")).all() == before[table.name]
    factory = session_factory(engine)
    async with factory() as session:
        ready = await service.collect_due(session, NOW + dt.timedelta(days=1))
        assert len(ready) == 3
        assert {entry.fire_utc for entry in ready} == {NOW, NOW + dt.timedelta(days=1)}
        pending = await service.list_pending(session, 1, NOW + dt.timedelta(days=1))
        assert len(pending) == 4
        assert pending[-1].delivered  # old successful delivery imported, no resend
        assert (await session.get(EventSchedule, event.id)).timezone == "Europe/Berlin"
        # Explicit per-event timezone does not drift with later user preference edits.
        user = await session.get(User, 1)
        user.timezone = "Asia/Tokyo"
        assert (await service.get_event(session, 1, event.id)).timezone == "Europe/Berlin"
        await session.commit()
    await engine.dispose()
    # A real engine restart still sees the durable ready queue.
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    await init_db(engine)
    async with session_factory(engine)() as session:
        assert len(await service.collect_due(session, NOW + dt.timedelta(days=1))) == 3
        assert await count(session, Notification) == 4
    await engine.dispose()


async def test_replaced_notification_ids_cannot_accept_stale_callbacks(factory):
    async with factory() as session:
        event = await create(session)
        stale = (await service.collect_due(session, NOW))[0]
        await service.update_event(session, 1, event.id, title="Moved",
                                   local_datetime=NOW + dt.timedelta(hours=1), timezone="UTC")
        new = (await service.collect_due(session, NOW + dt.timedelta(hours=1)))[0]
        assert new.id != stale.id
        assert not await service.mark_delivered(session, 1, stale.id,
                                                version=stale.delivery_version)
        assert not await service.acknowledge(session, 1, stale.id)
        assert not (await session.get(Notification, new.id)).delivered
        assert not (await session.get(Notification, new.id)).acknowledged


async def test_lead_longer_than_interval_materializes_future_events(factory):
    async with factory() as session:
        await create(session, recurrence="daily", reminder_minutes=2 * 24 * 60)
        ready = await service.collect_due(session, NOW)
        assert [item.fire_utc for item in ready] == [
            NOW + dt.timedelta(days=i) for i in [2, 0, 1, 0]
        ]
        assert all(item.due_at <= NOW for item in ready)
        assert len(await service.collect_due(session, NOW)) == 4


async def test_cancelled_legacy_occurrence_never_becomes_pending(factory):
    async with factory() as session:
        event = await create(session)
        session.add(Occurrence(event_id=event.id, fire_utc=NOW, is_cancelled=True))
        assert await service.collect_due(session, NOW) == []
        assert await count(session, Occurrence) == 1
        assert await count(session, Notification) == 0


async def test_failed_delivery_commit_and_ack_are_durable(factory):
    async with factory() as session:
        await create(session)
        item = (await service.collect_due(session, NOW))[0]
        await session.commit()
    # If the delivery transaction fails, the durable outbox remains unsent.
    async with factory() as session:
        assert await service.mark_delivered(session, 1, item.id, version=item.delivery_version)
        await session.rollback()
    async with factory() as session:
        ready = await service.collect_due(session, NOW)
        assert item.id in {entry.id for entry in ready}
        assert len(ready) == 2
        for entry in ready:
            assert await service.acknowledge(session, 1, entry.id)
        await session.commit()
    async with factory() as session:
        assert await service.collect_due(session, NOW) == []
        assert await service.list_pending(session, 1, NOW) == []
        assert not await service.mark_delivered(session, 1, item.id, version=item.delivery_version)


async def test_pending_refresh_matures_snooze_without_collector_tick(factory):
    async with factory() as session:
        event = await create(session, reminder_minutes=30)
        before = NOW - dt.timedelta(minutes=30)
        item = (await service.collect_due(session, before))[0]
        assert await service.snooze(session, 1, item.id, before)
        expiry = before + dt.timedelta(minutes=10)
        pending = await service.list_pending(session, 1, expiry)
        assert len(pending) == 1  # on-time reminder must still wait for the event
        assert pending[0].arrived_at == expiry
        assert pending[0].snoozed_until is None
        assert await service.mark_delivered(session, 1, item.id,
                                            version=pending[0].delivery_version)
        pending = await service.list_pending(session, 1, NOW)
        assert len(pending) == 2
        assert pending[0].due_at == NOW
        assert pending[0].arrived_at == NOW


@pytest.mark.parametrize("minutes", [0, 10, 30])
async def test_create_has_exactly_one_at_time_and_one_advance(factory, minutes):
    async with factory() as session:
        event = await create(session, reminder_minutes=minutes)
        offsets = list(await session.scalars(select(Reminder.offset_minutes).where(
            Reminder.event_id == event.id).order_by(Reminder.offset_minutes)))
        assert offsets == [-(minutes or 10), 0]
        assert event.reminder_offsets == tuple(offsets)
        assert event.reminder_minutes == (minutes or 10)


async def test_schedule_edit_does_not_replay_fully_acknowledged_occurrence(factory):
    async with factory() as session:
        event = await create(session, recurrence="daily", reminder_minutes=30)
        for item in await service.collect_due(session, NOW):
            assert await service.acknowledge(session, 1, item.id)
        await service.update_event(session, 1, event.id, title=event.title,
            local_datetime=NOW, timezone="UTC", recurrence="daily", reminder_minutes=60)
        assert await service.collect_due(session, NOW) == []
