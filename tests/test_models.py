"""Tests for DB models, init_db, cascade deletes, and WAL mode."""

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from schedulebot.db import init_db, session_factory
from schedulebot.models import (
    Base,
    Event,
    Occurrence,
    OccurrenceReminder,
    Reminder,
    User,
)


@pytest_asyncio.fixture
async def engine():
    eng = create_async_engine("sqlite+aiosqlite:///:memory:")
    await init_db(eng)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    factory = session_factory(engine)
    async with factory() as s:
        yield s


async def _make_full_tree(session):
    user = User(telegram_id=111, language="en", timezone="Europe/Berlin")
    session.add(user)
    await session.flush()
    ev = Event(
        user_id=user.telegram_id,
        title="Dentist",
        time_of_day="14:30",
        recurrence="weekly",
        detail=5,
        first_fire_utc=__import__("datetime").datetime(2026, 12, 18, 13, 30),
    )
    session.add(ev)
    await session.flush()
    rem = Reminder(event_id=ev.id, offset_minutes=-30)
    session.add(rem)
    await session.flush()
    occ = Occurrence(event_id=ev.id, fire_utc=ev.first_fire_utc, status="pending")
    session.add(occ)
    await session.flush()
    ocrem = OccurrenceReminder(occurrence_id=occ.id, reminder_id=rem.id)
    session.add(ocrem)
    await session.commit()
    return user, ev, rem, occ, ocrem


async def test_insert_and_query_roundtrip(session):
    user, ev, rem, occ, ocrem = await _make_full_tree(session)

    u = (
        await session.execute(select(User).where(User.telegram_id == 111))
    ).scalar_one()
    assert u.language == "en"
    assert u.timezone == "Europe/Berlin"

    e = (await session.execute(select(Event).where(Event.id == ev.id))).scalar_one()
    assert e.title == "Dentist"
    assert e.recurrence == "weekly"
    assert e.detail == 5
    assert e.source == "manual"

    r = (
        await session.execute(select(Reminder).where(Reminder.id == rem.id))
    ).scalar_one()
    assert r.offset_minutes == -30

    o = (
        await session.execute(select(Occurrence).where(Occurrence.id == occ.id))
    ).scalar_one()
    assert o.status == "pending"
    assert o.is_override is False

    orow = (
        await session.execute(
            select(OccurrenceReminder).where(OccurrenceReminder.id == ocrem.id)
        )
    ).scalar_one()
    assert orow.sent_at is None
    assert orow.failed is False


async def test_delete_event_cascades_to_reminders_and_occurrences(session):
    user, ev, rem, occ, ocrem = await _make_full_tree(session)

    await session.delete(ev)
    await session.commit()

    assert (await session.execute(select(Reminder))).scalars().all() == []
    assert (await session.execute(select(Occurrence))).scalars().all() == []
    assert (await session.execute(select(OccurrenceReminder))).scalars().all() == []


async def test_duplicate_occurrence_reminder_pair_rejected(session):
    import datetime

    from sqlalchemy.exc import IntegrityError

    user = User(telegram_id=222)
    session.add(user)
    await session.flush()
    ev = Event(
        user_id=user.telegram_id,
        title="X",
        time_of_day="09:00",
        recurrence="none",
        first_fire_utc=datetime.datetime(2026, 12, 20, 8, 0),
    )
    session.add(ev)
    await session.flush()
    rem = Reminder(event_id=ev.id, offset_minutes=0)
    session.add(rem)
    await session.flush()
    occ = Occurrence(event_id=ev.id, fire_utc=ev.first_fire_utc, status="pending")
    session.add(occ)
    await session.flush()
    session.add(OccurrenceReminder(occurrence_id=occ.id, reminder_id=rem.id))
    await session.commit()

    session.add(OccurrenceReminder(occurrence_id=occ.id, reminder_id=rem.id))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_init_db_sets_wal_on_file_based_db(tmp_path):
    db_file = tmp_path / "test.sqlite3"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await init_db(eng)
    async with eng.connect() as conn:
        result = await conn.exec_driver_sql("PRAGMA journal_mode")
        mode = result.scalar()
    assert mode.lower() == "wal"
    await eng.dispose()