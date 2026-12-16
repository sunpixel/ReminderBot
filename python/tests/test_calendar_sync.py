"""Offline end-to-end calendar snapshot persistence tests."""
from datetime import datetime, timedelta
from dataclasses import replace

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from schedulebot import service
from schedulebot.calendar_sync import reconcile_snapshot
from schedulebot.db import init_db, session_factory
from schedulebot.google_calendar import CalendarSnapshot, GoogleEvent
from schedulebot.models import Event, User

NOW = datetime(2035, 12, 16, 12)


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'sync.sqlite'}")
    await init_db(engine)
    factory = session_factory(engine)
    async with factory() as session:
        session.add_all([User(telegram_id=1, timezone="UTC"), User(telegram_id=2, timezone="UTC")])
        await session.commit()
    yield factory
    await engine.dispose()


def remote(uid="gcal:a", calendar="primary", **changes):
    event = GoogleEvent(uid, calendar, uid, "Appointment", "Notes\nSecond line",
                        NOW + timedelta(hours=1), NOW + timedelta(hours=2), "UTC", False, False)
    return replace(event, **changes)


def snapshot(*events, selected=("primary",)):
    return CalendarSnapshot(list(events), selected, NOW - timedelta(days=1), NOW + timedelta(days=90))


async def test_sync_is_idempotent_updates_notes_and_preserves_custom_reminders(sessions):
    async with sessions() as session:
        await reconcile_snapshot(session, 1, snapshot(remote()))
        await session.commit()
        event = (await session.scalars(select(Event))).one()
        await service.patch_event(session, 1, event.id, advance_minutes=(30, 60))
        before = NOW + timedelta(minutes=30)
        notice = (await service.collect_due(session, before))[0]
        await service.acknowledge(session, 1, notice.id)
        await session.commit()
        await reconcile_snapshot(session, 1, snapshot(remote(title="Changed", detail="New\nNotes")))
        await session.commit()
        events = list(await session.scalars(select(Event)))
        assert len(events) == 1
        assert events[0].id == event.id
        assert events[0].title == "Changed"
        assert events[0].detail == "New\nNotes"
        assert (await service.get_event(session, 1, event.id)).reminder_offsets == (-60, -30, 0)
        pending = await service.list_pending(session, 1, before)
        assert all(n.id != notice.id for n in pending)
        moved = remote(start_utc=NOW + timedelta(days=1), end_utc=NOW + timedelta(days=1, hours=1))
        await reconcile_snapshot(session, 1, snapshot(moved))
        item = await service.get_event(session, 1, event.id)
        assert item.local_datetime == moved.start_utc
        assert item.reminder_offsets == (-60, -30, 0)


async def test_authoritative_absence_is_owner_calendar_and_window_scoped(sessions):
    async with sessions() as session:
        await reconcile_snapshot(session, 1, snapshot(remote(), remote("gcal:b", "other"),
            remote("gcal:far", start_utc=NOW + timedelta(days=100)), selected=("primary", "other")))
        await reconcile_snapshot(session, 2, snapshot(remote()))
        manual = await service.create_event(session, 1, title="Manual", local_datetime=NOW, timezone="UTC")
        await session.commit()
        await reconcile_snapshot(session, 1, snapshot())
        await session.commit()
        rows = list(await session.scalars(select(Event).where(Event.user_id == 1)))
        assert {e.external_uid for e in rows} == {"gcal:b", "gcal:far", None}
        assert await session.get(Event, manual.id)
        assert len(list(await session.scalars(select(Event).where(Event.user_id == 2)))) == 1


async def test_cancellation_without_datetime_removes_event_and_alerts(sessions):
    async with sessions() as session:
        await reconcile_snapshot(session, 1, snapshot(remote()))
        await service.collect_due(session, NOW + timedelta(hours=1))
        await session.commit()
        await reconcile_snapshot(session, 1, snapshot(remote(cancelled=True, start_utc=None, end_utc=None)))
        await session.commit()
        assert list(await session.scalars(select(Event))) == []
        assert await service.list_pending(session, 1, NOW + timedelta(hours=1)) == []


async def test_failed_reconciliation_can_rollback_without_losing_existing_events(sessions):
    async with sessions() as session:
        await reconcile_snapshot(session, 1, snapshot(remote()))
        await session.commit()
        try:
            await reconcile_snapshot(session, 1, snapshot(remote(title="Changed"), remote("gcal:bad", timezone="Invalid/Zone")))
        except (KeyError, ValueError):
            await session.rollback()
        row = (await session.scalars(select(Event))).one()
        assert row.title == "Appointment"


async def test_import_preserves_second_repeated_dst_hour(sessions):
    fire = datetime(2035, 10, 28, 1, 30)  # Berlin 02:30, second occurrence
    event = remote(start_utc=fire, end_utc=fire + timedelta(hours=1), timezone="Europe/Berlin")
    window = CalendarSnapshot([event], ("primary",), fire - timedelta(days=1), fire + timedelta(days=90))
    async with sessions() as session:
        await reconcile_snapshot(session, 1, window)
        await session.commit()
        row = (await session.scalars(select(Event))).one()
        assert row.first_fire_utc == fire
        detail = await service.get_event(session, 1, row.id, now=fire - timedelta(minutes=1))
        assert detail.next_fire_utc == fire
        await reconcile_snapshot(session, 1, window)
        row = (await session.scalars(select(Event))).one()
        assert row.first_fire_utc == fire
        ready = await service.collect_due(session, fire)
        assert len(ready) == 2
        assert all(n.fire_utc == fire for n in ready)
